"""Read the displayed pair only. These observations never authorize an Inbox answer."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from beatneat.application.playlist_index import playlist_index_for
from beatneat.audio.media import inspect_media
from beatneat.audio.quality_analysis import read_header
from beatneat.audio.user_frames import read_user_frames
from beatneat.automation import duplicate_plex_refresh
from beatneat.db.models import InventoryRecordModel as Record
from beatneat.db.plex_facts import PlexFactIdentity, PlexFactsStore
from beatneat.db.repositories import normalize_path
from beatneat.domain.audio_quality import CODEC_LABELS

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

type Doc = dict[str, Any]


def _history(service: AutomationService, record: Record, side: Doc) -> None:
    """Only the local Library and Duplicates snapshots, never a request to a player."""
    from beatneat.application.plex_plays import library_key_of, track_play_counts
    from beatneat.db.plex_plays import PlexPlaysStore, PlexPlaysUnreadable

    configuration = duplicate_plex_refresh.configuration_key(service._settings())
    if not configuration:
        return
    identity = PlexFactIdentity(
        record.id, record.normalized_path, record.size_bytes, record.modified_time_ns
    )
    saved = PlexFactsStore(service.paths.cache_dir).facts(configuration, [identity]).get(record.id)
    if saved:
        side.update(rating=saved.rating, plays=saved.plays, playlist_count=saved.playlist_count)
    try:
        track = PlexPlaysStore(service.paths.data_dir).track(
            configuration, library_key_of(record.normalized_path)
        )
    except PlexPlaysUnreadable:
        return
    if track and track.matched:
        own, _others = track_play_counts(track)
        side.update(rating=track.user_rating, plays=own)


def _details(service: AutomationService, path: Path, record: Record | None, side: Doc) -> None:
    frames = read_user_frames(path)
    if frames is not None:
        rating = frames.best_rating()
        side["file_rating"] = rating * 10 if rating is not None else None
        side["file_plays"] = frames.best_play_count()
    if record is not None:
        side["since"] = record.discovered_at.year
        _history(service, record, side)
    known = playlist_index_for(service.session_factory).known_playlists({path: None})
    if known.checked_ns is not None:
        side["playlists"] = [Path(name).stem for name in known.naming]
        side["incomplete"] = bool(known.unreadable or known.unclear)


def _read(
    service: AutomationService, path: Path, record: Record | None, *, details: bool
) -> tuple[Doc, bool]:
    side: Doc = dict.fromkeys(
        ("format", "lossless", "bitrate_kbps", "size_bytes", "duration_seconds")
    )
    try:
        stat = path.stat()
        side["size_bytes"] = stat.st_size
        inspection = inspect_media(path)
        technical = inspection.technical
        if inspection.status == "error" or not technical.duration_seconds:
            return side, False
        header = read_header(path)
        codec = (
            CODEC_LABELS.get(header.codec) or inspection.content_format or path.suffix[1:].upper()
        )
        side.update(
            format=codec,
            lossless=header.lossless,
            bitrate_kbps=round(technical.bitrate / 1000) if technical.bitrate else None,
            duration_seconds=technical.duration_seconds,
        )
        if details:
            side["tags"] = inspection.to_record()
    except Exception:  # A damaged container must not hide the other song.
        return side, False
    current = (
        record is not None
        and (record.size_bytes, record.modified_time_ns) == (stat.st_size, stat.st_mtime_ns)
        and record.bitrate == technical.bitrate
        and record.duration_seconds == technical.duration_seconds
        and not inspection.content_format
    )
    if details:
        # Keep the audio facts even if a local snapshot is unavailable.
        with suppress(OSError, RuntimeError, ValueError):
            _details(service, path, record if current else None, side)
    return side, current


def read_comparison(
    service: AutomationService,
    incoming: Path,
    library: Path,
    question: str,
    *,
    details: bool = False,
) -> Doc:
    """Use the verdict of inbox_run._copy_question only while both scans still agree.

    Ties, several matches and every other reason for asking have no sound mark.
    """
    keys = normalize_path(incoming), normalize_path(library)
    with service.session_factory() as session:
        records = {
            row.normalized_path: row
            for row in session.scalars(select(Record).where(Record.normalized_path.in_(keys)))
        }
    new, new_current = _read(service, incoming, records.get(keys[0]), details=details)
    old, old_current = _read(service, library, records.get(keys[1]), details=details)
    better = None
    if new_current and old_current:
        better = {"better": "incoming", "old_better": "library"}.get(question)
    return {"incoming": new, "library": old, "better": better}
