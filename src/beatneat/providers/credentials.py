"""Credential-reference resolution without persisting secret values."""

from __future__ import annotations

import os
import re
from typing import Final, Protocol

from beatneat.providers import credential_entries
from beatneat.providers.credential_entries import (
    CREDENTIAL_SERVICE,
    UNAVAILABLE,
    CredentialResolutionError,
    CredentialStorageError,
)

# 0.7.74: GitHub's token prefixes (fine-grained github_pat_, classic and app tokens gh*_); a
# classic token of old is 40 hexadecimal characters.
_GITHUB_TOKEN_PREFIXES: Final = ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_")
_TOKEN_CHARACTERS: Final = re.compile(r"[A-Za-z0-9_]+")
# Every key BeatNeat saves has a reference that starts with this.
KEYRING_REFERENCE: Final = f"keyring:{CREDENTIAL_SERVICE}/"
EXAMPLE_GITHUB_REFERENCE: Final = f"{KEYRING_REFERENCE}github"
ACOUSTID_USER_KEY_REFERENCE: Final = f"{KEYRING_REFERENCE}acoustid-user"


class CredentialResolver(Protocol):
    """Resolve an opaque settings reference at the point of provider use."""

    def resolve(self, reference: str) -> str | None: ...


def keyring_target(reference: str) -> tuple[str, str] | None:
    """Parse an opaque keyring reference without accessing the credential backend.

    Settings saved by 0.9.0 and earlier name the app's former service; that reference and the
    BeatNeat one are the same key, so both give the same target."""

    if not reference.startswith("keyring:"):
        return None
    target = reference.removeprefix("keyring:").strip()
    service, separator, username = target.partition("/")
    if not separator or not service or not username:
        return None
    return credential_entries.current_service(service), username


def looks_like_github_token(value: str) -> bool:
    """Whether ``value`` (or a part of a keyring reference) has a GitHub token's form (0.7.74).

    A bare value of 20 or more letters, digits and underscores (the form Change… accepts)
    is one; inside ``keyring:<service>/<name>`` a part with a GitHub token prefix, or 40 or more
    such characters, is one too. A reference names a service and a name: never a token.
    """

    text = value.strip()
    if not text.startswith("keyring:"):
        return len(text) >= 20 and _TOKEN_CHARACTERS.fullmatch(text) is not None
    rest = text.removeprefix("keyring:").strip()
    for part in (rest, *rest.split("/")):
        candidate = part.strip()
        if _TOKEN_CHARACTERS.fullmatch(candidate) is None:
            continue
        if len(candidate) >= 40 or (
            len(candidate) >= 20 and candidate.startswith(_GITHUB_TOKEN_PREFIXES)
        ):
            return True
    return False


def github_reference_problem(reference: str) -> str | None:
    """Why ``reference`` cannot be the GitHub token's reference (``None``: it can; 0.7.74).

    The settings model and Change… share this rule: a reference must be one
    ``keyring_target`` resolves (``keyring:<service>/<name>``), and a pasted token is refused
    with a pointer to Change… (it would otherwise be kept in plain text in settings).
    """

    if looks_like_github_token(reference):
        return (
            "This looks like the GitHub token itself. A token is never kept in settings: use "
            "Change… on the GitHub token row to keep it in the system credential store. "
            "Leave the reference "
            f"(such as {EXAMPLE_GITHUB_REFERENCE}) in this box."
        )
    if keyring_target(reference) is None:
        return (
            "Use a keyring reference of the form keyring:<service>/<name>, such as "
            f"{EXAMPLE_GITHUB_REFERENCE}."
        )
    return None


def store_keyring_secret(reference: str, secret: str) -> None:
    """Store one non-empty secret behind a validated keyring reference.

    It is saved under the BeatNeat name; an entry of an earlier version is kept equal, so the
    replaced key is never used again (``credential_entries.write_entry``)."""

    target = keyring_target(reference)
    if target is None:
        raise ValueError(f"Use a keyring reference such as {KEYRING_REFERENCE}acoustid.")
    value = secret.strip()
    if not value:
        raise ValueError("The credential cannot be empty.")
    try:
        credential_entries.write_entry(target[0], target[1], value)
    except ImportError:
        raise CredentialStorageError(UNAVAILABLE) from None


def delete_keyring_secret(reference: str) -> bool:
    """Remove the secret behind a validated keyring reference (0.7.72 part C).

    True when an entry was removed, False when none existed; never returns the value. The entry
    of an earlier version goes too, so an old key cannot come back.
    """

    target = keyring_target(reference)
    if target is None:
        raise ValueError(f"Use a keyring reference such as {EXAMPLE_GITHUB_REFERENCE}.")
    try:
        return credential_entries.remove_entry(target[0], target[1])
    except ImportError:
        raise CredentialStorageError(UNAVAILABLE) from None


class SecureCredentialResolver:
    """Resolve environment or OS-keyring references without logging their values."""

    def resolve(self, reference: str) -> str | None:
        if reference.startswith("env:"):
            name = reference.removeprefix("env:").strip()
            return os.environ.get(name) if name else None
        if reference.startswith("keyring:"):
            target = keyring_target(reference)
            if target is None:
                return None
            try:
                value = credential_entries.read_entry(target[0], target[1])
            except ImportError:
                return None
            return value.strip() if value else None
        return None


__all__ = [
    "ACOUSTID_USER_KEY_REFERENCE",
    "EXAMPLE_GITHUB_REFERENCE",
    "KEYRING_REFERENCE",
    "CredentialResolutionError",
    "CredentialResolver",
    "CredentialStorageError",
    "SecureCredentialResolver",
    "delete_keyring_secret",
    "github_reference_problem",
    "keyring_target",
    "looks_like_github_token",
    "store_keyring_secret",
]
