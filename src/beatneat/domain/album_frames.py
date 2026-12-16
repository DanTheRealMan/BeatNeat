"""Album writes align the frames a compilation rip leaves behind (0.7.95, ruling cl).

The album-frames rule (cl): when an album is written, set the original-date frames to the album
date and clear the compilation flag and the "Various Artists" album-artist sort, if possible; a
track only available on a compilation (a Various Artists original) keeps them. Cause: Plex splits
an album when these frames disagree among its tracks (example: Santana's Abraxas showing 1990;
album groups kept apart as ``year_differs``, ``album_artist_tag_differs`` or ``year_missing``):
files ripped from a compilation keep TDOR /
originalyear of the compilation, TCMP = 1 and TSO2 = "Various Artists" after an album write gave
them the artist album, because those frames were preserved byte for byte as unmanaged data.

:class:`AlbumFramePlan` is what one album write manages of them (setting
``album_write_original_frames`` = ``align``):

* the original-date frames **that the file already has** take the album's date: ID3 TDOR (the
  date) and TORY (the year), TXXX ``originalyear`` / ``ORIGINALDATE`` (and their spaced forms),
  MP4 ``----:com.apple.iTunes:ORIGINALDATE`` / ``originalyear``, Vorbis ``ORIGINALDATE`` /
  ``ORIGINALYEAR``; none is added (a file without one has nothing stale);
* the compilation flag is removed: ID3 TCMP and TXXX ``compilation``, MP4 ``cpil``, Vorbis
  ``COMPILATION`` / ``ITUNESCOMPILATION``;
* an album-artist sort that names Various Artists is removed: ID3 TSO2 and TXXX
  ``ALBUMARTISTSORT``, MP4 ``soaa``, Vorbis ``ALBUMARTISTSORT``; a real sort name stays.

The tag-preservation invariant (``audio/tag_preservation``) treats exactly these frames as managed
by such a write and keeps preserving them everywhere else. The write's journal records their
values before the write (the before-state lists them early), and a retained backup restores
every byte on Undo. Pure values; no I/O.

0.7.99: an album write to a file without a date clears the compilation flag and
the Various Artists sort too (``album_frames_without_date`` = ``clear_compilation_frames``,
default) and leaves its original-date frames exactly as they are (``align_original_date`` False:
there is no date to give them). Example: the stale-frames rewrite skipped
``Steely Dan & Donald Fagan - What A Beautiful World.mp3`` with ``no_album_frame_plan``: the
audit called its TCMP / TSO2 stale (they need no date), but no plan was made without a date, so
the file was listed and skipped on every run. ``skip``: 0.7.98's behaviour (no plan).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from beatneat.domain.various_artists import is_various_artists_name

ORIGINAL_DATE: Final = "album_frames:original_date"
COMPILATION: Final = "album_frames:compilation"
ALBUM_ARTIST_SORT: Final = "album_frames:album_artist_sort"
FIELDS: Final = frozenset({ORIGINAL_DATE, COMPILATION, ALBUM_ARTIST_SORT})

# ID3 frames by id, and TXXX descriptions (case-insensitive) by name.
ID3_FRAMES: Final[Mapping[str, str]] = {
    "TDOR": ORIGINAL_DATE,
    "TORY": ORIGINAL_DATE,
    "TCMP": COMPILATION,
    "TSO2": ALBUM_ARTIST_SORT,
}
_DATE_NAMES: Final = frozenset({"originaldate", "original date", "original release date"})
_YEAR_NAMES: Final = frozenset({"originalyear", "original year"})
_COMPILATION_NAMES: Final = frozenset({"compilation", "itunescompilation"})
_SORT_NAMES: Final = frozenset({"albumartistsort", "album artist sort", "albumartist sort"})
TXXX_NAMES: Final[Mapping[str, str]] = {
    **dict.fromkeys(_DATE_NAMES | _YEAR_NAMES, ORIGINAL_DATE),
    **dict.fromkeys(_COMPILATION_NAMES, COMPILATION),
    **dict.fromkeys(_SORT_NAMES, ALBUM_ARTIST_SORT),
}
MP4_KEYS: Final[Mapping[str, str]] = {"cpil": COMPILATION, "soaa": ALBUM_ARTIST_SORT}
MP4_FREEFORM_PREFIX: Final = "----:com.apple.iTunes:"
_DATE: Final = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")


def name_kind(name: str) -> str | None:
    """``date`` or ``year`` for an original-date name (TXXX, freeform, Vorbis), else None."""

    folded = " ".join(name.replace("_", " ").split()).casefold()
    compact = folded.replace(" ", "")
    if folded in _DATE_NAMES or compact in {name.replace(" ", "") for name in _DATE_NAMES}:
        return "date"
    if folded in _YEAR_NAMES or compact in {name.replace(" ", "") for name in _YEAR_NAMES}:
        return "year"
    return None


def txxx_field(description: str) -> str | None:
    """The album-frame field of a TXXX description (case and spacing folded), else None."""

    folded = " ".join(description.replace("_", " ").split()).casefold()
    return TXXX_NAMES.get(folded) or TXXX_NAMES.get(folded.replace(" ", ""))


def vorbis_field(key: str) -> str | None:
    upper = key.upper()
    if upper in {"ORIGINALDATE", "ORIGINALYEAR"}:
        return ORIGINAL_DATE
    if upper in {"COMPILATION", "ITUNESCOMPILATION"}:
        return COMPILATION
    if upper == "ALBUMARTISTSORT":
        return ALBUM_ARTIST_SORT
    return None


# 0.7.96 part B (without them the stale-frames audit called WMA files
# unreadable): the ASF attributes, case-insensitive.
ASF_NAMES: Final[Mapping[str, tuple[str, str | None]]] = {
    "wm/originalreleaseyear": (ORIGINAL_DATE, "year"),
    "wm/originalreleasetime": (ORIGINAL_DATE, "date"),
    "wm/iscompilation": (COMPILATION, None),
    "wm/albumartistsortorder": (ALBUM_ARTIST_SORT, None),
}


def asf_field(key: str) -> str | None:
    found = ASF_NAMES.get(key.casefold())
    return None if found is None else found[0]


def asf_name_kind(key: str) -> str | None:
    found = ASF_NAMES.get(key.casefold())
    return None if found is None else found[1]


def mp4_field(key: str) -> str | None:
    if key in MP4_KEYS:
        return MP4_KEYS[key]
    if key.startswith(MP4_FREEFORM_PREFIX):
        name = key[len(MP4_FREEFORM_PREFIX) :]
        if name_kind(name) is not None:
            return ORIGINAL_DATE
        if txxx_field(name) == ALBUM_ARTIST_SORT:
            return ALBUM_ARTIST_SORT
    return None


def names_various_artists(values: Any) -> bool:
    """An album-artist sort value (or values) naming Various Artists."""

    items = values if isinstance(values, list | tuple) else [values]
    return any(is_various_artists_name(str(item).strip()) for item in items if str(item).strip())


@dataclass(frozen=True, slots=True)
class AlbumFramePlan:
    """What one album write does to the frames a compilation rip left (see the module)."""

    # 0.7.96 part B: None when a values row clears the date (ruling cp with
    # ruling cl): the original-date frames go with it.
    original_date: str | None
    clear_compilation: bool = True
    clear_various_artists_sort: bool = True
    # 0.7.99: False for a write without a date: the original-date frames are not
    # managed (left byte for byte), only the compilation flag and the Various Artists sort go.
    align_original_date: bool = True

    def __post_init__(self) -> None:
        if self.original_date is not None and not _DATE.match(self.original_date):
            raise ValueError("An album date is YYYY, YYYY-MM or YYYY-MM-DD.")

    @property
    def year(self) -> str | None:
        return None if self.original_date is None else self.original_date[:4]

    def fields(self) -> frozenset[str]:
        fields = {ORIGINAL_DATE} if self.align_original_date else set()
        if self.clear_compilation:
            fields.add(COMPILATION)
        if self.clear_various_artists_sort:
            fields.add(ALBUM_ARTIST_SORT)
        return frozenset(fields)

    def value_for(self, name: str) -> str | None:
        """The value an original-date frame of this name takes (the year for a year name);
        None: the frame goes (a cleared date)."""

        kind = name_kind(name) or asf_name_kind(name)
        return self.year if kind == "year" else self.original_date

    def document(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "original_date": self.original_date,
            "clear_compilation": self.clear_compilation,
            "clear_various_artists_sort": self.clear_various_artists_sort,
        }
        # 0.7.99: named only when False, so earlier manifests keep their identity.
        if not self.align_original_date:
            document["align_original_date"] = False
        return document

    @classmethod
    def from_document(cls, value: object) -> AlbumFramePlan:
        keys = {"original_date", "clear_compilation", "clear_various_artists_sort"}
        if not isinstance(value, Mapping) or set(value) not in (
            keys,
            keys | {"align_original_date"},
        ):
            raise ValueError("The album-frame plan document is invalid.")
        align = value.get("align_original_date", True)
        if not isinstance(align, bool):
            raise ValueError("The album-frame plan document is invalid.")
        date = value["original_date"]
        compilation = value["clear_compilation"]
        sort = value["clear_various_artists_sort"]
        if (date is not None and not isinstance(date, str)) or not isinstance(compilation, bool):
            raise ValueError("The album-frame plan document is invalid.")
        if not isinstance(sort, bool):
            raise ValueError("The album-frame plan document is invalid.")
        return cls(date, compilation, sort, align)


# The formats whose writers manage these frames (ID3, MP4, Vorbis comments; 0.7.96 part B:
# ASF); the APEv2 writer leaves them as they are.
ALBUM_FRAME_SUFFIXES: Final = frozenset(
    {".mp3", ".mp2", ".m4a", ".mp4", ".m4b", ".flac", ".ogg", ".oga", ".opus", ".wma", ".asf"}
)


def plan_album_frames(
    setting: str,
    *,
    album_written: bool,
    date: str | None,
    album_artist: str | None,
    suffix: str | None = None,
    date_cleared: bool = False,
    without_date: str = "clear_compilation_frames",
) -> AlbumFramePlan | None:
    """The plan of one write: None under ``preserve``, for a write that keeps the album, without
    a full or partial date, for a Various Artists original (its frames stay) and for a format
    outside :data:`ALBUM_FRAME_SUFFIXES` (``suffix``, when given).

    0.7.96 part B: a write that clears the date (``date_cleared``, ruling cp)
    removes the original-date frames too, album write or not; the compilation flag and the
    Various Artists sort go only on an album write that is not a Various Artists album.

    0.7.99: an album write without a date (``without_date`` =
    ``clear_compilation_frames``, the setting ``album_frames_without_date``) clears the
    compilation flag and the Various Artists sort and leaves the original-date frames as they
    are; ``skip`` makes no plan (0.7.98)."""

    if setting == "align" and date_cleared:
        if suffix is not None and suffix.casefold() not in ALBUM_FRAME_SUFFIXES:
            return None
        various = album_artist is not None and is_various_artists_name(album_artist)
        clear_rest = album_written and not various
        return AlbumFramePlan(
            None, clear_compilation=clear_rest, clear_various_artists_sort=clear_rest
        )
    if setting != "align" or not album_written:
        return None
    if suffix is not None and suffix.casefold() not in ALBUM_FRAME_SUFFIXES:
        return None
    if album_artist is not None and is_various_artists_name(album_artist):
        return None
    if not date or not date.strip():
        if without_date != "clear_compilation_frames":
            return None
        return AlbumFramePlan(None, align_original_date=False)
    if not _DATE.match(date.strip()):
        return None
    return AlbumFramePlan(date.strip())


__all__ = [
    "ALBUM_ARTIST_SORT",
    "ALBUM_FRAME_SUFFIXES",
    "ASF_NAMES",
    "COMPILATION",
    "FIELDS",
    "ID3_FRAMES",
    "MP4_FREEFORM_PREFIX",
    "ORIGINAL_DATE",
    "AlbumFramePlan",
    "asf_field",
    "asf_name_kind",
    "mp4_field",
    "name_kind",
    "names_various_artists",
    "plan_album_frames",
    "txxx_field",
    "vorbis_field",
]
