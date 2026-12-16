"""0.8.65 third verification, on the joined code (head 53f44bb8b): server-route probes.

Two parts write covers now (the saved covers of Review approvals, and the cover a desktop
Apply confirmed at its click). These probes ask again: is a cover ever written that no
confirmation listed, written twice, or written into a file that is no longer what the confirmed
Apply left; what the app says about a cover after its Apply is undone; and whether Approve as
is keeps the file's date beside the new date rule.

They reuse the parts' own fixtures. Invented names and a seeded synthetic library only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from tests.unit.automation.test_rv1_probe_server_dates import _FILE_DATE, _seed
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_confirmations import _execute
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _ORIGINAL,
    _PNG,
    _apply_with_a_failed_cover,
    _apply_without_embedding,
    _approve_with_cover,
    _cover,
    _waits,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat.application import saved_cover_writes
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.application.saved_covers import saved_cover_for
from beatneat.automation.service import AutomationService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.reviewer_decision_repository import (
    CONFIRMED_KEY,
    ReviewerDecisionRepository,
)

# -- written twice ----------------------------------------------------------------------------


def test_write_them_now_does_not_write_a_cover_twice_after_a_lost_settlement(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cover Write them now wrote, whose record of it was lost (the process ended, or the
    database was busy: ``settle_written`` swallows that). The cover is in the file. Asked again,
    Write them now must settle it from that write's receipt, as a confirmed cover is settled,
    not write the same picture a second time; and the Apply's one Undo must still restore the
    file byte for byte."""

    before = seeded.source_path.read_bytes()
    decision_id, target = _apply_without_embedding(service, seeded)
    with service.session_factory() as session:
        (owed,) = owed_saved_covers(session)
    apply_operation = str(owed.apply_operation_id)

    def lose_settlement(*_arguments: object, **_keywords: object) -> bool:
        raise OSError("The synthetic process ended before settling its decision.")

    preview = service.invoke("review.saved_covers.preview", {})
    with monkeypatch.context() as simulation:
        simulation.setattr(saved_cover_writes, "settle_embedded", lose_settlement)
        service.invoke(
            "review.saved_covers.execute", {"confirmation_id": preview["confirmation_id"]}
        )
    assert _cover(target) == _PNG and _waits(service, decision_id)  # written, not recorded
    events = ArtworkTransactionEventStore(service.session_factory)
    history = events.list_recent()

    again = service.invoke("review.saved_covers.preview", {})
    if again.get("confirmation_id"):
        service.invoke("review.saved_covers.execute", {"confirmation_id": again["confirmation_id"]})

    assert events.list_recent() == history, "the same cover was written a second time"
    assert not _waits(service, decision_id)  # settled: it no longer reads as waiting
    service.invoke("review.undo", {"operation_id": apply_operation})
    assert seeded.source_path.read_bytes() == before


# -- the file the confirmed Apply left --------------------------------------------------------


def test_a_sealed_cover_always_names_the_file_its_apply_left(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ "Sealed" lets a start-up catch-up write a cover with nobody asked, so it must always
    come with the exact file to compare with. The track is renamed after its Apply (as a
    rename or a move by BeatNeat records it): the Apply's journal names the old path. The
    server's catch-up then leaves the cover for Write them now; a cover still marked sealed
    with no file on record would be written by the desktop's catch-up after only the weaker
    check against the Library's record (``ui/artwork_apply_controller._owed_saved_covers_read``
    takes every sealed cover)."""

    _decision_id, target = _apply_with_a_failed_cover(service, seeded, monkeypatch)
    renamed = target.with_name("Renamed Since.mp3")
    target.rename(renamed)
    service.scan(selected_files=[renamed])
    with service.session_factory() as session:
        owed = owed_saved_covers(session)

    assert all(saved.sealed_file is not None for saved in owed if saved.sealed), [
        (saved.path.name, saved.sealed, saved.sealed_file) for saved in owed
    ]


# -- an Apply that fails halfway --------------------------------------------------------------


def test_a_bulk_apply_that_stops_halfway_writes_no_cover_by_itself(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Bulk Apply stops at its second file ("The file already written stays written"). The
    first file's tags are applied; its saved cover, which the confirmation listed, was not
    written. From then on nothing writes it unattended: it is owed, the catch-up leaves it, and
    Write them now offers it and writes it once. The file that was not written owes nothing."""

    decision_id = _approve_with_cover(service, seeded)
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    untouched = second.read_bytes()
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    preview = service.invoke("review.apply.bulk_preview", {"selections": selections})
    assert len(preview["saved_covers"]) == 1
    arguments: dict[str, Any] = {
        "selections": selections,
        "confirmation_id": preview["confirmation_id"],
    }
    for key in ("source_removal_confirmation_id", "playlist_exception_confirmation_id"):
        if preview.get(key):
            arguments[key] = preview[key]
    calls: list[int] = []
    original = MetadataMutationExecutor.apply

    def failing_second(self: Any, *args: Any, **keywords: Any) -> Any:
        calls.append(1)
        if len(calls) >= 2:
            raise RuntimeError("an invented failure of the second member's tag write")
        return original(self, *args, **keywords)

    monkeypatch.setattr(MetadataMutationExecutor, "apply", failing_second)
    with pytest.raises(Exception, match="stays written"):
        service.invoke("review.apply.bulk_execute", arguments)
    monkeypatch.setattr(MetadataMutationExecutor, "apply", original)

    assert second.read_bytes() == untouched
    with service.session_factory() as session:
        owed = owed_saved_covers(session)
    assert [saved.decision_id for saved in owed] == [decision_id]
    first = owed[0].path
    assert _cover(first) == _ORIGINAL
    service.invoke("review.saved_covers.catch_up", {})
    if _cover(first) == _PNG:
        # Written by the catch-up: then it must have been sealed by the batch's confirmation.
        assert owed[0].sealed
    else:
        offered = service.invoke("review.saved_covers.preview", {})
        assert offered["owed_count"] == 1
        service.invoke(
            "review.saved_covers.execute", {"confirmation_id": offered["confirmation_id"]}
        )
    assert _cover(first) == _PNG and not _waits(service, decision_id)
    assert service.invoke("review.saved_covers.preview", {})["owed_count"] == 0


# -- after an Undo: what the app says ---------------------------------------------------------


def test_after_an_undo_the_row_does_not_say_a_cover_is_waiting_when_none_will_be_written(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """An Apply wrote its saved cover and is undone. The cover stays saved and nothing writes
    it (no catch-up, and Write them now offers none). The track's row must not read "Applied ·
    Cover waiting": the Apply is undone and no cover is waiting to be written."""

    _approve_with_cover(service, seeded)
    applied = _execute(service, seeded)
    service.invoke("review.undo", {"operation_id": applied["operation_id"]})

    assert _cover(seeded.source_path) == _ORIGINAL
    assert service.invoke("review.saved_covers.catch_up", {})["status"] == "nothing_owed"
    offered = service.invoke("review.saved_covers.preview", {})
    assert offered["owed_count"] == 0  # "No confirmed cover is waiting to be written."
    with service.session_factory() as session:
        assert saved_cover_for(session, seeded.source_path) is not None  # kept, as ruled

    page = service.invoke("review.queue.page", {"state": "all", "limit": 10})
    states = [str(row.get("state")) for row in page["rows"]]
    assert not any("Cover waiting" in state for state in states), states


# -- Approve as is beside the date rule -------------------------------------------------------


@pytest.mark.parametrize("proposed", ["1987", "1987-12", "1987-11-05", "1988"])
def test_approve_as_is_keeps_the_files_date_and_approve_all_leaves_the_song_alone(
    tmp_path: Path, proposed: str
) -> None:
    """The file says 1987-11-01; research proposes another date (or a coarser one). Approve as
    is through the server confirms the file's own date, writes nothing, and Approve all
    afterwards records nothing more for the song."""

    seeded, service = _seed(  # noqa: F811
        tmp_path, f"as-is-{proposed}", release_date=proposed, original_release_date=proposed
    )
    try:
        path = seeded.source_path
        before = path.read_bytes()

        answer = service.invoke(
            "review.approve_as_is",
            {"selections": [{"path": str(path), "candidate_id": seeded.candidate_id}]},
        )

        assert answer["confirmed_count"] == 1, answer
        assert path.read_bytes() == before

        def recorded() -> tuple[int, str | None, str | None, str | None, bool]:
            with service.session_factory() as session:
                inventory = session.scalar(select(InventoryRecordModel))
                assert inventory is not None
                count = session.scalar(select(func.count()).select_from(ReviewDecisionModel))
                newest = session.scalar(
                    select(ReviewDecisionModel.proposed_date).order_by(
                        ReviewDecisionModel.sequence.desc()
                    )
                )
                intent = ReviewerDecisionRepository(session).track(int(inventory.id)).intent
                kept = None if intent is None else intent.document.get("kept", {}).get("date")
                confirmed = bool(intent is not None and intent.document.get(CONFIRMED_KEY))
                return int(count or 0), newest, kept, inventory.review_state, confirmed

        count, approved_date, kept_date, state, confirmed = recorded()
        assert (approved_date, kept_date, state, confirmed) == (
            _FILE_DATE,
            _FILE_DATE,
            "not_ready",
            True,
        )

        everything = service.invoke("review.approve_all", {})

        assert recorded() == (count, _FILE_DATE, _FILE_DATE, "not_ready", True), everything
        assert path.read_bytes() == before
    finally:
        service.close()
