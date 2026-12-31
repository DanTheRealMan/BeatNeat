"""The arguments that read and confirm the saved local mood observations."""

from __future__ import annotations

from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from beatneat.domain.mood_measurements import EnergyChoice, ValenceChoice

MOOD_REVIEW_LIST_LIMIT = 100
MOST_READINGS: Final = 5_000

# What is left to do for a track with a saved reading. Every track is in exactly one.
type MoodGroup = Literal["suggested", "to_confirm", "confirmed", "unknown", "tagged"]


class MoodReadingsQuery(BaseModel):
    """The arguments of ``library.mood.readings``."""

    model_config = ConfigDict(extra="forbid")

    run_id: str | None = Field(default=None, min_length=1, max_length=64)
    group: MoodGroup | None = None
    after: int = Field(default=0, ge=0, le=2**63 - 1)
    limit: int = Field(default=500, ge=1, le=MOST_READINGS)
    include_counts: bool = True


class TagBatchWritesQuery(BaseModel):
    """The arguments of ``library.mood.batch.writes`` and ``library.tempo_key.batch.writes``."""

    model_config = ConfigDict(extra="forbid")

    run_id: str | None = Field(default=None, min_length=1, max_length=64)
    limit: int = Field(default=10, ge=1, le=100)
    # Only the batches with something left to undo.
    standing: bool = False


class MoodReviewList(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    after: int = Field(default=0, ge=0, le=2**63 - 1)
    limit: int = Field(default=50, ge=1, le=MOOD_REVIEW_LIST_LIMIT)
    low_confidence: bool = False


class MoodReviewTrack(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    track_id: int = Field(gt=0, le=2**63 - 1)


class MoodReviewConfirmation(MoodReviewTrack):
    review_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    energy: EnergyChoice | None = None
    valence: ValenceChoice | None = None

    @model_validator(mode="after")
    def has_choice(self) -> Self:
        if self.energy is None and self.valence is None:
            raise ValueError("Choose Energy, Feel or both to confirm.")
        return self
