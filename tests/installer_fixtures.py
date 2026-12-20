"""Fixtures for the guided installer's tests (0.8.36 part IN).

* ``make_source_version`` copies this checkout's installable parts (as the installer would) and
  gives the copy another version number, optionally with one extra, harmless migration (a probe
  table), so an update can be followed by a rollback that must restore the database (the
  end-to-end test).
* :class:`FakeMachine` simulates uv, an installed version's command line and bridge, the tools
  and the automation server over a sandbox's files, so the unit tests drive every step without
  starting a program.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sqlite3
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

from tests.migration_head import HEAD_REVISION

from beatneat.installer.bridge import MARKER, PROGRESS
from beatneat.installer.environment import (
    CommandResult,
    InstallerEnvironment,
    install_sandbox_hooks,
    sandbox_locations,
)
from beatneat.installer.flows import Session
from beatneat.installer.layout import MOOD_STAGING_PREFIX, InstallLayout
from beatneat.installer.logs import OperationLog
from beatneat.installer.mood_transfer import report_progress
from beatneat.installer.sources import copy_source_tree
from beatneat.installer.system import SandboxSystemActions
from beatneat.installer.terminal import plain_caps
from beatneat.installer.ui import Console

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
# The packaged head, and a probe revision numbered after it (0.8.36 merge: not a literal, so a
# new revision changes no installer test).
HEAD = HEAD_REVISION
PROBE_REVISION = f"{int(HEAD.split('_', 1)[0]) + 1:04d}_installer_e2e_probe"
PROBE_TABLE = "installer_e2e_probe"
_VERSION = re.compile(r'^__version__ = "([^"]+)"', re.MULTILINE)
_PROBE_MIGRATION = '''"""Installer end-to-end probe: one empty table (tests only)."""

from collections.abc import Sequence

from alembic import op

FOREIGN_KEY_CHECK_AFTER = False

revision = "{revision}"
down_revision = "{head}"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE TABLE {table} (id INTEGER PRIMARY KEY)")


def downgrade() -> None:
    op.execute("DROP TABLE {table}")
'''


def _set_version(path: Path, pattern: str, replacement: str) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(re.sub(pattern, replacement, text, count=1, flags=re.MULTILINE), "utf-8")


def make_source_version(target: Path, version: str, *, migration: bool = False) -> Path:
    """A source tree of version ``version`` at ``target`` (optionally with a probe migration)."""

    copy_source_tree(REPOSITORY_ROOT, target)
    _set_version(
        target / "src" / "beatneat" / "__init__.py",
        r'^__version__ = "[^"]+"',
        f'__version__ = "{version}"',
    )
    _set_version(target / "pyproject.toml", r'^version = "[^"]+"', f'version = "{version}"')
    if migration:
        versions = target / "src" / "beatneat" / "db" / "migrations" / "versions"
        (versions / f"{PROBE_REVISION}.py").write_text(
            _PROBE_MIGRATION.format(revision=PROBE_REVISION, head=HEAD, table=PROBE_TABLE),
            "utf-8",
        )
        diagnostics = target / "src" / "beatneat" / "application" / "diagnostics.py"
        text = diagnostics.read_text(encoding="utf-8")
        marker = f'        "{HEAD}",\n'
        if marker not in text:
            raise AssertionError(f"diagnostics.py does not list the head {HEAD}")
        diagnostics.write_text(
            text.replace(marker, marker + f'        "{PROBE_REVISION}",\n', 1), encoding="utf-8"
        )
    return target


def make_minimal_source(target: Path, version: str) -> Path:
    """The smallest tree the installer accepts as a source (no real app inside)."""

    package = target / "src" / "beatneat"
    (package / "assets").mkdir(parents=True)
    (package / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    # The simulated bridge understands the same data families as this setup, even
    # when a test uses an invented older version number for a migration.
    (package / "data_folders.py").touch()
    (package / "assets" / "mp3-cleaner.ico").write_bytes(b"\0icon")
    (package / "assets" / "mp3-cleaner.svg").write_text("<svg/>", encoding="utf-8")
    (target / "pyproject.toml").write_text(
        f'[project]\nname = "beatneat"\nversion = "{version}"\n', encoding="utf-8"
    )
    (target / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    return target


def _ok(stdout: str = "") -> CommandResult:
    return CommandResult((), 0, stdout, "")


def _fail(message: str, code: int = 1) -> CommandResult:
    return CommandResult((), code, "", message)


class FakeProcess:
    def __init__(self, machine: FakeMachine, *, exits: bool = False) -> None:
        self.machine = machine
        self.pid = 40000 + len(machine.calls)
        self._code: int | None = 0 if exits else None

    def poll(self) -> int | None:
        return self._code

    def wait(self, timeout: float | None = None) -> int:
        self._code = 0 if self._code is None else self._code
        return self._code

    def terminate(self) -> None:
        self._code = -15
        self.machine.server = None

    def kill(self) -> None:
        self.terminate()


class FakeMachine:
    """uv, an installed version (its command line and the bridge), the tools and the automation
    server, simulated over the sandbox's files: enough for every step and check."""

    def __init__(self, sandbox: Path, platform: str = sys.platform) -> None:
        self.sandbox = sandbox
        self.platform = platform
        self.locations = sandbox_locations(sandbox, platform)
        self.calls: list[tuple[tuple[str, ...], str | None]] = []
        self.settings: dict[str, Any] = {}
        self.roots: list[str] = []
        self.keyring: dict[str, str] = {}
        # What connected AI apps may do (0.8.67), as the library stores it.
        self.ai_app_choice: Any = None
        self.fail: set[str] = set()
        self.offline_extras = {"audio-analysis", "speech", "mood"}
        self.heads: dict[str, str] = {}
        self.models: set[str] = set()
        self.server: tuple[str, int] | None = None
        # 0.8.59: the progress the Mood models' bridge reports while it downloads (0.8.60: in the
        # setup attempt's progress file too), and an interruption (Ctrl+C) after the first one
        # when set.
        self.mood_progress: list[tuple[int, int]] = [(0, 4_000), (1_000, 4_000), (4_000, 4_000)]
        self.mood_interrupt = False

    def _version_of_python(self, python: str) -> str | None:
        folder = Path(python).parent.parent.parent
        init = folder / "src" / "beatneat" / "__init__.py"
        if not Path(python).is_file() or not init.is_file():
            return None
        match = _VERSION.search(init.read_text(encoding="utf-8"))
        return match.group(1) if match else None

    def head(self, version: str) -> str:
        return self.heads.get(version, HEAD)

    def revision(self) -> str | None:
        database = self.locations.database_path
        if not database.is_file() or database.stat().st_size == 0:
            return None
        with closing(sqlite3.connect(database)) as connection:
            row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        return str(row[0]) if row else None

    def _set_revision(self, revision: str) -> bool:
        database = self.locations.database_path
        created = not database.is_file()
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS alembic_version (version_num TEXT)")
            connection.execute("DELETE FROM alembic_version")
            connection.execute("INSERT INTO alembic_version VALUES (?)", (revision,))
            connection.commit()
        return created

    def _bridge(self, version: str, command: str, payload: dict[str, Any]) -> CommandResult:
        if f"bridge:{command}" in self.fail:
            error = {"ok": False, "error": f"RuntimeError: {command} failed"}
            return CommandResult((), 1, MARKER + json.dumps(error), "")
        result: dict[str, Any]
        if command == "db-check":
            created = False
            if self.revision() != self.head(version):
                created = self._set_revision(self.head(version))
            head = self.head(version)
            result = {"created": created, "revision": head, "heads": [head], "at_head": True}
        elif command == "apply-settings":
            changes = dict(payload.get("changes", {}))
            previous = {key: self.settings.get(key) for key in changes}
            changed = sorted(k for k, v in changes.items() if self.settings.get(k) != v)
            for key in changed:
                if changes[key] is None:
                    self.settings.pop(key, None)
                else:
                    self.settings[key] = changes[key]
            added = [root for root in payload.get("add_roots", []) if root not in self.roots]
            self.roots.extend(added)
            removed = [root for root in payload.get("remove_roots", []) if root in self.roots]
            for root in removed:
                self.roots.remove(root)
            result = {
                "previous": previous,
                "changed": changed,
                "added_roots": added,
                "removed_roots": removed,
                "warnings": [],
            }
        elif command == "ai-apps":
            result = {"previous": self.ai_app_choice}
            if "restore" in payload:
                self.ai_app_choice = payload["restore"]
            elif "may_apply" in payload:
                self.ai_app_choice = {"may_apply": payload["may_apply"], "why": payload["why"]}
        elif command == "settings-get":
            keys = payload.get("keys") or list(self.settings)
            values = {key: self.settings.get(key) for key in keys}
            result = {"values": values, "roots": list(self.roots)}
        elif command == "store-credential":
            reference = str(payload["reference"])
            existed = reference in self.keyring
            self.keyring[reference] = str(payload["secret"])
            result = {"stored": True, "existed": existed, "reference": reference}
        elif command == "credential-exists":
            result = {"exists": str(payload["reference"]) in self.keyring}
        elif command == "delete-credential":
            result = {"deleted": self.keyring.pop(str(payload["reference"]), None) is not None}
        elif command == "qt-check":
            result = {"platform": "offscreen", "plugins": "", "note": ""}
        elif command == "mood-models":
            result = {"verified": True}
        elif command == "speech-check":
            model = str(payload.get("model") or "large-v3")
            result = {
                "modules": {"faster_whisper": "1.2.1"},
                "model": model,
                "model_cached": model in self.models,
                "cache_directory": str(self.locations.huggingface_cache),
            }
        elif command == "speech-download":
            model = str(payload["model"])
            stage = Path(payload["stage"])
            verified = stage / "verified"
            verified.mkdir()
            (verified / "model.bin").write_bytes(b"synthetic speech model")
            (verified / "config.json").write_text("{}", encoding="utf-8")
            self.models.add(model)
            result = {"model": model, "repository": f"Fixture/{model}", "revision": "a" * 40}
        elif command == "status":
            result = {
                "version": version,
                "data_dir": str(self.locations.app_data_dir),
                "live_holder": None,
            }
        else:
            return _fail(f"unknown bridge command {command}")
        return _ok(MARKER + json.dumps({"ok": True, **result}))

    def _cli(self, version: str, arguments: list[str]) -> CommandResult:
        if f"cli:{arguments[0]}" in self.fail:
            return _fail(f"{arguments[0]} failed")
        if arguments == ["--version"]:
            old = f"MP3 Cleaner {version}\n"
            if tuple(map(int, version.split("."))) <= (0, 8, 65):
                return _ok(old)
            return _ok(f"BeatNeat {version}\n{old}")
        if arguments[0] == "doctor":
            revision = self.revision()
            if revision is None:
                return _ok(f"BeatNeat {version}\ndatabase: not initialized\n")
            if revision not in {HEAD, self.head(version)}:
                return _fail("database: failed")
            return _ok(
                f"BeatNeat {version}\ndatabase: ready\nintegrity: ok\nschema revision: {revision}\n"
            )
        if arguments[0] == "database-backup":
            target = Path(arguments[arguments.index("--output") + 1])
            target.parent.mkdir(parents=True, exist_ok=True)
            database = self.locations.database_path
            with (
                closing(sqlite3.connect(database)) as source,
                closing(sqlite3.connect(target)) as copy,
            ):
                source.backup(copy)
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            return _ok(
                "database backup: ready\n"
                f"bytes: {target.stat().st_size}\nsha256: {digest}\n"
                f"schema revision: {self.revision()}\n"
            )
        if arguments[:2] == ["automation", "drain"]:
            self.server = None
            return _ok("drained")
        return _fail(f"unknown command {arguments}")

    def runner(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        stdin: str | None = None,
        timeout: float | None = None,
        env: Mapping[str, str] | None = None,
        interactive: bool = False,
        on_stderr_line: Callable[[str], None] | None = None,
        keep_running: Callable[[], bool] | None = None,
    ) -> CommandResult:
        if keep_running is not None and not keep_running():
            return CommandResult(tuple(argv), 130, "", "Setup was stopped by request.")
        argv = [str(part) for part in argv]
        self.calls.append((tuple(argv), stdin))
        if argv[-1:] == ["mood-models"]:
            attempt = json.loads(stdin or "{}").get("attempt")
            for position, (done, total) in enumerate(self.mood_progress):
                if on_stderr_line is not None:
                    on_stderr_line(
                        PROGRESS + json.dumps({"done": done, "total": total, "item": "model"})
                    )
                if isinstance(attempt, str):
                    # As the real bridge does (one sample each), then setup polls it.
                    report_progress(Path(attempt))(done, total, done, 1.0 + position)
                    if keep_running is not None:
                        keep_running()
                if self.mood_interrupt and position == 0:
                    staging = Path(argv[0]).parent.parent / f"{MOOD_STAGING_PREFIX}test"
                    (staging / "models" / "clap").mkdir(parents=True, exist_ok=True)
                    (staging / "models" / "clap" / "model.safetensors").write_bytes(b"part")
                    raise KeyboardInterrupt
        program = Path(argv[0]).name.lower()
        if "-Command" in argv and "Get-CimInstance Win32_Process" in argv[-1]:
            return _ok("[]")
        if program == "ps":
            return _ok("1 0 launchd\n")
        if program == "cmd.exe" and argv[1:] == [
            "/d",
            "/v:off",
            "/c",
            r".\beatneat.cmd",
            "--version",
        ]:
            if interactive or cwd is None or "windows-command" in self.fail:
                return _fail("The system cannot find the path specified.")
            if "wrong-command-version" in self.fail:
                return _ok("BeatNeat 0.0.1\n")
            active = self._active_version(cwd.parent)
            return self._cli(active, ["--version"]) if active else _fail("no version")
        if program.startswith("fake-uv") and len(argv) > 1 and argv[1] == "sync":
            extras = [argv[index + 1] for index, part in enumerate(argv) if part == "--extra"]
            if "uv-sync" in self.fail:
                return _fail("error: offline, a package is not in the cache")
            if missing := sorted(set(extras) - self.offline_extras):
                return _fail(f"error: offline package index is missing {', '.join(missing)}")
            venv = Path(argv[argv.index("--project") + 1]) / ".venv"
            if self.platform == "win32":
                (venv / "Scripts").mkdir(parents=True, exist_ok=True)
                (venv / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)
                for name in ("python.exe", "pythonw.exe"):
                    (venv / "Scripts" / name).write_bytes(b"")
            else:
                (venv / "bin").mkdir(parents=True, exist_ok=True)
                (venv / "lib" / "python3.12" / "site-packages").mkdir(parents=True, exist_ok=True)
                (venv / "bin" / "python").write_bytes(b"")
            return _ok("Installed 120 packages")
        if argv[1:5] == ["-I", "-m", "compileall", "-q"]:
            if "compile-app-bytecode" in self.fail:
                return _fail("Could not write the bytecode cache.")
            if self._version_of_python(argv[0]) is not None:
                return _ok()
        bridge_or_cli = {"beatneat", "beatneat.installer.bridge"}
        if len(argv) > 2 and argv[1] == "-m" and argv[2] in bridge_or_cli:
            version = self._version_of_python(argv[0])
            if version is None:
                return _fail(f"{argv[0]}: not found", code=127)
            if argv[2] == "beatneat":
                return self._cli(version, argv[3:])
            return self._bridge(version, argv[3], json.loads(stdin or "{}"))
        if len(argv) > 2 and argv[1].endswith("launcher.py") and argv[2] == "cli":
            version = self._active_version(Path(argv[1]).parent.parent)
            return self._cli(version, argv[3:]) if version else _fail("broken", code=3)
        if "-version" in argv and Path(argv[0]).is_file():
            name = Path(argv[0]).stem.lower()
            if name == "fpcalc":
                return _ok("fpcalc version 1.6.2\n")
            if name == "ffmpeg":
                return _ok("ffmpeg version 6.1 Copyright (c) 2000-2023\n")
        return _fail(f"{argv[0]}: not found", code=127)

    def _active_version(self, root: Path) -> str | None:
        pointer = root / "current.txt"
        if not pointer.is_file():
            return None
        active = pointer.read_text(encoding="utf-8").splitlines()[0]
        scripts = "Scripts/python.exe" if self.platform == "win32" else "bin/python"
        return self._version_of_python(str(root / "versions" / active / ".venv" / scripts))

    def spawner(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        log_path: Path | None = None,
    ) -> FakeProcess:
        argv = [str(part) for part in argv]
        self.calls.append((tuple(argv), None))
        if "api" in argv and "--port" in argv:
            version = self._version_of_python(argv[0])
            if version and "server" not in self.fail:
                self.server = (version, int(argv[argv.index("--port") + 1]))
            return FakeProcess(self)
        if len(argv) > 2 and argv[1].endswith("launcher.py") and argv[2] == "server":
            version = self._active_version(Path(argv[1]).parent.parent) or "?"
            self.server = (version, int(argv[argv.index("--port") + 1]))
        return FakeProcess(self, exits=True)

    def health(self, url: str, timeout: float = 3.0) -> dict[str, Any] | None:
        if self.server is None or not url.endswith(f":{self.server[1]}"):
            return None
        return {"status": "alive", "application_version": self.server[0]}


def make_environment(
    sandbox: Path,
    machine: FakeMachine,
    *,
    faults: Sequence[str] = (),
    platform: str = sys.platform,
) -> InstallerEnvironment:
    locations = sandbox_locations(sandbox, platform)
    if machine.platform != platform:
        # The fake machine plays the simulated platform, not the host: a win32 test on Linux
        # needs the fake uv to lay out a Windows environment (Scripts, Lib\site-packages).
        machine.platform = platform
        machine.locations = sandbox_locations(machine.sandbox, platform)
    for folder in (locations.home, locations.temp, sandbox / "tools"):
        folder.mkdir(parents=True, exist_ok=True)
    install_sandbox_hooks(sandbox)
    return InstallerEnvironment(
        platform=platform,
        locations=locations,
        python=Path(sys.executable),
        uv=sandbox / "fake-uv.exe",
        sandbox=sandbox,
        offline=True,
        base_environ={},
        faults=frozenset(faults),
        runner=machine.runner,
        spawner=machine.spawner,
        tool_search_path=str(sandbox / "tools"),
        sleep=lambda seconds: None,
    )


def make_session(
    env: InstallerEnvironment, *, root: Path | None = None, out: io.StringIO | None = None
) -> Session:
    layout = InstallLayout(root or env.locations.default_install_root)
    console = Console(plain_caps(100, 30), out=out or io.StringIO(), inp=io.StringIO(""))
    return Session(
        env=env,
        layout=layout,
        system=SandboxSystemActions(env),
        console=console,
        interactive=False,
        assume_yes=True,
        log=OperationLog("test"),
    )


def add_fake_tool(sandbox: Path, name: str, platform: str = sys.platform) -> Path:
    exe = f"{name}.exe" if platform == "win32" else name
    path = sandbox / "tools" / exe
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    path.chmod(0o755)
    if name == "ffmpeg":
        companion = path.parent / ("ffprobe.exe" if platform == "win32" else "ffprobe")
        companion.write_bytes(b"")
        companion.chmod(0o755)
    return path


def snapshot(folder: Path, *, ignore: Sequence[str] = ()) -> dict[str, str]:
    """Every file under ``folder`` (relative path -> SHA-256), less the ignored prefixes."""

    result: dict[str, str] = {}
    if not folder.exists():
        return result
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder).as_posix()
        if any(
            (relative + "/").startswith(prefix) or relative.startswith(prefix) for prefix in ignore
        ):
            continue
        if path.is_file():
            result[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        elif path.is_dir() and not any(path.iterdir()):
            result[relative + "/"] = "dir"
    return result
