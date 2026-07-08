"""domains.acme.skills — the Acme skill bindings (structured, reusable workflows).

One package-level `SKILLS` dict merged from every skill module, so the MCP boundary registers
them all identically (RBAC + per-access audit). Each skill also exports its own callable for
direct import in unit tests.
"""

from domains.acme.skills.escalation_summary import SKILLS as _ESCALATION_SKILLS
from domains.acme.skills.escalation_summary import escalation_summary
from domains.acme.skills.sla_status import SKILLS as _SLA_SKILLS
from domains.acme.skills.sla_status import sla_status

SKILLS = {**_ESCALATION_SKILLS, **_SLA_SKILLS}

__all__ = ["SKILLS", "escalation_summary", "sla_status"]
