"""Small progress and interruption messages between setup and its Mood model bridge."""

from __future__ import annotations

import json
import math
import stat
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from beatneat.domain.byte_sizes import size_text
from beatneat.installer.layout import atomic_write_text

ATTEMPT_PREFIX = ".mp3c-mood-attempt-"
_PROGRESS = "progress.json"
_INTERRUPT = "interrupt"


@dataclass(frozen=True, slots=True)
class ModelProgress:
    done: int
    total: int
    new_bytes: int
    seconds: float

    def detail(self) -> str:
        text = (
            f"Mood models: {size_text(self.done)} of {size_text(self.total)}"
            f" · {self.done / self.total:.0%}"
        )
        if self.done and not self.new_bytes:
            text += " · continuing with saved bytes"
        if self.new_bytes > 0 and self.seconds >= 0.5 and self.done < self.total:
            remaining = round((self.total - self.done) * self.seconds / self.new_bytes)
            if remaining < 60:
                text += f" · about {remaining} s left"
            else:
                text += f" · about {round(remaining / 60)} min left"
        return text


def checked_attempt(venv: Path, path: Path) -> Path:
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if path.parent != venv or not path.name.startswith(ATTEMPT_PREFIX):
        raise ValueError("The model download control folder is outside this setup.")
    for directory in (venv, path):
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & reparse:
            raise ValueError("The model download control folder is not a regular directory.")
    return path


def interrupt(attempt: Path) -> None:
    with suppress(FileExistsError), (attempt / _INTERRUPT).open("xb"):
        pass


def interrupted(attempt: Path) -> bool:
    return (attempt / _INTERRUPT).exists()


def report_progress(attempt: Path) -> Callable[[int, int, int, float], None]:
    last = 0.0
    last_done = -1

    def report(done: int, total: int, new_bytes: int, seconds: float) -> None:
        nonlocal last, last_done
        now = time.monotonic()
        if done == last_done or (done < total and done > last_done and now - last < 0.2):
            return
        # A busy progress sample must never fail a verified transfer.
        with suppress(OSError):
            atomic_write_text(
                attempt / _PROGRESS, json.dumps([done, total, new_bytes, round(seconds, 2)])
            )
            last, last_done = now, done

    return report


def read_progress(attempt: Path) -> ModelProgress | None:
    try:
        with (attempt / _PROGRESS).open("rb") as stream:
            raw = stream.read(513)
        if len(raw) > 512:
            return None
        document = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(document, list) or len(document) != 4:
        return None
    done, total, sent, seconds = document
    if (
        type(done) is int
        and type(total) is int
        and type(sent) is int
        and 0 <= sent <= done <= total
        and 0 < total <= 8 * 1024**3
        and isinstance(seconds, (int, float))
        and 0 <= seconds <= 24 * 3600
        and math.isfinite(seconds)
    ):
        return ModelProgress(done, total, sent, seconds)
    return None
