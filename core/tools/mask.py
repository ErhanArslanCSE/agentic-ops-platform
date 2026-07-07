"""Field masking — domain-free data-shaping.

`mask_fields` replaces named fields in a record with a placeholder. It is generic: the
caller decides WHICH fields and WHEN (e.g. based on the caller's role). Masking is applied
to returned DATA only — it never touches the row identifiers used for grounding, so a masked
field cannot leak through `row_ids`.

Cache note (for when a cache layer lands): a masked, role-sensitive record must NEVER be
cached under a role-independent key. Either cache the pre-mask record and mask AFTER the
cache read, or include the caller's role / mask-profile in the cache key — otherwise a
record cached for a full-access caller would leak the masked field to a restricted one.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

MASK_PLACEHOLDER = "***"


def mask_fields(
    record: Mapping[str, Any], fields: Iterable[str], placeholder: str = MASK_PLACEHOLDER
) -> dict[str, Any]:
    """Return a copy of `record` with each field in `fields` replaced by `placeholder`."""
    to_mask = set(fields)
    return {key: (placeholder if key in to_mask else value) for key, value in record.items()}
