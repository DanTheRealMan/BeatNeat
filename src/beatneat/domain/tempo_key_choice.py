"""Which measured tags a BPM and key preview writes: the choices that need no new measurement."""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from beatneat.domain.field_policies import Policy

type MeasuredTag = Literal["bpm", "initial_key"]
type ExistingValue = Literal["settings", "keep", "replace"]

MEASURED_TAGS: Final[tuple[MeasuredTag, ...]] = ("bpm", "initial_key")
# A tag with one of these policies in Settings is never written from a measurement.
PROTECTED: Final[frozenset[Policy]] = frozenset({"never_change", "strong_evidence_only"})


class TempoKeyChoice(BaseModel):
    """``tags`` are the tags to write. ``existing`` says what happens to a tag that has a value:
    as Settings says, kept, or replaced by the measured one. A tag that Settings protects stays
    protected."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tags: tuple[MeasuredTag, ...] = Field(default=MEASURED_TAGS, min_length=1)
    existing: ExistingValue = "settings"

    def policy(self, tag: MeasuredTag, saved: Policy) -> Policy:
        """The policy of one tag for this choice, from the one in Settings."""

        if tag not in self.tags:
            return "never_change"
        if saved in PROTECTED or self.existing == "settings":
            return saved
        return "propose" if self.existing == "replace" else "fill_if_empty"


class TempoKeyBatchPreview(TempoKeyChoice):
    """``library.tempo_key.batch.preview``: the exact tracks of one measurement."""

    run_id: str = Field(min_length=1)
    paths: tuple[str, ...] = Field(min_length=1)


__all__ = [
    "MEASURED_TAGS",
    "PROTECTED",
    "ExistingValue",
    "MeasuredTag",
    "TempoKeyBatchPreview",
    "TempoKeyChoice",
]
