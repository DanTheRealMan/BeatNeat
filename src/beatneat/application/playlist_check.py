"""Checks of the whole library for new playlists (0.8.64): when they run, and one check.

The playlist index (``application/playlist_index.py``) knows every library folder's playlists.
Before 0.8.64 every rename or move Apply checked the whole library first (about 18 s on the
test share with 25,264 folders). Check for new playlists (``playlist_index_check_mode``) now
chooses when that whole check runs:

* ``background`` (default): once start-up has settled (:data:`START_UP_SETTLE_SECONDS`), after
  each completed scan, and every :data:`BACKGROUND_INTERVAL_SECONDS` while BeatNeat is open
  and nothing else runs. An Apply checks only the moving songs' own folders.
* ``each_apply``: every Apply checks the whole library first (0.8.61 to 0.8.63); nothing runs in
  the background.
* ``app_open``: one check once start-up has settled, and after completed scans.
* ``manual``: after completed scans, and on Check for new playlists now.

The desktop (``ui/playlist_check_controller.py``) and the automation server
(``automation/playlist_check_server.py``) both follow the setting, each with its own
:class:`CheckSchedule`; the index lets only one process check the whole library at a time. A
background check reads Network share: files read at once folders at a time, has Pause (it keeps
what it checked), and steps aside while an Apply runs (``PlaylistIndex.should_yield``).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

if TYPE_CHECKING:
    from beatneat.application.playlist_index import SearchFacts, SearchProgress
    from beatneat.db.engine import SessionFactory

_LOGGER = logging.getLogger(__name__)

CHECK_MODES: Final = ("background", "each_apply", "app_open", "manual")
# What each choice is called where a person reads it.
CHECK_MODE_LABELS: Final[dict[str, str]] = {
    "background": "In the background",
    "each_apply": "Before each Apply",
    "app_open": "Once when BeatNeat opens",
    "manual": "Only after scans and when asked",
}
# The first background check waits this long after start-up, so it never competes with it.
START_UP_SETTLE_SECONDS: Final = 120.0
BACKGROUND_INTERVAL_SECONDS: Final = 6 * 3600.0
# A check that could not run (another process checked, or it stepped aside) is tried again
# after this long at the earliest.
RETRY_SECONDS: Final = 600.0
_NS: Final = 1_000_000_000

type CheckState = Literal["done", "paused", "busy", "cancelled", "off", "no_folders", "failed"]


def checks_enabled(settings: Any) -> bool:
    """Whole checks run only while playlists follow changes and the index is on."""

    return bool(getattr(settings, "playlist_files_follow_changes", False)) and bool(
        getattr(settings, "playlist_index_enabled", False)
    )


def check_mode(settings: Any) -> str:
    mode = str(getattr(settings, "playlist_index_check_mode", "background"))
    return mode if mode in CHECK_MODES else "background"


def age_words(whole_check_ns: int | None, now_ns: int | None = None) -> str:
    """ "Playlists last checked 2 h ago" (or "just now", "5 min ago", "3 days ago"; "Playlists
    not checked yet" before the first whole check)."""

    if whole_check_ns is None:
        return "Playlists not checked yet"
    seconds = max(0.0, ((now_ns or time.time_ns()) - whole_check_ns) / _NS)
    if seconds < 60:
        when = "just now"
    elif seconds < 3600:
        when = f"{int(seconds // 60)} min ago"
    elif seconds < 2 * 86_400:
        when = f"{int(seconds // 3600)} h ago"
    else:
        when = f"{int(seconds // 86_400)} days ago"
    return f"Playlists last checked {when}"


def _moment_words(whole_check_ns: int) -> str:
    from datetime import datetime

    moment = datetime.fromtimestamp(whole_check_ns / _NS)
    today = datetime.now().date()
    return moment.strftime("%H:%M") if moment.date() == today else moment.strftime("%Y-%m-%d %H:%M")


def known_from_words(whole_check_ns: int) -> str:
    """Skip's words: "use the playlists known from 14:05" (a date when it is not today)."""

    return f"use the playlists known from {_moment_words(whole_check_ns)}"


def skip_note(whole_check_ns: int | None) -> str:
    """The Apply's History note after Skip."""

    if whole_check_ns is None:
        return "Playlists: skipped the check of every folder."
    return (
        "Playlists: skipped the check of every folder and used the playlists known from "
        f"{_moment_words(whole_check_ns)}."
    )


@dataclass(slots=True)
class CheckSchedule:
    """When this process's next background check is due (the desktop's and the server's)."""

    started: float
    ran_at_start: bool = False
    # No background check starts before this moment (monotonic seconds).
    not_before: float | None = None

    def due(self, mode: str, *, now: float, whole_check_ns: int | None, now_ns: int) -> str | None:
        """Why a background check is due now ("start-up", "every 6 hours"), else None."""

        if mode not in {"background", "app_open"} or now - self.started < START_UP_SETTLE_SECONDS:
            return None
        if self.not_before is not None and now < self.not_before:
            return None
        if not self.ran_at_start:
            return "start-up"
        if mode == "background" and (
            whole_check_ns is None or now_ns - whole_check_ns >= BACKGROUND_INTERVAL_SECONDS * _NS
        ):
            return "every 6 hours"
        return None

    def finished(self, state: CheckState, *, now: float) -> None:
        """A check this process started ended (``state``).

        A check that ran, or one another process was running, counts as the start-up check. A
        Cancel also counts, and the next background check waits a whole interval. Any other end
        (a pause, a failure) is tried again after :data:`RETRY_SECONDS`."""

        if state == "done":
            self.not_before = None
        elif state == "cancelled":
            self.not_before = now + BACKGROUND_INTERVAL_SECONDS
        else:
            self.not_before = now + RETRY_SECONDS
        if state in {"done", "busy", "off", "no_folders", "cancelled"}:
            self.ran_at_start = True


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    """How one whole check ended."""

    state: CheckState
    facts: SearchFacts | None = None
    message: str = ""


def run_whole_check(
    session_factory: SessionFactory,
    settings: Any,
    *,
    cancelled: Callable[[], bool] | None = None,
    paused: Callable[[], bool] | None = None,
    progress: SearchProgress | None = None,
) -> CheckOutcome:
    """Check every library folder for new and changed playlists (a background check: it steps
    aside for an Apply and does not run beside another process's whole check)."""

    from beatneat.application.parallel_work import read_lanes
    from beatneat.application.playlist_file_updates import (
        PlaylistReviewStopped,
        _saved_playlist_roots,
    )
    from beatneat.application.playlist_index import (
        DEFAULT_FULL_LISTING_DAYS,
        PlaylistCheckBusy,
        PlaylistSearchPaused,
        playlist_index_for,
    )

    if not checks_enabled(settings):
        return CheckOutcome("off", message="Playlist checks are off.")
    roots = _saved_playlist_roots(session_factory)
    if not roots:
        return CheckOutcome("no_folders", message="No library folders are saved.")
    index = playlist_index_for(session_factory)
    try:
        facts = index.refresh(
            roots,
            full_listing_days=int(
                getattr(settings, "playlist_index_full_listing_days", DEFAULT_FULL_LISTING_DAYS)
            ),
            lanes=read_lanes(settings),
            cancelled=cancelled,
            paused=paused,
            progress=progress,
            background=True,
        )
    except PlaylistSearchPaused:
        return CheckOutcome("paused", message="The playlist check paused; what it checked is kept.")
    except PlaylistCheckBusy as exc:
        return CheckOutcome("busy", message=str(exc))
    except PlaylistReviewStopped:
        return CheckOutcome("cancelled", message="The playlist check was cancelled.")
    except Exception as exc:  # reported; the next check tries again
        _LOGGER.info("The playlist check failed: %s", exc)
        return CheckOutcome("failed", message=f"The playlist check failed: {exc}")
    return CheckOutcome("done", facts, message=done_words(facts))


def done_words(facts: SearchFacts) -> str:
    folders = facts.folders_checked
    return (
        f"Checked {folders:,} folder{'' if folders == 1 else 's'} for new playlists; "
        f"{facts.playlists_known:,} playlist{'' if facts.playlists_known == 1 else 's'} known"
    )


def check_status(session_factory: SessionFactory, settings: Any) -> dict[str, Any]:
    """The checks' state for the automation server and the desktop's status line."""

    from datetime import UTC, datetime

    from beatneat.application.playlist_index import playlist_index_for

    index = playlist_index_for(session_factory)
    whole = index.whole_check_ns()
    return {
        "mode": check_mode(settings),
        "mode_label": CHECK_MODE_LABELS[check_mode(settings)],
        "enabled": checks_enabled(settings),
        "last_checked_at": None
        if whole is None
        else datetime.fromtimestamp(whole / _NS, UTC).isoformat(),
        "last_checked": age_words(whole),
        "playlists_to_catch_up": len(index.catch_up()),
    }


__all__ = [
    "BACKGROUND_INTERVAL_SECONDS",
    "CHECK_MODES",
    "CHECK_MODE_LABELS",
    "RETRY_SECONDS",
    "START_UP_SETTLE_SECONDS",
    "CheckOutcome",
    "CheckSchedule",
    "age_words",
    "check_mode",
    "check_status",
    "checks_enabled",
    "done_words",
    "known_from_words",
    "run_whole_check",
    "skip_note",
]
