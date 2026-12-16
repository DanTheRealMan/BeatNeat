"""The unfinished Plex follow-up for one configured music library."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path, PureWindowsPath
from threading import Lock
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.models import AppSettingModel

MAX_PENDING_PATHS = 100_000
_UPDATE_LOCK = Lock()


def _absolute_path(path: Path) -> Path:
    text = str(path)
    if len(text) > 4096 or "\x00" in text:
        raise ValueError("The saved path is invalid.")
    if not path.is_absolute() and not PureWindowsPath(text).is_absolute():
        raise ValueError("The saved path must be absolute.")
    return path


type ScopePath = Annotated[Path, AfterValidator(_absolute_path)]
type RatingKey = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,20}$")]


class PlexAwaitingProjection(BaseModel):
    """A kept file whose journal must prove that its verified bytes reached Library."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: ScopePath
    source: ScopePath
    operation_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


class PlexFollowUpScope(BaseModel):
    """Paths to compare fresh. This record carries no preview or confirmation authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    paths: tuple[ScopePath, ...] = Field(min_length=1, max_length=MAX_PENDING_PATHS)
    scan_required: bool
    former_paths: tuple[ScopePath, ...] = Field(default=(), max_length=MAX_PENDING_PATHS)
    discovery: tuple[ScopePath, ...] = Field(default=(), max_length=MAX_PENDING_PATHS)
    catalog_pending: tuple[ScopePath, ...] = Field(default=(), max_length=MAX_PENDING_PATHS)
    projections: tuple[PlexAwaitingProjection, ...] = Field(
        default=(), max_length=MAX_PENDING_PATHS
    )
    watermark: RatingKey | None = None


class PlexNightlyRetry(BaseModel):
    """The last failed overnight attempt for a path, scoped to a Plex configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: ScopePath
    window: date
    attempts: int = Field(ge=1, le=3)
    reason: str = Field(min_length=1, max_length=300)


class PlexFollowUpCheckpoint(BaseModel):
    """The queued and running scopes restart pending. An explicit Pause stays held."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    pending: tuple[PlexFollowUpScope, ...] = Field(default=(), max_length=2)
    paused: PlexFollowUpScope | None = None
    failed: PlexFollowUpScope | None = None
    overnight_window: date | None = None
    overnight_watermark: RatingKey | None = None
    nightly_retries: tuple[PlexNightlyRetry, ...] = Field(default=(), max_length=MAX_PENDING_PATHS)


class PlexFollowUpRepository:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _key(profile: str) -> str:
        return f"plex-followup-{profile[:48]}"

    def load(self, profile: str) -> PlexFollowUpCheckpoint | None:
        with self._session_factory() as session:
            row = session.get(AppSettingModel, self._key(profile))
            if row is None:
                return None
            return PlexFollowUpCheckpoint.model_validate_json(row.value, strict=True)

    def update(
        self, profile: str, change: Callable[[PlexFollowUpCheckpoint], PlexFollowUpCheckpoint]
    ) -> bool:
        """Serialize a writer process's scheduled retries and newly failed follow-up."""
        with _UPDATE_LOCK:
            current = self.load(profile) or PlexFollowUpCheckpoint()
            changed = change(current)
            if current == changed:
                return False
            self.save(profile, changed)
            return True

    def save(self, profile: str, state: PlexFollowUpCheckpoint) -> None:
        with self._session_factory.begin() as session:
            key = self._key(profile)
            row = session.get(AppSettingModel, key)
            if not (
                state.pending
                or state.paused
                or state.failed
                or state.overnight_window
                or state.nightly_retries
            ):
                if row is not None:
                    session.delete(row)
                return
            if row is None:
                row = AppSettingModel(key=key)
                session.add(row)
            row.value = state.model_dump_json()
            row.updated_at = datetime.now(UTC)
