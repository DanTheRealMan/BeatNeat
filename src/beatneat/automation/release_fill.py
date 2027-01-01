"""Finished-song previews use the Tag editor's exact, paged confirmation store."""

from __future__ import annotations

import errno
import io
import os
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path, PureWindowsPath
from typing import Any, Final, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from beatneat.application import release_fill
from beatneat.application.apply_failure_text import SOURCE_CHANGED, failure_kind
from beatneat.application.backup_policy import (
    full_backups_are_on,
    is_still_there,
    release_after_write,
    requires_review_backup,
)
from beatneat.application.classical_credits import credit_preview
from beatneat.application.conductor import conductor_preview
from beatneat.application.failure_detail import detail_of
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.filesystem_safety import file_in_use, wait_for_tag_access
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
    _assert_no_reparse_components,
    capture_source_identity,
    checked_source_status,
    receipt_from_event,
    song_access_issue,
)
from beatneat.application.mutation_plan import (
    MutationManifest,
    SourceIdentity,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    keep_artist_list_version,
    serialize_mutation_manifest,
)
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.recovery_capacity import RecoveryCapacityError
from beatneat.application.recovery_reservation import BatchReservation
from beatneat.application.review_tag_history import remember
from beatneat.application.song_artists import song_artist_preview
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.automation import tag_editor_batches as batches
from beatneat.automation.tag_editor import (
    _EMPTY_VALUES,
    TagTrackReference,
    _already_confirmed,
    _journal_label,
    _require_context,
    _require_current_source,
    _require_record,
    _require_write_ready,
    _root,
    _Write,
    refusal_row,
)
from beatneat.config import UserSettings
from beatneat.db.bulk_write_runs import FILL_RETAINED, BulkWriteRuns
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.inventory_scope import scope_expressions
from beatneat.db.models import FileTransactionEventModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, ProviderCacheRepository, RootRepository
from beatneat.domain.classical_credits import CreditPlan
from beatneat.domain.conductor import ConductorPlan
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot

PREVIEW: Final = "library.tags.release.preview"


class ReleasePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tracks: tuple[TagTrackReference, ...] | None = Field(
        default=None, min_length=1, max_length=batches.MAX_BATCH_TRACKS
    )
    whole_library: bool = Field(default=False, strict=True)
    navidrome_write_now: bool = Field(default=False, strict=True)
    conductor_only_manual: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def _scope(self) -> Self:
        if self.whole_library == bool(self.tracks):
            raise ValueError("Choose selected songs or the whole Library.")
        if self.tracks and len({row.inventory_id for row in self.tracks}) != len(self.tracks):
            raise ValueError("Choose each track only once before previewing edits.")
        return self


def arguments_for_submit(
    sessions: SessionFactory, settings: UserSettings, values: Mapping[str, Any]
) -> dict[str, Any]:
    """Freeze only Library IDs and paths, never accepting a caller's patch or saved plan."""
    request = ReleasePreviewRequest.model_validate(values)
    choice = release_fill.options(settings)
    credits = any(choice.get(role) for role in ("conductor", "orchestra", "soloists"))
    if request.conductor_only_manual and not credits:
        raise ValueError(
            "Turn on Fill missing conductor, orchestra or soloists to choose only your approvals."
        )
    selection = uuid4().hex
    now = datetime.now(UTC)
    expires = now + timedelta(days=settings.operation_run_retention_days)
    count = 0
    with sessions.begin() as session:
        cache = ProviderCacheRepository(session)
        if request.tracks:
            tracks = ((item.inventory_id, item.path) for item in request.tracks)
        else:
            roots = tuple(
                ScanRoot(item.path, recursive=item.recursive)
                for item in RootRepository(session).list_roots()
            )
            scope = InventoryFilter(
                scope_required=True, scope_roots=roots, include_unavailable=False
            )
            model = InventoryRecordModel
            rows = session.execute(
                select(model.id, model.path)
                .where(*scope_expressions(scope))
                .order_by(model.id)
                .execution_options(yield_per=batches.CHUNK_TRACKS)
            )
            tracks = ((item.id, item.path) for item in rows)
        for index, group in enumerate(batched(tracks, batches.CHUNK_TRACKS)):
            count += len(group)
            cache.upsert(
                provider=batches._PROVIDER,
                key=f"selection:{selection}:{index}",
                payload={"tracks": [list(item) for item in group]},
                retrieved_at=now,
                expires_at=expires,
            )
    if not count:
        raise ValueError("There are no songs in the selected Library folders.")
    return {
        "_tag_selection": {"id": selection, "count": count},
        "_release_options": choice,
        **({"conductor_only_manual": request.conductor_only_manual} if credits else {}),
        "whole_library": request.whole_library,
        "navidrome_write_now": request.navidrome_write_now,
    }


def _require_readable_song(path: Path, *, replacing: bool = False) -> os.stat_result:
    """Explain an offline file before the planner, keeping link and type refusals intact."""
    try:
        checked_source_status(path)
        wait_for_tag_access(path, replacing=replacing)
        seen = checked_source_status(path)
        # Native tag readers can treat an exclusive lock as an unsupported format.
        if file_in_use(path):
            raise ValueError(f"{path.name} is open in another program.")
        return seen
    except MetadataMutationError as error:
        if not isinstance(error.__cause__, OSError):
            raise
        raise ValueError("The file can't be read now.") from error
    except OSError as error:
        raise ValueError("The file can't be read now.") from error


@dataclass(slots=True)
class PreviewRoom:
    """Only the originals that will coexist count against the effective limits."""

    files: int | None
    size: int | None
    planned: int = 0
    limit: str = ""

    def take(self, size: int) -> bool:
        if self.size is not None and size > self.size:
            if not self.planned:
                raise ValueError("The first original exceeds the recovery folder's size limit.")
            self.limit = "recovery_max_bytes"
            return False
        self.planned += 1
        if self.size is not None:
            self.size -= size
            if not self.size:
                self.limit = "recovery_max_bytes"
        if self.files is not None:
            self.files -= 1
            if not self.files:
                self.limit = "recovery_max_file_count"
        return True

    def reuse(self, payload: Mapping[str, Any], count: int) -> bool:
        """Replan a clipped chunk or one that no longer fits after a pause."""
        if sum(len(payload[k]) for k in ("writes", "left_out", "unchanged")) != count:
            return False
        check = replace(self)
        for item in payload["writes"]:
            if check.limit or not check.take(int(item["size_bytes"])):
                return False
        self.files, self.size = check.files, check.size
        self.planned, self.limit = check.planned, check.limit
        return True


def preview_room(batch: batches.TagEditorBatches, settings: UserSettings) -> PreviewRoom:
    backup = settings_backup_root(settings)
    if backup is None:
        raise ValueError("Choose a recovery folder in Settings before filling tags.")
    try:
        capacity = batch.service._recovery_capacity(
            backup, planned_file_count=1, planned_bytes=0, reserve=False
        )
        batch.service._require_recovery_capacity(capacity)
    except (OSError, RecoveryCapacityError) as error:
        raise ValueError("Check the recovery folder before previewing these songs.") from error
    mode = settings.recovery_limit_mode
    if not release_fill.options(settings)["retained"]:
        return PreviewRoom(None, None)
    return PreviewRoom(
        capacity.maximum_file_count - capacity.current_file_count
        if mode in ("file_count", "both") and capacity.maximum_file_count is not None
        else None,
        capacity.maximum_bytes - capacity.current_bytes
        if mode in ("disk_space", "both") and capacity.maximum_bytes is not None
        else None,
    )


def _version_change(manifest: MutationManifest) -> list[dict[str, Any]]:
    """The tag version is its own line and its own total, apart from the added list."""
    plan = manifest.managed_values.song_artists
    change = plan.changes().get("tag_version") if plan else None
    if change is None:
        return []
    return [
        {
            "field": "tag_version",
            "before": change["current"] or [],
            "after": change["planned"] or [],
        }
    ]


def plan_chunk(
    sessions: SessionFactory,
    tracks: Sequence[TagTrackReference],
    settings: UserSettings,
    room: PreviewRoom | None = None,
    *,
    only_manual: bool = False,
) -> dict[str, Any]:
    """Recheck the source on both sides of the native readers before showing a change."""
    writes: list[dict[str, Any]] = []
    left: list[dict[str, Any]] = []
    unchanged: list[dict[str, Any]] = []
    backup = settings_backup_root(settings)
    with sessions() as session:
        records = InventoryRepository(session).get_by_ids([item.inventory_id for item in tracks])
        roots = RootRepository(session).list_roots()
        album_changes: set[int] = set()
        exact_values: set[int] = set()
        decisions = release_fill.decisions(
            session,
            records,
            album_changes=album_changes,
            exact_values=exact_values if release_fill.credits_enabled(settings) else None,
        )
        other_fields = release_fill.other_fields_enabled(settings)
        usable: set[str] = set()
        retired: set[str] = set()
        if release_fill.credits_enabled(settings):
            from beatneat.db.conductor_research import retired_recordings

            identities = {
                recording
                for decision in decisions.values()
                if (recording := release_fill.approved_recording(decision))
            }
            usable = release_fill.usable_conductor_recordings(session, identities)
            retired = retired_recordings(session, identities - usable)
        for item in tracks:
            if room and room.limit:
                break
            row: dict[str, Any] = {"inventory_id": item.inventory_id, "path": item.path}
            try:
                record = _require_record(records.get(item.inventory_id), item.path)
                release_fill.require_no_pending_approval(record)
                root = _root(record, roots, settings)
                if item.inventory_id in album_changes:
                    notes = {"file": release_fill.ALBUM_CHANGED}
                    if settings.fill_missing_conductor:
                        conflict = ConductorPlan("conflict")
                        row["conductor"] = conductor_preview(conflict)
                        notes["conductor"] = conflict.reason
                    for role in ("orchestra", "soloists"):
                        if getattr(settings, f"fill_missing_{role}"):
                            changed = CreditPlan(role, "conflict")
                            row[role] = credit_preview(changed)
                            notes[role] = changed.reason
                    left.append(
                        {
                            **row,
                            "reason": release_fill.ALBUM_CHANGED,
                            "notes": notes,
                            "status": "changed",
                        }
                    )
                    continue
                decision = decisions.get(item.inventory_id)
                seen = None
                if decision is not None and (
                    other_fields or release_fill.approved_recording(decision) in usable
                ):
                    seen = _require_readable_song(record.path)
                    if (seen.st_size, seen.st_mtime_ns) != (
                        record.size_bytes,
                        record.modified_time_ns,
                    ):
                        raise ValueError("The song changed since scanning. Scan it again.")
                fill = (
                    release_fill.plan(
                        session,
                        settings,
                        record,
                        decision,
                        only_manual=only_manual,
                        usable_conductors=usable,
                        retired_conductors=retired,
                        exact_values=record.id in exact_values,
                    )
                    if release_fill.credits_enabled(settings)
                    else release_fill.plan(session, settings, record, decision)
                )
                row.update(notes=fill.notes, needs_research=fill.needs_research)
                if fill.song_artists:
                    row["song_artists"] = song_artist_preview(fill.song_artists)
                if fill.conductor:
                    row["conductor"] = conductor_preview(fill.conductor)
                for credit in fill.credits():
                    row[credit.role] = credit_preview(credit)
                patch = fill.patch
                if patch is None or decision is None or seen is None:
                    group = unchanged if fill.status == "unchanged" else left
                    group.append(
                        {**row, "status": fill.status, "reason": " ".join(fill.notes.values())}
                    )
                    continue
                if backup is None:
                    raise ValueError("Choose a recovery folder in Settings before filling tags.")
                # Bind the one full read to this proposal. Confirmation repeats both
                # native planning and the exact digest before claiming any song.
                if not is_still_there(record.path, seen):
                    raise ValueError("The song changed while reading the tags. Preview again.")
                identity = capture_source_identity(record.path)
                manifest = build_mutation_manifest(
                    decision_id=str(uuid4()),
                    source=identity,
                    managed_values=replace(
                        _EMPTY_VALUES,
                        title=_journal_label(record.title, "Untitled track"),
                        artist=_journal_label(record.artist, "Unknown artist"),
                        tag_patch=patch,
                        keep_artist_list_version=keep_artist_list_version(record.path, settings),
                        conductor=fill.conductor_write,
                        orchestra=fill.orchestra_write,
                        soloists=fill.soloists_write,
                        song_artists=fill.song_artists
                        if fill.song_artists and fill.song_artists.values
                        else None,
                    ),
                    library_root=root,
                    target_relative_path=PureWindowsPath(*record.path.relative_to(root).parts),
                    backup_root=backup,
                )
                _require_write_ready(manifest, {}, patch, settings)
                if (identity.size_bytes, identity.modified_time_ns) != (
                    seen.st_size,
                    seen.st_mtime_ns,
                ) or not is_still_there(record.path, seen):
                    raise ValueError("The song changed while preparing its edit. Preview again.")
                if room and not room.take(identity.size_bytes):
                    break
                writes.append(
                    {
                        **row,
                        "approval": decision.id,
                        "backup_path": str(manifest.backup_path),
                        "size_bytes": identity.size_bytes,
                        "changes": [
                            {"field": name, "before": [], "after": list(entries)}
                            for name, entries in patch.fields
                        ]
                        + _version_change(manifest),
                        "manifest": serialize_mutation_manifest(manifest),
                    }
                )
            except (OSError, ValueError, ID3WriteError, MetadataMutationError) as error:
                if release_fill.credits_enabled(settings):
                    # A file refusal after planning must not count as a proposed addition.
                    for role in ("conductor", "orchestra", "soloists"):
                        row.pop(role, None)
                        row.get("notes", {}).pop(role, None)
                left.append(_readable_refusal(row, error))
    return {"writes": writes, "left_out": left, "unchanged": unchanged}


_BACKUP_PAUSE = "Check the recovery folder and its free space, then choose Continue."
_SOURCE_PAUSE = "Reconnect the Library drive, then choose Continue."
_RECOVERY_PAUSE = "Finish recovery in Activity first, then choose Continue."
_NEW_PREVIEW = (
    "Wasn't written because the recovery folder stopped working. Make a new preview for it."
)


class _Pause(Exception):
    """No result consumes this position unless the write authority has been spent."""

    def __init__(self, message: str, skipped: dict[str, Any] | None = None):
        super().__init__(message)
        self.skipped = skipped


def _skipped(item: Mapping[str, Any], reason: str) -> dict[str, Any]:
    row = {"inventory_id": item["inventory_id"], "path": item["path"], "reason": reason}
    return {"written": 0, "operation_id": None, "left_out": [row]}


def _storage_problem(error: Exception) -> bool:
    detail = (detail_of(error) or {}).get("os_error") or {}
    return (
        detail.get("errno") in {errno.ENOSPC, getattr(errno, "EDQUOT", None)} - {None}
        or detail.get("winerror") in (39, 112)
        or detail.get("path_role") in ("backup", "backup_folder")
    )


def _song_problem(path: Path, error: Exception, source: SourceIdentity | None = None) -> str | None:
    """Explain a refusal. Never use this check to authorize another write or recovery."""
    if failure_kind(error) == SOURCE_CHANGED:
        return f"{path.name} changed before it could be written. Preview it again."
    issue = song_access_issue(path, detail_of(error) or {}, source)
    return f"{path.name} {issue}." if issue else None


def _readable_refusal(row: dict[str, Any], error: Exception) -> dict[str, Any]:
    if reason := _song_problem(Path(row["path"]), error):
        return {**row, "reason": reason}
    return refusal_row(row, error)


def _check_resume_folder(backup: Path, *, required: bool) -> None:
    """Detect a disconnected drive or a quota that the free-space figures can't see."""
    _assert_no_reparse_components(backup)
    if not required and not backup.exists():
        # A stopped run may never have reached its first write.
        return
    # One disposable block, no song data. A short or failed write here must
    # leave the next song's single-use confirmation intact.
    with tempfile.TemporaryFile(dir=backup) as probe:
        shutil.copyfileobj(io.BytesIO(bytes(4096)), probe, length=4096)
        probe.flush()
        os.fsync(probe.fileno())
        if probe.tell() != 4096:
            raise OSError("The recovery folder could not save a full block.")


def interrupted_progress(batch: batches.TagEditorBatches, document: dict[str, Any]) -> None:
    """Reconstruct a stopped Fill's position for display, without resuming any writes."""
    arguments = document.get("arguments") or {}
    if not arguments.get("_release_fill"):
        return
    try:
        header = batch._header(arguments["confirmation_id"])
        # Only the most recent attempt can report work from the whole confirmation.
        runs = header.get("runs")
        if not runs or runs[-1] != document["run_id"] or "release_fill" not in header:
            return
        progress = document.get("progress") or {}
        previous = int(progress.get("done") or 0)
        total = sum(chunk["writes"] for chunk in header["chunks"])
        done = _committed_position(batch, header, previous)
    except (KeyError, TypeError, ValueError):
        # A purged or invalid preview cannot supply a more recent position.
        return
    if previous < done <= total:
        document["progress"] = {
            **progress,
            "done": done,
            "total": total,
            "position": {"done": done, "total": total},
            "percent": round(100 * done / total, 1),
            "eta_seconds": None,
        }


def _committed_position(batch: batches.TagEditorBatches, header: dict[str, Any], done: int) -> int:
    # Pages are saved in order. Only the first incomplete page can have newer commits.
    first = 0
    for index, chunk in enumerate(header["chunks"]):
        end = first + chunk["writes"]
        if done < end:
            kept = batch._read(f"applied:{header['claimed_by']}:{index}")
            if kept is not None:
                done = max(done, first + len(kept["songs"]))
        if done < end:
            payload = batch._read(f"plan:{header['plan']}:{index}")
            if payload is None or batches._digest(payload) != chunk["digest"]:
                return done
            # Each manifest has a unique transaction ID. A crash may precede even
            # the grouping row, so look up the committed writes themselves.
            positions = {
                UUID(deserialize_mutation_manifest(item["manifest"]).decision_id).hex: position
                for position, item in enumerate(payload["writes"], start=first + 1)
                if position > done
            }
            event = FileTransactionEventModel
            with batch.sessions() as session:
                committed = session.scalars(
                    select(event.operation_id).where(
                        event.operation_id.in_(positions.keys()),
                        event.transaction_kind == "file_apply",
                        event.event_type.in_(("COMMITTED", "RECOVERED_COMMITTED")),
                    )
                )
                return max((positions[key] for key in committed), default=done)
        first = end
    return done


def apply_fill(
    batch: batches.TagEditorBatches,
    confirmation: str,
    header: Mapping[str, Any],
    controls: batches.BatchControls,
) -> dict[str, Any]:
    """One claim and whole-plan space check, independently reversible songs under one run."""
    epoch = batch.service._writer_epoch()
    _require_writer(batch, epoch)
    run = str(header.get("claimed_by") or controls.run_id)
    settings = batch.service._settings()
    backup = settings_backup_root(settings)
    if backup is None or str(backup) != header["backup"]:
        raise ValueError("The recovery folder changed. Preview again.")
    chunks = header["chunks"]
    total = sum(int(chunk["writes"]) for chunk in chunks)
    retained = header["release_fill"]["retained"]
    pending_bytes = sum(int(chunk["size_bytes"]) for chunk in chunks)
    outcomes: dict[int, dict[str, Any]] = {}
    resuming = controls.segment > 1 or controls.resumed_from is not None
    need_backup = backup.is_dir()
    if resuming:
        for index in range(len(chunks)):
            kept = batch._read(f"applied:{run}:{index}")
            if kept is None:
                break
            need_backup |= bool(kept.get("need_backup"))
            for result in kept["songs"]:
                need_backup |= bool(result["written"])
                outcomes[len(outcomes)] = result
                pending_bytes -= int(result["size_bytes"])
    if not retained:
        # Use the largest original still pending on Continue, including a partial chunk.
        pending_bytes = 0
        skip = len(outcomes)
        for index, chunk in enumerate(chunks):
            if skip >= int(chunk["writes"]):
                skip -= int(chunk["writes"])
                continue
            payload = batch._read(f"plan:{header['plan']}:{index}")
            if payload is None or batches._digest(payload) != chunk["digest"]:
                raise ValueError(batches._STALE)
            for item in payload["writes"][skip:]:
                pending_bytes = max(pending_bytes, int(item["size_bytes"]))
            skip = 0
    paused = ""
    originals = total - len(outcomes) if retained else 1
    with BatchReservation() as reservation:
        if total > len(outcomes):
            try:
                capacity = batch.service._recovery_capacity(
                    backup,
                    planned_file_count=originals,
                    on_reserved=reservation.holder(backup, originals, pending_bytes),
                    planned_bytes=pending_bytes,
                    reserve=True,
                )
                batch.service._require_recovery_capacity(capacity)
                if pending_bytes > capacity.disk_free_bytes:
                    raise ValueError("There isn't enough free space in the recovery folder.")
            except (ValueError, OSError, RecoveryCapacityError) as error:
                if not header.get("claimed_by"):
                    if isinstance(error, ValueError):
                        raise
                    raise ValueError(
                        _BACKUP_PAUSE.replace("choose Continue", "confirm again")
                    ) from error
                paused = _BACKUP_PAUSE
        # Capacity refusal before the first claim leaves the same preview available.
        header = batch._claim(confirmation, controls)
        if header["claimed_by"] != run:
            raise ValueError(batches._STALE)
        if resuming and not paused and total > len(outcomes):
            _require_writer(batch, epoch)
            try:
                _check_resume_folder(backup, required=need_backup)
            except (OSError, MetadataMutationError):
                paused = _BACKUP_PAUSE
        if not paused:
            reservation.kept(originals, pending_bytes)
    expires = datetime.now(UTC) + timedelta(days=settings.operation_run_retention_days)
    controls.position_progress(len(outcomes), total)
    first = 0
    for index, chunk in enumerate(chunks):
        end = first + int(chunk["writes"])
        if end > len(outcomes):
            payload = batch._read(f"plan:{header['plan']}:{index}")
            if payload is None or batches._digest(payload) != chunk["digest"]:
                raise ValueError(batches._STALE)
            for position in range(len(outcomes), end):
                if controls.should_stop():
                    break
                item = payload["writes"][position - first]
                if paused:
                    break
                if need_backup and not backup.is_dir():
                    paused = _BACKUP_PAUSE
                    break
                try:
                    song = write_song(
                        batch, header, item, position, expires, resuming=resuming, epoch=epoch
                    )
                except _Pause as pause:
                    paused = str(pause)
                    if pause.skipped is None:
                        break
                    song = pause.skipped
                outcomes[position] = {**song, "size_bytes": item["size_bytes"]}
                need_backup = need_backup or bool(song["written"])
                if not retained and song.get("notice") and len(outcomes) < total:
                    # A verified temporary copy could not be released. Account for
                    # another original before spending the next song's approval.
                    try:
                        batch.service._require_recovery_capacity(
                            batch.service._recovery_capacity(
                                backup,
                                planned_file_count=1,
                                planned_bytes=pending_bytes,
                                reserve=True,
                            )
                        )
                    except (ValueError, OSError, RecoveryCapacityError):
                        paused = _BACKUP_PAUSE
                controls.position_progress(len(outcomes), total, item["path"])
                if paused:
                    break
        if end >= len(outcomes):
            batch._store(
                f"applied:{run}:{index}",
                {
                    "songs": [outcomes[i] for i in range(first, len(outcomes))],
                    "need_backup": need_backup or paused == _BACKUP_PAUSE,
                },
                expires,
            )
        if paused or len(outcomes) < end:
            break
        first = end
    result = batch._apply_result(
        header, outcomes, total, bool(paused) or len(outcomes) < total, confirmation, run
    )
    if paused:
        result.update(
            status="paused",
            paused=True,
            cancelled=False,
            stop_reason="fill_storage",
            message=paused,
        )
    return result


def _require_writer(batch: batches.TagEditorBatches, epoch: tuple[str, int] | None) -> None:
    if (
        epoch is None
        or batch.service._writer_epoch() != epoch
        or not batch.service.derived_writes_allowed()
    ):
        raise ValueError("The Library writer changed. Reconnect and make a new preview.")


def _verified_pair(receipt: MetadataMutationReceipt) -> MetadataMutationReceipt:
    """A drive can preserve the stamp while replacing either file during an interruption."""
    written = checked_source_status(receipt.target_path)
    for path, expected in (
        (receipt.target_path, receipt.after),
        (receipt.backup_path, receipt.before),
    ):
        seen = checked_source_status(path)
        actual = capture_source_identity(path)
        if (
            actual.size_bytes != expected.size_bytes
            or actual.sha256_hex != expected.sha256_hex
            or not is_still_there(path, seen)
        ):
            raise ValueError(f'The file changed after the save. Check "{path}" in Activity.')
    return replace(receipt, written=receipt.written or written)


def write_song(
    batch: batches.TagEditorBatches,
    header: Mapping[str, Any],
    item: Mapping[str, Any],
    position: int,
    expires: datetime,
    *,
    resuming: bool,
    epoch: tuple[str, int] | None,
) -> dict[str, Any]:
    """A later edit or changed approval refuses just this file, before binding any intent."""
    _require_writer(batch, epoch)
    settings = batch.service._settings()
    batch._require_apply_settings(header, settings)
    only_manual = header.get("conductor_only_manual", False)
    manifest = deserialize_mutation_manifest(str(item["manifest"]))
    patch = manifest.managed_values.tag_patch
    confirmed = manifest.managed_values.song_artists
    switch = confirmed is not None and confirmed.switch_from is not None
    if (
        patch is None
        or not patch.release_fill
        or str(manifest.source.path) != item["path"]
        or manifest.target_path != manifest.source.path
        or requires_review_backup(manifest) is not switch
        or (switch and not header["release_fill"]["retained"])
    ):
        raise ValueError(batches._STALE)
    run = str(header["claimed_by"])
    write = _Write(int(item["inventory_id"]), manifest)
    store = FileTransactionEventStore(batch.sessions)
    groups = BulkWriteRuns(batch.sessions)
    # The one random decision per manifest also identifies this transaction. Continue can
    # recognize a commit even if the process died before checkpointing this preview page.
    if not manifest.library_root.is_dir():
        raise _Pause(_SOURCE_PAUSE)
    operation = UUID(manifest.decision_id).hex
    events = store.load_transaction(operation) if resuming else ()
    pending = {"FILESYSTEM_COMMITTED", "PROJECTION_INTENT", "PROJECTION_UPDATED"}
    existing = None
    if events and events[-1].event_type not in pending | {
        "COMMITTED",
        "RECOVERED_COMMITTED",
        "RECOVERED_NOT_PROMOTED",
        "ABORTED",
        "ROLLED_BACK",
    }:
        raise _Pause(_RECOVERY_PAUSE)
    if events and events[-1].event_type in pending | {"COMMITTED", "RECOVERED_COMMITTED"}:
        receipt = receipt_from_event(events[-1], verify_current_files=False)
        if (
            receipt.manifest != manifest
            or receipt.source_path != manifest.source.path
            or receipt.target_path != manifest.target_path
            or receipt.backup_path != manifest.backup_path
            or receipt.before != manifest.source
        ):
            raise ValueError(batches._STALE)
        existing = groups.run_of(operation)
        if existing is not None and existing != run:
            raise ValueError(batches._STALE)
        if events[-1].event_type in pending:
            try:
                receipt = _verified_pair(receipt)
            except (OSError, ValueError, MetadataMutationError) as error:
                row = refusal_row({"inventory_id": write.inventory_id, "path": item["path"]}, error)
                return {"written": 0, "operation_id": None, "left_out": [row]}
            _require_writer(batch, epoch)
            FileProjectionService(session_factory=batch.sessions).project(operation)
            if store.load_transaction(operation)[-1].event_type != "COMMITTED":
                raise ValueError(batches._STALE)
    else:
        try:
            with batch.sessions() as session:
                if events or _already_confirmed(session, [write]):
                    raise ValueError(
                        "An earlier write was interrupted. Make a new preview for this song."
                    )
                records = InventoryRepository(session).get_by_ids([write.inventory_id])
                record = _require_record(records.get(write.inventory_id), item["path"])
                release_fill.require_no_pending_approval(record)
                _require_context(manifest, record, RootRepository(session).list_roots(), settings)
                _require_readable_song(record.path, replacing=True)
                decision = release_fill.decisions(session, records).get(write.inventory_id)
                if decision is None or decision.id != item["approval"]:
                    raise ValueError("The approved release changed. Preview again.")
                checked = release_fill.plan(
                    session, settings, record, decision, only_manual=only_manual
                )
                artists = checked.song_artists
                conductor = checked.conductor
                if (
                    checked.patch != patch
                    or (conductor_preview(conductor) if conductor else None)
                    != item.get("conductor")
                    or checked.conductor_write != manifest.managed_values.conductor
                    or any(
                        (credit_preview(plan) if (plan := getattr(checked, role)) else None)
                        != item.get(role)
                        or getattr(checked, f"{role}_write")
                        != getattr(manifest.managed_values, role)
                        for role in ("orchestra", "soloists")
                    )
                    or (song_artist_preview(artists) if artists else None)
                    != item.get("song_artists")
                    or (artists if artists and artists.values else None)
                    != manifest.managed_values.song_artists
                ):
                    raise ValueError("The saved release fields changed. Preview again.")
                _require_current_source(manifest, record)
                _require_write_ready(manifest, {}, patch, settings)
            _require_writer(batch, epoch)
            batch.editor._bind(
                [write],
                settings,
                expires,
                release_approval=item["approval"],
                conductor_only_manual=only_manual,
            )
        except (OSError, ValueError, ID3WriteError, MetadataMutationError) as error:
            if not manifest.library_root.is_dir():
                raise _Pause(_SOURCE_PAUSE) from error
            if _storage_problem(error):
                raise _Pause(_BACKUP_PAUSE) from error
            row = _readable_refusal(
                {"inventory_id": write.inventory_id, "path": item["path"]}, error
            )
            return {"written": 0, "operation_id": None, "left_out": [row]}
        _require_writer(batch, epoch)
        try:
            receipt = MetadataMutationExecutor(event_store=store).apply(
                manifest=manifest, authorization=write.authorization, operation_id=operation
            )
        except (OSError, MetadataMutationError) as error:
            current = store.load_transaction(operation)
            if current and current[-1].event_type not in {
                "ABORTED",
                "ROLLED_BACK",
                "RECOVERED_NOT_PROMOTED",
            }:
                raise _Pause(_RECOVERY_PAUSE) from error
            if not manifest.library_root.is_dir():
                raise _Pause(
                    _SOURCE_PAUSE,
                    _skipped(
                        item, "The Library drive stopped working. Make a new preview for this song."
                    ),
                ) from error
            if _storage_problem(error):
                raise _Pause(_BACKUP_PAUSE, _skipped(item, _NEW_PREVIEW)) from error
            if reason := _song_problem(manifest.source.path, error, manifest.source):
                refused = _skipped(item, reason)
                if not header["release_fill"]["retained"] and manifest.backup_path.exists():
                    refused["notice"] = (
                        f"BeatNeat kept the original of {manifest.source.path.name} "
                        "in the recovery folder."
                    )
                return refused
            raise
        _require_writer(batch, epoch)
        FileProjectionService(session_factory=batch.sessions).project(operation)
    _require_writer(batch, epoch)
    if existing is None:
        groups.record(
            run_id=run,
            position=position,
            chunk_operation_id=operation,
            # New runs retain Undo evidence with either setting. The old
            # release-fill-history provider identifies pre-history, irreversible runs.
            provider=FILL_RETAINED,
            file_count=1,
        )
    notice = None
    if not header["release_fill"]["retained"] and receipt.backup_path.exists():
        try:
            receipt = _verified_pair(receipt)
        except (OSError, ValueError, MetadataMutationError) as error:
            notice = f'{error} BeatNeat left the backup at "{receipt.backup_path}".'
        else:
            _require_writer(batch, epoch)
            if not full_backups_are_on(batch.sessions) and remember(batch.sessions, receipt):
                notice = release_after_write(receipt, manifest.backup_path.parent.parent)
    return {"written": 1, "operation_id": operation, "left_out": [], "notice": notice}
