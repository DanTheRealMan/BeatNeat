"""Whether the volume a file lives on answers, and waiting for it (0.7.93).

Example: a NAS outage made a tranche job fail dozens of items and call healthy sources
unrecoverable that were fine minutes later. Before a long-running job calls a file gone, failed
or damaged it asks the file's volume: :func:`volume_root` (a mapped drive's root, a share's root,
else the POSIX mount point that holds the file), :func:`volume_answers` (a bounded listing of the
root on a helper thread, so a hung SMB request never blocks the caller for long) and
:func:`wait_for_volumes` (a few checks with backoff, about two minutes by default,
``source_outage_wait_seconds``). Read-only.
"""

from __future__ import annotations

import os
import re
import stat
import sys
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Final, Literal

from beatneat import work_wait

PROBE_TIMEOUT_SECONDS: Final = 15.0
DEFAULT_WAIT_SECONDS: Final = 120
# Three checks after the first, each waiting longer: 1/7, 2/7 and 4/7 of the wait.
_BACKOFF_SHARES: Final = (1.0, 2.0, 4.0)
_PLATFORM = sys.platform
_MOUNTINFO = Path("/proc/self/mountinfo")
_MOUNTINFO_LIMIT: Final = 4 * 1024 * 1024
_POSIX_ROOT = PurePosixPath("/")
_MOUNT_ESCAPES = {b"040": b" ", b"011": b"\t", b"012": b"\n", b"134": b"\\"}
_MOUNT_ESCAPE = re.compile(rb"\\(040|011|012|134)")
_LOCAL_FILESYSTEMS: Final = frozenset(
    {b"ext2", b"ext3", b"ext4", b"xfs", b"btrfs", b"f2fs", b"tmpfs", b"ramfs", b"zfs"}
)
_REMOTE_FILESYSTEMS: Final = frozenset({b"cifs", b"smb3", b"smbfs", b"nfs", b"nfs4"})


@dataclass(frozen=True, slots=True)
class _LinuxMount:
    parent_id: int
    point: PurePosixPath
    filesystem: bytes


@dataclass(frozen=True, slots=True)
class _LinuxMountTable:
    root_id: int
    mounts: dict[int, _LinuxMount]
    children: dict[tuple[int, PurePosixPath], int]

    def mount_for(self, path: PurePosixPath) -> _LinuxMount:
        current = self.root_id
        # Follow the process-visible mount tree from the root. Looking only for the longest
        # path prefix could choose a nested mount hidden by a stack on an ancestor.
        for candidate in (*reversed(path.parents), path):
            while (child := self.children.get((current, candidate))) is not None:
                current = child
        return self.mounts[current]


def _read_linux_mountinfo() -> bytes | None:
    try:
        with _MOUNTINFO.open("rb") as stream:
            data = stream.read(_MOUNTINFO_LIMIT + 1)
    except OSError:
        return None
    return data if len(data) <= _MOUNTINFO_LIMIT else None


def _linux_mount_table() -> _LinuxMountTable | None:
    if _PLATFORM != "linux" or (data := _read_linux_mountinfo()) is None:
        return None
    mounts: dict[int, _LinuxMount] = {}
    for line in data.removesuffix(b"\n").split(b"\n"):
        fields = line.split(b" ")
        try:
            separator = fields.index(b"-", 6)
            mount_id, parent_id = int(fields[0]), int(fields[1])
            name = _MOUNT_ESCAPE.sub(lambda match: _MOUNT_ESCAPES[match[1]], fields[4])
            point = PurePosixPath(os.fsdecode(name))
        except (IndexError, ValueError):
            return None
        if (
            len(fields) != separator + 4
            or not point.is_absolute()
            or ".." in point.parts
            or mount_id in mounts
        ):
            return None
        mounts[mount_id] = _LinuxMount(parent_id, point, fields[separator + 1])
    root_ids: list[int] = []
    children: dict[tuple[int, PurePosixPath], int] = {}
    for mount_id, mount in mounts.items():
        parent_id, point = mount.parent_id, mount.point
        if point == _POSIX_ROOT and (parent_id == mount_id or parent_id not in mounts):
            root_ids.append(mount_id)
            continue
        key = (parent_id, point)
        if (
            key in children
            or (parent := mounts.get(parent_id)) is None
            or not point.is_relative_to(parent.point)
        ):
            return None
        children[key] = mount_id
    return _LinuxMountTable(root_ids[0], mounts, children) if len(root_ids) == 1 else None


def _absolute_posix_path(text: str) -> PurePosixPath | None:
    if not text.startswith("/") or "\0" in text:
        return None
    path = PurePosixPath("/" + text.lstrip("/"))
    return None if ".." in path.parts else path


def linux_mount_locality(path: Path | str) -> Literal["local", "remote", "unknown"]:
    """Classify the visible Linux filesystem type for a canonical absolute path.

    This reads the process mount table alone. It cannot resolve symlinks or attest the backing
    device, available write primitives, or permission to use the path.
    """

    posix = _absolute_posix_path(str(path))
    if posix is None or (table := _linux_mount_table()) is None:
        return "unknown"
    filesystem = table.mount_for(posix).filesystem
    if filesystem in _LOCAL_FILESYSTEMS:
        return "local"
    if filesystem in _REMOTE_FILESYSTEMS:
        return "remote"
    return "unknown"


def volume_root(path: Path | str) -> Path:
    """The root of the volume ``path`` is on: ``M:`` and its root for a drive, the share's root
    for a UNC path; on POSIX the mount point that holds it (``/`` when none is found)."""

    return _volume_root(path, _linux_mount_table())


def _volume_root(path: Path | str, mount_table: _LinuxMountTable | None) -> Path:
    text = str(path)
    if _PLATFORM == "linux" and text.startswith("/"):
        if mount_table is not None and (posix := _absolute_posix_path(text)) is not None:
            return Path(mount_table.mount_for(posix).point)
    else:
        windows = PureWindowsPath(text)
        if windows.drive:
            return Path(windows.anchor)
    candidate = Path(text)
    for folder in (candidate, *candidate.parents):
        try:
            if os.path.ismount(folder):
                return folder
        except OSError:
            continue
    return Path(candidate.anchor or "/")


def volume_root_finder() -> Callable[[Path | str], Path]:
    """Resolve many paths using the Linux table at the first lookup, local to this pass."""

    # Most scans have no errors, so never need the table. Cache even a failed read
    # for this pass only. The native mount-point fallback still checks each path.
    table = cache(_linux_mount_table)
    return lambda path: _volume_root(path, table())


def volume_roots(paths: Iterable[Path | str]) -> list[Path]:
    """The distinct volume roots of ``paths``, in first-seen order."""

    mount_table = _linux_mount_table()
    found: dict[str, Path] = {}
    for path in paths:
        root = _volume_root(path, mount_table)
        found.setdefault(os.path.normcase(str(root)), root)
    return list(found.values())


def _list(root: Path) -> None:
    try:
        with os.scandir(root) as iterator:
            next(iterator, None)
    except NotADirectoryError:
        # Linux can bind-mount a single file. Inspect its entry without reading its contents.
        if _PLATFORM != "linux" or not stat.S_ISREG(root.lstat().st_mode):
            raise


def volume_answers(
    root: Path,
    *,
    timeout: float = PROBE_TIMEOUT_SECONDS,
    lister: Callable[[Path], None] = _list,
    refusal: bool = False,
) -> bool:
    """Whether the volume root answers within ``timeout`` seconds (an ``OSError`` or a request
    still pending then: it does not answer). ``refusal``: whether "access denied" counts as an
    answer (0.8.67)."""

    outcome: list[bool] = []

    def probe() -> None:
        try:
            lister(root)
        except PermissionError:
            outcome.append(refusal)
            return
        except OSError:
            outcome.append(False)
            return
        outcome.append(True)

    worker = threading.Thread(target=probe, name="mp3-cleaner-volume-probe", daemon=True)
    worker.start()
    worker.join(timeout=max(0.0, timeout))
    return bool(outcome and outcome[0])


# 0.7.93: a probe's answer is reused for this long, so a batch that meets many unreadable
# files of one unreachable volume asks it once.
_CACHE_SECONDS: Final = 30.0
_CACHE: dict[str, tuple[float, bool]] = {}
_CACHE_LOCK = threading.Lock()
# 0.8.67: the drives that did not answer a write's short look, and when.
_AWAY: dict[str, float] = {}


def volume_answers_cached(
    root: Path,
    *,
    seconds: float = _CACHE_SECONDS,
    answers: Callable[[Path], bool] = volume_answers,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """:func:`volume_answers`, reusing an answer at most ``seconds`` old."""

    key = os.path.normcase(str(root))
    now = clock()
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None and 0 <= now - cached[0] < seconds:
            return cached[1]
    answer = answers(root)
    with _CACHE_LOCK:
        _CACHE[key] = (now, answer)
    return answer


def forget_volume_answers() -> None:
    """Forget the cached probe answers (after an outage; tests)."""

    with _CACHE_LOCK:
        _CACHE.clear()
        _AWAY.clear()


def remember_away(root: Path, *, away: bool) -> None:
    """Note a drive that did not answer, or that it answers again (0.8.67)."""

    key = os.path.normcase(str(root))
    with _CACHE_LOCK:
        if away:
            _AWAY[key] = time.monotonic()
        else:
            _AWAY.pop(key, None)


def was_away(root: Path) -> bool:
    """Whether the drive did not answer within the last half minute (0.8.67)."""

    with _CACHE_LOCK:
        since = _AWAY.get(os.path.normcase(str(root)))
    return since is not None and time.monotonic() - since < _CACHE_SECONDS


def unreachable_failure(
    path: Path | str,
    error: BaseException,
    *,
    answers: Callable[[Path], bool] = volume_answers_cached,
) -> bool:
    """Whether a read failure of ``path`` is its volume being unreachable, not the file: a
    transient network error, or a missing file whose volume does not answer (a mapped drive
    that lost its share answers "path not found")."""

    from beatneat.domain.transient_errors import is_transient_error

    if is_transient_error(error):
        return True
    if isinstance(error, OSError):
        return not answers(volume_root(path))
    return False


@dataclass(slots=True)
class OutageWait:
    """What :func:`wait_for_volumes` saw: the roots, which answered last, the checks made."""

    roots: list[str]
    unreachable: list[str] = field(default_factory=list)
    checks: int = 0
    waited_seconds: float = 0.0
    cancelled: bool = False

    @property
    def reachable(self) -> bool:
        return not self.unreachable and not self.cancelled

    def document(self) -> dict[str, object]:
        return {
            "roots": self.roots,
            "unreachable": self.unreachable,
            "checks": self.checks,
            "waited_seconds": round(self.waited_seconds, 1),
            "cancelled": self.cancelled,
        }


def wait_for_volumes(
    roots: Sequence[Path],
    *,
    wait_seconds: float = DEFAULT_WAIT_SECONDS,
    answers: Callable[[Path], bool] = volume_answers,
    sleep: Callable[[float], None] = time.sleep,
    is_cancelled: Callable[[], bool] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> OutageWait:
    """Check the roots now and up to three more times with backoff over ``wait_seconds``
    (``source_outage_wait_seconds``; 0 checks once). Returns as soon as every root answers."""

    started = clock()
    result = OutageWait(roots=[str(root) for root in roots])
    delays = [wait_seconds * share / sum(_BACKOFF_SHARES) for share in _BACKOFF_SHARES]
    pending = list(roots)
    for attempt in range(len(delays) + 1):
        if attempt:
            if wait_seconds <= 0:
                break
            delay = delays[attempt - 1]
            slept = 0.0
            with work_wait.waiting(work_wait.DRIVE, retry=delay):
                while slept < delay:
                    if is_cancelled is not None and is_cancelled():
                        result.cancelled = True
                        result.unreachable = [str(root) for root in pending]
                        result.waited_seconds = clock() - started
                        return result
                    step = min(1.0, delay - slept)
                    sleep(step)
                    slept += step
        result.checks += 1
        pending = [root for root in pending if not answers(root)]
        if not pending:
            break
    result.unreachable = [str(root) for root in pending]
    result.waited_seconds = clock() - started
    return result


__all__ = [
    "DEFAULT_WAIT_SECONDS",
    "PROBE_TIMEOUT_SECONDS",
    "OutageWait",
    "forget_volume_answers",
    "linux_mount_locality",
    "remember_away",
    "unreachable_failure",
    "volume_answers",
    "volume_answers_cached",
    "volume_root",
    "volume_root_finder",
    "volume_roots",
    "wait_for_volumes",
    "was_away",
]
