from __future__ import annotations

import base64
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from fastapi import HTTPException
from playwright.async_api import Browser, Page, Playwright, async_playwright


@dataclass
class BrowserSession:
    session_id: str
    owner_id: str
    playwright: Playwright
    browser: Browser
    page: Page
    current_url: str = "about:blank"
    title: str = "New Tab"
    history: list[str] = field(default_factory=list)


_sessions: dict[str, BrowserSession] = {}
MAX_GLOBAL_SESSIONS = 2


def _validate_public_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="Only http/https URLs are supported")
    host = (parsed.hostname or "").lower()
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.startswith(("10.", "192.168.", "169.254.")):
        raise HTTPException(status_code=403, detail="Private/local network URLs are blocked")
    return url.strip()


async def create_browser_session(owner_id: str, initial_url: str | None = None) -> dict[str, Any]:
    # Close any existing session for this owner to keep RAM bounded
    for sid, sess in list(_sessions.items()):
        if sess.owner_id == owner_id:
            await close_browser_session(owner_id, sid)

    if len(_sessions) >= MAX_GLOBAL_SESSIONS:
        # Evict oldest session
        oldest_sid = next(iter(_sessions))
        oldest = _sessions[oldest_sid]
        await close_browser_session(oldest.owner_id, oldest_sid)

    pw = await async_playwright().start()
    browser = await pw.chromium.launch(
        executable_path="/usr/bin/chromium",
        headless=True,
        args=["--no-sandbox", "--disable-dev-shm-usage"],
    )
    page = await browser.new_page(viewport={"width": 1280, "height": 760})
    sid = str(uuid.uuid4())
    sess = BrowserSession(session_id=sid, owner_id=owner_id, playwright=pw, browser=browser, page=page)
    _sessions[sid] = sess

    if initial_url:
        return await perform_browser_action(owner_id, sid, "navigate", url=initial_url)
    shot = await page.screenshot(type="png")
    return {
        "session_id": sid,
        "url": sess.current_url,
        "title": sess.title,
        "screenshot_b64": base64.b64encode(shot).decode("ascii"),
    }


async def perform_browser_action(
    owner_id: str,
    session_id: str,
    action: str,
    url: str | None = None,
    x: int | None = None,
    y: int | None = None,
    text: str | None = None,
    delta_y: int = 400,
) -> dict[str, Any]:
    sess = _sessions.get(session_id)
    if not sess or sess.owner_id != owner_id:
        raise HTTPException(status_code=404, detail="Browser session not found")

    page = sess.page
    if action == "navigate":
        target = _validate_public_url(url or "")
        await page.goto(target, wait_until="domcontentloaded", timeout=20000)
        sess.history.append(target)
    elif action == "click" and x is not None and y is not None:
        await page.mouse.click(x, y)
    elif action == "type" and text is not None:
        await page.keyboard.type(text, delay=20)
        await page.keyboard.press("Enter")
    elif action == "scroll":
        await page.mouse.wheel(0, delta_y)
    elif action == "back":
        await page.go_back(wait_until="domcontentloaded", timeout=15000)
    elif action == "screenshot":
        pass
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported browser action: {action}")

    sess.current_url = page.url
    sess.title = await page.title()
    shot = await page.screenshot(type="png")
    return {
        "session_id": session_id,
        "url": sess.current_url,
        "title": sess.title,
        "screenshot_b64": base64.b64encode(shot).decode("ascii"),
    }


async def close_browser_session(owner_id: str, session_id: str) -> dict[str, bool]:
    sess = _sessions.get(session_id)
    if not sess or sess.owner_id != owner_id:
        raise HTTPException(status_code=404, detail="Browser session not found")
    _sessions.pop(session_id, None)
    try:
        await sess.browser.close()
    except Exception:
        pass
    try:
        await sess.playwright.stop()
    except Exception:
        pass
    return {"closed": True}


def list_user_browser_sessions(owner_id: str) -> list[dict[str, Any]]:
    return [
        {"session_id": s.session_id, "url": s.current_url, "title": s.title}
        for s in _sessions.values()
        if s.owner_id == owner_id
    ]
