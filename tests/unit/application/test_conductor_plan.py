"""Only a matching approval and complete recording evidence can supply a conductor."""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from mutagen.id3 import ID3, TPE3
from tests.unit.providers.test_musicbrainz_performance_roles import (
    _conductor,
    _work,
    cache_performance,
)

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository, ProviderCacheRepository
from beatneat.db.review_repository import IdentificationReviewRepository


@pytest.fixture
def approved(tmp_path):
    from beatneat.application.conductor import plan_conductor

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conductor")
    path = seed.source_path
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.approve(path, seed.candidate_id)
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(path)
            decision = IdentificationReviewRepository(session).get_approved_decision(
                path, seed.candidate_id
            )
            now = datetime.now(UTC)

            def evidence(**kwargs):
                cache_performance(
                    ProviderCacheRepository(session),
                    decision.provider_recording_id,
                    now=now,
                    **kwargs,
                )
                session.flush()

            def plan(*, after=timedelta(), **changes):
                return plan_conductor(
                    session, record, replace(decision, **changes), now=now + after
                )

            yield path, evidence, plan


def test_manual_conductor_and_credit_need_fresh_evidence_for_the_approved_recording(approved):
    path, evidence, plan = approved
    original = path.read_bytes()
    assert plan().status == "needs_research"
    evidence(credited_name="M. Dahl")
    ready = plan()
    assert ready.status == "ready" and ready.value == "Mira Dahl" and ready.has_work
    assert "credited as M. Dahl" in ready.reason
    assert ready.artist_id and ready.evidence_digest and ready.decision_id
    assert ready == type(ready).from_document(ready.document())
    assert plan(after=timedelta(days=3650)).status == "needs_research"
    for changes in (
        {"id": "another-decision"},
        {"provider_recording_id": "33333333-3333-4333-8333-333333333333"},
        {"decision": "kept_unresolved"},
        {"origin": "full_auto"},
        {"candidate_id": "missing"},
        {"inventory_record_id": -1},
    ):
        assert plan(**changes).status == "conflict"
    assert path.read_bytes() == original


def test_finished_conductor_checks_applied_selection_and_live_track_then_undo(tmp_path):
    from pathlib import Path

    from mutagen.id3 import TRCK
    from tests.unit.automation.test_classical_review_apply import _execute, _preview

    from beatneat.application import release_fill
    from beatneat.application.conductor import plan_conductor

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conductor-finished")
    original = seed.source_path.read_bytes()
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.approve(seed.source_path, seed.candidate_id)
        result = _execute(service, seed, _preview(service, seed))
        path = Path(result["target_path"])
        saved = path.read_bytes()
        with service.session_factory.begin() as session:
            song = InventoryRepository(session).get_by_path(path)
            decision = release_fill.decisions(session, {song.id: song})[song.id]
            now = datetime.now(UTC)
            cache_performance(
                ProviderCacheRepository(session), decision.provider_recording_id, now=now
            )
            session.flush()
            ready = plan_conductor(session, song, decision, now=now)
            assert ready.value == "Mira Dahl", ready
            tags = ID3(path)
            tags.setall("TRCK", [TRCK(encoding=1, text=["99"])])
            tags.save(path, v2_version=4)
            assert plan_conductor(session, song, decision, now=now).status == "conflict"
            path.write_bytes(saved)
        service.undo_review_apply(result["operation_id"])
        assert seed.source_path.read_bytes() == original
        with service.session_factory() as session:
            song = InventoryRepository(session).get_by_path(seed.source_path)
            assert not release_fill.decisions(session, {song.id: song})


@pytest.mark.parametrize(
    ("relations", "expected", "work"),
    [
        ([], "unknown", False),
        ([_work()], "unknown", True),
        ([_conductor()], "ready", False),
        ([_work("partial"), _conductor()], "conflict", True),
        ([_conductor(attributes=["guest"])], "conflict", False),
    ],
)
def test_missing_research_unknown_roles_and_unlinked_performances_are_distinct(
    approved, relations, expected, work
):
    _, evidence, plan = approved
    evidence(relations=relations)
    result = plan()
    assert result.status == expected and result.has_work is work
    assert result.without_work is (expected == "ready" and not work)
    assert bool(result.value) == (expected == "ready")


def test_current_conductor_prevents_any_proposal_even_without_research(approved):
    path, _, plan = approved
    tags = ID3(path)
    tags.add(TPE3(encoding=1, text=["Personal spelling"]))
    tags.save(path, v2_version=4)
    present = plan()
    assert present.status == "present" and present.existing == "Personal spelling"
    assert not present.value


def test_incomplete_or_noncanonical_proof_is_never_a_write(approved):
    _, evidence, plan = approved
    evidence()
    ready = plan()
    assert ready.value
    for key, bad in (
        ("artist_id", None),
        ("decision_id", ""),
        ("status", "present"),
        ("evidence_digest", "0" * 63),
        ("has_work", "no"),
        ("value", "Bad\nName"),
        ("native", "unsupported"),
        ("source", "manual"),
        ("unknown", True),
    ):
        with pytest.raises(ValueError):
            type(ready).from_document({**ready.document(), key: bad})


def test_manual_conductor_preview_explains_the_credit_and_excludes_full_auto(tmp_path):
    from beatneat.application.conductor import conductor_preview, manual_conductor

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conductor-preview")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.approve(seed.source_path, seed.candidate_id)
        with service.session_factory.begin() as session:
            song = InventoryRepository(session).get_by_path(seed.source_path)
            decision = IdentificationReviewRepository(session).get_approved_decision(
                seed.source_path, seed.candidate_id
            )
            cache_performance(
                ProviderCacheRepository(session),
                decision.provider_recording_id,
                now=datetime.now(UTC),
                credited_name="M. Dahl",
            )
            assert manual_conductor(session, song, decision, enabled=False) is None
            automatic = replace(decision, origin="full_auto")
            assert manual_conductor(session, song, automatic, enabled=True) is None
            exact = replace(decision, provider="manual-values")
            skipped = manual_conductor(session, song, exact, enabled=True)
            assert skipped.conflict == "exact_values" and skipped.value is None
            preview = conductor_preview(manual_conductor(session, song, decision, enabled=True))
            assert preview["recording_id"] == decision.provider_recording_id
            assert preview["value"] == "Mira Dahl"
            assert "credited as M. Dahl" in preview["reason"]
