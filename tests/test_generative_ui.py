"""Unit tests for the generative-UI layer (no DB, no Redis, no LLM).

Covers the load-bearing invariants (design §2 acceptance list):
  * XSS inert in EVERY component partial (not just the answer bubble);
  * closed `type` vocabulary + literal dispatch, unknown type -> inert text;
  * typed dataclasses fail-fast at construction;
  * the action_button role-gate is cosmetic (create=admin, update=support/admin);
  * the appended exchange carries no components block when there are none, and the response still
    fans out the assistant answer + the persistent (hoisted, out-of-band) governance rail;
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
    KnowledgeArticle,
    KnowledgeCardData,
    LabelCount,
    NextActionRow,
    NextActionsTableData,
    NoticeData,
    QueueCardData,
    RiskCardData,
    SimilarCase,
    SimilarCasesData,
    SlaCardData,
    SlaIssueRow,
    _require_float,
    _require_int,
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
# I7 (cosmetic half) — action_button gate now consumes the presenter's `entitled`
# flag (F13); the template no longer re-derives roles.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("entitled", [True, False])
def test_action_button_renders_iff_entitled(entitled):
    # The template renders the button strictly on c.data.entitled — it does NOT inspect caller.roles
    # (that decision was moved into the presenter, derived from the tool's required_roles). Passing a
    # caller here proves the template ignores it.
    c = Component(
        type="action_button",
        data=ActionButtonData(label="Go", message="m", gate="update", entitled=entitled),
    )
    html = _render("_components/action_button.html", c=c, caller=SALES)
    assert ("<button" in html) is entitled


def test_action_button_rejects_non_bool_entitled():
    with pytest.raises(TypeError):
        ActionButtonData(label="l", message="m", gate="create", entitled="yes")


# --------------------------------------------------------------------------- #
# I10 — no components -> the appended exchange carries no components block, but the
# response still fans out the answer + the persistent governance rail out-of-band
# (the tool-call ledger is HOISTED to the rail, no longer inline per message).
# --------------------------------------------------------------------------- #
def test_message_without_components_has_no_components_block():
    result = {
        "answer": "hello",
        "tool_calls": [],
        "grounded_row_ids": {},
        "provider": "cloud",
        "latency_ms": 5,
        "prompt_tokens": None,
        "completion_tokens": None,
        "tokens": None,
        "soft_error": False,
    }
    html = _render("_chat_response.html", message="hi", result=result, denied=False)
    assert 'class="components"' not in html  # no typed components -> no card grid
    assert "hello" in html  # the focal answer is still rendered in the center
    assert "Tool calls" in html  # the ledger label now lives in the governance rail
    assert 'id="audit-rail"' in html  # the persistent rail is fanned out (oob) in the same body
    assert "hx-swap-oob" in html  # the rail + history ride the same response out-of-band


def test_message_with_components_renders_dispatch():
    result = {
        "answer": "hello",
        "tool_calls": [],
        "grounded_row_ids": {},
        "components": [Component(type="notice", data=NoticeData(level="denied", text="nope"))],
        "provider": "cloud",
        "latency_ms": 5,
        "prompt_tokens": None,
        "completion_tokens": None,
        "tokens": None,
        "soft_error": False,
    }
    caller = ADMIN
    html = _render("_chat_response.html", message="hi", result=result, denied=False, caller=caller)
    assert 'class="components"' in html  # the card grid wraps the dispatched components
    assert "notice-denied" in html
    assert "nope" in html
    # the turn is APPENDED as one .exchange (user bubble + assistant turn) and the same single
    # response also rebuilds the persistent governance rail out-of-band.
    assert 'class="exchange"' in html  # the appended conversation exchange
    assert "hi" in html  # the user question is echoed in the exchange's bubble
    assert 'id="audit-rail"' in html
    assert "hx-swap-oob" in html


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


def test_customer_lookup_not_found_keeps_the_no_match_vocabulary():
    # F21 guard: a genuine customer-name miss STILL renders "No match found." (not weakened).
    tr = [
        {
            "tool": "get_open_issues",
            "outcome": "ALLOWED",
            "envelope": {
                "found": False,
                "data": {"customer": "Nope"},
                "error": "no matching customer",
                "row_ids": {},
            },
        }
    ]
    comps = build_components(tr, SALES)
    assert comps[0].data.text == "No match found."


def test_write_tool_not_found_is_not_the_customer_no_match_notice():
    # F21: update_issue_status found=False (a rejected transition on an issue that EXISTS) must NOT
    # render "No match found." — that customer-lookup message contradicts the chat answer.
    tr = [
        {
            "tool": "update_issue_status",
            "outcome": "ALLOWED",
            "envelope": {
                "found": False,
                "data": {"issue_id": 105, "from": "resolved", "to": "pending"},
                "error": "invalid transition 'resolved' -> 'pending'",
                "row_ids": {},
            },
        }
    ]
    comps = build_components(tr, SUPPORT)
    assert comps[0].type == "notice"
    assert "No match found." not in comps[0].data.text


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


# =========================================================================== #
# NEW components (tooling/RAG expansion) — XSS-inert per partial, fail-fast,
# projection, cosmetic-gate parity for the governed action buttons.
# =========================================================================== #


# --------------------------------------------------------------------------- #
# XSS inert in EVERY new partial
# --------------------------------------------------------------------------- #
def test_next_actions_partial_escapes_script():
    c = Component(
        type="next_actions_table",
        data=NextActionsTableData(
            issue_id=101,
            rows=(NextActionRow(id=1, action=_XSS, status="open", due_at=_XSS, overdue=True),),
        ),
    )
    html = _render("_components/next_actions_table.html", c=c)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_queue_card_partial_escapes_script():
    c = Component(
        type="queue_card",
        data=QueueCardData(
            open_count=3,
            escalated_count=1,
            sla_breach_count=2,
            oldest_open_id=101,
            oldest_open_age_days=67,
            by_status=(LabelCount(label=_XSS, count=1),),
            by_priority=(LabelCount(label="high", count=2),),
            category_breakdown=(LabelCount(label=_XSS, count=1),),
        ),
    )
    html = _render("_components/queue_card.html", c=c)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_sla_card_partial_escapes_script():
    c = Component(
        type="sla_card",
        data=SlaCardData(
            customer=_XSS,
            open_count=2,
            breached_count=1,
            rows=(SlaIssueRow(issue_id=101, priority="high", state="breached", detail=_XSS),),
        ),
    )
    html = _render("_components/sla_card.html", c=c)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_knowledge_card_partial_escapes_script():
    c = Component(
        type="knowledge_card",
        data=KnowledgeCardData(
            query=_XSS,
            articles=(KnowledgeArticle(id=9001, title=_XSS, snippet=_XSS, relevance=1.0),),
        ),
    )
    html = _render("_components/knowledge_card.html", c=c)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_similar_cases_partial_escapes_script():
    c = Component(
        type="similar_cases",
        data=SimilarCasesData(
            issue_id=101,
            cases=(SimilarCase(id=133, subject=_XSS, status="resolved", snippet=_XSS),),
        ),
    )
    html = _render("_components/similar_cases.html", c=c)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


# --------------------------------------------------------------------------- #
# literal dispatch routes each new known type
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "type_,data,needle",
    [
        (
            "next_actions_table",
            NextActionsTableData(issue_id=101, rows=()),
            "issue 101",
        ),
        (
            "queue_card",
            QueueCardData(
                open_count=3,
                escalated_count=1,
                sla_breach_count=2,
                oldest_open_id=None,
                oldest_open_age_days=None,
            ),
            "Operations queue",
        ),
        (
            "sla_card",
            SlaCardData(customer="Meridian", open_count=0, breached_count=0, rows=()),
            "SLA status",
        ),
        (
            "knowledge_card",
            KnowledgeCardData(query="q", articles=()),
            "Knowledge base",
        ),
        (
            "similar_cases",
            SimilarCasesData(issue_id=101, cases=()),
            "Similar resolved cases",
        ),
    ],
)
def test_dispatch_routes_each_new_type(type_, data, needle):
    c = Component(type=type_, data=data)
    html = _render("_components/_dispatch.html", c=c)
    assert needle in html
    assert "Unsupported component." not in html


# --------------------------------------------------------------------------- #
# typed dataclasses fail-fast at construction
# --------------------------------------------------------------------------- #
def test_next_action_row_rejects_non_bool_overdue():
    with pytest.raises(TypeError):
        NextActionRow(id=1, action="a", status="open", due_at="", overdue="yes")


def test_next_action_row_rejects_non_int_id():
    with pytest.raises(TypeError):
        NextActionRow(id="1", action="a", status="open", due_at="", overdue=False)


def test_label_count_rejects_non_int_count():
    with pytest.raises(TypeError):
        LabelCount(label="high", count="2")


def test_sla_issue_row_rejects_unknown_state():
    with pytest.raises(ValueError):
        SlaIssueRow(issue_id=1, priority="high", state="exploded", detail="x")


def test_knowledge_article_rejects_non_float_relevance():
    with pytest.raises(TypeError):
        KnowledgeArticle(id=1, title="t", snippet="s", relevance="1.0")


def test_similar_case_rejects_non_int_id():
    with pytest.raises(TypeError):
        SimilarCase(id="1", subject="s", status="resolved", snippet="x")


# --------------------------------------------------------------------------- #
# validator parity: _require_float accepts ints, rejects bool/str; _require_int
# stays strict and STILL rejects floats (it was not weakened).
# --------------------------------------------------------------------------- #
def test_require_float_accepts_int_and_float_rejects_bool_and_str():
    assert _require_float(3, "x") == 3.0
    assert _require_float(0.5, "x") == 0.5
    with pytest.raises(TypeError):
        _require_float(True, "x")
    with pytest.raises(TypeError):
        _require_float("0.5", "x")


def test_require_int_still_rejects_floats():
    with pytest.raises(TypeError):
        _require_int(1.0, "x")
    with pytest.raises(TypeError):
        _require_int(True, "x")


# --------------------------------------------------------------------------- #
# build_components — deterministic projection of the new tools
# --------------------------------------------------------------------------- #
def _env(tool, data, **extra):
    return [
        {
            "tool": tool,
            "outcome": "ALLOWED",
            "envelope": {"found": True, "data": data, "row_ids": extra.get("row_ids", {})},
        }
    ]


def test_list_next_actions_projects_table_and_admin_mark_done_per_open_row():
    data = {
        "issue_id": 101,
        "next_actions": [
            {
                "id": 5002,
                "action": "validate thresholds",
                "status": "open",
                "due_at": "2026-06-01",
                "overdue": True,
            },
            {
                "id": 5005,
                "action": "publish metadata",
                "status": "done",
                "due_at": None,
                "overdue": False,
            },
        ],
    }
    tr = _env("list_next_actions", data)

    admin = build_components(tr, ADMIN)
    assert admin[0].type == "next_actions_table"
    assert admin[0].data.rows[0].overdue is True
    # exactly one "Mark done" affordance — for the single OPEN row (create tier == admin)
    buttons = [c for c in admin if c.type == "action_button"]
    assert len(buttons) == 1
    assert buttons[0].data.gate == "create" and "5002" in buttons[0].data.message

    # sales/support see the table but NO admin-only mark-done affordance
    for role in (SUPPORT, SALES):
        comps = build_components(tr, role)
        assert [c.type for c in comps] == ["next_actions_table"]


def test_get_queue_summary_projects_queue_card_with_kpi():
    data = {
        "open_count": 3,
        "by_status": {"open": 3, "resolved": 5},
        "by_priority": {"high": 1, "urgent": 2},
        "category_breakdown": {"latency": 2, "billing": 1},
        "escalated_count": 1,
        "sla_breach_count": 2,
        "oldest_open_id": 102,
        "oldest_open_age_days": 89,
    }
    comps = build_components(_env("get_queue_summary", data), SUPPORT)
    assert len(comps) == 1 and comps[0].type == "queue_card"
    cats = {lc.label: lc.count for lc in comps[0].data.category_breakdown}
    assert cats == {"latency": 2, "billing": 1}  # the top-problem-areas KPI survives projection


def test_sla_status_projects_card_and_support_escalate_and_note():
    data = {
        "customer": "Meridian Retail Group",
        "open_count": 2,
        "breached_count": 1,
        "issues": [
            {
                "issue_id": 101,
                "priority": "high",
                "breached": True,
                "remaining_hours": -40.0,
                "target_hours": 72,
            },
            {
                "issue_id": 122,
                "priority": "low",
                "breached": False,
                "remaining_hours": 300.0,
                "target_hours": 336,
            },
        ],
    }
    tr = _env("sla_status", data)

    support = build_components(tr, SUPPORT)
    assert support[0].type == "sla_card"
    assert support[0].data.rows[0].state == "breached"
    assert support[0].data.rows[1].state in ("within", "at-risk")
    buttons = [c for c in support if c.type == "action_button"]
    assert [b.data.gate for b in buttons] == ["update", "update"]  # support+admin tier
    assert any("Escalate" in b.data.label and "101" in b.data.message for b in buttons)
    assert any("Add note" in b.data.label for b in buttons)

    # sales is not entitled to the write tier -> card only, no affordances
    sales = build_components(tr, SALES)
    assert [c.type for c in sales] == ["sla_card"]


def test_search_knowledge_projects_knowledge_card_with_float_relevance():
    data = {
        "query": "password reset",
        "articles": [
            {
                "id": 9002,
                "title": "Auth Runbook",
                "category": "auth",
                "min_role": "support_user",
                "body": "reset via the admin console",
            },
            {
                "id": 9011,
                "title": "FAQ",
                "category": "faq",
                "min_role": "sales_user",
                "body": "how to reset",
            },
        ],
    }
    comps = build_components(_env("search_knowledge", data), SALES)
    assert len(comps) == 1 and comps[0].type == "knowledge_card"
    arts = comps[0].data.articles
    assert [a.id for a in arts] == [9002, 9011]
    # relevance is a FLOAT, monotonically non-increasing with rank
    assert isinstance(arts[0].relevance, float)
    assert arts[0].relevance >= arts[1].relevance


def test_find_similar_cases_projects_similar_cases_all_roles():
    data = {
        "issue_id": 101,
        "similar_cases": [
            {
                "id": 133,
                "subject": "Checkout latency resolved",
                "status": "resolved",
                "priority": "high",
                "category": "latency",
                "latest_note": "raised max_pool and re-measured",
            },
        ],
    }
    comps = build_components(_env("find_similar_cases", data), SALES)  # all-role read
    assert len(comps) == 1 and comps[0].type == "similar_cases"
    assert comps[0].data.cases[0].id == 133
    assert "max_pool" in comps[0].data.cases[0].snippet


def _sla_breached_env():
    return _env(
        "sla_status",
        {
            "customer": "Meridian Retail Group",
            "open_count": 1,
            "breached_count": 1,
            "issues": [
                {
                    "issue_id": 101,
                    "priority": "high",
                    "breached": True,
                    "remaining_hours": -40.0,
                    "target_hours": 72,
                }
            ],
        },
    )


# --------------------------------------------------------------------------- #
# F13 — the cosmetic action-button gate is DERIVED from the tool's authoritative
# required_roles, from ONE source (no re-hardcoded role literal).
# --------------------------------------------------------------------------- #
def test_action_gate_derives_from_required_roles_not_a_hardcoded_literal(monkeypatch):
    """Tighten escalate_issue to admin-only at the AUTHORITATIVE source (TOOLS.required_roles) and
    the cosmetic SLA 'Escalate' button must DISAPPEAR for support_user — while add_issue_update
    (untightened) keeps its button. A hardcoded {admin, support_user} literal in the presenter (the
    pre-F13 code) would ignore the boundary policy and still offer a button the boundary would DENY.
    """
    import dataclasses

    from app import presenter as P

    tightened = dataclasses.replace(P._TOOLS["escalate_issue"], required_roles=frozenset({"admin"}))
    monkeypatch.setitem(P._TOOLS, "escalate_issue", tightened)

    support = build_components(_sla_breached_env(), SUPPORT)
    labels = [c.data.label for c in support if c.type == "action_button"]
    assert not any(
        "Escalate" in label for label in labels
    ), "a tightened required_roles must hide the cosmetic escalate button for support_user"
    assert any(
        "Add note" in label for label in labels
    ), "the untightened add_issue_update button must remain — the gate follows each tool"
    # admin is still in the tightened roleset -> the escalate button stays for admin.
    admin = build_components(_sla_breached_env(), ADMIN)
    assert any(
        "Escalate" in c.data.label for c in admin if c.type == "action_button"
    ), "admin remains entitled after the tightening"


def test_every_governed_affordance_gate_equals_its_tool_required_roles():
    """Contract (F13): the roles for which each governed affordance renders MUST equal the mapped
    tool's authoritative required_roles — computed by actually building components for every role.
    """
    from app.presenter import _TOOLS

    roles = {"sales_user": SALES, "support_user": SUPPORT, "admin": ADMIN}

    def _rendered_for(builder, label_needle: str) -> set[str]:
        out = set()
        for role_name, caller in roles.items():
            comps = builder(caller)
            if any(c.type == "action_button" and label_needle in c.data.label for c in comps):
                out.add(role_name)
        return out

    # sla escalate -> escalate_issue ; sla add-note -> add_issue_update
    assert _rendered_for(
        lambda caller: build_components(_sla_breached_env(), caller), "Escalate"
    ) == set(_TOOLS["escalate_issue"].required_roles)
    assert _rendered_for(
        lambda caller: build_components(_sla_breached_env(), caller), "Add note"
    ) == set(_TOOLS["add_issue_update"].required_roles)

    # next_actions mark-done -> complete_next_action
    na_env = _env(
        "list_next_actions",
        {
            "issue_id": 101,
            "next_actions": [
                {"id": 5002, "action": "x", "status": "open", "due_at": None, "overdue": False}
            ],
        },
    )
    assert _rendered_for(lambda caller: build_components(na_env, caller), "Mark action") == set(
        _TOOLS["complete_next_action"].required_roles
    )


# --------------------------------------------------------------------------- #
# F15 — the presenter imports the ONE authoritative RISK_LEVELS from the skill;
# it must NOT keep a private copy that could drift and blank the whole card.
# --------------------------------------------------------------------------- #
def test_presenter_shares_the_skill_risk_levels_no_private_copy():
    from app import presenter as P
    from domains.acme.skills.escalation_summary import RISK_LEVELS

    assert P._RISK_LEVELS is RISK_LEVELS, (
        "the presenter must import RISK_LEVELS from the skill (one source), not re-hardcode it — "
        "a stale private copy would blank the escalation card for a new risk level"
    )
    # And every authoritative level projects a risk_card (not the 'No summary available.' notice).
    for level in RISK_LEVELS:
        env = _env(
            "escalation_summary",
            {
                "risk_level": level,
                "recommended_next_action": "x",
                "missing_info": [],
                "customer": "Globex",
                "open_count": 1,
                "urgent_count": 0,
                "high_count": 0,
                "oldest_age_days": 1,
            },
            row_ids={"issues": [101]},
        )
        comps = build_components(env, SALES)
        assert comps[0].type == "risk_card", f"level {level!r} must project a risk_card"


def test_governed_write_tools_project_ok_notice():
    for tool, data, needle in [
        (
            "complete_next_action",
            {"action_id": 5002, "already_done": False},
            "Marked next action 5002",
        ),
        ("escalate_issue", {"issue_id": 101, "already_escalated": False}, "Escalated issue 101"),
        ("add_issue_update", {"issue_id": 101}, "Added a note to issue 101"),
    ]:
        comps = build_components(_env(tool, data), ADMIN)
        assert comps[0].type == "notice" and comps[0].data.level == "ok"
        assert needle in comps[0].data.text
