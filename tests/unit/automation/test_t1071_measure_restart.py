"""A user's Pause survives a lost overnight schedule update."""

from __future__ import annotations

from contextlib import closing
from datetime import UTC
from pathlib import Path

import pytest

from beatneat.application.overnight_measure import OvernightStateStore
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import overnight_measure_operations, runs
from beatneat.automation.overnight_measure_operations import state_store, tick
from beatneat.automation.service import AutomationService
from beatneat.db import operation_run_repository

from .test_overnight_measure import _at, _nightly, _paused_run, library
from .test_verify2_0865_one_bad_file_runs import Reads, _failed_night, _latest, _writer
from .test_verify_0865_one_bad_file import TEMPO, _tempo_fakes, _tracks

__all__ = ["library"]


@pytest.mark.usefixtures("temporary_worker_limit")
def test_interruption_before_the_schedule_remembers_its_run_respects_user_pause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-overnight-gap")
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    calls = []

    def analyse(path: Path, **_options: object) -> TempoKeyMeasurement:
        if not calls:
            (running,) = service.list_operation_runs(operation=TEMPO)["runs"]
            service.pause_operation_run(running["run_id"])
        calls.append(path)
        return TempoKeyMeasurement(
            "measured",
            123,
            "A minor",
            12,
            ("a" * 64,),
            windows_read=1,
            bpm_agreements=1,
            key_agreements=1,
        )

    def interrupt(self, values):
        raise OSError("Interrupted before saving the schedule")

    _tempo_fakes(monkeypatch, analyse)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.derived_writes_gate = lambda: True
        first, _second = _tracks(service, seeded, 2)
        _nightly(service, worker_processes=1)
        with monkeypatch.context() as fault:
            fault.setattr(OvernightStateStore, "save", interrupt)
            with pytest.raises(OSError, match="Interrupted before saving"):
                tick(service, now=_at(5, 2, 1))
        (paused,) = service.list_operation_runs(operation=TEMPO)["runs"]
        assert paused["status"] == "paused" and paused["stop_reason"] == "paused"
        assert calls == [first]

    with closing(AutomationService.open(seeded.app_paths)) as reopened:
        reopened.derived_writes_gate = lambda: True
        result = tick(reopened, now=_at(5, 2, 2))
        assert calls == [first], result
        assert result == {"status": "held", "steps": []}
        assert state_store(reopened).load()["runs"] == {"tempo_key": paused["run_id"]}
        assert reopened.get_operation_run(paused["run_id"])["status"] == "paused"
        assert len(reopened.list_operation_runs(operation=TEMPO)["runs"]) == 1


def test_recover_a_newer_user_pause_and_remember_tonights_start(library, monkeypatch) -> None:
    service, _seeded, calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)
    prior, paused = "a" * 32, "b" * 32
    with monkeypatch.context() as clock:
        clock.setattr(
            operation_run_repository, "utc_now", lambda: _at(14, 2, 1).astimezone(UTC).isoformat()
        )
        _paused_run(service, prior, "paused")
        service.cancel_operation_run(prior)
        state_store(service).save({"runs": {"tempo_key": prior}})
        clock.setattr(
            operation_run_repository, "utc_now", lambda: _at(15, 2, 1).astimezone(UTC).isoformat()
        )
        _paused_run(service, paused, "paused")
    assert tick(service, now=_at(15, 2, 2)) == {"status": "held", "steps": []}
    assert state_store(service).load()["runs"] == {"tempo_key": paused}
    service.cancel_operation_run(paused)
    assert tick(service, now=_at(15, 2, 3))["steps"] == []
    assert calls == []
    assert tick(service, now=_at(16, 2, 1))["steps"][0]["action"] == "start"
    assert len(calls) == 3


@pytest.mark.parametrize("old_schedule", [False, True], ids=["manual", "superseded"])
def test_recovery_leaves_manual_and_superseded_runs_alone(
    library, monkeypatch, old_schedule
) -> None:
    service, _seeded, calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)
    older, newer = "c" * 32, "d" * 32
    monkeypatch.setattr(
        operation_run_repository, "utc_now", lambda: _at(14, 2, 1).astimezone(UTC).isoformat()
    )
    _paused_run(service, older, "drain", scheduled=old_schedule)
    if old_schedule:
        _paused_run(service, newer, "paused")
        service.cancel_operation_run(newer)
    result = tick(service, now=_at(15, 2, 1))
    assert result["steps"] == [{"kind": "tempo_key", "action": "start", "outcome": "done"}]
    assert service.get_operation_run(older)["status"] == "paused" and len(calls) == 3


@pytest.mark.parametrize("end", ["completed", "cancelled"])
def test_losing_the_record_of_a_finished_start_does_not_repeat_it_tonight(
    library, monkeypatch, end
) -> None:
    service, seeded, calls = library
    _writer(service, monkeypatch)
    now = _at(15, 2, 1)
    monkeypatch.setattr(runs, "utc_now", lambda: now.astimezone(UTC).isoformat())
    if end == "cancelled":
        from beatneat.automation import tempo_key_batch

        def cancel(path, **options):
            service.cancel_operation_run(_latest(service))
            return TempoKeyMeasurement("cancelled")

        with monkeypatch.context() as cancelling:
            cancelling.setattr(tempo_key_batch, "analyse_file", cancel)
            tick(service, now=now)
    else:
        tick(service, now=now)
    original = _latest(service)
    assert service.get_operation_run(original)["status"] == end
    state_store(service).save({})
    added = seeded.source_path.with_name("04 New.mp3")
    added.write_bytes(seeded.source_path.read_bytes())
    service.scan(selected_files=[added])
    assert tick(service, now=now)["steps"] == []
    assert added not in calls
    now = _at(16, 2, 1)
    assert tick(service, now=now)["steps"][0]["action"] == "start"
    assert added in calls


def test_pause_on_a_continued_nightly_job_survives_lost_schedule_state(
    library, monkeypatch
) -> None:
    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    failed = _failed_night(service, seeded, reads)
    reads.before[reads.total + 1] = lambda _p: (
        service.pause_operation_run(_latest(service)) and None
    )
    successor = service.resume_operation_run(failed)
    assert successor["status"] == "paused" and successor["run_id"] != failed
    before = reads.total
    state_store(service).save({})
    assert tick(service, now=_at(6, 2, 1))["status"] == "held"
    assert state_store(service).load()["runs"] == {"tempo_key": successor["run_id"]}
    assert reads.total == before


def test_a_refused_start_without_work_is_still_retried(library, monkeypatch) -> None:
    service, _seeded, calls = library
    _writer(service, monkeypatch)
    now = _at(15, 2, 1)
    stamp = now.astimezone(UTC).isoformat()
    with service.session_factory.begin() as session:
        repo = operation_run_repository.OperationRunRepository(session.connection())
        refused = "e" * 32
        repo.insert(
            run_id=refused,
            operation=TEMPO,
            lane="research",
            status="running",
            transport="schedule",
            arguments={runs.SCHEDULED_BY: "overnight_measure"},
            items=[],
            owner=None,
            owner_process_id=None,
            now=stamp,
        )
        repo.update(
            refused,
            status="failed",
            stop_reason="refused",
            error={"error": "refused"},
            finished_at=stamp,
            now=stamp,
        )
    assert tick(service, now=now)["steps"][0]["action"] == "start"
    assert len(calls) == 3
