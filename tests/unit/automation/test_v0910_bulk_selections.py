"""Whole plans must survive both input validation and replay of the exact preview."""

import pytest

from beatneat.application.cohort_service import AlbumCohortScope
from beatneat.automation import api
from beatneat.automation.batched_operations import bound_batches
from beatneat.automation.service import _genre_choices
from beatneat.db.artist_alphabet import _key_sets
from beatneat.db.library_processing_checkpoint_repository import _validated_paths
from beatneat.domain.cohort import CohortTrack, infer_album_cohorts


@pytest.mark.parametrize(
    "request_type",
    [
        api.LibraryProcessRequest,
        api.DuplicateVerifyPathsRequest,
        api.FullAutoBatchesPreviewRequest,
        api.DuplicateCopiesBatchesPreviewRequest,
        api.DuplicateCopiesBatchesRequest,
        api.FullAutoBatchesRequest,
        api.GenreLossAuditRequest,
        api.GenreRepairPlanRequest,
        api.GenreRepairPreviewRequest,
        api.GenresReadRequest,
        api.IdentificationRepairPreviewRequest,
        api.IdentificationRepairRequest,
        api.FolderArtAuditRequest,
        api.AiEvidenceRunRequest,
        api.FullAutoPlanRequest,
        api.FullAutoPreviewRequest,
        api.FullAutoRequest,
        api.ApprovalBatchPreview,
        api.ApprovalBatchRecord,
        api.ApproveAsIsRequest,
        api.ReviewRejectBatchRequest,
        api.SelectedFilesRequest,
        api.DeepResearchRequest,
        api.DecodeVerifyCheckRequest,
        api.AudioQualityAnalyzeRequest,
        api.TempoKeyBatchPreviewRequest,
        api.MoodBatchPreviewRequest,
        api.TagBatchUndoRequest,
    ],
)
def test_no_total_bound_on_a_plan(request_type):
    fields = request_type.model_json_schema()["properties"]
    for key in (
        "paths",
        "batches",
        "artwork_choices",
        "genre_choices",
        "operation_ids",
        "selections",
    ):
        if key in fields:
            assert "maxItems" not in str(fields[key])
            assert "maxProperties" not in str(fields[key])


def test_batch_replay_keeps_its_tail(tmp_path):
    entry = {"paths": [str(tmp_path / "one.mp3")], "confirmation_id": "bound"}
    entries = [entry] * 10_000 + [dict(entry, confirmation_id="last")]
    assert bound_batches(entries)[-1].confirmation_id == "last"
    with pytest.raises(ValueError, match="confirmation_id"):
        bound_batches([*entries, {"paths": ["bad.mp3"]}])


def test_large_cohort_keeps_members_and_ids(tmp_path):
    assert len(AlbumCohortScope(tuple(range(1, 1501))).inventory_record_ids) == 1500
    tracks = tuple(
        CohortTrack(
            tmp_path / f"{i}.mp3", None, "Collection", None, None, None, None, None, None, None
        )
        for i in range(10_001)
    )
    assert len(infer_album_cohorts(tracks)[0].members) == len(tracks)


def test_genre_choices_validate_the_tail():
    choices = {str(i): ["Folk"] for i in range(100_001)}
    assert _genre_choices(choices) == choices
    with pytest.raises(ValueError):
        _genre_choices({**choices, "100001": []})


def test_alphabet_keeps_the_last_artist():
    rows = {str(i): ["one"] for i in range(200_001)}
    assert len(_key_sets(rows)) == len(rows)


def test_checkpoint_keeps_the_last_path(tmp_path):
    paths = tuple(tmp_path / f"{i}.mp3" for i in range(100_001))
    assert _validated_paths(paths) == paths


def test_intake_works_on_sqlite_with_a_small_variable_budget():
    import sqlite3

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from beatneat.db.intake_repository import IntakeRepository

    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        db = connection.connection.driver_connection
        db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
        connection.exec_driver_sql(
            "CREATE TABLE intake_entries (normalized_path, size_bytes, "
            "modified_time_ns, verdict, library_path)"
        )
        connection.exec_driver_sql("INSERT INTO intake_entries VALUES ('1001', 10, 20, NULL, NULL)")
        with Session(connection) as session:
            assert set(IntakeRepository(session).entries([str(i) for i in range(1002)])) == {"1001"}
    engine.dispose()


def test_auto_choice_bindings_cover_the_last_song(tmp_path):
    from beatneat.automation.service import _normalized_full_auto_artwork_choices

    paths = [tmp_path / f"Song {n}.mp3" for n in range(1001)]
    choices = {str(path): {"keep_current": True} for path in paths}
    assert len(_normalized_full_auto_artwork_choices(choices, allowed_paths=paths)) == len(paths)
    with pytest.raises(ValueError, match="outside"):
        _normalized_full_auto_artwork_choices(choices, allowed_paths=paths[:-1])


def test_reject_checks_all_then_records_in_bounded_parts(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from beatneat.automation import service

    seen = []

    class Repository:
        def __init__(self, session):
            pass

        def get_queue_item(self, path):
            return SimpleNamespace(
                top_candidate_id=path.stem, review_state="required", damaged_source=False
            )

        def keep_unresolved_candidates(self, targets, **kwargs):
            assert len(targets) <= 500
            seen.extend(x.candidate_id for x in targets)

    owner = SimpleNamespace(session_factory=SimpleNamespace(begin=nullcontext))
    monkeypatch.setattr(service, "IdentificationReviewRepository", Repository)
    monkeypatch.setattr(service, "check_review_precondition", lambda *_: None)
    selected = [dict(path=str(tmp_path / f"{n}.mp3"), candidate_id=str(n)) for n in range(1001)]
    with pytest.raises(ValueError, match="twice"):
        service.AutomationService.reject_batch(owner, [*selected, selected[0]], reason="Keep")
    assert not seen
    service.AutomationService.reject_batch(owner, selected, reason="Keep")
    assert seen == [str(n) for n in range(1001)]


def test_approve_as_is_can_stop_before_the_first_of_many(tmp_path):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from beatneat.automation import service

    owner = SimpleNamespace(session_factory=nullcontext, _settings=lambda: None)
    selected = [(tmp_path / f"{n}.mp3", str(n)) for n in range(10_001)]
    from unittest.mock import patch

    with patch("beatneat.db.repositories.RootRepository.list_roots", return_value=[]):
        result = service.AutomationService.approve_as_is(owner, selected, is_cancelled=lambda: True)
    assert result["cancelled"] and result["confirmed_count"] == 0
