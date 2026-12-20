"""Third verification (0.8.65, Review comparisons): an approval recorded before the upgrade
with a bare year, applied through the server without approving again. Synthetic UAT seed."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from tests.unit.automation.test_rv1_probe_server_dates import _FILE_DATE, _seed

from beatneat.audio.media import inspect_media
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)


def test_apply_of_a_pre_upgrade_bare_year_approval_writes_what_the_row_shows(
    tmp_path: Path,
) -> None:
    """The row of a pre-upgrade approval shows the file's fuller date as what will be recorded.
    The owner presses Apply (the server holds the writing role). Apply must write that date, or
    refuse and say plainly that the track has to be approved again; never the bare year."""

    seeded, service = _seed(tmp_path, "rv4-legacy-year-apply")
    path = seeded.source_path
    try:
        with service.session_factory.begin() as session:
            review = IdentificationReviewRepository(session)
            candidate = review.list_current_candidates(path, limit=1)[0]
            review.approve_candidates(
                (ReviewDecisionTarget(path, candidate.id),),
                values_by_candidate={
                    candidate.id: ReviewDecisionValues(
                        title=candidate.title,
                        artist=candidate.artist,
                        album=candidate.album,
                        date="1987",
                        genre=None,
                        composer=None,
                        producer=None,
                        publisher=None,
                        keep_current_filename=True,
                    ),
                },
            )
            recorded = review.get_approved_decision(path, candidate.id)
            assert recorded is not None
            table = ReviewDecisionModel.__table__
            fields = dict(
                session.execute(select(table).where(table.c.id == recorded.id)).mappings().one()
            )
            fields.pop("sequence")
            session.execute(
                table.insert().values(**{**fields, "id": str(uuid4()), "review_choices_json": None})
            )
            row = review.get_queue_item(path)
        assert row is not None and row.proposed_date == _FILE_DATE
        preview = service.preview_review_apply(path, candidate.id)
        assert preview["manifest"]["managed_values"]["date"] == _FILE_DATE
        refusal = ""
        try:
            service.execute_review_apply(
                path,
                candidate.id,
                confirmation_id=preview["confirmation_id"],
                synchronize_plex=False,
            )
        except Exception as error:
            refusal = str(error)
        written = inspect_media(path).metadata.date
    finally:
        service.close()
    assert written != "1987", written
    # Either it was written as shown, or the refusal tells the owner what to do.
    assert (written == _FILE_DATE and not refusal) or "approve" in refusal.casefold(), refusal
    # And the row itself said so before the owner pressed Apply.
    assert not refusal or "approve" in (row.reason or "").casefold(), (refusal, row.reason)
