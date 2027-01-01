"""Various Artists albums Plex split under their track artists: audit and batch repair (0.7.89).

``plex.various_artists_splits.audit`` (read-only) pages through every Plex track once
(``PlexClient.list_track_membership``), maps each media part to its Library file and compares
Plex's artist with the file's tags: a file tagged as a Various Artists album's track (album
artist Various Artists in any language, or no album artist and the compilation flag set) under a
Plex artist that is not Various Artists is a *split*. The splits are reported by folder album
(``domain/various_artists_splits``) and by album title, with counts; the snapshot is kept for ten
minutes so the preview does not read the library again.

``plex.various_artists_splits.repair.preview`` selects the splits (all, the named folders, or a
pilot of whole folder albums up to ``limit`` tracks) and binds their paths and the re-sync
settings into a confirmation id; ``.repair.execute`` (an operation run that stops between
batches) re-synchronizes them batch by batch of whole folders through the existing ``plex.sync``
(``plex_various_artists_tag_authority`` enforce files them under Various Artists with the album
artist edit; the sync then merges the folder's containers, ``same_folder_split`` with the Various
Artists folder proof, and the containers the tracks left, ``various_artists_leftover``), then
checks each track again. Each track is journaled (``plex_various_artists_split_events``,
migration 0074): ``STARTED`` before its batch's sync with what Plex showed, then ``REPAIRED``,
``UNVERIFIED`` or ``FAILED``. A track no longer split when its batch starts is skipped (the run
is idempotent: a resume or a second run repairs only what is still split).
``plex.various_artists_splits.journal`` lists the runs and their tracks.

Media files are never written; Plex's album artist and album fields are changed and locked as
``plex.sync`` changes them; a Plex merge is not undone by the tool (the album merge journal keeps
every container).

0.7.90 (part A; 0.7.89's repair also regrouped hits collections by their raw, undecided
compilation tags): ``plex_various_artists_split_repair_scope`` decided_only (default) repairs only
the splits whose Various Artists album artist was decided (BeatNeat wrote it, research made the
song a Various Artists original, a reviewer verified the tags, or a convention album:
``plex_various_artists_convention_albums``). The audit reports the other splits under
``needs_research`` with their counts, units and album titles; the preview never selects them and
the repair's check calls them ``va_needs_research`` (counted, never journaled). ``all`` repairs
every split as 0.7.89 did. The scope and the convention albums are bound into the confirmation.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from beatneat.application.batch_planning import plan_digest
from beatneat.application.plex_artist_audit import read_inventory_index
from beatneat.application.plex_check import is_generic
from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.application.plex_sync_reply import sync_reply
from beatneat.application.various_artists_decisions import (
    NEEDS_RESEARCH_NOTE,
    convention_albums,
)
from beatneat.automation.batch_failures import BatchFailures, policy_settings, unsafe
from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.automation.plex_check_operations import (
    MAX_COMPILATION_READS,
    PlexCheckOperations,
    compilation_flags,
)
from beatneat.db.plex_repair_journal import (
    VA_SPLIT_SPEC,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.db.repositories import normalize_path
from beatneat.domain.various_artists import (
    is_various_artists_name,
    plex_artist_is_various,
)
from beatneat.domain.various_artists_splits import (
    SplitFact,
    SplitUnit,
    album_summary,
    counts,
    group_splits,
    research_counts,
    select_units,
    unit_key,
)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

AUDIT_OPERATION: Final = "plex.various_artists_splits.audit"
PREVIEW_OPERATION: Final = "plex.various_artists_splits.repair.preview"
EXECUTE_OPERATION: Final = "plex.various_artists_splits.repair.execute"
JOURNAL_OPERATION: Final = "plex.various_artists_splits.journal"
MAX_AUDIT_LIMIT: Final = 5_000
SNAPSHOT_SECONDS: Final = 600.0
REPORT_CHUNK: Final = 500
NOTE: Final = (
    "The repair runs a Plex sync for batches of whole folders. When Plex check: Various "
    "Artists albums enforces the album tag, it locks the album artist to Various Artists. "
    "It merges only the containers proven to belong together and the empty containers "
    "their tracks left. The repair is journaled and verified. Media files remain as they "
    "are. Plex merges need manual reversal."
)
AUTHORITY_REFUSAL: Final = (
    "Plex check: Various Artists albums allows filing tracks under their track artists, "
    "so a repair would split them again. In Settings > Plex and media servers > Plex "
    "check, choose to enforce the Various Artists album tag first."
)

_SNAPSHOTS: dict[str, tuple[float, _Snapshot]] = {}
_SNAPSHOTS_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class _Snapshot:
    units: tuple[SplitUnit, ...]
    counts: dict[str, int]
    albums: dict[str, dict[str, Any]]
    errors: tuple[str, ...]
    authority: str
    taken_at: str
    # 0.7.90 (part A): the undecided splits (decided_only scope) and the scope.
    research_units: tuple[SplitUnit, ...] = ()
    scope: str = "all"


def _cancelled(is_cancelled: Callable[[], bool] | None) -> bool:
    return is_cancelled is not None and bool(is_cancelled())


def _absolute(path: Path | str) -> Path:
    return Path(path).expanduser().absolute()


def clear_snapshots() -> None:
    """Forget every audit snapshot (tests; a setting change)."""

    with _SNAPSHOTS_LOCK:
        _SNAPSHOTS.clear()


class PlexVariousArtistsSplitOperations:
    """The Various Artists split audit, its batch repair and its journal."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, VA_SPLIT_SPEC)

    # -- the audit ------------------------------------------------------------------------------

    def _snapshot_key(self, library_key: str, authority: str) -> str:
        settings = self._service._settings()
        return "|".join(
            (
                str(self._service.paths.database_path).casefold(),
                library_key,
                authority,
                # 0.7.90 (part A): the scope decides which splits are repairable.
                settings.plex_various_artists_split_repair_scope,
                settings.plex_various_artists_convention_albums.casefold(),
            )
        )

    def _read(
        self,
        *,
        compilation_reads: int,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int | None, str], None] | None,
    ) -> _Snapshot | None:
        settings, client, mapper = self._service._configured_plex(validate_connection=True)
        user_settings = self._service._settings()
        authority = user_settings.plex_various_artists_tag_authority
        scope = user_settings.plex_various_artists_split_repair_scope
        library_key = str(settings.plex_library_key or "")
        errors: list[str] = []
        try:
            artists = {
                artist.rating_key: artist
                for artist in client.list_artists(library_key, is_cancelled=is_cancelled)
            }
            membership = client.list_track_membership(
                library_key, is_cancelled=is_cancelled, progress=progress
            )
        except PlexIntegrationError as exc:
            raise ValueError(f"Plex did not return the catalog: {exc}") from exc
        if _cancelled(is_cancelled):
            return None
        index = read_inventory_index(
            self._service.session_factory,
            va_authority=authority,
            va_scope=scope,
            convention_albums=convention_albums(
                user_settings.plex_various_artists_convention_albums
            ),
        )
        to_local = getattr(mapper, "to_windows", None)
        tally = {
            "plex_tracks": len(membership),
            "parts": 0,
            "unmapped": 0,
            "not_in_inventory": 0,
            "in_inventory": 0,
            "va_tagged": 0,
            "va_tagged_under_various_artists": 0,
            # 0.7.90 (part A): Various Artists-tagged tracks nobody decided (decided_only).
            "va_tagged_undecided": 0,
        }
        splits: list[SplitFact] = []
        filed: list[SplitFact] = []
        research: list[SplitFact] = []
        flag_candidates: list[tuple[Any, Any, str, bool]] = []
        for track in membership:
            artist = artists.get(str(track.artist_rating_key))
            under = plex_artist_is_various(
                None if artist is None else artist.title, None if artist is None else artist.guid
            )
            for part in track.file_paths:
                tally["parts"] += 1
                local = None if to_local is None else to_local(part)
                if local is None:
                    tally["unmapped"] += 1
                    continue
                row = index.get(local)
                if row is None:
                    tally["not_in_inventory"] += 1
                    continue
                tally["in_inventory"] += 1
                if not row.album_artist:
                    flag_candidates.append((track, row, str(local), under))
                    continue
                if not is_various_artists_name(row.album_artist):
                    continue
                fact = self._fact(track, row, str(local), artist, under, compilation=None)
                tally["va_tagged"] += 1
                if not fact.decided:
                    tally["va_tagged_undecided"] += 1
                if under:
                    tally["va_tagged_under_various_artists"] += 1
                    filed.append(fact)
                elif fact.decided:
                    splits.append(fact)
                else:
                    research.append(fact)
        # Files without an album-artist tag: their compilation flag decides (bounded reads; only
        # those under another artist can be splits, those under Various Artists are counted).
        wanted = [local for _t, _r, local, under in flag_candidates if not under]
        flags, unread = compilation_flags(
            wanted, limit=max(0, int(compilation_reads)), is_cancelled=is_cancelled
        )
        for track, row, local, under in flag_candidates:
            if under:
                continue
            flag = flags.get(normalize_path(Path(local)))
            if not flag:
                continue
            artist = artists.get(str(track.artist_rating_key))
            tally["va_tagged"] += 1
            fact = self._fact(track, row, local, artist, under, compilation=True)
            if fact.decided:
                splits.append(fact)
            else:
                tally["va_tagged_undecided"] += 1
                research.append(fact)
        units = group_splits(splits, filed)
        research_units = group_splits(research, filed)
        album_keys = sorted(
            {key for unit in units for key in (*unit.plex_album_keys(), *unit.various_album_keys())}
        )
        albums: dict[str, dict[str, Any]] = {}
        if album_keys and not _cancelled(is_cancelled):
            try:
                for album in client.read_albums(album_keys):
                    albums[album.rating_key] = {
                        "title": album.title,
                        "artist": album.artist_title,
                        "guid": album.guid,
                    }
            except (PlexIntegrationError, ValueError) as exc:
                errors.append(f"album read: {exc}")
        tally.update(counts(units))
        tally.update(research_counts(research_units))
        tally["compilation_flags_read"] = len(flags)
        tally["compilation_flags_unread"] = unread
        snapshot = _Snapshot(
            units=tuple(units),
            counts=tally,
            albums=albums,
            errors=tuple(errors),
            authority=authority,
            taken_at=datetime.now(UTC).isoformat(),
            research_units=tuple(research_units),
            scope=scope,
        )
        with _SNAPSHOTS_LOCK:
            _SNAPSHOTS[self._snapshot_key(library_key, authority)] = (time.monotonic(), snapshot)
        return snapshot

    @staticmethod
    def _fact(
        track: Any, row: Any, local: str, artist: Any, under: bool, *, compilation: bool | None
    ) -> SplitFact:
        return SplitFact(
            path=str(row.path),
            folder=str(Path(str(row.path)).parent),
            album=row.album,
            album_artist=row.album_artist,
            artist=row.artist,
            track_rating_key=str(track.rating_key),
            album_rating_key=None
            if track.album_rating_key is None
            else str(track.album_rating_key),
            artist_rating_key=None
            if track.artist_rating_key is None
            else str(track.artist_rating_key),
            plex_artist=None if artist is None else artist.title,
            under_various_artists=under,
            compilation=compilation,
            various_original=bool(row.various_original),
            decided=bool(getattr(row, "va_decided", True)),
        )

    def _snapshot(
        self,
        *,
        refresh: bool,
        compilation_reads: int,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int | None, str], None] | None,
    ) -> tuple[_Snapshot | None, float]:
        settings = self._service._settings()
        key = self._snapshot_key(
            str(settings.plex_library_key or ""), settings.plex_various_artists_tag_authority
        )
        if not refresh:
            with _SNAPSHOTS_LOCK:
                cached = _SNAPSHOTS.get(key)
            if cached is not None and time.monotonic() - cached[0] <= SNAPSHOT_SECONDS:
                return cached[1], round(time.monotonic() - cached[0], 1)
        snapshot = self._read(
            compilation_reads=compilation_reads, is_cancelled=is_cancelled, progress=progress
        )
        return snapshot, 0.0

    def audit(
        self,
        *,
        limit: int = 200,
        offset: int = 0,
        album_limit: int = 200,
        folders: Sequence[str] | None = None,
        refresh: bool = True,
        compilation_reads: int = MAX_COMPILATION_READS,
        report: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int | None, str], None] | None = None,
    ) -> dict[str, Any]:
        """Every Plex track once against the Library's tags (read-only); see the module."""

        if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_AUDIT_LIMIT:
            raise ValueError(f"limit is 1-{MAX_AUDIT_LIMIT:,}.")
        if isinstance(offset, bool) or int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        if isinstance(album_limit, bool) or not 0 <= int(album_limit) <= 5_000:
            raise ValueError("album_limit is 0-5,000.")
        if isinstance(compilation_reads, bool) or not 0 <= int(compilation_reads) <= 100_000:
            raise ValueError("compilation_reads is 0-100,000.")
        started = time.monotonic()
        snapshot, age = self._snapshot(
            refresh=refresh,
            compilation_reads=int(compilation_reads),
            is_cancelled=is_cancelled,
            progress=progress,
        )
        if snapshot is None:
            return {"cancelled": True, "read_only": True, "items": [], "count": 0}
        units = self._filtered(snapshot.units, folders)
        listed = units[int(offset) : int(offset) + int(limit)]
        research_units = self._filtered(snapshot.research_units, folders)
        document: dict[str, Any] = {
            "read_only": True,
            "cancelled": False,
            "authority": snapshot.authority,
            # 0.7.90 (part A): which splits are repairable (decided_only or all).
            "scope": snapshot.scope,
            "needs_research": {
                "counts": research_counts(research_units),
                "unit_count": len(research_units),
                "items": [
                    unit.document(snapshot.albums) for unit in research_units[: int(album_limit)]
                ],
                "albums": album_summary(research_units, snapshot.albums)[: int(album_limit)],
                "note": NEEDS_RESEARCH_NOTE,
                "next_step": (
                    {
                        "operation": "library.deep_research",
                        "paths": [path for unit in research_units[:20] for path in unit.paths],
                    }
                    if research_units
                    else None
                ),
            },
            "taken_at": snapshot.taken_at,
            "snapshot_age_seconds": age,
            "counts": dict(snapshot.counts),
            "folders_requested": None if folders is None else list(folders),
            "unit_count": len(units),
            "items": [unit.document(snapshot.albums) for unit in listed],
            "count": len(listed),
            "offset": int(offset),
            "limit": int(limit),
            "truncated": int(offset) + int(limit) < len(units),
            "paths": [path for unit in listed for path in unit.paths],
            "albums": album_summary(units, snapshot.albums)[: int(album_limit)],
            "errors": list(snapshot.errors),
            "status_message": (
                "A Various Artists album filed under the track artist: the files' album artist "
                "is Various Artists (or the compilation flag is set), but Plex files each track "
                "under its own artist, so the album shows once per artist."
            ),
            "next_step": (
                f"{PREVIEW_OPERATION} with limit (a pilot of whole folder albums), then "
                f"{EXECUTE_OPERATION} with its paths and confirmation_id; then the rest."
                if units
                else None
            ),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        if snapshot.authority != "enforce":
            document["attention"] = AUTHORITY_REFUSAL
        if report:
            document["report"] = self._write_report(units, snapshot)
        return document

    @staticmethod
    def _filtered(units: Sequence[SplitUnit], folders: Sequence[str] | None) -> list[SplitUnit]:
        if folders is None:
            return list(units)
        if not folders:
            raise ValueError("Choose at least one folder.")
        wanted = {str(_absolute(folder)).casefold() for folder in folders}
        return [unit for unit in units if unit.folder.casefold() in wanted]

    def _write_report(self, units: Sequence[SplitUnit], snapshot: _Snapshot) -> dict[str, Any]:
        directory = self._service.paths.data_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"plex-various-artists-splits-{stamp}-{uuid4().hex[:8]}.jsonl"
        written = 0
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(
                json.dumps({"kind": "header", "authority": snapshot.authority}, ensure_ascii=False)
                + "\n"
            )
            for unit in units:
                document = unit.document(snapshot.albums)
                document["paths"] = unit.paths
                stream.write(json.dumps({"kind": "unit", **document}, ensure_ascii=False) + "\n")
                written += 1
            # 0.7.90 (part A): the undecided splits, for research.
            for unit in snapshot.research_units:
                document = unit.document(snapshot.albums)
                document["paths"] = unit.paths
                stream.write(
                    json.dumps({"kind": "needs_research", **document}, ensure_ascii=False) + "\n"
                )
            stream.write(
                json.dumps(
                    {"kind": "summary", "units_written": written, "counts": snapshot.counts},
                    ensure_ascii=False,
                )
                + "\n"
            )
        return {"path": str(path), "format": "jsonl", "units_written": written}

    # -- the repair -----------------------------------------------------------------------------

    def _settings_document(self) -> dict[str, Any]:
        settings = self._service._settings()
        return {
            "plex_check_resync_batch_size": settings.plex_check_resync_batch_size,
            "plex_check_resync_pause_seconds": settings.plex_check_resync_pause_seconds,
            **policy_settings(settings),
            "plex_various_artists_tag_authority": settings.plex_various_artists_tag_authority,
            "plex_merge_sync_album_splits": settings.plex_merge_sync_album_splits,
            # 0.7.90 (part A): which splits the repair may touch.
            "plex_various_artists_split_repair_scope": (
                settings.plex_various_artists_split_repair_scope
            ),
            "plex_various_artists_convention_albums": (
                settings.plex_various_artists_convention_albums
            ),
        }

    def _authority(self, paths: Sequence[str]) -> dict[str, Any]:
        return {
            "operation": "plex.various_artists_splits.repair",
            "paths": sorted(dict.fromkeys(str(path) for path in paths), key=str.casefold),
            "settings": self._settings_document(),
        }

    def preview(
        self,
        *,
        folders: Sequence[str] | None = None,
        limit: int | None = None,
        refresh: bool = False,
        compilation_reads: int = MAX_COMPILATION_READS,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int | None, str], None] | None = None,
    ) -> dict[str, Any]:
        """Select the splits to repair and bind them (read-only); see the module."""

        settings = self._service._settings()
        if settings.plex_various_artists_tag_authority != "enforce":
            raise ValueError(AUTHORITY_REFUSAL)
        if limit is not None and (isinstance(limit, bool) or int(limit) < 1):
            raise ValueError("Choose at least one song.")
        snapshot, age = self._snapshot(
            refresh=refresh,
            compilation_reads=int(compilation_reads),
            is_cancelled=is_cancelled,
            progress=progress,
        )
        if snapshot is None:
            return {"cancelled": True, "read_only": True}
        units = self._filtered(snapshot.units, folders)
        chosen = select_units(units, None if limit is None else int(limit))
        paths = [path for unit in chosen for path in unit.paths]
        batches, pauses = BatchFailures(settings, len(paths), "va_repair").plex_steps(
            PlexCheckOperations.folder_batches(paths, settings.plex_check_resync_batch_size)
        )
        authority = self._authority(paths)
        confirmation = plan_digest(authority) if paths else None
        pause = settings.plex_check_resync_pause_seconds
        return {
            "read_only": True,
            "confirmation_id": confirmation,
            "preview_id": confirmation,
            "authority": snapshot.authority,
            "taken_at": snapshot.taken_at,
            "snapshot_age_seconds": age,
            "paths": paths,
            "path_count": len(paths),
            "folders": [unit.document(snapshot.albums) for unit in chosen],
            "folder_count": len(chosen),
            "not_selected_folder_count": len(units) - len(chosen),
            "not_selected_track_count": sum(unit.track_count for unit in units)
            - sum(unit.track_count for unit in chosen),
            "batches": [
                {
                    "index": position,
                    "path_count": len(batch),
                    "folders": sorted({str(Path(path).parent) for path in batch}, key=str.casefold),
                }
                for position, batch in enumerate(batches)
            ],
            "batch_count": len(batches),
            "pause_seconds": pause,
            "estimated_pause_seconds": pause * len(pauses),
            "settings": authority["settings"],
            "audit_counts": dict(snapshot.counts),
            # 0.7.90 (part A): never selected; research them first.
            "needs_research_track_count": sum(
                unit.track_count for unit in self._filtered(snapshot.research_units, folders)
            ),
            "note": NOTE,
            "next_step": (
                f"{EXECUTE_OPERATION} with paths = this paths and this confirmation_id (an "
                "operation run stops between batches)."
                if paths
                else None
            ),
        }

    def execute(
        self,
        paths: Sequence[Path | str],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> dict[str, Any]:
        """Repair the confirmed splits batch by batch, journaled; see the module."""

        settings = self._service._settings()
        if settings.plex_various_artists_tag_authority != "enforce":
            raise ValueError(AUTHORITY_REFUSAL)
        names = [str(_absolute(path)) for path in paths]
        if not names:
            raise ValueError("Nothing to repair; preview again.")
        if plan_digest(self._authority(names)) != confirmation_id:
            raise ValueError(
                "The tracks or the re-sync settings changed since the preview; nothing was "
                "repaired. Preview again."
            )
        started = time.monotonic()
        run_id = uuid4().hex
        journal = self._journal()
        check = self._service._plex_check()
        batches = PlexCheckOperations.folder_batches(names, settings.plex_check_resync_batch_size)
        pause_seconds = float(settings.plex_check_resync_pause_seconds)
        report = BatchFailures(settings, sum(map(len, batches)), "va_repair")
        batches, pauses = report.plex_steps(batches)
        if report.start:
            batches = batches[report.start :]
            pauses = {pos - report.start for pos in pauses if pos > report.start}
        tally = {
            "repaired": 0,
            "unverified": 0,
            "failed": 0,
            "already_under_various_artists": 0,
            "not_split_now": 0,
            "not_in_plex": 0,
            # 0.7.90 (part A): undecided Various Artists tags, left for research.
            "needs_research": 0,
        }
        outcomes: list[dict[str, Any]] = []
        remaining: list[dict[str, Any]] = []
        stopped: str | None = None
        done = 0
        for position, batch in enumerate(batches):
            if _cancelled(is_cancelled):
                stopped = "cancelled"
                break
            if position in pauses and pause_seconds > 0:
                deadline = time.monotonic() + pause_seconds
                while time.monotonic() < deadline and not _cancelled(is_cancelled):
                    sleep(min(0.5, max(0.0, deadline - time.monotonic())))
                if _cancelled(is_cancelled):
                    stopped = "cancelled"
                    break
            try:
                outcome = self._repair_batch(
                    position,
                    batch,
                    run_id=run_id,
                    journal=journal,
                    check=check,
                    tally=tally,
                    is_cancelled=is_cancelled,
                )
            finally:
                # 0.9.9: the batch moved tracks into other albums and removed emptied ones.
                invalidate_album_catalog_cache()
            outcomes.append(outcome)
            if outcome["status"] in {"failed", "cancelled", "partial"}:
                remaining.append(
                    {"index": position, "paths": outcome.pop("remaining_paths", batch)}
                )
            done += len(batch)
            if progress is not None:
                progress(
                    done, len(names), f"Various Artists repair batch {position + 1}/{len(batches)}"
                )
            if outcome.get("status") == "cancelled":
                stopped = "cancelled"
                break
            split = int(outcome.get("split_count", len(batch)))
            report.record(skipped=True, count=len(batch) - split)
            errors = split - int(outcome.get("repaired_count") or 0)
            if outcome.get("status") == "failed":
                errors = split
            if errors:
                report.record(outcome, count=errors, batch=outcome.get("status") == "failed")
            report.record(count=split - errors)
            if report.reason:
                stopped = report.reason
                break
        failed_batches = sum(outcome.get("status") == "failed" for outcome in outcomes)
        status = (
            "cancelled"
            if stopped == "cancelled"
            else "failed"
            if failed_batches and failed_batches == len(outcomes)
            else "partial"
            if failed_batches or stopped or tally["unverified"] or tally["failed"]
            else "completed"
        )
        return {
            **report.document(status, stopped),
            "run_id": run_id,
            "operation_id": run_id,
            "confirmation_id": confirmation_id,
            "counts": tally,
            "batches": outcomes,
            "batch_count": len(batches),
            "batches_run": len(outcomes),
            "remaining_batches": remaining
            + [
                {"index": index, "paths": batches[index]}
                for index in range(len(outcomes), len(batches))
            ],
            "journal": {"operation": JOURNAL_OPERATION, "arguments": {"run_id": run_id}},
            "note": NOTE,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def _repair_batch(
        self,
        position: int,
        batch: Sequence[str],
        *,
        run_id: str,
        journal: RepairJournal,
        check: PlexCheckOperations,
        tally: dict[str, int],
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[str, Any]:
        outcome: dict[str, Any] = {"index": position, "path_count": len(batch)}
        try:
            before = check.check(
                [Path(path) for path in batch], verify_artwork=False, is_cancelled=is_cancelled
            )
        except Exception as exc:  # recorded per batch; the policy decides whether to go on
            outcome.update(status="failed", message=f"check: {str(exc) or type(exc).__name__}")
            if reason := unsafe(exc):
                outcome["code"] = reason
            return outcome
        if before.get("cancelled"):
            outcome["status"] = "cancelled"
            return outcome
        items = cast(list[dict[str, Any]], before.get("items") or [])
        split_items = [
            item for item in items if item.get("status") == "va_split" and item.get("path")
        ]
        for item in items:
            if item.get("status") == "va_split":
                continue
            plex = cast(dict[str, Any], item.get("plex") or {})
            if item.get("status") in {"not_in_plex", "not_in_inventory"}:
                tally["not_in_plex"] += 1
            elif item.get("status") == "va_needs_research":
                tally["needs_research"] += 1
            elif is_generic(plex.get("album_artist")):
                tally["already_under_various_artists"] += 1
            else:
                tally["not_split_now"] += 1
        outcome["split_count"] = len(split_items)
        if not split_items:
            outcome["status"] = "nothing_to_repair"
            return outcome
        entries = {str(item["path"]): uuid4().hex for item in split_items}
        journal.append_many(
            [
                NewJournalEvent(
                    entry_id=entries[str(item["path"])],
                    event_type="STARTED",
                    run_id=run_id,
                    scope=str(item["path"]),
                    message=(
                        f"Filed under {_plex_of(item).get('album_artist')} in Plex; "
                        "re-synchronizing under Various Artists."
                    ),
                    details={
                        "rating_key": item.get("rating_key"),
                        "plex": item.get("plex"),
                        "album": item.get("album"),
                        "tags": item.get("tags"),
                        "batch": position,
                    },
                )
                for item in split_items
            ]
        )
        split_paths = [Path(str(item["path"])) for item in split_items]
        try:
            preview = self._service.preview_plex_sync(split_paths, is_cancelled=is_cancelled)
            if preview.get("cancelled") is True:
                raise RuntimeError("cancelled before the batch's sync")
            # The repair changes the album identity only (and the track artist Plex shows,
            # which a reparented track can lose); titles, dates and covers stay as they are.
            executed = self._service.execute_plex_sync(
                split_paths,
                confirmation_id=str(preview["confirmation_id"]),
                allowed_fields={"artist", "album_artist", "album"},
                is_cancelled=is_cancelled,
            )
        except Exception as exc:  # every started track of the batch is FAILED, then the policy
            message = str(exc) or type(exc).__name__
            journal.append_many(
                [
                    NewJournalEvent(
                        entry_id=entries[str(path)],
                        event_type="FAILED",
                        run_id=run_id,
                        scope=str(path),
                        message=f"The batch's Plex sync failed: {message}",
                        details={"error": message},
                    )
                    for path in split_paths
                ]
            )
            tally["failed"] += len(split_paths)
            outcome.update(status="failed", message=message)
            if reason := unsafe(exc):
                outcome["code"] = reason
            return outcome
        if reason := unsafe(executed.get("failed_items")):
            outcome["code"] = reason
        outcome["sync"] = {
            key: executed.get(key)
            for key in (
                "operation_id",
                "status",
                "metadata_update_count",
                "album_container_merge_count",
                "album_consolidation_verified_count",
                "album_consolidation_remaining_count",
                "held_split_albums",
                "failed_count",
                "elapsed_seconds",
            )
            if key in executed
        }
        leftovers = executed.get("various_artists_leftovers")
        if isinstance(leftovers, dict):
            outcome["sync"]["leftover_merged_count"] = sum(
                1
                for merged in cast(list[dict[str, Any]], leftovers.get("merged") or [])
                if merged.get("outcome") == "verified"
            )
            outcome["sync"]["leftover_gone_count"] = len(leftovers.get("gone") or [])
            outcome["sync"]["leftover_kept_count"] = len(leftovers.get("kept") or [])
        try:
            after = check.check(split_paths, verify_artwork=False, is_cancelled=is_cancelled)
            after_items = {
                normalize_path(Path(str(item.get("path") or item.get("requested_path")))): item
                for item in cast(list[dict[str, Any]], after.get("items") or [])
            }
        except Exception as exc:  # the sync stands; only its check did not run
            after_items = {}
            outcome["verification_error"] = str(exc) or type(exc).__name__
        reply = sync_reply(split_paths, executed)
        events: list[NewJournalEvent] = []
        retry: list[str] = []
        repaired = unverified = 0
        for path in split_paths:
            item = after_items.get(normalize_path(path)) or {}
            plex = cast(dict[str, Any], item.get("plex") or {})
            fixed = item.get("status") not in {None, "va_split", "not_in_plex"} and is_generic(
                plex.get("album_artist")
            )
            details = {
                "status_after": item.get("status"),
                "rating_key": item.get("rating_key"),
                "plex": plex,
                "album": item.get("album"),
                "sync_operation_id": executed.get("operation_id"),
            }
            if path in reply.failed:
                from beatneat.ui.messages_tools_plex import PLEX_SYNC_DONE_FAILED

                retry.append(str(path))
                events.append(
                    NewJournalEvent(
                        entry_id=entries[str(path)],
                        event_type="FAILED",
                        run_id=run_id,
                        scope=str(path),
                        message=PLEX_SYNC_DONE_FAILED(n=1),
                        details=details,
                    )
                )
            elif fixed and path not in reply.unconfirmed:
                repaired += 1
                events.append(
                    NewJournalEvent(
                        entry_id=entries[str(path)],
                        event_type="REPAIRED",
                        run_id=run_id,
                        scope=str(path),
                        message=(
                            f"Under {plex.get('album_artist')} in album "
                            f"{plex.get('album_rating_key')}."
                        ),
                        details=details,
                    )
                )
            else:
                unverified += 1
                retry.append(str(path))
                events.append(
                    NewJournalEvent(
                        entry_id=entries[str(path)],
                        event_type="UNVERIFIED",
                        run_id=run_id,
                        scope=str(path),
                        message=(
                            f"After the sync the check reports {item.get('status') or 'nothing'}; "
                            "the track is not proven under Various Artists."
                        ),
                        details=details,
                    )
                )
        journal.append_many(events)
        tally["repaired"] += repaired
        tally["unverified"] += unverified
        tally["failed"] += len(reply.failed)
        outcome.update(
            status="failed"
            if len(reply.failed) == len(split_paths)
            else "partial"
            if retry
            else "completed",
            remaining_paths=retry,
            repaired_count=repaired,
            unverified_count=unverified,
        )
        return outcome

    # -- the journal ----------------------------------------------------------------------------

    def journal(
        self,
        *,
        run_id: str | None = None,
        states: Sequence[str] | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """The repair runs and their tracks (read-only)."""

        if run_id is not None:
            validate_hex_id(run_id, "run_id")
        store = self._journal()
        entries = store.list_recent(limit=int(limit), run_id=run_id, states=states)
        return {
            "read_only": True,
            "runs": store.runs(limit=50) if run_id is None else [],
            "entries": [entry.document() for entry in entries],
            "count": len(entries),
            "run_id": run_id,
            "states": None if states is None else list(states),
        }


def _plex_of(item: Mapping[str, Any]) -> dict[str, Any]:
    plex = item.get("plex")
    return plex if isinstance(plex, dict) else {}


def unit_of(path: str, album: str | None) -> str:
    """The unit key of one file (tests and the desktop)."""

    return unit_key(str(Path(path).parent), album)


__all__ = [
    "AUDIT_OPERATION",
    "AUTHORITY_REFUSAL",
    "EXECUTE_OPERATION",
    "JOURNAL_OPERATION",
    "PREVIEW_OPERATION",
    "PlexVariousArtistsSplitOperations",
    "clear_snapshots",
    "unit_of",
]
