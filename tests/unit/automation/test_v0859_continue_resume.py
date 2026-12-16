"""Continue goes on where the accuracy report and the refit preview stopped (0.8.59).

Both save their position after each finished step (a batch of decisions, a fit) in the run's
own record. Pause then Continue, Stop then Continue, and an interruption then Continue in a new
process each go on after the last finished step: the work already done is not done again (it is
counted here), only the short reading of the decisions is, and the result is the same as a run
that never stopped. Temporary databases only."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.accuracy_report_fixtures import Track, build_library

from beatneat.application import accuracy_report, evidence_confidence_fit
from beatneat.application import evidence_confidence_refit as refit
from beatneat.application.evidence_confidence import EvidenceModel, default_model
from beatneat.automation.runs import (
    CHECKPOINT_KEY,
    _RunState,
    checkpoint_of,
    public_result,
    spec_of,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.operation_run_repository import OperationRunRepository

REPORT = "library.accuracy_report.run"
PREVIEW = "library.evidence_confidence.refit.preview"
BATCH = 5


class _ProcessEnded(Exception):
    """The test's stand-in for a process that ended mid-run."""


def _service(tmp_path: Path, factory: Any) -> AutomationService:
    return AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", tmp_path / "db.sqlite3"),
        engine=factory.kw["bind"],
        session_factory=factory,
    )


def _library(tmp_path: Path) -> SessionFactory:
    now = datetime.now(UTC)
    return build_library(
        tmp_path,
        [
            *(Track() for _ in range(20)),
            *(Track(outcome="title") for _ in range(12)),
            *(Track(outcome="album") for _ in range(4)),
            *(Track(outcome="kept") for _ in range(2)),
            *(Track(confident=False) for _ in range(2)),
        ],
        now=now,
    )


# The saved settings the services read: the refit minimum is below the setting's floor of 100,
# for this small library (a copy skips the validation).
_SETTINGS: dict[str, UserSettings] = {}


def _small_library_settings(**values: Any) -> UserSettings:
    return UserSettings().model_copy(update={"confidence_refit_min_examples": 10, **values})


@pytest.fixture
def services(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    factory = _library(tmp_path)
    made: list[AutomationService] = []
    _SETTINGS["now"] = _small_library_settings()

    def make() -> AutomationService:
        service = _service(tmp_path, factory)
        monkeypatch.setattr(service, "_settings", lambda: _SETTINGS["now"])
        made.append(service)
        return service

    monkeypatch.setattr(accuracy_report, "CHUNK", BATCH)
    monkeypatch.setattr(refit, "MINIMUM_EXAMPLES", 10)
    monkeypatch.setattr(refit, "FOLDS", 2)
    yield factory, make
    for service in made:
        service.close()
    factory.kw["bind"].dispose()


class _Work:
    """Counts the steps the operations do (batches of decisions, fits, reads) and lets a test
    act once, when the ``at``-th step starts."""

    def __init__(self) -> None:
        self.steps: list[Any] = []
        self.reads = 0
        self.at: int | None = None
        self.action: Callable[[], None] = lambda: None
        self.lock = threading.Lock()

    def step(self, name: Any) -> None:
        with self.lock:
            self.steps.append(name)
            due = self.at is not None and len(self.steps) == self.at
        if due:
            self.action()


@pytest.fixture
def work(monkeypatch: pytest.MonkeyPatch) -> _Work:
    counted = _Work()
    tally, read = accuracy_report._tally_chunk, accuracy_report._read_items
    fit = evidence_confidence_fit.fit_logistic

    def counting_tally(session_factory: Any, chunk: Any, tallies: Any, **arguments: Any) -> None:
        counted.step(chunk[0].key)
        tally(session_factory, chunk, tallies, **arguments)

    def counting_read(*arguments: Any) -> Any:
        counted.reads += 1
        return read(*arguments)

    def counting_fit(*arguments: Any, **keywords: Any) -> Any:
        weights = fit(*arguments, **keywords)
        counted.step(len(counted.steps))
        return weights

    monkeypatch.setattr(accuracy_report, "_tally_chunk", counting_tally)
    monkeypatch.setattr(accuracy_report, "_read_items", counting_read)
    monkeypatch.setattr(evidence_confidence_fit, "fit_logistic", counting_fit)
    return counted


def _running(service: AutomationService, operation: str) -> str:
    runs = service.operation_runs.list_runs(status="running", operation=operation)["runs"]
    assert len(runs) == 1, runs
    return str(runs[0]["run_id"])


def _stored(factory: SessionFactory, run_id: str) -> Any:
    with factory() as session:
        row = OperationRunRepository(session.connection()).get(run_id)
    assert row is not None
    return row


def _batches(saved: list[dict[str, Any]]) -> int:
    """The batches counted: the first position is saved before the first batch (0.8.59)."""

    return sum(1 for position in saved if position["done"])


def _same_report(left: dict[str, Any], right: dict[str, Any]) -> None:
    for name in ("decisions", "confident", "not_confident", "fields", "kinds", "refit"):
        assert left[name] == right[name], name


# -- the accuracy report ---------------------------------------------------------------------


@pytest.mark.parametrize("control", ["pause", "stop"])
def test_the_report_continues_after_the_last_counted_batch(
    services: Any, work: _Work, control: str
) -> None:
    factory, make = services
    service = make()
    pressed = service.pause_operation_run if control == "pause" else service.stop_operation_run
    # Pause or Stop while the fourth batch is counted: it finishes, and four batches (20
    # decisions) are kept.
    work.at, work.action = 4, lambda: pressed(_running(service, REPORT))
    first = service.submit_operation_run(REPORT, {}, transport="test")
    run_id = first["run_id"]
    assert first["status"] == "paused"
    assert first["stop_reason"] == "paused"
    assert first["controls"]["resume"] is True
    assert len(work.steps) == 4 and work.reads == 1
    result = first["result"]
    assert CHECKPOINT_KEY not in result  # never shown
    assert (result["stored"], result["done"], result["total"]) == (False, 20, 40)
    assert "goes on from decision 21" in result["continue_note"]
    assert first["progress"]["message"] == result["continue_note"]
    assert (first["progress"]["done"], first["progress"]["percent"]) == (20, 50.0)
    saved = checkpoint_of(REPORT, _stored(factory, run_id).result)
    assert saved is not None and (saved["done"], saved["total"]) == (20, 40)
    assert accuracy_report.latest_report(factory)["report"] is None

    seen: list[dict[str, Any]] = []
    work.at, work.action = (
        6,
        lambda: seen.append(dict(service.get_operation_run(run_id)["progress"])),
    )
    finished = service.resume_operation_run(run_id)
    assert finished["status"] == "completed", finished
    assert finished["run_id"] == run_id and finished["segment"] == 2
    # Every batch was counted once: the resumed run went on with the fifth (decision 21).
    assert len(work.steps) == len(set(work.steps)) == 8
    # Only the reading of the decisions was done again.
    assert work.reads == 2
    # The percentage never went back below what the first segment reached.
    assert seen and seen[0]["done"] >= 20 and seen[0]["percent"] >= 50.0
    assert finished["progress"]["percent"] == 100.0
    report = finished["result"]["report"]
    assert finished["result"]["continued_from"] == 20
    assert CHECKPOINT_KEY not in finished["result"]
    assert all(
        CHECKPOINT_KEY not in (segment.get("result") or {}) for segment in finished["segments"]
    )
    # The same report as one that never stopped (the same window end).
    reference = accuracy_report.build_report(
        factory,
        window_days=30,
        threshold_percent=95,
        rule="interval_below",
        model=default_model(),
        now=datetime.fromisoformat(report["until"]),
    )
    assert reference is not None
    _same_report(report, reference)
    assert report["decisions"]["total"] == 40
    assert accuracy_report.latest_report(factory)["report"]["id"] == report["id"]


def _interrupt(
    factory: SessionFactory,
    make: Callable[[], AutomationService],
    work: _Work,
    operation: str,
    *,
    at: int,
    saved: Callable[[dict[str, Any]], bool],
) -> tuple[AutomationService, str]:
    """Run ``operation`` on a server thread until its ``at``-th step, then end its "process":
    the run is left as the database had it. A new service (the restarted server) takes over."""

    first = make()
    first.operation_runs.background = True
    release = threading.Event()

    def hold() -> None:
        if threading.current_thread().name.startswith("mp3-cleaner-run-"):
            release.wait(60)
            raise _ProcessEnded

    work.at, work.action = at, hold
    run_id = first.submit_operation_run(operation, {}, transport="test")["run_id"]
    deadline = time.monotonic() + 30
    while True:
        position = checkpoint_of(operation, _stored(factory, run_id).result)
        if position is not None and saved(position):
            break
        assert time.monotonic() < deadline, "the checkpoint was never written"
        time.sleep(0.05)
    # The process ends: nothing more of it reaches the database.
    first.operation_runs.stop()
    first.operation_runs._write = lambda _call: None  # type: ignore[method-assign]
    release.set()
    second = make()
    assert run_id in second.operation_runs.recover_interrupted()
    return second, run_id


def test_an_interrupted_report_continues_after_a_restart(services: Any, work: _Work) -> None:
    factory, make = services
    service, run_id = _interrupt(
        factory, make, work, REPORT, at=4, saved=lambda position: position["done"] == 15
    )
    interrupted = service.get_operation_run(run_id)
    assert interrupted["status"] == "interrupted"
    assert interrupted["result"] is None  # the saved position is not shown
    assert interrupted["controls"]["resume"] is True
    earlier = work.steps[:3]
    work.steps.clear()
    reads = work.reads
    continued = service.resume_operation_run(run_id)
    assert continued["status"] == "completed", continued
    assert continued["run_id"] != run_id
    assert continued["progress"]["resumed_from"] == run_id
    # The new run counted only the batches the interrupted one had not finished.
    assert len(work.steps) == len(set(work.steps)) == 5
    assert min(work.steps) > max(earlier)
    assert work.reads == reads + 1
    result = continued["result"]
    assert result["continued_from"] == 15 and result["counted_again"] is None
    reference = accuracy_report.build_report(
        factory,
        window_days=30,
        threshold_percent=95,
        rule="interval_below",
        model=default_model(),
        now=datetime.fromisoformat(result["report"]["until"]),
    )
    assert reference is not None
    _same_report(result["report"], reference)
    # The interrupted run stays as it was.
    assert _stored(factory, run_id).status == "interrupted"


def test_a_changed_model_or_window_counts_again_and_says_why(services: Any) -> None:
    factory, _make = services
    saved: list[dict[str, Any]] = []
    stopped = accuracy_report.run_report(
        factory,
        UserSettings(),
        model=default_model(),
        is_cancelled=lambda: _batches(saved) >= 2,
        save_checkpoint=saved.append,
    )
    assert stopped["stopped"] is True and stopped["done"] == 10
    position = saved[-1]
    # Another model: the counts measured the old one, so Continue counts from the first.
    other = EvidenceModel.from_document({**default_model().document(), "name": "another"})
    messages: list[str] = []
    again = accuracy_report.run_report(
        factory,
        UserSettings(),
        model=other,
        checkpoint=position,
        progress=lambda _done, _total, text: messages.append(text),
    )
    assert again["stored"] is True and again["continued_from"] is None
    assert again["counted_again"] == accuracy_report.MODEL_CHANGED
    assert accuracy_report.MODEL_CHANGED in messages
    # The window's decisions are not the ones it counted (its last one is not where it was):
    # counted again from the first.
    moved = {**position, "last": [position["last"][0] + 1, position["last"][1]]}
    changed = accuracy_report.run_report(
        factory, UserSettings(), model=default_model(), checkpoint=moved
    )
    assert changed["counted_again"] == accuracy_report.DECISIONS_CHANGED
    assert changed["continued_from"] is None
    assert changed["report"]["decisions"]["total"] == 40
    # An unreadable position is never trusted.
    broken = accuracy_report.run_report(
        factory,
        UserSettings(),
        model=default_model(),
        checkpoint={**position, "tallies": {"whole": "nonsense"}},
    )
    assert broken["counted_again"] == accuracy_report.UNREADABLE_CHECKPOINT


def test_a_report_that_counts_again_starts_its_percentage_over(
    services: Any, work: _Work, monkeypatch: pytest.MonkeyPatch
) -> None:
    _factory, make = services
    service = make()
    work.at, work.action = 4, lambda: service.pause_operation_run(_running(service, REPORT))
    first = service.submit_operation_run(REPORT, {}, transport="test")
    run_id = first["run_id"]
    assert first["status"] == "paused" and first["progress"]["percent"] == 50.0
    # A refit was applied while it was paused: its counts measured the old model.
    other = EvidenceModel.from_document({**default_model().document(), "name": "another"})
    monkeypatch.setattr(refit, "active_model_of", lambda _factory: other)
    seen: list[dict[str, Any]] = []
    work.at, work.action = (
        5,
        lambda: seen.append(dict(service.get_operation_run(run_id)["progress"])),
    )
    finished = service.resume_operation_run(run_id)
    assert finished["status"] == "completed", finished
    assert finished["result"]["counted_again"] == accuracy_report.MODEL_CHANGED
    assert finished["result"]["report"]["model"] == "another"
    # Every batch counted again, and the line started over with the reason, instead of
    # holding at the 50 % the first segment reached.
    assert len(work.steps) == 4 + 8
    assert (seen[0]["done"], seen[0]["percent"]) == (0, 0.0)
    assert seen[0]["message"] == accuracy_report.MODEL_CHANGED
    assert finished["progress"]["percent"] == 100.0


def test_continue_keeps_the_window_and_settings_it_started_with(services: Any) -> None:
    factory, _make = services
    saved: list[dict[str, Any]] = []
    accuracy_report.run_report(
        factory,
        UserSettings(accuracy_report_window_days=30),
        model=default_model(),
        is_cancelled=lambda: _batches(saved) >= 1,
        save_checkpoint=saved.append,
    )
    # Other settings since the stop: Continue finishes the report it started.
    later = accuracy_report.run_report(
        factory,
        UserSettings(accuracy_report_window_days=7, accuracy_report_refit_rule="never"),
        model=default_model(),
        checkpoint=saved[-1],
    )
    report = later["report"]
    assert later["continued_from"] == 5
    assert (report["window_days"], report["rule"]) == (30, "interval_below")
    assert report["until"] == saved[-1]["until"]


# -- the refit preview -----------------------------------------------------------------------


def _reference_model(factory: SessionFactory) -> str:
    return str(refit.preview(factory, folds=2, minimum=10)["model"])


@pytest.mark.parametrize("control", ["pause", "stop"])
def test_the_refit_preview_continues_after_the_last_finished_fit(
    services: Any, work: _Work, control: str
) -> None:
    factory, make = services
    expected = _reference_model(factory)
    work.steps.clear()
    service = make()
    pressed = service.pause_operation_run if control == "pause" else service.stop_operation_run
    # Pressed while the fourth of nine fits is made: four are kept.
    work.at, work.action = 4, lambda: pressed(_running(service, PREVIEW))
    first = service.submit_operation_run(PREVIEW, {}, transport="test")
    run_id = first["run_id"]
    assert first["status"] == "paused"
    assert len(work.steps) == 4
    result = first["result"]
    assert (result["fits_done"], result["fits_total"]) == (4, 9)
    assert "goes on with fit 5" in result["continue_note"]
    assert first["progress"]["message"] == result["continue_note"]
    assert first["progress"]["done"] == 5 and first["progress"]["total"] == 10
    saved = checkpoint_of(PREVIEW, _stored(factory, run_id).result)
    assert saved is not None and len(saved["fits"]) == 4

    finished = service.resume_operation_run(run_id)
    assert finished["status"] == "completed", finished
    # Nine fits in all: the five left were made, none of the first four again.
    assert len(work.steps) == 9
    preview = finished["result"]
    assert preview["stored"] is True and preview["continued_from_fit"] == 4
    assert preview["fitted_again"] is None
    # The same model as a preview that never stopped.
    assert preview["model"] == expected
    assert finished["progress"]["percent"] == 100.0


def test_an_interrupted_refit_preview_continues_after_a_restart(services: Any, work: _Work) -> None:
    factory, make = services
    expected = _reference_model(factory)
    work.steps.clear()
    service, run_id = _interrupt(
        factory, make, work, PREVIEW, at=4, saved=lambda position: len(position["fits"]) == 3
    )
    made = len(work.steps)
    continued = service.resume_operation_run(run_id)
    assert continued["status"] == "completed", continued
    # The new run made only the six fits the interrupted one had not saved.
    assert len(work.steps) - made == 6
    assert continued["result"]["continued_from_fit"] == 3
    assert continued["result"]["model"] == expected


def test_changed_decisions_fit_every_model_again(services: Any) -> None:
    factory, _make = services
    saved: list[dict[str, Any]] = []
    stopped = refit.preview(
        factory,
        folds=2,
        minimum=10,
        is_cancelled=lambda: bool(saved) and len(saved[-1]["fits"]) >= 2,
        save_checkpoint=saved.append,
    )
    assert stopped["fits_done"] == 2
    # The decided proposals it read are not the ones it fitted on (another digest).
    changed = {**saved[-1], "digest": "0" * 64}
    messages: list[str] = []
    again = refit.preview(
        factory,
        folds=2,
        minimum=10,
        checkpoint=changed,
        progress=lambda _done, _total, text: messages.append(text),
    )
    assert again["stored"] is True and again["continued_from_fit"] is None
    assert again["fitted_again"] == refit.DECISIONS_CHANGED
    assert refit.DECISIONS_CHANGED in messages
    # Saved with another number of folds: never reused.
    other, note = refit.saved_fits(saved[-1], folds=5)
    assert other is None and note == refit.UNREADABLE_CHECKPOINT


# -- the minimum a run started with (0.8.59, T0945) --------------------------------------------


@pytest.mark.parametrize("control", ["pause", "stop"])
def test_continue_keeps_the_report_minimum_the_run_started_with(
    services: Any, work: _Work, control: str
) -> None:
    factory, make = services
    service = make()
    _SETTINGS["now"] = _small_library_settings(accuracy_report_min_decisions=8)
    pressed = service.pause_operation_run if control == "pause" else service.stop_operation_run
    work.at, work.action = 2, lambda: pressed(_running(service, REPORT))
    first = service.submit_operation_run(REPORT, {}, transport="test")
    assert first["status"] == "paused"
    saved = checkpoint_of(REPORT, _stored(factory, first["run_id"]).result)
    assert saved is not None and saved["minimum_sample"] == 8
    # The setting changes while the run waits: Continue still judges with 8.
    _SETTINGS["now"] = _small_library_settings(accuracy_report_min_decisions=45)
    finished = service.resume_operation_run(first["run_id"])
    assert finished["status"] == "completed", finished
    report = finished["result"]["report"]
    assert finished["result"]["continued_from"] == 10
    assert report["minimum_sample"] == 8
    reference = accuracy_report.build_report(
        factory,
        window_days=30,
        threshold_percent=95,
        rule="interval_below",
        model=default_model(),
        minimum_sample=8,
        now=datetime.fromisoformat(report["until"]),
    )
    assert reference is not None
    _same_report(report, reference)
    # The next run uses the setting as it is now.
    fresh = service.submit_operation_run(REPORT, {}, transport="test")
    assert fresh["result"]["report"]["minimum_sample"] == 45


def test_a_report_stopped_before_its_first_batch_keeps_its_minimum(services: Any) -> None:
    factory, _make = services
    saved: list[dict[str, Any]] = []
    stopped = accuracy_report.run_report(
        factory,
        UserSettings(accuracy_report_min_decisions=8),
        model=default_model(),
        is_cancelled=lambda: True,
        save_checkpoint=saved.append,
    )
    assert stopped["stopped"] is True and stopped["done"] == 0
    assert [position["minimum_sample"] for position in saved] == [8]
    later = accuracy_report.run_report(
        factory,
        UserSettings(accuracy_report_min_decisions=45),
        model=default_model(),
        checkpoint=saved[-1],
    )
    assert later["report"]["minimum_sample"] == 8
    assert later["report"]["until"] == saved[-1]["until"]
    # A position saved before the minimum was a setting uses the setting.
    older = {key: value for key, value in saved[-1].items() if key != "minimum_sample"}
    plain = accuracy_report.run_report(
        factory,
        UserSettings(accuracy_report_min_decisions=45),
        model=default_model(),
        checkpoint=older,
    )
    assert plain["report"]["minimum_sample"] == 45
    assert plain["counted_again"] is None
    # A saved minimum out of range is never trusted.
    broken = accuracy_report.run_report(
        factory,
        UserSettings(),
        model=default_model(),
        checkpoint={**saved[-1], "minimum_sample": 0},
    )
    assert broken["counted_again"] == accuracy_report.UNREADABLE_CHECKPOINT


@pytest.mark.parametrize("control", ["pause", "stop"])
def test_continue_keeps_the_refit_minimum_the_run_started_with(
    services: Any, work: _Work, control: str
) -> None:
    factory, make = services
    expected = _reference_model(factory)
    work.steps.clear()
    service = make()
    pressed = service.pause_operation_run if control == "pause" else service.stop_operation_run
    work.at, work.action = 3, lambda: pressed(_running(service, PREVIEW))
    first = service.submit_operation_run(PREVIEW, {}, transport="test")
    assert first["status"] == "paused"
    saved = checkpoint_of(PREVIEW, _stored(factory, first["run_id"]).result)
    assert saved is not None and saved["minimum"] == 10
    # The saved minimum rises above the 40 decided proposals while the run waits: Continue
    # keeps the 10 it started with and finishes.
    _SETTINGS["now"] = _small_library_settings(confidence_refit_min_examples=500)
    finished = service.resume_operation_run(first["run_id"])
    assert finished["status"] == "completed", finished
    assert finished["result"]["continued_from_fit"] == 3
    assert finished["result"]["model"] == expected
    # A new preview uses the setting as it is now, and refuses.
    fresh = service.submit_operation_run(PREVIEW, {}, transport="test")
    assert fresh["status"] == "failed"
    assert "at least 500" in str(fresh.get("error"))


def test_a_refit_stopped_before_its_first_fit_keeps_its_minimum(services: Any) -> None:
    factory, _make = services
    saved: list[dict[str, Any]] = []
    stopped = refit.preview(
        factory, folds=2, minimum=10, is_cancelled=lambda: True, save_checkpoint=saved.append
    )
    assert stopped["stopped"] is True and stopped["fits_done"] == 0
    assert [(position["minimum"], position["fits"]) for position in saved] == [(10, {})]
    later = refit.preview(factory, folds=2, minimum=500, checkpoint=saved[-1])
    assert later["stored"] is True and later["fitted_again"] is None
    # Without a saved minimum (an older position) the minimum given applies.
    older = {key: value for key, value in saved[-1].items() if key != "minimum"}
    with pytest.raises(ValueError, match="at least 500"):
        refit.preview(factory, folds=2, minimum=500, checkpoint=older)


# -- the run framework -----------------------------------------------------------------------


def test_the_saved_position_is_hidden_and_belongs_to_checkpoint_operations() -> None:
    assert spec_of(REPORT).hooks == spec_of(PREVIEW).hooks == "checkpoint"
    stored = {"stopped": True, CHECKPOINT_KEY: {"done": 3}}
    assert public_result(REPORT, stored) == {"stopped": True}
    assert public_result(REPORT, {CHECKPOINT_KEY: {"done": 3}}) is None
    assert checkpoint_of(REPORT, stored) == {"done": 3}
    # Another operation's result is its own, whatever it names.
    assert public_result("library.checkup.run", stored) == stored
    assert checkpoint_of("library.checkup.run", stored) is None


def test_a_run_continuing_an_interrupted_one_estimates_from_its_own_pace() -> None:
    now = [100.0]
    state = _RunState(
        run_id="a" * 32,
        operation=REPORT,
        spec=spec_of(REPORT),
        lane=None,
        transport="test",
        arguments={},
        items=[],
        segment=1,
        submitted_at="2026-11-26T00:00:00+00:00",
        status="running",
        resumed_from="b" * 32,
        clock=lambda: now[0],
    )
    state.started_monotonic = now[0]
    # It starts at decision 30 of 40 (its predecessor's checkpoint), then counts one a 10 s.
    state.position_progress(30, 40)
    assert state.progress_document()["percent"] == 75.0
    eta = None
    for done in range(31, 35):
        now[0] += 10.0
        state.position_progress(done, 40)
        eta = state.progress_document()["eta_seconds"]
    # Six decisions left at 10 s each; the 30 already counted are not this run's pace.
    assert eta is not None and 45 <= eta <= 75


def test_a_count_that_starts_over_drops_the_earlier_segments_count() -> None:
    now = [100.0]
    state = _RunState(
        run_id="c" * 32,
        operation=REPORT,
        spec=spec_of(REPORT),
        lane=None,
        transport="test",
        arguments={},
        items=[],
        segment=2,
        submitted_at="2026-11-26T00:00:00+00:00",
        status="running",
        clock=lambda: now[0],
        carried_seconds=50.0,
        carried_done=20,
        carried_total=40,
        carried_unit="position",
    )
    state.started_monotonic = now[0]
    state.position_progress(20, 40)
    assert state.progress_document()["percent"] == 50.0
    # Its saved position could not be used: it counts from the first decision again.
    state.restart_count()
    state.position_progress(0, 40)
    assert state.progress_document()["percent"] == 0.0
    now[0] += 5.0
    state.position_progress(10, 40)
    document = state.progress_document()
    assert (document["done"], document["percent"]) == (10, 25.0)
