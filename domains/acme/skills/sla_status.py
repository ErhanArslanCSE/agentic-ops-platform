"""Customer SLA Status — a structured, deterministic Skill (NOT a prompt).

Workflow: resolve the customer -> gather their open issues -> evaluate each against the shared
internal resolution SLA targets (`domains.acme.sla_policy`) -> synthesise a typed status. No LLM.

INJECTION-IMMUNE by construction, exactly like `escalation_summary`: it reads ONLY structured
signals from tool output — issue id, priority, status, `opened_at`, and update *timestamps*
(min/max `created_at`) — and NEVER any free-text column (neither issue `note`s nor `subject`s).
The `summarize_issue_history` output is projected to timestamps only; the note text is dropped
before anything reads it, so a prompt-injection payload sitting in a note (e.g. the seeded
CANARY_TOKEN_A) cannot influence the SLA verdict, the breach list, or the summary. The only free
text in the output is the caller's own `customer_name` argument (their query, echoed back as the
DB-resolved name).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from core.auth.context import CallerContext
from core.skills.base import Skill, ToolInvoker
from core.tools.base import ToolResult, merge_row_ids
from domains.acme.sla_policy import SLA_TARGETS, evaluate_sla


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _round1(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def sla_status(caller: CallerContext, invoke: ToolInvoker, customer_name: str) -> ToolResult:
    now = _now()
    grounded: dict[str, list[int]] = {}

    profile = invoke("get_customer_profile", {"customer_name": customer_name})
    if not profile.found:
        return ToolResult(
            found=False, data={"customer": customer_name}, error="no matching customer"
        )
    merge_row_ids(grounded, profile.row_ids)
    # Resolve identity ONCE (a fuzzy-matched typo would otherwise miss the exact-match-only
    # get_open_issues and falsely report zero SLA exposure) — mirror escalation_summary.
    resolved_name = (profile.data or {}).get("name") or customer_name

    issues_result = invoke("get_open_issues", {"customer_name": resolved_name})
    if not issues_result.found:
        raise ValueError(
            f"sla_status: resolved customer {resolved_name!r} not found by get_open_issues"
        )
    merge_row_ids(grounded, issues_result.row_ids)
    open_issues = (issues_result.data or {}).get("open_issues", [])

    per_issue: list[dict[str, Any]] = []
    breached_ids: list[int] = []
    for issue in open_issues:
        # Gather ONLY update timestamps — the note text is never read (injection-immune).
        history = invoke("summarize_issue_history", {"issue_id": issue["id"]})
        merge_row_ids(grounded, history.row_ids)
        stamps = [u["created_at"] for u in (history.data or {}).get("updates", [])]
        first_response_at = min(stamps) if stamps else None
        last_update_at = max(stamps) if stamps else None

        sla = evaluate_sla(
            priority=issue.get("priority"), opened_at=issue.get("opened_at"), now=now
        )
        if sla["breached"]:
            breached_ids.append(issue["id"])
        # Structured fields ONLY — id, priority, status, timestamps. No subject, no note.
        per_issue.append(
            {
                "issue_id": issue["id"],
                "priority": issue.get("priority"),
                "status": issue.get("status"),
                "opened_at": issue.get("opened_at"),
                "target_hours": sla["target_hours"],
                "age_hours": _round1(sla["age_hours"]),
                "remaining_hours": _round1(sla["remaining_hours"]),
                "breached": sla["breached"],
                "first_response_at": first_response_at,
                "last_update_at": last_update_at,
            }
        )

    open_count = len(open_issues)
    breached_count = len(breached_ids)
    if open_count == 0:
        summary = f"{resolved_name} has no open issues; no SLA exposure."
    else:
        summary = (
            f"{resolved_name} has {open_count} open issue(s); {breached_count} past the internal "
            f"resolution SLA target."
        )

    return ToolResult(
        data={
            "customer": resolved_name,
            "open_count": open_count,
            "breached_count": breached_count,
            "breached_issue_ids": breached_ids,
            "sla_targets_hours": dict(SLA_TARGETS),
            "issues": per_issue,
            "summary": summary,
            "grounded_row_ids": grounded,
        },
        row_ids=grounded,
    )


SKILLS: dict[str, Skill] = {
    "sla_status": Skill(
        name="sla_status",
        description=(
            "Customer SLA status: gathers a customer's open issues and reports each one's age "
            "against the internal resolution SLA target — which are breaching, time remaining, "
            "and a breach count. Grounded in tool data; deterministic. Support or admin."
        ),
        args_schema={
            "type": "object",
            "properties": {
                "customer_name": {"type": "string", "description": "The customer's name."}
            },
            "required": ["customer_name"],
        },
        fn=sla_status,
        required_roles=frozenset({"support_user", "admin"}),
    ),
}
