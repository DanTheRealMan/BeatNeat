"""Host-wide admission for private Qt batches; all resource readings are synthetic."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import BinaryIO

import pytest
from scripts import ci_qt_slots as slots


@pytest.mark.parametrize("mode", ["", "false", "True"])
def test_other_modes_need_no_mount_or_linux_locks(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CI_DUAL_QT", mode)
    monkeypatch.delenv("CI_EVIDENCE_ROOT", raising=False)
    with slots.qt_slot():
        pass


def test_dual_mode_never_creates_a_local_evidence_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CI_DUAL_QT", "true")
    monkeypatch.chdir(tmp_path)
    for root in ("", ".", str(tmp_path / "unmounted")):
        monkeypatch.setenv("CI_EVIDENCE_ROOT", root)
        with pytest.raises(RuntimeError, match="CI_EVIDENCE_ROOT"), slots.qt_slot():
            pytest.fail("missing shared root")
    assert not list(tmp_path.iterdir())


def _available(root: Path, gib: int) -> None:
    (root / "meminfo").write_text(f"MemFree: 0 kB\nMemAvailable: {gib * 1024**2} kB\n")


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    volume = tmp_path / "ci-evidence"
    volume.mkdir()
    monkeypatch.setenv("CI_DUAL_QT", "true")
    monkeypatch.setenv("CI_EVIDENCE_ROOT", str(volume))
    monkeypatch.setattr(slots, "_MEMINFO", tmp_path / "meminfo")
    monkeypatch.setattr(slots, "_CGROUP", tmp_path)
    monkeypatch.setattr(slots, "_MEMBERSHIP", tmp_path / "membership")
    (tmp_path / "membership").write_text("0::/\n")
    monkeypatch.setattr(slots, "_WAIT_SECONDS", 0)
    _available(tmp_path, 12)
    monkeypatch.delenv("CI_QT_TWO_SLOTS", raising=False)
    _limit(tmp_path, 5, 1)
    if sys.platform == "win32":
        # Exercise real flock on Linux. On Windows mirror exclusive open-file locks.
        owners: dict[str, BinaryIO] = {}

        def flock(stream: BinaryIO, flags: int) -> None:
            assert flags == 6
            previous = owners.get(stream.name)
            if previous is not None and not previous.closed:
                raise BlockingIOError
            owners[stream.name] = stream

        api = SimpleNamespace(flock=flock, LOCK_EX=2, LOCK_NB=4)
        monkeypatch.setitem(sys.modules, "fcntl", api)
    return tmp_path


def test_two_groups_share_slots_across_runs_and_release_on_failure(
    host: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with slots.qt_slot():
        monkeypatch.setenv("GITHUB_RUN_ID", "new-run")
        with pytest.raises(ValueError, match="shard failed"), slots.qt_slot():
            with pytest.raises(TimeoutError), slots.qt_slot():
                pytest.fail("third concurrent group")
            raise ValueError("shard failed")
        with slots.qt_slot():
            assert list((host / "ci-evidence").iterdir())


def test_low_memory_serializes_even_before_first_shard_allocates(host: Path) -> None:
    _available(host, 7)
    with slots.qt_slot():
        _available(host, 11)
        with pytest.raises(TimeoutError), slots.qt_slot():
            pytest.fail("second group without 12 GiB available")
        _available(host, 12)
        with slots.qt_slot():
            pass


def test_memory_pressure_waits_without_keeping_a_slot(
    host: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _available(host, 6)
    with pytest.raises(TimeoutError, match="MemAvailable"), slots.qt_slot():
        pytest.fail("missing host reserve")

    def recover(seconds: float) -> None:
        monkeypatch.setattr(slots, "_WAIT_SECONDS", 0)
        _available(host, 7)
        with slots.qt_slot():
            pass

    monkeypatch.setattr(slots, "_WAIT_SECONDS", 10)
    monkeypatch.setattr(slots, "sleep", recover)
    with slots.qt_slot():
        pass


def _limit(root: Path, maximum: int, used: int) -> None:
    (root / "memory.max").write_text(str(maximum * 1024**3))
    (root / "memory.current").write_text(str(used * 1024**3))
    (root / "memory.stat").write_text("inactive_file 0\n")
    (root / "memory.swap.max").write_text("0\n")


def test_overlap_needs_enforced_limits_and_reserves_both_lanes(
    host: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (host / "memory.max").write_text("max\n")
    with slots.qt_slot(), pytest.raises(TimeoutError), slots.qt_slot():
        pytest.fail("unbounded second group")
    monkeypatch.setenv("CI_QT_TWO_SLOTS", "verified")
    with pytest.raises(TimeoutError), slots.qt_slot():
        pytest.fail("lost runner limit")
    _limit(host, 5, 1)
    (host / "memory.swap.max").write_text("max\n")
    with pytest.raises(TimeoutError), slots.qt_slot():
        pytest.fail("unlimited swap")
    _limit(host, 5, 1)
    _available(host, 11)
    with pytest.raises(TimeoutError), slots.qt_slot():
        pytest.fail("missing reserve for parallel non-Qt lane")
    _available(host, 12)
    with slots.qt_slot():
        pass


def test_inactive_file_cache_is_reclaimable_but_active_memory_is_not(host: Path) -> None:
    _limit(host, 5, 3)
    stat = host / "memory.stat"
    stat.write_text(f"anon 0\ninactive_file {1024**3}\nactive_file {1024**3}\n")
    with slots.qt_slot():
        pass
    stat.write_text(f"inactive_file 0\nactive_file {2 * 1024**3}\n")
    with pytest.raises(TimeoutError, match="cgroup"), slots.qt_slot():
        pytest.fail("active pages are not available")
    stat.write_text(f"inactive_file {4 * 1024**3}\n")
    with pytest.raises(TimeoutError, match="cgroup"), slots.qt_slot():
        pytest.fail("inconsistent telemetry cannot increase the budget")


def test_container_limit_is_per_runner_not_the_host_budget(host: Path) -> None:
    _limit(host, 5, 1)
    with slots.qt_slot(), slots.qt_slot():
        pass
    _limit(host, 5, 3)
    with pytest.raises(TimeoutError, match="cgroup"), slots.qt_slot():
        pytest.fail("runner under memory pressure")
    _limit(host, 4, 0)
    with pytest.raises(TimeoutError, match="cgroup"), slots.qt_slot():
        pytest.fail("runner limit too small")


def test_visible_pool_cgroup_can_force_serial_even_on_large_host(host: Path) -> None:
    (host / "runner").mkdir()
    (host / "membership").write_text("0::/runner\n")
    _limit(host / "runner", 5, 1)
    _limit(host, 11, 1)
    with slots.qt_slot():
        with pytest.raises(TimeoutError, match="cgroup"), slots.qt_slot():
            pytest.fail("pool too small for two reservations")
        _limit(host, 12, 1)
        with slots.qt_slot():
            pass


def test_bad_telemetry_does_not_allow_a_group_or_leak_a_lock(host: Path) -> None:
    (host / "meminfo").write_text("MemAvailable: 16000000 B")
    with pytest.raises(RuntimeError, match="MemAvailable"), slots.qt_slot():
        pytest.fail("wrong units")
    _available(host, 7)
    (host / "memory.max").write_text("unreadable")
    with pytest.raises((RuntimeError, ValueError)), slots.qt_slot():
        pytest.fail("unknown container limit")
    _limit(host, 5, 1)
    with slots.qt_slot():
        pass


def test_invalid_membership_cannot_redirect_cgroup_reads(host: Path) -> None:
    (host / "membership").write_text("0:://unexpected\n")
    with pytest.raises(RuntimeError, match="cgroup"), slots.qt_slot():
        pytest.fail("invalid cgroup mapping")


def test_deadline_stops_retry_even_if_memory_recovers_too_late(
    host: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _available(host, 6)
    elapsed = 0.0

    def delay(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds
        if elapsed >= 7:
            _available(host, 12)

    monkeypatch.setattr(slots, "_WAIT_SECONDS", 7)
    monkeypatch.setattr(slots, "monotonic", lambda: elapsed)
    monkeypatch.setattr(slots, "sleep", delay)
    with pytest.raises(TimeoutError, match="MemAvailable"), slots.qt_slot():
        pytest.fail("past the wait deadline")
    assert elapsed == 7
