"""Shared skill preamble (F23).

`escalation_summary` and `sla_status` open with the SAME seven steps: resolve the customer via
`get_customer_profile`, apply the identical `found=False` early-return contract, take the
DB-resolved name (never the raw arg — a fuzzy-matched typo would otherwise miss the exact issue
lookup), fan out to `get_open_issues`, `raise` on the resolved-but-not-found internal
inconsistency, and merge both tools' row-ids into the running grounding set. That preamble was
duplicated verbatim; extracting it here means a future change to the found-false / raise / grounding
semantics lands in ONE place and the two skills can never drift. Each skill keeps only its own
per-issue projection.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.skills.base import ToolInvoker
from core.tools.base import ToolResult, merge_row_ids


@dataclass
class CustomerIssues:
    """The preamble's result. When `not_found` is set it is the standard early-return `ToolResult`
    (identical across both skills) and the other fields are empty; otherwise `not_found` is None and
    `profile_data` / `resolved_name` / `open_issues` are populated."""

    not_found: ToolResult | None = None
    profile_data: dict[str, Any] = field(default_factory=dict)
    resolved_name: str = ""
    open_issues: list[dict[str, Any]] = field(default_factory=list)


def resolve_customer_open_issues(
    invoke: ToolInvoker, customer_name: str, grounded: dict[str, list[int]]
) -> CustomerIssues:
    """Steps 1-7 shared by escalation_summary + sla_status.

    Merges profile + open-issue row-ids into `grounded` (mutated in place). Returns a
    `CustomerIssues`: check `.not_found` first and return it if set, else read `.profile_data`,
    `.resolved_name`, `.open_issues`.
    """
    profile = invoke("get_customer_profile", {"customer_name": customer_name})
    if not profile.found:
        # Preserve the ambiguity candidates get_customer_profile surfaced, so a skill reports the
        # SAME "multiple customers match" disambiguation as the direct tools — not a bare "no match"
        # for a name that is actually ambiguous (consistency across the estate; the presenter keys
        # its notice off `candidates`).
        pdata = profile.data or {}
        return CustomerIssues(
            not_found=ToolResult(
                found=False,
                data={"customer": customer_name, "candidates": pdata.get("candidates")},
                error=profile.error or "no matching customer",
            ),
            resolved_name=customer_name,
        )
    merge_row_ids(grounded, profile.row_ids)
    profile_data = profile.data or {}
    # Resolve the customer identity ONCE. Every downstream access uses the DB-resolved exact name,
    # NEVER the raw arg — a fuzzy-matched typo (get_customer_profile resolves it) would otherwise
    # miss the exact issue lookup and silently report zero exposure for a customer who is escalating.
    resolved_name = profile_data.get("name") or customer_name

    issues_result = invoke("get_open_issues", {"customer_name": resolved_name})
    if not issues_result.found:
        # Profile resolved a customer but the issue lookup didn't find them — an internal
        # inconsistency. Fail loudly (audited ERROR) rather than answer falsely-Low / zero-exposure.
        raise ValueError(f"resolved customer {resolved_name!r} not found by get_open_issues")
    merge_row_ids(grounded, issues_result.row_ids)
    open_issues = (issues_result.data or {}).get("open_issues", [])
    return CustomerIssues(
        profile_data=profile_data, resolved_name=resolved_name, open_issues=open_issues
    )
