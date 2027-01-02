"""Tool preferences, exact scope and playlist editing."""

import pytest
from pydantic import ValidationError

from beatneat.config import UserSettings
from beatneat.ui.repair_files_tool import KINDS
from beatneat.ui.settings_layout import placement


def test_tool_defaults_and_locations(qapp):
    from beatneat.ui.tool_defaults import ToolDefaults, folder_recursive, repair_checks

    saved = UserSettings()
    assert saved.tool_sync_compare == "both"
    assert not saved.tool_deep_after
    assert saved.tool_trim_seconds == 10
    assert saved.tool_playlist_order == "as_listed"
    assert repair_checks(saved) == KINDS
    saved = saved.model_copy(update={"default_recursive": False, "tool_check_flac_rebuild": False})
    assert folder_recursive(saved)
    assert not folder_recursive(saved.model_copy(update={"tool_folder_depth": "library"}))
    assert "flac_rebuild" not in repair_checks(saved)
    changed = saved.model_copy(
        update={
            "tool_trim_seconds": 20,
            "tool_deep_after": True,
            "tool_playlist_order": "key_and_energy",
            "tool_sync_compare": "covers",
        }
    )
    controls = ToolDefaults(saved)
    controls.set_values(changed)
    for field, value in controls.values().items():
        assert value == getattr(changed, field)
    assert placement("backup_compare_depth").group == "safety"
    assert placement("backup_compare_mirror_roots").section == "compare_music"
    assert placement("tool_playlist_order").section == "playlist_defaults"
    with pytest.raises(ValidationError):
        UserSettings(tool_trim_seconds=30)


def test_listening_lengths_are_translatable_choices():
    from beatneat.messages import Message
    from beatneat.ui.setting_details.tool_defaults import ROWS

    row = next(row for row in ROWS if row.field == "tool_trim_seconds")
    assert all(isinstance(label, Message) for _, label in row.choices)
    assert [(n, label()) for n, label in row.choices] == [(5, "5 s"), (10, "10 s"), (20, "20 s")]


def test_hearing_both_edges_leaves_cut_alone(qapp):
    from beatneat.ui.audio_trim_detail import TrimDetail

    detail = TrimDetail()
    detail.set_listening_seconds(5)
    heard = []
    for edge in detail.edges.values():
        edge.play.connect(lambda first, length: heard.append((first, length)))
        edge._length = 42.0
        edge._play_kept()
        assert edge.cut is None
    assert heard == [(0, 5), (37, 5)]


def test_pairs_and_sources_resize_without_changes(qtbot):
    from PySide6.QtWidgets import QComboBox

    from beatneat.ui.segmented_choice import SegmentedChoice, SourceChoice

    choices = (("one", "First choice"), ("two", "Second choice"))
    source = SourceChoice("Source", choices)
    assert isinstance(source, QComboBox) and not source.isEditable()
    source.set_choice_off("two", "Unavailable")
    assert not source.model().item(1).isEnabled()
    pair = SegmentedChoice("View", choices)
    qtbot.addWidget(pair)
    pair.set_value("two")
    changes = []
    pair.chosen.connect(changes.append)
    pair.resize(70, 50)
    pair.show()
    qtbot.waitUntil(pair.menu.isVisible)
    assert pair.menu.currentData() == "two"
    pair.resize(700, 50)
    qtbot.waitUntil(pair.menu.isHidden)
    assert pair.value() == "two" and not changes


def test_order_roundtrip(qapp):
    from beatneat.domain.playlist_recipe_fields import PlaylistRecipeSort
    from beatneat.ui.playlist_builder_parts import PlaylistOrder

    part = PlaylistOrder()
    part.set_value("musical_key", then_by="energy", then_descending=True)
    assert part.secondary() == {"then_by": "energy", "then_descending": True}
    assert part.field.isEditable()
    part.set_value("key_and_energy")
    assert part.value() == ("key_and_energy", False) and part.secondary() == {}
    part.set_value("bpm")
    assert part.secondary() == {}
    original = PlaylistRecipeSort(field="bpm").model_dump()
    assert "then_by" not in original
    for bad in (
        {"field": "bpm", "then_by": "bpm"},
        {"field": "random", "seed": 8, "then_by": "title"},
        {"field": "title", "then_descending": True},
    ):
        with pytest.raises(ValidationError):
            PlaylistRecipeSort.model_validate(bad)


def test_linked_editions_and_aliases(qapp):
    from beatneat.ui.local_lookups import LibraryIndex
    from beatneat.ui.measuring_parts import MeasureScope

    index = LibraryIndex()
    index.add("Rock/one.mp3", "El Niño", "Night", "Band", 1990)
    index.add("Jazz/one.mp3", "Other", "Night", "Else", 2000)
    index.add("Jazz/two.mp3", "El Niño", "Night", "Band", 2010)
    index.alias("Nino, One", "El Niño")
    index.alias("Out of scope", "Absent")
    index.finish()
    assert not index.matches("artist", "out of scope")
    assert index.matches("folder", "jaz")[0].count == 2
    assert not index.matches("folder", "new drive")
    assert "El Niño" in index.matches("artist", "nino,")[0].label
    page = MeasureScope()
    page.kind.setCurrentIndex(page.kind.findData("album"))
    page.install_index(index)
    page.album_artist.setText("Band")
    matches = index.matches("album", "nig", "band")
    assert len(matches) == 2
    page.choose_album(matches[0])
    assert page.scope() == {"paths": ["Rock/one.mp3"]}
    seen = []
    page.changed.connect(lambda: seen.append(page.scope()))
    page.album.setText("Different")
    assert "paths" not in seen[-1]
    assert "paths" not in page.scope()


def test_portable_conversion(qapp):
    from beatneat.domain.sound_chain import SaveStep, SoundChain, SoundPlace
    from beatneat.ui.sound_workshop import portable_recipe

    source = SoundChain(steps=(SaveStep(),), place=SoundPlace.REPLACE)
    assert not portable_recipe(source).in_place
    export = source.placed(SoundPlace.EXPORT_ONLY, "D:/Library", by_album=True)
    assert portable_recipe(export).folder is None and portable_recipe(export).by_album


def test_artist_removal_needs_a_fresh_decision():
    from beatneat.ui.artist_names_tool import ArtistNamesTool

    action = next(item for item in ArtistNamesTool.actions if item.key == "remove_choice")
    assert action.writes == "change"

    class Refuse:
        def artist_name_overrides(self):
            return {"items": []}

        def remove_artist_name_override(self, *_):
            pytest.fail("stale choice")

    tool = ArtistNamesTool()
    from types import SimpleNamespace

    result = tool.apply_action(
        Refuse(), "remove_choice", SimpleNamespace(context=("id", "Name")), lambda *_: None
    )
    assert not result.count


def test_setting_link_keeps_scope(qtbot):
    from beatneat.ui.tool_header import ToolHeader

    header = ToolHeader()
    qtbot.addWidget(header)
    seen = []
    header.set_settings(
        ("tool_trim_seconds", "audio_trim_keep_seconds"),
        UserSettings(tool_trim_seconds=20),
        seen.append,
    )
    assert "20" in header.control_list.currentText()
    header.control_list.setCurrentIndex(1)
    header.control_link.click()
    assert seen == ["audio_trim_keep_seconds"]


def test_typing_never_binds_an_overwrite(qtbot):
    from PySide6.QtCore import Qt

    from beatneat.ui.playlist_builder_parts import TO_EXISTING, PlaylistDestination

    dest = PlaylistDestination()
    qtbot.addWidget(dest)
    dest.set_targets(
        [
            {"title": "Evening", "rating_key": str(i), "leaf_count": i, "smart": i == 3}
            for i in (1, 2, 3)
        ],
        file_available=False,
        default_folder="",
    )
    dest.buttons[TO_EXISTING].click()
    assert not dest.playlist_key
    dest.playlist.setCurrentIndex(1)
    assert dest.playlist_key == "2"
    edit = dest.playlist.lineEdit()
    edit.selectAll()
    qtbot.keyClicks(edit, "Even")
    assert dest.playlist_key is None
    qtbot.keyClick(edit, Qt.Key.Key_Escape)
    assert dest.playlist_key is None
    dest.playlist.setCurrentIndex(2)
    assert dest.playlist_key is None


@pytest.mark.parametrize("theme", ["midnight", "light"])
@pytest.mark.parametrize("size", ["medium", "large"])
def test_styled_tool_routes(qtbot, qapp, monkeypatch, tmp_path, theme, size):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui import messages_settings
    from beatneat.ui.app import build_main_window
    from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
    from beatneat.ui.fonts import register_bundled_fonts
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace
    from beatneat.ui.service_task import TaskRunner
    from beatneat.ui.setting_details.tool_defaults import ROWS
    from beatneat.ui.tool_preferences import FIELDS
    from beatneat.ui.tools_open_audio import open_mood

    assert qapp.platformName() == "offscreen"
    register_bundled_fonts()
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(
        theme=theme,
        font_size=size,
        tool_trim_seconds=20,
        tool_deep_after=True,
        tool_folder_depth="here",
        tool_playlist_order="field",
        tool_sync_compare="covers",
    )
    engine = create_database(tmp_path / "songs.sqlite3")
    factory = create_session_factory(engine)
    old = qapp.styleSheet()
    window = build_main_window(
        qapp, settings, lambda: MainWindow(factory, user_settings=settings, defer_startup_work=True)
    )
    qtbot.addWidget(window)
    try:
        window.resize(1250, 900)
        window.show()
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.lazy_pages.ensure(Workspace.LIBRARY)
        window.resize(1000, 700)
        qapp.processEvents()
        folder = window.library_workspace.folder_button
        assert folder.width() >= folder.fontMetrics().horizontalAdvance(folder.text()) + 22
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.lazy_pages.ensure(Workspace.TOOLS)
        tools = window.tools_wiring
        pages = window.tools_workspace.pages

        def inspect(page):
            for width in (875, 1360):
                window.resize(width, 860)
                qapp.processEvents()
                assert page.isVisible() and not page.grab().isNull()

        for name in (
            "backup_compare",
            "artist_names",
            "missing_albums",
            "folder_art",
            "release_ids",
            "credits",
            "comment_frames",
            "repair_files",
        ):
            tools.open_tool_window(name)
            if name in {"release_ids", "credits", "comment_frames"}:
                assert window.navigation.currentRow() == Workspace.ACTIVITY
                page = window.tools_workspace.current_moved_page()
            else:
                assert window.navigation.currentRow() == Workspace.TOOLS
                page = window.tools_workspace.run_page
            assert page is not None
            inspect(page)
            assert page.adapter.key == name
            if name in FIELDS and page._view is not None:
                combo = page._view.shell.header.control_list
                assert combo.currentData() in FIELDS[name]
                assert (
                    combo.width() >= combo.fontMetrics().horizontalAdvance(combo.currentText()) + 28
                )
        for visit in (
            tools.open_plex_sidecars,
            tools.open_plex_sync_scope,
            tools.show_research_page,
            tools.open_tempo_key,
            lambda: open_mood(tools),
            tools.open_audio_leveling,
            tools.open_format_conversion,
            tools.open_audio_trim,
            tools.open_plex_playlists,
        ):
            visit()
            inspect(pages.currentWidget())
            if visit == tools.open_audio_leveling:
                level = window.tools_workspace._sound_workshop.page
                values = level.header.control_list
                assert values.findData("audio_leveling_target_lufs") >= 0
                # Leveling never reads the loudness that a converted copy's tags use.
                assert values.findData("loudness_tags_reference_lufs") < 0
            if visit == tools.open_format_conversion:
                shop = window.tools_workspace._sound_workshop
                assert shop.head.preset.findData("mp3") >= 0
                shop.head.preset.activated.emit(shop.head.preset.findData("mp3"))
                assert shop.chain.steps[-1].target.value == "mp3"
                assert shop.steps._wanted_kinds is not None
        builder = tools._playlists_dialog
        assert builder is not None
        builder._load_recipe(None)
        assert builder.order.order.currentData() == "field"
        builder.source.setFocus()
        qtbot.keyClick(builder.source, Qt.Key.Key_Down)
        assert builder.source.value() in {"selected", "m3u"}
        before = builder.source.currentIndex()
        inspect(pages.currentWidget())
        assert builder.source.currentIndex() == before
        workspace = window.settings_workspace
        window.resize(1000, 700)
        for row in ROWS:
            window.navigation_controller.setup_open_settings(row.field)
            qapp.processEvents()
            status = workspace.search_status
            assert status.wordWrap() or status.width() >= status.fontMetrics().horizontalAdvance(
                status.text()
            )
            assert workspace.current_group() == placement(row.field).group
            assert len(workspace.findChildren(QWidget, SETTINGS_BY_FIELD[row.field].control)) == 1
            assert not workspace.grab().isNull()
        assert window.settings_form.settings_from_controls() == settings
        window.resize(1520, 940)
        qapp.processEvents()
        workspace.show_profile_state(workspace.profile_combo.currentData(), (), {})
        qapp.processEvents()
        workspace.profile_combo.showPopup()
        menu = workspace.profile_menu
        qtbot.waitUntil(menu.isVisible)
        try:
            label = messages_settings.PROFILE_DIFFERENCES()
            compare = next(a for a in menu.actions() if a.text().startswith(label))
            assert compare.text().split() == [*label.split(), "0"]
            assert not compare.isEnabled()
            bounds = menu.actionGeometry(compare)
            assert menu.rect().contains(bounds)
            assert menu.width() >= menu.sizeHint().width()
            assert bounds.width() >= menu.fontMetrics().horizontalAdvance(compare.text()) + 28
        finally:
            menu.close()
    finally:
        window.hide()
        qapp.setStyleSheet(old)


def test_lookups_at_library_scale(qtbot):
    from time import perf_counter

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLineEdit

    from beatneat.ui.local_lookups import LibraryIndex, Suggestions

    index = LibraryIndex()
    for i in range(300_000):
        index.add(f"Collection/{i // 10}/{i}.flac", f"Band {i}", f"Set {i // 10}", "Guest", 1990)
    index.alias("Café, Two", "Band 140")
    index.finish()
    edit = QLineEdit()
    qtbot.addWidget(edit)
    edit.show()
    edit.setFocus()
    picker = Suggestions(edit, "artist", multiple=True)
    picker.use(index)
    started = []
    edit.returnPressed.connect(lambda: started.append(1))
    measured = []
    for term in ("Band 299999", "23", "No such artist", "Earlier; cafe, tw"):
        start = perf_counter()
        edit.setText(term)
        picker.refresh(term, popup=False)
        measured.append(perf_counter() - start)
    for field, phrase, other in (
        ("album", "Set 29999", "guest"),
        ("album_artist", "guest", "29999"),
        ("folder", "29999", ""),
    ):
        start = perf_counter()
        assert index.matches(field, phrase, other)[0].count == 10
        measured.append(perf_counter() - start)
    print("300000 tracks. Slowest completion in ms", round(max(measured) * 1000, 1))
    assert max(measured) < 0.25
    assert picker.hits[0].value == "Band 140"
    picker.complete()
    qtbot.waitUntil(picker.popup().isVisible)
    qtbot.keyClick(picker.popup(), Qt.Key.Key_Down)
    qtbot.keyClick(picker.popup(), Qt.Key.Key_Return)
    assert edit.text() == "Earlier; Band 140" and not started
    picker.complete()
    qtbot.waitUntil(picker.popup().isVisible)
    qtbot.keyClick(picker.popup(), Qt.Key.Key_Escape)
    assert not picker.popup().isVisible() and not started


def test_preview_spelling_removal_and_refuse_changed_entry():
    from types import SimpleNamespace

    from beatneat.ui.artist_names_tool import READY, Artist, ArtistNamesTool

    item = {
        "identity_id": "k:band",
        "canonical": "Band",
        "own_pick": True,
        "preferred_spelling": "BAND",
    }
    row = SimpleNamespace(key="k:band", left_out=False, payload=Artist(item, READY))
    saved = {"identity_id": row.key, "canonical": "Band", "operation_id": "first"}
    removed = []
    service = SimpleNamespace(
        artist_name_overrides=lambda: {"items": [saved]}, remove_artist_name_override=removed.append
    )
    tool = ArtistNamesTool()
    preview = tool.run_action(service, "remove_choice", [row], {})
    assert preview.spec and preview.count == 1 and not removed
    assert "BAND" in str(preview.spec.rows)
    saved["operation_id"] = "second"
    assert not tool.apply_action(service, "remove_choice", preview, lambda *_: None).count
    assert not removed
    fresh = tool.run_action(service, "remove_choice", [row], {})
    assert tool.apply_action(service, "remove_choice", fresh, lambda *_: None).count == 1
    assert removed == [row.key]


def test_more_fields_refresh_counts_without_changing_typed_rule(qtbot):
    from beatneat.ui.local_lookups import TEXT_FIELDS, Suggestions
    from beatneat.ui.playlist_rule_rows import PlaylistRules

    page = PlaylistRules()
    qtbot.addWidget(page)
    page.set_counts({field: {"Café, Two": 3} for field in TEXT_FIELDS})
    page.add_field_rule("composer")
    editor = page.field_rows[0][0].value
    picker = editor.completer()
    assert isinstance(picker, Suggestions)
    editor.setText("cafe,")
    picker.refresh(editor.text(), popup=False)
    assert picker.hits[0].count == 3 and picker.hits[0].value == "Café, Two"
    page.set_counts({"composer": {"Other": 1}})
    picker.refresh(editor.text(), popup=False)
    assert not picker.hits and editor.text() == "cafe,"
    picker.refresh("oth", popup=False)
    assert picker.hits[0].value == "Other"


def test_completion_arrows_do_not_accept_or_repeat(qtbot):
    from PySide6.QtCore import QModelIndex, Qt
    from PySide6.QtWidgets import QLineEdit

    from beatneat.ui.local_lookups import LibraryIndex, Suggestions
    from beatneat.ui.tool_suggestions import Suggestion
    from beatneat.ui.tool_suggestions import Suggestions as ServerChoices

    edit = QLineEdit()
    qtbot.addWidget(edit)
    edit.show()
    remote = ServerChoices(edit)
    remote.items = (
        Suggestion("1", "First", "Same", "first"),
        Suggestion("2", "Final", "Same", "final"),
    )
    edit.setFocus()
    qtbot.keyClicks(edit, "fi")
    qtbot.keyClick(edit, Qt.Key.Key_Down)
    assert edit.text() == "fi"
    remote.completer.activated[QModelIndex].emit(remote.popup.currentIndex())
    assert edit.text() == "Final"

    other = QLineEdit()
    qtbot.addWidget(other)
    other.show()
    local = Suggestions(other, "artist")
    index = LibraryIndex()
    index.counts("artist", {"First": 1, "Final": 2})
    local.use(index)
    other.setFocus()
    qtbot.keyClicks(other, "fi")
    qtbot.waitUntil(local.popup().isVisible)
    qtbot.keyClick(local.popup(), Qt.Key.Key_Down)
    assert other.text() == "fi"
    qtbot.keyClick(local.popup(), Qt.Key.Key_Escape)
    assert other.text() == "fi"
