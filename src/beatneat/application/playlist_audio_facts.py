"""Read the current native tags used to build Plex playlists."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from mutagen import MutagenError

from beatneat.audio import tag_preservation
from beatneat.audio.formats import MediaFormat, media_backend, media_format_for_path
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


def _id3_chunk_format(media_format: MediaFormat) -> bool:
    """0.9.7: a format without a native musical tag writer whose tags are an ID3v2 tag BeatNeat
    reads (WAV and AIFF chunks, MP2, DSF): its BPM, key and mood frames are read, never written
    here."""

    if media_format.tag_system != "id3":
        return False
    if media_format.backend_module is None:
        return True
    return media_backend(media_format).read_embedded_id3_tag is not None


def _read_id3_chunk_tags(path: Path) -> dict[str, tuple[str, ...]]:
    return read_musical_tags(path, tag_preservation.capture(path), include_mood=True)


def read_playlist_audio_facts(path: Path) -> PlaylistAudioFacts | None:
    """Read a stable tag snapshot. None means the current facts were not verified.

    0.9.7: the BPM, key and mood frames of a format whose tags are an ID3v2 tag without a
    native musical tag writer (WAV and AIFF chunks, MP2, DSF) are read too. A media format whose
    BPM, key and mood tags BeatNeat does not read at all (WMA, APE, WavPack and the others) has
    none to read, so its facts are empty without opening the file: playlist rules then use
    BeatNeat's own tempo, key and mood measurements for it, as for a file without those tags.
    Before, such a file stayed unread for good and blocked every rule on BPM, key or mood."""

    reader: Callable[[Path], dict[str, tuple[str, ...]]]
    if musical_tag_write_format(path) is not None:
        reader = partial(read_musical_tags, include_mood=True)
    else:
        media_format = media_format_for_path(path)
        if media_format is None:
            return None
        if not _id3_chunk_format(media_format):
            return PlaylistAudioFacts()
        reader = _read_id3_chunk_tags
    try:
        before = path.stat()
        tags = reader(path)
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
    return facts_from_tags(tags)


def facts_from_tags(tags: Mapping[str, tuple[str, ...]]) -> PlaylistAudioFacts | None:
    """The facts of the musical tag texts ``read_musical_tags`` returns (None: not usable)."""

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
    # 0.9.7: an ID3 chunk's musical frames come from the inspection's own read of the tag (WAV,
    # AIFF, DSF, DFF): no second open of the file.
    musical = inspected.musical_tag_values
    facts = read_playlist_audio_facts(path) if musical is None else facts_from_tags(musical)
    identity = None
    with suppress(OSError):
        after = path.stat()
        if (
            before is not None
            and os.path.samestat(before, after)
            and (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        ):
            identity = (after.st_size, after.st_mtime_ns)
    if musical is not None and identity is None:
        facts = None  # the file changed while it was read: not verified
    return replace(
        inspected,
        custom_tag_identity=identity,
        musical_tag_values=None,
        playlist_audio_fields=facts.document()
        if facts is not None
        else {
            "playlist_audio_ready": False,
            "playlist_bpm": None,
            "playlist_musical_key": None,
            "playlist_moods": None,
        },
    )
