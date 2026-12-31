"""0.8.65 verification (bus 0166, H4): Review in a browser approves as it is through the writer.

Approve on a row whose every proposed change is kept, or whose proposal changes nothing, records
Approve as is (``review.approve_as_is``): the row leaves Review as Up to date and nothing is
written. Several such rows are approved as they are together. Invented names only.
"""

from __future__ import annotations

from typing import Any

import pytest
from mutagen.id3 import ID3
from sqlalchemy import select

from beatneat.automation.browser_review.app import KEEP_FIELDS
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.reviewer_decision_repository import CONFIRMED_KEY, ReviewerDecisionRepository

from .conftest import Review
from .test_rv1_probe_browser_dates import _FILE_DATE, _date_the_file

pytestmark = pytest.mark.allow_loopback


def _row(review: Review, cookie: str, proof: str, state: str = "decide") -> dict[str, Any]:
    rows = review.get(f"/review/api/queue?state={state}", cookie, proof).json()["rows"]
    assert rows
    return rows[0]


def _confirmed(review: Review) -> bool:
    with review.service.session_factory() as session:
        inventory = session.scalars(select(InventoryRecordModel)).first()
        assert inventory is not None
        intent = ReviewerDecisionRepository(session).track(int(inventory.id)).intent
    return intent is not None and intent.kind == "keep" and intent.document.get(CONFIRMED_KEY)


def test_approve_with_every_change_kept_is_approve_as_is(review: Review) -> None:
    _date_the_file(review, release_date="1987-12-05")
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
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
    assert _confirmed(review)
    assert review.seeded.source_path.read_bytes() == before
    assert str(ID3(review.seeded.source_path)["TDRC"].text[0]) == _FILE_DATE
    remaining = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"]
    assert row["ref"] not in [item["ref"] for item in remaining]


def test_bulk_approve_of_rows_that_change_nothing_approves_them_as_they_are(
    review: Review,
) -> None:
    service = review.service
    service.update_settings({"path_update_mode": "keep_current"})
    with service.session_factory.begin() as session:
        inventory = session.scalars(select(InventoryRecordModel)).first()
        candidate = session.get(IdentificationCandidateModel, review.seeded.candidate_id)
        assert inventory is not None and candidate is not None
        # The proposal now says what the file says.
        for field in ("title", "artist", "album", "genre"):
            setattr(candidate, field, getattr(inventory, field))
        candidate.release_date = inventory.date
        candidate.original_release_date = None
    cookie, proof = review.sign_in()
    # Such a proposal asks for nothing, so it's under All and not under Needs review.
    assert not review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"]
    row = _row(review, cookie, proof, "all")

    preview = review.post(
        "/review/api/bulk/preview", {"action": "approve", "refs": [row["ref"]]}, cookie, proof
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["as_is"] is True
    assert preview.json()["date_change_count"] == 0
    assert preview.json()["date_choice"] is None
    assert not preview.json()["date_summary"]
    done = review.post("/review/api/bulk/commit", {"token": preview.json()["token"]}, cookie, proof)

    assert done.status_code == 200, done.text
    assert done.json()["result"] == "approved" and done.json()["left_out"] == []
    assert _confirmed(review)
