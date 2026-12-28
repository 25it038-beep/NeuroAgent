"""NEURO AI — Real Acceptance Tests for Framework-Aware PreviewManager."""
from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.main import app
from app.preview_manager import PreviewManager, detect_framework
from app.v1_router import _save_ui_task, _ui_tasks


def _tmp_dir(tag: str) -> Path:
    d = Path(f"/tmp/neuro-pm-{tag}-{uuid.uuid4().hex[:6]}")
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_framework_detection_all_adapters():
    cases = [
        ("static", {"index.html": "<h1>Static</h1>"}, "static_html", "StaticHTMLPreview"),
        ("react", {"package.json": json.dumps({"dependencies": {"react": "19.0.0"}}), "vite.config.ts": ""}, "react_vite", "ReactPreview"),
        ("next", {"package.json": json.dumps({"dependencies": {"next": "15.0.0"}}), "next.config.mjs": ""}, "nextjs", "NextPreview"),
        ("vue", {"package.json": json.dumps({"dependencies": {"vue": "3.5.0"}})}, "vue", "VuePreview"),
        ("ng", {"angular.json": "{}"}, "angular", "AngularPreview"),
        ("exp", {"package.json": json.dumps({"dependencies": {"express": "5.0.0"}}), "server.js": ""}, "express", "FullStackPreview"),
        ("fa", {"main.py": "from fastapi import FastAPI\napp=FastAPI()"}, "fastapi", "FullStackPreview"),
        ("fs", {"frontend/package.json": json.dumps({"dependencies": {"react": "19.0.0"}}), "backend/main.py": ""}, "fullstack", "FullStackPreview"),
    ]
    for tag, files, exp_fw, exp_ad in cases:
        d = _tmp_dir(tag)
        try:
            for rel, content in files.items():
                p = d / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            det = detect_framework(d)
            assert det["framework"] == exp_fw, f"{tag}: got {det}"
            assert det["adapter"] == exp_ad, f"{tag}: got {det}"
        finally:
            shutil.rmtree(d, ignore_errors=True)


def test_real_fastapi_server_lifecycle():
    d = _tmp_dir("run-fa")
    pm = PreviewManager()
    try:
        (d / "main.py").write_text(
            "from fastapi import FastAPI\n"
            "app = FastAPI()\n"
            "@app.get('/')\n"
            "def root(): return {'ok': True}\n"
            "@app.get('/api/hello')\n"
            "def hello(): return {'msg': 'from-fastapi'}\n",
            encoding="utf-8",
        )
        st = pm.start("pm-fa-1", d, timeout_sec=15.0)
        assert st["running"] is True and st["ready"] is True
        assert st["framework"] == "fastapi"
        r = httpx.get(f"http://127.0.0.1:{st['port']}/api/hello", timeout=5.0)
        assert r.status_code == 200 and r.json()["msg"] == "from-fastapi"
        stopped = pm.stop("pm-fa-1")
        assert stopped["stopped"] is True
    finally:
        pm.stop("pm-fa-1")
        shutil.rmtree(d, ignore_errors=True)


def test_real_node_express_style_server_lifecycle():
    d = _tmp_dir("run-node")
    pm = PreviewManager()
    try:
        (d / "package.json").write_text(json.dumps({"dependencies": {"express": "5.0.0"}, "main": "server.js"}), encoding="utf-8")
        (d / "server.js").write_text(
            "const http = require('http');\n"
            "const port = process.env.PORT;\n"
            "http.createServer((req, res) => {\n"
            "  res.writeHead(200, {'Content-Type': 'application/json'});\n"
            "  res.end(JSON.stringify({msg: 'from-node'}));\n"
            "}).listen(port, '127.0.0.1');\n",
            encoding="utf-8",
        )
        st = pm.start("pm-node-1", d, timeout_sec=10.0)
        assert st["running"] is True and st["ready"] is True
        assert st["framework"] == "express"
        r = httpx.get(f"http://127.0.0.1:{st['port']}/", timeout=5.0)
        assert r.status_code == 200 and r.json()["msg"] == "from-node"
        assert pm.stop("pm-node-1")["stopped"] is True
    finally:
        pm.stop("pm-node-1")
        shutil.rmtree(d, ignore_errors=True)


def test_no_silent_html_fallback_for_react_vite():
    from app.config import get_settings
    proj = "pm-nofb-" + uuid.uuid4().hex[:6]
    ws = get_settings().WORKSPACES_DIR / "u-pm" / proj
    ws.mkdir(parents=True, exist_ok=True)
    tid = "pmt-" + uuid.uuid4().hex[:6]
    try:
        (ws / "package.json").write_text(json.dumps({"dependencies": {"react": "19.0.0"}}), encoding="utf-8")
        (ws / "vite.config.ts").write_text("export default {}", encoding="utf-8")
        (ws / "index.html").write_text("<div id='root'></div>", encoding="utf-8")
        t = {"id": tid, "owner": "u-pm", "title": "React App", "project": proj, "status": "completed", "files": {}, "artifacts": [], "previewUrl": f"/api/tasks/{tid}/preview/"}
        _ui_tasks[tid] = t
        _save_ui_task(t)
        with TestClient(app) as client:
            r = client.get(f"/api/v1/ui/tasks/{tid}/preview?user_key=u-pm")
            assert r.status_code == 503
            assert "refusing static HTML fallback" in r.json()["detail"]
    finally:
        shutil.rmtree(ws, ignore_errors=True)
        _ui_tasks.pop(tid, None)
