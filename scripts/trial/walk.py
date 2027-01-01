"""Walk through every tool without a screen and keep pictures of it.

    uv run --offline python scripts/trial/walk.py --to C:\\Temp\\walk

It builds a throwaway demo library (never the one in a trial folder), opens the window of the
chosen ``--worktree`` over it behind the trial's walls, and lets ``walk_window.py`` use every tool
there: check, question, Cancel, Apply, Activity, Undo. A second walk shows the results in the dark
theme and a narrow window. ``index.html`` in the ``--to`` folder lists first what looks wrong, then
the pictures with the pages' own sentences.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.trial import isolation, reset, setup, start, walk_index, walk_window

LIGHT: Final = {"theme": "light", "width": 1280, "height": 800, "results_only": False}
# The window stops at its own smallest width (1080 today).
DARK: Final = {"theme": "midnight", "width": 800, "height": 800, "results_only": True}
# A tool whose page has tabs is one stop for each of them: "media_servers.kodi_clean".
_ASK_TOOLS: Final = """
from beatneat.ui.tool_catalog import TOOL_GROUPS
try:
    from beatneat.ui.media_servers_page import SERVERS
except ImportError:
    SERVERS = ()
tabs = {
    "media_servers": [f".{task.key}" for server in SERVERS for task in server.tasks],
    "playlists": [".arrange", ".build"],
}
for group in TOOL_GROUPS:
    for tool in group.tools:
        print(*(tool.key + tab for tab in tabs.get(tool.key) or [""]))
"""
_START_SECONDS: Final = 180


def tools_of(python: Path) -> list[str]:
    """The keys of every tool that worktree's BeatNeat has, as its Tools page lists them."""

    done = subprocess.run(
        [str(python), "-I", "-c", _ASK_TOOLS],
        capture_output=True,
        text=True,
        env=os.environ | {"QT_QPA_PLATFORM": "offscreen"},
        check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(f"The list of tools could not be read.\n{done.stderr[-2000:]}")
    return done.stdout.split()


def is_wanted(key: str, wanted: Sequence[str]) -> bool:
    """Whether ``--tools`` names this stop, or the tool whose tab or variant it is."""

    names = {key, key.partition(".")[0], key.partition("+")[0]}
    return not wanted or not names.isdisjoint(wanted)


def in_order(tools: Sequence[str]) -> list[str]:
    """Every stop of the walk. Last: what Kodi forgets for good, and every tool after every other
    one, which takes the longest."""

    last = ("media_servers.kodi_clean", "order")
    keys = [*walk_window.PLACES, *tools, *walk_window.VARIANTS]
    return [*(key for key in keys if key not in last), *(key for key in last if key in keys)]


def still_to_do(todo: Sequence[tuple[int, str]], now: str) -> list[tuple[int, str]]:
    """What is left after a walk that ended in the middle of the tool ``now``."""

    keys = [key for _number, key in todo]
    return list(todo[keys.index(now) + 1 :]) if now in keys else []


def read_steps(folder: Path) -> list[dict[str, Any]]:
    file = folder / walk_window.STEPS
    if not file.is_file():
        return []
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]


def ended_early(number: int, key: str, code: int) -> dict[str, Any]:
    """The step of a tool in whose middle the window ended."""

    hung = code in (walk_window.HUNG, start.WALLS_DOWN)
    text = "The window no longer answered" if hung else f"The program ended by itself ({code})"
    return {
        "number": number,
        "tool": key,
        "name": key,
        "step": "ended",
        "picture": "",
        "seconds": 0,
        "words": [],
        "buttons": [],
        "lists": [],
        "faults": [{"weight": 1, "text": f"{text} in “{key}”"}],
    }


def walk(
    trial: Path,
    out: Path,
    worktree: Path,
    todo: Sequence[tuple[int, str]],
    plan: dict[str, Any],
    *,
    low: bool,
) -> list[dict[str, Any]]:
    """Walk through ``todo``, also past a tool that takes the window down; return the steps."""

    steps: list[dict[str, Any]] = []
    left = list(todo)
    while left:
        reset.reset(trial)
        command = start.program("walk_window.py", console=True)
        command += [json.dumps(plan | {"tools": left}), *([] if low else ["--usual-rights"])]
        seconds = _START_SECONDS + len(left) * (plan["seconds"] + 60)
        code = start.run_inside(trial, command, worktree=worktree, low=low, seconds=seconds)
        logs = trial / start.DATA / "logs"
        folder = logs / walk_window.FOLDER
        done = read_steps(folder)
        steps += done
        for step in done:
            shutil.copyfile(folder / step["picture"], out / step["picture"])
        now_file = folder / walk_window.NOW
        now = now_file.read_text(encoding="utf-8") if now_file.is_file() else ""
        said = logs / "walk.txt"
        if said.is_file():
            with (out / "walk.txt").open("a", encoding="utf-8") as log:
                log.write(said.read_text(encoding="utf-8", errors="replace"))
        if code != 0 and not now:
            raise RuntimeError(f"The walk ended with {code}. See {out / 'walk.txt'}.")
        if now:
            steps.append(ended_early(dict((k, n) for n, k in left)[now], now, code))
        left = still_to_do(left, now)
    return steps


def main(arguments: Sequence[str] | None = None) -> int:
    reader = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    reader.add_argument("--to", required=True, type=Path, help="a folder for the pictures")
    reader.add_argument(
        "--worktree",
        type=Path,
        default=isolation.KIT.parents[1],
        help="the folder whose BeatNeat is walked through",
    )
    reader.add_argument("--tools", default="", help="only these, by their keys, with commas")
    reader.add_argument("--seconds", type=float, default=150, help="the time limit of one tool")
    reader.add_argument("--light-only", action="store_true", help="without the dark, narrow walk")
    reader.add_argument(
        "--keep",
        action="store_true",
        help="undo nothing, and open every page and tool once more after each change",
    )
    reader.add_argument("--usual-rights", action="store_true", help="without Windows' own wall")
    chosen = reader.parse_args(arguments)
    out, worktree = (Path(os.path.abspath(p)) for p in (chosen.to, chosen.worktree))
    low = sys.platform == "win32" and not chosen.usual_rights
    began = time.monotonic()
    python = setup.python_of(worktree)
    if not os.path.samefile(python, start.python_beside(Path(sys.executable), console=True)):
        # The window has to run with that worktree's own Python; the walk stays this one.
        again = [str(python), "-I", str(Path(__file__).resolve())]
        given = list(sys.argv[1:] if arguments is None else arguments)
        return subprocess.run([*again, *given], check=False).returncode
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if sys.platform == "win32":
        # Without a screen Qt knows the program's own fonts only; a sign that they lack (▸) comes
        # from a font of Windows, as in the real window.
        os.environ["QT_QPA_FONTDIR"] = str(Path(os.environ["WINDIR"]) / "Fonts")
    if out.is_dir() and any(out.iterdir()) and not (out / "index.html").is_file():
        print(f"{out} holds something else. Choose another folder.", file=sys.stderr)
        return 1
    if out.is_dir():
        reset.remove(out)
    out.mkdir(parents=True)
    (out / "index.html").write_text("The walk is not finished.", encoding="utf-8")
    trial = out.with_name(f"{out.name}-throwaway")
    wanted = [word for word in chosen.tools.split(",") if word]
    try:
        keys = in_order(tools_of(python))
        todo = [(n, key) for n, key in enumerate(keys, 1) if is_wanted(key, wanted)]
        setup.build(trial, worktree, low=low)
        common = {"seconds": chosen.seconds, "keep": chosen.keep}
        steps = walk(trial, out, worktree, todo, LIGHT | common, low=low)
        if not (chosen.light_only or chosen.keep):
            skipped = {*walk_window.PLACES, *walk_window.VARIANTS} - {*walk_window.NARROW_PLACES}
            tools = [(n, key) for n, key in todo if key not in skipped]
            steps += walk(trial, out, worktree, tools, DARK | common, low=low)
        index = walk_index.page(steps, version=f"BeatNeat of {worktree.name}")
        (out / "index.html").write_text(index, encoding="utf-8", newline="\n")
    except (ValueError, OSError, RuntimeError) as problem:
        print(f"The walk was not finished. {problem}", file=sys.stderr)
        return 1
    finally:
        if trial.is_dir():
            reset.remove(trial)
    print(f"{len(steps)} pictures after {time.monotonic() - began:.0f} seconds: {out}\\index.html")
    for weight, text, shown in walk_index.wrongs(steps):
        print(f"{weight} {text} ({shown[0]['name']}, {shown[0]['step']}; {len(shown)} pictures)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
