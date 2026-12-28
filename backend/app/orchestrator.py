"""NEURO AI — Hierarchical Multi-Agent Parallel Execution Orchestrator.

Dispatches independent specialized sub-agents concurrently via asyncio.gather,
selects models dynamically per agent role via select_auto_model, returns structured
result records, detects file conflicts, and isolates failures so one failing
sub-agent never wipes out completed work from sibling agents.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

from .ai_provider import NvidiaAIProvider, select_auto_model

ROLE_MODE_MAP: dict[str, str] = {
    "researcher": "research",
    "architect": "research",
    "backend": "build",
    "frontend": "build",
    "tester": "agent",
    "security": "research",
    "writer": "agent",
}


async def _run_subagent(
    parent_task_id: str,
    spec: dict[str, Any],
    provider: NvidiaAIProvider,
    sem: asyncio.Semaphore,
    timeout_sec: float = 45.0,
) -> dict[str, Any]:
    agent_id = spec.get("agent_id") or f"agent-{uuid.uuid4().hex[:6]}"
    role = str(spec.get("role") or "agent").lower()
    subtask = str(spec.get("prompt") or "").strip()
    target_files = [str(f) for f in (spec.get("files") or [])]
    model = spec.get("model") or select_auto_model(ROLE_MODE_MAP.get(role, "agent"), subtask)
    t0 = time.monotonic()

    async with sem:
        try:
            resp = await asyncio.wait_for(
                provider.complete(
                    messages=[
                        {"role": "system", "content": f"You are NEURO's specialized '{role}' sub-agent. Return concise, actionable work output."},
                        {"role": "user", "content": subtask},
                    ],
                    model=model,
                    max_tokens=1024,
                ),
                timeout=timeout_sec,
            )
            return {
                "task_id": parent_task_id,
                "agent_id": agent_id,
                "role": role,
                "status": "completed",
                "model": resp.model,
                "work_completed": resp.content,
                "files_created": target_files,
                "errors": [],
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }
        except Exception as exc:
            return {
                "task_id": parent_task_id,
                "agent_id": agent_id,
                "role": role,
                "status": "failed",
                "model": model,
                "work_completed": "",
                "files_created": [],
                "errors": [f"{type(exc).__name__}: {getattr(exc, 'detail', str(exc))}"],
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }


async def run_parallel_orchestration(
    subtasks: list[dict[str, Any]],
    task_id: str | None = None,
    max_concurrency: int = 4,
    provider: NvidiaAIProvider | None = None,
) -> dict[str, Any]:
    """Execute independent sub-agents concurrently with conflict detection."""
    tid = task_id or uuid.uuid4().hex[:12]
    prov = provider or NvidiaAIProvider()
    sem = asyncio.Semaphore(max(1, min(max_concurrency, 8)))
    t0 = time.monotonic()

    results = await asyncio.gather(*[_run_subagent(tid, s, prov, sem) for s in subtasks])

    # Detect file write conflicts across parallel agents
    seen_files: dict[str, str] = {}
    conflicts: list[dict[str, str]] = []
    for r in results:
        for f in r.get("files_created") or []:
            if f in seen_files:
                conflicts.append({"file": f, "agent_a": seen_files[f], "agent_b": r["agent_id"]})
            else:
                seen_files[f] = r["agent_id"]

    completed = sum(1 for r in results if r["status"] == "completed")
    failed = sum(1 for r in results if r["status"] == "failed")
    return {
        "task_id": tid,
        "status": "completed" if failed == 0 else ("partial" if completed > 0 else "failed"),
        "total_agents": len(results),
        "completed": completed,
        "failed": failed,
        "conflicts": conflicts,
        "total_duration_ms": int((time.monotonic() - t0) * 1000),
        "results": list(results),
    }
