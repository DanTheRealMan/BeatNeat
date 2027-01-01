"""Fields shared by playlist rules and ordering."""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal, Self
from unicodedata import normalize

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    model_serializer,
    model_validator,
)

type PlaylistField = Literal[
    "title",
    "artist",
    "album",
    "album_artist",
    "genre",
    "date",
    "year",
    "decade",
    "track",
    "track_total",
    "disc",
    "disc_total",
    "composer",
    "producer",
    "publisher",
    "filename",
    "format",
    "quality",
    "duration",
    "size",
    "bitrate",
    "sample_rate",
    "channels",
    "artwork_count",
    "date_added",
    "date_modified",
    "date_inspected",
    "integrity",
    "bpm",
    "musical_key",
    "mood",
    "energy",
    "valence",
    "recently_fixed",
]

PLAYLIST_FIELD_LABELS: Final[dict[PlaylistField, str]] = {
    "title": "Title",
    "artist": "Artist",
    "album": "Album",
    "album_artist": "Album artist",
    "genre": "Genre",
    "date": "Release date",
    "year": "Year",
    "decade": "Decade",
    "track": "Track number",
    "track_total": "Track total",
    "disc": "Disc number",
    "disc_total": "Disc total",
    "composer": "Composer",
    "producer": "Producer",
    "publisher": "Publisher",
    "filename": "File name",
    "format": "File format",
    "quality": "Format quality",
    "duration": "Length in seconds",
    "size": "Size in bytes",
    "bitrate": "Bitrate",
    "sample_rate": "Sample rate",
    "channels": "Channels",
    "artwork_count": "Artwork count",
    "date_added": "Date added to Library",
    "date_modified": "File modified date",
    "date_inspected": "Library inspection date",
    "integrity": "Audio integrity",
    "bpm": "BPM",
    "musical_key": "Musical key",
    "mood": "Mood",
    "energy": "Energy",
    "valence": "Feel",
    "recently_fixed": "Recently fixed",
}
_NUMERIC_FIELDS: Final[frozenset[PlaylistField]] = frozenset(
    {
        "year",
        "track",
        "track_total",
        "disc",
        "disc_total",
        "duration",
        "size",
        "bitrate",
        "sample_rate",
        "channels",
        "artwork_count",
    }
)
_DATE_FIELDS: Final[frozenset[PlaylistField]] = frozenset(
    {
        "date",
        "date_added",
        "date_modified",
        "date_inspected",
    }
)
_EXISTING_RULE_FIELDS: Final[frozenset[PlaylistField]] = frozenset(
    {
        "decade",
        "bpm",
        "musical_key",
        "mood",
        "energy",
        "valence",
        "recently_fixed",
    }
)
ADDITIONAL_PLAYLIST_FIELDS: Final[tuple[PlaylistField, ...]] = tuple(
    field for field in PLAYLIST_FIELD_LABELS if field not in _EXISTING_RULE_FIELDS
)

type PlaylistRuleOperator = Literal["is", "contains", "at_least", "at_most"]
PlaylistRuleText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]


def playlist_numeric_rule_field(field: PlaylistField) -> bool:
    return field in _NUMERIC_FIELDS


def playlist_date_rule_field(field: PlaylistField) -> bool:
    return field in _DATE_FIELDS


def playlist_text_key(value: str) -> str:
    return normalize("NFC", value).casefold()


def playlist_field_operators(field: PlaylistField) -> tuple[PlaylistRuleOperator, ...]:
    if field in _NUMERIC_FIELDS:
        return ("is", "at_least", "at_most")
    if field in _DATE_FIELDS:
        return ("is", "contains", "at_least", "at_most")
    return ("is", "contains") if field != "genre" else ("is",)


class PlaylistMetadataRule(BaseModel):
    """A bounded condition on one indexed Library field."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False, strict=True)

    field: PlaylistField
    operator: PlaylistRuleOperator = "is"
    value: PlaylistRuleText | int | float

    @model_validator(mode="after")
    def validate_value(self) -> Self:
        if self.field not in ADDITIONAL_PLAYLIST_FIELDS:
            raise ValueError("Use the existing rule for this field.")
        if self.operator not in playlist_field_operators(self.field):
            raise ValueError("Choose a comparison supported by this field.")
        if isinstance(self.value, str) == (self.field in _NUMERIC_FIELDS):
            raise ValueError("Enter a number for a numeric field and text for other fields.")
        if isinstance(self.value, str) and not self.value.isprintable():
            raise ValueError("A playlist rule must contain printable text.")
        return self


class PlaylistRecipeSort(BaseModel):
    """A fixed recipe order until the owner picks a different order or reshuffles.

    0.9.9: a random order stays when songs come or go (``random_playlist_order``)."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    field: PlaylistField | Literal["random"]
    descending: bool = False
    seed: int | None = Field(default=None, ge=0, le=2**63 - 1)
    then_by: PlaylistField | None = None
    then_descending: bool = False

    @model_serializer(mode="wrap")
    def _document(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        result: dict[str, Any] = handler(self)
        if self.then_by is None:
            result.pop("then_by", None)
            result.pop("then_descending", None)
        return result

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        if self.then_by is not None and (self.field == "random" or self.field == self.then_by):
            raise ValueError("Choose two different fields for sorting.")
        if self.then_descending and self.then_by is None:
            raise ValueError("Choose a second field before setting its direction.")
        if self.field == "random":
            if self.seed is None or self.descending:
                raise ValueError("Randomize needs a saved shuffle seed and no direction.")
        elif self.seed is not None:
            raise ValueError("Only Randomize uses a shuffle seed.")
        return self
