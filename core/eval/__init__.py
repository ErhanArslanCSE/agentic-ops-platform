"""core.eval — the domain-free eval harness (audit-as-oracle runner + informational judge).

The load-bearing gate is deterministic and server-side: behaviour is PROVEN by querying the
immutable audit table, not graded by a second LLM. The LLM judge scores summary quality only,
and it INFORMS — it never gates. "Audit gates, the judge informs."
"""

from core.eval.judge import judge_answer
from core.eval.oracle import audit_rows_since, max_audit_id
from core.eval.runner import RunResult, run_question

__all__ = ["audit_rows_since", "judge_answer", "max_audit_id", "run_question", "RunResult"]
