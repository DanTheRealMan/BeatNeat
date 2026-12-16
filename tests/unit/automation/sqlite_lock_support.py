"""Another process that holds SQLite's write lock (0.8.63).

The lock must be held with the application's own SQLite library, and never with the standard
library's ``sqlite3`` in the test's own process: on POSIX the file locks belong to the process, so
two copies of SQLite in one process do not see each other's (``db/sqlite_library``). Another
process is what a second BeatNeat is, on every platform.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import TracebackType

from beatneat.db import sqlite_library

_HOLDER = """
import sys
import time

from beatneat.db import sqlite_library

connection = sqlite_library.connect(sys.argv[1], isolation_level=None, timeout=20)
print(sqlite_library.dbapi().sqlite_version, flush=True)
for line in sys.stdin:
    word, _space, seconds = line.strip().partition(" ")
    connection.execute("BEGIN IMMEDIATE" if word == "take" else "ROLLBACK")
    print(word, flush=True)
    if seconds:
        time.sleep(float(seconds))
        connection.execute("ROLLBACK")
"""


def child_environment() -> dict[str, str]:
    """This environment without what a pytest worker and its coverage add for themselves."""

    return {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("PYTEST_", "COV_", "COVERAGE_"))
    }


class LockHolder:
    """A child process with one connection to ``database``, which takes and releases the lock."""

    def __init__(self, database: str | Path | None) -> None:
        self._database = str(database)

    def __enter__(self) -> LockHolder:
        self._process = subprocess.Popen(
            [sys.executable, "-c", _HOLDER, self._database],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env={
                **child_environment(),
                # The same library as the application under test.
                sqlite_library.ENVIRONMENT_VARIABLE: sqlite_library.activate().active,
            },
        )
        assert self._read() == sqlite_library.dbapi().sqlite_version
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        for pipe in (self._process.stdin, self._process.stdout):
            if pipe is not None:
                pipe.close()
        try:
            self._process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()

    def _read(self) -> str:
        assert self._process.stdout is not None
        return self._process.stdout.readline().strip()

    def _say(self, words: str) -> None:
        assert self._process.stdin is not None
        self._process.stdin.write(words + "\n")
        self._process.stdin.flush()
        assert self._read() == words.split(" ")[0]

    def take(self, seconds: float | None = None) -> None:
        """Hold the write lock: for ``seconds``, or until :meth:`release`."""

        self._say("take" if seconds is None else f"take {seconds}")

    def release(self) -> None:
        self._say("release")
