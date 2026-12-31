"""Explicit permission for one local MusicBrainz copy. No library or discovery scan."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import subprocess  # nosec B404 # fixed local executables and argument vectors only
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from beatneat.installer.native_receipt import plain_file

if TYPE_CHECKING:
    from beatneat.providers.http import HttpRequest, HttpResponse

type Mode = Literal["address", "wsl", "compose"]
type Action = Literal["start", "stop"]
type Tool = Literal["docker", "wsl"]
type Helper = Callable[[Tool, tuple[str, ...], int], str]

_CHANGED = "This MusicBrainz copy changed. Review permission again."
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,119}")
_ENGINE = (
    "npipe:////./pipe/docker_engine" if sys.platform == "win32" else "unix:///var/run/docker.sock"
)


@dataclass(frozen=True, slots=True)
class Target:
    url: str
    mode: Mode = "address"
    name: str = ""
    services: tuple[str, ...] = ()
    file: str = ""

    def __post_init__(self) -> None:
        if not re.fullmatch(
            r"https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::[1-9][0-9]{0,4})?", self.url
        ):
            raise ValueError("Use the local MusicBrainz address, such as http://localhost:5000.")
        if not 1 <= (urlsplit(self.url).port or 80) <= 65535:
            raise ValueError("Check the MusicBrainz port.")
        if self.mode == "address" and not (self.name or self.services or self.file):
            return
        if (
            not _NAME.fullmatch(self.name)
            or not self.services
            or len(self.services) > 12
            or any(not _NAME.fullmatch(s) for s in self.services)
            or len(set(self.services)) != len(self.services)
        ):
            raise ValueError("Check the distribution or project and service names.")
        if (
            self.mode == "wsl"
            and len(self.services) == 1
            and not self.file
            and self.services[0].endswith(".service")
        ):
            return
        if self.mode == "compose" and re.fullmatch(r"[a-z0-9][a-z0-9_-]*", self.name):
            path = Path(self.file)
            if (
                path.is_absolute()
                and not self.file.startswith(("\\\\", "//"))
                and ".." not in path.parts
            ):
                return
        raise ValueError("Select one WSL .service unit or a local Compose file and its services.")


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Binding:
    identity: str
    containers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Saved:
    target: Target | None = None
    permission: str = ""

    @property
    def allowed(self) -> bool:
        return bool(self.permission and self.target and self.target.mode != "address")


@dataclass(frozen=True, slots=True)
class Store:
    path: Path
    account: str

    def _check(self) -> None:
        if any(p.is_junction() or p.is_symlink() for p in (self.path, *self.path.parents)):
            raise OSError("The status settings folder is redirected.")

    def read(self) -> Saved:
        self._check()
        try:
            raw = json.loads(plain_file(self.path, 16384))
        except FileNotFoundError:
            return Saved()
        try:
            data = raw["target"]
            data["services"] = tuple(data["services"])
            target = Target(**data)
            permission = raw["permission"]
            if raw["account"] != _digest(self.account):
                return Saved(target)
            if not isinstance(permission, str) or (
                permission and not re.fullmatch("[a-f0-9]{64}", permission)
            ):
                raise ValueError(_CHANGED)
            return Saved(target, permission)
        except (TypeError, KeyError, AttributeError) as exc:
            raise ValueError(_CHANGED) from exc

    def signature(self, target: Target, binding: Binding) -> str:
        return _digest((self.account, asdict(target), asdict(binding)))

    def save(self, target: Target, binding: Binding | None = None) -> None:
        self._check()
        grant = self.signature(target, binding) if binding and target.mode != "address" else ""
        body = json.dumps(
            dict(target=asdict(target), account=_digest(self.account), permission=grant)
        ).encode()
        if len(body) > 16384:
            raise ValueError("The mirror settings are too long.")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        other = self.path.with_name(f".{uuid4().hex}.tmp")
        handle = os.open(other, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600)
        try:
            with os.fdopen(handle, "wb") as output:
                output.write(body)
                output.flush()
                os.fsync(output.fileno())
            self._check()
            os.replace(other, self.path)
        finally:
            other.unlink(missing_ok=True)

    def forget(self) -> None:
        if target := self.read().target:
            self.save(target)

    def clear(self) -> None:
        self._check()
        self.path.unlink(missing_ok=True)


def user_store() -> Store:
    from beatneat.application.local_peer import this_process

    home = Path.home()
    return Store(home / ".beatneat" / "status" / "musicbrainz.json", this_process().account)


def _distribution(name: str) -> str:
    """Read the local registration only on explicit review and control. Never wake WSL to poll."""
    if sys.platform != "win32":
        raise OSError("WSL is available on Windows.")
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Lxss"
    ) as key:
        for index in range(min(256, winreg.QueryInfoKey(key)[0])):
            entry = winreg.EnumKey(key, index)
            with winreg.OpenKey(key, entry) as distro:
                if winreg.QueryValueEx(distro, "DistributionName")[0] == name:
                    return entry
    raise ValueError(_CHANGED)


def _program(tool: Tool) -> Path:
    if sys.platform == "win32":
        folder = ctypes.create_unicode_buffer(32768)
        if tool == "wsl":
            n = ctypes.WinDLL("kernel32").GetSystemDirectoryW(folder, len(folder))
            if 0 < n < len(folder):
                return Path(folder.value) / "wsl.exe"
        elif not ctypes.WinDLL("shell32").SHGetFolderPathW(None, 38, None, 0, folder):
            return Path(folder.value) / "Docker" / "Docker" / "resources" / "bin" / "docker.exe"
    elif tool == "docker":
        return Path("/usr/bin/docker")
    raise OSError("No supported local service manager was found.")


def _call(tool: Tool, arguments: tuple[str, ...], timeout: int) -> str:
    program = _program(tool)
    if not program.is_absolute() or program.is_symlink() or not program.is_file():
        raise OSError("Check the local service manager installation.")
    env = {
        key: os.environ[key]
        for key in ("SystemRoot", "USERPROFILE", "HOME", "LANG")
        if key in os.environ
    }
    try:
        result = subprocess.run(  # nosec B603 # fixed executable, validated target, no shell
            [str(program), *arguments],
            env=env,
            cwd=program.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(
            "The local service manager did not answer. Check the copy before retrying."
        ) from exc
    if result.returncode or len(result.stdout) > 65536:
        raise OSError("Check the local MusicBrainz service and your permission to manage it.")
    return result.stdout.decode("utf-8").strip()


def _compose_digest(target: Target) -> str:
    path = Path(target.file)
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise ValueError(_CHANGED)
    return hashlib.sha256(plain_file(path, 1024 * 1024)).hexdigest()


class Adapter:
    def __init__(
        self, helper: Helper = _call, distribution: Callable[[str], str] = _distribution
    ) -> None:
        self.helper = helper
        self.distribution = distribution

    def _docker(self, *arguments: str) -> str:
        return self.helper("docker", (f"--host={_ENGINE}", *arguments), 15)

    def identify(self, target: Target) -> Binding:
        if target.mode == "wsl":
            identity = self.distribution(target.name)
            if not identity:
                raise ValueError(_CHANGED)
            return Binding(identity)
        if target.mode != "compose":
            raise PermissionError("An address alone can only be watched.")
        digest = _compose_digest(target)
        engine = self._docker("info", "--format", "{{.ID}}")
        if not engine:
            raise ValueError(_CHANGED)
        # Inspect only the project/service labels of existing containers. Do not ask
        # Compose to evaluate a user's project, environment or build instructions.
        lines = self._docker(
            "container",
            "ls",
            "--all",
            "--no-trunc",
            "--filter",
            f"label=com.docker.compose.project={target.name}",
            "--format",
            '{{.ID}}|{{.Label "com.docker.compose.service"}}|'
            '{{.Label "com.docker.compose.project.config_files"}}',
        )
        containers = {}
        for line in lines.splitlines():
            identifier, service, files = line.split("|", 2)
            if service not in target.services:
                continue
            if (
                service in containers
                or not re.fullmatch("[0-9a-f]{64}", identifier)
                or Path(files) != Path(target.file)
            ):
                raise ValueError(_CHANGED)
            containers[service] = identifier
        if set(containers) != set(target.services) or digest != _compose_digest(target):
            raise ValueError(_CHANGED)
        return Binding(
            _digest((_ENGINE, engine, digest)), tuple(containers[name] for name in target.services)
        )

    def control(self, store: Store, action: Action, *, expected: Saved | None = None) -> None:
        saved = store.read()
        target = saved.target
        if (
            not saved.allowed
            or not target
            or action not in ("start", "stop")
            or (expected is not None and expected != saved)
        ):
            raise PermissionError(_CHANGED)
        try:
            actual = self.identify(target)
        except (ValueError, FileNotFoundError) as exc:
            if store.read() == saved:
                store.forget()
            raise PermissionError(_CHANGED) from exc
        if store.read() != saved:
            raise PermissionError(_CHANGED)
        if store.signature(target, actual) != saved.permission:
            store.forget()
            raise PermissionError(_CHANGED)
        if target.mode == "wsl":
            self.helper(
                "wsl",
                (
                    "--distribution",
                    target.name,
                    "--exec",
                    "/usr/bin/systemctl",
                    action,
                    "--",
                    target.services[0],
                ),
                15,
            )
        else:
            order = actual.containers if action == "start" else tuple(reversed(actual.containers))
            self._docker("container", action, *order)


@dataclass(frozen=True, slots=True)
class Health:
    lookup: bool
    search: bool
    age: int | None


def check_copy(target: Target, send: Callable[[HttpRequest], HttpResponse] | None = None) -> Health:
    from beatneat import __version__
    from beatneat.providers.http import HttpRequest, LocalMirrorOrigin
    from beatneat.providers.outgoing import open_transport

    origin = LocalMirrorOrigin.from_url(target.url)
    if send is None:
        literal = origin.host if origin.host != "localhost" else "127.0.0.1"
        send = open_transport(
            "mirror_health",
            None,
            maximum_body_bytes=65536,
            mirror=origin,
            address_resolver=lambda _: (literal,),
        ).send
    sender = send
    artist = "89ad4ac3-39f7-470e-963a-56509c546377"

    def check(path: str) -> dict[str, object]:
        request = HttpRequest(
            "GET",
            f"{target.url}/ws/2/artist{path}",
            {"Accept": "application/json", "User-Agent": f"BeatNeat/{__version__}"},
            None,
            2.0,
            maximum_response_bytes=65536,
            deadline_seconds=3,
        )
        try:
            response = sender(request)
            if (
                response.status == 200
                and response.final_url == request.url
                and len(response.body) <= 65536
            ):
                payload = json.loads(response.body)
                if isinstance(payload, dict):
                    return payload
        except (ValueError, OSError, RuntimeError, RecursionError):
            return {}
        return {}

    lookup = check(f"/{artist}?fmt=json").get("id") == artist
    search = check(f"?query=arid%3A{artist}&limit=1&fmt=json").get("artists") if lookup else None
    # The artist response's age is not evidence of the database replication time.
    return Health(
        lookup,
        isinstance(search, list)
        and any(isinstance(x, dict) and x.get("id") == artist for x in search),
        None,
    )


class Mirror:
    """Single-worker state. A status tick uses cached data and never calls a helper."""

    def __init__(
        self,
        store: Store,
        adapter: Adapter,
        probe: Callable[[Target], Health] = check_copy,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.store = store
        self.adapter = adapter
        self.probe = probe
        self.clock = clock
        self.saved = Saved()
        self.health: Health | None = None
        self._warming: float | None = None
        self._checked = 0.0
        self._stop_after: Saved | None = None
        self.issue = ""

    @property
    def allowed(self) -> bool:
        return self.saved.allowed

    def refresh(self) -> None:
        self.issue = ""
        try:
            current = self.store.read()
        except (ValueError, OSError, RecursionError):
            self.issue = "Check MusicBrainz permission in Settings."
            current = Saved()
        if current != self.saved:
            self._warming = None
        self.saved = current
        self.health = self.probe(current.target) if current.target else None
        self._checked = self.clock()
        if self.health and self.health.lookup and not self.health.search:
            if self._warming is None:
                self._warming = self._checked
        else:
            self._warming = None

    def control(self, action: Action) -> None:
        try:
            self.adapter.control(self.store, action, expected=self.saved)
        except (PermissionError, OSError, ValueError):
            self.refresh()
            self.issue = "Check MusicBrainz and its permission before trying again."
        else:
            if action == "start":
                self._warming = None
            self.refresh()

    def start_before_server(self) -> None:
        self.refresh()
        if self.allowed and self.health and not self.health.lookup:
            self.control("start")

    def stopping(self) -> None:
        self._stop_after = self.saved if self.allowed else None

    def follow(self, state: str) -> None:
        if not self._stop_after or state in {"stopping", "unreachable"}:
            return
        expected, self._stop_after = self._stop_after, None
        if state == "stopped" and self.saved == expected:
            self.control("stop")

    def summary(self) -> str:
        if self.issue:
            return self.issue
        if not self.health:
            return ""
        elapsed = max(0, int(self.clock() - self._checked))
        checked = "checked just now" if elapsed < 60 else f"checked {elapsed // 60} min ago"
        label = "Lookup and search work"
        if not self.health.lookup:
            label = "Lookup did not answer"
        elif not self.health.search:
            label = (
                "Search is still warming up"
                if self._warming is not None and self.clock() - self._warming < 600
                else "Check search and retry"
            )
        age = "data age unknown" if self.health.age is None else f"data {self.health.age} days old"
        return f"MusicBrainz · {label} · {checked} · {age}"
