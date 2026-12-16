"""Verification probes (0.8.65, Review comparisons, after the fixes) on the repository.

Invented names; a temporary database; no provider.
"""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.integration.test_review_repository import _candidate, _inspected_file

from beatneat.application.identification_service import _proposal_matches_current_metadata
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)
from beatneat.domain.pipeline import ReviewState

_NOW = datetime(2026, 7, 25, 12, 0, tzinfo=UTC)
_LOOKALIKE_TITLE = "Current title\N{RATIO} Part 1"


@pytest.mark.parametrize("different_title", [False, True], ids=["same-tags", "changed-title"])
def test_settled_research_checks_tag_values_after_the_file_changes(
    tmp_path: Path, different_title: bool
) -> None:
    """Settled songs stay settled. A track verified before this version, whose saved proposal
    differs from its tags only in capitals, had its file rewritten since the research (a cover
    was embedded, a tempo was written: the tags Review compares are the same). The check after
    library processing must not send it back only because the comparison is now exact."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    _inspected_file(factory, path)
    proposal = replace(
        _candidate(),
        title="Current Title",
        artist="Current artist",
        album="Current compilation",
        release_date=None,
        original_release_date=None,
    )
    with factory.begin() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=_NOW,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=_NOW,
        )
        review = IdentificationReviewRepository(session)
        review.replace_candidates(
            path, (proposal,), identification_run_id=run.id, review_required=False
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="current_metadata",
            summary="The tags match.",
            now=_NOW,
        )
    with factory.begin() as session:
        # The next scan after a cover embed: another size and time, the same tags.
        session.execute(
            text(
                "UPDATE inventory_records SET size_bytes = size_bytes + 4096, "
                "modified_time_ns = modified_time_ns + 1000 WHERE path = :path"
            ),
            {"path": str(path)},
        )
        if different_title:
            session.execute(
                text("UPDATE inventory_records SET title = 'Another song' WHERE path = :path"),
                {"path": str(path)},
            )
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        reopened = review.reconcile_current_candidate_review_state(path)
        state = InventoryRepository(session).get_by_path(path)

    assert state is not None
    assert reopened is different_title
    assert state.review_state is (
        ReviewState.REQUIRED if different_title else ReviewState.NOT_READY
    )


def test_date_only_disagreements_enter_review_in_a_thousand_date_comparisons(
    tmp_path: Path,
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    _inspected_file(factory, path)
    with factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET date = '1987-11-03' WHERE path = :path"),
            {"path": str(path)},
        )
        inventory = InventoryRepository(session).get_by_path(path)
        assert inventory is not None and inventory.date == "1987-11-03"
        base = replace(
            _candidate(),
            title="Current title",
            artist="Current artist",
            album="Current compilation",
            release_date=None,
            original_release_date=None,
        )
        agreeing = ("1987-11-03", "1987-11", "1987", "1987-11-03")
        needs_review = sum(
            not _proposal_matches_current_metadata(
                replace(base, original_release_date=source_date), inventory
            )
            for source_date in (*agreeing, "1987-12-05") * 200
        )
    assert needs_review == 200


def test_a_kept_lookalike_title_survives_the_renewal_apply_makes(tmp_path: Path) -> None:
    """Keep means exactly as the file has it. The owner keeps a title that holds a look-alike
    character and approves the album change. The desktop's Bulk Apply (and the album approval)
    renew that approval before writing: the renewed approval must still hold the file's exact
    title, or Apply writes the cleaned one."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    _inspected_file(factory, path)
    with factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET title = :title WHERE path = :path"),
            {"title": _LOOKALIKE_TITLE, "path": str(path)},
        )
    proposal = replace(_candidate(), title="Current title: Part 1", artist="Current artist")
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(path, (proposal,))[0]
        target = ReviewDecisionTarget(path=path, candidate_id=candidate.id)
        review.approve_candidates(
            (target,),
            values_by_candidate={
                candidate.id: ReviewDecisionValues(
                    title=_LOOKALIKE_TITLE,
                    artist="Current artist",
                    album="Original LP",
                    date="1974-09-13",
                    genre=None,
                    composer=None,
                    producer=None,
                    publisher=None,
                    keep_current_text_fields=frozenset({"title"}),
                )
            },
        )
        approved = review.get_approved_decision(path, candidate.id)
        assert approved is not None and approved.proposed_title == _LOOKALIKE_TITLE
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        # ui/review_apply_controller.py (Bulk Apply) and automation/album_review_operations.py.
        review.renew_approved_candidates((target,), reuse_unused=True)
        renewed = review.get_approved_decision(path, target.candidate_id)

    assert renewed is not None
    assert renewed.proposed_title == _LOOKALIKE_TITLE


def test_a_respelled_album_is_not_held_as_a_move_to_another_album(tmp_path: Path) -> None:
    """A date policy holds a track that moves to another album. The same album written with
    other capitals is not another album: the row must not be held (and so left out of Approve
    all) with "the proposal moves the track to another album"."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    _inspected_file(factory, path)
    with factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET date = '1987' WHERE path = :path"),
            {"path": str(path)},
        )
    proposal = replace(
        _candidate(),
        title="Current title",
        artist="Current artist",
        album="Current Compilation",
        release_date="1988",
        original_release_date="1988",
    )
    settings = UserSettings(field_policy_date="never_change")
    with factory.begin() as session:
        review = IdentificationReviewRepository(session, settings=settings)
        review.replace_candidates(path, (proposal,))
        row = review.get_queue_item(path)

    assert row is not None
    assert row.field_policy_hold is None
