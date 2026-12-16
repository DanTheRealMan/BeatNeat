"""Monitor SQLite releases and keep the bundled SQLite current (0.7.95).

SQLite is updated as needed, when a new version comes out: the system monitors for updates and
updates the bundled SQLite for the user automatically, like the check for new versions of
BeatNeat.

**What is read.** Two public documents, no library data and no token:

* SQLite's download page (``https://sqlite.org/download.html``), whose comment block "Download
  product data for scripts to read" lists ``PRODUCT,<version>,<path>,<size>,<sha3>`` lines: the
  newest SQLite release (for the report only).
* The bundled package's index on PyPI (``https://pypi.org/pypi/pysqlite3/json``): the newest
  release and, for this computer, the wheel that installs on it (its URL on
  ``files.pythonhosted.org``, its size and its SHA-256).

**When.** Like the BeatNeat update check (``application/update_schedule``): setting
``update_check_schedule`` paces it (``on_request``, ``startup``, ``daily`` = the default,
``weekly``); the state is one small JSON file in the data folder (``sqlite-update-state.json``,
written atomically, shared by every process); a failed check is retried after 15 minutes,
doubling to 6 hours; a draining server checks nothing. Setting ``sqlite_auto_update``:
``automatic`` (the default: check, and install a newer bundled package for the user),
``notify`` (check and announce only) or ``off`` (no check at all).

**Updating, safely.** A source or uv installation installs a newer package **beside** the
database, never over the running one: the wheel is downloaded from ``files.pythonhosted.org``
only, its size and SHA-256 must equal PyPI's, it must be built for this Python and platform,
its members are extracted (no absolute paths, no ``..``, only the package and its
``.dist-info``) into ``sqlite-library/.staging-<id>`` and renamed to
``sqlite-library/pysqlite3-<version>``. A separate Python process then imports exactly that copy
and runs the self-test (``db/sqlite_library.self_test``: version, JSON1, a WAL database,
deterministic functions, backup, read-only URIs). Only a copy that passes is recorded in
``sqlite-library.json`` as staged; a failing one is removed and remembered as rolled back (never
tried again). The running process keeps its library: the staged copy is taken at the **next
start**, before the first connection opens (``db/sqlite_library.activate``), when no write can
be in flight; if it then fails its self-test or never confirms its start, the previous library is
used and the copy is withdrawn. Staging waits while a write runs (the server's writer readiness,
the desktop's jobs), so the update never competes with a write batch. Windows keeps a loaded
extension locked, so replacing the running package in place could not work anyway, and
``uv sync`` would undo an in-place upgrade.

A packaged (installer) build cannot install packages; it reports a newer release and the next
installer carries it: the release process refreshes the package (``scripts/
check_sqlite_package.py``, run by ``scripts/build_windows.py``; CI warns when ``uv.lock`` is
behind PyPI).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess  # nosec B404 # the self-test runs this interpreter with fixed arguments
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from beatneat import __version__
from beatneat.application.update_schedule import (
    BUSY_RETRY,
    IDLE_RECHECK,
    MINIMUM_GAP,
    SCHEDULE_INTERVALS,
    retry_delay,
    utc_now,
)
from beatneat.db import sqlite_library
from beatneat.db.sqlite_library import (
    BUNDLED_DISTRIBUTION,
    Bootstrap,
    StagedPackage,
    parse_version,
)
from beatneat.providers.http import (
    HttpRequest,
    HttpTransport,
    ProviderHttpError,
    UrllibTransport,
)

type SqliteAutoUpdate = Literal["automatic", "notify", "off"]

SQLITE_AUTO_UPDATE_CHOICES: Final[tuple[SqliteAutoUpdate, ...]] = ("automatic", "notify", "off")
SQLITE_DOWNLOAD_URL: Final = "https://sqlite.org/download.html"
PYPI_PACKAGE_URL: Final = f"https://pypi.org/pypi/{BUNDLED_DISTRIBUTION}/json"
ALLOWED_HOSTS: Final = frozenset({"sqlite.org", "www.sqlite.org", "pypi.org"})
WHEEL_HOST: Final = "files.pythonhosted.org"
STATE_FILE_NAME: Final = "sqlite-update-state.json"
STATE_FORMAT: Final = "mp3-cleaner-sqlite-update-state-v1"
MAXIMUM_STATE_BYTES: Final = 65_536
DOWNLOAD_PAGE_MAXIMUM_BYTES: Final = 512_000
PYPI_DOCUMENT_MAXIMUM_BYTES: Final = 4_000_000
WHEEL_MAXIMUM_BYTES: Final = 32_000_000
SELF_TEST_TIMEOUT_SECONDS: Final = 120.0
_USER_AGENT: Final = f"BeatNeat/{__version__} sqlite-check"
_PRODUCT_LINE = re.compile(r"^PRODUCT,(\d+\.\d+\.\d+),[^,\s]+,\d+,[0-9a-f]{64}\s*$", re.MULTILINE)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_WHEEL_NAME = re.compile(
    r"^(?P<name>[A-Za-z0-9_.]+)-(?P<version>[^-]+)(-\d[^-]*)?-(?P<python>[^-]+)-(?P<abi>[^-]+)-"
    r"(?P<platform>[^-]+)\.whl$"
)
_MAXIMUM_TEXT: Final = 600
NETWORK_NOTE: Final = (
    "SQLite checks read sqlite.org's download page and PyPI's pysqlite3 index and send no library "
    "data; an automatic update downloads the pysqlite3 wheel for this computer from "
    "files.pythonhosted.org, checks its size and SHA-256 against PyPI's, installs it beside the "
    "database and runs it from the next start only after a self-test passes. They follow "
    "update_check_schedule and sqlite_auto_update, not Network privacy (online_lookup_enabled)."
)


class SqliteUpdateError(RuntimeError):
    """A check or an update that could not complete (``kind``: network, response, policy...)."""

    def __init__(self, message: str, *, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


# --- the feed ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WheelFile:
    filename: str
    url: str
    sha256: str
    size: int

    def document(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "url": self.url,
            "sha256": self.sha256,
            "size": self.size,
        }


@dataclass(frozen=True, slots=True)
class PackageRelease:
    """The newest release of the bundled package and the newest one installable here."""

    latest_version: str | None
    latest_uploaded_at: str | None
    installable_version: str | None
    wheel: WheelFile | None

    def document(self) -> dict[str, Any]:
        return {
            "latest_version": self.latest_version,
            "latest_uploaded_at": self.latest_uploaded_at,
            "installable_version": self.installable_version,
            "wheel": None if self.wheel is None else self.wheel.document(),
        }


@dataclass(frozen=True, slots=True)
class SqliteCheckResult:
    latest_sqlite: str | None
    package: PackageRelease
    sqlite_page_problem: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "latest_sqlite": self.latest_sqlite,
            "package": self.package.document(),
            "sqlite_page_problem": self.sqlite_page_problem,
        }


def parse_sqlite_download_page(text: str) -> str | None:
    """The newest SQLite version on the download page (``None`` when it names none)."""

    versions = [parse_version(match) for match in _PRODUCT_LINE.findall(text)]
    found = [version for version in versions if version is not None]
    if not found:
        return None
    return ".".join(str(part) for part in max(found))


def python_tag() -> str:
    return f"cp{sys.version_info.major}{sys.version_info.minor}"


def platform_accepts(
    platform_tag: str,
    *,
    system: str | None = None,
    machine: str | None = None,
    glibc: str | None = None,
) -> bool:
    """Whether a wheel's platform tag installs on this computer (Windows x64/arm64, Linux
    x64/arm64 with the running glibc; macOS is not a supported desktop target). The keywords
    describe another computer (tests)."""

    system_name = system if system is not None else sys.platform
    machine_name = (machine if machine is not None else platform.machine()).lower()
    if system_name == "win32":
        if machine_name in {"amd64", "x86_64"}:
            return platform_tag == "win_amd64"
        if machine_name in {"arm64", "aarch64"}:
            return platform_tag == "win_arm64"
        return platform_tag == "win32"
    if not system_name.startswith("linux"):
        return False
    arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine_name, machine_name)
    if glibc is None:
        libc, glibc = platform.libc_ver()
        if libc != "glibc":
            return False
    running = tuple((parse_version(glibc) or (0, 0))[:2])
    for tag in platform_tag.split("."):
        match = re.fullmatch(r"manylinux_(\d+)_(\d+)_(\w+)", tag)
        if (
            match
            and match.group(3) == arch
            and (int(match.group(1)), int(match.group(2))) <= running
        ):
            return True
        if tag == f"manylinux2014_{arch}" and running >= (2, 17):
            return True
    return False


def wheel_matches(
    filename: str,
    *,
    python: str | None = None,
    accepts: Callable[[str], bool] = platform_accepts,
) -> bool:
    match = _WHEEL_NAME.match(filename)
    if match is None or match.group("name").lower() != BUNDLED_DISTRIBUTION:
        return False
    wanted = python or python_tag()
    pythons = match.group("python").split(".")
    abis = match.group("abi").split(".")
    if wanted not in pythons or not ({wanted, "abi3"} & set(abis)):
        return False
    return accepts(match.group("platform"))


def parse_pypi_document(
    document: Mapping[str, Any],
    *,
    python: str | None = None,
    accepts: Callable[[str], bool] = platform_accepts,
) -> PackageRelease:
    """The newest release and the newest release with a wheel for this computer."""

    releases = document.get("releases")
    if not isinstance(releases, Mapping):
        raise SqliteUpdateError("PyPI's package index has no release list.", kind="response")
    dated: list[tuple[tuple[int, ...], str, list[Mapping[str, Any]]]] = []
    for version, files in releases.items():
        parsed = parse_version(version)
        if parsed is None or not isinstance(files, list):
            continue
        live = [item for item in files if isinstance(item, Mapping) and not item.get("yanked")]
        if live:
            dated.append((parsed, str(version), live))
    if not dated:
        return PackageRelease(None, None, None, None)
    dated.sort(key=lambda item: item[0], reverse=True)
    latest = dated[0]
    latest_uploaded = latest[2][0].get("upload_time_iso_8601") or latest[2][0].get("upload_time")
    for _parsed, version, files in dated:
        for item in files:
            wheel = _wheel(item, python=python, accepts=accepts)
            if wheel is not None:
                return PackageRelease(
                    latest[1],
                    str(latest_uploaded)[:40] if latest_uploaded else None,
                    version,
                    wheel,
                )
    return PackageRelease(
        latest[1], str(latest_uploaded)[:40] if latest_uploaded else None, None, None
    )


def _wheel(
    item: Mapping[str, Any], *, python: str | None, accepts: Callable[[str], bool]
) -> WheelFile | None:
    filename = item.get("filename")
    url = item.get("url")
    digests = item.get("digests")
    size = item.get("size")
    if (
        item.get("packagetype") != "bdist_wheel"
        or not isinstance(filename, str)
        or not isinstance(url, str)
        or not isinstance(digests, Mapping)
        or not isinstance(size, int)
        or isinstance(size, bool)
    ):
        return None
    sha256 = digests.get("sha256")
    if not isinstance(sha256, str) or not _SHA256.match(sha256):
        return None
    if not wheel_url_permitted(url) or not url.endswith("/" + filename):
        return None
    if size < 1 or size > WHEEL_MAXIMUM_BYTES:
        return None
    if not wheel_matches(filename, python=python, accepts=accepts):
        return None
    return WheelFile(filename, url, sha256, size)


def wheel_url_permitted(url: str) -> bool:
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and (parts.hostname or "").lower() == WHEEL_HOST
        and parts.port is None
        and not parts.query
        and not parts.fragment
        and ".." not in parts.path.split("/")
    )


class SqliteReleaseChecker:
    """Reads the two documents (``transport``: a fake in tests; never a library value sent)."""

    def __init__(
        self,
        transport: HttpTransport | None = None,
        *,
        python: str | None = None,
        accepts: Callable[[str], bool] = platform_accepts,
    ) -> None:
        self._transport = transport or UrllibTransport(maximum_body_bytes=WHEEL_MAXIMUM_BYTES)
        self._python = python
        self._accepts = accepts

    def _get(self, url: str, maximum: int, is_cancelled: Callable[[], bool] | None = None) -> bytes:
        host = (urlsplit(url).hostname or "").lower()
        if host not in ALLOWED_HOSTS and host != WHEEL_HOST:
            raise SqliteUpdateError(
                "Refused a host outside the SQLite update allowlist.", kind="policy"
            )
        request = HttpRequest(
            method="GET",
            url=url,
            headers={"User-Agent": _USER_AGENT, "Accept": "*/*"},
            body=None,
            timeout=30.0,
            maximum_response_bytes=maximum,
            is_cancelled=is_cancelled,
        )
        try:
            response = self._transport.send(request)
        except ProviderHttpError as exc:
            raise SqliteUpdateError(
                f"{host} could not be reached ({exc.failure_kind}).", kind="network"
            ) from exc
        except OSError as exc:
            raise SqliteUpdateError(f"{host} could not be reached.", kind="network") from exc
        if response.status != 200:
            raise SqliteUpdateError(f"{host} answered HTTP {response.status}.", kind="network")
        if len(response.body) > maximum:
            raise SqliteUpdateError(f"{host} sent more than expected.", kind="response")
        return response.body

    def check(self, *, is_cancelled: Callable[[], bool] | None = None) -> SqliteCheckResult:
        body = self._get(PYPI_PACKAGE_URL, PYPI_DOCUMENT_MAXIMUM_BYTES, is_cancelled)
        try:
            document = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise SqliteUpdateError("PyPI's package index is not JSON.", kind="response") from exc
        if not isinstance(document, Mapping):
            raise SqliteUpdateError("PyPI's package index is not an object.", kind="response")
        package = parse_pypi_document(document, python=self._python, accepts=self._accepts)
        latest_sqlite: str | None = None
        problem: str | None = None
        try:
            page = self._get(SQLITE_DOWNLOAD_URL, DOWNLOAD_PAGE_MAXIMUM_BYTES, is_cancelled)
            latest_sqlite = parse_sqlite_download_page(page.decode("utf-8", "replace"))
            if latest_sqlite is None:
                problem = "sqlite.org's download page lists no product version"
        except SqliteUpdateError as exc:
            problem = str(exc)
        return SqliteCheckResult(latest_sqlite, package, problem)

    def download(
        self, wheel: WheelFile, *, is_cancelled: Callable[[], bool] | None = None
    ) -> bytes:
        if not wheel_url_permitted(wheel.url):
            raise SqliteUpdateError(
                "Refused a wheel address outside PyPI's file host.", kind="policy"
            )
        body = self._get(wheel.url, min(WHEEL_MAXIMUM_BYTES, wheel.size), is_cancelled)
        if len(body) != wheel.size:
            raise SqliteUpdateError("The downloaded wheel has the wrong size.", kind="integrity")
        if hashlib.sha256(body).hexdigest() != wheel.sha256:
            raise SqliteUpdateError(
                "The downloaded wheel's SHA-256 differs from PyPI's.", kind="integrity"
            )
        return body


# --- state ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SqliteUpdateState:
    attempted_at: datetime | None = None
    checked_at: datetime | None = None
    trigger: str | None = None
    result: SqliteCheckResult | None = None
    failures: int = 0
    failed_at: datetime | None = None
    failure: str | None = None
    # The last update attempt: version, outcome (staged, self_test_failed, download_failed,
    # deferred_writes, packaged, ...), when, detail.
    stage: Mapping[str, str] | None = None
    problem: str | None = None


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat()


def _time(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _text(value: object) -> str | None:
    return value[:_MAXIMUM_TEXT] if isinstance(value, str) else None


def _version_text(value: object) -> str | None:
    return value if parse_version(value) is not None else None  # type: ignore[return-value]


def _result_from(value: object) -> SqliteCheckResult | None:
    if not isinstance(value, Mapping):
        return None
    package = value.get("package")
    if not isinstance(package, Mapping):
        return None
    wheel_value = package.get("wheel")
    wheel: WheelFile | None = None
    if isinstance(wheel_value, Mapping):
        filename = wheel_value.get("filename")
        url = wheel_value.get("url")
        sha256 = wheel_value.get("sha256")
        size = wheel_value.get("size")
        if (
            isinstance(filename, str)
            and isinstance(url, str)
            and wheel_url_permitted(url)
            and isinstance(sha256, str)
            and _SHA256.match(sha256)
            and isinstance(size, int)
            and not isinstance(size, bool)
            and 0 < size <= WHEEL_MAXIMUM_BYTES
        ):
            wheel = WheelFile(filename, url, sha256, size)
    return SqliteCheckResult(
        latest_sqlite=_version_text(value.get("latest_sqlite")),
        package=PackageRelease(
            latest_version=_version_text(package.get("latest_version")),
            latest_uploaded_at=_text(package.get("latest_uploaded_at")),
            installable_version=_version_text(package.get("installable_version")),
            wheel=wheel,
        ),
        sqlite_page_problem=_text(value.get("sqlite_page_problem")),
    )


class SqliteUpdateStateStore:
    """``sqlite-update-state.json`` in the data folder (``None``: memory only)."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._memory: SqliteUpdateState | None = None
        self.last_write_error: str | None = None

    def load(self) -> SqliteUpdateState:
        with self._lock:
            return self._load_locked()

    def _load_locked(self) -> SqliteUpdateState:
        stored = SqliteUpdateState(problem="missing") if self.path is None else _read(self.path)
        remembered = self._memory
        if remembered is None:
            return stored
        stored_at = stored.attempted_at or datetime.min.replace(tzinfo=UTC)
        remembered_at = remembered.attempted_at or datetime.min.replace(tzinfo=UTC)
        return stored if stored_at > remembered_at else remembered

    def change(self, update: Callable[[SqliteUpdateState], SqliteUpdateState]) -> SqliteUpdateState:
        with self._lock:
            state = update(replace(self._load_locked(), problem=None))
            self._memory = state
            if self.path is not None:
                try:
                    _write(self.path, state)
                except OSError as exc:
                    self.last_write_error = type(exc).__name__
                else:
                    self.last_write_error = None
            return state

    def record_success(
        self, result: SqliteCheckResult, *, at: datetime, trigger: str
    ) -> SqliteUpdateState:
        return self.change(
            lambda previous: replace(
                previous,
                attempted_at=at,
                checked_at=at,
                trigger=trigger,
                result=result,
                failures=0,
                failed_at=None,
                failure=None,
            )
        )

    def record_failure(self, failure: str, *, at: datetime) -> SqliteUpdateState:
        return self.change(
            lambda previous: replace(
                previous,
                attempted_at=at,
                failures=min(previous.failures + 1, 1_000_000),
                failed_at=at,
                failure=failure[:_MAXIMUM_TEXT],
            )
        )

    def record_stage(
        self, version: str | None, outcome: str, *, at: datetime, detail: str = ""
    ) -> SqliteUpdateState:
        entry = {
            "version": version or "",
            "outcome": outcome,
            "at": at.astimezone(UTC).isoformat(),
            "detail": detail[:_MAXIMUM_TEXT],
        }
        return self.change(lambda previous: replace(previous, stage=entry))


def _read(path: Path) -> SqliteUpdateState:
    try:
        if path.is_symlink():
            return SqliteUpdateState(problem="unreadable")
        if path.stat().st_size > MAXIMUM_STATE_BYTES:
            return SqliteUpdateState(problem="unreadable")
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return SqliteUpdateState(problem="missing")
    except (OSError, ValueError):
        return SqliteUpdateState(problem="unreadable")
    if not isinstance(document, Mapping) or document.get("format") != STATE_FORMAT:
        return SqliteUpdateState(problem="unreadable")
    failures = document.get("failures")
    stage = document.get("stage")
    return SqliteUpdateState(
        attempted_at=_time(document.get("attempted_at")),
        checked_at=_time(document.get("checked_at")),
        trigger=_text(document.get("trigger")),
        result=_result_from(document.get("result")),
        failures=failures if isinstance(failures, int) and 0 <= failures <= 1_000_000 else 0,
        failed_at=_time(document.get("failed_at")),
        failure=_text(document.get("failure")),
        stage=(
            {str(key): str(value)[:_MAXIMUM_TEXT] for key, value in stage.items()}
            if isinstance(stage, Mapping)
            else None
        ),
    )


def _write(path: Path, state: SqliteUpdateState) -> None:
    document = {
        "format": STATE_FORMAT,
        "written_by": __version__,
        "attempted_at": _iso(state.attempted_at),
        "checked_at": _iso(state.checked_at),
        "trigger": state.trigger,
        "result": None if state.result is None else state.result.document(),
        "failures": state.failures,
        "failed_at": _iso(state.failed_at),
        "failure": state.failure,
        "stage": None if state.stage is None else dict(state.stage),
    }
    payload = (json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(
        "utf-8"
    )
    if len(payload) > MAXIMUM_STATE_BYTES:
        raise OSError("The SQLite update state exceeded its size limit.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)


# --- when -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SqliteCheckPlan:
    due_at: datetime | None
    # off, on_request, never_checked, interval, retry_after_failure, startup, startup_done,
    # at_next_start
    reason: str


def plan_next_sqlite_check(
    schedule: str,
    auto_update: str,
    state: SqliteUpdateState,
    *,
    started_at: datetime | None,
    now: datetime,
) -> SqliteCheckPlan:
    """The next scheduled SQLite check (pure; the update check's rules, ``off`` checks never)."""

    if auto_update == "off":
        return SqliteCheckPlan(None, "off")
    if schedule not in SCHEDULE_INTERVALS and schedule != "startup":
        return SqliteCheckPlan(None, "on_request")
    checked = None if state.checked_at is None else min(state.checked_at, now)
    failed = None if state.failures < 1 or state.failed_at is None else min(state.failed_at, now)
    if failed is not None and checked is not None and failed < checked:
        failed = None
    retry_at = None if failed is None else failed + retry_delay(state.failures)
    if schedule == "startup":
        if started_at is None:
            return SqliteCheckPlan(None, "at_next_start")
        if checked is not None and checked >= started_at:
            return SqliteCheckPlan(None, "startup_done")
        if retry_at is not None and failed is not None and failed >= started_at:
            return SqliteCheckPlan(retry_at, "retry_after_failure")
        return SqliteCheckPlan(started_at, "startup")
    interval = SCHEDULE_INTERVALS[schedule]
    due, reason = (
        ((started_at or now), "never_checked")
        if checked is None
        else (checked + interval, "interval")
    )
    if retry_at is not None and retry_at > due:
        return SqliteCheckPlan(retry_at, "retry_after_failure")
    return SqliteCheckPlan(due, reason)


# --- updating ---------------------------------------------------------------------------------

type InstallKind = Literal["source", "packaged"]


def install_kind() -> InstallKind:
    """``packaged`` for a frozen (installer) build, which cannot install packages."""

    return "packaged" if getattr(sys, "frozen", False) else "source"


def newer_installable(
    result: SqliteCheckResult | None,
    *,
    running_package: str | None,
    environment_package: str | None,
    staged: StagedPackage | None,
    rolled_back: frozenset[str],
) -> str | None:
    """The installable package version newer than everything this computer already has."""

    if result is None or result.package.wheel is None:
        return None
    version = result.package.installable_version
    parsed = parse_version(version)
    if parsed is None or version is None or version in rolled_back:
        return None
    have = [parse_version(running_package), parse_version(environment_package)]
    if staged is not None:
        have.append(parse_version(staged.version))
    known = [item for item in have if item is not None]
    if known and parsed <= max(known):
        return None
    return version


_SELF_TEST_PROGRAM: Final = """
import json, sys
from pathlib import Path
staged = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(staged))
try:
    import pysqlite3.dbapi2 as module
    origin = Path(module.__file__).resolve()
    if staged not in origin.parents:
        raise ImportError("the staged copy was not the one imported")
    from beatneat.db.sqlite_library import self_test
    result = self_test(module, work_dir=Path(sys.argv[2]))
    print(json.dumps({"ok": True, "result": result.document()}))
except Exception as exc:
    print(json.dumps({"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:300]}))
"""


def subprocess_self_test(directory: Path, work_dir: Path) -> dict[str, Any]:
    """Import exactly the staged copy in a separate Python and run the self-test there."""

    environment = {
        key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")
    }
    completed = subprocess.run(  # nosec B603 # this interpreter, fixed program, no shell
        [sys.executable, "-I", "-c", _SELF_TEST_PROGRAM, str(directory), str(work_dir)],
        capture_output=True,
        text=True,
        timeout=SELF_TEST_TIMEOUT_SECONDS,
        check=False,
        env=environment,
        cwd=str(work_dir),
    )
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    if completed.returncode != 0 or not lines:
        return {"ok": False, "error": f"the self-test process ended with {completed.returncode}"}
    try:
        document = json.loads(lines[-1])
    except ValueError:
        return {"ok": False, "error": "the self-test printed no result"}
    return document if isinstance(document, dict) else {"ok": False, "error": "no result"}


def _extract_wheel(payload: bytes, version: str, target: Path) -> None:
    """Extract the package and its ``.dist-info`` only (no absolute paths, links or ``..``)."""

    allowed = (f"{BUNDLED_DISTRIBUTION}/", f"{BUNDLED_DISTRIBUTION}-{version}.dist-info/")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        members = archive.infolist()
        if not any(member.filename == f"{BUNDLED_DISTRIBUTION}/dbapi2.py" for member in members):
            raise SqliteUpdateError("The wheel holds no pysqlite3 module.", kind="integrity")
        total = 0
        for member in members:
            name = member.filename
            parts = name.split("/")
            if (
                name.startswith(("/", "\\"))
                or "\\" in name
                or ":" in name
                or ".." in parts
                or not name.startswith(allowed)
            ):
                raise SqliteUpdateError(
                    f"The wheel holds an unexpected member {name!r}.", kind="integrity"
                )
            mode = (member.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise SqliteUpdateError("The wheel holds a symbolic link.", kind="integrity")
            total += member.file_size
            if total > 4 * WHEEL_MAXIMUM_BYTES:
                raise SqliteUpdateError("The wheel expands beyond its limit.", kind="integrity")
        for member in members:
            if member.is_dir():
                continue
            destination = target.joinpath(*member.filename.split("/"))
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, destination.open("xb") as handle:
                shutil.copyfileobj(source, handle)


@dataclass(frozen=True, slots=True)
class StageOutcome:
    version: str | None
    outcome: str  # staged, self_test_failed, download_failed, integrity_failed, packaged, ...
    detail: str = ""
    sqlite_version: str | None = None


def stage_update(
    *,
    folder: Path,
    version: str,
    wheel: WheelFile,
    download: Callable[[WheelFile], bytes],
    self_test_runner: Callable[[Path, Path], Mapping[str, Any]] = subprocess_self_test,
    kind: InstallKind | None = None,
    now: Callable[[], datetime] = utc_now,
) -> StageOutcome:
    """Download, verify, extract and self-test ``version`` beside the database (see the module
    text); record it as staged for the next start, or roll it back."""

    if (kind or install_kind()) == "packaged":
        return StageOutcome(
            version,
            "packaged",
            "An installer build cannot install packages; the next BeatNeat installer "
            "carries the newer SQLite.",
        )
    try:
        payload = download(wheel)
    except SqliteUpdateError as exc:
        return StageOutcome(version, f"{exc.kind}_failed", str(exc))
    root = sqlite_library.staged_root(folder)
    staging = root / f".staging-{uuid4().hex}"
    final = root / f"{BUNDLED_DISTRIBUTION}-{version}"
    try:
        staging.mkdir(parents=True)
        _extract_wheel(payload, version, staging)
    except SqliteUpdateError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return StageOutcome(version, "integrity_failed", str(exc))
    except (OSError, zipfile.BadZipFile) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return StageOutcome(
            version, "integrity_failed", f"The wheel could not be extracted ({exc})."
        )
    work = root / f".self-test-{uuid4().hex}"
    try:
        work.mkdir(parents=True)
        report = self_test_runner(staging, work)
    except (OSError, subprocess.SubprocessError) as exc:
        report = {"ok": False, "error": f"the self-test could not run ({type(exc).__name__})"}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    result = report.get("result") if isinstance(report, Mapping) else None
    passed = bool(
        isinstance(report, Mapping)
        and report.get("ok")
        and isinstance(result, Mapping)
        and result.get("passed") is True
    )
    if not passed:
        shutil.rmtree(staging, ignore_errors=True)
        failure = (
            str(result.get("failure"))
            if isinstance(result, Mapping) and result.get("failure")
            else str(report.get("error", "the self-test failed"))
        )
        with contextlib.suppress(OSError):
            sqlite_library.record_rollback(folder, version, f"self-test before staging: {failure}")
        return StageOutcome(version, "self_test_failed", failure[:_MAXIMUM_TEXT])
    sqlite_version = str(result.get("sqlite_version")) if isinstance(result, Mapping) else None
    try:
        if final.exists():
            shutil.rmtree(final)
        os.replace(staging, final)
    except OSError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return StageOutcome(version, "install_failed", f"The package could not be placed ({exc}).")
    staged = StagedPackage(
        version=version,
        directory=final.name,
        sqlite_version=sqlite_version if parse_version(sqlite_version) else None,
        verified_at=now().astimezone(UTC).isoformat(),
        wheel=wheel.filename,
        sha256=wheel.sha256,
    )

    def record(current: Bootstrap) -> Bootstrap:
        previous = current.staged if current.staged and current.staged.version != version else None
        return replace(current, staged=staged, previous=previous, activation_pending=None)

    bootstrap = sqlite_library.update_bootstrap(folder, record)
    _prune(
        root,
        keep={staged.directory, *([bootstrap.previous.directory] if bootstrap.previous else [])},
    )
    return StageOutcome(
        version,
        "staged",
        f"{BUNDLED_DISTRIBUTION} {version} (SQLite {sqlite_version}) passed its self-test and runs "
        "from the next start.",
        sqlite_version=staged.sqlite_version,
    )


def _prune(root: Path, *, keep: set[str]) -> None:
    """Remove older staged copies this feature created (never anything else)."""

    with contextlib.suppress(OSError):
        for child in root.iterdir():
            if not child.is_dir() or child.name in keep:
                continue
            if child.name.startswith(f"{BUNDLED_DISTRIBUTION}-") or child.name.startswith(
                (".staging-", ".self-test-")
            ):
                shutil.rmtree(child, ignore_errors=True)


# --- the service both the server and the desktop use --------------------------------------------


class SqliteUpdates:
    """Check, record and (``automatic``) stage; ``idle`` says no write is in flight."""

    def __init__(
        self,
        *,
        store: SqliteUpdateStateStore,
        folder: Path | None,
        checker_factory: Callable[[], SqliteReleaseChecker] = SqliteReleaseChecker,
        kind: Callable[[], InstallKind] = install_kind,
        now: Callable[[], datetime] = utc_now,
        stager: Callable[..., StageOutcome] = stage_update,
    ) -> None:
        self.store = store
        self.folder = folder
        self._checker_factory = checker_factory
        self._kind = kind
        self._now = now
        self._stager = stager
        self._lock = threading.Lock()

    def check(
        self,
        *,
        auto_update: str,
        idle: Callable[[], bool],
        trigger: str = "manual",
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Check now, record the result and, under ``automatic``, stage a newer package."""

        with self._lock:
            checker = self._checker_factory()
            try:
                result = checker.check(is_cancelled=is_cancelled)
            except SqliteUpdateError as exc:
                self.store.record_failure(f"{exc} [{exc.kind}]", at=self._now())
                raise
            except Exception as exc:
                self.store.record_failure(
                    f"SQLite check failed [{type(exc).__name__}]", at=self._now()
                )
                raise SqliteUpdateError("The SQLite check failed.", kind="network") from exc
            self.store.record_success(result, at=self._now(), trigger=trigger)
            stage = self._maybe_stage(result, checker, auto_update=auto_update, idle=idle)
            return {"result": result.document(), "stage": stage}

    def retry_deferred_stage(
        self, *, auto_update: str, idle: Callable[[], bool]
    ) -> dict[str, Any] | None:
        """Stage the last check's newer package once writes have finished (no network check)."""

        state = self.store.load()
        if state.stage is None or state.stage.get("outcome") != "deferred_writes":
            return None
        with self._lock:
            return self._maybe_stage(
                state.result, self._checker_factory(), auto_update=auto_update, idle=idle
            )

    def _maybe_stage(
        self,
        result: SqliteCheckResult | None,
        checker: SqliteReleaseChecker,
        *,
        auto_update: str,
        idle: Callable[[], bool],
    ) -> dict[str, Any] | None:
        if self.folder is None or result is None:
            return None
        status = sqlite_library.status()
        bootstrap = sqlite_library.read_bootstrap(self.folder)
        version = newer_installable(
            result,
            running_package=status.package_version,
            environment_package=sqlite_library.environment_package_version(),
            staged=bootstrap.staged,
            rolled_back=sqlite_library.rolled_back_versions(bootstrap),
        )
        if version is None or result.package.wheel is None:
            return None
        at = self._now()
        if auto_update != "automatic":
            self.store.record_stage(
                version,
                "notify_only",
                at=at,
                detail="the SQLite update setting is set to Notify only",
            )
            return {"version": version, "outcome": "notify_only"}
        if self._kind() == "packaged":
            outcome = StageOutcome(
                version,
                "packaged",
                "An installer build cannot install packages; the next installer carries it.",
            )
        elif not idle():
            outcome = StageOutcome(
                version,
                "deferred_writes",
                "A write is running; the update is installed when no write is in flight.",
            )
        else:
            wheel = result.package.wheel
            outcome = self._stager(
                folder=self.folder,
                version=version,
                wheel=wheel,
                download=lambda item: checker.download(item),
            )
        self.store.record_stage(version, outcome.outcome, at=at, detail=outcome.detail)
        return {
            "version": outcome.version,
            "outcome": outcome.outcome,
            "detail": outcome.detail,
            "sqlite_version": outcome.sqlite_version,
        }


def status_document(
    *,
    store: SqliteUpdateStateStore,
    folder: Path | None,
    schedule: str,
    auto_update: str,
    scheduler: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Running SQLite, the bundled package, the latest available, the update state (no network)."""

    current = now or utc_now()
    state = store.load()
    library = sqlite_library.current_status_document(folder)
    started_at = None
    if scheduler is not None and scheduler.get("running"):
        started_at = _time(scheduler.get("started_at"))
    plan = plan_next_sqlite_check(schedule, auto_update, state, started_at=started_at, now=current)
    bootstrap = sqlite_library.read_bootstrap(folder)
    result = state.result
    status = sqlite_library.status()
    newer = newer_installable(
        result,
        running_package=status.package_version,
        environment_package=sqlite_library.environment_package_version(),
        staged=bootstrap.staged,
        rolled_back=sqlite_library.rolled_back_versions(bootstrap),
    )
    latest_sqlite = None if result is None else result.latest_sqlite
    sqlite_newer = bool(
        latest_sqlite
        and parse_version(latest_sqlite)
        and parse_version(status.sqlite_version)
        and parse_version(latest_sqlite) > parse_version(status.sqlite_version)  # type: ignore[operator]
    )
    staged_next = library.get("staged_for_next_start")
    return {
        "running": {
            "sqlite_version": library["sqlite_version"],
            "library": library["active"],
            "module": library["module"],
            "package": BUNDLED_DISTRIBUTION,
            "package_version": library["package_version"],
            "package_location": library["package_location"],
            "python_sqlite_version": library["python_sqlite_version"],
            "fallback_reason": library["fallback_reason"],
            "self_test": library["self_test"],
        },
        "library": library,
        "latest_sqlite": latest_sqlite,
        "latest_package": None if result is None else result.package.latest_version,
        "installable_package": None if result is None else result.package.installable_version,
        "sqlite_newer_than_running": sqlite_newer,
        "package_update_available": newer is not None,
        "staged_for_next_start": staged_next,
        "restart_needed": bool(staged_next) or bool(library.get("pending_restart")),
        "auto_update": auto_update,
        "schedule": schedule,
        "install_kind": install_kind(),
        "scheduler": dict(scheduler) if scheduler is not None else {"running": False},
        "last_check_at": _iso(state.checked_at),
        "last_check_trigger": state.trigger,
        "last_attempt_at": _iso(state.attempted_at),
        "last_failure": (
            {
                "at": _iso(state.failed_at),
                "kind": state.failure,
                "consecutive_failures": state.failures,
            }
            if state.failures > 0
            else None
        ),
        "last_update": None if state.stage is None else dict(state.stage),
        "next_check_at": _iso(plan.due_at),
        "next_check_reason": plan.reason,
        "state": "ok" if state.problem is None else state.problem,
        "notice": notice_text(
            running=str(library["sqlite_version"]),
            latest_sqlite=latest_sqlite,
            newer_package=newer,
            staged=staged_next if isinstance(staged_next, Mapping) else None,
            auto_update=auto_update,
            kind=install_kind(),
            last_update=state.stage,
            fallback_reason=library.get("fallback_reason"),
        ),
        "network": NETWORK_NOTE,
    }


def notice_text(
    *,
    running: str,
    latest_sqlite: str | None,
    newer_package: str | None,
    staged: Mapping[str, Any] | None,
    auto_update: str,
    kind: str,
    last_update: Mapping[str, str] | None,
    fallback_reason: object = None,
) -> str | None:
    """One sentence for the update-check notice, or ``None`` when there is nothing to say."""

    if fallback_reason:
        return f"SQLite runs on Python's own library ({running}): {fallback_reason}."
    if staged:
        return (
            f"SQLite update ready: {BUNDLED_DISTRIBUTION} {staged.get('version')} (SQLite "
            f"{staged.get('sqlite_version') or 'newer'}) passed its self-test and runs after the "
            "next restart."
        )
    if newer_package is None:
        return None
    newest = f"SQLite {latest_sqlite}" if latest_sqlite else "a newer SQLite"
    if kind == "packaged":
        return (
            f"{newest} is available (running {running}); the next BeatNeat installer carries "
            f"{BUNDLED_DISTRIBUTION} {newer_package}."
        )
    if auto_update == "automatic":
        outcome = (last_update or {}).get("outcome")
        if outcome == "deferred_writes":
            return (
                f"{BUNDLED_DISTRIBUTION} {newer_package} ({newest}) is installed automatically "
                "once no write is running."
            )
        if outcome and outcome not in {"staged", "notify_only"}:
            return (
                f"{BUNDLED_DISTRIBUTION} {newer_package} could not be installed ({outcome}); "
                f"SQLite {running} keeps running."
            )
        return f"{BUNDLED_DISTRIBUTION} {newer_package} ({newest}) is installed at the next check."
    return (
        f"{newest} is available: {BUNDLED_DISTRIBUTION} {newer_package} (running SQLite "
        f"{running}). You chose Notify only for SQLite updates."
    )


# --- the scheduler (the API server's and the desktop's background thread) -----------------------


class SqliteUpdateMonitor:
    """Run due SQLite checks on a daemon thread; ``paused`` (draining) defers them and ``idle``
    (no write in flight) gates the staging of an update."""

    def __init__(
        self,
        *,
        updates: SqliteUpdates,
        read_settings: Callable[[], tuple[str, str]],
        idle: Callable[[], bool],
        paused: Callable[[], bool] = lambda: False,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        report: Callable[[str], None] | None = None,
        where: str = "api_server",
        first_delay_seconds: float = 0.0,
    ) -> None:
        self.updates = updates
        self._read_settings = read_settings
        self._idle = idle
        self._paused = paused
        self._now = now
        self._monotonic = monotonic
        self._report = report
        self.where = where
        self._first_delay = max(0.0, float(first_delay_seconds))
        self.started_at: datetime | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._last_attempt: float | None = None
        self.last_outcome: str | None = None
        self.checks_run = 0

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive() and not self._stop.is_set()

    def start(self) -> None:
        if self._thread is not None:
            return
        self.started_at = self._now()
        self._thread = threading.Thread(
            target=self._loop, name="mp3-cleaner-sqlite-check", daemon=True
        )
        self._thread.start()

    def stop(self, *, timeout: float = 5.0) -> bool:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is None or thread is threading.current_thread():
            return True
        thread.join(max(0.0, timeout))
        return not thread.is_alive()

    def wake(self) -> None:
        self._wake.set()

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "where": self.where,
            "started_at": _iso(self.started_at),
            "checks_run": self.checks_run,
            "last_outcome": self.last_outcome,
        }

    def _loop(self) -> None:
        if self._first_delay > 0:
            self._wake.wait(self._first_delay)
            self._wake.clear()
        while not self._stop.is_set():
            try:
                delay = self.step()
            except Exception as exc:  # never let the thread die silently
                self.last_outcome = f"monitor error [{type(exc).__name__}]"
                delay = BUSY_RETRY.total_seconds()
            self._wake.wait(max(0.5, delay))
            self._wake.clear()

    def step(self) -> float:
        """Decide once: retry a deferred update, run the due check, or wait."""

        if self._stop.is_set():
            return 0.0
        try:
            schedule, auto_update = self._read_settings()
        except Exception:
            self.last_outcome = "settings unreadable; trying again in 5 minutes"
            return BUSY_RETRY.total_seconds()
        if auto_update == "automatic" and not self._paused() and self._idle():
            staged = self.updates.retry_deferred_stage(auto_update=auto_update, idle=self._idle)
            if staged is not None:
                self.last_outcome = f"update {staged.get('outcome')}"
                self._say_stage(staged)
        now = self._now()
        plan = plan_next_sqlite_check(
            schedule, auto_update, self.updates.store.load(), started_at=self.started_at, now=now
        )
        deferred = (self.updates.store.load().stage or {}).get("outcome") == "deferred_writes"
        if plan.due_at is None:
            return BUSY_RETRY.total_seconds() if deferred else IDLE_RECHECK.total_seconds()
        remaining = (plan.due_at - now).total_seconds()
        if remaining > 0:
            limit = BUSY_RETRY if deferred else IDLE_RECHECK
            return min(remaining, limit.total_seconds())
        if self._paused():
            self.last_outcome = "deferred while the server drains"
            return BUSY_RETRY.total_seconds()
        if self._last_attempt is not None:
            since = self._monotonic() - self._last_attempt
            if since < MINIMUM_GAP.total_seconds():
                return MINIMUM_GAP.total_seconds() - since
        self._last_attempt = self._monotonic()
        self.checks_run += 1
        try:
            outcome = self.updates.check(
                auto_update=auto_update,
                idle=self._idle,
                trigger="scheduled",
                is_cancelled=self._stop.is_set,
            )
        except SqliteUpdateError as exc:
            self.last_outcome = f"failed: {exc} [{exc.kind}]"
            return 0.0
        stage = outcome.get("stage")
        self.last_outcome = "checked" if not stage else f"update {stage.get('outcome')}"
        if stage:
            self._say_stage(stage)
        return 0.0

    def _say_stage(self, stage: Mapping[str, Any]) -> None:
        if self._report is None:
            return
        with contextlib.suppress(Exception):
            self._report(
                f"SQLite update {stage.get('version')}: {stage.get('outcome')} "
                f"{stage.get('detail') or ''}".strip()
            )


def saved_sqlite_settings(database_path: Path) -> tuple[str, str]:
    """The saved ``update_check_schedule`` and ``sqlite_auto_update`` (read-only; the terminal
    opens no writer); the defaults when the database or the settings are absent."""

    from beatneat.application.update_schedule import (
        UPDATE_CHECK_SCHEDULES,
        saved_settings_document,
    )

    document = saved_settings_document(database_path) or {}
    schedule = document.get("update_check_schedule")
    auto_update = document.get("sqlite_auto_update")
    return (
        schedule if schedule in UPDATE_CHECK_SCHEDULES else "daily",
        auto_update if auto_update in SQLITE_AUTO_UPDATE_CHOICES else "automatic",
    )


SQLITE_UPDATE_RETRY: Final = timedelta(minutes=5)

__all__ = [
    "NETWORK_NOTE",
    "PYPI_PACKAGE_URL",
    "SQLITE_AUTO_UPDATE_CHOICES",
    "SQLITE_DOWNLOAD_URL",
    "STATE_FILE_NAME",
    "PackageRelease",
    "SqliteAutoUpdate",
    "SqliteCheckPlan",
    "SqliteCheckResult",
    "SqliteReleaseChecker",
    "SqliteUpdateError",
    "SqliteUpdateMonitor",
    "SqliteUpdateState",
    "SqliteUpdateStateStore",
    "SqliteUpdates",
    "StageOutcome",
    "WheelFile",
    "install_kind",
    "newer_installable",
    "notice_text",
    "parse_pypi_document",
    "parse_sqlite_download_page",
    "plan_next_sqlite_check",
    "platform_accepts",
    "python_tag",
    "saved_sqlite_settings",
    "stage_update",
    "status_document",
    "subprocess_self_test",
    "wheel_matches",
    "wheel_url_permitted",
]
