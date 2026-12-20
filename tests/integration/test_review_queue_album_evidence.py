"""Queue projection shares documents without changing which release proves each credit."""

import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import event
from tests.integration.test_review_repository import _candidate, _inspected_file

from beatneat.application import review_album_artist
from beatneat.application.release_identity import CandidateReleaseDocument
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationCandidateModel, ProviderResultModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository

_RECORDING = "11111111-1111-4111-a111-111111111111"
_RELEASE = "22222222-2222-4222-a222-222222222222"


@pytest.mark.parametrize("extra_evidence", ["", "evidence " * 700], ids=["normal", "compressed"])
def test_queue_matches_single_row_releases_with_own_run_and_latest_fallback(
    tmp_path: Path, extra_evidence: str
) -> None:
    engine = create_database(tmp_path / "projection.sqlite3")
    factory = create_session_factory(engine)
    paths = tuple(tmp_path / f"Synthetic track {index}.mp3" for index in range(3))
    for index, path in enumerate(paths):
        _inspected_file(factory, path)
        with factory.begin() as session:
            inventory = InventoryRepository(session).get_by_path(path)
            assert inventory is not None
            now = datetime(2026, 1, index + 1, tzinfo=UTC)
            work = IdentificationWorkRepository(session)
            work.attach_fingerprint(
                inventory_record_id=inventory.id,
                fingerprint_payload="synthetic",
                duration_seconds=180,
                generated_at=now,
            )
            run = work.begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version="test",
                scoring_policy_version="test",
                now=now,
            )
            IdentificationReviewRepository(session).replace_candidates(
                path,
                (
                    replace(
                        _candidate(),
                        provider_recording_id=_RECORDING,
                        provider_release_id=_RELEASE,
                        title=f"Track {index}",
                        artist="Act",
                        album="A synthetic album",
                        album_artist=None,
                        release_confidence_score=0.90,
                    ),
                ),
                identification_run_id=run.id,
            )
            work.finish_identification_run(
                run.id,
                status="completed",
                final_disposition="review",
                summary="Synthetic release proof.",
                now=now,
            )
            if index == 2:
                continue  # no document from this run; use the latest for the same recording
            compilation = index == 0
            session.add(
                ProviderResultModel(
                    id=str(uuid4()),
                    identification_run_id=run.id,
                    provider="musicbrainz",
                    result_kind="recording",
                    external_id=_RECORDING,
                    payload=json.dumps(
                        {
                            "artist_credit": "Act",
                            "note": extra_evidence,
                            "releases": [
                                {
                                    "release_id": _RELEASE,
                                    "primary_type": "Album",
                                    "secondary_types": ["Compilation"] if compilation else [],
                                    "artist_credit": "Various Artists" if compilation else "Act",
                                    "title": "A synthetic album",
                                }
                            ],
                        }
                    ),
                    from_cache=False,
                    retrieved_at=now,
                )
            )

    with factory() as session:
        repository = IdentificationReviewRepository(session)
        expected = {str(path): repository.get_queue_item(path) for path in paths}
    statements: list[str] = []

    def count(_conn, _cursor, statement, *_args):  # type: ignore[no-untyped-def]
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        with factory() as session:
            rows = IdentificationReviewRepository(session).list_full_queue(processes=1)
    finally:
        event.remove(engine, "before_cursor_execute", count)
        engine.dispose()

    assert {row.path: row for row in rows} == expected
    assert {row.path: row.proposed_album_artist for row in rows} == {
        str(paths[0]): "Various Artists",
        str(paths[1]): "Act",
        str(paths[2]): "Act",
    }
    assert sum("provider_results" in sql.lower() for sql in statements) == 2
    assert not any("genre_each" in sql.lower() for sql in statements)


def test_saved_cover_evidence_uses_one_read_across_the_approved_queue(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "cover-count.sqlite3")
    factory = create_session_factory(engine)
    statements: list[str] = []

    def count(_conn, _cursor, statement, *_args):  # type: ignore[no-untyped-def]
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        with factory() as session:
            repo = ReviewerDecisionRepository(session)
            assert repo.approved_cover_candidates(range(1, 1201)) == {}
    finally:
        event.remove(engine, "before_cursor_execute", count)
        engine.dispose()
    assert len(statements) == 1


def test_release_key_omits_recording_credits_that_cannot_change_the_album_credit() -> None:
    candidate = IdentificationCandidateModel(provider_release_id=_RELEASE, query_summary="")
    album = {
        "release_id": _RELEASE,
        "title": "Synthetic album",
        "primary_type": "Album",
        "artist_credit": "Synthetic act",
        "artist_credit_names": ["Synthetic act"],
    }

    def key(credit: str, names: list[str], release: dict = album) -> tuple[object, ...]:
        return CandidateReleaseDocument.from_payload(
            candidate,
            {
                "artist_credit": credit,
                "artist_identities": [{"credited_name": name} for name in names],
                "releases": [release],
            },
        ).album_artist_key()

    solo = key("Synthetic act", ["Synthetic act"])
    assert key("Another act", ["Another act"]) == solo
    assert key("Synthetic act & Another act", ["Synthetic act", "Another act"]) != solo
    joint = {**album, "artist_credit_names": ["Synthetic act", "Another act"]}
    assert key("Synthetic act", ["Synthetic act"], joint) != key("Third act", ["Third act"], joint)
    single = {**album, "primary_type": "Single"}
    assert key("Synthetic act", [], single) == key("Synthetic act & Another act", [], single)


def test_convergence_reuses_an_album_only_when_the_excluded_copies_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database(tmp_path / "album-spelling.sqlite3")
    factory = create_session_factory(engine)
    settings = UserSettings()
    try:
        with factory() as session:
            evidence = review_album_artist.ReviewAlbumArtistEvidence.read(session, settings, [])
            evidence.groups.groups["group"] = Counter(
                {("Album", "Act"): 1, ("Album", "The Act"): 2}
            )
            evidence.groups.records["group", 3] = 1
            rules = review_album_artist.ReviewAlbumArtistRules(
                factory, lambda: settings, source_session=session, queue_evidence=evidence
            )
            inputs = (
                (1, ("An older album", "An unrelated act")),
                (2, ("Another older album", "Someone else")),
                (3, ("Album", "Act")),
                (4, ("Album", "The Act")),
            )

            def result(record, current, trace=None):
                return rules._converged_album_spelling(
                    "Album",
                    "Act",
                    release_group_id="group",
                    inventory_id=record,
                    current=current,
                    trace=trace,
                )

            expected = [result(record, current, trace=[]) for record, current in inputs]
            calls = 0
            converge = review_album_artist.converged_album_spelling

            def counted(*args, **kwargs):
                nonlocal calls
                calls += 1
                return converge(*args, **kwargs)

            monkeypatch.setattr(review_album_artist, "converged_album_spelling", counted)
            assert [result(record, current) for record, current in inputs] == expected
            assert calls == 3
    finally:
        engine.dispose()
