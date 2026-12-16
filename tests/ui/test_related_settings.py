"""A guide footer and a Help topic share the same safe, ordered setting rows."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QSizePolicy, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.action_icons import decorate_action_buttons
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.documentation_model import DocSettingsLinks
from beatneat.ui.documentation_workspace import (
    DOCUMENTATION_SECTIONS,
    GUIDE_FOOTERS,
    DocumentationWorkspace,
    _pieces,
    _section_policy,
)
from beatneat.ui.help_cards import value_words
from beatneat.ui.help_panel import HelpPanel
from beatneat.ui.help_widgets import HelpValueRow
from beatneat.ui.main_window import MainWindow
from beatneat.ui.theme import stylesheet_for_theme


def _rows(widget: QWidget) -> list[HelpValueRow]:
    return widget.findChildren(HelpValueRow, "helpSettingRow")


def _fields(widget: QWidget) -> list[str]:
    return [row.property("fieldName") for row in _rows(widget)]


def _more(widget: QWidget) -> QPushButton:
    button = widget.findChild(QPushButton, "relatedSettingsMore")
    assert button is not None
    return button


def _footer(qtbot: Any, topic: str) -> QWidget:
    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    panel = guide._block_widget(GUIDE_FOOTERS[topic])
    qtbot.addWidget(panel)
    return panel


@pytest.mark.parametrize(("topic", "count"), [("activity", 2), ("fingerprinting", 5)])
def test_short_lists_have_one_heading_and_no_disclosure(qtbot: Any, topic: str, count: int) -> None:
    section = next(item for item in DOCUMENTATION_SECTIONS if item.section_id == topic)
    assert not any(isinstance(block, DocSettingsLinks) for block in _pieces(section))
    panel = _footer(qtbot, topic)
    titles = [
        label.text() for label in panel.findChildren(QLabel, "documentationRelatedGroupTitle")
    ]
    assert titles.count("Settings") == 1
    assert len(_rows(panel)) == count
    assert len(panel.findChildren(QLabel, "relatedSettingsGroupName")) == 1
    assert panel.findChild(QPushButton, "relatedSettingsMore") is None


def test_sections_with_settings_can_grow_beyond_the_two_column_size_hint() -> None:
    # At Large text the Albums rows suggest an 886 px column. At 800 px its wrapped
    # paragraphs need another five lines, which Maximum would clip.
    capped = [
        section.section_id
        for section in DOCUMENTATION_SECTIONS
        if section.settings_links and _section_policy(section) == QSizePolicy.Policy.Maximum
    ]
    assert capped == []


def test_settings_names_for_static_rendering_match_every_guide_destination() -> None:
    from beatneat.ui.related_settings import grouped_settings, settings_names

    for section in DOCUMENTATION_SECTIONS:
        groups = grouped_settings(section.section_id, section.settings_links)
        names = settings_names(section.section_id, section.settings_links)
        assert names == tuple(
            (group.label, tuple(row.name for row in group.rows)) for group in groups
        )
        assert sorted(row.link.href for group in groups for row in group.rows) == sorted(
            link.href for link in section.settings_links
        )
    assert settings_names("activity", GUIDE_FOOTERS["activity"].settings_links) == (
        ("Backups and recovery", ("Backup strategy", "Retention (days)")),
    )


CONVERSION = [
    "lossless_conversion_enabled",
    "lossless_conversion_replace_originals",
    "ffmpeg_executable",
    "backup_directory",
]


def test_conversion_has_one_wide_settings_group_and_keyboard_navigation(qtbot: Any) -> None:
    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    footer = guide._block_widget(GUIDE_FOOTERS["lossless-conversion"])
    qtbot.addWidget(footer)
    footer.setStyleSheet(stylesheet_for_theme("light", "large"))
    footer.setFixedWidth(984)
    footer.show()
    decorate_action_buttons(footer)
    assert _fields(footer) == CONVERSION
    rows = _rows(footer)
    assert [row.value for row in rows] == ["On", "On", "Set", "Not set"]
    assert all(row.icon().isNull() for row in rows)
    row = rows[0]
    assert row.title in row.accessibleName() and row.value in row.accessibleName()
    assert "Audio and formats" in row.accessibleDescription()
    assert row.toolTip() and "Settings" in row.toolTip()
    assert row.focusPolicy() & Qt.FocusPolicy.TabFocus
    with qtbot.waitSignal(guide.settings_requested) as request:
        qtbot.keyClick(row, Qt.Key.Key_Return)
    ref = SETTINGS_BY_FIELD[CONVERSION[0]]
    assert request.args == [ref.tab, ref.control]

    grid = footer.findChild(QWidget, "documentationRelatedGroups")
    assert grid is not None
    layout = grid.layout()
    assert isinstance(layout, QGridLayout)

    def span() -> int:
        return cast(tuple[int, int, int, int], layout.getItemPosition(layout.count() - 1))[3]

    qtbot.waitUntil(lambda: span() == 2 and rows[0].y() == rows[1].y())
    footer.setFixedWidth(420)
    qtbot.waitUntil(lambda: span() == 1 and rows[0].y() < rows[1].y())
    more = _more(footer)
    assert more.text() == "Show all 14 settings"
    qtbot.keyClick(more, Qt.Key.Key_Space)
    assert len(_rows(footer)) == 14
    assert _fields(footer)[:4] == [*CONVERSION[:3], "flac_compression_level"]
    assert _fields(footer)[-1] == "backup_directory"
    assert more.text() == "Show fewer"
    assert more.isChecked()
    assert footer.findChild(QLabel, "relatedSettingsAdvanced") is not None
    assert not footer.findChildren(QPushButton, "relatedSettingsFold")
    more.click()
    assert _fields(footer) == CONVERSION


def test_plex_folds_large_groups_and_keeps_the_singleton_open(qtbot: Any) -> None:
    footer = _footer(qtbot, "plex")
    assert _fields(footer) == [
        "plex_enabled",
        "plex_server_url",
        "plex_credential_ref",
        "plex_library_key",
    ]
    assert [row.value for row in _rows(footer)] == ["Off", "Set", "Not set", "Not set"]
    assert _more(footer).text() == "Show all 68 settings, by group"
    _more(footer).click()
    assert _fields(footer) == ["artwork_plex_source_enabled"]
    folds = footer.findChildren(QPushButton, "relatedSettingsFold")
    assert len(folds) == 5
    assert "30 settings" in folds[0].accessibleName()
    assert "Plex and media servers" in folds[0].accessibleName()
    for button in folds:
        qtbot.keyClick(button, Qt.Key.Key_Return)
        assert button.isChecked()
    assert len(set(_fields(footer))) == 68
    assert [
        row.value
        for row in _rows(footer)
        if row.property("fieldName") == "automation_client_retry_seconds"
    ] == ["45 s"]
    assert sum(label.text() == "Settings" for label in footer.findChildren(QLabel)) == 1
    folds[0].click()
    assert len(_rows(footer)) == 38
    _more(footer).click()
    assert len(_rows(footer)) == 4


def test_twenty_settings_open_without_folding(qtbot: Any) -> None:
    footer = _footer(qtbot, "media-servers")
    _more(footer).click()
    assert len(_rows(footer)) == 20
    assert not footer.findChildren(QPushButton, "relatedSettingsFold")


@pytest.mark.parametrize("topic", ["maintenance", "settings-profiles", "your-data"])
def test_action_links_still_open_the_exact_control(qtbot: Any, topic: str) -> None:
    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    footer = guide._block_widget(GUIDE_FOOTERS[topic])
    qtbot.addWidget(footer)
    if topic == "maintenance":
        _more(footer).click()
    rows = _rows(footer)
    assert rows
    links = next(s.settings_links for s in DOCUMENTATION_SECTIONS if s.section_id == topic)
    opened = []
    guide.settings_requested.connect(lambda tab, control: opened.append((tab, control)))
    for row in rows:
        row.click()
    assert sorted(opened) == sorted((link.tab, link.control) for link in links)


def test_no_private_values_even_in_tooltips_and_spoken_text(qtbot: Any) -> None:
    settings = UserSettings(
        backup_directory=r"M:\private-folder", ffmpeg_executable=r"M:\private-folder\tool.exe"
    )
    panel = HelpPanel(current_settings=lambda: settings)
    qtbot.addWidget(panel)
    panel.set_panel_width(420)
    panel.show_topic("lossless-conversion")
    panel.open_panel(focus=False)
    panel.ensure_built()
    assert _fields(panel) == CONVERSION
    assert [row.value for row in _rows(panel)][-2:] == ["Set", "Set"]
    _more(panel).click()
    assert (panel.page_kind, panel.topic_id) == ("topic", "lossless-conversion")
    assert len(_rows(panel)) == 14
    for widget in panel.content.findChildren(QWidget):
        texts = [widget.toolTip(), widget.accessibleName(), widget.accessibleDescription()]
        if isinstance(widget, QLabel):
            texts.append(widget.text())
        assert not any("private-folder" in text for text in texts)
    _rows(panel)[-1].click()
    assert panel.page_kind == "setting"
    assert panel.setting_references[0].field == "backup_directory"
    now = panel.findChild(QLabel, "helpNowValue")
    assert now is not None and now.text() == "Set"


def test_identifying_settings_are_never_stringified() -> None:
    for key in (
        "plex_library_key",
        "plex_server_url",
        "plex_windows_root",
        "plex_server_root",
        "default_library_location",
        "assistant_endpoint_url",
        "backup_compare_mirror_roots",
        "plugin_folder",
        "media_server_jellyfin",
        "duplicate_copies_location_priority",
    ):
        reference = SETTINGS_BY_FIELD[key]
        assert value_words(reference, "private-entry") == "Set", key
        assert value_words(reference, None) == "Not set", key
    assert value_words(SETTINGS_BY_FIELD["desktop_takeover_wait_minutes"], 60) == "60 min"


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ("duplicate_copies_max_hashed_gb", "1,000 GiB"),
        ("browser_review_port", "8767"),
        ("scan_batch_size", "500 files"),
        ("fingerprint_run_chunk_size", "256 files"),
        ("plex_scan_parent_min_siblings", "3 sibling folders"),
        ("plex_scan_parent_max_subfolders", "40 subfolders"),
    ],
)
def test_saved_units_and_clock_times_match_settings(field: str, expected: str) -> None:
    assert value_words(SETTINGS_BY_FIELD[field], getattr(UserSettings(), field)) == expected


@pytest.mark.parametrize("field", ["intake_check_time", "overnight_measure_end"])
def test_show_only_clock_values_for_scheduled_times(field: str) -> None:
    reference = SETTINGS_BY_FIELD[field]
    assert value_words(reference, "private-entry") == "Set"
    assert value_words(reference, "03:30") == "03:30"


def test_a_saved_change_reaches_existing_and_later_guide_rows(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    guide = window.documentation_workspace
    assert not guide.started
    guide.prepare("activity")
    index = next(i for i, s in enumerate(DOCUMENTATION_SECTIONS) if s.section_id == "activity")
    guide._build_piece(index, len(guide._sections[index].pieces) - 1)
    footer = next(
        w
        for w in guide.findChildren(QWidget, "documentationRelated")
        if w.property("sectionId") == "activity"
    )
    assert [row.value for row in _rows(footer)] == ["Full file backup", "30 days"]
    saved = window._user_settings.model_copy(update={"backup_retention_days": 42})
    assert window.settings_form.persist_and_activate_settings(
        saved, previous_cache_ttl=None, status="Saved"
    )
    assert _rows(footer)[1].value == "42 days"
    later = guide._block_widget(GUIDE_FOOTERS["history"])
    qtbot.addWidget(later)
    assert _rows(later)[1].value == "42 days"
