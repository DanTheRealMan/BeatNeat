"""The overnight measurement: the unmeasured-only scope, the current measurements and the look
that starts, continues and pauses the runs (0.8.64)."""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import OperationalError

from beatneat.application.overnight_measure import OvernightStateStore, RunView
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.measurement_windows import DecoderWindow
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import (
    mood_batch,
    mood_operations,
    overnight_measure_operations,
    tempo_key_batch,
)
from beatneat.automation.overnight_measure_operations import (
    OvernightMeasureMonitor,
    state_store,
    tick,
)
from beatneat.automation.runs import SCHEDULED_BY
from beatneat.automation.service import AutomationService
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel, TrackMeasurementModel
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.track_measurements import (
    MeasurementOutcome,
    TrackMeasurements,
    progress,
    recordable,
)
from beatneat.db.writer_lease import WriterRecoveringError
from beatneat.domain.mood_measurements import AxisReading, MoodReading

ZONE = timezone(timedelta(hours=-6))
UNMEASURED = {"scope": {"library": True, "unmeasured_only": True}}


def _copy(source: Path, name: str) -> Path:
    path = source.with_name(name)
    path.write_bytes(source.read_bytes())
    return path


@pytest.fixture
def library(
    temporary_worker_limit: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, UatSeedResult, list[Path]]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-overnight")
    calls: list[Path] = []

    def analyse(path: Path, **_options: object) -> TempoKeyMeasurement:
        calls.append(path)
        return TempoKeyMeasurement(
            status="measured",
            bpm=123.4,
            initial_key="F# minor",
            analysed_seconds=45.0,
            pcm_sha256=(sha256(b"fixture PCM").hexdigest(),),
            windows_read=1,
            bpm_agreements=1,
            key_agreements=1,
            bpm_confidence="lower",
        )

    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _value: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "analyse_file", analyse)
    _copy(seeded.source_path, "01 Second.mp3")
    _copy(seeded.source_path, "02 Third.mp3")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[seeded.source_path.parent])
        service.update_settings({"worker_processes": 1})
        yield service, seeded, calls


def _rows(service: AutomationService, kind: str = "tempo_key") -> dict[str, TrackMeasurementModel]:
    with service.session_factory() as session:
        rows = session.execute(
            select(InventoryRecordModel.filename, TrackMeasurementModel)
            .join(TrackMeasurementModel, TrackMeasurementModel.track_id == InventoryRecordModel.id)
            .where(TrackMeasurementModel.kind == kind)
        ).all()
        session.expunge_all()
    return {name: row for name, row in rows}


def test_unmeasured_only_measures_new_and_changed_tracks_only(library) -> None:
    service, seeded, calls = library
    folder = seeded.source_path.parent
    assert service.invoke("library.tempo_key.batch.plan", UNMEASURED)["total"] == 3
    run = service.invoke("library.tempo_key.batch.measure", UNMEASURED)
    assert run["status"] == "completed", run
    assert run["arguments"]["scope"]["unmeasured_only"] is True
    assert len(calls) == 3
    rows = _rows(service)
    assert len(rows) == 3
    measured = rows["01 Second.mp3"]
    assert (measured.outcome, measured.bpm, measured.initial_key) == ("measured", 123.4, "F#m")
    assert measured.has_suggestion and measured.run_id == run["run_id"]
    # Everything is current: nothing is left to measure, and a whole-scope plan still counts all.
    assert service.invoke("library.tempo_key.batch.plan", UNMEASURED)["total"] == 0
    whole = {"scope": {"library": True}}
    assert service.invoke("library.tempo_key.batch.plan", whole)["total"] == 3
    with service.session_factory() as session:
        counted = progress(session, [folder], ("tempo_key",))
    assert (counted.total, counted.measured, counted.remaining) == (3, 3, 0)

    # A changed file and a new one are measured again; the unchanged ones are not.
    changed = folder / "02 Third.mp3"
    changed.write_bytes(changed.read_bytes() + b"changed synthetic bytes")
    added = _copy(seeded.source_path, "03 Added.mp3")
    service.scan(roots=[folder])
    assert "02 Third.mp3" not in _rows(service)
    assert service.invoke("library.tempo_key.batch.plan", UNMEASURED)["total"] == 2
    calls.clear()
    again = service.invoke("library.tempo_key.batch.measure", UNMEASURED)
    assert again["status"] == "completed", again
    assert sorted(path.name for path in calls) == ["02 Third.mp3", added.name]
    assert len(_rows(service)) == 4


def test_tracks_the_settings_hold_count_as_measured_but_failed_reads_do_not(library) -> None:
    service, seeded, calls = library
    service.update_settings({"field_policy_bpm": "fill_if_empty"})
    folder = seeded.source_path.parent
    with service.session_factory() as session:
        ids = dict(
            session.execute(select(InventoryRecordModel.filename, InventoryRecordModel.id)).all()
        )
        records = {row.filename: row for row in session.scalars(select(InventoryRecordModel)).all()}
        session.expunge_all()
    second = records["01 Second.mp3"]
    third = records["02 Third.mp3"]
    with service.session_factory.begin() as session:
        store = TrackMeasurements(session)
        assert (
            store.save(
                "tempo_key",
                [
                    MeasurementOutcome(
                        ids["01 Second.mp3"],
                        second.size_bytes,
                        second.modified_time_ns,
                        "held_by_policy",
                    ),
                    MeasurementOutcome(
                        ids["02 Third.mp3"], third.size_bytes, third.modified_time_ns, "read_failed"
                    ),
                    # A stale snapshot is skipped, never written.
                    MeasurementOutcome(
                        ids["02 Third.mp3"],
                        third.size_bytes + 1,
                        third.modified_time_ns,
                        "measured",
                    ),
                ],
                run_id=None,
            )
            == 1
        )
    assert not recordable("source_changed") and not recordable("read_failed")
    assert not recordable("decode_failed") and not recordable("unavailable")
    assert recordable("held_by_policy") and recordable("insufficient_signal")
    assert recordable("abstained")
    assert service.invoke("library.tempo_key.batch.plan", UNMEASURED)["total"] == 2
    with service.session_factory() as session:
        assert progress(session, [folder], ("tempo_key",)).measured == 1
    assert not calls


def test_the_operations_reject_unmeasured_only_where_it_has_no_meaning(library) -> None:
    service, _seeded, _calls = library
    with pytest.raises(ValueError):
        service.invoke(
            "library.musicbrainz_recheck.start",
            {"scope": {"library": True, "unmeasured_only": True}},
        )


@pytest.fixture
def mood(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mood_operations, "mood_addon_available", lambda: True)
    reading = MoodReading(
        AxisReading(0.2, "High", 0.94), AxisReading(0.3, None, 0.62), "Upbeat", 0.87
    )
    monkeypatch.setattr(
        mood_operations,
        "load_mood",
        lambda _settings: (SimpleNamespace(estimate=lambda _pcm: reading), "fixture-ffmpeg"),
    )
    monkeypatch.setattr(mood_batch, "load_mood", mood_operations.load_mood)
    # One track at a time, in this process, with the fixture detector.
    monkeypatch.setattr(mood_batch, "mood_processes", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(mood_operations, "decode_window", lambda *args, **kwargs: b"fixture pcm")


def test_mood_unmeasured_only_skips_tracks_with_a_current_mood(library, mood) -> None:
    service, seeded, _calls = library
    service.update_settings({"mood_model_directory": str(seeded.source_path.parent)})
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    assert service.invoke("library.mood.batch.plan", UNMEASURED)["total"] == 3
    run = service.invoke("library.mood.batch.measure", UNMEASURED)
    assert run["status"] == "completed", run
    rows = _rows(service, "mood")
    assert {row.outcome for row in rows.values()} == {"measured"}
    assert all(row.bpm is None for row in rows.values())
    assert service.invoke("library.mood.batch.plan", UNMEASURED)["total"] == 0


# ---- the look -------------------------------------------------------------------------------
def _nightly(service: AutomationService, **values: object) -> None:
    service.update_settings(
        {
            "overnight_measure": "nightly",
            "overnight_measure_start": "02:00",
            "overnight_measure_end": "06:30",
            **values,
        }
    )


def test_the_look_needs_the_writer(library) -> None:
    service, _seeded, calls = library
    _nightly(service)
    assert tick(service, now=datetime(2026, 12, 4, 3, tzinfo=ZONE))["status"] == "not_writer"
    assert not calls


def test_the_look_starts_at_the_window_and_does_nothing_in_the_day(library, monkeypatch) -> None:
    service, _seeded, calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)
    day = tick(service, now=datetime(2026, 12, 4, 14, tzinfo=ZONE))
    assert day == {"status": "waiting", "steps": []}
    assert not calls
    night = tick(service, now=datetime(2026, 12, 5, 2, 1, tzinfo=ZONE), transport="desktop")
    assert night["status"] == "window_start"
    assert night["steps"] == [{"action": "start", "kind": "tempo_key", "outcome": "done"}]
    assert len(calls) == 3
    state = state_store(service).load()
    # The run names the schedule, so a restart pass leaves it for the next window.
    started = service.get_operation_run(state["runs"]["tempo_key"])
    assert started["arguments"][SCHEDULED_BY] == "overnight_measure"
    run_id = state["runs"]["tempo_key"]
    document = service.get_operation_run(run_id)
    assert document["status"] == "completed"
    assert document["transport"] == "desktop"
    assert document["arguments"]["scope"] == {
        "paths": None,
        "folder": None,
        "album": None,
        "album_artist": None,
        "library": True,
        "suffixes": [],
        "unmeasured_only": True,
    }
    # The pass finished tonight: nothing more until the next window, which finds nothing left.
    assert tick(service, now=datetime(2026, 12, 5, 3, tzinfo=ZONE))["status"] == "done_tonight"
    following = tick(service, now=datetime(2026, 12, 6, 2, tzinfo=ZONE))
    assert following["steps"] == [
        {"action": "start", "kind": "tempo_key", "outcome": "nothing_to_measure"}
    ]
    assert len(calls) == 3


def test_nightly_revisits_old_votes_and_keeps_failed_tracks_for_retry(library, monkeypatch) -> None:
    """A complete abstention now retains unconfirmed fields. Only interruption retries nightly."""
    service, seeded, calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(
        service,
        field_policy_bpm="never_change",
        field_policy_initial_key="strong_evidence_only",
    )
    with service.session_factory.begin() as session:
        tracks = session.scalars(select(InventoryRecordModel)).all()
        TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(
                    track.id, track.size_bytes, track.modified_time_ns, "measured", 120, "Am"
                )
                for track in tracks
            ],
            run_id=None,
        )

    digests = tuple(sha256(window).hexdigest() for window in (b"opening", b"middle", b"later"))

    def decode(path: Path, **_options: object) -> TempoKeyMeasurement:
        calls.append(path)
        if path == seeded.source_path:
            return TempoKeyMeasurement(
                "decode_failed",
                decoder_windows=(DecoderWindow(0, 100, 0, 0, 0, False, False, timed_out=True),),
            )
        has_bpm = path.name.startswith("01")
        return TempoKeyMeasurement(
            status="measured" if has_bpm else "insufficient_signal",
            bpm=123.0 if has_bpm else None,
            initial_key=None,
            analysed_seconds=90.0,
            pcm_sha256=digests,
            windows_read=3,
            bpm_agreements=2 if has_bpm else 0,
            key_agreements=0,
            bpm_confidence="supported" if has_bpm else None,
            decoder_windows=tuple(
                DecoderWindow(start, 100, 100, 1.0, 0, True, True) for start in (0, 15, 30)
            ),
        )

    monkeypatch.setattr(tempo_key_batch, "analyse_file", decode)
    first = tick(service, now=datetime(2026, 12, 5, 2, 1, tzinfo=ZONE))
    assert first["steps"] == [{"action": "start", "kind": "tempo_key", "outcome": "done"}]
    # 0.8.65 retries a suspect track once within each pass.
    assert len(calls) == 4 and calls.count(seeded.source_path) == 2
    run_id = state_store(service).load()["runs"]["tempo_key"]
    run = service.get_operation_run(run_id)
    assert run["result"]["retained_count"] == 2
    page = service.invoke("library.tempo_key.batch.results", {"run_id": run_id})
    items = {Path(item["path"]).name: item for item in page["items"]}
    assert items["01 Second.mp3"]["bpm_agreements"] == 2
    assert items["01 Second.mp3"]["tag_comparison"]["proposed"] == {}
    assert items["01 Second.mp3"]["retained_initial_key"] == "Am"
    assert "retained_bpm" not in items["01 Second.mp3"]
    assert items["02 Third.mp3"]["retained_bpm"] == 120.0
    assert "couldn't confirm" in items["02 Third.mp3"]["retained_note"]
    rows = _rows(service)
    assert (rows[seeded.source_path.name].algorithm_version, rows[seeded.source_path.name].bpm) == (
        1,
        120.0,
    )
    assert (rows["01 Second.mp3"].algorithm_version, rows["01 Second.mp3"].bpm) == (2, 123.0)
    assert rows["01 Second.mp3"].initial_key is None
    assert (rows["02 Third.mp3"].algorithm_version, rows["02 Third.mp3"].bpm) == (2, None)
    assert rows["02 Third.mp3"].initial_key is None
    assert rows["01 Second.mp3"].retained_initial_key == "Am"
    assert rows["01 Second.mp3"].retained_bpm is None
    assert rows["02 Third.mp3"].retained_initial_key == "Am"
    assert rows["02 Third.mp3"].retained_bpm == 120.0
    with service.session_factory() as session:
        counted = progress(
            session, [seeded.source_path.parent], ("tempo_key",), current_tempo_rule=True
        )
    assert (counted.measured, counted.blocked, counted.remaining) == (0, 2, 1)
    assert dict(counted.reasons) == {"no_key": 1, "insufficient_signal": 1}

    calls.clear()
    following = tick(service, now=datetime(2026, 12, 6, 2, 1, tzinfo=ZONE))
    assert following["steps"] == [{"action": "start", "kind": "tempo_key", "outcome": "done"}]
    assert calls == [seeded.source_path, seeded.source_path]

    with service.session_factory.begin() as session:
        session.execute(text("DELETE FROM operation_runs WHERE run_id = :id"), {"id": run_id})
    saved = service.invoke(
        TEMPO_PLAN,
        {"scope": {"paths": [str(seeded.source_path.with_name("01 Second.mp3"))]}},
    )
    current = saved["current_measurement"]
    assert current.pop("retained_initial_key") == "Am"
    assert "couldn't confirm" in current.pop("retained_note")
    assert current == {
        "bpm": 123.0,
        "initial_key": None,
        "windows_read": 3,
        "bpm_agreements": 2,
        "key_agreements": 0,
        "bpm_confidence": "supported",
    }


def test_nightly_retries_fingerprinted_tracks_and_keeps_prior_inconclusive_fields(
    library, monkeypatch
) -> None:
    """An interrupted vote keeps the new BPM and the earlier key, and still retries."""
    service, seeded, calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)
    source = seeded.source_path
    second = source.with_name("01 Second.mp3")
    third = source.with_name("02 Third.mp3")
    with service.session_factory.begin() as session:
        for path in (source, second, third):
            InventoryRepository(session).mark_fingerprint_ready(
                path, fingerprint="synthetic playable audio", duration_seconds=54
            )
        track = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.filename == second.name)
        )
        assert track is not None
        TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(
                    track.id, track.size_bytes, track.modified_time_ns, "measured", 120, "Am"
                )
            ],
            run_id=None,
        )

    digests = tuple(sha256(window).hexdigest() for window in (b"opening", b"middle"))
    retry = False

    def decode(path: Path, **_options: object) -> TempoKeyMeasurement:
        calls.append(path)
        if path == source and not retry:
            return TempoKeyMeasurement("decode_failed")
        return TempoKeyMeasurement(
            "measured",
            123.0,
            "C major" if retry else None,
            30,
            digests,
            windows_read=2,
            bpm_agreements=2,
            key_agreements=2 if retry else 0,
            bpm_confidence="supported",
            windows_failed=1,
            decoder_windows=(
                DecoderWindow(0, 100, 100, 1.0, 0, True, True),
                DecoderWindow(18, 100, 100, 1.0, 0, True, True),
                DecoderWindow(
                    36, 100, 0, 0.0, 0, False, False, timed_out=path == second and not retry
                ),
            ),
        )

    monkeypatch.setattr(tempo_key_batch, "analyse_file", decode)
    first = tick(service, now=datetime(2026, 12, 5, 2, 1, tzinfo=ZONE))
    assert first["steps"] == [{"action": "start", "kind": "tempo_key", "outcome": "done"}]
    assert set(calls) == {source, second, third}
    run_id = state_store(service).load()["runs"]["tempo_key"]
    page = service.invoke("library.tempo_key.batch.results", {"run_id": run_id})
    items = {Path(item["path"]): item for item in page["items"]}
    assert items[source]["status"] == "decode_failed" and "failure_kind" not in items[source]
    assert items[second]["bpm"] == 123.0
    assert service.get_operation_run(run_id)["result"]["retained_count"] == 1
    rows = _rows(service)
    assert source.name not in rows
    assert (rows[second.name].bpm, rows[second.name].retained_initial_key) == (123.0, "Am")
    assert (rows[third.name].bpm, rows[third.name].initial_key) == (123.0, None)

    retry = True
    calls.clear()
    following = tick(service, now=datetime(2026, 12, 6, 2, 1, tzinfo=ZONE))
    assert following["steps"] == [{"action": "start", "kind": "tempo_key", "outcome": "done"}]
    assert set(calls) == {source, second}
    rows = _rows(service)
    for path in (source, second):
        assert (rows[path.name].bpm, rows[path.name].initial_key) == (123.0, "C")
        assert rows[path.name].windows_measured == 2
        assert rows[path.name].retained_initial_key is None


def _paused_run(
    service: AutomationService, run_id: str, stop_reason: str, *, scheduled: bool = True
) -> None:
    """A tempo and key run another process paused, with the arguments the overnight schedule
    stores (its name in them, unless ``scheduled`` is False: a run of the user's)."""

    from beatneat.automation.tempo_key_batch import TempoKeyBatchOperations, TempoKeyScope

    arguments = TempoKeyBatchOperations(service).arguments_for_measurement(
        TempoKeyScope.model_validate(UNMEASURED["scope"])
    )
    if scheduled:
        arguments[SCHEDULED_BY] = "overnight_measure"
    with service.session_factory.begin() as session:
        repository = OperationRunRepository(session.connection())
        repository.insert(
            run_id=run_id,
            operation="library.tempo_key.batch.measure",
            lane="research",
            status="running",
            transport="schedule",
            arguments=arguments,
            items=[],
            owner="elsewhere:1:fixture",
            owner_process_id=None,
            progress={},
        )
        repository.update(run_id, status="paused", stop_reason=stop_reason)


def test_a_new_writer_inside_the_window_continues_the_run_the_old_one_paused(
    library, monkeypatch
) -> None:
    service, _seeded, calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)
    run_id = "c" * 32
    _paused_run(service, run_id, "drain")
    store: OvernightStateStore = state_store(service)
    store.save(
        {
            "window": "2026-12-05T02:00",
            "writer": "elsewhere:1:fixture",
            "runs": {"tempo_key": run_id},
            "started": {"tempo_key": "2026-12-05T02:00"},
        }
    )
    outcome = tick(service, now=datetime(2026, 12, 5, 4, tzinfo=ZONE))
    assert outcome["status"] == "handover"
    assert outcome["steps"] == [{"action": "continue", "kind": "tempo_key", "outcome": "done"}]
    assert service.get_operation_run(run_id)["status"] == "completed"
    assert len(calls) == 3
    assert store.load()["writer"] == service.operation_runs.owner


def test_the_window_end_asks_the_running_run_to_pause_once(library, monkeypatch) -> None:
    service, _seeded, _calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)
    run_id = "d" * 32
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=run_id,
            operation="library.tempo_key.batch.measure",
            lane="research",
            status="running",
            transport="schedule",
            arguments={"scope": {"library": True}},
            items=[],
            owner=None,
            owner_process_id=None,
            progress={},
        )
    store = state_store(service)
    store.save(
        {
            "window": "2026-12-05T02:00",
            "writer": service.operation_runs.owner,
            "runs": {"tempo_key": run_id},
        }
    )
    outcome = tick(service, now=datetime(2026, 12, 5, 6, 31, tzinfo=ZONE))
    assert outcome["status"] == "window_end"
    assert outcome["steps"] == [{"action": "pause", "kind": "tempo_key", "outcome": "done"}]
    with service.session_factory() as session:
        row = OperationRunRepository(session.connection()).get(run_id)
    assert row is not None and row.control == "pause"
    # T1013c: stored with who asked it, so the run's pause is the schedule's.
    assert row.pause_origin == "schedule_window"
    view = overnight_measure_operations.run_views(service, store.load())["tempo_key"]
    assert view is not None and (view.control, view.origin) == ("pause", "schedule_window")
    assert store.load()["ended"] == "2026-12-05T02:00"
    again = tick(service, now=datetime(2026, 12, 5, 6, 40, tzinfo=ZONE))
    assert again == {"status": "waiting", "steps": []}


def test_the_monitor_skips_a_look_while_paused_and_survives_an_error() -> None:
    looks: list[str] = []
    paused = {"value": True}

    def look() -> dict[str, object]:
        looks.append("look")
        if len(looks) == 2:
            raise RuntimeError("boom")
        return {"status": "waiting", "steps": [{"action": "start", "kind": "mood"}]}

    said: list[str] = []
    monitor = OvernightMeasureMonitor(tick=look, paused=lambda: paused["value"], report=said.append)
    assert monitor.step() is None and not looks
    paused["value"] = False
    assert monitor.step() == {"status": "waiting", "steps": [{"action": "start", "kind": "mood"}]}
    assert said == ["overnight measurement: start mood"]
    assert monitor.step() is None
    assert monitor.last_outcome == "error [RuntimeError]"
    assert json.dumps(monitor.status())


def test_home_lists_the_next_window_with_the_progress(library, monkeypatch) -> None:
    from beatneat.application import overnight_measure_home
    from beatneat.application.home_status import read_home_runtime
    from beatneat.application.overnight_measure_home import (
        forget_counts,
        overnight_check,
        progress_note,
    )

    service, seeded, _calls = library
    assert progress_note(150_274, 12_400) == "12,400 of 150,274 measured"
    assert progress_note(3, 3) == "all 3 measured"
    assert progress_note(0, 0) == "no Library tracks yet"
    _nightly(service)
    settings = service._settings()
    forget_counts()
    evening = datetime(2026, 12, 4, 21, 0, tzinfo=ZONE)
    check = overnight_check(service.session_factory, settings, evening, mood_available=False)
    assert (check.label, check.cadence, check.note) == (
        "Tempo and key",
        "Nightly",
        "0 of 3 measured",
    )
    assert check.at == datetime(2026, 12, 5, 2, 0, tzinfo=ZONE)
    # Inside the window the row names the window's start (now).
    inside = overnight_check(
        service.session_factory, settings, evening + timedelta(hours=6), mood_available=True
    )
    assert inside.label == "Mood, tempo and key"
    assert inside.at == datetime(2026, 12, 5, 2, 0, tzinfo=ZONE)
    assert service.invoke("library.tempo_key.batch.measure", UNMEASURED)["status"] == "completed"
    forget_counts()
    done = overnight_check(service.session_factory, settings, evening, mood_available=False)
    assert done.note == "all 3 measured"
    off = overnight_check(
        service.session_factory, settings.model_copy(update={"overnight_measure": "off"}), evening
    )
    assert off.at is None
    # Home asks whether the mood add-on is installed; without it the row is tempo and key's.
    monkeypatch.setattr(overnight_measure_home, "_mood_available", lambda: False)
    runtime = read_home_runtime(service.session_factory, settings, seeded.app_paths.database_path)
    row = next(check for check in runtime.scheduled if check.destination == "overnight_measure")
    assert row.cadence == "Nightly" and row.runs_on == "writer"
    assert row.note == "all 3 measured"


def test_home_counts_the_suggestions_of_the_last_finished_pass(library) -> None:
    from beatneat.application.overnight_measure_home import (
        forget_counts,
        overnight_suggestions,
    )

    service, seeded, _calls = library
    data_dir = seeded.app_paths.data_dir
    forget_counts()
    assert overnight_suggestions(service.session_factory, data_dir) == (0, None)
    run = service.invoke("library.tempo_key.batch.measure", UNMEASURED)
    assert run["status"] == "completed"
    state_store(service).save({"completed": {"tempo_key": run["run_id"]}})
    count, run_id = overnight_suggestions(service.session_factory, data_dir)
    assert run_id == run["run_id"] and count == 3
    # A changed file (a written tag changes it) leaves the count.
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.filename == "01 Second.mp3")
            .values(modified_time_ns=InventoryRecordModel.modified_time_ns + 1)
        )
    forget_counts()
    assert overnight_suggestions(service.session_factory, data_dir) == (2, run["run_id"])


def test_the_progress_counts_only_the_formats_the_measurement_reads(library) -> None:
    from sqlalchemy import text

    from beatneat.automation.tempo_key_batch import _TAG_SUFFIXES
    from beatneat.db.track_measurements import MEASURABLE_SUFFIXES

    service, seeded, _calls = library
    folder = seeded.source_path.parent
    assert _TAG_SUFFIXES == MEASURABLE_SUFFIXES and ".mp3" in MEASURABLE_SUFFIXES
    assert ".wav" not in MEASURABLE_SUFFIXES
    with service.session_factory.begin() as session:
        path = folder / "Take.wav"
        session.execute(
            text(
                "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
                "modified_time_ns, status, discovered_at, artwork_count) "
                "VALUES (:path, :normalized, 'Take.wav', 100, 7, 'ok', "
                "'2026-12-03 00:00:00.000000', 0)"
            ),
            {"path": str(path), "normalized": str(path).casefold()},
        )
    with service.session_factory() as session:
        counted = progress(session, [folder], ("tempo_key", "mood"))
    # The WAV file is never measured, so "all measured" stays reachable.
    assert counted.total == 3


def test_tempo_and_key_give_mood_half_the_read_lanes_while_it_runs(library, monkeypatch) -> None:
    service, _seeded, calls = library
    monkeypatch.setattr(tempo_key_batch, "file_read_processes", lambda _settings: 8)
    original = tempo_key_batch._measure_tracks
    asked: list[int] = []

    def measure(tracks, roots, settings, ffmpeg, processes, should_stop, **options):  # type: ignore[no-untyped-def]
        asked.append(processes)
        return original(tracks, roots, settings, ffmpeg, 1, should_stop, **options)

    monkeypatch.setattr(tempo_key_batch, "_measure_tracks", measure)
    assert service.invoke("library.tempo_key.batch.measure", UNMEASURED)["status"] == "completed"
    assert asked == [8]
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id="f" * 32,
            operation="library.mood.batch.measure",
            lane="research",
            status="running",
            transport="schedule",
            arguments={"scope": {"library": True}},
            items=[],
            owner=None,
            owner_process_id=None,
            progress={},
        )
        session.execute(update(InventoryRecordModel).values(modified_time_ns=1))
    assert service.invoke("library.tempo_key.batch.measure", UNMEASURED)["status"] == "completed"
    # (The rows now name other bytes than the files hold: read again, not measured.)
    assert asked == [8, 4] and len(calls) == 3


# ---- Codex T1013 --------------------------------------------------------------------------------
TEMPO_OPERATION = "library.tempo_key.batch.measure"
TEMPO_PLAN = "library.tempo_key.batch.plan"
MOOD_OPERATION = "library.mood.batch.measure"
MOOD_PLAN = "library.mood.batch.plan"


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=ZONE)


def test_daytime_server_restart_must_leave_a_drained_overnight_run_paused(
    library, monkeypatch
) -> None:
    service, _seeded, calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)
    assert service._settings().operation_runs_resume_after_restart == "automatic"
    overnight, users = "a" * 32, "e" * 32
    _paused_run(service, overnight, "drain")
    _paused_run(service, users, "drain", scheduled=False)
    state_store(service).save(
        {
            "window": "2026-12-04T02:00",
            "writer": "elsewhere:1:fixture",
            "runs": {"tempo_key": overnight},
            "started": {"tempo_key": "2026-12-04T02:00"},
        }
    )
    assert tick(service, now=_at(4, 12))["steps"] == []
    monkeypatch.setattr(service.operation_runs, "_writes_accepted", lambda: True)
    restarted = service.operation_runs.resume_drained_runs()
    assert tick(service, now=_at(4, 12, 1))["steps"] == []
    # The overnight run waits for its window; a drained run of the user's continues as before.
    assert [item["run_id"] for item in restarted["resumed"]] == [users], restarted
    assert restarted["left_paused"] == [
        {
            "run_id": overnight,
            "operation": TEMPO_OPERATION,
            "reason": "scheduled",
            "schedule": "overnight_measure",
        }
    ]
    service.operation_runs.wait(users, 15)
    assert service.get_operation_run(overnight)["status"] == "paused"
    # The user's own Continue still works in the day.
    calls.clear()
    service.operation_runs.resume(overnight)
    service.operation_runs.wait(overnight, 15)
    assert service.get_operation_run(overnight)["status"] == "completed"


def test_window_end_retries_a_refused_pause(library, monkeypatch) -> None:
    service, _seeded, _calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)
    store = state_store(service)
    run_id = "a" * 32
    store.save(
        {
            "window": "2026-12-04T02:00",
            "writer": service.operation_runs.owner,
            "runs": {"tempo_key": run_id},
        }
    )
    attempted: list[str] = []
    monkeypatch.setattr(
        overnight_measure_operations,
        "run_views",
        lambda *_args: {"tempo_key": RunView(run_id, "running")},
    )

    def pause(run: str, *, origin: str = "user", **_seen: object) -> None:
        # T1013c: the schedule's Pause names why it was asked.
        assert origin == "schedule_window"
        attempted.append(run)
        if len(attempted) == 1:
            raise ValueError("The writer is handing over.")

    monkeypatch.setattr(service.operation_runs, "pause", pause)
    closing = tick(service, now=_at(4, 6, 30))
    assert closing["steps"][0]["outcome"] == "refused"
    assert store.load()["closing"] == ["tempo_key"]
    retry = tick(service, now=_at(4, 6, 31))
    assert attempted == [run_id, run_id], (retry, store.load().get("ended"))
    assert retry["steps"] == [{"action": "pause", "kind": "tempo_key", "outcome": "done"}]
    # Accepted: done with, so a Continue of the user's afterwards is left running.
    assert store.load()["closing"] == []
    assert tick(service, now=_at(4, 9))["steps"] == []
    assert attempted == [run_id, run_id]


def test_only_unattended_runs_skip_conclusive_decoder_failures(library, monkeypatch) -> None:
    """The old expectation of three more attempts nightly kept damaged files open forever.
    A person still gets all three. Only the same unattended rule may rely on the evidence.
    """
    from beatneat.application.overnight_measure_home import forget_counts, overnight_check

    service, seeded, calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)

    def rejected(path: Path, **_):
        calls.append(path)
        no_audio = path == seeded.source_path
        place = DecoderWindow(0, 100, 0, 0.0, 2, False, False, no_audio=no_audio)
        return TempoKeyMeasurement(
            "decode_failed", failure_kind="no_audio" if no_audio else None, decoder_windows=(place,)
        )

    monkeypatch.setattr(tempo_key_batch, "analyse_file", rejected)
    assert service.invoke(TEMPO_PLAN, UNMEASURED)["potential_count"] == 3
    original = seeded.source_path.read_bytes()
    run = service.invoke(TEMPO_OPERATION, UNMEASURED)
    assert run["status"] == "completed", run
    assert seeded.source_path.read_bytes() == original
    assert _rows(service) == {}
    results = service.invoke("library.tempo_key.batch.results", {"run_id": run["run_id"]})
    assert {item["status"] for item in results["items"]} == {"decode_failed"}
    assert all(item["decoder_windows"][0]["error_lines"] == 2 for item in results["items"])

    calls.clear()
    first = tick(service, now=_at(5, 3))
    assert first["steps"] == [
        {"action": "start", "kind": "tempo_key", "outcome": "nothing_to_measure"}
    ]
    assert not calls
    with service.session_factory() as session:
        counted = progress(
            session, [seeded.source_path.parent], ("tempo_key",), current_tempo_rule=True
        )
    assert (counted.total, counted.measured, counted.remaining) == (3, 0, 0)
    assert dict(counted.reasons) == {"no_audio": 1, "decode_failed": 2}
    forget_counts()
    note = overnight_check(
        service.session_factory, service._settings(), _at(5, 3), mood_available=False
    ).note
    assert (
        "3 can't be measured" in note
        and "1 with no audio" in note
        and "2 with decoder errors" in note
    )

    assert service.invoke(TEMPO_PLAN, UNMEASURED)["potential_count"] == 3
    assert service.invoke(TEMPO_OPERATION, UNMEASURED)["status"] == "completed"
    assert len(set(calls)) == 3
    calls.clear()
    with service.session_factory.begin() as session:
        session.execute(
            text("UPDATE measurement_decoder_evidence SET rule_version = rule_version + 1")
        )
    assert tick(service, now=_at(6, 3))["steps"][0]["outcome"] == "done"
    assert len(set(calls)) == 3
    calls.clear()
    assert tick(service, now=_at(7, 3))["steps"][0]["outcome"] == "nothing_to_measure"
    assert not calls

    changed = seeded.source_path
    changed.write_bytes(original + b"synthetic revision")
    service.scan(roots=[changed.parent])
    assert tick(service, now=_at(8, 3))["steps"][0]["outcome"] == "done"
    assert calls == [changed]


def test_earlier_values_never_become_tag_proposals_or_follow_a_changed_file(
    library, monkeypatch
) -> None:
    service, seeded, _calls = library
    path = seeded.source_path
    with service.session_factory.begin() as session:
        track = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.filename == path.name)
        )
        TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(
                    track.id, track.size_bytes, track.modified_time_ns, "measured", 120, "Am"
                )
            ],
            run_id=None,
        )

    def decode(*_, **kwargs):
        return TempoKeyMeasurement(
            "measured",
            132,
            None,
            15,
            (sha256(b"opening").hexdigest(),),
            windows_read=1,
            bpm_agreements=1,
            bpm_confidence="lower",
            decoder_windows=(DecoderWindow(0, 100, 100, 1.0, 0, True, True),),
        )

    monkeypatch.setattr(tempo_key_batch, "analyse_file", decode)
    monkeypatch.setattr(tempo_key_batch, "_read_track_tags", lambda _: {})
    exact = {"scope": {"paths": [str(path)]}}
    run = service.invoke(TEMPO_OPERATION, exact)
    assert run["status"] == "completed"

    def result():
        page = service.invoke("library.tempo_key.batch.results", {"run_id": run["run_id"]})
        return page["items"][0]

    item = result()
    assert item["bpm"] == 132 and item["retained_initial_key"] == "Am"
    assert item["tag_comparison"]["proposed"] == {"bpm": 132}
    assert service.invoke(TEMPO_PLAN, exact)["current_measurement"]["retained_initial_key"] == "Am"
    path.write_bytes(path.read_bytes() + b"synthetic replacement")
    service.scan(roots=[path.parent])
    assert "current_measurement" not in service.invoke(TEMPO_PLAN, exact)
    assert "retained_initial_key" not in result()


def test_unavailable_tempo_decoder_leaves_tracks_in_the_next_unmeasured_plan(
    library, monkeypatch
) -> None:
    service, seeded, _calls = library
    monkeypatch.setattr(
        tempo_key_batch, "analyse_file", lambda *_a, **_k: TempoKeyMeasurement("unavailable")
    )
    assert service.invoke(TEMPO_PLAN, UNMEASURED)["potential_count"] == 3
    original_bytes = seeded.source_path.read_bytes()
    run = service.invoke(TEMPO_OPERATION, UNMEASURED)
    assert run["status"] == "failed" and run["controls"]["continue"], run
    assert seeded.source_path.read_bytes() == original_bytes
    assert service.invoke(TEMPO_PLAN, UNMEASURED)["potential_count"] == 3
    assert _rows(service) == {}
    results = service.invoke("library.tempo_key.batch.results", {"run_id": run["run_id"]})
    assert results["items"] == []


def test_mood_failed_decode_remains_in_the_next_unmeasured_plan(library, mood, monkeypatch) -> None:
    service, seeded, _calls = library
    service.update_settings({"mood_model_directory": str(seeded.source_path.parent)})
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    monkeypatch.setattr(mood_operations, "decode_window", lambda *_a, **_k: None)
    original_bytes = seeded.source_path.read_bytes()
    run = service.invoke(MOOD_OPERATION, UNMEASURED)
    assert run["status"] == "completed", run
    assert seeded.source_path.read_bytes() == original_bytes
    remaining = service.invoke(MOOD_PLAN, UNMEASURED)
    assert remaining["potential_count"] == 3, (
        remaining,
        {row.outcome for row in _rows(service, "mood").values()},
    )


def test_mood_nightly_attempts_only_the_timed_out_track_while_a_manual_run_retries_all(
    library, mood, monkeypatch
) -> None:
    service, seeded, _calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: True)
    _nightly(
        service,
        overnight_measure_tempo_key=False,
        overnight_measure_mood=True,
        mood_model_directory=str(seeded.source_path.parent),
    )
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    seen = []

    def decode(path, *, evidence, **_):
        seen.append(path)
        timeout = path == seeded.source_path
        evidence.append(DecoderWindow(1.0, 100, 10, 0.1, 1, False, None, timed_out=timeout))
        return None

    monkeypatch.setattr(mood_operations, "decode_window", decode)
    first = tick(service, now=_at(5, 3))
    assert first["steps"] == [{"action": "start", "kind": "mood", "outcome": "done"}]
    assert len(set(seen)) == 3
    assert service.invoke(MOOD_PLAN, UNMEASURED)["potential_count"] == 3
    seen.clear()
    second = tick(service, now=_at(6, 3))
    assert second["steps"][0]["outcome"] == "done"
    assert seen == [seeded.source_path, seeded.source_path]
    assert service.invoke(TEMPO_PLAN, UNMEASURED)["potential_count"] == 3
    with service.session_factory() as session:
        counted = progress(session, [seeded.source_path.parent], ("mood",), current_tempo_rule=True)
    assert counted.blocked == 2 and counted.remaining == 1
    seen.clear()
    assert service.invoke(MOOD_OPERATION, UNMEASURED)["status"] == "completed"
    assert len(set(seen)) == 3


def test_an_interruption_cannot_cement_a_previous_rejection_or_misattribute_an_old_value(
    library,
) -> None:
    service, seeded, _calls = library
    path = seeded.source_path
    with service.session_factory.begin() as session:
        row = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.filename == path.name)
        )
        store = TrackMeasurements(session)
        identity = (row.id, row.size_bytes, row.modified_time_ns)
        store.save(
            "tempo_key",
            [MeasurementOutcome(*identity, "measured", 120, "Am", path=path)],
            run_id=None,
        )
        place = DecoderWindow(0, 100, 0, 0.0, 1, False, False)
        rejected = MeasurementOutcome(
            *identity, "decode_failed", path=path, decoder_windows=(place,)
        )
        store.save("tempo_key", [rejected], run_id=None)
        kept = store.get(row.id, "tempo_key")
        assert (kept.retained_bpm, kept.retained_initial_key) == (120, "Am")
        assert kept.bpm is None and kept.initial_key is None and not kept.has_suggestion
        for stale in (
            MeasurementOutcome(row.id, row.size_bytes + 1, row.modified_time_ns, "read_failed"),
            MeasurementOutcome(*identity, "read_failed", path=path.with_name("renamed.mp3")),
        ):
            store.save("tempo_key", [stale], run_id=None)
        assert progress(session, [path.parent], ("tempo_key",)).blocked == 1
        locked = MeasurementOutcome(*identity, "read_failed", path=path, failure_kind="file_in_use")
        store.save("tempo_key", [locked], run_id=None)
        assert progress(session, [path.parent], ("tempo_key",)).remaining == 3
        row.modified_time_ns += 1
        session.flush()
        session.expire_all()
        assert store.get(identity[0], "tempo_key") is None


def test_existing_measurements_survive_stale_repository_projection(library) -> None:
    service, _seeded, _calls = library
    with service.session_factory.begin() as session:
        track = session.scalars(
            select(InventoryRecordModel).order_by(InventoryRecordModel.id)
        ).first()
        assert track is not None
        store = TrackMeasurements(session)
        size, modified = track.size_bytes, track.modified_time_ns
        outcome = MeasurementOutcome(track.id, size, modified, "measured", 124, "Am")
        assert store.save("tempo_key", [outcome], run_id=None) == 1
        stale = MeasurementOutcome(track.id, size, modified + 1, "measured", 80, "C")
        assert store.save("tempo_key", [stale], run_id=None) == 0
        moved = MeasurementOutcome(
            track.id, size, modified, "measured", 90, "D", path=Path(track.path).with_name("x.mp3")
        )
        assert store.save("tempo_key", [moved], run_id=None) == 0
        found = store.get(track.id, "tempo_key")
        assert found is not None and found.bpm == 124


def test_current_measurement_projection_drops_a_path_changed_since_measurement(
    library, monkeypatch
) -> None:
    service, seeded, _calls = library
    original = seeded.source_path
    replacement = original.with_name("Synthetic replacement.mp3")
    data = original.read_bytes()
    replacement.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    changed_track_ids: list[int] = []

    def move_inventory_before_checkpoint(tracks, *_args, **_options):  # type: ignore[no-untyped-def]
        for track in tracks:
            if track.path == original:
                assert track.current_inventory
                with service.session_factory.begin() as session:
                    changed = session.get_one(InventoryRecordModel, track.inventory_id)
                    changed.path = str(replacement)
                    changed.normalized_path = normalize_path(replacement)
                    changed.filename = replacement.name
                    changed_track_ids.append(changed.id)
            yield tempo_key_batch._MeasurementResult(track.path, "measured", 124, "A minor")

    stamped = original.stat()
    os.utime(replacement, ns=(stamped.st_atime_ns, stamped.st_mtime_ns))
    assert replacement.stat().st_mtime_ns == stamped.st_mtime_ns
    monkeypatch.setattr(tempo_key_batch, "_measure_tracks", move_inventory_before_checkpoint)
    run = service.invoke(TEMPO_OPERATION, UNMEASURED)
    assert run["status"] == "completed", run
    assert len(changed_track_ids) == 1
    rows = _rows(service)
    assert replacement.name not in rows
    # The other two tracks kept theirs; the run's checkpoint keeps the original's result.
    assert len(rows) == 2


# ---- Codex T1013d -------------------------------------------------------------------------------
_WINDOW = datetime(2026, 12, 5, 2, 10, tzinfo=ZONE)
_RUN = "a" * 32


def _tracked(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> None:
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)
    state_store(service).save({"runs": {"tempo_key": _RUN}})


def _paused_at(service: AutomationService, moment: datetime, segment: int = 1) -> None:
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).update(
            _RUN,
            segments=[
                {"segment": segment, "finished_at": moment.isoformat(), "stop_reason": "paused"}
            ],
        )


@pytest.mark.parametrize("hour", [1, 2], ids=["before-window", "inside-window"])
def test_a_users_pause_waits_for_their_continue_whenever_it_was_made(
    library, monkeypatch, hour
) -> None:
    from beatneat.application.home_status import read_home_runtime
    from beatneat.application.overnight_measure import USER_PAUSE_NOTE

    service, seeded, calls = library
    _tracked(service, monkeypatch)
    _paused_run(service, _RUN, "paused")
    _paused_at(service, _WINDOW.replace(hour=hour, minute=5))
    outcome = tick(service, now=_WINDOW)
    after = service.get_operation_run(_RUN)
    assert (after["status"], after["segment"], calls) == ("paused", 1, []), outcome
    assert outcome["status"] == "held"
    # Home says why it waits.
    runtime = read_home_runtime(
        service.session_factory, service._settings(), seeded.app_paths.database_path
    )
    (card,) = [card for card in runtime.runs if card.run_id == _RUN]
    assert card.note == USER_PAUSE_NOTE


def test_the_schedule_never_continues_a_segment_that_moved_on(library, monkeypatch) -> None:
    service, _seeded, calls = library
    _tracked(service, monkeypatch)
    _paused_run(service, _RUN, "schedule_window")
    original = service.operation_runs.resume
    raced: list[dict[str, object]] = []

    def continued_and_paused_by_the_user(run_id: str, *args: object, **kwargs: object) -> object:
        if not raced:
            raced.append(dict(kwargs))
            with service.session_factory.begin() as session:
                repository = OperationRunRepository(session.connection())
                assert repository.claim_paused(_RUN, segment=1)
                repository.update(_RUN, status="running", stop_reason=None)
                repository.update(_RUN, status="paused", stop_reason="paused")
        return original(run_id, *args, **kwargs)

    monkeypatch.setattr(service.operation_runs, "resume", continued_and_paused_by_the_user)
    outcome = tick(service, now=_WINDOW)
    after = service.get_operation_run(_RUN)
    assert raced == [{"segment": 1, "stop_reasons": ("schedule_window",)}]
    assert outcome["steps"][0]["outcome"] == "refused"
    assert (after["status"], after["segment"], after["stop_reason"], calls) == (
        "paused",
        2,
        "paused",
        [],
    )


@pytest.mark.parametrize("startup_recovery", [False, True], ids=["desktop", "server-recovery"])
def test_a_users_pause_survives_its_program_ending_first(
    library, monkeypatch, startup_recovery
) -> None:
    import socket

    from beatneat.application.home_status import read_home_runtime
    from beatneat.application.overnight_measure import USER_PAUSE_NOTE
    from beatneat.automation.tempo_key_batch import TempoKeyBatchOperations, TempoKeyScope

    service, seeded, calls = library
    _tracked(service, monkeypatch)
    monkeypatch.setattr(service.operation_runs, "_process_exists", lambda _pid: False)
    arguments = TempoKeyBatchOperations(service).arguments_for_measurement(
        TempoKeyScope.model_validate(UNMEASURED["scope"])
    )
    with service.session_factory.begin() as session:
        repository = OperationRunRepository(session.connection())
        repository.insert(
            run_id=_RUN,
            operation="library.tempo_key.batch.measure",
            lane="research",
            status="running",
            transport="schedule",
            arguments=arguments | {SCHEDULED_BY: "overnight_measure"},
            items=[],
            owner=f"{socket.gethostname()}:4242:fixture",
            owner_process_id=4242,
        )
        assert repository.request_control(_RUN, "pause", segment=1, origin="user")
        if startup_recovery:
            assert repository.mark_interrupted(keep_owner=service.operation_runs.owner) == [_RUN]
    observed = service.get_operation_run(_RUN)
    assert (observed["status"], observed["pause_origin"]) == ("interrupted", "user")
    outcome = tick(service, now=_WINDOW)
    assert calls == [] and outcome["status"] == "held", outcome
    runtime = read_home_runtime(
        service.session_factory, service._settings(), seeded.app_paths.database_path
    )
    (card,) = [card for card in runtime.runs if card.run_id == _RUN]
    assert (card.status, card.pause_origin, card.note) == ("interrupted", "user", USER_PAUSE_NOTE)
    # The user's own Continue carries it on (a new run), and the schedule follows that run.
    continued = service.resume_operation_run(_RUN)
    assert continued["run_id"] != _RUN and len(calls) == 3
    tick(service, now=_WINDOW + timedelta(minutes=1))
    assert state_store(service).load()["runs"]["tempo_key"] == continued["run_id"]


@pytest.mark.parametrize("recent", [False, True], ids=["stale", "recent"])
def test_a_run_of_a_program_on_another_computer_that_stopped_writing_is_continued(
    library, monkeypatch, recent
) -> None:
    from beatneat.automation.tempo_key_batch import TempoKeyBatchOperations, TempoKeyScope

    service, _seeded, calls = library
    _tracked(service, monkeypatch)
    arguments = TempoKeyBatchOperations(service).arguments_for_measurement(
        TempoKeyScope.model_validate(UNMEASURED["scope"])
    )
    with service.session_factory.begin() as session:
        repository = OperationRunRepository(session.connection())
        repository.insert(
            run_id=_RUN,
            operation="library.tempo_key.batch.measure",
            lane="research",
            status="running",
            transport="schedule",
            arguments=arguments | {SCHEDULED_BY: "overnight_measure"},
            items=[],
            owner="old-host:4242:fixture",
            owner_process_id=4242,
        )
        if not recent:
            repository.update(_RUN, now="2026-01-01T00:00:00+00:00", progress={})
    outcome = tick(service, now=_WINDOW)
    if recent:
        # It may still be writing (the lease went stale only just): left alone.
        assert outcome["steps"] == [] and calls == []
        assert service.get_operation_run(_RUN)["status"] == "running"
    else:
        # Its program on the other computer no longer holds the writer lease and has not
        # written for longer than a lease lasts: interrupted, and continued.
        assert service.get_operation_run(_RUN)["status"] == "interrupted"
        assert outcome["steps"][0]["action"] == "continue", outcome
        assert len(calls) == 3


def test_home_says_a_run_waits_for_reads_still_finishing() -> None:
    from beatneat.db.operation_run_repository import _card

    waiting = {"reason": "reads_finishing", "count": 2, "message": "2 reads still finishing"}
    card = _card(
        _RUN,
        "library.mood.batch.measure",
        "running",
        json.dumps({"waiting_for": waiting}),
        "2026-12-05T08:00:00+00:00",
    )
    assert card.note == "2 reads still finishing"
    assert _card(_RUN, "x", "running", json.dumps({}), "2026-12-05T08:00:00+00:00").note == ""


# ---- Codex T1013e -------------------------------------------------------------------------------
def _schedule_run(service: AutomationService, owner: str, pid: int, **progress: object) -> None:
    from beatneat.automation.tempo_key_batch import TempoKeyBatchOperations, TempoKeyScope

    arguments = TempoKeyBatchOperations(service).arguments_for_measurement(
        TempoKeyScope.model_validate(UNMEASURED["scope"])
    )
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=_RUN,
            operation="library.tempo_key.batch.measure",
            lane="research",
            status="running",
            transport="schedule",
            arguments=arguments | {SCHEDULED_BY: "overnight_measure"},
            items=[],
            owner=owner,
            owner_process_id=pid,
            progress=dict(progress),
        )


def _lease(service: AutomationService, holder: str, pid: int, moment: datetime) -> None:
    with service.session_factory.begin() as session:
        session.connection().exec_driver_sql("DELETE FROM writer_leases")
        session.connection().exec_driver_sql(
            "INSERT INTO writer_leases (id, holder, kind, process_id, acquired_at, heartbeat_at) "
            "VALUES (1, ?, 'desktop', ?, ?, ?)",
            (holder, pid, moment.isoformat(), moment.isoformat()),
        )


@pytest.mark.parametrize("owner_still_exists", [False, True], ids=["exited", "still-alive"])
def test_the_lease_holder_recovers_a_run_of_the_writer_before_it(
    library, monkeypatch, owner_still_exists
) -> None:
    import socket
    from datetime import UTC

    service, _seeded, calls = library
    host, old_pid = socket.gethostname(), os.getpid() + 100

    def exists(pid: int) -> bool:
        return pid != old_pid or owner_still_exists

    monkeypatch.setattr(service.operation_runs, "_process_exists", exists)
    monkeypatch.setattr(tempo_key_batch, "_process_exists", exists)
    _tracked(service, monkeypatch)
    # The former writer (a server) started it under its lease; this process holds the lease now.
    _schedule_run(service, f"{host}:{old_pid}:old-manager", old_pid, writer=f"{host}:{old_pid}:x")
    _lease(service, f"{host}:{os.getpid()}:new-lease", os.getpid(), datetime.now(UTC))
    assert not tempo_key_batch.measurement_running(
        service.session_factory, "library.tempo_key.batch.measure"
    )
    tick(service, now=_WINDOW)
    assert service.get_operation_run(_RUN)["status"] == "interrupted"
    assert state_store(service).load()["runs"]["tempo_key"] != _RUN and len(calls) == 3


def test_a_run_of_the_current_lease_is_not_recovered(library, monkeypatch) -> None:
    from datetime import UTC

    service, _seeded, calls = library
    _tracked(service, monkeypatch)
    # Another computer's process holds the lease the run was started under: it runs it.
    _schedule_run(service, "old-host:84:manager", 84, writer="old-host:84:lease")
    _lease(service, "old-host:84:lease", 84, datetime.now(UTC) - timedelta(seconds=30))
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).update(
            _RUN, now="2026-01-01T00:00:00+00:00", progress={"writer": "old-host:84:lease"}
        )
    assert service.operation_runs.reconcile_stale_runs([_RUN]) == []
    assert service.get_operation_run(_RUN)["status"] == "running" and calls == []


def test_reconciliation_rechecks_the_lease_in_its_own_write(library, monkeypatch) -> None:
    from datetime import UTC

    from beatneat.automation import run_owners
    from beatneat.db.engine import create_database
    from beatneat.db.writer_lease import WriterLease

    service, seeded, _calls = library
    engine = service.session_factory.kw["bind"]
    other_engine = create_database(seeded.app_paths.database_path)
    wall = datetime.now(UTC)
    previous = WriterLease(engine, kind="desktop", now=lambda: wall)
    previous.holder = previous.holder.rsplit(".p", 1)[0]  # A legacy writer times out.
    remote = WriterLease(other_engine, kind="server", now=lambda: wall + timedelta(seconds=91))
    remote.holder = f"remote-fixture:{os.getpid()}:new-lease"
    assert previous.start()
    try:
        _schedule_run(service, f"remote-fixture:{os.getpid()}:old-manager", os.getpid())
        with service.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "UPDATE operation_runs SET updated_at = ? WHERE run_id = ?",
                ((wall - timedelta(seconds=100)).isoformat(), _RUN),
            )
        decided = run_owners.owner_gone

        def taken_over_after_the_decision(*args: object, **kwargs: object) -> bool:
            assert decided(*args, **kwargs)
            assert remote.acquire() and previous.held
            return True

        monkeypatch.setattr(run_owners, "owner_gone", taken_over_after_the_decision)
        assert service.operation_runs.reconcile_stale_runs([_RUN]) == []
        assert service.get_operation_run(_RUN)["status"] == "running"
    finally:
        previous.stop()
        remote.release()
        other_engine.dispose()


def test_a_desktop_that_lost_the_lease_changes_nothing(library, monkeypatch) -> None:
    from beatneat.db.engine import create_database
    from beatneat.db.writer_lease import WriterLease

    service, seeded, calls = library
    _tracked(service, monkeypatch)
    _paused_run(service, _RUN, "schedule_window")
    engine = service.session_factory.kw["bind"]
    other_engine = create_database(seeded.app_paths.database_path)
    now = datetime.now().astimezone()
    desktop = WriterLease(engine, kind="desktop", now=lambda: now)
    desktop.holder = desktop.holder.rsplit(".p", 1)[0]  # A legacy writer times out.
    server = WriterLease(other_engine, kind="server", now=lambda: now + timedelta(seconds=91))
    server.holder = f"server-fixture:{os.getpid()}:lease"
    assert desktop.start()
    try:
        service.writer_lease = desktop
        assert server.acquire() and desktop.held  # its cached flag has not caught up yet
        outcome = tick(service, now=_WINDOW)
        assert outcome["status"] == "not_writer"
        assert service.get_operation_run(_RUN)["status"] == "paused" and calls == []
    finally:
        service.writer_lease = None
        desktop.stop()
        server.release()
        other_engine.dispose()


# ---- Claude T1013f ------------------------------------------------------------------------------
_TONIGHT = datetime(2026, 12, 5, 2, 1, tzinfo=ZONE)


@contextmanager
def _two_writers(service: AutomationService, database: Path, other_holder: str) -> Iterator[Any]:
    """This process holds a legacy lease ("desktop"). A second engine over the same file stands in
    for another process ("server") whose clock is 91 s ahead, so its ``acquire`` takes the lease
    over while the desktop's cached ``held`` flag still says yes."""

    from datetime import UTC

    from beatneat.db.engine import create_database
    from beatneat.db.writer_lease import WriterLease

    engine = service.session_factory.kw["bind"]
    other_engine = create_database(database)
    wall = datetime.now(UTC)
    desktop = WriterLease(engine, kind="desktop", now=lambda: wall)
    desktop.holder = desktop.holder.rsplit(".p", 1)[0]
    server = WriterLease(other_engine, kind="server", now=lambda: wall + timedelta(seconds=91))
    server.holder = other_holder
    assert desktop.start()
    service.writer_lease = desktop
    try:
        yield SimpleNamespace(desktop=desktop, server=server, engine=other_engine)
    finally:
        service.writer_lease = None
        # The test goes on through this engine, as another program (0.9.11).
        desktop.stop(for_good=False)
        server.release()
        other_engine.dispose()


def _ready(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> None:
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)


def _taken_over_while_deciding(
    monkeypatch: pytest.MonkeyPatch, writers: Any, then: Any = None
) -> Any:
    decide = overnight_measure_operations._nothing_to_measure

    def taken_over(target: AutomationService, kind: str) -> bool:
        if not writers.taken:
            writers.taken = True
            assert writers.server.acquire() and writers.desktop.held
            if then is not None:
                then()
        return decide(target, kind)

    writers.taken = False
    monkeypatch.setattr(overnight_measure_operations, "_nothing_to_measure", taken_over)
    return decide


@pytest.mark.parametrize(
    "same_process", [True, False], ids=["same-process-number", "other-computer"]
)
def test_a_start_is_refused_once_another_lease_holds_the_database(
    library, monkeypatch, same_process
) -> None:
    import socket

    from beatneat.automation.runs import NOT_WRITER

    service, seeded, calls = library
    _ready(service, monkeypatch)
    host = socket.gethostname() if same_process else "other-computer"
    other = f"{host}:{os.getpid()}:another-lease"
    with _two_writers(service, seeded.app_paths.database_path, other) as writers:
        _taken_over_while_deciding(monkeypatch, writers)
        outcome = tick(service, now=_TONIGHT)
    assert [(step["action"], step["outcome"]) for step in outcome["steps"]] == [
        ("start", "refused")
    ]
    assert outcome["steps"][0]["message"] == NOT_WRITER[:300] and calls == []


def test_a_refused_start_leaves_tonights_start_to_the_writer(library, monkeypatch) -> None:
    service, seeded, calls = library
    _ready(service, monkeypatch)
    state_store(service).save({"writer": "before"})
    other = f"server-fixture:{os.getpid() + 1}:lease"
    with _two_writers(service, seeded.app_paths.database_path, other) as writers:
        decide = _taken_over_while_deciding(monkeypatch, writers)
        first = tick(service, now=_TONIGHT)
    assert first["steps"][0]["outcome"] == "refused"
    # Nothing was saved after the fence refused: the state is as it was.
    assert {key: value for key, value in state_store(service).load().items()} == {
        "writer": "before",
        "format": state_store(service).load()["format"],
    }
    monkeypatch.setattr(overnight_measure_operations, "_nothing_to_measure", decide)
    tick(service, now=_TONIGHT + timedelta(minutes=1))
    assert len(calls) == 3


def test_a_refused_start_is_asked_again_at_the_next_look(library, monkeypatch) -> None:
    service, _seeded, calls = library
    _ready(service, monkeypatch)
    submit = service.submit_operation_run
    refusals = [ValueError("synthetic: the run cannot start now")]

    def refused_once(*args: object, **kwargs: object) -> dict[str, object]:
        if refusals:
            raise refusals.pop()
        return submit(*args, **kwargs)

    monkeypatch.setattr(service, "submit_operation_run", refused_once)
    first = tick(service, now=_TONIGHT)
    assert first["steps"][0]["outcome"] == "refused"
    assert "tempo_key" not in (state_store(service).load().get("started") or {})
    tick(service, now=_TONIGHT + timedelta(minutes=1))
    assert len(calls) == 3


def test_a_former_scheduler_never_overwrites_the_writers_state(library, monkeypatch) -> None:
    service, seeded, calls = library
    _ready(service, monkeypatch)
    other = f"server-fixture:{os.getpid() + 1}:lease"
    seen: dict[str, object] = {}
    with (
        _two_writers(service, seeded.app_paths.database_path, other) as writers,
        closing(AutomationService.open(seeded.app_paths)) as server_service,
    ):
        server_service.derived_writes_gate = lambda: True
        server_service.writer_lease = writers.server
        # The server is another process: its fence names its own lease.
        monkeypatch.setattr(
            server_service.operation_runs, "writer_identity", lambda: writers.server.holder
        )

        def server_look() -> None:
            seen["look"] = tick(server_service, now=_TONIGHT)
            seen["state"] = state_store(server_service).load()

        _taken_over_while_deciding(monkeypatch, writers, then=server_look)
        desktop_look = tick(service, now=_TONIGHT)
        server_service.writer_lease = None
    server_run = seen["state"]["runs"]["tempo_key"]  # type: ignore[index]
    assert server_run and len(calls) == 3, seen
    assert desktop_look["steps"][0]["outcome"] in {"nothing_to_measure", "refused"}
    assert state_store(service).load()["runs"]["tempo_key"] == server_run


@pytest.mark.parametrize("recovered", [False, True], ids=["handoff", "handoff-then-recovery"])
def test_a_former_writer_commits_no_measurements_after_losing_the_lease(
    library, monkeypatch, recovered
) -> None:
    service, seeded, calls = library
    service.derived_writes_gate = lambda: True
    other = f"server-fixture:{os.getpid() + 1}:lease"
    seen: dict[str, object] = {}
    with _two_writers(service, seeded.app_paths.database_path, other) as writers:
        analyse = tempo_key_batch.analyse_file

        def handoff_during_the_first_read(path: Path, **options: object) -> object:
            if not seen:
                assert writers.server.acquire() and writers.desktop.held
                with writers.engine.begin() as connection:
                    seen["run"] = connection.exec_driver_sql(
                        "SELECT run_id FROM operation_runs WHERE status = 'running'"
                    ).scalar()
                    if recovered:
                        seen["interrupted"] = OperationRunRepository(connection).mark_interrupted(
                            keep_owner="server-fixture:manager"
                        )
            return analyse(path, **options)

        monkeypatch.setattr(tempo_key_batch, "analyse_file", handoff_during_the_first_read)
        try:
            service.invoke("library.tempo_key.batch.measure", UNMEASURED)
        except Exception as error:  # the run's own end is not saved either
            seen["error"] = type(error).__name__
        run_id = seen["run"]
        with writers.engine.connect() as connection:
            measured, checkpoints, status = connection.exec_driver_sql(
                "SELECT (SELECT count(*) FROM track_measurements WHERE run_id = :run), "
                "(SELECT count(*) FROM tempo_key_batch_tracks WHERE run_id = :run "
                "AND outcome IS NOT NULL), "
                "(SELECT status FROM operation_runs WHERE run_id = :run)",
                {"run": run_id},
            ).one()
        assert len(calls) == 3
    assert (measured, checkpoints) == (0, 0), seen
    # The run is left to the writer as it found it: running (its end refused) or interrupted.
    assert status == ("interrupted" if recovered else "running"), seen


def test_a_closing_desktop_still_saves_its_measurements_and_pause(library, monkeypatch) -> None:
    """The run's checkpoints and its end follow the lease, not the writes gate: a closing window
    (the gate shut, the lease still this process's) still saves the last tracks and the Pause."""

    service, seeded, calls = library
    open_gate = [True]
    service.derived_writes_gate = lambda: open_gate[0]
    other = f"server-fixture:{os.getpid() + 1}:lease"
    with _two_writers(service, seeded.app_paths.database_path, other):
        analyse = tempo_key_batch.analyse_file
        runs = service.operation_runs

        def closing_during_the_second_read(path: Path, **options: object) -> object:
            if len(calls) == 1:
                open_gate[0] = False
                runs.pause_live_runs()
            return analyse(path, **options)

        monkeypatch.setattr(tempo_key_batch, "analyse_file", closing_during_the_second_read)
        document = service.invoke("library.tempo_key.batch.measure", UNMEASURED)
        run_id = str(document["run_id"])
        runs._settle(run_id)
        stored = service.get_operation_run(run_id)
    assert (stored["status"], stored["stop_reason"]) == ("paused", "closing")
    with service.session_factory() as session:
        saved = session.execute(
            select(TrackMeasurementModel).where(TrackMeasurementModel.run_id == run_id)
        ).all()
    # Every save came after the gate shut.
    assert saved and len(saved) <= len(calls)


@contextmanager
def _short_busy_timeout(engine: Any) -> Iterator[None]:
    from sqlalchemy import event

    def short(dbapi_connection: Any, _record: object) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA busy_timeout=200")
        finally:
            cursor.close()

    event.listen(engine, "connect", short)
    engine.dispose()
    try:
        yield
    finally:
        event.remove(engine, "connect", short)
        engine.dispose()


@contextmanager
def _write_lock_held(database: Path, seconds: float) -> Iterator[None]:
    import threading
    import time

    from beatneat.db.engine import create_database

    blocker = create_database(database)
    holding = threading.Event()

    def hold() -> None:
        connection = blocker.raw_connection()
        try:
            connection.cursor().execute("BEGIN IMMEDIATE")
            holding.set()
            time.sleep(seconds)
            connection.rollback()
        finally:
            connection.close()

    worker = threading.Thread(target=hold)
    worker.start()
    try:
        assert holding.wait(5)
        yield
    finally:
        worker.join(seconds + 10)
        blocker.dispose()


def test_a_busy_database_does_not_make_the_writer_a_non_writer(library, monkeypatch) -> None:
    service, seeded, calls = library
    _ready(service, monkeypatch)
    runs = service.operation_runs
    with _short_busy_timeout(service.session_factory.kw["bind"]):
        with _write_lock_held(seeded.app_paths.database_path, 1.5), runs.fenced():
            # A fenced change waits the lock out (retry_when_busy), as an unfenced one does.
            assert runs._write(lambda _repository: "written") == "written"
        decide = overnight_measure_operations._nothing_to_measure
        with ExitStack() as locks:

            def locked_while_starting(target: AutomationService, kind: str) -> bool:
                found = decide(target, kind)
                locks.enter_context(_write_lock_held(seeded.app_paths.database_path, 1.5))
                return found

            monkeypatch.setattr(
                overnight_measure_operations, "_nothing_to_measure", locked_while_starting
            )
            first = tick(service, now=_TONIGHT)
    assert first["steps"][0]["outcome"] == "done", first
    assert len(calls) == 3


@pytest.mark.parametrize(
    ("host", "has_writer", "write_age", "acquired_age", "settled"),
    [
        # Another computer: the clocks differ, so a lease's length of quiet is needed, even for
        # a run last written before the current lease was acquired.
        ("remote", True, 30, 60, False),
        ("remote", True, 89, 60, False),
        ("remote", True, 91, 60, True),
        ("remote", False, 89, 60, False),
        ("remote", False, 91, None, True),
        # This computer (one clock): not written since the current lease was acquired, or a
        # lease's length of quiet.
        ("local", True, 30, 20, True),
        ("local", True, 30, 60, False),
        ("local", False, 30, 60, False),
        ("local", False, 91, 60, True),
    ],
)
def test_recovery_waits_for_a_runs_writes_to_settle(
    host, has_writer, write_age, acquired_age, settled
) -> None:
    from datetime import UTC

    from beatneat.automation import run_owners

    moment = datetime(2026, 12, 5, 8, tzinfo=UTC)
    owner_pid = os.getpid() + 1
    lease = (
        f"local:{os.getpid()}:current-lease",
        moment.isoformat(),
        None if acquired_age is None else (moment - timedelta(seconds=acquired_age)).isoformat(),
    )

    def exists(pid: int) -> bool:
        assert host == "local", "a process on another computer is never asked"
        assert pid == owner_pid
        return True

    assert (
        run_owners.recoverable(
            f"{host}:{owner_pid}:manager",
            owner_pid,
            (moment - timedelta(seconds=write_age)).isoformat(),
            lease=lease,
            process_exists=exists,
            now=moment,
            host="local",
            writer=f"{host}:{owner_pid}:lease" if has_writer else None,
        )
        is settled
    )


# ---- Claude T1013g ------------------------------------------------------------------------------
def _measurement_row(engine: Any) -> tuple[str, str, str | None]:
    with engine.connect() as connection:
        run_id, status, reason = connection.exec_driver_sql(
            "SELECT run_id, status, stop_reason FROM operation_runs "
            "WHERE operation = 'library.tempo_key.batch.measure' ORDER BY submitted_at DESC"
        ).first()
    return str(run_id), str(status), reason


def test_a_segment_whose_lease_came_back_ends_interrupted(library, monkeypatch) -> None:
    """The lease is lost and taken back (a new acquisition, the same holder) while the first
    track is read: the segment's permit no longer holds, so nothing of the chunk is saved, and
    its end is written as interrupted under the lease this process holds again, so the schedule
    continues it at once instead of a row left running until the program exits."""

    service, seeded, calls = library
    service.derived_writes_gate = lambda: True
    other = f"server-fixture:{os.getpid() + 1}:lease"
    with _two_writers(service, seeded.app_paths.database_path, other) as writers:
        analyse = tempo_key_batch.analyse_file
        seen: dict[str, int] = {}

        def lost_and_regained_during_the_first_read(path: Path, **options: object) -> object:
            if not seen:
                seen["first"] = writers.desktop.acquired_count
                assert writers.server.acquire() and writers.desktop.held
                writers.server.release()
                assert writers.desktop.acquire()
                seen["again"] = writers.desktop.acquired_count
            return analyse(path, **options)

        monkeypatch.setattr(
            tempo_key_batch, "analyse_file", lost_and_regained_during_the_first_read
        )
        # The refused checkpoint ends the segment (its document says so in this process).
        service.invoke("library.tempo_key.batch.measure", UNMEASURED)
        run_id, status, reason = _measurement_row(writers.engine)
        assert seen["again"] == seen["first"] + 1 and len(calls) == 3
        assert service.operation_runs._live(run_id) is None
        assert not tempo_key_batch.measurement_running(
            service.session_factory, "library.tempo_key.batch.measure"
        )
    assert (status, reason) == ("interrupted", "writer_lease_lost")
    with service.session_factory() as session:
        saved = session.execute(
            select(TrackMeasurementModel).where(TrackMeasurementModel.run_id == run_id)
        ).all()
    assert saved == []


def test_a_former_writer_never_ends_its_run_before_it_takes_the_permit(
    library, monkeypatch
) -> None:
    """The lease moves after the run started but before ``measure()`` takes its permit: the
    former writer's refused start is not written as the run's end (a failed run would count as
    tonight's finished pass); the run is left running for the holder to recover."""

    service, seeded, calls = library
    service.derived_writes_gate = lambda: True
    other = f"server-fixture:{os.getpid() + 1}:lease"
    with _two_writers(service, seeded.app_paths.database_path, other) as writers:
        measure = tempo_key_batch.TempoKeyBatchOperations.measure

        def lease_moves_before_the_permit(self: Any, scope: Any, controls: Any) -> Any:
            assert writers.server.acquire() and writers.desktop.held
            return measure(self, scope, controls)

        monkeypatch.setattr(
            tempo_key_batch.TempoKeyBatchOperations, "measure", lease_moves_before_the_permit
        )
        # The refused start ends the segment in this process only.
        service.invoke("library.tempo_key.batch.measure", UNMEASURED)
        _run_id, status, _reason = _measurement_row(writers.engine)
    assert calls == [] and status == "running"


def test_a_runs_writes_before_its_permit_follow_its_recorded_lease(library) -> None:
    """Without a permit yet, a run's own writes (its start, progress and end) are made only while
    the lease row names the lease the run recorded (``progress.writer``)."""

    from beatneat.automation.runs import NotWriterError

    service, seeded, _calls = library
    other = f"server-fixture:{os.getpid() + 1}:lease"
    runs = service.operation_runs
    with _two_writers(service, seeded.app_paths.database_path, other) as writers:
        state = SimpleNamespace(
            spec=SimpleNamespace(lease_bound=True),
            transport="schedule",
            permit=None,
            writer=writers.desktop.holder,
        )
        assert runs._run_write(state, lambda _repository: "written") == "written"
        assert writers.server.acquire() and writers.desktop.held
        with pytest.raises(NotWriterError):
            runs._run_write(state, lambda _repository: "written")
        # Other runs keep their own rules (a plugin run pauses itself after a takeover).
        other_run = SimpleNamespace(
            spec=SimpleNamespace(lease_bound=False),
            transport="desktop",
            permit=None,
            writer=writers.desktop.holder,
        )
        assert runs._run_write(other_run, lambda _repository: "written") == "written"
        # Desktop Review always follows its writer, even for a non-measurement operation.
        other_run.transport = "desktop_review"
        with pytest.raises(NotWriterError):
            runs._run_write(other_run, lambda _repository: "written")


# ---- Claude T1013h ------------------------------------------------------------------------------
_H_TEMPO = "library.tempo_key.batch.measure"
_H_TONIGHT = "2026-12-05T02:00"
_H_OTHER = f"server-fixture:{os.getpid() + 1}:lease"


def _h_row(engine: Any, run_id: str | None = None) -> dict[str, Any]:
    with engine.connect() as connection:
        if run_id is None:
            run_id = connection.exec_driver_sql(
                "SELECT run_id FROM operation_runs WHERE operation = ? ORDER BY submitted_at DESC",
                (_H_TEMPO,),
            ).scalar()
        found = connection.exec_driver_sql(
            "SELECT run_id, status, stop_reason, control, pause_origin, item_count "
            "FROM operation_runs WHERE run_id = ?",
            (run_id,),
        ).first()
        holder = connection.exec_driver_sql(
            "SELECT holder FROM writer_leases WHERE id = 1"
        ).scalar()
    assert found is not None
    keys = ("run_id", "status", "stop_reason", "control", "pause_origin", "item_count")
    return {**dict(zip(keys, found, strict=True)), "holder": holder}


def _h_measured(engine: Any) -> int:
    with engine.connect() as connection:
        return int(
            connection.exec_driver_sql(
                "SELECT count(*) FROM track_measurements WHERE kind = 'tempo_key'"
            ).scalar()
            or 0
        )


def _h_live_run_id(service: AutomationService) -> str:
    states = list(service.operation_runs._states)
    assert len(states) == 1, states
    return str(states[0])


def _h_track_tonight(service: AutomationService, run_id: str) -> None:
    """The schedule's state as a background start leaves it in production: the look saves
    the run it started before the run reads its first track."""

    state_store(service).save(
        {
            "window": _H_TONIGHT,
            "writer": service.operation_runs.owner,
            "runs": {"tempo_key": run_id},
            "started": {"tempo_key": _H_TONIGHT},
        }
    )


def _h_steps(outcome: dict[str, Any]) -> list[tuple[str, str]]:
    return [(str(step["action"]), str(step.get("outcome"))) for step in outcome["steps"]]


def _h_lost_and_regained(writers: Any) -> None:
    assert writers.server.acquire() and writers.desktop.held
    writers.server.release()
    assert writers.desktop.acquire()


# ---- 5. Lost in the segment, given back only after its end ------------------------------------
def test_a_lease_given_back_after_the_end_does_not_leave_the_run_running(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server takes the lease during the first read and gives it back (it stopped before its
    first look recovered the run) after the segment's end was refused. ``_end_interrupted`` is
    tried once, while the server held the lease; nothing tries again once this process holds
    it, so the row stays ``running`` under a live local state until the program exits."""

    service, seeded, _calls = library
    _ready(service, monkeypatch)
    seen: dict[str, Any] = {}
    with _two_writers(service, seeded.app_paths.database_path, _H_OTHER) as writers:
        analyse = tempo_key_batch.analyse_file

        def taken_over(path: Path, **options: object) -> Any:
            if not seen:
                seen["taken"] = True
                assert writers.server.acquire() and writers.desktop.held
            return analyse(path, **options)

        monkeypatch.setattr(tempo_key_batch, "analyse_file", taken_over)
        first = service.submit_operation_run(
            _H_TEMPO, dict(UNMEASURED), transport="schedule", scheduled_by="overnight_measure"
        )
        run_id = str(first["run_id"])
        assert _h_row(writers.engine, run_id)["status"] == "running"
        writers.server.release()
        assert writers.desktop.acquire()
        time.sleep(1.0)  # the flusher runs meanwhile
        _h_track_tonight(service, run_id)
        outcome = tick(service, now=_at(5, 2, 2))
        row = _h_row(writers.engine, run_id)
        marked = service.operation_runs.reconcile_stale_runs([run_id])
        counted = tempo_key_batch.measurement_running(service.session_factory, _H_TEMPO)
    print(
        f"\n[given back after the end] look {outcome}; row {row}; reconcile {marked}; "
        f"measurement_running={counted}"
    )
    assert row["status"] != "running", (
        f"run {run_id} left running though this process holds the lease again; look "
        f"{outcome['status']} {_h_steps(outcome)}; measurement_running={counted}"
    )


# ---- 5b. The holder already marked the run interrupted; the lease comes back before the end ---
def test_a_run_the_holder_already_interrupted_is_not_masked_by_the_kept_end(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server takes the lease during the first read and its startup recovery marks the
    desktop's run interrupted at once (``cli`` startup: ``recover_interrupted`` ->
    ``mark_interrupted(keep_owner=...)``); it gives the lease back before its first look
    continues the run, and the desktop takes it back. The segment's end finds the row no longer
    running (``interrupt_segment`` changes nothing), so the end is kept in memory: the live
    ``failed`` state then answers for the run, and the desktop's look counts tonight as done
    instead of continuing the interrupted run."""

    service, seeded, _calls = library
    _ready(service, monkeypatch)
    seen: dict[str, Any] = {}
    with _two_writers(service, seeded.app_paths.database_path, _H_OTHER) as writers:
        analyse = tempo_key_batch.analyse_file

        def recovered_by_the_server(path: Path, **options: object) -> Any:
            if not seen:
                assert writers.server.acquire() and writers.desktop.held
                with writers.engine.begin() as connection:
                    seen["marked"] = OperationRunRepository(connection).mark_interrupted(
                        keep_owner="server-fixture:manager"
                    )
                writers.server.release()
                assert writers.desktop.acquire()
            return analyse(path, **options)

        monkeypatch.setattr(tempo_key_batch, "analyse_file", recovered_by_the_server)
        first = service.submit_operation_run(
            _H_TEMPO, dict(UNMEASURED), transport="schedule", scheduled_by="overnight_measure"
        )
        run_id = str(first["run_id"])
        row = _h_row(writers.engine, run_id)
        live = service.operation_runs._live(run_id)
        seen["live_status"] = None if live is None else live.status
        _h_track_tonight(service, run_id)
        outcome = tick(service, now=_at(5, 2, 2))
    print(f"\n[holder interrupted it first] {seen}; row {row}; look {outcome}")
    assert row["status"] == "interrupted"
    assert ("continue", "done") in _h_steps(outcome), (seen, outcome)


# ---- 6. The end comes while the writer recovers after taking the lease back -------------------
def test_an_end_during_the_writers_recovery_after_a_retake_is_not_lost(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The desktop and the server refuse writes while they recover right after taking the lease
    (``ui/desktop_writer.py`` ``_lease_acquired`` marks ``recovering`` and ``admit`` raises
    WriterRecoveringError; ``automation/writer_readiness.admit_statement`` likewise). Mirrored
    here on the desktop lease with a 1 s recovery. The segment's end comes during it: the
    fenced check is refused (WriterRecoveringError is a WriterLeaseUnavailableError, read as
    "not the writer") and nothing tries again once recovery is over."""

    service, seeded, _calls = library
    _ready(service, monkeypatch)
    seen: dict[str, Any] = {}
    with _two_writers(service, seeded.app_paths.database_path, _H_OTHER) as writers:
        recovering = threading.Event()
        finished = threading.Event()

        def on_acquired(at_start: bool) -> None:
            if at_start:
                return
            recovering.set()

            def recover() -> None:
                time.sleep(1.0)
                recovering.clear()
                finished.set()

            threading.Thread(target=recover, daemon=True).start()

        def admit() -> None:
            if recovering.is_set():
                raise WriterRecoveringError("writer_recovering: fixture recovery")

        writers.desktop.on_acquired = on_acquired
        writers.desktop.admit = admit
        analyse = tempo_key_batch.analyse_file

        def regained_once(path: Path, **options: object) -> Any:
            if not seen:
                seen["regained"] = True
                _h_lost_and_regained(writers)
            return analyse(path, **options)

        monkeypatch.setattr(tempo_key_batch, "analyse_file", regained_once)
        first = service.submit_operation_run(
            _H_TEMPO, dict(UNMEASURED), transport="schedule", scheduled_by="overnight_measure"
        )
        run_id = str(first["run_id"])
        seen["status_at_end"] = _h_row(writers.engine, run_id)["status"]
        assert finished.wait(10)
        time.sleep(1.0)
        _h_track_tonight(service, run_id)
        outcome = tick(service, now=_at(5, 2, 2))
        row = _h_row(writers.engine, run_id)
        counted = tempo_key_batch.measurement_running(service.session_factory, _H_TEMPO)
    print(f"\n[end during recovery] {seen}; look {outcome}; row {row}; running={counted}")
    assert row["status"] != "running", (
        f"run {run_id} left running after the recovery ended; look {outcome['status']} "
        f"{_h_steps(outcome)}; measurement_running={counted}"
    )


# ---- 7-9. A Pause or Cancel of the user's and the interrupted end ------------------------------
def _h_interrupted_with(
    service: AutomationService,
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    ask: Any,
    *,
    during_end: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    _ready(service, monkeypatch)
    seen: dict[str, Any] = {}
    with _two_writers(service, seeded.app_paths.database_path, _H_OTHER) as writers:
        analyse = tempo_key_batch.analyse_file
        runs = service.operation_runs

        def regained_then_asked(path: Path, **options: object) -> Any:
            if not seen:
                seen["regained"] = True
                _h_lost_and_regained(writers)
                if not during_end:
                    seen["answer"] = ask(runs, _h_live_run_id(service))
            return analyse(path, **options)

        monkeypatch.setattr(tempo_key_batch, "analyse_file", regained_then_asked)
        if during_end:
            original = OperationRunRepository.interrupt_segment

            def asked_meanwhile(self: OperationRunRepository, run_id: str, **kwargs: Any) -> bool:
                seen["answer"] = ask(runs, run_id)
                return original(self, run_id, **kwargs)

            monkeypatch.setattr(OperationRunRepository, "interrupt_segment", asked_meanwhile)
        first = service.submit_operation_run(
            _H_TEMPO, dict(UNMEASURED), transport="schedule", scheduled_by="overnight_measure"
        )
        run_id = str(first["run_id"])
        row = _h_row(writers.engine, run_id)
        view = overnight_measure_operations._view(service, run_id)
        seen["held_for_user"] = None if view is None else view.held_for_user
        _h_track_tonight(service, run_id)
        outcome = tick(service, now=_at(5, 2, 2))
    return seen, row, outcome


def _h_answer(document: Any) -> Any:
    return document.get("outcome") if isinstance(document, dict) else document


def test_a_users_pause_asked_in_the_segment_is_kept_by_the_interrupted_end(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The user's Pause (``operations.runs.pause`` from Activity; for a run of this process it
    is held in memory, ``_control``) is asked during the first read, after the lease came back.
    The operation stops after the track and its checkpoint is refused, so it raises and
    ``_finish`` is called ``failed``; ``user_pause`` is computed only for a ``paused`` end, so
    the row ends interrupted without the user's origin and the next look continues it."""

    service, seeded, _calls = library
    seen, row, outcome = _h_interrupted_with(
        service, seeded, monkeypatch, lambda runs, run_id: _h_answer(runs.pause(run_id))
    )
    print(f"\n[pause in the segment] {seen}; row {row}; look {outcome}")
    assert seen["answer"] in {"requested", "pause_requested"}
    assert row["pause_origin"] == "user" and seen["held_for_user"], row
    assert ("continue", "done") not in _h_steps(outcome), outcome


def test_a_users_cancel_asked_in_the_segment_is_not_continued_by_the_schedule(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same with the user's Cancel (``operations.runs.cancel`` on a live run: in memory,
    answered ``cancel_requested``): the row ends a continuable interruption and the next look
    continues the run the user cancelled."""

    service, seeded, _calls = library
    seen, row, outcome = _h_interrupted_with(
        service, seeded, monkeypatch, lambda runs, run_id: _h_answer(runs.cancel(run_id))
    )
    print(f"\n[cancel in the segment] {seen}; row {row}; look {outcome}")
    assert seen["answer"] in {"requested", "cancel_requested"}
    assert ("continue", "done") not in _h_steps(outcome), (row, outcome)


def test_a_live_pause_racing_the_interrupted_end_is_kept(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A window's Pause arrives while the interrupted end is being written (after ``user_pause``
    was read, before memory is updated). ``pause_live`` (``ui/operation_run_job.pause_for_close``
    asks it with the user's origin) still accepts it, the run being ``running`` in memory; then
    ``_end_interrupted`` writes no user origin and clears ``control`` and ``take_after_finish``.
    Activity's ``pause`` answers ``already_finished`` here instead, which is honest."""

    service, seeded, _calls = library
    seen, row, outcome = _h_interrupted_with(
        service,
        seeded,
        monkeypatch,
        lambda runs, run_id: runs.pause_live(run_id),
        during_end=True,
    )
    print(f"\n[pause racing the end] {seen}; row {row}; look {outcome}")
    if seen["answer"] is True:
        assert row["pause_origin"] == "user" and seen["held_for_user"], row
        assert ("continue", "done") not in _h_steps(outcome), outcome


# ---- 10. An error while writing the interrupted end -------------------------------------------
def test_an_error_in_the_interrupted_end_never_leaks_the_runs_lane(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before T1013g any failure of the end's write kept the end in memory and ended the run's
    activity. ``_end_interrupted`` catches only NotWriterError, so another error (here a
    persistent disk I/O error) escapes ``_finish`` from its ``except`` block: the activity is
    never ended (its lane stays taken) and the run stays ``running`` in memory."""

    service, seeded, _calls = library
    service.derived_writes_gate = lambda: True
    seen: dict[str, Any] = {}
    with _two_writers(service, seeded.app_paths.database_path, _H_OTHER) as writers:
        analyse = tempo_key_batch.analyse_file
        runs = service.operation_runs

        def regained_once(path: Path, **options: object) -> Any:
            if not seen:
                seen["regained"] = True
                _h_lost_and_regained(writers)
            return analyse(path, **options)

        def disk_error(self: OperationRunRepository, run_id: str, **kwargs: Any) -> bool:
            seen["attempts"] = int(seen.get("attempts", 0)) + 1
            raise OperationalError("UPDATE operation_runs", {}, Exception("disk I/O error"))

        monkeypatch.setattr(tempo_key_batch, "analyse_file", regained_once)
        monkeypatch.setattr(OperationRunRepository, "interrupt_segment", disk_error)
        before = runs._activity.activities_in_flight()
        try:
            service.invoke(_H_TEMPO, UNMEASURED)
        except Exception as error:
            seen["raised"] = type(error).__name__
        row = _h_row(writers.engine)
        state = runs._live(row["run_id"])
        seen["live_status"] = None if state is None else state.status
        seen["activity_id"] = None if state is None else state.activity_id
        in_flight = runs._activity.activities_in_flight()
    print(f"\n[error in the interrupted end] {seen}; row {row}; in flight {before} -> {in_flight}")
    assert in_flight == before, f"the run's activity was never ended: {seen}"


# ---- 11. A refused pre-permit end with the lease back by the time the end is written ----------
def test_a_refused_admission_is_not_tonights_finished_pass(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lease moves just before ``measure()`` takes its permit (``admit_writes`` refuses) and
    is back with this process when the run's end is written (here taken back explicitly; a
    write through the guard takes back a free lease by itself). The pre-permit end passes the
    holder check, so the run ends failed/refused, which the plan counts as tonight's pass."""

    service, seeded, calls = library
    _ready(service, monkeypatch)
    with _two_writers(service, seeded.app_paths.database_path, _H_OTHER) as writers:
        measure = tempo_key_batch.TempoKeyBatchOperations.measure

        def moved_then_back(self: Any, scope: Any, controls: Any) -> Any:
            assert writers.server.acquire() and writers.desktop.held
            try:
                return measure(self, scope, controls)
            finally:
                writers.server.release()
                assert writers.desktop.acquire()

        monkeypatch.setattr(tempo_key_batch.TempoKeyBatchOperations, "measure", moved_then_back)
        first = service.submit_operation_run(
            _H_TEMPO, dict(UNMEASURED), transport="schedule", scheduled_by="overnight_measure"
        )
        run_id = str(first["run_id"])
        row = _h_row(writers.engine, run_id)
        _h_track_tonight(service, run_id)
        outcome = tick(service, now=_at(5, 2, 2))
    print(f"\n[refused admission, lease back] row {row}; look {outcome}; calls {len(calls)}")
    assert outcome["status"] != "done_tonight", (row, outcome)


# ---- Claude T1013i ------------------------------------------------------------------------------
def _i_submit(service: AutomationService) -> str:
    document = service.submit_operation_run(
        _H_TEMPO, dict(UNMEASURED), transport="schedule", scheduled_by="overnight_measure"
    )
    return str(document["run_id"])


def _i_kept_end(
    service: AutomationService, writers: Any, monkeypatch: pytest.MonkeyPatch, ask: Any = None
) -> str:
    """A segment whose end the lease refused: the server takes the lease during the first read
    (the desktop's cached flag has not noticed), so the end is kept here."""

    analyse = tempo_key_batch.analyse_file
    seen: dict[str, bool] = {}

    def taken_over(path: Path, **options: object) -> object:
        if not seen:
            seen["taken"] = True
            assert writers.server.acquire() and writers.desktop.held
            if ask is not None:
                ask(service.operation_runs, _h_live_run_id(service))
        return analyse(path, **options)

    monkeypatch.setattr(tempo_key_batch, "analyse_file", taken_over)
    run_id = _i_submit(service)
    live = service.operation_runs._live(run_id)
    assert live is not None and live.end_pending
    return run_id


def test_a_continue_of_a_kept_end_says_its_end_is_being_saved(library, monkeypatch) -> None:
    service, seeded, _calls = library
    _ready(service, monkeypatch)
    with _two_writers(service, seeded.app_paths.database_path, _H_OTHER) as writers:
        run_id = _i_kept_end(service, writers, monkeypatch)
        with pytest.raises(ValueError, match="being saved") as refused:
            service.operation_runs.resume(run_id)
        assert "submit the operation again" not in str(refused.value)


@pytest.mark.parametrize("refusal", ["recovering", "taken_unnoticed"])
def test_a_kept_end_refused_again_is_retried_every_few_seconds(
    library, monkeypatch, refusal
) -> None:
    from beatneat.automation.runs import OperationRunManager

    service, seeded, _calls = library
    _ready(service, monkeypatch)
    with _two_writers(service, seeded.app_paths.database_path, _H_OTHER) as writers:
        recovering = threading.Event()
        if refusal == "recovering":

            def on_acquired(at_start: bool) -> None:
                if not at_start:
                    recovering.set()

            def admit() -> None:
                if recovering.is_set():
                    raise WriterRecoveringError("writer_recovering: fixture recovery")

            writers.desktop.on_acquired = on_acquired
            writers.desktop.admit = admit
        analyse = tempo_key_batch.analyse_file
        seen: dict[str, bool] = {}

        def lease_moves(path: Path, **options: object) -> object:
            if not seen:
                seen["moved"] = True
                if refusal == "recovering":
                    _h_lost_and_regained(writers)
                else:
                    assert writers.server.acquire() and writers.desktop.held
            return analyse(path, **options)

        monkeypatch.setattr(tempo_key_batch, "analyse_file", lease_moves)
        attempts: list[float] = []
        write_kept = OperationRunManager._write_kept_end

        def counted(self: OperationRunManager, state: Any, **options: Any) -> bool:
            attempts.append(time.monotonic())
            return bool(write_kept(self, state, **options))

        monkeypatch.setattr(OperationRunManager, "_write_kept_end", counted)
        try:
            run_id = _i_submit(service)
            attempts.clear()
            time.sleep(3.0)
            # Not twice a second: none while the writer is still recovering (nothing would be
            # admitted), and every few seconds while a write is refused.
            assert len(attempts) <= (0 if refusal == "recovering" else 2), attempts
            if refusal == "recovering":
                # Its recovery over, the end is written within about a second.
                recovering.clear()
                deadline = time.monotonic() + 1.5
                while service.operation_runs._live(run_id) is not None:
                    assert time.monotonic() < deadline, "the kept end was not written"
                    time.sleep(0.05)
                assert _h_row(writers.engine, run_id)["status"] == "interrupted"
        finally:
            recovering.clear()


@pytest.mark.parametrize("ask", ["none", "cancel", "pause"])
def test_closing_writes_a_kept_end_while_this_process_holds_the_lease(
    library, monkeypatch, ask
) -> None:
    service, seeded, _calls = library
    _ready(service, monkeypatch)
    runs = service.operation_runs
    asked = {
        "none": None,
        "cancel": lambda manager, run_id: manager.cancel(run_id),
        "pause": lambda manager, run_id: manager.pause(run_id),
    }[ask]
    with _two_writers(service, seeded.app_paths.database_path, _H_OTHER) as writers:
        run_id = _i_kept_end(service, writers, monkeypatch, asked)
        # The flusher's next pass is far off: only the close can write the end now.
        runs._flush_seconds = 3600.0
        time.sleep(0.6)
        writers.server.release()
        assert writers.desktop.acquire()
        started = time.monotonic()
        runs.stop(timeout=5)
        assert time.monotonic() - started < 5
        row = _h_row(writers.engine, run_id)
    expected = {
        "none": ("interrupted", "writer_lease_lost", None),
        "cancel": ("cancelled", "cancelled", None),
        "pause": ("interrupted", "writer_lease_lost", "user"),
    }[ask]
    assert (row["status"], row["stop_reason"], row["pause_origin"]) == expected, row
