"""What the Sound workshop's operations are asked, beside the scope (0.9.11)."""

from __future__ import annotations

from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from beatneat.domain.sound_chain import SoundChain

MAX_SOUND_SONGS: Final = 20_000


class SoundRowsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    check_run_id: str = Field(min_length=1, max_length=64)
    offset: int = Field(default=0, ge=0)
    # ``next_after`` of the page before: goes on behind its last song, whatever was written since.
    after: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=1_000)
    status: Literal["ready", "copy", "unneeded", "held", "refused"] | None = None


class SoundPreviewRequest(BaseModel):
    """``chosen``: the songs by path, each with the ``change`` it was listed with. None: every
    song that is ready or copied. A new file with added sound only takes the place of its original
    when that song is named here, and when the setting allows it."""

    model_config = ConfigDict(extra="forbid")

    check_run_id: str = Field(min_length=1, max_length=64)
    chosen: dict[str, str] | None = Field(default=None, max_length=MAX_SOUND_SONGS)


class SoundUndoRequest(BaseModel):
    """``run_id``: every song of that write. ``operation_ids``: only these songs."""

    model_config = ConfigDict(extra="forbid")

    run_id: str | None = Field(default=None, min_length=1, max_length=64)
    operation_ids: tuple[str, ...] = Field(default=(), max_length=MAX_SOUND_SONGS)

    @model_validator(mode="after")
    def _one_of_them(self) -> SoundUndoRequest:
        if (self.run_id is None) == (not self.operation_ids):
            raise ValueError("Name either the write to undo or its songs.")
        return self


# What became of a copy: the tags of its original are in it now, or were already, or it stays as it
# is because somebody changed it, it is gone, its drive is away, or nobody can tell.
type CopyState = Literal["updated", "current", "edited", "missing", "away", "unsure", "failed"]


class SoundCopiesRequest(BaseModel):
    """``originals``: only the copies of these songs. None: every copy."""

    model_config = ConfigDict(extra="forbid")

    originals: tuple[Path, ...] | None = Field(default=None, min_length=1, max_length=20_000)


class SoundRecipeInput(BaseModel):
    """A recipe to save. ``id`` changes the saved one; without it a new one is made."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    chain: SoundChain
    id: str | None = Field(default=None, max_length=64)


__all__ = [
    "MAX_SOUND_SONGS",
    "CopyState",
    "SoundCopiesRequest",
    "SoundPreviewRequest",
    "SoundRecipeInput",
    "SoundRowsRequest",
    "SoundUndoRequest",
]
