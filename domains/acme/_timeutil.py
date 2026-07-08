"""Time helpers — the SINGLE source of the two datetime primitives the domain shares (F24).

`now_utc()` (the current aware-UTC instant) and `to_dt()` (coerce a datetime / ISO-8601 string to
an aware-UTC datetime, `None` on anything else) were previously copy-pasted across four modules
(`sla_policy`, `sla_status`, `escalation_summary`, `tools.definitions`). One definition here, imported
everywhere, makes the "the two surfaces can never drift" guarantee structurally true rather than
aspirational: a future edit to the coercion rule lands in exactly one place.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def now_utc() -> datetime:
    """The current instant as an aware UTC datetime."""
    return datetime.now(timezone.utc)


def to_dt(value: Any) -> datetime | None:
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
