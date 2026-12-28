from __future__ import annotations

import asyncio
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from .ai_provider import NVIDIA_MODEL_CATALOG, NvidiaAIProvider, check_and_consume_quota, select_auto_model
from .auth import get_current_user
from .browser_manager import (
    close_browser_session,
    create_browser_session,
    list_user_browser_sessions,
    perform_browser_action,
)
from .config import get_settings
from .db import db_session, utc_now
from .docker_sandbox import run_in_docker_sandbox
from .security import audit_log, decode_access_token, project_workspace_dir, safe_resolve_workspace_path
from .storage_gdrive import is_google_configured
from .storage_telegram import is_telegram_configured
from .tools import tool_browse_url, tool_list_files, tool_web_search, tool_write_file
from .workers import execute_task

v1_router = APIRouter(prefix="/api/v1", tags=["v1"])


class ChatReq(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    model: str | None = None
    project_id: str | None = None


class BrowserSessionReq(BaseModel):
    initial_url: str | None = None


class BrowserActionReq(BaseModel):
    session_id: str
    action: str = Field(pattern="^(navigate|click|type|scroll|back|screenshot)$")
    url: str | None = None
    x: int | None = None
    y: int | None = None
    text: str | None = None
    delta_y: int = 400


class CodeExecuteReq(BaseModel):
    project_id: str
    command: str = Field(min_length=1, max_length=500)


class ResearchReq(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    project_id: str | None = None
    model: str | None = None


class AutomationCreateReq(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    prompt: str = Field(min_length=2, max_length=4000)
    project_id: str | None = None
    schedule_cron: str = Field(default="manual", max_length=64)


class ProjectRenameReq(BaseModel):
    name: str = Field(min_length=1, max_length=100)


@v1_router.get("/health")
def v1_health() -> dict[str, Any]:
    pg_ok = False
    redis_ok = False
    db_url = os.getenv("DATABASE_URL", "")
    redis_url = os.getenv("REDIS_URL", "")
    if db_url:
        try:
            import psycopg
            with psycopg.connect(db_url, connect_timeout=2) as pg:
                pg.execute("SELECT 1")
                pg_ok = True
        except Exception:
            pg_ok = False
    if redis_url:
        try:
            import redis
            r = redis.from_url(redis_url, socket_connect_timeout=2)
            redis_ok = bool(r.ping())
        except Exception:
            redis_ok = False

    s = get_settings()
    disk = shutil.disk_usage(s.DATA_DIR)
    return {
        "status": "ok",
        "version": "v1",
        "nvidia_configured": NvidiaAIProvider().is_configured(),
        "default_model": s.NVIDIA_MODEL,
        "postgres_healthy": pg_ok,
        "redis_healthy": redis_ok,
        "docker_sandbox": "neuro-sandbox:latest",
        "disk_free_gb": round(disk.free / (1024**3), 2),
    }


@v1_router.get("/ai/models")
def v1_models(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    s = get_settings()
    return {
        "nvidia_configured": NvidiaAIProvider().is_configured(),
        "default_model": s.NVIDIA_MODEL,
        "models": NVIDIA_MODEL_CATALOG,
    }


@v1_router.post("/ai/chat")
async def v1_chat(body: ChatReq, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    check_and_consume_quota(user["id"], 0)
    provider = NvidiaAIProvider()
    auto_model = select_auto_model("chat", body.message)
    resp = await provider.complete(
        [{"role": "user", "content": body.message}],
        model=auto_model,
        max_tokens=2048,
    )
    check_and_consume_quota(user["id"], resp.total_tokens)
    return {
        "reply": resp.content,
        "model": resp.model,
        "tokens_used": resp.total_tokens,
        "estimated_cost_usd": resp.estimated_cost_usd,
    }


@v1_router.post("/tasks/{task_id}/pause")
def v1_pause_task(task_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT status FROM tasks WHERE id = ? AND owner_id = ?", (task_id, user["id"])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Task not found")
        conn.execute("UPDATE tasks SET status = 'paused', updated_at = ? WHERE id = ?", (utc_now(), task_id))
    return {"task_id": task_id, "status": "paused"}


@v1_router.post("/tasks/{task_id}/resume")
async def v1_resume_task(
    task_id: str, background_tasks: BackgroundTasks, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT status FROM tasks WHERE id = ? AND owner_id = ?", (task_id, user["id"])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Task not found")
        conn.execute("UPDATE tasks SET status = 'queued', updated_at = ? WHERE id = ?", (utc_now(), task_id))
    background_tasks.add_task(execute_task, task_id, user["id"])
    return {"task_id": task_id, "status": "queued"}


@v1_router.post("/tasks/{task_id}/cancel")
def v1_cancel_task(task_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT status FROM tasks WHERE id = ? AND owner_id = ?", (task_id, user["id"])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Task not found")
        conn.execute("UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE id = ?", (utc_now(), task_id))
    return {"task_id": task_id, "status": "cancelled"}


@v1_router.patch("/projects/{project_id}/rename")
def v1_rename_project(
    project_id: str, body: ProjectRenameReq, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    with db_session() as conn:
        res = conn.execute(
            "UPDATE projects SET name = ?, updated_at = ? WHERE id = ? AND owner_id = ?",
            (body.name.strip(), utc_now(), project_id, user["id"]),
        )
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="Project not found")
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    return dict(row)


@v1_router.post("/projects/{project_id}/duplicate", status_code=201)
def v1_duplicate_project(project_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    uid = user["id"]
    with db_session() as conn:
        src = conn.execute("SELECT * FROM projects WHERE id = ? AND owner_id = ?", (project_id, uid)).fetchone()
        if not src:
            raise HTTPException(status_code=404, detail="Project not found")
        new_id = str(uuid.uuid4())
        new_name = f"{src['name']}-copy-{new_id[:4]}"
        new_ws = project_workspace_dir(uid, new_id)
        src_ws = safe_resolve_workspace_path(uid, project_id, "")
        if src_ws.exists():
            shutil.copytree(src_ws, new_ws, dirs_exist_ok=True)
        now = utc_now()
        conn.execute(
            """
            INSERT INTO projects (id, owner_id, name, description, project_type, framework, status, workspace_path, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
            """,
            (new_id, uid, new_name, src["description"], src["project_type"], src["framework"], str(new_ws), now, now),
        )
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (new_id,)).fetchone()
    return dict(row)


@v1_router.delete("/files/{project_id}")
def v1_delete_file(project_id: str, path: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    target = safe_resolve_workspace_path(user["id"], project_id, path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    target.unlink()
    with db_session() as conn:
        conn.execute(
            "DELETE FROM artifacts WHERE owner_id = ? AND project_id = ? AND rel_path = ?",
            (user["id"], project_id, path),
        )
    return {"deleted": True}


@v1_router.get("/browser/sessions")
def v1_list_browser(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    return list_user_browser_sessions(user["id"])


@v1_router.post("/browser/sessions")
async def v1_start_browser(
    body: BrowserSessionReq, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    return await create_browser_session(user["id"], body.initial_url)


@v1_router.post("/browser/actions")
async def v1_browser_action(
    body: BrowserActionReq, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    return await perform_browser_action(
        user["id"], body.session_id, body.action, url=body.url, x=body.x, y=body.y, text=body.text, delta_y=body.delta_y
    )


@v1_router.delete("/browser/sessions/{session_id}")
async def v1_close_browser(session_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    return await close_browser_session(user["id"], session_id)


@v1_router.post("/code/execute")
async def v1_code_execute(
    body: CodeExecuteReq, request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    with db_session() as conn:
        proj = conn.execute(
            "SELECT id FROM projects WHERE id = ? AND owner_id = ?", (body.project_id, user["id"])
        ).fetchone()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    res = await run_in_docker_sandbox(user["id"], body.project_id, body.command)
    audit_log(user["id"], "code.execute", "project", body.project_id, "", {"command": body.command})
    return res


@v1_router.post("/research")
async def v1_research(body: ResearchReq, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    check_and_consume_quota(user["id"], 0)
    search_res = await tool_web_search(body.query, max_results=5)
    sources = search_res.get("results", [])
    snippets = "\n".join(f"- [{s['title']}]({s['url']}): {s['snippet']}" for s in sources)
    provider = NvidiaAIProvider()
    ai_resp = await provider.complete(
        [
            {
                "role": "user",
                "content": (
                    f"Synthesize a thorough, cited research brief in Markdown for:\n{body.query}\n\n"
                    f"Sources:\n{snippets or 'No web snippets returned.'}"
                ),
            }
        ],
        model=select_auto_model("research", body.query),
        max_tokens=2048,
    )
    check_and_consume_quota(user["id"], ai_resp.total_tokens)
    if body.project_id:
        tool_write_file(user["id"], body.project_id, "RESEARCH_BRIEF.md", ai_resp.content)
    return {
        "query": body.query,
        "summary": ai_resp.content,
        "sources": sources,
        "tokens_used": ai_resp.total_tokens,
    }


@v1_router.get("/automations")
def v1_list_automations(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM automations WHERE owner_id = ? ORDER BY created_at DESC", (user["id"],)
        ).fetchall()
    return [dict(r) for r in rows]


@v1_router.post("/automations", status_code=201)
def v1_create_automation(
    body: AutomationCreateReq, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    aid = str(uuid.uuid4())
    now = utc_now()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO automations (id, owner_id, project_id, name, prompt, schedule_cron, enabled, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (aid, user["id"], body.project_id, body.name.strip(), body.prompt.strip(), body.schedule_cron, now),
        )
        row = conn.execute("SELECT * FROM automations WHERE id = ?", (aid,)).fetchone()
    return dict(row)


@v1_router.post("/automations/{automation_id}/run")
async def v1_run_automation(
    automation_id: str, background_tasks: BackgroundTasks, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    uid = user["id"]
    with db_session() as conn:
        auto = conn.execute("SELECT * FROM automations WHERE id = ? AND owner_id = ?", (automation_id, uid)).fetchone()
        if not auto:
            raise HTTPException(status_code=404, detail="Automation not found")
        pid = auto["project_id"]
        if not pid:
            proj = conn.execute("SELECT id FROM projects WHERE owner_id = ? LIMIT 1", (uid,)).fetchone()
            if not proj:
                raise HTTPException(status_code=400, detail="Create a project before running automations")
            pid = proj["id"]
        tid = str(uuid.uuid4())
        now = utc_now()
        conn.execute(
            """
            INSERT INTO tasks (id, owner_id, project_id, mode, prompt, model, status, created_at, updated_at)
            VALUES (?, ?, ?, 'agent', ?, ?, 'queued', ?, ?)
            """,
            (tid, uid, pid, auto["prompt"], get_settings().NVIDIA_MODEL, now, now),
        )
        conn.execute(
            "UPDATE automations SET last_run_at = ?, last_status = 'queued' WHERE id = ?", (now, automation_id)
        )
    background_tasks.add_task(execute_task, tid, uid)
    return {"automation_id": automation_id, "task_id": tid, "status": "queued"}


@v1_router.delete("/automations/{automation_id}")
def v1_delete_automation(automation_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    with db_session() as conn:
        res = conn.execute("DELETE FROM automations WHERE id = ? AND owner_id = ?", (automation_id, user["id"]))
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="Automation not found")
    return {"deleted": True}


@v1_router.get("/integrations")
def v1_integrations(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    with db_session() as conn:
        gdrive = conn.execute("SELECT updated_at FROM google_tokens WHERE user_id = ?", (user["id"],)).fetchone()
    return [
        {"id": "nvidia", "name": "NVIDIA NIM API", "connected": NvidiaAIProvider().is_configured(), "scope": "Inference & Tool Calling"},
        {"id": "google_drive", "name": "Google Drive", "connected": bool(gdrive), "configured": is_google_configured(), "scope": "drive.file"},
        {"id": "telegram", "name": "Telegram Cloud Archive", "connected": is_telegram_configured(), "scope": "Bot API Archive"},
        {"id": "web_search", "name": "Web Search & Playwright", "connected": True, "scope": "Research & Cloud Browser"},
        {"id": "docker_sandbox", "name": "Docker Execution Sandbox", "connected": True, "scope": "neuro-sandbox:latest"},
    ]


@v1_router.get("/usage")
def v1_usage(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    uid = user["id"]
    with db_session() as conn:
        tasks = conn.execute("SELECT status, tokens_used, estimated_cost_usd FROM tasks WHERE owner_id = ?", (uid,)).fetchall()
        proj_count = conn.execute("SELECT COUNT(*) FROM projects WHERE owner_id = ?", (uid,)).fetchone()[0]
        art_stats = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM artifacts WHERE owner_id = ?", (uid,)
        ).fetchone()
        recent_files = [
            dict(r)
            for r in conn.execute(
                "SELECT id, project_id, filename, rel_path, size_bytes, created_at FROM artifacts WHERE owner_id = ? ORDER BY created_at DESC LIMIT 8",
                (uid,),
            ).fetchall()
        ]
    counts = {"completed": 0, "failed": 0, "active": 0}
    total_cost = 0.0
    for t in tasks:
        total_cost += float(t["estimated_cost_usd"] or 0.0)
        if t["status"] == "completed":
            counts["completed"] += 1
        elif t["status"] == "failed":
            counts["failed"] += 1
        elif t["status"] in ("queued", "planning", "running", "awaiting_approval"):
            counts["active"] += 1
    return {
        "tokens_used_today": user["tokens_used_today"],
        "token_quota_daily": user["token_quota_daily"],
        "total_cost_usd": round(total_cost, 6),
        "projects_count": proj_count,
        "tasks_total": len(tasks),
        "tasks_completed": counts["completed"],
        "tasks_failed": counts["failed"],
        "tasks_active": counts["active"],
        "artifacts_count": art_stats[0],
        "storage_bytes": art_stats[1],
        "recent_files": recent_files,
    }

from fastapi import Response
from .doc_generators import build_rich_docx, build_rich_pdf, build_rich_pptx, build_rich_xlsx

class ExportBundleReq(BaseModel):
    title: str = "NEURO Project"
    format: str = Field(pattern="^(pptx|pdf|docx|xlsx|zip|md|json)$")
    files: dict[str, str] = {}
    logs: list[str] = []

@v1_router.post("/export-bundle")
def v1_export_bundle(body: ExportBundleReq):
    import io, zipfile
    fmt = body.format.lower()
    safe_title = "".join(c if c.isalnum() or c in "-_ " else "-" for c in body.title).strip() or "neuro-project"
    summary_lines = [l for l in body.logs if l.strip()][-15:] or ["Generated by NEURO (HS AI Solutions)."]

    if fmt == "pptx":
        slides = [
            {"title": f"{safe_title} — Section {i}", "bullets": summary_lines[i-1:i+2] or [f"Deliverable insight {i}"]}
            for i in range(1, 10)
        ]
        data = build_rich_pptx(safe_title, "NEURO by HS AI Solutions", slides)
        mime = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    elif fmt == "pdf":
        secs = [
            {"heading": safe_title, "paragraphs": summary_lines, "table": [["File", "Size (chars)"]] + [[k, str(len(v))] for k, v in list(body.files.items())[:10]]}
        ]
        data = build_rich_pdf(safe_title, secs)
        mime = "application/pdf"
    elif fmt == "docx":
        secs = [
            {"heading": safe_title, "paragraphs": summary_lines, "table": [["File", "Size (chars)"]] + [[k, str(len(v))] for k, v in list(body.files.items())[:10]]}
        ]
        data = build_rich_docx(safe_title, secs)
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif fmt == "xlsx":
        budget = [["Compute", 100, 80], ["Storage", 50, 35]]
        tasks = [[f"T-{i+1}", l[:40], "NEURO", "Completed", 1] for i, l in enumerate(summary_lines[:10])]
        data = build_rich_xlsx(safe_title, budget, tasks)
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif fmt == "zip":
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, content in body.files.items():
                clean = name.lstrip("/").replace("..", "")
                if clean and not clean.startswith(".env"):
                    zf.writestr(clean, content)
            if "README.md" not in body.files:
                zf.writestr("README.md", f"# {safe_title}\n\n" + "\n".join(summary_lines))
        data = buf.getvalue()
        mime = "application/zip"
    elif fmt == "md":
        data = (f"# {safe_title}\n\n" + "\n\n".join(summary_lines)).encode("utf-8")
        mime = "text/markdown"
    else:
        data = json.dumps({"title": safe_title, "files": list(body.files.keys()), "logs": summary_lines}, indent=2).encode("utf-8")
        mime = "application/json"

    return Response(
        content=data,
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="{safe_title[:40]}.{fmt}"'},
    )

class StatelessRunReq(BaseModel):
    user_key: str = "guest"
    project_key: str = "default"
    command: str = Field(min_length=1, max_length=1000)
    files: dict[str, str] = {}

@v1_router.post("/worker/run")
async def v1_worker_run(body: StatelessRunReq) -> dict[str, Any]:
    uid = "".join(c for c in body.user_key if c.isalnum() or c in "-_")[:40] or "guest"
    pid = "".join(c for c in body.project_key if c.isalnum() or c in "-_")[:40] or "default"
    for fname, content in body.files.items():
        clean = fname.lstrip("/").replace("..", "")
        if clean and not clean.startswith(".env"):
            p = safe_resolve_workspace_path(uid, pid, clean)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
    return await run_in_docker_sandbox(uid, pid, body.command)

class StatelessBrowseReq(BaseModel):
    user_key: str = "guest"
    session_id: str | None = None
    action: str = "navigate"
    url: str | None = None
    x: int | None = None
    y: int | None = None
    text: str | None = None
    delta_y: int = 400

@v1_router.post("/worker/browse")
async def v1_worker_browse(body: StatelessBrowseReq) -> dict[str, Any]:
    uid = "".join(c for c in body.user_key if c.isalnum() or c in "-_")[:40] or "guest"
    if not body.session_id:
        return await create_browser_session(uid, body.url or "https://example.com")
    return await perform_browser_action(uid, body.session_id, body.action, url=body.url, x=body.x, y=body.y, text=body.text, delta_y=body.delta_y)

from fastapi import File, UploadFile
import io, zipfile

@v1_router.post("/projects/{project_id}/upload-zip")
async def v1_upload_zip(project_id: str, file: UploadFile = File(...), user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    with db_session() as conn:
        proj = conn.execute("SELECT id FROM projects WHERE id = ? AND owner_id = ?", (project_id, user["id"])).fetchone()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    raw = await file.read()
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="ZIP exceeds 20 MB limit")
    extracted = []
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = info.filename.lstrip("/")
            if ".." in rel.split("/") or rel.startswith(".env"):
                continue
            content = zf.read(info.filename).decode("utf-8", errors="replace")
            tool_write_file(user["id"], project_id, rel, content)
            extracted.append(rel)
    return {"extracted": extracted, "count": len(extracted)}

from fastapi.responses import FileResponse, StreamingResponse
from .agent_loop import run_autonomous_agent_stream

class AgentStreamReq(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    user_key: str = "guest"
    project_key: str = "default"
    mode: str = "agent"

@v1_router.post("/agent/execute-stream")
async def v1_agent_execute_stream(body: AgentStreamReq):
    return StreamingResponse(
        run_autonomous_agent_stream(
            prompt=body.prompt,
            user_key="".join(c for c in body.user_key if c.isalnum() or c in "-_")[:40] or "guest",
            project_key="".join(c for c in body.project_key if c.isalnum() or c in "-_")[:40] or "default",
            mode=body.mode,
        ),
        media_type="text/event-stream",
    )

@v1_router.get("/artifacts/download/{artifact_id}/{filename}")
def v1_download_published_artifact(artifact_id: str, filename: str):
    import mimetypes
    clean_id = "".join(c for c in artifact_id if c.isalnum() or c == "-")
    clean_name = Path(filename).name
    target = (get_settings().DATA_DIR / "published" / clean_id / clean_name).resolve()
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Published artifact not found")
    mime, _ = mimetypes.guess_type(clean_name)
    return FileResponse(path=target, filename=clean_name, media_type=mime or "application/octet-stream")


# ── Phase 2 & 4: Wide Research, Agent Skills, and Project Persistent Knowledge ──

class WideResearchReq(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=10)


@v1_router.post("/research/wide")
async def v1_wide_research(body: WideResearchReq, user: dict = Depends(get_current_user)):
    from .agent_loop import _exec_tool
    from .permissions import TaskPermissionContext
    ws_root = (get_settings().DATA_DIR / "workspaces" / str(user["id"]) / "wide-research").resolve()
    ws_root.mkdir(parents=True, exist_ok=True)
    perm = TaskPermissionContext(user_id=str(user["id"]), project_id="wide-research", task_id=uuid.uuid4().hex[:8], mode="agent")
    res, _ = await _exec_tool("research_wide", {"urls": body.urls}, str(user["id"]), "wide-research", ws_root, perm, {})
    return res


class SkillReq(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=400)
    instructions: str = Field(min_length=1, max_length=8000)


def _skills_file(user_id: str) -> Path:
    p = (get_settings().DATA_DIR / "skills" / f"{user_id}.json").resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


@v1_router.get("/skills")
def v1_list_skills(user: dict = Depends(get_current_user)):
    sf = _skills_file(str(user["id"]))
    if not sf.exists():
        return {"skills": []}
    return {"skills": json.loads(sf.read_text("utf-8"))}


@v1_router.post("/skills", status_code=201)
def v1_create_skill(body: SkillReq, user: dict = Depends(get_current_user)):
    sf = _skills_file(str(user["id"]))
    skills = json.loads(sf.read_text("utf-8")) if sf.exists() else []
    item = {"id": uuid.uuid4().hex[:10], "name": body.name, "description": body.description, "instructions": body.instructions}
    skills.append(item)
    sf.write_text(json.dumps(skills, indent=2), "utf-8")
    return item


@v1_router.delete("/skills/{skill_id}")
def v1_delete_skill(skill_id: str, user: dict = Depends(get_current_user)):
    sf = _skills_file(str(user["id"]))
    if not sf.exists():
        raise HTTPException(status_code=404, detail="Skill not found")
    skills = json.loads(sf.read_text("utf-8"))
    new_skills = [s for s in skills if s.get("id") != skill_id]
    if len(new_skills) == len(skills):
        raise HTTPException(status_code=404, detail="Skill not found")
    sf.write_text(json.dumps(new_skills, indent=2), "utf-8")
    return {"deleted": skill_id}


class KnowledgeReq(BaseModel):
    instructions: str = Field(default="", max_length=12000)
    notes: list[str] = Field(default_factory=list)


def _knowledge_file(user_id: str, project_id: str) -> Path:
    clean_pid = "".join(c for c in project_id if c.isalnum() or c in "-_")[:60] or "default"
    p = (get_settings().DATA_DIR / "knowledge" / str(user_id) / f"{clean_pid}.json").resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


@v1_router.get("/projects/{project_id}/knowledge")
def v1_get_knowledge(project_id: str, user: dict = Depends(get_current_user)):
    kf = _knowledge_file(str(user["id"]), project_id)
    if not kf.exists():
        return {"project_id": project_id, "instructions": "", "notes": []}
    return json.loads(kf.read_text("utf-8"))


@v1_router.post("/projects/{project_id}/knowledge")
def v1_save_knowledge(project_id: str, body: KnowledgeReq, user: dict = Depends(get_current_user)):
    kf = _knowledge_file(str(user["id"]), project_id)
    data = {"project_id": project_id, "instructions": body.instructions, "notes": body.notes[:50]}
    kf.write_text(json.dumps(data, indent=2), "utf-8")
    return data


# ── Phase 4: Custom Connectors & MCP Registry ──

class ConnectorReq(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: str = Field(default="mcp", pattern="^(mcp|rest|oauth)$")
    endpoint: str = Field(min_length=8, max_length=300)
    api_key: str = Field(default="", max_length=300)


def _connectors_file(user_id: str) -> Path:
    p = (get_settings().DATA_DIR / "connectors" / f"{user_id}.json").resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


@v1_router.get("/connectors")
def v1_list_connectors(user: dict = Depends(get_current_user)):
    cf = _connectors_file(str(user["id"]))
    items = json.loads(cf.read_text("utf-8")) if cf.exists() else []
    # Never return raw secrets
    return {
        "connectors": [
            {k: v for k, v in c.items() if k != "api_key"} | {"has_key": bool(c.get("api_key"))}
            for c in items
        ]
    }


@v1_router.post("/connectors", status_code=201)
def v1_add_connector(body: ConnectorReq, user: dict = Depends(get_current_user)):
    if not body.endpoint.startswith(("https://", "http://")):
        raise HTTPException(status_code=400, detail="Endpoint must start with http:// or https://")
    cf = _connectors_file(str(user["id"]))
    items = json.loads(cf.read_text("utf-8")) if cf.exists() else []
    entry = {
        "id": uuid.uuid4().hex[:10],
        "name": body.name,
        "kind": body.kind,
        "endpoint": body.endpoint,
        "api_key": body.api_key,
    }
    items.append(entry)
    cf.write_text(json.dumps(items, indent=2), "utf-8")
    return {k: v for k, v in entry.items() if k != "api_key"} | {"has_key": bool(body.api_key)}


@v1_router.delete("/connectors/{connector_id}")
def v1_delete_connector(connector_id: str, user: dict = Depends(get_current_user)):
    cf = _connectors_file(str(user["id"]))
    if not cf.exists():
        raise HTTPException(status_code=404, detail="Connector not found")
    items = json.loads(cf.read_text("utf-8"))
    kept = [c for c in items if c.get("id") != connector_id]
    if len(kept) == len(items):
        raise HTTPException(status_code=404, detail="Connector not found")
    cf.write_text(json.dumps(kept, indent=2), "utf-8")
    return {"deleted": connector_id}


from fastapi import Request
from fastapi.responses import Response
import httpx as _httpx


@v1_router.api_route("/preview/{port}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
@v1_router.api_route("/preview/{port}/{subpath:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def v1_preview_proxy(port: int, request: Request, subpath: str = ""):
    if port < 3001 or port > 65000 or port in {5432, 6379, 8000}:
        raise HTTPException(status_code=400, detail="Invalid application preview port")
    qs = f"?{request.url.query}" if request.url.query else ""
    target = f"http://127.0.0.1:{port}/{subpath}{qs}"
    body = await request.body()
    headers = {k: v for k, v in request.headers.items() if k.lower() not in {"host", "content-length", "connection"}}
    try:
        async with _httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.request(request.method, target, content=body or None, headers=headers)
        resp_headers = {k: v for k, v in resp.headers.items() if k.lower() not in {"content-encoding", "transfer-encoding", "connection"}}
        return Response(content=resp.content, status_code=resp.status_code, headers=resp_headers)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Preview app on port {port} unreachable: {exc}")


# ── My Computer: Local Companion Registration ──

class CompanionRegReq(BaseModel):
    endpoint: str = Field(min_length=8, max_length=250)
    token: str = Field(min_length=6, max_length=200)
    authorized_dirs: list[str] = Field(default_factory=list)


def _companion_file(user_id: str) -> Path:
    p = (get_settings().DATA_DIR / "companions" / f"{user_id}.json").resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


@v1_router.post("/companion/register")
def v1_register_companion(body: CompanionRegReq, user: dict = Depends(get_current_user)):
    if not body.endpoint.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Endpoint must start with http:// or https://")
    cf = _companion_file(str(user["id"]))
    data = {
        "endpoint": body.endpoint.rstrip("/"),
        "token": body.token,
        "authorized_dirs": body.authorized_dirs[:20],
        "updated_at": utc_now(),
    }
    cf.write_text(json.dumps(data, indent=2), "utf-8")
    return {"registered": True, "endpoint": data["endpoint"], "authorized_dirs": data["authorized_dirs"]}


@v1_router.get("/companion/status")
def v1_companion_status(user: dict = Depends(get_current_user)):
    cf = _companion_file(str(user["id"]))
    if not cf.exists():
        return {"registered": False, "authorized_dirs": []}
    data = json.loads(cf.read_text("utf-8"))
    return {"registered": True, "endpoint": data.get("endpoint"), "authorized_dirs": data.get("authorized_dirs", []), "updated_at": data.get("updated_at")}


# ── Unified UI Endpoints (Projects, Background Tasks, Artifacts, Permissions) ──

_ui_tasks: dict[str, dict[str, Any]] = {}
_ui_bg: dict[str, asyncio.Task] = {}


def _ui_tasks_file(user_key: str) -> Path:
    p = (get_settings().DATA_DIR / "ui_tasks" / f"{user_key}.json").resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _save_ui_task(t: dict[str, Any]) -> None:
    uk = t.get("owner", "guest")
    tf = _ui_tasks_file(uk)
    data = json.loads(tf.read_text("utf-8")) if tf.exists() else {}
    data[t["id"]] = t
    tf.write_text(json.dumps(data), "utf-8")


def _load_ui_tasks_for_user(user_key: str) -> dict[str, dict[str, Any]]:
    tf = _ui_tasks_file(user_key)
    if tf.exists():
        stored = json.loads(tf.read_text("utf-8"))
        for k, v in stored.items():
            _ui_tasks.setdefault(k, v)
    return {k: v for k, v in _ui_tasks.items() if v.get("owner") == user_key}


def _ui_projects_file(user_key: str) -> Path:
    p = (get_settings().DATA_DIR / "ui_projects" / f"{user_key}.json").resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _ui_settings_file(user_key: str) -> Path:
    p = (get_settings().DATA_DIR / "ui_settings" / f"{user_key}.json").resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


@v1_router.get("/ui/projects")
def v1_ui_list_projects(user_key: str = "guest"):
    pf = _ui_projects_file(user_key)
    return json.loads(pf.read_text("utf-8")) if pf.exists() else []


@v1_router.post("/ui/projects", status_code=201)
def v1_ui_create_project(body: dict[str, Any], user_key: str = "guest"):
    name = str(body.get("name", "")).strip()[:80]
    if not name:
        raise HTTPException(status_code=400, detail="Project name required")
    pf = _ui_projects_file(user_key)
    items = json.loads(pf.read_text("utf-8")) if pf.exists() else []
    entry = {"id": uuid.uuid4().hex[:10], "name": name, "status": "active"}
    items.insert(0, entry)
    pf.write_text(json.dumps(items, indent=2), "utf-8")
    return entry


async def _run_ui_task_bg(tid: str, user_key: str, project_key: str, prompt: str):
    t = _ui_tasks[tid]
    try:
        async for chunk in run_autonomous_agent_stream(prompt=prompt, user_key=user_key, project_key=project_key, mode="agent", task_id=tid):
            if t.get("status") == "cancelled":
                break
            if not chunk.startswith("data:"):
                continue
            ev = json.loads(chunk[5:].strip())
            etype = ev.get("type")
            t["heartbeat_at"] = utc_now()
            if etype == "status":
                st = str(ev.get("status", "")).lower()
                t["status"] = "completed" if st == "completed" else ("failed" if st == "failed" else "running")
                if st == "planning":
                    t["progress"] = 15
                elif st == "running":
                    t["progress"] = max(t.get("progress", 20), 25)
                elif st == "completed":
                    t["progress"] = 100
            elif etype == "message":
                txt = str(ev.get("text", ""))
                if txt.startswith("[Step"):
                    t["events"].append({"type": "tool", "summary": txt, "at": utc_now()})
                    t["progress"] = min(90, t.get("progress", 25) + 10)
                else:
                    t["messages"].append({"role": "assistant", "text": txt})
            elif etype == "file":
                fname = str(ev.get("name", ""))
                fcontent = str(ev.get("content", ""))
                t.setdefault("files", {})[fname] = fcontent
                t["events"].append({"type": "file", "summary": f"Created {fname} ({len(fcontent)} chars)", "at": utc_now()})
                furl = f"/api/tasks/{tid}/file/{fname}"
                if not any(a.get("name") == fname for a in t["artifacts"]):
                    t["artifacts"].append({"name": fname, "url": furl})
                if fname.endswith("index.html") and not t.get("previewUrl"):
                    t["previewUrl"] = f"/api/tasks/{tid}/preview/"
            elif etype == "artifact":
                art = ev.get("artifact") or {}
                aname = art.get("filename", "file")
                t["artifacts"] = [a for a in t["artifacts"] if a.get("name") != aname]
                t["artifacts"].append({"name": aname, "url": art.get("download_url", "")})
            elif etype == "preview_url":
                t["previewUrl"] = ev.get("url", "")
            elif etype == "screenshot":
                t["screenshotUrl"] = ev.get("url", "")
            _save_ui_task(t)
        if t.get("status") == "running":
            t["status"] = "completed"
            t["progress"] = 100
        _save_ui_task(t)
    except asyncio.CancelledError:
        t["status"] = "cancelled"
        _save_ui_task(t)
    except Exception as exc:
        t["status"] = "failed"
        t["messages"].append({"role": "assistant", "text": f"Error: {exc}"})
        _save_ui_task(t)


@v1_router.get("/ui/tasks")
def v1_ui_list_tasks(user_key: str = "guest"):
    user_tasks = _load_ui_tasks_for_user(user_key)
    rows = [
        {"id": t["id"], "title": t["title"], "project": t["project"], "status": t["status"]}
        for t in user_tasks.values()
    ]
    return list(reversed(rows))


@v1_router.post("/ui/tasks", status_code=201)
async def v1_ui_create_task(body: dict[str, Any], user_key: str = "guest"):
    prompt = str(body.get("prompt", "")).strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Prompt required")
    proj = str(body.get("project") or "default").strip() or "default"
    tid = uuid.uuid4().hex[:12]
    _ui_tasks[tid] = {
        "id": tid,
        "owner": user_key,
        "title": prompt[:72],
        "project": proj,
        "status": "running",
        "progress": 5,
        "messages": [{"role": "user", "text": prompt}],
        "events": [],
        "artifacts": [],
        "screenshotUrl": "",
        "previewUrl": "",
    }
    _ui_bg[tid] = asyncio.create_task(_run_ui_task_bg(tid, user_key, proj, prompt))
    return {"id": tid, "title": _ui_tasks[tid]["title"], "status": "running"}


@v1_router.get("/ui/tasks/{task_id}")
def v1_ui_get_task(task_id: str, user_key: str = "guest"):
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")
    if str(t.get("previewUrl", "")).endswith("/preview"):
        t["previewUrl"] = t["previewUrl"] + "/"
    return t


@v1_router.get("/ui/tasks/{task_id}/preview-info")
def v1_ui_preview_info(task_id: str, user_key: str = "guest"):
    from .preview_manager import detect_framework, preview_manager
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")
    ws_root = (get_settings().WORKSPACES_DIR / user_key / t.get("project", "default")).resolve()
    return {"detection": detect_framework(ws_root), "server": preview_manager.status(task_id)}


@v1_router.post("/ui/tasks/{task_id}/preview-start")
def v1_ui_preview_start(task_id: str, user_key: str = "guest"):
    from .preview_manager import preview_manager
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")
    ws_root = (get_settings().WORKSPACES_DIR / user_key / t.get("project", "default")).resolve()
    res = preview_manager.start(task_id, ws_root)
    if res.get("preview_url"):
        t["previewUrl"] = res["preview_url"]
        _save_ui_task(t)
    return res


@v1_router.post("/ui/tasks/{task_id}/preview-stop")
def v1_ui_preview_stop(task_id: str, user_key: str = "guest"):
    from .preview_manager import preview_manager
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")
    return preview_manager.stop(task_id)


class OrchestrateReq(BaseModel):
    subtasks: list[dict[str, Any]] = Field(min_length=1, max_length=8)
    max_concurrency: int = Field(default=4, ge=1, le=8)


@v1_router.post("/orchestrate")
async def v1_orchestrate(body: OrchestrateReq, user: dict = Depends(get_current_user)):
    from .orchestrator import run_parallel_orchestration
    return await run_parallel_orchestration(body.subtasks, max_concurrency=body.max_concurrency)


# ── NEURO Test Center & Verification Endpoints ──

@v1_router.get("/test-center/suites")
def v1_tc_suites():
    from .test_center import SUITES, load_results
    results = load_results()
    return {
        "suites": [
            {**s, "result": results.get(s["id"])}
            for s in SUITES
        ]
    }


@v1_router.post("/test-center/run/{suite_id}")
async def v1_tc_run(suite_id: str):
    from .test_center import run_all_suites, run_suite
    if suite_id == "all":
        return {"results": await run_all_suites()}
    try:
        return {"result": await run_suite(suite_id)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@v1_router.get("/test-center/report")
def v1_tc_report():
    from .test_center import generate_markdown_report
    md = generate_markdown_report()
    return Response(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="neuro-verification-report.md"'},
    )


@v1_router.get("/ui/tasks/{task_id}/screenshot")
def v1_ui_task_screenshot(task_id: str, user_key: str = "guest"):
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")
    shot_path = (get_settings().DATA_DIR / "ui_screenshots" / f"{task_id}.png").resolve()
    if not shot_path.exists():
        raise HTTPException(status_code=404, detail="Screenshot not captured yet")
    return FileResponse(path=shot_path, media_type="image/png")


@v1_router.get("/ui/tasks/{task_id}/file/{file_path:path}")
def v1_ui_task_file(task_id: str, file_path: str, user_key: str = "guest"):
    import mimetypes
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")
    content = (t.get("files") or {}).get(file_path)
    if content is None:
        ws_root = (get_settings().WORKSPACES_DIR / user_key / t.get("project", "default")).resolve()
        target = (ws_root / file_path.lstrip("/\\")).resolve()
        if ws_root not in target.parents or not target.exists():
            raise HTTPException(status_code=404, detail="File not found")
        mime, _ = mimetypes.guess_type(target.name)
        return FileResponse(path=target, media_type=mime or "application/octet-stream", filename=target.name)
    mime, _ = mimetypes.guess_type(file_path)
    return Response(content=content, media_type=mime or "text/plain; charset=utf-8")


@v1_router.get("/ui/tasks/{task_id}/export-zip")
def v1_ui_task_export_zip(task_id: str, user_key: str = "guest"):
    import io, zipfile
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")
    skip_dirs = {".venv", "node_modules", "__pycache__", ".git", ".next", ".cache"}
    added: set[str] = set()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        ws_root = (get_settings().WORKSPACES_DIR / user_key / t.get("project", "default")).resolve()
        if ws_root.exists():
            for p in sorted(ws_root.rglob("*")):
                if not p.is_file():
                    continue
                rel_parts = p.relative_to(ws_root).parts
                if any(part in skip_dirs for part in rel_parts) or p.name.startswith(".proc_"):
                    continue
                arc = "/".join(rel_parts)
                zf.write(p, arcname=arc)
                added.add(arc)
        for fname, fcontent in (t.get("files") or {}).items():
            clean = fname.lstrip("/\\")
            if clean and clean not in added:
                zf.writestr(clean, fcontent)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="neuro-{task_id}.zip"'},
    )


@v1_router.get("/ui/tasks/{task_id}/artifact-html/{filename}")
def v1_ui_artifact_html_preview(task_id: str, filename: str, user_key: str = "guest"):
    import html as _h
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")
    clean_name = Path(filename).name
    target: Path | None = None
    for a in t.get("artifacts") or []:
        if Path(a.get("name", "")).name == clean_name and "/api/artifacts/" in str(a.get("url", "")):
            parts = str(a["url"]).strip("/").split("/")
            if len(parts) >= 4:
                aid = "".join(c for c in parts[2] if c.isalnum() or c == "-")
                cand = (get_settings().DATA_DIR / "published" / aid / clean_name).resolve()
                if cand.exists():
                    target = cand
                    break
    if not target:
        ws_root = (get_settings().WORKSPACES_DIR / user_key / t.get("project", "default")).resolve()
        for p in ws_root.rglob(clean_name):
            if p.is_file():
                target = p
                break
    if not target or not target.exists():
        raise HTTPException(status_code=404, detail="Artifact not found for preview")

    ext = target.suffix.lower()
    if ext == ".pptx":
        from pptx import Presentation
        prs = Presentation(str(target))
        slides_html = []
        for idx, slide in enumerate(prs.slides, 1):
            items = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    txt = _h.escape(shape.text_frame.text.strip())
                    if txt:
                        items.append(f"<p>{txt.replace(chr(10), '<br>')}</p>")
            slides_html.append(
                f'<section class="slide"><h3>Slide {idx}</h3>' + "".join(items or ["<p>(visual slide)</p>"]) + "</section>"
            )
        doc = (
            "<!doctype html><html><head><meta charset='utf-8'><style>"
            "body{font:15px/1.6 system-ui;margin:0;padding:18px;background:#141418;color:#ececf1}"
            ".slide{background:#1f1f26;border:1px solid #35353b;border-radius:12px;padding:24px;margin-bottom:16px}"
            "h3{margin:0 0 12px;color:#8b7cff}</style></head><body>"
            + f"<h2>{_h.escape(clean_name)} ({len(slides_html)} slides)</h2>"
            + "".join(slides_html)
            + "</body></html>"
        )
        return Response(content=doc, media_type="text/html")

    if ext == ".docx":
        from docx import Document
        d = Document(str(target))
        body = "".join(f"<p>{_h.escape(p.text)}</p>" for p in d.paragraphs if p.text.strip())
        doc = (
            "<!doctype html><html><head><meta charset='utf-8'><style>"
            "body{font:15px/1.65 system-ui;margin:0;padding:24px;background:#141418;color:#ececf1}</style></head><body>"
            + f"<h2>{_h.escape(clean_name)}</h2>{body}</body></html>"
        )
        return Response(content=doc, media_type="text/html")

    if ext == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(str(target), data_only=True)
        out = []
        for sname in wb.sheetnames[:5]:
            ws = wb[sname]
            rows = []
            for row in ws.iter_rows(values_only=True, max_row=50):
                cells = "".join(f"<td>{_h.escape(str(c if c is not None else ''))}</td>" for c in row)
                rows.append(f"<tr>{cells}</tr>")
            out.append(f"<h3>{_h.escape(sname)}</h3><table>{''.join(rows)}</table>")
        doc = (
            "<!doctype html><html><head><meta charset='utf-8'><style>"
            "body{font:13px/1.5 system-ui;margin:0;padding:18px;background:#141418;color:#ececf1}"
            "table{border-collapse:collapse;width:100%;margin-bottom:20px}td{border:1px solid #35353b;padding:6px 8px}</style></head><body>"
            + f"<h2>{_h.escape(clean_name)}</h2>{''.join(out)}</body></html>"
        )
        return Response(content=doc, media_type="text/html")

    raise HTTPException(status_code=400, detail=f"Preview not supported for {ext}")


@v1_router.api_route("/ui/tasks/{task_id}/preview", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
@v1_router.api_route("/ui/tasks/{task_id}/preview/{subpath:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def v1_ui_preview_task_html(task_id: str, request: Request, subpath: str = "", user_key: str = "guest"):
    import mimetypes
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")

    # 1. If the task already has a live port (/api/preview/{port}/), reverse-proxy directly to it
    prev_url = str(t.get("previewUrl", ""))
    if prev_url.startswith("/api/preview/"):
        try:
            port = int(prev_url.split("/")[3])
            qs = f"?{request.url.query}" if request.url.query else ""
            target_url = f"http://127.0.0.1:{port}/{subpath}{qs}"
            body = await request.body()
            hdrs = {k: v for k, v in request.headers.items() if k.lower() not in {"host", "content-length", "connection"}}
            async with _httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.request(request.method, target_url, content=body or None, headers=hdrs)
            rh = {k: v for k, v in resp.headers.items() if k.lower() not in {"content-encoding", "transfer-encoding", "connection"}}
            return Response(content=resp.content, status_code=resp.status_code, headers=rh)
        except Exception:
            pass

    # 2. Detect framework via PreviewManager — NEVER silently fall back to raw HTML for framework apps
    from .preview_manager import detect_framework, preview_manager
    ws_root = (get_settings().WORKSPACES_DIR / user_key / t.get("project", "default")).resolve()
    files = t.get("files") or {}

    pm_st = preview_manager.status(task_id)
    if pm_st and pm_st.get("running"):
        port = int(pm_st["port"])
        qs = f"?{request.url.query}" if request.url.query else ""
        target_url = f"http://127.0.0.1:{port}/{subpath}{qs}"
        body = await request.body()
        hdrs = {k: v for k, v in request.headers.items() if k.lower() not in {"host", "content-length", "connection"}}
        async with _httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.request(request.method, target_url, content=body or None, headers=hdrs)
        rh = {k: v for k, v in resp.headers.items() if k.lower() not in {"content-encoding", "transfer-encoding", "connection"}}
        return Response(content=resp.content, status_code=resp.status_code, headers=rh)

    det = detect_framework(ws_root)
    if not det.get("is_static") and det["framework"] in ("nextjs", "angular", "vue", "react_vite"):
        raise HTTPException(
            status_code=503,
            detail=f"Framework app ({det['framework']} / {det['adapter']}) requires running its dev server via POST /api/v1/ui/tasks/{task_id}/preview-start — refusing static HTML fallback.",
        )

    # Detect the directory containing index.html (e.g. "frontend/" or "")
    index_key = next((k for k in files if k.endswith("index.html")), None)
    if not index_key and ws_root.exists():
        found = next(ws_root.rglob("index.html"), None)
        if found:
            index_key = str(found.relative_to(ws_root)).replace("\\", "/")
    base_prefix = index_key.rsplit("/", 1)[0] + "/" if index_key and "/" in index_key else ""

    rel = subpath.lstrip("/\\")
    if not rel:
        rel = index_key or "index.html"
    elif base_prefix and not rel.startswith(base_prefix):
        cand_key = base_prefix + rel
        if cand_key in files or (ws_root / cand_key).exists():
            rel = cand_key

    def _with_base(html_str: str) -> str:
        import re
        prefix = f"/api/tasks/{task_id}/preview/"
        # Rewrite root-absolute asset URLs (href="/styles.css", src="/app.js") while leaving //cdn... and /api/tasks/... intact
        html_str = re.sub(
            r'((?:href|src)=["\'])/(?!/)((?!api/tasks/)[^"\']*)',
            rf'\1{prefix}\2',
            html_str,
            flags=re.IGNORECASE,
        )
        if "<base " not in html_str.lower():
            base_tag = f'<base href="{prefix}">'
            if "<head>" in html_str:
                html_str = html_str.replace("<head>", f"<head>{base_tag}", 1)
            elif "<head " in html_str.lower():
                html_str = re.sub(r"(<head[^>]*>)", rf"\1{base_tag}", html_str, count=1, flags=re.IGNORECASE)
            else:
                html_str = base_tag + html_str
        return html_str

    def _rewrite_js(js_str: str) -> str:
        prefix = f"/api/tasks/{task_id}/preview/api/"
        return js_str.replace("'/api/", f"'{prefix}").replace('"/api/', f'"{prefix}').replace("`/api/", f"`{prefix}")

    # Serve from disk first (for binary assets like PNG/SVG/fonts), then tracked files dict
    disk_p = (ws_root / rel).resolve()
    if ws_root in disk_p.parents and disk_p.exists() and disk_p.is_file():
        mime, _ = mimetypes.guess_type(disk_p.name)
        if disk_p.suffix.lower() == ".html":
            return Response(content=_with_base(disk_p.read_text("utf-8", errors="replace")), media_type="text/html; charset=utf-8")
        if disk_p.suffix.lower() == ".js":
            return Response(content=_rewrite_js(disk_p.read_text("utf-8", errors="replace")), media_type="application/javascript; charset=utf-8")
        return FileResponse(path=disk_p, media_type=mime or "application/octet-stream")
    if rel in files:
        mime, _ = mimetypes.guess_type(rel)
        if rel.lower().endswith(".html"):
            return Response(content=_with_base(files[rel]), media_type="text/html; charset=utf-8")
        if rel.lower().endswith(".js"):
            return Response(content=_rewrite_js(files[rel]), media_type="application/javascript; charset=utf-8")
        return Response(content=files[rel], media_type=mime or "text/plain; charset=utf-8")
    raise HTTPException(status_code=404, detail=f"Preview asset not found: {rel}")


@v1_router.post("/ui/tasks/{task_id}/messages")
async def v1_ui_followup(task_id: str, body: dict[str, Any], user_key: str = "guest"):
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")
    txt = str(body.get("text", "")).strip()
    if not txt:
        raise HTTPException(status_code=400, detail="Message text required")
    t.setdefault("messages", []).append({"role": "user", "text": txt})
    t["status"] = "running"
    t["progress"] = 15
    _save_ui_task(t)
    existing_files = ", ".join(list((t.get("files") or {}).keys())[:25]) or "none yet"
    recent_ctx = "\n".join(f"{m.get('role')}: {str(m.get('text',''))[:200]}" for m in (t.get("messages") or [])[-6:])
    followup_prompt = (
        f"[FOLLOW-UP IN EXISTING WORKSPACE `{t['project']}`]\n"
        f"Existing files: {existing_files}\n"
        f"Recent conversation:\n{recent_ctx}\n\n"
        f"Follow-up instruction (modify existing project files rather than rewriting everything unnecessarily): {txt}"
    )
    old_bg = _ui_bg.get(task_id)
    if old_bg and not old_bg.done():
        old_bg.cancel()
    _ui_bg[task_id] = asyncio.create_task(_run_ui_task_bg(task_id, user_key, t["project"], followup_prompt))
    return {"ok": True, "status": "running"}


@v1_router.post("/ui/tasks/{task_id}/cancel")
def v1_ui_cancel_task(task_id: str, user_key: str = "guest"):
    _load_ui_tasks_for_user(user_key)
    t = _ui_tasks.get(task_id)
    if not t or t.get("owner") != user_key:
        raise HTTPException(status_code=404, detail="Task not found")
    t["status"] = "cancelled"
    _save_ui_task(t)
    bg = _ui_bg.get(task_id)
    if bg and not bg.done():
        bg.cancel()
    return {"status": "cancelled"}


@v1_router.get("/ui/artifacts")
def v1_ui_list_artifacts(user_key: str = "guest"):
    out = []
    for t in _ui_tasks.values():
        if t.get("owner") == user_key:
            out.extend(t.get("artifacts", []))
    return out


@v1_router.get("/ui/settings")
def v1_ui_get_settings(user_key: str = "guest"):
    sf = _ui_settings_file(user_key)
    default_perms = {
        "READ_FILES": True,
        "WRITE_PROJECT_FILES": True,
        "EXECUTE_COMMANDS": True,
        "BROWSER_NAVIGATION": True,
        "INSTALL_DEPENDENCIES": True,
    }
    perms = json.loads(sf.read_text("utf-8")) if sf.exists() else default_perms
    return {"name": "NEURO User", "email": f"{user_key}@hs-ai-solutions", "permissions": perms}


@v1_router.put("/ui/settings")
def v1_ui_update_settings(body: dict[str, Any], user_key: str = "guest"):
    sf = _ui_settings_file(user_key)
    cur = v1_ui_get_settings(user_key)["permissions"]
    cur.update({str(k): bool(v) for k, v in (body.get("permissions") or {}).items()})
    sf.write_text(json.dumps(cur, indent=2), "utf-8")
    return {"permissions": cur}
