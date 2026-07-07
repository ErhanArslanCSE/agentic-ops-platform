"""Reusable tool primitives: the result envelope and the tool descriptor.

Domain-free. A `Tool` binds a callable to its LLM-facing name, description, and JSON args
schema (consumed by the MCP boundary in step 08 and the agent loop in step 09). A
`ToolResult` carries the returned data plus `row_ids` — the identifiers of the rows the
result was built from or wrote, keyed by table — which feed both grounding and the audit
trail. `found=False` is how a tool reports a clean not-found (no exception, no invented data).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True, slots=True)
class ToolResult:
    data: Any = None
    # Grounded rows keyed by table name, e.g. {"<table>": [<id>, ...], ...}.
    row_ids: dict[str, list[int]] = field(default_factory=dict)
    found: bool = True
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    args_schema: dict[str, Any]
    fn: Callable[..., ToolResult]
    # Roles permitted to call this tool (ANY-of). The MCP boundary enforces it and
    # fail-closes: a tool with an EMPTY set is refused at registration, never allow-all.
    required_roles: frozenset[str] = frozenset()
    writes: bool = False
