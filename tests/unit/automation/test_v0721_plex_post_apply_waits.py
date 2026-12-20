"""v0.7.21: Full Auto's post-apply Plex waits follow the work, not a fixed timer.

Example: a 7-track Full Auto batch (6 written) spent 518 s in post-apply Plex work
and 250-track batches 481-961 s, mostly waiting for Plex's library-wide scan flag (a scan wait of up
to 300 s, a regroup settle of up to 120 s) and the 45 s poster re-check delay. A wait for a few
targeted tracks now ends once they have converged, and the delayed poster re-check covers only
albums whose Plex poster this batch changed.
"""

from __future__ import annotations

import time as real_time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0721_renamed_reverification import _plex_service, _ReaddingPlex

import beatneat.automation.service as automation_module
from beatneat.automation.service import AutomationService, _plex_poster_recheck_paths


class _Clock:
    """A monotonic clock that only ``sleep`` advances, so waits cost no real time."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(0.0, seconds)

    @staticmethod
    def time() -> float:
        return real_time.time()


class _BusyPlex(_ReaddingPlex):
    """Plex whose library keeps reporting a scan; a folder scan indexes the renamed file."""

    def __init__(self, plex_path: str) -> None:
        super().__init__(plex_path)
        self.indexed = []
        self.scanning_checks = 0

    def scan_directory(self, _library_key: str, _directory: str) -> None:
        self.indexed = ["42"]

    def library_is_scanning(self, _library_key: str) -> bool:
        self.scanning_checks += 1
        return True


class _Tracker:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def emit(self, _stage: str, message: str, **_kwargs: object) -> None:
        self.messages.append(message)


def _busy_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> tuple[AutomationService, _BusyPlex, Path, _Clock]:
    service, _fake, renamed = _plex_service(tmp_path, monkeypatch, name)
    busy = _BusyPlex(_fake.plex_path)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: busy)
    clock = _Clock()
    monkeypatch.setattr(automation_module, "time", clock)
    return service, busy, renamed, clock


def test_a_scan_wait_ends_when_its_targets_converge(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(automation_module, "time", clock)
    busy = _BusyPlex("/music/a.mp3")
    probes: list[float] = []
    answers = iter([False, ValueError("Plex unavailable"), True])

    def converged() -> bool:
        probes.append(clock.now)
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    tracker = _Tracker()
    started = clock.now
    settled = AutomationService._wait_for_plex_scan(
        busy,  # type: ignore[arg-type]
        "1",
        is_cancelled=None,
        tracker=tracker,  # type: ignore[arg-type]
        converged=converged,
    )

    assert settled is True
    # Probed every six seconds while the scan was active; a probe error is not convergence.
    assert [round(value - started) for value in probes] == [6, 12, 18]
    assert any("converged" in message for message in tracker.messages)

    # Without a probe the wait keeps its five-minute bound.
    clock.now = started = 0.0
    assert (
        AutomationService._wait_for_plex_scan(
            busy,  # type: ignore[arg-type]
            "1",
            is_cancelled=None,
            tracker=_Tracker(),  # type: ignore[arg-type]
        )
        is False
    )
    assert clock.now - started >= 300


@pytest.mark.parametrize("indexed", [True, False], ids=["indexed", "never-indexed"])
def test_the_renamed_lane_stops_waiting_once_its_tracks_are_indexed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, indexed: bool
) -> None:
    service, busy, renamed, _clock = _busy_service(tmp_path, monkeypatch, "mp3-cleaner-uat-busy")
    if not indexed:
        monkeypatch.setattr(busy, "scan_directory", lambda *_args: None)
    try:
        result = service._automatic_plex_after_apply(
            [renamed], scan_required=True, scan_roots=[renamed.parent]
        )
    finally:
        service.close()

    assert result is not None
    settle_failures = [
        item for item in result["failed_items"] if "did not settle" in item["message"]
    ]
    if indexed:
        assert result["verification"]["counts"]["synchronized"] == 1
        assert result["scan_wait_converged_early_count"] == 1
        assert result["scan_wait_seconds"] < 30
        assert settle_failures == []
        assert result["status"] == "accepted"
    else:
        # A track Plex never indexes is never counted: the wait keeps its bound, and the
        # full-library fallback scan is a new scan with its own bound. (0.7.22 removed the
        # 64-track probe limit this case used to test; see test_v0722_plex_scan_waits.py.)
        assert result["verification"]["counts"]["not_in_plex"] == 1
        assert result["library_scan_fallback_count"] == 1
        assert result["scan_wait_converged_early_count"] == 0
        assert result["scan_wait_count"] == 2
        assert result["scan_wait_seconds"] >= 600
        assert result["scan_wait_probe_count"] > 0
        assert len(settle_failures) == 1


@pytest.mark.parametrize("settle_early", [True, False])
def test_the_immediate_regroup_settle_ends_when_nothing_needs_a_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settle_early: bool
) -> None:
    service, busy, renamed, _clock = _busy_service(tmp_path, monkeypatch, "mp3-cleaner-uat-settle")
    busy.indexed = ["42"]
    try:
        lane, summary = service._plex_regroup_pass(
            [renamed],
            allowed_fields_by_path=None,
            progress=None,
            is_cancelled=None,
            settle_early=settle_early,
        )
    finally:
        service.close()

    assert lane is None
    assert summary["status"] == "converged"
    assert summary["settled_early"] is settle_early
    if settle_early:
        assert summary["scan_settled"] is True
        assert summary["settle_seconds"] < 30
    else:
        # The delayed re-check keeps waiting for the scan (bounded by 120 s).
        assert summary["scan_settled"] is False
        assert summary["settle_seconds"] >= 120


def test_the_poster_recheck_covers_only_posters_this_batch_changed() -> None:
    changed, differs, unchanged, unverified = (
        Path(f"C:/Music/{name}.mp3") for name in ("changed", "differs", "unchanged", "unverified")
    )
    plex_sync: dict[str, Any] = {
        "field_repaired_paths": {"artwork": [str(changed)], "album": [str(unchanged)]},
        "verification": {
            "items": [
                {"source_path": str(changed), "status": "synchronized", "differences": {}},
                {
                    "source_path": str(differs),
                    "status": "different",
                    "differences": {"artwork": ["present", "missing"]},
                },
                {"source_path": str(unchanged), "status": "synchronized", "differences": {}},
            ]
        },
    }
    paths = [changed, differs, unchanged, unverified]

    assert _plex_poster_recheck_paths(paths, plex_sync) == [changed, differs, unverified]
    assert _plex_poster_recheck_paths(paths, None) == paths
    assert _plex_poster_recheck_paths([unchanged], plex_sync) == []


def test_nothing_to_recheck_skips_the_settle_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    service = object.__new__(AutomationService)
    monkeypatch.setattr(
        service,
        "_wait_for_plex_recheck_delay",
        lambda *_args: pytest.fail("no delayed re-check without work"),
    )

    assert service._delayed_plex_rechecks(
        artwork_paths=[],
        metadata_paths=[],
        metadata_fields_by_path=None,
        is_cancelled=None,
        delay_seconds=45,
    ) == (None, None, {})
