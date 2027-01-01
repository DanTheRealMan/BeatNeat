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
  each file (``mp2_container_events``, migration 0078). **Convert**: the Layer III copy is encoded
  beside the file under a hidden name, the ID3v2 tag (cover included) copied frame for frame, then
  checked (Layer III frames, a clean decode, the length within 50 ms of the source's, the same tag
  frames); it takes the song's place, and the original stays in the backup folder
  (``mp2-conversion-recovery``): ``CONVERTED``. Then the file is scanned again, audited and
  fingerprinted. A conversion that cannot be made (no encoder, the Layer II audio does not decode, a
  failed check) falls back to the **rename**: the filename-only transaction (verified backup,
  journal, Undo, playlist carry) to ``<stem>.mp2``: ``RENAMED``.
* :meth:`undo` puts the original MP2 bytes back; a ``RENAMED`` file goes back through
  ``library.rename.undo``.

The steps of the write, what happens after a stop, and Undo are ``automation/media_repairs``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Final

from beatneat.application import move_warnings
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenameService,
    extension_change_plan,
)
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.playlists_left import (
    PLAYLISTS_LEFT,
    playlists_left_from,
    playlists_left_in,
    playlists_left_sentences,
)
from beatneat.application.taken_names import TakenNames
from beatneat.audio import mp2_conversion
from beatneat.automation.media_repairs import (
    MediaRepairs,
    Progress,
    Snapshot,
    forward_of,
    spelled,
    unchanged,
)
from beatneat.automation.recovery_transaction import discard, hidden_name, words
from beatneat.db.media_repair_journal import MP2_CONTAINER_SPEC
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.trimmed_audio import before_trim

MAX_PATHS: Final = 256
RECOVERY_NAMESPACE: Final = "mp2-conversion-recovery"
TARGET_SUFFIX: Final = ".mp2"


class Mp2InMp3Operations(MediaRepairs):
    """``library.mp2_in_mp3.preview`` / ``.execute`` / ``.undo`` / ``.journal`` (see the module)."""

    SPEC = MP2_CONTAINER_SPEC
    NAMESPACE = RECOVERY_NAMESPACE
    OPERATION = "library.mp2_in_mp3"
    WHAT = "MP2 conversion"
    ID = "conversion_id"
    DONE = "CONVERTED"
    BOUND = ("action", "rename_target", "layer3")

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
        backup = self._backup()
        items = [
            self._item(Path(record.path), mode=mode, encoder=encoder, backup=backup)
            for record in records
        ]
        ready = [item for item in items if item["status"] == "ready"]
        bound = {
            "mp2_in_mp3_container": mode,
            "mp2_conversion_bitrate": settings.mp2_conversion_bitrate,
        }
        return {
            **self._envelope(items, bound, backup),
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
            "encoder": {"ffmpeg": bool(ffmpeg), "libmp3lame": encoder},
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
            return {**item, "status": "refused", "reason": "unreadable", "error": words(error)}
        settings = self._service._settings()
        bitrate, encoder_plan = mp2_conversion.layer3_bitrate(
            settings.mp2_conversion_bitrate, facts
        )
        target = path.with_suffix(TARGET_SUFFIX)
        if target.exists() and mode != "report":
            alternative = TakenNames(self._service.session_factory, settings).alternative(
                path, target, path.parent
            )
            if alternative is not None:
                item.update(occupied=str(target), ask=settings.tranche_filename_collisions == "ask")
                target = alternative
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

        mode = str(self._service._settings().mp2_in_mp3_container)
        encoder = mp2_conversion.encoder_available(self._ffmpeg())
        backup = self._backup()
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
        backup = self._backup()
        if backup is None:  # narrowed: such an item is not ready
            return {**item, "state": "NOT_READY", "unavailable": "no_backup_directory"}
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
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Convert (or rename) each ready file of an unchanged preview (see the module)."""

        def carry_out(item: dict[str, Any], run: str, backup: Path) -> dict[str, Any]:
            if item["action"] == "convert":
                return self._convert(item, run=run, backup=backup)

            def rename() -> dict[str, Any]:
                with self._begun(item, run=run, backup=backup) as entry:
                    return self._rename(
                        entry, item, backup=backup, fallback=item.get("fallback_reason")
                    )

            return self._alone(item, rename)

        done = self._execute_confirmed(
            self.preview(paths), confirmation_id, carry_out, is_cancelled, progress
        )
        return {
            **done,
            "next_step": (
                "Re-synchronize the converted or renamed files so Plex can read them. "
                "Full Auto or Apply in Review can now write the decided tags."
            ),
            "media_changed": done["media_changed"] or "RENAMED" in done["counts"],
        }

    def _begun(
        self, item: Mapping[str, Any], *, run: str, backup: Path, keep_decisions: bool = False
    ) -> AbstractContextManager[JournalEntry]:
        aim = "to a real MP3" if item["action"] == "convert" else "to .mp2"
        before = self._remembered({"kept_decisions": keep_decisions}, Path(str(item["path"])))
        return self._working(
            item,
            run=run,
            backup=backup,
            message=f"{item['action'].title()} the MPEG Layer II file {Path(item['path']).name} "
            f"({aim}).",
            action=item["action"],
            stream=item["stream"],
            layer3=item.get("layer3"),
            rename_target=item["rename_target"],
            # 0.8.64 (T1010b): Apply's conversion keeps the record's decisions on every way back,
            # from whatever state its journal stopped at.
            kept_decisions=keep_decisions,
            **({"library_before": before} if before else {}),
        )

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

        return self._alone(
            item, lambda: self._convert_alone(item, run, backup, rename_fallback, keep_decisions)
        )

    def _convert_alone(
        self,
        item: Mapping[str, Any],
        run: str,
        backup: Path,
        rename_fallback: bool,
        keep_decisions: bool,
    ) -> dict[str, Any]:
        with self._begun(item, run=run, backup=backup, keep_decisions=keep_decisions) as entry:
            named = {"path": entry.scope, "conversion_id": entry.entry_id}
            place = spelled(Path(entry.scope))
            staged = hidden_name(place, entry.entry_id, self.STAGE)
            ffmpeg = self._ffmpeg()
            verification: dict[str, Any] = {}
            try:
                if not unchanged(place, item):
                    raise mp2_conversion.ConversionError(
                        "The file changed after the preview.", code="source_changed"
                    )
                facts = mp2_conversion.mpeg_stream_facts(place)
                if facts is None or facts.layer != 2:
                    raise mp2_conversion.ConversionError(
                        "The file no longer reads as MPEG Layer II.", code="source_changed"
                    )
                conversion = mp2_conversion.convert_to_layer3(
                    ffmpeg,
                    place,
                    staged,
                    facts=facts,
                    bitrate_choice=self._service._settings().mp2_conversion_bitrate,
                )
                tags = mp2_conversion.copy_id3_tags(place, staged)
                verification = mp2_conversion.verify_conversion(str(ffmpeg), place, conversion)
                verification["tags_copied"] = tags
                if not verification["verified"]:
                    failed = [name for name, ok in verification["checks"].items() if not ok]
                    raise mp2_conversion.ConversionError(
                        "The converted copy failed its checks: " + ", ".join(failed),
                        code="verification_failed",
                    )
                made = capture_source_identity(staged)
            except (mp2_conversion.ConversionError, OSError, ValueError) as error:
                converting = isinstance(error, mp2_conversion.ConversionError)
                code = error.code if converting else "encode_failed"  # type: ignore[union-attr]
                left: list[dict[str, Any]] = []
                discard(staged, None, left)
                verification.setdefault("error", words(error))
                if code == "source_changed" or not rename_fallback:
                    # 0.8.63: Apply's "Convert it first" never renames: the file stays as it was.
                    told = {"conversion": verification, "left_behind": left}
                    return {**named, **self._refused(entry, words(error), code, **told)}
                return self._rename(
                    entry, item, backup=backup, fallback=code, conversion_error=verification
                )
            result = self._swap_in(
                entry,
                backup=backup,
                place=place,
                staged=staged,
                made=made,
                message="The Layer III copy is encoded and verified beside the file.",
                details={"encoder": conversion.encoder, "verification": verification},
            )
            return {**result, "verification": verification, "encoder": conversion.encoder}

    def _rename(
        self,
        entry: JournalEntry,
        item: Mapping[str, Any],
        *,
        backup: Path,
        fallback: str | None,
        conversion_error: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        service, path = self._service, Path(entry.scope)
        named = {"path": entry.scope, "conversion_id": entry.entry_id}
        try:
            plan = extension_change_plan(
                service.session_factory,
                path,
                suffix=TARGET_SUFFIX,
                backup_root=backup,
                reviewed_target=Path(item["rename_target"]),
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
            self._step(
                entry,
                "FAILED",
                f"The rename to .mp2 was refused; nothing changed: {words(error)}",
                {"fallback_reason": fallback, "conversion": dict(conversion_error or {})},
            )
            return {**named, "state": "FAILED", "error": words(error)}
        target = str(plan.members[0].target_path)
        self._step(
            entry,
            "RENAMED",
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
            **named,
            "state": "RENAMED",
            "target": target,
            "filename_operation_id": receipt.operation_id,
            "fallback_reason": fallback,
        }

    # -- the Library and undo -------------------------------------------------------------------

    def _noun(self, started: Mapping[str, Any]) -> str:
        return "conversion"

    def _done(
        self, started: Mapping[str, Any], staged: Mapping[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        return (
            "The file is a verified MPEG Layer III MP3 now; the original is in the backup folder.",
            {"kept_decisions": bool(started.get("kept_decisions"))},
        )

    def _follow(
        self, started: Mapping[str, Any], staged: Mapping[str, Any], place: Path
    ) -> dict[str, Any]:
        previous = (int(started["size_bytes"]), int(started["modified_time_ns"]))
        return self._follow_original(started, place, previous)

    def _remembered(self, started: Mapping[str, Any], place: Path) -> dict[str, Any] | None:
        if not started.get("kept_decisions"):
            return None  # the converted file is read as a new one
        return before_trim(self._service.session_factory, place)

    def _follow_original(
        self, started: Mapping[str, Any], place: Path, previous: Snapshot
    ) -> dict[str, Any]:
        """0.8.63: a conversion Apply made first keeps the record's decisions, both ways."""

        if started.get("kept_decisions"):
            return dict(self._service._audio_repairs().register(place, previous=previous))
        return self._rescan(place)

    def _rescan(self, path: Path) -> dict[str, Any]:
        # A standalone conversion reads the result as a new file. A fingerprint
        # match during that scan cannot settle a gap before an earlier cover write.
        from beatneat.db.repositories import InventoryRepository

        with self._service.session_factory.begin() as session:
            inventory = InventoryRepository(session)
            if inventory.pending_recording(path) is not None:
                inventory.reopen_changed_approval(path)
        return super()._rescan(path)

    def undo(
        self, *, conversion_ids: Sequence[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """Put converted files back to their original MP2 bytes and renamed files back to
        their .mp3 names."""

        return self._undo(conversion_ids, run_id)

    def _undo_done(self, entry: JournalEntry, backup: Path | None) -> dict[str, Any]:
        forward = forward_of(entry)
        if forward["state"] != "RENAMED":
            return super()._undo_done(entry, backup)
        try:
            undone = self._service.undo_filename_rename(
                str(forward["details"]["filename_operation_id"]), synchronize_plex=False
            )
        except Exception as error:
            problem = words(error)
            self._step(
                entry,
                "UNDO_FAILED",
                f"The Undo stopped. {problem}",
                {"forward": forward, "problem": problem},
            )
            return {"state": "UNDO_FAILED", "error": problem, "journaled": True}
        playlists = playlists_left_in([undone])
        left = playlists_left_from(playlists.get(PLAYLISTS_LEFT))
        details = {"filename_undo": undone.get("operation_id"), **playlists}
        message = f"The original file is back. {playlists_left_sentences(left)}".strip()
        return {**self._record_undone(entry, message, details), **playlists}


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


__all__ = ["MAX_PATHS", "RECOVERY_NAMESPACE", "TARGET_SUFFIX", "Mp2InMp3Operations"]
