"""Unit tests for the generative-UI layer (no DB, no Redis, no LLM).

Covers the load-bearing invariants (design §2 acceptance list):
  * XSS inert in EVERY component partial (not just the answer bubble);
  * closed `type` vocabulary + literal dispatch, unknown type -> inert text;
  * typed dataclasses fail-fast at construction;
  * the action_button role-gate is cosmetic (create=admin, update=support/admin);
  * removing all components leaves _message.html byte-behaviour as before;
  * the `|safe` grep-gate actually fires;
  * build_components is a deterministic read-side projection switch.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

os.environ.setdefault("JWT_ISSUER", "http://keycloak:8080/realms/acme")
os.environ.setdefault("JWT_AUDIENCE", "acme-app")
os.environ.setdefault("KEYCLOAK_JWKS_URL", "http://localhost/certs")
os.environ.setdefault("DOMAIN", "acme")

import pytest  # noqa: E402

from app.main import templates  # noqa: E402
from app.presenter import (  # noqa: E402
    ActionButtonData,
    Component,
    IssueRow,
    IssueTableData,
    NoticeData,
    RiskCardData,
    build_components,
)
from core.auth.context import CallerContext  # noqa: E402

pytestmark = pytest.mark.unit

_XSS = "<script>alert('xss')</script>"
_REPO = Path(__file__).resolve().parents[1]

ADMIN = CallerContext(user_id="u-admin", roles=frozenset({"admin"}), username="admin")
SUPPORT = CallerContext(user_id="u-supp", roles=frozenset({"support_user"}), username="support")
SALES = CallerContext(user_id="u-sales", roles=frozenset({"sales_user"}), username="sales")


def _render(template: str, **ctx) -> str:
    return templates.env.get_template(template).render(**ctx)


# --------------------------------------------------------------------------- #
# I3 — XSS inert in EVERY partial
# --------------------------------------------------------------------------- #
def test_issue_table_partial_escapes_script():
    c = Component(
        type="issue_table",
        data=IssueTableData(
            customer=_XSS,
            issues=(IssueRow(id=1, subject=_XSS, status="open", priority="high", opened_at=_XSS),),
        ),
    )
    html = _render("_components/issue_table.html", c=c)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_risk_card_partial_escapes_script():
    c = Component(
        type="risk_card",
        data=RiskCardData(
            customer=_XSS,
            risk_level="High",
            open_count=2,
            urgent_count=1,
            high_count=1,
            oldest_age_days=89,
            missing_info=(_XSS,),
        ),
    )
    html = _render("_components/risk_card.html", c=c)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_notice_partial_escapes_script():
    c = Component(type="notice", data=NoticeData(level="info", text=_XSS))
    html = _render("_components/notice.html", c=c)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_action_button_partial_escapes_script():
    # Visible text (label) must render inert; the message goes through |tojson (\uXXXX), so a
    # literal <script> can never appear in the hx-vals attribute either.
    c = Component(
        type="action_button",
        data=ActionButtonData(label=_XSS, message=_XSS, gate="create"),
    )
    html = _render("_components/action_button.html", c=c, caller=ADMIN)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html  # label escaped
    assert "alert" in html  # present, but only as inert/escaped text — never live markup


# --------------------------------------------------------------------------- #
# I4 — literal dispatch; unknown type -> inert text, no path injection
# --------------------------------------------------------------------------- #
def test_dispatch_unknown_type_is_inert_fallback():
    c = Component(type="../../etc/passwd", data=None)
    html = _render("_components/_dispatch.html", c=c)
    assert "Unsupported component." in html
    assert "passwd" not in html  # the type string was never used as a path


def test_dispatch_routes_known_type():
    c = Component(type="notice", data=NoticeData(level="ok", text="done"))
    html = _render("_components/_dispatch.html", c=c)
    assert "done" in html
    assert "notice-ok" in html


# --------------------------------------------------------------------------- #
# I5 — typed dataclasses fail-fast at construction
# --------------------------------------------------------------------------- #
def test_issue_row_rejects_non_int_id():
    with pytest.raises(TypeError):
        IssueRow(id="1", subject="s", status="open", priority="high", opened_at="t")


def test_risk_card_rejects_unknown_level():
    with pytest.raises(ValueError):
        RiskCardData(
            customer="Globex",
            risk_level="Catastrophic",
            open_count=1,
            urgent_count=0,
            high_count=1,
            oldest_age_days=5,
        )


def test_notice_rejects_unknown_level():
    with pytest.raises(ValueError):
        NoticeData(level="shout", text="x")


def test_action_button_rejects_unknown_gate():
    with pytest.raises(ValueError):
        ActionButtonData(label="l", message="m", gate="delete")


# --------------------------------------------------------------------------- #
# I7 (cosmetic half) — action_button role-gate
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "gate,caller,expect_button",
    [
        ("create", ADMIN, True),
        ("create", SUPPORT, False),
        ("create", SALES, False),
        ("update", ADMIN, True),
        ("update", SUPPORT, True),
        ("update", SALES, False),
    ],
)
def test_action_button_is_role_gated(gate, caller, expect_button):
    c = Component(type="action_button", data=ActionButtonData(label="Go", message="m", gate=gate))
    html = _render("_components/action_button.html", c=c, caller=caller)
    assert ("<button" in html) is expect_button


# --------------------------------------------------------------------------- #
# I10 — no components -> _message.html behaves as today
# --------------------------------------------------------------------------- #
def test_message_without_components_has_no_components_block():
    result = {
        "answer": "hello",
        "tool_calls": [],
        "grounded_row_ids": {},
        "provider": "cloud",
        "latency_ms": 5,
        "soft_error": False,
    }
    html = _render("_message.html", message="hi", result=result, denied=False)
    assert 'class="components"' not in html
    assert "hello" in html  # answer still rendered
    assert "Tool calls" in html  # trace panel still rendered


def test_message_with_components_renders_dispatch():
    result = {
        "answer": "hello",
        "tool_calls": [],
        "grounded_row_ids": {},
        "components": [Component(type="notice", data=NoticeData(level="denied", text="nope"))],
        "provider": "cloud",
        "latency_ms": 5,
        "soft_error": False,
    }
    caller = ADMIN
    html = _render("_message.html", message="hi", result=result, denied=False, caller=caller)
    assert 'class="components"' in html
    assert "notice-denied" in html
    assert "nope" in html


# --------------------------------------------------------------------------- #
# I2 — the |safe grep-gate actually fires
# --------------------------------------------------------------------------- #
def test_no_unsafe_templates_gate_passes_on_current_tree():
    proc = subprocess.run(
        [str(_REPO / "scripts" / "check-no-unsafe-templates.sh")],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_no_unsafe_templates_gate_catches_a_safe_filter(tmp_path):
    # Prove the gate is not vacuous: a template applying |safe fails it.
    victim = _REPO / "app" / "templates" / "_components" / "_gate_probe.html"
    victim.write_text("<div>{{ x|safe }}</div>", encoding="utf-8")
    try:
        proc = subprocess.run(
            [str(_REPO / "scripts" / "check-no-unsafe-templates.sh")],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 1
        assert "|safe" in proc.stderr or "safe" in proc.stderr
    finally:
        victim.unlink()


# --------------------------------------------------------------------------- #
# build_components — deterministic read-side projection switch
# --------------------------------------------------------------------------- #
def test_denied_outcome_projects_denied_notice():
    tr = [
        {
            "tool": "create_next_action",
            "outcome": "DENIED",
            "envelope": {"error": "authorization_error: nope"},
        }
    ]
    comps = build_components(tr, SALES)
    assert len(comps) == 1 and comps[0].type == "notice"
    assert comps[0].data.level == "denied"
    assert "authorization_error" not in comps[0].data.text  # raw error never reflected verbatim


def test_not_found_projects_info_notice():
    tr = [
        {
            "tool": "get_open_issues",
            "outcome": "ALLOWED",
            "envelope": {
                "found": False,
                "data": {"customer": "X"},
                "error": "no matching customer",
                "row_ids": {},
            },
        }
    ]
    comps = build_components(tr, SALES)
    assert comps[0].type == "notice" and comps[0].data.level == "info"


def test_open_issues_projects_issue_table():
    tr = [
        {
            "tool": "get_open_issues",
            "outcome": "ALLOWED",
            "envelope": {
                "found": True,
                "data": {
                    "customer": "Globex",
                    "open_issues": [
                        {
                            "id": 1,
                            "subject": "boom",
                            "status": "open",
                            "priority": "high",
                            "opened_at": "2026-01-01",
                        }
                    ],
                },
                "row_ids": {"issues": [1]},
            },
        }
    ]
    comps = build_components(tr, SALES)
    assert comps[0].type == "issue_table"
    assert comps[0].data.issues[0].subject == "boom"


def test_escalation_projects_risk_card_and_admin_action():
    env = {
        "found": True,
        "data": {
            "executive_summary": "sum",
            "risk_level": "High",
            "recommended_next_action": "do x",
            "missing_info": [],
            "customer": "Globex",
            "open_count": 2,
            "urgent_count": 1,
            "high_count": 1,
            "oldest_age_days": 89,
            "grounded_row_ids": {"issues": [101]},
        },
        "row_ids": {"issues": [101]},
    }
    tr = [{"tool": "escalation_summary", "outcome": "ALLOWED", "envelope": env}]

    admin = build_components(tr, ADMIN)
    assert [c.type for c in admin] == ["risk_card", "action_button"]
    assert admin[1].data.gate == "create" and "101" in admin[1].data.message

    support = build_components(tr, SUPPORT)
    assert [c.type for c in support] == ["risk_card", "action_button"]
    assert support[1].data.gate == "update"

    sales = build_components(tr, SALES)
    assert [c.type for c in sales] == ["risk_card"]  # sales sees no action affordance
