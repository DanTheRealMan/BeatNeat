"""The Library or Review filter a playlist rule was created from."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_serializer,
    model_validator,
)

from beatneat.domain.library import InventoryFilter

PlaylistScopeTerm = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class PlaylistLibraryScope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["library"] = "library"
    filter: InventoryFilter

    @model_validator(mode="after")
    def validate_filter(self) -> Self:
        # A cache-reader location is runtime state. Saved, caller-supplied rules never bind it.
        if self.filter.browse.plex_source is not None:
            raise ValueError("Playlist recipes use the current Library Plex cache for this filter.")
        return self


class PlaylistReviewScope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["review"] = "review"
    state: Literal["all", "decide", "approved", "applied", "skipped", "kept"] = "all"
    facets: tuple[PlaylistScopeTerm, ...] = Field(default=(), max_length=32)
    terms: tuple[PlaylistScopeTerm, ...] = Field(default=(), max_length=32)
    threshold: int = Field(default=85, ge=0, le=100)
    skipped_ids: frozenset[int] = Field(default=frozenset(), max_length=5_000)

    @field_serializer("skipped_ids", when_used="json")
    def serialize_skipped_ids(self, ids: frozenset[int]) -> tuple[int, ...]:
        return tuple(sorted(ids))


PlaylistSourceFilter = Annotated[
    PlaylistLibraryScope | PlaylistReviewScope, Field(discriminator="source")
]
