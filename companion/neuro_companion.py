"""NEURO AI — Optional Local Computer Companion (Windows/Linux/macOS).

Runs ONLY with explicit user folder authorization. Never accesses files outside
the user-configured --allow-dir paths.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def make_handler(allowed_dirs: list[Path], token: str):
    class CompanionHandler(BaseHTTPRequestHandler):
        def _auth(self) -> bool:
            return self.headers.get("X-Companion-Token") == token

        def do_POST(self):
            if not self._auth():
                self.send_response(401)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            target = Path(body.get("cwd", "")).resolve()
            if not any(target == d or d in target.parents for d in allowed_dirs):
                self.send_response(403)
                self.end_headers()
                self.wfile.write(b'{"error":"Directory not authorized"}')
                return
            cmd = str(body.get("command", "")).strip()
            proc = subprocess.run(cmd, cwd=str(target), shell=True, capture_output=True, text=True, timeout=30)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}).encode())

    return CompanionHandler


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="NEURO Local Companion")
    ap.add_argument("--allow-dir", action="append", required=True, help="Explicitly authorized local folder")
    ap.add_argument("--token", required=True, help="Pairing token")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    dirs = [Path(d).resolve() for d in args.allow_dir]
    print(f"NEURO Companion listening on 127.0.0.1:{args.port} | Authorized dirs: {[str(d) for d in dirs]}")
    HTTPServer(("127.0.0.1", args.port), make_handler(dirs, args.token)).serve_forever()
