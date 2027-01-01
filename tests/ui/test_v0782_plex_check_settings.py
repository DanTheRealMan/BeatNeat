"""Desktop for 0.7.82 part B: the Plex check rows (Settings > Integrations, below the album-split
row) and the planned-batch rows (Settings > Library, below the duplicate-copies rows), saved,
reloaded, with their reference rows, informationals and search terms."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QFormLayout, QLabel, QLineEdit, QListWidget
from tests.ui.settings_layout_check import assert_placed

from beatneat.application.settings_profile import V0782B_PROFILE_FIELDS, V0787_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui import planned_batch_settings as batches
from beatneat.ui import plex_check_settings as check
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS


def _form_row(widget: Any) -> tuple[QFormLayout, str | None, int] | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            row, _role = layout.getWidgetPosition(widget)
            return layout, label.text() if isinstance(label, QLabel) else None, row
        parent = parent.parentWidget()
    return None


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def test_every_new_setting_has_a_row_reference_and_details(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    groups = (
        window.settings_controls.plex_check_settings,
        window.settings_controls.planned_batch_settings,
    )
    owned = {field for group in groups for field in group.values()}
    # 0.7.87 added the duplicates plan's oversized rows to the planned-batch group; 0.7.89 the
    # Various Artists albums row to the Plex check group; 0.7.90 (part A) the split-repair scope
    # and the convention albums.
    later = {
        "batch_failure_limit",
        "plex_various_artists_tag_authority",
        "plex_various_artists_split_repair_scope",
        "plex_various_artists_convention_albums",
        "plex_check_leading_album_article",
    }
    assert owned - V0787_PROFILE_FIELDS - later == set(V0782B_PROFILE_FIELDS)
    for field in owned:
        reference = SETTINGS_BY_FIELD[field]
        widget = window.findChild(object, reference.control)
        assert widget is not None, field
        row = _form_row(widget)
        assert row is not None and row[1] == reference.label, (field, row)
        assert reference.tab == (
            "integrations" if field.startswith(("plex_check", "plex_various")) else "library"
        )
        assert field in SETTING_DETAILS
        assert widget.accessibleName()


def test_the_rows_sit_below_their_neighbours(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    split = _form_row(window.settings_controls.plex_split_merge_settings.merge_splits)
    first_check = _form_row(window.settings_controls.plex_check_settings.artwork)
    last_check = _form_row(window.settings_controls.plex_check_settings.verify)
    assert split is not None and first_check is not None and last_check is not None
    assert first_check[1] == check.ARTWORK_ROW and last_check[1] == check.VERIFY_ROW
    # The Settings refresh: each row sits where the layout table places it.
    assert_placed(
        window, "plex_merge_sync_album_splits", "plex_check_artwork", "plex_check_resync_verify"
    )
    duplicates = _form_row(window.settings_controls.duplicate_copies_settings.album_scope)
    first_batch = _form_row(window.settings_controls.planned_batch_settings.full_auto)
    assert duplicates is not None and first_batch is not None
    assert first_batch[1] == batches.FULL_AUTO_ROW
    assert_placed(window, "duplicate_copies_album_scope", "full_auto_batch_size")


def test_the_rows_load_the_defaults_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    plex = window.settings_controls.plex_check_settings
    planned = window.settings_controls.planned_batch_settings
    defaults = UserSettings()
    assert plex.values() == {field: getattr(defaults, field) for field in plex.values()}
    assert planned.values() == {field: getattr(defaults, field) for field in planned.values()}
    assert (plex.similarity.minimum(), plex.similarity.maximum()) == (30, 100)
    assert (planned.full_auto.minimum(), planned.full_auto.maximum()) == (1, 256)
    assert planned.failure.currentData() == "stop"
    assert {planned.failure.itemData(i) for i in range(planned.failure.count())} == {
        "stop",
        "continue",
        "stop_file",
        "skip",
        "pause",
    }
    assert planned.controls["batch_failure_limit"].value() == 3
    planned.controls["batch_failure_limit"].setValue(7)

    plex.artwork.setChecked(False)
    plex.similarity.setValue(75)
    plex.pause.setValue(0)
    planned.full_auto.setValue(64)
    planned.failure.setCurrentIndex(planned.failure.findData("continue"))
    planned.standing.setChecked(False)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.plex_check_artwork is False and saved.plex_check_misfile_similarity == 75
    assert saved.plex_check_resync_pause_seconds == 0
    assert saved.full_auto_batch_size == 64 and saved.batch_failure_policy == "continue"
    assert saved.batch_skip_standing_refusals is False
    assert saved.batch_failure_limit == 7
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.plex_check_settings.similarity.value() == 75
    assert reloaded.settings_controls.planned_batch_settings.failure.currentData() == "continue"
    assert reloaded.settings_controls.planned_batch_settings.full_auto.value() == 64


def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None
    for query, label in (
        ("plex check", check.ARTWORK_ROW),
        ("plex re-sync", check.BATCH_ROW),
        ("standing refusal", batches.STANDING_ROW),
        ("planned batch", batches.FULL_AUTO_ROW),
    ):
        search.setText(query)
        entries = [results.item(index).text() for index in range(results.count())]
        assert any(entry.endswith(label) for entry in entries), (query, entries)
