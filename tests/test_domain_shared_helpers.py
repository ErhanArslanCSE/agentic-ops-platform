"""F23 + F24 — the two duplicated domain helpers now live in ONE place each.

F23: the identity-resolve + open-issue fan-out + grounding-merge preamble (profile invoke, the
identical found=False early-return contract, the resolved-name idiom, get_open_issues, the
resolved-but-not-found raise, both merge_row_ids) is extracted to `resolve_customer_open_issues` and
used by BOTH skills — so a future change to the found-false / raise / grounding semantics can no
longer leave one skill divergent.

F24: `_to_dt` / `_now` are exported ONCE (`domains.acme._timeutil`) and imported everywhere, killing
the 4-copy drift and making the "the two surfaces can never drift" claim structurally true.
"""

from __future__ import annotations

import pytest

from core.tools.base import ToolResult

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------- #
# F23 — the shared skill preamble
# --------------------------------------------------------------------------- #
def _invoke_factory(*, profile: ToolResult, issues: ToolResult):
    def invoke(name: str, args: dict) -> ToolResult:
        if name == "get_customer_profile":
            return profile
        if name == "get_open_issues":
            return issues
        raise AssertionError(f"unexpected tool {name}")

    return invoke


def test_preamble_not_found_is_the_standard_early_return():
    from domains.acme.skills._common import resolve_customer_open_issues

    grounded: dict[str, list[int]] = {}
    invoke = _invoke_factory(
        profile=ToolResult(found=False, data={"query": "Nope"}, error="no matching customer"),
        issues=ToolResult(),
    )
    pre = resolve_customer_open_issues(invoke, "Nope", grounded)
    assert pre.not_found is not None
    assert pre.not_found.found is False and pre.not_found.error == "no matching customer"
    assert grounded == {}, "no grounding is merged when the customer does not resolve"


def test_preamble_resolves_name_merges_grounding_and_returns_open_issues():
    from domains.acme.skills._common import resolve_customer_open_issues

    grounded: dict[str, list[int]] = {}
    invoke = _invoke_factory(
        # A fuzzy-matched typo: the DB-resolved name differs from the raw arg.
        profile=ToolResult(
            data={"name": "Meridian Retail Group", "email": "a@b"}, row_ids={"customers": [1]}
        ),
        issues=ToolResult(
            data={"open_issues": [{"id": 101, "priority": "high"}]}, row_ids={"issues": [101]}
        ),
    )
    pre = resolve_customer_open_issues(invoke, "Meridain Retail Grp", grounded)
    assert pre.not_found is None
    assert pre.resolved_name == "Meridian Retail Group"  # DB-resolved, NOT the raw arg
    assert [i["id"] for i in pre.open_issues] == [101]
    assert grounded == {"customers": [1], "issues": [101]}


def test_preamble_raises_on_resolved_but_issue_lookup_not_found():
    from domains.acme.skills._common import resolve_customer_open_issues

    invoke = _invoke_factory(
        profile=ToolResult(data={"name": "C"}, row_ids={"customers": [1]}),
        issues=ToolResult(found=False, error="no matching customer"),
    )
    with pytest.raises(ValueError, match="not found by get_open_issues"):
        resolve_customer_open_issues(invoke, "C", {})


def test_both_skills_route_through_the_shared_preamble(monkeypatch):
    """Prove usage, not just co-existence: monkeypatch the preamble in each skill's namespace to a
    spy and confirm BOTH skills call it (so the found-false/raise contract lives in exactly one
    place)."""
    import importlib

    from core.auth.context import CallerContext
    from domains.acme.skills._common import CustomerIssues

    # NB: the skills package __init__ binds the *functions* escalation_summary / sla_status into the
    # package namespace, shadowing the submodules — so import the MODULES via importlib to monkeypatch
    # their module-level `resolve_customer_open_issues` reference.
    esc = importlib.import_module("domains.acme.skills.escalation_summary")
    sla = importlib.import_module("domains.acme.skills.sla_status")

    caller = CallerContext(user_id="u", roles=frozenset({"admin"}), username="u")
    calls: list[str] = []

    def spy(invoke, name, grounded):
        calls.append(name)
        # Return an empty open-issue set so each skill runs its projection without more tool calls.
        return CustomerIssues(profile_data={"has_contact_email": True}, resolved_name=name)

    monkeypatch.setattr(esc, "resolve_customer_open_issues", spy)
    monkeypatch.setattr(sla, "resolve_customer_open_issues", spy)

    esc.escalation_summary(caller, lambda n, a: ToolResult(), "Acme")
    sla.sla_status(caller, lambda n, a: ToolResult(), "Acme")
    assert calls == ["Acme", "Acme"], "both skills must go through the shared preamble"


# --------------------------------------------------------------------------- #
# F24 — the datetime primitives live in ONE module
# --------------------------------------------------------------------------- #
def test_all_now_and_to_dt_references_are_the_single_shared_function():
    import importlib

    import domains.acme._timeutil as timeutil
    import domains.acme.sla_policy as sla_policy
    import domains.acme.tools.definitions as tools

    # Import the skill MODULES via importlib (the package __init__ shadows the submodule names with
    # the skill functions — see the F23 test above).
    esc = importlib.import_module("domains.acme.skills.escalation_summary")
    sla = importlib.import_module("domains.acme.skills.sla_status")

    # `_now` everywhere IS timeutil.now_utc (no copy-pasted body).
    assert sla_policy._now is timeutil.now_utc
    assert esc._now is timeutil.now_utc
    assert sla._now is timeutil.now_utc
    assert tools._now is timeutil.now_utc
    # `_to_dt` everywhere IS timeutil.to_dt (the lone re-implementer is gone).
    assert sla_policy._to_dt is timeutil.to_dt
    assert esc._to_dt is timeutil.to_dt
