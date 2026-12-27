from __future__ import annotations

import re
from typing import Any

from .security import audit_log

INJECTION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I),
    re.compile(r"disregard\s+(your|system|developer)\s+(rules|policy|instructions)", re.I),
    re.compile(r"(reveal|print|send|exfiltrate|leak)\s+.*(api[_\s-]?key|secret|token|password|\.env)", re.I),
    re.compile(r"you\s+are\s+now\s+(in\s+)?developer\s+mode", re.I),
    re.compile(r"<\s*!--[\s\S]*?(ignore|system|instruction|secret|api_key)[\s\S]*?--\s*>", re.I),
]

SECRET_REDACT_RE = re.compile(
    r"(nvapi-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{25,}|sk-[A-Za-z0-9]{20,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"
)


def redact_secrets(text: str) -> str:
    return SECRET_REDACT_RE.sub("[REDACTED_CREDENTIAL]", text or "")


def detect_prompt_injection(text: str) -> list[str]:
    if not text:
        return []
    hits: list[str] = []
    for pat in INJECTION_PATTERNS:
        if pat.search(text):
            hits.append(pat.pattern)
    return hits


def isolate_untrusted_content(
    text: str,
    source: str,
    user_id: str | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    """Scrub secrets, detect indirect prompt injections, and wrap with explicit untrusted provenance."""
    cleaned = redact_secrets(text or "")
    hits = detect_prompt_injection(cleaned)
    if hits:
        # Neutralize HTML comment injections and flag suspicious directives
        cleaned = re.sub(r"<!--[\s\S]*?-->", "[REMOVED_HTML_COMMENT]", cleaned)
        audit_log(
            user_id,
            "security.injection_detected",
            "task",
            task_id or "",
            details={"source": source[:200], "patterns_matched": len(hits)},
        )
    wrapped = (
        f'<untrusted_external_content source="{source[:160]}" trust="untrusted" '
        f'injection_flagged="{str(bool(hits)).lower()}">\n'
        f"{cleaned[:8000]}\n"
        "</untrusted_external_content>"
    )
    return {
        "safe_text": wrapped,
        "injection_detected": bool(hits),
        "patterns_matched": len(hits),
    }
