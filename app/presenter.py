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
from typing import Any, Literal

from core.auth.context import CallerContext

# The server-defined closed set. `type` is chosen by presenter code, never by model/tool/DB.
ComponentType = Literal["issue_table", "risk_card", "notice", "action_button"]

_RISK_LEVELS = ("Low", "Medium", "High", "Critical")
_NOTICE_LEVELS = ("info", "ok", "denied", "error")
_ACTION_GATES = ("create", "update")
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
    gate: str  # one of _ACTION_GATES — drives the COSMETIC template role-gate only

    def __post_init__(self) -> None:
        _require_str(self.label, "ActionButtonData.label")
        _require_str(self.message, "ActionButtonData.message")
        if self.gate not in _ACTION_GATES:
            raise ValueError(f"gate must be one of {_ACTION_GATES}, got {self.gate!r}")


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
    issue_id = _first_issue_id(envelope)
    if issue_id is not None:
        if "admin" in caller.roles:
            action = str(inner.get("recommended_next_action", "record a next action"))[:_MAX_NOTE]
            out.append(
                Component(
                    type="action_button",
                    data=ActionButtonData(
                        label="Create next action",
                        message=f"Create a next action for issue {issue_id}: {action}",
                        gate="create",
                    ),
                )
            )
        elif "support_user" in caller.roles:
            out.append(
                Component(
                    type="action_button",
                    data=ActionButtonData(
                        label="Set issue to pending",
                        message=f"Update issue {issue_id} status to pending.",
                        gate="update",
                    ),
                )
            )
    return out


def _not_found_notice(inner: dict[str, Any]) -> Component:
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
    return Component(type="notice", data=NoticeData(level="info", text="No match found."))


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
            components.append(_not_found_notice(inner))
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
        # Other tools (get_customer_profile, summarize_issue_history) are intermediate — no card.
    return components
