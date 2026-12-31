"""A Library selection is not a page. Keep the operation and transport in step."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.automation import api
from beatneat.automation.fingerprint_runs import MissingFingerprints
from beatneat.config import UserSettings

RUNS = (
    api.FingerprintMissingRequest,
    api.AudioQualityMissingRequest,
    api.DecodeVerifyAuditRequest,
    api.CoverFactsReadRequest,
    api.CoverFactsStartRequest,
    api.IntegrityRecheckRequest,
    api.ContentMismatchAuditRequest,
    api.ApprovalDivergenceAuditRequest,
    api.ApprovedContradictionsAuditRequest,
    api.ApprovedPlaceholdersAuditRequest,
    api.SpellingSplitsAuditRequest,
    api.DeepResearchDeferredRequest,
    api.ReleaseIdAuditRequest,
    api.CreditsAuditRequest,
    api.CommentFramesAuditRequest,
    api.ContentClassesAuditRequest,
    api.ContentClassesGroupingsRequest,
    api.StaleFramesAuditRequest,
    api.TrackTotalsAuditRequest,
    api.TitleRepeatsAuditRequest,
    api.DuplicateCopiesAuditRequest,
)


@pytest.mark.parametrize("request_type", RUNS)
def test_complete_selection_has_no_max_items(request_type):
    fields = request_type.model_json_schema()["properties"]
    assert "maxItems" not in str(fields["paths"])
    with pytest.raises(ValueError):
        request_type(paths=[])


def test_deferred_fingerprints_do_not_discard_the_last_selection(monkeypatch):
    run = MissingFingerprints(SimpleNamespace(_settings=UserSettings))
    paths = [Path("first.mp3")] * 200_000 + [Path("last.mp3")]
    monkeypatch.setattr(run, "_deferred_stale_paths", lambda cancel: paths)

    def select(**options):
        return [str(options["paths"][-1])], 0, 0, 0, 0

    monkeypatch.setattr(run, "_select", select)
    assert run.run(deferred_stale=True, count_only=True)["sample"] == ["last.mp3"]


def test_the_next_research_step_keeps_every_refreshed_song():
    from beatneat.automation.fingerprint_runs import _completion_step

    paths = [f"Song {n}.mp3" for n in range(1001)]
    assert _completion_step(paths)["arguments"]["paths"] == paths


@pytest.mark.parametrize(
    "model,field",
    [
        (api.RepairFilesPreviewRequest, "paths"),
        (api.RepairFilesExecuteRequest, "accept_possible_loss"),
        (api.RepairFilesUndoRequest, "operation_ids"),
        (api.AudioTrimExecuteRequest, "requests"),
    ],
)
def test_repair_and_trim_take_the_whole_choice(model, field):
    assert "maxItems" not in str(model.model_json_schema()["properties"][field])


def test_repair_and_trim_check_the_complete_selection_before_work(tmp_path):
    from beatneat.automation.audio_repair_operations import AudioRepairOperations
    from beatneat.automation.audio_trim_operations import AudioTrimOperations
    from beatneat.automation.repair_files import RepairFiles

    class ReachedLookup(Exception):
        pass

    def check(files, *, maximum):
        assert len(files) == 257 and maximum is None
        raise ReachedLookup

    service = SimpleNamespace(_inventory_records=check, _library_records=check)
    service._audio_repairs = lambda: AudioRepairOperations(service)
    files = [tmp_path / f"song{n}.mp3" for n in range(257)]
    with pytest.raises(ReachedLookup):
        RepairFiles(service).preview(files)
    requests = [
        dict(
            path=str(path),
            size_bytes=1,
            modified_time_ns=1,
            sample_rate=44100,
            total_samples=44100,
            keep_from=1,
            keep_to=44100,
            start_reason="silence",
            end_reason=None,
        )
        for path in files
    ]
    with pytest.raises(ReachedLookup):
        AudioTrimOperations(service).preview(requests)


def test_trim_undo_counts_every_song_and_skips_older_events_of_the_same_song():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from beatneat.automation.audio_repair_operations import AudioRepairOperations
    from beatneat.ui.audio_trim_work import trims_now

    run = "a" * 32
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE audio_repair_events (sequence INTEGER PRIMARY KEY, repair_id, "
            "event_index, event_type, run_id, source_path, payload_document, occurred_at)"
        )
        conn.exec_driver_sql(
            "CREATE INDEX repair_events ON audio_repair_events(repair_id, event_index)"
        )
        conn.exec_driver_sql(
            "INSERT INTO audio_repair_events VALUES (NULL,?,?,?,?,?,'{}','2025-01-01')",
            [(f"{i:032x}", 1, "STARTED", run, f"t{i}") for i in range(1001)]
            + [(f"{i:032x}", 2, "REPAIRED", run, f"t{i}") for i in range(1001)]
            + [("f" * 32, 1, "STARTED", "b" * 32, "other")],
        )
    service = SimpleNamespace(session_factory=sessionmaker(engine))
    service.lossless_repairs_journal = AudioRepairOperations(service).journal
    now = trims_now(service, [run])
    assert now["repaired"] == len(now["paths"]) == 1001
    assert now["open"] == 0
    engine.dispose()


def test_integrity_processes_a_selection_beyond_one_page(monkeypatch):
    from beatneat.application import audio_integrity as integrity

    check = integrity.AudioIntegrityAuditService(None)
    records = [SimpleNamespace(id=i, path=Path(f"{i}.mp3")) for i in range(10001)]
    cancellation = SimpleNamespace(is_cancelled=lambda: False)
    monkeypatch.setattr(
        integrity,
        "inspect_audio_integrity",
        lambda record, **kwargs: SimpleNamespace(findings=(), id=record.id),
    )
    monkeypatch.setattr(check, "persist", lambda *_: True)
    results = check.audit(records, cancellation)
    assert len(results.results) == 10001 and results.results[-1].id == 10000
    with pytest.raises(ValueError, match="distinct"):
        check.audit([*records, records[0]], cancellation)
