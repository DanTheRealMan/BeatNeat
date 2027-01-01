"""The SQLite library BeatNeat runs on (0.7.95).

SQLite is kept current: the app monitors for new SQLite releases and updates the library it runs
on for the user, the same way it checks for new versions of BeatNeat.

**Two libraries.** Until 0.7.95 every connection used CPython's ``sqlite3`` module, whose SQLite
is whatever the Python build links: 3.49.1 in Windows' Python 3.12.10, the runner image's
3.37.2 on the Linux CI runners. Setting ``sqlite_library`` now chooses:

* ``bundled`` (the default): the ``pysqlite3`` package (Charles Leifer; the standard library's
  ``sqlite3`` module packaged on its own, its wheels statically linked with a current SQLite;
  zlib licence). It is a drop-in DB-API 2 module, so SQLAlchemy (``module=``) and the raw
  connections use it unchanged. A newer release the update monitor stages
  (``application/sqlite_updates.py``) lives side by side in ``sqlite-library/pysqlite3-<version>``
  beside the database and is preferred when it is newer than the environment's copy.
* ``python``: CPython's own ``sqlite3`` (0.7.94's behaviour). It is also the **safe fallback**:
  when the bundled module cannot be imported or fails the self-test, the process runs on it and
  says why (``fallback_reason``).

**One library per process, chosen before the first connection.** Two copies of SQLite in one
process must never open the same database file: on POSIX, fcntl locks belong to the process, so
one copy's locks neither conflict with nor survive the other's (https://www.sqlite.org/
howtocorrupt.html, section 2.2.1). The choice is therefore read once, before any connection
(:func:`activate`; ``db.engine.create_database`` and :func:`connect` call it), and frozen for the
process; a changed setting applies at the next start (``pending_restart``). Every raw connection
of the application goes through :func:`connect`, every SQLAlchemy engine through :func:`dbapi`.

**Where the choice is read.** The settings live in the database, which cannot be opened before
the library is chosen, so ``settings.update`` also writes the choice into a small machine-local
file beside the database (``sqlite-library.json``, written atomically). The environment variable
``BEATNEAT_SQLITE_LIBRARY`` (``bundled`` / ``python``) overrides both (CI, tests, a manual
override); without either the default ``bundled`` applies.

**The file is the same file.** SQLite's file format and WAL format are stable across versions
(file format 4, WAL 3007000): a database written by one library opens in the other with no
migration, in either direction, and processes on different versions may share it at once
(``tests/unit/db/test_v0795_sqlite_library.py`` proves both directions with a WAL that was never
checkpointed).

**Self-test** (:func:`self_test`, at every activation and before a staged update is accepted):
the SQLite version is at least ``MINIMUM_SQLITE_VERSION``; JSON1 (``json_extract``,
``json_each``); a WAL database in a temporary folder (journal mode ``wal``, a write, a second
connection's read, a checkpoint); deterministic user functions (the schema guards need them);
the backup API; read-only ``file:`` URIs. FTS5 is reported, not required (the application uses
no full-text index).
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.metadata
import json
import logging
import os
import re
import sqlite3 as _python_sqlite3
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any, Final, Literal, cast
from urllib.parse import unquote, urlsplit
from weakref import ref

from beatneat.environment_names import environment_value

type SqliteLibraryChoice = Literal["bundled", "python"]

SQLITE_LIBRARY_CHOICES: Final[tuple[SqliteLibraryChoice, ...]] = ("bundled", "python")
DEFAULT_SQLITE_LIBRARY: Final[SqliteLibraryChoice] = "bundled"
ENVIRONMENT_VARIABLE: Final = "BEATNEAT_SQLITE_LIBRARY"
BOOTSTRAP_FILE_NAME: Final = "sqlite-library.json"
BOOTSTRAP_FORMAT: Final = "mp3-cleaner-sqlite-library-v1"
MAXIMUM_BOOTSTRAP_BYTES: Final = 65_536
# The bundled package: its distribution (importlib.metadata) and the DB-API module it provides.
BUNDLED_DISTRIBUTION: Final = "pysqlite3"
BUNDLED_PACKAGE: Final = "pysqlite3"
BUNDLED_MODULE: Final = "pysqlite3.dbapi2"
# Staged updates live beside the bootstrap file: sqlite-library/pysqlite3-<version>/.
STAGED_ROOT_NAME: Final = "sqlite-library"
# The oldest SQLite the schema and the application's SQL support (db/engine re-exports it).
MINIMUM_SQLITE_VERSION: Final = (3, 37, 2)
_VERSION_TEXT = re.compile(r"^(0|[1-9]\d*)(\.(0|[1-9]\d*)){1,3}$")
_MAXIMUM_ROLLBACKS: Final = 20


def parse_version(text: object) -> tuple[int, ...] | None:
    """``"3.53.4"`` -> ``(3, 53, 4)``; ``None`` for anything else (pre-releases included)."""

    if not isinstance(text, str) or not _VERSION_TEXT.match(text.strip()):
        return None
    return tuple(int(part) for part in text.strip().split("."))


def _utc_now() -> datetime:
    return datetime.now(UTC)


# --- the self-test ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SelfTest:
    """A library's self-test: each check passed or not, and the first failure."""

    passed: bool
    sqlite_version: str
    checks: tuple[tuple[str, bool], ...]
    failure: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "sqlite_version": self.sqlite_version,
            "checks": dict(self.checks),
            "failure": self.failure,
        }


# Required checks; ``fts5`` is reported only.
REQUIRED_CHECKS: Final[tuple[str, ...]] = (
    "version",
    "json1",
    "wal",
    "deterministic_functions",
    "backup",
    "uri",
)


def self_test(module: Any, *, work_dir: Path | None = None) -> SelfTest:
    """Run the self-test against a DB-API module (``sqlite3`` or ``pysqlite3.dbapi2``).

    ``work_dir``: where the temporary WAL database is made (a new temporary folder inside it,
    removed afterwards); default the system's temporary folder.
    """

    checks: dict[str, bool] = {}
    failure: str | None = None
    version_text = str(getattr(module, "sqlite_version", "") or "")

    def fail(check: str, reason: str) -> None:
        nonlocal failure
        checks[check] = False
        if failure is None:
            failure = f"{check}: {reason}"

    version = parse_version(version_text)
    if version is None:
        fail("version", f"unreadable SQLite version {version_text!r}")
    elif version < MINIMUM_SQLITE_VERSION:
        fail(
            "version",
            f"SQLite {version_text} is older than "
            f"{'.'.join(str(part) for part in MINIMUM_SQLITE_VERSION)}",
        )
    else:
        checks["version"] = True
    try:
        with contextlib.closing(module.connect(":memory:")) as memory:
            row = memory.execute(
                "SELECT json_extract('{\"a\": [1, 2]}', '$.a[1]'), "
                "(SELECT count(*) FROM json_each('[1, 2, 3]'))"
            ).fetchone()
            if tuple(row) == (2, 3):
                checks["json1"] = True
            else:
                fail("json1", f"unexpected JSON result {tuple(row)!r}")
            try:
                memory.create_function(
                    "mp3_cleaner_self_test", 1, lambda value: value, deterministic=True
                )
                memory.execute(
                    "CREATE TABLE guard "
                    "(value TEXT CHECK (length(mp3_cleaner_self_test(value)) > 0))"
                )
                memory.execute("INSERT INTO guard VALUES ('x')")
                checks["deterministic_functions"] = True
            except Exception as exc:
                fail("deterministic_functions", type(exc).__name__)
            try:
                with contextlib.closing(module.connect(":memory:")) as copy:
                    memory.commit()
                    memory.backup(copy)
                    copied = copy.execute("SELECT count(*) FROM guard").fetchone()[0]
                if copied == 1:
                    checks["backup"] = True
                else:
                    fail("backup", "the copy is incomplete")
            except Exception as exc:
                fail("backup", type(exc).__name__)
            try:
                memory.execute("CREATE VIRTUAL TABLE temp.fts USING fts5(body)")
                checks["fts5"] = True
            except Exception:
                checks["fts5"] = False
    except Exception as exc:
        fail("json1", type(exc).__name__)
    try:
        _wal_check(module, work_dir)
        checks["wal"] = True
        checks["uri"] = True
    except _CheckFailed as exc:
        fail(exc.check, exc.reason)
    except Exception as exc:
        fail("wal", type(exc).__name__)
    passed = failure is None and all(checks.get(name) for name in REQUIRED_CHECKS)
    if not passed and failure is None:
        missing = [name for name in REQUIRED_CHECKS if not checks.get(name)]
        failure = f"{missing[0]}: not checked"
    return SelfTest(
        passed=passed,
        sqlite_version=version_text,
        checks=tuple(sorted(checks.items())),
        failure=failure,
    )


class _CheckFailed(Exception):
    def __init__(self, check: str, reason: str) -> None:
        super().__init__(f"{check}: {reason}")
        self.check = check
        self.reason = reason


def _wal_check(module: Any, work_dir: Path | None) -> None:
    from beatneat.db.sqlite_uri import sqlite_file_uri

    base = None if work_dir is None else str(work_dir)
    with tempfile.TemporaryDirectory(prefix="beatneat-sqlite-", dir=base) as folder:
        path = Path(folder) / "self-test.sqlite3"
        with contextlib.closing(module.connect(str(path), timeout=5.0)) as writer:
            mode = str(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0]).lower()
            if mode != "wal":
                raise _CheckFailed("wal", f"journal mode is {mode!r}")
            writer.execute("CREATE TABLE item (id INTEGER PRIMARY KEY, value TEXT)")
            writer.execute("INSERT INTO item (value) VALUES ('written')")
            writer.commit()
            with contextlib.closing(module.connect(str(path), timeout=5.0)) as reader:
                value = reader.execute("SELECT value FROM item").fetchone()
                if value is None or value[0] != "written":
                    raise _CheckFailed("wal", "a second connection does not read the write")
            writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        try:
            uri = sqlite_file_uri(path, mode="ro")
            with contextlib.closing(module.connect(uri, uri=True, timeout=5.0)) as read_only:
                if read_only.execute("SELECT count(*) FROM item").fetchone()[0] != 1:
                    raise _CheckFailed("uri", "the read-only connection reads nothing")
        except _CheckFailed:
            raise
        except Exception as exc:
            raise _CheckFailed("uri", type(exc).__name__) from exc


# --- the bootstrap file -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StagedPackage:
    """A newer bundled package the update monitor installed beside the database."""

    version: str
    directory: str  # relative to the staged root: "pysqlite3-<version>"
    sqlite_version: str | None = None
    verified_at: str | None = None
    wheel: str | None = None
    sha256: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "directory": self.directory,
            "sqlite_version": self.sqlite_version,
            "verified_at": self.verified_at,
            "wheel": self.wheel,
            "sha256": self.sha256,
        }


@dataclass(frozen=True, slots=True)
class Bootstrap:
    """``sqlite-library.json``: the chosen library, a staged update and its activation."""

    library: SqliteLibraryChoice | None = None
    staged: StagedPackage | None = None
    previous: StagedPackage | None = None
    # The staged version whose activation began and was not yet confirmed (a crash guard).
    activation_pending: str | None = None
    rollbacks: tuple[Mapping[str, str], ...] = ()
    problem: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "format": BOOTSTRAP_FORMAT,
            "library": self.library,
            "staged": None if self.staged is None else self.staged.document(),
            "previous": None if self.previous is None else self.previous.document(),
            "activation_pending": self.activation_pending,
            "rollbacks": [dict(item) for item in self.rollbacks[-_MAXIMUM_ROLLBACKS:]],
            "updated_at": _utc_now().isoformat(),
        }


_BOOTSTRAP_LOCK = threading.Lock()


def bootstrap_path(folder: Path) -> Path:
    return folder / BOOTSTRAP_FILE_NAME


def staged_root(folder: Path) -> Path:
    return folder / STAGED_ROOT_NAME


def _staged_from(value: object) -> StagedPackage | None:
    if not isinstance(value, Mapping):
        return None
    version = value.get("version")
    directory = value.get("directory")
    if parse_version(version) is None or not isinstance(directory, str):
        return None
    if directory != f"{BUNDLED_DISTRIBUTION}-{version}":
        return None

    def text(key: str) -> str | None:
        item = value.get(key)
        return item if isinstance(item, str) and len(item) <= 512 else None

    return StagedPackage(
        version=cast(str, version),
        directory=directory,
        sqlite_version=text("sqlite_version"),
        verified_at=text("verified_at"),
        wheel=text("wheel"),
        sha256=text("sha256"),
    )


def read_bootstrap(folder: Path | None) -> Bootstrap:
    """The bootstrap file in ``folder``; an empty one when absent, oversized or unreadable."""

    if folder is None:
        return Bootstrap()
    path = bootstrap_path(folder)
    try:
        if not path.is_file():
            return Bootstrap()
        if path.stat().st_size > MAXIMUM_BOOTSTRAP_BYTES:
            return Bootstrap(problem="oversized")
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Bootstrap(problem="unreadable")
    if not isinstance(document, dict) or document.get("format") != BOOTSTRAP_FORMAT:
        return Bootstrap(problem="unknown_format")
    library = document.get("library")
    pending = document.get("activation_pending")
    rollbacks_raw = document.get("rollbacks")
    rollbacks: list[Mapping[str, str]] = []
    if isinstance(rollbacks_raw, list):
        for item in rollbacks_raw[-_MAXIMUM_ROLLBACKS:]:
            if isinstance(item, dict):
                rollbacks.append(
                    {
                        str(key): str(value)[:512]
                        for key, value in item.items()
                        if isinstance(key, str) and isinstance(value, str)
                    }
                )
    return Bootstrap(
        library=_choice_or_none(library),
        staged=_staged_from(document.get("staged")),
        previous=_staged_from(document.get("previous")),
        activation_pending=pending if parse_version(pending) is not None else None,
        rollbacks=tuple(rollbacks),
    )


def _choice_or_none(value: object) -> SqliteLibraryChoice | None:
    if value == "bundled":
        return "bundled"
    if value == "python":
        return "python"
    return None


def write_bootstrap(folder: Path, bootstrap: Bootstrap) -> None:
    """Write the bootstrap file atomically (a temporary file in the folder, then replace)."""

    folder.mkdir(parents=True, exist_ok=True)
    target = bootstrap_path(folder)
    payload = json.dumps(bootstrap.document(), indent=2, sort_keys=True).encode("utf-8")
    temporary = folder / f".{BOOTSTRAP_FILE_NAME}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(temporary, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink()


def update_bootstrap(folder: Path, change: Callable[[Bootstrap], Bootstrap]) -> Bootstrap:
    """Read, change and write the bootstrap file under a process-wide lock."""

    with _BOOTSTRAP_LOCK:
        current = read_bootstrap(folder)
        changed = change(replace(current, problem=None))
        write_bootstrap(folder, changed)
        return changed


def save_library_choice(folder: Path, choice: str) -> Bootstrap:
    """``settings.update`` of ``sqlite_library``: record the choice for the next start."""

    if choice not in SQLITE_LIBRARY_CHOICES:
        raise ValueError(f"sqlite_library must be one of {', '.join(SQLITE_LIBRARY_CHOICES)}.")
    return update_bootstrap(
        folder, lambda current: replace(current, library=_choice_or_none(choice))
    )


def record_rollback(folder: Path, version: str, reason: str) -> Bootstrap:
    """Withdraw a staged package (its activation or self-test failed); the next start uses the
    environment's package (or the previous staged one when it is still newer)."""

    def change(current: Bootstrap) -> Bootstrap:
        entry = {"version": version, "reason": reason[:400], "at": _utc_now().isoformat()}
        staged = current.staged
        previous = current.previous
        if staged is not None and staged.version == version:
            staged, previous = previous, None
        return replace(
            current,
            staged=staged,
            previous=previous,
            activation_pending=None,
            rollbacks=(*current.rollbacks, entry)[-_MAXIMUM_ROLLBACKS:],
        )

    return update_bootstrap(folder, change)


def rolled_back_versions(bootstrap: Bootstrap) -> frozenset[str]:
    return frozenset(item.get("version", "") for item in bootstrap.rollbacks)


# --- activation -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SqliteLibraryStatus:
    """What this process runs on and why (``system.status`` / ``system.capabilities``)."""

    requested: SqliteLibraryChoice
    requested_source: Literal["environment", "settings_file", "default"]
    active: SqliteLibraryChoice
    module: str
    sqlite_version: str
    python_sqlite_version: str
    package_version: str | None
    package_location: Literal["environment", "staged"] | None
    environment_package_version: str | None
    staged: StagedPackage | None
    fallback_reason: str | None
    self_test: SelfTest | None
    bootstrap_folder: str | None
    activated_at: str
    saved_choice: SqliteLibraryChoice | None = None
    rollbacks: tuple[Mapping[str, str], ...] = field(default_factory=tuple)

    @property
    def pending_restart(self) -> bool:
        """A saved choice that differs from what this process runs on (applies at restart)."""

        if self.requested_source == "environment":
            return False
        return self.saved_choice is not None and self.saved_choice != self.requested

    def document(self) -> dict[str, Any]:
        return {
            "requested": self.requested,
            "requested_source": self.requested_source,
            "active": self.active,
            "module": self.module,
            "sqlite_version": self.sqlite_version,
            "python_sqlite_version": self.python_sqlite_version,
            "package": BUNDLED_DISTRIBUTION,
            "package_version": self.package_version,
            "package_location": self.package_location,
            "environment_package_version": self.environment_package_version,
            "staged": None if self.staged is None else self.staged.document(),
            "fallback_reason": self.fallback_reason,
            "self_test": None if self.self_test is None else self.self_test.document(),
            "saved_choice": self.saved_choice,
            "pending_restart": self.pending_restart,
            "activated_at": self.activated_at,
            "rollbacks": [dict(item) for item in self.rollbacks],
            "minimum_sqlite_version": ".".join(str(part) for part in MINIMUM_SQLITE_VERSION),
        }


_ACTIVATION_LOCK = threading.RLock()
_ACTIVE: tuple[Any, SqliteLibraryStatus] | None = None


def environment_package_version() -> str | None:
    """The bundled package installed in the application's environment (no import)."""

    try:
        version = importlib.metadata.version(BUNDLED_DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return None
    except Exception:
        return None
    return version if parse_version(version) is not None else None


def _requested(bootstrap: Bootstrap) -> tuple[SqliteLibraryChoice, str]:
    override = _choice_or_none((environment_value(ENVIRONMENT_VARIABLE) or "").strip().lower())
    if override is not None:
        return override, "environment"
    if bootstrap.library is not None:
        return bootstrap.library, "settings_file"
    return DEFAULT_SQLITE_LIBRARY, "default"


def _import_bundled(staged_directory: Path | None) -> ModuleType:
    """Import the bundled DB-API module, from ``staged_directory`` first when given."""

    if staged_directory is None:
        return importlib.import_module(BUNDLED_MODULE)
    if BUNDLED_PACKAGE in sys.modules:
        raise ImportError("the bundled package was imported before the staged copy")
    location = str(staged_directory)
    sys.path.insert(0, location)
    try:
        module = importlib.import_module(BUNDLED_MODULE)
    finally:
        with contextlib.suppress(ValueError):
            sys.path.remove(location)
    origin = Path(str(getattr(module, "__file__", "") or "")).resolve()
    if staged_directory.resolve() not in origin.parents:
        raise ImportError(f"the staged package was not the one imported ({origin})")
    return module


@dataclass(frozen=True, slots=True)
class _Choice:
    module: Any
    active: SqliteLibraryChoice
    package_version: str | None
    package_location: Literal["environment", "staged"] | None
    staged: StagedPackage | None
    fallback_reason: str | None
    self_test: SelfTest | None


def _choose(
    requested: SqliteLibraryChoice,
    bootstrap: Bootstrap,
    folder: Path | None,
    *,
    importer: Callable[[Path | None], Any],
    tester: Callable[[Any], SelfTest],
    environment_version: str | None,
) -> _Choice:
    if requested == "python":
        return _Choice(_python_sqlite3, "python", None, None, None, None, tester(_python_sqlite3))
    staged = bootstrap.staged
    staged_directory: Path | None = None
    if folder is not None and staged is not None:
        candidate = staged_root(folder) / staged.directory
        newer = (parse_version(staged.version) or ()) > (parse_version(environment_version) or ())
        if staged.version in rolled_back_versions(bootstrap):
            staged = None
        elif bootstrap.activation_pending == staged.version:
            # The last start began activating this copy and never confirmed it (a crash or a
            # hang): withdraw it and use the environment's package.
            with contextlib.suppress(OSError):
                record_rollback(folder, staged.version, "activation was never confirmed")
            staged = None
        elif newer and candidate.is_dir():
            staged_directory = candidate
        else:
            staged = None
    if staged_directory is not None and staged is not None and folder is not None:
        with contextlib.suppress(OSError):
            update_bootstrap(
                folder, lambda current: replace(current, activation_pending=staged.version)
            )
        try:
            module = importer(staged_directory)
        except Exception as exc:
            reason = (
                f"the staged {BUNDLED_DISTRIBUTION} {staged.version} could not be imported "
                f"({type(exc).__name__})"
            )
            with contextlib.suppress(OSError):
                record_rollback(folder, staged.version, reason)
            return _fallback(reason, tester)
        test = tester(module)
        if not test.passed:
            reason = (
                f"the staged {BUNDLED_DISTRIBUTION} {staged.version} failed the self-test "
                f"({test.failure})"
            )
            with contextlib.suppress(OSError):
                record_rollback(folder, staged.version, reason)
            return _fallback(reason, tester)
        with contextlib.suppress(OSError):
            update_bootstrap(folder, lambda current: replace(current, activation_pending=None))
        return _Choice(module, "bundled", staged.version, "staged", staged, None, test)
    try:
        module = importer(None)
    except Exception as exc:
        return _fallback(
            f"{BUNDLED_DISTRIBUTION} could not be imported ({type(exc).__name__}: {exc})"[:400],
            tester,
        )
    test = tester(module)
    if not test.passed:
        return _fallback(f"{BUNDLED_DISTRIBUTION} failed the self-test ({test.failure})", tester)
    return _Choice(module, "bundled", environment_version, "environment", None, None, test)


def _fallback(reason: str, tester: Callable[[Any], SelfTest]) -> _Choice:
    return _Choice(_python_sqlite3, "python", None, None, None, reason, tester(_python_sqlite3))


def activate(
    folder: Path | None = None,
    *,
    importer: Callable[[Path | None], Any] | None = None,
    tester: Callable[[Any], SelfTest] | None = None,
) -> SqliteLibraryStatus:
    """Choose this process's library once (before its first connection) and return its status.

    ``folder``: where ``sqlite-library.json`` and staged packages live (the database's folder);
    ``None`` reads none (in-memory databases, tests). A second call returns the first choice.
    """

    with _ACTIVATION_LOCK:
        if _ACTIVE is not None:
            return _ACTIVE[1]
        return _activate_locked(folder, read_bootstrap(folder), importer=importer, tester=tester)


def prewarm_unstaged(folder: Path) -> None:
    """Select and self-test from one snapshot that permits no staged activation writes."""
    with _ACTIVATION_LOCK:
        if _ACTIVE is None:
            bootstrap = read_bootstrap(folder)
            if bootstrap.staged is None and bootstrap.problem is None:
                _activate_locked(folder, bootstrap)


def _activate_locked(
    folder: Path | None,
    bootstrap: Bootstrap,
    *,
    importer: Callable[[Path | None], Any] | None = None,
    tester: Callable[[Any], SelfTest] | None = None,
) -> SqliteLibraryStatus:
    global _ACTIVE
    requested, source = _requested(bootstrap)
    environment_version = environment_package_version()
    choice = _choose(
        requested,
        bootstrap,
        folder,
        importer=importer or _import_bundled,
        tester=tester or self_test,
        environment_version=environment_version,
    )
    status = SqliteLibraryStatus(
        requested=requested,
        requested_source=cast(Literal["environment", "settings_file", "default"], source),
        active=choice.active,
        module=getattr(choice.module, "__name__", "sqlite3"),
        sqlite_version=str(getattr(choice.module, "sqlite_version", "")),
        python_sqlite_version=_python_sqlite3.sqlite_version,
        package_version=choice.package_version,
        package_location=choice.package_location,
        environment_package_version=environment_version,
        staged=choice.staged,
        fallback_reason=choice.fallback_reason,
        self_test=choice.self_test,
        bootstrap_folder=None if folder is None else str(folder),
        activated_at=_utc_now().isoformat(),
        saved_choice=bootstrap.library,
        rollbacks=read_bootstrap(folder).rollbacks if folder is not None else (),
    )
    _ACTIVE = (choice.module, status)
    return status


def status() -> SqliteLibraryStatus:
    """This process's status (activating with the defaults when nothing opened a database)."""

    return activate()


def current_status_document(folder: Path | None = None) -> dict[str, Any]:
    """The status with the saved choice re-read from ``folder`` (a change since the start shows
    as ``pending_restart``)."""

    active = status()
    if folder is None:
        return active.document()
    bootstrap = read_bootstrap(folder)
    refreshed = replace(active, saved_choice=bootstrap.library, rollbacks=bootstrap.rollbacks)
    document = refreshed.document()
    staged = bootstrap.staged
    document["staged_for_next_start"] = (
        None
        if staged is None
        or staged.version in rolled_back_versions(bootstrap)
        or (active.package_location == "staged" and active.package_version == staged.version)
        else staged.document()
    )
    return document


def dbapi() -> Any:
    """The active DB-API module (``pysqlite3.dbapi2`` or ``sqlite3``)."""

    with _ACTIVATION_LOCK:
        if _ACTIVE is None:
            activate()
        active = _ACTIVE
        if active is None:  # pragma: no cover - activate() always sets it
            raise RuntimeError("The SQLite library could not be chosen.")
        return active[0]


def sqlite_version_info() -> tuple[int, int, int]:
    info = getattr(dbapi(), "sqlite_version_info", None)
    if isinstance(info, tuple) and len(info) >= 3:
        return (int(info[0]), int(info[1]), int(info[2]))
    return _python_sqlite3.sqlite_version_info


def folder_of_database(database: object) -> Path | None:
    """The folder of a database path or ``file:`` URI (``None`` for memory or unknown)."""

    file = file_of_database(database)
    return None if file is None else file.parent


def file_of_database(database: object) -> Path | None:
    """The file of a database path, ``sqlite:///`` URL or ``file:`` URI (``None`` for memory or
    unknown). 0.8.37 (part LA): ``folder_of_database``'s parsing, for the migration's lease check.
    """

    if isinstance(database, os.PathLike):
        database = os.fspath(database)
    if not isinstance(database, str) or not database or database == ":memory:":
        return None
    if database.startswith("sqlite:"):
        remainder = database.split(":///", 1)
        if len(remainder) != 2 or not remainder[1] or remainder[1] == ":memory:":
            return None
        database = remainder[1].split("?", 1)[0]
    elif database.startswith("file:"):
        parts = urlsplit(database)
        if parts.query and "mode=memory" in parts.query:
            return None
        text = unquote(parts.path)
        if os.name == "nt":
            if text.startswith("//"):
                text = "\\\\" + text.lstrip("/").replace("/", "\\")
            elif len(text) > 2 and text[0] == "/" and text[2] == ":":
                text = text[1:]
        database = text
    return Path(database)


_LOGGER = logging.getLogger(__name__)
_LEFT = "Another thread still reads from this connection. It is not used again."


@cache
def connection_factory(module: Any) -> type[Any]:
    """Use the selected driver's native connection and track its live cursors.

    A rollback alone need not finish a SELECT. In WAL mode even a partially read
    query plan can keep a snapshot that the next borrower cannot upgrade to a write.
    Keep no cursor alive for cleanup, and leave iteration and fetching to SQLite.

    Closing a cursor or rolling back while another thread takes a row can end or freeze the
    whole process. So the thread that makes a cursor owns that read. A connection that another
    thread gives back meanwhile is left to its reader: nobody else uses it, and SQLite closes it,
    without its uncommitted changes, when the reader drops it.

    Never give an open result to another thread: hand over a finished list. The maker still
    counts as its reader here, so closing the session during that read can end the process.
    Noting who takes each row would cost a call for every row of every loop.
    """

    class Connection(module.Connection):  # type: ignore[misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            owners: dict[ref[Any], int] = {}
            self._owners = owners
            self._forget = lambda gone: owners.pop(gone, None)
            self._left = False

        def _left_to_a_reader(self) -> bool:
            if self._owners and not self._left:
                # Only the numbers: a kept frame of this call would hold itself and all it uses.
                here, running = threading.get_ident(), set(sys._current_frames())
                self._left = any(
                    owner != here and owner in running and known() is not None
                    for known, owner in self._owners.copy().items()
                )
                if self._left:
                    _LOGGER.warning(_LEFT, stack_info=True)
            return self._left

        def _track(self, cursor: Any) -> Any:
            self._owners[ref(cursor, self._forget)] = threading.get_ident()
            return cursor

        def cursor(self, *args: Any, **kwargs: Any) -> Any:
            if self._left:
                raise module.ProgrammingError(_LEFT)
            return self._track(super().cursor(*args, **kwargs))

        # The native shortcuts can allocate a cursor without calling self.cursor().
        def execute(self, *args: Any, **kwargs: Any) -> Any:
            return self._track(super().execute(*args, **kwargs))

        def executemany(self, *args: Any, **kwargs: Any) -> Any:
            return self._track(super().executemany(*args, **kwargs))

        def executescript(self, *args: Any, **kwargs: Any) -> Any:
            return self._track(super().executescript(*args, **kwargs))

        def commit(self) -> None:
            if self._left:
                raise module.ProgrammingError(_LEFT)
            super().commit()

        def rollback(self) -> None:
            if not self._left_to_a_reader():
                super().rollback()

        def finish_reads(self) -> bool:
            """Close the cursors, or leave them all when another thread still reads here."""
            if self._left_to_a_reader():
                return False
            for known in self._owners.copy():
                if (cursor := known()) is not None:
                    cursor.close()
                self._owners.pop(known, None)
            return True

        def close(self) -> None:
            finished = True
            try:
                finished = self.finish_reads()
            finally:
                if finished:
                    super().close()

    return Connection


def reset_reads(connection: Any, record: Any, _state: object) -> None:
    """SQLAlchemy pool reset hook. A failure here invalidates the connection."""
    if not connection.finish_reads() and record is not None:
        record.invalidate()


def connect(
    database: str | os.PathLike[str],
    *,
    library_folder: Path | None = None,
    **kwargs: Any,
) -> _python_sqlite3.Connection:
    """A raw connection on the active library (activating it for the database's folder first;
    ``library_folder`` names that folder when ``database`` is a copy elsewhere).

    Typed as the standard library's connection: ``pysqlite3``'s has the same interface.
    """

    with _ACTIVATION_LOCK:
        if _ACTIVE is None:
            activate(library_folder if library_folder is not None else folder_of_database(database))
    from beatneat.db.review_spelling_index import register_spelling_index_functions

    module = dbapi()
    kwargs.setdefault("factory", connection_factory(module))
    connection = cast(_python_sqlite3.Connection, module.connect(database, **kwargs))
    register_spelling_index_functions(connection)
    return connection


def error_types(*extra: type[BaseException]) -> tuple[type[BaseException], ...]:
    """``Error`` of the standard library and of the active library, after ``extra`` (for
    ``except``: ``except sqlite_library.error_types(OSError):``)."""

    return (*extra, *_types("Error"))


def database_error_types(*extra: type[BaseException]) -> tuple[type[BaseException], ...]:
    return (*extra, *_types("DatabaseError"))


def operational_error_types(*extra: type[BaseException]) -> tuple[type[BaseException], ...]:
    return (*extra, *_types("OperationalError"))


def integrity_error_types(*extra: type[BaseException]) -> tuple[type[BaseException], ...]:
    return (*extra, *_types("IntegrityError"))


# SQLite's own sentence for a primary result code, for an error that carries no code: one that
# SQLite did not raise (a test double, or a wrapper that kept only the text). Both libraries give
# every error they raise its code (``sqlite_errorcode``). BeatNeat does not control these
# sentences, so only the whole sentence counts, never a word inside another message.
_SENTENCES: Final[Mapping[int, frozenset[str]]] = {
    _python_sqlite3.SQLITE_BUSY: frozenset({"database is locked"}),
    _python_sqlite3.SQLITE_LOCKED: frozenset(
        {"database table is locked", "database schema is locked"}
    ),
    _python_sqlite3.SQLITE_CANTOPEN: frozenset({"unable to open database file"}),
}


def sqlite_error_is(error: BaseException, *codes: int) -> bool:
    """Whether ``error``, or the SQLite error it wraps (SQLAlchemy's ``orig``), has one of these
    primary result codes (``sqlite3.SQLITE_BUSY`` ...). Extended codes count as their primary
    code. An error without a code is recognized only by SQLite's exact sentence (``_SENTENCES``).
    """

    orig = getattr(error, "orig", None)
    found = orig if isinstance(orig, BaseException) else error
    code = getattr(found, "sqlite_errorcode", None)
    if isinstance(code, int):
        return code & 0xFF in codes
    sentence = str(found).strip().casefold()
    return any(sentence in _SENTENCES.get(wanted, frozenset()) for wanted in codes)


def _types(name: str) -> tuple[type[BaseException], ...]:
    found: list[type[BaseException]] = [getattr(_python_sqlite3, name)]
    active = _ACTIVE[0] if _ACTIVE is not None else None
    candidate = getattr(active, name, None) if active is not None else None
    if (
        isinstance(candidate, type)
        and issubclass(candidate, BaseException)
        and candidate not in found
    ):
        found.append(candidate)
    return tuple(found)


@contextlib.contextmanager
def isolated_activation_for_tests() -> Iterator[None]:
    """Tests only: forget the activation inside the block and restore it afterwards."""

    global _ACTIVE
    with _ACTIVATION_LOCK:
        saved = _ACTIVE
        _ACTIVE = None
        try:
            yield
        finally:
            _ACTIVE = saved


__all__ = [
    "BOOTSTRAP_FILE_NAME",
    "BUNDLED_DISTRIBUTION",
    "BUNDLED_MODULE",
    "DEFAULT_SQLITE_LIBRARY",
    "ENVIRONMENT_VARIABLE",
    "MINIMUM_SQLITE_VERSION",
    "REQUIRED_CHECKS",
    "SQLITE_LIBRARY_CHOICES",
    "STAGED_ROOT_NAME",
    "Bootstrap",
    "SelfTest",
    "SqliteLibraryChoice",
    "SqliteLibraryStatus",
    "StagedPackage",
    "activate",
    "bootstrap_path",
    "connect",
    "current_status_document",
    "database_error_types",
    "dbapi",
    "environment_package_version",
    "error_types",
    "folder_of_database",
    "integrity_error_types",
    "operational_error_types",
    "parse_version",
    "read_bootstrap",
    "record_rollback",
    "save_library_choice",
    "self_test",
    "sqlite_version_info",
    "staged_root",
    "status",
    "update_bootstrap",
    "write_bootstrap",
]
