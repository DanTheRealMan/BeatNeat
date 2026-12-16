"""0.7.78: the research-lane benchmark runs the real runs, lanes and limiter (synthetic work)."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.benchmark_research_lane import ROADMAP, _ideal_pipelined, run

from beatneat.automation.service import AutomationService


def test_the_benchmark_overlaps_the_lanes_only_with_the_setting_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An activity observer can miss a short overlap if both runs finish between samples.
    monkeypatch.setattr(AutomationService, "system_activity", lambda _service: {"lanes": None})
    report = run(groups=2, tracks=2, scale=100.0, requests=3, work_root=tmp_path)

    assert report["failed_runs"] == 0
    schedules = report["schedules"]
    assert set(schedules) == {"sequential", "pipelined", "pipelined_setting_off"}
    assert schedules["sequential"]["lanes_overlap_seconds"] == 0
    assert schedules["pipelined"]["lanes_overlap_seconds"] > 0
    # With research_lane_concurrent off the research run waits for the write instead.
    assert schedules["pipelined_setting_off"]["lanes_overlap_seconds"] == 0
    # 0.7.83: deterministic. The write run starts, the research run is submitted beside it, and
    # only then does the write go on (the benchmark's _WriteGate); before, a write of a few
    # tenths of a second could finish first and nothing queued (a flaky []).
    assert len(schedules["pipelined_setting_off"]["research_queued_seconds"]) == 1
    assert schedules["pipelined"]["research_queued_seconds"] == []
    for schedule in schedules.values():
        assert len(schedule["research_run_seconds"]) == 2
        assert len(schedule["write_run_seconds"]) == 2
    assert {"percent", "ideal_percent", "overlap_efficiency"} <= set(report["saving"])
    assert report["production_projection"]["upper_bound_saving_hours"] == 30.0
    assert not list(tmp_path.iterdir())  # the work folder is removed


def test_the_ideal_pipeline_overlaps_each_write_with_the_next_research() -> None:
    assert _ideal_pipelined([4.0, 4.0, 4.0], [3.0, 3.0, 3.0]) == 4.0 + 4.0 + 4.0 + 3.0
    assert _ideal_pipelined([2.0, 2.0], [5.0, 5.0]) == 2.0 + 5.0 + 5.0
    assert ROADMAP["research_hours"] + ROADMAP["write_hours"] > 87
