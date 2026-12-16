"""Red probes of the 0.8.67 review: the share is away when a night starts.

One library folder on a network drive. Uses the overnight suite's synthetic library
(three tracks) and its clock.
"""

from __future__ import annotations

from datetime import timedelta

from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation.overnight_measure_operations import state_store, tick

from .test_overnight_measure import library
from .test_verify2_0865_one_bad_file_runs import DAY, NIGHT, Reads, _latest, _measured, _writer

__all__ = ["library"]


def _run(service):
    return service.get_operation_run(state_store(service).load()["runs"]["tempo_key"])


def test_a_paused_night_survives_a_share_that_is_away_at_the_next_start(
    library, monkeypatch
) -> None:
    """Night 1 measures one song and pauses. Night 2 starts while the share is away. The two
    songs left were never opened, so nothing may be recorded about them."""

    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    reads.before[1] = lambda _path: (
        service.operation_runs.pause(_latest(service), origin="schedule_window") and None
    )
    tick(service, now=NIGHT)
    run_id = _run(service)["run_id"]
    print("night 1:", _run(service)["status"], _run(service)["stop_reason"], reads.total)
    root = seeded.source_path.parent
    away = root.with_name("Away")
    root.rename(away)
    print("night 2:", tick(service, now=NIGHT + DAY)["steps"], _run(service)["status"])
    said = _measured(service, run_id)
    print("night 2 says:", said, _run(service).get("result"))
    away.rename(root)
    assert reads.total == 1
    assert "source_changed" not in said.values()


def test_a_share_that_answers_ten_minutes_late_does_not_cost_the_night(
    library, monkeypatch
) -> None:
    """The only Library folder is away at 02:01 and back at 02:11."""

    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    root = seeded.source_path.parent
    away = root.with_name("Away")
    root.rename(away)
    tick(service, now=NIGHT)
    run = _run(service)
    print("02:01:", run["status"], (run.get("error") or {}).get("message"), run.get("result"))
    away.rename(root)
    for minutes in (10, 20, 60):
        print(minutes, tick(service, now=NIGHT + timedelta(minutes=minutes))["steps"])
    print("that night:", _run(service)["status"], dict(reads.kept))
    print("next night:", tick(service, now=NIGHT + DAY)["steps"], dict(reads.kept))
    assert run["status"] != "completed", "a night that measured nothing is not a finished one"


def test_homes_failed_night_offers_what_its_reason_asks_for(library, monkeypatch) -> None:
    """The share goes while a night runs. Home's new card says "Reconnect or scan, then Continue";
    the run can be continued (Activity does it), so the card needs Continue too."""

    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    root = seeded.source_path.parent
    away = root.with_name("Away")
    reads.before[2] = lambda _path: root.rename(away) and TempoKeyMeasurement("decode_failed")
    tick(service, now=NIGHT)
    run = _run(service)
    assert run["status"] == "failed" and run["controls"]["continue"]
    (card,) = service.system_status()["home"]["runtime"]["runs"]
    assert card["status"] == "failed" and "then Continue" in card["note"]
    assert card["can_continue"], card


def test_a_failed_night_leaves_home_once_the_schedule_is_off(library, monkeypatch) -> None:
    """The owner turns the nightly measurement off after a failure. Its card has no Dismiss."""

    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    root = seeded.source_path.parent
    reads.before[2] = lambda _path: (
        root.rename(root.with_name("Away")) and TempoKeyMeasurement("decode_failed")
    )
    tick(service, now=NIGHT)
    service.update_settings({"overnight_measure": "off"})
    for night in range(1, 40):
        tick(service, now=NIGHT + night * DAY)
    assert service.system_status()["home"]["runtime"]["runs"] == []


def test_an_empty_night_does_not_hide_the_suggestions_waiting_on_home(library, monkeypatch) -> None:
    """Night 1 leaves BPM and key suggestions. Night 2 starts while the share is away. Home still
    has to say how many suggestions wait."""

    from beatneat.application.overnight_measure_home import forget_counts, overnight_suggestions

    service, seeded, _calls = library
    Reads(monkeypatch)
    _writer(service, monkeypatch)
    tick(service, now=NIGHT)
    tick(service, now=NIGHT + timedelta(minutes=5))
    folder = service.paths.database_path.parent
    forget_counts()
    waiting, _run_id = overnight_suggestions(service.session_factory, folder)
    assert waiting == 3
    new = seeded.source_path.with_name("09 New.mp3")
    new.write_bytes(seeded.source_path.read_bytes())
    service.scan(selected_files=[new])
    root = seeded.source_path.parent
    away = root.with_name("Away")
    root.rename(away)
    tick(service, now=NIGHT + DAY)
    tick(service, now=NIGHT + DAY + timedelta(minutes=5))
    away.rename(root)
    forget_counts()
    assert overnight_suggestions(service.session_factory, folder)[0] == waiting
