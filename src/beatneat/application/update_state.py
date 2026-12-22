"""Shared read, modify and publish operations for update check state files."""

from __future__ import annotations

import json
import os
import stat
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path
from uuid import uuid4

from beatneat.file_locations import DataFolderStartupError, location_lock


def _claim(locks: ExitStack, path: Path) -> None:
    # Lock a stable sibling because the JSON file itself is replaced. Allow another
    # process to finish a short write, but never wait indefinitely for this cache.
    for attempt in range(9):
        try:
            locks.enter_context(location_lock(path.with_suffix(".lock"), exclusive=True))
            return
        except DataFolderStartupError as exc:
            if attempt == 8 or not isinstance(exc.__cause__, OSError):
                raise OSError("The shared update state is unavailable.") from exc
            time.sleep(0.025)


class UpdateStateFile[T]:
    """Use publication order across processes, independent of the check timestamps.

    Readers see an entire old or new file. Writers lock from before reading through
    replacement. If a write fails, retain local retry history only while the file
    it was based on is unchanged. Never merge a stale cache into a new publication.
    """

    def __init__(
        self,
        path: Path | None,
        *,
        missing: T,
        unreadable: T,
        parse: Callable[[object], T],
        document: Callable[[T], dict[str, object]],
        maximum_bytes: int,
    ) -> None:
        self.path = path
        self._missing = missing
        self._unreadable = unreadable
        self._parse = parse
        self._document = document
        self._maximum_bytes = maximum_bytes
        self._lock = threading.Lock()
        self._memory: T | None = None
        self._base: tuple[int | None, T] = (None, missing)
        self.last_write_error: str | None = None

    def load(self) -> T:
        with self._lock:
            if self.path is None:
                return self._missing if self._memory is None else self._memory
            try:
                return self._load_locked(self.path)
            except OSError:
                return self._unreadable if self._memory is None else self._memory

    def _load_locked(self, path: Path) -> T:
        snapshot = self._read(path)
        if (
            self.last_write_error is not None
            and self._memory is not None
            and snapshot == self._base
        ):
            return self._memory
        self._base = snapshot
        self._memory = snapshot[1]
        return self._memory

    def _change(self, update: Callable[[T], T]) -> T:
        with self._lock, ExitStack() as locks:
            path = self.path
            previous = self._missing if self._memory is None else self._memory
            writable = False
            if path is not None:
                try:
                    _claim(locks, path)
                    writable = True
                except OSError as exc:
                    # Read what we can for local backoff, but never publish without the lock.
                    self.last_write_error = type(exc).__name__
                try:
                    previous = self._load_locked(path)
                except OSError as exc:
                    # An I/O failure is not evidence that the file is empty or corrupt.
                    self.last_write_error = type(exc).__name__
                    writable = False
            self._memory = update(previous)
            if writable and path is not None:
                try:
                    self._base = self._write(path, self._memory), self._memory
                except OSError as exc:
                    self.last_write_error = type(exc).__name__
                else:
                    self.last_write_error = None
            return self._memory

    def _read(self, path: Path) -> tuple[int | None, T]:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None, self._missing
        if not stat.S_ISREG(info.st_mode):
            raise OSError("Expected a regular update state file.")
        if not 1 <= info.st_size <= self._maximum_bytes:
            return info.st_ino, self._unreadable
        with path.open("rb") as handle:
            if not os.path.samestat(info, os.fstat(handle.fileno())):
                raise OSError("The update state file changed while opening it.")
            raw = handle.read(self._maximum_bytes + 1)
        if len(raw) != info.st_size:
            raise OSError("The update state file changed while reading it.")
        try:
            document = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            return info.st_ino, self._unreadable
        return info.st_ino, self._parse(document)

    def _write(self, path: Path, state: T) -> int:
        payload = json.dumps(self._document(state), ensure_ascii=False, sort_keys=True, indent=2)
        encoded = (payload + "\n").encode("utf-8")
        if len(encoded) > self._maximum_bytes:
            raise OSError("The update state exceeded its size limit.")
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        output = temporary.open("xb")
        try:
            with output:
                output.write(encoded)
                output.flush()
                os.fsync(output.fileno())
                inode = os.fstat(output.fileno()).st_ino
            os.replace(temporary, path)
            return inode
        except OSError:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise
