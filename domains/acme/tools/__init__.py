"""domains.acme.tools — the Acme domain tool bindings.

Five pure data functions (four required + `update_issue_status`, added to give `support_user`
a real write path) and a `TOOLS` registry the MCP boundary (step 08) and agent loop (step 09)
consume. RBAC is enforced at the boundary, not here.
"""

from domains.acme.tools.definitions import (
    TOOLS,
    create_next_action,
    get_customer_profile,
    get_open_issues,
    summarize_issue_history,
    update_issue_status,
)

__all__ = [
    "TOOLS",
    "create_next_action",
    "get_customer_profile",
    "get_open_issues",
    "summarize_issue_history",
    "update_issue_status",
]
