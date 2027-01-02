"""0.9.11: the small differences between what was approved and what the pages showed."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QLabel, QPushButton, QWidget
from tests.ui.test_v08xs_settings_workspace import _open_settings, _window

from beatneat.config import UserSettings
from beatneat.messages import load_catalog, using_catalog


def test_guide_search_takes_the_page_with_that_name_first(qtbot: Any) -> None:
    from beatneat.ui.documentation_workspace import DocumentationWorkspace

    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    guide.resize(1200, 750)
    guide.show()
    qtbot.waitUntil(lambda: guide.is_built("overview"))
    opened: list[str] = []
    guide.contents.open_requested.connect(opened.append)
    edit = guide.contents_search
    edit.setFocus()
    # The open page and Library mention the word in a sentence. The Review page has the name.
    edit.setText("Review")
    qtbot.keyClick(edit, Qt.Key.Key_Down)
    current = guide.contents.currentItem()
    assert current is not None and current.text(0).startswith("Review")
    qtbot.keyClick(edit, Qt.Key.Key_Return)
    for text, page in (("Plex", "plex"), ("apply", "apply"), ("tools", "tools")):
        edit.setText(text)
        qtbot.keyClick(edit, Qt.Key.Key_Return)
        assert opened[-1] == page
    assert opened[0] == "review"
    # The arrows go on from there in the order of the contents.
    edit.setText("Review")
    qtbot.keyClick(edit, Qt.Key.Key_Down)
    first = guide.contents.currentItem()
    qtbot.keyClick(edit, Qt.Key.Key_Down)
    qtbot.keyClick(edit, Qt.Key.Key_Up)
    assert guide.contents.currentItem() is first


@pytest.mark.parametrize(
    ("words", "first", "also"),
    [
        ("Navidrome", "playlists", "media_servers"),
        ("navidrome playlist", "playlists", ""),
        ("split albums", "album_duplicates", "split_album"),
        ("split albums into songs", "split_album", ""),
        ("lossless", "lossless", "sound_workshop"),
    ],
)
def test_tools_search_knows_the_words_people_use(words: str, first: str, also: str) -> None:
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY
    from beatneat.ui.tools_search import find_tools

    found = find_tools(words, TOOLS_BY_KEY.values())
    if words == "lossless":
        # Conversion shares its row with the workshop. Check which part opens.
        assert (found[0].key, found[0].opens) == ("sound_workshop", first)
        assert any(match.key == also and not match.opens for match in found[1:])
    else:
        assert found[0].key == first
        assert not also or any(match.key == also for match in found[1:])
    if words in {"split albums", "lossless"}:
        # A change to the order of the catalog must not change the first destination.
        best = find_tools(words.upper(), reversed(TOOLS_BY_KEY.values()))[0]
        assert (best.opens or best.key) == first


def test_tool_settings_show_the_words_of_settings() -> None:
    from typing import get_args

    from beatneat.ui.setting_details import SETTING_DETAILS
    from beatneat.ui.tool_preferences import FIELDS, preference_label, preference_value

    settings = UserSettings()
    for field in {field for fields in FIELDS.values() for field in fields}:
        if field.endswith("_lufs"):  # Settings adds the name of the standard
            continue
        named = {option.value: option.name for option in SETTING_DETAILS[field].options}
        for value in get_args(UserSettings.model_fields[field].annotation):
            if not isinstance(value, str | int) or isinstance(value, bool):
                continue
            shown = preference_value(field, value)
            assert shown == named[str(value)].split(" · ")[0], (field, value)
            assert "Recommended" not in shown
        assert preference_label(settings, field)
    assert preference_value("conversion_location", "beside") == "Beside the original"
    assert preference_value("field_policy_bpm", "fill_if_empty") == "Fill only if empty"
    assert preference_value("audio_leveling_target_lufs", -14) == "-14 LUFS"
    assert preference_value("loudness_tags_reference_lufs", -18) == "-18 LUFS"
    # The tool's own choice comes before the program it uses.
    assert FIELDS["tempo_key"][0] == "field_policy_bpm"
    with using_catalog(load_catalog("de")):
        assert "·" not in preference_value("library_manifest_scope", "all_files")
        assert preference_value("field_policy_bpm", "fill_if_empty") != "fill if empty"


def test_a_picked_tool_setting_opens_but_scrolling_past_does_not(qtbot: Any) -> None:
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    from beatneat.ui.tool_header import ToolHeader

    header = ToolHeader()
    qtbot.addWidget(header)
    header.resize(900, 180)
    header.show()
    opened: list[str] = []
    fields = ("genre_spelling", "genre_values", "genre_multi_value_format")
    header.set_settings(fields, UserSettings(), opened.append)
    combo = header.control_list
    assert not opened
    combo.setFocus()
    combo.showPopup()
    qtbot.waitUntil(lambda: combo.view().isVisible())
    combo.view().setCurrentIndex(combo.model().index(1, 0))
    qtbot.keyClick(combo.view(), Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: opened == ["genre_values"])
    # Picking the entry that is already chosen opens it, too.
    combo.showPopup()
    qtbot.keyClick(combo.view(), Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: opened == ["genre_values"] * 2)
    qtbot.keyClick(combo, Qt.Key.Key_Down)
    assert combo.currentData() == "genre_multi_value_format"
    middle = QPointF(combo.rect().center())
    wheel = QWheelEvent(
        middle,
        QPointF(combo.mapToGlobal(QPoint(5, 5))),
        QPoint(),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(combo, wheel)
    header.set_settings(fields, UserSettings(genre_values="single"), opened.append)
    assert opened == ["genre_values"] * 2
    chosen = combo.currentData()
    qtbot.keyClick(combo, Qt.Key.Key_Return)
    assert opened[-1] == chosen and len(opened) == 3


def test_leveling_shows_only_the_loudness_it_works_with(qtbot: Any) -> None:
    from beatneat.ui.leveling_workbench import LevelingWorkbench
    from beatneat.ui.tool_preferences import FIELDS

    page = LevelingWorkbench(lambda: None)  # type: ignore[arg-type,return-value]
    qtbot.addWidget(page)
    page.resize(1100, 800)
    page.show()
    # The two settings differ. Every method levels to the target, tags included.
    page.show_settings(
        UserSettings(audio_leveling_target_lufs=-14, loudness_tags_reference_lufs=-23)
    )
    for button in page.method_buttons.values():
        button.click()
        texts = [label.text() for label in page.findChildren(QLabel) if label.isVisible()]
        assert not [text for text in texts if "-23" in text or "Playback reference" in text]
        assert page.target.isVisible() and page.target.currentData() == -14
    for key in ("audio_leveling", "sound_leveling"):
        assert "audio_leveling_target_lufs" in FIELDS[key]
        assert "loudness_tags_reference_lufs" not in FIELDS[key]


@pytest.mark.parametrize("language", ["en", "de", "es", "fr"])
def test_tool_headers_separate_their_two_sentences(language: str) -> None:
    from beatneat.ui.selection_tools import EXCEPTIONS
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY
    from beatneat.ui.tool_page_view import header_text
    from beatneat.ui.tool_words import tool_description

    with using_catalog(load_catalog(language)):
        for key, explanation in EXCEPTIONS.items():
            description = tool_description(key, TOOLS_BY_KEY[key].what)
            text = header_text(key, description)
            assert text.endswith(explanation())
            before = text.removesuffix(explanation())
            assert before.endswith(". ") and not before.endswith(".. ")
        assert header_text("genres", "Junk genres") == "Junk genres"
        assert header_text("folder_art", "Is it square?").startswith("Is it square? ")


def test_tools_keep_the_name_impact_and_status_aligned(qtbot: Any, tmp_path: Path) -> None:
    from tests.ui.test_v099c_tools_page import _audit, _Hub

    hub = _Hub(qtbot, tmp_path)
    try:
        hub.show(folder_art=_audit(3))
        page = hub.page
        assert not page.findChild(QPushButton, "restorationSettings")
        row, other = (page._rows[key] for key in ("folder_art", "cover_only"))
        qtbot.waitUntil(lambda: row.isVisible() and other.isVisible())
        for width in (1040, 1480, 620):
            hub.tools.resize(width, 760)
            qtbot.waitUntil(lambda narrow=width < 690: row.narrow == narrow)
            row.grid.activate()
            other.grid.activate()
            if row.narrow:
                for label, value in (
                    (row.impact_caption, row.impact),
                    (row.status_caption, row.status),
                ):
                    assert label.isVisible() and label.buddy() is value
                    assert label.geometry().right() < value.geometry().left()
            else:
                # The two rows under Covers share columns, even in the two-panel layout.
                positions = [cell.mapTo(page, QPoint()).x() for cell in row.fields]
                assert positions[0] < positions[1] < positions[2], (width, positions)
                assert positions == [cell.mapTo(page, QPoint()).x() for cell in other.fields]
    finally:
        hub.tools.shutdown()
        hub.engine.dispose()


def test_restoration_settings_sit_beside_the_earlier_changes_tabs(qtbot: Any) -> None:
    from types import SimpleNamespace

    from beatneat.ui.earlier_changes_page import EarlierChangesPage

    page = EarlierChangesPage(SimpleNamespace(_user_settings=UserSettings()), lambda key: None)
    qtbot.addWidget(page)
    page.show()
    link = page.restoration
    assert link.isVisible() and link.property("kind") == "quiet"
    for width in (1040, 1480):
        page.resize(width, 760)
        assert link.width() <= link.sizeHint().width()
        assert link.width() < page.width() // 3
        assert page.tabs.geometry().right() < link.x()
        assert abs(link.geometry().center().y() - page.tabs.geometry().center().y()) <= 1


def test_every_starting_choice_says_what_it_does() -> None:
    from beatneat.ui.setting_details.tool_defaults import ROWS, details

    for language in ("en", "de", "es", "fr"):
        with using_catalog(load_catalog(language)):
            for row in ROWS:
                if not row.choices:
                    continue
                effects = [option.effect for option in details(row).options]
                assert len(set(effects)) == len(effects) == len(row.choices), row.field
                assert all(effect.endswith(".") for effect in effects)


def test_saved_spellings_are_readable_and_lead_to_the_tool(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.artist_choices_panel import ArtistChoices
    from beatneat.ui.window_text import local_time_text

    at = datetime(2026, 12, 31, 17, 44, 38, tzinfo=UTC)

    class Service:
        def artist_name_overrides(self) -> dict[str, Any]:
            names = (("Björk", "For every album"), ("AC/DC", ""), ("Sigur Rós", None))
            return {
                "items": [
                    {"canonical": name, "updated_at": at.isoformat(), "note": note}
                    for name, note in names
                ]
            }

        def artist_name_journal(self, *, limit: int) -> dict[str, Any]:
            said = ("Spelling saved", "The spelling Björk was saved")
            return {
                "items": [
                    {"updated_at": at.isoformat(), "subject": "Björk", "message": text}
                    for text in said
                ]
            }

    window = _window(qtbot, tmp_path / "inventory.sqlite3")
    monkeypatch.setattr(window, "_create_ui_automation_service", Service)
    _open_settings(window)
    window.settings_workspace.open_field("artist_name_preferred_spellings")
    panel = window.findChild(ArtistChoices)
    assert panel is not None
    panel.button.click()
    qtbot.waitUntil(panel.listing.isVisible)
    lines = panel.listing.toPlainText().splitlines()
    when = local_time_text(at)
    assert "3 saved spellings" in lines
    assert f"Björk · {when} · For every album" in lines and f"AC/DC · {when}" in lines
    assert f"{when} · Björk · Spelling saved" in lines
    assert f"{when} · The spelling Björk was saved" in lines
    assert "2026-12-31T" not in panel.listing.toPlainText()
    asked: list[str] = []
    monkeypatch.setattr(window.tools_wiring, "open_tool", asked.append)
    link = panel.findChild(QPushButton, "artistNamesToolLink")
    assert link is not None and link.isVisible() and link.property("kind") == "quiet"
    link.click()
    assert asked == ["artist_names"]


def test_try_rules_is_there_before_a_change_and_shows_the_saved_rules(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import rule_trial_dialog
    from beatneat.ui.rule_trial_dialog import RuleTrialDialog

    window = _window(qtbot, tmp_path / "inventory.sqlite3")
    _open_settings(window)
    workspace = window.settings_workspace
    link = workspace.findChild(QPushButton, "settingsTryRulesLink")
    assert link is not None and link.isVisible() and not workspace.save_bar.isVisible()
    assert link.property("kind") == "quiet" and "Library" in link.toolTip()
    link.click()
    assert "Library" in workspace.save_status.text()
    actions = window.library_actions_controller
    monkeypatch.setattr(actions, "inventory_selection_count", lambda: 1)
    monkeypatch.setattr(
        actions, "tag_editor_track_source", lambda **_: lambda: ((8, Path("Song.mp3")),)
    )
    changes: list[Any] = []

    def work(_factory: Any, _ids: Any, _saved: Any, changed: Any, **_kwargs: Any) -> Any:
        changes.append(changed)
        return {"tracks": [{"record_id": 8, "path": None, "saved": None, "draft": None}]}

    monkeypatch.setattr(rule_trial_dialog, "compare_rules", work)
    link.click()
    dialog = window.findChild(RuleTrialDialog)
    qtbot.waitUntil(dialog.table.isVisible, timeout=5000)
    # Nothing is changed: one column, the saved rules.
    assert changes == [{}]
    assert dialog.table.isColumnHidden(2) and not dialog.table.isColumnHidden(1)
    dialog.reject()


def test_compare_backups_says_its_sentence_once(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.messages_settings import TOOL_COPIES

    window = _window(qtbot, tmp_path / "inventory.sqlite3")
    _open_settings(window)
    window.settings_workspace.open_field("backup_compare_depth")
    shown = [
        label
        for label in window.settings_workspace.findChildren(QLabel)
        if label.text() == TOOL_COPIES() and label.isVisible()
    ]
    assert len(shown) == 1


def test_playlist_links_carry_no_play_icon(qtbot: Any) -> None:
    from beatneat.ui.playlists_page import PlaylistsPage

    page = PlaylistsPage(lambda: None)
    qtbot.addWidget(page)
    links = {button.text(): button for button in page.findChildren(QPushButton)}
    for name in ("Check Plex repeats", "Plex repeat settings"):
        assert links[name].property("actionIcon") == "none"


def test_repair_checks_stand_on_one_line(qtbot: Any) -> None:
    from beatneat.ui.wrapping_check_box import WrappingCheckBox
    from beatneat.ui.wrapping_row import WrappingRowLayout

    row = QWidget()
    qtbot.addWidget(row)
    layout = WrappingRowLayout(row)
    boxes = [WrappingCheckBox(name) for name in ("Broken MP3 endings", "Wrong MP3 lengths")]
    for box in boxes:
        layout.addWidget(box)
    # Larger text: until now the first box was too narrow for its words.
    boxes[0].resize(60, 40)
    boxes[1].resize(boxes[1].sizeHint())
    layout.setGeometry(QRect(0, 0, 900, 40))
    assert boxes[0].geometry().top() == boxes[1].geometry().top()
    assert boxes[0].height() == boxes[1].height()
