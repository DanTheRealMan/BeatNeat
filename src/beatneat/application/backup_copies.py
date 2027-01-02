"""Backup copies of removed duplicates in the mirror folders (0.8.59).

The re-audit of past duplicate removals (``automation/duplicate_reaudit``) judges a removal by
the copy it removed. That copy normally waits in managed recovery, but a recovery folder can be
cleared since. Many libraries keep backup copies of the original music (a backup drive, another
NAS share) that mirror a Library root at the same relative paths: the mirror folders of *Compare
with backup copies* (``backup_compare_mirror_roots``, else the genre repair's
``genre_restore_mirror_roots``). This module finds the removed file there and restores it:

* :class:`BackupCopyFinder` looks at the same relative path under each mirror folder, in order,
  and accepts a copy only when it is provably the removed file: the size and SHA-256 the
  removal's journal recorded match, or, where no SHA-256 was recorded, the size matches and the
  fingerprints agree as a whole (the removed copy's print from its identification and the backup
  copy's, measured read-only). A copy that is there but not proven is reported as such and never
  used. Only reads: one ``lstat`` per mirror folder, a hash of a same-size copy (remembered by
  file identity in ``file_check_memory``), a fingerprint where needed.
* :func:`restore_from_backup` copies a proven backup copy to the removed file's original path
  under the duplicate journal (``duplicate_restore``, ``source`` ``backup_copy``): the backup copy
  is staged beside the original path, verified by SHA-256 after copying, published without
  replacing any file and verified again; the removed file's inventory record takes its path and
  status back. With the SHA-256 proof the restored file gets the removed file's modification time,
  so it is exactly the removed file again (bytes, size and time). The backup copy is only read:
  never moved, renamed or changed.
* :func:`backup_restores_of_run` lists the restores a re-audit run made from backup copies, for
  its Undo, which moves each restored copy (unchanged since) to the recovery folder through the
  Library removal (``library.delete``), journaled with the original removal's duplicate context
  so a later re-audit finds the removal again, now with a recovery copy.

0.8.59. Compare with originals but restore only approved copies.
With ``duplicate_reaudit_use_backup_copies`` = ``exact_and_originals`` a backup copy
that is there but not proven identical (typically the file as it was before BeatNeat retagged
it) is a *backup original*. The re-audit uses it only as a stand-in for the removed file's audio:

* :func:`measure_original` reads it as a scan reads a Library file (``inspect_media``: the
  counted length, the effective bit rate, the sample rate and channels) and audits its structure
  (bounded, ``inspect_audio_integrity``), read-only. The facts are remembered by file identity in
  ``file_check_memory`` (under its ``integrity`` kind, whose result also holds these facts: the
  table's kinds are fixed by a CHECK constraint), so later passes read none of it again.
* A restore of a backup original (proof ``original``, its approval bound to the backup file's
  size, modification time and SHA-256) copies it the same way but keeps the copy's own bytes and
  time (it is not byte-identical to the removed file), resets the record's identification so the
  file is read, fingerprinted, identified and researched as a changed file (tag proposals arrive
  in Review), and writes no tag.
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final, Literal, cast
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import exact_files
from beatneat.application.companion_files import path_present
from beatneat.application.duplicate_recycle import (
    DuplicateRecycleError,
    _copy_verified,
    _stable_identity,
    restore_staging,
)
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore, payload_path
from beatneat.db.identification_carry import PRIOR_EVIDENCE
from beatneat.db.models import DuplicateRecoveryEventModel, InventoryRecordModel
from beatneat.db.moved_places import MovedPlaces
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.domain.genre_restore import MirrorRoot, mirror_paths, parse_mirror_root

if TYPE_CHECKING:
    from beatneat.application.file_checks import FileCheckMemory
    from beatneat.audio.id3_reader import InspectionResult

BACKUP_SOURCE: Final = "backup_copy"
# 0.8.59: a backup original stands in for the removed file's audio (not byte-identical).
ORIGINAL_PROOF: Final = "original"
Proof = Literal["size_and_sha256", "size_and_fingerprint", "original"]
PROOF_WORDS: Final[Mapping[str, str]] = {
    "size_and_sha256": "its size and SHA-256 match the removal's record",
    "size_and_fingerprint": "its size matches the removal's record and its fingerprint the "
    "removed copy's",
    ORIGINAL_PROOF: "it is your backup's original of the removed copy, not byte-identical to it: "
    "it has its older tags",
}
# 0.8.59: the choices of ``duplicate_reaudit_use_backup_copies``.
BACKUP_MODES: Final = ("off", "exact_only", "exact_and_originals")
DEFAULT_BACKUP_MODE: Final = "exact_and_originals"
# The removal journal's duplicate context an Undo carries onto its Library removal, so the
# re-audit finds the removal again (the run, the group, the copy kept then and its proof).
UNDO_CONTEXT_KEYS: Final = (
    "duplicate_run_id",
    "duplicate_group_id",
    "duplicate_kept_path",
    "duplicate_proof_kind",
    "duplicate_album_rule",
    "duplicate_album_decision",
    "duplicate_album_unit_id",
    "duplicate_quality_reason",
    "duplicate_removed_integrity",
)
UNPROVEN_MESSAGE: Final = "A backup copy exists but isn't proven to be the removed file"


def backup_mirror_roots(settings: Any) -> tuple[list[MirrorRoot], str | None]:
    """The mirror folders the backup copies are read from and the setting that names them:
    ``backup_compare_mirror_roots``, else ``genre_restore_mirror_roots`` (as *Compare with
    backup copies* reads them); ``([], None)`` when neither names any."""

    own = [line for line in getattr(settings, "backup_compare_mirror_roots", ()) or () if line]
    if own:
        return [parse_mirror_root(line) for line in own], "backup_compare_mirror_roots"
    shared = [line for line in getattr(settings, "genre_restore_mirror_roots", ()) or () if line]
    if shared:
        return [parse_mirror_root(line) for line in shared], "genre_restore_mirror_roots"
    return [], None


def backup_mode(settings: Any) -> str:
    """0.8.59: ``duplicate_reaudit_use_backup_copies`` (``off``, ``exact_only`` or
    ``exact_and_originals``); an unknown value reads as the default."""

    value = getattr(settings, "duplicate_reaudit_use_backup_copies", DEFAULT_BACKUP_MODE)
    if isinstance(value, bool):
        return DEFAULT_BACKUP_MODE if value else "off"
    return value if value in BACKUP_MODES else DEFAULT_BACKUP_MODE


def restore_note(mirror_root: str) -> str:
    """The plain words of a swap that relies on a backup copy."""

    return f"Restores from the backup copy in {mirror_root}."


def original_note(mirror_root: str) -> str:
    """Explain that restoring a backup original restores older tags that need research."""

    return (
        f"From your backup in {mirror_root}, with its older tags; tags researched after restore. "
        "It is not byte-identical to the removed copy."
    )


@dataclass(frozen=True, slots=True)
class BackupCopy:
    """A backup copy proven to be a removed file: where it is, its identity and the proof."""

    path: str
    mirror_root: str
    size_bytes: int
    modified_time_ns: int
    sha256: str
    proof: Proof

    @property
    def original(self) -> bool:
        """0.8.59: a backup original (not byte-identical to the removed file)."""

        return self.proof == ORIGINAL_PROOF

    @property
    def note(self) -> str:
        return original_note(self.mirror_root) if self.original else restore_note(self.mirror_root)

    def document(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "mirror_root": self.mirror_root,
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "sha256": self.sha256,
            "proof": self.proof,
            "proof_words": PROOF_WORDS[self.proof],
            "note": self.note,
            # 0.8.59: whether the restored file is the removed file byte for byte, and whether
            # it comes with its older tags (researched after the restore).
            "original": self.original,
            "byte_identical": not self.original,
            "older_tags": self.original,
        }

    def authority(self) -> dict[str, Any]:
        """What an approval binds: the copy, its identity and its SHA-256."""

        return {
            "path": self.path,
            "identity": [self.size_bytes, self.modified_time_ns],
            "sha256": self.sha256,
            "proof": self.proof,
        }


@dataclass(frozen=True, slots=True)
class BackupLookup:
    """What the mirror folders hold of one removed file (``copy``: the proven one)."""

    copy: BackupCopy | None
    checked: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def unproven(self) -> bool:
        """A backup copy is there, but none is proven to be the removed file."""

        return self.copy is None and any(entry.get("present") for entry in self.checked)

    @property
    def first_present(self) -> dict[str, Any] | None:
        """0.8.59: the first mirror folder's file at the removed file's place (where a backup
        original is read from); None when no mirror folder holds one."""

        return next((dict(entry) for entry in self.checked if entry.get("present")), None)

    def document(self) -> dict[str, Any]:
        return {
            "found": self.copy is not None,
            "unproven": self.unproven,
            "copy": None if self.copy is None else self.copy.document(),
            "checked": [dict(entry) for entry in self.checked],
        }


type Hasher = Callable[[str], str | None]
type PrintReader = Callable[[str], Sequence[int] | None]
type PrintsAgree = Callable[[Sequence[int], Sequence[int]], bool]


def _regular(path: str) -> os.stat_result | None:
    try:
        found = os.lstat(path)
    except (OSError, ValueError):
        return None
    return found if stat.S_ISREG(found.st_mode) else None


class BackupCopyFinder:
    """Finds a removed file's proven backup copy in the mirror folders (read-only)."""

    def __init__(
        self,
        roots: Sequence[MirrorRoot],
        *,
        hasher: Hasher,
        measure_print: PrintReader | None = None,
        prints_agree: PrintsAgree | None = None,
    ) -> None:
        self.roots = list(roots)
        self._hasher = hasher
        self._measure_print = measure_print
        self._prints_agree = prints_agree
        self.counts: dict[str, int] = {}

    def _count(self, name: str) -> None:
        self.counts[name] = self.counts.get(name, 0) + 1

    def find(
        self,
        original: str,
        *,
        size_bytes: int | None,
        sha256: str | None,
        removed_print: Callable[[], Sequence[int] | None] | None = None,
    ) -> BackupLookup:
        """The first mirror folder's copy of ``original`` proven to be the removed file."""

        checked: list[dict[str, Any]] = []
        wanted_sha = sha256.casefold() if isinstance(sha256, str) and len(sha256) == 64 else None
        first_print: list[Sequence[int] | None] = []
        for root, candidate in mirror_paths(original, self.roots):
            entry: dict[str, Any] = {"mirror_root": root.mirror_root, "path": candidate}
            checked.append(entry)
            info = _regular(candidate)
            if info is None:
                entry.update(present=False, outcome="absent")
                continue
            entry.update(present=True, size_bytes=int(info.st_size))
            if size_bytes is None:
                entry["outcome"] = "no_recorded_size"
                continue
            if int(info.st_size) != int(size_bytes):
                entry["outcome"] = "size_differs"
                continue
            digest = self._hasher(candidate)
            if digest is None:
                entry["outcome"] = "unreadable"
                continue
            proof: Proof
            if wanted_sha is not None:
                if digest.casefold() != wanted_sha:
                    entry["outcome"] = "sha256_differs"
                    continue
                proof = "size_and_sha256"
            else:
                if not first_print:
                    first_print.append(None if removed_print is None else removed_print())
                removed = first_print[0]
                measured = None if self._measure_print is None else self._measure_print(candidate)
                if removed is None or measured is None or self._prints_agree is None:
                    entry["outcome"] = "no_fingerprint"
                    continue
                if not self._prints_agree(removed, measured):
                    entry["outcome"] = "fingerprint_differs"
                    continue
                proof = "size_and_fingerprint"
            after = _regular(candidate)
            if after is None or (after.st_size, after.st_mtime_ns) != (
                info.st_size,
                info.st_mtime_ns,
            ):
                entry["outcome"] = "changed_while_read"
                continue
            entry["outcome"] = "proven"
            self._count("proven")
            return BackupLookup(
                BackupCopy(
                    path=candidate,
                    mirror_root=root.mirror_root,
                    size_bytes=int(info.st_size),
                    modified_time_ns=int(info.st_mtime_ns),
                    sha256=digest.casefold(),
                    proof=proof,
                ),
                tuple(checked),
            )
        lookup = BackupLookup(None, tuple(checked))
        self._count("unproven" if lookup.unproven else "absent")
        return lookup


# -- 0.8.59: backup originals ------------------------------------------------------------------

# The key of a backup original's facts in its ``integrity`` check result (see the module).
_FACTS_KEY: Final = "backup_original_facts"
_FACTS_VERSION: Final = 1


@dataclass(frozen=True, slots=True)
class OriginalFacts:
    """What a backup original's own read says about its audio (read-only, see the module)."""

    size_bytes: int
    modified_time_ns: int
    duration: float | None
    bitrate: int | None
    sample_rate: int | None
    channels: int | None
    integrity_state: str
    integrity_findings: str | None
    reused: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "duration_seconds": self.duration,
            "bitrate": self.bitrate,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "integrity_state": self.integrity_state,
            "remembered": self.reused,
        }


def _number(value: object, kind: type[int] | type[float]) -> Any:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return kind(value)


def _remembered_facts(
    found: Mapping[str, Any] | None, identity: tuple[int, int]
) -> OriginalFacts | None:
    facts = None if found is None else found.get(_FACTS_KEY)
    if not isinstance(facts, dict) or facts.get("version") != _FACTS_VERSION:
        return None
    state = found.get("state") if found is not None else None
    findings = found.get("findings") if found is not None else None
    return OriginalFacts(
        size_bytes=identity[0],
        modified_time_ns=identity[1],
        duration=_number(facts.get("duration"), float),
        bitrate=_number(facts.get("bitrate"), int),
        sample_rate=_number(facts.get("sample_rate"), int),
        channels=_number(facts.get("channels"), int),
        integrity_state=state if isinstance(state, str) and state else "not_checked",
        integrity_findings=findings if isinstance(findings, str) else None,
        reused=True,
    )


def measure_original(
    path: str,
    *,
    checks: FileCheckMemory | None = None,
    inspector: Callable[[Path], InspectionResult] | None = None,
) -> OriginalFacts | None:
    """A backup original's audio facts as a scan reads them, with its bounded structural audit
    (read-only; remembered by file identity with ``checks``). None when the file is not there,
    could not be read, or changed while it was read."""

    from beatneat.application.audio_integrity import UNREACHABLE_CODE, inspect_audio_integrity
    from beatneat.application.file_checks import identity_of
    from beatneat.audio.media import inspect_media

    if checks is not None:
        found, before = checks.recall(path, "integrity")
    else:
        found, before = None, identity_of(path)
    if before is None:
        return None
    remembered = _remembered_facts(found, before)
    if remembered is not None:
        return remembered
    read = inspector or inspect_media
    try:
        inspection = read(Path(path))
    except Exception:
        return None
    technical = inspection.technical
    record = SimpleNamespace(
        id=0,
        path=Path(path),
        size_bytes=before[0],
        modified_time_ns=before[1],
        fingerprint_duration_seconds=None,
    )
    state, findings = "not_checked", None
    checked_at = datetime.now(UTC).isoformat()
    try:
        audited = inspect_audio_integrity(cast(Any, record), inspector=lambda _path: inspection)
    except Exception:
        audited = None
    if audited is not None:
        if any(finding.code == UNREACHABLE_CODE for finding in audited.findings):
            return None  # the share did not answer: nothing measured, nothing remembered
        state = str(audited.state)
        findings = json.dumps([asdict(finding) for finding in audited.findings])
        checked_at = audited.checked_at.isoformat()
    if identity_of(path) != before:
        return None
    facts = OriginalFacts(
        size_bytes=before[0],
        modified_time_ns=before[1],
        duration=_number(technical.duration_seconds, float),
        bitrate=_number(technical.bitrate, int),
        sample_rate=_number(technical.sample_rate, int),
        channels=_number(technical.channels, int),
        integrity_state=state,
        integrity_findings=findings,
    )
    if checks is not None and audited is not None:
        checks.remember(
            path,
            "integrity",
            {
                "state": state,
                "findings": findings or "[]",
                "checked_at": checked_at,
                _FACTS_KEY: {
                    "version": _FACTS_VERSION,
                    "duration": facts.duration,
                    "bitrate": facts.bitrate,
                    "sample_rate": facts.sample_rate,
                    "channels": facts.channels,
                },
            },
            before,
        )
    return facts


# -- the restore ------------------------------------------------------------------------------


def _completed_removal(
    store: DuplicateRecoveryEventStore, operation_id: str
) -> tuple[dict[str, Any], datetime]:
    events = store.load_operation(operation_id)
    completed = next(
        (
            event
            for event in events
            if event.transaction_kind in {"duplicate_remove", "library_delete"}
            and event.event_type == "COMPLETED"
        ),
        None,
    )
    details = None if completed is None else completed.payload.get("details")
    if completed is None or not isinstance(details, dict):
        raise DuplicateRecycleError("Unknown completed duplicate removal.")
    return details, completed.occurred_at


def _restored_already(
    session_factory: sessionmaker[Session], operation_id: str, *, after: int = 0
) -> bool:
    """Whether a restore (one after journal entry ``after``) brought this removal's file back."""

    model = DuplicateRecoveryEventModel
    with session_factory() as session:
        found = session.execute(
            select(model.sequence)
            .where(
                model.transaction_kind == "duplicate_restore",
                model.event_type == "COMPLETED",
                model.sequence > after,
                payload_path("$.details.parent_operation_id") == operation_id,
            )
            .limit(1)
        ).first()
    return found is not None


def restore_from_backup(
    session_factory: sessionmaker[Session],
    *,
    operation_id: str,
    copy: BackupCopy,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Restore one past removal's file from its proven backup copy (see the module).

    Refuses, with nothing changed, when the removal was restored already, the original path is
    occupied, the removed file has no inventory record left, the backup copy changed since it
    was proven, or (for the SHA-256 proof) it no longer matches the removal's record.

    0.8.59: a backup original (proof ``original``, approved by the owner) is copied the same way
    but keeps its own bytes and modification time; the record's identification is reset, so the
    file is read again and identified and researched as a changed file. No tag is written."""

    store = DuplicateRecoveryEventStore(session_factory)
    details, removed_at = _completed_removal(store, operation_id)
    target = Path(str(details.get("path") or ""))
    with session_factory() as session:
        # 0.9.13: its music folder may be at another place now.
        target = MovedPlaces(session).now(target, removed_at)
    recorded_size = details.get("size_bytes")
    recorded_sha = details.get("recovery_sha256")
    if not target.is_absolute() or ".." in target.parts:
        raise DuplicateRecycleError("The removed file's original path is not usable.")
    if copy.proof == "size_and_sha256" and (
        recorded_size != copy.size_bytes
        or not isinstance(recorded_sha, str)
        or recorded_sha.casefold() != copy.sha256
    ):
        raise DuplicateRecycleError("The backup copy does not match the removal's record.")
    original = copy.original
    if not original and isinstance(recorded_size, int) and recorded_size != copy.size_bytes:
        raise DuplicateRecycleError("The backup copy's size differs from the removal's record.")
    if _restored_already(session_factory, operation_id):
        raise DuplicateRecycleError("This removal was restored already.")
    if path_present(target):
        raise DuplicateRecycleError("The removed file's original path is occupied now.")
    with session_factory() as session:
        current = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(target)
            )
        )
        retired = InventoryRepository(session).retired_record_for(target)
        recorded_mtime = (
            int(current.modified_time_ns)
            if current is not None
            else None
            if retired is None
            else int(retired.modified_time_ns)
        )
    if current is not None and current.status != "unavailable":
        raise DuplicateRecycleError(
            "Another Library record holds the original path; rescan the folder first."
        )
    if current is None and retired is None:
        raise DuplicateRecycleError("The removed file has no retained inventory record.")
    source = Path(copy.path)
    identity = _stable_identity(source)
    if identity != (copy.size_bytes, copy.modified_time_ns, copy.sha256):
        raise DuplicateRecycleError("The backup copy changed since it was compared.")
    restore_id = uuid4().hex
    context: dict[str, object] = {
        "parent_operation_id": operation_id,
        "source": BACKUP_SOURCE,
        "backup_path": copy.path,
        "mirror_root": copy.mirror_root,
        "proof": copy.proof,
        "size_bytes": copy.size_bytes,
        "sha256": copy.sha256,
        **({"reaudit_run_id": run_id} if run_id else {}),
        # 0.8.59: a backup original is not the removed file byte for byte.
        "original": original,
        "byte_identical": not original,
        **(
            {"removed_size_bytes": recorded_size, "removed_sha256": recorded_sha}
            if original
            else {}
        ),
    }
    store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="STARTED",
        source_path=target,
        message=(
            "Confirmed restore of your backup's original (older tags) started."
            if original
            else "Confirmed restore from a backup copy started."
        ),
        details=context,
    )
    staging = restore_staging(target, restore_id)
    expected = copy.size_bytes, copy.sha256
    created = None
    try:
        staged = _copy_verified(source, staging)
        if staged != copy.sha256:
            raise DuplicateRecycleError("The backup copy changed while it was copied.")
        created = staging.lstat()
        if (
            copy.proof == "size_and_sha256"
            and recorded_mtime is not None
            and created.st_mtime_ns != recorded_mtime
        ):
            # The same bytes as the removed file: its modification time too, so the record's
            # identity (and the evidence bound to it) holds again. Use the descriptor on
            # POSIX and keep Windows from exchanging the name during the update.
            with exact_files.hold(staging, expected) as held:
                os.utime(
                    held.fd if os.utime in os.supports_fd else staging,
                    ns=(held.info.st_atime_ns, recorded_mtime),
                )
        if path_present(target):
            raise DuplicateRecycleError("The removed file's original path became occupied.")
        exact_files.move(staging, target, expected, approved=created)
        restored = _stable_identity(target)
        if restored[0] != copy.size_bytes or restored[2] != copy.sha256:
            raise DuplicateRecycleError("The restored file failed exact verification.")
    except Exception as exc:
        if created is not None:
            with suppress(OSError):
                exact_files.retire(staging, expected, approved=created)
        message = (
            str(exc)
            if isinstance(exc, DuplicateRecycleError)
            else "The backup copy could not be restored; nothing was replaced."
        )
        store.append(
            operation_id=restore_id,
            transaction_kind="duplicate_restore",
            event_type="FAILED",
            source_path=target,
            message=message,
            details=context,
        )
        if isinstance(exc, DuplicateRecycleError):
            raise
        raise DuplicateRecycleError(message) from exc
    record_identity = project_backup_restore(session_factory, target, details, original=original)
    needs_rescan = original or record_identity != (restored[0], restored[1])
    store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="COMPLETED",
        source_path=target,
        message=(
            "Restored your backup's original and verified; it is not byte-identical to the "
            "removed copy (older tags, researched after restore). The backup copy was not changed."
            if original
            else "Restored from a backup copy and verified; the backup copy was not changed."
        ),
        details={**context, "restored_modified_time_ns": restored[1]},
    )
    return {
        "operation_id": restore_id,
        "path": str(target),
        "source": BACKUP_SOURCE,
        "backup_copy": copy.document(),
        "modified_time_ns": restored[1],
        "needs_rescan": needs_rescan,
        "original": original,
        "byte_identical": not original,
        "identification": "reset" if original else "kept",
    }


def project_backup_restore(
    session_factory: sessionmaker[Session],
    target: Path,
    details: Mapping[str, Any],
    *,
    original: bool,
) -> tuple[int, int]:
    """The Library record of a file that is back from a backup copy. Returns the size and time
    that the record knows. ``details``: the removal's."""

    with session_factory.begin() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(target)
            )
        )
        if model is None:
            InventoryRepository(session).restore_retired_record(path=target)
            model = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(target)
                )
            )
        if model is None:
            raise DuplicateRecycleError("The restored file has no retained inventory record.")
        prior = details.get("prior_status")
        model.status = prior if isinstance(prior, str) and prior else "ok"
        prior_error = details.get("prior_error_message")
        model.error_message = prior_error if isinstance(prior_error, str) else None
        record_identity = (int(model.size_bytes), int(model.modified_time_ns))
        if original:
            # 0.8.59: other bytes than the record's: its fingerprint, identification and Review
            # row belong to the removed file. Reset, the file is identified and researched again
            # (Library processing), and its tag proposals arrive in Review.
            InventoryRepository(session).invalidate_current_identification(path=target)
        elif isinstance(evidence := details.get(PRIOR_EVIDENCE), Mapping):
            # 0.9.10: the same bytes, so what was measured of them still counts.
            InventoryRepository(session).give_back_evidence(model, evidence)
    return record_identity


# -- Undo --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BackupRestore:
    """One restore a re-audit run made from a backup copy (for its Undo)."""

    restore_operation_id: str
    parent_operation_id: str
    path: str
    size_bytes: int
    modified_time_ns: int
    sha256: str
    backup_path: str
    mirror_root: str
    # 0.8.59: restored from a backup original (not byte-identical to the removed file).
    original: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "restore_operation_id": self.restore_operation_id,
            "parent_operation_id": self.parent_operation_id,
            "path": self.path,
            "backup_path": self.backup_path,
            "mirror_root": self.mirror_root,
            "original": self.original,
        }


def backup_restores_of_run(
    session_factory: sessionmaker[Session], run_id: str
) -> list[BackupRestore]:
    """The restores re-audit run ``run_id`` made from backup copies and no Undo moved out yet
    (oldest first)."""

    model = DuplicateRecoveryEventModel
    store = DuplicateRecoveryEventStore(session_factory)
    with session_factory() as session:
        operations = [
            str(operation_id)
            for (operation_id,) in session.execute(
                select(model.operation_id)
                .where(
                    model.transaction_kind == "duplicate_restore",
                    model.event_type == "COMPLETED",
                    payload_path("$.details.reaudit_run_id") == run_id,
                    payload_path("$.details.source") == BACKUP_SOURCE,
                )
                .order_by(model.sequence)
            )
        ]
        undone = {
            str(value)
            for (value,) in session.execute(
                select(payload_path("$.details.duplicate_undo_of_restore")).where(
                    model.transaction_kind == "library_delete",
                    model.event_type == "COMPLETED",
                    payload_path("$.details.reaudit_run_id") == run_id,
                )
            )
            if value
        }
    found: list[BackupRestore] = []
    for operation_id in operations:
        if operation_id in undone:
            continue
        completed = next(
            (
                event
                for event in store.load_operation(operation_id)
                if event.event_type == "COMPLETED"
            ),
            None,
        )
        details = None if completed is None else completed.payload.get("details")
        source = None if completed is None else completed.payload.get("source_path")
        if not isinstance(details, dict) or not isinstance(source, str):
            continue
        try:
            found.append(
                BackupRestore(
                    restore_operation_id=operation_id,
                    parent_operation_id=str(details["parent_operation_id"]),
                    path=source,
                    size_bytes=int(details["size_bytes"]),
                    modified_time_ns=int(details["restored_modified_time_ns"]),
                    sha256=str(details["sha256"]),
                    backup_path=str(details.get("backup_path") or ""),
                    mirror_root=str(details.get("mirror_root") or ""),
                    original=details.get("proof") == ORIGINAL_PROOF,
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return found


def undo_context(
    session_factory: sessionmaker[Session], restore: BackupRestore, run_id: str
) -> dict[str, object]:
    """The journal context of the Library removal that undoes ``restore``: the original
    removal's duplicate context, so a later re-audit finds the removal again."""

    store = DuplicateRecoveryEventStore(session_factory)
    try:
        details, _removed_at = _completed_removal(store, restore.parent_operation_id)
    except DuplicateRecycleError:
        details = {}
    context: dict[str, object] = {
        key: details[key] for key in UNDO_CONTEXT_KEYS if details.get(key) is not None
    }
    context.update(
        duplicate_undo_of_restore=restore.restore_operation_id,
        reaudit_run_id=run_id,
    )
    return context


def unchanged_since_restore(restore: BackupRestore) -> bool:
    """Whether the restored file is still exactly what the restore wrote."""

    try:
        identity = _stable_identity(Path(restore.path))
    except DuplicateRecycleError:
        return False
    return identity == (restore.size_bytes, restore.modified_time_ns, restore.sha256)


def file_name(path: str) -> str:
    return PureWindowsPath(path).name


__all__ = [
    "BACKUP_MODES",
    "BACKUP_SOURCE",
    "DEFAULT_BACKUP_MODE",
    "ORIGINAL_PROOF",
    "PROOF_WORDS",
    "UNDO_CONTEXT_KEYS",
    "UNPROVEN_MESSAGE",
    "BackupCopy",
    "BackupCopyFinder",
    "BackupLookup",
    "BackupRestore",
    "OriginalFacts",
    "backup_mirror_roots",
    "backup_mode",
    "backup_restores_of_run",
    "file_name",
    "measure_original",
    "original_note",
    "restore_from_backup",
    "restore_note",
    "unchanged_since_restore",
    "undo_context",
]
