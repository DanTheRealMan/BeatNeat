"""Review probe (0.8.65, Review comparisons): Review in a browser and the file's fuller date.

A row shown as unchanged must write nothing. The synthetic UAT seed only.
"""

from __future__ import annotations

from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TPE1, TPE2
from sqlalchemy import select
from tests.unit.automation.test_rv1_probe_server_dates import _OWNER_CASES

from beatneat.application.review_rows import REVIEW_FIELD_LABELS
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)

from .conftest import Review

pytestmark = pytest.mark.allow_loopback

_FILE_DATE = "1987-11-01"


def _date_the_file(review: Review, **candidate_values: object) -> None:
    path = review.seeded.source_path
    tags = ID3(path)
    tags.setall("TDRC", [TDRC(encoding=3, text=[_FILE_DATE])])
    tags.save(path)
    stat = path.stat()
    with review.service.session_factory.begin() as session:
        inventory = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.size_bytes = stat.st_size
        inventory.modified_time_ns = stat.st_mtime_ns
        inventory.date = _FILE_DATE
        candidate.provider = "musicbrainz-deep-research"
        candidate.release_date = "1987"
        candidate.original_release_date = "1987"
        for name, value in candidate_values.items():
            setattr(candidate, name, value)
    review.runtime.model.revision.bump()


def _date_row(detail: dict[str, Any]) -> dict[str, Any]:
    return next(field for field in detail["fields"] if field["label"] == "Date")


def test_keep_names_survive_identical_labels_and_an_already_loaded_page(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    _date_the_file(review, release_date="1987-12-05")
    cookie, proof = review.sign_in()
    row = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"][0]
    route = f"/review/api/rows/{row['ref']}"
    old = review.get(route, cookie, proof).json()
    # The old script maps English labels to names and posts those names with its precondition.
    assert _date_row(old)["date_proposed"] == "1987-12-05"
    body = {"ref": row["ref"], "action": "approve", "precondition": old["precondition"]}
    for name in REVIEW_FIELD_LABELS:
        monkeypatch.setitem(REVIEW_FIELD_LABELS, name, "Glimble")
    detail = review.get(route, cookie, proof).json()
    fields = {field["name"]: field for field in detail["fields"]}
    assert fields.keys() == REVIEW_FIELD_LABELS.keys()
    assert fields["date"]["date_proposed"] == "1987-12-05"
    assert all(field["label"] == "Glimble" for field in detail["fields"])
    assert all(field["name"] == "album_artist" for field in detail["album_artist_keeps"].values())
    for unknown in ("Glimble", "Album artist", "constructor", "__proto__"):
        refused = review.post(
            "/review/api/decide", {**body, "keep": ["title", unknown]}, cookie, proof
        )
        assert refused.status_code == 400 and refused.json()["error"] == "keep"
    approved = review.post("/review/api/decide", {**body, "keep": ["date"]}, cookie, proof)
    assert approved.status_code == 200, approved.text
    with review.service.session_factory() as session:
        assert session.scalar(select(ReviewDecisionModel.proposed_date)) == _FILE_DATE


def test_the_browser_writes_no_date_it_showed_as_unchanged(review: Review) -> None:
    _date_the_file(review)
    cookie, proof = review.sign_in()
    row = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"][0]
    detail = review.get(f"/review/api/rows/{row['ref']}", cookie, proof).json()
    shown = _date_row(detail)
    # The Date row reads unchanged, so the page draws no Keep box for it ...
    assert shown["changes"] is False and shown["proposed"] == _FILE_DATE
    approved = review.post(
        "/review/api/decide",
        {"ref": row["ref"], "action": "approve", "precondition": detail["precondition"]},
        cookie,
        proof,
    )
    assert approved.status_code == 200, approved.text
    with review.service.session_factory() as session:
        recorded = session.scalar(
            select(ReviewDecisionModel.proposed_date).order_by(ReviewDecisionModel.sequence.desc())
        )
    # ... and the approval it records must not change the date.
    assert recorded == _FILE_DATE


@pytest.mark.parametrize("keep", [False, True])
def test_the_browser_shows_both_dates_when_a_source_gives_another_day(
    review: Review, keep: bool
) -> None:

    _date_the_file(review, release_date="1987-12-05")
    cookie, proof = review.sign_in()
    row = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"][0]
    detail = review.get(f"/review/api/rows/{row['ref']}", cookie, proof).json()
    shown = _date_row(detail)
    assert shown["now"] == _FILE_DATE
    assert shown["proposed"] == "1987-12-05"
    assert shown["changes"] is True
    assert shown["keep_checked"] is False
    approved = review.post(
        "/review/api/decide",
        {
            "ref": row["ref"],
            "action": "approve",
            "precondition": detail["precondition"],
            "keep": ["date"] if keep else [],
        },
        cookie,
        proof,
    )
    assert approved.status_code == 200, approved.text
    with review.service.session_factory() as session:
        recorded = session.scalar(
            select(ReviewDecisionModel.proposed_date).order_by(ReviewDecisionModel.sequence.desc())
        )
    assert recorded == (_FILE_DATE if keep else "1987-12-05")


@pytest.mark.parametrize(("proposed", "expected"), _OWNER_CASES)
def test_browser_bulk_preview_counts_dates_and_uses_the_proposal(
    review: Review, proposed: str, expected: str
) -> None:
    _date_the_file(review, release_date=proposed, original_release_date=proposed)
    cookie, proof = review.sign_in()
    row = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"][0]
    preview = review.post(
        "/review/api/bulk/preview", {"action": "approve", "refs": [row["ref"]]}, cookie, proof
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["date_change_count"] == int(expected != _FILE_DATE)
    assert data["date_choice"] == "proposed"
    assert ("uses the proposed date" in data["date_summary"]) is (expected != _FILE_DATE)
    recorded = review.post("/review/api/bulk/commit", {"token": data["token"]}, cookie, proof)
    assert recorded.status_code == 200, recorded.text
    with review.service.session_factory() as session:
        date = session.scalar(
            select(ReviewDecisionModel.proposed_date).order_by(ReviewDecisionModel.sequence.desc())
        )
    assert date == expected


def test_browser_album_artist_follows_the_exact_apply_plan(review: Review) -> None:
    _date_the_file(review, artist="The Glass Harbor", album_artist=None)
    cookie, proof = review.sign_in()
    row = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"][0]
    detail = review.get(f"/review/api/rows/{row['ref']}", cookie, proof).json()
    album_artist = next(field for field in detail["fields"] if field["label"] == "Album artist")
    assert album_artist["changes"] is True
    assert album_artist["proposed"] == "The Glass Harbor"
    approved = review.post(
        "/review/api/decide",
        {"ref": row["ref"], "action": "approve", "precondition": detail["precondition"]},
        cookie,
        proof,
    )
    assert approved.status_code == 200, approved.text
    path = review.seeded.source_path
    candidate = review.service._review_queue_item(path)
    assert candidate is not None
    preview = review.service.preview_review_apply(path, candidate.top_candidate_id)
    assert preview["manifest"]["managed_values"]["album_artist"] == album_artist["proposed"]


@pytest.mark.parametrize(
    ("keep", "choice", "expected"),
    [
        (["album"], "album", "Various Artists"),
        (["artist"], "artist", "Copper Lines"),
        (["album", "artist"], "both", "Various Artists"),
        (["album_artist"], "album_artist", "Various Artists"),
    ],
)
def test_browser_card_album_artist_keeps_match_apply_before_approval(
    review: Review, keep: list[str], choice: str, expected: str
) -> None:
    path = review.seeded.source_path
    tags = ID3(path)
    tags.setall("TPE1", [TPE1(encoding=3, text=["Copper Lines"])])
    tags.setall("TPE2", [TPE2(encoding=3, text=["Various Artists"])])
    tags.setall("TALB", [TALB(encoding=3, text=["Harbor Songs"])])
    tags.save(path)
    stat = path.stat()
    with review.service.session_factory.begin() as session:
        inventory = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        candidate = session.get(IdentificationCandidateModel, review.seeded.candidate_id)
        assert inventory is not None and candidate is not None
        inventory.size_bytes = stat.st_size
        inventory.modified_time_ns = stat.st_mtime_ns
        inventory.artist = "Copper Lines"
        inventory.album_artist = "Various Artists"
        inventory.album = "Harbor Songs"
        candidate.artist = "The Glass Harbor"
        candidate.album_artist = None
        candidate.album = "The Glass Harbor LP"
    review.runtime.model.revision.bump()

    cookie, proof = review.sign_in()
    row = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"][0]
    detail = review.get(f"/review/api/rows/{row['ref']}", cookie, proof).json()
    base = next(field for field in detail["fields"] if field["label"] == "Album artist")
    assert base["proposed"] == "The Glass Harbor"
    assert detail["album_artist_keeps"][choice]["proposed"] == expected

    approved = review.post(
        "/review/api/decide",
        {
            "ref": row["ref"],
            "action": "approve",
            "precondition": detail["precondition"],
            "keep": keep,
        },
        cookie,
        proof,
    )
    assert approved.status_code == 200, approved.text
    preview = review.service.preview_review_apply(path, review.seeded.candidate_id)
    assert preview["manifest"]["managed_values"]["album_artist"] == expected
