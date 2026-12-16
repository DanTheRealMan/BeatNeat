"""The two AcoustID keys in AcoustID's own words, and the mix-up between them (0.8.61).

AcoustID names two keys (https://acoustid.org/webservice, "API Keys"):

* the **application key** (``client``, "application's API key"): the key of an application
  someone registers at https://acoustid.org/new-application. BeatNeat's Settings row is
  **AcoustID application API key** (the keyring reference ``acoustid_credential_ref``);
* the **user key** (``user``, "user's API key"): shown, as "API key", on
  https://acoustid.org/api-key after signing in. Lookups need it from 1 January 2027. The row is
  **AcoustID user API key** (the fixed keyring entry ``mp3-cleaner/acoustid-user``).

Example: the "API key" copied from the API key page went into the
application key's row. AcoustID answered every lookup with error 4 ("invalid API key") while the
user key read "set". The rows now use AcoustID's names, each says where its key comes from, and a
rejected application key (or a key about to be stored) is compared with the other stored key:
identical keys get ``ACOUSTID_SAME_KEYS_MESSAGE``.

Neither key is ever shown, logged or kept by the comparison: ``acoustid_keys_match`` hashes both
in memory and compares the digests in constant time; only the yes or no leaves it.

The messages here are shared by lookups, contributions, ``system.status``, the desktop's banner,
Settings and the key Test button, so each names the same rows and links.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Final, Literal

from beatneat.providers.credentials import (
    ACOUSTID_USER_KEY_REFERENCE,
    CredentialResolutionError,
    CredentialResolver,
)

ACOUSTID_APPLICATION_KEY_LABEL: Final = "AcoustID application API key"
ACOUSTID_USER_KEY_LABEL: Final = "AcoustID user API key"
ACOUSTID_APPLICATION_KEY_URL: Final = "https://acoustid.org/new-application"
ACOUSTID_USER_KEY_URL: Final = "https://acoustid.org/api-key"
# The rows' descriptions in Settings (where each key comes from, in AcoustID's words).
ACOUSTID_APPLICATION_KEY_DESCRIPTION: Final = (
    "Built in means no registration. For your own key, register at acoustid.org."
)
ACOUSTID_USER_KEY_DESCRIPTION: Final = (
    "Your own API key, shown on acoustid.org's API key page after you sign in."
)
# The rows' link buttons.
ACOUSTID_APPLICATION_KEY_LINK: Final = "Register your own application"
ACOUSTID_USER_KEY_LINK: Final = "Open your API key page"
ACOUSTID_SETTINGS_SECTION: Final = "Settings > Identification and research > Online sources"
ACOUSTID_APPLICATION_KEY_SETTINGS: Final = (
    f"{ACOUSTID_SETTINGS_SECTION} > {ACOUSTID_APPLICATION_KEY_LABEL} > Change…"
)
ACOUSTID_USER_KEY_SETTINGS: Final = (
    f"{ACOUSTID_SETTINGS_SECTION} > {ACOUSTID_USER_KEY_LABEL} > Change…"
)
ACOUSTID_SAME_KEYS_MESSAGE: Final = (
    "The application API key is the same as your user API key. The application key comes from "
    "an application you register at acoustid.org; your user API key goes in "
    f"{ACOUSTID_USER_KEY_LABEL}."
)
# Error 4's most common cause.
ACOUSTID_MIX_UP_HINT: Final = (
    "The most common mix-up: the key on acoustid.org's API key page is your user API key, not an "
    "application's. The application API key comes from an application you register at "
    f"acoustid.org ({ACOUSTID_APPLICATION_KEY_LINK}, {ACOUSTID_APPLICATION_KEY_URL})."
)
# AcoustID's own short reasons (https://acoustid.org/webservice error codes).
ACOUSTID_REJECTION_REASONS: Final[dict[int, str]] = {
    4: "invalid API key",
    6: "invalid user API key",
    17: "unknown application",
}
_MAX_KEY_CHARACTERS = 256


def _application_key_file() -> Path:
    return Path(__file__).parent.parent / "assets" / "acoustid-application.txt"


def _packaged_application_key() -> str | None:
    """Read at most one identifier plus a line ending and an overflow byte.

    AcoustID creates applications with generate_api_key() from
    https://github.com/acoustid/acoustid-server/blob/master/acoustid/utils.py .
    It drops /+= from base64 of 20 random bytes before taking the first ten characters,
    without retrying. This file accepts only the usual ten ASCII alphanumerics, so even a
    rare shorter output fails closed. Stored overrides retain their existing validation.
    A deliberately empty file gives "", a broken installation gives None.
    """
    try:
        path = _application_key_file()
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with path.open("rb") as stream:
            raw = stream.read(13)
    except OSError:
        return None
    if not raw:
        return ""
    if not re.fullmatch(rb"[A-Za-z0-9]{10}(?:\r?\n)?", raw):
        return None
    return raw[:10].decode("ascii")


def packaged_application_key_state() -> Literal["empty", "built_in", "invalid"]:
    """The only file information needed by Settings, setup and the local Health check."""
    key = _packaged_application_key()
    if key is None:
        return "invalid"
    return "built_in" if key else "empty"


def application_key_configured(reference: str | None) -> bool:
    """Do we have a source for the application key? Never open the credential store here."""
    if reference:
        return bool(reference.strip())
    return packaged_application_key_state() == "built_in"


def resolve_application_key(credentials: CredentialResolver, reference: str | None) -> str | None:
    """An explicit choice takes precedence even if its credential store is unavailable."""
    if reference:
        return credentials.resolve(reference)
    return _packaged_application_key() or None


def application_key_log_filter(replacement: str) -> Callable[[str], str]:
    """Build one private text filter per logger, with no file or account access per event."""
    key = _packaged_application_key()

    def redact(text: str) -> str:
        return text.replace(key, replacement) if key else text

    return redact


def matches_packaged_application_key(candidate: str | None) -> bool:
    """Compare a proposed user key without sending the application key to the caller."""
    return acoustid_keys_match(candidate, _packaged_application_key())


def acoustid_keys_match(first: str | None, second: str | None) -> bool:
    """Whether two keys are the same key, without exposing either.

    Each key (trimmed) is hashed with SHA-256 in memory and the digests are compared in constant
    time; neither key nor digest is kept, logged or returned. A missing, blank or oversized key
    matches nothing."""

    left = (first or "").strip()
    right = (second or "").strip()
    if not left or not right or max(len(left), len(right)) > _MAX_KEY_CHARACTERS:
        return False
    return hmac.compare_digest(
        hashlib.sha256(left.encode("utf-8")).digest(),
        hashlib.sha256(right.encode("utf-8")).digest(),
    )


def acoustid_stored_keys_match(credentials: CredentialResolver, reference: str | None) -> bool:
    """Whether the application API key (if set, at ``reference``) is the stored user API key.

    Both keys are read in this process only and compared with
    ``acoustid_keys_match``. False when either is missing or the store cannot be read."""

    try:
        application = resolve_application_key(credentials, reference.strip() if reference else None)
        if not application:
            return False
        user = credentials.resolve(ACOUSTID_USER_KEY_REFERENCE)
    except CredentialResolutionError:
        return False
    return acoustid_keys_match(application, user)


def acoustid_rejection_words(code: int | None, http_status: int | None = None) -> tuple[str, str]:
    """(AcoustID's short reason, the status words) of a refused key; never the key."""

    words = (
        f"AcoustID error {code}"
        if code is not None
        else f"HTTP {http_status}"
        if http_status is not None
        else "no error code"
    )
    return ACOUSTID_REJECTION_REASONS.get(code or 0, "key refused"), words


def acoustid_rejection_title(code: int | None) -> str:
    """A short title for a refused AcoustID key (the banner's)."""

    if code == 6:
        return "AcoustID rejected your user API key"
    if code in (4, 17):
        return "AcoustID rejected the application API key"
    return "AcoustID rejected a key"


def acoustid_rejection_setting(code: int | None) -> str:
    """The Settings row that fixes a refused key: the user API key for error 6, else the
    application API key."""

    if packaged_application_key_state() == "built_in":
        return _installed_key_setting(code)
    return ACOUSTID_USER_KEY_SETTINGS if code == 6 else ACOUSTID_APPLICATION_KEY_SETTINGS


def _installed_key_setting(code: int | None) -> str:
    if code == 6:
        return f"{ACOUSTID_SETTINGS_SECTION} > {ACOUSTID_USER_KEY_LABEL} > Connect account…"
    return (
        f"{ACOUSTID_SETTINGS_SECTION} > {ACOUSTID_APPLICATION_KEY_LABEL} > "
        "Use my own key… or Change…"
    )


def acoustid_rejection_problem(
    code: int | None, *, http_status: int | None = None, same_keys: bool = False
) -> str:
    """What a refused AcoustID key means and how to fix it, in plain words.

    Error 4 ("invalid API key": the application key) names the most common mix-up, or, when the
    two stored keys are the same (``same_keys``), says so. Error 6 ("invalid user API key")
    points to the API key page and the user API key row. No key text is ever included."""

    reason, words = acoustid_rejection_words(code, http_status)
    if packaged_application_key_state() == "built_in":
        text = (
            f"{acoustid_rejection_title(code)} ({reason}, {words}). "
            f"Choose {_installed_key_setting(code)}."
        )
        if same_keys:
            text += " The application key and your user API key must be different."
        return text
    if code == 6:
        text = (
            f"AcoustID rejected your user API key ({reason}, {words}). Copy the API key shown "
            f"on acoustid.org's API key page after you sign in ({ACOUSTID_USER_KEY_URL}) and "
            f"store it in {ACOUSTID_USER_KEY_SETTINGS}."
        )
        return f"{text} {ACOUSTID_SAME_KEYS_MESSAGE}" if same_keys else text
    if code == 17:
        text = (
            f"AcoustID does not know the application of the application API key ({reason}, "
            f"{words}). Register your own application at acoustid.org "
            f"({ACOUSTID_APPLICATION_KEY_URL}) and store its API key in "
            f"{ACOUSTID_APPLICATION_KEY_SETTINGS}."
        )
        return f"{text} {ACOUSTID_SAME_KEYS_MESSAGE}" if same_keys else text
    if code == 4:
        advice = ACOUSTID_SAME_KEYS_MESSAGE if same_keys else ACOUSTID_MIX_UP_HINT
        return (
            f"AcoustID rejected the application API key ({reason}, {words}). {advice} Store "
            f"the application's API key in {ACOUSTID_APPLICATION_KEY_SETTINGS}."
        )
    text = (
        f"AcoustID refused the stored keys ({reason}, {words}). Check "
        f"{ACOUSTID_APPLICATION_KEY_LABEL} and {ACOUSTID_USER_KEY_LABEL} in "
        f"{ACOUSTID_SETTINGS_SECTION}."
    )
    return f"{ACOUSTID_SAME_KEYS_MESSAGE} {text}" if same_keys else text


def acoustid_key_test_problem(
    key: Literal["application", "user"], code: int | None, *, same_keys: bool = False
) -> str:
    """The plain message of a key Test that AcoustID refused (``key``: the row tested).

    AcoustID's code decides when it gave one; a refusal without a code (a revoked or unknown
    key) is read as the tested row's own error: 4 for the application API key, 6 for the user
    API key."""

    if code is None:
        code = 6 if key == "user" else 4
    return acoustid_rejection_problem(code, same_keys=same_keys)


def acoustid_rejection_next_step(code: int | None) -> str:
    """The one next step for a refused AcoustID key (``system.status``'s ``next_steps``)."""

    if packaged_application_key_state() == "built_in":
        return f"Choose {_installed_key_setting(code)}."
    if code == 6:
        return (
            "Store the API key shown on acoustid.org's API key page in "
            f"{ACOUSTID_USER_KEY_SETTINGS}."
        )
    return (
        "Store the API key of the application you register at acoustid.org in "
        f"{ACOUSTID_APPLICATION_KEY_SETTINGS}."
    )


__all__ = [
    "ACOUSTID_APPLICATION_KEY_DESCRIPTION",
    "ACOUSTID_APPLICATION_KEY_LABEL",
    "ACOUSTID_APPLICATION_KEY_LINK",
    "ACOUSTID_APPLICATION_KEY_SETTINGS",
    "ACOUSTID_APPLICATION_KEY_URL",
    "ACOUSTID_MIX_UP_HINT",
    "ACOUSTID_REJECTION_REASONS",
    "ACOUSTID_SAME_KEYS_MESSAGE",
    "ACOUSTID_SETTINGS_SECTION",
    "ACOUSTID_USER_KEY_DESCRIPTION",
    "ACOUSTID_USER_KEY_LABEL",
    "ACOUSTID_USER_KEY_LINK",
    "ACOUSTID_USER_KEY_SETTINGS",
    "ACOUSTID_USER_KEY_URL",
    "acoustid_key_test_problem",
    "acoustid_keys_match",
    "acoustid_rejection_next_step",
    "acoustid_rejection_problem",
    "acoustid_rejection_setting",
    "acoustid_rejection_title",
    "acoustid_rejection_words",
    "acoustid_stored_keys_match",
    "application_key_configured",
    "application_key_log_filter",
    "matches_packaged_application_key",
    "packaged_application_key_state",
    "resolve_application_key",
]
