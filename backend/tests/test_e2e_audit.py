import asyncio
import functools
import http.server
import io
import os
import shutil
import socketserver
import threading
import uuid
import zipfile
from pathlib import Path

import pytest
from docx import Document as DocxDocument
from openpyxl import load_workbook
from pptx import Presentation

from app.ai_provider import NvidiaAIProvider, select_auto_model
from app.browser_manager import close_browser_session, create_browser_session, perform_browser_action
from app.doc_generators import build_rich_docx, build_rich_pdf, build_rich_pptx, build_rich_xlsx
from app.docker_sandbox import run_in_docker_sandbox
from app.db import db_session, init_db, utc_now
from app.tools import tool_write_file


def test_live_ai_connectivity():
    p = NvidiaAIProvider()
    assert p.is_configured(), "AI key not configured"
    model = select_auto_model("agent", "hello")
    resp = asyncio.run(p.complete([{"role": "user", "content": "Reply with exactly: AUDIT_AI_OK"}], model=model, max_tokens=256))
    assert "AUDIT_AI_OK" in resp.content
    assert resp.total_tokens > 0


def test_virtual_computer_browser_and_docker_terminal():
    uid = "audit-" + uuid.uuid4().hex[:6]
    pid = "proj-" + uuid.uuid4().hex[:6]
    try:
        # 1. Docker isolated terminal: mkdir, create script, execute script
        res = asyncio.run(
            run_in_docker_sandbox(
                uid,
                pid,
                "mkdir -p app && printf 'print(6*7)\\n' > app/calc.py && python3 app/calc.py",
            )
        )
        assert res["returncode"] == 0
        assert res["stdout"].strip() == "42"

        # 2. Playwright browser session: launch, navigate, scroll, screenshot in single event loop
        async def _browser_flow():
            sess = await create_browser_session(uid, "https://example.com")
            sid = sess["session_id"]
            assert "Example Domain" in sess["title"]
            assert len(sess["screenshot_b64"]) > 1000
            scrolled = await perform_browser_action(uid, sid, "scroll", delta_y=250)
            assert scrolled["url"].startswith("https://example.com")
            await close_browser_session(uid, sid)
        asyncio.run(_browser_flow())
    finally:
        with db_session() as conn:
            conn.execute("DELETE FROM users WHERE id = ?", (uid,))
        shutil.rmtree(f"/data/workspace/neuro/workspaces/{uid}", ignore_errors=True)


def test_rich_documents_pptx_pdf_docx_xlsx():
    # 1. 10-slide PPTX on Artificial Intelligence
    slides = [
        {
            "title": f"AI Topic {i}: Architecture & Impact",
            "bullets": [
                f"Core concept {i}.1: Autonomous reasoning and tool orchestration.",
                f"Core concept {i}.2: Sandboxed execution and verification.",
            ],
            "chart": {"categories": ["Q1", "Q2", "Q3"], "series_name": "Adoption", "values": [20 + i, 40 + i, 70 + i]} if i == 1 else None,
        }
        for i in range(1, 10)
    ]
    pptx_bytes = build_rich_pptx("Artificial Intelligence Systems", "NEURO Technical Deck", slides)
    prs = Presentation(io.BytesIO(pptx_bytes))
    assert len(prs.slides) == 10

    # 2. 5-page PDF on AI Agent Architectures
    pdf_sections = [
        {
            "heading": f"Chapter {i}: Agent Layer {i}",
            "paragraphs": ["Autonomous AI agents combine planning, memory, tool use, and verification loops."] * 4,
            "table": [["Component", "Role"], ["Planner", "Task decomposition"], ["Sandbox", "Isolated execution"]] if i == 1 else None,
            "page_break": i > 1,
        }
        for i in range(1, 6)
    ]
    pdf_bytes = build_rich_pdf("AI Agent Architectures", pdf_sections)
    assert pdf_bytes.startswith(b"%PDF-")
    assert pdf_bytes.count(b"/Type /Page\n") + pdf_bytes.count(b"/Type /Page ") >= 5

    # 3. Technical DOCX
    docx_bytes = build_rich_docx(
        "Technical Project Report",
        [{"heading": "Overview", "paragraphs": ["Verified system architecture."], "table": [["Metric", "Value"], ["Status", "Healthy"]]}],
    )
    doc = DocxDocument(io.BytesIO(docx_bytes))
    assert len(doc.tables) == 1
    assert len(doc.paragraphs) >= 2

    # 4. Multi-sheet XLSX with formulas, chart, data validation
    xlsx_bytes = build_rich_xlsx(
        "NEURO Q1 Budget",
        [["Compute", 1200, 950], ["Storage", 400, 320]],
        [["T-1", "Build API", "Backend", "Completed", 16], ["T-2", "Run E2E", "QA", "In Progress", 8]],
    )
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert "Project Budget" in wb.sheetnames
    assert "Task Tracking" in wb.sheetnames
    assert str(wb["Project Budget"]["B4"].value).startswith("=SUM(")
    assert len(wb["Project Budget"]._charts) == 1
    assert len(wb["Task Tracking"].data_validations.dataValidation) == 1


def test_website_generation_render_screenshot_and_zip():
    uid = "web-" + uuid.uuid4().hex[:6]
    pid = "saas-" + uuid.uuid4().hex[:6]
    try:
        p = NvidiaAIProvider()
        model = select_auto_model("build", "SaaS landing page")
        resp = asyncio.run(
            p.complete(
                [{
                    "role": "user",
                    "content": (
                        "Generate a minimal, clean, responsive SaaS landing page in a single HTML file. "
                        "Include a navbar, hero section with a CTA button, 3 feature cards, and a footer. "
                        "Return ONLY raw HTML starting with <!doctype html>."
                    ),
                }],
                model=model,
                max_tokens=4096,
            )
        )
        html = resp.content.strip()
        if html.startswith("```"):
            html = "\n".join(html.splitlines()[1:])
            if html.endswith("```"):
                html = html[:-3].strip()
        assert "<html" in html.lower()

        init_db()
        now = utc_now()
        with db_session() as conn:
            conn.execute(
                "INSERT INTO users (id, email, name, email_verified, quota_reset_at, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?, ?)",
                (uid, f"{uid}@example.com", "AuditUser", now, now, now),
            )
            conn.execute(
                "INSERT INTO projects (id, owner_id, name, project_type, framework, workspace_path, created_at, updated_at) VALUES (?, ?, ?, 'app', 'html', ?, ?, ?)",
                (pid, uid, f"SaaS-{pid}", f"/data/workspace/neuro/workspaces/{uid}/{pid}", now, now),
            )
        art = tool_write_file(uid, pid, "index.html", html)
        ws_dir = Path(f"/data/workspace/neuro/workspaces/{uid}/{pid}")
        assert (ws_dir / "index.html").exists()

        # Serve locally and render in real Playwright Chromium (Desktop + Mobile)
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ws_dir))
        with socketserver.TCPServer(("127.0.0.1", 0), handler) as httpd:
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                async def _render():
                    from playwright.async_api import async_playwright
                    async with async_playwright() as pw:
                        browser = await pw.chromium.launch(
                            executable_path="/usr/bin/chromium",
                            headless=True,
                            args=["--no-sandbox", "--disable-dev-shm-usage"],
                        )
                        try:
                            page = await browser.new_page(viewport={"width": 1280, "height": 760})
                            errors = []
                            page.on("pageerror", lambda e: errors.append(str(e)))
                            await page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="domcontentloaded", timeout=15000)
                            desk_shot = await page.screenshot(type="png")
                            body_text = await page.evaluate("() => document.body.innerText.trim()")
                            await page.set_viewport_size({"width": 390, "height": 844})
                            mob_shot = await page.screenshot(type="png")
                            return errors, body_text, desk_shot, mob_shot
                        finally:
                            await browser.close()

                errors, body_text, desk_shot, mob_shot = asyncio.run(_render())
                assert errors == [], f"Page runtime errors: {errors}"
                assert len(body_text) > 30
                assert desk_shot.startswith(b"\x89PNG")
                assert mob_shot.startswith(b"\x89PNG")
            finally:
                httpd.shutdown()

        # Package into ZIP and verify integrity
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(ws_dir / "index.html", "index.html")
        with zipfile.ZipFile(io.BytesIO(zbuf.getvalue()), "r") as zf:
            assert zf.testzip() is None
            assert "index.html" in zf.namelist()
    finally:
        with db_session() as conn:
            conn.execute("DELETE FROM users WHERE id = ?", (uid,))
        shutil.rmtree(f"/data/workspace/neuro/workspaces/{uid}", ignore_errors=True)
