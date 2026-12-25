"""One trial at a time: the open window holds a lock on a file in the trial's data folder."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

LOCK: Final = "trial.lock"


class TrialOpen(RuntimeError):
    """Another trial window, or a reset, is at work."""


def _take(stream: Any) -> None:
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextlib.contextmanager
def held(data: Path) -> Iterator[None]:
    """Hold the trial's lock for the length of the block. Windows frees it if the program ends."""

    with (data / LOCK).open("a+b") as stream:
        stream.seek(0)
        try:
            _take(stream)
        except OSError as problem:
            raise TrialOpen("The trial is open. Close its window first.") from problem
        yield
