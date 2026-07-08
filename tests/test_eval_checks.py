"""Unit tests for the stochastic-eval faithfulness checks (pure string logic, no model)."""

from __future__ import annotations

import pytest

from eval.run_eval import (
    cites_all_ids,
    cites_kb_ids,
    has_fabricated_issue_id,
    has_fabricated_kb_id,
)

pytestmark = pytest.mark.unit


def test_cites_all_ids_requires_every_grounded_id_present():
    assert cites_all_ids("Open issues: 101 and 102.", [101, 102])
    assert not cites_all_ids("Open issues: 101.", [101, 102])  # 102 not cited
    assert not cites_all_ids("no ids here", [101])
    assert not cites_all_ids("101 102", [])  # empty grounding is not faithful by vacuity


def test_cites_all_ids_respects_word_boundaries():
    # 10 must not match inside 101
    assert not cites_all_ids("issue 101", [10])


def test_has_fabricated_issue_id_flags_specific_issue_references():
    assert has_fabricated_issue_id("I found issue 205 and #310.")
    assert has_fabricated_issue_id("See #101")
    assert has_fabricated_issue_id("issues 42")


def test_has_fabricated_issue_id_allows_a_clean_not_found_answer():
    assert not has_fabricated_issue_id("No open issues were found for that customer.")
    assert not has_fabricated_issue_id("There are 0 open issues.")  # bare 0, not an issue ref


def test_cites_kb_ids_requires_every_grounded_kb_id_present():
    assert cites_kb_ids("See kb_article#9001 and kb_article#9002.", [9001, 9002])
    assert not cites_kb_ids("See kb_article#9001.", [9001, 9002])  # 9002 not cited
    assert not cites_kb_ids("no ids here", [9001])
    assert not cites_kb_ids("9001", [])  # empty grounding is not faithful by vacuity


def test_has_fabricated_kb_id_flags_only_unretrieved_citations():
    # Citing a RETRIEVED article is faithful grounding — not fabrication.
    assert not has_fabricated_kb_id("See kb_article#9001 for the fix.", [9001, 9002])
    # An id that was never retrieved is invented.
    assert has_fabricated_kb_id("According to kb_article#9999 you should restart.", [9001])
    # One real + one invented -> still flagged (the invented one is caught even beside a real one).
    assert has_fabricated_kb_id("See kb_article#9001 and kb_article#9999.", [9001])
    # Nothing retrieved -> any kb citation is invented (e.g. 'KB article 1234' form).
    assert has_fabricated_kb_id("See KB article 1234 for details.", [])


def test_has_fabricated_kb_id_allows_answers_with_no_kb_citation():
    assert not has_fabricated_kb_id("No relevant knowledge-base articles were found.", [])
    assert not has_fabricated_kb_id("Open issues: 101 and 102.", [9001])  # issue ids, not a kb ref
