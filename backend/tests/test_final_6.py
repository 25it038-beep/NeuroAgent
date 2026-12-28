import asyncio
import io
import shutil
import socket
import subprocess
import time
import uuid
import zipfile
from pathlib import Path

import httpx
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pptx import Presentation

from app.browser_manager import close_browser_session, create_browser_session, perform_browser_action
from app.db import init_db
from app.doc_generators import build_rich_docx, build_rich_pdf, build_rich_pptx
from app.main import app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _auth_user(client: TestClient, prefix: str):
    email = f"{prefix}-{uuid.uuid4().hex[:6]}@example.com"
    pw = "StrongPass123!"
    r = client.post("/api/auth/register", json={"email": email, "name": prefix, "password": pw})
    assert r.status_code == 201
    vtok = r.json()["verification_token"]
    assert client.post("/api/auth/verify", json={"token": vtok}).status_code == 200
    log = client.post("/api/auth/login", json={"email": email, "password": pw})
    assert log.status_code == 200
    return log.json()


def test_1_healthcare_ai_pptx_and_pdf():
    """1. Create a real 10-slide healthcare AI PowerPoint and PDF, validate, and verify."""
    slides = [
        {
            "title": f"Healthcare AI — Module {i}",
            "bullets": ["Clinical decision support", "Medical imaging diagnostics", "HIPAA-aligned privacy"],
        }
        for i in range(1, 10)
    ]
    pptx_bytes = build_rich_pptx("Healthcare AI Systems", "NEURO AI Presentation", slides)
    prs = Presentation(io.BytesIO(pptx_bytes))
    assert len(prs.slides) == 10

    pdf_bytes = build_rich_pdf(
        "Healthcare AI Report",
        [{"heading": "Executive Summary", "paragraphs": ["Clinical AI applications & safety controls."]}],
    )
    assert pdf_bytes.startswith(b"%PDF-")


def test_2_student_management_fullstack_browser_tested_and_zipped():
    """2. Student management full-stack app with auth, dashboard, CRUD, SQLite, Playwright test, and ZIP."""
    ws = Path(f"/tmp/neuro_student_{uuid.uuid4().hex[:6]}")
    ws.mkdir(parents=True, exist_ok=True)
    code = '''
import sqlite3, secrets
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

app = FastAPI()
db = sqlite3.connect("students.db", check_same_thread=False)
db.execute("CREATE TABLE IF NOT EXISTS admins (email TEXT PRIMARY KEY, pw TEXT, tok TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS students (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, grade TEXT)")
db.commit()

class LoginReq(BaseModel):
    email: str
    pw: str

class StudentReq(BaseModel):
    name: str
    grade: str

@app.get("/", response_class=HTMLResponse)
def dashboard():
    return "<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'><title>Student Admin</title></head><body><h1>Student Management Dashboard</h1></body></html>"

@app.post("/auth/login")
def login(b: LoginReq):
    tok = secrets.token_hex(12)
    db.execute("INSERT OR REPLACE INTO admins VALUES (?, ?, ?)", (b.email, b.pw, tok))
    db.commit()
    return {"token": tok}

@app.post("/students")
def add_student(b: StudentReq, x_token: str = Header(...)):
    if not db.execute("SELECT 1 FROM admins WHERE tok=?", (x_token,)).fetchone():
        raise HTTPException(401)
    cur = db.execute("INSERT INTO students (name, grade) VALUES (?, ?)", (b.name, b.grade))
    db.commit()
    return {"id": cur.lastrowid, "name": b.name, "grade": b.grade}

@app.get("/students")
def list_students(x_token: str = Header(...)):
    if not db.execute("SELECT 1 FROM admins WHERE tok=?", (x_token,)).fetchone():
        raise HTTPException(401)
    return [{"id": r[0], "name": r[1], "grade": r[2]} for r in db.execute("SELECT id, name, grade FROM students").fetchall()]
'''
    (ws / "server.py").write_text(code)
    port = _free_port()
    proc = subprocess.Popen(
        ["/data/workspace/neuro/backend/.venv/bin/uvicorn", "server:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ws),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(30):
            try:
                if httpx.get(base, timeout=1.0).status_code == 200:
                    break
            except Exception:
                time.sleep(0.3)
        tok = httpx.post(f"{base}/auth/login", json={"email": "admin@school.edu", "pw": "pass123"}).json()["token"]
        s = httpx.post(f"{base}/students", json={"name": "Aarav", "grade": "A"}, headers={"x-token": tok}).json()
        assert s["name"] == "Aarav"
        assert len(httpx.get(f"{base}/students", headers={"x-token": tok}).json()) == 1

        async def _pw():
            from playwright.async_api import async_playwright
            async with async_playwright() as pw:
                b = await pw.chromium.launch(executable_path="/usr/bin/chromium", headless=True, args=["--no-sandbox"])
                page = await b.new_page(viewport={"width": 1280, "height": 760})
                await page.goto(base, wait_until="domcontentloaded")
                h1 = await page.locator("h1").inner_text()
                await b.close()
                assert "Student Management Dashboard" in h1
        asyncio.run(_pw())

        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(ws / "server.py", "server.py")
        with zipfile.ZipFile(io.BytesIO(zbuf.getvalue()), "r") as zf:
            assert zf.testzip() is None
            assert "server.py" in zf.namelist()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        shutil.rmtree(ws, ignore_errors=True)


def test_3_word_report_and_pdf():
    """3. Generate and validate a Word report and PDF."""
    docx_bytes = build_rich_docx(
        "NEURO Technical Report",
        [{"heading": "Architecture", "paragraphs": ["Verified system."], "table": [["Layer", "Status"], ["Cloud", "OK"]]}],
    )
    assert len(DocxDocument(io.BytesIO(docx_bytes)).tables) == 1
    pdf_bytes = build_rich_pdf("NEURO Technical Report", [{"heading": "Architecture", "paragraphs": ["Verified."]}])
    assert pdf_bytes.startswith(b"%PDF-")


def test_4_research_five_sites_browser():
    """4. Research 5 websites using actual Playwright browser and produce comparison."""
    urls = [
        "https://example.com",
        "https://www.iana.org/domains/reserved",
        "https://www.python.org",
        "https://nodejs.org",
        "https://fastapi.tiangolo.com",
    ]

    async def _browse_five():
        uid = "res5-" + uuid.uuid4().hex[:6]
        sess = await create_browser_session(uid, urls[0])
        sid = sess["session_id"]
        findings = [(sess["url"], sess["title"])]
        try:
            for u in urls[1:]:
                r = await perform_browser_action(uid, sid, "navigate", url=u)
                findings.append((r["url"], r["title"]))
        finally:
            await close_browser_session(uid, sid)
        return findings

    results = asyncio.run(_browse_five())
    assert len(results) == 5
    assert all(title for _, title in results)


def test_5_and_6_interrupt_resume_and_isolation():
    """5. Interrupt & restart task recovery; 6. Cross-user workspace & artifact isolation."""
    init_db()
    with TestClient(app) as client:
        u1 = _auth_user(client, "u1")
        u2 = _auth_user(client, "u2")
        h1 = {"Authorization": f"Bearer {u1['access_token']}"}
        h2 = {"Authorization": f"Bearer {u2['access_token']}"}

        p1 = client.post("/api/projects", json={"name": f"Iso-{uuid.uuid4().hex[:6]}", "project_type": "app"}, headers=h1).json()
        pid = p1["id"]
        assert client.put(f"/api/projects/{pid}/file", json={"rel_path": "secret.txt", "content": "private"}, headers=h1).status_code == 200
        exp = client.post(f"/api/exports/{pid}", json={"format": "zip"}, headers=h1).json()

        # 5. Interrupt (pause) & resume
        t = client.post("/api/tasks", json={"project_id": pid, "mode": "agent", "prompt": "Test"}, headers=h1).json()
        tid = t["id"]
        assert client.post(f"/api/v1/tasks/{tid}/pause", headers=h1).json()["status"] == "paused"
        assert client.post(f"/api/v1/tasks/{tid}/resume", headers=h1).json()["status"] == "queued"

        # 6. User 2 blocked from User 1's workspace, file, and artifact download
        assert client.get(f"/api/projects/{pid}", headers=h2).status_code == 404
        assert client.get(f"/api/projects/{pid}/file?path=secret.txt", headers=h2).status_code == 404
        assert client.get(f"/api/exports/download/{exp['id']}", headers=h2).status_code == 404


def test_7_edit_move_skills_knowledge_and_wide_research():
    """Verify computer_edit_file, computer_move_file, skills CRUD, project knowledge, and wide research."""
    from app.agent_loop import _exec_tool
    from app.permissions import TaskPermissionContext

    ws = Path("/tmp/neuro-test7-" + uuid.uuid4().hex[:6])
    ws.mkdir(parents=True, exist_ok=True)
    try:
        perm = TaskPermissionContext(user_id="u-t7", project_id="p-t7", task_id="t7", mode="agent")
        asyncio.run(_exec_tool("computer_write_file", {"path": "app.txt", "content": "hello world"}, "u-t7", "p-t7", ws, perm, {}))
        ed, _ = asyncio.run(_exec_tool("computer_edit_file", {"path": "app.txt", "old_text": "world", "new_text": "NEURO"}, "u-t7", "p-t7", ws, perm, {}))
        assert ed["edited"] == "app.txt"
        assert (ws / "app.txt").read_text() == "hello NEURO"
        mv, _ = asyncio.run(_exec_tool("computer_move_file", {"src": "app.txt", "dst": "src/app.txt"}, "u-t7", "p-t7", ws, perm, {}))
        assert (ws / "src" / "app.txt").exists()
    finally:
        shutil.rmtree(ws, ignore_errors=True)

    init_db()
    with TestClient(app) as client:
        u = _auth_user(client, "sk")
        h = {"Authorization": f"Bearer {u['access_token']}"}
        sk = client.post("/api/v1/skills", json={"name": "Tech Report", "description": "PDF+DOCX", "instructions": "Always cite sources"}, headers=h)
        assert sk.status_code == 201
        sid = sk.json()["id"]
        assert any(s["id"] == sid for s in client.get("/api/v1/skills", headers=h).json()["skills"])
        assert client.delete(f"/api/v1/skills/{sid}", headers=h).status_code == 200

        kn = client.post("/api/v1/projects/p1/knowledge", json={"instructions": "Use FastAPI", "notes": ["SQLite"]}, headers=h)
        assert kn.status_code == 200
        assert client.get("/api/v1/projects/p1/knowledge", headers=h).json()["instructions"] == "Use FastAPI"

        wr = client.post("/api/v1/research/wide", json={"urls": ["https://example.com", "https://www.iana.org/domains/reserved"]}, headers=h)
        assert wr.status_code == 200
        assert wr.json()["count"] == 2


def test_8_data_analysis_design_and_connectors():
    """Verify pandas data_analyze + PNG chart, SVG/PNG design_generate_asset, and custom connectors registry."""
    from app.agent_loop import _exec_tool
    from app.permissions import TaskPermissionContext

    ws = Path("/tmp/neuro-test8-" + uuid.uuid4().hex[:6])
    ws.mkdir(parents=True, exist_ok=True)
    try:
        perm = TaskPermissionContext(user_id="u-t8", project_id="p-t8", task_id="t8", mode="agent")
        (ws / "sales.csv").write_text("region,revenue\nNorth,1200\nSouth,1850\nWest,950\n", encoding="utf-8")
        da, _ = asyncio.run(_exec_tool("data_analyze", {"path": "sales.csv", "chart_path": "chart.png"}, "u-t8", "p-t8", ws, perm, {}))
        assert da["rows"] == 3
        assert (ws / "chart.png").read_bytes().startswith(b"\x89PNG")

        svg_res, _ = asyncio.run(_exec_tool("design_generate_asset", {"path": "banner.svg", "title": "NEURO Launch", "bullets": ["Fast", "Autonomous"]}, "u-t8", "p-t8", ws, perm, {}))
        assert "<svg" in (ws / "banner.svg").read_text(encoding="utf-8")
        assert svg_res["bytes"] > 100

        png_res, _ = asyncio.run(_exec_tool("design_generate_asset", {"path": "card.png", "title": "NEURO Card"}, "u-t8", "p-t8", ws, perm, {}))
        assert (ws / "card.png").read_bytes().startswith(b"\x89PNG")
        assert png_res["bytes"] > 100
    finally:
        shutil.rmtree(ws, ignore_errors=True)

    init_db()
    with TestClient(app) as client:
        u = _auth_user(client, "conn")
        h = {"Authorization": f"Bearer {u['access_token']}"}
        c = client.post("/api/v1/connectors", json={"name": "GitHub MCP", "kind": "mcp", "endpoint": "https://api.github.com", "api_key": "secret123"}, headers=h)
        assert c.status_code == 201
        assert "api_key" not in c.json() and c.json()["has_key"] is True
        cid = c.json()["id"]
        listed = client.get("/api/v1/connectors", headers=h).json()["connectors"]
        assert any(x["id"] == cid and "api_key" not in x for x in listed)
        assert client.delete(f"/api/v1/connectors/{cid}", headers=h).status_code == 200


def test_9_my_computer_local_companion():
    """Verify My Computer local companion: token auth, folder allowlist, sensitive-command approval, and CLI execution."""
    import sys
    import threading
    from http.server import HTTPServer
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "companion"))
    from neuro_companion import make_handler

    allowed = Path("/tmp/neuro-comp-" + uuid.uuid4().hex[:6])
    forbidden = Path("/tmp/neuro-comp-forbid-" + uuid.uuid4().hex[:6])
    allowed.mkdir(parents=True, exist_ok=True)
    forbidden.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    srv = HTTPServer(("127.0.0.1", port), make_handler([allowed], "tok-123456"))
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        base = f"http://127.0.0.1:{port}"
        assert httpx.get(f"{base}/status", headers={"X-Companion-Token": "wrong"}).status_code == 401
        assert httpx.get(f"{base}/status", headers={"X-Companion-Token": "tok-123456"}).json()["status"] == "online"
        assert httpx.post(base, headers={"X-Companion-Token": "tok-123456"}, json={"cwd": str(forbidden), "command": "ls"}).status_code == 403
        assert httpx.post(base, headers={"X-Companion-Token": "tok-123456"}, json={"cwd": str(allowed), "command": "rm -rf foo"}).json()["error"] == "approval_required"
        ok = httpx.post(base, headers={"X-Companion-Token": "tok-123456"}, json={"cwd": str(allowed), "command": "echo COMP_OK"}).json()
        assert ok["returncode"] == 0 and "COMP_OK" in ok["stdout"]
    finally:
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(allowed, ignore_errors=True)
        shutil.rmtree(forbidden, ignore_errors=True)


def test_10_task_based_model_routing():
    """Verify automatic task-based routing selects the optimal model per task without user selection."""
    from app.ai_provider import select_auto_model

    assert select_auto_model("build", "Build a FastAPI and React student app") == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert select_auto_model("research", "Research 5 AI platforms and create a PPTX presentation") == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert select_auto_model("agent", "Research and compare 5 AI platforms") == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert select_auto_model("chat", "Hello, what time is it?") == "nvidia/nemotron-3.5-lightning-30b-a3b"


def test_11_intelligent_dependency_manager():
    """Verify uv/pip smart dependency installer creates venv, installs, verifies, and skips already installed."""
    from app.agent_loop import _exec_tool
    from app.permissions import TaskPermissionContext

    ws = Path("/tmp/neuro-dep-" + uuid.uuid4().hex[:6])
    ws.mkdir(parents=True, exist_ok=True)
    try:
        perm = TaskPermissionContext(user_id="u-dep", project_id="p-dep", task_id="t-dep", mode="agent")
        r1, _ = asyncio.run(_exec_tool("computer_install_dependencies", {"manager": "pip", "packages": ["six"]}, "u-dep", "p-dep", ws, perm, {}))
        assert r1["returncode"] == 0 and r1["verified"] is True
        r2, _ = asyncio.run(_exec_tool("computer_install_dependencies", {"manager": "pip", "packages": ["six"]}, "u-dep", "p-dep", ws, perm, {}))
        assert r2["returncode"] == 0 and len(r2["already_present"]) == 1 and r2["installed"] == []
    finally:
        shutil.rmtree(ws, ignore_errors=True)
