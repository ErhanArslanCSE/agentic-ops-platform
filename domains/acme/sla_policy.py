"""SLA policy — the SINGLE source of truth for internal resolution targets.

Imported by BOTH `get_queue_summary` (the board-wide breach count) and the `sla_status` skill
(per-customer breach detail). Keeping the targets and the breach rule in one pure module means
the two surfaces can never drift — a duplicated SQL `CASE` on one side and Python on the other
would eventually disagree. No DB, no I/O: a pure function of (priority, opened_at, now).

These are the internal RESOLUTION-time targets, deliberately distinct from (and longer than) the
customer-facing first-RESPONSE targets published in the FAQ. `sla_status` keys off resolution.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

# Priority -> internal resolution-time target in HOURS. urgent 24h · high 72h · medium 7d · low 14d.
SLA_TARGETS: dict[str, int] = {
    "urgent": 24,
    "high": 72,
    "medium": 168,
    "low": 336,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_dt(value: Any) -> datetime | None:
    """Coerce a datetime or ISO-8601 string to an aware UTC datetime; None on anything else."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return None


def evaluate_sla(*, priority: str, opened_at: Any, now: datetime | None = None) -> dict[str, Any]:
    """Pure SLA evaluation for one issue.

    Returns ``{priority, target_hours, age_hours, breached, remaining_hours}``. An unknown
    priority or an unparseable ``opened_at`` yields ``breached=False`` with null metrics (never a
    raise) — a signal the caller can surface rather than a crash. ``breached`` is strict
    (``age > target``), matching the seed-contract SLA fixtures.
    """
    now = now or _now()
    target = SLA_TARGETS.get(priority)
    opened = _to_dt(opened_at)
    if target is None or opened is None:
        return {
            "priority": priority,
            "target_hours": target,
            "age_hours": None,
            "breached": False,
            "remaining_hours": None,
        }
    age_hours = (now - opened).total_seconds() / 3600.0
    return {
        "priority": priority,
        "target_hours": target,
        "age_hours": age_hours,
        "breached": age_hours > target,
        "remaining_hours": target - age_hours,
    }
