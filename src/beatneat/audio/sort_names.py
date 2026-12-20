"""Read every artist sort spelling and bind Apply to exact native slots."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from mutagen import MutagenError
from mutagen.apev2 import TEXT, APENoHeaderError, APEv2
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TSO2, TSOP
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from beatneat.audio.release_identity import musicbrainz_identifiers_from_tags
from beatneat.domain.album_frames import ALBUM_ARTIST_SORT
from beatneat.domain.release_identity import MusicBrainzIdentifiers
from beatneat.domain.sort_names import SortNamePlan, SortNames, valid_spelling

if TYPE_CHECKING:
    from beatneat.audio.tag_preservation import TagSnapshot

type TagKind = Literal["id3", "mp4", "vorbis"]
_LOADERS = {
    ".flac": FLAC,
    ".ogg": OggVorbis,
    ".opus": OggOpus,
    ".mp4": MP4,
    ".m4a": MP4,
}
_ARTIST = frozenset(
    {
        "tsop",
        "xsop",
        "soar",
        "artistsort",
        "artistsortorder",
        "artistsortname",
        "sortartist",
        "sortartistname",
        "artistssort",
    }
)
_ALBUM = frozenset(
    {
        "tso2",
        "xso2",
        "soaa",
        "albumartistsort",
        "albumartistsortorder",
        "albumartistsortname",
        "sortalbumartist",
        "sortalbumartistname",
        "albumartistssort",
    }
)


@dataclass(frozen=True, slots=True)
class StoredSortNames:
    artist_sort: tuple[str, ...]
    album_artist_sort: tuple[str, ...]
    identifiers: MusicBrainzIdentifiers
    # Only single native tags can be retired after an artist change.
    native_artist: bool = False
    native_album_artist: bool = False


def supports_sort_names(path: Path) -> bool:
    suffix = path.suffix.casefold()
    return suffix in {".mp3", ".mp2"} or suffix in _LOADERS


def _field(key: str) -> str | None:
    compact = re.sub(r"[\W_]+", "", key.rsplit(":", 1)[-1].casefold())
    if compact in _ARTIST:
        return "artist_sort"
    if compact in _ALBUM:
        return "album_artist_sort"
    return None


def _read(tags: Any, kind: TagKind) -> StoredSortNames:
    found: dict[str, list[str]] = {"artist_sort": [], "album_artist_sort": []}
    for key, value in tags.items():
        role = _field(str(key))
        if not role:
            continue
        texts = getattr(value, "text", value)
        for item in (texts or [""]) if isinstance(texts, (tuple, list)) else [texts]:
            found[role].append(item.decode("utf-8") if isinstance(item, bytes) else str(item))
    # A damaged native field or freeform atom is never an empty slot.
    for key in getattr(tags, "_failed_atoms", {}):
        if _field(str(key)) or key == "----":
            raise ValueError("A sort field could not be read.")
    for frame in getattr(tags, "unknown_frames", ()):
        if frame[:4] in (b"TSOP", b"TSO2", b"TXXX"):
            raise ValueError("A sort frame could not be read.")
        # XSOP and XSO2 often survive only as opaque ID3 frames. Their presence is enough.
        if role := _field(bytes(frame[:4]).decode("latin1")):
            found[role].append("")

    def native(key: str, role: str) -> bool:
        values = found[role]
        return key in tags and len(values) == 1 and valid_spelling(values[0])

    artist_key, album_key = _NATIVE_KEYS[kind]
    return StoredSortNames(
        tuple(found["artist_sort"]),
        tuple(found["album_artist_sort"]),
        musicbrainz_identifiers_from_tags(tags),
        native(artist_key, "artist_sort"),
        native(album_key, "album_artist_sort"),
    )


def _ape_sorts(path: Path) -> dict[str, list[str]]:
    """A second, trailing APEv2 tag can already supply either sort name."""
    found: dict[str, list[str]] = {"artist_sort": [], "album_artist_sort": []}
    try:
        tags = cast(Any, APEv2)(path)
    except APENoHeaderError:
        return found
    for key in tags:
        if role := _field(str(key)):
            item = tags[key]
            texts = [str(value) for value in item] if item.kind == TEXT else []
            found[role].extend(texts or [""])
    return found


def require_empty_id3_sort_fields(path: Path, fields: frozenset[str]) -> None:
    """The ID3 snapshot cannot see secondary APEv2 keys. Check them before adding."""
    ape = _ape_sorts(path)
    if ("artist_sort" in fields and ape["artist_sort"]) or (
        ALBUM_ARTIST_SORT in fields and ape["album_artist_sort"]
    ):
        raise ValueError("A sort name is already filled in an APEv2 tag.")


def read_sort_names(path: Path) -> StoredSortNames | None:
    """Keep all values and IDs from the same read. None means no safe answer."""
    from beatneat.audio.id3_writer import ID3WriteError, read_id3v2_tag_bytes
    from beatneat.audio.tag_preservation import unparsed_id3_frames

    suffix = path.suffix.casefold()
    try:
        if suffix in {".mp3", ".mp2"}:
            data = read_id3v2_tag_bytes(path)
            if data is None or (data and data[3] not in (3, 4)):
                return None
            if data and any(_field(key) or key == "TXXX" for key, _ in unparsed_id3_frames(data)):
                return None
            native = _read(
                cast(Any, ID3)(io.BytesIO(data), translate=False, load_v1=False) if data else {},
                "id3",
            )
            ape = _ape_sorts(path)
            return StoredSortNames(
                native.artist_sort + tuple(ape["artist_sort"]),
                native.album_artist_sort + tuple(ape["album_artist_sort"]),
                native.identifiers,
                native.native_artist and not ape["artist_sort"],
                native.native_album_artist and not ape["album_artist_sort"],
            )
        if suffix not in _LOADERS:
            return None
        tags = cast(Any, _LOADERS[suffix])(path).tags
        return _read(
            {} if tags is None else tags, "mp4" if suffix in {".mp4", ".m4a"} else "vorbis"
        )
    except (MutagenError, ID3WriteError, OSError, TypeError, ValueError, KeyError, AttributeError):
        return None


def require_empty_sort_fields(
    before: TagSnapshot,
    fields: frozenset[str],
    *,
    replacing: bool = False,
    previous: SortNames | None = None,
) -> None:
    """Check also the source frames a lossy parser or an earlier cleanup could drop."""
    if not fields.intersection({"artist_sort", ALBUM_ARTIST_SORT}):
        return
    for item in (*before.items, *before.unreadable):
        if (
            previous
            and item not in before.unreadable
            and (
                (item.key == "ID3:TSOP" and previous.artist_sort)
                or (item.key == "ID3:TSO2" and previous.album_artist_sort)
            )
        ):
            continue
        if replacing and item.field == ALBUM_ARTIST_SORT and item not in before.unreadable:
            continue
        role = _field(item.key)
        if (
            item.key in {"ID3:TXXX", "ID3:unknown:TXXX", "MP4:unparsed:----"}
            or (role == "artist_sort" and "artist_sort" in fields)
            or (role == "album_artist_sort" and ALBUM_ARTIST_SORT in fields)
        ):
            raise ValueError("The file already has a sort name or an unreadable sort field.")


_NATIVE_KEYS = {
    "id3": ("TSOP", "TSO2"),
    "mp4": ("soar", "soaa"),
    "vorbis": ("ARTISTSORT", "ALBUMARTISTSORT"),
}


def check_sort_targets(tags: Any, plan: SortNamePlan, *, kind: TagKind = "id3") -> frozenset[str]:
    """Bind exactly what the album write will clear, before any native fields change."""
    observed = _read(tags, kind)
    old = plan.cleared_album_artist_sort
    if old is not None and sorted(observed.album_artist_sort) != sorted(
        plan.cleared_album_artist_values or (old,)
    ):
        raise ValueError("The stale album artist sort changed since preview.")
    fields = plan.values.fields() if plan.values else frozenset[str]()
    if plan.previous:
        fields |= plan.previous.fields()
    for key, found, native in (
        ("artist_sort", observed.artist_sort, observed.native_artist),
        ("album_artist_sort", observed.album_artist_sort, observed.native_album_artist),
    ):
        previous = getattr(plan.previous, key, None)
        if previous is not None:
            if not native or found != (previous,):
                raise ValueError("The previous sort name changed since preview.")
        elif found and key in plan.changes() and not (key == "album_artist_sort" and old):
            raise ValueError("A sort name is already filled.")
    return fields


def prepare_sort_targets(
    tags: Any,
    plan: SortNamePlan,
    *,
    kind: TagKind,
    path: Path | None = None,
    before: TagSnapshot | None = None,
) -> None:
    """Retire only the native values shown in Apply, before writing the new credits."""
    fields = check_sort_targets(tags, plan, kind=kind)
    if kind == "id3":
        if path is None or before is None:
            raise ValueError("The original sort fields must be checked.")
        require_empty_sort_fields(
            before,
            fields,
            replacing=plan.cleared_album_artist_sort is not None,
            previous=plan.previous,
        )
        require_empty_id3_sort_fields(path, fields)
    if plan.previous:
        artist, album = _NATIVE_KEYS[kind]
        if plan.previous.artist_sort:
            del tags[artist]
        if plan.previous.album_artist_sort:
            del tags[album]
        if kind == "id3":
            tags._beatneat_keep_version = True


def apply_sort_names(tags: Any, values: SortNames, *, kind: TagKind) -> None:
    """Add only to an empty slot, after any separately authorized album cleanup."""
    observed = _read(tags, kind)
    if (values.artist_sort is not None and observed.artist_sort) or (
        values.album_artist_sort is not None and observed.album_artist_sort
    ):
        raise ValueError("A sort name is already filled.")
    if kind == "id3":
        if tags.version[1] not in {3, 4}:
            raise ValueError("Sort names are not supported for this version of ID3.")
        # An in-memory ID3() starts at v2.4 even when the file had no ID3v2 tag.
        if tags.size:
            tags._beatneat_keep_version = True
    for key, value in zip(
        _NATIVE_KEYS[kind], (values.artist_sort, values.album_artist_sort), strict=True
    ):
        if value is None:
            continue
        if kind == "id3":
            frame = cast(Any, TSOP if key == "TSOP" else TSO2)
            tags.add(frame(encoding=1, text=[value]))
        else:
            tags[key] = [value]


def require_sort_names_written(tags: Any, values: SortNames, *, kind: TagKind) -> None:
    """Read the saved native values and fail on conflicts, extra aliases or missing letters."""
    observed = _read(tags, kind)
    for key, expected, found in zip(
        _NATIVE_KEYS[kind],
        (values.artist_sort, values.album_artist_sort),
        (observed.artist_sort, observed.album_artist_sort),
        strict=True,
    ):
        if expected is not None and (key not in tags or found != (expected,)):
            raise ValueError("A staged sort name did not read back exactly.")


def verify_planned_sorts(tags: Any, plan: SortNamePlan, *, kind: TagKind) -> None:
    if plan.values:
        require_sort_names_written(tags, plan.values, kind=kind)
    if plan.previous:
        observed = _read(tags, kind)
        for field, change in plan.changes().items():
            if change["planned"] is None and getattr(observed, field):
                raise ValueError("The staged copy still has the previous sort name.")
