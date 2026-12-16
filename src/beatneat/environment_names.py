"""Recognize retired setting names without reading their values."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable, Mapping
from typing import Final, Literal

LEGACY_PREFIX: Final = "MP3_CLEANER_"
BEATNEAT_PREFIX: Final = "BEATNEAT_"

# Print only names from this list. A user-supplied suffix can itself be private.
_REQUIRED: Final = (
    "DATABASE_URL",
    "LIBRARY_DIR",
    "API_TOKEN",
    "API_PLAYBACK_TOKEN",
    "CONTAINER_PROFILE",
    "ACOUSTID_CREDENTIAL_REF",
    "ACOUSTID_CLIENT_KEY",
    "ACOUSTID_USER_API_KEY",
    "MUSICBRAINZ_USERNAME",
    "MUSICBRAINZ_PASSWORD",
    "FANARTTV_CREDENTIAL_REF",
    "THEAUDIODB_CREDENTIAL_REF",
    "LASTFM_CREDENTIAL_REF",
    "BRAVE_SEARCH_CREDENTIAL_REF",
    "DISCOGS_CREDENTIAL_REF",
)
_OPTIONAL: Final = (
    "SCHEMA_VERSION",
    "SQLITE_LIBRARY",
    "WORKER_PROCESSES_CAP",
    "WORKER_PROCESS",
    "PLEX_ARTWORK_RECHECK_DELAY_SECONDS",
    "FULL_AUTO_PLEX_WAVE_TRACKS",
    "SETUP_FAULTS",
    "PLUGIN_TOOLS",
    "ADDONS",
)
_REMINDER: Final = (
    "Change the start of the setting name from MP3_CLEANER_ to BEATNEAT_ and keep its value."
)


class RetiredSettingError(ValueError):
    """Proceeding could select a different library, permission or connection."""


_notice_state: Literal["pending", "shown"] | None = None


def _notice(desktop: bool) -> None:
    global _notice_state
    if _notice_state is not None:
        return
    # The desktop checks names before Qt starts. Keep no setting names or
    # values here, and suppress repeats from the later AppSettings reads.
    _notice_state = "pending" if desktop else "shown"
    if not desktop and sys.stderr is not None:
        print(_REMINDER, file=sys.stderr)


def take_desktop_reminder() -> str | None:
    """Give the first desktop window the one reminder queued at startup."""
    global _notice_state
    if _notice_state != "pending":
        return None
    _notice_state = "shown"
    return _REMINDER


def _check(names: Iterable[str], *, desktop: bool = False) -> None:
    # AppSettings matches case-insensitively. Do not accept a different spelling
    # of a direct, case-sensitive lookup as permission to use its default.
    present = set(names)
    normalized = {key.upper() for key in present}
    for suffix in _REQUIRED:
        source = (
            present
            if suffix in {"API_TOKEN", "API_PLAYBACK_TOKEN", "CONTAINER_PROFILE", "LIBRARY_DIR"}
            else normalized
        )
        if LEGACY_PREFIX + suffix in source and BEATNEAT_PREFIX + suffix not in source:
            raise RetiredSettingError(
                f"Change {LEGACY_PREFIX}{suffix} to {BEATNEAT_PREFIX}{suffix} and keep its value."
            )
    if any(
        LEGACY_PREFIX + suffix in normalized and BEATNEAT_PREFIX + suffix not in normalized
        for suffix in _OPTIONAL
    ):
        _notice(desktop)


def startup_allowed(*, desktop: bool = False) -> bool:
    """Call before the first library, credential store, worker or server access."""
    try:
        _check(os.environ, desktop=desktop)
    except RetiredSettingError as exc:
        if desktop:
            from beatneat.ui.folder_choice import inform_desktop

            inform_desktop(str(exc), error=True)
        elif sys.stderr is not None:
            print(str(exc), file=sys.stderr)
        return False
    return True


def legacy_name(name: str) -> str:
    return LEGACY_PREFIX + name.removeprefix(BEATNEAT_PREFIX)


def environment_value(
    name: str, default: str | None = None, *, environment: Mapping[str, str] | None = None
) -> str | None:
    """The previous spelling never selects a value, including outside the CLI."""
    values = os.environ if environment is None else environment
    if name not in values and legacy_name(name) in values:
        _check((legacy_name(name),))
    return values.get(name, default)


def check_settings_sources(*sources: Mapping[str, str | None]) -> None:
    """Check both tiers together. A replacement in either one supersedes an old key."""
    _check(name.upper() for source in sources for name in source)
