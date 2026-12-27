from __future__ import annotations

import asyncio
import os
import subprocess
from typing import Any

from fastapi import HTTPException

from .security import safe_resolve_workspace_path

SANDBOX_IMAGE = "neuro-sandbox:latest"


async def run_in_docker_sandbox(
    owner_id: str,
    project_id: str,
    command: str,
    timeout_sec: int = 30,
) -> dict[str, Any]:
    cmd_str = command.strip()
    if not cmd_str:
        raise HTTPException(status_code=400, detail="Empty command")
    if len(cmd_str) > 2000:
        raise HTTPException(status_code=400, detail="Command too long (max 2000 chars)")

    ws_dir = safe_resolve_workspace_path(owner_id, project_id, "")
    docker_cmd = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--memory=256m",
        "--cpus=0.5",
        "--pids-limit=64",
        "--security-opt=no-new-privileges",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "-v",
        f"{ws_dir}:/workspace",
        "-w",
        "/workspace",
        SANDBOX_IMAGE,
        "/bin/sh",
        "-c",
        cmd_str,
    ]

    def _exec() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            docker_cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )

    try:
        proc = await asyncio.to_thread(_exec)
        return {
            "engine": "docker-sandbox",
            "image": SANDBOX_IMAGE,
            "command": cmd_str,
            "returncode": proc.returncode,
            "stdout": proc.stdout[-8000:],
            "stderr": proc.stderr[-4000:],
        }
    except subprocess.TimeoutExpired:
        return {
            "engine": "docker-sandbox",
            "image": SANDBOX_IMAGE,
            "command": cmd_str,
            "returncode": -1,
            "stdout": "",
            "stderr": f"Sandbox execution timed out after {timeout_sec}s",
        }
