"""Strict input for the Library selection read, shared by all transports."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

type SongId = Annotated[int, Field(gt=0, le=2**63 - 1)]


class SelectionFilter(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    pipeline: str = "all"
    text: str = ""
    formats: list[str] | None = None
    view: str = "all"
    quality: str = "any"
    genre: str | None = None
    year: int | None = None
    need: str | None = None
    plex: str = "any"
    recent_changes_days: int | None = None
    recent_changes_include_outside: bool | None = None


class SelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ids: list[SongId] | None = None
    filter: SelectionFilter | None = None
    excluded_ids: list[SongId] | None = None
