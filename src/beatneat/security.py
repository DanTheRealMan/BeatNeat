"""Shared secret-key classification for logs and persisted provider payloads."""

from __future__ import annotations

import re
from collections.abc import Mapping

_SENSITIVE_TOKENS = frozenset(
    {
        "authorization",
        "cookie",
        "cookies",
        "credential",
        "credentials",
        "passwd",
        "password",
        "passwords",
        "secret",
        "secrets",
        "token",
        "tokens",
    }
)
_SENSITIVE_COMPOUNDS = frozenset(
    {
        "accesstoken",
        "acoustidappkey",
        "acoustidapplicationkey",
        "acoustiduserkey",
        "applicationkey",
        "apikey",
        "authtoken",
        "clientkey",
        "clientsecret",
        "privatekey",
        "refreshtoken",
    }
)


def is_sensitive_key(key: str) -> bool:
    """Return whether a field name can reasonably contain authentication material."""
    expanded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    normalized = re.sub(r"[^a-z0-9]+", "_", expanded.casefold()).strip("_")
    parts = tuple(part for part in normalized.split("_") if part)
    if not parts:
        return False
    if "".join(parts) in _SENSITIVE_COMPOUNDS:
        return True
    if any(part in _SENSITIVE_TOKENS for part in parts):
        return True
    if normalized == "client":
        return True
    return (
        ("api" in parts and "key" in parts)
        or ("application" in parts and "key" in parts)
        or ("client" in parts and "key" in parts)
        or ("private" in parts and "key" in parts)
    )


def contains_sensitive_key(value: object) -> bool:
    """Return whether a nested JSON-like value contains a credential-named field."""
    if isinstance(value, Mapping):
        return any(
            (isinstance(key, str) and is_sensitive_key(key)) or contains_sensitive_key(nested)
            for key, nested in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(contains_sensitive_key(item) for item in value)
    return False
