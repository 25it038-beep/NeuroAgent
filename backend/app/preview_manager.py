"""NEURO AI — Framework-Aware Preview Manager & Runtime Orchestrator.

Detects real project frameworks from configuration files (never from HTML alone),
launches the actual dev/API server on a dynamically allocated port, waits for HTTP
readiness, captures stdout/stderr logs, and never silently falls back to static HTML
for framework-based applications.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx


def _alloc_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    if port in {5432, 6379, 8000}:
        return _alloc_free_port()
    return port


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text("utf-8", errors="ignore"))
    except Exception:
        return {}


def detect_framework(project_dir: Path) -> dict[str, Any]:
    """Detect project framework and return adapter metadata."""
    if not project_dir.exists():
        return {"framework": "unknown", "adapter": "StaticHTMLPreview", "root": str(project_dir), "is_static": False}

    # Check separate frontend/ and backend/ directories for full-stack
    fe_dir = project_dir / "frontend" if (project_dir / "frontend").is_dir() else None
    be_dir = project_dir / "backend" if (project_dir / "backend").is_dir() else None
    has_be_py = bool(be_dir and any((be_dir / f).exists() for f in ("main.py", "app/main.py", "server.py")))
    has_root_py = any((project_dir / f).exists() for f in ("main.py", "app/main.py", "server.py"))

    pkg_root = project_dir / "package.json"
    pkg_fe = (fe_dir / "package.json") if fe_dir else None
    pkg_path = pkg_fe if (pkg_fe and pkg_fe.exists()) else (pkg_root if pkg_root.exists() else None)
    pkg = _read_json(pkg_path) if pkg_path else {}
    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}

    app_root = pkg_path.parent if pkg_path else (fe_dir or project_dir)

    if (app_root / "angular.json").exists() or "@angular/core" in deps:
        return {"framework": "angular", "adapter": "AngularPreview", "root": str(app_root), "is_static": False}
    if any((app_root / f).exists() for f in ("next.config.js", "next.config.mjs", "next.config.ts")) or "next" in deps:
        fw = "fullstack" if (has_be_py or be_dir) else "nextjs"
        return {"framework": fw, "adapter": "FullStackPreview" if fw == "fullstack" else "NextPreview", "root": str(app_root), "backend_root": str(be_dir) if be_dir else None, "is_static": False}
    if any((app_root / f).exists() for f in ("vue.config.js", "vue.config.ts")) or "vue" in deps:
        return {"framework": "vue", "adapter": "VuePreview", "root": str(app_root), "is_static": False}
    if any((app_root / f).exists() for f in ("vite.config.js", "vite.config.ts", "vite.config.mjs")) or "react" in deps:
        fw = "fullstack" if (has_be_py or be_dir) else "react_vite"
        return {"framework": fw, "adapter": "FullStackPreview" if fw == "fullstack" else "ReactPreview", "root": str(app_root), "backend_root": str(be_dir) if be_dir else None, "is_static": False}
    if has_be_py:
        entry = next((f for f in ("main.py", "app/main.py", "server.py") if (be_dir / f).exists()), "main.py")
        return {"framework": "fastapi", "adapter": "FullStackPreview", "root": str(project_dir), "backend_root": str(be_dir), "backend_entry": entry, "is_static": False}
    if has_root_py:
        entry = next((f for f in ("main.py", "app/main.py", "server.py") if (project_dir / f).exists()), "main.py")
        return {"framework": "fastapi", "adapter": "FullStackPreview", "root": str(project_dir), "backend_root": str(project_dir), "backend_entry": entry, "is_static": False}
    if "express" in deps or (project_dir / "server.js").exists():
        entry = "server.js" if (project_dir / "server.js").exists() else str(pkg.get("main") or "index.js")
        return {"framework": "express", "adapter": "FullStackPreview", "root": str(app_root), "backend_entry": entry, "is_static": False}

    return {"framework": "static_html", "adapter": "StaticHTMLPreview", "root": str(fe_dir or project_dir), "is_static": True}


class PreviewManager:
    """Manages real framework preview server processes per task_id."""

    def __init__(self) -> None:
        self._servers: dict[str, dict[str, Any]] = {}

    def status(self, task_id: str) -> dict[str, Any] | None:
        info = self._servers.get(task_id)
        if not info:
            return None
        proc = info["proc"]
        running = proc.poll() is None
        log_tail = info["log"].read_text("utf-8", errors="replace")[-3000:] if info["log"].exists() else ""
        return {
            "task_id": task_id,
            "framework": info["framework"],
            "adapter": info["adapter"],
            "port": info["port"],
            "pid": proc.pid,
            "running": running,
            "returncode": proc.poll(),
            "preview_url": f"/api/preview/{info['port']}/",
            "log_tail": log_tail,
        }

    def start(self, task_id: str, project_dir: Path, timeout_sec: float = 20.0) -> dict[str, Any]:
        existing = self.status(task_id)
        if existing and existing["running"]:
            return existing

        det = detect_framework(project_dir)
        fw = det["framework"]
        if fw == "static_html":
            return {**det, "task_id": task_id, "running": False, "preview_url": f"/api/tasks/{task_id}/preview/"}

        port = _alloc_free_port()
        log_path = project_dir / f".preview_{task_id}.log"
        cwd = Path(det.get("backend_root") or det["root"])
        env = {**os.environ, "PORT": str(port), "HOST": "127.0.0.1"}
        # Strip sensitive provider keys from generated app subprocess env
        for secret_k in ("NVIDIA_API_KEY", "CLERK_SECRET_KEY", "NEURO_WORKER_TOKEN", "JWT_SECRET"):
            env.pop(secret_k, None)

        venv_uv = project_dir / ".venv" / "bin" / "uvicorn"
        sys_uv = Path("/data/workspace/neuro/backend/.venv/bin/uvicorn")
        uv_bin = str(venv_uv if venv_uv.exists() else (sys_uv if sys_uv.exists() else "uvicorn"))

        if fw == "fastapi":
            import shutil
            req_file = next((cwd / f for f in ("requirements.txt", "../requirements.txt") if (cwd / f).exists()), None)
            uv_pkg = shutil.which("uv")
            venv_py = project_dir / ".venv" / "bin" / "python"
            if req_file and uv_pkg and venv_py.exists():
                subprocess.run([uv_pkg, "pip", "install", "--python", str(venv_py), "-r", str(req_file)], cwd=str(cwd), capture_output=True, timeout=60)
            mod = str(det.get("backend_entry", "main.py")).replace("/", ".").removesuffix(".py")
            cmd = [uv_bin, f"{mod}:app", "--host", "127.0.0.1", "--port", str(port)]
        elif fw == "nextjs":
            cmd = ["npm", "run", "dev", "--", "--hostname", "127.0.0.1", "--port", str(port)]
            cwd = Path(det["root"])
        elif fw in ("react_vite", "vue", "fullstack"):
            cmd = ["npm", "run", "dev", "--", "--host", "127.0.0.1", "--port", str(port)]
            cwd = Path(det["root"])
        elif fw == "angular":
            cmd = ["npx", "ng", "serve", "--host", "127.0.0.1", "--port", str(port)]
            cwd = Path(det["root"])
        elif fw == "express":
            cmd = ["node", str(det.get("backend_entry", "server.js"))]
            cwd = Path(det["root"])
        else:
            raise RuntimeError(f"Unsupported framework for runtime launch: {fw}")

        f_log = open(log_path, "w", encoding="utf-8")
        proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=f_log, stderr=subprocess.STDOUT)
        self._servers[task_id] = {
            "proc": proc,
            "port": port,
            "framework": fw,
            "adapter": det["adapter"],
            "log": log_path,
            "file": f_log,
        }

        deadline = time.time() + timeout_sec
        ready = False
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                r = httpx.get(f"http://127.0.0.1:{port}/", timeout=1.0)
                if r.status_code < 500:
                    ready = True
                    break
            except Exception:
                time.sleep(0.35)

        st = self.status(task_id) or {}
        st["ready"] = ready
        return st

    def stop(self, task_id: str) -> dict[str, Any]:
        info = self._servers.pop(task_id, None)
        if not info:
            return {"stopped": False, "detail": "No active preview server"}
        if info["proc"].poll() is None:
            info["proc"].terminate()
            try:
                info["proc"].wait(timeout=5)
            except Exception:
                info["proc"].kill()
        try:
            info["file"].close()
        except Exception:
            pass
        return {"stopped": True, "task_id": task_id, "port": info["port"]}


preview_manager = PreviewManager()
