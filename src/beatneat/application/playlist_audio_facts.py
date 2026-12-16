"""Read the current native tags used to build Plex playlists."""

from __future__ import annotations

import json
import os
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path

from mutagen import MutagenError

from beatneat.audio.id3_reader import InspectionResult
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.media import inspect_media
from beatneat.audio.musical_tags import musical_tag_write_format, read_musical_tags


def tag_key(value: str) -> str:
    return " ".join(value.replace("♯", "#").replace("♭", "b").split()).casefold()


@dataclass(frozen=True, slots=True)
class PlaylistAudioFacts:
    bpm: float | None = None
    musical_key: str | None = None
    moods: tuple[str, ...] = ()

    def document(self) -> dict[str, float | str | bool | None]:
        return {
            "playlist_audio_ready": True,
            "playlist_bpm": self.bpm,
            "playlist_musical_key": self.musical_key,
            "playlist_moods": json.dumps(self.moods, ensure_ascii=False, separators=(",", ":")),
        }


def read_playlist_audio_facts(path: Path) -> PlaylistAudioFacts | None:
    """Read a stable tag snapshot. None means the current facts were not verified."""
    if musical_tag_write_format(path) is None:
        return None
    try:
        before = path.stat()
        tags = read_musical_tags(path, include_mood=True)
        after = path.stat()
    except (ID3WriteError, MutagenError, OSError, ValueError):
        return None
    if (before.st_size, before.st_mtime_ns, before.st_ino, before.st_dev) != (
        after.st_size,
        after.st_mtime_ns,
        after.st_ino,
        after.st_dev,
    ):
        return None
    if any(not value.strip() for values in tags.values() for value in values):
        return None
    tempos = {_numeric_tempo(value) for value in tags.get("bpm", ())}
    keys = {tag_key(value) for value in tags.get("initial_key", ())}
    if len(tempos) > 1 or len(keys) > 1:
        return None
    moods = tuple(dict.fromkeys(tag_key(value) for value in tags.get("mood", ())))
    return PlaylistAudioFacts(
        bpm=next(iter(tempos), None),
        musical_key=next(iter(keys), None),
        moods=moods,
    )


def _numeric_tempo(value: str) -> float | None:
    try:
        number = float(value)
    except ValueError:
        return None
    return number if 0 < number <= 999 else None


def inspect_with_playlist_tags(path: Path, *, keep_front_cover: bool = False) -> InspectionResult:
    before = None
    with suppress(OSError):
        before = path.stat()
    inspected = inspect_media(path, keep_front_cover=keep_front_cover)
    if inspected.status == "error":
        return inspected
    facts = read_playlist_audio_facts(path)
    identity = None
    with suppress(OSError):
        after = path.stat()
        if (
            before is not None
            and os.path.samestat(before, after)
            and (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        ):
            identity = (after.st_size, after.st_mtime_ns)
    return replace(
        inspected,
        custom_tag_identity=identity,
        playlist_audio_fields=facts.document()
        if facts is not None
        else {
            "playlist_audio_ready": False,
            "playlist_bpm": None,
            "playlist_musical_key": None,
            "playlist_moods": None,
        },
    )
