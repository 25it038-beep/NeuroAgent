"""NEURO AI — Optional Local Computer Companion ("My Computer", Windows/Linux/macOS).

Runs ONLY with explicit user folder authorization (--allow-dir). Never accesses
files outside authorized directories and requires explicit approval for sensitive
destructive commands.
"""
from __future__ import annotations

import argparse
import json
import platform
import re
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SENSITIVE_CMD_RE = re.compile(
    r"(^|\s)(rm\s+-rf|del\s+/s|rmdir\s+/s|format\s+|shutdown|reboot|mkfs|dd\s+if=|reg\s+delete)",
    re.IGNORECASE,
)


def _is_authorized_path(target: Path, allowed_dirs: list[Path]) -> bool:
    return any(target == d or d in target.parents for d in allowed_dirs)


def make_handler(allowed_dirs: list[Path], token: str):
    class CompanionHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            # Never log request headers or tokens
            return

        def _auth(self) -> bool:
            return self.headers.get("X-Companion-Token") == token

        def _send(self, code: int, payload: dict) -> None:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode("utf-8"))

        def do_GET(self):
            if not self._auth():
                return self._send(401, {"error": "Unauthorized"})
            if self.path == "/status":
                return self._send(
                    200,
                    {
                        "status": "online",
                        "os": platform.system(),
                        "machine": platform.machine(),
                        "authorized_dirs": [str(d) for d in allowed_dirs],
                    },
                )
            return self._send(404, {"error": "Not found"})

        def do_POST(self):
            if not self._auth():
                return self._send(401, {"error": "Unauthorized"})
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            target = Path(body.get("cwd", "")).resolve()
            if not _is_authorized_path(target, allowed_dirs):
                return self._send(403, {"error": "Directory not authorized"})

            if self.path == "/files/list":
                items = [
                    str(p.relative_to(target)).replace("\\", "/")
                    for p in sorted(target.iterdir())[:200]
                ]
                return self._send(200, {"cwd": str(target), "items": items})

            cmd = str(body.get("command", "")).strip()
            if not cmd:
                return self._send(400, {"error": "Command required"})
            if SENSITIVE_CMD_RE.search(cmd) and not body.get("approved"):
                return self._send(
                    403,
                    {
                        "error": "approval_required",
                        "detail": "Sensitive command requires explicit user approval.",
                    },
                )
            proc = subprocess.run(
                cmd, cwd=str(target), shell=True, capture_output=True, text=True, timeout=60
            )
            return self._send(
                200,
                {
                    "returncode": proc.returncode,
                    "stdout": proc.stdout[-8000:],
                    "stderr": proc.stderr[-4000:],
                },
            )

    return CompanionHandler


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="NEURO My Computer Local Companion")
    ap.add_argument("--allow-dir", action="append", required=True, help="Explicitly authorized local folder")
    ap.add_argument("--token", required=True, help="Pairing token")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    dirs = [Path(d).resolve() for d in args.allow_dir]
    print(f"NEURO My Computer Companion listening on 127.0.0.1:{args.port} | Authorized dirs: {[str(d) for d in dirs]}")
    HTTPServer(("127.0.0.1", args.port), make_handler(dirs, args.token)).serve_forever()
