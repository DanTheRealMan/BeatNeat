"""The structured why at rest and through the interfaces (0.8.25, part W).

New candidates record their why beside the sentence (``why_json``, origin "recorded"); older
ones (NULL) and unreadable documents are mapped from the sentence and the stored evidence; the
reviewer's values record theirs too. ``review.why.get``, ``review.dossier.get`` and
``review.queue.list`` (``include_why``) expose the same document, and the Why area's
remembered sections and grip are a small interface-state document.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.why_fixtures import SAMPLES_BY_KEY

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ManualValuesApproval,
    ReviewDecisionValues,
)
from beatneat.db.ui_state_repository import ReviewWhyState, ReviewWhyStateRepository
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.domain.why import forbidden_display_tokens

WHEN = datetime(2026, 11, 2, 15, tzinfo=UTC)


def _inventory(factory: SessionFactory, path: Path) -> None:
    with factory() as session:
        repository = InventoryRepository(session)
        repository.upsert_discovered_file(
            path=path, size_bytes=100, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Afterglow",
            artist="Neon Atlas",
            album="Old Album",
            album_artist="Neon Atlas",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date="1991-10-25",
            genre=None,
            artwork_count=0,
            duration_seconds=240.0,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        session.commit()


def _research(path: Path) -> CandidateProposal:
    sample = SAMPLES_BY_KEY["research-longest"]
    return CandidateProposal(
        provider=sample.provider,
        provider_recording_id="rec-1",
        provider_release_id="rel-1",
        title=sample.title,
        artist=sample.artist,
        album=sample.album,
        release_group_id="rg-1",
        release_date="1991-09",
        original_release_date="1991-09",
        edition="1991 CD · US",
        source_url=None,
        confidence_score=0.7,
        recording_confidence_score=0.7,
        release_confidence_score=0.49,
        rank=1,
        query_summary=sample.summary,
        retrieved_at=WHEN,
        release_track_number=9,
        release_track_total=17,
        evidence=(
            EvidenceItem(
                "Apple Music catalog", "original_album_web_search", True, 0.6, "x", None, WHEN
            ),
        ),
    )


@pytest.fixture
def stored(tmp_path: Path) -> tuple[SessionFactory, Path, str]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "Music" / "Other Act - Another Song (remix radio edit).mp3"
    _inventory(factory, path)
    with factory() as session:
        candidate = IdentificationReviewRepository(session).replace_candidates(
            path, (_research(path),)
        )[0]
        session.commit()
    return factory, path, candidate.id


def test_a_new_candidate_records_its_why_beside_the_sentence(
    stored: tuple[SessionFactory, Path, str],
) -> None:
    factory, _path, candidate_id = stored
    with factory() as session:
        model = session.get(IdentificationCandidateModel, candidate_id)
        assert model is not None and model.why_json is not None
        record = json.loads(model.why_json)
        assert model.query_summary == SAMPLES_BY_KEY["research-longest"].summary
        recorded = IdentificationReviewRepository(session).why_document(candidate_id)
    # The record holds ids, facts and the file as it was, never display text, and stays small.
    assert record["v"] == 2 and "identity.fingerprint_over_file_name" in record["rules"]
    assert record["file"]["date"] == "1991-10-25"
    assert "The fingerprint and the tags win" not in model.why_json
    assert len(model.why_json.encode("utf-8")) < 1500
    assert recorded is not None and recorded.origin == "recorded"
    assert recorded.review.reasons[0].text.startswith(
        "The file name says “Other Act - Another Song (remix radio edit).mp3”"
    )
    album = next(step for step in recorded.steps if step.field == "album")
    assert album.detail == "Track 9 of 17 · 1991 CD · US" and album.changed
    assert {source.id for source in recorded.sources} >= {"apple", "file_name", "approved_copy"}


def test_a_record_keeps_the_file_as_it_was_when_proposed(
    stored: tuple[SessionFactory, Path, str],
) -> None:
    factory, path, candidate_id = stored
    _inventory(factory, path)  # the file read again, unchanged
    with factory() as session:
        session.execute(
            text("update inventory_records set date = '2001' where path = :path"),
            {"path": str(path)},
        )
        session.commit()
    with factory() as session:
        recorded = IdentificationReviewRepository(session).why_document(candidate_id)
    assert recorded is not None and recorded.origin == "recorded"
    when = next(step for step in recorded.steps if step.field == "date")
    # The tags as they were when the engine proposed it, not the file's later date.
    assert when.value == "September 1991"
    assert when.detail == "Your file says 1991-10-25"


def test_a_record_naming_an_unknown_rule_reads_as_mapped(
    stored: tuple[SessionFactory, Path, str],
) -> None:
    factory, _path, candidate_id = stored
    with factory() as session:
        model = session.get(IdentificationCandidateModel, candidate_id)
        assert model is not None and model.why_json is not None
        record = json.loads(model.why_json)
        record["rules"].append("album.retired_rule")
        model.why_json = json.dumps(record)
        session.commit()
    with factory() as session:
        document = IdentificationReviewRepository(session).why_document(candidate_id)
    assert document is not None and document.origin == "mapped"


def test_older_candidates_and_unreadable_documents_are_mapped(
    stored: tuple[SessionFactory, Path, str],
) -> None:
    factory, _path, candidate_id = stored
    with factory() as session:
        recorded = IdentificationReviewRepository(session).why_document(candidate_id)
        session.execute(
            text("update identification_candidates set why_json = NULL where id = :id"),
            {"id": candidate_id},
        )
        session.commit()
    with factory() as session:
        mapped = IdentificationReviewRepository(session).why_document(candidate_id)
        session.execute(
            text(
                "update identification_candidates set why_json = '{\"schema\": 9}' where id = :id"
            ),
            {"id": candidate_id},
        )
        session.commit()
    with factory() as session:
        unreadable = IdentificationReviewRepository(session).why_document(candidate_id)
        assert IdentificationReviewRepository(session).why_document("missing") is None
    assert recorded is not None and mapped is not None and unreadable is not None
    assert mapped.origin == unreadable.origin == "mapped"
    # The same structure either way (the evidence rows feed the mapped one too).
    assert mapped.with_origin("recorded") == recorded
    assert unreadable == mapped


def test_reviewer_values_record_their_why(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "Music" / "show d1t01.mp3"
    _inventory(factory, path)
    with factory() as session:
        candidate_id, _decision, _context = IdentificationReviewRepository(
            session
        ).approve_manual_values(
            path,
            ManualValuesApproval(
                values=ReviewDecisionValues(
                    title="Pappy Check",
                    artist="The Trio",
                    album="2003-02-14 The Fillmore",
                    date="2003-02-14",
                    genre="Live Performance",
                    composer=None,
                    producer=None,
                    publisher=None,
                ),
                evidence_note="Tagged from the show folder (library rule (cl) v1).",
                supplied_fields=("title", "artist", "album", "date", "genre"),
                source_size_bytes=100,
                source_modified_time_ns=1,
            ),
            create_run_when_missing=True,
        )
        session.commit()
    with factory() as session:
        document = IdentificationReviewRepository(session).why_document(candidate_id)
    assert document is not None
    assert document.origin == "recorded" and document.kind == "manual_values"
    assert not document.review.required
    note = next(source for source in document.sources if source.id == "reviewer_note")
    assert note.detail == "Tagged from the show folder (library rule)."
    assert forbidden_display_tokens(note.detail) == []


def test_the_interfaces_expose_the_same_document(tmp_path: Path) -> None:
    paths = AppPaths.from_base(tmp_path)
    service = AutomationService.open(paths)
    try:
        song = tmp_path / "Music" / "Other Act - Another Song (remix radio edit).mp3"
        _inventory(service.session_factory, song)
        with service.session_factory() as session:
            candidate = IdentificationReviewRepository(session).replace_candidates(
                song, (_research(song),)
            )[0]
            session.commit()
        by_id = service.get_review_why(candidate_id=candidate.id)
        by_path = service.get_review_why(path=song)
        assert by_id["why"] == by_path["why"]
        assert by_path["candidate_id"] == candidate.id and by_path["path"] == str(song)
        assert by_id["versions_text"] == (
            "Original-album verification: version 18 · Rule set: version 1"
        )
        assert by_id["text"].startswith("Why this proposal: ")
        assert "Technical text: Deep Research used earliest-release resolver" in by_id["text"]
        why = by_id["why"]
        assert why["origin"] == "recorded" and why["kind"] == "deep_research"
        assert why["steps"][0]["decided_by"]["id"] == "identity.fingerprint_over_file_name"
        assert why["steps"][0]["overruled"] == ["File name"]
        assert why["meters"]["song_match"]["value"] == "70 %"
        assert service.get_dossier(candidate.id)["why"] == why
        listed = service.list_review(limit=10, include_why=True)
        assert listed["items"][0]["why"] == why
        assert "why" not in service.list_review(limit=10)["items"][0]
        # The generic call reaches the same operation (CLI: automation call review.why.get).
        assert service.invoke("review.why.get", {"candidate_id": candidate.id})["why"] == why
        with pytest.raises(ValueError, match="exactly one"):
            service.get_review_why()
        with pytest.raises(ValueError, match="exactly one"):
            service.get_review_why(candidate_id=candidate.id, path=song)
        with pytest.raises(ValueError, match="Unknown Review candidate"):
            service.get_review_why(candidate_id="missing")
        with pytest.raises(ValueError, match="no Review proposal"):
            service.get_review_why(path=tmp_path / "none.mp3")
    finally:
        service.close()


def test_the_why_area_state_round_trips(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        assert ReviewWhyStateRepository(session).load() == ReviewWhyState()
        ReviewWhyStateRepository(session).save(
            ReviewWhyState(steps_open=False, evidence_open=True, rules_open=True, share=0.6)
        )
        session.commit()
    with factory() as session:
        state = ReviewWhyStateRepository(session).load()
    assert state.open_sections == {"steps": False, "evidence": True, "rules": True}
    assert state.share == 0.6
    with factory() as session:
        session.execute(
            text("update app_settings set value = :value where key = 'ui-review-why-v1'"),
            {"value": '{"sections": {"steps": "yes"}, "share": 7}'},
        )
        session.commit()
    with factory() as session:
        assert ReviewWhyStateRepository(session).load() == ReviewWhyState()
    with pytest.raises(ValueError):
        ReviewWhyState(share=0.95)
