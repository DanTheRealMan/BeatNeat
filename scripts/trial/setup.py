"""Build the trial copy, or build it anew with another version of BeatNeat, in one command.

    uv run --offline python scripts/trial/setup.py --to C:\\Temp\\BeatNeat-trial

``--worktree`` names the folder whose BeatNeat the trial runs (the one of this file by default).
It needs its own ``.venv``. The demo library and the database are made new each time; notes on the
checklist are kept by the browser and stay. The window is not opened: the last step is the check
that the trial can't reach the real BeatNeat, and its result is printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.trial import checklist, isolation, lock, low_rights, reset, start

CONFIGURATION: Final = "trial.json"
START: Final = "Start trial.cmd"
FIRST: Final = "First start.cmd"
RESET: Final = "Reset trial.cmd"
CHECKLIST: Final = "Checklist.html"
_OURS: Final = frozenset(
    {
        CONFIGURATION,
        START,
        FIRST,
        RESET,
        CHECKLIST,
        start.DATA,
        reset.PRISTINE,
        "outside-the-trial.txt",
    }
)
_COMMAND: Final = """@echo off
rem {what}
start "" "{python}" -I "{file}" "%~dp0."
"""


def python_of(worktree: Path) -> Path:
    """The worktree's own Python, with its own BeatNeat."""

    for name in (r".venv\Scripts\python.exe", ".venv/bin/python"):
        if (worktree / name).is_file():
            return worktree / name
    raise ValueError(f"{worktree} has no .venv. Run uv sync there first.")


def kit_of(worktree: Path) -> Path:
    """The worktree's own trial kit; this one for a version that has none."""

    own = worktree / "scripts" / "trial"
    return own if (own / "start.py").is_file() else isolation.KIT


def check_place(folder: Path) -> None:
    """Refuse a folder that holds something else, or lies where the real BeatNeat keeps its own."""

    if not folder.is_absolute() or folder == Path(folder.anchor):
        raise ValueError("Name a full folder for the trial.")
    if isolation.is_real(folder) or isolation.is_real(folder.resolve()):
        raise ValueError("The trial can't lie in a folder of the real BeatNeat.")
    if folder.exists():
        others = sorted({entry.name for entry in folder.iterdir()} - _OURS)
        if others:
            raise ValueError(f"{folder} also holds {', '.join(others[:3])}. Choose another folder.")
        if any(folder.iterdir()) and not (folder / CONFIGURATION).is_file():
            raise ValueError(f"{folder} is not a trial folder.")


def write_files(folder: Path, worktree: Path, *, low: bool, empty: bool = False) -> None:
    kit = kit_of(worktree)
    windowed = start.python_beside(python_of(worktree), console=False)
    configuration = {"worktree": str(worktree), "low_rights": low}
    if empty:
        configuration["empty"] = True
    texts = {
        CONFIGURATION: json.dumps(configuration, indent=2) + "\n",
        (FIRST if empty else START): _COMMAND.format(
            what="Opens the trial copy of BeatNeat, with made-up music and made-up servers.",
            python=windowed,
            file=kit / "start.py",
        ),
        RESET: _COMMAND.format(
            what="Puts the trial's demo library and database back as they were.",
            python=windowed,
            file=kit / "reset.py",
        ),
    }
    for name, text in texts.items():
        newline = "\r\n" if name.endswith(".cmd") else "\n"
        (folder / name).write_text(text, encoding="utf-8", newline=newline)
    (folder / CHECKLIST).write_text(checklist.page(), encoding="utf-8", newline="\n")


def build(folder: Path, worktree: Path, *, low: bool, empty: bool = False) -> None:
    """Make the demo library, its database, the servers' libraries and the copy to go back to."""

    data = folder / start.DATA
    folder.mkdir(parents=True, exist_ok=True)
    # First, so that a setup that stops halfway can be repeated here.
    write_files(folder, worktree, low=low, empty=empty)
    data.mkdir(exist_ok=True)
    with lock.held(data):
        (data / start.UNFINISHED).touch()
        for entry in list(data.iterdir()):
            if entry.name not in (lock.LOCK, start.UNFINISHED):
                reset.remove(entry)
        (data / "logs").mkdir()
        if low:
            low_rights.mark_folder(data)
        code = start.run_inside(
            folder,
            start.program("demo_database.py", console=True) + (["--empty"] if empty else []),
            worktree=worktree,
            low=low,
        )
        log = data / "logs" / "demo-library.txt"
        said = log.read_text(encoding="utf-8") if log.is_file() else ""
        if code != 0:
            raise RuntimeError(f"The demo library was not finished ({code}).\n{said[-3000:]}")
        reset.keep_first_state(folder)
        (data / start.UNFINISHED).unlink()
    print(said.strip(), flush=True)


def main(arguments: Sequence[str] | None = None) -> int:
    reader = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    reader.add_argument("--to", required=True, type=Path, help="the trial's folder")
    reader.add_argument(
        "--worktree",
        type=Path,
        default=isolation.KIT.parents[1],
        help="the folder whose BeatNeat the trial runs",
    )
    reader.add_argument(
        "--usual-rights",
        action="store_true",
        help="without Windows' own wall (low rights); the program's own walls stay",
    )
    reader.add_argument(
        "--empty", action="store_true", help="Make the songs but leave scanning to the first start."
    )
    chosen = reader.parse_args(arguments)
    folder, worktree = (Path(os.path.abspath(p)) for p in (chosen.to, chosen.worktree))
    low = sys.platform == "win32" and not chosen.usual_rights
    began = time.monotonic()
    try:
        check_place(folder)
        python, kit = python_of(worktree), kit_of(worktree)
        own = start.python_beside(Path(sys.executable), console=True)
        if not (os.path.samefile(python, own) and os.path.samefile(kit, isolation.KIT)):
            # The trial's programs run with the Python that starts them: that worktree's own.
            return start.again_with(
                python, kit / "setup.py", folder, worktree, low, empty=chosen.empty
            )
        build(folder, worktree, low=low, empty=chosen.empty)
    except (ValueError, OSError, RuntimeError) as problem:
        print(f"The trial was not set up. {problem}", file=sys.stderr)
        return 1
    print(f"Ready after {time.monotonic() - began:.0f} seconds. The check before a start:\n")
    return start.start(folder, window=False)


if __name__ == "__main__":
    raise SystemExit(main())
