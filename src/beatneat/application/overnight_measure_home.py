"""What Home says about the overnight measurement of mood, tempo and key (0.8.64).

* **Running and next > Later** lists the next window with how much of the Library is measured
  ("Mood, tempo and key · Nightly · 12,400 of 150,274 measured · 02:00 Tonight"), from
  :func:`overnight_check`;
* **Your decisions > Also waiting for you** says how many BPM and key suggestions the last
  finished overnight pass left to review, with a link to its results and the existing preview
  (:func:`overnight_suggestions`). Nothing is written without that preview and its
  confirmation.

The counts read the inventory and the measurements once (index reads of about 150,000 rows);
Home reads its runtime every 2 seconds while a run is active, so a count is kept for a few
minutes per database.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.overnight_measure import (
    STATE_FILE_NAME,
    OvernightSettings,
    OvernightStateStore,
    kind_names,
)

DESTINATION: Final = "overnight_measure"
SUGGESTIONS_DESTINATION: Final = "overnight_suggestions"
# How long Home keeps a count before reading it again.
CACHE_SECONDS: Final = 300.0
_CACHE: dict[tuple[Any, ...], tuple[float, Any]] = {}
_CACHE_LOCK = threading.Lock()


def _cached[T](key: tuple[Any, ...], read: Callable[[], T], *, clock: float | None = None) -> T:
    moment = time.monotonic() if clock is None else clock
    with _CACHE_LOCK:
        kept = _CACHE.get(key)
        if kept is not None and moment - kept[0] < CACHE_SECONDS:
            return kept[1]  # type: ignore[no-any-return]
    value = read()
    with _CACHE_LOCK:
        _CACHE[key] = (moment, value)
    return value


def forget_counts() -> None:
    """Read the counts again at the next look (a test, or after a pass finished)."""

    with _CACHE_LOCK:
        _CACHE.clear()


def _mood_available() -> bool:
    from beatneat.audio.mood_signal import mood_addon_available

    return mood_addon_available()


def _roots(session: Session) -> list[Path]:
    from beatneat.db.repositories import RootRepository

    return [root.path for root in RootRepository(session).list_roots() if root.available]


def progress_note(total: int, measured: int) -> str:
    """'12,400 of 150,274 measured', 'all 150,274 measured', 'no Library tracks yet'."""

    if total <= 0:
        return "no Library tracks yet"
    if measured >= total:
        return f"all {total:,} measured"
    return f"{measured:,} of {total:,} measured"


@dataclass(frozen=True, slots=True)
class OvernightCheck:
    label: str
    at: datetime | None
    cadence: str
    note: str


def overnight_check(
    session_factory: sessionmaker[Session] | None,
    settings: Any,
    local: datetime,
    *,
    mood_available: bool | None = None,
) -> OvernightCheck:
    """The Later row: the next window's start (now, inside a window), and the progress."""

    schedule = OvernightSettings.of(
        settings, mood_available=_mood_available() if mood_available is None else mood_available
    )
    label = kind_names(schedule.kinds)
    if not schedule.active:
        return OvernightCheck(label, None, "Nightly", "")
    at = schedule.window_containing(local) or schedule.next_start(local)
    note = ""
    if session_factory is not None:
        bind = session_factory.kw.get("bind")
        key = ("progress", str(getattr(bind, "url", id(session_factory))), schedule.kinds)

        def read() -> str:
            from beatneat.db.track_measurements import progress

            with session_factory() as session:
                found = progress(session, _roots(session), schedule.kinds, current_tempo_rule=True)
            note = progress_note(found.total, found.measured)
            if found.blocked:
                labels = {
                    "no_audio": "with no audio",
                    "decode_failed": "with decoder errors",
                    "no_bpm": "without a clear tempo",
                    "no_key": "without a clear key",
                    "insufficient_signal": "without a clear tempo or key",
                    "abstained": "without a clear mood",
                }
                details = ", ".join(
                    f"{count:,} {labels[reason]}" for reason, count in found.reasons
                )
                note += (
                    f" · {found.blocked:,} can't be measured ({details}) · {found.remaining:,} left"
                )
            return note

        try:
            note = _cached(key, read)
        except Exception:  # a count Home cannot read leaves the row without it
            note = ""
    return OvernightCheck(label, at, "Nightly", note)


def overnight_suggestions(
    session_factory: sessionmaker[Session], data_dir: Path
) -> tuple[int, str | None]:
    """How many BPM and key suggestions the last finished overnight tempo and key pass left
    whose tracks have not changed since (a written tag changes the file), and that run."""

    state = OvernightStateStore(data_dir / STATE_FILE_NAME).load()
    completed = state.get("completed")
    run_id = completed.get("tempo_key") if isinstance(completed, dict) else None
    if not isinstance(run_id, str) or len(run_id) != 32:
        return 0, None
    bind = session_factory.kw.get("bind")

    def read() -> int:
        from beatneat.db.tempo_key_batch_repository import STILL_SUGGESTS

        with session_factory() as session:
            return int(
                session.execute(
                    text(
                        "SELECT count(*) FROM tempo_key_batch_tracks AS track "
                        "JOIN inventory_records AS inventory ON inventory.id = track.inventory_id "
                        "AND inventory.size_bytes = track.size_bytes "
                        "AND inventory.modified_time_ns = track.modified_time_ns "
                        "AND inventory.status <> 'unavailable' "
                        f"WHERE track.run_id = :run AND {STILL_SUGGESTS}"  # nosec B608
                    ),
                    {"run": run_id},
                ).scalar_one()
                or 0
            )

    count = _cached(("suggestions", str(getattr(bind, "url", id(session_factory))), run_id), read)
    return count, run_id if count else None


__all__ = [
    "CACHE_SECONDS",
    "DESTINATION",
    "SUGGESTIONS_DESTINATION",
    "OvernightCheck",
    "forget_counts",
    "overnight_check",
    "overnight_suggestions",
    "progress_note",
]
