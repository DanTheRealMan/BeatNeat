"""0.9.10: where the keyboard is after a step, and what a screen reader hears of it.

After Check, Apply, Undo and Cancel the focus is on the result of that step. What happens by
itself is only announced. A control that has the focus can be seen, in every pane around it."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QAccessible, QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QScrollArea, QWidget
from tests.ui import mood_library as moods
from tests.ui import sound_pages as sound
from tests.ui import test_audio_trim_page as trim
from tests.ui import test_v0910_activity_trim_run as activity
from tests.ui import test_v0910_why_kept_panel as why
from tests.ui import test_v0910q_changed_files as changed
from tests.ui import test_v0910r_leveling_workbench as leveling
from tests.ui import test_v0910r_tempo_key_workbench as tempo
from tests.ui import test_v0911_sound_steps as sound_steps
from tests.ui import test_v099c_tools_page as tools
from tests.ui import test_v099k_cover_facts as covers
from tests.ui import test_v099k_decode_check as decode
from tests.ui.look_alikes_pages import look_alikes_page
from tests.ui.measuring_pages import settle, tick
from tests.ui.playlists_page_fakes import open_named, playlists_page
from tests.ui.test_v099_keyboard import _trim
from tests.ui.test_v099a_tool_page import _Service
from tests.ui.tool_pages import idle, open_page, spoken
from tests.ui.tool_stand_in import StandIn

from beatneat.application.activity_feed import ActivityChunk, ActivityDetail
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import activity_workspace, measuring_page, mood_map
from beatneat.ui.activity_workspace import UndoState
from beatneat.ui.focus_order import focus_run
from beatneat.ui.genres_segmented import Segmented
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.main_window import MainWindow
from beatneat.ui.mood_songs import FIELDS, MoodSongs, song_of
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_rail import ReviewDecidedProgress, ReviewFiltersRail, ReviewStateSegment
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_catalog import ADAPTERS
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import CheckSummary

run = leveling.run
songs = tempo.songs
_with_addon = tempo._with_addon
_WAIT = 25_000


@pytest.fixture(autouse=True)
def said(monkeypatch: pytest.MonkeyPatch, qapp: QApplication) -> list[str]:
    """Every announcement, in turn."""

    monkeypatch.setattr(measuring_page, "_POLL_MS", 10)
    words: list[str] = []
    send = QAccessible.updateAccessibility

    def note(event: Any) -> None:
        if hasattr(event, "message"):
            words.append(event.message())
        send(event)

    monkeypatch.setattr(QAccessible, "updateAccessibility", note)
    return words


def _active(qtbot: Any, widget: QWidget) -> None:
    """The offscreen platform can take the active window back; without it nothing has the focus."""

    window = widget.window()

    def active() -> bool:
        window.activateWindow()
        return QApplication.activeWindow() is window

    QApplication.processEvents()
    qtbot.waitUntil(active)


def _press(
    qtbot: Any,
    widget: QWidget,
    key: Qt.Key = Qt.Key.Key_Space,
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    _active(qtbot, widget)
    widget.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(widget, key, modifier)


def _focus(qtbot: Any, page: QWidget) -> QWidget | None:
    qtbot.wait(30)  # the page stands still
    _active(qtbot, page)
    return page.window().focusWidget()


def _in_view(widget: QWidget) -> bool:
    """Whether the top of ``widget`` can be seen in every pane around it."""

    area = widget.parentWidget()
    while area is not None:
        if isinstance(area, QScrollArea) and area.widget() is not None:
            held = area.widget()
            if held.isAncestorOf(widget):
                top = widget.mapTo(area.viewport(), QPoint(0, 0))
                part = QRect(top.x(), top.y(), 1, min(widget.height(), 12))
                if not area.viewport().rect().contains(part):
                    return False
        area = area.parentWidget()
    return True


# The search for a tool -------------------------------------------------------------------------


@pytest.fixture
def hub(qtbot: Any, tmp_path: Path) -> Iterator[tools._Hub]:
    made = tools._Hub(qtbot, tmp_path)
    made.show()
    yield made
    made.tools.shutdown()
    made.engine.dispose()


def _search(qtbot: Any, hub: Any, words: str) -> Any:
    _active(qtbot, hub.tools)
    hub.page.finder.setFocus()
    QTest.keyClicks(hub.page.finder, words)
    results = hub.page.results
    qtbot.waitUntil(lambda: hub.page._query == words)
    assert len(results.rows) > 2, [match.key for match in results.matches]
    assert all(row.isVisible() for row in results.rows), [
        match.key
        for match, row in zip(results.matches, results.rows, strict=True)
        if not row.isVisible()
    ]
    qtbot.waitUntil(lambda: len(results.rows) > 2 and results.rows[-1].isVisible())
    return results


def test_enter_opens_the_result_that_the_arrows_reached(qtbot: Any, hub: Any) -> None:
    results = _search(qtbot, hub, "audio")
    results.rows[0].setFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(results.rows[0], Qt.Key.Key_Down)
    reached = QApplication.focusWidget()
    assert reached is results.rows[1] is results.current_row and _in_view(reached)
    second = results.matches[1]
    QTest.keyClick(reached, Qt.Key.Key_Return)
    chosen = second.opens or second.key
    adapter = hub.tools.run_page.adapter
    assert ("open", chosen) in hub.asked or (adapter is not None and adapter.key == chosen)


def test_tab_takes_the_mark_along_and_the_field_keeps_the_arrows(
    qtbot: Any, hub: Any, said: list[str]
) -> None:
    results, finder = _search(qtbot, hub, "audio"), hub.page.finder
    results.rows[2].setFocus(Qt.FocusReason.TabFocusReason)
    assert results.current == 2
    finder.setFocus()
    QTest.keyClick(finder, Qt.Key.Key_Up)
    assert QApplication.focusWidget() is finder and results.current == 1
    assert results.matches[1].name in said[-1]


# Review ----------------------------------------------------------------------------------------


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    created = MainWindow(
        create_session_factory(engine), user_settings=UserSettings(), defer_startup_work=True
    )
    qtbot.addWidget(created)
    yield created
    created.close()
    engine.dispose()


def test_tab_goes_through_review_to_the_mood_measurements(qtbot: Any, window: Any) -> None:
    window.resize(1080, 700)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.wait(200)
    mood = window.review_page.review_mood_button
    qtbot.waitUntil(mood.isVisible)
    _active(qtbot, window)
    window.navigation.setFocus(Qt.FocusReason.TabFocusReason)
    seen: list[QWidget] = []
    while mood not in seen:
        focus = QApplication.focusWidget()
        assert focus is not None and focus not in seen, [stop.objectName() for stop in seen]
        assert focus.isVisible()
        seen.append(focus)
        QTest.keyClick(focus, Qt.Key.Key_Tab)
    assert spoken(window.review_workspace.proposal_scroll) == "Selected proposal"


# Apply, Undo and Check --------------------------------------------------------------------------


def _write_and_undo(qtbot: Any, page: Any, done: Callable[[], None]) -> None:
    """Apply, then Undo, from the keyboard: each time the card with the count has the focus."""

    for button in (page.bar.apply_button, page.bar.undo_button):
        assert button.isVisible() and button.isEnabled()
        _press(qtbot, button)
        done()
        assert _focus(qtbot, page) is page.outcome, button.text()
        assert page.outcome.message_label.text() in spoken(page.outcome)
        assert _in_view(page.outcome)


def test_leveling_ends_on_its_card(qtbot: Any, run: Any) -> None:
    leveling._songs(run)
    service = leveling._Leveling(run)
    page = leveling._page(qtbot, service, confirm=lambda *_: True)
    leveling._measure(qtbot, page, service)
    tick(page, "01 Loud.flac")

    def done() -> None:
        settle(qtbot, page, lambda: page.stage == "review" and not page.outcome.isHidden())

    try:
        _write_and_undo(qtbot, page, done)
    finally:
        page.shutdown()


def test_tempo_and_key_end_on_their_card(qtbot: Any, songs: Any) -> None:
    tempo._library(songs)
    service = tempo._Tempo(songs)
    page = tempo._page(qtbot, service, confirm=lambda *_: True)
    tempo._measure(qtbot, page, service)
    tick(page, "01 Empty.mp3")

    def done() -> None:
        settle(qtbot, page, lambda: page.stage == "review" and not page.outcome.isHidden())

    try:
        _write_and_undo(qtbot, page, done)
    finally:
        page.shutdown()


def _mood(qtbot: Any, view: str = "list") -> tuple[Any, Any]:
    service = moods.MoodRuns(moods.few_songs())
    page = moods.mood_page(service)
    qtbot.addWidget(page)
    page.show()
    page.show_view(view)
    page.open_saved()
    moods.read(qtbot, page)
    return page, service


def test_moods_end_on_their_card(qtbot: Any) -> None:
    page, _service = _mood(qtbot)
    tick(page, "Quiet Hours.mp3", "Lantern.mp3")

    def done() -> None:
        settle(qtbot, page, lambda: page.stage == "review" and not page.outcome.isHidden())
        moods.read(qtbot, page)

    try:
        _write_and_undo(qtbot, page, done)
    finally:
        page.shutdown()


def test_a_person_who_goes_on_working_keeps_the_place(qtbot: Any, said: list[str]) -> None:
    """Apply runs, and the person is in the list again: the result is said, the focus stays."""

    page, service = _mood(qtbot)
    tick(page, "Quiet Hours.mp3")
    del said[:]
    _press(qtbot, page.bar.apply_button)
    page.header.help_button.setFocus(Qt.FocusReason.TabFocusReason)
    settle(qtbot, page, lambda: page.stage == "review" and not page.outcome.isHidden())
    moods.read(qtbot, page)
    assert _focus(qtbot, page) is page.header.help_button
    assert page.outcome.message_label.text() in said
    assert service is not None
    page.shutdown()


def test_nothing_takes_the_field_from_a_person_who_types(qtbot: Any, said: list[str]) -> None:
    page, _service = _mood(qtbot)
    field = QLineEdit(page)
    field.show()
    _active(qtbot, page)
    field.setFocus()
    QTest.keyClicks(field, "Lan")
    page.keyboard.began(page.bar.apply_button, "card")
    page.outcome.show_outcome("3 songs changed.", "success")
    assert _focus(qtbot, page) is field and "3 songs changed." in said
    page.shutdown()


def test_changed_files_gives_the_focus_to_what_it_found(qtbot: Any, said: list[str]) -> None:
    page, ends = changed.page_with_findings(qtbot)
    page.resize(1200, page.height())  # wide enough for the filters side by side
    try:
        before = page._preview.get("checked_at")
        _press(qtbot, page.check_button)
        qtbot.waitUntil(
            lambda: page.check_button.isEnabled() and page._preview.get("checked_at") != before,
            timeout=_WAIT,
        )
        assert _focus(qtbot, page) is page.table and page.table.currentIndex().isValid()
        chip = next(button for button in page.chips.buttons.values() if button.text().endswith("0"))
        _press(qtbot, chip)
        qtbot.waitUntil(lambda: page.check_button.isEnabled() and not page.table.isVisible())
        assert _focus(qtbot, page) is chip
        assert page.list_note.text() and page.list_note.text() in said
    finally:
        for end in ends:
            end()


def test_the_decode_check_says_each_step_and_keeps_the_focus(qtbot: Any, said: list[str]) -> None:
    service = decode._Service()
    page = decode._page(qtbot, service)
    try:
        _press(qtbot, page.start_button)
        qtbot.waitUntil(lambda: bool(service.audits))
        assert _focus(qtbot, page) is page.pause_button
        assert page.run_line.title_label.text() in said
        _press(qtbot, page.pause_button)
        assert _focus(qtbot, page) is page.continue_button
        paused = page.run_line.title_label.text()
        assert paused in said
        _press(qtbot, page.continue_button)
        assert _focus(qtbot, page) is page.pause_button
        service.release.set()
        decode._idle(qtbot, page)
        focus = _focus(qtbot, page)
        assert focus in (page.table, page.outcome), focus
        words = page.outcome.message_label.text() or page.summary.headline_label.text()
        assert focus is page.outcome or words in said
    finally:
        service.release.set()
        page.shutdown()


def test_cover_facts_say_their_errors_and_ends(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, said: list[str]
) -> None:
    page = covers._page(qtbot, monkeypatch)
    page._on_coverage_failed("coverage", "The example count failed.")
    qtbot.wait(20)
    assert any("The example count failed." in words for words in said)
    page._on_coverage("coverage", covers._coverage(10, 2))
    page._run_ended({"status": "cancelled", "progress": {"done": 2, "total": 8}})
    qtbot.wait(20)
    assert page.outcome.message_label.text() in said
    page.shutdown()


# Every control with the focus can be seen --------------------------------------------------------


def _sound_page(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    service = sound.FakeSound()
    page, _asked = sound_steps._open(qtbot, service)
    sound.check_songs(qtbot, page, service)
    page.table.selectRow(0)
    return page


def _playlists_page(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    page, _service, _asked = playlists_page(qtbot)
    open_named(qtbot, page, "Kitchen")
    return page


_PAGES: dict[str, Callable[[Any, pytest.MonkeyPatch], ToolShell]] = {
    "sound": _sound_page,
    "playlists": _playlists_page,
    "trim": _trim("song"),
    "mood": lambda qtbot, _monkeypatch: _mood(qtbot, "map")[0],
    "look-alikes": look_alikes_page,
}


@pytest.mark.parametrize("letters", ["medium", "large"])
@pytest.mark.parametrize("name", _PAGES)
def test_tab_never_goes_where_nobody_sees_it(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, name: str, letters: str
) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    sheet = app.styleSheet()
    app.setStyleSheet(stylesheet_for_theme("light", letters))
    page = _PAGES[name](qtbot, monkeypatch)
    try:
        for size in ((1000, 680), (1500, 950)):
            page.resize(*size)
            page.show()
            qtbot.wait(60)
            stops = [
                stop
                for stop in focus_run(page)
                if stop.isVisible()
                and stop.isEnabled()
                and stop.focusPolicy() & Qt.FocusPolicy.TabFocus
            ]
            _active(qtbot, page)
            page.header.back_button.setFocus(Qt.FocusReason.TabFocusReason)
            for key in (Qt.Key.Key_Backtab, Qt.Key.Key_Tab):
                modifier = (
                    Qt.KeyboardModifier.ShiftModifier
                    if key == Qt.Key.Key_Backtab
                    else Qt.KeyboardModifier.NoModifier
                )
                for _step in range(2 * len(stops)):
                    QTest.keyClick(page.window().focusWidget(), key, modifier)
                    focus = page.window().focusWidget()
                    assert focus is not None
                    if focus is page.header.back_button:
                        break
                    if page.isAncestorOf(focus):
                        assert _in_view(focus), (size, focus.objectName())
    finally:
        app.setStyleSheet(sheet)
        for end in getattr(page, "end_of_test", ()):
            end()


# What a reader hears where the focus stays ------------------------------------------------------


def test_trim_says_the_decision_and_the_song_that_comes_next(
    qtbot: Any, tmp_path: Path, said: list[str]
) -> None:
    """The list goes on by itself, and the focus is on a control that is the same in every song."""

    page = trim.desk_of(qtbot, [trim._finding(number, tmp_path) for number in range(1, 7)]).page
    page.listen()
    qtbot.waitUntil(lambda: trim._idle(page))
    _active(qtbot, page)

    def press(letter: str) -> str:
        del said[:]
        trim._key(page, Qt.Key(ord(letter)))
        qtbot.waitUntil(lambda: trim._idle(page))
        assert len(said) == 1, (letter, said)
        return said[0]

    for letter, decision, number in (
        ("T", "Marked to trim.", 2),
        ("S", "", 3),
        ("N", "stays as it is.", 3),
        ("J", "", 4),
    ):
        words = press(letter)
        assert decision in words and f"Song {number} of" in words, (letter, words)
        assert trim._title(page) in words
        cut = page.detail.edges["end"].heading.text()
        assert cut and cut in words
    press("T")
    assert "Marked to trim." in press("K")  # the song that was marked shows again
    assert press("U") == "1 song marked to trim."
    page.step(1)
    assert "That was the last song." in press("S")
    page.shutdown()


def _undo_row(qtbot: Any, items: tuple[Any, ...]) -> tuple[Any, Any, Callable[..., None]]:
    workspace = activity_workspace.ActivityWorkspace(
        QWidget(), activity._callbacks(undo_chunk=lambda *_: None, load_detail=lambda *_: None)
    )
    qtbot.addWidget(workspace)
    entry = activity._entry()
    workspace.set_feed([entry], entry.at, undo=UndoState(lambda _operation: True))
    workspace.resize(1000, 680)
    workspace.show()
    row = workspace.row(entry.key)
    row.set_expanded(True)

    def show(shown: tuple[Any, ...]) -> None:
        row.set_detail(ActivityDetail(entry.key, entry.tracks, (), undo_items=shown))
        qtbot.wait(30)

    show(items)
    _active(qtbot, workspace)
    return workspace, row, show


def test_undoing_one_song_goes_on_to_the_next_one(qtbot: Any) -> None:
    items = tuple(
        ActivityChunk(f"{number:032x}", 1, activity.SONG_UNDO, title=f"{number} Song.mp3")
        for number in range(activity_workspace.UNDO_ITEM_LIMIT + 3)
    )
    workspace, row, show = _undo_row(qtbot, items)

    def buttons() -> list[QPushButton]:
        return activity._buttons(row, "activityUndoItemButton")

    def focus() -> str:
        widget = _focus(qtbot, workspace)
        assert isinstance(widget, QPushButton), widget
        # A busy computer needs longer than one wait to place 200 new rows.
        qtbot.waitUntil(lambda: _in_view(widget), timeout=_WAIT)
        return spoken(widget)

    buttons()[1].setFocus()
    show((items[0], replace(items[1], undone=True), *items[2:]))
    assert focus().endswith("2 Song.mp3")
    # Another one was undone meanwhile: the focus stays with its song.
    show((replace(items[0], undone=True), replace(items[1], undone=True), *items[2:]))
    assert focus().endswith("2 Song.mp3")
    turn = row._undo_lines[-1].findChildren(QPushButton)[1]
    turn.setFocus()
    turn.click()
    first = activity_workspace.UNDO_ITEM_LIMIT
    assert focus().endswith(f"{first} Song.mp3")
    # Its Undo leaves the person on this page, not on the first one.
    show((*items[:first], replace(items[first], undone=True), *items[first + 1 :]))
    assert focus().endswith(f"{first + 1} Song.mp3")


def test_every_step_opens_on_its_first_step_and_closes_on_the_button(qtbot: Any) -> None:
    area, panel = why._place(qtbot, 480)
    panel.show_view(why._views()["owner"])
    area.resize(480, 680)
    qtbot.wait(30)
    _press(qtbot, panel.steps_button)
    focus = _focus(qtbot, area)
    assert panel.steps_open and focus is panel.steps_tables[0] and _in_view(focus)
    _press(qtbot, panel.steps_button)
    focus = _focus(qtbot, area)
    assert not panel.steps_open and focus is panel.steps_button and _in_view(focus)


# Names and kinds of controls ---------------------------------------------------------------------


def test_empty_review_shows_one_count_even_when_all_the_buttons_fit(qtbot: Any) -> None:
    segment = ReviewStateSegment()
    qtbot.addWidget(segment)
    segment.resize(1400, 60)
    segment.set_current("decide")
    segment.set_counts({})
    assert segment.strip.isHidden()
    assert segment.menu.currentText() == "To decide 0"
    segment.set_counts({"state:approved": 1})
    assert not segment.strip.isHidden()
    assert segment.buttons["approved"].text() == "Approved 1"


def test_the_rail_of_review_has_a_name_for_each_entry(qtbot: Any) -> None:
    rail, progress = ReviewFiltersRail(), ReviewDecidedProgress()
    qtbot.addWidget(rail)
    qtbot.addWidget(progress)
    names = [spoken(button) for button in (*rail.list_buttons.values(), *rail.entries.values())]
    assert all(names) and {"Your decisions", "Inbox"} <= {*names}
    assert spoken(progress.bar) == progress.accessibleName()


def test_the_search_of_the_settings_can_be_cleared_with_the_keyboard(
    qtbot: Any, window: Any
) -> None:
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    qtbot.wait(100)
    box = window.settings_workspace.search_box
    _active(qtbot, window)
    box.setFocus()
    QTest.keyClicks(box, "mood")
    children = QAccessible.queryAccessibleInterface(box)
    assert children.childCount() == 1  # not the magnifier, which only decorates
    qtbot.wait(300)  # the button fades in
    _active(qtbot, window)
    assert window.focusWidget() is box
    QTest.keyClick(box, Qt.Key.Key_Tab)
    clear = QApplication.focusWidget()
    assert clear is not None and clear.parentWidget() is box
    assert spoken(clear) == "Search settings: Clear"
    QTest.keyClick(clear, Qt.Key.Key_Space)
    assert box.text() == "" and QApplication.focusWidget() is box


def test_check_is_said_as_it_reads(qtbot: Any) -> None:
    summary = CheckSummary()
    qtbot.addWidget(summary)
    for words in ("Check 3 files", "Check again"):
        summary.check_button.setText(words)
        assert spoken(summary.check_button) == words


def test_one_of_several_is_a_radio_button_and_tab_reaches_the_chosen_one(qtbot: Any) -> None:
    choice = Segmented("example", "Example", (("a", "First"), ("b", "Second"), ("c", "Third")))
    chips = CountChips([CountChip("a", "First"), CountChip("b", "Second")])
    for widget in (choice, chips):
        qtbot.addWidget(widget)
        widget.show()
    choice.set_value("b")
    parts = [choice.button(value) for value in choice.values()]
    for button in (*parts, *chips.buttons.values()):
        role = QAccessible.queryAccessibleInterface(button).role()
        assert role is QAccessible.Role.RadioButton
    stops = [bool(button.focusPolicy() & Qt.FocusPolicy.TabFocus) for button in parts]
    assert stops == [False, True, False]


def test_use_another_value_says_why_it_is_off(qtbot: Any) -> None:
    tool = StandIn(ADAPTERS["content_mismatch"])
    page, _specs = open_page(qtbot, _Service(), tool)
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(page.rows))
    button = page._view.shell.bar.choose_button
    page._view._with_choices = True
    page.table.clearSelection()
    page._view._update_more(page.adapter, "")
    assert not button.isEnabled()
    assert button.toolTip() == "Choose a result that accepts another value."


# The mood map ------------------------------------------------------------------------------------


def _light(colour: QColor) -> float:
    parts = [
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in colour.getRgbF()[:3]
    ]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def _contrast(one: QColor, other: QColor) -> float:
    low, high = sorted((_light(one), _light(other)))
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_the_map_shows_its_songs_and_the_pick_without_relying_on_shades(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, qapp: QApplication, theme: str
) -> None:
    monkeypatch.setattr(mood_map, "MOST_DOTS", 3)
    sheet = qapp.styleSheet()
    qapp.setStyleSheet(stylesheet_for_theme(theme))
    drawing = mood_map.MoodMap()
    qtbot.addWidget(drawing)
    try:
        drawing.resize(900, 520)
        songs = [song_of(song | {"group": "open"}) for song in moods.many_songs(200)]
        drawing.set_songs(MoodSongs(songs))
        drawing.show()
        ground = QColor(tokens_of(drawing)["sunk"])
        names = [area.adjusted(-8, -5, 8, 5) for area in drawing._label_areas().values()]
        assert drawing.shaded

        def places() -> Iterator[tuple[int, QRect]]:
            for field in drawing.songs.fields(FIELDS, drawing.pick or None):
                row, column = divmod(field, FIELDS)
                top_left = drawing.point_of((column / FIELDS, (row + 1) / FIELDS))
                low_right = drawing.point_of(((column + 1) / FIELDS, row / FIELDS))
                place = QRectF(top_left, low_right)
                if not any(name.intersects(place) for name in names):
                    yield field, place.toRect()

        image = drawing.grab().toImage()
        fields = drawing.songs.fields(FIELDS)
        alone = [
            place
            for field, place in places()
            if not {field - 1, field + 1, field - FIELDS, field + FIELDS} & {*fields}
        ]
        assert len(alone) > 5
        for place in alone:
            left = max(
                _contrast(image.pixelColor(x, place.center().y()), ground)
                for x in range(place.left() - 1, place.left() + 2)
            )
            assert left >= 3, place
        x, y = round(drawing.point_of((0.5, 0)).x()), round(drawing.point_of((0, 0.3)).y())
        axis = max(_contrast(image.pixelColor(near, y), ground) for near in range(x - 2, x + 3))
        assert axis >= 3
        drawing.set_pick(frozenset(range(len(songs))))
        image = drawing.grab().toImage()
        for _field, place in places():
            middle = image.pixelColor(place.center())
            beside = image.pixelColor(place.center() + QPoint(-4, 0))
            assert _contrast(middle, beside) >= 3, place
    finally:
        qapp.setStyleSheet(sheet)
