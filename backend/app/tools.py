from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import os
import resource
import shlex
import subprocess
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import HTTPException

from .config import get_settings
from .db import db_session, utc_now
from .injection_guard import isolate_untrusted_content, redact_secrets
from .security import atomic_write_bytes, is_secret_filename, safe_resolve_workspace_path

ALLOWED_COMMAND_PREFIXES = {
    "python3",
    "python",
    "node",
    "npm",
    "npx",
    "pytest",
    "ls",
    "cat",
    "wc",
    "git",
}

BLOCKED_SUBSTRINGS = {"&&", "||", ";", "`", "$(", ">", "<", "|", "&"}


def _set_subprocess_limits() -> None:
    # 512 MB virtual memory, 30s CPU time
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (30, 30))


async def tool_web_search(query: str, max_results: int = 5) -> dict[str, Any]:
    clean_q = query.strip()[:300]
    if not clean_q:
        return {"query": query, "results": []}
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(clean_q)}"
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) NEURO-Agent/1.0"}
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(url, headers=headers)
    soup = BeautifulSoup(resp.text, "lxml")
    results = []
    for item in soup.select(".result")[:max_results]:
        a = item.select_one(".result__a")
        snippet = item.select_one(".result__snippet")
        if a:
            results.append({
                "title": a.get_text(strip=True),
                "url": a.get("href", ""),
                "snippet": isolate_untrusted_content(snippet.get_text(strip=True) if snippet else "", a.get("href", "search"))["safe_text"],
            })
    return {"query": clean_q, "count": len(results), "results": results}


async def tool_browse_url(url: str) -> dict[str, Any]:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="Only http/https URLs are supported")
    # Block SSRF to local/private networks
    host = (parsed.hostname or "").lower()
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.startswith(("10.", "192.168.", "169.254.")):
        raise HTTPException(status_code=403, detail="Access to private/local network addresses is blocked")

    # Try Playwright Chromium on-demand, fallback to httpx
    try:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path="/usr/bin/chromium",
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            try:
                page = await browser.new_page()
                await page.goto(url, wait_until="domcontentloaded", timeout=20000)
                title = await page.title()
                text = await page.evaluate("() => document.body ? document.body.innerText.slice(0, 8000) : ''")
                iso = isolate_untrusted_content(text, url)
                return {"url": url, "title": title, "engine": "playwright-chromium", "injection_detected": iso["injection_detected"], "text": iso["safe_text"]}
            finally:
                await browser.close()
    except Exception:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(url, headers={"User-Agent": "NEURO-Agent/1.0"})
        soup = BeautifulSoup(resp.text, "lxml")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        title = soup.title.get_text(strip=True) if soup.title else ""
        text = " ".join(soup.get_text(" ", strip=True).split())[:8000]
        iso = isolate_untrusted_content(text, url)
        return {"url": url, "title": title, "engine": "httpx-fallback", "injection_detected": iso["injection_detected"], "text": iso["safe_text"]}


def register_artifact(owner_id: str, project_id: str, rel_path: str, task_id: str | None = None) -> dict[str, Any]:
    target = safe_resolve_workspace_path(owner_id, project_id, rel_path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Artifact file not found")
    data = target.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    mime, _ = mimetypes.guess_type(target.name)
    mime_type = mime or "application/octet-stream"
    artifact_id = str(uuid.uuid4())
    now = utc_now()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO artifacts (id, owner_id, project_id, task_id, filename, rel_path, mime_type, size_bytes, sha256, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(owner_id, project_id, rel_path) DO UPDATE SET
                task_id = excluded.task_id,
                mime_type = excluded.mime_type,
                size_bytes = excluded.size_bytes,
                sha256 = excluded.sha256,
                created_at = excluded.created_at
            """,
            (artifact_id, owner_id, project_id, task_id, target.name, rel_path, mime_type, len(data), sha, now),
        )
        row = conn.execute(
            "SELECT * FROM artifacts WHERE owner_id = ? AND project_id = ? AND rel_path = ?",
            (owner_id, project_id, rel_path),
        ).fetchone()
    return dict(row)


def tool_write_file(owner_id: str, project_id: str, rel_path: str, content: str, task_id: str | None = None) -> dict[str, Any]:
    if is_secret_filename(rel_path):
        raise HTTPException(status_code=403, detail="Writing secret or .env files is blocked")
    target = safe_resolve_workspace_path(owner_id, project_id, rel_path)
    atomic_write_bytes(target, content.encode("utf-8"))
    art = register_artifact(owner_id, project_id, rel_path, task_id=task_id)
    return {"rel_path": rel_path, "size_bytes": art["size_bytes"], "sha256": art["sha256"], "artifact_id": art["id"]}


def tool_read_file(owner_id: str, project_id: str, rel_path: str) -> dict[str, Any]:
    target = safe_resolve_workspace_path(owner_id, project_id, rel_path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found in project workspace")
    text = target.read_text("utf-8", errors="replace")[:50000]
    return {"rel_path": rel_path, "content": text}


def tool_list_files(owner_id: str, project_id: str) -> list[dict[str, Any]]:
    base = safe_resolve_workspace_path(owner_id, project_id, "")
    files: list[dict[str, Any]] = []
    for p in sorted(base.rglob("*")):
        if p.is_file() and "node_modules" not in p.parts and ".venv" not in p.parts and ".git" not in p.parts:
            rel = str(p.relative_to(base)).replace("\\", "/")
            files.append({"rel_path": rel, "size_bytes": p.stat().st_size})
    return files


async def tool_run_command(owner_id: str, project_id: str, command: str) -> dict[str, Any]:
    from .docker_sandbox import run_in_docker_sandbox
    res = await run_in_docker_sandbox(owner_id, project_id, command)
    res['stdout'] = redact_secrets(res.get('stdout', ''))
    res['stderr'] = redact_secrets(res.get('stderr', ''))
    return res
