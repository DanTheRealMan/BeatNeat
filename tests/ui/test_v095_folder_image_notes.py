"""Review shows a possible album-cover mix-up on a single Apply and a batch."""

import json
from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import named_library
from tests.ui.test_v0865_review_saved_covers import _select, _window

from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.ui import review_apply_controller
from beatneat.ui.review_records import BulkApplyPreflight
from beatneat.ui.server_review_apply import _review_confirmation
from beatneat.ui.write_confirmation import WriteConfirmationSpec


@pytest.mark.parametrize("count", (1, 2))
def test_review_and_server_confirmations_name_the_same_album_and_folder(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    with named_library(tmp_path, naming_template="{album_artist}/{album}/{title}.mp3") as library:
        resident = library.song("The Alders/Piers/old.mp3", title="Old")
        resident.with_name("cover.jpg").write_bytes(b"old")
        songs = library.album("Incoming", count, album="Piers")
        choices = [
            {"path": str(song), "candidate_id": library.approve(song, date="1969")}
            for song in songs
        ]
        service = library.service
        preview = (
            service.preview_review_apply(songs[0], choices[0]["candidate_id"])
            if count == 1
            else service.preview_bulk_review_apply(choices)
        )
        manifests = tuple(
            deserialize_mutation_manifest(
                json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
            for item in preview["confirmation_manifests"]
        )
        remote = _review_confirmation(preview, manifests, {}, keeping_current_cover=False)
        window = _window(qtbot, service.session_factory, tmp_path)
        window._user_settings = service._settings().model_copy(
            update={"apply_changes_immediately": False}
        )
        seen: list[WriteConfirmationSpec] = []

        def decline(_window: Any, spec: WriteConfirmationSpec, **options: Any) -> bool:
            seen.append(spec)
            return False

        monkeypatch.setattr(review_apply_controller, "confirm_write", decline)
        _select(window, tuple(range(count)))
        controller = window.review_apply_controller
        controller.apply_review_selection()
        qtbot.waitUntil(lambda: bool(seen) and not controller.busy(), timeout=30000)
        assert all(path.is_file() for path in songs)
        (note,) = preview["folder_image_notes"]
        assert "cover.jpg in Piers" in note
        assert note in seen[0].problems
        assert note in remote.problems


def test_handover_reorders_the_current_tags_along_with_the_approved_tags(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, naming_template="{album_artist}/{album}/{title}.mp3") as library:
        arriving = library.song("Incoming/a.mp3", title="Arrival", album="Piers")
        leaving = library.song("The Alders/Piers/b.mp3", title="Departure")
        leaving.with_name("cover.jpg").write_bytes(b"Departure")
        library.approve(arriving, title="Arrival 2", date="1969")
        library.approve(leaving, title="Departure 2", date="1969")
        window = _window(qtbot, library.service.session_factory, tmp_path)
        window._user_settings = library.service._settings()
        controller = window.review_apply_controller
        seen: list[BulkApplyPreflight] = []
        monkeypatch.setattr(controller, "_present_bulk_apply_confirmation", seen.append)
        _select(window, (0, 1))
        controller.apply_review_selection()
        qtbot.waitUntil(lambda: bool(seen) and not controller.busy(), timeout=30000)
        (plan,) = seen
        assert [member.manifest.source.path for member in plan.plan.members] == [leaving, arriving]
        assert [current.title for current in plan.currents] == ["Departure", "Arrival"]
        assert leaving.exists() and arriving.exists()
