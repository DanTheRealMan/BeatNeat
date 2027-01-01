"""A journal cursor and review reminders, never Plex write authority."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.config import UserSettings
from beatneat.db.data_generations import Generations, read_session_generations
from beatneat.db.engine import SessionFactory
from beatneat.db.media_server_receipts import verify_scan_receipts
from beatneat.db.models import AppSettingModel
from beatneat.db.navidrome_scan_state import Positions, media_positions, song_events
from beatneat.db.plex_followup_repository import ScopePath
from beatneat.db.repositories import InventoryRepository
from beatneat.db.settings_repository import plex_configuration_digest, plex_configuration_signature

_KEY = "plex-prepare-v1"


def preparation_profile(settings: UserSettings) -> str | None:
    if not settings.plex_enabled or settings.plex_sync_mode != "prepare":
        return None
    server, reference, library, root, target = plex_configuration_signature(settings)
    if not (server and library and root and target):
        return None
    return plex_configuration_digest((server, reference or "unconfigured", library, root, target))


class Song(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: ScopePath
    size: int
    modified: int
    state: Literal["waiting", "compared", "incomplete"] = "waiting"


class Preparation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    profile: str
    positions: Positions
    songs: tuple[Song, ...] = ()
    unverified: int = 0


def start_preparing(session: Session, settings: UserSettings) -> None:
    """Start at the opt-in, never replay earlier writes or cross to another library."""
    profile = preparation_profile(settings)
    row = session.get(AppSettingModel, _KEY)
    if profile is None:
        if row is not None:
            session.delete(row)
        return
    if row is not None and Preparation.model_validate_json(row.value).profile == profile:
        return
    if row is None:
        row = AppSettingModel(key=_KEY)
        session.add(row)
    row.value = Preparation(profile=profile, positions=media_positions(session)).model_dump_json()
    row.updated_at = datetime.now(UTC)


type Marker = tuple[datetime, Positions, Generations | None]


def preparation_changed(factory: SessionFactory, marker: Marker | None) -> bool:
    if marker is None:
        return True
    with factory() as session:
        return (
            media_positions(session) != marker[1]
            or read_session_generations(session, ("inventory",)) != marker[2]
            or session.scalar(select(AppSettingModel.updated_at).where(AppSettingModel.key == _KEY))
            != marker[0]
        )


def pending_songs(
    factory: SessionFactory,
    profile: str,
    *,
    since: Marker | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    stopped: Callable[[], bool] | None = None,
) -> tuple[Marker, Preparation] | None:
    """Read only new journal ranges. Reconcile moves and Undo against today's inventory."""
    with factory() as session:
        positions = media_positions(session)
        row = session.get(AppSettingModel, _KEY)
        if row is None:
            return None
        marker = (row.updated_at, positions, read_session_generations(session, ("inventory",)))
        if since == marker:
            return None
        saved = Preparation.model_validate_json(row.value)
        if saved.profile != profile:
            return None
        events = song_events(session, saved.positions, positions)
        paths: dict[Path, None] = {}
        removed: set[Path] = set()
        unverified = saved.unverified
        checked = 0
        for group in batched(events, 128):
            if stopped and stopped():
                return None
            if progress:
                progress(checked, len(events), "")
            checked += len(group)
            for receipt in verify_scan_receipts(session, group):
                if receipt.unverified:
                    unverified += 1
                    continue
                for name, kind in receipt.changes:
                    # A rename can also move a playlist or a picture beside a song.
                    if Path(name).suffix.casefold() not in SUPPORTED_MEDIA_SUFFIXES:
                        continue
                    if kind == "deleted":
                        removed.add(Path(name))
                    else:
                        paths[Path(name)] = None
        old = {song.path: song for song in saved.songs if song.path not in removed}
        inventory = InventoryRepository(session)
        songs: list[Song] = []
        candidates = dict.fromkeys((*old, *paths))
        checked = 0
        for batch in batched(candidates, 500):
            if stopped and stopped():
                return None
            if progress:
                progress(checked, len(candidates), "")
            checked += len(batch)
            for path, record in zip(batch, inventory.get_by_paths(batch), strict=True):
                if record is None or record.status == "unavailable":
                    if path not in removed:
                        # Keep the verified receipt's path. No comparison can settle it until
                        # inventory sees it again, even if it returns with the same timestamp.
                        missing = old.get(path) or Song(path=path, size=0, modified=0)
                        songs.append(missing.model_copy(update={"state": "incomplete"}))
                    continue
                current = Song(
                    path=record.path, size=record.size_bytes, modified=record.modified_time_ns
                )
                previous = old.get(path)
                if (
                    path not in paths
                    and previous is not None
                    and previous.state == "compared"
                    and previous.size == current.size
                    and previous.modified == current.modified
                ):
                    current = previous
                songs.append(current)
        return marker, Preparation(
            profile=profile, positions=positions, songs=tuple(songs), unverified=unverified
        )


def save_preparation(
    factory: SessionFactory, stamp: datetime, state: Preparation
) -> datetime | None:
    """Do not overwrite a newer comparison, a confirmed sync or a change of mode."""
    with factory.begin() as session:
        return session.scalar(
            update(AppSettingModel)
            .where(AppSettingModel.key == _KEY, AppSettingModel.updated_at == stamp)
            .values(value=state.model_dump_json(), updated_at=datetime.now(UTC))
            .returning(AppSettingModel.updated_at)
        )


def preparation_stamp(factory: SessionFactory) -> datetime | None:
    with factory() as session:
        return session.scalar(select(AppSettingModel.updated_at).where(AppSettingModel.key == _KEY))


def settle_songs(factory: SessionFactory, stamp: datetime, verified: set[Path]) -> None:
    """A later write is still ahead of this cursor even if it rewrote the same path."""
    with factory() as session:
        row = session.get(AppSettingModel, _KEY)
        if row is None or row.updated_at != stamp:
            return
        saved = Preparation.model_validate_json(row.value)
    left = tuple(song for song in saved.songs if song.path not in verified)
    if len(left) != len(saved.songs):
        save_preparation(factory, stamp, saved.model_copy(update={"songs": left}))
