"""The album write's original-date, compilation and album-artist-sort frames per format (0.7.95
, ruling cl; ``domain/album_frames``).

Each ``apply_*`` changes a mutagen tag object in place following an
:class:`~beatneat.domain.album_frames.AlbumFramePlan`: the original-date frames the file has
take the album date (the year for a year frame), the compilation flag goes, an album-artist sort
naming Various Artists goes; nothing else is touched. Each ``*_written`` checks a saved copy
(the writers verify the staged file with it). :func:`read_album_frames` reads a file's frames for
the stale-frames audit and a write's receipt (read-only).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from beatneat.domain.album_frames import (
    ALBUM_ARTIST_SORT,
    COMPILATION,
    MP4_FREEFORM_PREFIX,
    ORIGINAL_DATE,
    AlbumFramePlan,
    asf_field,
    mp4_field,
    name_kind,
    names_various_artists,
    txxx_field,
    vorbis_field,
)

_FIELD_NAMES = {
    ORIGINAL_DATE: "original_date",
    COMPILATION: "compilation",
    ALBUM_ARTIST_SORT: "album_artist_sort",
}


def _texts(frame: Any) -> list[str]:
    return [str(value) for value in getattr(frame, "text", ()) if str(value).strip()]


# -- ID3 ------------------------------------------------------------------------------------------


def apply_id3_album_frames(tags: Any, plan: AlbumFramePlan) -> None:
    from mutagen.id3 import TDOR, TORY

    # 0.7.99: a plan without a date leaves the original-date frames alone.
    if tags.getall("TDOR") and plan.align_original_date:
        tags.delall("TDOR")
        if plan.original_date is not None:
            tags.add(cast(Any, TDOR)(encoding=1, text=[plan.original_date]))
    if tags.getall("TORY") and plan.align_original_date:
        tags.delall("TORY")
        if plan.year is not None:
            tags.add(cast(Any, TORY)(encoding=1, text=[plan.year]))
    for frame in list(tags.getall("TXXX")):
        description = str(getattr(frame, "desc", ""))
        field = txxx_field(description)
        if field == ORIGINAL_DATE:
            if not plan.align_original_date:
                continue
            value = plan.value_for(description)
            if value is None:
                tags.delall(str(frame.HashKey))
            else:
                frame.text = [value]
        elif (field == COMPILATION and plan.clear_compilation) or (
            field == ALBUM_ARTIST_SORT
            and plan.clear_various_artists_sort
            and names_various_artists(_texts(frame))
        ):
            tags.delall(str(frame.HashKey))
    if plan.clear_compilation:
        tags.delall("TCMP")
    if plan.clear_various_artists_sort and any(
        names_various_artists(_texts(frame)) for frame in tags.getall("TSO2")
    ):
        tags.delall("TSO2")


def _expected(value: str | None) -> list[str] | None:
    return None if value is None else [value]


def id3_album_frames_written(tags: Any, plan: AlbumFramePlan) -> bool:
    align = plan.align_original_date
    for frame in tags.getall("TDOR") if align else ():
        if _texts(frame) != _expected(plan.original_date):
            return False
    for frame in tags.getall("TORY") if align else ():
        if _texts(frame) != _expected(plan.year):
            return False
    for frame in tags.getall("TXXX"):
        description = str(getattr(frame, "desc", ""))
        field = txxx_field(description)
        if (
            align
            and field == ORIGINAL_DATE
            and _texts(frame) != _expected(plan.value_for(description))
        ):
            return False
        if field == COMPILATION and plan.clear_compilation:
            return False
        if (
            field == ALBUM_ARTIST_SORT
            and plan.clear_various_artists_sort
            and names_various_artists(_texts(frame))
        ):
            return False
    if plan.clear_compilation and tags.getall("TCMP"):
        return False
    return not (
        plan.clear_various_artists_sort
        and any(names_various_artists(_texts(frame)) for frame in tags.getall("TSO2"))
    )


def _id3_frames(tags: Any) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {name: [] for name in _FIELD_NAMES.values()}
    for frame_id in ("TDOR", "TORY"):
        for frame in tags.getall(frame_id):
            found["original_date"].extend(f"{frame_id}={text}" for text in _texts(frame))
    for frame in tags.getall("TCMP"):
        found["compilation"].extend(f"TCMP={text}" for text in _texts(frame))
    for frame in tags.getall("TSO2"):
        found["album_artist_sort"].extend(f"TSO2={text}" for text in _texts(frame))
    for frame in tags.getall("TXXX"):
        description = str(getattr(frame, "desc", ""))
        field = txxx_field(description)
        if field is not None:
            found[_FIELD_NAMES[field]].extend(
                f"TXXX:{description}={text}" for text in _texts(frame)
            )
    return found


# -- MP4 ------------------------------------------------------------------------------------------


def _mp4_text(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, bytes | bytearray):
        return bytes(value).decode("utf-8", "replace")
    return str(value)


def _mp4_values(value: Any) -> list[str]:
    """An MP4 atom's values as texts: mutagen gives ``cpil`` as a bool (0.7.96 part B:
    without this, M4A files with ``cpil`` were reported unreadable), other atoms as lists,
    tuples or a single int."""

    if isinstance(value, list | tuple):
        return [_mp4_text(item) for item in value]
    return [_mp4_text(value)]


def apply_mp4_album_frames(tags: Any, plan: AlbumFramePlan) -> None:
    for key in list(tags.keys()):
        name = str(key)
        field = mp4_field(name)
        if field == ORIGINAL_DATE:
            if not plan.align_original_date:
                continue
            value = plan.value_for(name[len(MP4_FREEFORM_PREFIX) :])
            if value is None:
                del tags[name]
            else:
                tags[name] = [value.encode("utf-8")]
        elif (field == COMPILATION and plan.clear_compilation) or (
            field == ALBUM_ARTIST_SORT
            and plan.clear_various_artists_sort
            and names_various_artists(_mp4_values(tags[name]))
        ):
            del tags[name]


def mp4_album_frames_written(tags: Any, plan: AlbumFramePlan) -> bool:
    for key in list(tags.keys()):
        name = str(key)
        field = mp4_field(name)
        values = _mp4_values(tags[name])
        if (
            field == ORIGINAL_DATE
            and plan.align_original_date
            and values != _expected(plan.value_for(name[len(MP4_FREEFORM_PREFIX) :]))
        ):
            return False
        if field == COMPILATION and plan.clear_compilation:
            return False
        if (
            field == ALBUM_ARTIST_SORT
            and plan.clear_various_artists_sort
            and names_various_artists(values)
        ):
            return False
    return True


def _mp4_frames(tags: Any) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {name: [] for name in _FIELD_NAMES.values()}
    for key in list(tags.keys()):
        name = str(key)
        field = mp4_field(name)
        if field is not None:
            found[_FIELD_NAMES[field]].extend(f"{name}={text}" for text in _mp4_values(tags[name]))
    return found


# -- Vorbis comments ----------------------------------------------------------------------------


def apply_vorbis_album_frames(tags: Any, plan: AlbumFramePlan) -> None:
    for key in sorted({str(key) for key, _value in list(tags)}):
        field = vorbis_field(key)
        if field == ORIGINAL_DATE:
            if not plan.align_original_date:
                continue
            value = plan.value_for(key)
            if value is None:
                del tags[key]
            else:
                tags[key] = [value]
        elif (field == COMPILATION and plan.clear_compilation) or (
            field == ALBUM_ARTIST_SORT
            and plan.clear_various_artists_sort
            and names_various_artists(list(tags[key]))
        ):
            del tags[key]


def vorbis_album_frames_written(tags: Any, plan: AlbumFramePlan) -> bool:
    for key in sorted({str(key) for key, _value in list(tags)}):
        field = vorbis_field(key)
        values = [str(value) for value in tags[key]]
        if (
            field == ORIGINAL_DATE
            and plan.align_original_date
            and values != _expected(plan.value_for(key))
        ):
            return False
        if field == COMPILATION and plan.clear_compilation:
            return False
        if (
            field == ALBUM_ARTIST_SORT
            and plan.clear_various_artists_sort
            and names_various_artists(values)
        ):
            return False
    return True


def _vorbis_frames(tags: Any) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {name: [] for name in _FIELD_NAMES.values()}
    for key, value in list(tags):
        field = vorbis_field(str(key))
        if field is not None:
            found[_FIELD_NAMES[field]].append(f"{key}={value}")
    return found


# -- ASF (0.7.96, part B) ----------------------------------------------------------


def _asf_text(value: Any) -> str:
    raw = getattr(value, "value", value)
    if isinstance(raw, bool):
        return "1" if raw else "0"
    if isinstance(raw, bytes | bytearray):
        return bytes(raw).decode("utf-16-le", "replace").rstrip("\x00")
    return str(raw)


def _asf_keys(tags: Any) -> list[str]:
    names = tags.keys()
    return sorted({str(name) for name in names})


def apply_asf_album_frames(tags: Any, plan: AlbumFramePlan) -> None:
    for key in _asf_keys(tags):
        field = asf_field(key)
        if field == ORIGINAL_DATE:
            if not plan.align_original_date:
                continue
            value = plan.value_for(key)
            if value is None:
                del tags[key]
            else:
                tags[key] = [value]
        elif (field == COMPILATION and plan.clear_compilation) or (
            field == ALBUM_ARTIST_SORT
            and plan.clear_various_artists_sort
            and names_various_artists([_asf_text(value) for value in tags[key]])
        ):
            del tags[key]


def asf_album_frames_written(tags: Any, plan: AlbumFramePlan) -> bool:
    for key in _asf_keys(tags):
        field = asf_field(key)
        values = [_asf_text(value) for value in tags[key]]
        if (
            field == ORIGINAL_DATE
            and plan.align_original_date
            and values != _expected(plan.value_for(key))
        ):
            return False
        if field == COMPILATION and plan.clear_compilation:
            return False
        if (
            field == ALBUM_ARTIST_SORT
            and plan.clear_various_artists_sort
            and names_various_artists(values)
        ):
            return False
    return True


def _asf_frames(tags: Any) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {name: [] for name in _FIELD_NAMES.values()}
    for key in _asf_keys(tags):
        field = asf_field(key)
        if field is not None:
            found[_FIELD_NAMES[field]].extend(f"{key}={_asf_text(value)}" for value in tags[key])
    return found


# -- reading ------------------------------------------------------------------------------------


def read_album_frames(path: Path) -> dict[str, list[str]] | None:
    """The file's original-date, compilation and album-artist-sort frames as ``KEY=value``
    texts per kind; None when the file cannot be read or its format keeps none of them."""

    suffix = path.suffix.casefold()
    try:
        if suffix in {".mp3", ".mp2"}:
            from mutagen.id3 import ID3, ID3NoHeaderError

            try:
                return _id3_frames(cast(Any, ID3)(path))
            except ID3NoHeaderError:
                return {name: [] for name in _FIELD_NAMES.values()}
        if suffix in {".m4a", ".mp4", ".m4b"}:
            from mutagen.mp4 import MP4

            tags = cast(Any, MP4)(path).tags
            return (
                {name: [] for name in _FIELD_NAMES.values()} if tags is None else _mp4_frames(tags)
            )
        if suffix == ".flac":
            from mutagen.flac import FLAC

            comments = cast(Any, FLAC)(path).tags
            return (
                {name: [] for name in _FIELD_NAMES.values()}
                if comments is None
                else _vorbis_frames(comments)
            )
        if suffix in {".ogg", ".oga", ".opus"}:
            from mutagen.oggopus import OggOpus
            from mutagen.oggvorbis import OggVorbis

            loader = OggOpus if suffix == ".opus" else OggVorbis
            comments = cast(Any, loader)(path).tags
            return (
                {name: [] for name in _FIELD_NAMES.values()}
                if comments is None
                else _vorbis_frames(comments)
            )
        if suffix in {".wma", ".asf"}:
            # 0.7.96 part B.
            from mutagen.asf import ASF

            attributes = cast(Any, ASF)(path).tags
            return (
                {name: [] for name in _FIELD_NAMES.values()}
                if attributes is None
                else _asf_frames(attributes)
            )
    except Exception:
        return None
    return None


def frames_status(path: Path) -> str:
    """0.7.96 part B: ``unsupported_format`` for a format whose writer keeps no
    album frames (APEv2, WAV, AIFF), else ``readable`` (a read may still fail: unreadable)."""

    from beatneat.domain.album_frames import ALBUM_FRAME_SUFFIXES

    return "readable" if path.suffix.casefold() in ALBUM_FRAME_SUFFIXES else "unsupported_format"


def stale_kinds(
    frames: dict[str, list[str]], *, date: str | None, album_artist: str | None
) -> dict[str, list[str]]:
    """The stale frames of a written album's file: original dates whose year differs from the
    album's, a compilation flag that is set, a Various Artists album-artist sort (none for a
    Various Artists album)."""

    if album_artist and names_various_artists([album_artist]):
        return {}
    year = (date or "")[:4]
    stale: dict[str, list[str]] = {}
    dates = [
        text
        for text in frames.get("original_date", [])
        if year and text.split("=", 1)[-1][:4] != year
    ]
    if dates:
        stale["original_date"] = dates
    flags = [
        text
        for text in frames.get("compilation", [])
        if text.split("=", 1)[-1].strip().casefold() in {"1", "true", "yes"}
    ]
    if flags:
        stale["compilation"] = flags
    sorts = [
        text
        for text in frames.get("album_artist_sort", [])
        if names_various_artists([text.split("=", 1)[-1]])
    ]
    if sorts:
        stale["album_artist_sort"] = sorts
    return stale


__all__ = [
    "apply_id3_album_frames",
    "apply_mp4_album_frames",
    "apply_vorbis_album_frames",
    "id3_album_frames_written",
    "mp4_album_frames_written",
    "name_kind",
    "read_album_frames",
    "stale_kinds",
    "vorbis_album_frames_written",
]
