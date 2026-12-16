"""Strict arguments for independently confirming a current local mood observation."""

from __future__ import annotations

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from beatneat.domain.mood_measurements import EnergyChoice, ValenceChoice

MOOD_REVIEW_LIST_LIMIT = 100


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
            raise ValueError("Choose Energy, Valence or both to confirm.")
        return self
