"""Large tag edits: one exact preview, one confirmation and one Undo, run in chunks.

A tag edit of more tracks than one bulk transaction holds (256) runs on the job runner with
progress, an estimated time left, and Pause, Stop and Continue:

* ``library.tags.batch.preview`` takes the selected tracks and one ordered list of actions. Its
  submit stores the selection in chunks (the run's own arguments stay small), and the run plans
  each chunk of 256 tracks exactly as ``library.tags.preview`` plans a track: the same checks,
  manifests and backups. A track a check refuses is left out with its reason; the others go
  ahead. Continue plans only the chunks that are not planned yet. The finished preview binds
  every planned chunk (its digest) into one confirmation ID.
* ``library.tags.batch.items`` pages through the planned changes, the tracks left out and the
  unchanged tracks, so a viewer renders the preview a page at a time.
* ``library.tags.batch.apply`` writes the confirmed plan chunk by chunk, each chunk one verified
  bulk transaction recorded under the run (``bulk_write_runs``). Each track is checked again
  right before its chunk is written; one that changed is left out with its reason. Stop and
  Pause end the run between chunks; Continue writes the chunks that are not written yet.
* ``library.tags.undo`` is one Undo for the whole edit: given any chunk's operation ID it
  restores every chunk, newest first (a small edit, one transaction, is undone the same way).

The confirmation lasts as long as the preview run is kept (``operation_run_retention_days``),
since a large preview can take hours to finish and the write checks every file again.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from sqlalchemy import delete, select

from beatneat.application import filesystem_safety, move_warnings, release_fill, run_capacity
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationExecutor,
    BulkMutationAuthorization,
    BulkMutationMember,
    BulkMutationPlan,
)
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
    checked_source_status,
    receipt_from_event,
)
from beatneat.application.mutation_plan import (
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.playlists_left import playlists_left_in
from beatneat.application.review_tag_history import finish_tag_writes
from beatneat.application.song_artists import tag_version_preview
from beatneat.application.tool_run_activity import record_left_out
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.config import TAG_EDITOR_BATCH_SIZE_MAX, UserSettings
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.bulk_write_runs import BulkWriteRuns
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ProviderCacheEntryModel, ReviewDecisionModel
from beatneat.db.repositories import (
    InventoryRepository,
    ProviderCacheRepository,
    RootRepository,
)
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.identification import TAG_EDITOR_WRITE_PROVIDER
from beatneat.domain.tag_editor import MAX_ACTIONS, TagAction
from beatneat.domain.tag_names import MAX_NAME_PATTERN, TagNamePattern

from .chunked_runs import undo_run
from .move_after_tags import unread_move_preview
from .tag_editor import (
    MAX_TAG_BATCH,
    TagEditorOperations,
    TagNamePatterns,
    TagTrackReference,
    _already_confirmed,
    _read_patch_tags,
    _require_context,
    _require_current_source,
    _require_name_overwrite,
    _require_record,
    _require_write_ready,
    _Write,
    refusal_row,
)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

TAG_BATCH_PREVIEW: Final = "library.tags.batch.preview"
TAG_BATCH_ITEMS: Final = "library.tags.batch.items"
TAG_BATCH_APPLY: Final = "library.tags.batch.apply"
TAG_UNDO: Final = "library.tags.undo"
# Tracks planned and written together: one bulk transaction (tests make it smaller).
CHUNK_TRACKS: int = MAX_TAG_BATCH
MAX_BATCH_TRACKS: Final = TAG_EDITOR_BATCH_SIZE_MAX
MAX_PAGE: Final = 500
# How many changes and left-out tracks a preview or apply result lists itself.
SAMPLE_SIZE: Final = 50
_PROVIDER: Final = "tag-editor-batches"
_STALE: Final = "This large tag edit preview expired or was already used. Preview it again."
_INTERRUPTED: Final = (
    "This chunk was confirmed before the run stopped. Check Activity for its write and Undo."
)
_LOGGER = logging.getLogger(__name__)

type ItemKind = Literal["changes", "left_out", "unchanged"]
_KINDS: Final[dict[str, str]] = {
    "changes": "writes",
    "left_out": "left_out",
    "unchanged": "unchanged",
}


class TagBatchPreviewRequest(BaseModel):
    """The selected tracks and either shared actions or a name pattern."""

    navidrome_write_now: bool = Field(default=False, strict=True)
    model_config = ConfigDict(extra="forbid", frozen=True)

    tracks: tuple[TagTrackReference, ...] = Field(min_length=1, max_length=MAX_BATCH_TRACKS)
    actions: tuple[TagAction, ...] | None = Field(
        default=None, min_length=1, max_length=MAX_ACTIONS
    )
    file_pattern: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_PATTERN)
    folder_pattern: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_PATTERN)

    @model_validator(mode="after")
    def _one_edit(self) -> TagBatchPreviewRequest:
        _check_edit(self.actions, self.file_pattern, self.folder_pattern)
        return self


class TagBatchItemsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    confirmation_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    kind: ItemKind = "changes"
    offset: int = Field(default=0, ge=0, le=MAX_BATCH_TRACKS)
    limit: int = Field(default=100, ge=1, le=MAX_PAGE)


class TagBatchApplyRequest(BaseModel):
    navidrome_write_now: bool = Field(default=False, strict=True)
    model_config = ConfigDict(extra="forbid", frozen=True)

    confirmation_id: str = Field(pattern=r"^[a-f0-9]{64}$")


class TagUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    operation_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class BatchControls(Protocol):
    """What a run gives the operation (``automation/runs.py``)."""

    run_id: str
    segment: int
    arguments: dict[str, Any]
    resumed_from: str | None

    def should_stop(self) -> bool: ...

    def position_progress(
        self, done: object, total: object, current: object = None, *, pace_done: int | None = None
    ) -> None: ...


_ACTIONS: Final[TypeAdapter[tuple[TagAction, ...]]] = TypeAdapter(tuple[TagAction, ...])
_TRACKS: Final[TypeAdapter[tuple[TagTrackReference, ...]]] = TypeAdapter(
    tuple[TagTrackReference, ...]
)
# A selection is checked a slice at a time with a short pause between slices, so a desktop that
# submits 300,000 tracks from its own process keeps its window responsive (one validation of the
# whole list would hold the interpreter for about a second).
VALIDATE_SLICE: Final = 2_000
_SLICE_PAUSE_S: Final = 0.002


def _check_edit(actions: object, file_pattern: object, folder_pattern: object) -> None:
    if (actions is None) == (file_pattern is None) or (
        folder_pattern is not None and file_pattern is None
    ):
        raise ValueError("Choose either tag actions or a file name pattern with optional folders.")


@dataclass(slots=True)
class _ChunkSummary:
    writes: int
    left_out: int
    unchanged: int
    size_bytes: int
    digest: str
    fields: Counter[str]
    needs_research: int
    largest: int
    conductor: Counter[str]
    orchestra: Counter[str] = dataclass_field(default_factory=Counter)
    soloists: Counter[str] = dataclass_field(default_factory=Counter)


_COUNT_KEYS = (
    "ready",
    "without_work",
    "needs_research",
    "retired",
    "unknown",
    "present",
    "conflict",
    "unsupported",
    "excluded",
    "manual",
    "full_auto",
    "unproven",
)


def _digest(payload: Mapping[str, Any]) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _chunks(count: int) -> int:
    return (count + CHUNK_TRACKS - 1) // CHUNK_TRACKS


def _require_available_fill_target(path: Path) -> None:
    """Check Windows sharing before Undo has recorded any durable intent."""
    if exc := filesystem_safety.wait_for_tag_access(path, replacing=True):
        code = getattr(exc, "winerror", None)
        if code in filesystem_safety.IN_USE_WINERRORS or code == 5:
            reason = "is open in another program"
            if code == 5:
                reason += " or may not be changed"
            raise MetadataMutationError(
                f"{path.name} {reason}.", kind="undo_target_unavailable"
            ) from exc
        # Missing and changed targets are handled by the usual exact receipt checks.


class TagEditorBatches:
    """Plan, page through, write and undo a large tag edit (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.editor = TagEditorOperations(service)

    # -- preview ---------------------------------------------------------------------------

    def arguments_for_submit(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Check the request and keep its tracks beside the run (its arguments stay small)."""

        raw = values.get("tracks")
        if not isinstance(raw, list | tuple) or not 1 <= len(raw) <= MAX_BATCH_TRACKS:
            raise ValueError(f"Choose between 1 and {MAX_BATCH_TRACKS:,} tracks to edit.")
        actions = values.get("actions")
        file_pattern, folder_pattern = values.get("file_pattern"), values.get("folder_pattern")
        _check_edit(actions, file_pattern, folder_pattern)
        patterns = None
        edit: dict[str, Any]
        if file_pattern is not None:
            patterns = TagNamePatterns.model_validate(
                {"file_pattern": file_pattern, "folder_pattern": folder_pattern}
            )
            patterns.compile()
            edit = patterns.model_dump(mode="json")
        else:
            parsed = _ACTIONS.validate_python(actions)
            if not 1 <= len(parsed) <= MAX_ACTIONS:
                raise ValueError(f"Add between 1 and {MAX_ACTIONS} tag actions.")
            edit = {"actions": [action.model_dump(mode="json") for action in parsed]}
        permission = values.get("navidrome_write_now", False)
        if not isinstance(permission, bool):
            raise ValueError("navidrome_write_now must be true or false.")
        if permission:
            edit["navidrome_write_now"] = True
        tracks: list[TagTrackReference] = []
        for start in range(0, len(raw), VALIDATE_SLICE):
            tracks.extend(_TRACKS.validate_python(raw[start : start + VALIDATE_SLICE]))
            pause_for_gui()
            time.sleep(_SLICE_PAUSE_S)
        ids = [track.inventory_id for track in tracks]
        if len(set(ids)) != len(ids):
            raise ValueError("Choose each track only once before previewing edits.")
        settings = self.editor._settings("names" if patterns is not None else "editor", len(ids))
        if patterns is not None:
            edit["_tag_names_overwrite"] = settings.tag_names_allow_overwrite
        selection = uuid4().hex
        now = datetime.now(UTC)
        expires = now + timedelta(days=settings.operation_run_retention_days)
        with self.sessions.begin() as session:
            cache = ProviderCacheRepository(session)
            for index in range(_chunks(len(ids))):
                part = tracks[index * CHUNK_TRACKS : (index + 1) * CHUNK_TRACKS]
                cache.upsert(
                    provider=_PROVIDER,
                    key=f"selection:{selection}:{index}",
                    payload={"tracks": [[track.inventory_id, track.path] for track in part]},
                    retrieved_at=now,
                    expires_at=expires,
                )
        return {
            **edit,
            "_tag_selection": {"id": selection, "count": len(ids)},
        }

    def preview(self, controls: BatchControls, *, release: bool = False) -> dict[str, Any]:
        staged = controls.arguments.get("_tag_selection")
        if (
            not isinstance(staged, Mapping)
            or not isinstance(staged.get("id"), str)
            or not isinstance(staged.get("count"), int)
        ):
            raise ValueError("Submit the tracks and edit to preview a large tag edit.")
        selection, count = str(staged["id"]), int(staged["count"])
        file_pattern = controls.arguments.get("file_pattern")
        overwrite: bool | None = None
        edit: Sequence[TagAction] | TagNamePattern
        only_manual = False
        if release:
            if not self.service.derived_writes_allowed():
                raise ValueError("The Library writer is needed to preview missing release fields.")
            settings = self.service._settings()
            if controls.arguments.get("_release_options") != release_fill.options(settings):
                raise ValueError("The release fields or backup choice changed. Preview again.")
            if release_fill.credits_enabled(settings):
                value = controls.arguments.get("conductor_only_manual")
                if not isinstance(value, bool):
                    raise ValueError(_STALE)
                only_manual = value
        else:
            settings = self.editor._settings(
                "names" if file_pattern is not None else "editor", count
            )
        if release:
            edit = ()
        elif file_pattern is not None:
            overwrite = controls.arguments.get("_tag_names_overwrite")
            if not isinstance(overwrite, bool):
                raise ValueError(_STALE)
            _require_name_overwrite(overwrite, settings)
            edit = TagNamePatterns.model_validate(
                {
                    "file_pattern": file_pattern,
                    "folder_pattern": controls.arguments.get("folder_pattern"),
                }
            ).compile()
        else:
            edit = _ACTIONS.validate_python(controls.arguments.get("actions"))
        retention = timedelta(days=settings.operation_run_retention_days)
        # The plan is kept under the selection, so Continue after a pause or an interruption
        # (a new run) plans only the chunks not planned yet.
        plan = selection
        room = None
        deferred: dict[str, Any] = {}
        if release:
            from .release_fill import preview_room

            room = preview_room(self, settings)
        summaries: list[_ChunkSummary] = []
        paths: list[Path] = []
        servers = move_warnings.emby(settings)
        edited: list[str] = []
        newly_planned = 0
        controls.position_progress(0, count, pace_done=newly_planned)
        for index in range(_chunks(count)):
            if controls.should_stop():
                return {
                    "status": "stopped",
                    "stopped": True,
                    "cancelled": True,
                    "selection_count": count,
                    "planned_count": min(count, index * CHUNK_TRACKS),
                }
            payload = self._read(f"plan:{plan}:{index}")
            if (
                payload is not None
                and room
                and not room.reuse(payload, min(CHUNK_TRACKS, count - index * CHUNK_TRACKS))
            ):
                payload = None
            if payload is None:
                tracks = self._selection_chunk(selection, index)
                if release:
                    from beatneat.automation.release_fill import plan_chunk

                    payload = plan_chunk(
                        self.sessions, tracks, settings, room, only_manual=only_manual
                    )
                else:
                    payload = self._plan_chunk(tracks, edit, settings)
                self._store(f"plan:{plan}:{index}", payload, datetime.now(UTC) + retention)
                newly_planned += len(tracks)
            summaries.append(_summary(payload))
            if servers:
                edited.extend(move_warnings.edited_songs(payload["writes"]))
            paths.extend(Path(item["path"]) for item in payload["writes"])
            current = summaries[-1]
            done = index * CHUNK_TRACKS + current.writes + current.left_out + current.unchanged
            controls.position_progress(
                done, count, f"Planned {done:,} of {count:,} tracks", pace_done=newly_planned
            )
            if room and room.limit and done < count:
                deferred = self._defer_tracks(selection, count, done, room.planned, room.limit)
                break
        document = self._finish_preview(
            plan,
            selection,
            count,
            summaries,
            settings,
            overwrite,
            self._unread_edits(plan, paths, [summary.digest for summary in summaries], controls),
            controls.arguments.get("navidrome_write_now", False),
            release=release,
            only_manual=only_manual,
            deferred=deferred,
        )
        document.update(move_warnings.preview_tags(servers, edited))
        return document

    def _defer_tracks(
        self, selection: str, count: int, done: int, planned: int, limit: str
    ) -> dict[str, Any]:
        """Keep an exact list of the unexamined suffix, without granting a write."""

        def rows() -> Iterable[Mapping[str, Any]]:
            for index in range(done // CHUNK_TRACKS, _chunks(count)):
                tracks = self._selection_chunk(selection, index)
                for track in tracks[max(0, done - index * CHUNK_TRACKS) :]:
                    yield {"inventory_id": track.inventory_id, "path": track.path}

        left = count - done
        originals = "1 more original" if planned == 1 else f"{planned:,} more originals"
        songs = (
            "1 song of your selection is" if left == 1 else f"{left:,} songs of your selection are"
        )
        return {
            "deferred_id": self._fill_report(rows()),
            "deferred_count": left,
            "limit_setting": limit,
            "limit_note": f"The recovery folder has room for {originals}. "
            f"These songs can be filled now. {songs} left for later.",
        }

    def _plan_chunk(
        self,
        tracks: Sequence[TagTrackReference],
        edit: Sequence[TagAction] | TagNamePattern,
        settings: UserSettings,
    ) -> dict[str, Any]:
        ids = [track.inventory_id for track in tracks]
        with self.sessions() as session:
            records = InventoryRepository(session).get_by_ids(ids)
            roots = RootRepository(session).list_roots()
        writes: list[dict[str, Any]] = []
        left_out: list[dict[str, Any]] = []
        unchanged: list[dict[str, Any]] = []
        for track in tracks:
            row: dict[str, object] = {"inventory_id": track.inventory_id, "path": track.path}
            try:
                record = _require_record(records.get(track.inventory_id), track.path)
                write, changes, matched = self.editor._prepare(record, edit, roots, settings)
                if matched is not None:
                    row.update(matched.document())
            except (OSError, ValueError, ID3WriteError, MetadataMutationError) as exc:
                refused = refusal_row(row, exc)
                _LOGGER.info("Tag edit left out %s: %s", track.path, refused["reason"])
                left_out.append(refused)
                continue
            if write is None:
                unchanged.append(row)
                continue
            writes.append(
                {
                    **row,
                    "backup_path": str(write.manifest.backup_path),
                    "size_bytes": write.manifest.source.size_bytes,
                    "changes": [change.document() for change in changes],
                    "manifest": serialize_mutation_manifest(write.manifest),
                    **(
                        {"names_root": str(write.names_root)}
                        if write.names_root is not None
                        else {}
                    ),
                }
            )
        payload: dict[str, Any] = {
            "writes": writes,
            "left_out": left_out,
            "unchanged": unchanged,
            "backup_strategy": settings.backup_strategy,
        }
        return (
            {**payload, "names_overwrite": settings.tag_names_allow_overwrite}
            if isinstance(edit, TagNamePattern)
            else payload
        )

    def _finish_preview(
        self,
        plan: str,
        selection: str,
        count: int,
        summaries: Sequence[_ChunkSummary],
        settings: UserSettings,
        overwrite: bool | None,
        unread: frozenset[Path],
        write_now: bool,
        *,
        release: bool = False,
        only_manual: bool = False,
        deferred: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        writes = sum(item.writes for item in summaries)
        left_out = sum(item.left_out for item in summaries)
        unchanged = sum(item.unchanged for item in summaries)
        fields: Counter[str] = Counter()
        for item in summaries:
            fields.update(item.fields)
        self._forget(f"selection:{selection}:")
        document: dict[str, Any] = {
            "selection_count": count,
            "write_count": writes,
            "left_out_count": left_out,
            "unchanged_count": unchanged,
            "fields_changed": dict(sorted(fields.items())),
            **tag_version_preview(fields["tag_version"]),
            "chunk_size": CHUNK_TRACKS,
            "chunk_count": len(summaries),
            "items": self._sample(plan, summaries, "writes"),
            "left_out": self._sample(plan, summaries, "left_out"),
        }
        status = "ready" if writes else "refused" if left_out else "no_changes"
        if not writes and overwrite is None and not release:
            self._forget(f"plan:{plan}:")
            return {"status": status, **document}
        backup = settings_backup_root(settings)
        temporary = release and not release_fill.options(settings)["retained"]
        planned_bytes = (
            max((item.largest for item in summaries), default=0)
            if temporary
            else sum(item.size_bytes for item in summaries)
        )
        room = None
        if writes:
            if backup is None:
                raise ValueError("Choose a recovery folder in Settings before editing tags.")
            capacity = self.service._recovery_capacity(
                backup,
                planned_file_count=1 if temporary else writes,
                planned_bytes=planned_bytes,
                reserve=False,
            )
            if release:
                self.service._require_recovery_capacity(capacity)
            else:
                room = run_capacity.proposal(backup, capacity)
            document["recovery_capacity"] = asdict(capacity)
        now = datetime.now(UTC)
        expires = now + timedelta(days=settings.operation_run_retention_days)
        header = {
            "plan": plan,
            "nonce": uuid4().hex,
            "selection_count": count,
            "backup": str(backup) if backup is not None else None,
            "planned_bytes": planned_bytes,
            "chunks": [
                {
                    "writes": item.writes,
                    "left_out": item.left_out,
                    "unchanged": item.unchanged,
                    "size_bytes": item.size_bytes,
                    "digest": item.digest,
                }
                for item in summaries
            ],
        }
        if room:
            header["room"] = room
        if overwrite is not None:
            header["names_overwrite"] = overwrite
        if release:
            from beatneat.application.backup_policy import tag_backup_note

            choice = release_fill.options(settings)
            header["release_fill"] = choice
            if deferred:
                header.update(deferred)
                document.update(deferred)
            document["needs_research_count"] = sum(item.needs_research for item in summaries)
            if any(choice.get(role) for role in ("conductor", "orchestra", "soloists")):
                header["conductor_only_manual"] = only_manual
                document["conductor_only_manual"] = only_manual
            for role, key in (
                ("conductor", "conductor_counts"),
                ("orchestra", "orchestra_counts"),
                ("soloists", "soloist_counts"),
            ):
                if not choice.get(role):
                    continue
                counts: Counter[str] = Counter()
                for item in summaries:
                    counts.update(getattr(item, role))
                names = (
                    _COUNT_KEYS if role != "soloists" else (*_COUNT_KEYS, "id3v23", "not_classical")
                )
                document[key] = {name: counts[name] for name in names}
            document["backup_retained"] = choice["retained"]
            if writes and backup is not None:
                document["backup_bytes"] = planned_bytes
                document["backup_drive"] = backup.drive or backup.anchor
                document["backup_note"] = tag_backup_note(
                    planned_bytes, backup, retained=choice["retained"]
                )
        if not isinstance(write_now, bool) or (write_now and not unread):
            raise ValueError("Preview again without Write now.")
        if write_now:
            header["accepted_unread_moves"] = sorted(map(str, unread))
        document.update(unread_move_preview(unread, writes, write_now))
        confirmation = _digest(header)
        self._store(f"confirm:{confirmation}", {**header, "claimed_by": None}, expires)
        return {
            "status": status,
            **document,
            **(
                run_capacity.confirmation_fields(confirmation, room)
                if writes
                else {"preview_id": confirmation}
            ),
            "expires_at": expires.isoformat(),
        }

    def _sample(self, plan: str, summaries: Sequence[_ChunkSummary], group: str) -> list[Any]:
        found: list[Any] = []
        for index, summary in enumerate(summaries):
            if len(found) >= SAMPLE_SIZE:
                break
            if getattr(summary, group) == 0:
                continue
            payload = self._read(f"plan:{plan}:{index}") or {}
            found.extend(_public(group, payload.get(group, ()))[: SAMPLE_SIZE - len(found)])
        return found

    def _selection_chunk(self, selection: str, index: int) -> list[TagTrackReference]:
        payload = self._read(f"selection:{selection}:{index}")
        if payload is None:
            raise ValueError("The selected tracks are no longer kept. Preview the edit again.")
        return [
            TagTrackReference(inventory_id=int(item[0]), path=str(item[1]))
            for item in payload["tracks"]
        ]

    # -- paging ----------------------------------------------------------------------------

    def items(self, request: TagBatchItemsRequest) -> dict[str, Any]:
        header = self._header(request.confirmation_id)
        group = _KINDS[request.kind]
        counts = [int(chunk[group]) for chunk in header["chunks"]]
        total = sum(counts)
        found: list[Any] = []
        skip = request.offset
        for index, size in enumerate(counts):
            if len(found) >= request.limit:
                break
            if skip >= size:
                skip -= size
                continue
            payload = self._read(f"plan:{header['plan']}:{index}")
            if payload is None or _digest(payload) != header["chunks"][index]["digest"]:
                raise ValueError(_STALE)
            rows = _public(group, payload.get(group, ()))[skip:]
            skip = 0
            found.extend(rows[: request.limit - len(found)])
        return {
            "confirmation_id": request.confirmation_id,
            "kind": request.kind,
            "offset": request.offset,
            "limit": request.limit,
            "total": total,
            "items": found,
        }

    # -- apply -----------------------------------------------------------------------------

    def arguments_for_apply(
        self, confirmation: str, *, navidrome_write_now: bool = False
    ) -> dict[str, Any]:
        header = self._header(confirmation)
        self._require_apply_settings(header, self.service._settings())
        if header.get("claimed_by") is not None:
            raise ValueError("This preview was already confirmed. " + _STALE)
        if navidrome_write_now is not bool(header.get("accepted_unread_moves")):
            raise ValueError(_STALE)
        return {
            "confirmation_id": confirmation,
            # Identify a Fill interrupted before its first result. Only the verified
            # confirmation supplies this display hint. Apply still checks the plan.
            **({"_release_fill": True} if "release_fill" in header else {}),
            **({"navidrome_write_now": True} if navidrome_write_now else {}),
        }

    def _unread_edits(
        self, plan: str, paths: list[Path], digests: Sequence[str], controls: BatchControls
    ) -> frozenset[Path]:
        """No second pass for a selection without outstanding moves. Keep one chunk in memory."""
        from beatneat.application.navidrome_identity import changes_song_identity

        pending = self.service.unread_navidrome_moves(paths)
        if not pending:
            return frozenset()
        changed: set[Path] = set()
        for index, digest in enumerate(digests):
            if controls.should_stop():
                raise ValueError("Stopped before changing the tags.")
            payload = self._read(f"plan:{plan}:{index}")
            if payload is None or _digest(payload) != digest:
                raise ValueError(_STALE)
            for row in payload["writes"]:
                path = Path(row["path"])
                if path in pending:
                    manifest = deserialize_mutation_manifest(row["manifest"])
                    if manifest.source.path != path:
                        raise ValueError(_STALE)
                    if changes_song_identity(path, manifest.managed_values):
                        changed.add(path)
        return frozenset(changed)

    def _check_moves(self, header: Mapping[str, Any], controls: BatchControls) -> None:
        """Check the complete selection before claiming the first chunk."""
        accepted = header.get("accepted_unread_moves")
        if controls.arguments.get("navidrome_write_now", False) is not bool(accepted):
            raise ValueError(_STALE)
        if not self.service._settings().media_server_navidrome.enabled and not accepted:
            return
        paths: list[Path] = []
        for index, chunk in enumerate(header["chunks"]):
            if controls.should_stop():
                raise ValueError("Stopped before changing the tags.")
            payload = self._read(f"plan:{header['plan']}:{index}")
            if payload is None or _digest(payload) != chunk["digest"]:
                raise ValueError(_STALE)
            paths.extend(Path(item["path"]) for item in payload["writes"])
        waiting = self._unread_edits(
            header["plan"], paths, [chunk["digest"] for chunk in header["chunks"]], controls
        )
        if accepted and sorted(map(str, waiting)) != accepted:
            raise ValueError(_STALE)
        self.service.require_moves_read_by_navidrome(
            tuple(waiting),
            write_now=bool(accepted),
            progress=controls.position_progress,
            is_cancelled=controls.should_stop,
        )

    def apply(self, confirmation: str, controls: BatchControls) -> dict[str, Any]:
        unclaimed = self._header(confirmation)
        if "release_fill" in unclaimed and not self.service.derived_writes_allowed():
            raise ValueError("The Library writer is needed to fill missing release fields.")
        self._check_moves(unclaimed, controls)
        if "release_fill" in unclaimed:
            from .release_fill import apply_fill

            return apply_fill(self, confirmation, unclaimed, controls)
        header = self._claim(confirmation, controls)
        # The edit's id: the first run that claimed it. Every chunk is recorded under it, so a
        # Continue in a new run (after an interruption) still makes one Undo.
        run = str(header["claimed_by"])
        count = int(header["selection_count"])
        settings = self.editor._settings("editor", count)
        _require_name_overwrite(header.get("names_overwrite"), settings)
        backup = settings_backup_root(settings)
        if backup is None or str(backup) != header["backup"]:
            raise ValueError("The recovery folder changed. Preview the tag edit again.")
        chunks = header["chunks"]
        total = sum(int(chunk["writes"]) for chunk in chunks)
        outcomes: dict[int, dict[str, Any]] = {}
        if controls.segment > 1 or controls.resumed_from is not None:
            for index in range(len(chunks)):
                kept = self._read(f"applied:{run}:{index}")
                if kept is not None:
                    outcomes[index] = kept
        pending = [index for index in range(len(chunks)) if index not in outcomes]
        if pending:
            with run_capacity.allowed_for_run(header.get("room")):
                self.service._require_recovery_capacity(
                    self.service._recovery_capacity(
                        backup,
                        planned_file_count=sum(int(chunks[index]["writes"]) for index in pending),
                        planned_bytes=sum(int(chunks[index]["size_bytes"]) for index in pending),
                    )
                )
        retention = timedelta(days=settings.operation_run_retention_days)
        expires = datetime.now(UTC) + retention
        done = sum(int(chunks[index]["writes"]) for index in outcomes)
        controls.position_progress(done, total)
        stopped = False
        for index, chunk in enumerate(chunks):
            if index in outcomes or not int(chunk["writes"]):
                continue
            if controls.should_stop():
                stopped = True
                break
            payload = self._read(f"plan:{header['plan']}:{index}")
            if payload is None or _digest(payload) != chunk["digest"]:
                raise ValueError(_STALE)
            outcome = self._write_chunk(index, payload, run, expires)
            self._store(f"applied:{run}:{index}", outcome, expires)
            outcomes[index] = outcome
            done += int(chunk["writes"])
            controls.position_progress(done, total, f"Wrote {done:,} of {total:,} tracks")
        return self._apply_result(header, outcomes, total, stopped, confirmation, run)

    def _write_chunk(
        self, index: int, payload: Mapping[str, Any], run: str, expires: datetime
    ) -> dict[str, Any]:
        settings = self.service._settings()
        if payload.get("backup_strategy", "full_file") != settings.backup_strategy:
            raise ValueError(_STALE)
        _require_name_overwrite(payload.get("names_overwrite"), settings)
        planned = [
            _Write(
                int(item["inventory_id"]),
                deserialize_mutation_manifest(str(item["manifest"])),
                Path(item["names_root"]) if "names_root" in item else None,
            )
            for item in payload["writes"]
        ]
        if any(
            (payload.get("names_overwrite") is None) != (write.names_root is None)
            for write in planned
        ):
            raise ValueError(_STALE)
        with self.sessions() as session:
            if _already_confirmed(session, planned):
                left = [
                    {"inventory_id": write.inventory_id, "path": str(write.manifest.source.path)}
                    for write in planned
                ]
                return {"written": 0, "operation_id": None, "left_out": _reasons(left)}
            records = InventoryRepository(session).get_by_ids(
                [write.inventory_id for write in planned]
            )
            roots = RootRepository(session).list_roots()
        ready: list[_Write] = []
        left_out: list[dict[str, object]] = []
        for write in planned:
            manifest = write.manifest
            row: dict[str, object] = {
                "inventory_id": write.inventory_id,
                "path": str(manifest.source.path),
            }
            try:
                record = _require_record(records.get(write.inventory_id), str(manifest.source.path))
                _require_context(manifest, record, roots, settings, names_root=write.names_root)
                checked_source_status(record.path)
                patch = manifest.managed_values.tag_patch
                if patch is None:
                    raise ValueError(_STALE)
                current = _read_patch_tags(record.path, patch)
                _require_current_source(manifest, record)
                _require_write_ready(manifest, current, patch, settings)
            except (OSError, ValueError, ID3WriteError, MetadataMutationError) as exc:
                refused = refusal_row(row, exc)
                _LOGGER.info("Tag edit left out %s: %s", row["path"], refused["reason"])
                left_out.append(refused)
                continue
            ready.append(write)
        if not ready:
            return {"written": 0, "operation_id": None, "left_out": left_out}
        self.editor._bind(ready, settings, expires)
        if len(ready) == 1:
            receipt = MetadataMutationExecutor(
                event_store=FileTransactionEventStore(self.sessions)
            ).apply(manifest=ready[0].manifest, authorization=ready[0].authorization)
            FileProjectionService(session_factory=self.sessions).project(receipt.operation_id)
            operation = receipt.operation_id
            receipts: tuple[MetadataMutationReceipt, ...] = (receipt,)
        else:
            plan = BulkMutationPlan.build(
                [
                    BulkMutationMember(write.manifest, write.authorization.review_candidate_id)
                    for write in ready
                ]
            )
            bulk = BulkMetadataMutationExecutor(
                event_store=BulkFileTransactionEventStore(self.sessions),
                file_event_store=FileTransactionEventStore(self.sessions),
                project=FileProjectionService(session_factory=self.sessions).project,
            ).apply(
                plan=plan,
                authorization=BulkMutationAuthorization(
                    plan_id=plan.plan_id,
                    apply_authorized=True,
                    manifest_ids=tuple(write.manifest.manifest_id for write in ready),
                    source_removal_manifest_ids=(),
                ),
            )
            operation = bulk.operation_id
            receipts = bulk.member_receipts
        BulkWriteRuns(self.sessions).record(
            run_id=run,
            position=index,
            chunk_operation_id=operation,
            provider=TAG_EDITOR_WRITE_PROVIDER,
            file_count=len(ready),
        )
        finish_tag_writes(
            self.sessions, receipts, history=settings.backup_strategy == "database_history"
        )
        return {"written": len(ready), "operation_id": operation, "left_out": left_out}

    def _apply_result(
        self,
        header: Mapping[str, Any],
        outcomes: Mapping[int, Mapping[str, Any]],
        total: int,
        stopped: bool,
        confirmation: str,
        run: str,
    ) -> dict[str, Any]:
        written = sum(int(item.get("written") or 0) for item in outcomes.values())
        left_out = [row for _index, item in sorted(outcomes.items()) for row in item["left_out"]]
        operations = [
            str(item["operation_id"])
            for _index, item in sorted(outcomes.items())
            if item.get("operation_id")
        ]
        result: dict[str, Any] = {
            "status": (
                "stopped"
                if stopped
                else "written"
                if written and not left_out
                else "partial"
                if written
                else "refused"
            ),
            "selection_count": int(header["selection_count"]),
            "write_count": total,
            "written": written,
            "left_out_count": len(left_out),
            "left_out": left_out[:SAMPLE_SIZE],
            "chunk_count": len(header["chunks"]),
            "chunks_written": len(operations),
            "chunk_run_id": run,
            "operation_id": operations[0] if operations else None,
            "operation_ids": operations,
            "undo_operation": TAG_UNDO,
        }
        release = "release_fill" in header
        if release:
            retained = header["release_fill"]["retained"]
            result.update(
                backup_retained=retained,
                backup_notices=[item["notice"] for item in outcomes.values() if item.get("notice")],
                undo_operation=TAG_UNDO if written else None,
                chunk_count=total,
            )
        if stopped:
            remaining = (
                total - len(outcomes)
                if release
                else sum(
                    int(chunk["writes"])
                    for index, chunk in enumerate(header["chunks"])
                    if index not in outcomes
                )
            )
            result.update(stopped=True, cancelled=True, remaining_count=remaining)
            return result
        if release:
            if header.get("deferred_id"):
                result.update(
                    deferred_id=header["deferred_id"], deferred_count=header["deferred_count"]
                )
            if left_out:
                result["report_id"] = self._fill_report(left_out)
        else:
            result["activity_operation_id"] = record_left_out(
                self.sessions, tool="Tag editor", items=left_out
            )
        self._forget(f"plan:{header['plan']}:")
        self._forget(f"applied:{run}:")
        self._forget(f"confirm:{confirmation}")
        return result

    def _fill_report(self, rows: Iterable[Mapping[str, Any]]) -> str:
        """Keep every late refusal pageable, with no manifests or second Activity entry."""
        plan = uuid4().hex
        expires = datetime.now(UTC) + timedelta(
            days=self.service._settings().operation_run_retention_days
        )
        chunks = []
        for index, portion in enumerate(batched(rows, CHUNK_TRACKS)):
            part = list(portion)
            payload = {"left_out": part, "unchanged": [], "writes": []}
            self._store(f"plan:{plan}:{index}", payload, expires)
            chunks.append(
                {"left_out": len(part), "unchanged": 0, "writes": 0, "digest": _digest(payload)}
            )
        header = {"plan": plan, "chunks": chunks}
        report = _digest(header)
        self._store(f"confirm:{report}", header, expires)
        return report

    # -- undo ------------------------------------------------------------------------------

    def undo(
        self,
        operation_id: str,
        *,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Undo a tag edit: every chunk of a large edit, newest first, else its one write."""

        groups = BulkWriteRuns(self.sessions)
        if run_id := groups.run_of(operation_id):
            fill = groups.fill_groups({run_id}).get(run_id)
            if fill and not fill.retained:
                raise ValueError("This Fill kept database history only and cannot be undone.")
        run = undo_run(
            self.service,
            operation_id,
            self._undo_one,
            unavailable=self._unavailable,
            progress=progress,
            is_cancelled=is_cancelled,
        )
        if run is not None:
            return run
        if is_cancelled and is_cancelled():
            return {"status": "cancelled", "cancelled": True, "restored_count": 0}
        return self._undo_one(operation_id)

    def _unavailable(self, operation: str, error: Exception) -> list[dict[str, str]] | None:
        """Only preflight refusals can skip a whole transaction. Never split its files."""
        if not isinstance(error, MetadataMutationError) or error.kind not in {
            "undo_backup_unavailable",
            "undo_target_unavailable",
        }:
            return None
        files = FileTransactionEventStore(self.sessions)
        events = files.load_transaction(operation)
        receipts: tuple[MetadataMutationReceipt, ...]
        if events:
            if events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                return None
            receipts = (receipt_from_event(events[-1], verify_current_files=False),)
        else:
            executor = BulkMetadataMutationExecutor(
                event_store=BulkFileTransactionEventStore(self.sessions),
                file_event_store=files,
                project=FileProjectionService(session_factory=self.sessions).project,
            )
            receipts = executor.receipt_for_operation(
                operation, verify_current_files=False
            ).member_receipts
        return [{"path": str(item.target_path), "reason": str(error)} for item in receipts]

    def _undo_one(self, operation_id: str) -> dict[str, Any]:
        operation = TagUndoRequest(operation_id=operation_id).operation_id
        file_events = FileTransactionEventStore(self.sessions).load_transaction(operation)
        if file_events:
            if file_events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                raise ValueError("Only a committed tag edit can be undone.")
            if os.name == "nt":
                # A handle can allow reading but deny the final replacement. Refuse
                # before Undo starts. The normal receipt checks still run afterwards.
                probe = receipt_from_event(file_events[-1], verify_current_files=False)
                patch = probe.manifest.managed_values.tag_patch
                if patch is not None and patch.release_fill:
                    _require_available_fill_target(probe.target_path)
            decisions = [
                receipt_from_event(file_events[-1], verify_current_files=False).manifest.decision_id
            ]
            kind = "single"
        else:
            if not BulkFileTransactionEventStore(self.sessions).load_transaction(operation):
                raise ValueError("Undo names the operation ID of a tag edit.")
            receipt = BulkMetadataMutationExecutor(
                event_store=BulkFileTransactionEventStore(self.sessions),
                file_event_store=FileTransactionEventStore(self.sessions),
                project=FileProjectionService(session_factory=self.sessions).project,
            ).receipt_for_operation(operation, verify_current_files=False)
            decisions = [member.manifest.decision_id for member in receipt.member_receipts]
            kind = "bulk"
        with self.sessions() as session:
            providers = set(
                session.scalars(
                    select(ReviewDecisionModel.provider).where(
                        ReviewDecisionModel.id.in_(decisions)
                    )
                )
            )
        if not decisions or providers != {TAG_EDITOR_WRITE_PROVIDER}:
            raise ValueError(
                "Choose Undo for the original write. The selected operation was not a tag edit."
            )
        if kind == "bulk":
            restored = self.service.undo_bulk_review_apply(operation)
            receipts = list(restored.get("member_receipts", []))
        else:
            restored = self.service.undo_review_apply(operation)
            receipts = [restored]
        paths = [
            str((item.get("parent_receipt") or {}).get("source_path") or "") for item in receipts
        ]
        return {
            "operation_id": operation,
            "kind": kind,
            "restored_count": len(receipts),
            "restored": [path for path in paths if path],
            **playlists_left_in([restored]),
        }

    # -- storage ---------------------------------------------------------------------------

    def _read(self, key: str) -> dict[str, Any] | None:
        with self.sessions() as session:
            record = ProviderCacheRepository(session).get(provider=_PROVIDER, key=key)
        return None if record is None else dict(record.payload)

    def _store(self, key: str, payload: Mapping[str, Any], expires: datetime) -> None:
        with self.sessions.begin() as session:
            ProviderCacheRepository(session).upsert(
                provider=_PROVIDER,
                key=key,
                payload=payload,
                retrieved_at=datetime.now(UTC),
                expires_at=expires,
            )

    def _forget(self, prefix: str) -> None:
        """Delete the rows a finished preview or apply no longer needs (best effort)."""

        try:
            with self.sessions.begin() as session:
                session.execute(
                    delete(ProviderCacheEntryModel).where(
                        ProviderCacheEntryModel.provider == _PROVIDER,
                        ProviderCacheEntryModel.cache_key.startswith(prefix, autoescape=True),
                    )
                )
        except Exception:  # an unreleased row only expires later; the result stands
            _LOGGER.warning("Large tag edit rows %s were left to expire", prefix)

    def _header(self, confirmation: str) -> dict[str, Any]:
        if len(confirmation) != 64 or any(char not in "0123456789abcdef" for char in confirmation):
            raise ValueError(_STALE)
        header = self._read(f"confirm:{confirmation}")
        if header is None:
            raise ValueError(_STALE)
        self._verify_header(header, confirmation)
        return header

    @staticmethod
    def _verify_header(header: Mapping[str, Any], confirmation: str) -> None:
        unclaimed = {
            key: value for key, value in header.items() if key not in {"claimed_by", "runs"}
        }
        if _digest(unclaimed) != confirmation:
            raise ValueError(_STALE)

    @staticmethod
    def _require_apply_settings(header: Mapping[str, Any], settings: UserSettings) -> None:
        if not any(chunk["writes"] for chunk in header["chunks"]):
            raise ValueError("There are no changes to apply from this preview.")
        _require_name_overwrite(header.get("names_overwrite"), settings)
        if "release_fill" in header:
            if header["release_fill"] != release_fill.options(settings):
                raise ValueError("The release fields or backup choice changed. Preview again.")
            if release_fill.credits_enabled(settings) and not isinstance(
                header.get("conductor_only_manual"), bool
            ):
                raise ValueError(_STALE)

    def _claim(self, confirmation: str, controls: BatchControls) -> dict[str, Any]:
        """Bind the confirmation to one apply once: its first run, and the runs that continue
        it after an interruption (another apply is refused)."""

        run = controls.run_id
        with self.sessions.begin() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            cache = ProviderCacheRepository(session)
            record = cache.get(provider=_PROVIDER, key=f"confirm:{confirmation}")
            if record is None:
                raise ValueError(_STALE)
            header = dict(record.payload)
            self._verify_header(header, confirmation)
            self._require_apply_settings(header, UserSettingsRepository(session).load())
            owner = header.get("claimed_by")
            listed = header.get("runs")
            runs = [str(item) for item in listed] if isinstance(listed, list) else []
            if owner is not None and run not in runs and controls.resumed_from not in runs:
                raise ValueError("This preview was already confirmed. " + _STALE)
            if run not in runs:
                header["claimed_by"] = owner or run
                header["runs"] = [*runs, run]
                now = datetime.now(UTC)
                cache.upsert(
                    provider=_PROVIDER,
                    key=f"confirm:{confirmation}",
                    payload=header,
                    retrieved_at=now,
                    expires_at=record.expires_at,
                )
            return header


def _summary(payload: Mapping[str, Any]) -> _ChunkSummary:
    writes = payload.get("writes") or []
    fields: Counter[str] = Counter(
        str(change["field"]) for item in writes for change in item.get("changes", ())
    )
    needs_research = 0
    credits: dict[str, Counter[str]] = {
        "conductor": Counter(),
        "orchestra": Counter(),
        "soloists": Counter(),
    }
    for group in ("writes", "left_out", "unchanged"):
        for row in payload.get(group, ()):
            needs_research += bool(row.get("needs_research"))
            for role, counted in credits.items():
                if not (plan := row.get(role)):
                    continue
                # Unproven is a separate Full Auto outcome. Its internal conflict status
                # keeps the field unwritable without counting the same refusal twice.
                if plan.get("approval") != "unproven":
                    counted[plan["status"]] += 1
                if plan.get("approval"):
                    counted[plan["approval"]] += 1
                if plan["status"] == "ready" and not plan["has_work"]:
                    counted["without_work"] += 1
    return _ChunkSummary(
        writes=len(writes),
        left_out=len(payload.get("left_out") or []),
        unchanged=len(payload.get("unchanged") or []),
        size_bytes=sum(int(item.get("size_bytes") or 0) for item in writes),
        largest=max((int(item.get("size_bytes") or 0) for item in writes), default=0),
        digest=_digest(payload),
        fields=fields,
        needs_research=needs_research,
        conductor=credits["conductor"],
        orchestra=credits["orchestra"],
        soloists=credits["soloists"],
    )


def _public(group: str, rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """A planned chunk's rows as callers see them (the stored manifests stay inside)."""

    if group != "writes":
        return [dict(row) for row in rows]
    visible = (
        "inventory_id",
        "path",
        "backup_path",
        "changes",
        "values",
        "sources",
        "notes",
        "song_artists",
        "conductor",
        "orchestra",
        "soloists",
        "needs_research",
    )
    return [{key: row[key] for key in visible if key in row} for row in rows]


def _reasons(rows: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    return [{**row, "reason": _INTERRUPTED} for row in rows]


__all__ = [
    "CHUNK_TRACKS",
    "TAG_BATCH_APPLY",
    "TAG_BATCH_ITEMS",
    "TAG_BATCH_PREVIEW",
    "TAG_UNDO",
    "TagBatchApplyRequest",
    "TagBatchItemsRequest",
    "TagBatchPreviewRequest",
    "TagEditorBatches",
    "TagUndoRequest",
]
