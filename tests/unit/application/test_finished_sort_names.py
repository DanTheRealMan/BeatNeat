"""An earlier approval fixes the recording and release. A later run can supply the credit."""

import json
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select
from tests.unit.application.test_sort_name_plan import ACT, SORT, seed_sorts

from beatneat.application import identification_service, sort_names, uat_seed
from beatneat.automation.service import AutomationService
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import ProviderResultModel, ReviewDecisionModel
from beatneat.db.repositories import InventoryRepository


@contextmanager
def _approved(tmp_path, monkeypatch, *, stale=False):
    saved = {}
    encode = identification_service._recording_payload

    def old_page(recording):
        saved.update(encode(recording))
        legacy = encode(recording)
        del legacy["releases"][0]["artist_identities"]
        return legacy

    monkeypatch.setattr(identification_service, "_recording_payload", old_page)
    seeded = seed_sorts(tmp_path, monkeypatch, complete=True, stale=stale)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.approve(seeded.source_path, seeded.candidate_id)
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(seeded.source_path)
            decision = session.scalar(select(ReviewDecisionModel))
            assert record.id == decision.inventory_record_id
            yield session, record, decision, saved


def _save_run(session, record, evidence, *, state="completed", days=1, external_id=None):
    work = IdentificationWorkRepository(session)
    when = uat_seed._FIXED_TIME + timedelta(days=days)
    run = work.begin_identification_run(
        inventory_record_id=record.id,
        resolver_version="fresh",
        scoring_policy_version="test",
        now=when,
    )
    work.store_provider_result(
        identification_run_id=run.id,
        provider_lookup_job_id=None,
        provider="musicbrainz",
        result_kind="recording",
        external_id=external_id or evidence["recording_id"],
        payload=evidence,
        from_cache=False,
        retrieved_at=when,
    )
    work.finish_identification_run(
        run.id, status=state, final_disposition="current_metadata", summary="Synthetic", now=when
    )


def test_finished_song_can_use_newer_evidence_without_changing_apply_or_the_old_run(
    tmp_path, monkeypatch
):
    with _approved(tmp_path, monkeypatch) as (session, record, decision, evidence):
        old = session.scalar(
            select(ProviderResultModel).where(ProviderResultModel.result_kind == "recording")
        )
        assert "artist_identities" not in json.loads(old.payload)["releases"][0]
        evidence["artist_identities"][0]["sort_name"] = "Different, The"
        _save_run(session, record, evidence)
        direct = sort_names.plan_sort_names(
            session,
            decision.candidate_id,
            record.path,
            artist=record.artist,
            album=record.album,
            album_artist=record.album_artist,
        )
        assert direct.values.artist_sort == SORT
        assert direct.values.album_artist_sort is None
        result = sort_names.finished_sort_names(session, record, decision)
        assert result.values.artist_sort == SORT
        assert result.values.album_artist_sort == SORT
        assert result.recording_id == decision.provider_recording_id
        assert result.release_id == decision.provider_release_id
        assert "artist_identities" not in json.loads(old.payload)["releases"][0]


@pytest.mark.parametrize(
    "case",
    [
        "other recording",
        "other release",
        "wrong external id",
        "duplicated release",
        "wrong artist",
        "older",
        "failed",
        "superseded",
    ],
)
def test_only_a_completed_newer_match_can_supply_the_missing_role(tmp_path, monkeypatch, case):
    with _approved(tmp_path, monkeypatch) as (session, record, decision, evidence):
        if case == "other recording":
            evidence["recording_id"] = ACT
        if case == "other release":
            evidence["releases"][0]["release_id"] = ACT
        if case == "duplicated release":
            evidence["releases"] *= 2
        if case == "wrong artist":
            evidence["releases"][0]["artist_identities"][0]["artist_id"] = uat_seed._RELEASE_ID
        _save_run(
            session,
            record,
            evidence,
            state=case if case in {"failed", "superseded"} else "completed",
            days=-1 if case == "older" else 1,
            external_id=ACT if case == "wrong external id" else uat_seed._RECORDING_ID,
        )
        result = sort_names.finished_sort_names(session, record, decision)
        assert result.values.artist_sort == SORT
        assert result.values.album_artist_sort is None


def test_finished_sorts_bind_the_song_approval_and_never_claim_an_album_cleanup(
    tmp_path, monkeypatch
):
    with _approved(tmp_path, monkeypatch, stale=True) as (session, record, decision, evidence):
        _save_run(session, record, evidence)
        result = sort_names.finished_sort_names(session, record, decision)
        assert result.values.artist_sort == SORT
        assert result.values.album_artist_sort is None
        assert not result.cleared_album_artist_sort
        for other in (
            replace(record, id=record.id + 1),
            replace(record, album="Different release"),
            replace(record, path=tmp_path / "missing.mp3"),
        ):
            assert sort_names.finished_sort_names(session, other, decision).values is None
        with session.no_autoflush:
            for key, value in (
                ("decision", "kept_unresolved"),
                ("provider_recording_id", ACT),
                ("provider_release_id", ACT),
                ("proposed_album", "Different release"),
                ("provider", "kept-release"),
            ):
                original = getattr(decision, key)
                setattr(decision, key, value)
                assert sort_names.finished_sort_names(session, record, decision).values is None
                setattr(decision, key, original)
