"""0.9.10: a long check of Plex's artists or of the artist names says how far it is on one scale,
and Cancel ends it within any of its reads, keeping nothing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0762_plex_artist_repair import _library

from beatneat.application.check_steps import CheckStep, CheckSteps, CheckStopped
from beatneat.application.run_names import RUN_KINDS
from beatneat.automation import artist_name_operations, plex_artist_repair_operations
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_artist_repair_operations import (
    CHECK_STEPS,
    invalidate_plex_artist_cache,
)
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import AutomationService

CHECKS = ("plex.artists.audit", "library.artist_names.audit")


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    # Every report of a small library is seen.
    monkeypatch.setattr("beatneat.application.check_steps.REPORT_SECONDS", 0.0)


class Run:
    """An operation run's hooks: it notes every report and cancels at the ``cancel``-th ask."""

    def __init__(self, cancel: int | None = None) -> None:
        self.cancel, self.asked = cancel, 0
        self.reports: list[tuple[int, int | None, str]] = []

    def _cancelled(self) -> bool:
        self.asked += 1
        return self.cancel is not None and self.asked >= self.cancel

    def hooks(self, kind: str) -> dict[str, Any]:
        assert kind == "items"
        return {
            "is_cancelled": self._cancelled,
            "progress": lambda *report: self.reports.append(report),
        }


def _check(service: AutomationService, operation: str, run: Run) -> dict[str, Any]:
    return service.invoke(operation, {"refresh": True}, controls=run)


def test_the_steps_share_one_scale_that_never_goes_back() -> None:
    seen: list[tuple[int, int | None, str]] = []
    now = iter(range(100))
    steps = CheckSteps(
        (CheckStep("files", 1, "Reading"), CheckStep("names", 3, "Comparing")),
        report=lambda *report: seen.append(report),
        songs=1_000,
        clock=lambda: float(next(now)),
    )
    steps.begin("files")
    steps.at(5, 10)
    steps.begin("names")
    steps.at(10, 20)
    steps.at(30, 20)  # more than expected
    assert [report[:2] for report in seen] == [
        (0, 1_000),
        (125, 1_000),
        (250, 1_000),
        (625, 1_000),
        (1_000, 1_000),
    ]
    assert seen[1][2] == "Step 1 of 2. Reading: 5 of 10"
    assert seen[-1][2] == "Step 2 of 2. Comparing: 30 of 30"
    steps.at(1, 20)
    assert seen[-1][0] == 1_000


def test_a_step_reports_at_most_ten_times_a_second_but_starts_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("beatneat.application.check_steps.REPORT_SECONDS", 0.1)
    seen: list[int] = []
    now = [0.0]
    steps = CheckSteps(
        (CheckStep("files", 1, "Reading"), CheckStep("names", 1, "Comparing")),
        report=lambda done, _total, _text: seen.append(done),
        songs=100,
        clock=lambda: now[0],
    )
    steps.begin("files")
    for done in range(1, 50):
        now[0] += 0.01
        steps.at(done, 50)
    assert len(seen) == 5
    steps.begin("names")
    assert seen[-1] == 50 and len(seen) == 6


@pytest.mark.parametrize("operation", CHECKS)
def test_a_check_as_a_run_counts_the_librarys_songs_and_names_each_step(
    tmp_path: Path, operation: str
) -> None:
    service, _plex, _music = _library(tmp_path)
    run = Run()
    result = _check(service, operation, run)
    assert result["summary"] and "cancelled" not in result
    places = [done for done, _total, _text in run.reports]
    assert places == sorted(places) and {total for _done, total, _text in run.reports} == {8}
    named = [text for _done, _total, text in run.reports]
    expected = CHECK_STEPS if operation == "plex.artists.audit" else CHECK_STEPS[:4]
    for number, step in enumerate(expected, 1):
        assert any(
            text.startswith(f"Step {number} of {len(expected)}. {step.text}") for text in named
        )
    assert RUN_SPECS[operation].hooks == "items"
    assert RUN_SPECS[operation].stop == "between_items"
    assert operation in RUN_KINDS


@pytest.mark.parametrize("operation", CHECKS)
def test_cancel_at_any_moment_ends_the_check_and_keeps_nothing(
    tmp_path: Path, operation: str
) -> None:
    service, _plex, _music = _library(tmp_path)
    whole = Run()
    expected = _check(service, operation, whole)
    assert whole.asked > 10
    for moment in range(1, whole.asked + 1):
        invalidate_plex_artist_cache()
        invalidate_artist_name_model_cache()
        result = _check(service, operation, Run(cancel=moment))
        assert result == {
            "cancelled": True,
            "message": "The check was cancelled; nothing was changed.",
        }
        assert not plex_artist_repair_operations._SNAPSHOT_CACHE
        assert not plex_artist_repair_operations._CATALOG_CACHE
        # The names were finished before Plex's tracks were read: they are kept, whole.
        if operation == "library.artist_names.audit":
            assert not artist_name_operations._MODEL_CACHE
    again = _check(service, operation, Run())
    assert again["items"] == expected["items"]


def test_outside_a_run_a_cancelled_check_says_so(tmp_path: Path) -> None:
    service, _plex, _music = _library(tmp_path)
    with pytest.raises(CheckStopped, match="nothing was changed"):
        service.audit_plex_artists(refresh=True, is_cancelled=lambda: True)
    with pytest.raises(CheckStopped):
        service.audit_artist_names(refresh=True, is_cancelled=lambda: True)


def test_the_desktops_check_gets_the_step_for_its_own_words(tmp_path: Path) -> None:
    service, _plex, _music = _library(tmp_path)
    seen: list[str] = []
    service.audit_artist_names(
        refresh=True, whole=True, progress=lambda _done, _total, step: seen.append(step)
    )
    assert list(dict.fromkeys(seen)) == ["library", "plex", "musicbrainz", "model"]
