"""What a leveling preview is asked for: the choices that need no new measurement."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from beatneat.domain.audio_leveling import LevelingMethod, LevelingMode, LevelingTarget


class LevelingChoice(BaseModel):
    """What may change after measuring. What is left out stays as it was measured.

    ``missing_only``: true leaves out every track that has loudness tags."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    method: LevelingMethod | None = None
    mode: LevelingMode | None = None
    target_lufs: LevelingTarget | None = None
    missing_only: bool | None = None


class LevelingPreview(LevelingChoice):
    """``chosen`` maps each ticked track to the key of the change that was listed for it."""

    measurement_run_id: str = Field(min_length=1)
    chosen: dict[str, str] | None = Field(default=None, min_length=1)
