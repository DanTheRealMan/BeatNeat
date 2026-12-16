"""MPEG audio in a RIFF/WAVE container under an .mp3 name: the lossless remux to a plain MP3.

0.8.1. Example: ``D:\\Music\\Backups\\iPod-1\\Scorpions\\Scorpians - Rock You Like A Hurricane.mp3``
is an MPEG Layer III stream inside RIFF/WAVE (``fmt `` format tag 0x0055) with an ID3v2 tag inserted
before the RIFF header. ffmpeg refuses it ("invalid start code ID3 in RIFF header"), Full Auto holds
it ``source_recovery_required``, and both backup copies hold the same bytes (no clean source).
0.7.98 part B lists it in ``review.damaged_sources.list`` (``container`` ``wav`` under ``.mp3``).

* :meth:`RiffWrappedMp3Operations.candidates` (read-only) pages through the damaged sources (the
  current inventory files of the ``damaged_source`` pipeline, by path) and lists those whose bytes
  are MPEG audio wrapped in RIFF/WAVE under an ``.mp3`` name, each with its layout
  (``audio.riff_mp3.inspect_riff_mp3``) and, with ``riff_wrapped_mp3_repair`` = ``offer``
  (default), the ``library.riff_wrapped_mp3.preview`` offer; ``off`` lists them with no offer.
* :meth:`preview` (read-only) binds each named file's bytes (size, time, SHA-256) and its layout
  (the frames' span and count, the carried ID3v2 tag's span, the ID3v1 tag) into a confirmation
  id; ``off`` marks the files ``report``.
* :meth:`execute` (the preview's confirmation; an operation run that stops between files)
  journals each file (``riff_mp3_repair_events``, migration 0081): ``STARTED``; the plain MP3
  written beside the file under a hidden staging name (the ID3v2 tag, the MPEG frames and the
  ID3v1 tag copied byte for byte, no re-encode) and checked (plain MPEG, the same frame count,
  duration and frame bytes as the source stream, a clean ffmpeg decode of the expected length, the
  same tags): ``STAGED``; the original moved to managed recovery
  (``<backup folder>/riff-mp3-repair-recovery/<id>/<name>``: a byte-verified copy, then the source
  removed; never deleted): ``ORIGINAL_RECOVERED``; the MP3 promoted to the original name (never
  over a file) and verified by SHA-256: ``REPAIRED``; then the file is scanned again, audited and
  fingerprinted (its record, path and decisions stay). A failed check fails the file with nothing
  changed; any later failure restores the original and journals ``FAILED``.
* :meth:`undo` puts a ``REPAIRED`` file back: the MP3 (unchanged since, by SHA-256) goes to
  managed recovery and the original bytes come back from recovery (verified). An interrupted
  ``ORIGINAL_RECOVERED`` entry is undone the same way (a staged copy left beside the file goes to
  recovery too). ``UNDONE`` or ``UNDO_FAILED`` (retryable).

Nothing is ever deleted; the original stays in recovery after the repair and the MP3 after an
Undo.

0.8.63, the transaction the lossless repairs share (``automation.recovery_transaction``):
``STAGED`` names the exact recovery copy and the confirmed SHA-256 before the original leaves its
name, and the move proves its copy and the retired file against them; Undo and a failed
promotion's rollback prove the recovery copy and stage it beside the name before the MP3 moves;
Undo finishes a remux interrupted at ``STAGED``; a POSIX folder without hard links is refused
before the original moves.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.companion_files import path_present
from beatneat.application.duplicate_recycle import _move_to_managed_recovery
from beatneat.application.filename_rename import _publish_without_replace
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.audio import riff_mp3
from beatneat.automation.recovery_transaction import (
    RollbackIncomplete,
    bound_recovery,
    intent_check,
    journal_failed_move,
    journal_kept_after_promotion,
    kept_after_promotion,
    leftover_to_recovery,
    reinstate,
    require_publication_without_replace,
    resume_staged,
    roll_back_promotion,
    rollback_of,
)
from beatneat.db.media_repair_journal import RIFF_MP3_REPAIR_SPEC
from beatneat.db.plex_repair_journal import (
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.domain.path_limits import bounded_operation_name

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.db.repositories import InventoryRecord

MAX_PATHS: Final = 256
MAX_CANDIDATES: Final = 1_000
RECOVERY_NAMESPACE: Final = "riff-mp3-repair-recovery"
PREVIEW_OPERATION: Final = "library.riff_wrapped_mp3.preview"
_PAGE: Final = 500
_STAGE_MARKER: Final = "stage"
_UNDOABLE: Final = frozenset({"REPAIRED", "ORIGINAL_RECOVERED", "UNDO_FAILED"})


class RiffWrappedMp3Operations:
    """``library.riff_wrapped_mp3.candidates`` / ``.preview`` / ``.execute`` / ``.undo`` /
    ``.journal`` (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, RIFF_MP3_REPAIR_SPEC)

    def _ffmpeg(self) -> str | None:
        from beatneat.audio.quality_analysis import resolve_ffmpeg

        return resolve_ffmpeg(self._service._settings().ffmpeg_executable)

    # -- candidates -----------------------------------------------------------------------------

    def candidates(self, *, limit: int = 200, offset: int = 0) -> dict[str, Any]:
        """The damaged sources from ``offset`` (by path) whose bytes are RIFF-wrapped MPEG under
        an .mp3 name, at most ``limit`` of them; read-only (see the module)."""

        from beatneat.db.repositories import InventoryRepository
        from beatneat.domain.library import InventoryFilter

        if not 1 <= limit <= MAX_CANDIDATES or offset < 0:
            raise ValueError(f"The wrapped MP3 list returns between 1 and {MAX_CANDIDATES} files.")
        mode = self._service._settings().riff_wrapped_mp3_repair
        damaged = InventoryFilter(pipeline="damaged_source", include_unavailable=False)
        with self._service.session_factory() as session:
            total = InventoryRepository(session).count(inventory_filter=damaged)
        items: list[dict[str, Any]] = []
        position = offset
        while position < total and len(items) < limit:
            with self._service.session_factory() as session:
                records = InventoryRepository(session).list_page(
                    limit=_PAGE,
                    offset=position,
                    sort_column=12,
                    descending=False,
                    inventory_filter=damaged,
                )
            if not records:
                break
            for record in records:
                position += 1
                item = _candidate(record, mode)
                if item is not None:
                    items.append(item)
                    if len(items) >= limit:
                        break
        offered = [str(item["path"]) for item in items if item["offer"] is not None]
        return {
            "items": items,
            "count": len(items),
            "offered_count": len(offered),
            "damaged_total": total,
            "examined": position - offset,
            "offset": offset,
            "limit": limit,
            "next_offset": position if position < total else None,
            "offer": (
                {"operation": PREVIEW_OPERATION, "arguments": {"paths": offered[:MAX_PATHS]}}
                if offered
                else None
            ),
            "settings": {"riff_wrapped_mp3_repair": mode},
            "note": (
                (
                    "The setting for MP3 inside a WAVE container is off. Files are listed for "
                    "inspection."
                )
                if mode == "off"
                else "The repair copies the MPEG frames and the tags into a plain MP3 (no "
                "re-encode); the original goes to managed recovery."
            ),
            "media_changed": False,
        }

    # -- preview --------------------------------------------------------------------------------

    def preview(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Each named file's layout and planned remux, bound into a confirmation id."""

        service = self._service
        if not 1 <= len(paths) <= MAX_PATHS:
            raise ValueError(f"library.riff_wrapped_mp3 takes 1-{MAX_PATHS} paths.")
        records = service._inventory_records([Path(path) for path in paths], maximum=MAX_PATHS)
        settings = service._settings()
        mode = settings.riff_wrapped_mp3_repair
        ffmpeg = self._ffmpeg()
        backup = (
            Path(str(settings.backup_directory)).expanduser().resolve(strict=False)
            if settings.backup_directory
            else None
        )
        items = [
            self._item(Path(record.path), mode=mode, backup=backup, ffmpeg=ffmpeg)
            for record in records
        ]
        ready = [item for item in items if item["status"] == "ready"]
        planned_bytes = sum(int(item["size_bytes"]) for item in ready)
        capacity = None
        if ready and backup is not None:
            from beatneat.automation.serialization import jsonable

            capacity = jsonable(
                service._recovery_capacity(
                    backup,
                    planned_file_count=len(ready),
                    planned_bytes=planned_bytes,
                    reserve=False,
                )
            )
        return {
            "items": items,
            "count": len(items),
            "ready_count": len(ready),
            "settings": {"riff_wrapped_mp3_repair": mode},
            "ffmpeg": bool(ffmpeg),
            "recovery_folder": None if backup is None else str(backup / RECOVERY_NAMESPACE),
            "recovery_capacity": capacity,
            "confirmation_id": _confirmation(ready, mode) if ready else None,
            "executable": bool(ready),
            "media_changed": False,
        }

    def _item(
        self, path: Path, *, mode: str, backup: Path | None, ffmpeg: str | None
    ) -> dict[str, Any]:
        from beatneat.audio.media import sniff_container

        item: dict[str, Any] = {"path": str(path)}
        if path.suffix.casefold() != ".mp3":
            return {**item, "status": "skipped", "reason": "not_an_mp3_name"}
        layout = riff_mp3.inspect_riff_mp3(path)
        if layout is None:
            return {
                **item,
                "status": "skipped",
                "reason": "not_riff_wrapped_mpeg",
                "container": sniff_container(path),
            }
        try:
            identity = capture_source_identity(path)
            tag = riff_mp3.read_carried_tag(path, layout)
        except (OSError, ValueError) as error:
            return {**item, "status": "refused", "reason": "unreadable", "error": str(error)[:300]}
        if identity.size_bytes != layout.size_bytes:
            return {**item, "status": "refused", "reason": "changed_while_read"}
        item.update(
            size_bytes=identity.size_bytes,
            modified_time_ns=identity.modified_time_ns,
            sha256=identity.sha256_hex,
            action="remux",
            target=str(path),
            layout=layout.document(),
            layout_key=_layout_key(layout),
            stream=layout.first_frame.document(),
            frame_count=layout.frame_count,
            duration_seconds=round(layout.duration_seconds, 3),
            tags=_tags_document(layout, tag),
            result_size_bytes=len(tag) + layout.frames.size + (128 if layout.trailing_id3v1 else 0),
        )
        if layout.first_frame.layer == 1:
            return {**item, "status": "refused", "reason": "unsupported_layer"}
        if layout.gap_bytes:
            return {**item, "status": "refused", "reason": "frames_interrupted"}
        if layout.first_frame.layer == 2:
            item["next_step"] = {
                "operation": "library.mp2_in_mp3.preview",
                "arguments": {"paths": [str(path)]},
                "note": "The stream is MPEG Layer II: after the remux, library.mp2_in_mp3 "
                "converts it to a real MP3 or renames it to .mp2.",
            }
        if mode == "off":
            return {
                **item,
                "status": "report",
                "reason": ("The setting for MP3 inside a WAVE container is off."),
            }
        if backup is None:
            return {**item, "status": "refused", "reason": "no_backup_directory"}
        if ffmpeg is None:
            return {**item, "status": "refused", "reason": "ffmpeg_unavailable"}
        return {**item, "status": "ready"}

    # -- execute --------------------------------------------------------------------------------

    def execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Remux each ready file of an unchanged preview (see the module)."""

        current = self.preview(paths)
        if not current["executable"] or current["confirmation_id"] != confirmation_id:
            raise ValueError("The confirmation does not match the current RIFF MP3 preview.")
        service = self._service
        settings = service._settings()
        backup = Path(str(settings.backup_directory)).expanduser().resolve(strict=False)
        ready = [item for item in current["items"] if item["status"] == "ready"]
        planned_bytes = sum(int(item["size_bytes"]) for item in ready)
        service._require_recovery_capacity(
            service._recovery_capacity(
                backup, planned_file_count=len(ready), planned_bytes=planned_bytes
            )
        )
        run = uuid.uuid4().hex
        results: list[dict[str, Any]] = []
        for number, item in enumerate(ready, start=1):
            if is_cancelled is not None and is_cancelled():
                results.append({"path": item["path"], "state": "not_started", "cancelled": True})
                continue
            if progress is not None:
                progress(number - 1, len(ready), Path(item["path"]).name)
            started = time.monotonic()
            result = self._repair(item, run=run, backup=backup)
            result["elapsed_seconds"] = round(time.monotonic() - started, 3)
            results.append(result)
        if progress is not None:
            progress(len(ready), len(ready), "done")
        counts: dict[str, int] = {}
        for result in results:
            counts[str(result["state"])] = counts.get(str(result["state"]), 0) + 1
        repaired = [str(result["path"]) for result in results if result["state"] == "REPAIRED"]
        return {
            "run_id": run,
            "results": results,
            "counts": counts,
            "not_ready": [item for item in current["items"] if item["status"] != "ready"],
            "journal": {
                "operation": "library.riff_wrapped_mp3.journal",
                "arguments": {"run_id": run},
            },
            "undo": {"operation": "library.riff_wrapped_mp3.undo", "arguments": {"run_id": run}},
            "next_step": (
                {
                    "operation": "plex.check.resync",
                    "arguments": {"paths": repaired},
                    "note": "Plex reads the plain MP3; library.full_auto can process the file "
                    "once its audit passes.",
                }
                if repaired
                else None
            ),
            "media_changed": bool(repaired),
        }

    def _append(
        self,
        entry: str,
        event: str,
        run: str,
        path: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self._journal().append(NewJournalEvent(entry, event, run, path, message, details))

    def _repair(self, item: Mapping[str, Any], *, run: str, backup: Path) -> dict[str, Any]:
        entry = uuid.uuid4().hex
        path = Path(str(item["path"]))
        scope = str(item["path"])
        self._append(
            entry,
            "STARTED",
            run,
            scope,
            f"Remux the RIFF-wrapped MPEG file {path.name} into a plain MP3.",
            {
                "path": scope,
                "size_bytes": item["size_bytes"],
                "modified_time_ns": item["modified_time_ns"],
                "sha256": item["sha256"],
                "layout_key": item["layout_key"],
                "stream": item["stream"],
                "frame_count": item["frame_count"],
                "tags": item["tags"],
                "recovery_root": str(backup / RECOVERY_NAMESPACE),
            },
        )
        staged = path.parent / bounded_operation_name(
            stem=path.stem, token=entry, marker=_STAGE_MARKER, suffix=".mp3", parent=path.parent
        )
        remuxed: riff_mp3.RemuxResult | None = None
        verification: dict[str, Any] = {}
        try:
            if not _unchanged(path, item):
                raise riff_mp3.RemuxError(
                    "The file changed after the preview.", code="source_changed"
                )
            layout = riff_mp3.inspect_riff_mp3(path)
            if layout is None or _layout_key(layout) != item["layout_key"]:
                raise riff_mp3.RemuxError(
                    "The file no longer reads as the previewed RIFF layout.", code="source_changed"
                )
            remuxed = riff_mp3.remux_to_mp3(path, staged, layout)
            verification = riff_mp3.verify_remux(self._ffmpeg(), layout, remuxed)
            staged_stat = staged.lstat()
            staged_identity = capture_source_identity(staged)
            if staged_identity.sha256_hex != remuxed.sha256:
                verification["verified"] = False
                verification["error"] = "The staged MP3 does not read back as written."
            if not verification["verified"]:
                failed = [name for name, ok in verification["checks"].items() if not ok]
                raise riff_mp3.RemuxError(
                    "The plain MP3 failed its checks: " + (", ".join(failed) or "read back"),
                    code="verification_failed",
                )
        except (riff_mp3.RemuxError, OSError, ValueError) as error:
            if remuxed is not None:
                staged.unlink(missing_ok=True)  # the staged copy made here, never the original
            code = error.code if isinstance(error, riff_mp3.RemuxError) else "remux_failed"
            problem = f"{type(error).__name__}: {error}"[:500]
            self._append(
                entry,
                "FAILED",
                run,
                scope,
                f"The remux was refused; nothing changed: {problem}",
                {"code": code, "verification": verification},
            )
            return {
                "path": scope,
                "repair_id": entry,
                "state": "FAILED",
                "code": code,
                "error": problem,
                "verification": verification,
            }
        if remuxed is None:  # narrowed: the remux was made when nothing failed
            raise RuntimeError("No remux was made.")
        # 0.8.63: the recovery copy and the confirmed SHA-256 are journaled before the original
        # leaves its name; the move proves its copy and the retired file against them.
        bound = bound_recovery(backup, RECOVERY_NAMESPACE, entry, path)
        original_sha = str(item["sha256"])
        self._append(
            entry,
            "STAGED",
            run,
            scope,
            "The plain MP3 is written and verified beside the file.",
            {
                "staged_path": str(staged),
                "staged_sha256": staged_identity.sha256_hex,
                "staged_size_bytes": staged_identity.size_bytes,
                "recovery_path": str(bound),
                "recovery_sha256": original_sha,
                "remux": remuxed.document(),
                "verification": verification,
            },
        )
        try:
            if not _unchanged(path, item):
                raise OSError("The file changed while it was remuxed.")
            require_publication_without_replace(staged)
            recovery_path, digest = _move_to_managed_recovery(
                source=path,
                recovery_directory=backup,
                expected_size=int(item["size_bytes"]),
                expected_mtime_ns=int(item["modified_time_ns"]),
                recovery_namespace=RECOVERY_NAMESPACE,
                operation_id=entry,
                expected_sha256=original_sha,
                bind_intent=intent_check(bound, original_sha),
            )
        except Exception as error:
            staged.unlink(missing_ok=True)
            # 0.8.63: put back from the journaled copy, or the entry stays open
            # (ORIGINAL_RECOVERED) for Undo when another file took the name.
            ended = journal_failed_move(
                self._append,
                entry=entry,
                run=run,
                scope=scope,
                error=error,
                path=path,
                bound=bound,
                sha256=original_sha,
                staged=staged,
                staged_sha256=staged_identity.sha256_hex,
            )
            return {"path": scope, "repair_id": entry, **ended}
        self._append(
            entry,
            "ORIGINAL_RECOVERED",
            run,
            scope,
            "The original RIFF-wrapped file is in managed recovery (byte-verified).",
            {
                "recovery_path": str(recovery_path),
                "recovery_sha256": digest,
                "staged_path": str(staged),
                "staged_sha256": staged_identity.sha256_hex,
            },
        )
        try:
            _publish_without_replace(staged, path)
            promoted = capture_source_identity(path)
            if (
                not os.path.samestat(path.lstat(), staged_stat)
                or promoted.sha256_hex != staged_identity.sha256_hex
            ):
                raise OSError("The promoted MP3 failed byte verification.")
        except Exception as error:
            # 0.8.63: the original is proven and staged beside the name before the MP3 this
            # entry published moves; a file another program put there stays.
            rollback = roll_back_promotion(
                path,
                staged_identity.sha256_hex,
                recovery_path,
                original_sha,
                backup=backup,
                namespace=RECOVERY_NAMESPACE,
            )
            restored = bool(rollback["restored"])
            staged.unlink(missing_ok=True)  # the staged copy made here, never the original
            if not restored:
                # 0.8.63: the original is only in recovery, so the entry stays open at
                # ORIGINAL_RECOVERED: Undo puts it back once the name is free (FAILED is final).
                # 0.8.64: the journal says why (a second ORIGINAL_RECOVERED event).
                reason = journal_kept_after_promotion(
                    self._append,
                    entry=entry,
                    run=run,
                    scope=scope,
                    error=error,
                    recovery_path=recovery_path,
                    recovery_sha256=digest,
                    staged=staged,
                    staged_sha256=staged_identity.sha256_hex,
                    rollback=rollback,
                )
                return {
                    "path": scope,
                    "repair_id": entry,
                    "state": "ORIGINAL_RECOVERED",
                    "code": "promotion_failed",
                    "restored": False,
                    "recovery_path": str(recovery_path),
                    "error": reason,
                    "detail": kept_after_promotion(recovery_path, error),
                    "rollback": rollback,
                }
            self._append(
                entry,
                "FAILED",
                run,
                scope,
                "The MP3 could not take the file's name; the original was restored: "
                + str(error)[:300],
                {"recovery_path": str(recovery_path), "staged_path": str(staged), **rollback},
            )
            return {
                "path": scope,
                "repair_id": entry,
                "state": "FAILED",
                "restored": restored,
                "recovery_path": str(recovery_path),
            }
        registration = self._register(path)
        self._append(
            entry,
            "REPAIRED",
            run,
            scope,
            "The file is a verified plain MP3 now (frames and tags copied byte for byte); the "
            "original is in recovery.",
            {
                "sha256": promoted.sha256_hex,
                "size_bytes": promoted.size_bytes,
                "recovery_path": str(recovery_path),
                "original_sha256": item["sha256"],
                "frames_copied": remuxed.frames_copied,
                "left_out_bytes": remuxed.left_out_bytes,
                "registration": registration,
            },
        )
        return {
            "path": scope,
            "repair_id": entry,
            "state": "REPAIRED",
            "recovery_path": str(recovery_path),
            "remux": remuxed.document(),
            "verification": verification,
            "registration": registration,
        }

    def _register(self, path: Path) -> dict[str, Any]:
        """Scan the repaired file again (same path, same record), audit and fingerprint it."""

        service = self._service
        outcome: dict[str, Any] = {}
        steps: tuple[tuple[str, Callable[[], object]], ...] = (
            ("scan", lambda: service.scan(selected_files=[path])),
            ("integrity_audit", lambda: service.integrity_audit([path])),
            ("fingerprint", lambda: service.fingerprint([path])),
        )
        for name, step in steps:
            try:
                step()
                outcome[name] = "done"
            except Exception as error:
                outcome[name] = f"{type(error).__name__}: {error}"[:300]
        return outcome

    # -- undo -----------------------------------------------------------------------------------

    def undo(
        self, *, repair_ids: Sequence[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """Put repaired files back to their original RIFF-wrapped bytes (see the module)."""

        journal = self._journal()
        if (not repair_ids) == (run_id is None):
            raise ValueError("Name repair_ids or a run_id.")
        entries: list[JournalEntry] = []
        if run_id is not None:
            entries = list(journal.run_entries(run_id))
        else:
            for value in repair_ids or ():
                validate_hex_id(value, "A repair id")
                found = journal.entry(value)
                if found is not None:
                    entries.append(found)
        if not entries:
            raise ValueError("No such RIFF MP3 repair in the journal.")
        # 0.8.63: as the lossless repairs' Undo; an unset folder is never the current folder.
        directory = self._service._settings().backup_directory
        if not directory:
            raise ValueError("Choose a backup folder in Settings first.")
        backup = Path(str(directory)).expanduser()
        results: list[dict[str, Any]] = []
        for entry in entries:
            resumed = False
            if entry.state == "STAGED":
                # 0.8.63: a remux interrupted after STAGED named its recovery copy.
                try:
                    found = resume_staged(
                        entry, append=self._append, reload=journal.entry, noun="remux"
                    )
                except Exception as error:
                    results.append(
                        {
                            "repair_id": entry.entry_id,
                            "state": entry.state,
                            "error": f"{type(error).__name__}: {error}"[:500],
                            "journaled": False,
                        }
                    )
                    continue
                resumed, entry = found is not entry, found
            if entry.state not in _UNDOABLE:
                result: dict[str, Any] = {"repair_id": entry.entry_id, "state": entry.state}
                if resumed:
                    result.update(resumed=True, message=entry.message)
                results.append(result)
                continue
            forward = _forward(entry)
            try:
                details = self._undo_repair(entry, forward, backup)
            except Exception as error:
                problem = f"{type(error).__name__}: {error}"[:500]
                journaled = (entry.state, "UNDO_FAILED") in RIFF_MP3_REPAIR_SPEC.transitions
                if journaled:
                    lead = (
                        "Undo failed"
                        if isinstance(error, RollbackIncomplete)
                        else "Undo failed; nothing more changed"
                    )
                    self._append(
                        entry.entry_id,
                        "UNDO_FAILED",
                        entry.run_id,
                        entry.scope,
                        f"{lead}: {problem}",
                        {"forward": forward, "problem": problem, **rollback_of(error)},
                    )
                results.append(
                    {
                        "repair_id": entry.entry_id,
                        # An interrupted ORIGINAL_RECOVERED entry stays as it is (retryable).
                        "state": "UNDO_FAILED" if journaled else entry.state,
                        "error": problem,
                        **rollback_of(error),
                        "journaled": journaled,
                    }
                )
                continue
            self._append(
                entry.entry_id,
                "UNDONE",
                entry.run_id,
                entry.scope,
                "The original file is back.",
                details,
            )
            results.append({"repair_id": entry.entry_id, "state": "UNDONE", **details})
        return {
            "results": results,
            "count": len(results),
            "media_changed": any(result["state"] == "UNDONE" for result in results),
        }

    def _undo_repair(
        self, entry: JournalEntry, forward: Mapping[str, Any], backup: Path
    ) -> dict[str, Any]:
        path = Path(entry.scope)
        details = dict(forward["details"])
        recovery_path = Path(str(details["recovery_path"]))
        original_sha = str(entry.started["sha256"])
        remuxed_sha = details.get("sha256") if forward["state"] == "REPAIRED" else None
        staged_sha = details.get("staged_sha256")
        displaced: SourceIdentity | None = None
        already_original = False
        if path_present(path):
            current = capture_source_identity(path)
            if current.sha256_hex == original_sha:
                already_original = True
            elif current.sha256_hex in {remuxed_sha, staged_sha} - {None}:
                displaced = current
            else:
                raise ValueError(
                    "The MP3 changed after its repair. Undo the later write before "
                    "undoing the repair."
                )
        # 0.8.63: the original is proven and staged beside the name before the MP3 moves; a
        # missing or different recovery copy changes nothing.
        moved: dict[str, Any] = {}
        if not already_original:
            parked = reinstate(
                path,
                recovery_path,
                original_sha,
                backup=backup,
                namespace=RECOVERY_NAMESPACE,
                displaced=displaced,
            )
            if parked is not None:
                moved = {"mp3_recovery_path": str(parked[0]), "mp3_sha256": parked[1]}
        staged = Path(str(details["staged_path"])) if details.get("staged_path") else None
        if forward["state"] == "ORIGINAL_RECOVERED" and staged is not None:
            moved.update(
                leftover_to_recovery(
                    staged, staged_sha, backup=backup, namespace=RECOVERY_NAMESPACE
                )
            )
        self._register(path)
        return {
            **moved,
            "restored_path": str(path),
            "restored_sha256": original_sha,
            "already_original": already_original,
        }

    def journal(self, *, run_id: str | None = None, limit: int = 200) -> dict[str, Any]:
        entries = self._journal().list_recent(limit=limit, run_id=run_id)
        return {
            "entries": [entry.document() for entry in entries],
            "count": len(entries),
            "runs": self._journal().runs(limit=20),
            "interrupted": [
                entry.entry_id
                for entry in entries
                if entry.state in {"STARTED", "STAGED", "ORIGINAL_RECOVERED"}
            ],
        }


def _candidate(record: InventoryRecord, mode: str) -> dict[str, Any] | None:
    """One candidates item when the record's bytes are RIFF-wrapped MPEG under .mp3, else None
    (at most two 4 KiB reads for any other file)."""

    from beatneat.audio.media import sniff_container
    from beatneat.domain.audit_currency import effective_verdict
    from beatneat.domain.source_damage import classify_source_integrity

    path = Path(record.path)
    if path.suffix.casefold() != ".mp3" or record.size_bytes == 0:
        return None
    if sniff_container(path) != "wav":
        return None
    layout = riff_mp3.inspect_riff_mp3(path)
    if layout is None:
        return None
    try:
        tag = riff_mp3.read_carried_tag(path, layout)
    except OSError:
        tag = b""
    damage = classify_source_integrity(*effective_verdict(record))
    reason: str | None = None
    if layout.first_frame.layer == 1:
        reason = "unsupported_layer"
    elif layout.gap_bytes:
        reason = "frames_interrupted"
    return {
        "path": str(path),
        "size_bytes": record.size_bytes,
        "title": record.title,
        "artist": record.artist,
        "album": record.album,
        "damage_summary": damage.summary,
        "layout": layout.document(),
        "stream": layout.first_frame.document(),
        "frame_count": layout.frame_count,
        "duration_seconds": round(layout.duration_seconds, 3),
        "tags": _tags_document(layout, tag),
        "repairable": reason is None,
        "reason": reason,
        "offer": (
            {"operation": PREVIEW_OPERATION, "arguments": {"paths": [str(path)]}}
            if mode == "offer" and reason is None
            else None
        ),
    }


def _tags_document(layout: riff_mp3.RiffMpegLayout, tag: bytes) -> dict[str, Any]:
    return {
        "id3v2": riff_mp3.tag_summary(tag) if tag else None,
        "id3v2_source": layout.carried_id3v2_source,
        "id3v1": layout.trailing_id3v1,
        # Both: the RIFF's own id3 chunk stays in the original (managed recovery) only.
        "riff_id3_chunk_not_carried": layout.leading_id3v2 is not None
        and layout.riff_id3_chunk is not None,
        "riff_info": dict(layout.riff_info),
    }


def _layout_key(layout: riff_mp3.RiffMpegLayout) -> dict[str, Any]:
    """What a remux of this layout copies (bound into the confirmation, checked again)."""

    tag = layout.carried_id3v2
    return {
        "method": layout.method,
        "frames": [layout.frames.offset, layout.frames.size],
        "frame_count": layout.frame_count,
        "id3v2": None if tag is None else [tag.offset, tag.size],
        "id3v1": layout.trailing_id3v1,
    }


def _forward(entry: JournalEntry) -> dict[str, Any]:
    """The forward state an undo starts from (an UNDO_FAILED keeps it), with its details."""

    if entry.state == "UNDO_FAILED":
        forward = entry.outcome.get("forward")
        if isinstance(forward, Mapping):
            return dict(forward)
    return {"state": entry.state, "details": dict(entry.outcome)}


def _unchanged(path: Path, item: Mapping[str, Any]) -> bool:
    try:
        current = capture_source_identity(path)
    except (OSError, ValueError):
        return False
    return current.size_bytes == int(item["size_bytes"]) and current.sha256_hex == item["sha256"]


def _confirmation(items: Sequence[Mapping[str, Any]], mode: str) -> str:
    bound = [
        {
            "path": item["path"],
            "sha256": item["sha256"],
            "size_bytes": item["size_bytes"],
            "modified_time_ns": item["modified_time_ns"],
            "action": item["action"],
            "layout": item["layout_key"],
        }
        for item in items
    ]
    payload = json.dumps({"mode": mode, "items": bound}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = [
    "MAX_CANDIDATES",
    "MAX_PATHS",
    "PREVIEW_OPERATION",
    "RECOVERY_NAMESPACE",
    "RiffWrappedMp3Operations",
]
