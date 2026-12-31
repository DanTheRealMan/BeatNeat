"""The trial itself: its made-up servers, the proof that it is alone, then BeatNeat's window.

Started by ``start.py`` with low rights and inside the walls (``child/sitecustomize.py`` ran
before this file). The order is the point: servers, settings, proof, and only then the window.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.trial import answers, isolation, lock, prove, servers

TITLE_MARK: Final = "Trial copy: made-up music and a made-up Plex, not your own"
# In the empty field for an artist: a name of their own is in neither.
ONE_ARTIST: Final = "For example Juniper Vale"
SOME_ARTISTS: Final = f"{ONE_ARTIST}; Orla Penhallow"
NOT_PROVEN: Final = 71
ALREADY_OPEN: Final = 72
PROOF: Final = "proof.txt"
# Seconds a made-up answer from the internet takes, so that Pause and Cancel can be tried.
PACE: Final = 0.3


@contextlib.contextmanager
def made_up_servers(data: Path) -> Iterator[dict[str, int]]:
    """Run the made-up servers in a program of their own for the length of the block."""

    python = Path(sys.executable)
    python = python.with_name(python.name.replace("pythonw", "python"))
    with (data / "logs" / "servers.txt").open("w", encoding="utf-8") as log:
        program = subprocess.Popen(
            [str(python), str(isolation.KIT / "servers.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            encoding="utf-8",
            cwd=data,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    assert program.stdin is not None and program.stdout is not None
    try:
        line = program.stdout.readline()
        if not line:
            raise RuntimeError("The made-up servers did not start. See logs/servers.txt.")
        ports = {str(name): int(port) for name, port in json.loads(line).items()}
        isolation.allow_ports(ports.values())
        yield ports
    finally:
        # Its input closes: it saves what it knows and ends.
        program.stdin.close()
        try:
            program.wait(timeout=20)
        except subprocess.TimeoutExpired:
            program.kill()
        program.stdout.close()


def connect_settings(data: Path, ports: dict[str, int]) -> None:
    """The settings name the made-up servers, wherever they are this time. A Plex that passed its
    test stays tested when its port had to change: BeatNeat keeps the test for one address."""

    from beatneat.config import AppPaths, UserSettings
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.settings_repository import (
        PlexVerificationRepository,
        UserSettingsRepository,
        plex_configuration_digest,
        plex_configuration_signature,
    )

    engine = create_database(AppPaths.from_platform().database_path)
    try:
        with create_session_factory(engine).begin() as session:
            repository = UserSettingsRepository(session)
            before = repository.load()
            now = UserSettings(**(before.model_dump() | servers.settings(data, ports)))
            tests = PlexVerificationRepository(session)
            was, digest = plex_configuration_signature(before), plex_configuration_digest
            tested = all(was) and tests.load_digest() == digest(was)
            repository.save(now)
            if tested:
                tests.save_digest(digest(plex_configuration_signature(now)))
    finally:
        engine.dispose()


def check(data: Path, ports: dict[str, int], *, low: bool) -> bool:
    """Prove the walls, keep the answer in ``logs/proof.txt`` and say whether all of it holds."""

    lines = prove.Prover(ports, low=low, empty="--empty" in sys.argv).run()
    text = prove.report(lines)
    (data / "logs" / PROOF).write_text(text, encoding="utf-8")
    if sys.stdout is not None:
        print(text, flush=True)
    return bool(lines) and all(line.holds for line in lines)


def mark_window(data: Path, opened: Callable[[Any], None] | None = None) -> None:
    """Name the window and the taskbar entry as the trial's, and keep links inside the trial."""

    from PySide6.QtCore import QCoreApplication, Qt, QTimer, QUrl
    from PySide6.QtGui import QDesktopServices

    # Qt's own file dialogs: those of Windows look around the whole computer.
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    walls = isolation.active()
    open_for_real = QDesktopServices.openUrl

    def open_url(address: Any) -> bool:
        url = QUrl(address)
        if url.isLocalFile() and walls.may_write(url.toLocalFile()):
            return bool(open_for_real(url))
        walls.refuse("open with Windows", url.toString())
        return False

    QDesktopServices.openUrl = open_url  # type: ignore[method-assign, assignment]

    from beatneat.ui import startup_launch
    from beatneat.ui.main_window import MainWindow

    startup_launch._WINDOWS_APP_USER_MODEL_ID = prove.WINDOW_ID  # type: ignore[misc]
    set_title, begin = MainWindow.setWindowTitle, MainWindow.__init__

    def titled(window: Any, title: str) -> None:
        set_title(window, title if TITLE_MARK in title else f"{title} - {TITLE_MARK}")

    def started(window: Any, *args: Any, **options: Any) -> None:
        begin(window, *args, **options)
        if opened is not None:
            QTimer.singleShot(0, window, lambda: opened(window))

    MainWindow.setWindowTitle = titled  # type: ignore[method-assign]
    MainWindow.__init__ = started  # type: ignore[method-assign]


def name_artists() -> None:
    """The empty fields for an artist name some of the made-up ones."""

    from PySide6.QtWidgets import QLineEdit

    from beatneat.ui import review_messages as words

    examples = {
        words.PLEX_ARTISTS_NAMES_HINT.text: SOME_ARTISTS,
        words.ALBUM_DUPLICATES_ARTISTS_HINT.text: SOME_ARTISTS,
        words.ARTIST_NAMES_FIND_HINT.text: ONE_ARTIST,
        words.MISSING_ALBUMS_ARTIST_HINT.text: ONE_ARTIST,
    }
    show = QLineEdit.setPlaceholderText

    def hinted(field: QLineEdit, text: str) -> None:
        show(field, examples.get(text, text))

    QLineEdit.setPlaceholderText = hinted  # type: ignore[method-assign]


def open_window(data: Path, opened: Callable[[Any], None] | None = None) -> int:
    """BeatNeat's desktop over the trial's data, as ``beatneat`` starts it, without the part that
    looks for an open window or an update."""

    from beatneat.config import AppPaths

    answers.install(servers.folder_of(data), pace=PACE)
    mark_window(data, opened)
    name_artists()
    from beatneat.ui.app import end_desktop_process, launch_app

    return end_desktop_process(launch_app(paths=AppPaths.from_platform()))


def run(*, low: bool, window: bool, opened: Callable[[Any], None] | None = None) -> int:
    data = isolation.active().data
    try:
        with lock.held(data), made_up_servers(data) as ports:
            connect_settings(data, ports)
            if not check(data, ports, low=low):
                return NOT_PROVEN
            return open_window(data, opened) if window else 0
    except lock.TrialOpen:
        return ALREADY_OPEN


def main(arguments: list[str]) -> int:
    if sys.stderr is None:
        # No console: what goes wrong is told in a file.
        log = isolation.active().data / "logs" / "window.txt"
        sys.stdout = sys.stderr = log.open("w", encoding="utf-8", buffering=1)
    return run(low="--usual-rights" not in arguments, window="--check" not in arguments)


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    raise SystemExit(main(sys.argv[1:]))
