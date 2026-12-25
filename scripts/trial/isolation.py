"""Keep the trial copy away from the real BeatNeat. Standard library only.

The trial copy is BeatNeat's own window over a made-up library, tried on the computer where the
real BeatNeat runs. This module is loaded by ``child/sitecustomize.py`` before any other code of
the process, so the window, its worker processes and the made-up servers all have the same walls:

* **Folders.** ``LOCALAPPDATA``, ``APPDATA``, ``USERPROFILE``, ``TEMP`` and platformdirs' own
  lookup point into the trial's data folder. (``LOCALAPPDATA`` alone is not enough: on Windows
  platformdirs asks the shell.)
* **Files.** Writing works only inside the data folder. Reading works only there and where the
  program itself lives. Network drives, shares and the real BeatNeat folders are refused, also
  when the program calls Windows directly instead of using Python's file functions.
* **Network.** Connections go to the made-up servers of this trial and to listeners of this
  process, never to another port or computer.
* **Programs, registry and saved keys.** Only ffmpeg, ffprobe, fpcalc and the trial's own helpers
  start. Nothing is written to the registry, Windows Credential Manager is never asked, and what
  goes to the Recycle Bin stays in the data folder.

``low_rights.py`` adds a second wall that Windows itself holds: the trial runs with low rights, so
Windows refuses its writes everywhere except in the data folder.

Whatever is refused is written to ``logs/refused.txt`` in the data folder.
"""

from __future__ import annotations

import contextlib
import json
import ntpath
import os
import socket
import sys
import threading
import weakref
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Final

ENV_DATA: Final = "BEATNEAT_TRIAL_DATA"
ENV_CODE: Final = "BEATNEAT_TRIAL_CODE"
ENV_PORTS: Final = "BEATNEAT_TRIAL_PORTS"
ENV_REAL: Final = "BEATNEAT_TRIAL_KEEP_OUT"
REAL_SERVER_PORT: Final = 8765
KIT: Final = Path(__file__).resolve().parent
CHILD_START: Final = KIT / "child"
KEYRING: Final = "scripts.trial.demo_keys.DemoKeyring"
TOOLS: Final = ("ffmpeg", "ffprobe", "fpcalc")
_AUTHOR: Final = "DanTheRealMan"
# The only variables a trial process gets from the computer's own environment: what Windows and
# Qt need. Keys, tokens, proxies and folders of the real BeatNeat stay behind.
_KEPT: Final = frozenset(
    {
        "COMSPEC",
        "LANG",
        "NUMBER_OF_PROCESSORS",
        "OS",
        "PATH",
        "PATHEXT",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "TZ",
        "USERNAME",
        "WINDIR",
    }
)
_KEPT_STARTS: Final = ("LC_", "PROCESSOR_", "QT_")
_WRITE_FLAGS: Final = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_REGISTRY_WRITE: Final = 0x0002 | 0x0004 | 0x0020 | 0x40000000 | 0x10000000


class TrialRefused(PermissionError):
    """The trial's walls refused a step. Callers see an ordinary "access denied"."""


def _data_folders(data: Path) -> dict[str, Path]:
    home = data / "home"
    return {
        "local": data / "local",
        "roaming": data / "roaming",
        "programdata": data / "programdata",
        "home": home,
        "temp": data / "temp",
        "logs": data / "logs",
        "compiled": data / "compiled",
        "documents": home / "Documents",
        "music": home / "Music",
        "pictures": home / "Pictures",
        "videos": home / "Videos",
        "downloads": home / "Downloads",
        "desktop": home / "Desktop",
    }


def known_folder(identifier: int) -> str:
    """A folder as Windows itself names it, whatever this process's environment says."""

    import ctypes

    buffer = ctypes.create_unicode_buffer(1024)
    shell = ctypes.WinDLL("shell32")
    if shell.SHGetFolderPathW(None, identifier | 0x4000, None, 0, buffer) != 0:
        return ""
    return buffer.value


def real_folders() -> tuple[str, ...]:
    """The real BeatNeat's folders. Only their names are used: they are never opened.

    The start names them while the environment is still the computer's own: in a process of the
    trial, Windows may answer with the trial's folders."""

    if told := os.environ.get(ENV_REAL):
        return tuple(told.split(os.pathsep))
    if sys.platform != "win32":
        return ()
    local, roaming, common = (known_folder(number) for number in (28, 26, 35))
    folders = [ntpath.join(base, _AUTHOR) for base in (local, roaming, common) if base]
    if local:
        folders += [
            ntpath.join(local, "Programs", "beatneat-app"),
            ntpath.join(local, "Programs", "mp3-cleaner-app"),
            ntpath.join(local, "Programs", "BeatNeat"),
        ]
    if roaming:
        # Where Windows keeps start-menu and autostart entries, and where AI apps keep settings.
        folders += [ntpath.join(roaming, "Microsoft", "Windows"), ntpath.join(roaming, "Claude")]
    return tuple(folders)


def is_real(folder: Path) -> bool:
    """Whether a folder lies in the real BeatNeat's, or holds one of them."""

    name = _plain(folder) or ""
    reals = [_plain(real) or "" for real in real_folders()]
    return any(inside(name, (real,)) or inside(real, (name,)) for real in reals)


def _plain(path: object) -> str | None:
    """An absolute, normalized, lower-case path, or None for something that is no file name."""

    if isinstance(path, int) or path is None:
        return None
    try:
        text = os.fsdecode(path)  # type: ignore[arg-type]
    except TypeError:
        return None
    if not text:
        return None
    text = text.replace("/", "\\") if os.name == "nt" else text
    folded = text.casefold()
    if folded.startswith("\\\\?\\unc\\"):
        text = "\\\\" + text[8:]
    elif folded.startswith("\\\\?\\") or folded.startswith("\\??\\"):
        text = text[4:]
    return os.path.normcase(_REAL_ABSPATH(text))


_REAL_ABSPATH = os.path.abspath


def inside(path: str, roots: Iterable[str]) -> bool:
    return any(path == root or path.startswith(root.rstrip("\\/") + os.sep) for root in roots)


class Walls:
    """The rules of one trial process, and what they refused."""

    def __init__(self, data: Path, code: Path, *, ports: Iterable[int] = ()) -> None:
        self.data = data
        self.code = code
        self.ports = {int(port) for port in ports} - {REAL_SERVER_PORT}
        self.refused: list[str] = []
        self._listeners: weakref.WeakSet[socket.socket] = weakref.WeakSet()
        self._local = threading.local()
        self._written: set[str] = set()
        self._log = data / "logs" / "refused.txt"
        self.write_roots = (self._name(data),)
        self.real = tuple(self._name(folder) for folder in real_folders())
        self.tools = _tool_files()
        base = getattr(sys, "_base_executable", sys.executable)
        self.pythons = {
            self._name(Path(folder) / f"{name}{Path(sys.executable).suffix}")
            for folder in (Path(sys.executable).parent, Path(base).parent)
            for name in ("python", "pythonw", "python3")
        }
        system = os.environ.get("SYSTEMROOT", r"C:\Windows") if os.name == "nt" else "/usr"
        readable = [
            data,
            code,
            KIT.parents[1],
            sys.prefix,
            sys.base_prefix,
            sys.exec_prefix,
            Path(sys.executable).parent,
            system,
            *(Path(tool).parent for tool in self.tools),
        ]
        self.read_roots = tuple(dict.fromkeys(self._name(folder) for folder in readable))
        self._drives = {ntpath.splitdrive(root)[0] for root in self.read_roots}

    @staticmethod
    def _name(path: object) -> str:
        name = _plain(path)
        assert name is not None
        return name

    # -- answers -----------------------------------------------------------------------------

    def refuse(self, what: str, detail: object) -> TrialRefused:
        text = f"{what}: {str(detail)[:300]}"
        self.refused.append(text)
        if text not in self._written and len(self._written) < 2000:
            self._written.add(text)
            self._local.quiet = True
            try:
                with contextlib.suppress(OSError), self._log.open("a", encoding="utf-8") as log:
                    log.write(text + "\n")
            finally:
                self._local.quiet = False
        return TrialRefused(13, "The trial copy keeps to its own folder and servers", str(detail))

    def may_write(self, path: object) -> bool:
        name = _plain(path)
        if name is None or _device(name):
            return True
        return inside(name, self.write_roots)

    def may_read(self, path: object) -> bool:
        name = _plain(path)
        if name is None or _device(name):
            return True
        return inside(name, self.read_roots) and not inside(name, self.real)

    def may_look(self, path: object) -> bool:
        """Whether a file's existence, size and time may be asked for (no content)."""

        name = _plain(path)
        if name is None or _device(name):
            return True
        if name.startswith("\\\\") or inside(name, self.real):
            return False
        return ntpath.splitdrive(name)[0] in self._drives or os.name != "nt"

    def check_write(self, path: object) -> None:
        if not self.may_write(path):
            raise self.refuse("write", path)

    def check_read(self, path: object) -> None:
        if not self.may_read(path):
            raise self.refuse("read", path)

    # -- network -----------------------------------------------------------------------------

    def _own_listener(self, port: int) -> bool:
        for listener in list(self._listeners):
            with contextlib.suppress(OSError, ValueError):
                name = listener.getsockname()
                if isinstance(name, tuple) and name[1] == port:
                    return True
        return False

    def check_address(self, address: object, *, listening: bool = False) -> None:
        if not isinstance(address, tuple) or len(address) < 2:
            raise self.refuse("network", address)
        host, port = str(address[0]), int(address[1])
        local = host in ("127.0.0.1", "::1", "localhost") and port != REAL_SERVER_PORT
        if local and (listening or port in self.ports or self._own_listener(port)):
            return
        raise self.refuse("listen" if listening else "network", f"{host}:{port}")

    # -- programs ----------------------------------------------------------------------------

    def check_program(self, arguments: object, program: object = None) -> None:
        words = _words(arguments)
        first = os.fsdecode(program) if program else words[0] if words else ""  # type: ignore[arg-type]
        name = ntpath.splitext(ntpath.basename(first))[0].casefold()
        bare = ntpath.basename(first) == first
        if name in TOOLS:
            allowed = bare or _plain(first) in self.tools
        else:
            allowed = _plain(first) in self.pythons and self._own_helper(words[1:])
        # Everything a program is given to read or write lies where the trial may read.
        paths = [word for word in words[1:] if ntpath.isabs(word) and len(word) > 3]
        if not allowed or not all(self.may_read(path) for path in paths):
            raise self.refuse("program", " ".join(words) or first)

    @staticmethod
    def _own_helper(rest: list[str]) -> bool:
        """The worker processes, the recovery-folder count and the made-up servers."""

        if "--multiprocessing-fork" in rest:
            return True
        if rest[:3] == ["-m", "beatneat", "recovery-walk-worker"]:
            return True
        return bool(rest) and _plain(rest[0]) == _plain(KIT / "servers.py")

    # -- Python's audit events ---------------------------------------------------------------

    def hook(self, event: str, args: tuple[Any, ...]) -> None:
        check = _EVENTS.get(event)
        if check is None or getattr(self._local, "quiet", False):
            return
        self._local.quiet = True
        try:
            check(self, args)
        finally:
            self._local.quiet = False


def _device(name: str) -> bool:
    if name.startswith("\\\\.\\"):
        return name.startswith("\\\\.\\pipe\\") or name == "\\\\.\\nul"
    return name in ("nul", "/dev/null") or ntpath.basename(name) == "nul"


def _words(arguments: object) -> list[str]:
    if arguments is None:
        return []
    if isinstance(arguments, (str, bytes, os.PathLike)):
        text = os.fsdecode(arguments)
        if os.name != "nt":
            return text.split()
        import ctypes

        count = ctypes.c_int()
        split = ctypes.WinDLL("shell32").CommandLineToArgvW
        split.restype = ctypes.POINTER(ctypes.c_wchar_p)
        split.argtypes = (ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int))
        words = split(text, ctypes.byref(count))
        return [str(words[index]) for index in range(count.value)] if words else [text]
    return [os.fsdecode(word) for word in arguments]  # type: ignore[attr-defined]


def _tool_files() -> tuple[str, ...]:
    """ffmpeg, ffprobe and fpcalc: where PATH names them and where a link leads."""

    import shutil

    found: list[str] = []
    for tool in TOOLS:
        path = shutil.which(tool)
        if path is None:
            continue
        for name in (path, os.path.realpath(path)):
            plain = _plain(name)
            if plain and plain not in found:
                found.append(plain)
    return tuple(found)


def _on_open(walls: Walls, args: tuple[Any, ...]) -> None:
    path, mode, flags = args[0], args[1], args[2]
    writes = isinstance(mode, str) and any(letter in mode for letter in "wax+")
    if writes or (isinstance(flags, int) and flags & _WRITE_FLAGS):
        walls.check_write(path)
    else:
        walls.check_read(path)


def _on_native_open(walls: Walls, args: tuple[Any, ...]) -> None:
    if args[1] & 0x40000000 or args[1] & 0x10000000:
        walls.check_write(args[0])
    else:
        walls.check_read(args[0])


def _on_registry_open(walls: Walls, args: tuple[Any, ...]) -> None:
    if isinstance(args[2], int) and args[2] & _REGISTRY_WRITE:
        raise walls.refuse("registry", args[1])


def _on_refused(what: str) -> Callable[[Walls, tuple[Any, ...]], None]:
    def refuse(walls: Walls, args: tuple[Any, ...]) -> None:
        raise walls.refuse(what, args[1] if len(args) > 1 and args[1] else args[0] if args else "")

    return refuse


def _on_bind(walls: Walls, args: tuple[Any, ...]) -> None:
    walls.check_address(args[1], listening=True)
    walls._listeners.add(args[0])


def _on_lookup(walls: Walls, args: tuple[Any, ...]) -> None:
    host = os.fsdecode(args[0]) if isinstance(args[0], (str, bytes)) else args[0]
    if host not in (None, "", "127.0.0.1", "::1", "localhost"):
        raise walls.refuse("network name", host)


def _on_sqlite(walls: Walls, args: tuple[Any, ...]) -> None:
    check_database(walls, args[0])


def check_database(walls: Walls, name: object) -> None:
    text = os.fsdecode(name) if isinstance(name, (str, bytes, os.PathLike)) else ""
    if text in ("", ":memory:"):
        return
    if text.startswith("file:"):
        from urllib.parse import unquote, urlsplit
        from urllib.request import url2pathname

        address = urlsplit(text)
        if address.path in ("", ":memory:") or "mode=memory" in address.query:
            return
        text = url2pathname(address.path) if address.path.startswith("/") else unquote(address.path)
        if address.netloc:
            text = f"\\\\{address.netloc}{text}"
    walls.check_write(text)


def _on_child(walls: Walls, args: tuple[Any, ...]) -> None:
    walls.check_program(args[1], args[0])


def _on_startfile(walls: Walls, args: tuple[Any, ...]) -> None:
    name = _plain(args[0])
    if name is None or not inside(name, walls.write_roots):
        raise walls.refuse("open with Windows", args[0])


def _one(index: int = 0) -> Callable[[Walls, tuple[Any, ...]], None]:
    return lambda walls, args: walls.check_write(args[index])


def _two(walls: Walls, args: tuple[Any, ...]) -> None:
    walls.check_write(args[0])
    walls.check_write(args[1])


def _copy(walls: Walls, args: tuple[Any, ...]) -> None:
    walls.check_read(args[0])
    walls.check_write(args[1])


_EVENTS: Final[dict[str, Callable[[Walls, tuple[Any, ...]], None]]] = {
    "open": _on_open,
    "_winapi.CreateFile": _on_native_open,
    "_winapi.CopyFile2": _copy,
    "shutil.copyfile": _copy,
    "_winapi.CreateJunction": _two,
    "os.link": _two,
    "os.symlink": _two,
    "os.rename": _two,
    "os.mkdir": _one(),
    "os.rmdir": _one(),
    "os.remove": _one(),
    "os.truncate": _one(),
    "os.utime": _one(),
    "os.chmod": _one(),
    "os.listdir": lambda walls, args: walls.check_read(args[0]),
    "os.scandir": lambda walls, args: walls.check_read(args[0]),
    "os.chdir": lambda walls, args: walls.check_read(args[0]),
    "sqlite3.connect": _on_sqlite,
    "socket.connect": lambda walls, args: walls.check_address(args[1]),
    "socket.sendto": lambda walls, args: walls.check_address(args[1]),
    "socket.sendmsg": lambda walls, args: walls.check_address(args[1]),
    "socket.bind": _on_bind,
    "socket.getaddrinfo": _on_lookup,
    "socket.gethostbyname": _on_lookup,
    "socket.gethostbyaddr": _on_lookup,
    "subprocess.Popen": _on_child,
    "os.startfile": _on_startfile,
    "os.startfile/2": _on_startfile,
    "os.system": _on_refused("command"),
    "os.exec": _on_refused("program"),
    "os.spawn": _on_refused("program"),
    "webbrowser.open": _on_refused("web page"),
    "winreg.OpenKey": _on_registry_open,
    "winreg.CreateKey": _on_refused("registry"),
    "winreg.SetValue": _on_refused("registry"),
    "winreg.DeleteKey": _on_refused("registry"),
    "winreg.DeleteValue": _on_refused("registry"),
    "winreg.LoadKey": _on_refused("registry"),
    "winreg.SaveKey": _on_refused("registry"),
}

# Windows functions the program calls itself, past Python's audit events: the positions of the
# paths they read, and of the paths they change.
_NATIVE: Final[dict[str, tuple[tuple[int, ...], tuple[int, ...]]]] = {
    "CopyFileW": ((0,), (1,)),
    "CopyFileExW": ((0,), (1,)),
    "MoveFileW": ((), (0, 1)),
    "MoveFileExW": ((), (0, 1)),
    "MoveFileWithProgressW": ((), (0, 1)),
    "ReplaceFileW": ((), (0, 1, 2)),
    "DeleteFileW": ((), (0,)),
    "CreateHardLinkW": ((), (0, 1)),
    "CreateSymbolicLinkW": ((), (0, 1)),
    "CreateDirectoryW": ((), (0,)),
    "RemoveDirectoryW": ((), (0,)),
    "SetFileAttributesW": ((), (0,)),
    "GetFileInformationByName": ((0,), ()),
    "GetFileAttributesW": ((0,), ()),
    "GetFileAttributesExW": ((0,), ()),
    "FindFirstFileW": ((0,), ()),
    "FindFirstFileExW": ((0,), ()),
    "FindFirstStreamW": ((0,), ()),
}
# Functions no trial process needs: saved keys, the registry, other programs and the recycle bin.
_NEVER: Final = frozenset(
    {
        "CredReadW",
        "CredWriteW",
        "CredDeleteW",
        "CredEnumerateW",
        "RegCreateKeyExW",
        "RegSetValueExW",
        "RegDeleteValueW",
        "RegDeleteKeyW",
        "CreateProcessW",
        "CreateProcessAsUserW",
        "ShellExecuteW",
        "ShellExecuteExW",
        "SHFileOperationW",
        "SHChangeNotify",
        "URLDownloadToFileW",
        "WinHttpOpen",
        "InternetOpenW",
    }
)


def _guard_native_calls(walls: Walls) -> None:
    """``ctypes.WinDLL`` hands out functions that check the paths they are given."""

    import ctypes

    original = ctypes.WinDLL

    class GuardedWinDLL(original):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            plain = self._FuncPtr

            class Checked(plain):  # type: ignore[misc, valid-type]
                _flags_ = plain._flags_
                _restype_ = plain._restype_
                trial_name = ""

                def __call__(self, *args: Any) -> Any:
                    _check_native(walls, self.trial_name, args)
                    return super().__call__(*args)

            self._checked = Checked

        def __getitem__(self, name: str | int) -> Any:
            if name in _NEVER:
                raise walls.refuse("Windows function", name)
            if name == "CreateFileW" or name in _NATIVE:
                function = self._checked((name, self))
                function.__name__ = name
                function.trial_name = name
                return function
            return super().__getitem__(name)

    ctypes.WinDLL = GuardedWinDLL  # type: ignore[misc]
    ctypes.windll = ctypes.LibraryLoader(GuardedWinDLL)


def _check_native(walls: Walls, name: str, args: tuple[Any, ...]) -> None:
    if name == "CreateFileW":
        access = getattr(args[1], "value", args[1])
        disposition = getattr(args[4], "value", args[4])
        changes = int(access) & (0x40000000 | 0x10000000 | 0x00010000 | 0x0002 | 0x0004 | 0x0100)
        if changes or int(disposition) not in (3,):
            walls.check_write(_text(args[0]))
        elif not walls.may_read(_text(args[0])) and not (
            int(access) in (0, 0x80, 0x100000, 0x100080) and walls.may_look(_text(args[0]))
        ):
            raise walls.refuse("read", _text(args[0]))
        return
    reads, writes = _NATIVE[name]
    for index in reads:
        if not walls.may_look(_text(args[index])):
            raise walls.refuse("read", _text(args[index]))
    for index in writes:
        if index < len(args) and _text(args[index]):
            walls.check_write(_text(args[index]))


def _text(value: Any) -> Any:
    return getattr(value, "value", value)


def _guard_lookups(walls: Walls) -> None:
    """Existence, size and time questions raise no audit event: they are asked here."""

    def looked(function: Callable[..., Any], answer: object) -> Callable[..., Any]:
        def ask(path: Any, *args: Any, **kwargs: Any) -> Any:
            if not walls.may_look(path):
                walls.refuse("look", path)
                if answer is None:
                    raise FileNotFoundError(2, "Not part of the trial copy", str(path), 2)
                return answer
            return function(path, *args, **kwargs)

        ask.__name__ = getattr(function, "__name__", "ask")
        ask.__wrapped__ = function  # type: ignore[attr-defined]
        for supported in (
            os.supports_follow_symlinks,
            os.supports_dir_fd,
            os.supports_fd,
            os.supports_effective_ids,
        ):
            if function in supported:
                supported.add(ask)
        return ask

    import shutil

    os.stat = looked(os.stat, None)
    os.lstat = looked(os.lstat, None)
    os.access = looked(os.access, False)
    shutil.disk_usage = looked(shutil.disk_usage, None)
    for name in ("exists", "lexists", "isfile", "isdir", "islink", "isjunction", "ismount"):
        if hasattr(os.path, name):
            setattr(os.path, name, looked(getattr(os.path, name), False))
    if hasattr(ntpath, "_getfinalpathname"):  # what resolves links, for every file of a path
        ntpath._getfinalpathname = looked(ntpath._getfinalpathname, None)


def _guard_programs(walls: Walls) -> None:
    """Worker processes start without ``subprocess``: their command is checked here."""

    if sys.platform != "win32":
        return
    import _winapi

    start = _winapi.CreateProcess

    def create(program: Any, command: Any, *args: Any) -> Any:
        walls.check_program(command, program)
        return start(program, command, *args)

    _winapi.CreateProcess = create  # type: ignore[assignment]


def _guard_libraries(walls: Walls) -> None:
    """The bundled SQLite raises no audit event for the database it opens."""

    with contextlib.suppress(ImportError):
        import pysqlite3
        from pysqlite3 import dbapi2

        connect = dbapi2.connect

        def checked(database: Any, *args: Any, **kwargs: Any) -> Any:
            check_database(walls, database)
            return connect(database, *args, **kwargs)

        dbapi2.connect = checked
        pysqlite3.connect = checked


def _redirect(data: Path, folders: dict[str, Path]) -> None:
    os.environ.update(
        LOCALAPPDATA=str(folders["local"]),
        APPDATA=str(folders["roaming"]),
        PROGRAMDATA=str(folders["programdata"]),
        ALLUSERSPROFILE=str(folders["programdata"]),
        USERPROFILE=str(folders["home"]),
        HOME=str(folders["home"]),
        TEMP=str(folders["temp"]),
        TMP=str(folders["temp"]),
        TMPDIR=str(folders["temp"]),
        XDG_DATA_HOME=str(folders["local"]),
        XDG_CONFIG_HOME=str(folders["roaming"]),
        XDG_CACHE_HOME=str(folders["local"]),
        XDG_STATE_HOME=str(folders["local"]),
        PYTHONPYCACHEPREFIX=str(folders["compiled"]),
        PYTHONNOUSERSITE="1",
        PYTHON_KEYRING_BACKEND=KEYRING,
    )
    drive, tail = os.path.splitdrive(str(folders["home"]))
    os.environ.update(HOMEDRIVE=drive, HOMEPATH=tail)
    for name, folder in _windows_names(folders).items():
        os.environ[f"WIN_PD_OVERRIDE_{name.removeprefix('CSIDL_')}"] = str(folder)
    sys.pycache_prefix = str(folders["compiled"])


def _windows_names(folders: dict[str, Path]) -> dict[str, Path]:
    return {
        "CSIDL_LOCAL_APPDATA": folders["local"],
        "CSIDL_APPDATA": folders["roaming"],
        "CSIDL_COMMON_APPDATA": folders["programdata"],
        "CSIDL_PERSONAL": folders["documents"],
        "CSIDL_MYMUSIC": folders["music"],
        "CSIDL_MYPICTURES": folders["pictures"],
        "CSIDL_MYVIDEO": folders["videos"],
        "CSIDL_DOWNLOADS": folders["downloads"],
        "CSIDL_DESKTOPDIRECTORY": folders["desktop"],
    }


def _replace_folder_lookup(folders: dict[str, Path]) -> None:
    if sys.platform != "win32":
        return
    import platformdirs.windows

    names = {name: str(folder) for name, folder in _windows_names(folders).items()}

    def trial_folder(name: str) -> str:
        if name in names:
            return names[name]
        raise TrialRefused(13, "The trial copy has no such folder", name)

    platformdirs.windows.get_win_folder = trial_folder


def _replace_recycle_bin(data: Path) -> None:
    """What BeatNeat puts in the Recycle Bin goes to ``recycled`` in the trial's data folder."""

    import types

    folder = data / "recycled"

    def send2trash(paths: Any) -> None:
        import shutil
        import uuid

        for path in paths if isinstance(paths, (list, tuple)) else (paths,):
            name = Path(os.fsdecode(path))
            place = folder / uuid.uuid4().hex
            place.mkdir(parents=True)
            shutil.move(name, place / name.name)

    module = types.ModuleType("send2trash")
    module.send2trash = send2trash  # type: ignore[attr-defined]
    module.TrashPermissionError = PermissionError  # type: ignore[attr-defined]
    sys.modules["send2trash"] = module


def trial_environment(
    data: Path, code: Path, *, ports: Iterable[int] = (), base: dict[str, str] | None = None
) -> dict[str, str]:
    """The environment a trial process starts with; ``child/sitecustomize.py`` does the rest."""

    source = dict(os.environ if base is None else base)
    kept = {
        name: value
        for name, value in source.items()
        if name.upper() in _KEPT or name.upper().startswith(_KEPT_STARTS)
    }
    kept.update(
        {
            ENV_DATA: str(data),
            ENV_CODE: str(code),
            ENV_PORTS: ",".join(str(port) for port in ports),
            ENV_REAL: os.pathsep.join(real_folders()),
            "PYTHONPATH": os.pathsep.join((str(CHILD_START), str(KIT.parents[1]))),
            "PYTHONPYCACHEPREFIX": str(_data_folders(data)["compiled"]),
            "PYTHONNOUSERSITE": "1",
            "PYTHONUTF8": "1",
            "PYTHON_KEYRING_BACKEND": KEYRING,
        }
    )
    return kept


_ACTIVE: Walls | None = None


def active() -> Walls:
    """The walls of this process. An error where there are none."""

    if _ACTIVE is None:
        raise RuntimeError("This process has no trial walls.")
    return _ACTIVE


def enter() -> Walls:
    """Put the walls up, once per process, for the data folder the environment names."""

    global _ACTIVE
    if _ACTIVE is not None:
        return _ACTIVE
    data = Path(os.environ[ENV_DATA])
    code = Path(os.environ[ENV_CODE])
    if not data.is_absolute() or data == Path(data.anchor) or not data.is_dir():
        raise RuntimeError("The trial needs its own data folder.")
    folders = _data_folders(data)
    if is_real(data):
        raise RuntimeError("The trial's data folder can't be a real BeatNeat folder.")
    for folder in folders.values():
        folder.mkdir(parents=True, exist_ok=True)
    ports = [int(port) for port in os.environ.get(ENV_PORTS, "").split(",") if port]
    walls = Walls(data, code, ports=ports)
    _redirect(data, folders)
    _replace_folder_lookup(folders)
    _guard_native_calls(walls)
    _guard_lookups(walls)
    _guard_programs(walls)
    _guard_libraries(walls)
    _replace_recycle_bin(data)
    sys.addaudithook(walls.hook)
    _ACTIVE = walls
    return walls


def allow_ports(ports: Iterable[int]) -> None:
    """The made-up servers answered: this process and its helpers may connect to them."""

    walls = active()
    walls.ports |= {int(port) for port in ports} - {REAL_SERVER_PORT}
    os.environ[ENV_PORTS] = ",".join(str(port) for port in sorted(walls.ports))


def read_configuration(folder: Path) -> dict[str, Any]:
    """``trial.json`` beside the start file: which program and which data the trial uses."""

    with (folder / "trial.json").open(encoding="utf-8") as stream:
        document = json.load(stream)
    if not isinstance(document, dict):
        raise ValueError("trial.json is damaged. Run the setup again.")
    return document
