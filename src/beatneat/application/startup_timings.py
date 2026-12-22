"""Best-effort local timing estimates for startup work with no countable total."""

from __future__ import annotations

import json
import math
import os
import time
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from beatneat.application.startup_progress import StartupEvent, StartupStep
from beatneat.file_locations import DataFolderStartupError, location_lock

_FILE_NAME = "startup-timings.json"
_MAX_BYTES = 12_288
_SIZE_INDEPENDENT = frozenset({StartupStep.INSTALLATION, StartupStep.PROGRAM})
# A wait for an update lasts as long as the update does: no estimate for the next start.
_NOT_RECORDED = frozenset({StartupStep.UPDATE})


@dataclass(frozen=True, slots=True)
class StartupTimings:
    path: Path
    database_bytes: int
    prior: dict[str, tuple[int, float]]

    @classmethod
    def load(cls, database: Path, cache_dir: Path) -> StartupTimings:
        """Read the last measured durations without opening the database."""
        try:
            database_bytes = database.stat().st_size
        except OSError:
            database_bytes = 0
        path = cache_dir / _FILE_NAME
        prior: dict[str, tuple[int, float]] = {}
        try:
            if path.is_symlink():
                return cls(path, database_bytes, prior)
            with path.open("rb") as handle:
                payload = handle.read(_MAX_BYTES + 1)
            if len(payload) > _MAX_BYTES:
                return cls(path, database_bytes, prior)
            document = json.loads(payload)
        except (OSError, ValueError, RecursionError):
            return cls(path, database_bytes, prior)
        if isinstance(document, dict):
            for step in StartupStep:
                raw = document.get(step.name)
                if not isinstance(raw, list) or len(raw) != 2:
                    continue
                size, seconds = raw
                if (
                    type(size) is int
                    and size > 0
                    and type(seconds) in {int, float}
                    and 0 < seconds <= 86400
                ):
                    prior[step.name] = (size, float(seconds))
        return cls(path, database_bytes, prior)

    def usual_seconds(self, step: StartupStep) -> float | None:
        """Use history within 25% of the last successful run's database size.

        0.8.64: loading the program and checking the installation do not depend on the
        library, so their last time applies whatever the database's size."""
        measured = self.prior.get(step.name)
        if measured is None:
            return None
        size, seconds = measured
        if step in _SIZE_INDEPENDENT:
            return seconds
        return seconds if 3 * size <= 4 * self.database_bytes <= 5 * size else None

    def save(self, events: Iterable[StartupEvent]) -> None:
        """Record successful steps only. A different launcher may also update this cache."""
        if self.database_bytes <= 0:
            return
        durations = self.prior.copy()
        for event in events:
            if (
                event.step not in _NOT_RECORDED
                and event.state == "done"
                and 0 < event.elapsed <= 86400
                and math.isfinite(event.elapsed)
            ):
                durations[event.step.name] = (self.database_bytes, event.elapsed)
        if durations == self.prior:
            return
        temporary = self.path.with_name(f".{_FILE_NAME}.{uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                json.dump(durations, handle, separators=(",", ":"))
            os.replace(temporary, self.path)
        except OSError:
            pass
        finally:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)


# 0.8.64: the start-up window's choices (the "Startup screen" setting, the theme and the Text
# size), a copy of the saved settings kept beside the database (T1015c). The window is shown
# before the database opens (a restore or a compaction may replace it first) and follows this
# file alone until then; no file means the defaults. Every settings save rewrites it once it
# commits (db/settings_repository), and the start reconciles it with the saved settings once the
# database is open (ui/app._prepare_desktop). Saves carry their database sequence because two
# commits can have identical timestamps and a clock adjustment can reverse the timestamps.
_SCREEN_FILE_NAME = "startup-screen.json"
_SCREEN_KEYS = ("startup_screen", "theme", "font_size")
_SCREEN_MAX_BYTES = 1024
MAX_SCREEN_SEQUENCE = 2**63 - 1
# Windows opens a file without FILE_SHARE_DELETE, so it cannot be replaced while another process
# reads it (and a read can meet a replace): a read tries again this often, a write for about
# 0.2 s, before it gives up (the start reconciles the copy anyway).
_READ_TRIES = 4
_WRITE_TRIES = 9
_HELD_PAUSE_SECONDS = 0.025


@dataclass(frozen=True, slots=True)
class ScreenHint:
    """The start-up window's choices as the copy beside the database has them."""

    choices: dict[str, str]
    # The wall clock is retained for diagnostics. Only the sequence orders committed settings.
    stamp: str | None = None
    sequence: int | None = None


def read_screen_hint(folder: Path) -> ScreenHint | None:
    """The copy of the start-up window's choices in ``folder`` (the database's), or None (no
    file yet, or one that cannot be read or understood)."""

    for attempt in range(_READ_TRIES):
        try:
            return _read_screen_hint(folder / _SCREEN_FILE_NAME)
        except PermissionError:
            if attempt + 1 == _READ_TRIES:
                return None
            time.sleep(_HELD_PAUSE_SECONDS)
        except OSError:
            return None
    return None


def _read_screen_hint(path: Path) -> ScreenHint | None:
    """Keep a sharing error distinct from an absent file while comparing two saves."""

    if path.is_symlink():
        raise OSError("The startup screen file is redirected.")
    try:
        with path.open("rb") as handle:
            payload = handle.read(_SCREEN_MAX_BYTES + 1)
    except FileNotFoundError:
        return None
    if len(payload) > _SCREEN_MAX_BYTES:
        return None
    try:
        document = json.loads(payload)
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, dict):
        return None
    choices = {key: document[key] for key in _SCREEN_KEYS if isinstance(document.get(key), str)}
    if len(choices) != len(_SCREEN_KEYS):
        return None
    stamp = document.get("stamp")
    sequence = document.get("sequence")
    if "sequence" in document and not (
        type(sequence) is int and 0 <= sequence <= MAX_SCREEN_SEQUENCE
    ):
        return None
    return ScreenHint(choices, stamp if isinstance(stamp, str) else None, sequence)


def load_screen_hint(folder: Path) -> dict[str, str] | None:
    """The start-up window's choices saved in ``folder`` (the database's), or None (no file
    yet, or an unreadable one)."""
    hint = read_screen_hint(folder)
    return None if hint is None else dict(hint.choices)


def save_screen_hint(
    folder: Path,
    startup_screen: str,
    theme: str,
    font_size: str,
    *,
    stamp: str | None = None,
    sequence: int | None = None,
    is_current: Callable[[], bool] | None = None,
    force: bool = False,
) -> None:
    """Remember the start-up window's choices for the next start (best effort, atomic).

    Only a strictly later save can supersede a copy. Startup can reconcile a restored
    database with an earlier sequence. Check that the database still agrees while holding
    the same lock as all other publishers, also on every retry after a sharing error.
    """

    if sequence is not None and not (
        type(sequence) is int and 0 <= sequence <= MAX_SCREEN_SEQUENCE
    ):
        return
    choices = {"startup_screen": startup_screen, "theme": theme, "font_size": font_size}
    document: dict[str, object] = dict(choices)
    if stamp is not None:
        document["stamp"] = stamp
    if sequence is not None:
        document["sequence"] = sequence
    path = folder / _SCREEN_FILE_NAME
    for attempt in range(_WRITE_TRIES):
        temporary = path.with_name(f".{_SCREEN_FILE_NAME}.{uuid4().hex}.tmp")
        try:
            with location_lock(path.with_suffix(".lock"), exclusive=True):
                current = _read_screen_hint(path)
                if current is not None:
                    if current == ScreenHint(choices, stamp, sequence):
                        return
                    if not force and (
                        sequence is None
                        or (current.sequence is not None and sequence <= current.sequence)
                    ):
                        return
                if is_current is not None and not is_current():
                    return
                with temporary.open("x", encoding="utf-8") as handle:
                    json.dump(document, handle, separators=(",", ":"))
                os.replace(temporary, path)
            return
        except (PermissionError, DataFolderStartupError):
            if attempt + 1 == _WRITE_TRIES:
                return
        except OSError:
            return
        finally:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
        time.sleep(_HELD_PAUSE_SECONDS)
