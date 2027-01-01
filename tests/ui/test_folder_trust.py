"""Folder trust is a visible suggestion, separate from locked fields."""

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.integrity_settings import IntegritySettingsGroup
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_sync_rows import sync_review


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_folder_setting_and_sync_show_the_rule(qtbot, tmp_path, language):
    from beatneat.ui import messages_folder_trust as words

    path = tmp_path / "Song.mp3"
    with using_catalog(load_catalog(language)):
        settings = UserSettings(trusted_tag_folders=[str(tmp_path)])
        group = IntegritySettingsGroup(settings, ("trusted_tag_folders",))
        edit = group.controls["trusted_tag_folders"]
        qtbot.addWidget(edit)
        assert words.FOLDER_TRUST_LABEL() in edit.accessibleName()
        assert words.FOLDER_TRUST_HINT() in edit.placeholderText()
        assert (words.FOLDER_TRUST_LABEL() == words.FOLDER_TRUST_LABEL.text) == (language == "en")
        assert group.values()["trusted_tag_folders"] == [str(tmp_path)]
        edit.clear()
        assert group.values()["trusted_tag_folders"] == []
        result = sync_review(
            {
                "preview": {
                    "empty_field_policy": "clear_plex",
                    "comparisons": [
                        {
                            "source_path": str(path),
                            "trusted_tag_folder": str(tmp_path),
                            "empty_field_policy": "review_plex",
                            "expected": {"title": "Song"},
                            "differences": {"title": ["Song", "Old"], "date": [None, "1999"]},
                            "plex_import_suggestions": {"date": "1999"},
                        }
                    ],
                }
            }
        )
        assert len(result.sent) == 1
        assert all(words.FOLDER_TRUST_LIBRARY() in row.where for row in result.rows)
        assert result.rows[1].left_out


def test_matching_song_still_shows_folder_trust_in_a_paged_comparison(tmp_path):
    from beatneat.ui.plex_sync_rows import ListedTracks, not_compared_yet

    path = str(tmp_path / "Song.mp3")
    songs = ListedTracks.of([(path, "Song", "Artist", "Album", None)])
    part = sync_review(
        {
            "preview": {
                "comparisons": [
                    {"source_path": path, "trusted_tag_folder": str(tmp_path), "differences": {}}
                ]
            }
        }
    )
    for review in (part.about(songs), not_compared_yet(songs).plus(part, range(1))):
        assert "trusted" in review.row(-1).where.lower()


def test_review_starts_with_editable_keeps_and_library_marks_the_folder(qtbot, tmp_path):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-folder-choice")
    service = AutomationService.open(seed.app_paths)
    try:
        service.update_settings({"trusted_tag_folders": [str(seed.source_path.parent)]})
        window = MainWindow(service.session_factory, cache_dir=seed.app_paths.cache_dir)
        qtbot.addWidget(window)
        window.show()
        window.navigation.setCurrentRow(Workspace.REVIEW)
        page = window.review_page
        qtbot.waitUntil(lambda: page.review_table.model().rowCount() > 0, timeout=30000)
        page.review_table.selectRow(0)
        qtbot.waitUntil(page.lock_title_field_checkbox.isEnabled, timeout=30000)
        assert page.lock_title_field_checkbox.isChecked()
        assert "folder" in page.review_operator_guidance.text().lower()
        assert not page.follow_best_artwork_button.isChecked()
        page.lock_title_field_checkbox.click()
        assert not page.lock_title_field_checkbox.isChecked()
        assert "trusted" in window.inventory_model.folder_text(seed.source_path).lower()
        window.close()
    finally:
        service.close()
