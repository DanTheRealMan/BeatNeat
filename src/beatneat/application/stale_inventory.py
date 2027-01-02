"""Rescan inventory rows whose file changed since it was recorded (0.7.38).

Example: after a rolled-forward Apply (see ``file_recovery.roll_forward_file_apply``) the file
held its new bytes while its inventory row kept the old size, tags and modification time. An
integrity audit of that row reported ``stale_inventory`` (a failure: "The file changed since
inventory; scan it again"), and Full Auto then refused the file as "not safely readable" with
``source_recovery_required`` until an explicit Library scan of the file and an integrity audit.
``library.process`` audited it again without rescanning it.

Research (``library.process`` and ``library.identify``) and Full Auto's source-health preflight
now rescan such a row first, exactly as ``library.scan`` with ``selected_files`` does: the scan
records the current size, modification time and tags, and resets the row's derived evidence
(fingerprint, identification and integrity audit), which is then produced again for the current
bytes. A source that is genuinely unreadable is still refused: the rescan records its read
failure (status ``error``), which the source-health gate refuses as before, and a missing file is
not rescanned at all.

A row is not rescanned while a transaction for the same file still needs recovery attention and
could finish it (a pending Library projection, an Apply whose exact bytes prove it, or an
interrupted transaction): that transaction's own projection records the file. Such a row is
reported as held; History > Recovery Attention (or a restart) resolves it.
"""

from __future__ import annotations

import json
import stat
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from beatneat.application.recovery_attention import RecoveryAttentionService
from beatneat.application.scan_service import ScanService
from beatneat.application.volume_reachability import volume_answers_cached, volume_root_finder
from beatneat.audio.media import inspect_media
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import InventoryRecord, normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.scope import OperationScope
from beatneat.domain.transient_errors import is_transient_message

_REPARSE_POINT_ATTRIBUTE = 0x400
_MAXIMUM_RESCAN_FILES = 100_000


@dataclass(frozen=True, slots=True)
class StaleInventoryRefresh:
    """Rows rescanned because their file changed, and stale rows held for recovery."""

    rescanned: tuple[Path, ...] = ()
    held_for_recovery: tuple[Path, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.rescanned)


def inventory_row_is_stale(record: object) -> bool:
    """Whether a present regular file no longer has the row's size or modification time.

    A missing, unreadable or indirect (symbolic link, reparse point) path is not stale: it is
    left for the source-health checks to refuse.
    """

    path = getattr(record, "path", None)
    size = getattr(record, "size_bytes", None)
    modified = getattr(record, "modified_time_ns", None)
    if (
        not isinstance(path, Path)
        or not isinstance(size, int)
        or not isinstance(modified, int)
        or getattr(record, "status", None) == "unavailable"
    ):
        return False
    try:
        metadata = path.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(metadata.st_mode) or (
        getattr(metadata, "st_file_attributes", 0) & _REPARSE_POINT_ATTRIBUTE
    ):
        return False
    return (metadata.st_size, metadata.st_mtime_ns) != (size, modified)


def recovery_holds(session_factory: SessionFactory) -> frozenset[str]:
    """Normalized paths of files a current transaction could still finish (read-only)."""

    report = RecoveryAttentionService(
        file_store=FileTransactionEventStore(session_factory),
        artwork_store=ArtworkTransactionEventStore(session_factory),
        bulk_store=BulkFileTransactionEventStore(session_factory),
    ).inspect()
    return frozenset(
        normalize_path(Path(path))
        for item in report.items
        if item.severity == "attention" or item.event_type != "RECOVERY_REQUIRED"
        for path in item.affected_paths
    )


# 0.7.93: the integrity findings an unreadable moment leaves behind.
_READ_FAILURE_CODES = frozenset({"unavailable", "read_failed", "unreachable"})


@dataclass(frozen=True, slots=True)
class UnreachableReadRecheck:
    """Rows read again because an earlier read failed while their storage did not answer."""

    rescanned: tuple[Path, ...] = ()
    reaudited: tuple[Path, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.rescanned or self.reaudited)


def _fail_codes(record: object) -> set[str]:
    raw = getattr(record, "audio_integrity_findings", None)
    try:
        findings = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return set()
    if not isinstance(findings, list):
        return set()
    return {
        str(finding.get("code"))
        for finding in findings
        if isinstance(finding, dict) and finding.get("severity") == "fail"
    }


def _readable_now(path: Path, root_of: Callable[[Path], Path]) -> bool:
    if not volume_answers_cached(root_of(path)):
        return False
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _rescan(
    session_factory: SessionFactory, paths: tuple[Path, ...], inspector: Callable[[Path], object]
) -> None:
    """Scan exactly these files as ``library.scan`` does, with the saved scan settings (0.9.10;
    before, such a rescan always recorded an empty file's audit and never a cover's facts)."""

    with session_factory() as session:
        settings = UserSettingsRepository(session).read()
    ScanService.for_settings(session_factory, settings, inspector=inspector).scan(
        OperationScope(roots=(), selected_files=paths)
    )


def recheck_unreachable_reads(
    session_factory: SessionFactory,
    records: Iterable[InventoryRecord],
    *,
    inspector: Callable[[Path], object] = inspect_media,
) -> UnreachableReadRecheck:
    """0.7.93 (a NAS outage made dozens of healthy files
    ``source_recovery_required``): read again the rows an unreadable moment left behind, when
    their file answers now: a row a scan marked ``error`` with a transient network error
    ("[WinError 1231] The network location cannot be reached") is rescanned, and a row whose
    integrity audit failed only because the file could not be read (``unavailable``,
    ``read_failed``) is audited again. A file whose storage still does not answer is left as it
    is (the source-health gate says why)."""

    from beatneat.application.audio_integrity import AudioIntegrityAuditService

    rescan: list[Path] = []
    reaudit: list[InventoryRecord] = []
    root_of = volume_root_finder()
    for record in records:
        status = getattr(record, "status", None)
        if status == "error" and is_transient_message(getattr(record, "error_message", None)):
            if _readable_now(record.path, root_of):
                rescan.append(record.path)
            continue
        codes = _fail_codes(record)
        if (
            getattr(record, "audio_integrity_state", None) == "fail"
            and codes
            and codes <= _READ_FAILURE_CODES
            and _readable_now(record.path, root_of)
        ):
            reaudit.append(record)
    if rescan:
        _rescan(session_factory, tuple(dict.fromkeys(rescan)), inspector)

    class _Never:
        def is_cancelled(self) -> bool:
            return False

    for start in range(0, len(reaudit), 256):
        AudioIntegrityAuditService(session_factory).audit(reaudit[start : start + 256], _Never())
    return UnreachableReadRecheck(
        rescanned=tuple(dict.fromkeys(rescan)),
        reaudited=tuple(record.path for record in reaudit),
    )


def refresh_stale_inventory(
    session_factory: SessionFactory,
    records: Iterable[InventoryRecord],
    *,
    inspector: Callable[[Path], object] = inspect_media,
) -> StaleInventoryRefresh:
    """Rescan each stale row exactly as ``library.scan`` of the selected file would."""

    stale = tuple(
        dict.fromkeys(record.path for record in records if inventory_row_is_stale(record))
    )
    if not stale:
        return StaleInventoryRefresh()
    holds = recovery_holds(session_factory)
    held = tuple(path for path in stale if normalize_path(path) in holds)
    rescan = tuple(path for path in stale if normalize_path(path) not in holds)
    for start in range(0, len(rescan), _MAXIMUM_RESCAN_FILES):
        _rescan(session_factory, rescan[start : start + _MAXIMUM_RESCAN_FILES], inspector)
    return StaleInventoryRefresh(rescanned=rescan, held_for_recovery=held)
