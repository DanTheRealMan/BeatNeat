"""Samples of the songs of a sound check, for the person who wants to hear them first (0.9.11).

A sample is made from the plan of the check, which the write uses too, so it sounds as the new
file will. It reads the song and writes only into BeatNeat's own temporary folder.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from pathlib import Path
from threading import Lock
from typing import Final

from beatneat.application.sound_rows import WORK, SoundWork
from beatneat.application.sound_samples import (
    SampleFolder,
    TypicalSong,
    make_sample,
    typical_songs,
)
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.sound_comparison import FfmpegListeningEngine
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.sound_check_repository import SoundCheckStore
from beatneat.db.sound_facts_repository import known_songs
from beatneat.domain.sound_chain import SoundChain
from beatneat.domain.sound_plan import Cancelled, SoundEngineError
from beatneat.domain.sound_sample import KnownSong, ListeningEngine, SoundSample

_NOT_THERE: Final = "The check of this song is gone. Check the songs again."
_NOTHING_DONE: Final = "Nothing is done to the sound of this song, so before and after are equal."
_CHANGED: Final = "The song changed after the check. Check the songs again."


def listening_engine(settings: UserSettings) -> ListeningEngine:
    """The sound engine of this computer that can also lay out samples. A test puts another one
    here."""

    return FfmpegListeningEngine(
        codec=FfmpegCodec(executable=settings.ffmpeg_executable),
        fingerprints=ChromaprintAdapter(executable=settings.fingerprint_executable),
    )


class ListeningRoom:
    """The samples of one page. ``close`` removes them all."""

    def __init__(
        self, sessions: SessionFactory, cache_dir: Path, settings: Callable[[], UserSettings]
    ) -> None:
        self._sessions = sessions
        self._cache_dir = cache_dir
        self._settings = settings
        self._lock = Lock()
        self._folder: SampleFolder | None = None
        self._closed = False

    def typical(
        self, check_run_id: str, chain: SoundChain, *, leave_out: Collection[Path] = ()
    ) -> tuple[TypicalSong, ...]:
        """The songs of this check that show the most of what ``chain`` does. No song is read."""

        with self._sessions() as session:
            songs = known_songs(session, check_run_id=check_run_id)
        return typical_songs(songs, chain, leave_out=leave_out)

    def song(self, path: Path) -> KnownSong:
        with self._sessions() as session:
            return next(iter(known_songs(session, (path,))), KnownSong(path))

    def sample(
        self,
        check_run_id: str,
        path: Path,
        *,
        at: float | None = None,
        is_cancelled: Cancelled | None = None,
    ) -> SoundSample:
        """30 seconds of the song from ``at``, before and after what the check planned."""

        key = normalize_path(path)
        found = SoundCheckStore(self._sessions).parts(check_run_id, [key], "work").get(key)
        if found is None:
            raise SoundEngineError(_NOT_THERE)
        work: SoundWork = WORK.validate_python(found)
        if work.plan is None:
            raise SoundEngineError(_NOTHING_DONE)
        source = work.item.source
        _require_unchanged(source, work)
        return make_sample(
            listening_engine(self._settings()),
            source,
            work.plan,
            self._samples(),
            at=at,
            is_cancelled=is_cancelled,
        )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            folder = self._folder
        if folder is not None:
            folder.close()

    def _samples(self) -> SampleFolder:
        with self._lock:
            if self._folder is None:
                self._folder = SampleFolder(self._cache_dir)
                if self._closed:
                    self._folder.close()
            return self._folder


def _require_unchanged(source: Path, work: SoundWork) -> None:
    """The plan names the samples of the song that was checked, not of another one."""

    known = work.item.source_identity
    try:
        now = source.stat()
    except OSError as error:
        raise SoundEngineError(f"The song can't be read: {error.strerror or error}") from error
    if known is not None and (now.st_size, now.st_mtime_ns) != (
        known.size_bytes,
        known.modified_time_ns,
    ):
        raise SoundEngineError(_CHANGED)


__all__ = ["ListeningRoom", "listening_engine"]
