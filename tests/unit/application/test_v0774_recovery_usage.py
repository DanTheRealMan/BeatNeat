"""0.7.74: recovery usage measured once, judged without I/O, and never reused to fail open."""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application import recovery_capacity
from beatneat.application.recovery_capacity import (
    RecoveryCapacityError,
    RecoveryUsageCancelled,
    assess_recovery_capacity,
    clear_recovery_usage_cache,
    evaluate_recovery_capacity,
    measure_recovery_usage,
    recovery_disk_space,
    recovery_root_key,
)
from beatneat.application.recovery_usage import (
    CURRENT_FOR_SECONDS,
    RECOVERY_JOURNALS,
    measurement_is_current,
    recovery_journal_mark,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore


@pytest.fixture(autouse=True)
def _fresh_cache() -> object:
    clear_recovery_usage_cache()
    yield
    clear_recovery_usage_cache()


def _store(tmp_path: Path, *sizes: int) -> Path:
    root = tmp_path / "recovery"
    (root / "op").mkdir(parents=True)
    for index, size in enumerate(sizes):
        (root / "op" / f"{index}.mp3").write_bytes(b"x" * size)
    return root


def _count_walks(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    walks: list[Path] = []
    real = recovery_capacity._recovery_usage
    monkeypatch.setattr(
        recovery_capacity, "_recovery_usage", lambda path: walks.append(path) or real(path)
    )
    return walks


def test_a_measurement_is_the_exact_walk_and_judges_without_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _store(tmp_path, 4, 6)
    measurement = measure_recovery_usage(root, journal_mark=lambda: (7,))
    assert (measurement.file_count, measurement.total_bytes) == (2, 10)
    assert measurement.journal_mark == (7,)
    assert measurement.is_for(root) and measurement.root_key == recovery_root_key(root)
    live = assess_recovery_capacity(
        root,
        mode="both",
        maximum_file_count=3,
        maximum_bytes=100,
        planned_file_count=1,
        planned_bytes=5,
    )

    def no_io(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("evaluating a measurement must not touch the disk")

    monkeypatch.setattr(recovery_capacity, "_recovery_usage", no_io)
    monkeypatch.setattr(recovery_capacity.shutil, "disk_usage", no_io)
    judged = evaluate_recovery_capacity(
        measurement,
        mode="both",
        maximum_file_count=3,
        maximum_bytes=100,
        planned_file_count=1,
        planned_bytes=5,
    )
    assert judged.allowed and judged.projected_file_count == live.projected_file_count == 3
    refused = evaluate_recovery_capacity(
        measurement,
        mode="file_count",
        maximum_file_count=2,
        maximum_bytes=100,
        planned_file_count=1,
        planned_bytes=5,
    )
    assert not refused.allowed
    assert "file-count limit would be exceeded" in refused.message


def test_a_measurement_refuses_links_like_every_check(tmp_path: Path) -> None:
    with pytest.raises(RecoveryCapacityError):
        measure_recovery_usage(_store(tmp_path, 1) / "op" / "0.mp3")


def test_a_background_measurement_stops_when_cancelled(tmp_path: Path) -> None:
    with pytest.raises(RecoveryUsageCancelled):
        measure_recovery_usage(_store(tmp_path, 1), cancelled=lambda: True)


def test_disk_space_is_one_call_without_a_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walks = _count_walks(monkeypatch)
    total, free = recovery_disk_space(_store(tmp_path, 1))
    assert total >= free >= 0 and total > 0
    assert walks == []


def test_a_reused_measurement_counts_what_it_allowed_until_the_ceiling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server's reuse window cannot let several writes pass the ceiling together."""

    root = _store(tmp_path, 40)
    walks = _count_walks(monkeypatch)

    def check() -> recovery_capacity.RecoveryCapacityAssessment:
        return assess_recovery_capacity(
            root,
            mode="disk_space",
            maximum_file_count=100,
            maximum_bytes=100,
            planned_file_count=1,
            planned_bytes=25,
            usage_cache_seconds=120,
        )

    first = check()  # 40 + 25
    assert first.allowed
    # The first write lands; the second check reuses the walk (40) and counts the first
    # action's reservation: 40 + 25 + 25 = 90, allowed without walking again.
    (root / "op" / "w1.mp3").write_bytes(b"x" * 25)
    second = check()
    assert second.allowed and len(walks) == 1
    # The reported figures stay the walk's (a preview and its execution agree).
    assert (
        (second.current_file_count, second.current_bytes)
        == (1, 40)
        == (
            first.current_file_count,
            first.current_bytes,
        )
    )
    (root / "op" / "w2.mp3").write_bytes(b"x" * 25)
    # 40 + 50 reserved + 25 planned = 115 > 100: walked again, and the exact 90 + 25 refuses.
    # (Before 0.7.74 the reused 40 + 25 allowed it: 115 bytes past a 100-byte limit.)
    third = check()
    assert not third.allowed
    assert third.current_bytes == 90
    assert len(walks) == 2


def test_a_refusal_from_a_reused_figure_is_measured_again_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _store(tmp_path, 60)
    walks = _count_walks(monkeypatch)

    def check(planned: int) -> recovery_capacity.RecoveryCapacityAssessment:
        return assess_recovery_capacity(
            root,
            mode="disk_space",
            maximum_file_count=100,
            maximum_bytes=100,
            planned_file_count=1,
            planned_bytes=planned,
            usage_cache_seconds=120,
        )

    assert check(30).allowed  # reserves 30: the reused figure is now 90
    # The 30 bytes were never written (the action stopped); the folder was also pruned.
    (root / "op" / "0.mp3").unlink()
    later = check(30)  # 90 + 30 > 100 from the reused figure; the live walk says 0 + 30
    assert later.allowed and later.current_bytes == 0
    assert len(walks) == 2


def test_the_desktop_default_still_walks_every_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _store(tmp_path, 1)
    walks = _count_walks(monkeypatch)
    for _ in range(3):
        assess_recovery_capacity(
            root,
            mode="both",
            maximum_file_count=10,
            maximum_bytes=10_000,
            planned_file_count=1,
            planned_bytes=1,
        )
    assert len(walks) == 3


def test_journal_mark_moves_with_any_recorded_write(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    before = recovery_journal_mark(factory)
    assert len(before) == len(RECOVERY_JOURNALS) and -1 not in before
    WorkflowActivityEventStore(factory).append(
        operation_kind="backup_clear",
        event_type="STARTED",
        source_path=tmp_path,
        message="Clearing synthetic backups.",
        operation_id="a" * 32,
    )
    after = recovery_journal_mark(factory)
    assert after != before


def test_a_measurement_is_current_only_while_nothing_could_have_changed_it(
    tmp_path: Path,
) -> None:
    root = _store(tmp_path, 3)
    measurement = measure_recovery_usage(root, journal_mark=lambda: (1, 2))
    key = recovery_root_key(root)
    now = measurement.started_monotonic + 1
    assert measurement_is_current(measurement, root_key=key, journal_mark=(1, 2), now=now)
    assert not measurement_is_current(measurement, root_key=key, journal_mark=(1, 3), now=now)
    assert not measurement_is_current(
        measurement, root_key=recovery_root_key(tmp_path), journal_mark=(1, 2), now=now
    )
    assert not measurement_is_current(
        measurement,
        root_key=key,
        journal_mark=(1, 2),
        now=measurement.started_monotonic + CURRENT_FOR_SECONDS + 1,
    )
    assert not measurement_is_current(None, root_key=key, journal_mark=(1, 2), now=now)
    unreadable = measure_recovery_usage(root, journal_mark=lambda: (-1, 2))
    assert not measurement_is_current(unreadable, root_key=key, journal_mark=(-1, 2), now=now)
    unmarked = measure_recovery_usage(root)
    assert not measurement_is_current(unmarked, root_key=key, journal_mark=(1, 2), now=now)


def test_an_action_allowed_while_the_folder_was_walked_still_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reservation made during a walk may be missing from it: it is carried, never dropped."""

    root = _store(tmp_path, 50)
    real = recovery_capacity._recovery_usage
    assess = recovery_capacity.assess_recovery_capacity

    def check(planned: int) -> recovery_capacity.RecoveryCapacityAssessment:
        return assess(
            root,
            mode="disk_space",
            maximum_file_count=100,
            maximum_bytes=100,
            planned_file_count=1,
            planned_bytes=planned,
            usage_cache_seconds=120,
        )

    assert check(10).allowed  # the first walk: 50

    def walk_with_a_concurrent_action(path: Path) -> tuple[int, int]:
        recovery_capacity._reserve(path, 1, 40)  # another thread's action, allowed meanwhile
        return real(path)

    monkeypatch.setattr(recovery_capacity, "_recovery_usage", walk_with_a_concurrent_action)
    # Reused 50 + 10 reserved + 45 > 100: walked again; the walk is 50, but the 40 bytes
    # allowed during it may not be in it: 50 + 40 + 45 > 100 is refused, not allowed.
    refused = check(45)
    assert not refused.allowed
    assert "could not be confirmed" in refused.message
