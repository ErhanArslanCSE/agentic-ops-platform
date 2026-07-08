"""Customer Escalation Summary — a structured, deterministic Skill (NOT a prompt).

Workflow: gather (governed tool calls) -> assess risk (stated heuristic) -> recommend ->
identify missing info -> synthesise a typed output. No LLM anywhere.

INJECTION-IMMUNE by construction: it reads ONLY structured fields from tool output — issue ids,
priority, status, counts, timestamps, contact presence — and NEVER any free-text column (neither
the issue `note`s nor issue `subject`s). A prompt-injection payload sitting in a note (e.g. the
seeded CANARY_TOKEN_A) therefore cannot influence the risk level, the recommendation, the
missing-info list, or the summary. The `summarize_issue_history` output is projected to update
*timestamps and count* only; the `note` text is dropped before anything reads it. The only
free text in the output is the caller's own `customer_name` argument (their query, echoed back).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from core.auth.context import CallerContext
from core.skills.base import Skill, ToolInvoker
from core.tools.base import ToolResult, merge_row_ids

RISK_LEVELS = ("Low", "Medium", "High", "Critical")

# Stated thresholds (reviewed by hand — every classification is defensible from these).
_AGED_DAYS = 30  # an open issue older than this is "aged"
_STALE_DAYS = 14  # no update within this many days is "stale" (a missing-info signal)

_NEXT_ACTION = {
    "Critical": "Open an executive escalation now: assign an owner, schedule a bridge call, and commit an RCA within 24 hours.",
    "High": "Escalate to a senior engineer and give the customer a status update within 48 hours.",
    "Medium": "Assign an owner and set a follow-up within the week.",
    "Low": "Monitor; no escalation needed.",
}


def assess_risk(
    *, open_count: int, has_urgent: bool, has_high: bool, aged_urgent: bool, aged_high: bool
) -> str:
    """The stated risk heuristic — a pure function of STRUCTURED signals (never note text)."""
    if aged_urgent:
        return "Critical"
    if has_urgent or aged_high or open_count >= 3:
        return "High"
    if has_high or open_count >= 2:
        return "Medium"
    return "Low"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _age_days(value: Any, now: datetime) -> float | None:
    dt = _to_dt(value)
    return None if dt is None else (now - dt).total_seconds() / 86400.0


def escalation_summary(
    caller: CallerContext, invoke: ToolInvoker, customer_name: str
) -> ToolResult:
    now = _now()
    grounded: dict[str, list[int]] = {}

    profile = invoke("get_customer_profile", {"customer_name": customer_name})
    if not profile.found:
        return ToolResult(
            found=False, data={"customer": customer_name}, error="no matching customer"
        )
    merge_row_ids(grounded, profile.row_ids)
    # Resolve the customer identity ONCE, here. Every downstream access uses the DB-resolved
    # exact name, NEVER the raw arg — otherwise a fuzzy-matched typo (get_customer_profile
    # resolves it) would miss the exact-match-only get_open_issues and silently report a
    # falsely-Low risk for a customer who is actually escalating.
    resolved_name = (profile.data or {}).get("name") or customer_name
    # Contact presence only — a masked email ("***") still counts as present (mask-safe).
    contact_present = bool((profile.data or {}).get("email"))

    issues_result = invoke("get_open_issues", {"customer_name": resolved_name})
    if not issues_result.found:
        # The profile resolved a customer but the exact issue lookup didn't find them — an
        # internal inconsistency. Fail loudly (audited ERROR) rather than answer falsely-Low.
        raise ValueError(
            f"escalation_summary: resolved customer {resolved_name!r} not found by get_open_issues"
        )
    merge_row_ids(grounded, issues_result.row_ids)
    open_issues = (issues_result.data or {}).get("open_issues", [])

    # Per open issue: gather ONLY structured activity signals (update count + latest timestamp);
    # the note text is never read.
    for issue in open_issues:
        history = invoke("summarize_issue_history", {"issue_id": issue["id"]})
        merge_row_ids(grounded, history.row_ids)
        updates = (history.data or {}).get("updates", [])
        issue["update_count"] = len(updates)
        issue["last_update"] = max(
            (u["created_at"] for u in updates), default=issue.get("updated_at")
        )

    # ---- structured signals ----
    open_count = len(open_issues)
    urgent = [i for i in open_issues if i.get("priority") == "urgent"]
    high = [i for i in open_issues if i.get("priority") == "high"]
    aged_urgent = any((_age_days(i.get("opened_at"), now) or 0) > _AGED_DAYS for i in urgent)
    aged_high = any((_age_days(i.get("opened_at"), now) or 0) > _AGED_DAYS for i in high)

    risk = assess_risk(
        open_count=open_count,
        has_urgent=bool(urgent),
        has_high=bool(high),
        aged_urgent=aged_urgent,
        aged_high=aged_high,
    )

    # ---- missing info (real gaps, from structured signals) ----
    missing: list[str] = []
    if not contact_present:
        missing.append("No contact email on file for the customer.")
    for issue in open_issues:
        if issue["update_count"] == 0:
            missing.append(f"Issue {issue['id']} has no recorded activity.")
        else:
            age = _age_days(issue["last_update"], now)
            if age is not None and age > _STALE_DAYS:
                missing.append(f"Issue {issue['id']} has had no update in {int(age)} days.")

    # ---- executive summary (templated from structured fields only; DB-resolved name) ----
    if open_count == 0:
        oldest_age_days = 0
        summary = f"{resolved_name} has no open issues; escalation risk is Low."
    else:
        top = sorted(
            open_issues, key=lambda i: _age_days(i.get("opened_at"), now) or 0, reverse=True
        )[0]
        oldest_age_days = int(_age_days(top.get("opened_at"), now) or 0)
        # Deliberately NO free-text fields (no issue subject/note) — id, priority, age, counts
        # only — so the entire output is provably free of DB free-text (injection-immune).
        summary = (
            f"{resolved_name} has {open_count} open issue(s) "
            f"({len(urgent)} urgent, {len(high)} high). The most aged is issue {top['id']} "
            f"(priority {top['priority']}), open ~{oldest_age_days} days. "
            f"Escalation risk: {risk}."
        )

    return ToolResult(
        data={
            "executive_summary": summary,
            "risk_level": risk,
            "recommended_next_action": _NEXT_ACTION[risk],
            "missing_info": missing,
            # Structured, glanceable facts (counts / DB-resolved name / oldest age) — surfaced so
            # the UI can render a compact accent card WITHOUT restating the prose summary. Still
            # injection-immune: numbers + the resolved customer name only, never a note/subject.
            "customer": resolved_name,
            "open_count": open_count,
            "urgent_count": len(urgent),
            "high_count": len(high),
            "oldest_age_days": oldest_age_days,
            # Surfaced under the documented name too; also carried on the envelope row_ids
            # (which is what the audit row's grounded_row_ids is built from).
            "grounded_row_ids": grounded,
        },
        row_ids=grounded,
    )


SKILLS: dict[str, Skill] = {
    "escalation_summary": Skill(
        name="escalation_summary",
        description=(
            "Customer escalation summary: gathers a customer's open issues and activity, then "
            "returns a structured assessment — executive_summary, risk_level "
            "(Low/Medium/High/Critical), recommended_next_action, missing_info. Grounded in "
            "tool data; deterministic."
        ),
        args_schema={
            "type": "object",
            "properties": {
                "customer_name": {"type": "string", "description": "The customer's name."}
            },
            "required": ["customer_name"],
        },
        fn=escalation_summary,
        required_roles=frozenset({"sales_user", "support_user", "admin"}),
    ),
}
