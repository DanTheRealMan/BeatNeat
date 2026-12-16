"""Shared input contract for prepared standing Review decisions."""

import hashlib
import json
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from beatneat.automation.serialization import document

MAX_STANDING_BATCH: Final = 256
type StandingBatchKind = Literal["keep", "hold", "candidate", "reject", "cover"]


class StandingBatchTrack(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Path
    inventory_id: int = Field(gt=0, strict=True)
    candidate_id: str = Field(min_length=1, max_length=200)
    approval_id: str | None = Field(default=None, min_length=1, max_length=200)
    candidate_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class StandingBatchPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tracks: list[StandingBatchTrack] = Field(min_length=1, max_length=MAX_STANDING_BATCH)
    kind: StandingBatchKind
    selection_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    note: str | None = Field(default=None, min_length=1, max_length=500)
    cover: dict[str, Any] | None = None


class StandingBatchRecord(StandingBatchPreview):
    selection_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    note: str = Field(min_length=1, max_length=500)
    scope_id: str = Field(pattern=r"^[0-9a-f]{64}$")


def standing_candidate_digest(candidate: object) -> str:
    reviewed = json.dumps(document(candidate), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(reviewed.encode("utf-8")).hexdigest()
