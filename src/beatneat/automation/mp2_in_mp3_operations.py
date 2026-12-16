"""MPEG Layer II audio under an .mp3 name: convert to a real MP3, or rename to .mp2 (ruling dj).

0.7.97 part B. Example: Marty Stuart "High On A Mountain Top" is MPEG-1 Layer II audio named
``.mp3``; the MP3 writer refuses it, so its decided tags could not be written. Rule (dj): by
default the tool converts such a file to a real MP3 when it can, and renames it otherwise
(``mp2_in_mp3_container``: ``convert_to_mp3`` default, ``rename_to_mp2``, ``report``).

* ``library.content_mismatch.audit`` (and ``library.integrity_audit``) list such a file
  (``content`` ``mpeg_layer_2``, suggested ``.mp2``); ``audio.mp2_conversion`` detects it from
  the first two frame headers.
* :meth:`Mp2InMp3Operations.preview` (read-only) binds each named file's bytes (size, time,
  SHA-256), its stream (version, layer, rate, mode, bitrate), the action the setting gives
  (``convert``, or ``rename`` when the setting says so or ffmpeg has no libmp3lame), the Layer III
  bitrate (``mp2_conversion_bitrate``) and the ``.mp2`` name into a confirmation id.
* :meth:`execute` (the preview's confirmation; an operation run that stops between files) journals
  each file (``mp2_container_events``, migration 0078). **Convert**: ``STARTED``; the Layer III
  copy encoded beside the file under a hidden staging name, the ID3v2 tag (cover included)
  copied frame for frame, then checked (Layer III frames, a clean decode, the length within
  50 ms of the source's, the same tag frames): ``STAGED``; the original moved to managed recovery
  (``<backup folder>/mp2-conversion-recovery/<id>/<name>``: a byte-verified copy, then the source
  removed; never deleted): ``ORIGINAL_RECOVERED``; the copy promoted to the original name and
  verified by SHA-256: ``CONVERTED``; then the file is scanned again, audited and fingerprinted
  (its record, path and decisions stay). A conversion that cannot be made (no encoder, the Layer
  II audio does not decode, a failed check) falls back to the **rename**: the filename-only
  transaction (verified backup, journal, Undo, playlist carry) to ``<stem>.mp2``: ``RENAMED``.
  Any later failure restores the original and journals ``FAILED``.
* :meth:`undo` puts a ``CONVERTED`` file back: the MP3 (unchanged since, by SHA-256) goes to
  managed recovery and the original MP2 bytes come back from recovery (verified); a ``RENAMED``
  file goes back through ``library.rename.undo``. ``UNDONE`` or ``UNDO_FAILED`` (retryable).

Nothing is ever deleted; the original stays in recovery after the conversion and the MP3 after
an Undo.

0.8.63, the transaction the lossless repairs share (``automation.recovery_transaction``):
``STAGED`` names the exact recovery copy and the confirmed SHA-256 before the original leaves its
name, and the move proves its copy and the retired file against them; the MP3 takes the free name
never over a file; Undo and a failed promotion's rollback prove the recovery copy and stage it
beside the name before the MP3 moves; Undo finishes a conversion interrupted at ``STAGED``. An
Undo that fails from an interrupted ``ORIGINAL_RECOVERED`` entry is reported, not journaled (this
journal has no such transition).
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application import move_warnings
from beatneat.application.companion_files import path_present
from beatneat.application.duplicate_recycle import _move_to_managed_recovery
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenameService,
    _publish_without_replace,
    extension_change_plan,
)
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.audio import mp2_conversion
from beatneat.automation.audio_repair_operations import AudioRepairOperations, own_snapshots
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
from beatneat.db.media_repair_journal import MP2_CONTAINER_SPEC
from beatneat.db.plex_repair_journal import (
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.domain.path_limits import bounded_operation_name

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_PATHS: Final = 256
RECOVERY_NAMESPACE: Final = "mp2-conversion-recovery"
TARGET_SUFFIX: Final = ".mp2"
_STAGE_MARKER: Final = "stage"
_UNDOABLE: Final = frozenset({"CONVERTED", "RENAMED", "ORIGINAL_RECOVERED", "UNDO_FAILED"})


class Mp2InMp3Operations:
    """``library.mp2_in_mp3.preview`` / ``.execute`` / ``.undo`` / ``.journal`` (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, MP2_CONTAINER_SPEC)

    def _ffmpeg(self) -> str | None:
        from beatneat.audio.quality_analysis import resolve_ffmpeg

        return resolve_ffmpeg(self._service._settings().ffmpeg_executable)

    # -- preview --------------------------------------------------------------------------------

    def preview(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Each named file's facts and planned action, bound into a confirmation id."""

        service = self._service
        if not 1 <= len(paths) <= MAX_PATHS:
            raise ValueError(f"library.mp2_in_mp3 takes 1-{MAX_PATHS} paths.")
        records = service._inventory_records([Path(path) for path in paths], maximum=MAX_PATHS)
        settings = service._settings()
        mode = settings.mp2_in_mp3_container
        ffmpeg = self._ffmpeg()
        encoder = mp2_conversion.encoder_available(ffmpeg)
        backup = (
            Path(str(settings.backup_directory)).expanduser().resolve(strict=False)
            if settings.backup_directory
            else None
        )
        items: list[dict[str, Any]] = []
        for record in records:
            items.append(self._item(Path(record.path), mode=mode, encoder=encoder, backup=backup))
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
            **move_warnings.preview_moves(
                settings,
                (
                    (item["path"], item["rename_target"])
                    for item in ready
                    if not item["rename_target_exists"]
                ),
                fallback=mode == "convert_to_mp3" and encoder,
            ),
            "convert_count": sum(item.get("action") == "convert" for item in ready),
            "rename_count": sum(item.get("action") == "rename" for item in ready),
            "settings": {
                "mp2_in_mp3_container": mode,
                "mp2_conversion_bitrate": settings.mp2_conversion_bitrate,
            },
            "encoder": {"ffmpeg": bool(ffmpeg), "libmp3lame": encoder},
            "recovery_folder": None if backup is None else str(backup / RECOVERY_NAMESPACE),
            "recovery_capacity": capacity,
            "confirmation_id": _confirmation(ready, mode) if ready else None,
            "executable": bool(ready),
            "media_changed": False,
        }

    def _item(self, path: Path, *, mode: str, encoder: bool, backup: Path | None) -> dict[str, Any]:
        item: dict[str, Any] = {"path": str(path)}
        if path.suffix.casefold() != ".mp3":
            return {**item, "status": "skipped", "reason": "not_an_mp3_name"}
        facts = mp2_conversion.mpeg_stream_facts(path)
        if facts is None:
            return {**item, "status": "skipped", "reason": "no_mpeg_frames"}
        if facts.layer != 2:
            return {
                **item,
                "status": "skipped",
                "reason": "not_layer_2",
                "stream": facts.document(),
            }
        try:
            identity = capture_source_identity(path)
        except (OSError, ValueError) as error:
            return {**item, "status": "refused", "reason": "unreadable", "error": str(error)[:300]}
        settings = self._service._settings()
        bitrate, encoder_plan = mp2_conversion.layer3_bitrate(
            settings.mp2_conversion_bitrate, facts
        )
        target = path.with_suffix(TARGET_SUFFIX)
        action = "report" if mode == "report" else "rename"
        fallback: str | None = None
        if mode == "convert_to_mp3":
            if encoder:
                action = "convert"
            else:
                fallback = "no_encoder"
        item.update(
            size_bytes=identity.size_bytes,
            modified_time_ns=identity.modified_time_ns,
            sha256=identity.sha256_hex,
            stream=facts.document(),
            action=action,
            rename_target=str(target),
            rename_target_exists=target.exists(),
        )
        if fallback:
            item["fallback_reason"] = fallback
        if action == "convert":
            item["layer3"] = {**encoder_plan, "arguments": bitrate}
            item["tags"] = _tag_summary(path)
        if mode == "report":
            return {
                **item,
                "status": "report",
                "reason": ("MPEG Layer II under .mp3 is set to Report only."),
            }
        if backup is None:
            return {**item, "status": "refused", "reason": "no_backup_directory"}
        if action == "rename" and target.exists():
            return {**item, "status": "refused", "reason": "rename_target_exists"}
        return {**item, "status": "ready"}

    # -- 0.8.63: Apply's "Convert it first" ---------------------------------------------------

    def apply_item(self, path: Path) -> dict[str, Any]:
        """One file's conversion plan for Review's Apply (read-only): the preview's item, with
        ``unavailable`` naming why it cannot convert (the MPEG Layer II setting's other choice,
        ``no_encoder`` or ``no_backup_directory``). Apply converts only (``action`` convert);
        it never falls back to the rename."""

        settings = self._service._settings()
        mode = str(settings.mp2_in_mp3_container)
        encoder = mp2_conversion.encoder_available(self._ffmpeg())
        backup = (
            Path(str(settings.backup_directory)).expanduser().resolve(strict=False)
            if settings.backup_directory
            else None
        )
        item = self._item(Path(path), mode=mode, encoder=encoder, backup=backup)
        if mode != "convert_to_mp3":
            item["unavailable"] = mode
        elif not encoder:
            item["unavailable"] = "no_encoder"
        elif backup is None:
            item["unavailable"] = "no_backup_directory"
        elif item.get("status") != "ready" or item.get("action") != "convert":
            item["unavailable"] = str(item.get("reason") or item.get("status") or "not_ready")
        return item

    def convert_before_write(
        self, path: Path, *, expected_sha256: str | None = None, run: str | None = None
    ) -> dict[str, Any]:
        """Convert one approved file just before Apply writes its tags: the same checks,
        journal (``mp2_container_events``), verification, recovery copy and registration as
        ``library.mp2_in_mp3.execute``, with its Undo (``library.mp2_in_mp3.undo``), but no
        rename when the conversion cannot be made. ``expected_sha256``: the bytes Apply
        confirmed. Returns the conversion's result (``state`` CONVERTED or FAILED), or the
        item when it was not ready. 0.8.64: ``run`` (Apply's step token) is the journal run, so
        Apply finds a conversion recorded before an error and puts it back."""

        item = self.apply_item(path)
        if item.get("unavailable") is not None:
            return {**item, "state": "NOT_READY"}
        if expected_sha256 is not None and item.get("sha256") != expected_sha256:
            return {**item, "state": "NOT_READY", "unavailable": "source_changed"}
        settings = self._service._settings()
        backup = Path(str(settings.backup_directory)).expanduser().resolve(strict=False)
        return self._convert(
            item,
            run=run or uuid.uuid4().hex,
            backup=backup,
            rename_fallback=False,
            keep_decisions=True,
        )

    # -- execute --------------------------------------------------------------------------------

    def execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Convert (or rename) each ready file of an unchanged preview (see the module)."""

        current = self.preview(paths)
        if not current["executable"] or current["confirmation_id"] != confirmation_id:
            raise ValueError("The confirmation does not match the current MP2 preview.")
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
            if item["action"] == "convert":
                result = self._convert(item, run=run, backup=backup)
            else:
                result = self._rename(
                    item, run=run, backup=backup, fallback=item.get("fallback_reason")
                )
            result["elapsed_seconds"] = round(time.monotonic() - started, 3)
            results.append(result)
        if progress is not None:
            progress(len(ready), len(ready), "done")
        counts: dict[str, int] = {}
        for result in results:
            counts[str(result["state"])] = counts.get(str(result["state"]), 0) + 1
        return {
            "run_id": run,
            "results": results,
            "counts": counts,
            "not_ready": [item for item in current["items"] if item["status"] != "ready"],
            "journal": {"operation": "library.mp2_in_mp3.journal", "arguments": {"run_id": run}},
            "undo": {"operation": "library.mp2_in_mp3.undo", "arguments": {"run_id": run}},
            "next_step": (
                "Re-synchronize the converted or renamed files so Plex can read them. "
                "Full Auto or Apply in Review can now write the decided tags."
            ),
            "media_changed": any(result["state"] in {"CONVERTED", "RENAMED"} for result in results),
        }

    def _start(
        self,
        item: Mapping[str, Any],
        *,
        run: str,
        entry: str,
        backup: Path,
        keep_decisions: bool = False,
    ) -> None:
        self._journal().append(
            NewJournalEvent(
                entry,
                "STARTED",
                run,
                str(item["path"]),
                f"{item['action'].title()} the MPEG Layer II file {Path(item['path']).name} "
                f"({'to a real MP3' if item['action'] == 'convert' else 'to .mp2'}).",
                {
                    "path": item["path"],
                    "action": item["action"],
                    "size_bytes": item["size_bytes"],
                    "modified_time_ns": item["modified_time_ns"],
                    "sha256": item["sha256"],
                    "stream": item["stream"],
                    "layer3": item.get("layer3"),
                    "rename_target": item["rename_target"],
                    "recovery_root": str(backup / RECOVERY_NAMESPACE),
                    # 0.8.64 (T1010b): Apply's conversion keeps the record's decisions on every
                    # way back, from whatever state its journal stopped at.
                    "kept_decisions": keep_decisions,
                    # 0.8.64: the Library's own snapshot of the file, so a put-back recognises
                    # the original's record even when the file was touched after its scan.
                    "recorded_snapshot": self._service._audio_repairs().library_snapshot(
                        Path(str(item["path"]))
                    ),
                },
            )
        )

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

    def _convert(
        self,
        item: Mapping[str, Any],
        *,
        run: str,
        backup: Path,
        rename_fallback: bool = True,
        keep_decisions: bool = False,
    ) -> dict[str, Any]:
        """Convert one file (see the module). ``rename_fallback`` False (0.8.63, Apply's
        "Convert it first"): a conversion that cannot be made fails, the file as it was.
        ``keep_decisions`` (0.8.63, the same): the converted file is registered as a verified
        repair is (``AudioRepairOperations.register``: its record, evidence and approved
        decision move to the new bytes, its facts and fingerprint are read again and it is
        audited), so the approval Apply confirmed still holds for the tag write; a scan would
        discard it."""

        entry = uuid.uuid4().hex
        path = Path(str(item["path"]))
        scope = str(item["path"])
        self._start(item, run=run, entry=entry, backup=backup, keep_decisions=keep_decisions)
        staged = path.parent / bounded_operation_name(
            stem=path.stem, token=entry, marker=_STAGE_MARKER, suffix=".mp3", parent=path.parent
        )
        ffmpeg = self._ffmpeg()
        fallback: str | None = None
        verification: dict[str, Any] = {}
        conversion: mp2_conversion.Conversion | None = None
        try:
            if not _unchanged(path, item):
                raise mp2_conversion.ConversionError(
                    "The file changed after the preview.", code="source_changed"
                )
            facts = mp2_conversion.mpeg_stream_facts(path)
            if facts is None or facts.layer != 2:
                raise mp2_conversion.ConversionError(
                    "The file no longer reads as MPEG Layer II.", code="source_changed"
                )
            conversion = mp2_conversion.convert_to_layer3(
                ffmpeg,
                path,
                staged,
                facts=facts,
                bitrate_choice=self._service._settings().mp2_conversion_bitrate,
            )
            tags = mp2_conversion.copy_id3_tags(path, staged)
            verification = mp2_conversion.verify_conversion(str(ffmpeg), path, conversion)
            verification["tags_copied"] = tags
            if not verification["verified"]:
                failed = [name for name, ok in verification["checks"].items() if not ok]
                raise mp2_conversion.ConversionError(
                    "The converted copy failed its checks: " + ", ".join(failed),
                    code="verification_failed",
                )
        except mp2_conversion.ConversionError as error:
            staged.unlink(missing_ok=True)
            if error.code == "source_changed":
                self._append(entry, "FAILED", run, scope, str(error), {"code": error.code})
                return {
                    "path": scope,
                    "conversion_id": entry,
                    "state": "FAILED",
                    "error": str(error),
                }
            fallback = error.code
            verification.setdefault("error", str(error)[:500])
        except (OSError, ValueError) as error:
            staged.unlink(missing_ok=True)
            fallback = "encode_failed"
            verification["error"] = f"{type(error).__name__}: {error}"[:500]
        if fallback is not None and not rename_fallback:
            # 0.8.63: Apply's "Convert it first" never renames: the file stays as it was.
            problem = str(verification.get("error") or fallback)[:500]
            self._append(
                entry,
                "FAILED",
                run,
                scope,
                f"The conversion could not be made; nothing changed: {problem}",
                {"code": fallback, "conversion": verification},
            )
            return {
                "path": scope,
                "conversion_id": entry,
                "state": "FAILED",
                "code": fallback,
                "error": problem,
            }
        if fallback is not None:
            return self._rename(
                item,
                run=run,
                backup=backup,
                fallback=fallback,
                entry=entry,
                started=True,
                conversion_error=verification,
            )
        if conversion is None:  # narrowed: a conversion was made when nothing fell back
            raise RuntimeError("No conversion was made.")
        staged_identity = capture_source_identity(staged)
        # 0.8.63: the recovery copy and the confirmed SHA-256 are journaled before the original
        # leaves its name; the move proves its copy and the retired file against them.
        bound = bound_recovery(backup, RECOVERY_NAMESPACE, entry, path)
        original_sha = str(item["sha256"])
        self._append(
            entry,
            "STAGED",
            run,
            scope,
            "The Layer III copy is encoded and verified beside the file.",
            {
                "staged_path": str(staged),
                "staged_sha256": staged_identity.sha256_hex,
                "staged_size_bytes": staged_identity.size_bytes,
                "recovery_path": str(bound),
                "recovery_sha256": original_sha,
                "encoder": conversion.encoder,
                "verification": verification,
            },
        )
        try:
            if not _unchanged(path, item):
                raise OSError("The file changed while it was converted.")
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
            return {"path": scope, "conversion_id": entry, **ended}
        self._append(
            entry,
            "ORIGINAL_RECOVERED",
            run,
            scope,
            "The original Layer II file is in managed recovery (byte-verified).",
            {
                "recovery_path": str(recovery_path),
                "recovery_sha256": digest,
                # 0.8.64: an Undo from here (Apply's put-back) keeps the record's decisions too.
                "kept_decisions": keep_decisions,
                "staged_path": str(staged),
                "staged_sha256": staged_identity.sha256_hex,
            },
        )
        try:
            # 0.8.63: never over a file (POSIX rename would replace one that arrived at the
            # free name since the move).
            _publish_without_replace(staged, path)
            promoted = capture_source_identity(path)
            if promoted.sha256_hex != staged_identity.sha256_hex:
                raise OSError("The promoted MP3 failed byte verification.")
        except Exception as error:
            rollback = roll_back_promotion(
                path,
                staged_identity.sha256_hex,
                recovery_path,
                original_sha,
                backup=backup,
                namespace=RECOVERY_NAMESPACE,
            )
            restored = bool(rollback["restored"])
            staged.unlink(missing_ok=True)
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
                    "conversion_id": entry,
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
                {"recovery_path": str(recovery_path), **rollback},
            )
            return {
                "path": scope,
                "conversion_id": entry,
                "state": "FAILED",
                "restored": restored,
                "recovery_path": str(recovery_path),
            }
        registration = (
            self._service._audio_repairs().register(
                path, previous=(int(item["size_bytes"]), int(item["modified_time_ns"]))
            )
            if keep_decisions
            else self._register(path)
        )
        self._append(
            entry,
            "CONVERTED",
            run,
            scope,
            "The file is a verified MPEG Layer III MP3 now; the original is in recovery.",
            {
                "sha256": promoted.sha256_hex,
                "size_bytes": promoted.size_bytes,
                "recovery_path": str(recovery_path),
                "original_sha256": item["sha256"],
                "registration": registration,
                "kept_decisions": keep_decisions,
            },
        )
        return {
            "path": scope,
            "conversion_id": entry,
            "state": "CONVERTED",
            "before_sha256": item["sha256"],
            "after_sha256": promoted.sha256_hex,
            "recovery_path": str(recovery_path),
            "verification": verification,
            "encoder": conversion.encoder,
            "registration": registration,
        }

    def _rename(
        self,
        item: Mapping[str, Any],
        *,
        run: str,
        backup: Path,
        fallback: str | None,
        entry: str | None = None,
        started: bool = False,
        conversion_error: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        service = self._service
        entry = entry or uuid.uuid4().hex
        scope = str(item["path"])
        path = Path(scope)
        if not started:
            self._start(item, run=run, entry=entry, backup=backup)
        try:
            plan = extension_change_plan(
                service.session_factory, path, suffix=TARGET_SUFFIX, backup_root=backup
            )
            if plan.members[0].source.sha256_hex != item["sha256"]:
                raise FilenameRenameError("The file changed after the preview.")
            service.require_tags_read_by_navidrome([path])
            with service._plex_playlists().scope(
                [path], operation_kind="library.mp2_in_mp3"
            ) as playlist_carry:
                receipt = FilenameRenameService(service.session_factory).execute(
                    plan, confirmation_id=plan.plan_id
                )
                member = receipt.plan.members[0]
                playlist_carry.moved(member.source.path, member.target_path)
            carry = playlist_carry.summary()
        except (FilenameRenameError, OSError, ValueError) as error:
            self._append(
                entry,
                "FAILED",
                run,
                scope,
                f"The rename to .mp2 was refused; nothing changed: {error}"[:500],
                {"fallback_reason": fallback, "conversion": dict(conversion_error or {})},
            )
            return {"path": scope, "conversion_id": entry, "state": "FAILED", "error": str(error)}
        target = str(plan.members[0].target_path)
        self._append(
            entry,
            "RENAMED",
            run,
            scope,
            f"Renamed to {Path(target).name}"
            + (f" (conversion not possible: {fallback})" if fallback else "")
            + ".",
            {
                "target": target,
                "filename_operation_id": receipt.operation_id,
                "fallback_reason": fallback,
                "conversion": dict(conversion_error or {}),
                **({"playlist_carry": carry} if carry is not None else {}),
            },
        )
        return {
            "path": scope,
            "conversion_id": entry,
            "state": "RENAMED",
            "target": target,
            "filename_operation_id": receipt.operation_id,
            "fallback_reason": fallback,
        }

    def _register(self, path: Path) -> dict[str, Any]:
        """Scan the converted file again (same path, same record), audit and fingerprint it."""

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
        self, *, conversion_ids: Sequence[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """Put converted files back to their original MP2 bytes and renamed files back to
        their .mp3 names (see the module)."""

        journal = self._journal()
        if (not conversion_ids) == (run_id is None):
            raise ValueError("Name conversion_ids or a run_id.")
        entries: list[JournalEntry] = []
        if run_id is not None:
            entries = list(journal.run_entries(run_id))
        else:
            for value in conversion_ids or ():
                validate_hex_id(value, "A conversion id")
                found = journal.entry(value)
                if found is not None:
                    entries.append(found)
        if not entries:
            raise ValueError("No such MP2 conversion in the journal.")
        # 0.8.63: as the lossless repairs' Undo; an unset folder is never the current folder.
        directory = self._service._settings().backup_directory
        if not directory:
            raise ValueError("Choose a backup folder in Settings first.")
        backup = Path(str(directory)).expanduser()
        results: list[dict[str, Any]] = []
        for entry in entries:
            resumed = False
            if entry.state == "STAGED":
                # 0.8.63: a conversion interrupted after STAGED named its recovery copy.
                try:
                    found = resume_staged(
                        entry, append=self._append, reload=journal.entry, noun="conversion"
                    )
                except Exception as error:
                    results.append(
                        {
                            "conversion_id": entry.entry_id,
                            "state": entry.state,
                            "error": f"{type(error).__name__}: {error}"[:500],
                            "journaled": False,
                        }
                    )
                    continue
                resumed, entry = found is not entry, found
            if entry.state not in _UNDOABLE:
                result: dict[str, Any] = {"conversion_id": entry.entry_id, "state": entry.state}
                if resumed:
                    result.update(resumed=True, message=entry.message)
                results.append(result)
                continue
            forward = _forward(entry)
            try:
                if forward["state"] == "RENAMED":
                    undone = self._service.undo_filename_rename(
                        str(forward["details"]["filename_operation_id"])
                    )
                    details: dict[str, Any] = {"filename_undo": undone.get("operation_id")}
                else:
                    details = self._undo_conversion(entry, forward, backup)
            except Exception as error:
                problem = f"{type(error).__name__}: {error}"[:500]
                # 0.8.63: the MP2 journal has no UNDO_FAILED after ORIGINAL_RECOVERED; such an
                # entry stays as it is (retryable) instead of failing the whole Undo.
                journaled = (entry.state, "UNDO_FAILED") in MP2_CONTAINER_SPEC.transitions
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
                        "conversion_id": entry.entry_id,
                        "state": "UNDO_FAILED" if journaled else entry.state,
                        "error": problem,
                        **rollback_of(error),
                        "journaled": journaled,
                    }
                )
                continue
            if resumed:
                details["resumed"] = True
            try:
                self._append(
                    entry.entry_id,
                    "UNDONE",
                    entry.run_id,
                    entry.scope,
                    "The original file is back.",
                    details,
                )
            except Exception as error:
                # 0.8.64: the original is back and any copy parked: the result names them (so
                # they are counted) and says the Undo was not recorded. The entry stays open;
                # its next Undo finds the original in place and records it.
                results.append(
                    {
                        **details,
                        "conversion_id": entry.entry_id,
                        "state": entry.state,
                        "message": "The original file is back, but its Undo could not be recorded.",
                        "error": f"{type(error).__name__}: {error}"[:500],
                        "journaled": False,
                        "restored": True,
                    }
                )
                continue
            results.append({"conversion_id": entry.entry_id, "state": "UNDONE", **details})
        return {
            "results": results,
            "count": len(results),
            # 0.8.64: an original put back (its Undo recorded or not) changed media.
            "media_changed": any(
                result["state"] == "UNDONE" or result.get("restored") for result in results
            ),
        }

    def _undo_conversion(
        self, entry: JournalEntry, forward: Mapping[str, Any], backup: Path
    ) -> dict[str, Any]:
        path = Path(entry.scope)
        details = dict(forward["details"])
        recovery_path = Path(str(details["recovery_path"]))
        original_sha = str(entry.started["sha256"])
        converted_sha = details.get("sha256") if forward["state"] == "CONVERTED" else None
        staged_sha = details.get("staged_sha256")
        displaced: SourceIdentity | None = None
        already_original = False
        previous: tuple[int, int] | None = None
        if path_present(path):
            current = capture_source_identity(path)
            if current.sha256_hex == original_sha:
                already_original = True  # an interrupted conversion that never moved it
            elif current.sha256_hex in {converted_sha, staged_sha} - {None}:
                displaced = current
            elif forward["state"] == "CONVERTED":
                raise ValueError(
                    "The MP3 changed after conversion. Undo the later write before "
                    "undoing the conversion."
                )
            else:
                raise ValueError("The file's name is taken; nothing was restored.")
        if displaced is not None:
            previous = (displaced.size_bytes, displaced.modified_time_ns)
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
        repairs = self._service._audio_repairs()
        kept_decisions = bool(details.get("kept_decisions") or entry.started.get("kept_decisions"))
        if kept_decisions and already_original:
            # 0.8.64: the original was already back (an earlier Undo restored it and only its
            # record failed): the record stays as it is when it is the file at the name, or is
            # moved from the original's own snapshot; never read again as a new file, which
            # would drop its approval.
            return {
                "restored_path": str(path),
                "restored_sha256": original_sha,
                "registration": self._registration_kept(repairs, path, entry.started),
                "already_original": True,
            }
        if kept_decisions and previous is None and not already_original:
            # 0.8.64 (T1010b): the name was empty (stopped before the new file took it): the
            # record's own snapshot is the one its decisions are bound to. A record of another
            # file at the name gives None: the original is scanned again and that file's
            # decisions never carry over.
            previous = repairs.recorded_snapshot(path, entry.started)
        try:
            if kept_decisions and previous is not None:
                # 0.8.63: a conversion Apply made first keeps the record's decisions on the way
                # back.
                registration = repairs.register(path, previous=previous)
            else:
                registration = self._register(path)
        except Exception as error:
            # 0.8.64: the original is back: a registration that fails never makes the Undo look
            # failed (Activity says what is on disk).
            registration = {"error": f"{type(error).__name__}: {error}"[:300]}
        result = {
            **moved,
            "restored_path": str(path),
            "restored_sha256": original_sha,
            "registration": registration,
        }
        if already_original:
            result["already_original"] = True
        return result

    def _registration_kept(
        self, repairs: AudioRepairOperations, path: Path, started: Mapping[str, Any]
    ) -> dict[str, Any]:
        """0.8.64: the registration of an original already back after a conversion that kept
        decisions: kept while the record is the file at the name; moved to it from the
        original's own snapshot (:func:`own_snapshots`); else scanned again (the record is
        another file's, so its decisions never carry over)."""

        try:
            stat = path.stat()
            record = repairs.library_snapshot(path)
            if record == (stat.st_size, stat.st_mtime_ns):
                return {"inventory": "kept"}
            if record is not None and record in own_snapshots(started):
                return repairs.register(path, previous=record)
            return self._register(path)
        except Exception as error:
            # The original is back: a registration that fails never makes the Undo look failed.
            return {"error": f"{type(error).__name__}: {error}"[:300]}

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


def _tag_summary(path: Path) -> dict[str, Any]:
    from mutagen.id3 import ID3, ID3NoHeaderError

    try:
        tags = ID3(path)  # type: ignore[no-untyped-call]
    except (ID3NoHeaderError, OSError, ValueError):
        return {"id3v2": False, "frames": 0, "covers": 0}
    return {
        "id3v2": True,
        "frames": len(tags),
        "covers": len(tags.getall("APIC")),  # type: ignore[no-untyped-call]
        "title": str(tags["TIT2"].text[0]) if "TIT2" in tags else None,
    }


def _confirmation(items: Sequence[Mapping[str, Any]], mode: str) -> str:
    bound = [
        {
            "path": item["path"],
            "sha256": item["sha256"],
            "size_bytes": item["size_bytes"],
            "modified_time_ns": item["modified_time_ns"],
            "action": item["action"],
            "target": item["rename_target"],
            "layer3": (item.get("layer3") or {}).get("arguments"),
        }
        for item in items
    ]
    payload = json.dumps({"mode": mode, "items": bound}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = ["MAX_PATHS", "RECOVERY_NAMESPACE", "TARGET_SUFFIX", "Mp2InMp3Operations"]
