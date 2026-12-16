"""A missing Library folder leaves the same tracks waiting, for either measurement."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import update

from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import overnight_measure_operations
from beatneat.automation.overnight_measure_operations import state_store, tick
from beatneat.db.models import InventoryRecordModel

from .test_overnight_measure import _nightly, _rows, library, mood
from .test_verify2_0865_one_bad_file_runs import NIGHT, Reads, _writer

__all__ = ["library", "mood"]


def test_a_completed_night_with_no_success_keeps_the_previous_suggestions(
    library, monkeypatch
) -> None:
    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    tick(service, now=NIGHT)
    tick(service, now=NIGHT + timedelta(minutes=1))
    store = state_store(service)
    before = store.load()["completed"]["tempo_key"]
    new = seeded.source_path.with_name("04 New.mp3")
    new.write_bytes(seeded.source_path.read_bytes())
    service.scan(selected_files=[new])
    reads.before[4] = reads.before[5] = lambda _: TempoKeyMeasurement("decode_failed")
    tick(service, now=NIGHT + timedelta(days=1))
    tick(service, now=NIGHT + timedelta(days=1, minutes=1))
    latest = service.get_operation_run(store.load()["runs"]["tempo_key"])
    assert latest["status"] == "completed" and latest["result"]["measured"] == 0
    assert store.load()["completed"]["tempo_key"] == before


@pytest.mark.parametrize("kind", ["tempo_key", "mood"])
@pytest.mark.parametrize("missing_first", [True, False])
@pytest.mark.parametrize("nightly", [True, False])
def test_only_the_missing_folders_tracks_wait_for_continue_or_the_next_night(
    library, mood, monkeypatch, kind, missing_first, nightly
) -> None:
    service, seeded, _calls = library
    root = seeded.source_path.parent
    other = root.with_name("A disk" if missing_first else "z disk")
    other.mkdir()
    for i in range(34):
        (other / f"Other {i}.mp3").write_bytes(seeded.source_path.read_bytes())
    service.scan(roots=[root, other])
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: True)
    _nightly(
        service,
        overnight_measure_tempo_key=kind == "tempo_key",
        overnight_measure_mood=kind == "mood",
        mood_model_directory=str(root),
    )
    away = other.with_name("Away")
    paths = [str(path) for folder in (root, other) for path in folder.glob("*.mp3")]
    assert len(paths) == 37
    other.rename(away)
    if nightly:
        tick(service, now=NIGHT)
        run_id = state_store(service).load()["runs"][kind]
        run = service.get_operation_run(run_id)
        assert run["status"] == "completed", run.get("error")
    else:
        run = service.invoke(f"library.{kind}.batch.measure", {"scope": {"paths": paths}})
        run_id = run["run_id"]
        assert run["status"] == "paused" and run["controls"]["continue"]
    assert run["result"]["missing_folders"] == [str(other)]
    assert run["result"]["left_out_note"].count(str(other)) == 1
    assert "34 songs wait" in run["result"]["left_out_note"]
    assert run["result"]["waiting_count"] == 34
    assert len(_rows(service, kind)) == 3
    away.rename(other)
    if nightly:
        tick(service, now=NIGHT + timedelta(days=1))
        finished = service.get_operation_run(state_store(service).load()["runs"][kind])
        assert finished["run_id"] != run_id
    else:
        finished = service.resume_operation_run(run_id)
    assert finished["status"] == "completed", finished.get("error")
    assert finished["result"]["measured"] == (34 if nightly else 37)
    rows = _rows(service, kind)
    assert len(rows) == 37 and {row.outcome for row in rows.values()} == {"measured"}
    if nightly:
        assert sum(row.run_id == run_id for row in rows.values()) == 3


def test_no_new_run_is_created_if_the_previous_night_already_measured_every_song(
    library, monkeypatch
) -> None:
    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    tick(service, now=NIGHT)
    tick(service, now=NIGHT + timedelta(minutes=1))
    assert reads.total == 3
    previous = state_store(service).load()["runs"]["tempo_key"]
    root = seeded.source_path.parent
    root.rename(root.with_name("Away"))
    check = tick(service, now=NIGHT + timedelta(days=1))
    assert check["steps"][0]["outcome"] == "nothing_to_measure"
    state = state_store(service).load()
    assert state["runs"]["tempo_key"] == state["completed"]["tempo_key"] == previous
    assert reads.total == 3


@pytest.mark.parametrize("on_retry", [True, False])
@pytest.mark.parametrize("comes_back", [True, False])
def test_a_folder_lost_mid_pass_is_checked_again_after_the_other_folder(
    library, monkeypatch, comes_back, on_retry
) -> None:
    service, seeded, _calls = library
    root = seeded.source_path.parent
    other = root.with_name("z disk")
    other.mkdir()
    (other / "Last.mp3").write_bytes(seeded.source_path.read_bytes())
    service.scan(roots=[root, other])
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    away = root.with_name("Away")
    outage = 3 if on_retry else 2
    if on_retry:
        reads.before[2] = lambda _: TempoKeyMeasurement("decode_failed")
    reads.before[outage] = lambda _: root.rename(away) and TempoKeyMeasurement("decode_failed")
    if comes_back:
        reads.before[outage + 1] = lambda _: away.rename(root) and None
    tick(service, now=NIGHT)
    run = service.get_operation_run(state_store(service).load()["runs"]["tempo_key"])
    assert run["status"] == "completed", run.get("error")
    assert run["result"]["measured"] == (4 if comes_back else 2)
    assert run["result"].get("waiting_count", 0) == (0 if comes_back else 2)
    assert "Last.mp3" in reads.kept and set(reads.kept.values()) == {1}
