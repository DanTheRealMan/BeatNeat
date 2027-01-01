"""One paced, read-only file reader. A stuck share never holds an operation or a DB lock."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from typing import Any, Final

from beatneat.application import comparison_access, filesystem_safety, volume_reachability
from beatneat.application.file_checks import check_version
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.media import media_audio_payload_digest

CHUNK: Final = 256 * 1024
STALL_SECONDS = 30.0
POLL: Final = 0.05
_READER: Final = threading.Lock()
# Duplicates' MPEG version 1 includes APE. Keep our definition independent.
_MPEG_SOUND_VERSION: Final = 1001
# Legacy M4A binds sample tables and playback edits; never exchange this with mdat-only checks.
LEGACY_M4A_VERSION: Final = 1002


def sound_version(path: str) -> int:
    if Path(path).suffix.lower() in {".mp3", ".mp2"}:
        return _MPEG_SOUND_VERSION
    return check_version("audio_payload", path)


class Interrupted(Exception):
    """The caller will keep the last completed file and retry this one on Continue."""


@dataclass(frozen=True, slots=True)
class Read:
    size: int = 0
    mtime: int = 0
    digest: bytes = b""
    audio: bytes | None = None
    problem: str | None = None
    exhausted: bool = False
    duplicates_audio: bytes | None = None
    legacy_m4a: bool = False


def _identity(found: os.stat_result) -> tuple[int, ...]:
    return (found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns)


def _regular(found: os.stat_result) -> bool:
    return stat.S_ISREG(found.st_mode) and not (
        getattr(found, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


class _Yield(Exception):
    """Unwind all the way out of a codec before waiting for another job."""


def _shared(path: Path) -> int:
    """Open for reading without denying a write, rename or replacement."""
    if os.name != "nt":
        return os.open(
            path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create.restype = wintypes.HANDLE
    # GENERIC_READ, FILE_SHARE_READ | WRITE | DELETE, OPEN_EXISTING, OPEN_REPARSE_POINT.
    handle = create(str(path), 0x80000000, 7, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise


class Pace:
    """Throttle the stream, without banking idle time for a burst after a wait."""

    def __init__(self, rate: int, busy: Callable[[], bool]) -> None:
        self.rate = rate
        self.busy = busy
        self.stop = threading.Event()
        self.touched = time.monotonic()
        self.next_read = self.touched
        self.count = 0
        self.waiting = False
        self.reading = False
        self.revalidate: Callable[[], None] | None = None
        self.restarts = 0

    def ready(self, count: int = 0) -> None:
        self.count += count
        if self.rate:
            # Account for the extra time spent asleep on coarse Windows
            # background timer ticks. Discard credit after a stall or pause.
            now = time.monotonic()
            if now - self.next_read > POLL:
                self.next_read = now
            self.next_read += count / self.rate
        while not self.stop.is_set():
            self.touched = time.monotonic()
            busy = self.busy()
            if self.reading and self.revalidate is None:
                # A share without file numbers needs a single open file. Give
                # way at most three times before finishing this one song.
                if busy and self.restarts < 3:
                    raise _Yield
                busy = False
            elif self.waiting and not busy and self.revalidate is not None:
                self.revalidate()
            self.waiting = busy
            wait = POLL if self.waiting else min(POLL, self.next_read - self.touched)
            if wait <= 0:
                return
            if self.waiting:
                self.next_read = self.touched
            self.stop.wait(wait)
        raise Interrupted


class _Changed(Exception):
    pass


class _Rewritten(_Changed):
    """The same file's own change stamp moved, even if the visible date did not."""


class _Blocks:
    """One bounded source shared by the container parser and the whole-file digest.

    A parser may seek to a footer first. Keep four aligned windows so that a
    header, footer and current block can usually feed both digests in one pass.
    All actual reads, including a codec revisiting an evicted block, are paced.
    """

    def __init__(self, path: Path, before: os.stat_result, pace: Pace) -> None:
        self.path = path
        self.identity = _identity(before)
        self.change_time: int | None = before.st_ctime_ns if os.name != "nt" else None
        self.size = before.st_size
        self.pace = pace
        self.digest = hashlib.sha256()
        self.duplicates_audio: bytes | None = None
        self.until = 0
        self.cache: dict[int, bytes] = {}
        self.error: OSError | _Changed | None = None
        self.pin: comparison_access.Pinned | None = None

    def check_handle(self, descriptor: int) -> tuple[int, ...]:
        info = os.fstat(descriptor)
        current = _identity(info)
        if current[:-1] != self.identity[:-1]:
            raise _Changed
        if os.name == "nt":
            try:
                changed = filesystem_safety.windows_file_change_time(descriptor)
            except OSError:
                # A share may offer only the original size, dates and file number.
                return current
        else:
            changed = info.st_ctime_ns
        if changed:
            if self.change_time is not None and self.change_time != changed:
                raise _Rewritten
            self.change_time = changed
        return current

    def revalidate(self) -> None:
        # A wait can occur after the last block. Check the name here as well
        # as the handle on every open and the final path check.
        current = self.path.lstat()
        if not _regular(current) or _identity(current)[:-1] != self.identity[:-1]:
            raise _Yield
        with io.FileIO(_shared(self.path), "rb") as stream:
            self.check_handle(stream.fileno())
        if _identity(current) != self.identity:
            raise _Yield

    def block(self, offset: int) -> bytes:
        if offset >= self.size:
            return b""
        start = offset - offset % CHUNK
        # Sequential container data after skipped tags. Include the tags
        # before hashing the first audio block without buffering the file.
        if start > self.until and start not in self.cache and start - CHUNK in self.cache:
            while self.until < start:
                self.block(self.until)
        if start not in self.cache:
            self.pace.ready()
            try:
                with (
                    self.pin.block()
                    if self.pin is not None
                    else io.FileIO(_shared(self.path), "rb")
                ) as stream:
                    handle = self.check_handle(stream.fileno())
                    stream.seek(start)
                    count = min(CHUNK, self.size - start)
                    data = stream.read(count)
                    if (
                        not data
                        or len(data) != count
                        or self.check_handle(stream.fileno()) != handle
                    ):
                        raise _Changed
                self.pace.ready(len(data))
            except (OSError, _Changed) as exc:
                self.error = exc
                raise
            if len(self.cache) >= 4:
                # A footer probed in advance can cross the last block boundary.
                del self.cache[next(key for key in self.cache if key + 2 * CHUNK < self.size)]
            self.cache[start] = data
        block = self.cache[start]
        if start == self.until:
            self.digest.update(block)
            self.until += len(block)
        return block

    def finish(self) -> bytes:
        if self.error:
            raise self.error
        while self.until < self.size:
            self.block(self.until)
        return self.digest.digest()

    def mp3(self) -> bytes | None:
        # Strip a trailing APE tag too. Otherwise adding a title with an APE
        # editor looks like a change to the sound.
        # A malformed tag must not supply evidence of equal sound.
        first = self.block(0)
        start = 0
        if first.startswith(b"ID3"):
            if len(first) < 10 or first[3] not in (2, 3, 4) or any(b & 0x80 for b in first[6:10]):
                return None
            start = 10 + sum(b << (7 * (3 - i)) for i, b in enumerate(first[6:10]))
        end = self.size
        if end - start >= 128:
            pos = end - 128
            tail = self.block(pos)[pos % CHUNK :][:3]
            if len(tail) < 3:
                tail += self.block(pos + len(tail))[: 3 - len(tail)]
            if tail == b"TAG":
                end -= 128
        duplicates_end = end
        if end - start >= 32:
            with io.BufferedReader(_Stream(self)) as stream:
                stream.seek(end - 32)
                footer = stream.read(32)
                if footer.startswith(b"APETAGEX"):
                    size = int.from_bytes(footer[12:16], "little")
                    count = int.from_bytes(footer[16:20], "little")
                    flags = int.from_bytes(footer[20:24], "little")
                    header = 32 if flags & (1 << 31) else 0
                    if (
                        int.from_bytes(footer[8:12], "little") not in (1000, 2000)
                        or size < 32
                        or size + header >= end - start
                        or count > (size - 32) // 11
                        or flags & (1 << 29)
                    ):
                        return None
                    end -= size + header
                    if header:
                        stream.seek(end)
                        if stream.read(20) != footer[:20]:
                            return None
        if start >= end:
            return None
        sound = hashlib.sha256()
        for pos in range(0, end, CHUNK):
            data = self.block(pos)
            if pos + len(data) > start:
                sound.update(data[max(0, start - pos) : end - pos])
        payload = sound.digest()
        # Compare a sound-only Duplicates record to the matching span. Reuse
        # the hash state through the end of the music, then include any APE.
        while end < duplicates_end:
            part = self.block(end)[end % CHUNK :][: duplicates_end - end]
            sound.update(part)
            end += len(part)
        self.duplicates_audio = sound.digest()
        return payload


class _Stream(io.RawIOBase):
    """A codec's logical position, with no OS file held between reads."""

    def __init__(self, blocks: _Blocks) -> None:
        super().__init__()
        self.blocks = blocks
        self.position = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: Any, whence: int = os.SEEK_SET) -> int:
        origin = {os.SEEK_SET: 0, os.SEEK_CUR: self.position, os.SEEK_END: self.blocks.size}.get(
            whence
        )
        if origin is None or origin + int(offset) < 0:
            raise ValueError("Invalid file position.")
        self.position = origin + int(offset)
        return self.position

    def readinto(self, buffer: Any, /) -> int:
        block = self.blocks.block(self.position)
        start = self.position % CHUNK
        view = memoryview(block)[start : start + len(buffer)]
        buffer[: len(view)] = view
        self.position += len(view)
        return len(view)


class _AudioPath(Path):
    blocks: _Blocks
    legacy_m4a: bool = False

    def open(self, *args: Any, **kwargs: Any) -> Any:
        if (args[0] if args else kwargs.get("mode", "r")) != "rb":
            raise ValueError("Only reading audio is allowed.")
        return io.BufferedReader(_Stream(self.blocks))

    def sound(self) -> bytes | None:
        from beatneat.audio.media import media_format_for_path

        if self.suffix.lower() in {".mp3", ".mp2"}:
            return self.blocks.mp3()
        if media_format_for_path(self) is None:
            return None
        try:
            if self.suffix.lower() in {".m4a", ".mp4"}:
                from beatneat.audio.mp4_samples import readable_mp4_audio_header

                with self.open("rb") as stream:
                    if not readable_mp4_audio_header(stream, self.blocks.size):
                        if self.suffix.lower() == ".m4a" and self.blocks.block(0)[4:8] != b"ftyp":
                            from beatneat.audio.legacy_m4a import legacy_audio_digest

                            result = legacy_audio_digest(stream, self.blocks.size)
                            self.legacy_m4a = result is not None
                            return result
                        return None
            return media_audio_payload_digest(self)
        except (ID3WriteError, OSError, ValueError, OverflowError):
            # If a backend wrapped a read error finish() propagates it.
            return None


def read_file(path: Path, audio: bool, pace: Pace) -> Read:
    """Read the whole regular file afresh, including its tags. Verify both name and handle."""

    pace.restarts = 0
    rewritten = 0
    while True:
        pace.ready()
        try:
            pace.reading = True
            return _read(path, audio, pace)
        except _Yield:
            if pace.revalidate is None:
                pace.restarts += 1
        except _Rewritten:
            rewritten += 1
            if rewritten >= 3:
                return Read(problem="unstable", exhausted=True)
        finally:
            pace.revalidate = None
            pace.reading = False


def _read(path: Path, audio: bool, pace: Pace) -> Read:
    try:
        before = path.lstat()
        if not _regular(before):
            return Read(problem="unreadable")
        identity = _identity(before)
        source = _AudioPath(path)
        source.blocks = _Blocks(path, before, pace)
        # With a file number we can release the handle between every pair of
        # blocks and keep both digests across a wait. Otherwise pin one fully
        # shared handle for this attempt so two versions can never be joined.
        if identity[1]:
            pace.revalidate = source.blocks.revalidate
        with nullcontext() if identity[1] else comparison_access.pin(path, _shared) as opened:
            source.blocks.pin = opened
            try:
                payload = source.sound() if audio else None
                whole = source.blocks.finish()
            except _Yield:
                if opened is not None and opened.needed.is_set():
                    raise comparison_access.NeededForWrite from None
                raise
        if os.name == "nt":
            # An open writer can delay a timestamp change until it closes.
            # Briefly test read-only access without sharing writes. Never
            # hold that restriction over a potentially slow or paused read.
            fd = filesystem_safety.open_for_change(path, delete=False, share_delete=True)
            try:
                source.blocks.check_handle(fd)
            finally:
                os.close(fd)
        after = path.lstat()
        if (
            os.name != "nt"
            and after.st_ctime_ns != before.st_ctime_ns
            and after.st_ino == before.st_ino
        ):
            raise _Rewritten
        if not _regular(after) or _identity(after) != identity:
            return Read(problem="unstable")
        return Read(
            before.st_size,
            before.st_mtime_ns,
            whole,
            payload,
            duplicates_audio=source.blocks.duplicates_audio,
            legacy_m4a=source.legacy_m4a,
        )
    except _Rewritten:
        raise
    except (_Changed, comparison_access.NeededForWrite):
        return Read(problem="unstable")
    except OSError as error:
        if volume_reachability.unreachable_failure(path, error, answers=lambda root: root.is_dir()):
            raise Interrupted("share_unavailable") from None
        return Read(problem="missing" if isinstance(error, FileNotFoundError) else "unreadable")
    except (ValueError, OverflowError):
        return Read(problem="unreadable")


class Reader:
    """A blocked OS read may finish later. Keep that worker isolated, with no writer access."""

    def __init__(self, rate: int, busy: Callable[[], bool]) -> None:
        self.pace = Pace(rate, busy)
        self._requests: Queue[tuple[Path, bool] | None] = Queue()
        self._answers: Queue[Read | Exception] = Queue()
        self._thread = threading.Thread(target=self._work, daemon=True, name="File comparisons")

    def __enter__(self) -> Reader:
        if not _READER.acquire(blocking=False):
            # Continue can arrive before a stalled OS read actually returns.
            # Keep the current checkpoint until the single reader is available.
            raise Interrupted("read_again")
        try:
            self._thread.start()
        except RuntimeError:
            _READER.release()
            raise
        return self

    def __exit__(self, *_: object) -> None:
        self.pace.stop.set()
        self._requests.put(None)
        self._thread.join(timeout=0.15)

    def _work(self) -> None:
        try:
            if os.name == "nt":
                import ctypes

                # The thread exits at the end of this check. Background mode also
                # lowers its I/O priority and never changes the process priority.
                kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel.GetCurrentThread.restype = ctypes.c_void_p
                kernel.SetThreadPriority(ctypes.c_void_p(kernel.GetCurrentThread()), 0x00010000)
            while (request := self._requests.get()) is not None:
                try:
                    self._answers.put(read_file(*request, self.pace))
                except Exception as exc:
                    self._answers.put(exc)
        finally:
            _READER.release()

    def read(self, path: Path, audio: bool, poll: Callable[[], None]) -> Read:
        self.pace.touched = time.monotonic()
        self._requests.put((path, audio))
        while True:
            try:
                answer = self._answers.get(timeout=POLL)
            except Empty:
                poll()
                if time.monotonic() - self.pace.touched >= STALL_SECONDS:
                    raise Interrupted("share_unavailable") from None
                continue
            if isinstance(answer, Exception):
                raise answer
            return answer
