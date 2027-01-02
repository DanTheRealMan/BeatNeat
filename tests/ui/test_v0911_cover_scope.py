"""Cover preferences can suggest a larger preview but cannot approve a larger write."""

from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QComboBox, QMessageBox
from tests.ui.test_v08xs_settings_workspace import _open_settings, _saved, _window

from beatneat.application.album_artwork_cohort import AlbumArtworkCohort
from beatneat.application.settings_profile import (
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.config import UserSettings
from beatneat.ui.cover_only_dialog import CoverOnlyTrack
from beatneat.ui.write_cover_page import AuditedCover, ReviewedCover, WriteCoverTool


def test_cover_scope_travels_with_v118_and_older_profiles_leave_it_alone() -> None:
    profiles = SettingsProfileService()
    assert UserSettings().artwork_scope == "ask"
    chosen = UserSettings(artwork_scope="album", full_auto_moderate_evidence="skip")
    profile = profiles.portable_document(chosen)
    assert profile["schema"].endswith("-v119")
    assert profiles.preview_document(profile, UserSettings()).settings == chosen
    profile["schema"] = "mp3-cleaner-settings-profile-v117"
    for field in V0911_PROFILE_FIELDS | V0913_PROFILE_FIELDS:
        del profile["settings"][field]
    assert (
        profiles.preview_document(
            profile, UserSettings(artwork_scope="selected")
        ).settings.artwork_scope
        == "selected"
    )


def test_review_scope_is_saved_and_album_sharing_still_needs_a_yes(
    tmp_path: Path, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path / "test.sqlite3")
    _open_settings(window)
    control = window.settings_workspace.open_field("artwork_scope")
    assert isinstance(control, QComboBox)
    assert {control.itemData(i) for i in range(control.count())} == {"ask", "selected", "album"}
    first, second = tmp_path / "one.mp3", tmp_path / "two.mp3"
    album = AlbumArtworkCohort("Album", "Artist", (first, second), candidate_id="one")
    confirm = window.artwork_apply_controller._confirm_shared_artwork_scope
    control.setCurrentIndex(control.findData("selected"))
    window.save_settings()
    assert _saved(window).artwork_scope == "selected"
    prompt = Mock(return_value=QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "exec", prompt)
    assert confirm(first, cohort=album) == (first,)
    prompt.assert_not_called()
    control.setCurrentIndex(control.findData("album"))
    window.save_settings()
    prompt.return_value = QMessageBox.StandardButton.No
    assert confirm(first, cohort=album) == (first,)
    prompt.assert_called_once()
    prompt.return_value = QMessageBox.StandardButton.Yes
    assert confirm(first, cohort=album) == (first, second)


def test_album_suggestion_does_not_expand_a_library_selection_or_tick_extra_songs(
    tmp_path: Path,
) -> None:
    first, second = tmp_path / "one.mp3", tmp_path / "two.mp3"
    settings = UserSettings(artwork_scope="album")
    service = Mock()
    service._cover_only_cohort.return_value.paths = (first, second)
    library = WriteCoverTool(settings, lambda: service, paths=[first])
    assert library.filters[-1].choices[0][1] is False
    assert library._scope(service, {}) == (first,)
    service._cover_only_cohort.assert_not_called()
    review = WriteCoverTool(settings, lambda: service, paths=[first], anchor=CoverOnlyTrack(first))
    assert review.filters[-1].choices[0][1] is True
    assert review._scope(service, {}) == (first, second)
    chosen = WriteCoverTool(
        settings, lambda: service, paths=[first, second], anchor=CoverOnlyTrack(first)
    )
    assert chosen._scope(service, {}) == (first, second)
    service._cover_only_cohort.assert_called_once()
    tool = WriteCoverTool(settings, lambda: service)
    assert tool.filters[-1].choices[0][1] is True
    query = {"path": str(first), "whole_album": True}
    assert tool._scope(service, query) == (first, second)
    tool.assign("a", ReviewedCover({}, (800, 800), "new", b"", "Cover"), shared=False)
    rows = tool._review_rows(
        [AuditedCover(p, p.stem, "Album", "a") for p in [first, second]], shared=False
    )
    assert not rows[0].starts_unchecked
    assert rows[1].selectable and rows[1].starts_unchecked
    assert tool._scope(service, {**query, "whole_album": False}) == (first,)
