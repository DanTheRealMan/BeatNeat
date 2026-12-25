"""A single recording conductor. Inspect the source before editing an in-memory tag.

Only an absent native field with no competing credit is writable. Never split a
name on punctuation or use one of the musicians as a substitute for a conductor.
"""

from __future__ import annotations

import io
import re
import struct
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from mutagen import MutagenError
from mutagen.apev2 import APENoHeaderError, APEv2
from mutagen.flac import FLAC
from mutagen.id3 import TPE3
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm
from mutagen.mp4._atom import AtomError, Atoms
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from beatneat.audio.id3_version import is_v24
from beatneat.domain.conductor import ConductorPlan
from beatneat.domain.song_artists import valid_artist_text

_VORBIS = {".flac": FLAC, ".ogg": OggVorbis, ".opus": OggOpus}
_SUPPORTED = frozenset({".mp3", ".mp2", ".m4a", ".mp4", *_VORBIS})
_MP4 = "----:com.apple.iTunes:CONDUCTOR"
_KEYS = {"id3": "TPE3", "mp4": _MP4, "vorbis": "CONDUCTOR"}
_PEOPLE = {"TIPL", "IPLS", "TMCL"}
_ALIASES = {"conductor", "conductors", "conductorname", "conductedby", "tpe3", "tp3"}


@dataclass(frozen=True, slots=True)
class StoredConductor:
    native: str
    value: str | None = None
    protected: bool = False
    conflict: str | None = None


_UNSAFE = StoredConductor("unsupported", protected=True)


def supports_conductor(path: Path) -> bool:
    return path.suffix.casefold() in _SUPPORTED


def conductor_key(key: str) -> bool:
    """The exact snapshot slots managed by a verified conductor addition."""
    if key in {"ID3:TPE3", f"MP4:{_MP4}"}:
        return True
    prefix, _, name = key.rpartition(":")
    return prefix in {"FLAC:VORBIS", "OGG:VORBIS", "OGG:OPUS"} and name.upper() == "CONDUCTOR"


def _valid(name: str) -> bool:
    return valid_artist_text(name) and "\ufffd" not in name


def _label(key: str) -> str:
    return re.sub(r"[\W_]", "", key.rsplit(":", 1)[-1]).casefold()


def _performer_credit(values: Any) -> bool:
    """Some editors store a role in parentheses on a PERFORMER comment."""
    for value in values:
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
        if not isinstance(value, str) or re.search(r"\(\s*conductor\s*\)", value, re.I):
            return True
    return False


def _read(native: str, entries: Iterable[tuple[str, Any]]) -> StoredConductor:
    kind = "id3" if native.startswith("id3") else native
    blocked = StoredConductor(native, protected=True)
    name = None
    for key, values in entries:
        if kind == "id3":
            if key in _PEOPLE:
                for pair in values.people:
                    if len(pair) != 2:
                        return blocked
                    if _label(pair[0]) in _ALIASES:
                        return StoredConductor(native, protected=True, conflict=key.lower())
            values = getattr(values, "text", ())
        label = _label(key)
        if label == "performer" and _performer_credit(values):
            return StoredConductor(native, protected=True, conflict="performer")
        if label not in _ALIASES:
            continue
        if kind == "id3" and key.startswith("TXXX:"):
            conflict = "txxx" if key.upper() == "TXXX:CONDUCTOR" else "custom"
            return StoredConductor(native, protected=True, conflict=conflict)
        if kind == "vorbis" and key.upper() == "CONDUCTEDBY":
            return StoredConductor(native, protected=True, conflict="conductedby")
        if kind == "mp4" and key == "----:com.apple.iTunes:conductor":
            return StoredConductor(native, protected=True, conflict="mp4_lowercase")
        if (key.upper() if kind == "vorbis" else key) != _KEYS[kind] or name is not None:
            return blocked
        if not isinstance(values, list) or len(values) != 1:
            return blocked
        value = values[0]
        if kind == "mp4":
            if (
                not isinstance(value, MP4FreeForm)
                or value.dataformat != AtomDataType.UTF8
                or value.version
            ):
                return blocked
            value = value.decode("utf-8", errors="replace")
        if not _valid(value):
            return blocked
        name = value
    return StoredConductor(native, name)


def _read_id3(data: bytes) -> StoredConductor:
    """Inspect each frame before a tag reader can merge duplicates or translate IPLS."""
    from beatneat.audio.tag_preservation import _lone_frames, _raw_id3_frames_in, _synchsafe

    if not data:
        return StoredConductor("id3v23")  # The writer's default for new tags.
    version, frames = _raw_id3_frames_in(io.BytesIO(data))
    if version not in {3, 4} or data[4:6] != b"\0\0" or len(data) != 10 + _synchsafe(data[6:10]):
        return _UNSAFE
    native = f"id3v2{version}"
    entries = []
    position = 10
    for frame_id, raw in frames:
        # The preservation walk skips malformed IDs and zero-length frames.
        # Neither a gap nor nonzero bytes in padding can prove an empty slot.
        if not data.startswith(raw, position) or raw[8:10] != b"\0\0":
            return StoredConductor(native, protected=True)
        position += len(raw)
        if frame_id in _PEOPLE or frame_id in {"TPE3", "TXXX"}:
            parsed = _lone_frames(version, raw)
            if len(parsed) != 1 or parsed[0].FrameID != frame_id:
                return StoredConductor(native, protected=True)
            entries.append((parsed[0].HashKey, parsed[0]))
    if data.count(b"\0", position) != len(data) - position:
        return StoredConductor(native, protected=True)
    return _read(native, entries)


def _secondary_tag(path: Path) -> StoredConductor | None:
    """An APEv2 tag beside the primary one can carry another credit."""
    try:
        tags = cast(Any, APEv2)(path)
    except APENoHeaderError:
        return None
    labels = {_label(key) for key in tags}
    if labels & _ALIASES:
        return StoredConductor("unsupported", protected=True, conflict="apev2")
    return _UNSAFE if "performer" in labels else None


def _read_mp4(path: Path) -> StoredConductor:
    """Mutagen follows one ilst and merges duplicate freeforms, even empty ones."""
    blocked = StoredConductor("mp4", protected=True)
    with path.open("rb") as stream:
        atoms: Any = cast(Any, Atoms)(stream)
        lists = [item for atom in atoms.atoms for item in atom.findall(b"ilst", recursive=True)]
        if lists and lists != [atoms[b"moov.udta.meta.ilst"]]:
            return blocked
        for atom in lists[0].children if lists else ():
            if atom.name != b"----":
                continue
            if atom.datalength > 1024 * 1024:
                return blocked
            complete, raw = atom.read(stream)
            start = int.from_bytes(raw[:4], "big")
            end = start + int.from_bytes(raw[start : start + 4], "big")
            if (
                not complete
                or raw[4:8] != b"mean"
                or start < 12
                or raw[start + 4 : start + 8] != b"name"
                or end < start + 12
                or end + 16 > len(raw)
            ):
                return blocked
            # Reject a broken size even when the decoder salvages one text value.
            while end < len(raw):
                length = int.from_bytes(raw[end : end + 4], "big")
                if length < 16 or raw[end + 4 : end + 8] != b"data" or end + length > len(raw):
                    return blocked
                end += length
    return _in_memory(cast(Any, MP4)(path).tags, "mp4")


def read_conductor(path: Path, *, suffix: str | None = None) -> StoredConductor:
    """Read without translation, even on a staged path with a temporary suffix."""
    from beatneat.audio.id3_writer import (
        ID3WriteError,
        _mpeg_layers_for,
        _require_mpeg_payload,
        read_id3v2_tag_bytes,
    )

    extension = (suffix or path.suffix).casefold()
    if extension not in _SUPPORTED:
        return StoredConductor("unsupported")
    try:
        if secondary := _secondary_tag(path):
            return secondary
        if extension in {".mp3", ".mp2"}:
            data = read_id3v2_tag_bytes(path)
            if data is None:
                return _UNSAFE
            with path.open("rb") as stream:
                stream.seek(len(data))
                if stream.read(3) == b"ID3":
                    return _UNSAFE
            _require_mpeg_payload(path, _mpeg_layers_for(extension))
            return _read_id3(data)
        if extension in {".mp4", ".m4a"}:
            return _read_mp4(path)
        audio = cast(Any, _VORBIS[extension])(path)
        if extension == ".flac":
            with path.open("rb") as stream:
                if stream.read(3) == b"ID3":
                    return _UNSAFE
            if sum(block.code == 4 for block in audio.metadata_blocks) > 1:
                return _UNSAFE
        return _in_memory(audio.tags, "vorbis")
    except (
        OSError,
        MutagenError,
        ID3WriteError,
        AtomError,
        struct.error,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        OverflowError,
    ):
        return _UNSAFE


def prepare_conductor(path: Path, name: str | None) -> StoredConductor | None:
    """Recheck the original bytes and bind the expected field and container version."""
    from beatneat.audio.id3_writer import ID3WriteError

    if name is None:
        return None
    current = read_conductor(path)
    if current.native == "unsupported" or current.protected or current.value or not _valid(name):
        raise ID3WriteError("A conductor can only be added to a safely empty field.")
    return StoredConductor(current.native, name)


def prepare_planned_conductor(path: Path, plan: ConductorPlan | None) -> StoredConductor | None:
    """A version change can alter the on-disk representation of the credit."""
    from beatneat.audio.id3_writer import ID3WriteError

    if plan is None or plan.value is None:
        return None
    expected = prepare_conductor(path, plan.value)
    if expected is None or expected.native != plan.native:
        raise ID3WriteError("The native conductor field changed after the preview.")
    return expected


def verify_conductor(expected: StoredConductor | None, path: Path, *, suffix: str) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    if expected is not None and read_conductor(path, suffix=suffix) != expected:
        raise ID3WriteError("The staged conductor or tag version differs from the plan.")


def verify_rendered_conductor(expected: StoredConductor | None, data: bytes) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    if expected is not None and _read_id3(data) != expected:
        raise ID3WriteError("The rehearsed conductor or tag version differs from the plan.")


def _in_memory(tags: Any, kind: str) -> StoredConductor:
    if kind not in _KEYS:
        return _UNSAFE
    if tags is None:
        return StoredConductor(kind)
    if kind == "id3":
        if tags.size and tags.version not in {(2, 3, 0), (2, 4, 0)}:
            return _UNSAFE
        if tags.f_unsynch or tags.f_extended:
            return _UNSAFE
        native = "id3v24" if is_v24(tags) else "id3v23"
        return _read(native, tags.items())
    if kind == "mp4" and getattr(tags, "_failed_atoms", None):
        return StoredConductor(kind, protected=True)
    if kind == "vorbis" and isinstance(tags, list):
        # Iterating the original comments keeps duplicate keys visible in one pass.
        return _read(kind, ((key, [value]) for key, value in tags))
    return _read(kind, tags.items())


def apply_conductor(tags: Any, name: str, *, kind: str) -> None:
    """Add the missing native field in memory after prepare_conductor checked the file."""
    from beatneat.audio.id3_writer import ID3WriteError

    current = _in_memory(tags, kind)
    if tags is None or not _valid(name) or current.protected or current.value:
        raise ID3WriteError("A conductor needs one valid name and an empty native field.")
    if kind == "id3":
        # One name fits both versions. Leave the version choice to the shared writer.
        encoding = 3 if current.native == "id3v24" else 1
        tags.add(cast(Any, TPE3)(encoding=encoding, text=[name]))
    elif kind == "mp4":
        tags[_MP4] = [cast(Any, MP4FreeForm)(name.encode("utf-8"))]
    else:
        tags["CONDUCTOR"] = [name]


def require_conductor_written(tags: Any, name: str, *, kind: str) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    current = _in_memory(tags, kind)
    if current.protected or not _valid(name) or current.value != name:
        raise ID3WriteError("The staged conductor did not verify.")
