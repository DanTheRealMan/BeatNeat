"""0.7.88 part A: the recovery limit proposed from the recovery volume, the warnings above it,
the limit that follows it, the refusal that names it and the batch forecast (pure logic)."""

from __future__ import annotations

import itertools
import posixpath
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application import recovery_capacity
from beatneat.application import recovery_limit as recovery_limit_module
from beatneat.application.recovery_capacity import (
    assess_recovery_capacity,
    clear_recovery_usage_cache,
    evaluate_recovery_capacity,
    measure_recovery_limit,
    measure_recovery_usage,
)
from beatneat.application.recovery_limit import (
    GIB,
    MAX_PROPOSED_BYTES,
    RecoveryLimitPolicy,
    effective_recovery_limits,
    forecast_recovery_batches,
    format_limit,
    propose_recovery_limit,
    recovery_limit_warnings,
    recovery_volume_label,
    tidy_floor,
)

TB = 1000**4
TIB = 1024**4
# Example: the recovery folder on M: and its volume.
PRODUCTION = {
    "current_bytes": int(255.9 * GIB),
    "current_file_count": 31_274,
    "disk_total_bytes": 16 * TB,
    "disk_free_bytes": 10 * TB,
    "minimum_free_percent": 5,
    "share_percent": 50,
    "volume": "M:",
}


@pytest.fixture(autouse=True)
def _no_cached_walks() -> Any:
    clear_recovery_usage_cache()
    yield
    clear_recovery_usage_cache()


def test_the_production_volume_proposes_4500_gib() -> None:
    proposal = propose_recovery_limit(**PRODUCTION)  # type: ignore[arg-type]

    assert proposal.code == "proposed" and proposal.available
    assert proposal.proposed_bytes == 4_500 * GIB
    assert proposal.summary == (
        "Proposed: 4,500 GiB (based on 9.1 TiB free on M:, keeping 5% free)"
    )
    reserve = -(-16 * TB * 5 // 100)
    assert proposal.reserve_bytes == reserve
    assert proposal.headroom_bytes == 10 * TB - reserve
    assert proposal.volume_capacity_bytes == PRODUCTION["current_bytes"] + 10 * TB - reserve
    assert "50% of that headroom" in proposal.explanation
    assert "never use all" in proposal.explanation
    # The file count at the folder's average file size, rounded down to two figures.
    assert proposal.proposed_file_count == 540_000
    assert "8.4 MiB per file" in proposal.file_count_explanation


@pytest.mark.parametrize(
    ("used", "total", "free", "reserve_percent", "share"),
    list(
        itertools.product(
            (0, 1, 700 * 1024**2, int(255.9 * GIB), 3 * TIB),
            (10**6, 64 * GIB, 16 * TB),
            (0.0, 0.01, 0.05, 0.3, 0.999, 1.0),
            (0, 5, 50),
            (1, 50, 90),
        )
    ),
)
def test_a_proposal_never_uses_all_the_available_space(
    used: int, total: int, free: float, reserve_percent: int, share: int
) -> None:
    free_bytes = int(total * free)
    proposal = propose_recovery_limit(
        current_bytes=used,
        current_file_count=0 if used == 0 else max(1, used // (8 * 1024**2)),
        disk_total_bytes=total,
        disk_free_bytes=free_bytes,
        minimum_free_percent=reserve_percent,
        share_percent=share,
    )
    assert proposal.available and proposal.proposed_bytes is not None
    reserve = -(-total * reserve_percent // 100)
    headroom = free_bytes - reserve
    proposed = proposal.proposed_bytes
    if proposal.code == "no_headroom":
        # Without headroom: the current usage, so nothing may grow.
        assert proposed == used
        assert "no headroom" in proposal.explanation
    else:
        assert headroom > 0
        assert used < proposed <= used + headroom * share // 100
        # Strictly below what the volume could hold while keeping the reserve.
        assert proposed < used + headroom
        # The growth always leaves the reserve free.
        assert free_bytes - (proposed - used) >= reserve
    if proposal.proposed_file_count is not None:
        assert proposal.proposed_file_count >= proposal.current_file_count


def test_no_headroom_proposes_the_current_usage_and_says_why() -> None:
    # 4% free with a 5% reserve: the reserve is larger than the free space.
    proposal = propose_recovery_limit(
        current_bytes=40 * GIB,
        current_file_count=4_000,
        disk_total_bytes=1_000 * GIB,
        disk_free_bytes=40 * GIB,
        minimum_free_percent=5,
        share_percent=50,
        volume="D:",
    )
    assert proposal.code == "no_headroom"
    assert proposal.proposed_bytes == 40 * GIB
    assert proposal.proposed_file_count == 4_000
    assert proposal.headroom_bytes is not None and proposal.headroom_bytes < 0
    assert "no headroom" in proposal.summary
    assert "refused until space is freed" in proposal.explanation


def test_a_tiny_volume_still_gets_a_proposal_below_its_free_space() -> None:
    proposal = propose_recovery_limit(
        current_bytes=0,
        current_file_count=0,
        disk_total_bytes=100 * 1024**2,
        disk_free_bytes=50 * 1024**2,
        minimum_free_percent=5,
        share_percent=50,
    )
    assert proposal.code == "proposed"
    assert proposal.proposed_bytes == 22 * 1024**2
    assert format_limit(22 * 1024**2) == "22.0 MiB"
    # An empty folder has no average file size: no file-count proposal.
    assert proposal.proposed_file_count is None
    assert "empty" in proposal.file_count_explanation


@pytest.mark.parametrize(
    ("total", "free"),
    [(0, 0), (-1, 10), (100, 101), (100, -5)],
)
def test_an_implausible_volume_gives_no_proposal(total: int, free: int) -> None:
    proposal = propose_recovery_limit(
        current_bytes=10,
        current_file_count=1,
        disk_total_bytes=total,
        disk_free_bytes=free,
        minimum_free_percent=5,
        share_percent=50,
        volume="\\\\nas\\recovery",
        volume_kind="network",
    )
    assert not proposal.available and proposal.code == "volume_implausible"
    assert proposal.proposed_bytes is None
    assert "implausible" in proposal.summary


def test_a_huge_volume_is_capped_at_the_settings_maximum() -> None:
    proposal = propose_recovery_limit(
        current_bytes=0,
        current_file_count=0,
        disk_total_bytes=10 * 1024**5,
        disk_free_bytes=9 * 1024**5,
        minimum_free_percent=0,
        share_percent=90,
    )
    assert proposal.capped and proposal.proposed_bytes == MAX_PROPOSED_BYTES


@pytest.mark.parametrize("share", [0, 91, 100, True])
def test_the_share_is_bounded_below_100(share: Any) -> None:
    with pytest.raises(ValueError):
        propose_recovery_limit(
            current_bytes=0,
            current_file_count=0,
            disk_total_bytes=100,
            disk_free_bytes=50,
            minimum_free_percent=5,
            share_percent=share,
        )


def test_tidy_floor_keeps_two_figures_and_never_drops_to_the_current_usage() -> None:
    assert tidy_floor(int(4_540.3 * GIB), above=0) == 4_500 * GIB
    assert tidy_floor(int(13.7 * GIB), above=0) == 13 * GIB
    # 256.7 GiB over a usage of 256.4 GiB: no tidier value above the usage but the MiB ones.
    used = int(256.4 * GIB)
    tidy = tidy_floor(int(256.7 * GIB), above=used)
    assert used < tidy <= int(256.7 * GIB)
    assert tidy_floor(5, above=4) == 5


def test_volume_labels() -> None:
    assert recovery_volume_label("m:\\mp3 cleaner recovery") == "M:"
    assert recovery_volume_label("\\\\nas\\music\\Recovery") == "\\\\nas\\music"
    assert recovery_volume_label("/srv/recovery") in {"/", ""}


def test_volume_labels_read_windows_syntax_where_os_path_is_posix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.7.95: on Linux (the CI runners) ``os.path.splitdrive`` finds no drive in ``M:\\...``;
    the label still names the volume. The module's ``os`` reads paths the POSIX way here, so the
    Windows matrix proves it too."""

    monkeypatch.setattr(recovery_limit_module, "os", SimpleNamespace(path=posixpath))
    assert recovery_volume_label("m:\\mp3 cleaner recovery") == "M:"
    assert recovery_volume_label("M:/MP3 Cleaner Recovery") == "M:"
    assert recovery_volume_label("\\\\nas\\music\\Recovery") == "\\\\nas\\music"
    assert recovery_volume_label("/srv/recovery") == "/"
    # POSIX names that only resemble Windows syntax keep the POSIX reading.
    assert recovery_volume_label("//nas/music/Recovery") == "/"
    assert recovery_volume_label("Yx:\\recovery") == ""
    assert recovery_volume_label("relative/recovery") == ""


# -- warnings and the limit that follows -----------------------------------------------------


def _production_proposal() -> Any:
    return propose_recovery_limit(**PRODUCTION)  # type: ignore[arg-type]


def test_a_manual_limit_below_the_proposal_has_no_warning() -> None:
    warnings = recovery_limit_warnings(
        _production_proposal(),
        mode="both",
        sizing="manual",
        maximum_bytes=1 * TIB,
        maximum_file_count=100_000,
    )
    assert warnings == ()


def test_a_manual_limit_above_the_proposal_is_warned() -> None:
    (warning,) = recovery_limit_warnings(
        _production_proposal(),
        mode="disk_space",
        sizing="manual",
        maximum_bytes=6_000 * GIB,
        maximum_file_count=100_000,
    )
    assert (warning.code, warning.level, warning.setting) == (
        "above_proposal",
        "warning",
        "recovery_max_bytes",
    )
    assert "6,000 GiB" in warning.message and "Proposed: 4,500 GiB" in warning.message
    assert "allowed" in warning.message


def test_a_limit_beyond_the_volume_is_warned_strongly() -> None:
    (warning,) = recovery_limit_warnings(
        _production_proposal(),
        mode="both",
        sizing="manual",
        maximum_bytes=20 * TIB,
        maximum_file_count=100_000,
    )
    assert (warning.code, warning.level) == ("beyond_volume", "strong")
    assert "could fill the disk" in warning.message
    assert "M:" in warning.message


def test_file_count_warnings() -> None:
    proposal = _production_proposal()
    (count,) = recovery_limit_warnings(
        proposal, mode="both", sizing="manual", maximum_bytes=GIB, maximum_file_count=900_000
    )
    assert (count.code, count.setting) == ("above_proposal", "recovery_max_file_count")
    smaller = propose_recovery_limit(
        **{**PRODUCTION, "disk_total_bytes": 8 * TB, "disk_free_bytes": 4 * TB}
    )  # type: ignore[arg-type]
    (strong,) = recovery_limit_warnings(
        smaller, mode="file_count", sizing="manual", maximum_bytes=GIB, maximum_file_count=1_000_000
    )
    # 1,000,000 files at 8.4 MiB (8 TiB) is more than a 4 TB-free volume could hold with only
    # the count limited.
    assert (strong.code, strong.level) == ("beyond_volume", "strong")
    assert "could fill the disk" in strong.message
    # The space limit is not enforced in file_count mode: no space warning.
    assert (
        recovery_limit_warnings(
            proposal,
            mode="file_count",
            sizing="manual",
            maximum_bytes=20 * TIB,
            maximum_file_count=1,
        )
        == ()
    )


def test_following_the_proposal_warns_only_without_one() -> None:
    proposal = _production_proposal()
    assert (
        recovery_limit_warnings(
            proposal,
            mode="both",
            sizing="follow_proposal",
            maximum_bytes=20 * TIB,
            maximum_file_count=1,
        )
        == ()
    )
    unavailable = propose_recovery_limit(
        current_bytes=0,
        current_file_count=0,
        disk_total_bytes=0,
        disk_free_bytes=0,
        minimum_free_percent=5,
        share_percent=50,
    )
    (warning,) = recovery_limit_warnings(
        unavailable,
        mode="both",
        sizing="follow_proposal",
        maximum_bytes=GIB,
        maximum_file_count=1,
    )
    assert warning.code == "proposal_unavailable"
    assert "saved limits apply" in warning.message


def test_effective_limits() -> None:
    proposal = _production_proposal()
    manual = effective_recovery_limits(
        proposal, sizing="manual", maximum_bytes=256 * GIB, maximum_file_count=40_000
    )
    assert (manual.maximum_bytes, manual.maximum_file_count, manual.bytes_source) == (
        256 * GIB,
        40_000,
        "setting",
    )
    following = effective_recovery_limits(
        proposal, sizing="follow_proposal", maximum_bytes=256 * GIB, maximum_file_count=40_000
    )
    assert following.maximum_bytes == 4_500 * GIB
    assert following.maximum_file_count == 540_000
    assert following.bytes_source == following.file_count_source == "proposal"
    empty = propose_recovery_limit(
        current_bytes=0,
        current_file_count=0,
        disk_total_bytes=TIB,
        disk_free_bytes=TIB // 2,
        minimum_free_percent=5,
        share_percent=50,
    )
    no_count = effective_recovery_limits(
        empty, sizing="follow_proposal", maximum_bytes=GIB, maximum_file_count=3_000
    )
    assert (no_count.bytes_source, no_count.file_count_source) == ("proposal", "setting")
    assert no_count.maximum_file_count == 3_000


# -- the refusal names the need, the limit and the proposal ---------------------------------


def _measurement(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "root_key": "m:\\mp3 cleaner recovery",
        "file_count": 31_274,
        "total_bytes": int(255.9 * GIB),
        "disk_total_bytes": 16 * TB,
        "disk_free_bytes": 10 * TB,
        "started_monotonic": 0.0,
        "finished_monotonic": 0.0,
        "volume": "M:",
    }
    values.update(overrides)
    return recovery_capacity.RecoveryUsageMeasurement(**values)


def test_the_refusal_names_the_need_the_limit_and_the_proposal() -> None:
    assessment = evaluate_recovery_capacity(
        _measurement(),
        mode="both",
        maximum_file_count=1_000_000,
        maximum_bytes=256 * GIB,
        planned_file_count=500,
        planned_bytes=GIB // 2,
        minimum_free_percent=5,
        proposal_share_percent=50,
    )
    assert not assessment.allowed
    message = assessment.message
    assert message.startswith(
        "The recovery disk-space limit would be exceeded (256.4 GiB projected"
    )
    assert "256.0 GiB allowed" in message
    assert "This action needs 512.0 MiB" in message
    assert "Proposed limit for this volume: 4,500 GiB" in message
    assert "Maximum recovery space" in message and "follow the proposal" in message
    assert assessment.maximum_bytes == 256 * GIB and assessment.limit_source == "setting"
    assert assessment.proposal is not None and assessment.proposal.proposed_bytes == 4_500 * GIB
    assert (assessment.planned_file_count, assessment.planned_bytes) == (500, GIB // 2)


def test_a_refusal_without_a_higher_proposal_says_so() -> None:
    assessment = evaluate_recovery_capacity(
        _measurement(),
        mode="disk_space",
        maximum_file_count=1,
        maximum_bytes=8 * TIB,
        planned_file_count=1,
        planned_bytes=9 * TIB,
        minimum_free_percent=5,
        proposal_share_percent=50,
    )
    assert not assessment.allowed
    assert "not higher" in assessment.message


def test_following_the_proposal_enforces_it() -> None:
    allowed = evaluate_recovery_capacity(
        _measurement(),
        mode="both",
        maximum_file_count=40_000,
        maximum_bytes=256 * GIB,
        planned_file_count=500,
        planned_bytes=74 * GIB,
        minimum_free_percent=5,
        proposal_share_percent=50,
        limit_sizing="follow_proposal",
    )
    assert allowed.allowed and allowed.limit_source == "proposal"
    assert allowed.maximum_bytes == 4_500 * GIB
    refused = evaluate_recovery_capacity(
        _measurement(),
        mode="disk_space",
        maximum_file_count=40_000,
        maximum_bytes=256 * GIB,
        planned_file_count=1,
        planned_bytes=5 * TIB,
        minimum_free_percent=5,
        proposal_share_percent=50,
        limit_sizing="follow_proposal",
    )
    assert not refused.allowed
    assert "the proposed limit it follows" in refused.message
    # 0.8.61 (T0965): the setting is named in words, never by its key.
    assert "raise the proposal's share" in refused.message
    assert "recovery_limit_proposal_share_percent" not in refused.message


def test_the_file_count_refusal_names_the_proposed_count() -> None:
    assessment = evaluate_recovery_capacity(
        _measurement(),
        mode="both",
        maximum_file_count=31_300,
        maximum_bytes=8 * TIB,
        planned_file_count=100,
        planned_bytes=GIB,
        minimum_free_percent=5,
        proposal_share_percent=50,
    )
    assert assessment.message.startswith("The recovery file-count limit would be exceeded")
    assert "adds 100 files" in assessment.message
    assert "Proposed file-count limit for this volume: 540,000" in assessment.message


def test_one_more_backup_is_one_file() -> None:
    assessment = evaluate_recovery_capacity(
        _measurement(file_count=423),
        mode="both",
        maximum_file_count=423,
        maximum_bytes=8 * TIB,
        planned_file_count=1,
        planned_bytes=GIB,
        minimum_free_percent=5,
        proposal_share_percent=50,
    )
    assert not assessment.allowed
    assert "adds 1 file to the 423" in assessment.message


def test_without_a_share_the_assessment_is_unchanged() -> None:
    assessment = evaluate_recovery_capacity(
        _measurement(),
        mode="disk_space",
        maximum_file_count=1,
        maximum_bytes=256 * GIB,
        planned_file_count=1,
        planned_bytes=GIB,
    )
    assert assessment.proposal is None
    assert assessment.message == (
        "The recovery disk-space limit would be exceeded (256.9 GiB projected; 256.0 GiB allowed)."
    )


def test_assess_proposes_from_the_live_folder(tmp_path: Path) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "one.mp3").write_bytes(b"x" * 4096)
    assessment = assess_recovery_capacity(
        root,
        mode="disk_space",
        maximum_file_count=10,
        maximum_bytes=4096,
        planned_file_count=1,
        planned_bytes=10,
        proposal_share_percent=50,
    )
    # The test disk (conftest): 1 TiB with 512 GiB free.
    assert not assessment.allowed
    assert assessment.proposal is not None and assessment.proposal.code == "proposed"
    assert "Proposed limit for this volume" in assessment.message


# -- the read-only report -------------------------------------------------------------------


def _report(root: Path | None, **overrides: Any) -> Any:
    values: dict[str, Any] = {
        "mode": "both",
        "maximum_file_count": 3_000,
        "maximum_bytes": 5 * GIB,
        "minimum_free_percent": 5,
        "share_percent": 50,
        "sizing": "manual",
    }
    values.update(overrides)
    return measure_recovery_limit(root, **values)


def test_the_report_measures_proposes_and_warns(tmp_path: Path) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "a.mp3").write_bytes(b"a" * 1000)
    report = _report(root, maximum_bytes=600 * GIB)
    assert report.measured and report.current_file_count == 1 and report.current_bytes == 1000
    assert report.proposal.code == "proposed"
    assert report.proposal.proposed_bytes == 230 * GIB
    assert [warning.code for warning in report.warnings] == ["beyond_volume"]
    assert report.effective_maximum_bytes == 600 * GIB
    following = _report(root, sizing="follow_proposal")
    assert following.effective_maximum_bytes == 230 * GIB and following.limit_source == "proposal"


def test_no_backup_directory_gives_no_proposal() -> None:
    report = _report(None)
    assert not report.measured
    assert report.proposal.code == "no_backup_directory"
    assert "no backup directory" in report.proposal.explanation


def test_an_unreadable_volume_gives_no_proposal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()

    def unreachable(_path: object) -> SimpleNamespace:
        raise OSError("The network path was not found")

    monkeypatch.setattr(recovery_capacity.shutil, "disk_usage", unreachable)
    report = _report(root)
    assert not report.measured
    assert report.proposal.code == "volume_unreadable"
    assert "could not be read" in report.proposal.explanation
    assert report.effective_maximum_bytes == 5 * GIB


def test_a_folder_that_cannot_be_measured_gives_no_proposal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()

    def refuse(_root: Path, _cancelled: object) -> tuple[int, int]:
        raise recovery_capacity.RecoveryCapacityError(
            "The recovery location contains a link or reparse point."
        )

    monkeypatch.setattr(recovery_capacity, "_walk", refuse)
    report = _report(root, usage_cache_seconds=0)
    assert report.proposal.code == "usage_unreadable"
    assert "link" in report.proposal.explanation


def test_the_background_measurement_names_its_volume(tmp_path: Path) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    measurement = measure_recovery_usage(root)
    assert measurement.volume == recovery_volume_label(root.absolute())


# -- the batch forecast ---------------------------------------------------------------------


def _forecast(needs: list[tuple[int, int]], **policy: Any) -> Any:
    values: dict[str, Any] = {
        "mode": "both",
        "maximum_file_count": 1_000_000,
        "maximum_bytes": 256 * GIB,
        "minimum_free_percent": 5,
        "share_percent": 50,
        "sizing": "manual",
    }
    values.update(policy)
    return forecast_recovery_batches(
        needs,
        current_file_count=31_274,
        current_bytes=200 * GIB,
        disk_total_bytes=16 * TB,
        disk_free_bytes=10 * TB,
        policy=RecoveryLimitPolicy(**values),
        volume="M:",
    )


def test_the_forecast_flags_the_batches_that_would_exceed() -> None:
    forecast = _forecast([(500, 10 * GIB)] * 13)
    assert forecast.status == "exceeds"
    assert [item.status for item in forecast.batches] == ["fits"] * 5 + ["exceeds"] * 8
    assert forecast.first_exceeding == 5 and forecast.batches_exceeding == 8
    assert forecast.need_more_bytes == 74 * GIB
    assert forecast.headline.startswith(
        "8 batches would exceed the recovery limit (need 74.0 GiB more; proposed limit"
    )
    assert "Raising Maximum recovery space to the proposal would let every batch run" in (
        forecast.headline
    )
    assert forecast.batches[5].over_bytes == 4 * GIB
    assert forecast.batches[5].limit_bytes == 256 * GIB


def test_a_smaller_later_batch_still_fits() -> None:
    forecast = _forecast([(10, 50 * GIB), (10, 10 * GIB), (10, 1 * GIB)])
    # 200 + 50 = 250 fits; +10 = 260 exceeds; +1 = 251 fits what is left.
    assert [item.status for item in forecast.batches] == ["fits", "exceeds", "fits"]


def test_the_forecast_fits() -> None:
    forecast = _forecast([(10, GIB)] * 3)
    assert forecast.status == "fits"
    assert forecast.headline == (
        "All 3 batches fit the recovery limit: 203.0 GiB projected; 256 GiB allowed."
    )


def test_the_forecast_follows_the_growing_proposal() -> None:
    forecast = _forecast([(500, 10 * GIB)] * 13, sizing="follow_proposal")
    assert forecast.status == "fits"
    limits = [item.limit_bytes for item in forecast.batches]
    assert limits[0] == forecast.proposal.proposed_bytes
    assert limits == sorted(limits)
    assert "the proposal it follows" in forecast.headline


def test_the_forecast_with_limits_disabled_and_the_reserve() -> None:
    forecast = forecast_recovery_batches(
        [(1, 30 * GIB)],
        current_file_count=0,
        current_bytes=0,
        disk_total_bytes=1_000 * GIB,
        disk_free_bytes=60 * GIB,
        policy=RecoveryLimitPolicy("disabled", 1, 1, 5, 50, "manual"),
    )
    assert forecast.status == "not_limited"
    assert forecast.low_disk_warning
    assert "low-disk reserve" in forecast.headline


def test_a_run_the_volume_cannot_hold_says_so() -> None:
    forecast = forecast_recovery_batches(
        [(1, 60 * GIB)],
        current_file_count=1,
        current_bytes=GIB,
        disk_total_bytes=100 * GIB,
        disk_free_bytes=50 * GIB,
        policy=RecoveryLimitPolicy("disk_space", 1, 10 * GIB, 5, 50, "manual"),
        volume="E:",
    )
    assert forecast.status == "exceeds"
    assert "E: cannot hold them all" in forecast.headline


def test_a_report_reuses_a_checks_walk_but_never_caches_its_own(tmp_path: Path) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "a.mp3").write_bytes(b"a" * 100)
    report = _report(root)
    assert not report.reused_walk
    # A file added outside a journaled write: a capacity check walks afresh and sees it.
    assert recovery_capacity._USAGE_CACHE == {}
    (root / "b.mp3").write_bytes(b"b" * 100)
    assessment = assess_recovery_capacity(
        root,
        mode="file_count",
        maximum_file_count=2,
        maximum_bytes=GIB,
        planned_file_count=1,
        planned_bytes=1,
        usage_cache_seconds=120,
    )
    assert not assessment.allowed and assessment.current_file_count == 2
    reused = _report(root)
    assert reused.reused_walk and reused.current_file_count == 2
