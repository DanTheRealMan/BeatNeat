"""Bound private Qt shard concurrency on each Docker host."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from typing import BinaryIO

_MEMINFO = Path("/proc/meminfo")
_MEMBERSHIP = Path("/proc/self/cgroup")
_CGROUP = Path("/sys/fs/cgroup")
_GIB = 1024**3
_WAIT_SECONDS = 30 * 60


def _lock(stream: BinaryIO) -> bool:
    import fcntl

    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _memory(groups: int) -> tuple[bool, str]:
    # A parallel unit/integration/stateful lane does not hold a Qt lock.
    if os.environ.get("CI_QT_TWO_SLOTS") == "verified":
        groups = 2
    sample = re.search(r"^MemAvailable:\s+(\d+) kB$", _MEMINFO.read_text(), re.MULTILINE)
    if not sample:
        raise RuntimeError("Missing or invalid MemAvailable")
    available = int(sample[1]) * 1024
    required = 2 + 5 * groups
    detail = f"MemAvailable={available / _GIB:.2f} GiB, need {required} GiB"
    allowed = available >= required * _GIB

    # Docker usually exposes only this runner's cgroup v2. Check any visible
    # ancestors as shared budgets too, not just the potentially unlimited leaf.
    entry = re.search(r"^0::/(.*)$", _MEMBERSHIP.read_text(), re.MULTILINE)
    if not entry or Path(entry[1]).anchor or ".." in Path(entry[1]).parts:
        raise RuntimeError("Cannot determine runner cgroup v2")
    runner = group = _CGROUP / entry[1]
    # Certification is external. Refuse overlap on drift we can see.
    if groups == 2 and (
        not (group / "memory.max").is_file()
        or (group / "memory.max").read_text().strip() != str(5 * _GIB)
        or (group / "memory.swap.max").read_text().strip() != "0"
    ):
        return False, f"{detail}; overlap requires a 5 GiB runner cgroup with swap disabled"
    while True:
        limit = group / "memory.max"
        if group == _CGROUP and not limit.exists() and (group / "cgroup.controllers").is_file():
            break  # The actual hierarchy root has no memory.max.
        raw = limit.read_text().strip()
        if raw != "max":
            maximum = int(raw)
            current = int((group / "memory.current").read_text())
            if maximum < 0 or current < 0:
                raise RuntimeError("Invalid cgroup memory counters")
            # Docker charges cached checkout and dependency reads too. Discount
            # only inactive file pages, never active file pages or anonymous RAM.
            stat = (group / "memory.stat").read_text()
            sample = re.search(r"^inactive_file (\d+)$", stat, re.MULTILINE)
            cached = int(sample[1]) if sample else 0
            working = current - cached if cached <= current else current
            # Each runner gets 5 GiB including helpers/cache and needs 3 GiB
            # working-set headroom. The shared pool gets the 2 GiB reserve.
            size, headroom = (5, 3) if group == runner else (required, 5 * groups)
            allowed &= maximum >= size * _GIB and maximum - working >= headroom * _GIB
            detail += f", cgroup {group.name} working {working / _GIB:.2f}/{maximum / _GIB:.2f} GiB"
        if group == _CGROUP:
            break
        group = group.parent
    return allowed, detail


@contextmanager
def qt_slot() -> Iterator[None]:
    """Hold one host-wide reservation for the entire shard, across batch restarts."""
    if os.environ.get("CI_DUAL_QT") != "true":
        yield
        return
    root = Path(os.environ.get("CI_EVIDENCE_ROOT", ""))
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise RuntimeError("CI_DUAL_QT requires an existing shared CI_EVIDENCE_ROOT")

    start = next_log = monotonic()
    deadline = start + _WAIT_SECONDS
    while True:
        # Keep lock files across runs. Closing the descriptor (including on process
        # exit) releases flock; unlinking would let a new runner lock another inode.
        with (
            (root / ".qt-1.lock").open("ab") as first,
            (root / ".qt-2.lock").open("ab") as second,
        ):
            # Serialize the probe so simultaneous starts count the first reservation
            # even before pytest has allocated any of its working set.
            with (root / ".qt-admit.lock").open("ab") as gate:
                free = [s for s in (first, second) if _lock(s)] if _lock(gate) else []
                allowed, detail = _memory(3 - len(free)) if free else (False, "Qt slots busy")
            if allowed:
                if len(free) == 2:
                    second.close()
                elapsed = monotonic() - start
                print(f"Qt acquired {free[0].name} after {elapsed:.1f}s: {detail}", flush=True)
                yield
                return
        now = monotonic()
        if now >= next_log:
            print(f"Qt waiting {now - start:.1f}s: {detail}", flush=True)
            next_log = now + 60
        if now < deadline:
            sleep(min(5, deadline - now))
        if monotonic() >= deadline:
            raise TimeoutError(f"Qt admission timed out after {monotonic() - start:.1f}s: {detail}")
