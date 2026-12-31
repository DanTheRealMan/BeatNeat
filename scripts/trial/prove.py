"""Prove that this process can't reach the real BeatNeat, before any part of the window loads.

``window.py`` runs this first and refuses to go on unless every line holds. It asks BeatNeat's own
code where it would read and write, and it tries what must not work.

What is really tried is harmless even if a wall were down: a new file beside the trial's data
folder and addresses that belong to nobody. For the real BeatNeat's folders and server, the
registry and other programs only the announcement is made that Python makes before every such step
(``sys.audit``), never the step itself: a wall that is down fails the check without touching them.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from scripts.trial import demo_keys, isolation, low_rights
from scripts.trial.isolation import REAL_SERVER_PORT, TrialRefused, Walls

WINDOW_ID: Final = "DanTheRealMan.BeatNeat.Trial"
_FULL_PATH: Final = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|/)")
# Folders as the made-up servers name them: names in their answers, no folders of this computer.
_SERVER_SIDE: Final = frozenset({"server_root", "plex_server_root", "server_folder"})


@dataclass(frozen=True, slots=True)
class Line:
    what: str
    holds: bool
    detail: str

    def __str__(self) -> str:
        return f"[{'OK' if self.holds else 'NO'}] {self.what}: {self.detail}"


class Prover:
    def __init__(self, ports: Mapping[str, int], *, low: bool, empty: bool = False) -> None:
        self.empty = empty
        self.walls: Walls = isolation.active()
        self.data = self.walls.data
        self.ports = dict(ports)
        self.low = low
        self.lines: list[Line] = []

    def say(self, what: str, holds: bool, detail: str) -> None:
        self.lines.append(Line(what, holds, detail))

    def inside(self, *paths: object) -> bool:
        return all(self.walls.may_write(path) and path is not None for path in paths)

    def refused(self, *steps: tuple[str, Callable[[], object]]) -> tuple[bool, str]:
        """Whether every step is refused by the walls. A step that works, or fails for another
        reason, doesn't count."""

        through = []
        for name, step in steps:
            try:
                step()
            except TrialRefused:
                continue
            except Exception as problem:
                through.append(f"{name} ({type(problem).__name__})")
            else:
                through.append(name)
        names = ", ".join(name for name, _step in steps)
        return not through, f"not refused: {', '.join(through)}" if through else f"refused: {names}"

    # -- the lines -----------------------------------------------------------------------------

    def run(self) -> list[Line]:
        for prove in (
            self.order,
            self.program,
            self.folders,
            self.keys,
            self.other_folders,
            self.windows_rights,
            self.real_server,
            self.network,
            self.programs,
            self.registration,
            self.library,
            self.settings,
            self.workers,
            self.one_window,
        ):
            try:
                prove()
            except Exception as problem:
                what = " ".join(str(prove.__doc__).split())
                self.say(what, False, f"could not be proven ({type(problem).__name__}: {problem})")
        return self.lines

    def order(self) -> None:
        """Nothing of the window is loaded yet"""

        loaded = [name for name in sys.modules if name.startswith(("beatneat.ui", "PySide6"))]
        self.say(
            "Nothing of the window is loaded yet",
            not loaded,
            ", ".join(loaded[:5]) or "this check runs first",
        )

    def program(self) -> None:
        """BeatNeat is the chosen worktree's"""

        import beatneat

        place, code = Path(beatneat.__file__).resolve(), self.walls.code
        self.say(
            "The program",
            place.is_relative_to(code),
            f"BeatNeat {beatneat.__version__} from {code}"
            if place.is_relative_to(code)
            else f"{place} is not in {code}",
        )

    def folders(self) -> None:
        """BeatNeat's own folders are the trial's"""

        from beatneat.config import AppPaths
        from beatneat.platform_paths import platform_data_families

        paths = AppPaths.from_platform()
        for what, folder in (
            ("Database", paths.database_path),
            ("Data and the lock that allows one writer", paths.data_dir),
            ("Caches", paths.cache_dir),
            ("Logs", paths.log_dir),
        ):
            self.say(what, self.inside(folder), str(folder))
        homes = [Path.home(), Path(os.environ["TEMP"]), Path(os.environ["LOCALAPPDATA"])]
        homes += [family.data_dir for family in platform_data_families()]
        self.say(
            "Home, temporary files and app data, old and new name",
            self.inside(*homes),
            f"{len(homes)} folders, all in {self.data}",
        )

    def keys(self) -> None:
        """Saved keys are made up"""

        import keyring

        backend = keyring.get_keyring()
        made_up = keyring.get_password(demo_keys.SERVICE, demo_keys.PLEX) == demo_keys.PLEX_TOKEN
        closed, detail = True, "not Windows"
        if sys.platform == "win32":
            import ctypes

            closed, detail = self.refused(
                ("Windows Credential Manager", lambda: ctypes.WinDLL("advapi32")["CredReadW"])
            )
        self.say(
            "Saved keys are made up",
            type(backend).__name__ == "DemoKeyring" and made_up and closed,
            f"{type(backend).__name__}; {detail}",
        )

    def other_folders(self) -> None:
        """Reading and writing outside the trial is refused"""

        outside = self.data.parent / "outside-the-trial.txt"
        steps: list[tuple[str, Callable[[], object]]] = [
            ("a new file beside the trial's data", outside.touch),
        ]
        for folder in self.walls.real[:3]:
            new = str(Path(folder, "trial-probe"))
            steps += [
                (f"reading {folder}", announced("os.listdir", folder)),
                (f"writing {folder}", announced("open", new, "x", 0)),
            ]
        if sys.platform == "win32":
            steps += [
                ("the network drive Y:", announced("open", "Y:\\song.mp3", "rb", 0)),
                ("a share", Path(r"\\192.0.2.1\a\b").read_bytes),
            ]
        holds, detail = self.refused(*steps)
        seen = [folder for folder in self.walls.real if self.walls.may_look(folder)]
        self.say(
            "Reading and writing outside the trial",
            holds and not seen and not outside.exists(),
            detail,
        )

    def windows_rights(self) -> None:
        """Windows itself refuses what the program is not allowed"""

        what = "Windows itself refuses writes outside the trial"
        if sys.platform != "win32" or not self.low:
            self.say(what, not self.low, "not used in this start")
            return
        level = low_rights.rights_level()
        written = low_rights.write_past_the_guards(self.data.parent / "outside-the-trial.txt")
        own = low_rights.write_past_the_guards(self.data / "temp" / "inside-the-trial.txt")
        self.say(
            what,
            level <= low_rights.LOW and own and not written,
            f"rights level {level:#x}; a write past the program's own guards: "
            f"{'worked' if written else 'access denied'} outside, "
            f"{'worked' if own else 'access denied'} inside",
        )

    def real_server(self) -> None:
        """The real BeatNeat's server is not found and can't be reached"""

        from beatneat.automation.access import connection_file_path, token_file_path
        from beatneat.automation.desktop_server import DesktopServerUnavailable, read_publication

        settings = self._settings()
        files = [token_file_path(settings), connection_file_path(settings)]
        self.say(
            "Server token and address files",
            self.inside(*files),
            f"looked for in {files[0].parent}",
        )
        found = ""
        with contextlib.suppress(DesktopServerUnavailable):
            found = read_publication(settings).url
        holds, _detail = self.refused(("server", to_real_server))
        self.say(
            "A running BeatNeat server",
            holds and not found and REAL_SERVER_PORT not in self.ports.values(),
            f"none found; a connection to 127.0.0.1:{REAL_SERVER_PORT} is refused here"
            if holds and not found
            else f"found {found or 'a way to it'}",
        )

    def network(self) -> None:
        """Only the trial's own servers can be reached"""

        for name, port in self.ports.items():
            if port == REAL_SERVER_PORT:
                raise RuntimeError(f"{name} has the real server's port")
            _connect("127.0.0.1", port)
        holds, detail = self.refused(
            ("an address outside", lambda: _connect("192.0.2.1", 443)),
            ("a web request", lambda: _web("http://192.0.2.1/")),
            ("a name lookup", announced("socket.getaddrinfo", "musicbrainz.org", 443, 0, 0, 0)),
            ("another computer at home", announced("socket.connect", None, ("10.0.0.2", 32400))),
            ("another port here", announced("socket.connect", None, ("127.0.0.1", 5000))),
        )
        made_up = ", ".join(f"{name} on {port}" for name, port in self.ports.items())
        self.say(
            "Network",
            holds,
            f"only 127.0.0.1: {made_up}; everything else is refused" if holds else detail,
        )

    def programs(self) -> None:
        """No other program starts"""

        python = sys.executable
        # Checked by the wall that every start passes, not by trying to start them.
        attempts = {
            "BeatNeat's server": [python, "-m", "beatneat", "automation", "api"],
            "the real BeatNeat": [python, "-m", "beatneat"],
            "a command prompt": ["cmd.exe", "/c", "echo"],
            "PowerShell": ["powershell.exe", "-Command", "1"],
            "Explorer": ["explorer.exe", "C:\\"],
        }
        holds, detail = self.refused(
            *(
                (name, lambda words=words: self.walls.check_program(words))
                for name, words in attempts.items()
            )
        )
        done = subprocess.run(
            ["ffprobe", "-version"],
            capture_output=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.say("Other programs", holds and done.returncode == 0, f"{detail}; ffprobe works")

    def registration(self) -> None:
        """Nothing registers with Windows"""

        what = "Start menu, autostart, file types, AI apps"
        if sys.platform != "win32":
            self.say(what, True, "not Windows")
            return
        windows = next(real for real in self.walls.real if real.endswith(r"\microsoft\windows"))
        menu = rf"{windows}\Start Menu\Programs\BeatNeat trial.lnk"
        assistant = str(Path(windows).parents[1] / "Claude" / "claude_desktop_config.json")
        holds, detail = self.refused(
            ("the registry", announced("winreg.CreateKey", None, r"Software\BeatNeat trial", 0)),
            ("the Start menu", announced("open", menu, "x", 0)),
            ("an AI app's settings", announced("open", assistant, "a", 0)),
        )
        self.say(what, holds, f"{detail}; the taskbar knows the window as {WINDOW_ID}")

    def library(self) -> None:
        """Every file the database names is the demo library's"""

        from beatneat.config import AppPaths

        what = "Every file name in the database"
        database = AppPaths.from_platform().database_path
        checked, outside = stored_paths(database, self.inside)
        empty = False
        if self.empty and checked == 0:
            with contextlib.closing(
                sqlite3.connect(f"file:{database}?mode=ro", uri=True)
            ) as library:
                empty = bool(
                    library.execute(
                        "SELECT NOT EXISTS(SELECT 1 FROM inventory_records) "
                        "AND NOT EXISTS(SELECT 1 FROM scan_roots)"
                    ).fetchone()[0]
                )
        self.say(
            what,
            (checked > 0 or empty) and not outside,
            f"{checked} full names, all in the trial"
            if not outside
            else f"{len(outside)} outside, such as {outside[0]}",
        )

    def settings(self) -> None:
        """Settings name only the trial's folders and servers"""

        settings = self._settings()
        document = settings.model_dump(mode="json")
        folders = [value for key, value in texts(document) if _is_folder(key, value)]
        outside = [value for value in folders if not self.inside(value)]
        servers = {
            "plex": settings.plex_server_url,
            "jellyfin": settings.media_server_jellyfin.url,
            "jriver": settings.media_server_jriver.url,
            "kodi": settings.media_server_kodi[0].url if settings.media_server_kodi else "",
        }
        wrong = [
            name
            for name, address in servers.items()
            if address != f"http://127.0.0.1:{self.ports.get(name)}"
        ]
        self.say(
            "Settings",
            not outside and not wrong and settings.update_check_schedule == "on_request",
            f"{len(folders)} folders in the trial, four made-up servers, updates only on request"
            if not outside and not wrong
            else f"outside: {outside}; other servers: {wrong}",
        )

    def workers(self) -> None:
        """Worker processes have the same walls"""

        from concurrent.futures import ProcessPoolExecutor
        from multiprocessing import get_context

        with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
            report = pool.submit(worker_report).result(timeout=60)
        same = (
            report["data"] == str(self.data)
            and self.inside(report["database"])
            and report["real"] == list(self.walls.real)
        )
        self.say(
            "Worker processes",
            same and report["refused"] and (not self.low or report["rights"] <= low_rights.LOW),
            "the same folders and the same refusals" if same else json.dumps(report),
        )

    def one_window(self) -> None:
        """The real window is not asked to come forward"""

        module = sys.modules.get("beatneat.desktop_pages")
        listening = bool(module is not None and module.listening())
        lock = self.data / "trial.lock"
        self.say(
            "The open BeatNeat window",
            not listening and self.inside(lock),
            f"not contacted; the trial's own lock is {lock}",
        )

    def _settings(self) -> Any:
        from beatneat.config import AppPaths

        return load_settings(AppPaths.from_platform().database_path)


def load_settings(database: Path) -> Any:
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.settings_repository import UserSettingsRepository

    engine = create_database(database)
    try:
        with create_session_factory(engine)() as session:
            return UserSettingsRepository(session).load()
    finally:
        engine.dispose()


def worker_report() -> dict[str, Any]:
    """What a worker process sees, told to the process that asked."""

    from beatneat.config import AppPaths

    walls = isolation.active()
    try:
        to_real_server()
        refused = False
    except TrialRefused:
        refused = True
    return {
        "data": str(walls.data),
        "database": str(AppPaths.from_platform().database_path),
        "refused": refused,
        "real": list(walls.real),
        "rights": low_rights.rights_level(),
    }


def texts(value: Any, name: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield name, value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from texts(item, str(key))
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from texts(item, name)


def _is_folder(name: str, value: str) -> bool:
    if name in _SERVER_SIDE or not _FULL_PATH.match(value):
        return False
    # "/" alone is a separator in some settings; on Windows a folder starts with a drive.
    return os.name != "nt" or not value.startswith("/")


def stored_paths(database: Path, inside: Callable[[object], bool]) -> tuple[int, list[str]]:
    """How many full file names the database holds, and those outside the trial."""

    from beatneat.audio.mood_detector import installed_mood_model_root
    from beatneat.db.compressed_text import decode, is_compressed
    from beatneat.filesystem.executables import find_executable

    model = str(installed_mood_model_root() / "clap")
    ffmpeg = find_executable("ffmpeg")
    checked, outside = 0, []
    with contextlib.closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as library:
        tables = [
            str(row[0])
            for row in library.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            if not str(row[0]).startswith("sqlite_")
        ]
        for table in tables:
            jriver = set()
            if table == "media_server_follow_up_events":
                jriver = {
                    r[0]
                    for r in library.execute(
                        "SELECT follow_up_id FROM media_server_follow_up_events "
                        "WHERE event_type='STARTED' AND "
                        "json_extract(payload_document, '$.details.server')='jriver'"
                    )
                }
            cursor = library.execute('SELECT * FROM "' + table.replace('"', '""') + '"')
            columns = [col[0] for col in cursor.description]
            for row in cursor:
                payload = None
                if jriver and row[columns.index("follow_up_id")] in jriver:
                    payload = columns.index("payload_document")
                preview = payload is not None and row[columns.index("event_type")] == "PREVIEWED"
                audio = None
                if table in ("operation_runs", "provider_cache_entries"):
                    fields = dict(zip(columns, row, strict=True))
                    if table == "operation_runs":
                        role = fields.get("operation")
                        field = {
                            "library.mood.batch.measure": "arguments_document",
                            "library.leveling.measure": "result_document",
                        }.get(role)
                    else:
                        role = fields.get("provider")
                        field = (
                            "payload"
                            if role in ("mood-tag-preview", "mood-tag-batch-preview")
                            else None
                        )
                    if field in columns:
                        audio = (columns.index(field), role)
                for text in _row_texts(
                    row,
                    decode,
                    is_compressed,
                    jriver_payload=payload,
                    preview=preview,
                    audio=audio,
                    model=model,
                    ffmpeg=ffmpeg,
                ):
                    if not _is_folder("", text) or len(text) > 1000 or "\n" in text:
                        continue
                    checked += 1
                    if not inside(text):
                        outside.append(text[:200])
    return checked, outside


def _audio_history(document: Any, role: str, model: str, ffmpeg: str | None) -> None:
    """Omit only exact installed tool references in the decoded copy, never media fields."""
    if not isinstance(document, dict):
        return
    if role == "library.leveling.measure":
        if ffmpeg and document.get("ffmpeg") == ffmpeg:
            del document["ffmpeg"]
    elif role == "library.mood.batch.measure":
        settings = document.get("_mood_settings")
        if isinstance(settings, dict) and settings.get("model") == model:
            del settings["model"]
    elif role == "mood-tag-preview":
        policies = document.get("policies")
        if isinstance(policies, list) and policies and policies[0] == model:
            policies.pop(0)
    elif role == "mood-tag-batch-preview" and isinstance(document.get("items"), list):
        for item in document["items"]:
            if isinstance(item, dict):
                _audio_history(item.get("payload"), "mood-tag-preview", model, ffmpeg)


def _row_texts(
    row: Iterable[object],
    decode: Callable[[Any], str],
    is_compressed: Callable[[Any], bool],
    *,
    audio: tuple[int, str] | None,
    model: str,
    ffmpeg: str | None,
    jriver_payload: int | None = None,
    preview: bool = False,
) -> Iterator[str]:
    for column, value in enumerate(row):
        text = decode(value) if isinstance(value, bytes) and is_compressed(value) else value
        if not isinstance(text, str):
            continue
        if text[:1] in "[{":
            with contextlib.suppress(ValueError):
                # The made-up JRiver's and Plex's own names are kept with their history.
                document = json.loads(text)
                if column == jriver_payload:
                    yield from _jriver_texts(document, preview_path=() if preview else None)
                else:
                    if audio and column == audio[0]:
                        _audio_history(document, audio[1], model, ffmpeg)
                    yield from (item for key, item in texts(document) if key not in _SERVER_SIDE)
                continue
        yield text


def _jriver_texts(
    value: Any,
    key: str = "",
    *,
    remote: bool = False,
    preview_path: tuple[str | None, ...] | None = None,
) -> Iterator[str]:
    """Exclude only JRiver's server fields in its own journal. Never grant file access."""
    if isinstance(value, dict):
        point = value.get("action") == "point" and value.get("field") == "Filename"
        playlist = preview_path == ("details", "lines", None) and value.get("action") == "playlist"
        for name, item in value.items():
            if name in _SERVER_SIDE:
                continue
            if playlist and name in {"paths", "targets"} and isinstance(item, dict):
                # Entry key -> [server filename, separator], for verification and Undo.
                for entry, pair in item.items():
                    if (
                        re.fullmatch(r"[1-9][0-9]*", entry)
                        and isinstance(pair, list)
                        and len(pair) == 2
                        and isinstance(pair[0], str)
                        and pair[1] == "\\"
                    ):
                        yield from _jriver_texts(pair[0], remote=True)
                    else:
                        yield from _jriver_texts(pair)
                continue
            server_field = (
                name in {"server_path", "old_server_path"}
                or (name == "source_path" and value.get("action") == "carry")
                or (name == "Filename" and key in {"values", "after", "now", "source_now"})
                or (point and name in {"now", "new"})
            )
            path = (*preview_path, name) if preview_path is not None else None
            yield from _jriver_texts(item, name, remote=server_field, preview_path=path)
    elif isinstance(value, list):
        for element in value:
            path = (*preview_path, None) if preview_path is not None else None
            yield from _jriver_texts(element, key, preview_path=path)
    elif isinstance(value, str):
        prefix = "M:\\Music\\"
        if (
            remote
            and value.startswith(prefix)
            and all(
                part
                and not part.endswith((" ", "."))
                and not re.search(r'[<>:"/|?*\x00-\x1f]', part)
                and not re.match(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9]) *(?:\.|$)", part)
                for part in value[len(prefix) :].split("\\")
            )
        ):
            return
        yield value


def announced(event: str, *details: object) -> Callable[[], object]:
    """What Python announces before a step, without the step."""

    return lambda: sys.audit(event, *details)


to_real_server: Final = announced("socket.connect", None, ("127.0.0.1", REAL_SERVER_PORT))


def _connect(host: str, port: int) -> None:
    with socket.create_connection((host, port), timeout=5):
        pass


def _web(address: str) -> None:
    try:
        urllib.request.urlopen(address, timeout=5)
    except OSError as problem:
        # urllib wraps what the walls said.
        reason = getattr(problem, "reason", problem)
        raise reason if isinstance(reason, Exception) else problem from None


def report(lines: Iterable[Line]) -> str:
    rows = list(lines)
    held = sum(line.holds for line in rows)
    end = (
        f"All {held} hold. The trial may start."
        if rows and held == len(rows)
        else f"{len(rows) - held} of {len(rows)} do not hold. The trial does not start."
    )
    return "\n".join([*(str(line) for line in rows), end]) + "\n"
