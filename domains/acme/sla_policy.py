"""SLA policy — the SINGLE source of truth for internal resolution targets.

Imported by BOTH `get_queue_summary` (the board-wide breach count) and the `sla_status` skill
(per-customer breach detail). Keeping the targets and the breach rule in one pure module means
the two surfaces can never drift — a duplicated SQL `CASE` on one side and Python on the other
would eventually disagree. No DB, no I/O: a pure function of (priority, opened_at, now).

These are the internal RESOLUTION-time targets, deliberately distinct from (and longer than) the
customer-facing first-RESPONSE targets published in the FAQ. `sla_status` keys off resolution.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

# The two datetime primitives live in ONE module now (F24) — imported here so both SLA surfaces and
# the skills share the exact same coercion rule (no 4-copy drift).
from domains.acme._timeutil import now_utc as _now
from domains.acme._timeutil import to_dt as _to_dt

# Priority -> internal resolution-time target in HOURS. urgent 24h · high 72h · medium 7d · low 14d.
SLA_TARGETS: dict[str, int] = {
    "urgent": 24,
    "high": 72,
    "medium": 168,
    "low": 336,
}


def evaluate_sla(
    *,
    priority: str,
    opened_at: Any,
    escalated_at: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Pure SLA evaluation for one issue.

    Returns ``{priority, target_hours, age_hours, breached, remaining_hours}``. An unknown
    priority or an unparseable ``opened_at`` yields ``breached=False`` with null metrics (never a
    raise) — a signal the caller can surface rather than a crash. ``breached`` is strict
    (``age > target``), matching the seed-contract SLA fixtures.

    SLA anchor (F18): an escalation raises priority to ``urgent`` and stamps ``escalated_at``. The
    urgent clock therefore measures from ``COALESCE(escalated_at, opened_at)`` — escalating an aged
    issue must NOT retroactively born-breach it against the 24h urgent target the instant it is
    escalated. Non-urgent priorities always measure from ``opened_at``.
    """
    now = now or _now()
    target = SLA_TARGETS.get(priority)
    anchor = _to_dt(opened_at)
    if priority == "urgent":
        escalated = _to_dt(escalated_at)
        if escalated is not None:
            anchor = escalated
    if target is None or anchor is None:
        return {
            "priority": priority,
            "target_hours": target,
            "age_hours": None,
            "breached": False,
            "remaining_hours": None,
        }
    age_hours = (now - anchor).total_seconds() / 3600.0
    return {
        "priority": priority,
        "target_hours": target,
        "age_hours": age_hours,
        "breached": age_hours > target,
        "remaining_hours": target - age_hours,
    }
