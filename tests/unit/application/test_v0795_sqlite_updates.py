"""Monitoring SQLite releases and updating the bundled SQLite (0.7.95).

The goal: the application monitors SQLite releases and updates the bundled SQLite for the
user, as it checks for new versions of BeatNeat. No test touches the network:
the release feed (sqlite.org's download page, PyPI's pysqlite3 index, the wheel) is a fake
transport, and the staged package is a wheel built here around Python's own ``sqlite3``.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sqlite3
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import sqlite_updates
from beatneat.application.sqlite_updates import (
    PYPI_PACKAGE_URL,
    SQLITE_DOWNLOAD_URL,
    PackageRelease,
    SqliteCheckResult,
    SqliteReleaseChecker,
    SqliteUpdateError,
    SqliteUpdateMonitor,
    SqliteUpdates,
    SqliteUpdateStateStore,
    StageOutcome,
    WheelFile,
    newer_installable,
    notice_text,
    parse_pypi_document,
    parse_sqlite_download_page,
    plan_next_sqlite_check,
    platform_accepts,
    stage_update,
    status_document,
    wheel_matches,
    wheel_url_permitted,
)
from beatneat.db import sqlite_library
from beatneat.db.sqlite_library import Bootstrap, StagedPackage
from beatneat.providers.http import HttpRequest, HttpResponse, ProviderHttpError

_NOW = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
_FILES = "https://files.pythonhosted.org/packages/aa/bb"

_DOWNLOAD_PAGE = """<html><body>
<!-- Download product data for scripts to read
PRODUCT,VERSION,RELATIVE-URL,SIZE-IN-BYTES,SHA3-HASH
PRODUCT,3.54.1,2026/sqlite-amalgamation-3540100.zip,2990966,{h}
PRODUCT,3.54.1,2026/sqlite-autoconf-3540100.tar.gz,3332984,{h}
PRODUCT,3.53.4,2026/sqlite-old-3530400.zip,1,{h}
-->
</body></html>""".format(h="9" * 64)


def _file(version: str, platform: str, *, python: str = "cp312", **extra: object) -> dict:
    filename = f"pysqlite3-{version}-{python}-{python}-{platform}.whl"
    document = {
        "filename": filename,
        "url": f"{_FILES}/{filename}",
        "digests": {"sha256": "a" * 64},
        "size": 900_000,
        "packagetype": "bdist_wheel",
        "upload_time_iso_8601": f"2026-10-0{len(version) % 9}T00:00:00Z",
    }
    document.update(extra)
    return document


def _pypi(**releases: list[dict]) -> dict:
    return {"info": {"name": "pysqlite3"}, "releases": releases}


def _windows(tag: str) -> bool:
    return platform_accepts(tag, system="win32", machine="AMD64")


class _Transport:
    def __init__(self, routes: dict[str, bytes | Exception | int]) -> None:
        self.routes = routes
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        answer = self.routes[request.url]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return HttpResponse(status=answer, headers={}, body=b"")
        return HttpResponse(status=200, headers={}, body=answer)


# --- the feed ---------------------------------------------------------------------------------


def test_the_download_page_names_the_newest_sqlite() -> None:
    assert parse_sqlite_download_page(_DOWNLOAD_PAGE) == "3.54.1"
    assert parse_sqlite_download_page("<html>no products</html>") is None
    assert parse_sqlite_download_page("PRODUCT,3.99.0,x.zip,12,short-hash") is None


def test_the_newest_release_and_the_newest_installable_release() -> None:
    document = _pypi(
        **{
            "0.6.1": [_file("0.6.1", "win_amd64"), _file("0.6.1", "manylinux_2_28_x86_64")],
            "0.6.2": [_file("0.6.2", "manylinux_2_28_x86_64")],  # no Windows wheel
            "0.6.3": [_file("0.6.3", "win_amd64", yanked=True)],
            "0.7.0rc1": [_file("0.7.0rc1", "win_amd64")],
        }
    )
    release = parse_pypi_document(document, python="cp312", accepts=_windows)
    assert release.latest_version == "0.6.2"
    assert release.installable_version == "0.6.1"
    assert release.wheel is not None
    assert release.wheel.filename == "pysqlite3-0.6.1-cp312-cp312-win_amd64.whl"
    linux = parse_pypi_document(
        document,
        python="cp312",
        accepts=lambda tag: platform_accepts(tag, system="linux", machine="x86_64", glibc="2.35"),
    )
    assert linux.installable_version == "0.6.2"


def test_a_wheel_must_come_from_pypis_file_host_and_fit_this_python() -> None:
    other_host = _file("0.6.2", "win_amd64")
    other_host["url"] = "https://example.com/pysqlite3-0.6.2-cp312-cp312-win_amd64.whl"
    other_python = _file("0.6.2", "win_amd64", python="cp311")
    release = parse_pypi_document(
        _pypi(**{"0.6.2": [other_host, other_python]}), python="cp312", accepts=_windows
    )
    assert release.latest_version == "0.6.2"
    assert release.wheel is None
    assert not wheel_url_permitted("http://files.pythonhosted.org/x.whl")
    assert not wheel_url_permitted("https://files.pythonhosted.org/../x.whl")
    assert wheel_url_permitted(f"{_FILES}/pysqlite3-0.6.2-cp312-cp312-win_amd64.whl")


@pytest.mark.parametrize(
    ("tag", "glibc", "accepted"),
    [
        ("manylinux_2_28_x86_64", "2.35", True),
        ("manylinux_2_28_x86_64", "2.27", False),
        ("manylinux2014_x86_64.manylinux_2_17_x86_64", "2.31", True),
        ("musllinux_1_2_x86_64", "2.35", False),
        ("manylinux_2_28_aarch64", "2.35", False),
        ("win_amd64", "2.35", False),
    ],
)
def test_linux_wheels_follow_the_running_glibc(tag: str, glibc: str, accepted: bool) -> None:
    assert platform_accepts(tag, system="linux", machine="x86_64", glibc=glibc) is accepted


def test_wheel_names_must_be_the_bundled_package() -> None:
    assert wheel_matches("pysqlite3-0.6.1-cp312-cp312-win_amd64.whl", accepts=_windows)
    assert not wheel_matches("sqlean_py-3.50.4-cp312-cp312-win_amd64.whl", accepts=_windows)
    assert not wheel_matches("pysqlite3-0.6.1.tar.gz", accepts=_windows)


def test_the_checker_reads_both_documents_without_library_data() -> None:
    document = _pypi(**{"0.6.2": [_file("0.6.2", "win_amd64")]})
    transport = _Transport(
        {
            PYPI_PACKAGE_URL: json.dumps(document).encode(),
            SQLITE_DOWNLOAD_URL: _DOWNLOAD_PAGE.encode(),
        }
    )
    result = SqliteReleaseChecker(transport, python="cp312", accepts=_windows).check()
    assert result.latest_sqlite == "3.54.1"
    assert result.package.installable_version == "0.6.2"
    assert result.sqlite_page_problem is None
    assert [request.url for request in transport.requests] == [
        PYPI_PACKAGE_URL,
        SQLITE_DOWNLOAD_URL,
    ]
    for request in transport.requests:
        assert request.method == "GET" and request.body is None
        assert set(request.headers) == {"User-Agent", "Accept"}


def test_an_unreachable_sqlite_page_still_reports_the_package() -> None:
    document = _pypi(**{"0.6.2": [_file("0.6.2", "win_amd64")]})
    transport = _Transport(
        {PYPI_PACKAGE_URL: json.dumps(document).encode(), SQLITE_DOWNLOAD_URL: 503}
    )
    result = SqliteReleaseChecker(transport, python="cp312", accepts=_windows).check()
    assert result.latest_sqlite is None
    assert result.sqlite_page_problem is not None and "503" in result.sqlite_page_problem
    assert result.package.installable_version == "0.6.2"


def test_an_unreachable_index_fails_the_check() -> None:
    failure = ProviderHttpError("refused", status=None, retryable=True, failure_kind="network")
    transport = _Transport({PYPI_PACKAGE_URL: failure})
    with pytest.raises(SqliteUpdateError) as raised:
        SqliteReleaseChecker(transport).check()
    assert raised.value.kind == "network"


def test_a_download_must_match_pypis_size_and_digest() -> None:
    payload = b"wheel bytes"
    url = f"{_FILES}/pysqlite3-0.6.2-cp312-cp312-win_amd64.whl"
    wheel = WheelFile(url.rsplit("/", 1)[1], url, hashlib.sha256(payload).hexdigest(), len(payload))
    checker = SqliteReleaseChecker(_Transport({url: payload}))
    assert checker.download(wheel) == payload
    tampered = SqliteReleaseChecker(_Transport({url: b"other bytes"}))
    with pytest.raises(SqliteUpdateError) as raised:
        tampered.download(wheel)
    assert raised.value.kind == "integrity"


# --- the schedule -----------------------------------------------------------------------------


def test_the_schedule_follows_the_update_check_rules() -> None:
    empty = sqlite_updates.SqliteUpdateState()
    assert plan_next_sqlite_check("daily", "off", empty, started_at=_NOW, now=_NOW).reason == "off"
    assert (
        plan_next_sqlite_check("on_request", "automatic", empty, started_at=_NOW, now=_NOW).due_at
        is None
    )
    first = plan_next_sqlite_check("daily", "automatic", empty, started_at=_NOW, now=_NOW)
    assert (first.due_at, first.reason) == (_NOW, "never_checked")
    checked = sqlite_updates.SqliteUpdateState(checked_at=_NOW - timedelta(hours=2))
    later = plan_next_sqlite_check("daily", "notify", checked, started_at=_NOW, now=_NOW)
    assert later.due_at == _NOW + timedelta(hours=22)
    failed = sqlite_updates.SqliteUpdateState(
        checked_at=_NOW - timedelta(days=2), failures=3, failed_at=_NOW
    )
    retry = plan_next_sqlite_check("daily", "automatic", failed, started_at=_NOW, now=_NOW)
    assert (retry.due_at, retry.reason) == (_NOW + timedelta(hours=1), "retry_after_failure")


def test_the_state_file_round_trips_and_survives_junk(tmp_path: Path) -> None:
    path = tmp_path / sqlite_updates.STATE_FILE_NAME
    store = SqliteUpdateStateStore(path)
    result = SqliteCheckResult("3.54.1", PackageRelease("0.6.2", None, "0.6.2", None))
    store.record_success(result, at=_NOW, trigger="manual")
    store.record_stage("0.6.2", "deferred_writes", at=_NOW, detail="a write is running")
    loaded = SqliteUpdateStateStore(path).load()
    assert loaded.result == result
    assert loaded.checked_at == _NOW
    assert loaded.stage is not None and loaded.stage["outcome"] == "deferred_writes"
    path.write_text("not json", encoding="utf-8")
    assert SqliteUpdateStateStore(path).load().problem == "unreadable"


# --- staging ----------------------------------------------------------------------------------


def _wheel_bytes(
    version: str, *, sqlite_version: str | None = None, extra: str | None = None
) -> bytes:
    """A wheel around Python's own sqlite3 (so the self-test runs for real, offline)."""

    module = (
        "from sqlite3 import *  # noqa: F403\n"
        "from sqlite3 import connect, sqlite_version, sqlite_version_info  # noqa: F401\n"
    )
    if sqlite_version is not None:
        module += f"sqlite_version = {sqlite_version!r}\n"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("pysqlite3/__init__.py", "")
        archive.writestr("pysqlite3/dbapi2.py", module)
        archive.writestr(
            f"pysqlite3-{version}.dist-info/METADATA", f"Name: pysqlite3\nVersion: {version}\n"
        )
        if extra is not None:
            archive.writestr(extra, "x")
    return buffer.getvalue()


def _wheel_for(payload: bytes, version: str) -> WheelFile:
    filename = f"pysqlite3-{version}-cp312-cp312-win_amd64.whl"
    return WheelFile(
        filename, f"{_FILES}/{filename}", hashlib.sha256(payload).hexdigest(), len(payload)
    )


@pytest.mark.timeout(300)
def test_a_verified_wheel_is_staged_beside_the_database_for_the_next_start(tmp_path: Path) -> None:
    payload = _wheel_bytes("0.6.2")
    wheel = _wheel_for(payload, "0.6.2")
    outcome = stage_update(
        folder=tmp_path, version="0.6.2", wheel=wheel, download=lambda _w: payload, kind="source"
    )
    assert outcome.outcome == "staged", outcome.detail
    assert outcome.sqlite_version == sqlite3.sqlite_version
    staged_dir = sqlite_library.staged_root(tmp_path) / "pysqlite3-0.6.2"
    assert (staged_dir / "pysqlite3" / "dbapi2.py").is_file()
    bootstrap = sqlite_library.read_bootstrap(tmp_path)
    assert bootstrap.staged is not None
    assert (bootstrap.staged.version, bootstrap.staged.sha256) == ("0.6.2", wheel.sha256)
    # Nothing but the staged copy remains in the staging root.
    assert sorted(child.name for child in sqlite_library.staged_root(tmp_path).iterdir()) == [
        "pysqlite3-0.6.2"
    ]


@pytest.mark.timeout(300)
def test_a_wheel_failing_the_self_test_is_removed_and_never_retried(tmp_path: Path) -> None:
    payload = _wheel_bytes("0.6.2", sqlite_version="3.30.0")
    outcome = stage_update(
        folder=tmp_path,
        version="0.6.2",
        wheel=_wheel_for(payload, "0.6.2"),
        download=lambda _w: payload,
        kind="source",
    )
    assert outcome.outcome == "self_test_failed"
    assert "version" in outcome.detail
    assert not (sqlite_library.staged_root(tmp_path) / "pysqlite3-0.6.2").exists()
    bootstrap = sqlite_library.read_bootstrap(tmp_path)
    assert bootstrap.staged is None
    assert "0.6.2" in sqlite_library.rolled_back_versions(bootstrap)


def test_a_wheel_with_a_path_outside_the_package_is_refused(tmp_path: Path) -> None:
    payload = _wheel_bytes("0.6.2", extra="../../evil.py")
    outcome = stage_update(
        folder=tmp_path,
        version="0.6.2",
        wheel=_wheel_for(payload, "0.6.2"),
        download=lambda _w: payload,
        self_test_runner=lambda *_args: pytest.fail("never self-tested"),
        kind="source",
    )
    assert outcome.outcome == "integrity_failed"
    assert not (tmp_path.parent / "evil.py").exists()
    assert sqlite_library.read_bootstrap(tmp_path).staged is None


def test_an_installer_build_only_announces(tmp_path: Path) -> None:
    outcome = stage_update(
        folder=tmp_path,
        version="0.6.2",
        wheel=_wheel_for(b"x", "0.6.2"),
        download=lambda _w: pytest.fail("never downloaded"),
        kind="packaged",
    )
    assert outcome.outcome == "packaged"


def test_only_a_version_newer_than_every_copy_is_installable() -> None:
    url = f"{_FILES}/pysqlite3-0.6.2-cp312-cp312-win_amd64.whl"
    result = SqliteCheckResult(
        "3.54.1", PackageRelease("0.6.2", None, "0.6.2", WheelFile("w.whl", url, "a" * 64, 1))
    )
    common: dict[str, Any] = {"staged": None, "rolled_back": frozenset()}
    assert (
        newer_installable(result, running_package="0.6.1", environment_package="0.6.1", **common)
        == "0.6.2"
    )
    assert (
        newer_installable(result, running_package="0.6.2", environment_package="0.6.1", **common)
        is None
    )
    assert (
        newer_installable(
            result,
            running_package="0.6.1",
            environment_package="0.6.1",
            staged=StagedPackage("0.6.2", "pysqlite3-0.6.2"),
            rolled_back=frozenset(),
        )
        is None
    )
    assert (
        newer_installable(
            result,
            running_package="0.6.1",
            environment_package="0.6.1",
            staged=None,
            rolled_back=frozenset({"0.6.2"}),
        )
        is None
    )


# --- the service and the monitor ----------------------------------------------------------------


class _Checker:
    def __init__(self, result: SqliteCheckResult) -> None:
        self.result = result
        self.checks = 0

    def check(self, *, is_cancelled: Callable[[], bool] | None = None) -> SqliteCheckResult:
        self.checks += 1
        return self.result

    def download(self, wheel: WheelFile) -> bytes:
        return b""


def _newer_result() -> SqliteCheckResult:
    url = f"{_FILES}/pysqlite3-9.0.0-cp312-cp312-win_amd64.whl"
    return SqliteCheckResult(
        "3.54.1",
        PackageRelease("9.0.0", None, "9.0.0", WheelFile(url.rsplit("/", 1)[1], url, "a" * 64, 1)),
    )


def _updates(
    tmp_path: Path, checker: _Checker, staged: list[str], *, kind: str = "source"
) -> SqliteUpdates:
    def stager(**arguments: Any) -> StageOutcome:
        staged.append(arguments["version"])
        return StageOutcome(arguments["version"], "staged", "ok", sqlite_version="3.54.1")

    return SqliteUpdates(
        store=SqliteUpdateStateStore(tmp_path / sqlite_updates.STATE_FILE_NAME),
        folder=tmp_path,
        checker_factory=lambda: checker,  # type: ignore[arg-type,return-value]
        kind=lambda: kind,  # type: ignore[arg-type,return-value]
        now=lambda: _NOW,
        stager=stager,
    )


def test_automatic_stages_only_while_no_write_runs(tmp_path: Path) -> None:
    staged: list[str] = []
    updates = _updates(tmp_path, _Checker(_newer_result()), staged)
    busy = updates.check(auto_update="automatic", idle=lambda: False)
    assert busy["stage"]["outcome"] == "deferred_writes"
    assert staged == []
    assert updates.retry_deferred_stage(auto_update="automatic", idle=lambda: False) is not None
    assert staged == []
    retried = updates.retry_deferred_stage(auto_update="automatic", idle=lambda: True)
    assert retried is not None and retried["outcome"] == "staged"
    assert staged == ["9.0.0"]
    assert updates.store.load().stage["outcome"] == "staged"  # type: ignore[index]


def test_notify_and_packaged_never_install(tmp_path: Path) -> None:
    staged: list[str] = []
    notify = _updates(tmp_path / "a", _Checker(_newer_result()), staged)
    assert (
        notify.check(auto_update="notify", idle=lambda: True)["stage"]["outcome"] == "notify_only"
    )
    packaged = _updates(tmp_path / "b", _Checker(_newer_result()), staged, kind="packaged")
    assert (
        packaged.check(auto_update="automatic", idle=lambda: True)["stage"]["outcome"] == "packaged"
    )
    assert staged == []


def test_a_failed_check_is_recorded_for_the_backoff(tmp_path: Path) -> None:
    class _Failing(_Checker):
        def check(self, *, is_cancelled: Callable[[], bool] | None = None) -> SqliteCheckResult:
            raise SqliteUpdateError("pypi.org could not be reached.", kind="network")

    updates = _updates(tmp_path, _Failing(_newer_result()), [])
    with pytest.raises(SqliteUpdateError):
        updates.check(auto_update="automatic", idle=lambda: True)
    state = updates.store.load()
    assert state.failures == 1
    assert state.failure is not None and "[network]" in state.failure


def test_the_monitor_checks_when_due_and_waits_while_draining(tmp_path: Path) -> None:
    checker = _Checker(_newer_result())
    staged: list[str] = []
    draining = {"value": True}
    monitor = SqliteUpdateMonitor(
        updates=_updates(tmp_path, checker, staged),
        read_settings=lambda: ("daily", "automatic"),
        idle=lambda: True,
        paused=lambda: draining["value"],
        now=lambda: _NOW,
    )
    monitor.started_at = _NOW
    assert monitor.step() == sqlite_updates.BUSY_RETRY.total_seconds()
    assert checker.checks == 0
    draining["value"] = False
    assert monitor.step() == 0.0
    assert checker.checks == 1
    assert staged == ["9.0.0"]
    # Checked: the next decision waits for the interval (at most the idle re-check).
    assert monitor.step() == sqlite_updates.IDLE_RECHECK.total_seconds()
    off = SqliteUpdateMonitor(
        updates=_updates(tmp_path / "off", checker, staged),
        read_settings=lambda: ("daily", "off"),
        idle=lambda: True,
        now=lambda: _NOW,
    )
    off.started_at = _NOW
    off.step()
    assert checker.checks == 1


def test_the_status_document_and_its_notice(tmp_path: Path) -> None:
    store = SqliteUpdateStateStore(tmp_path / sqlite_updates.STATE_FILE_NAME)
    store.record_success(_newer_result(), at=_NOW, trigger="scheduled")
    document = status_document(
        store=store, folder=tmp_path, schedule="daily", auto_update="notify", now=_NOW
    )
    assert document["latest_sqlite"] == "3.54.1"
    assert document["installable_package"] == "9.0.0"
    assert document["package_update_available"] is True
    assert document["running"]["sqlite_version"] == sqlite_library.status().sqlite_version
    assert document["next_check_at"] == (_NOW + timedelta(hours=24)).isoformat()
    assert document["notice"] is not None and "9.0.0" in document["notice"]
    sqlite_library.write_bootstrap(
        tmp_path,
        Bootstrap(staged=StagedPackage("9.0.0", "pysqlite3-9.0.0", sqlite_version="3.54.1")),
    )
    staged = status_document(
        store=store, folder=tmp_path, schedule="daily", auto_update="automatic", now=_NOW
    )
    assert staged["staged_for_next_start"]["version"] == "9.0.0"
    assert staged["restart_needed"] is True
    assert "next restart" in staged["notice"]


def test_notice_texts() -> None:
    common: dict[str, Any] = {"running": "3.53.4", "latest_sqlite": "3.54.1", "staged": None}
    assert (
        notice_text(
            newer_package=None, auto_update="automatic", kind="source", last_update=None, **common
        )
        is None
    )
    packaged = notice_text(
        newer_package="0.6.2", auto_update="automatic", kind="packaged", last_update=None, **common
    )
    assert packaged is not None and "installer" in packaged
    deferred = notice_text(
        newer_package="0.6.2",
        auto_update="automatic",
        kind="source",
        last_update={"outcome": "deferred_writes"},
        **common,
    )
    assert deferred is not None and "no write is running" in deferred
    fallback = notice_text(
        newer_package=None,
        auto_update="automatic",
        kind="source",
        last_update=None,
        fallback_reason="pysqlite3 could not be imported",
        **common,
    )
    assert fallback is not None and "Python's own" in fallback


# --- the release step -----------------------------------------------------------------------------


def test_the_release_check_compares_the_lock_with_pypi(tmp_path: Path) -> None:
    from scripts import check_sqlite_package as script

    lock = tmp_path / "uv.lock"
    lock.write_text('version = 1\n[[package]]\nname = "pysqlite3"\nversion = "0.6.1"\n', "utf-8")
    assert script.locked_version(lock.read_text("utf-8")) == "0.6.1"

    def checker(installable: str) -> Callable[[], Any]:
        release = PackageRelease(installable, None, installable, None)
        return lambda: type("C", (), {"check": lambda self: SqliteCheckResult(None, release)})()

    assert script.main(["--check"], checker=checker("0.6.1"), lock_path=lock) == 0
    assert script.main(["--check"], checker=checker("0.6.2"), lock_path=lock) == 1
    assert script.main(["--check", "--warn-only"], checker=checker("0.6.2"), lock_path=lock) == 0
    commands: list[list[str]] = []
    assert (
        script.main(
            ["--upgrade", "--sync"],
            runner=lambda command: commands.append(command) or 0,
            lock_path=lock,
            speech_installed=lambda: False,
        )
        == 0
    )
    assert [command[1:] for command in commands] == [
        ["lock", "--upgrade-package", "pysqlite3"],
        ["sync", "--frozen", "--all-groups"],
    ]


def test_the_release_sync_keeps_an_installed_speech_add_on(tmp_path: Path) -> None:
    """0.8.37 (part LA): an installer build's sync no longer removes the speech add-on.

    ``uv sync`` removes every extra it is not given, so a computer set up with
    ``uv sync --frozen --extra speech`` lost faster-whisper at each ``build_windows.py --sync``.
    """

    from scripts import check_sqlite_package as script

    lock = tmp_path / "uv.lock"
    lock.write_text('version = 1\n[[package]]\nname = "pysqlite3"\nversion = "0.6.1"\n', "utf-8")
    commands: list[list[str]] = []
    assert (
        script.main(
            ["--upgrade", "--sync"],
            runner=lambda command: commands.append(command) or 0,
            lock_path=lock,
            speech_installed=lambda: True,
        )
        == 0
    )
    assert commands[-1][1:] == ["sync", "--frozen", "--all-groups", "--extra", "speech"]
    # Without --sync nothing is synchronized, whatever is installed.
    commands.clear()
    assert (
        script.main(
            ["--upgrade"],
            runner=lambda command: commands.append(command) or 0,
            lock_path=lock,
            speech_installed=lambda: True,
        )
        == 0
    )
    assert [command[1:] for command in commands] == [["lock", "--upgrade-package", "pysqlite3"]]
    assert script.speech_add_on_installed() is (
        importlib.util.find_spec("faster_whisper") is not None
    )


def test_the_windows_build_refreshes_the_package_first() -> None:
    root = Path(__file__).resolve().parents[3]
    build = (root / "scripts/build_windows.py").read_text(encoding="utf-8")
    assert "check_sqlite_package.py" in build and "--keep-sqlite-package" in build
    spec = (root / "packaging/windows/beatneat.spec").read_text(encoding="utf-8")
    assert 'collect_submodules("pysqlite3")' in spec
    workflow = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "check_sqlite_package.py --check --warn-only" in workflow
    assert "BEATNEAT_SQLITE_LIBRARY: bundled" in workflow
