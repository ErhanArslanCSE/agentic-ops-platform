"""Field projection — data-minimisation.

`project` returns only the named fields of a record, so a step can send just what a model
needs to an external provider rather than whole rows. This is what makes the "send only the
fields a call needs, not whole rows" data-residency claim true in practice.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping


def project(record: Mapping[str, Any], fields: Iterable[str]) -> dict[str, Any]:
    """Return a dict of only `fields` present in `record` (order follows `fields`)."""
    return {key: record[key] for key in fields if key in record}
