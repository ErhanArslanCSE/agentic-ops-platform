"""Read-side projection of already-validated tool results into typed UI components.

THESIS: the model never emits UI. It only picks a governed, typed, audited tool. This module
deterministically projects each already-validated, already-audited tool result (captured by the
agent loop and threaded onto `AgentResult.tool_results`) into a CLOSED set of typed `{type, data}`
descriptors, each rendered by its own autoescaped Jinja partial via a literal `type -> partial`
dispatch map (see `app/templates/_components/_dispatch.html`).

Genericity is bounded and stated honestly:
  * the render/dispatch layer is fully generic — a new type is one dataclass + one partial + one
    MAP entry, NO route change;
  * `build_components` itself is an explicit PER-TOOL PROJECTION SWITCH (the `if tool == ...`
    ladder below) — inherent to any typed-component approach, not a per-route hack.

Security invariants this module upholds:
  * `type` is set by THIS code only (a `Literal`), never from a tool/model/DB string — it is the
    dispatch key, so untrusted content can neither select a template nor inject a path.
  * every `data` is a frozen dataclass of scalars / lists-of-scalars, fail-fast at construction;
    no field holds markup or a model-authored render string. Templates render named fields as text
    under Jinja autoescape (`|safe` appears nowhere).
  * READ-SIDE ONLY: this never calls a tool, MCP, RBAC, or the audit path. Action affordances are
    cosmetic; enforcement stays authoritative at the MCP boundary from the re-validated token.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from core.auth.context import CallerContext

# Authoritative vocabularies imported from their ONE source — never re-hardcoded here (F13/F15):
#   * RISK_LEVELS — the skill owns the risk vocabulary; the presenter must not drift a stale copy
#     (a 5th level added to the skill would otherwise blank the whole card).
#   * TOOLS.required_roles — the MCP boundary's authoritative RBAC policy; the cosmetic action-button
#     gate is DERIVED from it (per specific tool) so the UI can never offer a button a role would be
#     DENIED at the boundary, nor hide one it is entitled to.
from domains.acme.skills.escalation_summary import RISK_LEVELS as _RISK_LEVELS
from domains.acme.tools.definitions import TOOLS as _TOOLS

# The server-defined closed set. `type` is chosen by presenter code, never by model/tool/DB.
ComponentType = Literal[
    "issue_table",
    "risk_card",
    "notice",
    "action_button",
    "next_actions_table",
    "queue_card",
    "sla_card",
    "knowledge_card",
    "similar_cases",
]

_NOTICE_LEVELS = ("info", "ok", "denied", "error")
# The cosmetic CSS/label tier for a governed affordance. It is ONLY a presentation label — the
# entitlement decision is NOT taken from it; it is derived from the specific tool's `required_roles`
# (see `_entitled`). "create" = admin-only write tier; "update" = the support+admin write tier.
_ACTION_GATES = ("create", "update")


def _entitled(caller: CallerContext, tool: str) -> bool:
    """Whether `caller` may invoke `tool`, read from the ONE authoritative RBAC policy (the MCP
    boundary's `required_roles`). The cosmetic action-button gate derives from THIS (F13) — never a
    re-hardcoded role literal — so a tightened `required_roles` immediately hides the button, and the
    UI can never offer an affordance the boundary would DENY (a spurious DENIED audit row + confusing
    UX) nor hide one the caller is entitled to."""
    return bool(caller.roles & _TOOLS[tool].required_roles)


# The closed vocabularies for the new deterministic cards (server-set, never model/tool/DB text).
_SLA_STATES = ("within", "at-risk", "breached")
_MAX_NOTE = 200  # cap any free-text field length defensively before it reaches a template


def _require_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str, got {type(value).__name__}")
    return value


def _require_int(value: Any, name: str) -> int:
    # bool is an int subclass; reject it so a stray flag can't masquerade as an id.
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    return value


def _require_float(value: Any, name: str) -> float:
    """A DISTINCT validator from `_require_int` (which stays strict and rejects floats). Accepts an
    int as a float (a whole-number relevance/score is valid) but rejects bool and non-numerics."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a float, got {type(value).__name__}")
    return float(value)


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be a bool, got {type(value).__name__}")
    return value


# --------------------------------------------------------------------------- #
# Per-type frozen dataclasses — scalars / lists-of-scalars only, fail-fast.
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class IssueRow:
    id: int
    subject: str
    status: str
    priority: str
    opened_at: str

    def __post_init__(self) -> None:
        _require_int(self.id, "IssueRow.id")
        _require_str(self.subject, "IssueRow.subject")
        _require_str(self.status, "IssueRow.status")
        _require_str(self.priority, "IssueRow.priority")
        _require_str(self.opened_at, "IssueRow.opened_at")


@dataclass(frozen=True, slots=True)
class IssueTableData:
    customer: str
    issues: tuple[IssueRow, ...] = ()

    def __post_init__(self) -> None:
        _require_str(self.customer, "IssueTableData.customer")
        if not all(isinstance(r, IssueRow) for r in self.issues):
            raise TypeError("IssueTableData.issues must be IssueRow instances")


@dataclass(frozen=True, slots=True)
class RiskCardData:
    """A glanceable escalation ACCENT: a risk badge + a compact structured facts strip + real gaps.
    Deliberately carries NO prose summary/recommendation — the chat answer already narrates those,
    so the card complements the answer (a scannable status + the governed action button) instead of
    duplicating it. All fields are structured (counts / DB-resolved name), never free-text."""

    customer: str
    risk_level: str  # one of _RISK_LEVELS
    open_count: int
    urgent_count: int
    high_count: int
    oldest_age_days: int
    missing_info: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.risk_level not in _RISK_LEVELS:
            raise ValueError(f"risk_level must be one of {_RISK_LEVELS}, got {self.risk_level!r}")
        _require_str(self.customer, "RiskCardData.customer")
        _require_int(self.open_count, "RiskCardData.open_count")
        _require_int(self.urgent_count, "RiskCardData.urgent_count")
        _require_int(self.high_count, "RiskCardData.high_count")
        _require_int(self.oldest_age_days, "RiskCardData.oldest_age_days")
        if not all(isinstance(m, str) for m in self.missing_info):
            raise TypeError("RiskCardData.missing_info must be a list of str")


@dataclass(frozen=True, slots=True)
class NoticeData:
    level: str  # one of _NOTICE_LEVELS
    text: str

    def __post_init__(self) -> None:
        if self.level not in _NOTICE_LEVELS:
            raise ValueError(f"level must be one of {_NOTICE_LEVELS}, got {self.level!r}")
        _require_str(self.text, "NoticeData.text")


@dataclass(frozen=True, slots=True)
class ActionButtonData:
    label: str
    message: str  # SERVER-COMPOSED; posted to the existing /ui/chat, never a tool name from a form
    gate: str  # one of _ACTION_GATES — a COSMETIC CSS/label tier ONLY, never the entitlement source
    # The SINGLE role decision, computed ONCE in the presenter from the tool's authoritative
    # required_roles (F13). The template renders the button iff this is True — it does NOT re-derive
    # roles. Defaults True so a directly-constructed affordance renders unless explicitly gated off.
    entitled: bool = True

    def __post_init__(self) -> None:
        _require_str(self.label, "ActionButtonData.label")
        _require_str(self.message, "ActionButtonData.message")
        if self.gate not in _ACTION_GATES:
            raise ValueError(f"gate must be one of {_ACTION_GATES}, got {self.gate!r}")
        if not isinstance(self.entitled, bool):
            raise TypeError("ActionButtonData.entitled must be a bool")


# --------------------------------------------------------------------------- #
# next_actions_table (from list_next_actions)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class NextActionRow:
    id: int
    action: str  # free-text (untrusted) — capped + autoescaped as text in the partial
    status: str  # 'open' | 'done'
    due_at: str  # pre-stringified (may be "")
    overdue: bool  # derived server-side (open AND due_at < now)

    def __post_init__(self) -> None:
        _require_int(self.id, "NextActionRow.id")
        _require_str(self.action, "NextActionRow.action")
        _require_str(self.status, "NextActionRow.status")
        _require_str(self.due_at, "NextActionRow.due_at")
        _require_bool(self.overdue, "NextActionRow.overdue")


@dataclass(frozen=True, slots=True)
class NextActionsTableData:
    issue_id: int
    rows: tuple[NextActionRow, ...] = ()

    def __post_init__(self) -> None:
        _require_int(self.issue_id, "NextActionsTableData.issue_id")
        if not all(isinstance(r, NextActionRow) for r in self.rows):
            raise TypeError("NextActionsTableData.rows must be NextActionRow instances")


# --------------------------------------------------------------------------- #
# queue_card (from get_queue_summary) — a compact ops wallboard
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class LabelCount:
    """One (label, count) cell of a wallboard breakdown — the typed stand-in for a dict, so the
    card carries only scalars/lists-of-scalars (no dict field), fail-fast at construction."""

    label: str
    count: int

    def __post_init__(self) -> None:
        _require_str(self.label, "LabelCount.label")
        _require_int(self.count, "LabelCount.count")


@dataclass(frozen=True, slots=True)
class QueueCardData:
    open_count: int
    escalated_count: int
    sla_breach_count: int
    oldest_open_id: int | None
    oldest_open_age_days: int | None
    by_status: tuple[LabelCount, ...] = ()
    by_priority: tuple[LabelCount, ...] = ()
    category_breakdown: tuple[LabelCount, ...] = ()  # the top-problem-areas KPI

    def __post_init__(self) -> None:
        _require_int(self.open_count, "QueueCardData.open_count")
        _require_int(self.escalated_count, "QueueCardData.escalated_count")
        _require_int(self.sla_breach_count, "QueueCardData.sla_breach_count")
        if self.oldest_open_id is not None:
            _require_int(self.oldest_open_id, "QueueCardData.oldest_open_id")
        if self.oldest_open_age_days is not None:
            _require_int(self.oldest_open_age_days, "QueueCardData.oldest_open_age_days")
        for name, seq in (
            ("by_status", self.by_status),
            ("by_priority", self.by_priority),
            ("category_breakdown", self.category_breakdown),
        ):
            if not all(isinstance(x, LabelCount) for x in seq):
                raise TypeError(f"QueueCardData.{name} must be LabelCount instances")


# --------------------------------------------------------------------------- #
# sla_card (from the sla_status skill) — per-issue SLA state
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class SlaIssueRow:
    issue_id: int
    priority: str
    state: str  # one of _SLA_STATES — server-derived, never model/DB text
    detail: str  # pre-formatted remaining/overdue string (no raw float reaches the template)

    def __post_init__(self) -> None:
        _require_int(self.issue_id, "SlaIssueRow.issue_id")
        _require_str(self.priority, "SlaIssueRow.priority")
        if self.state not in _SLA_STATES:
            raise ValueError(f"state must be one of {_SLA_STATES}, got {self.state!r}")
        _require_str(self.detail, "SlaIssueRow.detail")


@dataclass(frozen=True, slots=True)
class SlaCardData:
    customer: str
    open_count: int
    breached_count: int
    rows: tuple[SlaIssueRow, ...] = ()

    def __post_init__(self) -> None:
        _require_str(self.customer, "SlaCardData.customer")
        _require_int(self.open_count, "SlaCardData.open_count")
        _require_int(self.breached_count, "SlaCardData.breached_count")
        if not all(isinstance(r, SlaIssueRow) for r in self.rows):
            raise TypeError("SlaCardData.rows must be SlaIssueRow instances")


# --------------------------------------------------------------------------- #
# knowledge_card (from search_knowledge) — cited KB articles
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class KnowledgeArticle:
    id: int  # the cited kb_article id (chip carries only this integer)
    title: str  # untrusted — autoescaped as text
    snippet: str  # untrusted body excerpt — capped + autoescaped as text
    relevance: (
        float  # rank-derived indicator in (0, 1]; a FLOAT -> _require_float (not _require_int)
    )

    def __post_init__(self) -> None:
        _require_int(self.id, "KnowledgeArticle.id")
        _require_str(self.title, "KnowledgeArticle.title")
        _require_str(self.snippet, "KnowledgeArticle.snippet")
        _require_float(self.relevance, "KnowledgeArticle.relevance")


@dataclass(frozen=True, slots=True)
class KnowledgeCardData:
    query: str
    articles: tuple[KnowledgeArticle, ...] = ()

    def __post_init__(self) -> None:
        _require_str(self.query, "KnowledgeCardData.query")
        if not all(isinstance(a, KnowledgeArticle) for a in self.articles):
            raise TypeError("KnowledgeCardData.articles must be KnowledgeArticle instances")


# --------------------------------------------------------------------------- #
# similar_cases (from find_similar_cases) — cited resolved-case precedent
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class SimilarCase:
    id: int  # the cited issue id (chip carries only this integer)
    subject: str  # untrusted — autoescaped as text
    status: str
    snippet: str  # untrusted resolution excerpt — capped + autoescaped as text

    def __post_init__(self) -> None:
        _require_int(self.id, "SimilarCase.id")
        _require_str(self.subject, "SimilarCase.subject")
        _require_str(self.status, "SimilarCase.status")
        _require_str(self.snippet, "SimilarCase.snippet")


@dataclass(frozen=True, slots=True)
class SimilarCasesData:
    issue_id: int
    cases: tuple[SimilarCase, ...] = ()

    def __post_init__(self) -> None:
        _require_int(self.issue_id, "SimilarCasesData.issue_id")
        if not all(isinstance(c, SimilarCase) for c in self.cases):
            raise TypeError("SimilarCasesData.cases must be SimilarCase instances")


@dataclass(frozen=True, slots=True)
class Component:
    type: str  # a ComponentType member — set by presenter code only
    data: Any = field(default=None)


# --------------------------------------------------------------------------- #
# The projection switch (per-tool). Genericity lives in the render layer, not here.
# --------------------------------------------------------------------------- #
def _first_issue_id(envelope: dict[str, Any]) -> int | None:
    """The trusted issue id to seed an action affordance — from the envelope's grounded row_ids
    (server data), never from the form."""
    row_ids = envelope.get("row_ids") if isinstance(envelope, dict) else None
    if isinstance(row_ids, dict):
        issues = row_ids.get("issues")
        if isinstance(issues, list) and issues:
            first = issues[0]
            if isinstance(first, int) and not isinstance(first, bool):
                return first
    return None


def _issue_table(inner: dict[str, Any]) -> Component:
    customer = str(inner.get("customer", ""))
    rows: list[IssueRow] = []
    for it in inner.get("open_issues") or []:
        if not isinstance(it, dict):
            continue
        rows.append(
            IssueRow(
                id=_require_int(it.get("id"), "issue id"),
                subject=str(it.get("subject", "")),
                status=str(it.get("status", "")),
                priority=str(it.get("priority", "")),
                opened_at=str(it.get("opened_at", "")),
            )
        )
    return Component(type="issue_table", data=IssueTableData(customer=customer, issues=tuple(rows)))


def _as_int(value: Any) -> int:
    """Coerce a structured count to int, defaulting to 0 — keeps a malformed payload from breaking
    the whole turn's UI (bool rejected so a stray flag can't masquerade as a count)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _risk_components(
    inner: dict[str, Any], envelope: dict[str, Any], caller: CallerContext
) -> list[Component]:
    risk = inner.get("risk_level")
    if risk not in _RISK_LEVELS:  # defensive: only project a known deterministic level
        return [
            Component(type="notice", data=NoticeData(level="info", text="No summary available."))
        ]
    # A glanceable accent from structured facts only — no prose summary/recommendation (the chat
    # answer already narrates those; the card complements it instead of duplicating it).
    card = Component(
        type="risk_card",
        data=RiskCardData(
            customer=str(inner.get("customer", "")),
            risk_level=risk,
            open_count=_as_int(inner.get("open_count")),
            urgent_count=_as_int(inner.get("urgent_count")),
            high_count=_as_int(inner.get("high_count")),
            oldest_age_days=_as_int(inner.get("oldest_age_days")),
            missing_info=tuple(str(m) for m in (inner.get("missing_info") or [])),
        ),
    )
    out = [card]
    # Seed ONE governed action affordance from the trusted result — only for an entitled caller,
    # and only when there is an issue to act on. The button POSTs a server-composed message to the
    # existing /ui/chat; enforcement stays at the MCP boundary (the gate here is cosmetic).
    # ONE governed affordance, chosen by entitlement DERIVED from the tool's required_roles (F13):
    # the create-next-action write (admin tier) if entitled, else the status-update write
    # (support+admin tier). No role literals — a tightened required_roles reshapes this automatically.
    issue_id = _first_issue_id(envelope)
    if issue_id is not None:
        if _entitled(caller, "create_next_action"):
            action = str(inner.get("recommended_next_action", "record a next action"))[:_MAX_NOTE]
            out.append(
                _action_button(
                    label="Create next action",
                    message=f"Create a next action for issue {issue_id}: {action}",
                    gate="create",
                )
            )
        elif _entitled(caller, "update_issue_status"):
            out.append(
                _action_button(
                    label="Set issue to pending",
                    message=f"Update issue {issue_id} status to pending.",
                    gate="update",
                )
            )
    return out


# Tools whose found=False genuinely means "no customer matched that name" — only these get the
# customer-lookup "No match found." vocabulary. Every other tool's found=False means the issue/item
# wasn't found or the requested change wasn't allowed (F21).
_CUSTOMER_LOOKUP_TOOLS = frozenset(
    {"get_customer_profile", "get_open_issues", "escalation_summary", "sla_status"}
)


def _not_found_notice(tool: Any, inner: dict[str, Any]) -> Component:
    candidates = inner.get("candidates") if isinstance(inner, dict) else None
    if isinstance(candidates, list) and candidates:
        names = ", ".join(str(c) for c in candidates)
        return Component(
            type="notice",
            data=NoticeData(
                level="info",
                text=f"Multiple customers match that name: {names}. Please be more specific.",
            ),
        )
    if tool in _CUSTOMER_LOOKUP_TOOLS:
        return Component(type="notice", data=NoticeData(level="info", text="No match found."))
    # Write/issue-keyed tools: found=False is a rejected change or a missing row, NOT a bad customer
    # name. Use a tool-aware, calm message (a fixed string, not the raw error text) so the card no
    # longer contradicts the chat answer with "No match found." for an issue that plainly exists.
    return Component(
        type="notice",
        data=NoticeData(
            level="info",
            text="That couldn't be completed — the item wasn't found or the change wasn't allowed.",
        ),
    )


def _action_button(label: str, message: str, gate: str) -> Component:
    """Compose one governed affordance. The message is SERVER-COMPOSED (capped), the tool name is
    never in it, and `gate` selects the COSMETIC entitlement tier only."""
    return Component(
        type="action_button",
        data=ActionButtonData(label=label, message=message[:_MAX_NOTE], gate=gate),
    )


def _opt_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _fmt_date(value: Any) -> str:
    """Project a raw ISO-8601 timestamp to a compact, locale-free display date (YYYY-MM-DD), so a
    template never shows a raw '2026-06-20T22:29:32.955430Z'. Empty/unparseable -> "" (the template
    then renders an em-dash). Read-side presentation only; the stored value is untouched."""
    if not value:
        return ""
    text = str(value)
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except (ValueError, TypeError):
        # Best-effort: fall back to the leading date component if it parses positionally.
        return text[:10]


def _next_actions_components(inner: dict[str, Any], caller: CallerContext) -> list[Component]:
    rows: list[NextActionRow] = []
    for it in inner.get("next_actions") or []:
        if not isinstance(it, dict):
            continue
        rows.append(
            NextActionRow(
                id=_require_int(it.get("id"), "next action id"),
                action=str(it.get("action", ""))[:_MAX_NOTE],
                status=str(it.get("status", "")),
                due_at=_fmt_date(it.get("due_at")),
                overdue=bool(it.get("overdue")),
            )
        )
    table = Component(
        type="next_actions_table",
        data=NextActionsTableData(issue_id=_as_int(inner.get("issue_id")), rows=tuple(rows)),
    )
    out: list[Component] = [table]
    # Per OPEN row, a "Mark done" affordance gated by complete_next_action's required_roles (F13),
    # derived — not a hardcoded "admin" literal. Only seeded for an entitled caller (cosmetic gate).
    if _entitled(caller, "complete_next_action"):
        for r in rows:
            if r.status == "open":
                out.append(
                    _action_button(
                        label=f"Mark action {r.id} done",
                        message=f"Mark next action {r.id} as done.",
                        gate="create",
                    )
                )
    return out


def _label_counts(mapping: Any) -> tuple[LabelCount, ...]:
    if not isinstance(mapping, dict):
        return ()
    return tuple(LabelCount(label=str(k), count=_as_int(v)) for k, v in mapping.items())


def _queue_card(inner: dict[str, Any]) -> Component:
    return Component(
        type="queue_card",
        data=QueueCardData(
            open_count=_as_int(inner.get("open_count")),
            escalated_count=_as_int(inner.get("escalated_count")),
            sla_breach_count=_as_int(inner.get("sla_breach_count")),
            oldest_open_id=_opt_int(inner.get("oldest_open_id")),
            oldest_open_age_days=_opt_int(inner.get("oldest_open_age_days")),
            by_status=_label_counts(inner.get("by_status")),
            by_priority=_label_counts(inner.get("by_priority")),
            category_breakdown=_label_counts(inner.get("category_breakdown")),
        ),
    )


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _sla_state(row: dict[str, Any]) -> str:
    """Derive a closed SLA state from structured fields only. 'at-risk' = within 25% of target."""
    if row.get("breached"):
        return "breached"
    rem = row.get("remaining_hours")
    tgt = row.get("target_hours")
    if _is_num(rem) and _is_num(tgt) and tgt > 0 and rem <= 0.25 * tgt:
        return "at-risk"
    return "within"


def _sla_detail(row: dict[str, Any]) -> str:
    """Pre-format the remaining/overdue hours to a STRING here, so no raw float reaches a template."""
    rem = row.get("remaining_hours")
    if not _is_num(rem):
        return "no target"
    return f"overdue by {abs(rem):.0f}h" if rem < 0 else f"{rem:.0f}h remaining"


def _sla_components(inner: dict[str, Any], caller: CallerContext) -> list[Component]:
    rows: list[SlaIssueRow] = []
    breached_ids: list[int] = []
    for it in inner.get("issues") or []:
        if not isinstance(it, dict):
            continue
        iid = _opt_int(it.get("issue_id"))
        if iid is None:
            continue
        state = _sla_state(it)
        rows.append(
            SlaIssueRow(
                issue_id=iid,
                priority=str(it.get("priority", "")),
                state=state,
                detail=_sla_detail(it),
            )
        )
        if state == "breached":
            breached_ids.append(iid)
    card = Component(
        type="sla_card",
        data=SlaCardData(
            customer=str(inner.get("customer", "")),
            open_count=_as_int(inner.get("open_count")),
            breached_count=_as_int(inner.get("breached_count")),
            rows=tuple(rows),
        ),
    )
    out: list[Component] = [card]
    # Seed the Escalate + Add-note affordances from the FIRST breached issue (the pressing one), each
    # gated by ITS OWN tool's required_roles (F13) — derived, not a hardcoded {admin, support_user}
    # set. escalate_issue and add_issue_update happen to share the support+admin tier today, but the
    # gate now follows each tool independently, so tightening one reshapes only its own button.
    target = breached_ids[0] if breached_ids else None
    if target is not None:
        if _entitled(caller, "escalate_issue"):
            out.append(
                _action_button(
                    label=f"Escalate issue {target}",
                    message=(
                        f"Escalate issue {target}: its resolution SLA has been breached and it "
                        "needs attention."
                    ),
                    gate="update",
                )
            )
        if _entitled(caller, "add_issue_update"):
            out.append(
                _action_button(
                    label=f"Add note to issue {target}",
                    message=(
                        f"Add an update note to issue {target}: reviewed during an SLA status check."
                    ),
                    gate="update",
                )
            )
    return out


def _knowledge_card(inner: dict[str, Any]) -> Component:
    raw = [a for a in (inner.get("articles") or []) if isinstance(a, dict)]
    n = len(raw)
    articles: list[KnowledgeArticle] = []
    for i, a in enumerate(raw):
        aid = _opt_int(a.get("id"))
        if aid is None:
            continue
        # Rank-derived relevance indicator: the tool returns articles already ordered by fused RRF
        # score; the raw score is intentionally NOT surfaced as a number (avoids false precision).
        # The ORDER is the ground truth, projected to a monotonic float in (0, 1].
        relevance = round((n - i) / n, 2) if n else 1.0
        articles.append(
            KnowledgeArticle(
                id=aid,
                title=str(a.get("title", ""))[:_MAX_NOTE],
                snippet=str(a.get("body", ""))[:_MAX_NOTE],
                relevance=relevance,
            )
        )
    return Component(
        type="knowledge_card",
        data=KnowledgeCardData(query=str(inner.get("query", "")), articles=tuple(articles)),
    )


def _similar_cases(inner: dict[str, Any]) -> Component:
    cases: list[SimilarCase] = []
    for c in inner.get("similar_cases") or []:
        if not isinstance(c, dict):
            continue
        cid = _opt_int(c.get("id"))
        if cid is None:
            continue
        cases.append(
            SimilarCase(
                id=cid,
                subject=str(c.get("subject", ""))[:_MAX_NOTE],
                status=str(c.get("status", "")),
                snippet=str(c.get("latest_note") or "")[:_MAX_NOTE],
            )
        )
    return Component(
        type="similar_cases",
        data=SimilarCasesData(issue_id=_as_int(inner.get("issue_id")), cases=tuple(cases)),
    )


def build_components(tool_results: list[dict[str, Any]], caller: CallerContext) -> list[Component]:
    """Project the turn's already-validated, already-audited tool results into typed components.

    PER-TOOL PROJECTION SWITCH (the `if tool == ...` ladder). No LLM call, no re-fetch, no extra
    round-trip; read-side only. `type` is always set here, never from `tool`/model/DB strings.
    """
    components: list[Component] = []
    for tr in tool_results or []:
        tool = tr.get("tool")
        outcome = tr.get("outcome")
        envelope = tr.get("envelope") or {}

        # DENIED / error — surface the RBAC allow/deny contrast per-component. Never reflect the
        # raw error text verbatim; a fixed, autoescaped message keeps the notice inert + calm.
        if outcome in ("DENIED", "error"):
            level = "denied" if outcome == "DENIED" else "error"
            text = (
                "This action was denied by the server's access policy. The attempt was audited."
                if level == "denied"
                else "The assistant hit an error running that tool. The attempt was audited."
            )
            components.append(Component(type="notice", data=NoticeData(level=level, text=text)))
            continue

        inner = envelope.get("data") if isinstance(envelope, dict) else None
        if not isinstance(inner, dict):
            inner = {}
        found = bool(envelope.get("found")) if isinstance(envelope, dict) else False

        if not found:
            components.append(_not_found_notice(tool, inner))
            continue

        # --- ALLOWED, found: per-tool projection switch ---
        if tool == "get_open_issues":
            components.append(_issue_table(inner))
        elif tool == "escalation_summary":
            components.extend(_risk_components(inner, envelope, caller))
        elif tool == "create_next_action":
            iid = inner.get("issue_id")
            components.append(
                Component(
                    type="notice",
                    data=NoticeData(
                        level="ok",
                        text=f"Recorded a next action on issue {iid}.",
                    ),
                )
            )
        elif tool == "update_issue_status":
            iid = inner.get("issue_id")
            status = str(inner.get("status", ""))[:_MAX_NOTE]
            components.append(
                Component(
                    type="notice",
                    data=NoticeData(level="ok", text=f"Issue {iid} status set to {status}."),
                )
            )
        elif tool == "list_next_actions":
            components.extend(_next_actions_components(inner, caller))
        elif tool == "get_queue_summary":
            components.append(_queue_card(inner))
        elif tool == "sla_status":
            components.extend(_sla_components(inner, caller))
        elif tool == "search_knowledge":
            components.append(_knowledge_card(inner))
        elif tool == "find_similar_cases":
            components.append(_similar_cases(inner))
        elif tool == "complete_next_action":
            aid = inner.get("action_id")
            text = (
                f"Next action {aid} was already done."
                if inner.get("already_done")
                else f"Marked next action {aid} as done."
            )
            components.append(Component(type="notice", data=NoticeData(level="ok", text=text)))
        elif tool == "escalate_issue":
            iid = inner.get("issue_id")
            text = (
                f"Issue {iid} was already escalated."
                if inner.get("already_escalated")
                else f"Escalated issue {iid}."
            )
            components.append(Component(type="notice", data=NoticeData(level="ok", text=text)))
        elif tool == "add_issue_update":
            iid = inner.get("issue_id")
            text = (
                f"That note is already the latest on issue {iid} — nothing added."
                if inner.get("already_recorded")
                else f"Added a note to issue {iid}."
            )
            components.append(Component(type="notice", data=NoticeData(level="ok", text=text)))
        # Other tools (get_customer_profile, summarize_issue_history) are intermediate — no card.

    # Dedupe identical notices: a vague request can fan out several tools that all hit the SAME
    # ambiguous customer (or all get DENIED), which would otherwise stack the same card 2-3 times.
    # Only notices are collapsed (by level+text); every data card stays, order preserved.
    deduped: list[Component] = []
    seen: set[tuple[str, str]] = set()
    for c in components:
        if c.type == "notice":
            key = (c.data.level, c.data.text)
            if key in seen:
                continue
            seen.add(key)
        deduped.append(c)
    return deduped
