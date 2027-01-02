"""Fresh proposals after a confirmed Review write, with synthetic files only."""

from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import _png
from tests.unit.automation.test_v0930_release_folders import researched
from tests.unit.automation.test_v0950_full_auto_names import _prepare, _run

from beatneat.application.reviewed_metadata import reviewed_metadata_route
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack
from beatneat.config import UserSettings
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository

KEY = "full_auto_reviewed_metadata"


def test_reviewed_metadata_is_explicit_and_portable() -> None:
    defaults = UserSettings()
    assert getattr(defaults, KEY) == "protect"
    profiles = SettingsProfileService()
    chosen = UserSettings.model_validate({KEY: "suggest"})
    profile = profiles.portable_document(chosen)
    assert profile["schema"] == "mp3-cleaner-settings-profile-v119"
    assert profiles.preview_document(profile, defaults).settings == chosen
    with pytest.raises(ValueError):
        UserSettings.model_validate({KEY: "yes"})


@pytest.mark.parametrize(
    ("mode", "lock", "reason"),
    [
        ("protect", None, "manual_decision_protected"),
        ("suggest", None, "reviewed_metadata_suggestion"),
        ("automatic", "lock_title", "manual_decision_protected"),
        ("automatic", "lock_filename", "manual_decision_protected"),
        ("automatic", "lock_track", "manual_decision_protected"),
        ("automatic", "date_choice", "manual_decision_protected"),
        ("automatic", None, None),
    ],
)
def test_fresh_proposal_respects_the_written_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, lock: str | None, reason: str | None
) -> None:
    with named_library(tmp_path, path_update_mode="keep_current") as library:
        song = library.song(
            "Incoming/01 - Shore.mp3", title="Shore", year="1999" if lock == "date_choice" else None
        )
        service = library.service
        first = researched(library, song, approve=False, secondary=(), duration=0.7)
        if lock == "date_choice":
            service.approve(song, first, date_choice="1969")
        else:
            service.approve(song, first, **({lock: True} if lock else {}))
        library.apply(song, first)
        before = song.read_bytes()
        researched(library, song, year="1969-02-05", approve=False, secondary=(), duration=0.7)
        service.update_settings({KEY: mode})
        plan, result = _run(library, [song], monkeypatch)
        expected, actual = plan["items"][0], result["items"][0]
        if reason:
            assert expected["hold"]["reason"] == reason
            assert actual["recovery_classification"]["reason"] == reason
            assert before == song.read_bytes()
            if mode == "suggest":
                suggestion = expected["hold"]["classification"]["suggestion"]
                assert suggestion == actual["recovery_classification"]["suggestion"]
                assert suggestion["date"] == {"current": "1969", "proposed": "1969-02-05"}
                assert service._review_queue_item(song).review_state == "required"
        else:
            assert expected.get("approval", {}).get("origin") == "full_auto", expected.get("hold")
            assert actual["outcome"] == "applied", expected.get("fields")
            assert song.read_bytes() != before
            service.undo_review_apply(actual["metadata_operation_id"])
            assert before == song.read_bytes()


def test_an_undo_is_neither_a_reviewed_value_nor_permission_to_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, path_update_mode="keep_current") as library:
        song = library.song("Incoming/01 - Shore.mp3", title="Shore", year="1999")
        service = library.service
        first = researched(library, song, secondary=(), duration=0.7)
        written = library.apply(song, first)
        service.undo_review_apply(written["operation_id"])
        before = song.read_bytes()
        researched(library, song, approve=False, secondary=(), duration=0.7)
        _prepare(library, monkeypatch)
        preview = service.preview_full_auto([song])
        service.update_settings({KEY: "automatic"})
        assert preview["confirmation_id"] != service.preview_full_auto([song])["confirmation_id"]
        plan, result = _run(library, [song], monkeypatch)
        assert plan["items"][0]["hold"]["reason"] == "review_apply_undone"
        assert result["items"][0]["recovery_classification"]["reason"] == "review_apply_undone"
        assert before == song.read_bytes()


@pytest.mark.parametrize("mode", ["protect", "suggest"])
def test_undo_of_an_automatic_update_restores_the_review_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    with named_library(tmp_path, path_update_mode="keep_current") as library:
        service = library.service
        song = library.song("Incoming/01 - Shore.mp3", title="Shore")
        first = researched(library, song, secondary=(), duration=0.7)
        library.apply(song, first)
        before = song.read_bytes()
        assert str(ID3(song).get("TDRC")) == "1969"
        service.update_settings({KEY: "automatic"})
        researched(library, song, year="1969-02-05", approve=False, secondary=(), duration=0.7)
        _, updated = _run(library, [song], monkeypatch)
        assert str(ID3(song).get("TDRC")) == "1969-02-05"
        service.undo_review_apply(updated["items"][0]["metadata_operation_id"])
        assert song.read_bytes() == before

        service.update_settings({KEY: mode})
        candidate = researched(
            library, song, year="1969-02-05", approve=False, secondary=(), duration=0.7
        )
        plan, result = _run(library, [song], monkeypatch)
        assert song.read_bytes() == before
        assert plan["items"][0]["hold"]["reason"] == "review_apply_undone"
        assert result["items"][0]["recovery_classification"]["reason"] == "review_apply_undone"
        service.approve(song, candidate)
        _, approved = _run(library, [song], monkeypatch)
        assert approved["items"][0]["applied"]
        assert str(ID3(song).get("TDRC")) == "1969-02-05"


@pytest.mark.parametrize("tool", ["editor", "cover", "rename"])
def test_full_auto_respects_undo_in_other_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    with named_library(tmp_path, tag_editor_enabled=True, embed_artwork=True) as library:
        service = library.service
        song = library.song("Incoming/01 - Shore.mp3", title="Shore")
        before = song.read_bytes()
        choices = {}
        if tool == "editor":
            with service.session_factory() as session:
                record = InventoryRepository(session).get_by_path(song)
                assert record is not None
            track = TagEditTrack.model_validate(
                {
                    "inventory_id": record.id,
                    "path": str(song),
                    "actions": [{"action": "set", "field": "date", "value": "1969"}],
                }
            )
            editor = TagEditorOperations(service)
            preview = editor.preview_tracks([track], source="editor")
            result = editor.execute(preview["confirmation_id"], source="editor")
            service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
        elif tool == "cover":
            image = tmp_path / "front.png"
            image.write_bytes(_png("navy", size=500))
            choices[str(song)] = {"image_path": str(image)}
            preview = service.preview_cover_only(song, image_path=str(image))
            result = service.execute_cover_only(
                song, confirmation_id=preview["confirmation_id"], synchronize_plex=False
            )
            service.undo_artwork(result["undo"]["operation_ids"][0])
        else:
            result = library.rename([song])
            service.undo_filename_rename(result["operation_id"])
        assert song.read_bytes() == before
        researched(library, song, approve=False, secondary=(), duration=0.7)
        _prepare(library, monkeypatch)
        plan = service.plan_full_auto([song], artwork_choices=choices)
        preview = service.preview_full_auto([song], artwork_choices=choices)
        result = service.execute_full_auto(
            [song], confirmation_id=preview["confirmation_id"], artwork_choices=choices
        )
        assert song.exists() and song.read_bytes() == before
        assert plan["items"][0]["hold"]["reason"] == "review_apply_undone"
        assert result["items"][0]["recovery_classification"]["reason"] == "review_apply_undone"


def test_a_personal_edit_or_missing_lock_history_blocks_an_update(tmp_path: Path) -> None:
    with named_library(tmp_path, path_update_mode="keep_current") as library:
        song = library.song("Incoming/01 - Shore.mp3", title="Shore")
        service = library.service
        first = researched(library, song, secondary=(), duration=0.7)
        library.apply(song, first)
        researched(library, song, year="1969-02-05", approve=False, secondary=(), duration=0.7)
        item = service._review_queue_item(song)
        assert item is not None
        settings = UserSettings(full_auto_reviewed_metadata="automatic")
        with service.session_factory() as session:
            prior = IdentificationReviewRepository(session).get_latest_decision(song)
            assert prior is not None
            assert reviewed_metadata_route(session, settings, prior, item) == "automatic"
            legacy = replace(prior, keep_current_text_fields=None)
            assert reviewed_metadata_route(session, settings, legacy, item) == "protect"
            edited = replace(item, own_edits=(("track", "5 May"),))
            assert reviewed_metadata_route(session, settings, prior, edited) == "protect"
