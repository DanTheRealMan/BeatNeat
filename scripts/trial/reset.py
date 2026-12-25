"""Put the demo library and its database back as they were: ``Reset trial.cmd`` runs this file."""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path
from typing import Final

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.trial import isolation, lock, low_rights
from scripts.trial.start import DATA, UNFINISHED, show

PRISTINE: Final = "pristine"
# What the first state never needs: the lock of the block that copies, compiled Python files.
LEFT_OUT: Final = frozenset({lock.LOCK, UNFINISHED, "compiled", "temp", "logs", "recycled"})
_STAYS: Final = frozenset({lock.LOCK, UNFINISHED, "compiled"})


def remove(path: Path) -> None:
    """Delete a file or folder, waiting a moment for a program that still reads it."""

    for wait in (0.2, 0.5, 1.0, 2.0, 0.0):
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
            return
        except OSError:
            if not wait:
                raise
            time.sleep(wait)


def keep_first_state(folder: Path) -> None:
    """Copy the data as it is now: this is what a reset puts back."""

    pristine = folder / PRISTINE
    if pristine.exists():
        remove(pristine)
    shutil.copytree(
        folder / DATA,
        pristine,
        ignore=lambda place, _names: LEFT_OUT if Path(place) == folder / DATA else set(),
    )


def reset(folder: Path) -> None:
    data, pristine = folder / DATA, folder / PRISTINE
    isolation.read_configuration(folder)
    if not pristine.is_dir():
        raise ValueError("The first state of the demo library is missing. Run the setup again.")
    data.mkdir(exist_ok=True)
    with lock.held(data):
        (data / UNFINISHED).touch()
        for entry in list(data.iterdir()):
            if entry.name not in _STAYS:
                remove(entry)
        shutil.copytree(pristine, data, dirs_exist_ok=True)
        for name in ("logs", "temp"):
            (data / name).mkdir()
        low_rights.mark_folder(data)
        (data / UNFINISHED).unlink()


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        show("Reset the trial with Reset trial.cmd.")
        return 2
    try:
        reset(Path(arguments[0]).resolve())
    except (lock.TrialOpen, OSError, ValueError) as problem:
        show(f"The trial was not reset. {problem}")
        return 1
    show("The demo library and its database are as they were at the start.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
