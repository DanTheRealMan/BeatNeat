"""A local, byte-verified checkpoint for a Saved Views CSV run."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from typing import BinaryIO, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.domain.path_limits import bounded_operation_name

_RUN_ID = re.compile(r"[0-9a-f]{32}")
_CHUNK = 1024 * 1024
_CHECKPOINT_SECONDS = 2.0
_CHECKPOINT_BYTES = 8 * _CHUNK


class _Publication(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    token: str = Field(pattern=r"^[0-9a-f]{32}$")
    device: int
    inode: int

    def owns(self, info: os.stat_result) -> bool:
        return stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == (
            self.device,
            self.inode,
        )


class _Checkpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    version: Literal[1] = 1
    binding: str
    snapshot: str
    done: int = Field(default=0, ge=0)
    total: int | None = Field(default=None, ge=0)
    size: int = Field(default=0, ge=0)
    digest: str = Field(default=hashlib.sha256().hexdigest(), pattern=r"^[0-9a-f]{64}$")
    plan_digest: str | None = None
    plan_size: int | None = Field(default=None, ge=0)
    publication: _Publication | None = None


def _regular_file(path: Path) -> os.stat_result:
    _assert_no_reparse_components(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("The saved CSV staging file is unavailable.")
    return info


def _private_file(path: Path) -> os.stat_result:
    info = _regular_file(path)
    if info.st_nlink != 1:
        raise ValueError("The saved CSV staging file has another link.")
    return info


def require_link_publication(destination: Path, parent_identity: os.stat_result) -> None:
    """Check the destination folder can publish without replacing an existing file."""
    parent = destination.parent
    source = parent / f".mp3-cleaner-csv-{uuid4().hex}.probe"
    target = source.with_suffix(".link")
    identity: os.stat_result | None = None
    try:
        _assert_no_reparse_components(parent)
        if not os.path.samestat(parent_identity, parent.stat()):
            raise ValueError("The CSV destination folder changed.")
        with source.open("xb") as handle:
            identity = os.fstat(handle.fileno())
        if not os.path.samestat(parent_identity, parent.stat()) or not os.path.samestat(
            identity, _private_file(source)
        ):
            raise ValueError("The CSV destination folder changed.")
        os.link(source, target)
    except MetadataMutationError as exc:
        raise ValueError("Choose a real folder for the CSV report.") from exc
    except OSError as exc:
        raise ValueError("This folder does not support publishing a CSV safely.") from exc
    finally:
        if identity is not None:
            for path in (target, source):
                with suppress(OSError, ValueError, MetadataMutationError):
                    if os.path.samestat(identity, _regular_file(path)):
                        path.unlink()


class SavedViewCsvStage:
    """Checkpoint a bounded interval of staged CSV rows, then publish the exact bytes."""

    def __init__(
        self, root: Path, run_id: str, destination: Path, binding: str, snapshot: str
    ) -> None:
        if not _RUN_ID.fullmatch(run_id):
            raise ValueError("The saved view export has an invalid run ID.")
        self.destination = destination
        self.directory = root / run_id
        self._data = self.directory / "rows.csv.part"
        self._state = self.directory / "checkpoint.json"
        self._plan = self.directory / "ordered-plan.json"
        _assert_no_reparse_components(self.directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._digest = hashlib.sha256()
        self._last_commit = monotonic()
        if os.path.lexists(self._state):
            expected = _private_file(self._state)
            with self._state.open("rb") as handle:
                opened = os.fstat(handle.fileno())
                if (
                    not os.path.samestat(expected, opened)
                    or opened.st_nlink != 1
                    or opened.st_size > 4096
                ):
                    raise ValueError("The saved CSV checkpoint is invalid.")
                self.checkpoint = _Checkpoint.model_validate_json(handle.read(4097))
            if self.checkpoint.binding != binding:
                raise ValueError("Continue uses the original saved view and CSV destination.")
            self._committed = self.checkpoint
            # A crash after linking the finished file still allows completion, even after a scan.
            if self.published():
                return
            self._restore_data()
        else:
            self.checkpoint = _Checkpoint(binding=binding, snapshot=snapshot)
            self._save(self.checkpoint)

    @property
    def partial_path(self) -> Path:
        return self._data

    def _save(self, checkpoint: _Checkpoint) -> None:
        self._replace_stage_file(self._state, checkpoint.model_dump_json().encode())
        self.checkpoint = self._committed = checkpoint
        self._last_commit = monotonic()

    def _replace_stage_file(self, target: Path, data: bytes) -> None:
        _assert_no_reparse_components(target)
        temporary: Path | None = None
        try:
            with NamedTemporaryFile(
                "wb",
                dir=self.directory,
                prefix=".checkpoint-",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def read_plan(self) -> bytes | None:
        if self.checkpoint.plan_digest is None:
            return None
        identity = _private_file(self._plan)
        with self._plan.open("rb") as handle:
            opened = os.fstat(handle.fileno())
            if (
                opened.st_size != self.checkpoint.plan_size
                or opened.st_nlink != 1
                or not os.path.samestat(identity, opened)
            ):
                raise ValueError("The saved CSV row plan changed.")
            data = handle.read()
        if hashlib.sha256(data).hexdigest() != self.checkpoint.plan_digest:
            raise ValueError("The saved CSV row plan changed.")
        return data

    def save_plan(self, data: bytes) -> None:
        if self.checkpoint.plan_digest is not None or self.checkpoint.done:
            raise ValueError(
                "The export's original row plan is unavailable. Staged rows were kept."
            )
        self._replace_stage_file(self._plan, data)
        self._save(
            self.checkpoint.model_copy(
                update={"plan_digest": hashlib.sha256(data).hexdigest(), "plan_size": len(data)}
            )
        )

    def acknowledge_snapshot(self, snapshot: str) -> None:
        self.checkpoint = self.checkpoint.model_copy(update={"snapshot": snapshot})

    def _restore_data(self) -> None:
        committed = self.checkpoint
        if committed.size == 0 and not os.path.lexists(self._data):
            return
        identity = _private_file(self._data)
        if identity.st_size < committed.size:
            raise ValueError("The saved CSV checkpoint is missing committed rows.")
        with self._data.open("r+b") as handle:
            opened = os.fstat(handle.fileno())
            if not os.path.samestat(identity, opened) or opened.st_nlink != 1:
                raise ValueError("The saved CSV staging file changed.")
            remaining = committed.size
            while remaining:
                block = handle.read(min(remaining, _CHUNK))
                if not block:
                    raise ValueError("The saved CSV checkpoint is missing committed rows.")
                self._digest.update(block)
                remaining -= len(block)
            if self._digest.hexdigest() != committed.digest:
                raise ValueError("The saved CSV checkpoint does not match its committed rows.")
            if identity.st_size > committed.size:
                # An interruption after flushing data but before committing the checkpoint.
                handle.truncate(committed.size)
                handle.flush()
                os.fsync(handle.fileno())

    def append(self, data: bytes, done: int, total: int) -> None:
        previous = self.checkpoint
        if not previous.done <= done <= total or (
            previous.total is not None and previous.total != total
        ):
            raise ValueError("The library changed during export. Export the view again.")
        if not data:
            return
        identity = _private_file(self._data) if os.path.lexists(self._data) else None
        if identity is None:
            _assert_no_reparse_components(self._data)
        with self._data.open("r+b" if identity is not None else "xb") as handle:
            opened = os.fstat(handle.fileno())
            if (
                opened.st_size != previous.size
                or opened.st_nlink != 1
                or (identity is not None and not os.path.samestat(identity, opened))
            ):
                raise ValueError("The saved CSV staging file changed.")
            handle.seek(previous.size)
            handle.write(data)
        self._digest.update(data)
        self.checkpoint = previous.model_copy(
            update={
                "done": done,
                "total": total,
                "size": previous.size + len(data),
                "digest": self._digest.hexdigest(),
            }
        )
        if (
            monotonic() - self._last_commit >= _CHECKPOINT_SECONDS
            or self.checkpoint.size - self._committed.size >= _CHECKPOINT_BYTES
        ):
            self.flush()

    def flush(self) -> None:
        checkpoint = self.checkpoint
        if checkpoint == self._committed:
            return
        if checkpoint.size != self._committed.size:
            identity = _private_file(self._data)
            with self._data.open("r+b") as handle:
                opened = os.fstat(handle.fileno())
                if (
                    opened.st_size != checkpoint.size
                    or opened.st_nlink != 1
                    or not os.path.samestat(identity, opened)
                ):
                    raise ValueError("The saved CSV staging file changed.")
                os.fsync(handle.fileno())
        self._save(checkpoint)

    def _temporary(self, token: str) -> Path:
        destination = self.destination
        return destination.with_name(
            bounded_operation_name(
                stem=destination.name, token=token, marker="tmp", parent=destination.parent
            )
        )

    def _matches(self, path: Path, publication: _Publication) -> bool:
        try:
            identity = _regular_file(path)
        except FileNotFoundError:
            return False
        if not publication.owns(identity) or identity.st_size != self.checkpoint.size:
            return False
        with path.open("rb") as handle:
            return os.path.samestat(identity, os.fstat(handle.fileno())) and (
                hashlib.file_digest(handle, "sha256").hexdigest() == self.checkpoint.digest
            )

    def published(self) -> bool:
        if not os.path.lexists(self.destination):
            return False
        proof = self.checkpoint.publication
        if proof is None or not self._matches(self.destination, proof):
            raise ValueError("The CSV destination became occupied.")
        return True

    def _copy_for_publication(self, handle: BinaryIO) -> _Publication:
        token = uuid4().hex
        temporary = self._temporary(token)
        identity: os.stat_result | None = None
        try:
            with temporary.open("xb") as output:
                identity = os.fstat(output.fileno())
                shutil.copyfileobj(handle, output, length=_CHUNK)
                output.flush()
                os.fsync(output.fileno())
            proof = _Publication(token=token, device=identity.st_dev, inode=identity.st_ino)
            self._save(self.checkpoint.model_copy(update={"publication": proof}))
        except BaseException:
            with suppress(OSError, ValueError, MetadataMutationError):
                if identity is not None and os.path.samestat(identity, _regular_file(temporary)):
                    temporary.unlink()
            raise
        return proof

    def publish(self, verify_destination: Callable[[], None]) -> None:
        if self.published():
            self.discard_data()
            return
        if self.checkpoint.done != self.checkpoint.total:
            raise ValueError("The saved CSV has unfinished rows.")
        verify_destination()
        self.flush()
        proof = self.checkpoint.publication
        if proof is None:
            identity = _private_file(self._data)
            with self._data.open("rb") as handle:
                if not os.path.samestat(identity, os.fstat(handle.fileno())):
                    raise ValueError("The saved CSV staging file changed.")
                proof = self._copy_for_publication(handle)
        temporary = self._temporary(proof.token)
        if not self._matches(temporary, proof):
            raise ValueError("The saved CSV bytes changed before publication.")
        verify_destination()
        try:
            os.link(temporary, self.destination)
        except FileExistsError as exc:
            raise ValueError("The CSV destination became occupied.") from exc
        self.discard_data()

    def discard_data(self) -> None:
        with suppress(OSError, ValueError, MetadataMutationError):
            if (proof := self.checkpoint.publication) is not None:
                temporary = self._temporary(proof.token)
                if proof.owns(_regular_file(temporary)):
                    temporary.unlink()
        with suppress(OSError, ValueError, MetadataMutationError):
            _private_file(self._data)
            self._data.unlink()
        with suppress(OSError, ValueError, MetadataMutationError):
            _private_file(self._plan)
            self._plan.unlink()

    def abandon(self) -> None:
        self.discard_data()
        with suppress(OSError):
            _assert_no_reparse_components(self.directory)
            self._state.unlink(missing_ok=True)
            self.directory.rmdir()
