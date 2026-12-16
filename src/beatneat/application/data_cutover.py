"""Move an old data family under a durable, backwards-compatible writer fence."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from importlib import resources
from pathlib import Path, PurePosixPath
from uuid import uuid4

from alembic.script import ScriptDirectory
from filelock import FileLock, Timeout

from beatneat.application.data_cutover_copy import (
    Cancelled,
    Progress,
    ancillary_files,
    check_cancelled,
    check_counts,
    copy_ancillary,
    copy_database,
    inspect_snapshot,
    preflight,
    reserve_source,
)
from beatneat.application.data_cutover_state import (
    RESERVATION_KIND,
    CutoverBlocked,
    CutoverNeeded,
    CutoverPhase,
    CutoverReceipt,
    CutoverStore,
    DirectoryIdentity,
    SnapshotProof,
    sync_directory,
)
from beatneat.application.duplicate_recycle import is_network_path
from beatneat.application.upgrade_reservation import UpgradeReservation, UpgradeReservationStore
from beatneat.db.engine import create_database
from beatneat.installer.mood_models import publish_directory
from beatneat.platform_paths import AppPaths

_GENERATION_FILE = ".data-cutover-generation"
_MANIFEST_FILE = ".data-cutover-manifest.json"
_EXTERNAL_BACKUP = "before-cutover.sqlite3"
_PENDING_PLANS = ("pending-database-restore.json", "pending-database-compaction.json")
_PRE_PROMOTION = frozenset(
    {CutoverPhase.PLANNED, CutoverPhase.COPYING, CutoverPhase.VERIFIED, CutoverPhase.ABORTING}
)


def _write_file(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def _read_file(path: Path, max_bytes: int) -> bytes:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes:
        raise CutoverBlocked(f"The data move found an invalid file: {path}.")
    with path.open("rb") as handle:
        if not os.path.samestat(info, os.fstat(handle.fileno())):
            raise CutoverBlocked(f"The data move file changed before it could be read: {path}.")
        result = handle.read(max_bytes + 1)
    if len(result) > max_bytes:
        raise CutoverBlocked(f"The data move file is too large: {path}.")
    return result


def _source_files(path: Path) -> dict[str, tuple[int, int, int, int]]:
    stamps = {}
    for label, file in (("database", path), ("wal", path.with_name(path.name + "-wal"))):
        try:
            info = file.lstat()
        except FileNotFoundError:
            if label == "wal":
                continue
            raise
        if not stat.S_ISREG(info.st_mode):
            raise CutoverBlocked(f"The move cannot verify the original database file: {file}.")
        # The absence of WAL and an empty WAL represent the same committed data.
        if label == "wal" and not info.st_size:
            continue
        stamps[label] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return stamps


def _schema_head() -> str:
    directory = ScriptDirectory(str(resources.files("beatneat.db.migrations")))
    head = directory.get_current_head()
    if head is None:
        raise CutoverBlocked("The new program cannot verify its database schema.")
    return head


def _verify_cover_references(stage: Path, manifest: dict[str, str]) -> None:
    index = "reviewed-covers/index-v1.json"
    if index not in manifest:
        return
    try:
        document = json.loads(_read_file(stage / index, 64 * 1024 * 1024))
    except (UnicodeError, ValueError) as exc:
        raise CutoverBlocked("The staged reviewed-cover index is unreadable.") from exc
    if (
        not isinstance(document, dict)
        or document.get("schema_version") != 1
        or not isinstance(document.get("entries"), dict)
        or not isinstance(document.get("pins"), dict)
    ):
        raise CutoverBlocked("The staged reviewed-cover index has an unknown format.")
    referenced = [*document["entries"], *document["pins"].values()]
    for digest in referenced:
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or (manifest.get(f"reviewed-covers/objects/{digest[:2]}/{digest}") != digest)
        ):
            raise CutoverBlocked(
                "A reviewed cover does not have its exact bytes in the staged copy."
            )


class DataFolderCutover:
    def __init__(self, store: CutoverStore) -> None:
        self.store = store
        self.layout = store.layout
        self.old_fence = UpgradeReservationStore(self.layout.legacy.data_dir)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        parent = self.store.path.parent
        for root in (self.layout.legacy.data_dir, self.layout.beatneat.data_dir, parent):
            if is_network_path(root) or root.resolve() != root:
                raise CutoverBlocked(f"The move needs an ordinary local data folder: {root}.")
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if any(
            item.is_symlink() or item.is_junction()
            for item in (self.store.path, self.store.lock_path)
        ):
            raise CutoverBlocked("The data move lock or receipt was replaced.")
        try:
            with FileLock(self.store.lock_path, timeout=0):
                yield
        except Timeout as exc:
            raise CutoverBlocked(
                "Another launch is preparing the data folder. Try again shortly."
            ) from exc
        except OSError as exc:
            raise CutoverBlocked(
                f"The data folder move stopped at {exc.filename or parent}."
            ) from exc

    def prepare(
        self,
        *,
        progress: Progress | None = None,
        cancelled: Cancelled | None = None,
        admit_writes: bool = True,
    ) -> AppPaths:
        """Prepare the selected root before normal startup. The source is never removed."""
        with self._locked():
            receipt = self.store.read()
            if receipt is not None and receipt.phase == CutoverPhase.ABORTING:
                self._abort(receipt)
                receipt = None
            try:
                selected = self.store.select()
            except CutoverNeeded:
                if receipt is not None and receipt.phase == CutoverPhase.ROLLING_BACK:
                    return self._finish_rollback(receipt)
                receipt = self._prepare_move(receipt, progress, cancelled)
                selected = self.store.select()
            if admit_writes and receipt is not None and receipt.phase == CutoverPhase.READY:
                self.store.write(replace(receipt, phase=CutoverPhase.WRITING))
            return selected

    def _prepare_move(
        self, receipt: CutoverReceipt | None, progress: Progress | None, cancelled: Cancelled | None
    ) -> CutoverReceipt:
        old = self.layout.legacy
        if receipt is None:
            receipt = replace(
                CutoverReceipt.planned(self.layout, uuid4().hex),
                legacy_identity=DirectoryIdentity.observe(old.data_dir),
            )
            self.store.write(receipt)
        try:
            self._check_old_root(receipt)
            receipt = self._fence(receipt)
            if receipt.phase == CutoverPhase.PROMOTING:
                return self._resume_promotion(receipt)
            check_cancelled(cancelled)
            with reserve_source(old.database_path) as original:
                if receipt.phase == CutoverPhase.VERIFIED:
                    self._verified_stage(receipt, self.store.stage_path(receipt.generation))
                else:
                    receipt = self._stage(receipt, original, progress, cancelled)
                self._confirm_source(receipt, original)
                check_cancelled(cancelled)
                if progress is not None:
                    progress("promoting", 0, None)
                receipt = replace(receipt, phase=CutoverPhase.PROMOTING)
                self.store.write(receipt)
                return self._publish(receipt)
        except (CutoverBlocked, OSError, ValueError, KeyboardInterrupt):
            latest = self.store.read()
            if (
                latest is not None
                and latest.generation == receipt.generation
                and (latest.phase in _PRE_PROMOTION)
            ):
                self._abort(latest)
            raise

    def _check_old_root(self, receipt: CutoverReceipt) -> None:
        if DirectoryIdentity.observe(self.layout.legacy.data_dir) != receipt.legacy_identity:
            raise CutoverBlocked("The original data folder was replaced during the move.")
        if self.layout.legacy.database_path.resolve() != self.layout.legacy.database_path:
            raise CutoverBlocked("The original database must be an ordinary local path.")
        if any(os.path.lexists(self.layout.legacy.data_dir / name) for name in _PENDING_PLANS):
            raise CutoverBlocked(
                "Finish the pending database maintenance before moving the data folder."
            )

    def _fence(self, receipt: CutoverReceipt) -> CutoverReceipt:
        actual = self.old_fence.current()
        if receipt.reservation_id is not None:
            if actual != receipt.expected_reservation():
                raise CutoverBlocked("The original data folder no longer has its writer fence.")
            return receipt
        if actual is None:
            if self.old_fence.pending():
                raise CutoverBlocked(
                    "Resolve the existing writer reservation before moving the data."
                )
            actual = self.old_fence.publish(receipt.reservation_holder, kind=RESERVATION_KIND)
            sync_directory(self.layout.legacy.data_dir)
        if actual.kind != RESERVATION_KIND or actual.holder != receipt.reservation_holder:
            raise CutoverBlocked("Resolve the existing writer reservation before moving the data.")
        receipt = replace(receipt, reservation_id=actual.identifier)
        self.store.write(receipt)
        return receipt

    def _confirm_source(self, receipt: CutoverReceipt, current: SnapshotProof) -> None:
        self._check_old_root(receipt)
        if self.old_fence.current() != receipt.expected_reservation():
            raise CutoverBlocked("The original data folder no longer has its writer fence.")
        if (
            current != receipt.source
            or _source_files(receipt.legacy_database) != receipt.source_files
        ):
            raise CutoverBlocked("The original database changed after the copy was prepared.")

    def _stage(
        self,
        receipt: CutoverReceipt,
        proof: SnapshotProof,
        progress: Progress | None,
        cancelled: Cancelled | None,
    ) -> CutoverReceipt:
        stage = self.store.stage_path(receipt.generation)
        files = ancillary_files(receipt.legacy_root)
        preflight(stage.parent, proof.size_bytes, sum(item.size for item in files), progress)
        if os.path.lexists(stage):
            self._discard_stage(receipt)
        stage.mkdir(mode=0o700)
        _write_file(stage / _GENERATION_FILE, receipt.generation.encode("ascii"))
        sync_directory(stage)
        sync_directory(stage.parent)
        receipt = replace(
            receipt,
            phase=CutoverPhase.COPYING,
            source=proof,
            source_files=_source_files(receipt.legacy_database),
            published_identity=DirectoryIdentity.observe(stage),
        )
        self.store.write(receipt)

        stage_db = stage / self._backup_relative()
        stage_db.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
        snapshot = copy_database(
            receipt.legacy_database, stage_db, proof, progress=progress, cancelled=cancelled
        )
        head = _schema_head()
        if snapshot.revision != head:
            if self.layout.external_database:
                raise CutoverBlocked(
                    "Upgrade the configured external database at its existing location first."
                )
            check_cancelled(cancelled)
            if progress is not None:
                progress("migrating", 0, None)
            create_database(stage_db, foreign_key_check=True).dispose()
            snapshot = inspect_snapshot(stage_db, progress=progress, cancelled=cancelled)
            check_counts(proof, snapshot)
            if snapshot.revision != head:
                raise CutoverBlocked("The staged database did not reach the new schema.")
        if snapshot.sha256 is None:
            raise CutoverBlocked("The staged database did not produce a verified digest.")
        copied = copy_ancillary(receipt.legacy_root, stage, files, cancelled=cancelled)
        copied[stage_db.relative_to(stage).as_posix()] = snapshot.sha256
        _verify_cover_references(stage, copied)
        manifest = json.dumps(copied, sort_keys=True, ensure_ascii=False).encode("utf-8")
        if len(manifest) > 16 * 1024 * 1024:
            raise CutoverBlocked("The staged data manifest is too large to verify after a restart.")
        _write_file(stage / _MANIFEST_FILE, manifest)
        parents = {
            parent
            for child in copied
            for parent in (stage / child).parents
            if parent.is_relative_to(stage)
        }
        for parent in sorted(parents, key=lambda item: -len(item.parts)):
            sync_directory(parent)
        receipt = replace(
            receipt,
            phase=CutoverPhase.VERIFIED,
            snapshot=snapshot,
            manifest_sha256=hashlib.sha256(manifest).hexdigest(),
        )
        self.store.write(receipt)
        return receipt

    def _backup_relative(self) -> Path:
        if self.layout.external_database:
            return Path(_EXTERNAL_BACKUP)
        return self.layout.beatneat.database_path.relative_to(self.layout.beatneat.data_dir)

    def _check_stage(self, receipt: CutoverReceipt, root: Path) -> None:
        if not root.is_dir() or root.is_junction() or root.is_symlink():
            raise CutoverBlocked(f"The data move cannot identify its staged folder: {root}.")
        if receipt.published_identity is not None and (
            DirectoryIdentity.observe(root) != receipt.published_identity
        ):
            raise CutoverBlocked(f"The data move folder was replaced: {root}.")
        if _read_file(root / _GENERATION_FILE, 32) != receipt.generation.encode("ascii"):
            raise CutoverBlocked(f"The data move folder has a different generation: {root}.")

    def _verified_stage(self, receipt: CutoverReceipt, root: Path) -> None:
        self._check_stage(receipt, root)
        manifest = _read_file(root / _MANIFEST_FILE, 16 * 1024 * 1024)
        if hashlib.sha256(manifest).hexdigest() != receipt.manifest_sha256:
            raise CutoverBlocked("The staged data manifest no longer matches the receipt.")
        files = json.loads(manifest)
        relative_db = self._backup_relative().as_posix()
        if not isinstance(files, dict) or relative_db not in files:
            raise CutoverBlocked("The staged data manifest is incomplete.")
        stage_db = root / relative_db
        if stage_db.resolve() != stage_db or inspect_snapshot(stage_db) != receipt.snapshot:
            raise CutoverBlocked("The staged database no longer matches the receipt.")
        for relative, digest in files.items():
            if relative == relative_db:
                continue
            parts = PurePosixPath(relative).parts
            if not parts or any(
                part in {"/", ".."} or "\\" in part or ":" in part for part in parts
            ):
                raise CutoverBlocked("The staged data manifest has an invalid file name.")
            path = root.joinpath(*parts)
            if path.resolve() != path or not path.is_file():
                raise CutoverBlocked(f"The staged data file is missing or was replaced: {path}.")
            with path.open("rb") as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
                    raise CutoverBlocked(f"The staged data file no longer verifies: {path}.")

    def _resume_promotion(self, receipt: CutoverReceipt) -> CutoverReceipt:
        stage = self.store.stage_path(receipt.generation)
        target = receipt.beatneat_root
        with reserve_source(receipt.legacy_database) as original:
            self._confirm_source(receipt, original)
            if os.path.lexists(target):
                if os.path.lexists(stage):
                    raise CutoverBlocked(
                        "The new data folder already exists. No folder was replaced."
                    )
                self._verified_stage(receipt, target)
                return self._ready(receipt)
            self._verified_stage(receipt, stage)
            return self._publish(receipt)

    def _publish(self, receipt: CutoverReceipt) -> CutoverReceipt:
        stage = self.store.stage_path(receipt.generation)
        self._check_stage(receipt, stage)
        try:
            publish_directory(stage, receipt.beatneat_root)
        except FileExistsError as exc:
            raise CutoverBlocked(
                "The new data folder already exists. No folder was replaced."
            ) from exc
        sync_directory(receipt.beatneat_root.parent)
        self._check_stage(receipt, receipt.beatneat_root)
        return self._ready(receipt)

    def _ready(self, receipt: CutoverReceipt) -> CutoverReceipt:
        ready = replace(receipt, phase=CutoverPhase.READY)
        self.store.write(ready)
        return ready

    def _discard_stage(self, receipt: CutoverReceipt) -> None:
        stage = self.store.stage_path(receipt.generation)
        if os.path.lexists(stage):
            self._check_stage(receipt, stage)
            shutil.rmtree(stage)
            sync_directory(stage.parent)

    def _clear_fence(self, receipt: CutoverReceipt) -> None:
        reservation = self.old_fence.current()
        expected = receipt.expected_reservation()
        if (
            expected is None
            and reservation is not None
            and (
                reservation.kind == RESERVATION_KIND
                and reservation.holder == receipt.reservation_holder
            )
        ):
            expected = UpgradeReservation(
                reservation.identifier, receipt.reservation_holder, RESERVATION_KIND
            )
        if reservation is not None and reservation == expected:
            if not self.old_fence.clear(reservation):
                raise CutoverBlocked("The original writer fence could not be retired safely.")
            sync_directory(self.layout.legacy.data_dir)

    def _abort(self, receipt: CutoverReceipt) -> None:
        receipt = replace(receipt, phase=CutoverPhase.ABORTING)
        self.store.write(receipt)
        self._discard_stage(receipt)
        self._clear_fence(receipt)
        self.store.clear(receipt)

    def rollback(self) -> AppPaths:
        """Return authority to the untouched old copy before any new writing is admitted."""
        with self._locked():
            receipt = self.store.read()
            if receipt is None:
                raise CutoverBlocked("No completed data-folder move is available to roll back.")
            if receipt.phase == CutoverPhase.ROLLED_BACK:
                return self.store.select()
            if receipt.phase == CutoverPhase.ROLLING_BACK:
                return self._finish_rollback(receipt)
            if receipt.phase != CutoverPhase.READY:
                raise CutoverBlocked(
                    "Writing may have started. Preserve both folders and back up the new history. "
                    "Reconcile it through reviewed export or existing Undo before opening "
                    "the old copy."
                )
            self.store.select()
            with reserve_source(receipt.legacy_database, verify_integrity=True) as original:
                self._confirm_source(receipt, original)
                receipt = replace(receipt, phase=CutoverPhase.ROLLING_BACK)
                self.store.write(receipt)
                return self._finish_rollback(receipt)

    def _finish_rollback(self, receipt: CutoverReceipt) -> AppPaths:
        self._check_old_root(receipt)
        self._check_stage(receipt, receipt.beatneat_root)
        self._clear_fence(receipt)
        if self.old_fence.pending():
            raise CutoverBlocked("The original folder has a different, active writer reservation.")
        self.store.write(replace(receipt, phase=CutoverPhase.ROLLED_BACK))
        return self.store.select()
