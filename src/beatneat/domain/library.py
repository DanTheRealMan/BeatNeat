"""Immutable Library query filters."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from beatneat.domain.analytics import DEFAULT_JUNK_GENRES, AnalyticsFilters, AnalyticsSlice
from beatneat.domain.scope import ScanRoot

_MAX_FILTER_TEXT_LENGTH = 200
# 0.7.85: 4 counts the frames of an MP3 whose header length is an estimate
# (audio/mpeg_duration); a row of another format read at 3 is current (nothing changed for it).
# 0.8.61: 5 reads a WAV's RIFF INFO list for the fields its ID3 chunk lacks (audio/wav_media);
# a WAV row read before it is read again, every other format's row read at 3 or 4 is current.
# 0.9.10: 6 reads a mono AAC song in an MP4 file as mono (audio/mp4_reader.mp4_channels). Only
# the next scan asks for that (``channel_count_current``): the tags of such a row are current.
CURRENT_METADATA_INSPECTION_VERSION = 6
_RIFF_INFO_INSPECTION_VERSION = 5
_MPEG_DURATION_INSPECTION_VERSION = 4
_PREVIOUS_METADATA_INSPECTION_VERSION = 3
_MPEG_SUFFIXES = frozenset({".mp3", ".mp2"})
_RIFF_INFO_SUFFIXES = frozenset({".wav", ".wave"})
_MP4_SUFFIXES = frozenset({".m4a", ".m4b", ".m4p", ".m4r", ".mp4"})


def metadata_inspection_current(version: int | None, path: str | Path) -> bool:
    """Whether a row read at inspection ``version`` needs no new read of ``path`` (0.7.85).

    Version 4 measures an MPEG stream's length when its header gives only an estimate; an MP3
    or MP2 row read before it is read again by the next scan, every other format's version-3
    row stays current. Version 5 reads a WAV's RIFF INFO list; a WAV row read before it is read
    again, every other format's version-3 or version-4 row stays current.
    """

    if version in (CURRENT_METADATA_INSPECTION_VERSION, _RIFF_INFO_INSPECTION_VERSION):
        return True
    suffix = Path(path).suffix.casefold()
    if suffix in _RIFF_INFO_SUFFIXES:
        return False
    if version == _MPEG_DURATION_INSPECTION_VERSION:
        return True
    return version == _PREVIOUS_METADATA_INSPECTION_VERSION and suffix not in _MPEG_SUFFIXES


def channel_count_current(version: int | None, path: str | Path, channels: int | None) -> bool:
    """Whether a row read at inspection ``version`` says the right number of channels (0.9.10).

    A mono song in an MP4 file was read as two channels before version 6, so Duplicates did not
    find its MP3. The next scan reads such a file once more; no other row needs it.
    """

    return (
        channels != 2
        or version == CURRENT_METADATA_INSPECTION_VERSION
        or Path(path).suffix.casefold() not in _MP4_SUFFIXES
    )


type PipelineFilter = Literal[
    "all",
    "not_fingerprinted",
    "ready_to_identify",
    "review_required",
    "unresolved",
    "failures",
    "integrity_attention",
    "integrity_fail",
    # 0.7.40: failed audits split by domain/source_damage.py: genuinely damaged sources (manual
    # review) and those whose only failure is a repairable truncated final frame.
    "damaged_source",
    "integrity_repairable",
    # 0.8.10: the Library header's counts open these.
    "fingerprinted",
    "identified",
    # 0.8.61: the files with a video track, which Duplicates leaves out.
    "video_track",
    # 0.8.63: saved verdicts from an older audit version (domain/audit_currency).
    "integrity_outdated",
    # 0.8.64: the files the Full decode check found playing with glitches (domain/decode_verify).
    "decode_glitches",
]
_PIPELINE_FILTERS = frozenset(
    {
        "all",
        "not_fingerprinted",
        "ready_to_identify",
        "review_required",
        "unresolved",
        "failures",
        "integrity_attention",
        "integrity_fail",
        "damaged_source",
        "integrity_repairable",
        "fingerprinted",
        "identified",
        "video_track",
        "integrity_outdated",
        "decode_glitches",
    }
)
PIPELINE_FILTERS: frozenset[str] = _PIPELINE_FILTERS
# 0.8.10: the formats the Library's Format filter offers (lower-case file extensions).
LIBRARY_FORMATS: tuple[str, ...] = ("mp3", "m4a", "mp4", "flac", "ogg", "ape", "mp2", "wma")
MAX_FORMAT_FILTERS = 16


type LibraryTrackView = Literal[
    "all", "needs_attention", "ready_to_review", "recently_changed", "no_cover", "lossless"
]
type LibraryQuality = Literal["any", "lossless", "lossy", "unknown"]
type LibraryNeed = Literal[
    "no_cover", "no_genre", "no_title", "damaged", "incomplete_album", "similar_audio"
]
type LibraryPlexFacet = Literal["any", "matched", "rated", "played"]

LIBRARY_TRACK_VIEWS = frozenset(
    {"all", "needs_attention", "ready_to_review", "recently_changed", "no_cover", "lossless"}
)
LIBRARY_QUALITIES = frozenset({"any", "lossless", "lossy", "unknown"})
LIBRARY_NEEDS = frozenset(
    {"no_cover", "no_genre", "no_title", "damaged", "incomplete_album", "similar_audio"}
)
LIBRARY_PLEX_FACETS = frozenset({"any", "matched", "rated", "played"})
LIBRARY_RECENT_CHANGES_DEFAULT_DAYS = 30
LIBRARY_RECENT_CHANGES_MAX_DAYS = 365


@dataclass(frozen=True, slots=True)
class LibraryPlexSource:
    """The library's plays folder and exact configuration supplied by the application.

    0.8.64: ``read`` and ``paths`` pin one published read (``db.repositories.pin_plex_read``):
    the read's key and its files for the facet (a JSON array of path keys), so a loaded list
    counts and pages the same read; a later read shows when the list is read again. Equal pins
    have the same key (the files are not compared)."""

    data_dir: Path
    configuration: str
    read: str | None = None
    paths: str | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class LibraryBrowse:
    """Compose one built-in track view with bounded facets over indexed facts."""

    view: LibraryTrackView = "all"
    quality: LibraryQuality = "any"
    genre: str | None = None
    year: int | None = None
    need: LibraryNeed | None = None
    plex: LibraryPlexFacet = "any"
    plex_source: LibraryPlexSource | None = None
    junk_genres: tuple[str, ...] = DEFAULT_JUNK_GENRES
    recent_days: int = LIBRARY_RECENT_CHANGES_DEFAULT_DAYS
    recent_include_outside: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.view, str) or self.view not in LIBRARY_TRACK_VIEWS:
            raise ValueError("Unknown Library track view.")
        if not isinstance(self.quality, str) or self.quality not in LIBRARY_QUALITIES:
            raise ValueError("Unknown Library quality filter.")
        if self.need is not None and (
            not isinstance(self.need, str) or self.need not in LIBRARY_NEEDS
        ):
            raise ValueError("Unknown Library issue filter.")
        if not isinstance(self.plex, str) or self.plex not in LIBRARY_PLEX_FACETS:
            raise ValueError("Unknown Library Plex filter.")
        if not isinstance(self.junk_genres, tuple) or not all(
            isinstance(name, str) for name in self.junk_genres
        ):
            raise ValueError("The Library genre exclusions must be an immutable tuple of names.")
        if (
            type(self.recent_days) is not int
            or not 1 <= self.recent_days <= LIBRARY_RECENT_CHANGES_MAX_DAYS
        ):
            raise ValueError("The Recently changed view accepts 1 to 365 days.")
        if not isinstance(self.recent_include_outside, bool):
            raise ValueError("Include outside changes must be a boolean value.")
        _ = self.tag_filters

    @property
    def tag_filters(self) -> AnalyticsFilters:
        return AnalyticsFilters(
            genres=() if self.genre is None else (self.genre,),
            year_from=self.year,
            year_to=self.year,
        )

    @property
    def active(self) -> bool:
        return (
            self.view != "all"
            or self.quality != "any"
            or self.genre is not None
            or self.year is not None
            or self.need is not None
            or self.plex != "any"
        )


@dataclass(frozen=True, slots=True)
class LibraryTrackViewCounts:
    all: int
    needs_attention: int
    ready_to_review: int
    recently_changed: int
    no_cover: int
    lossless: int


@dataclass(frozen=True, slots=True)
class InventoryFilter:
    """Bounded user filter applied by the inventory repository."""

    text: str = ""
    pipeline: PipelineFilter = "all"
    scope_roots: tuple[ScanRoot, ...] = ()
    scope_files: tuple[Path, ...] = ()
    scope_required: bool = False
    include_unavailable: bool = True
    # 0.8.6: an Analytics drill-down (its filters and the bar's facet), or None.
    analytics: AnalyticsSlice | None = None
    # 0.8.10: only files with one of these extensions (lower case, no dot); () all.
    formats: tuple[str, ...] = ()
    browse: LibraryBrowse = field(default_factory=LibraryBrowse)
    # A display choice intersects the scan scope. It never replaces the saved roots.
    folder: ScanRoot | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.text, str):
            raise TypeError("Inventory filter text must be text.")
        normalized = " ".join(self.text.split())
        if "\x00" in normalized or len(normalized) > _MAX_FILTER_TEXT_LENGTH:
            raise ValueError("Inventory filter text is invalid or too long.")
        if not isinstance(self.pipeline, str) or self.pipeline not in _PIPELINE_FILTERS:
            raise ValueError("Unknown inventory pipeline filter.")
        if not isinstance(self.scope_roots, tuple) or not all(
            isinstance(root, ScanRoot) for root in self.scope_roots
        ):
            raise TypeError("Inventory scope roots must be an immutable ScanRoot tuple.")
        if not isinstance(self.scope_files, tuple) or not all(
            isinstance(path, Path) for path in self.scope_files
        ):
            raise TypeError("Inventory scope files must be an immutable Path tuple.")
        if not isinstance(self.scope_required, bool) or not isinstance(
            self.include_unavailable, bool
        ):
            raise TypeError("Inventory scope flags must be boolean values.")
        if self.analytics is not None and not isinstance(self.analytics, AnalyticsSlice):
            raise TypeError("An inventory analytics filter must be an AnalyticsSlice.")
        if self.folder is not None and not isinstance(self.folder, ScanRoot):
            raise TypeError("A folder filter requires a scan root.")
        if not isinstance(self.browse, LibraryBrowse):
            raise TypeError("Library views require a LibraryBrowse filter.")
        if not isinstance(self.formats, tuple) or len(self.formats) > MAX_FORMAT_FILTERS:
            raise TypeError("Inventory formats must be an immutable tuple of extensions.")
        cleaned: list[str] = []
        for value in self.formats:
            if not isinstance(value, str):
                raise ValueError("An inventory format is a file extension.")
            extension = value.strip().casefold().lstrip(".")
            if not extension.isalnum() or len(extension) > 8:
                raise ValueError("An inventory format is a file extension.")
            cleaned.append(extension)
        object.__setattr__(self, "formats", tuple(dict.fromkeys(cleaned)))
        object.__setattr__(self, "text", normalized)
