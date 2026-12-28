from __future__ import annotations

import asyncio
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator

import httpx
from fastapi import HTTPException

from .config import get_settings
from .db import db_session, utc_now

NVIDIA_MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "qwen/qwen4-35b-a3b",
        "name": "Qwen 4 35B A3B",
        "provider": "nvidia",
        "context_window": 128000,
        "supports_streaming": True,
        "supports_tools": True,
        "supports_json": True,
        "est_cost_per_1k_tokens_usd": 0.0005,
    },
    {
        "id": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "name": "NVIDIA Nemotron 3.5 Lightning 30B",
        "provider": "nvidia",
        "context_window": 128000,
        "supports_streaming": True,
        "supports_tools": True,
        "supports_json": True,
        "est_cost_per_1k_tokens_usd": 0.0004,
    },
    {
        "id": "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "name": "NVIDIA Nemotron 3.5 Super 120B",
        "provider": "nvidia",
        "context_window": 128000,
        "supports_streaming": True,
        "supports_tools": True,
        "supports_json": True,
        "est_cost_per_1k_tokens_usd": 0.001,
    },
]



def select_auto_model(mode: str = "agent", prompt: str = "") -> str:
    """Automatically route to the best verified NVIDIA NIM model for the task.

    - Coding / full-stack / debugging / scripts -> qwen/qwen4-35b-a3b
    - Deep research / slides / reports / architecture / analysis -> nvidia/nemotron-3.5-super-vl-120b-a12b
    - Short lightweight chat / Q&A -> nvidia/nemotron-3.5-lightning-30b-a3b
    """
    m = (mode or "agent").lower()
    p = (prompt or "").lower()
    coding_kw = ("app", "website", "api", "code", "react", "next", "fastapi", "python", "node", "sql", "database", "debug", "fix", "test", "script", "terminal")
    research_kw = ("research", "report", "presentation", "slides", "pptx", "docx", "pdf", "analyze", "analyse", "compare", "architecture", "strategy", "design", "diagram", "xlsx", "excel")

    if m in ("build", "fullstack", "code") or any(k in p for k in coding_kw):
        return "qwen/qwen4-35b-a3b"
    if m in ("research", "plan") or any(k in p for k in research_kw) or len(p) >= 300:
        return "nvidia/nemotron-3.5-super-vl-120b-a12b"
    if m == "chat" or (len(p) < 160 and not any(k in p for k in coding_kw + research_kw)):
        return "nvidia/nemotron-3.5-lightning-30b-a3b"
    return "qwen/qwen4-35b-a3b"


@dataclass
class AIResponse:
    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    tool_calls: list[dict[str, Any]] | None = None


class AIProvider(ABC):
    @abstractmethod
    async def complete(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        tools: list[dict[str, Any]] | None = None,
    ) -> AIResponse:
        ...


def get_model_info(model_id: str) -> dict[str, Any]:
    for m in NVIDIA_MODEL_CATALOG:
        if m["id"] == model_id:
            return m
    return {
        "id": model_id,
        "name": model_id,
        "provider": "nvidia",
        "context_window": 32768,
        "supports_streaming": True,
        "supports_tools": False,
        "supports_json": False,
        "est_cost_per_1k_tokens_usd": 0.001,
    }


def check_and_consume_quota(user_id: str, tokens_to_add: int = 0) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    with db_session() as conn:
        row = conn.execute(
            "SELECT token_quota_daily, tokens_used_today, quota_reset_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="User not found")
        reset_at = datetime.fromisoformat(row["quota_reset_at"])
        used = int(row["tokens_used_today"])
        quota = int(row["token_quota_daily"])
        if now >= reset_at:
            used = 0
            next_reset = (now + timedelta(days=1)).isoformat()
            conn.execute(
                "UPDATE users SET tokens_used_today = 0, quota_reset_at = ?, updated_at = ? WHERE id = ?",
                (next_reset, utc_now(), user_id),
            )
        if used >= quota:
            raise HTTPException(status_code=429, detail="Daily AI token quota exceeded")
        if tokens_to_add > 0:
            used += tokens_to_add
            conn.execute(
                "UPDATE users SET tokens_used_today = ?, updated_at = ? WHERE id = ?",
                (used, utc_now(), user_id),
            )
        return {"quota": quota, "used": used, "remaining": max(0, quota - used)}


class NvidiaAIProvider(AIProvider):
    def __init__(self, api_key: str | None = None, base_url: str | None = None, default_model: str | None = None):
        s = get_settings()
        self.api_key = (api_key if api_key is not None else s.NVIDIA_API_KEY).strip()
        self.base_url = (base_url or s.NVIDIA_BASE_URL).rstrip("/")
        self.default_model = (default_model or s.NVIDIA_MODEL).strip()

    def is_configured(self) -> bool:
        return bool(self.api_key)

    async def complete(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        tools: list[dict[str, Any]] | None = None,
    ) -> AIResponse:
        if not self.api_key:
            raise HTTPException(
                status_code=503,
                detail="NVIDIA_API_KEY is not configured on the server. Add your key from https://build.nvidia.com/ to /data/workspace/neuro/.env.",
            )

        selected_model = (model or self.default_model).strip()
        model_info = get_model_info(selected_model)

        payload: dict[str, Any] = {
            "model": selected_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools and model_info.get("supports_tools"):
            payload["tools"] = tools

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        last_err: Exception | None = None
        fallback_models = [selected_model, "qwen/qwen4-35b-a3b", "nvidia/nemotron-3.5-lightning-30b-a3b"]
        for attempt in range(3):
            cur_model = fallback_models[min(attempt, len(fallback_models) - 1)]
            payload["model"] = cur_model
            cur_info = get_model_info(cur_model)
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as client:
                    resp = await client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
                if resp.status_code == 401:
                    raise HTTPException(status_code=502, detail="NVIDIA API rejected the configured NVIDIA_API_KEY (401 Unauthorized).")
                if resp.status_code in (404, 429, 502, 503):
                    await asyncio.sleep(1.0 * (attempt + 1))
                    continue
                if resp.status_code >= 400:
                    raise HTTPException(status_code=502, detail=f"NVIDIA API error ({resp.status_code}): {resp.text[:300]}")
                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                usage = data.get("usage") or {}
                pt = int(usage.get("prompt_tokens") or 0)
                ct = int(usage.get("completion_tokens") or 0)
                tt = int(usage.get("total_tokens") or (pt + ct))
                cost = round((tt / 1000.0) * float(cur_info.get("est_cost_per_1k_tokens_usd", 0.001)), 6)
                return AIResponse(
                    content=msg.get("content") or "",
                    model=cur_model,
                    prompt_tokens=pt,
                    completion_tokens=ct,
                    total_tokens=tt,
                    estimated_cost_usd=cost,
                    tool_calls=msg.get("tool_calls"),
                )
            except HTTPException:
                raise
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                last_err = exc
                await asyncio.sleep(1.0 * (attempt + 1))

        raise HTTPException(status_code=504, detail=f"NVIDIA API request failed after retries: {last_err}")

    async def stream(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> AsyncIterator[str]:
        if not self.api_key:
            raise HTTPException(
                status_code=503,
                detail="NVIDIA_API_KEY is not configured on the server.",
            )
        selected_model = (model or self.default_model).strip()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        payload = {
            "model": selected_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as client:
            async with client.stream("POST", f"{self.base_url}/chat/completions", headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    body = await resp.aread()
                    raise HTTPException(status_code=502, detail=f"NVIDIA stream error ({resp.status_code}): {body.decode('utf-8', 'ignore')[:200]}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    raw = line[6:].strip()
                    if raw == "[DONE]":
                        break
                    try:
                        chunk = json.loads(raw)
                        delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content")
                        if delta:
                            yield delta
                    except json.JSONDecodeError:
                        continue
