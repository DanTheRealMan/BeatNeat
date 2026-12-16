"""0.8.x (unreleased): Settings > Plex > Ratings and plays (``plex_rename_user_data_carry``).

The row reads and writes the saved value, sits in Plex's Sync section beside Playlists, and the
desktop's own rename workers open the carry scope when either carry is on."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
from beatneat.ui.main_window import MainWindow
from beatneat.ui.settings_layout import placement


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def test_the_ratings_and_plays_row_round_trips_and_opens_the_scope(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    try:
        combo = window.findChild(QComboBox, "plexRenameUserDataCarryComboBox")
        assert combo is window.settings_controls.plex_rename_user_data_carry_setting
        assert combo.currentData() == "carry"
        assert [combo.itemData(index) for index in range(combo.count())] == ["carry", "off"]
        combo.setCurrentIndex(combo.findData("off"))
        settings = window.settings_form.settings_from_controls()
        assert settings.plex_rename_user_data_carry == "off"
        window.settings_form._set_settings_controls(
            settings.model_copy(update={"plex_rename_user_data_carry": "carry"})
        )
        assert combo.currentData() == "carry"

        # The desktop's rename workers open the scope while either carry is on.
        source = [Path("C:/Music/a.mp3")]
        window._user_settings = window._user_settings.model_copy(
            update={"plex_playlist_carry": False, "plex_rename_user_data_carry": "carry"}
        )
        with window._playlist_carry_scope(source, operation_kind="review.apply") as scope:
            assert type(scope).__name__ == "CarryScope"
        window._user_settings = window._user_settings.model_copy(
            update={"plex_rename_user_data_carry": "off"}
        )
        with window._playlist_carry_scope(source, operation_kind="review.apply") as scope:
            assert type(scope).__name__ == "_NoScope"
    finally:
        window.close()


def test_the_row_sits_beside_playlists_with_its_reference() -> None:
    where = placement("plex_rename_user_data_carry")
    assert (where.group, where.section, where.tier) == ("plex", "sync", "essential")
    assert where.position == placement("plex_playlist_carry").position + 1
    (row,) = [item for item in SETTINGS_REFERENCE if item.field == "plex_rename_user_data_carry"]
    assert (row.control, row.label) == ("plexRenameUserDataCarryComboBox", "Ratings and plays")
