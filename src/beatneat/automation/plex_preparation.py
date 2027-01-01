"""Compare committed songs without obtaining a confirmation or starting a Plex update."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.db.plex_preparation import (
    Marker,
    Preparation,
    pending_songs,
    preparation_profile,
    save_preparation,
)
from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.sync_tracks import PART

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


@dataclass(frozen=True)
class Waiting:
    marker: Marker
    paths: tuple[Path, ...]
    incomplete: int


def unanswered(result: Mapping[str, Any]) -> set[Path]:
    return {Path(path) for gap in result.get("not_compared", ()) for path in gap["paths"]}


def reminder(marker: Marker, state: Preparation) -> Waiting:
    return Waiting(
        marker,
        tuple(song.path for song in state.songs),
        state.unverified + sum(song.state != "compared" for song in state.songs),
    )


def report(state: Preparation, limit: int) -> dict[str, Any]:
    incomplete = state.unverified + sum(song.state != "compared" for song in state.songs)
    return {
        "status": "needs_you" if incomplete else "prepared" if state.songs else "clear",
        "waiting_count": len(state.songs),
        "paths": [str(song.path) for song in state.songs[:limit]],
        "incomplete_count": incomplete,
        "paused": False,
        "needs_you_count": incomplete,
        "needs_you": [],
        "kept_count": 0,
        "kept": [],
    }


def prepare(
    service: AutomationService,
    *,
    since: Marker | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    stopped: Callable[[], bool] | None = None,
) -> Waiting | None:
    if active_rehearsal() is not None:
        return None
    profile = preparation_profile(service._settings())
    if profile is None:
        return None
    factory = service.session_factory
    pending = pending_songs(factory, profile, since=since, progress=progress, stopped=stopped)
    if pending is None:
        return None
    (stamp, positions, generation), state = pending
    songs = {song.path: song for song in state.songs}
    new = [
        song.path
        for song in state.songs
        if song.state == "waiting" or (since is None and song.state == "compared")
    ]
    done = 0
    for batch in batched(new, PART):
        if (stopped and stopped()) or preparation_profile(service._settings()) != profile:
            return None
        if progress:
            progress(done, len(new), "")
        try:
            result = service.preview_plex_sync(
                list(batch), _display_only=True, is_cancelled=stopped, progress=progress
            )
        except Exception:
            # Plex being offline cannot turn a completed local write into a failure.
            result = {}
        compared = {
            Path(item["source_path"]): item
            for item in result.get("preview", {}).get("comparisons", ())
            if item.get("source_path")
        }
        unread = unanswered(result)
        changes = {
            Path(path)
            for key in ("album_split_merges", "plex_artist_changes")
            for change in result.get(key, ())
            for path in change["paths"]
        }
        for path in batch:
            song = songs[path]
            item = compared.get(path)
            if not item or result.get("cancelled") or path in unread or item.get("not_compared"):
                songs[path] = song.model_copy(update={"state": "incomplete"})
            elif item.get("status") == "synchronized" and path not in changes:
                del songs[path]
            else:
                songs[path] = song.model_copy(update={"state": "compared"})
        done += len(batch)
    if stopped and stopped():
        return None
    updated = state.model_copy(update={"songs": tuple(songs.values())})
    saved = save_preparation(factory, stamp, updated)
    if saved is None:
        return None
    return reminder((saved, positions, generation), updated)
