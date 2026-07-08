"""UAT suite — deterministic, end-to-end acceptance over the LIVE stack.

~120 scenarios across all 3 roles (sales/support/admin) and every capability, driving two real
channels — the FastMCP RBAC boundary (bearer per role) and POST /ui/chat (session cookie) — and
asserting the RBAC outcome, the audit_log row(s), the returned data, grounding/citation, the
rendered /ui/chat component, and injection-safety, against real seeded data.

Run:  make uat   (or: uv run --frozen pytest uat -m uat -p no:cacheprovider)
Preconditions: the stack is up, PRISTINE seed (`make reset`), embeddings built (`make embed`),
and the env exports APP_DATABASE_URL / KC_URL / MCP_URL / APP_URL (see the Makefile `uat` target).

The single SCENARIOS table (built from the per-category modules) is what a reviewer reads to see
the whole matrix; each row is one parametrized case.
"""

from __future__ import annotations

import pytest

from uat.harness import Harness, Scenario
from uat.scenarios_edge_data import SCENARIOS as EDGE
from uat.scenarios_escalation import SCENARIOS as ESCALATION
from uat.scenarios_generative_ui import SCENARIOS as GENERATIVE_UI
from uat.scenarios_governance_injection import SCENARIOS as GOVERNANCE
from uat.scenarios_next_actions import SCENARIOS as NEXT_ACTIONS
from uat.scenarios_rag_cases import SCENARIOS as RAG_CASES
from uat.scenarios_rag_knowledge import SCENARIOS as RAG_KNOWLEDGE
from uat.scenarios_reads import SCENARIOS as READS
from uat.scenarios_sla_queue import SCENARIOS as SLA_QUEUE

# The full deterministic matrix, in run order (mutating categories that null/append are ordered so
# earlier read-assertions see pristine state; every scenario is otherwise order-independent).
SCENARIOS: list[Scenario] = [
    *READS,
    *NEXT_ACTIONS,
    *ESCALATION,
    *SLA_QUEUE,
    *RAG_KNOWLEDGE,
    *RAG_CASES,
    *GOVERNANCE,
    *GENERATIVE_UI,
    *EDGE,
]

# Fail fast on a duplicate id (a copy-paste slip would silently drop coverage).
_ids = [s.id for s in SCENARIOS]
assert len(_ids) == len(
    set(_ids)
), f"duplicate scenario ids: {sorted({i for i in _ids if _ids.count(i) > 1})}"

pytestmark = pytest.mark.uat


@pytest.fixture(scope="session")
def harness() -> Harness:
    return Harness()


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s.id for s in SCENARIOS])
def test_uat(scenario: Scenario, harness: Harness) -> None:
    scenario.check(harness)
