"""Retake the BeatNeat user guide pictures on a Windows development checkout.

Run "uv run python scripts/guide_pictures.py" to list the pictures without loading Qt.
Add --capture to render both themes into a new folder under build/. Inspect that folder
before replacing any pictures in docs/images. Add --only with view names (for example
"--capture --only analytics genre-explorer") to take just those views. There is no input
path, live profile, server connection, or option to overwrite a previous capture.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit
from urllib.request import url2pathname

ROOT = Path(__file__).resolve().parents[1]
MUSIC = PureWindowsPath(r"C:\Music")
THEMES = {"daylight": "light", "midnight": "midnight"}
VIEWS = (
    "review",
    "help-panel",
    "duplicates",
    "library",
    "apply-changes",
    "media-servers-folders",
    "audio-leveling-preview",
    "bpm-key-preview",
    "format-conversion-preview",
    "status-icon",
    "earlier-commands",
    "album-picture-undo",
    "home",
    "albums",
    "analytics",
    "genre-explorer",
    "settings",
    "guide",
)


def picture_names(views: Sequence[str] = VIEWS) -> tuple[str, ...]:
    return tuple(f"{view}-{theme}.png" for theme in THEMES for view in views)


def chosen_views(only: Sequence[str] | None) -> tuple[str, ...]:
    """The views to take, in the guide's order: all of them, or the ones named."""

    if not only:
        return VIEWS
    unknown = sorted(set(only) - set(VIEWS))
    if unknown:
        raise SystemExit(f"Unknown guide views: {', '.join(unknown)}.")
    return tuple(view for view in VIEWS if view in only)


def caption(text: str, sandbox: Path) -> str:
    """Map only the fixture's library to a label. Never open the displayed path."""

    if str(sandbox).casefold() not in text.casefold():
        return text
    try:
        relative = Path(text).relative_to(sandbox / "library")
    except ValueError:
        raise ValueError("A guide picture would reveal the capture folder.") from None
    if ".." in relative.parts:
        raise ValueError("Unexpected path outside the synthetic library.")
    return str(MUSIC / relative)


class CaptureGuard:
    """Backstop for this short-lived process, including work on Qt worker threads."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory.resolve()

    def _check(self, path: object) -> None:
        if not isinstance(path, str | bytes | os.PathLike):
            raise PermissionError("An unnamed file is outside the capture plan.")
        candidate = Path(os.fsdecode(path))
        if str(candidate).startswith("\\\\") or not candidate.resolve().is_relative_to(
            self.directory
        ):
            raise PermissionError("The guide only uses its new temporary folder.")

    def hook(self, event: str, args: tuple[object, ...]) -> None:
        if event in {
            "socket.connect",
            "socket.bind",
            "socket.getaddrinfo",
            "socket.gethostbyname",
            "socket.gethostbyaddr",
            "socket.sendto",
            "socket.sendmsg",
            "os.system",
            "os.startfile",
            "os.spawn",
            "os.posix_spawn",
            "os.exec",
            "subprocess.Popen",
            "os.link",
            "os.symlink",
        }:
            raise PermissionError("Network, processes and links are disabled for guide pictures.")
        if event == "open" and not isinstance(args[0], int):
            name, mode, flags = args
            write = isinstance(mode, str) and any(c in mode for c in "wax+")
            write = write or (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR))
            if write or os.fsdecode(name).lower().endswith((".mp3", ".flac", ".wav", ".sqlite3")):
                self._check(name)
        elif event == "sqlite3.connect":
            name = os.fsdecode(args[0])
            if name == ":memory:":
                return
            if name.startswith("file:"):
                uri = urlsplit(name)
                if uri.netloc:
                    raise PermissionError("Remote databases are disabled.")
                name = url2pathname(uri.path)
            self._check(name)
        elif event in {"os.remove", "os.rmdir", "os.mkdir", "os.rename", "os.truncate"}:
            self._check(args[0])
            if event == "os.rename":
                self._check(args[1])


def new_output(project: Path) -> Path:
    build = project / "build"
    if build.resolve() != build:
        raise SystemExit("The capture folder must be local to this checkout.")
    build.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="beatneat-guide-", dir=build))


def capture(views: tuple[str, ...] = VIEWS) -> Path:
    if sys.platform != "win32":
        raise SystemExit("Guide capture requires the native Windows fonts and platform.")
    output = new_output(ROOT)
    sys.dont_write_bytecode = True
    sys.addaudithook(CaptureGuard(output).hook)
    with tempfile.TemporaryDirectory(dir=output) as folder:
        base = Path(folder)
        from scripts.ui_sweep import _redirect_platform_folders

        _redirect_platform_folders(base)
        os.environ.update(
            HOME=folder,
            USERPROFILE=folder,
            PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring",
            QT_QPA_PLATFORM="windows",
            QT_SCALE_FACTOR="1",
        )
        # No application imports until the profile, database, TEMP and I/O guards are set.
        from scripts.guide_widgets import render

        render(base, output, views)
    if {p.name for p in output.iterdir()} != set(picture_names(views)):
        raise RuntimeError("Incomplete capture. Keep the existing guide pictures.")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--capture",
        action="store_true",
        help=f"Render the {len(picture_names())} pictures on Windows",
    )
    parser.add_argument(
        "--only",
        nargs="+",
        choices=VIEWS,
        metavar="VIEW",
        help=f"Take or list only these views: {', '.join(VIEWS)}",
    )
    arguments = parser.parse_args()
    views = chosen_views(arguments.only)
    if arguments.capture:
        print(f"Review the new BeatNeat pictures in {capture(views)}")
    else:
        print(*picture_names(views), sep="\n")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
