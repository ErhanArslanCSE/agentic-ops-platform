"""Reusable skill primitives — a Skill is a structured, multi-step workflow, NOT a prompt.

A Tool is a single governed data access; a Skill orchestrates several accesses plus
deterministic synthesis into a typed output. The load-bearing property: a Skill has NO
independent data path. Its `invoke` argument routes every underlying access back through the
SAME governed tool boundary (RBAC + one audit row per access), so a Skill can never be an
unguarded second door, and a direct invocation produces the exact same audited accesses as an
agent-mediated one. Skills are deterministic here — no LLM — which is what makes "Skill, not a
prompt" airtight.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from core.tools.base import ToolResult

# invoke(tool_name, args) -> ToolResult, each call independently governed (RBAC + audit) at the
# tool boundary. A Skill uses ONLY this to reach data — never the DB or a tool fn directly.
ToolInvoker = Callable[[str, dict], ToolResult]


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    description: str
    args_schema: dict[str, Any]
    # fn(caller: CallerContext, invoke: ToolInvoker, **args) -> ToolResult
    fn: Callable[..., ToolResult]
    required_roles: frozenset[str] = frozenset()
