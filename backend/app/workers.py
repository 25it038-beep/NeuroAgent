from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any

from .ai_provider import NvidiaAIProvider, check_and_consume_quota
from .config import get_settings
from .db import db_session, utc_now
from .permissions import ActionCategory, Permission, TaskPermissionContext
from .tools import (
    tool_browse_url,
    tool_list_files,
    tool_read_file,
    tool_run_command,
    tool_web_search,
    tool_write_file,
)

# Bounded concurrency semaphore
_task_semaphore: asyncio.Semaphore | None = None


def get_task_semaphore() -> asyncio.Semaphore:
    global _task_semaphore
    if _task_semaphore is None:
        _task_semaphore = asyncio.Semaphore(get_settings().MAX_CONCURRENT_TASKS)
    return _task_semaphore


def _extract_json_block(text: str) -> Any:
    cleaned = text.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if m:
        cleaned = m.group(1).strip()
    return json.loads(cleaned)


def _record_step(
    task_id: str,
    owner_id: str,
    step_index: int,
    title: str,
    tool_name: str,
    tool_input: dict[str, Any],
    tool_output: dict[str, Any],
    status: str,
    requires_approval: bool = False,
) -> str:
    step_id = str(uuid.uuid4())
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO task_steps (
                id, task_id, owner_id, step_index, title, tool_name,
                tool_input_json, tool_output_json, status, requires_approval, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                step_id,
                task_id,
                owner_id,
                step_index,
                title[:200],
                tool_name,
                json.dumps(tool_input)[:8000],
                json.dumps(tool_output)[:16000],
                status,
                1 if requires_approval else 0,
                utc_now(),
            ),
        )
    return step_id


async def execute_task(task_id: str, owner_id: str) -> None:
    sem = get_task_semaphore()
    async with sem:
        with db_session() as conn:
            task = conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND owner_id = ?",
                (task_id, owner_id),
            ).fetchone()
            if not task or task["status"] in ("cancelled", "completed"):
                return
            project = conn.execute(
                "SELECT * FROM projects WHERE id = ? AND owner_id = ?",
                (task["project_id"], owner_id),
            ).fetchone()
            memories = [
                dict(r)
                for r in conn.execute(
                    "SELECT memory_type, key, content FROM memories WHERE owner_id = ? AND (project_id IS NULL OR project_id = ?) ORDER BY updated_at DESC LIMIT 8",
                    (owner_id, task["project_id"]),
                ).fetchall()
            ]
            conn.execute(
                "UPDATE tasks SET status = 'planning', updated_at = ? WHERE id = ?",
                (utc_now(), task_id),
            )

        perm_ctx = TaskPermissionContext(owner_id, task['project_id'], task_id, task['mode'])
        provider = NvidiaAIProvider()
        total_tokens = 0
        total_cost = 0.0

        try:
            check_and_consume_quota(owner_id, 0)
            mem_ctx = "\n".join(f"- [{m['memory_type']}] {m['key']}: {m['content']}" for m in memories)

            if task["mode"] == "agent":
                plan_prompt = (
                    "You are NEURO, an autonomous AI agent. Decompose the user's request into 2 to 5 concrete steps.\n"
                    "Available tools: web_search(query), browse_url(url), write_file(rel_path, content), run_command(command), final_answer(summary).\n"
                    "Return ONLY valid JSON: {\"plan\": [{\"title\": \"...\", \"tool\": \"...\", \"input\": {...}, \"requires_approval\": false}]}.\n"
                    f"User memory context:\n{mem_ctx or 'None'}\n\n"
                    f"Task: {task['prompt']}"
                )
                ai_resp = await provider.complete(
                    [{"role": "user", "content": plan_prompt}],
                    model=task["model"],
                    temperature=0.1,
                    max_tokens=2048,
                )
                total_tokens += ai_resp.total_tokens
                total_cost += ai_resp.estimated_cost_usd
                check_and_consume_quota(owner_id, ai_resp.total_tokens)

                try:
                    parsed = _extract_json_block(ai_resp.content)
                    plan = parsed.get("plan", [])
                except Exception:
                    plan = [
                        {
                            "title": "Synthesize research & response",
                            "tool": "write_file",
                            "input": {"rel_path": "report.md", "content": ai_resp.content},
                            "requires_approval": False,
                        }
                    ]

                with db_session() as conn:
                    conn.execute(
                        "UPDATE tasks SET status = 'running', plan_json = ?, tokens_used = ?, estimated_cost_usd = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(plan), total_tokens, total_cost, utc_now(), task_id),
                    )

                collected_outputs: list[str] = []
                for idx, step in enumerate(plan[: get_settings().MAX_TASK_STEPS]):
                    tool_name = step.get("tool", "final_answer")
                    tool_input = step.get("input") or {}
                    title = step.get("title") or f"Step {idx + 1}: {tool_name}"
                    req_approval = bool(step.get("requires_approval", False))

                    if req_approval:
                        step_id = _record_step(task_id, owner_id, idx, title, tool_name, tool_input, {}, "awaiting_approval", True)
                        with db_session() as conn:
                            conn.execute(
                                "UPDATE tasks SET status = 'awaiting_approval', updated_at = ? WHERE id = ?",
                                (utc_now(), task_id),
                            )
                        return

                    out: dict[str, Any] = {}
                    if tool_name == "web_search":
                        perm_ctx.require(Permission.NETWORK_ACCESS, ActionCategory.ROUTINE)
                        out = await tool_web_search(str(tool_input.get("query", task["prompt"])))
                    elif tool_name == "browse_url":
                        perm_ctx.require(Permission.BROWSER_NAVIGATION, ActionCategory.ROUTINE)
                        out = await tool_browse_url(str(tool_input.get("url", "")))
                    elif tool_name == "write_file":
                        perm_ctx.require(Permission.WRITE_PROJECT_FILES, ActionCategory.ROUTINE)
                        out = tool_write_file(
                            owner_id,
                            task["project_id"],
                            str(tool_input.get("rel_path", f"output_{idx}.md")),
                            str(tool_input.get("content", "")),
                            task_id=task_id,
                        )
                    elif tool_name == "run_command":
                        perm_ctx.require(Permission.EXECUTE_COMMANDS, ActionCategory.ROUTINE)
                        out = await tool_run_command(owner_id, task["project_id"], str(tool_input.get("command", "ls")))
                    else:
                        out = {"summary": str(tool_input.get("summary", ""))}

                    collected_outputs.append(f"Step {idx+1} ({tool_name}): {json.dumps(out)[:1500]}")
                    _record_step(task_id, owner_id, idx, title, tool_name, tool_input, out, "completed", False)

                # Final synthesis into report.md
                synth_prompt = (
                    "Summarize the completed task results clearly in Markdown for the user based ONLY on the observed tool outputs below.\n\n"
                    f"Task: {task['prompt']}\n\nTool outputs:\n" + "\n".join(collected_outputs)
                )
                synth_resp = await provider.complete(
                    [{"role": "user", "content": synth_prompt}],
                    model=task["model"],
                    temperature=0.2,
                    max_tokens=2048,
                )
                total_tokens += synth_resp.total_tokens
                total_cost += synth_resp.estimated_cost_usd
                check_and_consume_quota(owner_id, synth_resp.total_tokens)

                tool_write_file(owner_id, task["project_id"], "NEURO_REPORT.md", synth_resp.content, task_id=task_id)
                summary = synth_resp.content

            else:
                # App Builder / Full-Stack mode
                existing_files = tool_list_files(owner_id, task["project_id"])
                build_prompt = (
                    "You are NEURO App Builder & Full-Stack Engineer. Generate a complete, clean, working application.\n"
                    "Return ONLY valid JSON with this exact schema:\n"
                    "{\n"
                    '  "framework": "html-js|nextjs|react|fastapi|python",\n'
                    '  "files": [{"path": "index.html", "content": "..."}],\n'
                    '  "summary": "Brief description of what was built"\n'
                    "}\n"
                    "Always include a runnable `index.html` (or `src/index.html` / `README.md`) so the live preview works immediately, plus clean modular source files.\n"
                    f"Project: {project['name']} ({project['framework']})\n"
                    f"Existing files: {json.dumps(existing_files[:30])}\n"
                    f"Memory context:\n{mem_ctx or 'None'}\n\n"
                    f"Request: {task['prompt']}"
                )
                ai_resp = await provider.complete(
                    [{"role": "user", "content": build_prompt}],
                    model=task["model"],
                    temperature=0.2,
                    max_tokens=4096,
                )
                total_tokens += ai_resp.total_tokens
                total_cost += ai_resp.estimated_cost_usd
                check_and_consume_quota(owner_id, ai_resp.total_tokens)

                with db_session() as conn:
                    conn.execute(
                        "UPDATE tasks SET status = 'running', updated_at = ? WHERE id = ?",
                        (utc_now(), task_id),
                    )

                spec = _extract_json_block(ai_resp.content)
                files = spec.get("files") or []
                written = []
                for idx, f in enumerate(files[:30]):
                    rel = str(f.get("path", f"file_{idx}.txt")).lstrip("/")
                    content = str(f.get("content", ""))
                    res = tool_write_file(owner_id, task["project_id"], rel, content, task_id=task_id)
                    written.append(res)
                _record_step(
                    task_id,
                    owner_id,
                    0,
                    f"Generated {len(written)} application files",
                    "write_file",
                    {"count": len(written)},
                    {"files": [w["rel_path"] for w in written]},
                    "completed",
                    False,
                )
                summary = spec.get("summary") or f"Generated {len(written)} files in project workspace."

            with db_session() as conn:
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'completed', result_summary = ?, tokens_used = ?, estimated_cost_usd = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (summary, total_tokens, round(total_cost, 6), utc_now(), task_id),
                )
        except Exception as exc:
            err_msg = getattr(exc, "detail", None) or str(exc)
            _record_step(task_id, owner_id, 99, "Execution error", "system", {}, {"error": err_msg}, "failed", False)
            with db_session() as conn:
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'failed', error_message = ?, tokens_used = ?, estimated_cost_usd = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (err_msg[:1000], total_tokens, round(total_cost, 6), utc_now(), task_id),
                )
        finally:
            perm_ctx.revoke_all()
