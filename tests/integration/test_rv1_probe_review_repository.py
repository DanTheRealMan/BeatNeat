"""Review probes (0.8.65, Review comparisons) on the repository: dates and field policies.

Invented names; a temporary database; no provider.
"""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.integration.test_review_repository import _candidate, _inspected_file

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import EvidenceItem
from beatneat.domain.review_dates import (
    RELEASE_DATE_EVIDENCE_KIND,
    RELEASE_DATE_EVIDENCE_PREFIX,
)

_FILE_DATE = "1987-11-01"


def _other_day(day: str) -> EvidenceItem:
    return EvidenceItem(
        source="Catalog",
        kind=RELEASE_DATE_EVIDENCE_KIND,
        supports=True,
        weight=0.0,
        summary=f"{RELEASE_DATE_EVIDENCE_PREFIX}{day}.",
        source_url=None,
        retrieved_at=datetime(2026, 7, 25, 12, 0, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    "source",
    ["evidence", "edition"],
    ids=["a source's original date", "the chosen edition's date"],
)
def test_an_unattended_approval_never_picks_the_coarser_date_for_the_owner(
    tmp_path: Path, source: str
) -> None:
    """Ruling: a different day in the same year is shown beside the file's date and the owner
    picks. Approve all, a multi-row Approve and every approval without a person's values use
    the repository's defaults: they must not replace the fuller date with the bare year."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    _inspected_file(factory, path)
    proposal = replace(
        _candidate(),
        release_date="1987-12-05" if source == "edition" else "1987",
        original_release_date="1987",
        evidence=(_other_day("1987-12-05"),) if source == "evidence" else (),
    )
    with factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET date = :date WHERE path = :path"),
            {"date": _FILE_DATE, "path": str(path)},
        )
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(path, (proposal,))[0]
        review.approve_candidate(path, candidate.id)
        decision = review.get_approved_decision(path, candidate.id)

    assert decision is not None
    # Nobody chose: the file's fuller date must not have become the year alone.
    assert decision.proposed_date != "1987"


def test_never_change_keeps_a_title_whose_capitals_alone_change(tmp_path: Path) -> None:
    """The card now shows a capitals-only title as a change. A title under "Never change" must
    then be kept by the policy, in the row and in the approval, like any other change."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    _inspected_file(factory, path)
    proposal = replace(_candidate(), title="Current Title")
    settings = UserSettings(field_policy_title="never_change")
    with factory.begin() as session:
        review = IdentificationReviewRepository(session, settings=settings)
        candidate = review.replace_candidates(path, (proposal,))[0]
        row = review.get_queue_item(path)
        review.approve_candidate(path, candidate.id)
        decision = review.get_approved_decision(path, candidate.id)

    assert row is not None and decision is not None
    assert row.current_title == "Current title"
    assert row.proposed_title == "Current title"
    assert decision.proposed_title == "Current title"


def test_research_does_not_queue_a_proposal_whose_row_changes_nothing(tmp_path: Path) -> None:
    """Research's all-lowercase listing of the file's own title: the file keeps its spelling
    (the row proposes "Current title" and reads no changes). Research's finish step must then
    verify the tags as they are, as it did, instead of sending a row with nothing to decide."""

    from beatneat.application.identification_service import _proposal_matches_current_metadata
    from beatneat.db.repositories import InventoryRepository

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    _inspected_file(factory, path)
    proposal = replace(
        _candidate(),
        title="current title",
        artist="Current artist",
        album="Current compilation",
        release_date=None,
        original_release_date=None,
    )
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.replace_candidates(path, (proposal,))
        row = review.get_queue_item(path)
        inventory = InventoryRepository(session).get_by_path(path)
        assert row is not None and inventory is not None
        sent_to_review = not _proposal_matches_current_metadata(proposal, inventory)

    assert row.proposed_title == "Current title"
    assert row.effective_change_state == "no_changes"
    assert not sent_to_review


def test_a_verified_track_is_not_reopened_for_a_row_that_changes_nothing(tmp_path: Path) -> None:
    """After every library processing run, tracks research verified as they are go back to
    Review when their saved proposal "differs". A proposal the row itself shows as changing
    nothing (the file keeps its own spelling of the title) must stay closed."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    _inspected_file(factory, path)
    proposal = replace(
        _candidate(),
        title="current title",
        artist="Current artist",
        album="Current compilation",
        release_date=None,
        original_release_date=None,
    )
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.replace_candidates(path, (proposal,), review_required=False)
        reopened = review.reconcile_current_candidate_review_state(path)
        row = review.get_queue_item(path)

    assert row is None or row.effective_change_state == "no_changes"
    assert not reopened


def test_library_processing_keeps_preexisting_verified_style_differences_settled(
    tmp_path: Path,
) -> None:
    from tests.unit.application.test_library_processing import (
        Cancellation,
        FingerprintProcessor,
        IdentificationProcessor,
    )

    from beatneat.application.identification_service import _proposal_matches_current_metadata
    from beatneat.application.library_processing import LibraryProcessingService
    from beatneat.db.repositories import InventoryRepository
    from beatneat.domain.pipeline import ReviewState

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = tuple(tmp_path / f"track-{index}.mp3" for index in range(3))
    titles = ("Current Title", "Current  title", "Current title")
    candidates = tuple(
        replace(
            _candidate(),
            title=title,
            artist="Current artist",
            album="Current compilation",
            release_date=None,
            original_release_date=None,
        )
        for title in titles
    )
    for path in paths:
        _inspected_file(factory, path)
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        for path, candidate in zip(paths, candidates, strict=True):
            review.replace_candidates(path, (candidate,), review_required=False)
        inventory = InventoryRepository(session)
        records = [inventory.get_by_path(path) for path in paths]
        assert all(record is not None for record in records)
        would_reopen = sum(
            not _proposal_matches_current_metadata(candidate, record)
            for candidate, record in zip(candidates, records, strict=True)
            if record is not None
        )
        assert would_reopen == 2

    processing = LibraryProcessingService(
        session_factory=factory,
        fingerprint=FingerprintProcessor({}),  # type: ignore[arg-type]
        identification_factory=lambda: IdentificationProcessor({}),
        deep_research_factory=lambda: IdentificationProcessor({}),
    )
    outcome = processing.process(
        paths,
        Cancellation(),
        resume_completed_units=len(paths) * 4,
        research_artwork=False,
    )
    assert outcome.reconciled_review_candidates == 0
    with factory() as session:
        inventory = InventoryRepository(session)
        assert all(
            (record := inventory.get_by_path(path)) is not None
            and record.review_state is ReviewState.NOT_READY
            for path in paths
        )
