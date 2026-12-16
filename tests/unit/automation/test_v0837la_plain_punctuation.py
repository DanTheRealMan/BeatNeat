"""0.8.37 (part LA): every route keeps the file's plain ASCII punctuation.

Before 0.8.37 a manual approval wrote the typographic marks research adds (a U+2010 hyphen, a
curly apostrophe, an en dash), while Full Auto's title check kept the file's ASCII hyphen. Now
every route (manual approvals, Bulk Apply, Full Auto, tranches, automation) approves research's
titles and albums with plain ASCII marks, unless the file already uses the typographic mark
(setting ``research_punctuation`` = ``plain``, the default; ``research_marks`` keeps the old
behaviour). Artist names keep following the Plex spelling; a reviewer's own values are written
as given. Synthetic UAT seed only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0732_title_restyle import _TAGS, _seed

from beatneat.application.metadata_comparison import (
    PLAIN_PUNCTUATION,
    with_file_spelling,
    with_plain_punctuation,
)
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)

_HYPHEN = "\N{HYPHEN}"
_APOSTROPHE = "\N{RIGHT SINGLE QUOTATION MARK}"
_EN_DASH = "\N{EN DASH}"
_ELLIPSIS = "\N{HORIZONTAL ELLIPSIS}"


@pytest.mark.parametrize(
    ("current", "proposed", "written"),
    [
        # Only the marks differ: the file's own spelling.
        ("Synthetic-Source", f"Synthetic{_HYPHEN}Source", "Synthetic-Source"),
        ("It's a Hard-Knock Life", f"It{_APOSTROPHE}s a Hard{_HYPHEN}Knock Life",
         "It's a Hard-Knock Life"),
        # Research corrects the words: the correction, with plain marks.
        ("Its a Hard Knock Life", f"It{_APOSTROPHE}s a Hard{_HYPHEN}Knock Life",
         "It's a Hard-Knock Life"),
        ("Wait", f"Wait{_ELLIPSIS}", "Wait..."),
        (None, f"Rock {_EN_DASH} Roll", "Rock - Roll"),
        # A mark the file already uses stays typographic.
        (f"Don{_APOSTROPHE}t Stop - Now", f"Don{_APOSTROPHE}t Stop {_EN_DASH} Now",
         f"Don{_APOSTROPHE}t Stop - Now"),
        # Marks without an ASCII form are never changed.
        ("Les Misérables", "« Les Misérables »", "« Les Misérables »"),
    ],
)  # fmt: skip
def test_typographic_marks_become_plain_unless_the_file_uses_them(
    current: str | None, proposed: str, written: str
) -> None:
    assert with_plain_punctuation(current, proposed) == written
    assert with_file_spelling(current, proposed, title=True, plain_punctuation=True) == written
    # Off (research_marks), research's marks are kept.
    assert with_file_spelling(current, proposed, title=True) in {proposed, current}


def test_every_plain_mark_is_ascii() -> None:
    assert all(value.isascii() for value in PLAIN_PUNCTUATION.values())
    assert all(not key.isascii() for key in PLAIN_PUNCTUATION)


def _propose(service: AutomationService, *, title: str, album: str) -> str:
    with service.session_factory.begin() as session:
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert candidate is not None
        candidate.title = title
        candidate.album = album
        return str(candidate.id)


def _research_marks(service: AutomationService) -> None:
    service.update_settings({"research_punctuation": "research_marks"})
    settings = service._settings().model_copy(update={"research_punctuation": "research_marks"})
    service._settings = lambda: settings  # type: ignore[method-assign]


@pytest.mark.parametrize("setting", ["plain", "research_marks"])
def test_a_manual_approval_records_the_files_plain_marks(tmp_path: Path, setting: str) -> None:
    seeded, service = _seed(
        tmp_path,
        f"manual-{setting}",
        tags={**_TAGS, "title": "Synthetic-Source"},
        proposed_title=f"Synthetic{_HYPHEN}Source",
        release_confidence=0.49,
    )
    try:
        if setting == "research_marks":
            _research_marks(service)
        _propose(service, title=f"Synthetic{_HYPHEN}Source", album=f"Original Album{_APOSTROPHE}s")
        item = service._review_queue_item(seeded.source_path)
        assert item is not None
        service.approve(seeded.source_path, item.top_candidate_id)
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_latest_decision(
                seeded.source_path
            )
    finally:
        service.close()

    assert decision is not None
    if setting == "plain":
        assert item.proposed_title == "Synthetic-Source"  # Review shows what is approved
        assert decision.proposed_title == "Synthetic-Source"
        assert decision.proposed_album == "Original Album's"
    else:
        assert decision.proposed_title == f"Synthetic{_HYPHEN}Source"
        assert decision.proposed_album == f"Original Album{_APOSTROPHE}s"


def test_full_auto_approves_a_researched_album_with_plain_marks(tmp_path: Path) -> None:
    seeded, service = _seed(
        tmp_path,
        "full-auto-album",
        tags={**_TAGS, "title": "Synthetic Source"},
        proposed_title="Synthetic Source",
        release_confidence=0.49,
    )
    try:
        _propose(service, title="Synthetic Source", album=f"Original Album {_EN_DASH} Deluxe")
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None and item.review_state == "approved"
    assert release_preserved is False
    assert item.proposed_album == "Original Album - Deluxe"


def test_bulk_and_explicit_values_are_recorded_plain_but_a_reviewers_own_are_not(
    tmp_path: Path,
) -> None:
    seeded, service = _seed(
        tmp_path,
        "bulk",
        tags={**_TAGS, "title": "Synthetic-Source"},
        proposed_title=f"Synthetic{_HYPHEN}Source",
        release_confidence=0.49,
    )
    try:
        candidate_id = _propose(
            service, title=f"Synthetic{_HYPHEN}Source", album=f"Album{_APOSTROPHE}s"
        )
        values = ReviewDecisionValues(
            title=f"Synthetic{_HYPHEN}Source",
            artist="Synthetic Artist",
            album=f"Album{_APOSTROPHE}s",
            date="1995",
            genre=None,
            composer=None,
            producer=None,
            publisher=None,
            keep_current_filename=False,
        )
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).approve_candidates(
                (ReviewDecisionTarget(path=seeded.source_path, candidate_id=candidate_id),),
                values_by_candidate={candidate_id: values},
            )
        with service.session_factory() as session:
            explicit = IdentificationReviewRepository(session).get_latest_decision(
                seeded.source_path
            )
        manual: Any = service.approve_values(
            seeded.source_path,
            evidence_note="Reviewer typed the title from the sleeve.",
            title=f"Synthetic{_HYPHEN}Source",
            artist="Synthetic Artist",
        )
        with service.session_factory() as session:
            typed = IdentificationReviewRepository(session).get_latest_decision(seeded.source_path)
    finally:
        service.close()

    assert explicit is not None
    assert explicit.proposed_title == "Synthetic-Source"
    assert explicit.proposed_album == "Album's"
    assert manual is not None
    assert typed is not None and typed.proposed_title == f"Synthetic{_HYPHEN}Source"
