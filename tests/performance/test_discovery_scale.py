"""Scale tests for streaming MP3 discovery."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tracemalloc
from pathlib import Path
from types import TracebackType

import pytest

from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem.discovery import discover_mp3_files

# Scale proofs are slow and time-bound; select them with -m performance and skip them in
# fast local runs with -m "not performance" (docs/development.md).
pytestmark = pytest.mark.performance

_TOTAL_ENTRIES = 1_000_000
_PEAK_BYTES_LIMIT = 12 * 1024 * 1024
# Runs the measurement below in a fresh interpreter; argv[1] is this module's directory.
_PROBE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import test_discovery_scale as probe\n"
    "print(json.dumps(probe.measure_discovery(int(sys.argv[2]))))\n"
)


class SyntheticEntry:
    """Minimal os.DirEntry-compatible synthetic MP3 entry."""

    def __init__(self, index: int) -> None:
        self.name = f"track-{index}.mp3"
        self.path = f"C:/synthetic/{self.name}"

    def is_file(self, *, follow_symlinks: bool) -> bool:
        return not follow_symlinks

    def is_dir(self, *, follow_symlinks: bool) -> bool:
        return False


class SyntheticScandir:
    """Lazy context-managed directory iterator with no audio payloads."""

    def __init__(self, count: int) -> None:
        self._count = count

    def __enter__(self) -> SyntheticScandir:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None

    def __iter__(self):  # type: ignore[no-untyped-def]
        return (SyntheticEntry(index) for index in range(self._count))


def measure_discovery(total_entries: int) -> dict[str, int]:
    """Stream synthetic entries through discovery and return the traced allocation peak."""

    original_scandir = os.scandir
    os.scandir = lambda _path: SyntheticScandir(total_entries)  # type: ignore[assignment]
    try:
        scope = OperationScope(roots=(ScanRoot(Path("C:/synthetic"), recursive=False),))
        tracemalloc.start()
        try:
            discovered = sum(1 for _path in discover_mp3_files(scope))
            _, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
    finally:
        os.scandir = original_scandir
    return {"discovered": discovered, "peak_bytes": peak_bytes}


@pytest.mark.timeout(480)
def test_discovery_streams_one_million_entries_with_bounded_memory() -> None:
    """File-count growth must not produce a same-sized in-memory dedupe set.

    The measurement runs in a fresh interpreter. pathlib interns every path part, and each
    resize of CPython's interned-string table allocates one table sized for every string the
    process has interned. Inside a large test session (all test modules collected) that single
    table pushed the traced peak to about 15 MB although discovery retained nothing, so the
    result depended on which other tests shared the process.
    """

    completed = subprocess.run(
        [sys.executable, "-c", _PROBE, str(Path(__file__).parent), str(_TOTAL_ENTRIES)],
        capture_output=True,
        text=True,
        check=False,
        timeout=450,
    )

    assert completed.returncode == 0, completed.stderr[-4000:]
    measured = json.loads(completed.stdout.strip().splitlines()[-1])
    assert measured["discovered"] == _TOTAL_ENTRIES
    assert measured["peak_bytes"] < _PEAK_BYTES_LIMIT
