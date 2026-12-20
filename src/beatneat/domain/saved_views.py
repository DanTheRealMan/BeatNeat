"""The filters and column vocabulary of saved Library, Albums and Review views."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from beatneat.domain.library import InventoryFilter, PipelineFilter
from beatneat.domain.tag_editor import custom_tag_name, is_reserved_custom_name

type ViewSource = Literal["tracks", "albums", "review"]
type ViewCell = str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class ViewColumn:
    key: str
    label: str
    group: str


def _columns(group: str, labels: dict[str, str]) -> tuple[ViewColumn, ...]:
    return tuple(ViewColumn(key, label, group) for key, label in labels.items())


TRACK_COLUMNS: Final = (
    *_columns(
        "Tags",
        {
            "title": "Title",
            "artist": "Artist",
            "album": "Album",
            "album_artist": "Album artist",
            "date": "Date",
            "year": "Year",
            "track_number": "Track number",
            "track_total": "Track total",
            "disc_number": "Disc number",
            "disc_total": "Disc total",
            "genre": "Genres",
            "composer": "Composer",
            "producer": "Producer",
            "publisher": "Publisher",
            "work": "Work",
            "movement_name": "Movement",
            "movement_number": "Movement number",
            "bpm": "BPM",
            "initial_key": "Musical key",
            "mood": "Mood",
            "lyrics": "Lyrics",
        },
    ),
    *_columns(
        "File facts",
        {
            "filename": "Filename",
            "track_id": "Track ID",
            "format": "Format",
            "size_bytes": "Size (bytes)",
            "duration_seconds": "Length (seconds)",
            "bitrate": "Bitrate (bits/s)",
            "sample_rate": "Sample rate (Hz)",
            "channels": "Channels",
            "artwork_count": "Embedded pictures",
        },
    ),
    *_columns(
        "Audit results",
        {
            "audio_integrity": "Audio integrity",
            "audio_summary": "Audio audit detail",
            "fingerprint_state": "Fingerprint state",
            "identification_state": "Identification state",
            "metadata_state": "Tag read state",
            "review_state": "Review state",
            "confidence_score": "Confidence score",
        },
    ),
    *_columns(
        "Cached Plex facts",
        {
            "plex_track_key": "Plex track ID",
            "plex_album_key": "Plex album ID",
            "plex_rating": "Plex rating",
            "plex_plays": "Plex plays",
            "plex_playlist_count": "Plex playlists",
        },
    ),
)
ALBUM_COLUMNS: Final = (
    *_columns(
        "Album facts",
        {
            "album": "Album",
            "album_artist": "Album artist",
            "years": "Years",
            "genre": "Most common genre",
            "formats": "Formats",
            "tracks": "Tracks",
            "discs": "Discs",
            "added_at": "Last track added",
            "one_track_title": "Single track title",
        },
    ),
    *_columns(
        "Audit results",
        {
            "tracks_with_cover": "Tracks with covers",
            "tracks_without_cover": "Tracks without covers",
            "tracks_in_review": "Tracks in Review",
            "cover_state": "Cover state",
            "why": "Cover finding",
            "live_show": "Live show",
            "not_identified_tracks": "Unidentified tracks",
            "edition_status": "Edition completeness",
            "missing_tracks": "Missing edition tracks",
        },
    ),
    *_columns("Cached Plex facts", {"plex_album_key": "Plex album IDs"}),
)

ALBUM_FILTERS: Final = (
    "all",
    "needs_attention",
    "no_cover",
    "some_missing",
    "check_cover",
    "small_cover",
    "mixed_covers",
    "not_identified",
    "incomplete",
)
ALBUM_SORTS: Final = (
    "album_artist",
    "album",
    "year",
    "tracks",
    "genre",
    "cover_state",
    "missing_covers",
    "recently_added",
    "in_review",
)
DEFAULT_TRACK_COLUMNS: Final = ("title", "artist", "album", "year", "audio_integrity")
DEFAULT_ALBUM_COLUMNS: Final = ("album", "album_artist", "years", "tracks", "cover_state")

# The indexes of these keys are the legacy Tracks layout sort positions.
TRACK_SORT_KEYS: Final = (
    "filename",
    "title",
    "artist",
    "album",
    "track_number",
    "metadata_state",
    "fingerprint_state",
    "provider_lookup_state",
    "identification_state",
    "confidence_score",
    "review_state",
    "candidate_count",
    "path",
    "unresolved_reason",
    "audio_integrity",
    "year",
    "duration_seconds",
    "format",
)

NATIVE_TAG_COLUMNS: Final = frozenset({"work", "movement_name", "movement_number", "lyrics"})
PLEX_COLUMNS: Final = frozenset(
    {"plex_track_key", "plex_album_key", "plex_rating", "plex_plays", "plex_playlist_count"}
)


def available_columns(source: ViewSource) -> tuple[ViewColumn, ...]:
    if source == "tracks":
        return TRACK_COLUMNS
    if source == "albums":
        return ALBUM_COLUMNS
    return ()


def resolve_view_column(source: ViewSource, key: str) -> ViewColumn:
    for column in available_columns(source):
        if column.key == key:
            return column
    name = custom_tag_name(key)
    if (
        source == "tracks"
        and name is not None
        and 1 <= len(name) <= 128
        and name == name.strip()
        and name.isprintable()
        and not is_reserved_custom_name(name)
    ):
        return ViewColumn(key, name, "Custom text")
    raise ValueError("Choose a column from the saved view's list or enter a custom text name.")


class _ViewLayout(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: ViewSource
    columns: Annotated[tuple[str, ...], Field(min_length=1, max_length=40)]
    text: Annotated[str, Field(max_length=200, strict=True)] = ""
    descending: Annotated[bool, Field(strict=True)] = False

    @field_validator("text")
    @classmethod
    def normalize_search(cls, value: str) -> str:
        return InventoryFilter(text=value).text

    @model_validator(mode="after")
    def validate_columns(self) -> Self:
        if len({key.casefold() for key in self.columns}) != len(self.columns):
            raise ValueError("A column can appear only once.")
        self.selected_columns()
        return self

    def selected_columns(self) -> tuple[ViewColumn, ...]:
        return tuple(resolve_view_column(self.source, key) for key in self.columns)


class TrackViewLayout(_ViewLayout):
    source: Literal["tracks"] = "tracks"
    columns: Annotated[tuple[str, ...], Field(min_length=1, max_length=40)] = DEFAULT_TRACK_COLUMNS
    pipeline: PipelineFilter = "all"
    formats: Annotated[tuple[str, ...], Field(max_length=16)] = ()
    sort_key: Annotated[str, Field(strict=True)] = "filename"

    @model_validator(mode="before")
    @classmethod
    def read_legacy_sort(cls, value: object) -> object:
        if not isinstance(value, dict) or "sort_column" not in value:
            return value
        fields = dict(value)
        position = fields.pop("sort_column")
        if (
            "sort_key" in fields
            or type(position) is not int
            or not 0 <= position < len(TRACK_SORT_KEYS)
        ):
            raise ValueError("Choose one valid Tracks sort column.")
        fields["sort_key"] = TRACK_SORT_KEYS[position]
        return fields

    @field_validator("sort_key")
    @classmethod
    def validate_sort_key(cls, key: str) -> str:
        if key not in TRACK_SORT_KEYS:
            raise ValueError("Choose a Tracks sort column from the list.")
        return key

    @property
    def sort_column(self) -> int:
        return TRACK_SORT_KEYS.index(self.sort_key)

    @field_validator("formats")
    @classmethod
    def normalize_formats(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return InventoryFilter(formats=value).formats


class AlbumViewLayout(_ViewLayout):
    source: Literal["albums"] = "albums"
    columns: Annotated[tuple[str, ...], Field(min_length=1, max_length=40)] = DEFAULT_ALBUM_COLUMNS
    album_filter: str = "all"
    sort: str = "album_artist"
    one_track: Literal["show", "hide", "singles"] = "show"

    @field_validator("album_filter")
    @classmethod
    def validate_filter(cls, value: str) -> str:
        if value not in ALBUM_FILTERS:
            raise ValueError("Choose an Albums filter from the list.")
        return value

    @field_validator("sort")
    @classmethod
    def validate_sort(cls, value: str) -> str:
        if value not in ALBUM_SORTS:
            raise ValueError("Choose an Albums ordering from the list.")
        return value


type ReviewFacetKey = Annotated[
    str,
    Field(strict=True, max_length=64, pattern=r"^(queue|issue|change|evidence):[a-z][a-z0-9_]*$"),
]


class ReviewViewLayout(BaseModel):
    """Replayable Review filters, independent of the current proposals or decisions."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["review"] = "review"
    text: Annotated[str, Field(max_length=200, strict=True)] = ""
    state: Literal["all", "decide", "approved", "applied", "kept", "skipped"] = "decide"
    facets: Annotated[tuple[ReviewFacetKey, ...], Field(max_length=64)] = ()

    @field_validator("text")
    @classmethod
    def normalize_search(cls, value: str) -> str:
        return InventoryFilter(text=value).text

    @field_validator("facets")
    @classmethod
    def normalize_facets(cls, value: tuple[ReviewFacetKey, ...]) -> tuple[ReviewFacetKey, ...]:
        return tuple(sorted(set(value)))


type ViewLayout = Annotated[
    TrackViewLayout | AlbumViewLayout | ReviewViewLayout, Field(discriminator="source")
]


class SavedViewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Annotated[str, Field(max_length=120, strict=True)]
    layout: ViewLayout

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        name = unicodedata.normalize("NFC", value).strip()
        if not name or any(unicodedata.category(letter).startswith("C") for letter in value):
            raise ValueError("Enter a view name using 1 to 120 printable characters.")
        return name
