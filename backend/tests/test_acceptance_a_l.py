"""NEURO AI — Final Acceptance Tests A–L (real execution, no mocks)."""
from __future__ import annotations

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
from openpyxl import load_workbook
from pptx import Presentation

from app.agent_loop import _exec_tool
from app.db import init_db
from app.main import app
from app.permissions import TaskPermissionContext
from app.v1_router import _load_ui_tasks_for_user, _save_ui_task, _ui_tasks


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_a_b_c_d_real_office_artifacts():
    """Tests A–D: Generate & validate real PDF, PPTX, DOCX, XLSX inside workspace."""
    ws = Path("/tmp/neuro-acc-docs-" + uuid.uuid4().hex[:6])
    ws.mkdir(parents=True, exist_ok=True)
    perm = TaskPermissionContext("u-acc", "p-acc", "t-acc", mode="agent")
    try:
        # A. PDF
        asyncio.run(_exec_tool("computer_write_file", {
            "path": "make_pdf.py",
            "content": "from reportlab.pdfgen import canvas\nc=canvas.Canvas('report.pdf')\nc.drawString(72,720,'NEURO PDF OK')\nc.save()\n",
        }, "u-acc", "p-acc", ws, perm, {}))
        # B. PPTX
        asyncio.run(_exec_tool("computer_write_file", {
            "path": "make_pptx.py",
            "content": "from pptx import Presentation\np=Presentation()\nfor i in range(3):\n s=p.slides.add_slide(p.slide_layouts[0]); s.shapes.title.text=f'Slide {i+1}'\np.save('deck.pptx')\n",
        }, "u-acc", "p-acc", ws, perm, {}))
        # C. DOCX
        asyncio.run(_exec_tool("computer_write_file", {
            "path": "make_docx.py",
            "content": "from docx import Document\nd=Document()\nd.add_heading('NEURO Report',0)\nd.add_paragraph('Verified DOCX')\nd.save('doc.docx')\n",
        }, "u-acc", "p-acc", ws, perm, {}))
        # D. XLSX
        asyncio.run(_exec_tool("computer_write_file", {
            "path": "make_xlsx.py",
            "content": "from openpyxl import Workbook\nw=Workbook()\nw.active.title='Summary'\nw.create_sheet('Data').append(['A',10])\nw.save('sheet.xlsx')\n",
        }, "u-acc", "p-acc", ws, perm, {}))

        py = "/data/workspace/neuro/backend/.venv/bin/python"
        for script in ("make_pdf.py", "make_pptx.py", "make_docx.py", "make_xlsx.py"):
            subprocess.run([py, script], cwd=str(ws), check=True)

        assert (ws / "report.pdf").read_bytes().startswith(b"%PDF-")
        assert len(Presentation(str(ws / "deck.pptx")).slides) == 3
        assert len(DocxDocument(str(ws / "doc.docx")).paragraphs) >= 2
        assert load_workbook(str(ws / "sheet.xlsx")).sheetnames == ["Summary", "Data"]
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_h_i_iterative_edit_and_error_recovery():
    """Tests H & I: Iterative edit without full rewrite + detect/fix controlled syntax error."""
    ws = Path("/tmp/neuro-acc-edit-" + uuid.uuid4().hex[:6])
    ws.mkdir(parents=True, exist_ok=True)
    perm = TaskPermissionContext("u-hi", "p-hi", "t-hi", mode="agent")
    try:
        asyncio.run(_exec_tool("computer_write_file", {"path": "calc.py", "content": "def add(a, b)\n    return a + b\n"}, "u-hi", "p-hi", ws, perm, {}))
        py = "/data/workspace/neuro/backend/.venv/bin/python"
        # Detect syntax error
        bad = subprocess.run([py, "-m", "py_compile", "calc.py"], cwd=str(ws), capture_output=True, text=True)
        assert bad.returncode != 0
        # Fix via targeted edit (Test H + I)
        asyncio.run(_exec_tool("computer_edit_file", {"path": "calc.py", "old_text": "def add(a, b)\n", "new_text": "def add(a, b):\n"}, "u-hi", "p-hi", ws, perm, {}))
        good = subprocess.run([py, "-m", "py_compile", "calc.py"], cwd=str(ws), capture_output=True, text=True)
        assert good.returncode == 0
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_j_k_l_export_zip_persistence_and_isolation():
    """Tests J, K, L: Full workspace ZIP export, disk persistence across reload, and user isolation."""
    init_db()
    tid = "acc-" + uuid.uuid4().hex[:8]
    task = {
        "id": tid,
        "owner": "u-iso-1",
        "title": "Persist Check",
        "project": "default",
        "status": "completed",
        "progress": 100,
        "messages": [],
        "events": [],
        "files": {"backend/main.py": "print('ok')", "frontend/index.html": "<h1>OK</h1>"},
        "artifacts": [],
    }
    _save_ui_task(task)
    # Simulate backend restart clearing in-memory cache (Test K)
    _ui_tasks.pop(tid, None)
    loaded = _load_ui_tasks_for_user("u-iso-1")
    assert tid in loaded

    with TestClient(app) as client:
        # Test J: Export complete ZIP
        rz = client.get(f"/api/v1/ui/tasks/{tid}/export-zip?user_key=u-iso-1")
        assert rz.status_code == 200
        with zipfile.ZipFile(io.BytesIO(rz.content), "r") as zf:
            names = zf.namelist()
            assert "backend/main.py" in names and "frontend/index.html" in names
        # Test L: Another user receives 404
        assert client.get(f"/api/v1/ui/tasks/{tid}?user_key=u-iso-2").status_code == 404
        assert client.get(f"/api/v1/ui/tasks/{tid}/export-zip?user_key=u-iso-2").status_code == 404


def test_visual_asset_discovery_wikimedia():
    """Verify real image discovery + attribution metadata from Wikimedia Commons API."""
    ws = Path("/tmp/neuro-img-" + uuid.uuid4().hex[:6])
    ws.mkdir(parents=True, exist_ok=True)
    perm = TaskPermissionContext("u-img", "p-img", "t-img", mode="agent")
    try:
        res, _ = asyncio.run(_exec_tool("discover_images", {"query": "earth", "limit": 2}, "u-img", "p-img", ws, perm, {}))
        assert res["provider"] in ("wikimedia_commons", "nasa_images")
        assert res["count"] >= 1
        img = res["images"][0]
        assert img["image_url"].startswith("https://")
        assert "license" in img and "attribution" in img
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_verify_fullstack_project_gate():
    """Ensure verify_fullstack_project rejects frontend-only projects and accepts full-stack apps."""
    ws = Path("/tmp/neuro-fs-" + uuid.uuid4().hex[:6])
    ws.mkdir(parents=True, exist_ok=True)
    perm = TaskPermissionContext("u-fs", "p-fs", "t-fs", mode="agent")
    try:
        (ws / "index.html").write_text("<h1>Static only</h1>", encoding="utf-8")
        bad, _ = asyncio.run(_exec_tool("verify_fullstack_project", {}, "u-fs", "p-fs", ws, perm, {}))
        assert bad["complete"] is False and "backend" in bad["missing"]

        (ws / "backend").mkdir()
        (ws / "frontend").mkdir()
        (ws / "backend" / "main.py").write_text("import sqlite3\n# FastAPI app\n", encoding="utf-8")
        (ws / "frontend" / "index.html").write_text("<h1>Full Stack</h1>", encoding="utf-8")
        (ws / ".env.example").write_text("PORT=4000\n", encoding="utf-8")
        (ws / "README.md").write_text("# App\n", encoding="utf-8")
        good, _ = asyncio.run(_exec_tool("verify_fullstack_project", {}, "u-fs", "p-fs", ws, perm, {}))
        assert good["complete"] is True and good["checks"]["database"] is True
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_create_presentation_pptx_minimal_white():
    """Verify create_presentation_pptx creates, validates, and publishes a real minimal white .pptx."""
    ws = Path("/tmp/neuro-pptx-" + uuid.uuid4().hex[:6])
    ws.mkdir(parents=True, exist_ok=True)
    perm = TaskPermissionContext("u-ppt", "p-ppt", "t-ppt", mode="agent")
    try:
        res, art = asyncio.run(_exec_tool(
            "create_presentation_pptx",
            {
                "filename": "ai-minimal.pptx",
                "title": "Artificial Intelligence",
                "subtitle": "Minimal White Edition",
                "theme": "minimal_white",
                "slides": [
                    {"title": "Overview", "bullets": ["Foundation models", "Autonomous agents"]},
                    {"title": "Impact", "bullets": ["Productivity", "Healthcare"]},
                ],
            },
            "u-ppt", "p-ppt", ws, perm, {},
        ))
        assert res["slides"] == 3
        assert art is not None and art["filename"] == "ai-minimal.pptx"
        assert art["download_url"].startswith("/api/artifacts/")
        assert len(Presentation(str(ws / "ai-minimal.pptx")).slides) == 3
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_output_format_router():
    """Verify deterministic deliverable classification and immutability metadata."""
    from app.agent_loop import classify_deliverable

    s1 = classify_deliverable("Create a premium minimal white design 12-slide ppt about AI")
    assert s1["format"] == "pptx" and s1["theme"] == "minimal_white" and s1["slide_count"] == 12
    assert s1["tool"] == "create_presentation_pptx"

    s2 = classify_deliverable("Create a 15-slide corporate presentation on robotics")
    assert s2["format"] == "pptx" and s2["theme"] == "corporate" and s2["slide_count"] == 15

    assert classify_deliverable("Build a full-stack student management website")["format"] == "fullstack"
    assert classify_deliverable("Generate a Word document report")["format"] == "docx"
    assert classify_deliverable("Create an Excel workbook for sales")["format"] == "xlsx"
    assert classify_deliverable("Generate a PDF report on climate")["format"] == "pdf"


def test_search_academic_papers_arxiv():
    """Verify real scholarly paper discovery via the keyless arXiv API."""
    ws = Path("/tmp/neuro-arxiv-" + uuid.uuid4().hex[:6])
    ws.mkdir(parents=True, exist_ok=True)
    perm = TaskPermissionContext("u-ax", "p-ax", "t-ax", mode="agent")
    try:
        res, _ = asyncio.run(_exec_tool("search_academic_papers", {"query": "machine unlearning", "limit": 2}, "u-ax", "p-ax", ws, perm, {}))
        assert res["provider"] == "arxiv"
        assert res["count"] >= 1
        p0 = res["papers"][0]
        assert p0["title"] and p0["url"].startswith("http")
    finally:
        shutil.rmtree(ws, ignore_errors=True)
