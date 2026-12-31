"""MusicBrainz release identity of written files: audit and repair, for every interface (0.7.50).

``library.release_ids.audit`` (read-only) finds the files BeatNeat wrote whose MusicBrainz
identifiers disagree with the album it wrote (``application/release_id_audit``): a write that
chose a MusicBrainz release while the file names another one (``set_release``), a write that
moved the file to another album without one while the file still names its former release
(``remove_stale``, or ``unverified`` when nothing tells which album that release is), and groups
of files that share one release but carry different albums.

``library.release_ids.repair.preview`` plans 1-256 such files: every managed value is the file's
own, read again; only the MusicBrainz identifiers change (the audit's plan); the file keeps its
path. 0.9.9: the album and the album artist are read from the file for the audit, for the plan and
once more right before the write; a file that names another album by then is left out. It refuses
a file its format writer would refuse (write readiness, 0.7.48) and binds every file's path, size,
modification time, values and identifiers into a confirmation id.
``.execute`` re-plans and refuses on any difference, then writes through the metadata
transaction (one approved ``release-ids`` decision and execution snapshot per file, journal,
verified backup, staged copy, verification of every managed value and identifier, promotion,
projection, Undo), isolating a file whose write fails (``automation/isolated_writes``). With
``check_plex_albums`` it then lists the Plex duplicate-album groups of the repaired files and
which of them the 0.7.44 rules now consolidate (``plex.album_duplicates.consolidate`` merges
them on confirmation). ``.undo`` restores a repair's files from their verified backups.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable, Sequence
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
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.metadata_mutation import MetadataMutationError, receipt_from_event
from beatneat.application.mutation_plan import keep_artist_list_version
from beatneat.application.over_long_paths import (
    KeptPathRefused,
    fit_summary,
    kept_write_target,
)
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.playlists_left import playlists_left_in
from beatneat.application.plex_integration import PlexIntegrationError, normalize_plex_path
from beatneat.application.release_id_audit import (
    AUDIT_STATUSES,
    DEFAULT_ITEM_STATUSES,
    REPAIRABLE_STATUSES,
    STATUS_MESSAGES,
    AuditItem,
    WriteIndex,
    audit_files,
    load_write_index,
    mark_conflict_groups,
    summarize,
    written_files,
)
from beatneat.application.tool_run_activity import record_left_out
from beatneat.application.write_readiness import (
    planned_path_refusal,
    stored_integrity,
    write_refusal,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.audio.release_identity import TAG_SYSTEM_KEYS, AlbumTags, read_album_tags
from beatneat.automation.chunked_runs import chunk_fields, chunked_write, undo_run
from beatneat.automation.credits_operations import place_in, read_page, scope_id, undo_kept
from beatneat.automation.isolated_writes import (
    IsolatedMetadataWriter,
    WriteOutcome,
    check_unread_moves,
    no_move_scope,
    stop_document,
    sync_renamed,
)
from beatneat.config import UserSettings
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.left_out_files import LeftOut
from beatneat.db.release_identity_repository import (
    RELEASE_IDS_CANDIDATE_PREFIX,
    record_release_ids_decision,
    release_ids_decision_ids,
)
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.genre_policy import GenrePolicy, genre_write_fields
from beatneat.domain.naming import with_visible_filename
from beatneat.domain.release_identity import FIELD_LABELS, MusicBrainzTags

from .plex_post_write import failure_document, read_retry_document, unavailable_cause
from .serialization import jsonable

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_AUDIT_LIMIT: Final = 1_000
DEFAULT_AUDIT_LIMIT: Final = 200
MAX_REPAIR_FILES: Final = 256
MAX_PLEX_ARTISTS: Final = 100
REPORT_CHUNK: Final = 256
# Files read between two chances to stop: a whole number of rounds of the eight parallel readers,
# large enough that the chunks cost little (one short read per file) and a stop stays quick.
CHECK_CHUNK: Final = 64
# Files with nothing to repair: a check of a whole scope counts all and lists the first of them.
# A file of another album since is right too: the person chose that album.
_RIGHT: Final = frozenset({"ok", "not_album_write", "changed_since_write"})
_PREVIEW_ACTION: Final = "library.release_ids.repair.preview"

UNDO_NOTE: Final = (
    "Undo a release identity repair to restore its files from verified backups. With "
    "Database history only, those backups were released and the repair cannot be undone."
)
PLEX_NOTE: Final = (
    "Plex reads the changed files at the next scan. Titles, artists and albums stay as "
    "they are, so no sync is needed. Use the Plex duplicate-album check to find "
    "containers still separated because of their earlier release IDs. Preview and confirm "
    "consolidation for groups it proves can merge."
)


@dataclass(frozen=True, slots=True)
class RepairPlan:
    """One file of a repair: what it carries now and the identifiers it is written with."""

    record_id: int
    path: Path
    size_bytes: int
    modified_time_ns: int
    library_root: Path
    values: ManagedID3Values
    target_relative: PureWindowsPath
    status: str
    changes: tuple[dict[str, Any], ...]
    audit: dict[str, Any]
    # What the file said of its album when it was planned.
    album_tags: AlbumTags

    @property
    def target_path(self) -> Path:
        return self.library_root.joinpath(*self.target_relative.parts)

    @property
    def musicbrainz(self) -> MusicBrainzTags:
        return cast(MusicBrainzTags, self.values.musicbrainz)

    def authority(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "status": self.status,
            "musicbrainz": self.musicbrainz.document(),
            "values": _values_document(self.values),
            "target": str(self.target_path),
        }

    def document(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "target_path": str(self.target_path),
            "status": self.status,
            "changes": list(self.changes),
            "managed": self.musicbrainz.document(),
            "album": self.values.album,
            "release_context": self.audit.get("release_context"),
            "evidence": self.audit.get("evidence"),
            "release_group_conflict": self.audit.get("release_group_conflict"),
        }


def _values_document(values: ManagedID3Values) -> dict[str, Any]:
    return {
        name: getattr(values, name)
        for name in values.confirmation_fields()
        if name != "musicbrainz"
    }


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()


def _statuses(values: Sequence[str] | None) -> tuple[str, ...]:
    if values is None:
        return DEFAULT_ITEM_STATUSES
    chosen = tuple(dict.fromkeys(str(value) for value in values))
    unknown = [value for value in chosen if value not in AUDIT_STATUSES]
    if not chosen or unknown:
        raise ValueError(f"statuses holds values of: {', '.join(AUDIT_STATUSES)}.")
    return chosen


class ReleaseIdOperations:
    """Audit, repair (preview, execute, Undo) of written files' MusicBrainz identifiers."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _settings(self) -> UserSettings:
        return self._service._settings()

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

        With ``is_cancelled`` (internal: the desktop's Pause and Cancel) the files are read in
        small chunks and the page stops between two of them. The result then holds what was read,
        ``cancelled`` is true and ``next_offset`` is the first file not read.

        ``whole`` (0.9.9, internal: the desktop's check) reads every file of the scope from
        ``offset`` on in one call, so the write journal is loaded once and the counts are those
        of the whole scope. Every file that needs attention is listed; ``limit`` bounds only the
        files that are already right. ``undo``, ``scope_id`` and ``known_scope`` are as in the
        credits audit, and ``progress`` counts from the first file of the scope. ``left_out``
        counts the files the last scan did not find or could not read, as in the credits audit.
        """

        if not 1 <= limit <= MAX_AUDIT_LIMIT or offset < 0:
            raise ValueError(f"A release-id audit page holds 1-{MAX_AUDIT_LIMIT} files.")
        if paths is not None and not paths:
            raise ValueError("Choose at least one file.")
        wanted = _statuses(statuses)
        started = time.monotonic()
        factory = self._service.session_factory
        index = load_write_index(factory)
        with factory() as session:
            left_out = LeftOut.of(session)
        files = written_files(
            factory,
            index,
            paths=None if paths is None else [_absolute(path) for path in paths],
            folder=None if folder is None else _absolute(folder),
            left_out=left_out,
        )
        index_seconds = time.monotonic() - started
        report_document: dict[str, Any] | None = None
        cancelled = False
        if whole:
            offset = place_in(files, offset, known_scope)

        def page_progress(read: int, total: int | None, said: str) -> None:
            if progress is None:
                return
            left = left_out.unread
            if whole:
                progress(left + offset + read, left + len(files), said)
            else:
                progress(read, total, said)

        if report:
            items, report_document = self._write_report(
                index, files, wanted, progress=progress, is_cancelled=is_cancelled
            )
            page_files = files
        else:
            page_files, items, cancelled = read_page(
                files[offset:] if whole else files[offset : offset + limit],
                lambda chunk: audit_files(factory, index, chunk),
                progress=page_progress,
                is_cancelled=is_cancelled,
                text="Release identifiers read.",
                size=CHECK_CHUNK,
            )
        groups = mark_conflict_groups(items)
        selected = [item for item in items if item.status in wanted]
        if whole:
            right = [item for item in selected if item.status in _RIGHT][:limit]
            listed = [item for item in selected if item.status not in _RIGHT] + right
        else:
            listed = selected[:limit]
        documents = [item.document() for item in listed]
        next_offset = offset + len(page_files)
        return {
            "items": documents,
            "count": len(documents),
            "matching": len(selected),
            "written_files_total": len(files),
            "left_out": left_out.document(named=whole),
            "scanned": len(page_files),
            "offset": 0 if report else offset,
            "limit": limit,
            "next_offset": None if report or next_offset >= len(files) else next_offset,
            "statuses": list(wanted),
            "summary": summarize(items, groups),
            "summary_scope": (
                "library"
                if report
                else "paths"
                if paths is not None
                else "scope"
                if whole
                else "page"
            ),
            "conflict_groups": groups[:200],
            "conflict_group_count": len(groups),
            "status_messages": STATUS_MESSAGES,
            "journal": {
                "writes_read": index.writes_read,
                "undone_writes": index.undone,
                "written_paths": len(index.by_target),
            },
            "report": report_document,
            "format_keys": TAG_SYSTEM_KEYS,
            "performance": {
                "journal_seconds": round(index_seconds, 3),
                "elapsed_seconds": round(time.monotonic() - started, 3),
            },
            "read_only": True,
            "next_action": _PREVIEW_ACTION if any(item.repairable for item in selected) else None,
            **({"undo": {"available": undo_kept(self._settings())}} if whole else {}),
            **({"scope_id": scope_id(files)} if whole and cancelled else {}),
            **({"cancelled": True} if cancelled else {}),
        }

    def _write_report(
        self,
        index: WriteIndex,
        files: Sequence[Any],
        wanted: Sequence[str],
        *,
        progress: Callable[[int, int | None, str], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[list[AuditItem], dict[str, Any]]:
        """Audit every written file and stream it to ``<data>/reports/release-ids-*.jsonl``."""

        directory = self._service.paths.data_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"release-ids-{stamp}-{uuid4().hex[:8]}.jsonl"
        items: list[AuditItem] = []
        for start in range(0, len(files), REPORT_CHUNK):
            if is_cancelled is not None and is_cancelled():
                break
            items.extend(
                audit_files(
                    self._service.session_factory,
                    index,
                    files[start : start + REPORT_CHUNK],
                    is_cancelled=is_cancelled,
                )
            )
            if progress is not None:
                progress(len(items), len(files), "Release identifiers read.")
        groups = mark_conflict_groups(items)
        written = 0
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(
                json.dumps({"kind": "header", "statuses": list(wanted)}, ensure_ascii=False) + "\n"
            )
            for item in items:
                if item.status not in wanted:
                    continue
                stream.write(
                    json.dumps({"kind": "file", **item.document()}, ensure_ascii=False, default=str)
                    + "\n"
                )
                written += 1
            for group in groups:
                stream.write(
                    json.dumps({"kind": "conflict_group", **group}, ensure_ascii=False) + "\n"
                )
            stream.write(
                json.dumps(
                    {
                        "kind": "summary",
                        "files_written": written,
                        "summary": summarize(items, groups),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        return items, {"path": str(path), "format": "jsonl", "files_written": written}

    # -- repair: plan ---------------------------------------------------------------------------

    def _plan(self, *, paths: Sequence[Path], include_unverified: bool) -> dict[str, Any]:
        if not 1 <= len(paths) <= MAX_REPAIR_FILES:
            raise ValueError(f"A release-identity repair names 1-{MAX_REPAIR_FILES} files.")
        settings = self._settings()
        if not settings.backup_directory:
            raise ValueError("Choose a backup directory in Safety settings first.")
        backup_root = Path(settings.backup_directory).expanduser().resolve(strict=False)
        factory = self._service.session_factory
        requested = {normalize_path(_absolute(path)): _absolute(path) for path in paths}
        index = load_write_index(factory)
        files = written_files(factory, index, paths=list(requested.values()))
        found = {normalize_path(item.path) for item in files}
        refused: list[dict[str, Any]] = [
            {
                "path": str(path),
                "reason": "not_written_by_the_tool",
                "message": (
                    "The file is not a current inventory file that a committed BeatNeat "
                    "metadata write produced."
                ),
            }
            for key, path in requested.items()
            if key not in found
        ]
        items = audit_files(factory, index, files)
        mark_conflict_groups(items)
        with factory() as session:
            roots = RootRepository(session).list_roots()
        integrity = stored_integrity(factory, (item.written.record_id for item in items))
        allowed = set(REPAIRABLE_STATUSES) | ({"unverified"} if include_unverified else set())

        def planned(item: AuditItem) -> bool:
            return item.status in allowed and item.plan is not None and item.plan.tags is not None

        def plan_one(item: AuditItem) -> RepairPlan | dict[str, Any]:
            return self._plan_file(
                item,
                roots=roots,
                settings=settings,
                integrity=integrity.get(item.written.record_id, (None, None)),
            )

        # 0.7.57: each file is read and rehearsed in bounded parallel lanes; the outcomes are
        # taken in the files' order, as the serial loop took them.
        candidates = [item for item in items if planned(item)]
        outcomes = iter(list(ordered_reads(plan_one, candidates, thread_name_prefix="release-ids")))
        plans: list[RepairPlan] = []
        skipped: list[dict[str, Any]] = []
        for item in items:
            path = item.written.path
            if not planned(item):
                entry = {
                    "path": str(path),
                    "reason": item.status,
                    "message": item.reason,
                }
                (skipped if item.status in {"ok", "not_album_write"} else refused).append(entry)
                continue
            outcome = next(outcomes)
            if isinstance(outcome, RepairPlan):
                plans.append(outcome)
            else:
                refused.append(outcome)
        authority = {
            "operation": "library.release_ids.repair",
            "backup_root": str(backup_root),
            "include_unverified": include_unverified,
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
        item: AuditItem,
        *,
        roots: Sequence[Any],
        settings: UserSettings,
        integrity: tuple[str | None, str | None],
    ) -> RepairPlan | dict[str, Any]:
        path = item.written.path

        def refuse(reason: str, message: str) -> dict[str, Any]:
            return {"path": str(path), "reason": reason, "message": message}

        if item.plan is None or item.plan.tags is None:
            raise AssertionError("a planned item carries its tag plan")
        try:
            stat = path.stat()
        except OSError:
            return refuse("unavailable", "The file is not available.")
        inspection = inspect_media(path)
        if inspection.status == "error":
            return refuse("unreadable", inspection.error_message or "The tags could not be read.")
        album_tags = read_album_tags(path)
        try:
            now = path.stat()
        except OSError:
            return refuse("unavailable", "The file is not available.")
        metadata = inspection.metadata
        if (
            now.st_mtime_ns != stat.st_mtime_ns
            or now.st_size != stat.st_size
            or album_tags is None
            or album_tags != item.now
            or (metadata.album, metadata.album_artist)
            != (album_tags.album, album_tags.album_artist)
        ):
            return refuse("changing", "The file changed while it was read; try again.")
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
        if metadata.date is not None and not 4 <= len(metadata.date) <= 10:
            return refuse("not_writable", "The file's date cannot be recorded exactly.")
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
                # 0.8.21, ruling (dm): never a junk genre.
                **genre_write_fields(
                    GenrePolicy.from_settings(settings),
                    metadata,
                    several_format=settings.genre_multi_value_format,
                ),
                # Not managed (None): the composer, producer and publisher frames stay as
                # they are, byte for byte.
                composer=None,
                producer=None,
                publisher=None,
                musicbrainz=item.plan.tags,
            )
        except (TypeError, ValueError) as exc:
            return refuse(
                "not_writable",
                f"A current value cannot be written back exactly ({exc}); fix it in Review.",
            )
        # 0.7.48: never bind a file its format writer would refuse.
        # 0.7.55: and the staged copy's tag checks, rehearsed in memory with these values.
        refusal = write_refusal(
            path,
            integrity_state=integrity[0],
            integrity_findings=integrity[1],
            values=values,
            rehearse=settings.rehearse_tag_writes,
        )
        if refusal is not None:
            return refusal.document(path)
        # The repair never moves a file: its current (visible) name is kept.
        relative = with_visible_filename(PureWindowsPath(*path.relative_to(library_root).parts))
        if library_root.joinpath(*relative.parts) != path:
            return refuse(
                "hidden_name",
                "The file's name starts with '.'; rename it before repairing its identifiers.",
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
        changes = tuple(item.plan.tags.changes(item.plan.current))
        return RepairPlan(
            record_id=item.written.record_id,
            path=path,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            library_root=library_root,
            values=values,
            target_relative=relative,
            status=item.status,
            changes=changes,
            audit=item.document(),
            album_tags=album_tags,
        )

    # -- repair: preview, execute ---------------------------------------------------------------

    def preview(
        self,
        *,
        paths: Sequence[Path],
        include_unverified: bool = False,
        check_plex_albums: bool = True,
    ) -> dict[str, Any]:
        """Plan 1-256 written files and bind the plan into a confirmation id (read-only)."""

        planned = self._plan(paths=paths, include_unverified=include_unverified)
        return self._preview_document(planned, check_plex_albums=check_plex_albums)

    def _preview_document(
        self, planned: dict[str, Any], *, check_plex_albums: bool
    ) -> dict[str, Any]:
        files = cast(list[RepairPlan], planned["files"])
        capacity = self._service._recovery_capacity(
            cast(Path, planned["backup_root"]),
            planned_file_count=len(files),
            planned_bytes=sum(plan.size_bytes for plan in files),
            reserve=False,
        )
        authority = dict(planned["authority"])
        authority["check_plex_albums"] = check_plex_albums
        confirmation_id = _digest(authority) if planned["confirmation_id"] is not None else None
        fields = Counter(change["field"] for plan in files for change in plan.changes)
        return {
            **run_capacity.repair_fields(planned, confirmation_id, capacity),
            "files": [plan.document() for plan in files],
            "file_count": len(files),
            "by_status": dict(sorted(Counter(plan.status for plan in files).items())),
            "fields_changed": {
                name: {"label": FIELD_LABELS[name], "files": count}
                for name, count in sorted(fields.items())
            },
            "refused": planned["refused"],
            "refused_count": len(planned["refused"]),
            # 0.8.x (unreleased; over_long_paths): files renamed to fit, files skipped.
            **fit_summary([plan.document() for plan in files], planned["refused"]),
            "refused_by_reason": dict(
                sorted(Counter(str(item.get("reason")) for item in planned["refused"]).items())
            ),
            "skipped": planned["skipped"][:256],
            "skipped_count": len(planned["skipped"]),
            "include_unverified": bool(planned["authority"]["include_unverified"]),
            "check_plex_albums": check_plex_albums,
            "path_changes": [],
            "recovery_capacity": jsonable(capacity),
            "fields_written": ["musicbrainz"],
            "format_keys": TAG_SYSTEM_KEYS,
            "undo": {
                "available": undo_kept(cast(UserSettings, planned["settings"])),
                "note": UNDO_NOTE,
            },
            "plex_note": PLEX_NOTE,
        }

    def execute(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path],
        include_unverified: bool = False,
        check_plex_albums: bool = True,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Re-plan, refuse on change, write the identifiers, isolating a failing file."""

        planned = self._plan(paths=paths, include_unverified=include_unverified)
        preview = self._preview_document(planned, check_plex_albums=check_plex_albums)
        if run_capacity.repair_token(preview) is None:
            raise ValueError("Nothing to repair; no file was written.")
        if confirmation_id != run_capacity.repair_token(preview):
            raise ValueError(
                "The files or their identifiers changed since the preview; nothing was written. "
                "Preview again."
            )
        files = cast(list[RepairPlan], planned["files"])
        settings = cast(UserSettings, planned["settings"])
        backup_root = cast(Path, planned["backup_root"])
        check_unread_moves(self._service, files)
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
            outcome = self._writer().write_isolating(
                files,
                backup_root,
                settings,
                progress,
                **chunked_write(self._service, "release-ids", is_cancelled),
            )
        except (MetadataMutationError, BulkMetadataMutationError) as exc:
            outcome = WriteOutcome(stop=stop_document(exc, recovery_required=False))
        written = outcome.written
        failures = outcome.failure_details()
        unwritten = len(outcome.failed_files) + len(outcome.not_written)
        targets = [Path(item["target"]) for item in written["files"]]
        plex_albums: dict[str, Any] | None = None
        if check_plex_albums and targets:
            plex_albums = self._plex_album_groups(targets)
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
            **chunk_fields(outcome),
            **failures,
            "refused": planned["refused"],
            # 0.8.x (unreleased, migration 0086): Activity's row of the files left out.
            "activity_operation_id": record_left_out(
                self._service.session_factory,
                tool="Release ID repair",
                items=[*planned["refused"], *outcome.failed_files],
            ),
            # 0.8.x (unreleased): Plex indexes the files renamed to fit.
            "plex_sync": sync_renamed(self._service, written),
            "skipped_count": len(planned["skipped"]),
            "plex_album_groups": plex_albums,
            "plex_note": PLEX_NOTE,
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
            session: Session, plan: RepairPlan, batch_id: str, decision_id: str, candidate_id: str
        ) -> None:
            record_release_ids_decision(
                session,
                path=plan.path,
                values=plan.values,
                batch_id=batch_id,
                decision_id=decision_id,
                candidate_id=candidate_id,
            )

        return IsolatedMetadataWriter(
            self._service,
            candidate_prefix=RELEASE_IDS_CANDIDATE_PREFIX,
            record_decision=record,
            move_scope=no_move_scope,
            # The size and the time of a file don't tell: a program can keep both.
            still_as_planned=lambda plan: read_album_tags(plan.path) == plan.album_tags,
        )

    # -- Plex ------------------------------------------------------------------------------------

    def _plex_album_groups(self, targets: Sequence[Path]) -> dict[str, Any]:
        """The Plex duplicate-album groups of the repaired files, as the 0.7.44 rules see them now.

        Read-only: the files' Plex tracks by exact path, their artists' album groups (the
        duplicate-album audit's analysis, which reads every file's identifiers again) and which
        of the groups holding a repaired file's album are now consolidated rather than kept
        apart.

        0.7.58: Plex is often busy right after a batch (it rescans the changed files). Its reads
        are retried with bounded backoff (``plex_read_retry_*``); the files' tracks are found
        with one query per album folder rather than one per file, and the artists' albums are
        read from their own listings rather than from the library's whole album catalog (the
        same groups and decisions, read now). When Plex still does not answer, the result is
        ``unavailable`` and names the batch's files: ``plex.album_duplicates.audit`` reads the
        whole library, so it covers them once Plex answers.
        """

        started = time.monotonic()
        try:
            settings, client, mapper = self._service._configured_plex()
        except ValueError as exc:
            # Plex is disabled or not configured: nothing to check.
            return {"status": "skipped", "reason": str(exc), "groups": []}
        performance: dict[str, Any] = {}
        albums_source = "artist_listings"
        try:
            expected: dict[str, Path] = {}
            for target in targets:
                try:
                    expected[normalize_plex_path(mapper.to_plex(target))] = target
                except PlexIntegrationError:
                    continue
            tracks = client.list_tracks_for_paths(
                str(settings.plex_library_key),
                path_titles={plex_path: None for plex_path in expected},
                allow_catalog_fallback=False,
            )
            performance["track_lookup_seconds"] = round(time.monotonic() - started, 3)
            parents = {track.parent_rating_key for track in tracks if track.parent_rating_key}
            artists = sorted(
                {track.artist_rating_key for track in tracks if track.artist_rating_key},
                key=lambda key: int(key) if key.isdigit() else 0,
            )
            checked = artists[:MAX_PLEX_ARTISTS]
            if not artists:
                return {
                    "status": "checked",
                    "tracks_found": len(tracks),
                    "groups": [],
                    "mergeable_group_ids": [],
                    **self._plex_check_telemetry(client, started, performance, None),
                }
            groups_started = time.monotonic()
            try:
                audit = self._service._plex_album_duplicates().artist_groups(
                    client, mapper, settings, checked, limit=500
                )
            except PlexIntegrationError as exc:
                if unavailable_cause(exc) is not None:
                    raise
                # An artist listing Plex did not return complete: the library catalog instead.
                albums_source = "library_catalog"
                audit = self._service.audit_plex_album_duplicates(
                    artist_rating_keys=checked, status="all", limit=500, details=True
                )
            performance["album_groups_seconds"] = round(time.monotonic() - groups_started, 3)
            performance["album_groups"] = audit.get("performance")
        except (PlexIntegrationError, ValueError) as exc:
            return {
                **failure_document(
                    exc,
                    files=targets,
                    client=client,
                    retry={
                        "operation": "plex.album_duplicates.audit",
                        "arguments": {"status": "consolidate"},
                        "covers": "the whole library, these files included",
                    },
                    note=(
                        "The repaired files were written. The duplicate-album check could "
                        "not run. When Plex answers, use it to find containers that can "
                        "merge, then preview and confirm consolidation."
                    ),
                ),
                "groups": [],
                "mergeable_group_ids": [],
                "next_action": "plex.album_duplicates.audit",
                **self._plex_check_telemetry(client, started, performance, None),
            }
        groups = []
        for item in audit.get("items", []):
            keys = {str(container.get("rating_key")) for container in item.get("containers", [])}
            if not keys & parents:
                continue
            groups.append(
                {
                    "group_id": item.get("group_id"),
                    "artist": item.get("artist"),
                    "title": item.get("title"),
                    "status": item.get("status"),
                    "keep_separate_reasons": item.get("keep_separate_reasons", []),
                    "container_count": item.get("container_count"),
                    "repaired_containers": sorted(keys & parents),
                }
            )
        mergeable = [group["group_id"] for group in groups if group["status"] == "consolidate"]
        return {
            "status": "checked",
            "tracks_found": len(tracks),
            "artists_checked": len(checked),
            "artists_total": len(artists),
            "groups": groups,
            "mergeable_group_ids": mergeable,
            "next_action": "plex.album_duplicates.consolidate.preview" if mergeable else None,
            **self._plex_check_telemetry(client, started, performance, albums_source),
        }

    @staticmethod
    def _plex_check_telemetry(
        client: object,
        started: float,
        performance: dict[str, Any],
        albums_source: str | None,
    ) -> dict[str, Any]:
        document: dict[str, Any] = {
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "performance": performance,
        }
        if albums_source is not None:
            document["albums_source"] = albums_source
        reads = read_retry_document(client)
        if reads is not None:
            document["plex_reads"] = reads
        return document

    # -- Undo ------------------------------------------------------------------------------------

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Undo a repair: every chunk of a chunked run, newest first (0.8.23: one
        action, one Undo), else the one write ``operation_id`` names."""

        run = undo_run(self._service, operation_id, self._undo_chunk)
        return run if run is not None else self._undo_chunk(operation_id)

    def _undo_chunk(self, operation_id: str) -> dict[str, Any]:
        """Restore one repair's files (the result's ``undo.operation_id``) from their backups."""

        operation = str(operation_id).strip()
        if len(operation) != 32 or any(char not in "0123456789abcdef" for char in operation):
            raise ValueError("Undo names a repair's 32-hex undo.operation_id.")
        factory = self._service.session_factory
        file_events = FileTransactionEventStore(factory).load_transaction(operation)
        if file_events:
            if file_events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                raise ValueError("Only a committed repair write can be undone.")
            decision_ids = [receipt_from_event(file_events[-1]).manifest.decision_id]
            kind = "single"
        else:
            bulk_events = BulkFileTransactionEventStore(factory).load_transaction(operation)
            if not bulk_events:
                raise ValueError("Undo names the undo.operation_id of a release-identity repair.")
            receipt = BulkMetadataMutationExecutor(
                event_store=BulkFileTransactionEventStore(factory),
                file_event_store=FileTransactionEventStore(factory),
                project=FileProjectionService(session_factory=factory).project,
            ).receipt_for_operation(operation)
            decision_ids = [member.manifest.decision_id for member in receipt.member_receipts]
            kind = "bulk"
        with factory() as session:
            repair_decisions = release_ids_decision_ids(session, decision_ids)
        if not decision_ids or set(decision_ids) != repair_decisions:
            raise ValueError(
                "Choose Undo for the original write. The selected operation is not a "
                "release identity repair."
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


def _absolute(path: Path) -> Path:
    return Path(path).expanduser().absolute()


__all__ = [
    "MAX_REPAIR_FILES",
    "PLEX_NOTE",
    "UNDO_NOTE",
    "ReleaseIdOperations",
    "RepairPlan",
]
