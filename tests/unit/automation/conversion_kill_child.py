"""A BeatNeat that ends in the middle of a conversion or its Undo: a process of its own, which kills
itself at one step (``test_v0910v_conversion_goes_on``). Nothing of it runs after that."""

from __future__ import annotations

import os
import signal
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

from beatneat.application import format_conversion_transactions as transactions
from beatneat.audio.format_conversion_codec import FormatConversionCodec
from beatneat.automation.service import AutomationService
from beatneat.db.plex_repair_journal import RepairJournal
from beatneat.platform_paths import AppPaths

REACHED = "the step was reached"


def _journals(state: str) -> Callable[..., bool]:
    return lambda _journal, event, **_options: event.event_type == state


def _named(part: str) -> Callable[..., bool]:
    """A call whose last path has ``part`` in its name."""

    return lambda *arguments, **_options: part in Path(arguments[1]).name


def _dated(part: str) -> Callable[..., bool]:
    """The date of a file that has ``part`` in its name."""

    return lambda path, *_arguments, **_options: part in Path(path).name


def _always(*_arguments: Any, **_options: Any) -> bool:
    return True


_COPY = "_copy_from_stable_handle"
# Each step of one file: where its function is, its name, whether BeatNeat ends before it (else
# right after it), and for which calls.
type Steps = dict[str, tuple[Any, str, bool, Callable[..., bool]]]
STEPS: Steps = {
    "before its start is noted": (RepairJournal, "append", True, _journals("STARTED")),
    "its start is noted": (RepairJournal, "append", False, _journals("STARTED")),
    "the original is half copied": (transactions, _COPY, True, _named("original")),
    "the original is copied": (transactions, "_copy_exact", False, _named("original")),
    "the new file is made": (FormatConversionCodec, "encode", False, _always),
    "the new file is checked": (RepairJournal, "append", True, _journals("STAGED")),
    "the new file is noted": (RepairJournal, "append", False, _journals("STAGED")),
    "the original is away": (transactions, "_remove_verified_source", False, _always),
    "the new file is in its place": (transactions, "_publish_without_replace", False, _always),
    "its end is noted": (RepairJournal, "append", False, _journals("COMMITTED")),
    "the Library read it": (AutomationService, "_register_converted_file", False, _always),
    "Undo: its start is noted": (RepairJournal, "append", False, _journals("UNDO_STARTED")),
    "Undo: the new file is copied": (transactions, "_copy_exact", False, _named("converted")),
    "Undo: the new file is away": (transactions, "_remove_verified_source", False, _always),
    "Undo: the original is half copied": (transactions, _COPY, True, _named("restore")),
    "Undo: the copy has no date yet": (os, "utime", True, _dated("restore")),
    "Undo: the original is copied": (transactions, "_copy_exact", False, _named("restore")),
    "Undo: the original is back": (transactions, "_restore", False, _always),
    "Undo: its end is noted": (RepairJournal, "append", False, _journals("UNDONE")),
}


def end_at(
    step: str, nth: int, steps: dict[str, tuple[Any, str, bool, Callable[..., bool]]]
) -> None:
    where, name, before, when = steps[step]
    real, seen = getattr(where, name), []

    def hook(*arguments: Any, **options: Any) -> Any:
        mine = when(*arguments, **options)
        if mine:
            seen.append(step)
        if mine and before and len(seen) == nth:
            if name == _COPY:
                source, target = arguments[:2]
                target.write_bytes(source.read_bytes()[: source.stat().st_size // 2])
            _die()
        result = real(*arguments, **options)
        if mine and len(seen) == nth:
            _die()
        return result

    setattr(where, name, hook)


def _die() -> NoReturn:
    print(REACHED, file=sys.__stdout__, flush=True)  # also while a command's output is caught
    # Windows ends the process at once for this signal too: no handler and no finally block runs.
    os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))
    raise SystemExit("unreachable")


def main(folder: str, step: str, nth: str, operation: str, name: str, value: str) -> None:
    service = AutomationService.open(AppPaths.from_base(Path(folder)))
    end_at(step, int(nth), STEPS)
    if operation == "continue":
        service.resume_operation_run(value)
    else:
        service.invoke(operation, {name: value})
    raise SystemExit(f"{step}: the operation ended without it")


if __name__ == "__main__":
    main(*sys.argv[1:])
