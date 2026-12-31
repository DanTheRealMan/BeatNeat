"""A tempo and key run freezes eligible tracks and returns read-only evidence."""

import os
import socket
import sys
from contextlib import closing
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from threading import Event

import pytest
from mutagen.id3 import ID3, TBPM, TKEY
from sqlalchemy import select

from beatneat.application.measurement_revision import MeasurementRevision
from beatneat.application.source_revision import source_revision
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import tempo_key_batch
from beatneat.automation.audio_leveling_operations import LevelingScope
from beatneat.automation.service import AutomationService
from beatneat.automation.tempo_key_batch import (
    BATCH_MEASURE,
    TempoKeyBatchOperations,
    TempoKeyScope,
)
from beatneat.automation.tempo_key_batch_write import TempoKeyBatchWrite
from beatneat.automation.tempo_key_operations import TempoKeyOperations
from beatneat.db.models import InventoryRecordModel
from beatneat.db.operation_run_repository import OperationRunRepository, utc_now
from beatneat.db.track_measurements import TEMPO_KEY, MeasurementOutcome, TrackMeasurements


@pytest.mark.parametrize("scope_type", [TempoKeyScope, LevelingScope])
def test_large_exact_selections_fit_the_shared_audio_tool_scope(scope_type, tmp_path: Path) -> None:
    tracks = [tmp_path / f"Track-{number:05d}.mp3" for number in range(10_000)]
    assert scope_type(paths=tracks).paths == tracks


@pytest.mark.usefixtures("temporary_worker_limit")
def test_one_batch_preview_binds_the_measured_tags_and_exact_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-tag-write")
    first = _candidate(seeded.source_path, "01 Synthetic.mp3")
    second = _candidate(seeded.source_path, "02 Synthetic.mp3")
    originals = {path: path.read_bytes() for path in (first, second)}
    calls = _estimate_patches(monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[first.parent])
        service.update_settings({"worker_processes": 1})
        paths = [str(first), str(second)]
        measured = service.invoke("library.tempo_key.batch.measure", {"scope": {"paths": paths}})
        with pytest.raises(ValueError, match="only once"):
            service.invoke(
                "library.tempo_key.batch.preview",
                {"run_id": measured["run_id"], "paths": [paths[0], paths[0]]},
            )
        preview = service.invoke(
            "library.tempo_key.batch.preview", {"run_id": measured["run_id"], "paths": paths}
        )
        assert len(calls) == 2
        assert preview["ready_count"] == 2
        assert [item["path"] for item in preview["items"]] == paths
        assert all(path.read_bytes() == original for path, original in originals.items())
        changed = bytearray(originals[second])
        changed[-1] ^= 1
        second.write_bytes(changed)

        execute = {"confirmation_id": preview["confirmation_id"]}
        run = service.invoke("library.tempo_key.batch.execute", execute)
        assert run["status"] == "completed", run
        result = run["result"]
        assert result["written_count"] == 1
        assert result["left_out_count"] == 1
        written, held = result["items"]
        assert written["path"] == str(first) and written["status"] == "written"
        assert held["path"] == str(second) and held["status"] == "blocked"
        assert second.read_bytes() == changed
        assert ID3(first)["TBPM"].text == ["123"]
        with pytest.raises(ValueError, match="already used"):
            service.invoke("library.tempo_key.batch.execute", execute)
        service.invoke("review.undo", {"operation_id": written["operation_id"]})
        assert first.read_bytes() == originals[first]


@pytest.mark.usefixtures("temporary_worker_limit")
def test_batch_continue_keeps_committed_receipts_and_applies_only_the_remaining_tracks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-bpm-continue")
    first = _candidate(seeded.source_path, "01 Synthetic.mp3")
    second = _candidate(seeded.source_path, "02 Synthetic.mp3")
    _estimate_patches(monkeypatch)
    original_apply = TempoKeyOperations._execute_claimed_track
    started, release = Event(), Event()
    applied: list[Path] = []

    def apply_one(operations, path, payload):
        result = original_apply(operations, path, payload)
        applied.append(path)
        if path == first:
            started.set()
            assert release.wait(15)
        return result

    monkeypatch.setattr(TempoKeyOperations, "_execute_claimed_track", apply_one)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[first.parent])
        service.update_settings({"worker_processes": 1})
        paths = [str(first), str(second)]
        measured = service.invoke("library.tempo_key.batch.measure", {"scope": {"paths": paths}})
        preview = service.invoke(
            "library.tempo_key.batch.preview", {"run_id": measured["run_id"], "paths": paths}
        )
        service.operation_runs.background = True
        run = service.invoke(
            "library.tempo_key.batch.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        run_id = run["run_id"]
        try:
            assert started.wait(15)
            service.stop_operation_run(run_id)
        finally:
            release.set()
        paused = service.get_operation_run(run_id, wait_seconds=20)
        assert paused["status"] == "paused", paused
        assert paused["result"]["written_count"] == 1
        with pytest.raises(ValueError, match="original BPM and key confirmation"):
            service.resume_operation_run(run_id, arguments={"confirmation_id": "0" * 64})

        service.resume_operation_run(run_id)
        completed = service.get_operation_run(run_id, wait_seconds=20)
        assert completed["status"] == "completed", completed
        assert completed["result"]["written_count"] == 2
        assert completed["result"]["items"][0] == paused["result"]["items"][0]
        assert applied == [first, second]


@dataclass
class _Controls:
    run_id: str
    arguments: dict[str, object]
    resumed_from: str | None = None
    stop_after: int | None = None
    segment: int = 1
    done: int = 0
    positions: list[tuple[int, int]] = field(default_factory=list)

    def should_stop(self) -> bool:
        return self.stop_after is not None and self.done >= self.stop_after

    def position_progress(self, done: int, total: int, current: str = "") -> None:
        self.done = done
        self.positions.append((done, total))


@pytest.mark.usefixtures("temporary_worker_limit")
def test_an_interrupted_batch_hands_its_confirmation_to_the_run_that_continues_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-interrupted")
    paths = [
        _candidate(seeded.source_path, name) for name in ("01 Synthetic.mp3", "02 Synthetic.mp3")
    ]
    _estimate_patches(monkeypatch)

    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[paths[0].parent])
        service.update_settings({"worker_processes": 1})
        chosen = [str(path) for path in paths]
        measured = service.invoke("library.tempo_key.batch.measure", {"scope": {"paths": chosen}})
        confirmation = service.invoke(
            "library.tempo_key.batch.preview", {"run_id": measured["run_id"], "paths": chosen}
        )["confirmation_id"]
        batch = TempoKeyBatchWrite(service)
        first, second = "1" * 32, "2" * 32
        stopped = batch.execute(confirmation, _Controls(first, {}, stop_after=1))
        assert stopped["written_count"] == 1
        with pytest.raises(ValueError, match="already used"):
            batch.execute(confirmation, _Controls("3" * 32, {}))
        finished = batch.execute(confirmation, _Controls(second, {}, resumed_from=first))
        assert finished["written_count"] == 2
        assert finished["items"][0] == stopped["items"][0]  # not written a second time
        assert all(ID3(path)["TBPM"].text == ["123"] for path in paths)


@pytest.mark.usefixtures("temporary_worker_limit")
def test_a_song_undone_while_the_write_waited_is_not_reported_as_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-undone")
    paths = [
        _candidate(seeded.source_path, name) for name in ("01 Synthetic.mp3", "02 Synthetic.mp3")
    ]
    original = paths[0].read_bytes()
    _estimate_patches(monkeypatch)

    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[paths[0].parent])
        service.update_settings({"worker_processes": 1})
        chosen = [str(path) for path in paths]
        measured = service.invoke("library.tempo_key.batch.measure", {"scope": {"paths": chosen}})
        confirmation = service.invoke(
            "library.tempo_key.batch.preview", {"run_id": measured["run_id"], "paths": chosen}
        )["confirmation_id"]
        batch = TempoKeyBatchWrite(service)
        stopped = batch.execute(confirmation, _Controls("1" * 32, {}, stop_after=1))
        service.invoke("review.undo", {"operation_id": stopped["items"][0]["operation_id"]})
        finished = batch.execute(confirmation, _Controls("1" * 32, {}, segment=2))
        assert (finished["written_count"], finished["left_out_count"]) == (1, 1)
        assert finished["items"][0]["status"] == "blocked"
        assert "was undone" in finished["items"][0]["message"]
        assert paths[0].read_bytes() == original
        assert ID3(paths[1])["TBPM"].text == ["123"]


def _record_run(
    service: AutomationService,
    controls: _Controls,
    *,
    operation: str = BATCH_MEASURE,
    owner_pid: int | None = None,
) -> None:
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=controls.run_id,
            operation=operation,
            lane=None,
            status="running",
            transport="test",
            arguments=controls.arguments,
            items=[],
            owner=None if owner_pid is None else f"{socket.gethostname()}:{owner_pid}:fixture",
            owner_process_id=owner_pid,
            progress={"resumed_from": controls.resumed_from},
        )


def _candidate(source: Path, name: str, *, with_tags: bool = False) -> Path:
    path = source.with_name(name)
    path.write_bytes(source.read_bytes())
    if with_tags:
        tags = ID3(path)
        tags.add(TBPM(encoding=3, text=["90"]))
        tags.add(TKEY(encoding=3, text=["Am"]))
        tags.save(path, v2_version=4)
    return path


def _estimate_patches(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    calls: list[Path] = []

    def analyse(path: Path, **_options: object) -> TempoKeyMeasurement:
        calls.append(path)
        return TempoKeyMeasurement(
            "measured", 123.4, "F# minor", 45.0, (sha256(b"fixture PCM").hexdigest(),)
        )

    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _value: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "analyse_file", analyse)
    return calls


@pytest.mark.usefixtures("temporary_worker_limit")
def test_batch_measures_protected_tags_and_skips_unsupported_formats(tmp_path, monkeypatch) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-batch")
    first = _candidate(seeded.source_path, "01-empty.MP3")
    second = _candidate(seeded.source_path, "02-keep.mp3", with_tags=True)
    third = _candidate(seeded.source_path, "03-unsupported.aiff")
    originals = {path: path.read_bytes() for path in (first, second, third)}
    calls = _estimate_patches(monkeypatch)

    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[first.parent])
        service.update_settings({"worker_processes": 1})
        batch = TempoKeyBatchOperations(service)
        scope = TempoKeyScope(paths=[first, second, third])
        assert batch.plan(scope) == {
            "total": 3,
            "potential_count": 2,
            "out_of_reach_count": 0,
            "gone_count": 0,
        }
        controls = _Controls("1" * 32, batch.arguments_for_measurement(scope))
        _record_run(service, controls)
        assert batch.measure(scope, controls) == {
            "total": 3,
            "potential_count": 2,
            "out_of_reach_count": 0,
            "gone_count": 0,
            "completed_count": 2,
            "measured": 2,
            "suggestion_count": 1,
            "unreadable_count": 0,
            "stopped": False,
        }
        assert controls.positions[0] == (1, 3)
        assert controls.positions[-1] == (3, 3)
        assert calls == [first, second]
        page = batch.results(controls.run_id, offset=0, limit=1)
        assert page["total"] == 2
        (item,) = page["items"]
        assert item["path"] == str(first)
        assert item["tag_comparison"]["proposed"] == {"bpm": 123, "initial_key": "F#m"}
        comparison = item["tag_comparison"]
        assert "source_identity" not in comparison
        proof = MeasurementRevision.from_document(comparison["measurement_revision"])
        assert proof.revision == source_revision(first)
        assert proof.pcm_sha256 == (sha256(b"fixture PCM").hexdigest(),)
        page = batch.results(controls.run_id, offset=1, limit=1)
        (protected,) = page["items"]
        assert protected["path"] == str(second) and protected["status"] == "measured"
        assert protected["tag_comparison"]["proposed"] == {}
        assert {path: path.read_bytes() for path in originals} == originals


@pytest.mark.usefixtures("temporary_worker_limit")
def test_an_earlier_result_whose_tag_already_fits_is_no_suggestion(tmp_path, monkeypatch) -> None:
    """Results from before 0.9.1 hold half or twice a tempo: count, page and preview agree."""

    from mutagen.id3 import ID3, TBPM

    seeded = seed_synthetic_uat(tmp_path / "beatneat-uat-tempo-earlier")
    found = {"01-fits.mp3": (60.0, "120"), "02-half.mp3": (60.0, None), "03-tie.mp3": (166.9, None)}
    songs = []
    for name, (_bpm, tag) in found.items():
        path = _candidate(seeded.source_path, name)
        if tag is not None:
            tags = ID3(path)
            tags.add(TBPM(encoding=3, text=[tag]))
            tags.save(path, v2_version=4)
        songs.append(path)
    _estimate_patches(monkeypatch)
    monkeypatch.setattr(
        tempo_key_batch,
        "analyse_file",
        lambda path, **_options: TempoKeyMeasurement(
            "measured", found[path.name][0], None, 45.0, (sha256(b"fixture PCM").hexdigest(),)
        ),
    )
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[songs[0].parent])
        service.update_settings({"worker_processes": 1, "field_policy_bpm": "propose"})
        batch = TempoKeyBatchOperations(service)
        scope = TempoKeyScope(paths=songs)
        controls = _Controls("5" * 32, batch.arguments_for_measurement(scope))
        _record_run(service, controls)
        assert batch.measure(scope, controls)["suggestion_count"] == 2
        page = batch.results(controls.run_id, suggestions_only=True)
        assert page["total"] == 2
        assert [(item["bpm"], item["tag_comparison"]["proposed"]) for item in page["items"]] == [
            (120.0, {"bpm": 120}),
            (83.5, {"bpm": 84}),
        ]
        fits = batch.results(controls.run_id)["items"][0]
        assert fits["bpm"] == 120.0 and fits["tag_comparison"]["proposed"] == {}


def test_excluded_policies_need_no_media_probes(tmp_path, monkeypatch) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-batch")

    def unexpected_probe(*_args: object, **_options: object) -> None:
        pytest.fail("A policy-held scope must not inspect media or look for FFmpeg.")

    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", unexpected_probe)
    monkeypatch.setattr(tempo_key_batch, "read_musical_tags", unexpected_probe)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {"field_policy_bpm": "never_change", "field_policy_initial_key": "strong_evidence_only"}
        )
        batch = TempoKeyBatchOperations(service)
        scope = TempoKeyScope(library=True)
        assert batch.plan(scope) == {
            "total": 1,
            "potential_count": 0,
            "out_of_reach_count": 0,
            "gone_count": 0,
        }
        controls = _Controls("2" * 32, batch.arguments_for_measurement(scope))
        _record_run(service, controls)
        assert batch.measure(scope, controls)["suggestion_count"] == 0
        assert controls.positions[-1] == (1, 1)


@pytest.mark.parametrize("state", ["paused", "interrupted", "dead_owner"])
@pytest.mark.usefixtures("temporary_worker_limit")
def test_continue_keeps_the_counted_scope_and_measurement_checkpoint(
    tmp_path, monkeypatch, state: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-batch")
    first = _candidate(seeded.source_path, "01-first.mp3")
    second = _candidate(seeded.source_path, "02-next.mp3")
    calls = _estimate_patches(monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[first.parent])
        service.update_settings({"worker_processes": 1})
        batch = TempoKeyBatchOperations(service)
        scope = TempoKeyScope(folder=first.parent)
        controls = _Controls("3" * 32, batch.arguments_for_measurement(scope), stop_after=1)
        _record_run(service, controls, owner_pid=os.getpid() + 1 if state == "dead_owner" else None)
        paused = batch.measure(scope, controls)
        assert paused["stopped"] is True
        assert paused["completed_count"] == 1
        assert calls == [first]

        added = _candidate(seeded.source_path, "00-new.mp3")
        second.write_bytes(second.read_bytes() + b"new source bytes")
        service.scan(roots=[first.parent])
        service.update_settings({"field_policy_initial_key": "never_change"})
        if state == "interrupted":
            with service.session_factory.begin() as session:
                stamp = utc_now()
                OperationRunRepository(session.connection()).update(
                    controls.run_id,
                    now=stamp,
                    status="interrupted",
                    finished_at=stamp,
                    stop_reason="process_ended",
                )
        if state == "dead_owner":
            monkeypatch.setattr(service.operation_runs, "_process_exists", lambda _pid: True)
            with pytest.raises(ValueError, match="Only a paused or interrupted run"):
                service.resume_operation_run(controls.run_id)
            monkeypatch.setattr(service.operation_runs, "_process_exists", lambda _pid: False)
            assert service.get_operation_run(controls.run_id)["status"] == "interrupted"
            with service.session_factory() as session:
                record = OperationRunRepository(session.connection()).get(controls.run_id)
                assert record is not None and record.status == "running"
        if state != "paused":
            run = service.resume_operation_run(controls.run_id)
            assert run["status"] == "completed", run
            assert run["progress"]["percent"] == 100.0
            continued_id = run["run_id"]
            assert continued_id != controls.run_id
            complete = run["result"]
            with service.session_factory() as session:
                record = OperationRunRepository(session.connection()).get(controls.run_id)
                assert record is not None and record.status == "interrupted"
        else:
            continuation = _Controls(controls.run_id, controls.arguments, segment=2)
            complete = TempoKeyBatchOperations(service).measure(scope, continuation)
            continued_id = continuation.run_id
            assert continuation.positions[0] == (1, 3)
            assert continuation.positions[-1] == (3, 3)
        assert complete["stopped"] is False
        assert complete["total"] == complete["completed_count"] == 3
        assert calls == [first, seeded.source_path]
        by_path = {item["path"]: item for item in batch.results(continued_id)["items"]}
        assert str(added) not in by_path
        assert by_path[str(second)]["status"] == "source_changed"
        assert by_path[str(seeded.source_path)]["tag_comparison"]["proposed"] == {
            "bpm": 123,
            "initial_key": "F#m",
        }
        assert by_path[str(first)]["tag_comparison"]["proposed"]["bpm"] == 123


@pytest.mark.parametrize("interrupted", [False, True], ids=["paused", "interrupted"])
@pytest.mark.usefixtures("temporary_worker_limit")
def test_the_retained_total_keeps_saved_tracks_when_a_run_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interrupted: bool
) -> None:
    """Complete abstention now keeps earlier estimates as unconfirmed, across Continue."""
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-vote-loss")
    first = _candidate(seeded.source_path, "01-first.mp3")
    second = _candidate(seeded.source_path, "02-second.mp3")
    digests = tuple(sha256(window).hexdigest() for window in (b"opening", b"middle", b"later"))

    def decode(_path: Path, **_options: object) -> TempoKeyMeasurement:
        return TempoKeyMeasurement(
            "insufficient_signal", analysed_seconds=90.0, pcm_sha256=digests, windows_read=3
        )

    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _value: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "analyse_file", decode)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[first.parent])
        service.update_settings({"worker_processes": 1})
        with service.session_factory.begin() as session:
            tracks = session.scalars(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.path.in_((str(first), str(second)))
                )
            ).all()
            assert len(tracks) == 2
            TrackMeasurements(session).save(
                TEMPO_KEY,
                [
                    MeasurementOutcome(
                        track.id, track.size_bytes, track.modified_time_ns, "measured", 120, "Am"
                    )
                    for track in tracks
                ],
                run_id=None,
            )
        batch = TempoKeyBatchOperations(service)
        scope = TempoKeyScope(paths=[first, second])
        controls = _Controls("8" * 32, batch.arguments_for_measurement(scope), stop_after=1)
        _record_run(service, controls)
        paused = batch.measure(scope, controls)
        assert paused["stopped"] is True
        assert paused["retained_count"] == 1

        if interrupted:
            with service.session_factory.begin() as session:
                stamp = utc_now()
                OperationRunRepository(session.connection()).update(
                    controls.run_id,
                    now=stamp,
                    status="interrupted",
                    finished_at=stamp,
                    stop_reason="process_ended",
                )
            resumed = service.resume_operation_run(controls.run_id)
            assert resumed["status"] == "completed"
            run_id = resumed["run_id"]
            assert run_id != controls.run_id
            complete = resumed["result"]
        else:
            run_id = controls.run_id
            complete = batch.measure(scope, _Controls(run_id, controls.arguments))
        assert complete["retained_count"] == 2
        assert complete["completed_count"] == 2
        items = batch.results(run_id)["items"]
        assert [item["retained_bpm"] for item in items] == [120.0, 120.0]
        assert all(item["retained_initial_key"] == "Am" for item in items)
        assert all(not item["tag_comparison"]["proposed"] for item in items)


@pytest.mark.usefixtures("temporary_worker_limit")
def test_replaced_source_during_decode_never_retains_a_suggestion(tmp_path, monkeypatch) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-batch")

    def analyse(path: Path, **_options: object) -> TempoKeyMeasurement:
        path.write_bytes(path.read_bytes() + b"concurrent synthetic change")
        return TempoKeyMeasurement("measured", 125.0, "A minor", 15.0)

    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _value: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "analyse_file", analyse)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"worker_processes": 1})
        batch = TempoKeyBatchOperations(service)
        scope = TempoKeyScope(paths=[seeded.source_path])
        controls = _Controls("5" * 32, batch.arguments_for_measurement(scope))
        _record_run(service, controls)
        assert batch.measure(scope, controls)["suggestion_count"] == 0
        (item,) = batch.results(controls.run_id)["items"]
        assert item["status"] == "source_changed"
        assert item["tag_comparison"] is None


def test_forged_continuation_cannot_load_another_runs_checkpoints(tmp_path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-batch")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        batch = TempoKeyBatchOperations(service)
        scope = TempoKeyScope(paths=[seeded.source_path])
        arguments = batch.arguments_for_measurement(scope)
        original = _Controls("6" * 32, arguments)
        _record_run(service, original, operation="library.process")
        forged = _Controls("7" * 32, arguments, resumed_from=original.run_id)
        _record_run(service, forged)
        with pytest.raises(ValueError, match="original tempo and key run and settings"):
            batch.measure(scope, forged)


def test_batch_without_optional_analysis_stops_before_media_probes(tmp_path, monkeypatch) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-batch")

    def unexpected_probe(*_args: object, **_options: object) -> None:
        pytest.fail("Missing NumPy must stop the run before it probes media or FFmpeg.")

    monkeypatch.setitem(sys.modules, "numpy", None)
    monkeypatch.setattr(tempo_key_batch, "read_musical_tags", unexpected_probe)
    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", unexpected_probe)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        batch = TempoKeyBatchOperations(service)
        scope = TempoKeyScope(library=True)
        controls = _Controls("6" * 32, batch.arguments_for_measurement(scope))
        _record_run(service, controls)
        with pytest.raises(ValueError, match="Add or remove add-ons in Settings"):
            batch.measure(scope, controls)
