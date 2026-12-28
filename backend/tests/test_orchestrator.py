"""Real unit tests for Multi-Agent Parallel Orchestrator."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from app.orchestrator import run_parallel_orchestration


class _FakeProvider:
    async def complete(self, messages, model=None, max_tokens=1024):
        txt = messages[-1]["content"]
        await asyncio.sleep(0.15)
        if "FAIL_ME" in txt:
            raise RuntimeError("Simulated provider error")
        return SimpleNamespace(content=f"Done: {txt}", model=model)


def test_parallel_execution_and_conflict_detection():
    subtasks = [
        {"agent_id": "a-be", "role": "backend", "prompt": "Build API", "files": ["backend/main.py", "shared.py"]},
        {"agent_id": "a-fe", "role": "frontend", "prompt": "Build UI", "files": ["frontend/index.html", "shared.py"]},
        {"agent_id": "a-sec", "role": "security", "prompt": "FAIL_ME", "files": ["sec.md"]},
    ]
    t0 = time.monotonic()
    res = asyncio.run(run_parallel_orchestration(subtasks, max_concurrency=3, provider=_FakeProvider()))
    elapsed = time.monotonic() - t0
    assert elapsed < 0.40, f"Expected concurrent execution, took {elapsed:.2f}s"
    assert res["status"] == "partial"
    assert res["completed"] == 2 and res["failed"] == 1
    assert len(res["conflicts"]) == 1 and res["conflicts"][0]["file"] == "shared.py"
    by_id = {r["agent_id"]: r for r in res["results"]}
    assert by_id["a-be"]["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert by_id["a-sec"]["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
