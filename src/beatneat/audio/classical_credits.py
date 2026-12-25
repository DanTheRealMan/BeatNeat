"""The orchestra and the soloists of a recording. Inspect the source before editing tags.

Only an absent native field with no competing credit is writable, as for the conductor.

- Orchestra: ID3 ``TXXX:ORCHESTRA`` (v2.3 and v2.4), Vorbis ``ORCHESTRA`` (FLAC, Ogg, Opus),
  MP4 ``----:com.apple.iTunes:ORCHESTRA``.
- Soloists: ID3 ``TMCL`` (v2.4 only), Vorbis ``PERFORMER``, MP4
  ``----:com.apple.iTunes:PERFORMER``.

Soloists follow MusicBrainz Picard: one TMCL pair or one PERFORMER value "Name (role)" per
soloist. ID3v2.3 has no musician-credits frame: its IPLS list mixes musicians with engineers and
producers, so a v2.3 file gets no soloists.
"""

from __future__ import annotations

import io
import re
import struct
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from mutagen import MutagenError
from mutagen.apev2 import APENoHeaderError, APEv2
from mutagen.flac import FLAC
from mutagen.id3 import TMCL, TXXX
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm
from mutagen.mp4._atom import AtomError, Atoms
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from beatneat.audio.id3_version import is_v24
from beatneat.domain.classical_credits import (
    ROLES,
    CreditPlan,
    alias_conflict,
    soloist_value,
    split_soloist,
    valid_credit_values,
)
from beatneat.domain.song_artists import valid_artist_text

if TYPE_CHECKING:
    from beatneat.audio.id3_writer import ManagedID3Values

_VORBIS = {".flac": FLAC, ".ogg": OggVorbis, ".opus": OggOpus}
_SUPPORTED = frozenset({".mp3", ".mp2", ".m4a", ".mp4", *_VORBIS})
_FREEFORM = "----:com.apple.iTunes:"
_KEYS = {
    "orchestra": {"id3": "TXXX:ORCHESTRA", "mp4": _FREEFORM + "ORCHESTRA", "vorbis": "ORCHESTRA"},
    "soloists": {"id3": "TMCL", "mp4": _FREEFORM + "PERFORMER", "vorbis": "PERFORMER"},
}
_ORCHESTRA = {"orchestra", "orchestras", "orchestraname", "performingorchestra", "ensemble"}
_SOLOISTS = {"performer", "performers", "soloist", "soloists", "musiciancredits"}
_ENSEMBLE_ROLE = re.compile(r"\(\s*(?:orchestra|ensemble)\s*\)\s*$", re.I)
_PEOPLE = {"TIPL", "IPLS", "TMCL"}


@dataclass(frozen=True, slots=True)
class StoredCredit:
    role: str
    native: str
    values: tuple[str, ...] = ()
    protected: bool = False
    conflict: str | None = None


def _unsafe(role: str) -> StoredCredit:
    return StoredCredit(role, "unsupported", protected=True)


def supports_credits(path: Path) -> bool:
    return path.suffix.casefold() in _SUPPORTED


def credit_key(role: str, key: str) -> bool:
    """The exact snapshot slots managed by a verified orchestra or soloist addition."""
    keys = _KEYS[role]
    if key in {"ID3:" + keys["id3"], "MP4:" + keys["mp4"]}:
        return True
    prefix, _, name = key.rpartition(":")
    return prefix in {"FLAC:VORBIS", "OGG:VORBIS", "OGG:OPUS"} and name.upper() == keys["vorbis"]


def _label(key: str) -> str:
    return re.sub(r"[\W_]", "", key.rsplit(":", 1)[-1]).casefold()


def _text(value: Any) -> str | None:
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    return value if isinstance(value, str) and valid_artist_text(value, limit=1000) else None


def _read(role: str, native: str, entries: Iterable[tuple[str, Any]]) -> StoredCredit:
    """Read raw entries for one role. A competing credit blocks the addition and is named."""
    kind = "id3" if native.startswith("id3") else native
    blocked = StoredCredit(role, native, protected=True)
    native_key = _KEYS[role][kind]
    found: list[str] | None = None
    for key, raw in entries:
        label = _label(key)
        if kind == "id3" and key in _PEOPLE:
            pairs = list(getattr(raw, "people", ()))
            if any(len(pair) != 2 for pair in pairs):
                return blocked
            if role == "orchestra":
                if any(_label(str(pair[0])) in _ORCHESTRA for pair in pairs):
                    return StoredCredit(role, native, protected=True, conflict=key.lower())
                continue
            if key == "TMCL":
                if found is not None:
                    return blocked
                found = []
                for person_role, name in pairs:
                    person, part = _text(name), _text(person_role)
                    if person is None or part is None:
                        return blocked
                    found.append(soloist_value(person, part))
                continue
            if key == "IPLS" and native == "id3v24":
                return StoredCredit(role, native, protected=True, conflict="ipls")
            continue
        values = getattr(raw, "text", raw) if kind == "id3" else raw
        values = values if isinstance(values, list) else [values]
        if label == "performer":
            texts = [_text(item) for item in values]
            if any(text is None for text in texts):
                return blocked
            if role == "orchestra":
                if any(_ENSEMBLE_ROLE.search(str(text)) for text in texts):
                    conflict = "txxx_performer" if kind == "id3" else "performer"
                    return StoredCredit(role, native, protected=True, conflict=conflict)
                continue
        aliases = _ORCHESTRA if role == "orchestra" else _SOLOISTS
        if label not in aliases:
            continue
        exact = (key.upper() if kind == "vorbis" else key) == native_key
        if kind == "id3" and role == "soloists":
            # TMCL holds BeatNeat's soloists. Name the TXXX field that holds another list.
            return StoredCredit(role, native, protected=True, conflict=alias_conflict(label))
        if not exact:
            if label == "ensemble":
                return StoredCredit(role, native, protected=True, conflict="ensemble")
            if kind == "mp4" and key.startswith("----:"):
                return StoredCredit(role, native, protected=True, conflict="mp4_lowercase")
            return StoredCredit(role, native, protected=True, conflict=alias_conflict(label))
        if found is not None and kind != "vorbis":
            return blocked
        found = found or []
        for value in values:
            if kind == "mp4" and (
                not isinstance(value, MP4FreeForm)
                or value.dataformat != AtomDataType.UTF8
                or value.version
            ):
                return blocked
            text = _text(value)
            if text is None:
                return blocked
            found.append(text)
    if found is None:
        return StoredCredit(role, native)
    if not found or (role == "orchestra" and len(found) != 1):
        return blocked
    return StoredCredit(role, native, tuple(found))


def _read_id3(role: str, data: bytes) -> StoredCredit:
    """Inspect each frame before a tag reader can merge duplicates or translate IPLS."""
    from beatneat.audio.tag_preservation import _lone_frames, _raw_id3_frames_in, _synchsafe

    if not data:
        return StoredCredit(role, "id3v23")  # The writer's default for new tags.
    version, frames = _raw_id3_frames_in(io.BytesIO(data))
    if version not in {3, 4} or data[4:6] != b"\0\0" or len(data) != 10 + _synchsafe(data[6:10]):
        return _unsafe(role)
    native = f"id3v2{version}"
    entries = []
    position = 10
    for frame_id, raw in frames:
        if not data.startswith(raw, position) or raw[8:10] != b"\0\0":
            return StoredCredit(role, native, protected=True)
        position += len(raw)
        if frame_id in _PEOPLE or frame_id == "TXXX":
            parsed = _lone_frames(version, raw)
            if len(parsed) != 1 or parsed[0].FrameID != frame_id:
                return StoredCredit(role, native, protected=True)
            entries.append((parsed[0].HashKey, parsed[0]))
    if data.count(b"\0", position) != len(data) - position:
        return StoredCredit(role, native, protected=True)
    return _read(role, native, entries)


def _secondary_tag(role: str, path: Path) -> StoredCredit | None:
    """An APEv2 tag beside the primary one can carry another credit."""
    try:
        tags = cast(Any, APEv2)(path)
    except APENoHeaderError:
        return None
    labels = {_label(str(key)) for key in tags}
    if labels & (_ORCHESTRA | _SOLOISTS):
        return StoredCredit(role, "unsupported", protected=True, conflict="apev2")
    return None


def _mp4_items_intact(path: Path) -> bool:
    """One ilst, complete freeform atoms, and one physical item per freeform name."""
    with path.open("rb") as stream:
        atoms: Any = cast(Any, Atoms)(stream)
        lists = [item for atom in atoms.atoms for item in atom.findall(b"ilst", recursive=True)]
        if lists and lists != [atoms[b"moov.udta.meta.ilst"]]:
            return False
        names: set[bytes] = set()
        for atom in lists[0].children if lists else ():
            if atom.name != b"----":
                continue
            if atom.datalength > 1024 * 1024:
                return False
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
                return False
            name = raw[start + 12 : end].upper()
            if name in names:
                return False
            names.add(name)
            while end < len(raw):
                length = int.from_bytes(raw[end : end + 4], "big")
                if length < 16 or raw[end + 4 : end + 8] != b"data" or end + length > len(raw):
                    return False
                end += length
    return True


def read_credit(role: str, path: Path, *, suffix: str | None = None) -> StoredCredit:
    """Read without translation, even on a staged path with a temporary suffix."""
    from beatneat.audio.id3_writer import (
        ID3WriteError,
        _mpeg_layers_for,
        _require_mpeg_payload,
        read_id3v2_tag_bytes,
    )

    if role not in ROLES:
        raise ValueError("Unknown credit.")
    extension = (suffix or path.suffix).casefold()
    if extension not in _SUPPORTED:
        return StoredCredit(role, "unsupported")
    try:
        if secondary := _secondary_tag(role, path):
            return secondary
        if extension in {".mp3", ".mp2"}:
            data = read_id3v2_tag_bytes(path)
            if data is None:
                return _unsafe(role)
            with path.open("rb") as stream:
                stream.seek(len(data))
                if stream.read(3) == b"ID3":
                    return _unsafe(role)
            _require_mpeg_payload(path, _mpeg_layers_for(extension))
            return _read_id3(role, data)
        if extension in {".mp4", ".m4a"}:
            if not _mp4_items_intact(path):
                return StoredCredit(role, "mp4", protected=True)
            return _in_memory(role, cast(Any, MP4)(path).tags, "mp4")
        audio = cast(Any, _VORBIS[extension])(path)
        if extension == ".flac":
            with path.open("rb") as stream:
                if stream.read(3) == b"ID3":
                    return _unsafe(role)
            if sum(block.code == 4 for block in audio.metadata_blocks) > 1:
                return _unsafe(role)
        return _in_memory(role, audio.tags, "vorbis")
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
        return _unsafe(role)


def _in_memory(role: str, tags: Any, kind: str) -> StoredCredit:
    if kind not in ("id3", "mp4", "vorbis"):
        return _unsafe(role)
    if tags is None:
        return StoredCredit(role, "id3v23" if kind == "id3" else kind)
    if kind == "id3":
        if tags.size and tags.version not in {(2, 3, 0), (2, 4, 0)}:
            return _unsafe(role)
        if tags.f_unsynch or tags.f_extended:
            return _unsafe(role)
        version = 4 if is_v24(tags) else 3
        return _read(role, f"id3v2{version}", tags.items())
    if kind == "mp4" and getattr(tags, "_failed_atoms", None):
        return StoredCredit(role, kind, protected=True)
    if kind == "vorbis" and isinstance(tags, list):
        # Iterating the original comments keeps duplicate keys visible in one pass.
        return _read(role, kind, ((key, [value]) for key, value in tags))
    if kind == "vorbis":
        return _read(role, kind, ((key, list(values)) for key, values in tags.items()))
    return _read(role, kind, tags.items())


def _writable(native: str, role: str) -> bool:
    return native != "unsupported" and not (role == "soloists" and native == "id3v23")


def prepare_credit(path: Path, role: str, values: tuple[str, ...]) -> StoredCredit:
    """Recheck the original bytes and bind the expected field and container version."""
    from beatneat.audio.id3_writer import ID3WriteError

    current = read_credit(role, path)
    if (
        not _writable(current.native, role)
        or current.protected
        or current.values
        or not valid_credit_values(role, values)
    ):
        raise ID3WriteError("Credits can only be added to a safely empty field.")
    return StoredCredit(role, current.native, values)


def planned_credits(values: ManagedID3Values) -> tuple[CreditPlan, ...]:
    plans = (getattr(values, "orchestra", None), getattr(values, "soloists", None))
    return tuple(plan for plan in plans if plan is not None and plan.values)


def prepare_planned_credits(path: Path, values: ManagedID3Values) -> tuple[StoredCredit, ...]:
    """A version change can alter the on-disk representation of the credit."""
    from beatneat.audio.id3_writer import ID3WriteError

    expected = []
    for plan in planned_credits(values):
        if not supports_credits(path):
            raise ID3WriteError("The file format does not support these credits.")
        found = prepare_credit(path, plan.role, plan.values)
        if found.native != plan.native:
            raise ID3WriteError("The native credit field changed after the preview.")
        expected.append(found)
    return tuple(expected)


def with_output_version(
    expected: tuple[StoredCredit, ...], version: int
) -> tuple[StoredCredit, ...]:
    return tuple(replace(item, native=f"id3v2{version}") for item in expected)


def verify_credits(expected: tuple[StoredCredit, ...], path: Path, *, suffix: str) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    for item in expected:
        if read_credit(item.role, path, suffix=suffix) != item:
            raise ID3WriteError("The staged credits or tag version differ from the plan.")


def verify_rendered_credits(expected: tuple[StoredCredit, ...], data: bytes) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    for item in expected:
        if _read_id3(item.role, data) != item:
            raise ID3WriteError("The rehearsed credits or tag version differ from the plan.")


def apply_credit(tags: Any, role: str, values: tuple[str, ...], *, kind: str) -> None:
    """Add the missing native field in memory after prepare_credit checked the file."""
    from beatneat.audio.id3_writer import ID3WriteError

    current = _in_memory(role, tags, kind)
    if (
        tags is None
        or not valid_credit_values(role, values)
        or not _writable(current.native, role)
        or current.protected
        or current.values
    ):
        raise ID3WriteError("Credits need valid names and an empty native field.")
    if kind == "id3":
        encoding = 3 if current.native == "id3v24" else 1
        if role == "orchestra":
            tags.add(cast(Any, TXXX)(encoding=encoding, desc="ORCHESTRA", text=list(values)))
            return
        pairs = []
        for value in values:
            parts = split_soloist(value)
            if parts is None:
                raise ID3WriteError("A soloist needs a name and an instrument or voice.")
            pairs.append([parts[1], parts[0]])
        # A musician-credits frame exists only in ID3v2.4. Keep the file's version.
        tags._beatneat_keep_version = True
        tags.add(cast(Any, TMCL)(encoding=3, people=pairs))
    elif kind == "mp4":
        tags[_KEYS[role]["mp4"]] = [cast(Any, MP4FreeForm)(v.encode("utf-8")) for v in values]
    else:
        tags[_KEYS[role]["vorbis"]] = list(values)


def apply_planned_credits(tags: Any, values: ManagedID3Values, *, kind: str) -> None:
    """Manual Apply adds the planned credits. Fill writes them from its exact patch."""
    if values.tag_patch is None:
        for plan in planned_credits(values):
            apply_credit(tags, plan.role, plan.values, kind=kind)


def soloists_need_id3v24(path: Path) -> bool:
    """An MP3 or MP2 file whose tag is ID3v2.3 (or absent) can never hold soloists.

    Reads only the 10-byte header, so Fill can say so before the database filter asks for
    research. Every other case, an unreadable file included, is left to the full read.
    """
    if path.suffix.casefold() not in {".mp3", ".mp2"}:
        return False
    try:
        with path.open("rb") as stream:
            header = stream.read(10)
    except OSError:
        return False
    return not header.startswith(b"ID3") or header[3] == 3


def require_credit_written(tags: Any, role: str, values: tuple[str, ...], *, kind: str) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    current = _in_memory(role, tags, kind)
    if current.protected or current.values != values:
        raise ID3WriteError("The staged credits did not verify.")


def planned_musician_pairs(values: ManagedID3Values) -> tuple[tuple[str, str], ...] | None:
    """The TMCL pairs a planned soloist addition writes, for the involved-people check."""
    for plan in planned_credits(values):
        if plan.role == "soloists":
            return tuple(
                (parts[1], parts[0]) for value in plan.values if (parts := split_soloist(value))
            )
    return None
