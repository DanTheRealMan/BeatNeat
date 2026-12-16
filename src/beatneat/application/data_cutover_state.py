"""Durable data-folder selection shared by the early launcher and the cutover worker."""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Final, Literal
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from beatneat.application.upgrade_reservation import UpgradeReservation, UpgradeReservationStore
from beatneat.platform_paths import AppPaths, DataFolderStartupError

_SCHEMA: Final = "beatneat-data-cutover-v1"
RESERVATION_KIND: Final = "data folder move"
_MAX_RECEIPT_BYTES = 128 * 1024
_IDENTIFIER = re.compile(r"[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


class CutoverBlocked(DataFolderStartupError):
    """The data folder cannot be selected safely."""


class CutoverNeeded(CutoverBlocked):
    """A new launch must run or resume the move before opening the selected data."""


class CutoverPhase(StrEnum):
    PLANNED = "planned"
    COPYING = "copying"
    ABORTING = "aborting"
    VERIFIED = "verified"
    PROMOTING = "promoting"
    READY = "ready"
    WRITING = "writing"
    ROLLING_BACK = "rolling_back"
    ROLLED_BACK = "rolled_back"


@dataclass(frozen=True, slots=True)
class CutoverLayout:
    legacy: AppPaths
    beatneat: AppPaths

    @classmethod
    def with_database(cls, legacy: AppPaths, beatneat: AppPaths, database: Path) -> CutoverLayout:
        if not database.is_absolute() or ".." in database.parts:
            raise CutoverBlocked("The configured database needs an absolute path for the move.")
        if database.is_relative_to(beatneat.data_dir):
            raise CutoverBlocked("The configured database points inside the proposed data folder.")
        destination = database
        if database.is_relative_to(legacy.data_dir):
            destination = beatneat.data_dir / database.relative_to(legacy.data_dir)
        return cls(
            replace(legacy, database_path=database),
            replace(beatneat, database_path=destination),
        )

    @property
    def external_database(self) -> bool:
        return not self.legacy.database_path.is_relative_to(self.legacy.data_dir)


@dataclass(frozen=True, slots=True)
class DirectoryIdentity:
    device: int
    inode: int

    @classmethod
    def observe(cls, path: Path) -> DirectoryIdentity:
        result = _directory_stat(path)
        if result is None or not result.st_ino:
            raise CutoverBlocked(f"Could not establish the identity of the data folder: {path}.")
        return cls(result.st_dev, result.st_ino)


@dataclass(frozen=True, slots=True)
class SnapshotProof:
    revision: str
    journal_counts: dict[str, int]
    size_bytes: int
    sha256: str | None = None


@dataclass(frozen=True, slots=True)
class CutoverReceipt:
    generation: str
    phase: CutoverPhase
    legacy_root: Path
    beatneat_root: Path
    legacy_database: Path
    beatneat_database: Path
    reservation_id: str | None = None
    source: SnapshotProof | None = None
    source_files: dict[str, tuple[int, int, int, int]] | None = None
    snapshot: SnapshotProof | None = None
    legacy_identity: DirectoryIdentity | None = None
    published_identity: DirectoryIdentity | None = None
    manifest_sha256: str | None = None
    schema: Literal["beatneat-data-cutover-v1"] = _SCHEMA

    def expected_reservation(self) -> UpgradeReservation | None:
        if self.reservation_id is None:
            return None
        return UpgradeReservation(self.reservation_id, self.reservation_holder, RESERVATION_KIND)

    @property
    def reservation_holder(self) -> str:
        return f"data-cutover:{self.generation}"

    @classmethod
    def planned(cls, layout: CutoverLayout, generation: str) -> CutoverReceipt:
        return cls(
            generation,
            CutoverPhase.PLANNED,
            layout.legacy.data_dir,
            layout.beatneat.data_dir,
            layout.legacy.database_path,
            layout.beatneat.database_path,
        )


_CODEC: TypeAdapter[CutoverReceipt] = TypeAdapter(CutoverReceipt)
_PUBLISHABLE = {
    CutoverPhase.VERIFIED,
    CutoverPhase.PROMOTING,
    CutoverPhase.READY,
    CutoverPhase.WRITING,
    CutoverPhase.ROLLING_BACK,
    CutoverPhase.ROLLED_BACK,
}
_PUBLISHED = {CutoverPhase.READY, CutoverPhase.WRITING}


def _directory_stat(path: Path) -> os.stat_result | None:
    try:
        result = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise CutoverBlocked(f"Could not read the data folder: {path}.") from exc
    if not stat.S_ISDIR(result.st_mode) or path.is_junction():
        raise CutoverBlocked(f"The data folder must be an ordinary directory: {path}.")
    return result


def sync_directory(path: Path) -> None:
    """Flush directory entries on platforms supporting directory descriptors."""
    if os.name == "posix":
        fd = os.open(path, getattr(os, "O_DIRECTORY", 0) | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class CutoverStore:
    """One receipt in the destination's parent. Writers serialize it with the cutover lock."""

    def __init__(self, layout: CutoverLayout) -> None:
        self.layout = layout
        old, new = layout.legacy.data_dir, layout.beatneat.data_dir
        self.path = new.with_name(f".{new.name}-data-cutover.json")
        self.lock_path = self.path.with_suffix(".lock")
        if (
            not old.is_absolute()
            or not new.is_absolute()
            or old.is_relative_to(new)
            or new.is_relative_to(old)
        ):
            raise CutoverBlocked("The old and new data folders must be different local folders.")

    def stage_path(self, generation: str) -> Path:
        if _IDENTIFIER.fullmatch(generation) is None:
            raise CutoverBlocked("The data move has an invalid generation.")
        new = self.layout.beatneat.data_dir
        return new.with_name(f".{new.name}-data-stage-{generation}")

    def _validate(self, receipt: CutoverReceipt) -> None:
        if (
            not _IDENTIFIER.fullmatch(receipt.generation)
            or receipt.legacy_root != self.layout.legacy.data_dir
            or receipt.beatneat_root != self.layout.beatneat.data_dir
            or receipt.legacy_database != self.layout.legacy.database_path
            or receipt.beatneat_database != self.layout.beatneat.database_path
            or receipt.schema != _SCHEMA
        ):
            raise CutoverBlocked("The data move receipt does not match these data folders.")
        if receipt.reservation_id is not None and not _IDENTIFIER.fullmatch(receipt.reservation_id):
            raise CutoverBlocked("The data move receipt has an invalid writer reservation.")
        if receipt.phase in _PUBLISHABLE and (
            receipt.reservation_id is None
            or receipt.source is None
            or not receipt.source_files
            or receipt.snapshot is None
            or receipt.snapshot.sha256 is None
            or receipt.legacy_identity is None
            or receipt.published_identity is None
            or receipt.manifest_sha256 is None
            or not _SHA256.fullmatch(receipt.manifest_sha256)
            or not _SHA256.fullmatch(receipt.snapshot.sha256)
        ):
            raise CutoverBlocked("The data move receipt is missing its snapshot proof.")

    def read(self) -> CutoverReceipt | None:
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise CutoverBlocked(f"Could not read the data move receipt: {self.path}.") from exc
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_RECEIPT_BYTES:
            raise CutoverBlocked(f"The data move receipt is not a valid file: {self.path}.")
        try:
            with self.path.open("rb") as handle:
                if not os.path.samestat(info, os.fstat(handle.fileno())):
                    raise CutoverBlocked("The data move receipt changed while opening it.")
                payload = handle.read(_MAX_RECEIPT_BYTES + 1)
            if len(payload) > _MAX_RECEIPT_BYTES:
                raise CutoverBlocked("The data move receipt is too large.")
            receipt = _CODEC.validate_json(payload, strict=True, extra="forbid")
        except (OSError, ValidationError) as exc:
            raise CutoverBlocked(f"Could not validate the data move receipt: {self.path}.") from exc
        self._validate(receipt)
        return receipt

    def write(self, receipt: CutoverReceipt) -> None:
        self._validate(receipt)
        payload = _CODEC.dump_json(receipt)
        if len(payload) > _MAX_RECEIPT_BYTES:
            raise CutoverBlocked("The data move receipt is too large.")
        temporary = self.path.with_name(f".{self.path.name}.{uuid4().hex}.tmp")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(self.path)
            sync_directory(self.path.parent)
        finally:
            temporary.unlink(missing_ok=True)

    def clear(self, receipt: CutoverReceipt) -> None:
        if self.read() != receipt:
            raise CutoverBlocked("The data move receipt changed before it could be cleared.")
        self.path.unlink()
        sync_directory(self.path.parent)

    def select(self) -> AppPaths:
        """Select an established authority without writing or opening either database."""
        old, new = self.layout.legacy, self.layout.beatneat
        has_old = _directory_stat(old.data_dir) is not None
        has_new = _directory_stat(new.data_dir) is not None
        receipt = self.read()
        if receipt is not None:
            if receipt.phase in _PUBLISHED | {CutoverPhase.ROLLED_BACK} and has_old and has_new:
                if (
                    DirectoryIdentity.observe(new.data_dir) != receipt.published_identity
                    or DirectoryIdentity.observe(old.data_dir) != receipt.legacy_identity
                ):
                    raise CutoverBlocked("A recorded data folder was replaced. The move is paused.")
                if receipt.phase == CutoverPhase.ROLLED_BACK:
                    return old
                reservation = UpgradeReservationStore(old.data_dir).current()
                if reservation != receipt.expected_reservation():
                    raise CutoverBlocked("The original data folder no longer has its writer fence.")
                return new
            if receipt.phase in {CutoverPhase.PROMOTING, CutoverPhase.ROLLING_BACK} and has_old:
                raise CutoverNeeded("Resume the interrupted data folder move before starting.")
        if has_old and has_new:
            raise CutoverBlocked(
                f"Two data folders were found ({old.data_dir} and {new.data_dir}). "
                "Choose which copy to keep before starting."
            )
        if has_old:
            raise CutoverNeeded("The data folder must be prepared before starting.")
        if receipt is not None:
            raise CutoverBlocked("The old data folder recorded for the move is missing.")
        return new
