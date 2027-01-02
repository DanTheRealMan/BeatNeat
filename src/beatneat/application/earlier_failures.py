"""Read what remains of failures an older recovery pass recorded as final.

These observations describe files now. They do not finish an operation, repair a journal,
or make a change eligible for Undo. Only a current failed head enters the check. Only an
explicit request reads the evidence. The server counts candidates in the database alone.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from itertools import batched
from pathlib import Path
from typing import Any, Literal

from beatneat import platform_paths
from beatneat.application import companion_creation as creation
from beatneat.application import companion_removal, parallel_work
from beatneat.application import format_conversion_transactions as conversion
from beatneat.application import lossless_conversion as lossless
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import (
    REMOVABLE_COMPANION_SUFFIXES,
    CompanionFileError,
    path_present,
)
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_file_identity,
    checked_source_status,
)
from beatneat.application.sound_activity import (
    SOUND_COPY,
    SOUND_COPY_TAGS,
    SOUND_REPLACED,
    sound_source,
)
from beatneat.application.split_activity import is_split
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.companion_creation_repository import CompanionCreationEvent
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEvent,
    DuplicateRecoveryEventStore,
)
from beatneat.db.earlier_failures import FailedHead, failed_heads
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.lossless_conversion_repository import (
    LosslessConversionEvent,
    LosslessConversionEventStore,
)
from beatneat.db.plex_repair_journal import JournalEvent, RepairJournal, fold_entry
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.lossless_conversion import (
    encode_path,
    flac_target_path,
    is_lossless_conversion_source,
    staging_path,
)

type Finding = Literal["original", "output", "removed", "uncertain", "waiting"]

_EXPLANATION: dict[Finding, str] = {
    "original": "The original file matches the recorded bytes.",
    "output": "The file at the destination matches the verified result.",
    "removed": "The original name is free and the recovery copy matches.",
    "uncertain": "The files and the saved evidence do not prove what happened.",
    "waiting": "A drive or file could not be read. Check again when it is available.",
}


@dataclass(frozen=True, slots=True)
class EarlierFailure:
    operation_id: str
    action: str
    path: str
    undo: bool
    finding: Finding
    explanation: str
    activity_operation_id: str
    planned: str = ""
    recorded_at: datetime | None = None
    outcome: str = ""


@dataclass(frozen=True, slots=True)
class EarlierFailureReport:
    counts: dict[str, int]
    items: tuple[EarlierFailure, ...]
    available: int = 0
    checked: int = 0
    cancelled: bool = False
    next_offset: int | None = None

    @property
    def total(self) -> int:
        return sum(self.counts.values())


@dataclass(frozen=True, slots=True)
class _Plan:
    """Only plain evidence and a module-level file check cross the worker boundary."""

    row: EarlierFailure
    paths: tuple[Path, ...] = ()
    judge: Callable[[], Finding] | None = None


def empty_counts() -> dict[str, int]:
    return dict.fromkeys(_EXPLANATION, 0)


def check_earlier_failures(
    factory: SessionFactory,
    *,
    limit: int = 1000,
    offset: int = 0,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, EarlierFailure | None], None] | None = None,
) -> EarlierFailureReport:
    """Read one bounded page in journal order and keep completed findings on cancellation."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("Choose between 1 and 1,000 earlier failures.")
    if type(offset) is not int or offset < 0:
        raise ValueError("Choose a nonnegative offset.")

    def stopping() -> bool:
        return cancelled is not None and cancelled()

    def check_stop() -> None:
        if stopping():
            raise InterruptedError("The check of earlier failures stopped.")

    heads = sorted(
        failed_heads(factory, check_stop=check_stop), key=lambda h: (h.family, h.sequence)
    )
    page = heads[offset : offset + limit]
    counts = empty_counts()
    items: list[EarlierFailure] = []
    if progress is not None:
        progress(0, len(page), None)
    processes = 1
    if len(page) > 1:
        with factory() as session:
            settings = UserSettingsRepository(session).read()
        processes = min(len(page), parallel_work.file_read_processes(settings))
    checked = 0
    # Materialize only a bounded window of evidence in this process. Workers never
    # receive a session or a factory, nor can they ask the database for more work.
    for batch in batched(page, 2 * processes):
        if stopping():
            break
        plans = []
        for head in batch:
            if stopping():
                break
            plans.append(_prepare(factory, head))
        reads = parallel_work.ordered_map(
            _read_plan,
            plans,
            processes=processes,
            shared_reads=True,
            window=processes,
            chunk_size=1,
            minimum_items=2,
            should_stop=stopping,
        )
        for item, head in zip(reads, batch, strict=False):
            if stopping():
                reads.close()
                break
            checked += 1
            if item is not None and item.undo and _superseded(factory, head):
                item = None
            if item is not None:
                counts[item.finding] += 1
                items.append(item)
            if progress is not None:
                progress(checked, len(page), item)
    end = offset + checked
    return EarlierFailureReport(
        counts,
        tuple(items),
        len(heads),
        checked,
        checked < len(page),
        end if end < len(heads) else None,
    )


def _superseded(factory: SessionFactory, head: FailedHead) -> bool:
    # Undo can be tried again while the previous receipt is being read.
    if head.family == "format":
        events = RepairJournal(factory, FORMAT_CONVERSION_SPEC).events(head.operation_id)
        return events[-1].sequence != head.sequence
    if head.family == "lossless":
        store = LosslessConversionEventStore(factory)
        return store.events(head.operation_id)[-1].sequence != head.sequence
    return False


def _read_plan(plan: _Plan | None) -> EarlierFailure | None:
    if plan is None:
        return None
    if plan.judge is None:
        return plan.row
    try:
        with availability.recovery_run():
            finding = _observe(plan.paths, plan.judge)
    except availability.RecoveryUnavailable:
        finding = "waiting"
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, CompanionFileError):
        finding = "uncertain"
    return replace(plan.row, finding=finding, explanation=_EXPLANATION[finding])


def _prepare(factory: SessionFactory, head: FailedHead) -> _Plan | None:
    # Keep the recorded outcome separate from the finding, even if the plan is
    # incomplete or the drive has gone away. Never render arbitrary error text.
    failed: (
        JournalEvent
        | CompanionCreationEvent
        | DuplicateRecoveryEvent
        | LosslessConversionEvent
        | None
    ) = None
    try:
        if head.family == "format":
            conversions = RepairJournal(factory, FORMAT_CONVERSION_SPEC).events(head.operation_id)
            failed = conversions[-1]
            plan = _format(head, conversions)
        elif head.family == "companion":
            service = creation.CompanionCreationService(factory)
            companions = service.store.load(head.operation_id)
            failed = companions[-1]
            plan = _companion(factory, head, service, companions)
        elif head.family == "removal":
            store = DuplicateRecoveryEventStore(factory)
            removals = store.load_operation(head.operation_id)
            failed = removals[-1]
            plan = _removal(factory, head, store, removals)
        else:
            lossless_events = LosslessConversionEventStore(factory).events(head.operation_id)
            failed = lossless_events[-1]
            plan = _lossless(head, lossless_events)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, CompanionFileError):
        action = {"companion": "Companion file", "removal": "Removal"}.get(
            head.family, "Conversion"
        )
        plan = _item(head, action, None, failed is not None and failed.event_type == "UNDO_FAILED")
    if plan is None or failed is None:
        return plan
    if failed.sequence != head.sequence:
        return None
    if failed.event_type == "RECOVERY_REQUIRED":
        outcome = "Recovery was needed."
    else:
        outcome = "Undo failed." if plan.row.undo else "The change failed."
    return replace(plan, row=replace(plan.row, recorded_at=failed.occurred_at, outcome=outcome))


_SOUND_ACTIONS = {
    SOUND_COPY: "Sound workshop copy",
    SOUND_REPLACED: "Sound workshop",
    SOUND_COPY_TAGS: "Tags of a copy",
}
_INTENT = {
    "Sound workshop copy": ("Make a copy of the song.", "Undo the copy."),
    "Split album": ("Write one song of an album in one file.", "Undo the split."),
    "Sound workshop": ("Put the new file in place of the song.", "Bring the original back."),
    "Tags of a copy": ("Give a copy its original's new tags.", "Undo the copy's new tags."),
    "Audio leveling": ("Level the audio.", "Undo audio leveling."),
    "Conversion": ("Convert the file.", "Undo the conversion."),
    "Conversion to FLAC": ("Convert to FLAC.", "Undo the conversion."),
    "Lyrics file": ("Create a lyrics file.", "Undo the lyrics file creation."),
    "Picture file": ("Create a picture file.", "Undo the picture file creation."),
    "Companion file": ("Create a companion file.", "Undo the companion file creation."),
    "Companion removal": ("Remove a companion file.", "Restore the removed file."),
    "Removal": ("Remove a song.", "Restore the removed file."),
}


def _item(
    head: FailedHead,
    action: str,
    path: Path | None,
    undo: bool,
    *,
    activity: str | None = None,
    target: Path | None = None,
    paths: tuple[Path, ...] = (),
    judge: Callable[[], Finding] | None = None,
) -> _Plan:
    planned = _INTENT[action][int(undo)]
    if action == "Conversion" and not undo and target is not None:
        from beatneat.application.activity_feed import _FORMAT_NAMES

        if name := _FORMAT_NAMES.get(target.suffix.lower()):
            planned = f"Convert to {name}."
    row = EarlierFailure(
        head.operation_id,
        action,
        str(path) if path else "",
        undo,
        "uncertain",
        _EXPLANATION["uncertain"],
        activity or head.operation_id,
        planned=planned,
    )
    return _Plan(row, paths, judge)


def _absolute(value: object) -> Path:
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("Missing path.")
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Invalid path.")
    return path


def _observe(paths: tuple[Path, ...], judge: Callable[[], Finding]) -> Finding:
    """A missing name means nothing on an unreachable share. Check both sides of the read."""
    if not availability.accessible(paths):
        return "waiting"
    try:
        with availability.checking_files(paths):
            for path in paths:
                _assert_no_reparse_components(path)
            result = judge()
    except (OSError, MetadataMutationError, CompanionFileError, ValueError) as error:
        if availability.unavailable(error):
            return "waiting"
        result = "uncertain"
    return result if availability.accessible(paths, again=True) else "waiting"


def _format(head: FailedHead, events: tuple[JournalEvent, ...]) -> _Plan | None:
    if events[-1].sequence != head.sequence:
        return None
    entry = fold_entry(events)
    start = entry.started
    undo = entry.state == "UNDO_FAILED"
    source = _absolute(entry.scope)
    target = _absolute(start["target"])
    root = _absolute(start["recovery_root"])
    paths = conversion._Paths.build(
        source, target, root=root, entry=head.operation_id, retire_source=start["retire_source"]
    )
    if (
        type(paths.retire_source) is not bool
        or (source == target and not paths.retire_source)
        or _absolute(start["backup"]) != paths.backup
    ):
        raise ValueError("The recovery path differs from the plan.")
    paths = conversion._Paths.from_entry(entry)
    saved = paths.backup.with_name(f"converted{target.suffix}")
    original = start["source_bytes"]
    proof = next((event.details for event in events if event.event_type == "STAGED"), {})
    action = "Audio leveling" if start.get("write_kind") == "audio_leveling" else "Conversion"
    action = _SOUND_ACTIONS.get(sound_source(start) or "", action)
    if is_split(start):
        action = "Split album"

    # A single observation cannot establish a whole album, playlist or companion change.
    if (
        not proof
        or proof.get("companions")
        or start.get("playlist_bound")
        or entry.outcome.get("leveling_album_compensation")
        or (entry.outcome and conversion._proof(entry) != proof)
    ):
        return _item(head, action, source, undo, target=target)
    return _item(
        head,
        action,
        source,
        undo,
        target=target,
        paths=(source, target, paths.stage, paths.backup, saved),
        judge=partial(_judge_format, paths, saved, original, proof, undo),
    )


def _judge_format(
    paths: conversion._Paths,
    saved: Path,
    original: dict[str, Any],
    proof: dict[str, Any],
    undo: bool,
) -> Finding:
    source, target = paths.source, paths.target
    if path_present(paths.stage):
        return "uncertain"
    # 0.9.11: a copy of the Sound workshop leaves its original where it is and has no copy of it.
    if not (paths.original_stays or conversion._matches_bytes(paths.backup, original)):
        return "uncertain"
    if conversion._owns(target, proof):
        if paths.retire_source:
            if not paths.replaced_in_place and path_present(source):
                return "uncertain"
        elif not conversion._matches_bytes(source, original):
            return "uncertain"
        return "output"
    if not paths.replaced_in_place and path_present(target):
        return "uncertain"
    if undo and not conversion._matches_bytes(saved, proof):
        return "uncertain"
    if conversion._matches_bytes(source, original):
        return "original"
    return "uncertain"


def _lossless(head: FailedHead, events: tuple[LosslessConversionEvent, ...]) -> _Plan | None:
    if events[-1].sequence != head.sequence:
        return None
    start = events[0].details
    source = _absolute(events[0].source_path)
    target = _absolute(start["target_path"])
    stage = staging_path(target, head.operation_id)
    encoded = encode_path(target, head.operation_id)
    if (
        not is_lossless_conversion_source(source)
        or target != flac_target_path(source)
        or _absolute(start["staging_path"]) != stage
        or _absolute(start.get("encode_path", str(stage))) not in (stage, encoded)
    ):
        raise ValueError("The stored FLAC plan has changed.")
    proof = lossless._details(events, "VERIFIED")["verification"]
    undo = events[-1].event_type == "UNDO_FAILED"
    original = lossless._details(events, "ORIGINAL_RECOVERED")
    backup = None
    if original:
        root = _absolute(start["recovery_directory"]) / lossless.RECOVERY_NAMESPACE
        recorded = _absolute(original["recovery_path"])
        if recorded.parent.parent != root or recorded.name != source.name:
            raise ValueError("The recovery path differs from the plan.")
        backup = platform_paths.managed_path(recorded)

    action = "Conversion to FLAC"
    if start.get("playlist_source_sha256"):
        return _item(head, action, source, undo)
    paths: tuple[Path, ...] = (source, target, stage, encoded)
    if backup is not None:
        paths += (backup,)
    return _item(
        head,
        action,
        source,
        undo,
        paths=paths,
        judge=partial(
            _judge_lossless, source, target, stage, encoded, backup, proof, start, original
        ),
    )


def _judge_lossless(
    source: Path,
    target: Path,
    stage: Path,
    encoded: Path,
    backup: Path | None,
    proof: dict[str, Any],
    start: dict[str, Any],
    original: dict[str, Any],
) -> Finding:
    if path_present(stage) or path_present(encoded) or proof.get("mismatches"):
        return "uncertain"
    # WAV/SHN receipts normally bind the original by stat only. Never infer from
    # that alone that the original matches or that it is safe to remove it.
    if backup is not None:
        if path_present(source):
            return "uncertain"
        kept = capture_file_identity(backup)
        if (kept.size_bytes, kept.sha256_hex) != (
            original["size_bytes"],
            original["recovery_sha256"],
        ):
            return "uncertain"
    else:
        current = checked_source_status(source)
        if (current.st_size, current.st_mtime_ns) != (
            start["size_bytes"],
            start["modified_time_ns"],
        ):
            return "uncertain"
    expected = {"size": proof["flac_size_bytes"], "sha256": proof["flac_sha256"]}
    return "output" if conversion._matches_bytes(target, expected) else "uncertain"


def _companion(
    factory: SessionFactory,
    head: FailedHead,
    service: creation.CompanionCreationService,
    events: tuple[CompanionCreationEvent, ...],
) -> _Plan | None:
    latest = events[-1]
    if latest.sequence != head.sequence:
        return None
    plan = creation._plan(latest)
    undo = events[-2].event_type == "UNDO_INTENT"
    parent = latest.parent_operation_id
    action = "Lyrics file" if plan.kind == "lyrics" else "Picture file"
    uncertain = _item(head, action, plan.target, undo, activity=parent)
    if service._parent_phase(plan, parent) not in creation._COMMITTED:
        return uncertain
    if undo:
        token = events[-2].details["parent_undo"]
        if not isinstance(token, str):
            return uncertain
        if plan.kind == "lyrics":
            changes = FileTransactionEventStore(factory).load_transaction(token)
            valid = bool(changes and changes[-1].parent_operation_id == parent)
        else:
            pictures = ArtworkTransactionEventStore(factory).list_events(token)
            valid = bool(pictures and pictures[-1].parent_operation_id == parent)
        if not valid or service._parent_phase(plan, token) not in creation._COMMITTED:
            return uncertain
        backup = creation._recovery_path(plan, head.operation_id, token)

        return _item(
            head,
            action,
            plan.target,
            undo,
            activity=token,
            paths=(plan.target, backup),
            judge=partial(_judge_removed_companion, plan, backup),
        )
    published = events[-2]
    if published.event_type != "PUBLISHED" or published.details != events[-3].details:
        return uncertain
    stage = creation._stage_path(plan, head.operation_id)
    return _item(
        head,
        action,
        plan.target,
        undo,
        activity=parent,
        paths=(plan.owner, plan.target, stage),
        judge=partial(_judge_companion, plan, published.details, stage),
    )


def _judge_removed_companion(plan: creation.CompanionCreationPlan, backup: Path) -> Finding:
    if path_present(plan.target):
        return "uncertain"
    creation._verified_stat(backup, plan)
    return "removed"


def _judge_companion(
    plan: creation.CompanionCreationPlan, proof: dict[str, object], stage: Path
) -> Finding:
    if path_present(stage):
        return "uncertain"
    creation._verified_stat(plan.target, plan, proof)
    creation._check_companion_neighbors(plan)
    return "output"


def _removal(
    factory: SessionFactory,
    head: FailedHead,
    store: DuplicateRecoveryEventStore,
    events: tuple[DuplicateRecoveryEvent, ...],
) -> _Plan | None:
    first, failed = events
    if failed.sequence != head.sequence:
        return None
    source = _absolute(first.payload["source_path"])
    undo = first.transaction_kind == "duplicate_restore"
    uncertain = _item(head, "Removal", source, undo)
    if undo:
        # Restore has its own operation. Its failure message cannot provide the proof.
        details = failed.payload.get("details")
        if not isinstance(details, dict) or not isinstance(
            parent := details.get("parent_operation_id"), str
        ):
            return uncertain
        first, completed = store.load_operation(parent)
        if (
            first.transaction_kind not in ("library_delete", "duplicate_remove")
            or first.payload.get("source_path") != str(source)
            or completed.event_type != "COMPLETED"
            or completed.sequence >= failed.sequence
        ):
            return uncertain
    intent = first.payload.get("details")
    if (
        not isinstance(intent, dict)
        or intent.get("path") != str(source)
        or "playlist_edits" in intent
    ):
        return uncertain
    operation = first.operation_id
    companion = intent.get("artifact") == "companion_file"
    stage = None
    if companion:
        backup = _absolute(intent["backup_path"])
        if (
            first.transaction_kind != "library_delete"
            or source.suffix.casefold() not in REMOVABLE_COMPANION_SUFFIXES
            or len(backup.parents) < 3
            or backup != companion_removal._backup_path(backup.parents[2], operation)
        ):
            return uncertain
        if intent.get("destination") == "windows_recycle_bin":
            stage = companion_removal._recycle_stage(source, operation)
            if intent.get("recycle_stage") != str(stage):
                return uncertain
        elif intent.get("destination") != "managed_recovery":
            return uncertain
        digest = intent["sha256"]
    else:
        if (
            intent.get("managed_removal_intent") is not True
            or intent.get("destination") != "managed_recovery"
        ):
            return uncertain
        namespace = (
            "library-delete-recovery"
            if first.transaction_kind == "library_delete"
            else "duplicate-recovery"
        )
        backup = _absolute(intent["recovery_root"]) / namespace / operation / source.name
        if intent.get("recovery_path") != str(backup):
            return uncertain
        digest = intent["recovery_sha256"]
    size = intent["size_bytes"]
    if undo:
        receipt = completed.payload["details"]
        if (
            not isinstance(receipt, dict)
            or receipt.get("path") != str(source)
            or receipt.get("recovery_path") != str(backup)
            or receipt.get("recovery_sha256") != digest
            or receipt.get("size_bytes") != size
        ):
            return uncertain
    active = platform_paths.managed_path(backup)

    if companion:
        with factory() as session:
            records = RootRepository(session).list_roots()
            settings = UserSettingsRepository(session).read()
        roots = available_mutation_roots(records, settings)
        if not any(source.is_relative_to(root) for root in roots) or any(
            active.is_relative_to(root) for root in roots
        ):
            return uncertain
    else:
        with factory() as session:
            record = InventoryRepository(session).get_by_path(source)
        if record is None or (record.size_bytes, record.modified_time_ns) != (
            size,
            intent["modified_time_ns"],
        ):
            return uncertain
    paths = (source, active) if stage is None else (source, active, stage)
    proof = {"size": size, "sha256": digest}
    return _item(
        head,
        "Companion removal" if companion else "Removal",
        source,
        undo,
        paths=paths,
        judge=partial(_judge_removal, source, active, stage, proof),
    )


def _judge_removal(
    source: Path, active: Path, stage: Path | None, proof: dict[str, Any]
) -> Finding:
    if stage is not None and path_present(stage):
        return "uncertain"
    if not conversion._matches_bytes(active, proof):
        return "uncertain"
    if not path_present(source):
        return "removed"
    return "original" if conversion._matches_bytes(source, proof) else "uncertain"
