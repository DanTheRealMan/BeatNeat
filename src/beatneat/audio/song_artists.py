"""Keep native song credits ordered and distinguish missing data from ambiguous tags."""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from mutagen import MutagenError
from mutagen.apev2 import APENoHeaderError, APEv2
from mutagen.flac import FLAC
from mutagen.id3 import TXXX
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm
from mutagen.mp4._atom import AtomError, Atoms
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from beatneat.audio.id3_version import is_v24
from beatneat.audio.release_identity import TAG_SYSTEM_KEYS, field_of_key
from beatneat.domain.song_artists import ID3V23_REASON, valid_artist_text, valid_ids, valid_names

if TYPE_CHECKING:
    from beatneat.audio.id3_writer import ManagedID3Values

_ARTISTS = {"id3": "TXXX:ARTISTS", "mp4": "----:com.apple.iTunes:ARTISTS", "vorbis": "ARTISTS"}
_DISPLAY = {"id3": "TPE1", "mp4": "©ART", "vorbis": "ARTIST"}
_VORBIS = {".flac": FLAC, ".ogg": OggVorbis, ".opus": OggOpus}
_SUPPORTED = frozenset({".mp3", ".mp2", ".m4a", ".mp4", *_VORBIS})


def supports_song_artists(path: Path) -> bool:
    return path.suffix.casefold() in _SUPPORTED


@dataclass(frozen=True, slots=True)
class StoredSongArtists:
    native: str
    names: tuple[str, ...] = ()
    artist_ids: tuple[str, ...] = ()
    display: str | None = None
    protected: bool = False
    secondary_artist: bool = False
    # An MP3 without an ID3v2 tag reads as ID3v2.3, the version a new tag gets.
    tagged: bool = True


def _plain_name(key: str) -> str:
    """The field's name without punctuation, so "ALBUM ARTISTS" and "Album_Artists" agree."""
    return re.sub(r"[\W_]", "", key.rsplit(":", 1)[-1]).casefold()


def _slot(key: str) -> str | None:
    """Recognize non-native spellings as occupied, never as writable slots."""

    name = _plain_name(key)
    if name in {"artists", "songartists", "trackartists"}:
        return "names"
    if key.casefold() == "©art" or name in {"artist", "tpe1", "songartist", "trackartist"}:
        return "display"
    if name in {"musicbrainzartistid", "musicbrainzartistids"} or field_of_key(key) == "artist_ids":
        return "ids"
    return None


def _read(
    native: str, items: Iterable[tuple[str, Any]], *, protected: bool = False
) -> StoredSongArtists:
    """Read raw entries without splitting names by punctuation or normalizing away bad IDs."""

    kind = "id3" if native.startswith("id3") else native
    keys = {
        "names": _ARTISTS[kind],
        "display": _DISPLAY[kind],
        "ids": TAG_SYSTEM_KEYS[kind]["artist_ids"],
    }
    found: dict[str, list[str]] = {}
    for key, raw in items:
        slot = _slot(key)
        if slot is None:
            continue
        # Several Vorbis comments of one name are how a list is stored. Multiple
        # ID3 frames or MP4 items, in contrast, can be read differently by each player.
        if (key.upper() if kind == "vorbis" else key) != keys[slot] or (
            kind != "vorbis" and slot in found
        ):
            protected = True
        values = raw if isinstance(raw, (tuple, list)) else [raw]
        # Older unrelated edits saved v2.4 lists as NUL-separated values in one
        # v2.3 frame. Still require one physical frame per role and matching IDs.
        if not values or (slot == "display" and len(values) != 1):
            protected = True
        output = found.setdefault(slot, [])
        for item in values:
            if kind == "mp4" and slot != "display":
                if (
                    not isinstance(item, MP4FreeForm)
                    or item.dataformat != AtomDataType.UTF8
                    or item.version
                ):
                    protected = True
                if isinstance(item, bytes):
                    item = item.decode("utf-8", errors="replace")
            if not isinstance(item, str) or "\ufffd" in item:
                protected = True
                if not isinstance(item, str):
                    continue
            if native == "id3v23" and slot == "ids":
                if len(values) > 1 and "/" in item:
                    protected = True
                output.extend(item.split("/"))
            else:
                # A downgrade preserves separate names as NUL values. A lone
                # "A; B" is a personal string, never proof of two credited people.
                output.append(item)
    names = tuple(found.get("names", ()))
    ids = tuple(found.get("ids", ()))
    displays = found.get("display", [])
    display = displays[0] if len(displays) == 1 else None
    if (
        not valid_ids(ids)
        or ("names" in found and (not valid_names(names) or len(names) != len(ids)))
        or ("display" in found and not valid_artist_text(display, limit=4096))
    ):
        protected = True
    return StoredSongArtists(native, names, ids, display, protected)


def _secondary_tag(path: Path) -> bool:
    """An adjacent APEv2 tag can supply competing artist information."""
    try:
        tags = cast(Any, APEv2)(path)
    except APENoHeaderError:
        return False
    return any(_slot(str(key)) for key in tags)


def _read_id3(data: bytes) -> StoredSongArtists:
    from beatneat.audio.tag_preservation import _lone_frames, _raw_id3_frames_in

    if not data:
        # A new tag follows the existing writer's default version.
        return StoredSongArtists("id3v23", tagged=False)
    version, frames = _raw_id3_frames_in(io.BytesIO(data))
    if version not in {3, 4}:
        return StoredSongArtists("unsupported", protected=True)
    entries: list[tuple[str, Any]] = []
    ambiguous = False
    for frame_id, raw in frames:
        if frame_id not in {"TXXX", "TPE1"}:
            continue
        # ID3(path) merges identical descriptions, even when the complete frames
        # were duplicated in the file. Decode the stored units independently.
        parsed = _lone_frames(version, raw)
        if len(parsed) != 1 or not hasattr(parsed[0], "text"):
            ambiguous = True
            continue
        frame = parsed[0]
        entries.append((frame.HashKey, frame.text))
    return _read(f"id3v2{version}", entries, protected=ambiguous)


def _duplicate_items(path: Path) -> bool:
    """A freeform name must have one physical item containing every data value."""
    seen: set[str] = set()
    with path.open("rb") as stream:
        atoms: Any = cast(Any, Atoms)(stream)
        lists = [item for atom in atoms.atoms for item in atom.findall(b"ilst", recursive=True)]
        if len(lists) > 1:
            return True
        for ilst in lists:
            for atom in ilst.children or ():
                if atom.name == b"\xa9ART":
                    slot = "display"
                elif atom.name == b"----":
                    if atom.datalength > 1024 * 1024:
                        return True
                    complete, data = atom.read(stream)
                    size = int.from_bytes(data[:4], "big")
                    end = size + int.from_bytes(data[size : size + 4], "big")
                    if (
                        not complete
                        or data[4:8] != b"mean"
                        or data[size + 4 : size + 8] != b"name"
                        or size < 12
                        or end < size + 12
                        or end > len(data)
                    ):
                        return True
                    name = data[size + 12 : end].decode("utf-8", errors="replace")
                    role = _slot(name)
                    if not role:
                        continue
                    slot = role
                else:
                    continue
                if slot in seen:
                    return True
                seen.add(slot)
    return False


def read_song_artists(path: Path, *, suffix: str | None = None) -> StoredSongArtists:
    """Read native names and their exact display and ordered IDs, even on a staging path."""
    from beatneat.audio.id3_writer import ID3WriteError, read_id3v2_tag_bytes

    extension = (suffix or path.suffix).casefold()
    if extension not in _SUPPORTED:
        return StoredSongArtists("unsupported")
    try:
        secondary = _secondary_tag(path)
        if extension in {".mp3", ".mp2"}:
            data = read_id3v2_tag_bytes(path)
            if data is None:
                return StoredSongArtists("unsupported", protected=True)
            stored = _read_id3(data)
            with path.open("rb") as stream:
                stream.seek(len(data))
                if stream.read(3) == b"ID3":
                    stored = replace(stored, protected=True)
        elif extension in {".m4a", ".mp4"}:
            tags = cast(Any, MP4)(path).tags
            ambiguous = bool(getattr(tags, "_failed_atoms", None)) or _duplicate_items(path)
            stored = _read("mp4", (tags or {}).items(), protected=ambiguous)
        else:
            audio = cast(Any, _VORBIS[extension])(path)
            ambiguous = False
            if extension == ".flac":
                data = read_id3v2_tag_bytes(path)
                ambiguous = (
                    data != b"" or sum(block.code == 4 for block in audio.metadata_blocks) > 1
                )
                if data:
                    header = _read_id3(data)
                    secondary |= bool(header.display or header.names or header.artist_ids)
            stored = _read("vorbis", list(audio.tags or []), protected=ambiguous)
        return replace(stored, protected=True, secondary_artist=True) if secondary else stored
    except (
        OSError,
        MutagenError,
        AtomError,
        ID3WriteError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ):
        return StoredSongArtists("unsupported", protected=True)


def prepare_song_artists(path: Path, values: ManagedID3Values) -> StoredSongArtists | None:
    """Recheck every occupied slot and bind exact expected output before the first write."""
    from beatneat.audio.id3_writer import ID3WriteError

    patch = values.tag_patch
    fill = dict(patch.fields).get("song_artists") if patch and patch.release_fill else None
    plan = values.song_artists
    if not fill and not (plan and plan.changes()):
        return None
    current = read_song_artists(path)
    # Only the confirmed plan can move a tag to ID3v2.4, and only from the version it shows.
    switch = plan.switch_from if plan else None
    if switch is not None:
        if current.native != "id3v23" or current.tagged != (switch == "id3v23"):
            raise ID3WriteError("The tag version changed after the preview.")
    elif current.native == "id3v23" and (
        fill or plan is None or plan.status != "cleared" or not values.keep_artist_list_version
    ):
        raise ID3WriteError(ID3V23_REASON)
    native = "id3v24" if switch is not None else current.native
    if current.native == "unsupported" or current.protected:
        raise ID3WriteError("The file's song artist tags cannot be safely changed.")
    if fill:
        if (
            current.names
            or not current.display
            or len(current.artist_ids) != len(fill)
            or (
                plan is not None
                and (
                    current.artist_ids != plan.artist_ids
                    or current.display != plan.display
                    or current.native != plan.native
                    or fill != plan.values
                )
            )
        ):
            raise ID3WriteError("Fill needs an empty list and matching song artist IDs.")
        return replace(current, native=native, names=fill)
    ids = values.musicbrainz.artist_ids if values.musicbrainz else None
    if (
        plan is None
        or current.native != plan.native
        or current.names != plan.previous
        or (plan.previous and current.artist_ids != plan.previous_ids)
        or values.artist != plan.display
        or (current.artist_ids if ids is None else ids) != plan.artist_ids
    ):
        raise ID3WriteError("The song credit, artist IDs or previous list differ from the plan.")
    return StoredSongArtists(native, plan.values, plan.artist_ids, plan.display)


def verify_song_artists(expected: StoredSongArtists | None, path: Path, *, suffix: str) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    if expected is not None and read_song_artists(path, suffix=suffix) != expected:
        raise ID3WriteError("The staged song artists, credit or IDs differ from the plan.")


def verify_rendered_song_artists(expected: StoredSongArtists | None, data: bytes) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    if expected is not None and _read_id3(data) != expected:
        raise ID3WriteError("The rehearsed song artists, credit or IDs differ from the plan.")


def _native_id3(tags: Any) -> str:
    return "id3v24" if is_v24(tags) else "id3v23"


def keep_id3_version(tags: Any, enabled: bool) -> None:
    """Keep an existing v2.4 tag so even a solo song can take a list on a later write."""
    if enabled and _native_id3(tags) == "id3v24":
        tags._beatneat_keep_version = True


def holds_separate_names(tags: Any) -> bool:
    """Whether an ID3 tag lists several separate artists of the song or the album.

    ID3v2.3 keeps the names separate in the file as well, but some servers then combine them into
    one artist. One name, or several in one text such as "A; B", reads the same in both versions.
    """
    return any(
        sum(bool(str(text).strip()) for text in frame.text) > 1
        and (_slot(frame.HashKey) == "names" or _plain_name(frame.HashKey) == "albumartists")
        for frame in tags.getall("TXXX")
    )


def _entries(tags: Any, kind: str) -> StoredSongArtists:
    if kind == "id3":
        return _read(
            _native_id3(tags), ((key, getattr(frame, "text", None)) for key, frame in tags.items())
        )
    if kind == "vorbis":
        return _read(kind, list(tags))
    return _read(kind, tags.items())


def artist_list_key(key: str) -> bool:
    """Only the native list is in scope. Ordinary custom-tag editing remains independent."""
    if key in {"ID3:" + _ARTISTS["id3"], "MP4:" + _ARTISTS["mp4"]}:
        return True
    prefix, _, name = key.rpartition(":")
    return prefix in {"FLAC:VORBIS", "OGG:VORBIS", "OGG:OPUS"} and name.upper() == "ARTISTS"


def write_song_artists(tags: Any, names: tuple[str, ...], *, kind: str, fill: bool = False) -> None:
    """Write a complete ordered list, or retire the exact list checked in prepare_song_artists."""
    from beatneat.audio.id3_writer import ID3WriteError

    if kind not in _ARTISTS:
        raise ID3WriteError("This format cannot store separate song artists.")
    if kind == "id3" and _native_id3(tags) != "id3v24":
        raise ID3WriteError(ID3V23_REASON)
    if fill:
        stored = _entries(tags, kind)
        if (
            stored.protected
            or stored.names
            or not stored.display
            or len(stored.artist_ids) != len(names)
        ):
            raise ID3WriteError("A song artist fill needs a free slot and matching artist IDs.")
    key = _ARTISTS[kind]
    if kind == "id3":
        tags._beatneat_keep_version = True
        tags.pop(key, None)
        if names:
            tags.add(cast(Any, TXXX)(encoding=1, desc="ARTISTS", text=list(names)))
    elif not names:
        del tags[key]
    elif kind == "mp4":
        tags[key] = [cast(Any, MP4FreeForm)(name.encode("utf-8")) for name in names]
    else:
        tags[key] = list(names)


def apply_song_artists(tags: Any, values: ManagedID3Values, *, kind: str) -> None:
    plan = values.song_artists
    if plan is not None and plan.changes() and values.tag_patch is None:
        if plan.native == "id3v23" and plan.switch_from is None:
            from beatneat.audio.id3_writer import ID3WriteError

            # prepare_song_artists checked the original names and IDs. The write may
            # already have updated the IDs, but the old list must still be intact.
            key = _ARTISTS["id3"]
            if (
                kind != "id3"
                or _native_id3(tags) != plan.native
                or not values.keep_artist_list_version
                or plan.status != "cleared"
                or key not in tags
                or tuple(tags[key].text) != plan.previous
            ):
                raise ID3WriteError("The previous list no longer matches the approved credit.")
            del tags[key]
            return
        write_song_artists(tags, plan.values, kind=kind)


def verify_filled_artists(tags: Any, names: tuple[str, ...], *, kind: str) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    if kind not in _ARTISTS:
        raise ID3WriteError("Cannot verify song artists in this format.")
    stored = _entries(tags, kind)
    if stored.protected or stored.names != names or not stored.display:
        raise ID3WriteError("The separate song artist list did not verify.")
