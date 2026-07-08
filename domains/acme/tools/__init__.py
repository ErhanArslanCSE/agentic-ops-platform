"""domains.acme.tools — the Acme domain tool bindings.

Pure data functions over parameterised SQL, plus a `TOOLS` registry the MCP boundary (step 08)
and agent loop (step 09) consume. RBAC is enforced at the boundary, not here. Covers the
per-customer reads, the queue/SLA read, the issue writes, and the next-action lifecycle.
"""

from domains.acme.tools.definitions import (
    TOOLS,
    add_issue_update,
    complete_next_action,
    create_next_action,
    escalate_issue,
    find_similar_cases,
    get_customer_profile,
    get_open_issues,
    get_queue_summary,
    list_next_actions,
    search_knowledge,
    summarize_issue_history,
    update_issue_status,
)

__all__ = [
    "TOOLS",
    "add_issue_update",
    "complete_next_action",
    "create_next_action",
    "escalate_issue",
    "find_similar_cases",
    "get_customer_profile",
    "get_open_issues",
    "get_queue_summary",
    "list_next_actions",
    "search_knowledge",
    "summarize_issue_history",
    "update_issue_status",
]
