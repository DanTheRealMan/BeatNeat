"""0.7.93 (finding 3): transient storage outages never fail tranche items.

During a NAS (``M:``) outage a tranche job's rest marked 34 items failed and 32
``source_recovery_required``; all 66 files were fine minutes later and a retry tranche had to be
built by hand. The errors: ``OSError: [WinError 1231] The network location cannot be reached``,
``RecoveryCapacityError: The recovery location could not be inspected`` (an ``OSError`` from
``os.scandir`` in the capacity walk), ``MetadataMutationError: The reviewed transaction source is
no longer available ... Rescan``, and "The source is not safely readable and no exact verified
application backup was found".

Simulated errors only: the classification, the volume wait, the recovery walk, scans and
integrity audits of an unreachable file, a tranche job that waits, re-checks and retries or
pauses (``source_unreachable``), and the run that is resumed when the volume answers.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0782_tranche_jobs import Library

from beatneat.application import audio_integrity, recovery_capacity, scan_service
from beatneat.application.audio_integrity import AudioIntegrityAuditService
from beatneat.application.metadata_mutation import MetadataMutationError, _assert_regular_file
from beatneat.application.recovery_capacity import RecoveryCapacityError
from beatneat.application.scan_service import ScanService
from beatneat.application.volume_reachability import (
    OutageWait,
    forget_volume_answers,
    unreachable_failure,
    volume_answers,
    volume_answers_cached,
    volume_root,
    volume_roots,
    wait_for_volumes,
)
from beatneat.automation import tranche_operations
from beatneat.automation.runs import self_paused, unreachable_roots
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.scope import OperationScope
from beatneat.domain.transient_errors import is_transient_error, is_transient_message

NETWORK_UNREACHABLE = "[WinError 1231] The network location cannot be reached"


class _NetworkError(OSError):
    """An ``OSError`` carrying a Windows network error code on every platform."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(errno.EIO, message)
        self._code = code

    @property
    def winerror(self) -> int:  # type: ignore[override]
        return self._code


# ---- the classification ---


@pytest.mark.parametrize("code", [53, 59, 64, 67, 121, 1231, 1232, 2250])
def test_windows_network_errors_are_transient(code: int) -> None:
    assert is_transient_error(_NetworkError(code, "network trouble"))


def test_other_errors_are_not_transient() -> None:
    assert not is_transient_error(_NetworkError(5, "Access is denied"))
    assert not is_transient_error(FileNotFoundError(errno.ENOENT, "No such file"))
    assert not is_transient_error(ValueError("bad value"))
    assert not is_transient_error(None)


def test_the_cause_chain_and_the_messages_are_read() -> None:
    try:
        try:
            raise _NetworkError(1231, "The network location cannot be reached")
        except OSError as inner:
            raise RecoveryCapacityError("The recovery location could not be inspected.") from inner
    except RecoveryCapacityError as outer:
        assert is_transient_error(outer)
    assert is_transient_error(RecoveryCapacityError("walk", transient=True))
    assert is_transient_message(f"OSError: {NETWORK_UNREACHABLE}")
    assert is_transient_message("The path is temporarily unavailable")
    assert is_transient_message("[WinError 64] The specified network name is no longer available")
    assert not is_transient_message("[WinError 5] Access is denied")
    assert not is_transient_message("The source is not safely readable")
    assert not is_transient_message("")


# ---- the volume probe and the wait ---


def test_volume_roots() -> None:
    if os.name == "nt":
        assert volume_root(r"M:\Music\A\song.mp3") == Path("M:\\")
        assert volume_root(r"\\nas\music\A\song.mp3") == Path("\\\\nas\\music\\")
        assert volume_roots([r"M:\a.mp3", r"m:\b\c.mp3", r"N:\d.mp3"]) == [
            Path("M:\\"),
            Path("N:\\"),
        ]
    assert volume_answers(Path.cwd())
    assert not volume_answers(Path.cwd() / "no-such-folder-v0793")


def test_the_wait_checks_with_backoff_until_the_volume_answers() -> None:
    answers = iter([False, False, True])
    slept: list[float] = []

    waited = wait_for_volumes(
        [Path("M:/")],
        wait_seconds=70,
        answers=lambda _root: next(answers),
        sleep=slept.append,
        clock=lambda: 0.0,
    )

    assert waited.reachable and waited.checks == 3
    assert round(sum(slept)) == 30  # 10 s, then 20 s: the third check answered
    assert waited.document()["unreachable"] == []


def test_the_wait_gives_up_after_four_checks() -> None:
    slept: list[float] = []
    waited = wait_for_volumes(
        [Path("M:/")],
        wait_seconds=120,
        answers=lambda _root: False,
        sleep=slept.append,
        clock=lambda: 0.0,
    )
    assert not waited.reachable and waited.checks == 4
    assert round(sum(slept)) == 120
    assert waited.unreachable == [str(Path("M:/"))]
    assert wait_for_volumes([Path("M:/")], wait_seconds=0, answers=lambda _r: False).checks == 1


def test_the_wait_stops_when_cancelled() -> None:
    waited = wait_for_volumes(
        [Path("M:/")],
        wait_seconds=60,
        answers=lambda _root: False,
        sleep=lambda _seconds: None,
        is_cancelled=lambda: True,
    )
    assert waited.cancelled and not waited.reachable


def test_a_missing_file_is_unreachable_only_when_its_volume_is_silent(tmp_path: Path) -> None:
    gone = FileNotFoundError(errno.ENOENT, "The system cannot find the path specified")
    assert not unreachable_failure(tmp_path / "gone.mp3", gone, answers=lambda _root: True)
    assert unreachable_failure(tmp_path / "gone.mp3", gone, answers=lambda _root: False)
    network = _NetworkError(1231, "The network location cannot be reached")
    assert unreachable_failure(tmp_path / "a.mp3", network, answers=lambda _root: True)
    calls: list[Path] = []

    def answer(root: Path) -> bool:
        calls.append(root)
        return True

    forget_volume_answers()
    assert volume_answers_cached(tmp_path, answers=answer, clock=lambda: 100.0)
    assert volume_answers_cached(tmp_path, answers=answer, clock=lambda: 110.0)
    assert len(calls) == 1  # cached
    forget_volume_answers()


# ---- the recovery walk ---


def test_the_recovery_walk_skips_entries_that_vanish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "recovery"
    (root / "a").mkdir(parents=True)
    (root / "b").mkdir()
    (root / "a" / "one.bin").write_bytes(b"1" * 10)
    (root / "a" / "two.bin").write_bytes(b"2" * 20)
    (root / "b" / "three.bin").write_bytes(b"3" * 30)
    real_listed = recovery_capacity._listed
    real_stat = recovery_capacity._entry_stat

    def listed(folder: Path) -> tuple[os.DirEntry[str], ...]:
        if Path(folder).name == "b":
            raise FileNotFoundError(errno.ENOENT, "pruned meanwhile")
        return real_listed(folder)

    def entry_stat(entry: os.DirEntry[str]) -> os.stat_result:
        if entry.name == "two.bin":
            raise FileNotFoundError(errno.ENOENT, "pruned meanwhile")
        return real_stat(entry)

    monkeypatch.setattr(recovery_capacity, "_listed", listed)
    monkeypatch.setattr(recovery_capacity, "_entry_stat", entry_stat)

    assert recovery_capacity._walk(root, None) == (1, 10)


def test_the_recovery_walk_retries_a_network_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "one.bin").write_bytes(b"1" * 10)
    real_listed = recovery_capacity._listed
    failures = iter([True, True, False])

    def listed(folder: Path) -> tuple[os.DirEntry[str], ...]:
        if next(failures, False):
            raise _NetworkError(1231, "The network location cannot be reached")
        return real_listed(folder)

    monkeypatch.setattr(recovery_capacity, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0))
    monkeypatch.setattr(recovery_capacity, "_listed", listed)

    assert recovery_capacity._walk(root, None) == (1, 10)


def test_a_lasting_network_error_is_a_transient_capacity_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()

    def listed(_folder: Path) -> tuple[os.DirEntry[str], ...]:
        raise _NetworkError(1231, "The network location cannot be reached")

    monkeypatch.setattr(recovery_capacity, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0))
    monkeypatch.setattr(recovery_capacity, "_listed", listed)

    with pytest.raises(RecoveryCapacityError) as raised:
        recovery_capacity._walk(root, None)
    assert raised.value.transient is True
    assert "temporarily unavailable" in str(raised.value)
    assert is_transient_message(f"RecoveryCapacityError: {raised.value}")


def test_a_real_inspection_failure_still_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()

    def listed(_folder: Path) -> tuple[os.DirEntry[str], ...]:
        raise PermissionError(errno.EACCES, "Access is denied")

    monkeypatch.setattr(recovery_capacity, "_listed", listed)
    with pytest.raises(RecoveryCapacityError) as raised:
        recovery_capacity._walk(root, None)
    assert raised.value.transient is False


def test_the_transaction_source_names_the_system_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "song.mp3"
    source.write_bytes(b"x")

    def lstat(_self: Path) -> os.stat_result:
        raise _NetworkError(1231, "The network location cannot be reached")

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(MetadataMutationError) as raised:
        _assert_regular_file(source)
    assert "WinError 1231" in str(raised.value)
    assert is_transient_message(str(raised.value))


# ---- scans and integrity audits of an unreachable file ---


def _row(factory: Any, path: Path) -> Any:
    with factory() as session:
        return InventoryRepository(session).get_by_path(path)


def test_a_scan_keeps_the_row_of_an_unreachable_file(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    path.write_bytes(b"ID3" + b"\0" * 100)

    def good(_path: Path) -> dict[str, Any]:
        return {"status": "ok", "title": "Patches", "artist": "Clarence Carter"}

    ScanService(factory, inspector=good).scan(OperationScope(roots=(), selected_files=(path,)))
    assert _row(factory, path).status == "ok"
    path.write_bytes(b"ID3" + b"\0" * 200)  # changed: the next scan inspects it again

    def unreachable(_path: Path) -> dict[str, Any]:
        return {"status": "error", "error_message": NETWORK_UNREACHABLE}

    result = ScanService(factory, inspector=unreachable).scan(
        OperationScope(roots=(), selected_files=(path,))
    )

    assert result.errors == 1
    row = _row(factory, path)
    assert (row.status, row.title) == ("ok", "Patches")  # never marked unreadable


def test_a_scan_still_records_a_real_read_failure(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    path.write_bytes(b"ID3" + b"\0" * 100)

    def broken(_path: Path) -> dict[str, Any]:
        return {"status": "error", "error_message": "can't sync to MPEG frame"}

    ScanService(factory, inspector=broken).scan(OperationScope(roots=(), selected_files=(path,)))
    assert _row(factory, path).status == "error"


def test_an_unreachable_file_is_never_audited_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    path.write_bytes(b"ID3" + b"\0" * 100)
    ScanService(factory, inspector=lambda _p: {"status": "ok", "title": "Song"}).scan(
        OperationScope(roots=(), selected_files=(path,))
    )
    record = _row(factory, path)
    path.unlink()  # the read fails ...
    monkeypatch.setattr(audio_integrity, "unreachable_failure", lambda _path, _error: True)

    class _Never:
        def is_cancelled(self) -> bool:
            return False

    result = AudioIntegrityAuditService(factory).audit([record], _Never())

    assert result.unreachable_results == 1 and result.results == ()
    assert _row(factory, path).audio_integrity_state != "fail"  # ... and nothing is recorded
    monkeypatch.setattr(audio_integrity, "unreachable_failure", lambda _path, _error: False)
    failed = AudioIntegrityAuditService(factory).audit([record], _Never())
    assert failed.failed == 1  # a file that is really gone still fails


def test_scan_service_imports_the_outage_rules() -> None:
    assert scan_service.unreachable_failure is unreachable_failure


# ---- tranche jobs ---


class _Outage:
    """A NAS that stops answering: the tranche job's volume probe and wait read it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, silent_checks: int) -> None:
        self.silent_checks = silent_checks
        self.waits: list[list[str]] = []
        monkeypatch.setattr(tranche_operations, "volume_answers_cached", self.answers)
        monkeypatch.setattr(tranche_operations, "wait_for_volumes", self.wait)

    def answers(self, _root: Path) -> bool:
        return self.silent_checks <= 0

    def wait(self, roots: list[Path], **_kwargs: Any) -> OutageWait:
        self.waits.append([str(root) for root in roots])
        self.silent_checks -= 1
        unreachable = [] if self.silent_checks <= 0 else [str(root) for root in roots]
        return OutageWait(roots=[str(root) for root in roots], unreachable=unreachable, checks=4)


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "v0793-outage")
    opened.service.update_settings({"tranche_pilot_size": 0, "source_outage_wait_seconds": 0})
    try:
        yield opened
    finally:
        opened.close()


def _failing_batches(
    library: Library, monkeypatch: pytest.MonkeyPatch, entries: list[dict[str, Any]]
) -> list[int]:
    """Full Auto's batches answer with ``entries`` (one per call, for every path) before the
    real execute runs."""

    real = library.service.execute_full_auto_batches
    calls: list[int] = []

    def execute(batches: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append(len(calls))
        if len(calls) <= len(entries):
            entry = entries[len(calls) - 1]
            return {
                "items": [{"path": path, **entry} for batch in batches for path in batch["paths"]],
                "batches": [{"status": "completed"} for _batch in batches],
                "stop_reason": None,
                "batch_run_id": "simulated",
            }
        return real(batches, **kwargs)

    monkeypatch.setattr(library.service, "execute_full_auto_batches", execute)
    return calls


_NETWORK_ENTRY = {"error": f"OSError: {NETWORK_UNREACHABLE}", "outcome": "failed"}
_RECOVERY_ENTRY = {
    "outcome": "source_recovery_required",
    "requires_attention": True,
    "message": (
        "The source is not safely readable and no exact verified application backup was found "
        "in the bounded transaction history."
    ),
}


def test_a_network_error_waits_and_retries_instead_of_failing(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    outage = _Outage(monkeypatch, silent_checks=1)
    calls = _failing_batches(library, monkeypatch, [_NETWORK_ENTRY])

    result = library.run(library.items()[:1])

    assert result["status"] == "completed", result
    (item,) = result["items"]
    assert item["state"] == "written" and item["outcome"] == "applied"
    assert item["detail"]["storage_rechecks"] == 1
    assert len(calls) == 2 and len(outage.waits) == 1
    assert result["receipt"]["failed_count"] == 0
    assert result["outages"][0]["step"] == "write"


def test_an_outage_that_lasts_pauses_the_job_with_the_item_recorded(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _Outage(monkeypatch, silent_checks=99)
    _failing_batches(library, monkeypatch, [_NETWORK_ENTRY])

    result = library.run(library.items()[:1])

    assert result["status"] == "paused" and result["stop_reason"] == "source_unreachable"
    assert result["paused"] is True and result["stopped"] == "source_unreachable"
    assert result["unreachable"]["roots"] and result["unreachable"]["step"] == "write"
    (item,) = result["items"]
    assert item["state"] == "recorded"  # never failed, never called damaged
    assert self_paused(result) == "source_unreachable"
    assert unreachable_roots(result) == result["unreachable"]["roots"]


def test_a_source_refused_during_the_outage_is_read_again_once(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _Outage(monkeypatch, silent_checks=0)  # the volume answers again
    calls = _failing_batches(library, monkeypatch, [_RECOVERY_ENTRY])

    result = library.run(library.items()[:1])

    (item,) = result["items"]
    assert item["state"] == "written", item
    assert item["detail"]["storage_rechecks"] == 1
    assert len(calls) == 2


def test_a_really_unreadable_source_is_kept_after_its_recheck(
    library: Library, monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    sandbox = tmp_path_factory.getbasetemp()
    recycle_names = {"@recycle", "#recycle", ".recycle", "$recycle.bin"}
    real_is_dir = Path.is_dir

    def sandbox_is_dir(candidate: Path) -> bool:
        if any(part.casefold() in recycle_names for part in candidate.parts):
            assert candidate.is_relative_to(sandbox), "Recycle-bin probe escaped the test folder"
        return real_is_dir(candidate)

    monkeypatch.setattr(Path, "is_dir", sandbox_is_dir)
    _Outage(monkeypatch, silent_checks=0)
    calls = _failing_batches(library, monkeypatch, [_RECOVERY_ENTRY, _RECOVERY_ENTRY])

    result = library.run(library.items()[:1])

    (item,) = result["items"]
    assert item["state"] == "not_written"
    assert item["outcome"] == "source_recovery_required"
    assert len(calls) == 2  # one retry after the re-check, then kept


def test_the_freeze_waits_for_an_unreachable_file(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _Outage(monkeypatch, silent_checks=99)
    real = tranche_operations._sha256_file

    def hashed(path: Path) -> str:
        raise _NetworkError(1231, "The network location cannot be reached")

    monkeypatch.setattr(tranche_operations, "_sha256_file", hashed)

    result = library.run(library.items()[:1])

    assert result["status"] == "paused" and result["stop_reason"] == "source_unreachable"
    (item,) = result["items"]
    assert item["state"] == "pending"  # never skipped as source_missing
    assert result["steps"]["freeze"]["status"] == "stopped"
    monkeypatch.setattr(tranche_operations, "_sha256_file", real)


def test_the_run_pauses_and_resumes_when_the_volume_answers(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    outage = _Outage(monkeypatch, silent_checks=99)
    _failing_batches(library, monkeypatch, [_NETWORK_ENTRY])
    items = library.items()[:1]
    preview = library.service.preview_tranche(items, name="outage")
    runs = library.service.operation_runs

    run = library.service.invoke(
        "operations.runs.submit",
        {
            "operation": "library.tranche.execute",
            "arguments": {
                "items": items,
                "confirmation_id": preview["confirmation_id"],
                "name": "outage",
            },
        },
    )

    assert run["status"] == "paused" and run["stop_reason"] == "source_unreachable"
    probes: list[Path] = []
    monkeypatch.setattr(runs, "_volume_probe", lambda root: probes.append(root) or False)
    waiting = runs.resume_unreachable_runs()
    assert waiting["resumed"] == [] and waiting["waiting"][0]["reason"] == "unreachable"
    library.service.update_settings({"operation_runs_resume_after_outage": "manual"})
    manual = runs.resume_unreachable_runs()
    assert manual["waiting"][0]["reason"] == "manual"
    library.service.update_settings({"operation_runs_resume_after_outage": "automatic"})

    outage.silent_checks = 0  # the NAS is back
    monkeypatch.setattr(runs, "_volume_probe", lambda _root: True)
    monkeypatch.setattr(runs, "_writes_accepted", lambda: False)
    held = runs.resume_unreachable_runs()
    assert held["waiting"][0]["reason"] == "writes_not_accepted"
    monkeypatch.setattr(runs, "_writes_accepted", lambda: True)  # the server's writer is ready
    report = runs.resume_unreachable_runs()

    assert [entry["run_id"] for entry in report["resumed"]] == [run["run_id"]], report
    finished = library.service.invoke("operations.runs.get", {"run_id": run["run_id"]})
    assert finished["status"] == "completed", finished
    assert finished["segments"][0]["resumed_after_outage"] is True
    job = library.service.list_tranches()["items"][0]
    assert job["status"] == "completed"
    activity = runs.activity_document()
    assert activity["outage_resume"]["resumed"][0]["run_id"] == run["run_id"]


def test_the_settings_reach_the_job(library: Library) -> None:
    settings = library.service.invoke("settings.get", {})
    assert settings["source_outage_wait_seconds"] == 0  # the fixture's
    assert settings["operation_runs_resume_after_outage"] == "automatic"
    with pytest.raises(ValueError):
        library.service.invoke("settings.update", {"changes": {"source_outage_wait_seconds": -1}})
    with library.service.session_factory() as session:
        assert session.scalar(select(InventoryRecordModel.id)) is not None


# ---- the coordinator's follow-up: standing refusals and concurrent writers ---


def test_a_directory_removed_mid_walk_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Six tranche runs writing at once create and remove backup folders while another run
    measures the recovery folder (seen without any network outage)."""

    import shutil

    root = tmp_path / "recovery"
    for name in ("keep", "gone", "pending"):
        (root / name).mkdir(parents=True)
        (root / name / "backup.bin").write_bytes(b"x" * 10)
    real_listed = recovery_capacity._listed

    def listed(folder: Path) -> tuple[os.DirEntry[str], ...]:
        entries = real_listed(folder)
        if Path(folder) == root:
            shutil.rmtree(root / "gone")  # another writer removes its folder meanwhile
        if Path(folder).name == "pending":
            shutil.rmtree(folder)
            raise PermissionError(errno.EACCES, "Access is denied (delete pending)")
        return entries

    monkeypatch.setattr(recovery_capacity, "_listed", listed)

    assert recovery_capacity._walk(root, None) == (1, 10)


def test_concurrent_checks_share_one_walk_and_fall_back_to_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    root = tmp_path / "recovery"
    root.mkdir()
    (root / "one.bin").write_bytes(b"1" * 10)
    recovery_capacity.clear_recovery_usage_cache()
    walks: list[int] = []
    release = threading.Event()
    real_usage = recovery_capacity._recovery_usage

    def slow_usage(folder: Path) -> tuple[int, int]:
        walks.append(1)
        release.wait(timeout=10)
        return real_usage(folder)

    monkeypatch.setattr(recovery_capacity, "_recovery_usage", slow_usage)
    results: list[Any] = []

    def measure() -> None:
        results.append(recovery_capacity._measured_recovery_usage(root, 120.0))

    threads = [threading.Thread(target=measure) for _index in range(3)]
    for thread in threads:
        thread.start()
    release.set()
    for thread in threads:
        thread.join(timeout=20)

    assert len(walks) == 1  # one walk, the others waited for it
    assert sorted((item.file_count, item.total_bytes) for item in results) == [(1, 10)] * 3

    def failing(_folder: Path) -> tuple[int, int]:
        raise RecoveryCapacityError("A recovery entry could not be inspected.")

    monkeypatch.setattr(recovery_capacity, "_recovery_usage", failing)
    fallback = recovery_capacity._measured_recovery_usage(root, 120.0, refresh=True)
    assert (fallback.file_count, fallback.total_bytes, fallback.reused) == (1, 10, True)

    def linked(_folder: Path) -> tuple[int, int]:
        raise RecoveryCapacityError("The recovery location contains a link or reparse point.")

    monkeypatch.setattr(recovery_capacity, "_recovery_usage", linked)
    with pytest.raises(RecoveryCapacityError, match="link"):
        recovery_capacity._measured_recovery_usage(root, 120.0, refresh=True)
    recovery_capacity.clear_recovery_usage_cache()


def _inventory_identity(library: Library, path: Path) -> tuple[str, str]:
    from beatneat.db.repositories import normalize_path

    with library.service.session_factory() as session:
        row = InventoryRepository(session).get_by_path(path)
    assert row is not None
    return normalize_path(path), f"{row.size_bytes}:{row.modified_time_ns}"


def test_a_refusal_during_an_outage_never_stands(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import batched_operations
    from beatneat.automation.batched_operations import BatchedOperations

    batched = BatchedOperations(library.service)
    path = library.paths[0]
    monkeypatch.setattr(batched_operations, "volume_answers_cached", lambda _root: True)
    assert batched._transient_refusal(
        {"path": str(path), "outcome": "write_refused", "message": NETWORK_UNREACHABLE}
    )
    assert batched._transient_refusal(
        {
            "path": str(path),
            "outcome": "source_recovery_required",
            "message": "RecoveryCapacityError: The recovery location could not be inspected.",
        }
    )
    assert not batched._transient_refusal(
        {"path": str(path), "outcome": "source_recovery_required", "message": "damaged"}
    )
    with library.service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert record is not None
        record.audio_integrity_state = "fail"
        record.audio_integrity_findings = (
            '[{"code": "unavailable", "severity": "fail", "summary": "unavailable"}]'
        )
    # A source whose only failure is an earlier unreadable moment.
    assert batched._transient_refusal(
        {"path": str(path), "outcome": "source_recovery_required", "message": "damaged"}
    )
    monkeypatch.setattr(batched_operations, "volume_answers_cached", lambda _root: False)
    assert batched._transient_refusal({"path": str(path), "outcome": "write_refused"})


def test_retry_refused_takes_a_standing_refusal_in_again(library: Library) -> None:
    from beatneat.application.batch_planning import Refusal, RefusalMemory
    from beatneat.automation.batched_operations import FULL_AUTO

    key, identity = _inventory_identity(library, library.paths[0])
    RefusalMemory(library.service.session_factory).record(
        FULL_AUTO,
        [
            Refusal(
                item=key,
                code="source_recovery_required",
                identity=identity,
                message="The source is not safely readable (recorded during the outage).",
            )
        ],
    )
    items = library.items()[:1]

    plain = library.service.preview_tranche(items, name="refused")
    retry = library.service.preview_tranche(items, name="refused", retry_refused=True)

    assert plain["standing_refusal_count"] == 1
    assert plain["standing_refusals"][0]["code"] == "source_recovery_required"
    assert retry["retry_refused"] is True and retry["settings"]["retry_refused"] is True
    assert plain["confirmation_id"] != retry["confirmation_id"]  # bound into the confirmation
    with pytest.raises(ValueError, match="does not match"):
        library.service.execute_tranche(
            items, confirmation_id=retry["confirmation_id"], name="refused"
        )
    result = library.service.execute_tranche(
        items, confirmation_id=retry["confirmation_id"], name="refused", retry_refused=True
    )

    (item,) = result["items"]
    assert item["state"] == "written", item
    job = library.service.get_tranche(result["tranche_id"])
    assert job["settings"]["retry_refused"] is True  # a resume by tranche_id keeps it


def test_without_retry_refused_the_standing_refusal_is_skipped(library: Library) -> None:
    from beatneat.application.batch_planning import Refusal, RefusalMemory
    from beatneat.automation.batched_operations import FULL_AUTO

    key, identity = _inventory_identity(library, library.paths[0])
    RefusalMemory(library.service.session_factory).record(
        FULL_AUTO, [Refusal(item=key, code="source_recovery_required", identity=identity)]
    )

    result = library.run(library.items()[:1])

    (item,) = result["items"]
    assert (item["state"], item["outcome"]) == ("not_written", "standing_refusal")


def test_full_auto_reads_again_what_an_outage_left_unreadable(tmp_path: Path) -> None:
    """Full Auto's preflight (``recheck_unreachable_reads``): a row a scan marked ``error`` with
    a network error, and a row whose integrity audit failed only because the file could not be
    read, are read again when the file answers, before the source-health gate."""

    from beatneat.application.stale_inventory import recheck_unreachable_reads

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    scanned = tmp_path / "scanned.mp3"
    audited = tmp_path / "audited.mp3"
    damaged = tmp_path / "damaged.mp3"
    for path in (scanned, audited, damaged):
        path.write_bytes(b"ID3" + b"\0" * 100)
    good = {"status": "ok", "title": "Song", "artist": "Act"}
    ScanService(factory, inspector=lambda _p: good).scan(
        OperationScope(roots=(), selected_files=(scanned, audited, damaged))
    )
    with factory.begin() as session:
        rows = {row.path: row for row in session.scalars(select(InventoryRecordModel)).all()}
        rows[str(scanned)].status = "error"
        rows[str(scanned)].error_message = NETWORK_UNREACHABLE
        rows[str(audited)].audio_integrity_state = "fail"
        rows[
            str(audited)
        ].audio_integrity_findings = '[{"code": "unavailable", "severity": "fail", "summary": "x"}]'
        rows[str(damaged)].audio_integrity_state = "fail"
        rows[
            str(damaged)
        ].audio_integrity_findings = (
            '[{"code": "mpeg_header_missing", "severity": "fail", "summary": "x"}]'
        )
    with factory() as session:
        records = [
            InventoryRepository(session).get_by_path(path) for path in (scanned, audited, damaged)
        ]

    recheck = recheck_unreachable_reads(
        factory, [record for record in records if record is not None], inspector=lambda _p: good
    )

    assert recheck.rescanned == (scanned,)
    assert recheck.reaudited == (audited,)  # never the really damaged one
    assert _row(factory, scanned).status == "ok"
    assert (
        _row(factory, audited).audio_integrity_findings
        != rows[str(audited)].audio_integrity_findings
    )


def test_a_pilot_read_back_during_an_outage_is_verified_again(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    outage = _Outage(monkeypatch, silent_checks=1)
    library.service.update_settings({"tranche_pilot_size": 1})
    real = tranche_operations.TrancheOperations._verify
    calls: list[int] = []

    def verify(self: Any, item: Any) -> list[str]:
        calls.append(item.index)
        if len(calls) == 1:
            return [f"read_back_failed: OSError: {NETWORK_UNREACHABLE}"]
        return real(self, item)

    monkeypatch.setattr(tranche_operations.TrancheOperations, "_verify", verify)

    result = library.run(library.items()[:1])

    assert result["status"] == "completed", result
    (item,) = result["items"]
    assert item["verification"] == "passed"
    assert result["receipt"]["pilot"]["gate"]["result"] == "passed"
    assert len(calls) == 2 and len(outage.waits) == 1
