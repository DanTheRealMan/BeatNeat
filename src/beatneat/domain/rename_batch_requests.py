"""The whole-library Rename never accepts a replacement scope or target path."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool

RenameBatchID = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
RenameBatchKind = Literal[
    "all", "move", "unchanged", "held", "unavailable", "playlists", "warnings"
]
RenameBatchOffset = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
RenameBatchLimit = Annotated[int, Field(strict=True, ge=1, le=500)]


class RenameBatchPreviewRequest(BaseModel):
    """Preview every saved root with the saved naming settings."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    selected_paths: list[Annotated[str, Field(min_length=1)]] | None = Field(
        default=None, min_length=1
    )


class RenameBatchItemsRequest(BaseModel):
    """Read one page without disclosing the confirmation ID."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    preview_id: RenameBatchID
    kind: RenameBatchKind = "all"
    offset: RenameBatchOffset = 0
    limit: RenameBatchLimit = 100


class RenameBatchExecuteRequest(BaseModel):
    """The confirmation ID must match both the plan and the copy choice."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    confirmation_id: RenameBatchID
    keep_copies: StrictBool = False
