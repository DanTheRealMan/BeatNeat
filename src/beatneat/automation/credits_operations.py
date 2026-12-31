"""Credits lost by earlier writes: audit and confirmed repair, for every interface (0.7.54).

``library.credits.audit`` (read-only, ``application/credits_audit``) lists the files BeatNeat
wrote whose credits evidence proves changed: involved-people roles an old producer write dropped,
several producers collapsed into one "A; B" entry, composer or label values dropped or joined, and
ID3 text frames (ISRC, catalog numbers, remixer, comments ...) whose several values an ID3v2.3
save joined with "/". Evidence is the write's journaled before-state (0.7.54 on), its retained
backup, or a byte-identical copy of its original elsewhere in the library.

``library.credits.repair.preview`` plans 1-256 such files: every managed value is the file's own,
read again; only the planned credits change (an exact involved-people list, exact composer,
producer or label values, exact text frames) and the file keeps its path. Write readiness (0.7.48)
refuses a file its writer would refuse. ``.execute`` re-plans (any change refuses) and writes
through the metadata transaction (one approved ``credits`` decision and execution snapshot per
file, journal with the source's tags, verified backup, staged copy, verification of every managed
value and of the exact credits, the preservation invariant, promotion, projection, Undo per the
backup strategy), isolating a file whose write fails. ``.undo`` restores a repair's files from
their verified backups.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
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
from beatneat.application.credits_audit import (
    DEFAULT_ITEM_STATUSES,
    STATUS_MESSAGES,
    STATUSES,
    AuditedFile,
    CreditPlan,
    CreditsAuditItem,
    RepairScope,
    audit_files,
    copy_candidates,
    credit_files,
    load_write_journal,
    summarize,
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
from beatneat.audio.id3_writer import EXACT_GENRE_KEY, ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.automation.chunked_runs import chunk_fields, chunked_write, undo_run
from beatneat.automation.isolated_writes import (
    IsolatedMetadataWriter,
    WriteOutcome,
    check_unread_moves,
    exact_value_failure_class,
    no_move_scope,
    stop_document,
    sync_renamed,
)
from beatneat.config import UserSettings
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.credits_repository import (
    CREDITS_CANDIDATE_PREFIX,
    credits_decision_ids,
    record_credits_decision,
)
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.left_out_files import LeftOut
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.naming import with_visible_filename

from .serialization import jsonable

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_AUDIT_LIMIT: Final = 1_000
DEFAULT_AUDIT_LIMIT: Final = 200
MAX_REPAIR_FILES: Final = 256
REPORT_CHUNK: Final = 256
# 0.8.20: a page is read in chunks this big when it can be paused or stopped.
PAGE_CHUNK: Final = 16
# 0.9.9: a check of a whole scope reads this many files between two chances to stop, a whole
# number of rounds of the eight parallel readers.
CHECK_CHUNK: Final = 64
_PREVIEW_ACTION: Final = "library.credits.repair.preview"
UNDO_NOTE: Final = (
    "Undo credits repair restores the files from the repair's verified backups. With "
    "Database history only, those backups were released and the repair cannot be undone."
)


@dataclass(frozen=True, slots=True)
class CreditRepairPlan:
    """One file of a repair: its identity now and the values it is written with."""

    record_id: int
    path: Path
    size_bytes: int
    modified_time_ns: int
    library_root: Path
    values: ManagedID3Values
    target_relative: PureWindowsPath
    plan: CreditPlan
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
            "changes": list(self.plan.changes),
            "evidence": self.audit.get("evidence"),
            "comparison": self.audit.get("comparison"),
        }


def _plan_classes(plan: CreditRepairPlan) -> frozenset[str]:
    """The exact values a repair plan writes, as the isolation's failure classes (0.7.55)."""

    return frozenset(f"exact:{change['field']}" for change in plan.plan.changes)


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


def read_page[F, T](
    files: Sequence[F],
    audit: Callable[[Sequence[F]], Sequence[T]],
    *,
    progress: Callable[[int, int | None, str], None] | None,
    is_cancelled: Callable[[], bool] | None,
    text: str,
    size: int | None = None,
) -> tuple[list[F], list[T], bool]:
    """Audit one page's ``files``: at once, or (``is_cancelled`` given) in chunks of ``size``
    (``PAGE_CHUNK``) with a stop between two of them. Returns the files read, what ``audit``
    gave for them and whether the page stopped early (0.8.20, the desktop's Pause and Stop)."""

    if is_cancelled is None:
        results = list(audit(files))
        if progress is not None:
            progress(len(files), len(files), text)
        return list(files), results, False
    read: list[F] = []
    results = []
    size = size or PAGE_CHUNK
    for start in range(0, len(files), size):
        if is_cancelled():
            return read, results, True
        chunk = files[start : start + size]
        results.extend(audit(chunk))
        read.extend(chunk)
        if progress is not None:
            progress(len(read), len(files), text)
    return read, results, False


def scope_id(files: Sequence[Any]) -> str:
    """The list of files a check walks, in a few characters (0.9.9): a place in it (``offset``)
    is good only while the list is the same."""

    digest = hashlib.sha256()
    for item in files:
        digest.update(f"{item.record_id}\0{item.path}\n".encode("utf-8", "surrogatepass"))
    return digest.hexdigest()


def place_in(files: Sequence[Any], offset: int, known: str | None) -> int:
    """Where a check goes on: at ``offset``, or at the first file when its ``scope_id`` (``known``)
    says that it stopped in another folder, or that files came or went since."""

    return offset if not offset or known is None or known == scope_id(files) else 0


def undo_kept(settings: UserSettings) -> bool:
    """Whether a repair written now can be undone: its backups are kept after the write."""

    return settings.backup_strategy == "full_file"


def _add_numbers(total: dict[str, Any], part: Mapping[str, Any]) -> None:
    """Add one chunk's summary to the check's: numbers add up, also those in a table."""

    for name, value in part.items():
        if isinstance(value, Mapping):
            table = total.setdefault(name, {})
            for key, number in value.items():
                table[key] = table.get(key, 0) + number
        elif isinstance(value, int):
            total[name] = total.get(name, 0) + value
        else:
            total[name] = value


def check_whole[F](
    files: Sequence[F],
    audit: Callable[[Sequence[F]], tuple[Sequence[Any], Mapping[str, Any]]],
    *,
    kind: Callable[[Any], str],
    repairable: str,
    limit: int,
    offset: int,
    progress: Callable[[int, int | None, str], None] | None,
    is_cancelled: Callable[[], bool] | None,
    text: str,
    left_out: LeftOut,
) -> dict[str, Any]:
    """Read every file of a scope from ``offset`` on, with a stop between two chunks of
    ``CHECK_CHUNK`` (0.9.9, internal: the desktop's check of the credits and of the copied
    comments).

    ``audit`` gives a chunk's items and its summary. Every file of the kind ``repairable`` is
    listed, and the first ``limit`` of each other kind; the rest of a chunk is let go, so a large
    library costs little memory. The summary counts every file read. ``progress`` counts from the
    first file of the scope, also when the check goes on at ``offset``. The files the last scan
    left out (``left_out``) count as gone through from the start: they are part of the scope.
    """

    def report(read: int, _total: int | None, said: str) -> None:
        if progress is not None:
            left = left_out.unread
            progress(left + offset + read, left + len(files), said)

    documents: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    listed: Counter[str] = Counter()

    def read(chunk: Sequence[F]) -> Sequence[Any]:
        items, numbers = audit(chunk)
        _add_numbers(summary, numbers)
        for item in items:
            name = kind(item)
            if name == repairable or listed[name] < limit:
                listed[name] += 1
                documents.append(item.document())
        return ()

    done, _nothing, cancelled = read_page(
        files[offset:],
        read,
        progress=report,
        is_cancelled=is_cancelled or (lambda: False),
        text=text,
        size=CHECK_CHUNK,
    )
    next_offset = offset + len(done)
    return {
        "items": documents,
        "count": len(documents),
        "written_files_total": len(files),
        "scanned": len(done),
        "offset": offset,
        "next_offset": next_offset if next_offset < len(files) else None,
        "summary": summary,
        "summary_scope": "scope",
        "left_out": left_out.document(named=True),
        "read_only": True,
        **({"cancelled": True, "scope_id": scope_id(files)} if cancelled else {}),
    }


def _kind(item: CreditsAuditItem) -> str:
    """The audit's status, and apart: the files that hold every credit a repair could write but
    lost something else it leaves as it is."""

    return "beyond_repair" if item.status == "ok" and item.not_repaired else item.status


class CreditsOperations:
    """The credits audit and repair behind the service, HTTP, MCP and the CLI."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _settings(self) -> UserSettings:
        return self._service._settings()

    def _scope(self) -> RepairScope:
        """Which 0.7.56 restorations the audit plans (genres, the ID3v1 comment)."""

        settings = self._settings()
        return RepairScope(
            restore_genres=settings.credits_restore_genres,
            restore_id3v1_comment=settings.credits_restore_id3v1_comment,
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

        ``is_cancelled`` (0.8.20, internal: the desktop's Pause and Stop): a page is read in
        chunks of ``PAGE_CHUNK`` files and stops between two of them; the result then holds the
        files read so far, ``cancelled`` is true and ``next_offset`` is the first file not read.

        ``whole`` and ``folder`` (0.9.9, internal: the desktop's check) read every file of the
        scope from ``offset`` on in one call (``check_whole``): the journal is loaded once, the
        counts are those of the whole scope, whatever its status every file is counted, and
        ``summary["beyond_repair"]`` counts the files whose only losses a repair leaves alone.
        ``left_out`` counts the files of the scope that the last scan could not read or could not
        reach, and apart those that are gone (``db/left_out_files.py``), also of a page; the
        whole check names the first ones.
        ``undo`` says whether a repair could be undone. A check that stopped early has a
        ``scope_id``: with it as ``known_scope`` the next one goes on at ``offset`` only in the same
        list of files, else it starts over (``offset`` 0 in the result).
        """

        if not 1 <= limit <= MAX_AUDIT_LIMIT or offset < 0:
            raise ValueError(f"A credits audit page holds 1-{MAX_AUDIT_LIMIT} files.")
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
        journal_seconds = time.monotonic() - started
        report_document: dict[str, Any] | None = None
        scope = self._scope()
        cancelled = False
        if whole:
            offset = place_in(files, offset, known_scope)
        last = None if whole or report else offset + limit
        # Looked up once for every file of this call: each look-up reads the whole Library table.
        copies = copy_candidates(factory, files[0 if report else offset : last])

        def compare(chunk: Sequence[AuditedFile]) -> list[CreditsAuditItem]:
            return audit_files(factory, chunk, scope=scope, copies_by_size=copies)

        if whole:

            def read(chunk: Sequence[AuditedFile]) -> tuple[Sequence[Any], dict[str, Any]]:
                found = compare(chunk)
                beyond = sum(_kind(item) == "beyond_repair" for item in found)
                return found, {**summarize(found), "beyond_repair": beyond}

            checked = check_whole(
                files,
                read,
                kind=_kind,
                repairable="lost",
                limit=limit,
                offset=offset,
                progress=progress,
                is_cancelled=is_cancelled,
                text="Credits compared.",
                left_out=left_out,
            )
            return {**checked, "undo": {"available": undo_kept(self._settings())}}
        if report:
            items: list[CreditsAuditItem] = []
            for start in range(0, len(files), REPORT_CHUNK):
                items.extend(compare(files[start : start + REPORT_CHUNK]))
                if progress is not None:
                    progress(len(items), len(files), "Credits compared.")
            report_document = self._write_report(items, wanted)
            page_files = files
        else:
            page_files, items, cancelled = read_page(
                files[offset : offset + limit],
                compare,
                progress=progress,
                is_cancelled=is_cancelled,
                text="Credits compared.",
            )
        selected = [item for item in items if item.status in wanted]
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
            "summary": summarize(items),
            "summary_scope": "library" if report else "paths" if paths is not None else "page",
            "status_messages": STATUS_MESSAGES,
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

    def _write_report(
        self, items: Sequence[CreditsAuditItem], wanted: Sequence[str]
    ) -> dict[str, Any]:
        directory = self._service.paths.data_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"credits-{stamp}-{uuid4().hex[:8]}.jsonl"
        written = 0
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps({"kind": "header", "statuses": list(wanted)}) + "\n")
            for item in items:
                if item.status not in wanted:
                    continue
                stream.write(
                    json.dumps({"kind": "file", **item.document()}, ensure_ascii=False) + "\n"
                )
                written += 1
            stream.write(
                json.dumps({"kind": "summary", "summary": summarize(items)}, ensure_ascii=False)
                + "\n"
            )
        return {"path": str(path), "format": "jsonl", "files_written": written}

    # -- repair: plan ---------------------------------------------------------------------------

    def _plan(self, *, paths: Sequence[Path]) -> dict[str, Any]:
        if not 1 <= len(paths) <= MAX_REPAIR_FILES:
            raise ValueError(f"A credits repair names 1-{MAX_REPAIR_FILES} files.")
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
        items = audit_files(factory, files, scope=self._scope())
        with factory() as session:
            roots = RootRepository(session).list_roots()
        integrity = stored_integrity(factory, (item.record_id for item in items))

        def plan_one(item: CreditsAuditItem) -> CreditRepairPlan | dict[str, Any]:
            return self._plan_file(
                item,
                roots=roots,
                settings=settings,
                integrity=integrity.get(item.record_id, (None, None)),
            )

        # 0.7.57: each file is read and rehearsed in bounded parallel lanes; the outcomes are
        # taken in the files' order, as the serial loop took them.
        candidates = [item for item in items if item.repairable and item.plan is not None]
        outcomes = iter(list(ordered_reads(plan_one, candidates, thread_name_prefix="credits")))
        plans: list[CreditRepairPlan] = []
        skipped: list[dict[str, Any]] = []
        for item in items:
            if not item.repairable or item.plan is None:
                entry = {"path": str(item.path), "reason": item.status, "message": item.reason}
                (skipped if item.status == "ok" else refused).append(entry)
                continue
            outcome = next(outcomes)
            if isinstance(outcome, CreditRepairPlan):
                plans.append(outcome)
            else:
                refused.append(outcome)
        authority = {
            "operation": "library.credits.repair",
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
        item: CreditsAuditItem,
        *,
        roots: Sequence[Any],
        settings: UserSettings,
        integrity: tuple[str | None, str | None],
    ) -> CreditRepairPlan | dict[str, Any]:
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
        exact = plan.exact
        # 0.7.56: restored genres make their first value the managed genre (what the reader
        # read before the write that joined them).
        restored_genres = None if exact is None else dict(exact.id3_frames).get(EXACT_GENRE_KEY)
        genres = self._service._genre_policy()
        if restored_genres is not None and any(
            genres.is_junk(str(name)) for name in restored_genres
        ):
            # 0.8.21, ruling (dm): a junk genre is never written back.
            return refuse(
                "junk_genre",
                "The genres this repair would restore include a junk genre; repair the genre "
                "first (Tools > Genres).",
            )
        try:
            values = ManagedID3Values(
                title=metadata.title,
                artist=artist,
                album_artist=metadata.album_artist,
                album=metadata.album,
                track_number=metadata.track_number,
                track_total=metadata.track_total,
                disc_number=metadata.disc_number,
                disc_total=metadata.disc_total,
                date=metadata.date,
                genre=(
                    genres.written(metadata.genre)
                    if restored_genres is None
                    else restored_genres[0]
                ),
                # The planned credits are written by involved_people and exact_credits (verified
                # exactly); composer, producer and publisher are not managed otherwise.
                composer=None,
                producer=None,
                publisher=None,
                involved_people=plan.involved_people,
                exact_credits=exact,
                keep_artist_list_version=keep_artist_list_version(path, settings),
            )
        except (TypeError, ValueError) as exc:
            return refuse(
                "not_writable",
                f"A current value cannot be written back exactly ({exc}); fix it in Review.",
            )
        # 0.7.55: the staged copy's tag checks too, rehearsed in memory with exactly these
        # values: a plan the writer cannot honour is refused here, never at execute.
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
        return CreditRepairPlan(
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
        files = cast(list[CreditRepairPlan], planned["files"])
        capacity = self._service._recovery_capacity(
            cast(Path, planned["backup_root"]),
            planned_file_count=len(files),
            planned_bytes=sum(plan.size_bytes for plan in files),
            reserve=False,
        )
        fields = Counter(str(change["field"]) for plan in files for change in plan.plan.changes)
        return {
            **run_capacity.repair_fields(planned, planned["confirmation_id"], capacity),
            "files": [plan.document() for plan in files],
            "file_count": len(files),
            "fields_changed": dict(sorted(fields.items())),
            "refused": planned["refused"],
            "refused_count": len(planned["refused"]),
            # 0.8.x (unreleased; over_long_paths): files renamed to fit, files skipped.
            **fit_summary([plan.document() for plan in files], planned["refused"]),
            "refused_by_reason": dict(
                sorted(Counter(str(item.get("reason")) for item in planned["refused"]).items())
            ),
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
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Re-plan, refuse on change, write the credits back, isolating a failing file."""

        planned = self._plan(paths=paths)
        preview = self._preview_document(planned)
        if run_capacity.repair_token(preview) is None:
            raise ValueError("Nothing to repair; no file was written.")
        if confirmation_id != run_capacity.repair_token(preview):
            raise ValueError(
                "The files or their credits changed since the preview; nothing was written. "
                "Preview again."
            )
        files = cast(list[CreditRepairPlan], planned["files"])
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
                **chunked_write(self._service, "credits", is_cancelled),
            )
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
            **chunk_fields(outcome),
            **failures,
            "refused": planned["refused"],
            # 0.8.x (unreleased, migration 0086): Activity's row of the files left out.
            "activity_operation_id": record_left_out(
                self._service.session_factory,
                tool="Credits repair",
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
            plan: CreditRepairPlan,
            batch_id: str,
            decision_id: str,
            candidate_id: str,
        ) -> None:
            record_credits_decision(
                session,
                path=plan.path,
                values=plan.values,
                batch_id=batch_id,
                decision_id=decision_id,
                candidate_id=candidate_id,
            )

        return IsolatedMetadataWriter(
            self._service,
            candidate_prefix=CREDITS_CANDIDATE_PREFIX,
            record_decision=record,
            move_scope=no_move_scope,
            # 0.7.55: a refused exact value (a frame or credit field) leaves out every other
            # file whose plan writes that value in the same round (setting isolate_failure_class).
            failure_class=exact_value_failure_class,
            plan_classes=_plan_classes,
        )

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
            manifest_document = file_events[-1].payload.get("manifest_document")
            decision_ids = [deserialize_mutation_manifest(str(manifest_document)).decision_id]
            kind = "single"
        else:
            bulk_events = BulkFileTransactionEventStore(factory).load_transaction(operation)
            if not bulk_events:
                raise ValueError("Undo names the undo.operation_id of a credits repair.")
            receipt = BulkMetadataMutationExecutor(
                event_store=BulkFileTransactionEventStore(factory),
                file_event_store=FileTransactionEventStore(factory),
                project=FileProjectionService(session_factory=factory).project,
            ).receipt_for_operation(operation)
            decision_ids = [member.manifest.decision_id for member in receipt.member_receipts]
            kind = "bulk"
        with factory() as session:
            repair_decisions = credits_decision_ids(session, decision_ids)
        if not decision_ids or set(decision_ids) != repair_decisions:
            raise ValueError(
                "Choose Undo for the original write. The selected item is not a credits repair."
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


__all__ = [
    "MAX_REPAIR_FILES",
    "UNDO_NOTE",
    "CreditRepairPlan",
    "CreditsOperations",
    "check_whole",
    "place_in",
    "read_page",
    "scope_id",
    "undo_kept",
]
