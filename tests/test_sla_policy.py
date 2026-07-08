"""Unit tests for the SLA anchor (F18) — the pure sla_policy function, no DB.

An escalation raises priority to urgent and stamps escalated_at; the urgent 24h clock must measure
from COALESCE(escalated_at, opened_at) so escalating an aged issue does not retroactively born-breach
it. Non-urgent priorities always measure from opened_at.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from domains.acme.sla_policy import evaluate_sla

pytestmark = pytest.mark.unit

_UTC = timezone.utc


def test_urgent_sla_anchors_to_the_escalation_not_opened_at():
    t0 = datetime(2020, 1, 1, tzinfo=_UTC)
    now = t0 + timedelta(hours=30)  # 30h since opened — past the 24h urgent target
    escalated = t0 + timedelta(hours=29)  # but escalated only 1h ago

    anchored = evaluate_sla(priority="urgent", opened_at=t0, escalated_at=escalated, now=now)
    assert anchored["breached"] is False, "1h since escalation is within the 24h urgent target"
    assert anchored["remaining_hours"] > 0

    # A natively-urgent issue that was NEVER escalated still measures from opened_at.
    born = evaluate_sla(priority="urgent", opened_at=t0, escalated_at=None, now=now)
    assert born["breached"] is True


def test_non_urgent_priority_ignores_the_escalation_anchor():
    t0 = datetime(2020, 1, 1, tzinfo=_UTC)
    now = t0 + timedelta(hours=100)  # 100h since opened — past the 72h high target
    # A stray escalated_at must not shorten a non-urgent clock.
    r = evaluate_sla(priority="high", opened_at=t0, escalated_at=now, now=now)
    assert r["breached"] is True
