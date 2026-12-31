"""The user's edit has priority over pending research on every approval path."""

import pytest
from mutagen.id3 import ID3, TIT2
from tests.unit.automation.test_v08xp2_genre_repair import _copy
from tests.unit.automation.test_v08xp2_genre_repair import library as library

from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget


def _item(service, path):
    with service.session_factory() as session:
        return IdentificationReviewRepository(session).get_queue_item(path)


def _write(library, extra=()):
    seed, service = library
    path = _copy(service, seed, "Songs", "Rock", identify=True)
    service.update_settings(
        {"tag_editor_enabled": True, "backup_directory": str(seed.backup_directory)}
    )
    item = _item(service, path)
    track = TagEditTrack.model_validate(
        dict(
            inventory_id=item.inventory_record_id,
            path=str(path),
            actions=[
                dict(action="set", field="title", value="Second Pot of Tea"),
                dict(action="set", field="date", value="2007"),
                *extra,
            ],
        )
    )
    editor = TagEditorOperations(service)
    preview = editor.preview_tracks([track], source="editor")
    assert "confirmation_id" in preview, [row["reason"] for row in preview["refusals"]]
    result = editor.execute(preview["confirmation_id"], source="editor")
    assert result["written"] == 1
    return service, path, result


@pytest.mark.parametrize("route", ["many", "full_auto", "api"])
def test_own_words_win(library, route):
    service, path, _ = _write(library)
    item = _item(service, path)
    target = ReviewDecisionTarget(path, item.top_candidate_id)
    if route == "api":
        service.approve(path, item.top_candidate_id)
    else:
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).approve_candidates(
                (target,), origin="manual" if route == "many" else route
            )
    with service.session_factory() as session:
        record = IdentificationReviewRepository(session).get_approved_decision(
            path, item.top_candidate_id
        )
        assert record.proposed_title == "Second Pot of Tea"
        assert record.proposed_date == "2007"
    assert set(dict(item.own_edits)) == {"title", "date"}


@pytest.mark.parametrize("undo", [True, False])
def test_undo_or_outside_change_releases_only_the_changed_fields(library, undo):
    service, path, result = _write(library)
    assert set(dict(_item(service, path).own_edits)) == {"title", "date"}
    if undo:
        service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    else:
        tags = ID3(path)
        tags.add(TIT2(encoding=3, text=["Different title"]))
        tags.save(path)
        service.scan(selected_files=[path])
    assert set(dict(_item(service, path).own_edits)) == (set() if undo else {"date"})


def test_single_release_is_deliberate(library):
    from beatneat.db.review_repository import ReviewDecisionValues

    service, path, _ = _write(library)
    item = _item(service, path)
    target = ReviewDecisionTarget(path, item.top_candidate_id)
    values = ReviewDecisionValues(
        item.proposed_title, item.proposed_artist, None, None, None, None, None, None
    )
    with service.session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.approve_candidates(
            (target,),
            values_by_candidate={item.top_candidate_id: values},
            released=frozenset({"title"}),
        )
        decision = review.get_approved_decision(path, item.top_candidate_id)
        assert decision.proposed_title == item.proposed_title
        assert decision.proposed_date == "2007"


def test_only_hand_changes_are_already_so(library):
    from beatneat.application.review_rows import review_item_has_metadata_changes
    from beatneat.db.models import InventoryRecordModel

    service, path, _ = _write(library)
    item = _item(service, path)
    with service.session_factory.begin() as session:
        row = session.get(InventoryRecordModel, item.inventory_record_id)
        row.artist = item.proposed_artist
        row.album = item.proposed_album
        row.album_artist = item.proposed_album_artist
        row.genre = item.proposed_genre
        if item.proposed_positions:
            row.track_number, row.track_total, row.disc_number, row.disc_total = (
                item.proposed_positions
            )
    item = _item(service, path)
    assert item.review_state != "required"
    assert not review_item_has_metadata_changes(item)


def test_auto_keeps_album_artist_and_track_during_apply(library):
    from tests.unit.automation.test_v0861_repair_on_apply import _apply

    service, path, _ = _write(
        library,
        [
            dict(action="set", field="album_artist", value="The Tea Set"),
            dict(action="set", field="track_number", value="4"),
            dict(action="set", field="track_total", value="9"),
        ],
    )
    item = _item(service, path)
    assert {"album_artist", "track"} <= set(dict(item.own_edits))
    with service.session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.approve_candidates(
            (ReviewDecisionTarget(path, item.top_candidate_id),), origin="full_auto"
        )
    _apply(service, path, item.top_candidate_id)
    tags = ID3(path)
    assert str(tags["TIT2"]) == "Second Pot of Tea"
    assert str(tags["TPE2"]) == "The Tea Set"
    assert str(tags["TRCK"]).split("/")[0] == "4"
    assert str(tags["TDRC"]) == "2007"


def test_custom_review_value_is_kept_only_while_written(library):
    from tests.unit.automation.test_v0861_repair_on_apply import _apply

    from beatneat.db.models import InventoryRecordModel
    from beatneat.db.own_edits import own_edits

    seed, service = library
    path = seed.source_path
    key = _item(service, path).inventory_record_id

    def kept():
        with service.session_factory() as session:
            song = session.get(InventoryRecordModel, key)
            return dict(own_edits(session, [song]).get(key, ()))

    approval = service.approve_values(path, title="Custom name", evidence_note="My choice")
    assert not kept()
    result = _apply(service, path, approval["candidate_id"])
    assert "title" in kept()
    service.undo_review_apply(result["operation_id"])
    assert not kept()


def test_rule_based_genre_is_not_a_personal_choice(library):
    seed, service = library
    path = _copy(service, seed, "Songs", "Rock Music", identify=True)
    plan = service.plan_genre_repair()
    preview = service.preview_genre_repair(plan_id=plan["plan_id"], paths=[path])
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] == 1
    assert not _item(service, path).own_edits


def test_optional_edit_note_cannot_overfill_the_journal(library):
    import json

    from sqlalchemy import select

    from beatneat.db.file_transaction_repository import MAXIMUM_PAYLOAD_CHARACTERS
    from beatneat.db.models import ReviewDecisionModel
    from beatneat.db.own_edits import note_edits

    service, _, _ = _write(library)
    with service.session_factory() as session:
        decision = session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.provider == "tag-editor")
        )
        payload = {"manifest_document": "x" * (MAXIMUM_PAYLOAD_CHARACTERS - 32)}
        note_edits(session, decision.id, {"title": "A longer new title"}, payload)
        assert len(json.dumps(payload, separators=(",", ":"))) <= MAXIMUM_PAYLOAD_CHARACTERS
