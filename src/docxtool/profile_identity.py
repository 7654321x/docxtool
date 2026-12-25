"""Pure profile identifier and display-name normalization for Paper/WPS.

Domain adapters retain their stable error codes, schema and storage policies.
"""

from __future__ import annotations

import re


MAX_PROFILE_NAME_CHARS = 80


class ProfileIdentityError(ValueError):
    """Value-level validation failure; domains translate to their own errors."""


def normalize_owner_id(value: object) -> str:
    """Normalize the account key without owning authentication or permissions."""
    owner = str(value or "").strip()
    if not owner:
        raise ProfileIdentityError("required")
    return owner


def normalize_profile_name(
    value: object, *, max_length: int = MAX_PROFILE_NAME_CHARS,
) -> tuple[str, str]:
    """Normalize Unicode whitespace and return display/key casefold pair.

    Length is measured in Python characters, matching both prior stores.
    """
    name = re.sub(r"\s+", " ", str(value or "")).strip()
    if not name:
        raise ProfileIdentityError("required")
    if len(name) > max_length:
        raise ProfileIdentityError("too_long")
    return name, name.casefold()
