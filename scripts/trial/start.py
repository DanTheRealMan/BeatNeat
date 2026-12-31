"""Open the trial: ``Start trial.cmd`` runs this file with the folder it lies in.

This part keeps the usual rights and loads nothing of BeatNeat. It starts ``window.py`` with low
rights and the trial's own environment, waits for it, and says in a small message why the window
did not come if the proof failed. With ``--check`` it runs the proof only, without a window.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Final

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.trial import isolation, lock, low_rights

DATA: Final = "data"
UNFINISHED: Final = "unfinished"
WALLS_DOWN: Final = 70
NOT_PROVEN: Final = 71
ALREADY_OPEN: Final = 72


def python_beside(python: Path, *, console: bool) -> Path:
    """The same Python that shows a console, or the one that does not (Windows only)."""

    plain = python.name.replace("pythonw", "python")
    chosen = python.with_name(plain if console else plain.replace("python", "pythonw", 1))
    return chosen if chosen.is_file() else python


def program(name: str, *, console: bool) -> list[str]:
    """This Python and one of the kit's files."""

    return [str(python_beside(Path(sys.executable), console=console)), str(isolation.KIT / name)]


def again_with(
    python: Path, file: Path, folder: Path, worktree: Path, low: bool, *, empty: bool = False
) -> int:
    """Run the setup with the chosen worktree's own Python, which has that BeatNeat."""

    command = [str(python), "-I", str(file), "--to", str(folder), "--worktree", str(worktree)]
    if empty:
        command.append("--empty")
    return subprocess.run(
        command if low or sys.platform != "win32" else [*command, "--usual-rights"], check=False
    ).returncode


def run_inside(
    folder: Path, command: list[str], *, worktree: Path, low: bool, seconds: float | None = None
) -> int:
    """Run a program of the kit behind the walls, over ``folder``'s data, and wait for it."""

    data = folder / DATA
    environment = isolation.trial_environment(data, worktree)
    if low and sys.platform == "win32":
        handle, _identifier = low_rights.start(command, environment=environment, folder=data)
        code = low_rights.wait(handle, seconds)
        return WALLS_DOWN if code is None else code
    done = subprocess.run(command, env=environment, cwd=data, check=False, timeout=seconds)
    return done.returncode


def reason(folder: Path, code: int) -> str:
    """In plain words, why the trial did not open or ended early."""

    logs = folder / DATA / "logs"
    if code == ALREADY_OPEN:
        return "The trial is already open. Look for its window in the taskbar."
    if code == WALLS_DOWN:
        return "The trial could not close itself off from the real BeatNeat, so it did not start."
    if code == NOT_PROVEN:
        proof = logs / "proof.txt"
        lines = proof.read_text(encoding="utf-8").splitlines() if proof.is_file() else []
        failed = [line for line in lines if line.startswith("[NO]")]
        return "\n\n".join(
            ["The check before the start did not pass, so the trial did not start.", *failed[:5]]
        )
    return f"The trial ended with a problem ({code}). The details are in {logs / 'window.txt'}."


def show(text: str) -> None:
    if sys.stdout is not None:
        print(text, flush=True)
    elif sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, "BeatNeat trial", 0x40)


def start(folder: Path, *, window: bool) -> int:
    configuration = isolation.read_configuration(folder)
    data = folder / DATA
    if not data.is_dir() or (data / UNFINISHED).exists():
        show("The demo library is not complete. Run Reset trial.cmd.")
        return NOT_PROVEN
    try:
        with lock.held(data):
            pass
    except lock.TrialOpen:
        show(reason(folder, ALREADY_OPEN))
        return ALREADY_OPEN
    low = bool(configuration.get("low_rights", True))
    command = program("window.py", console=not window)
    command += [] if window else ["--check"]
    if configuration.get("empty") is True:
        command.append("--empty")
    command += [] if low else ["--usual-rights"]
    code = run_inside(folder, command, worktree=Path(configuration["worktree"]), low=low)
    if not window:
        proof = data / "logs" / "proof.txt"
        if code in (0, NOT_PROVEN) and proof.is_file():
            show(proof.read_text(encoding="utf-8"))
    if code != 0:
        show(reason(folder, code))
    return code


def main(arguments: list[str]) -> int:
    names = [word for word in arguments if not word.startswith("--")]
    if len(names) != 1:
        show("Open the trial with Start trial.cmd.")
        return 2
    try:
        return start(Path(names[0]).resolve(), window="--check" not in arguments)
    except (OSError, ValueError, KeyError) as problem:
        show(f"The trial can't be opened: {problem}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
