from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application import recovery_capacity
from beatneat.application.recovery_capacity import (
    RecoveryCapacityError,
    assess_recovery_capacity,
    clear_recovery_usage_cache,
)


def test_disabled_recovery_limit_reports_usage_without_blocking(tmp_path: Path) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "one.mp3").write_bytes(b"1234")

    result = assess_recovery_capacity(
        root,
        mode="disabled",
        maximum_file_count=1,
        maximum_bytes=4,
        planned_file_count=20,
        planned_bytes=100,
    )

    assert result.current_file_count == 1
    assert result.current_bytes == 4
    assert result.allowed


@pytest.mark.parametrize(
    ("mode", "planned_file_count", "planned_bytes", "reason"),
    (
        ("file_count", 2, 1, "file-count limit"),
        ("disk_space", 1, 7, "disk-space limit"),
    ),
)
def test_enabled_recovery_limit_blocks_before_the_action_exceeds_capacity(
    tmp_path: Path,
    mode: str,
    planned_file_count: int,
    planned_bytes: int,
    reason: str,
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "existing.mp3").write_bytes(b"1234")

    result = assess_recovery_capacity(
        root,
        mode=mode,
        maximum_file_count=2,
        maximum_bytes=10,
        planned_file_count=planned_file_count,
        planned_bytes=planned_bytes,
    )

    assert not result.allowed
    assert reason in result.message


def test_recovery_usage_refuses_links_instead_of_undercounting(tmp_path: Path) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    target = tmp_path / "target.mp3"
    target.write_bytes(b"bytes")
    try:
        (root / "linked.mp3").symlink_to(target)
    except OSError:
        pytest.skip("This Windows account cannot create symbolic links.")

    with pytest.raises(RecoveryCapacityError, match="link"):
        assess_recovery_capacity(
            root,
            mode="file_count",
            maximum_file_count=10,
            maximum_bytes=1_000,
            planned_file_count=1,
            planned_bytes=5,
        )


def test_both_limits_are_enforced_and_low_free_space_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "existing.mp3").write_bytes(b"1234")
    monkeypatch.setattr(
        "beatneat.application.recovery_capacity.shutil.disk_usage",
        lambda _path: SimpleNamespace(total=1_000, used=940, free=60),
    )

    result = assess_recovery_capacity(
        root,
        mode="both",
        maximum_file_count=3_000,
        maximum_bytes=5 * 1024**3,
        planned_file_count=1,
        planned_bytes=20,
        minimum_free_percent=5,
    )

    assert result.allowed
    assert result.disk_free_percent == pytest.approx(6.0)
    assert result.projected_disk_free_percent == pytest.approx(4.0)
    assert result.low_disk_warning
    assert "below the configured 5%" in result.message


def _assess(root: Path, cache_seconds: float):
    return assess_recovery_capacity(
        root,
        mode="both",
        maximum_file_count=100,
        maximum_bytes=10_000,
        planned_file_count=1,
        planned_bytes=10,
        usage_cache_seconds=cache_seconds,
    )


def test_batch_callers_reuse_a_recent_tree_measurement(tmp_path: Path, monkeypatch) -> None:
    clear_recovery_usage_cache()
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "one.mp3").write_bytes(b"1234")
    walks = []
    real_usage = recovery_capacity._recovery_usage
    monkeypatch.setattr(
        recovery_capacity, "_recovery_usage", lambda path: walks.append(path) or real_usage(path)
    )

    first = _assess(root, 120)
    (root / "two.mp3").write_bytes(b"56")
    second = _assess(root, 120)

    assert len(walks) == 1
    assert (
        (second.current_file_count, second.current_bytes)
        == (1, 4)
        == (
            first.current_file_count,
            first.current_bytes,
        )
    )
    clear_recovery_usage_cache()
    assert _assess(root, 120).current_file_count == 2
    assert len(walks) == 2


def test_expired_or_disabled_cache_measures_live(tmp_path: Path, monkeypatch) -> None:
    clear_recovery_usage_cache()
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "one.mp3").write_bytes(b"1234")
    clock = [1000.0]
    monkeypatch.setattr(recovery_capacity.time, "monotonic", lambda: clock[0])

    assert _assess(root, 120).current_file_count == 1
    (root / "two.mp3").write_bytes(b"56")
    assert _assess(root, 0).current_file_count == 2  # default callers always walk the tree
    clock[0] += 121
    assert _assess(root, 120).current_file_count == 2


def test_cache_duration_is_bounded(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="cache duration"):
        _assess(tmp_path, 3601)
