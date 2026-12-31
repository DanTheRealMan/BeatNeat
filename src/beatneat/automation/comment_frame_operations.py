"""ID3v2 comment frames copied from the ID3v1 trailer: audit and confirmed repair (0.7.57).

``library.comment_frames.audit`` (read-only, ``application/comment_frames``) lists the MP3/MP2
files BeatNeat wrote that hold a ``COMM:ID3v1 Comment:eng`` frame, and proves from evidence of
the file before the tool's writes (the journaled tags, a retained backup or a byte-identical copy
of the original) which of the frames a tool write added: until 0.7.56 every write loaded the tag
with the ID3v1 trailer merged in and saved the trailer's comment as that frame.

``library.comment_frames.repair.preview`` plans 1-256 such files: every managed value is the
file's own, read again; the planned frame is removed (exactly its value), and when an earlier save
emptied the trailer's comment it is written back first, exactly the evidence's (setting
``comment_frames_restore_trailer``); the file keeps its path. Write readiness refuses a file its
writer would refuse, and the write is rehearsed in memory. ``.execute`` re-plans (any change
refuses) and writes through the metadata transaction (one approved ``comment-frames`` decision and
execution snapshot per file, journal with the source's tags, verified backup, staged copy,
verification of every managed value, of the frame's absence and of the trailer comment, the
preservation invariant allowing exactly that removal, promotion, projection, Undo per the backup
strategy), isolating a file whose write fails. ``.undo`` restores a repair's files from their
verified backups.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from sqlalchemy.orm import Session

from beatneat.application import run_capacity
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    BulkMetadataMutationExecutor,
)
from beatneat.application.comment_frames import (
    DEFAULT_ITEM_STATUSES,
    REASON_MESSAGES,
    STATUS_MESSAGES,
    STATUSES,
    AuditResult,
    CommentFrameItem,
    FramePlan,
    audit_files,
    summarize,
)
from beatneat.application.credits_audit import (
    copy_candidates,
    credit_files,
    load_write_journal,
)
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.mutation_plan import (
    deserialize_mutation_manifest,
    keep_artist_list_version,
)
from beatneat.application.over_long_paths import (
    KeptPathRefused,
    fit_summary,
    kept_write_target,
)
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.playlists_left import playlists_left_in
from beatneat.application.tool_run_activity import record_left_out
from beatneat.application.write_readiness import (
    planned_path_refusal,
    stored_integrity,
    write_refusal,
)
from beatneat.audio.id3_writer import ExactCredits, ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.automation.credits_operations import check_whole, place_in, read_page, undo_kept
from beatneat.automation.isolated_writes import (
    IsolatedMetadataWriter,
    WriteOutcome,
    no_move_scope,
    stop_document,
    sync_renamed,
)
from beatneat.config import UserSettings
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.comment_frames_repository import (
    COMMENT_FRAMES_CANDIDATE_PREFIX,
    comment_frames_decision_ids,
    record_comment_frames_decision,
)
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.left_out_files import LeftOut
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.genre_policy import genre_write_fields
from beatneat.domain.naming import with_visible_filename

from .serialization import jsonable

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_AUDIT_LIMIT: Final = 1_000
DEFAULT_AUDIT_LIMIT: Final = 200
MAX_REPAIR_FILES: Final = 256
REPORT_CHUNK: Final = 256
_PREVIEW_ACTION: Final = "library.comment_frames.repair.preview"
UNDO_NOTE: Final = (
    "Undo comment-frame repair restores the files from the repair's verified backups. "
    "With Database history only, those backups were released and the repair cannot be "
    "undone."
)


@dataclass(frozen=True, slots=True)
class CommentFrameRepairPlan:
    """One file of a repair: its identity now and the values it is written with."""

    record_id: int
    path: Path
    size_bytes: int
    modified_time_ns: int
    library_root: Path
    values: ManagedID3Values
    target_relative: PureWindowsPath
    plan: FramePlan
    audit: dict[str, Any]

    @property
    def target_path(self) -> Path:
        return self.library_root.joinpath(*self.target_relative.parts)

    def authority(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "plan": self.plan.document(),
            "values": _values_document(self.values),
            "target": str(self.target_path),
        }

    def document(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "target_path": str(self.target_path),
            "changes": self.plan.changes(),
            "evidence": self.audit.get("evidence"),
        }


def _values_document(values: ManagedID3Values) -> dict[str, Any]:
    document: dict[str, Any] = {}
    for name in values.confirmation_fields():
        value = getattr(values, name)
        document[name] = value.document() if hasattr(value, "document") else value
    return document


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()


def _statuses(values: Sequence[str] | None) -> tuple[str, ...]:
    if values is None:
        return DEFAULT_ITEM_STATUSES
    chosen = tuple(dict.fromkeys(str(value) for value in values))
    unknown = [value for value in chosen if value not in STATUSES]
    if not chosen or unknown:
        raise ValueError(f"statuses holds values of: {', '.join(STATUSES)}.")
    return chosen


def _absolute(path: Path) -> Path:
    return Path(path).expanduser().absolute()


def _kind(item: CommentFrameItem) -> str:
    """What a check of a whole scope lists together: "copied" when a repair can remove it."""

    if item.repairable:
        return "copied"
    return " ".join((item.status, item.reason or "", *item.not_repaired))


class CommentFrameOperations:
    """The copied-comment-frame audit and repair behind the service, HTTP, MCP and the CLI."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _settings(self) -> UserSettings:
        return self._service._settings()

    def _audit(
        self, files: Sequence[Any], copies: Mapping[int, list[str]] | None = None
    ) -> AuditResult:
        return audit_files(
            self._service.session_factory,
            files,
            restore_trailer=self._settings().comment_frames_restore_trailer,
            copies_by_size=copies,
        )

    # -- audit ----------------------------------------------------------------------------------

    def audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        folder: Path | None = None,
        statuses: Sequence[str] | None = None,
        limit: int = DEFAULT_AUDIT_LIMIT,
        offset: int = 0,
        report: bool = False,
        progress: Callable[[int, int | None, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        whole: bool = False,
        known_scope: str | None = None,
    ) -> dict[str, Any]:
        """Read-only: one page of written files (or every one, streamed to a report).

        ``is_cancelled`` (0.8.20, internal): as the credits audit's (``read_page``).
        ``whole``, ``folder`` and ``known_scope`` (0.9.9, internal): the desktop's check of every
        file of the scope in one call, as the credits audit's (``check_whole``).
        """

        if not 1 <= limit <= MAX_AUDIT_LIMIT or offset < 0:
            raise ValueError(f"A comment-frame audit page holds 1-{MAX_AUDIT_LIMIT} files.")
        if paths is not None and not paths:
            raise ValueError("Choose at least one file.")
        wanted = _statuses(statuses)
        started = time.monotonic()
        factory = self._service.session_factory
        journal = load_write_journal(factory)
        with factory() as session:
            left_out = LeftOut.of(session)
        files = credit_files(
            factory,
            journal,
            paths=None if paths is None else [_absolute(p) for p in paths],
            folder=None if folder is None else _absolute(folder),
            left_out=left_out,
        )
        if whole:
            offset = place_in(files, offset, known_scope)
        last = None if whole or report else offset + limit
        # Looked up once for every file of this call: each look-up reads the whole Library table.
        copies = copy_candidates(factory, files[0 if report else offset : last])
        if whole:

            def read(chunk: Sequence[Any]) -> tuple[Sequence[Any], dict[str, Any]]:
                part = self._audit(chunk, copies)
                return part.items, summarize(part)

            checked = check_whole(
                files,
                read,
                kind=_kind,
                repairable="copied",
                limit=limit,
                offset=offset,
                progress=progress,
                is_cancelled=is_cancelled,
                text="Comment frames compared.",
                left_out=left_out,
            )
            return {**checked, "undo": {"available": undo_kept(self._settings())}}
        journal_seconds = time.monotonic() - started
        report_document: dict[str, Any] | None = None
        cancelled = False
        if report:
            result = AuditResult(items=[])
            for start in range(0, len(files), REPORT_CHUNK):
                part = self._audit(files[start : start + REPORT_CHUNK], copies)
                result.items.extend(part.items)
                result.files_audited += part.files_audited
                result.files_without_frame += part.files_without_frame
                result.files_not_id3 += part.files_not_id3
                if progress is not None:
                    progress(result.files_audited, len(files), "Comment frames compared.")
            report_document = self._write_report(result, wanted)
            page_files = files
        else:
            page_files, parts, cancelled = read_page(
                files[offset : offset + limit],
                lambda chunk: [self._audit(chunk, copies)],
                progress=progress,
                is_cancelled=is_cancelled,
                text="Comment frames compared.",
            )
            result = AuditResult(items=[])
            for part in parts:
                result.items.extend(part.items)
                result.files_audited += part.files_audited
                result.files_without_frame += part.files_without_frame
                result.files_not_id3 += part.files_not_id3
        selected = [item for item in result.items if item.status in wanted]
        documents = [item.document() for item in selected[:limit]]
        next_offset = offset + len(page_files)
        return {
            "items": documents,
            "count": len(documents),
            "matching": len(selected),
            "written_files_total": len(files),
            "left_out": left_out.document(),
            "scanned": len(page_files),
            "offset": 0 if report else offset,
            "limit": limit,
            "next_offset": None if report or next_offset >= len(files) else next_offset,
            "statuses": list(wanted),
            "summary": summarize(result),
            "summary_scope": "library" if report else "paths" if paths is not None else "page",
            "status_messages": STATUS_MESSAGES,
            "reason_messages": REASON_MESSAGES,
            "journal": {
                "writes_read": journal.writes_read,
                "undone_writes": journal.undone,
                "written_paths": len(journal.by_target),
            },
            "report": report_document,
            "performance": {
                "journal_seconds": round(journal_seconds, 3),
                "elapsed_seconds": round(time.monotonic() - started, 3),
            },
            "read_only": True,
            "next_action": _PREVIEW_ACTION if any(item.repairable for item in selected) else None,
            **({"cancelled": True} if not report and cancelled else {}),
        }

    def _write_report(self, result: AuditResult, wanted: Sequence[str]) -> dict[str, Any]:
        directory = self._service.paths.data_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"comment-frames-{stamp}-{uuid4().hex[:8]}.jsonl"
        written = 0
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps({"kind": "header", "statuses": list(wanted)}) + "\n")
            for item in result.items:
                if item.status not in wanted:
                    continue
                stream.write(
                    json.dumps({"kind": "file", **item.document()}, ensure_ascii=False) + "\n"
                )
                written += 1
            stream.write(
                json.dumps({"kind": "summary", "summary": summarize(result)}, ensure_ascii=False)
                + "\n"
            )
        return {"path": str(path), "format": "jsonl", "files_written": written}

    # -- repair: plan ---------------------------------------------------------------------------

    def _plan(self, *, paths: Sequence[Path]) -> dict[str, Any]:
        if not 1 <= len(paths) <= MAX_REPAIR_FILES:
            raise ValueError(f"A comment-frame repair names 1-{MAX_REPAIR_FILES} files.")
        settings = self._settings()
        if not settings.backup_directory:
            raise ValueError("Choose a backup directory in Safety settings first.")
        backup_root = Path(settings.backup_directory).expanduser().resolve(strict=False)
        factory = self._service.session_factory
        requested = {normalize_path(_absolute(path)): _absolute(path) for path in paths}
        journal = load_write_journal(factory)
        files = credit_files(factory, journal, paths=list(requested.values()))
        found = {normalize_path(item.path) for item in files}
        refused: list[dict[str, Any]] = [
            {
                "path": str(path),
                "reason": "not_written_by_the_tool",
                "message": (
                    "The file is not a current inventory file that a committed BeatNeat "
                    "write produced."
                ),
            }
            for key, path in requested.items()
            if key not in found
        ]
        result = self._audit(files)
        audited = {normalize_path(item.path) for item in result.items}
        skipped: list[dict[str, Any]] = [
            {
                "path": str(item.path),
                "reason": "no_copied_frame",
                "message": "The file holds no COMM:ID3v1 Comment:eng frame (or is not MP3/MP2).",
            }
            for item in files
            if normalize_path(item.path) not in audited
        ]
        with factory() as session:
            roots = RootRepository(session).list_roots()
        integrity = stored_integrity(factory, (item.record_id for item in result.items))

        def plan_one(item: CommentFrameItem) -> CommentFrameRepairPlan | dict[str, Any]:
            return self._plan_file(
                item,
                roots=roots,
                settings=settings,
                integrity=integrity.get(item.record_id, (None, None)),
            )

        candidates = [item for item in result.items if item.repairable]
        outcomes = iter(list(ordered_reads(plan_one, candidates, thread_name_prefix="frames")))
        plans: list[CommentFrameRepairPlan] = []
        for item in result.items:
            if not item.repairable:
                codes = [code for code in (item.reason, *item.not_repaired) if code]
                entry = {
                    "path": str(item.path),
                    "reason": item.status if not codes else codes[0],
                    "status": item.status,
                    "message": REASON_MESSAGES.get(codes[0], STATUS_MESSAGES[item.status])
                    if codes
                    else STATUS_MESSAGES[item.status],
                }
                (skipped if item.status == "already_present" else refused).append(entry)
                continue
            outcome = next(outcomes)
            if isinstance(outcome, CommentFrameRepairPlan):
                plans.append(outcome)
            else:
                refused.append(outcome)
        authority = {
            "operation": "library.comment_frames.repair",
            "backup_root": str(backup_root),
            "files": [plan.authority() for plan in plans],
        }
        return {
            "files": plans,
            "authority": authority,
            "confirmation_id": _digest(authority) if plans else None,
            "refused": refused,
            "skipped": skipped,
            "backup_root": backup_root,
            "settings": settings,
        }

    def _plan_file(
        self,
        item: CommentFrameItem,
        *,
        roots: Sequence[Any],
        settings: UserSettings,
        integrity: tuple[str | None, str | None],
    ) -> CommentFrameRepairPlan | dict[str, Any]:
        path = item.path
        plan = item.plan
        if plan is None:
            raise AssertionError("a planned item carries its repair plan")

        def refuse(reason: str, message: str) -> dict[str, Any]:
            return {"path": str(path), "reason": reason, "message": message}

        try:
            stat = path.stat()
        except OSError:
            return refuse("unavailable", "The file is not available.")
        inspection = inspect_media(path)
        if inspection.status == "error":
            return refuse("unreadable", inspection.error_message or "The tags could not be read.")
        try:
            now = path.stat()
        except OSError:
            return refuse("unavailable", "The file is not available.")
        if now.st_mtime_ns != stat.st_mtime_ns or now.st_size != stat.st_size:
            return refuse("changing", "The file changed while it was read; try again.")
        metadata = inspection.metadata
        artist = "; ".join(metadata.artists) or None
        if not metadata.title or not artist:
            return refuse(
                "missing_title_or_artist", "A repair write needs the file's title and artist."
            )
        library_root = containing_mutation_root(path, roots, settings)
        if library_root is None:
            return refuse(
                "outside_library_root", "The file must belong to an available saved library root."
            )
        try:
            values = ManagedID3Values(
                title=metadata.title,
                keep_artist_list_version=keep_artist_list_version(path, settings),
                artist=artist,
                album_artist=metadata.album_artist,
                album=metadata.album,
                track_number=metadata.track_number,
                track_total=metadata.track_total,
                disc_number=metadata.disc_number,
                disc_total=metadata.disc_total,
                date=metadata.date,
                **genre_write_fields(
                    self._service._genre_policy(),
                    metadata,
                    several_format=self._service._settings().genre_multi_value_format,
                ),
                # Not managed: the credits frames stay exactly as they are.
                composer=None,
                producer=None,
                publisher=None,
                exact_credits=(
                    None
                    if plan.restore_trailer_comment is None
                    else ExactCredits(id3v1_comment=plan.restore_trailer_comment)
                ),
                remove_copied_v1_comment=plan.value,
            )
        except (TypeError, ValueError) as exc:
            return refuse(
                "not_writable",
                f"A current value cannot be written back exactly ({exc}); fix it in Review.",
            )
        # The staged copy's own checks, rehearsed in memory with exactly these values (0.7.55):
        # a frame changed since the audit, or a trailer without the comment, is refused here.
        refusal = write_refusal(
            path,
            integrity_state=integrity[0],
            integrity_findings=integrity[1],
            values=values,
            rehearse=settings.rehearse_tag_writes,
        )
        if refusal is not None:
            return refusal.document(path)
        relative = with_visible_filename(PureWindowsPath(*path.relative_to(library_root).parts))
        if library_root.joinpath(*relative.parts) != path:
            return refuse(
                "hidden_name", "The file's name starts with '.'; rename it before repairing it."
            )
        # 0.8.x (unreleased): a path too long to keep is renamed to fit or skipped
        # (over_long_paths); an unsafe one is refused, this file only.
        try:
            relative = kept_write_target(
                path,
                library_root,
                values,
                settings,
                session_factory=self._service.session_factory,
            ).relative
        except KeptPathRefused as kept_refusal:
            return kept_refusal.document(path)
        # 0.7.60: every path the in-place write would create within the file-system limits.
        backup_root = settings_backup_root(settings)
        if backup_root is not None:
            path_refusal = planned_path_refusal(
                path,
                target=library_root.joinpath(*relative.parts),
                backup_root=backup_root,
                max_path=settings_max_path(settings),
            )
            if path_refusal is not None:
                return path_refusal.document(path)
        return CommentFrameRepairPlan(
            record_id=item.record_id,
            path=path,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            library_root=library_root,
            values=values,
            target_relative=relative,
            plan=plan,
            audit=item.document(),
        )

    # -- repair: preview, execute ---------------------------------------------------------------

    def preview(self, *, paths: Sequence[Path]) -> dict[str, Any]:
        """Plan 1-256 written files and bind the plan into a confirmation id (read-only)."""

        return self._preview_document(self._plan(paths=paths))

    def _preview_document(self, planned: dict[str, Any]) -> dict[str, Any]:
        files = cast(list[CommentFrameRepairPlan], planned["files"])
        capacity = self._service._recovery_capacity(
            cast(Path, planned["backup_root"]),
            planned_file_count=len(files),
            planned_bytes=sum(plan.size_bytes for plan in files),
            reserve=False,
        )
        restored = sum(1 for plan in files if plan.plan.restore_trailer_comment is not None)
        return {
            **run_capacity.repair_fields(planned, planned["confirmation_id"], capacity),
            "files": [plan.document() for plan in files],
            "file_count": len(files),
            "frames_removed": len(files),
            "trailer_comments_restored": restored,
            "refused": planned["refused"],
            "refused_count": len(planned["refused"]),
            # 0.8.x (unreleased; over_long_paths): files renamed to fit, files skipped.
            **fit_summary([plan.document() for plan in files], planned["refused"]),
            "refused_by_reason": _counts(planned["refused"]),
            "skipped": planned["skipped"][:256],
            "skipped_count": len(planned["skipped"]),
            "path_changes": [],
            "recovery_capacity": jsonable(capacity),
            "undo": {
                "available": undo_kept(cast(UserSettings, planned["settings"])),
                "note": UNDO_NOTE,
            },
        }

    def execute(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path],
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Re-plan, refuse on change, remove the copied frames, isolating a failing file."""

        planned = self._plan(paths=paths)
        preview = self._preview_document(planned)
        if run_capacity.repair_token(preview) is None:
            raise ValueError("Nothing to repair; no file was written.")
        if confirmation_id != run_capacity.repair_token(preview):
            raise ValueError(
                "The files or their comment frames changed since the preview; nothing was "
                "written. Preview again."
            )
        files = cast(list[CommentFrameRepairPlan], planned["files"])
        settings = cast(UserSettings, planned["settings"])
        backup_root = cast(Path, planned["backup_root"])
        with run_capacity.allowed_for_run(preview.get("raise_limits")):
            self._service._require_recovery_capacity(
                self._service._recovery_capacity(
                    backup_root,
                    planned_file_count=len(files),
                    planned_bytes=sum(plan.size_bytes for plan in files),
                )
            )
        operation_id = uuid4().hex
        try:
            outcome = self._writer().write_isolating(files, backup_root, settings, progress)
        except (MetadataMutationError, BulkMetadataMutationError) as exc:
            outcome = WriteOutcome(stop=stop_document(exc, recovery_required=False))
        written = outcome.written
        failures = outcome.failure_details()
        unwritten = len(outcome.failed_files) + len(outcome.not_written)
        bulk_id = written.get("bulk_operation_id")
        file_ids = list(written["file_operation_ids"])
        undo_id = bulk_id if isinstance(bulk_id, str) and bulk_id else (file_ids or [None])[0]
        status = "failed" if not written["files"] else "partial" if unwritten else "completed"
        return {
            "operation_id": operation_id,
            "status": status,
            "message": None if outcome.stop is None else outcome.stop.get("message"),
            "files": written["files"],
            "file_count": len(written["files"]),
            "file_operation_ids": file_ids,
            "bulk_operation_id": bulk_id,
            **failures,
            "refused": planned["refused"],
            # 0.8.x (unreleased, migration 0086): Activity's row of the files left out.
            "activity_operation_id": record_left_out(
                self._service.session_factory,
                tool="Comment cleanup",
                items=[*planned["refused"], *outcome.failed_files],
            ),
            # 0.8.x (unreleased): Plex indexes the files renamed to fit.
            "plex_sync": sync_renamed(self._service, written),
            "skipped_count": len(planned["skipped"]),
            "backup_retained": undo_kept(settings),
            "undo": {
                "available": bool(written["files"]) and undo_kept(settings),
                "operation_id": undo_id,
                "kind": "bulk" if bulk_id else "single" if file_ids else None,
                "note": UNDO_NOTE,
            },
        }

    def _writer(self) -> IsolatedMetadataWriter:
        def record(
            session: Session,
            plan: CommentFrameRepairPlan,
            batch_id: str,
            decision_id: str,
            candidate_id: str,
        ) -> None:
            record_comment_frames_decision(
                session,
                path=plan.path,
                values=plan.values,
                batch_id=batch_id,
                decision_id=decision_id,
                candidate_id=candidate_id,
            )

        # Each failing file is isolated on its own: a refused frame names that file's frame,
        # not a pattern other files share (no failure class).
        return IsolatedMetadataWriter(
            self._service,
            candidate_prefix=COMMENT_FRAMES_CANDIDATE_PREFIX,
            record_decision=record,
            move_scope=no_move_scope,
        )

    # -- Undo ------------------------------------------------------------------------------------

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Restore one repair's files (the result's ``undo.operation_id``) from their backups."""

        operation = str(operation_id).strip()
        if len(operation) != 32 or any(char not in "0123456789abcdef" for char in operation):
            raise ValueError("Undo names a repair's 32-hex undo.operation_id.")
        factory = self._service.session_factory
        file_events = FileTransactionEventStore(factory).load_transaction(operation)
        if file_events:
            if file_events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                raise ValueError("Only a committed repair write can be undone.")
            manifest_document = file_events[-1].payload.get("manifest_document")
            decision_ids = [deserialize_mutation_manifest(str(manifest_document)).decision_id]
            kind = "single"
        else:
            bulk_events = BulkFileTransactionEventStore(factory).load_transaction(operation)
            if not bulk_events:
                raise ValueError("Undo names the undo.operation_id of a comment-frame repair.")
            receipt = BulkMetadataMutationExecutor(
                event_store=BulkFileTransactionEventStore(factory),
                file_event_store=FileTransactionEventStore(factory),
                project=FileProjectionService(session_factory=factory).project,
            ).receipt_for_operation(operation)
            decision_ids = [member.manifest.decision_id for member in receipt.member_receipts]
            kind = "bulk"
        with factory() as session:
            repair_decisions = comment_frames_decision_ids(session, decision_ids)
        if not decision_ids or set(decision_ids) != repair_decisions:
            raise ValueError(
                "Choose Undo for the original write. The selected item is not a "
                "comment-frame repair."
            )
        if kind == "bulk":
            restored = self._service.undo_bulk_review_apply(operation)
            receipts = cast(list[dict[str, Any]], restored.get("member_receipts", []))
        else:
            restored = self._service.undo_review_apply(operation)
            receipts = [restored]
        paths = [
            str(cast(dict[str, Any], item.get("parent_receipt") or {}).get("source_path") or "")
            for item in receipts
        ]
        return {
            "operation_id": operation,
            "kind": kind,
            "restored_count": len(receipts),
            "restored": [path for path in paths if path],
            **playlists_left_in([restored]),
            "undo": restored,
        }


def _counts(entries: Sequence[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entry in entries:
        reason = str(entry.get("reason"))
        counts[reason] = counts.get(reason, 0) + 1
    return dict(sorted(counts.items()))


__all__ = [
    "MAX_REPAIR_FILES",
    "UNDO_NOTE",
    "CommentFrameOperations",
    "CommentFrameRepairPlan",
]
