from __future__ import annotations

import asyncio
import json
import mimetypes
import shutil
import sqlite3
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, EmailStr, Field

from .ai_provider import NVIDIA_MODEL_CATALOG, NvidiaAIProvider, select_auto_model
from .auth import (
    enable_totp_for_user,
    get_current_user,
    login_user,
    register_user,
    revoke_session,
    rotate_refresh_token,
    setup_totp_for_user,
    verify_user_email,
)
from .config import get_settings
from .db import db_session, init_db, utc_now
from .export_center import generate_export
from .security import audit_log, check_rate_limit, get_client_ip, project_workspace_dir, safe_resolve_workspace_path
from .storage_gdrive import (
    build_google_auth_url,
    disconnect_gdrive,
    exchange_google_code,
    is_google_configured,
    upload_file_to_gdrive,
)
from .storage_telegram import download_from_telegram, is_telegram_configured, upload_file_to_telegram
from .tools import tool_list_files, tool_read_file, tool_write_file
from .v1_router import v1_router
from .workers import execute_task


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="NEURO by HS AI Solutions", version="1.0.0", lifespan=lifespan)

settings = get_settings()
app.include_router(v1_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Idempotency-Key"],
)


# ── Schemas ──────────────────────────────────────────────────────────────────
class RegisterReq(BaseModel):
    email: EmailStr
    name: str | None = Field(default=None, max_length=80)
    password: str = Field(min_length=8, max_length=128)


class VerifyReq(BaseModel):
    token: str = Field(min_length=10)


class LoginReq(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    totp_code: str | None = None


class RefreshReq(BaseModel):
    refresh_token: str = Field(min_length=10)


class TotpVerifyReq(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class ProjectCreateReq(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    project_type: str = Field(default="agent", pattern="^(agent|app|fullstack)$")
    framework: str = Field(default="nextjs", max_length=40)


class FileWriteReq(BaseModel):
    rel_path: str = Field(min_length=1, max_length=255)
    content: str = Field(max_length=500000)


class TaskCreateReq(BaseModel):
    project_id: str
    mode: str = Field(default="agent", pattern="^(agent|build|fullstack)$")
    prompt: str = Field(min_length=2, max_length=8000)
    model: str | None = None
    idempotency_key: str | None = Field(default=None, max_length=100)


class MemoryCreateReq(BaseModel):
    project_id: str | None = None
    memory_type: str = Field(default="knowledge", pattern="^(preference|project_context|knowledge|artifact_summary)$")
    key: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=10000)


class ExportReq(BaseModel):
    format: str = Field(pattern="^(zip|pdf|docx|pptx|xlsx|csv|json|md|html)$")


class TelegramUploadReq(BaseModel):
    project_id: str
    export_id: str | None = None
    rel_path: str | None = None


class GDriveUploadReq(BaseModel):
    project_id: str
    export_id: str


# ── Health & System ──────────────────────────────────────────────────────────
@app.get("/health")
def root_health() -> dict[str, Any]:
    return health()


@app.get("/api/health")
def health() -> dict[str, Any]:
    s = get_settings()
    with db_session() as conn:
        conn.execute("SELECT 1").fetchone()
    disk = shutil.disk_usage(s.DATA_DIR)
    return {
        "status": "ok",
        "service": "neuro-backend",
        "version": "1.0.0",
        "nvidia_configured": NvidiaAIProvider().is_configured(),
        "default_model": s.NVIDIA_MODEL,
        "telegram_configured": is_telegram_configured(),
        "google_drive_configured": is_google_configured(),
        "disk_free_gb": round(disk.free / (1024**3), 2),
    }


@app.get("/api/models")
def list_models(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    s = get_settings()
    return {
        "nvidia_configured": NvidiaAIProvider().is_configured(),
        "default_model": s.NVIDIA_MODEL,
        "models": NVIDIA_MODEL_CATALOG,
    }


# ── Auth & Account ───────────────────────────────────────────────────────────
@app.post("/api/auth/register", status_code=201)
def api_register(body: RegisterReq, request: Request) -> dict[str, Any]:
    return register_user(body.email, (body.name or body.email.split("@")[0]), body.password, request)


@app.post("/api/auth/verify")
def api_verify(body: VerifyReq, request: Request) -> dict[str, Any]:
    return verify_user_email(body.token, request)


@app.post("/api/auth/login")
def api_login(body: LoginReq, request: Request, response: Response) -> dict[str, Any]:
    res = login_user(body.email, body.password, body.totp_code, request)
    response.set_cookie(
        key="neuro_access_token",
        value=res["access_token"],
        httponly=True,
        samesite="lax",
        secure=settings.ENV == "production",
        max_age=settings.ACCESS_TOKEN_TTL_MIN * 60,
    )
    return res


@app.post("/api/auth/refresh")
def api_refresh(body: RefreshReq, request: Request, response: Response) -> dict[str, Any]:
    res = rotate_refresh_token(body.refresh_token, request)
    response.set_cookie(
        key="neuro_access_token",
        value=res["access_token"],
        httponly=True,
        samesite="lax",
        secure=settings.ENV == "production",
        max_age=settings.ACCESS_TOKEN_TTL_MIN * 60,
    )
    return res


@app.post("/api/auth/logout")
def api_logout(request: Request, response: Response, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    revoke_session(user["id"], user["session_id"], request)
    response.delete_cookie("neuro_access_token")
    return {"logged_out": True}


@app.get("/api/auth/me")
def api_me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    with db_session() as conn:
        gdrive = conn.execute("SELECT connected_email, updated_at FROM google_tokens WHERE user_id = ?", (user["id"],)).fetchone()
    return {
        **user,
        "google_drive_connected": bool(gdrive),
        "nvidia_configured": NvidiaAIProvider().is_configured(),
        "telegram_configured": is_telegram_configured(),
    }


@app.post("/api/auth/2fa/setup")
def api_2fa_setup(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, str]:
    return setup_totp_for_user(user["id"], user["email"])


@app.post("/api/auth/2fa/enable")
def api_2fa_enable(body: TotpVerifyReq, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    return {"totp_enabled": enable_totp_for_user(user["id"], body.code)}


@app.get("/api/auth/export")
def api_export_my_data(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    uid = user["id"]
    with db_session() as conn:
        projects = [dict(r) for r in conn.execute("SELECT * FROM projects WHERE owner_id = ?", (uid,)).fetchall()]
        tasks = [dict(r) for r in conn.execute("SELECT * FROM tasks WHERE owner_id = ?", (uid,)).fetchall()]
        memories = [dict(r) for r in conn.execute("SELECT * FROM memories WHERE owner_id = ?", (uid,)).fetchall()]
    return {"user": user, "projects": projects, "tasks": tasks, "memories": memories}


@app.delete("/api/auth/account")
def api_delete_account(request: Request, response: Response, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    uid = user["id"]
    audit_log(uid, "user.delete", "user", uid, get_client_ip(request))
    with db_session() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (uid,))
    ws = get_settings().WORKSPACES_DIR / uid
    if ws.exists():
        shutil.rmtree(ws, ignore_errors=True)
    response.delete_cookie("neuro_access_token")
    return {"deleted": True}


# ── Projects & Files ─────────────────────────────────────────────────────────
@app.get("/api/projects")
def list_projects(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM projects WHERE owner_id = ? ORDER BY updated_at DESC",
            (user["id"],),
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/projects", status_code=201)
def create_project(body: ProjectCreateReq, request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    uid = user["id"]
    pid = str(uuid.uuid4())
    now = utc_now()
    ws = project_workspace_dir(uid, pid)
    try:
        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO projects (id, owner_id, name, description, project_type, framework, status, workspace_path, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
                """,
                (pid, uid, body.name.strip(), body.description.strip(), body.project_type, body.framework, str(ws), now, now),
            )
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="You already have a project with this name")
    audit_log(uid, "project.create", "project", pid, get_client_ip(request), {"name": body.name})
    return dict(row)


def _require_project(owner_id: str, project_id: str) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ? AND owner_id = ?", (project_id, owner_id)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    return dict(row)


@app.get("/api/projects/{project_id}")
def get_project(project_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    proj = _require_project(user["id"], project_id)
    files = tool_list_files(user["id"], project_id)
    with db_session() as conn:
        tasks = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM tasks WHERE project_id = ? AND owner_id = ? ORDER BY created_at DESC",
                (project_id, user["id"]),
            ).fetchall()
        ]
    return {**proj, "files": files, "tasks": tasks}


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: str, request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    proj = _require_project(user["id"], project_id)
    with db_session() as conn:
        conn.execute("DELETE FROM projects WHERE id = ? AND owner_id = ?", (project_id, user["id"]))
    ws = Path(proj["workspace_path"])
    if ws.exists():
        shutil.rmtree(ws, ignore_errors=True)
    audit_log(user["id"], "project.delete", "project", project_id, get_client_ip(request))
    return {"deleted": True}


@app.get("/api/projects/{project_id}/files")
def list_project_files(project_id: str, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    _require_project(user["id"], project_id)
    return tool_list_files(user["id"], project_id)


@app.get("/api/projects/{project_id}/file")
def read_project_file(project_id: str, path: str = Query(...), user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    _require_project(user["id"], project_id)
    return tool_read_file(user["id"], project_id, path)


@app.put("/api/projects/{project_id}/file")
def write_project_file(project_id: str, body: FileWriteReq, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    _require_project(user["id"], project_id)
    return tool_write_file(user["id"], project_id, body.rel_path, body.content)


@app.get("/api/projects/{project_id}/preview/{file_path:path}")
def preview_project_file(project_id: str, file_path: str = "index.html", user: dict[str, Any] = Depends(get_current_user)):
    _require_project(user["id"], project_id)
    rel = file_path or "index.html"
    target = safe_resolve_workspace_path(user["id"], project_id, rel)
    if not target.exists() or not target.is_file():
        # Try src/index.html or public/index.html fallback
        for alt in (f"src/{rel}", f"public/{rel}", "index.html"):
            cand = safe_resolve_workspace_path(user["id"], project_id, alt)
            if cand.exists() and cand.is_file():
                target = cand
                break
        else:
            raise HTTPException(status_code=404, detail="Preview file not found")
    mime, _ = mimetypes.guess_type(target.name)
    return FileResponse(path=target, media_type=mime or "text/html")


# ── Autonomous Tasks ─────────────────────────────────────────────────────────
@app.get("/api/tasks")
def list_tasks(project_id: str | None = None, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    with db_session() as conn:
        if project_id:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE owner_id = ? AND project_id = ? ORDER BY created_at DESC",
                (user["id"], project_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE owner_id = ? ORDER BY created_at DESC LIMIT 50",
                (user["id"],),
            ).fetchall()
    return [dict(r) for r in rows]



@app.post("/api/approvals/{approval_id}")
async def ui_approval(approval_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    return {"approval_id": approval_id, "approved": bool(body.get("approved", True))}


async def _ui_sse_task(request: Request):
    form = await request.form()
    raw_task = form.get("task")
    if not raw_task:
        raise HTTPException(status_code=400, detail="Missing task payload")
    payload = json.loads(raw_task)
    prompt = str(payload.get("prompt", "")).strip()
    mode = str(payload.get("mode", "Plan first"))
    level = str(payload.get("level", "Balanced"))
    existing_files = payload.get("files") or {}

    async def gen():
        def sse(obj: dict[str, Any]) -> str:
            return f"data: {json.dumps(obj)}\n\n"

        yield sse({"type": "status", "status": "Planning"})
        provider = NvidiaAIProvider()
        if not provider.is_configured():
            yield sse({"type": "status", "status": "Failed"})
            yield sse({"type": "message", "text": "AI engine is not configured on the server."})
            return

        routed_mode = "build" if mode == "Build" else ("agent" if mode == "Research" else "chat")
        if level == "Fast":
            routed_mode = "chat"
        model = select_auto_model(routed_mode, prompt)

        try:
            if mode == "Research":
                from .tools import tool_web_search
                yield sse({"type": "message", "text": "Searching web sources..."})
                sr = await tool_web_search(prompt, max_results=5)
                sources = sr.get("results", [])
                snippets = "\n".join(f"- [{s['title']}]({s['url']}): {s['snippet']}" for s in sources)
                resp = await provider.complete(
                    [{"role": "user", "content": f"Research and synthesize a cited report for:\n{prompt}\n\nSources:\n{snippets}"}],
                    model=model,
                    max_tokens=2048,
                )
                yield sse({"type": "message", "text": resp.content})
                yield sse({"type": "file", "name": "report.md", "content": resp.content})
            elif mode == "Build":
                yield sse({"type": "status", "status": "Running"})
                yield sse({"type": "message", "text": "Generating application code..."})
                resp = await provider.complete(
                    [{
                        "role": "user",
                        "content": (
                            "Generate a complete, clean, single-file responsive HTML+CSS+JS application for this request. "
                            "Return ONLY the raw HTML starting with <!doctype html> (no markdown fences).\n\n"
                            f"Existing index.html length: {len(str(existing_files.get('index.html', '')))}\n"
                            f"Request: {prompt}"
                        ),
                    }],
                    model=model,
                    max_tokens=4096,
                )
                html = resp.content.strip()
                if html.startswith("```"):
                    html = "\n".join(html.splitlines()[1:])
                    if html.endswith("```"):
                        html = html[:-3].strip()
                yield sse({"type": "file", "name": "index.html", "content": html})
                yield sse({"type": "message", "text": f"Generated index.html ({len(html)} characters). Open the Preview or Code tab to inspect it."})
            else:
                yield sse({"type": "status", "status": "Running"})
                resp = await provider.complete([{"role": "user", "content": prompt}], model=model, max_tokens=2048)
                yield sse({"type": "message", "text": resp.content})

            yield sse({"type": "status", "status": "Completed"})
        except Exception as exc:
            detail = getattr(exc, "detail", str(exc))
            yield sse({"type": "status", "status": "Failed"})
            yield sse({"type": "message", "text": f"Execution error: {detail}"})

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/tasks")
async def create_task_or_stream(
    request: Request,
    background_tasks: BackgroundTasks,
):
    ct = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" in ct:
        return await _ui_sse_task(request)
    from fastapi.security import HTTPAuthorizationCredentials
    auth = request.headers.get("authorization")
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth[7:]) if auth and auth.lower().startswith("bearer ") else None
    user = get_current_user(request, creds)
    body = TaskCreateReq(**(await request.json()))
    return await _create_json_task(body, background_tasks, request, user)


async def _create_json_task(
    body: TaskCreateReq,
    background_tasks: BackgroundTasks,
    request: Request,
    user: dict[str, Any],
) -> dict[str, Any]:
    uid = user["id"]
    check_rate_limit(f"task:{uid}", limit=20, window_sec=60)
    _require_project(uid, body.project_id)

    idem = body.idempotency_key or request.headers.get("x-idempotency-key")
    if idem:
        with db_session() as conn:
            existing = conn.execute(
                "SELECT * FROM tasks WHERE owner_id = ? AND idempotency_key = ?",
                (uid, idem),
            ).fetchone()
            if existing:
                return dict(existing)

    task_id = str(uuid.uuid4())
    model = select_auto_model(body.mode, body.prompt)
    now = utc_now()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO tasks (id, owner_id, project_id, mode, prompt, model, status, idempotency_key, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)
            """,
            (task_id, uid, body.project_id, body.mode, body.prompt.strip(), model, idem, now, now),
        )
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()

    background_tasks.add_task(execute_task, task_id, uid)
    audit_log(uid, "task.create", "task", task_id, get_client_ip(request), {"mode": body.mode})
    return dict(row)


@app.get("/api/tasks/{task_id}")
def get_task(task_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    with db_session() as conn:
        task = conn.execute("SELECT * FROM tasks WHERE id = ? AND owner_id = ?", (task_id, user["id"])).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        steps = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM task_steps WHERE task_id = ? AND owner_id = ? ORDER BY step_index ASC",
                (task_id, user["id"]),
            ).fetchall()
        ]
    return {**dict(task), "steps": steps}


@app.post("/api/tasks/{task_id}/retry")
async def retry_task(task_id: str, background_tasks: BackgroundTasks, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    with db_session() as conn:
        task = conn.execute("SELECT * FROM tasks WHERE id = ? AND owner_id = ?", (task_id, user["id"])).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        conn.execute(
            "UPDATE tasks SET status = 'queued', error_message = '', updated_at = ? WHERE id = ?",
            (utc_now(), task_id),
        )
    background_tasks.add_task(execute_task, task_id, user["id"])
    return {"retried": True, "task_id": task_id}


@app.post("/api/tasks/{task_id}/approve")
def approve_task_step(task_id: str, approved: bool = True, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    with db_session() as conn:
        task = conn.execute("SELECT * FROM tasks WHERE id = ? AND owner_id = ?", (task_id, user["id"])).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        new_status = "completed" if approved else "cancelled"
        conn.execute(
            "UPDATE task_steps SET approved = ?, status = ? WHERE task_id = ? AND status = 'awaiting_approval'",
            (1 if approved else 0, "completed" if approved else "skipped", task_id),
        )
        conn.execute("UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?", (new_status, utc_now(), task_id))
    return {"task_id": task_id, "approved": approved, "status": new_status}


@app.get("/api/tasks/{task_id}/stream")
async def stream_task(task_id: str, user: dict[str, Any] = Depends(get_current_user)):
    with db_session() as conn:
        task = conn.execute("SELECT id FROM tasks WHERE id = ? AND owner_id = ?", (task_id, user["id"])).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")

    async def event_gen():
        for _ in range(90):
            with db_session() as conn:
                t = conn.execute("SELECT * FROM tasks WHERE id = ? AND owner_id = ?", (task_id, user["id"])).fetchone()
                steps = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, step_index, title, tool_name, status FROM task_steps WHERE task_id = ? ORDER BY step_index ASC",
                        (task_id,),
                    ).fetchall()
                ]
            payload = {"status": t["status"], "result_summary": t["result_summary"], "error_message": t["error_message"], "steps": steps}
            yield f"data: {json.dumps(payload)}\n\n"
            if t["status"] in ("completed", "failed", "cancelled", "awaiting_approval"):
                break
            await asyncio.sleep(1.0)

    return StreamingResponse(event_gen(), media_type="text/event-stream")


# ── AI Memory ────────────────────────────────────────────────────────────────
@app.get("/api/memories")
def list_memories(project_id: str | None = None, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    with db_session() as conn:
        if project_id:
            rows = conn.execute(
                "SELECT * FROM memories WHERE owner_id = ? AND project_id = ? ORDER BY updated_at DESC",
                (user["id"], project_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM memories WHERE owner_id = ? ORDER BY updated_at DESC",
                (user["id"],),
            ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/memories", status_code=201)
def create_memory(body: MemoryCreateReq, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if body.project_id:
        _require_project(user["id"], body.project_id)
    mid = str(uuid.uuid4())
    now = utc_now()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO memories (id, owner_id, project_id, memory_type, key, content, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (mid, user["id"], body.project_id, body.memory_type, body.key.strip(), body.content.strip(), now, now),
        )
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
    return dict(row)


@app.delete("/api/memories/{memory_id}")
def delete_memory(memory_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    with db_session() as conn:
        res = conn.execute("DELETE FROM memories WHERE id = ? AND owner_id = ?", (memory_id, user["id"]))
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="Memory not found")
    return {"deleted": True}


# ── Export Center ────────────────────────────────────────────────────────────
@app.get("/api/exports/{project_id}")
def list_exports(project_id: str, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    _require_project(user["id"], project_id)
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id, project_id, format, filename, size_bytes, sha256, destination, external_url, status, created_at FROM exports WHERE owner_id = ? AND project_id = ? ORDER BY created_at DESC",
            (user["id"], project_id),
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/exports/{project_id}", status_code=201)
def create_export(project_id: str, body: ExportReq, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return generate_export(user["id"], project_id, body.format)


@app.get("/api/exports/download/{export_id}")
def download_export(export_id: str, user: dict[str, Any] = Depends(get_current_user)):
    with db_session() as conn:
        row = conn.execute("SELECT * FROM exports WHERE id = ? AND owner_id = ?", (export_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Export not found")
    p = Path(row["file_path"])
    if not p.exists():
        raise HTTPException(status_code=404, detail="Export file missing from disk")
    return FileResponse(path=p, filename=row["filename"], media_type="application/octet-stream")


# ── Telegram Cloud Storage ───────────────────────────────────────────────────
@app.get("/api/storage/telegram/{project_id}")
def list_telegram_archives(project_id: str, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    _require_project(user["id"], project_id)
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id, project_id, filename, mime_type, size_bytes, sha256, telegram_message_id, created_at FROM telegram_archives WHERE owner_id = ? AND project_id = ? ORDER BY created_at DESC",
            (user["id"], project_id),
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/storage/telegram/upload")
async def api_telegram_upload(body: TelegramUploadReq, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    _require_project(user["id"], body.project_id)
    if body.export_id:
        with db_session() as conn:
            exp = conn.execute(
                "SELECT * FROM exports WHERE id = ? AND owner_id = ? AND project_id = ?",
                (body.export_id, user["id"], body.project_id),
            ).fetchone()
        if not exp:
            raise HTTPException(status_code=404, detail="Export not found")
        return await upload_file_to_telegram(
            user["id"], body.project_id, Path(exp["file_path"]), exp["filename"], "application/octet-stream"
        )
    if body.rel_path:
        target = safe_resolve_workspace_path(user["id"], body.project_id, body.rel_path)
        mime, _ = mimetypes.guess_type(target.name)
        return await upload_file_to_telegram(
            user["id"], body.project_id, target, target.name, mime or "application/octet-stream"
        )
    raise HTTPException(status_code=400, detail="Provide export_id or rel_path")


@app.get("/api/storage/telegram/download/{archive_id}")
async def api_telegram_download(archive_id: str, user: dict[str, Any] = Depends(get_current_user)):
    data, filename, mime_type = await download_from_telegram(user["id"], archive_id)
    return Response(
        content=data,
        media_type=mime_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Google Drive Integration ─────────────────────────────────────────────────
@app.get("/api/storage/gdrive/auth-url")
def api_gdrive_auth_url(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, str]:
    state = user["id"]
    return {"auth_url": build_google_auth_url(state)}


@app.get("/api/storage/gdrive/callback")
async def api_gdrive_callback(code: str, state: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if state != user["id"]:
        raise HTTPException(status_code=403, detail="OAuth state mismatch")
    return await exchange_google_code(user["id"], code)


@app.post("/api/storage/gdrive/upload")
async def api_gdrive_upload(body: GDriveUploadReq, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    proj = _require_project(user["id"], body.project_id)
    with db_session() as conn:
        exp = conn.execute(
            "SELECT * FROM exports WHERE id = ? AND owner_id = ? AND project_id = ?",
            (body.export_id, user["id"], body.project_id),
        ).fetchone()
    if not exp:
        raise HTTPException(status_code=404, detail="Export not found")
    return await upload_file_to_gdrive(
        user["id"], proj["name"], Path(exp["file_path"]), exp["filename"], "application/octet-stream"
    )


@app.post("/api/storage/gdrive/disconnect")
async def api_gdrive_disconnect(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    await disconnect_gdrive(user["id"])
    return {"disconnected": True}

from fastapi import WebSocket, WebSocketDisconnect
from .security import decode_access_token

@app.websocket("/ws/tasks/{task_id}")
async def ws_task_stream(websocket: WebSocket, task_id: str, token: str = Query(...)):
    try:
        payload = decode_access_token(token)
        uid = payload.get("sub")
    except Exception:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    try:
        for _ in range(120):
            with db_session() as conn:
                t = conn.execute("SELECT * FROM tasks WHERE id = ? AND owner_id = ?", (task_id, uid)).fetchone()
                if not t:
                    await websocket.send_json({"error": "Task not found"})
                    break
                steps = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, step_index, title, tool_name, status FROM task_steps WHERE task_id = ? ORDER BY step_index ASC",
                        (task_id,),
                    ).fetchall()
                ]
            await websocket.send_json({
                "status": t["status"],
                "result_summary": t["result_summary"],
                "error_message": t["error_message"],
                "steps": steps,
            })
            if t["status"] in ("completed", "failed", "cancelled", "awaiting_approval"):
                break
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        pass
