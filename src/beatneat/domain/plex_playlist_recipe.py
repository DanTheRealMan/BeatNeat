"""Validated, deliberately limited inputs for a saved Plex playlist."""

from __future__ import annotations

from pathlib import PurePath, PurePosixPath, PureWindowsPath
from typing import Annotated, Any, Final, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    model_serializer,
    model_validator,
)

from beatneat.domain.mood_measurements import EnergyChoice, ValenceChoice
from beatneat.domain.playlist_recipe_fields import PlaylistMetadataRule, PlaylistRecipeSort
from beatneat.domain.playlist_source_filters import PlaylistSourceFilter

RECIPE_LIMIT: Final = 1_000_000

PlaylistText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
PlaylistKey = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,19}$")]
InventoryKey = Annotated[int, Field(gt=0)]
AXIS_RANGE_INFORMATIONAL: Final = "Measured scores near a band edge are less certain."
NO_CONFIRMED_BAND_LABEL: Final = "No confirmed band"
NO_CONFIRMED_BAND_INFORMATIONAL: Final = (
    "The model leaves a band unknown when the score sits on the split, confidence is below 80%, "
    "or the track has not been measured yet. This choice matches tracks without a band in Review."
)


class PlaylistAxisRange(BaseModel):
    """Two exact, inclusive bounds on one model score."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)

    min: float = Field(description="Inclusive lower score bound.")
    max: float = Field(description="Inclusive upper score bound.")

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        if self.min > self.max:
            raise ValueError("The score range must start at or below its upper limit.")
        return self


class PlaylistRule(BaseModel):
    """Match all provided conditions using current Library facts."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    genre_branch: PlaylistText | None = None
    decade: int | None = Field(default=None, ge=1000, le=9990, multiple_of=10)
    bpm_min: float | None = Field(default=None, gt=0, le=999)
    bpm_max: float | None = Field(default=None, gt=0, le=999)
    bpm_variants: bool = Field(
        default=False,
        strict=True,
        description="Count half and double the tempo too, against the same BPM limits.",
    )
    musical_key: PlaylistText | None = None
    mood: PlaylistText | None = None
    energy: EnergyChoice | None = None
    valence: ValenceChoice | None = None
    energy_range: PlaylistAxisRange | None = None
    valence_range: PlaylistAxisRange | None = None
    recently_fixed: bool = False
    metadata: tuple[PlaylistMetadataRule, ...] = Field(default=(), max_length=25)
    source_filter: PlaylistSourceFilter | None = None
    fixed_days: int = Field(default=30, ge=1, le=3650)
    order: Literal["as_listed", "key_and_energy"] = Field(
        default="as_listed",
        description="Keep the listed order or arrange using musical key, energy and BPM.",
    )

    @model_serializer(mode="wrap")
    def _serialize_rule(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        # Preview and Undo compare the exact saved JSON, including existing nullable fields.
        document: dict[str, Any] = handler(self)
        if not self.bpm_variants:
            document.pop("bpm_variants", None)
        if self.energy_range is None:
            document.pop("energy_range", None)
        if self.valence_range is None:
            document.pop("valence_range", None)
        if self.order == "as_listed":
            document.pop("order", None)
        if not self.metadata:
            document.pop("metadata", None)
        if self.source_filter is None:
            document.pop("source_filter", None)
        return document

    @property
    def uses_audio_facts(self) -> bool:
        return any(
            value is not None for value in (self.bpm_min, self.bpm_max, self.musical_key, self.mood)
        )

    @property
    def uses_axes(self) -> bool:
        return any(
            value is not None
            for value in (self.energy, self.valence, self.energy_range, self.valence_range)
        )

    @model_validator(mode="after")
    def validate_rule(self) -> Self:
        if self.bpm_min is not None and self.bpm_max is not None and self.bpm_min > self.bpm_max:
            raise ValueError("The BPM range must start at or below its upper limit.")
        if (self.energy is not None and self.energy_range is not None) or (
            self.valence is not None and self.valence_range is not None
        ):
            raise ValueError("Choose a named band or a measured range for each axis.")
        if not (
            self.genre_branch
            or self.decade
            or self.uses_audio_facts
            or self.uses_axes
            or self.recently_fixed
            or self.metadata
            or self.source_filter is not None
        ):
            raise ValueError("Choose at least one playlist rule.")
        return self


class PlaylistRecipeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: PlaylistText
    rule: PlaylistRule | None = None
    track_ids: tuple[InventoryKey, ...] = Field(default=(), max_length=RECIPE_LIMIT)
    review_existing: bool = False
    playlist_key: PlaylistKey | None = None
    file_path: str | None = Field(
        default=None,
        max_length=4096,
        description="Absolute .m3u path within the mapped Navidrome library.",
    )
    sort: PlaylistRecipeSort | None = None

    @model_serializer(mode="wrap")
    def _serialize_recipe(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        document: dict[str, Any] = handler(self)
        if not self.review_existing:
            document.pop("review_existing", None)
        if self.sort is None:
            document.pop("sort", None)
        if self.file_path is None:
            document.pop("file_path", None)
        return document

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        if bool(self.rule) == bool(self.track_ids):
            raise ValueError("Choose rules or one ordered list of Library tracks.")
        if self.sort is not None and self.rule is not None and self.rule.order != "as_listed":
            raise ValueError("Choose one playlist order.")
        if self.file_path is not None:
            if self.playlist_key is not None:
                raise ValueError("Choose one playlist destination.")
            path: PurePath = PureWindowsPath(self.file_path)
            if not path.is_absolute():
                path = PurePosixPath(self.file_path)
            if (
                not path.is_absolute()
                or ".." in path.parts
                or path.suffix.lower() != ".m3u"
                or not self.file_path.isprintable()
            ):
                raise ValueError("Choose an absolute path to a playlist file ending in .m3u.")
        if len(set(self.track_ids)) != len(self.track_ids):
            raise ValueError("An approved list must not repeat a Library track.")
        if any(not character.isprintable() for character in self.name):
            raise ValueError("The playlist name must contain printable characters.")
        return self


class PlexTrackKeys:
    """0.9.9: which Plex tracks were found for a file, kept by a page that previews at every edit.

    Only the preview of unsaved rules takes it. A plan that can be confirmed always asks Plex
    itself."""

    def __init__(self) -> None:
        self._found: dict[tuple[str, ...], frozenset[str]] = {}

    def get(self, key: tuple[str, ...]) -> frozenset[str] | None:
        return self._found.get(key)

    def keep(self, key: tuple[str, ...], found: frozenset[str]) -> None:
        self._found[key] = found

    def forget_missing(self) -> None:
        """Ask again about the files without exactly one track: Plex may have them by now."""

        # A preview may be adding answers on its worker: look at a copy.
        self._found = {key: found for key, found in list(self._found.items()) if len(found) == 1}
