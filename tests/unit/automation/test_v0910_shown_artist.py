"""0.9.10: approving several tracks records the artist exactly as Review showed it.

Review's list and details name the artist in the spelling an approval writes: your own pick, then
the band's preferred spelling, then research's. Every way to approve several tracks records that
name. When your pick changes between showing and approving, the track stays in Review and the
answer says why. A track where only the spelling would differ stays out of Review, as before.
Invented names and synthetic files only.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update
from tests.unit.automation.test_review_bulk_approval import _add_proposals
from tests.unit.automation.test_rv1_probe_server_dates import _seed

from beatneat.application.release_policy import ORIGINAL_ALBUM_VERIFICATION_MARKER
from beatneat.application.review_rows import respelled_artist, review_field_pairs
from beatneat.automation.review_bulk_approval import ReviewBulkApproval
from beatneat.automation.service import AutomationService
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.domain.identification import ReviewQueueItem

RESEARCHED = "Neon Atlas"
LISTED = "Atlas of Neon"
PICK = "NEON Atlas"
SONGS = 3


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded, opened = _seed(
        tmp_path,
        "shown-artist",
        artist=RESEARCHED,
        album_artist=RESEARCHED,
        query_summary=ORIGINAL_ALBUM_VERIFICATION_MARKER,
    )
    _add_proposals(opened, SONGS - 1)
    for row in _rows(opened):  # an approval of one track reads its file
        if Path(row.path) != seeded.source_path:
            shutil.copy2(seeded.source_path, row.path)
    yield opened
    opened.close()


def _rows(service: AutomationService) -> list[ReviewQueueItem]:
    with service.session_factory() as session:
        return IdentificationReviewRepository(session).list_full_queue(undecided_only=True)


def _recorded(service: AutomationService) -> list[str]:
    with service.session_factory() as session:
        return list(session.scalars(select(ReviewDecisionModel.proposed_artist)))


def _one_by_one(service: AutomationService) -> dict[str, Any]:
    for row in _rows(service):
        service.approve(Path(row.path), row.top_candidate_id)
    return {}


def _without_what_was_shown(service: AutomationService) -> dict[str, Any]:
    targets = tuple(ReviewDecisionTarget(Path(r.path), r.top_candidate_id) for r in _rows(service))
    with service.session_factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidates(targets)
    return {}


def _all(service: AutomationService) -> dict[str, Any]:
    return service.approve_all()


def _all_confirmed(service: AutomationService) -> dict[str, Any]:
    approvals = ReviewBulkApproval(service)
    preview = approvals.preview()
    return {**preview, **approvals.record(preview["confirmation_id"])}


WAYS: dict[str, Callable[[AutomationService], dict[str, Any]]] = {
    "one by one": _one_by_one,
    "several": _without_what_was_shown,
    "all": _all,
    "all, confirmed": _all_confirmed,
}


@pytest.mark.parametrize("way", WAYS.values(), ids=WAYS.keys())
@pytest.mark.parametrize(
    ("pair", "pick", "expected"),
    [
        (False, None, RESEARCHED),
        (True, None, LISTED),
        (False, PICK, PICK),
        (True, PICK, PICK),
        # The other name of the pair as your own pick.
        (True, RESEARCHED, RESEARCHED),
    ],
    ids=["research", "pair", "pick", "pair and pick", "pick of the pair's other name"],
)
def test_what_is_recorded_is_what_review_shows(
    service: AutomationService,
    way: Callable[[AutomationService], dict[str, Any]],
    pair: bool,
    pick: str | None,
    expected: str,
) -> None:
    if pair:
        service.update_settings({"artist_name_preferred_spellings": f"{RESEARCHED} = {LISTED}"})
    if pick:
        service.set_artist_name_override(pick)
    rows = _rows(service)
    assert [row.proposed_artist for row in rows] == [expected] * SONGS
    # The details of one row (the browser shows these pairs) name the same artist.
    with service.session_factory() as session:
        repository = IdentificationReviewRepository(session)
        detail = repository.get_queue_item(Path(rows[0].path))
        assert detail is not None
        shown = {name: proposed for name, _current, proposed in review_field_pairs(detail)}
        assert shown["artist"] == expected
        spelled = repository.preview_artist_spelling(Path(detail.path), detail.top_candidate_id)
        assert spelled == expected
    example = respelled_artist(rows)
    assert example == (None if expected == RESEARCHED else (expected, SONGS))

    result = way(service)

    assert _recorded(service) == [expected] * SONGS
    assert result.get("left_out", []) == []
    if "proposal_count" in result:
        assert (result["respelled_artist"], result["respelled_artist_count"]) == (
            example or (None, 0)
        )


def test_a_pick_made_after_review_was_read_leaves_the_track_in_review(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = IdentificationReviewRepository.list_full_queue

    def then_pick(repository: IdentificationReviewRepository, **options: Any) -> Any:
        rows = read(repository, **options)
        monkeypatch.undo()
        service.set_artist_name_override(PICK)
        return rows

    monkeypatch.setattr(IdentificationReviewRepository, "list_full_queue", then_pick)
    result = service.approve_all()

    assert result["approved"] == 0 and _recorded(service) == []
    assert len(result["left_out"]) == SONGS
    assert {row["reason"] for row in result["left_out"]} == {"artist_pick_reapproval"}
    assert result["left_out"][0]["message"] == (
        f'Review showed "{RESEARCHED}" for this artist, but approving it now would write '
        f'"{PICK}". Look at the track again, then approve it.'
    )
    # Shown again with the new pick, they are approved with it.
    assert service.approve_all()["approved"] == SONGS
    assert _recorded(service) == [PICK] * SONGS


def test_a_pick_taken_back_after_the_question_leaves_the_track_in_review(
    service: AutomationService,
) -> None:
    saved = service.set_artist_name_override(PICK)
    approvals = ReviewBulkApproval(service)
    preview = approvals.preview()
    assert (preview["respelled_artist"], preview["respelled_artist_count"]) == (PICK, SONGS)
    service.remove_artist_name_override(saved["identity_id"])
    result = approvals.record(preview["confirmation_id"])
    assert (result["approved"], result["changed"]) == (0, SONGS)
    assert {row["path"] for row in result["left_out"]} == set(result["changed_tracks"])
    assert {row["reason"] for row in result["left_out"]} == {"artist_pick_reapproval"}
    assert _recorded(service) == []


def test_later_pick_keeps_the_approved_spelling_in_both_credits(service: AutomationService) -> None:
    row = _rows(service)[0]
    path = Path(row.path)
    service.approve(path, row.top_candidate_id, lock_filename=True)
    service.set_artist_name_override(PICK)
    shown = service._review_queue_item(path)
    preview = service.preview_review_apply(path, row.top_candidate_id)
    values = preview["manifest"]["managed_values"]
    assert shown is not None
    assert values["artist"] == values["album_artist"] == RESEARCHED
    assert shown.proposed_artist == shown.proposed_album_artist == RESEARCHED


def test_only_the_changed_artist_is_left_out(service: AutomationService) -> None:
    rows = _rows(service)
    with service.session_factory.begin() as session:
        session.execute(
            update(IdentificationCandidateModel)
            .where(IdentificationCandidateModel.id == rows[0].top_candidate_id)
            .values(artist="Quiet Fox", album_artist="Quiet Fox")
        )
    rows = _rows(service)
    service.set_artist_name_override("QUIET Fox")
    left_out: list[tuple[Path, str]] = []
    with service.session_factory.begin() as session:
        approved = IdentificationReviewRepository(session).approve_candidates(
            tuple(ReviewDecisionTarget(Path(row.path), row.top_candidate_id) for row in rows),
            shown_artists={row.top_candidate_id: row.proposed_artist for row in rows},
            left_out=left_out,
        )
    assert approved == SONGS - 1 and _recorded(service) == [RESEARCHED] * (SONGS - 1)
    assert [path for path, _why in left_out] == [
        Path(row.path) for row in rows if row.proposed_artist == "Quiet Fox"
    ]


def test_a_track_where_only_the_spelling_differs_stays_out_of_review(
    service: AutomationService,
) -> None:
    """Respelling the Library's own files is the work of Artist names. (An album artist in another
    spelling already brought its track into Review; here that is someone else.)"""

    fields = ("title", "artist", "album", "album_artist", "date", "genre")
    with service.session_factory.begin() as session:
        for candidate in session.scalars(select(IdentificationCandidateModel)):
            track = session.get(InventoryRecordModel, candidate.inventory_record_id)
            assert track is not None
            track.artist, track.album_artist = RESEARCHED, "Quiet Fox"
            for name in fields[:4]:
                setattr(candidate, name, getattr(track, name))
            candidate.release_date = candidate.original_release_date = track.date
            candidate.genre = None
            candidate.release_track_number = candidate.release_track_total = None
            candidate.release_disc_number = candidate.release_disc_total = None
    before = [(row.effective_change_state, row.proposed_artist) for row in _rows(service)]
    service.set_artist_name_override(PICK)
    rows = _rows(service)
    assert [(row.effective_change_state, row.proposed_artist) for row in rows] == before
    assert set(before) == {("no_changes", RESEARCHED)}
    assert service.approve_all()["approved"] == 0
