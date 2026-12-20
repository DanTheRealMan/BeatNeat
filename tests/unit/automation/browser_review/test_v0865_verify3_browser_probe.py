"""0.8.65 third verification (head 53f44bb8b): Approve as is in a browser, beside the date rule.

The file says 1987-11-01 and research proposes 1987-12-05. Approve with every Keep box ticked
is Approve as is: the song keeps its file's date, nothing is written, the row leaves Review, and
Approve all afterwards records nothing more for it. The synthetic UAT seed only.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from tests.unit.automation.browser_review.test_rv1_probe_browser_dates import (
    _FILE_DATE,
    _date_the_file,
)

from beatneat.automation.browser_review.app import KEEP_FIELDS
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.reviewer_decision_repository import CONFIRMED_KEY, ReviewerDecisionRepository

from .conftest import Review

pytestmark = pytest.mark.allow_loopback


def _recorded(review: Review) -> tuple[int, str | None, str | None, str | None, bool]:
    with review.service.session_factory() as session:
        inventory = session.scalars(select(InventoryRecordModel)).first()
        assert inventory is not None
        count = session.scalar(select(func.count()).select_from(ReviewDecisionModel))
        newest = session.scalar(
            select(ReviewDecisionModel.proposed_date).order_by(ReviewDecisionModel.sequence.desc())
        )
        intent = ReviewerDecisionRepository(session).track(int(inventory.id)).intent
        kept = None if intent is None else intent.document.get("kept", {}).get("date")
        confirmed = bool(intent is not None and intent.document.get(CONFIRMED_KEY))
        return int(count or 0), newest, kept, inventory.review_state, confirmed


def test_the_browsers_approve_as_is_keeps_the_files_date_and_approve_all_leaves_the_song_alone(
    review: Review,
) -> None:
    _date_the_file(review, release_date="1987-12-05")
    cookie, proof = review.sign_in()
    row = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"][0]
    before = review.seeded.source_path.read_bytes()

    answer = review.post(
        "/review/api/decide",
        {
            "ref": row["ref"],
            "action": "approve",
            "precondition": row["precondition"],
            "keep": list(KEEP_FIELDS),
        },
        cookie,
        proof,
    )

    assert answer.status_code == 200, answer.text
    assert answer.json()["result"] == "approved_as_is"
    count, approved_date, kept_date, state, confirmed = _recorded(review)
    assert (approved_date, kept_date, state, confirmed) == (
        _FILE_DATE,
        _FILE_DATE,
        "not_ready",
        True,
    )
    waiting = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"]
    assert row["ref"] not in [item["ref"] for item in waiting]

    review.service.invoke("review.approve_all", {})

    assert _recorded(review) == (count, _FILE_DATE, _FILE_DATE, "not_ready", True)
    assert review.seeded.source_path.read_bytes() == before
