"""0.8.65 verification: an Apply's confirmation seals the saved covers its preview listed.

The rulings (bus 0166, M1 and M2; 0167, the withdraw field), one test per rule:

* the execute writes exactly the covers the confirmed preview listed, read from the confirmation
  when the call names none; a cover saved after the preview is never written there;
* ``withdraw_saved_cover_decisions`` (Keep this cover at the click): each must be one the
  preview listed, none may also be written, and a withdrawn cover is revoked before the tags and
  never becomes owed;
* an Apply's Undo puts back the saved cover it embedded first, and names one changed since;
* ``review.approve_as_is`` confirms tracks as they are through the writer.

The fixtures are the part's own (``test_v0865_saved_cover_server_writes``). Invented names only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _IMAGE,
    _ORIGINAL,
    _PNG,
    _approve_with_cover,
    _chosen_cover,
    _cover,
    _waits,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.application.saved_covers import saved_cover_for
from beatneat.automation.api import create_api_app
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository


def _execute(service: AutomationService, seeded: Any, **extra: Any) -> dict[str, Any]:  # noqa: F811
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    return service.invoke(
        "review.apply.execute",
        {
            "path": str(seeded.source_path),
            "candidate_id": seeded.candidate_id,
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
            **extra,
        },
    )


# -- M1: the confirmation binds the covers its preview listed --------------------------------


def test_the_confirmation_binds_the_listed_covers(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    decision_id = _approve_with_cover(service, seeded)
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    # The plain write's own confirmation is not this preview's: the covers are bound in.
    service.update_settings({"embed_artwork": False})
    without = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    service.update_settings({"embed_artwork": True})
    assert preview["saved_covers"][0]["decision_id"] == decision_id
    assert without["saved_covers"] == []
    assert preview["confirmation_id"] != without["confirmation_id"]

    # Left out, the listed covers are read from the confirmation and written.
    result = _execute(service, seeded)

    assert result["saved_covers"]["embedded_count"] == 1
    assert _cover(Path(result["target_path"])) == _PNG


def test_a_cover_replaced_after_a_preview_that_listed_one_refuses_the_apply(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """The preview listed a cover; another replaced it before the execute, which names none:
    the confirmation matches neither, so nothing is written, and the reason says why."""

    _approve_with_cover(service, seeded)
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    service.invoke(
        "review.approve",
        {
            "path": str(seeded.source_path),
            "candidate_id": seeded.candidate_id,
            "cover": {**_chosen_cover(service), "image_url": "https://example.invalid/new"},
        },
    )

    with pytest.raises(ValueError, match="A saved cover it listed may have changed"):
        service.invoke(
            "review.apply.execute",
            {
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "confirmation_id": preview["confirmation_id"],
                "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
            },
        )
    assert _cover(seeded.source_path) == _ORIGINAL


# -- 0167: withdraw_saved_cover_decisions, one test per rule ---------------------------------


def test_a_withdrawn_cover_must_be_one_the_preview_listed(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    _approve_with_cover(service, seeded)

    with pytest.raises(ValueError, match="did not list that saved cover"):
        _execute(service, seeded, withdraw_saved_cover_decisions=["0" * 32])
    assert _cover(seeded.source_path) == _ORIGINAL


def test_a_cover_cannot_be_both_written_and_withdrawn(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    decision_id = _approve_with_cover(service, seeded)

    with pytest.raises(ValueError, match="both written and withdrawn"):
        _execute(
            service,
            seeded,
            saved_cover_decisions=[decision_id],
            withdraw_saved_cover_decisions=[decision_id],
        )
    assert _cover(seeded.source_path) == _ORIGINAL


def test_a_withdrawn_cover_is_revoked_with_the_apply_and_never_owed(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    decision_id = _approve_with_cover(service, seeded)

    result = _execute(service, seeded, withdraw_saved_cover_decisions=[decision_id])

    target = Path(result["target_path"])
    assert _cover(target) == _ORIGINAL
    assert not _waits(service, decision_id)
    with service.session_factory() as session:
        decision = ReviewerDecisionRepository(session).get(decision_id)
        assert decision is not None and decision.status == "revoked"
        assert owed_saved_covers(session) == []
        assert saved_cover_for(session, target) is None
    assert service.invoke("review.saved_covers.catch_up", {})["status"] == "nothing_owed"
    assert service.invoke("review.saved_covers.preview", {})["owed_count"] == 0


def test_bulk_apply_withdraws_the_cover_named_and_writes_the_rest(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    decision_id = _approve_with_cover(service, seeded)
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    service.approve(second, candidate)
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    preview = service.invoke("review.apply.bulk_preview", {"selections": selections})
    arguments: dict[str, Any] = {
        "selections": selections,
        "confirmation_id": preview["confirmation_id"],
        "withdraw_saved_cover_decisions": [decision_id],
    }
    for key in ("source_removal_confirmation_id", "playlist_exception_confirmation_id"):
        if preview.get(key):
            arguments[key] = preview[key]

    result = service.invoke("review.apply.bulk_execute", arguments)

    assert result["saved_covers"]["embedded_count"] == 0
    assert not _waits(service, decision_id)
    with service.session_factory() as session:
        assert owed_saved_covers(session) == []


@pytest.mark.allow_loopback  # the test client's event loop
def test_the_withdraw_field_reaches_the_server_over_http(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    decision_id = _approve_with_cover(service, seeded)
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    with TestClient(create_api_app(service, api_token="test-token")) as client:
        answer = client.post(
            "/v1/review/apply/execute",
            headers={"Authorization": "Bearer test-token"},
            json={
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "confirmation_id": preview["confirmation_id"],
                "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
                "withdraw_saved_cover_decisions": [decision_id],
            },
        )

    assert answer.status_code == 200, answer.text
    assert not _waits(service, decision_id)


# -- M2: one Undo restores the tags and the cover the Apply embedded ---------------------------


def test_the_apply_undo_puts_back_its_saved_cover_and_the_cover_waits_again(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    _approve_with_cover(service, seeded)
    before = seeded.source_path.read_bytes()
    result = _execute(service, seeded)
    assert result["saved_covers"]["embedded_count"] == 1

    undone = service.invoke("review.undo", {"operation_id": result["operation_id"]})

    assert seeded.source_path.read_bytes() == before
    assert [item["operation_id"] for item in undone["saved_covers_undone"]] == [
        result["saved_covers"]["embedded"][0]["operation_id"]
    ]
    with service.session_factory() as session:
        saved = saved_cover_for(session, seeded.source_path, candidate_id=seeded.candidate_id)
        # Back with its approval, waiting for an Apply; not owed by the undone one.
        assert saved is not None
        assert owed_saved_covers(session) == []


def test_the_apply_undo_names_a_cover_changed_since_and_changes_nothing(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    _approve_with_cover(service, seeded)
    result = _execute(service, seeded)
    target = Path(result["target_path"])
    # Another program changed the file (and so its cover) after the cover write.
    target.write_bytes(target.read_bytes() + b"\x00")
    changed = target.read_bytes()

    with pytest.raises(ValueError, match="changed since it was written"):
        service.invoke("review.undo", {"operation_id": result["operation_id"]})

    assert target.read_bytes() == changed


def test_the_batch_undo_puts_back_the_saved_cover_it_embedded_with_the_tags(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    _approve_with_cover(service, seeded)
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    service.approve(second, candidate)
    before = {path: path.read_bytes() for path in (seeded.source_path, second)}
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    preview = service.invoke("review.apply.bulk_preview", {"selections": selections})
    arguments: dict[str, Any] = {
        "selections": selections,
        "confirmation_id": preview["confirmation_id"],
    }
    for key in ("source_removal_confirmation_id", "playlist_exception_confirmation_id"):
        if preview.get(key):
            arguments[key] = preview[key]
    applied = service.invoke("review.apply.bulk_execute", arguments)
    assert applied["saved_covers"]["embedded_count"] == 1

    undone = service.invoke("review.bulk_undo", {"operation_id": applied["operation_id"]})

    # One Undo: the cover first, then every member's tags; before, the cover blocked it.
    assert len(undone["saved_covers_undone"]) == 1
    for path, data in before.items():
        assert path.read_bytes() == data, path.name


# -- H4: Approve as is through the writer -----------------------------------------------------


def test_approve_as_is_through_the_server_confirms_the_track_as_it_is(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    answer = service.invoke(
        "review.approve_as_is",
        {"selections": [{"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}]},
    )

    assert answer["confirmed"] == [str(seeded.source_path.absolute())]
    with service.session_factory() as session:
        inventory = session.query(InventoryRecordModel).one()
        assert inventory.review_state == "not_ready"
        intent = ReviewerDecisionRepository(session).track(int(inventory.id)).intent
        assert intent is not None and intent.kind == "keep"


def test_approve_as_is_of_several_leaves_out_and_names_one_that_changes_something(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")

    answer = service.invoke(
        "review.approve_as_is",
        {
            "selections": [
                {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
                {"path": str(second), "candidate_id": candidate},
            ]
        },
    )

    # The invented proposals change the title, so neither is confirmed; each is named.
    assert answer["confirmed"] == []
    assert {Path(item["path"]).name for item in answer["left_out"]} == {
        seeded.source_path.name,
        second.name,
    }
    assert all(item["reason"] for item in answer["left_out"])
    assert answer["cancelled"] is False


def test_approve_as_is_of_several_stops_between_tracks_when_cancelled(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    asked: list[int] = []

    answer = service.approve_as_is(
        [(seeded.source_path, seeded.candidate_id), (second, candidate)],
        is_cancelled=lambda: bool(asked.append(1)) or len(asked) > 1,
        progress=lambda _done, _total, _text: None,
    )

    assert answer["cancelled"] is True
    assert answer["confirmed_count"] + answer["left_out_count"] == 1


def test_a_pending_picture_names_the_cover_its_approval_waits_for(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    arguments = {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}
    service.invoke("review.approve", {**arguments, "pending_cover_url": _IMAGE.image_url})
    service.invoke("review.approve", {**arguments, "keep_current_cover": True})

    late = service.invoke(
        "review.saved_covers.save", {**arguments, "cover": _chosen_cover(service)}
    )

    assert late["saved"] is False
