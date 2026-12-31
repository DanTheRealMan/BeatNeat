"""0.9.10: the Mood tool: a list and a map of the same readings, confirming and filling.

Every test drives the page as a person does, against a made-up Library.
"""

from __future__ import annotations

from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtTest import QTest
from tests.ui.measuring_pages import listed, settle, tick
from tests.ui.mood_library import MoodRuns, few_songs, many_songs, mood_page, read, song

from beatneat.audio.mood_signal import ADDON_REQUIRED
from beatneat.automation.measured_writes import FileWrite
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import MoodViewRepository
from beatneat.ui import measuring_page as pages
from beatneat.ui import mood_settings
from beatneat.ui.mood_map import MoodMap
from beatneat.ui.mood_map_view import MoodMapView, MoodSongModel
from beatneat.ui.mood_page import MoodPage
from beatneat.ui.mood_songs import (
    OPEN_WORDS,
    MoodSongs,
    open_of,
    percent_of,
    song_of,
)
from beatneat.ui.tool_changes import CHANGE_ROLE, CellNote
from beatneat.ui.tool_left_open import LeftOpen
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_DONE, PAGE_REVIEW
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_EXECUTE = "library.mood.batch.execute"
_CONFIRM = "review.mood.confirm"


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pages, "_POLL_MS", 10)
    monkeypatch.setattr(pages, "_RETRY_MS", 10)


def _open(qtbot: Any, service: MoodRuns, view: str = "list", **options: Any) -> MoodPage:
    page = mood_page(service, **options)
    qtbot.addWidget(page)
    page.show()
    page.show_view(view)
    page.open_saved()
    read(qtbot, page)
    return page


def _titles(page: MoodPage) -> list[str]:
    return [row.data.title for row in page.model.rows]


def _at(page: MoodPage, title: str) -> QPoint:
    """Where the dot of this track is."""

    drawn = page.map_view.songs
    at = next(at for at, song in enumerate(drawn.songs) if song.title == title)
    place = drawn.places[at]
    assert place is not None
    return page.map_view.map.point_of(place).toPoint()


# The list ----------------------------------------------------------------------------------------


def test_the_saved_readings_are_listed_in_their_groups(qtbot: Any) -> None:
    page = _open(qtbot, MoodRuns(few_songs()))
    assert [page.group_chips.count(chip.value) for chip in page.chips()] == [4, 2, 0, 2, 1]
    assert _titles(page) == ["Quiet Hours", "Lantern", "Tidewater", "Copper Wire"]
    assert listed(page)[0] == (
        "Quiet Hours · Hollow Pines",
        "Low · 88%",
        "Positive · 82%",
        "(empty) → Calm",
    )
    # Only empty tags are filled and Undo restores them, so the suggestions start ticked.
    assert [row.key for row in page.chosen] == [row.key for row in page.ready_rows]
    assert page.bar.apply_button.text() == "Fill 4 mood tags…"

    page.group_chips.set_value("unknown")
    read(qtbot, page)
    assert listed(page) == [
        ("Fieldnotes · Hollow Pines", "Unknown · 55%", "Unknown · 70%", ""),
        ("Short One · Hollow Pines", "", "", "Track is too short or its duration is unknown"),
    ]


@pytest.mark.parametrize("by_way_of", ["list", "map"])
def test_a_group_that_became_empty_gives_way_to_the_first_one_with_tracks(
    qtbot: Any, by_way_of: str
) -> None:
    """Another window undid the only mood tag: no empty list stands beside the ticks."""

    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    page.group_chips.set_value("tagged")
    read(qtbot, page)
    assert _titles(page) == ["Paper Moons"]
    page.show_view(by_way_of)
    read(qtbot, page)
    service.item("Paper Moons")["mood_tag"] = None
    page._list_again()
    read(qtbot, page)
    page.show_view("list")
    read(qtbot, page)
    assert page.group == "suggested"
    assert len(_titles(page)) == len(page.ready_rows) == 5


def test_measuring_reads_only_the_tracks_of_its_run(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = mood_page(service)
    qtbot.addWidget(page)
    page.show()
    page.open_selection([Path(item["path"]) for item in service.songs[:3]], UserSettings())
    settle(qtbot, page)
    assert page.summary.headline_label.text() == "9 tracks to measure"
    page.measure()
    qtbot.waitUntil(lambda: bool(service.runs))
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")
    (asked,) = service.called("library.mood.batch.measure")
    assert asked == {"scope": {"paths": [item["path"] for item in service.songs[:3]]}}
    assert all(call["run_id"] == "run-1" for call in service.called("library.mood.readings"))


def test_filling_asks_once_writes_what_was_shown_and_undoes_it_all(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: object, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return True

    page = _open(qtbot, service, confirm=confirm)
    tick(page, "Quiet Hours.mp3", "Lantern.mp3", "Copper Wire.mp3")
    # Two songs changed after they were listed: one has a tag now, one another suggestion.
    service.refused[service.item("Lantern")["path"]] = "This song already has a mood tag."
    service.item("Copper Wire")["mood"] = "Upbeat"
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and bool(page.changes))

    (spec,) = asked
    assert spec.title == "Fill the empty mood tag of 1 track?"
    assert "Quiet Hours" in spec.scope and "Lantern" not in spec.scope
    assert [(row.track, row.after) for row in spec.rows] == [("Quiet Hours · Hollow Pines", "Calm")]
    assert "Calm 1" in spec.summary
    # What stays, and each one that is left out with its own reason.
    assert spec.can_undo and spec.unchanged == (
        "audio",
        "all other tags",
        "cover art",
        "file names",
        "2 tracks are left out",
        "Lantern · Hollow Pines: This song already has a mood tag",
        "Copper Wire · Hollow Pines: The suggestion changed after it was listed",
    )
    assert "Undo" in spec.reversibility and "83%" in spec.summary
    assert list(service.written.values()) == [service.item("Quiet Hours")["path"]]
    assert page.outcome.message_label.text().startswith("Filled 1 mood tag.")
    assert (
        "2 tracks were left as they are. "
        "Lantern · Hollow Pines: This song already has a mood tag; "
        "Copper Wire · Hollow Pines: The suggestion changed after it was listed."
    ) in page.outcome.message_label.text()
    assert set(page.model.left_out) == {
        service.item("Lantern")["path"],
        service.item("Copper Wire")["path"],
    }
    # The list was read again: the filled track is in its new group.
    assert page.group_chips.count("tagged") == 2

    service.behind = [service.item("Quiet Hours")["path"]]
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and not page.changes)
    assert not service.written
    assert "Library shows 1 restored file after its next update." in (
        page.outcome.message_label.text()
    )
    assert page.group_chips.count("tagged") == 1


def test_a_plan_without_anything_left_writes_nothing_and_says_why(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service, confirm=lambda *_: pytest.fail("nothing to ask"))
    tick(page, "Lantern.mp3")
    service.item("Lantern")["mood"] = "Tense"
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review")
    assert not service.called(_EXECUTE)
    assert "The suggestion changed" in page.outcome.message_label.text()


def test_undo_that_is_cancelled_keeps_what_is_left(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 4)
    service.at_once.discard("library.mood.batch.undo")
    page.bar.undo_button.click()
    qtbot.waitUntil(lambda: page.stage == "undoing" and service.last.endswith("3"))
    first = service.item("Quiet Hours")["path"]

    # A lost answer is not the end of the run.
    service.answering = False
    qtbot.wait(300)
    service.answering = True
    qtbot.wait(300)
    assert page.stage == "undoing" and not page.outcome.isVisible()

    def partly(run_id: str) -> dict[str, Any]:
        service.undo_file(service.fills["run-2"][0])
        done = {"restored": [first], "already_undone": [], "left_out": [], "library_behind": []}
        service.runs[run_id] |= {"status": "cancelled", "controls": {}, "result": done}
        return dict(service.runs[run_id])

    service.cancel_operation_run = partly  # type: ignore[method-assign]
    page.run_line.cancel_button.click()
    settle(qtbot, page, lambda: page.stage == "review")
    assert first not in page.changes and len(page.changes) == 3
    assert page.outcome.message_label.text() == (
        "Restored 1 file. Cancelled. 3 changes stay. Undo goes on with them."
    )
    read(qtbot, page)
    assert page.bar.undo_button.text() == "Undo 3 changes…"


# One track ---------------------------------------------------------------------------------------


def test_the_pane_confirms_the_bands_of_one_track(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    page.group_chips.set_value("to_confirm")
    read(qtbot, page)
    page.table.select(service.item("Cinder")["path"])
    pane = page.pane
    assert pane.shown == "song" and pane.title.text() == "Cinder"
    assert (pane.energy.choice.value(), pane.feel.choice.value()) == ("High", "Unknown")
    assert pane.confirm_button.isEnabled()
    button = pane.feel.choice.button("Positive")
    assert button is not None
    button.click()
    pane.confirm_button.click()
    settle(qtbot, page)
    (saved,) = service.called(_CONFIRM)
    assert (saved["energy"], saved["valence"]) == ("High", "Positive")
    # The track stays listed where the person works, as confirmed.
    assert [row[1:3] for row in listed(page) if row[0].startswith("Cinder")] == [
        ("High · confirmed", "Positive · confirmed")
    ]
    assert pane.confirm_button.text() == "Confirmed for playlists."
    assert not pane.confirm_button.isEnabled()
    page.group_chips.set_value("confirmed")
    read(qtbot, page)
    assert _titles(page) == ["Cinder"]

    # The card takes it back.
    page.outcome.buttons[0].click()
    settle(qtbot, page)
    assert service.item("Cinder")["confirmed_energy"] is None
    assert "as it was before" in page.outcome.message_label.text()


def test_play_asks_for_the_shown_track(qtbot: Any) -> None:
    page = _open(qtbot, MoodRuns(few_songs()))
    played: list[str] = []
    page.play_requested.connect(lambda path, *_part: played.append(str(path)))
    page.pane.play_button.click()
    assert [PureWindowsPath(path).stem for path in played] == ["Quiet Hours"]


# The map -----------------------------------------------------------------------------------------


def test_sure_readings_stand_outside_the_hatched_middle() -> None:
    songs = MoodSongs(song_of(item | {"group": "x"}) for item in few_songs())
    places = {song.title: place for song, place in zip(songs.songs, songs.places, strict=True)}
    for title, across_high, up_high in (
        ("Quiet Hours", True, False),
        ("Copper Wire", False, True),
        ("Paper Moons", True, True),
    ):
        across, up = places[title] or (0.5, 0.5)
        assert (across > 0.6) is across_high and abs(across - 0.5) > 0.1
        assert (up > 0.6) is up_high and abs(up - 0.5) > 0.1
    across, up = places["Fieldnotes"] or (0.0, 0.0)
    assert abs(across - 0.5) <= 0.1 and abs(up - 0.5) <= 0.1
    assert places["Short One"] is None


def test_a_corner_picks_its_tracks_and_fills_only_that_mood(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: object, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return True

    page = _open(qtbot, service, "map", confirm=confirm)
    assert page.pane.shown == "start"
    assert [tile.text() for tile in page.pane.tiles.values()] == [
        "Upbeat 0",
        "Tense 1",
        "Calm 2",
        "Melancholy 1",
    ]
    assert not page.bar.apply_button.isEnabled()
    page.pane.tiles["Calm"].click()
    assert page.pane.title.text() == "Calm · 3 tracks"
    assert page.bar.selection_label.text() == "2 of 3 picked can get their mood"
    assert page.bar.apply_button.text() == "Fill 2 mood tags with Calm…"
    assert "second check was unsure" in page.pane.note.text()
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 2)
    read(qtbot, page)
    assert {row.after for row in asked[0].rows} == {"Calm"}
    assert sorted(PureWindowsPath(path).stem for path in service.written.values()) == [
        "Lantern",
        "Quiet Hours",
    ]
    # The map was read again and nothing is picked any more.
    assert not page.map_view.pick and page.pane.shown == "start"
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and not page.changes)
    assert not service.written


def test_confirming_a_corner_changes_no_file_and_can_be_undone(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service, "map")
    service.unconfirmed[service.item("Driftwood")["path"]] = "The file changed."
    page.pane.tiles["Calm"].click()
    assert page.pane.confirm_pick_button.text() == "Confirm Calm for 3"
    page.pane.confirm_pick_button.click()
    settle(qtbot, page, lambda: page.stage == "review")
    assert service.item("Lantern")["confirmed_energy"] == "Low"
    assert service.item("Lantern")["confirmed_valence"] == "Positive"
    assert not service.called(_EXECUTE)
    text = page.outcome.message_label.text()
    assert "Confirmed 2 tracks for playlists. No file was changed." in text
    assert "1 track was not confirmed. Driftwood · Hollow Pines: The file changed." in text
    # The pick stays, with what is left to confirm.
    assert len(page.map_view.pick) == 3
    assert page.pane.confirm_pick_button.text() == "Confirm Calm for 1"
    page.outcome.buttons[0].click()
    settle(qtbot, page, lambda: page.stage == "review")
    assert service.item("Lantern")["confirmed_energy"] is None


def test_the_picked_tracks_can_be_confirmed_as_another_mood(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service, "map")
    page.map_view.table.tracks.toggle((4, 6))
    assert page.pane.title.text() == "2 tracks picked"
    assert page.pane.confirm_pick_button.text() == "Confirm 1 track as measured"
    page.pane.confirm_as.setCurrentIndex(page.pane.confirm_as.findData("Upbeat"))
    page.pane.confirm_pick_button.click()
    settle(qtbot, page, lambda: page.stage == "review")
    for title in ("Cinder", "Fieldnotes"):
        item = service.item(title)
        assert (item["confirmed_energy"], item["confirmed_valence"]) == ("High", "Positive")
    # Both are in the corner now, as playlists see them.
    assert page.map_view.songs.corners["Upbeat"] >= page.map_view.pick


def test_the_mouse_picks_a_dot_a_corner_and_a_box(qtbot: Any) -> None:
    page = _open(qtbot, MoodRuns(few_songs()), "map")
    drawing = page.map_view.map
    left = Qt.MouseButton.LeftButton
    QTest.mouseClick(drawing, left, pos=_at(page, "Cinder"))
    assert page.pane.shown == "song" and page.pane.title.text() == "Cinder"
    corner = drawing._label_areas()["Tense"].center().toPoint()
    QTest.mouseClick(drawing, left, pos=corner)
    assert page.map_view.mood == "Tense" and len(page.map_view.pick) == 1

    start, end = QPoint(drawing.width() - 4, drawing.height() - 4), drawing.rect().center()
    QTest.mousePress(drawing, left, pos=start)
    QTest.mouseMove(drawing, end)
    QTest.mouseRelease(drawing, left, pos=end)
    assert {song.title for song in page.map_view.picked_songs()} == {
        "Quiet Hours",
        "Lantern",
        "Driftwood",
    }
    assert not page.map_view.mood
    # A box may hold several moods, so the button names none.
    assert page.bar.apply_button.text() == "Fill 2 mood tags…"
    page.bar.all_button.click()
    assert not page.map_view.pick


def test_the_keyboard_picks_a_box_and_escape_drops_it(qtbot: Any) -> None:
    page = _open(qtbot, MoodRuns(few_songs()), "map")
    drawing = page.map_view.map
    drawing.setFocus()
    assert "Space" in drawing.accessibleDescription()
    # From the middle to the far corner of low energy and positive feel.
    for _step in range(2):
        QTest.keyClick(drawing, Qt.Key.Key_Right)
        QTest.keyClick(drawing, Qt.Key.Key_Down)
    assert drawing.field_words(drawing._cursor, drawing._cursor).startswith("low energy, positive")
    QTest.keyClick(drawing, Qt.Key.Key_Space)
    for _step in range(4):
        QTest.keyClick(drawing, Qt.Key.Key_Right)
        QTest.keyClick(drawing, Qt.Key.Key_Down)
    QTest.keyClick(drawing, Qt.Key.Key_Escape)
    assert not page.map_view.pick and drawing._box is None
    QTest.keyClick(drawing, Qt.Key.Key_Space)
    for _step in range(4):
        QTest.keyClick(drawing, Qt.Key.Key_Left)
        QTest.keyClick(drawing, Qt.Key.Key_Up)
    QTest.keyClick(drawing, Qt.Key.Key_Space)
    assert len(page.map_view.pick) == 3


def test_the_table_does_what_the_map_does(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service, "map")
    page.map_view.switch.set_value("table")
    table = page.map_view.table
    assert page.map_view.as_table and table.tracks.rowCount() == 9
    # Every track is there, also the one the map can't draw.
    rows = range(table.tracks.rowCount())
    assert "Short One · Hollow Pines" in {table.tracks.index(row, 1).data() for row in rows}
    # The four moods pick a corner here too, and the map shows the same pick.
    page.pane.tiles["Calm"].click()
    checks = [table.tracks.index(row, 0).data(Qt.ItemDataRole.CheckStateRole) for row in rows]
    assert checks.count(Qt.CheckState.Checked) == 3
    assert page.map_view.map.pick == page.map_view.pick
    page.bar.all_button.click()

    # Sorted by energy the high ones stand together; a range is picked with one key.
    table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
    assert [table.tracks.song_at(row).title for row in range(3)] == [  # type: ignore[union-attr]
        "Copper Wire",
        "Paper Moons",
        "Cinder",
    ]
    table.selectRow(0)
    table.setFocus()  # Enter goes to what has the focus: else to Back, the page's first button
    QTest.keyClick(table, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClick(table, Qt.Key.Key_Space)
    assert {song.title for song in page.map_view.picked_songs()} == {"Copper Wire", "Paper Moons"}
    assert page.bar.apply_button.text() == "Fill 1 mood tag…"
    played: list[str] = []
    page.play_requested.connect(lambda path, *_part: played.append(str(path)))
    QTest.keyClick(table, Qt.Key.Key_Return)
    assert len(played) == 1
    # A row shows its track in the pane; the pick waits behind it.
    table.selectRow(5)
    assert page.pane.shown == "song"
    page.pane.pick_button.click()
    assert page.pane.shown == "pick"
    QTest.keyClick(table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(table, Qt.Key.Key_Space)
    assert len(page.map_view.pick) == 9
    change = table.tracks.index(0, 4).data(CHANGE_ROLE)
    assert change is not None and change.after == "Tense"


# The two views -----------------------------------------------------------------------------------


def test_the_energy_and_feel_view_can_be_a_map_or_a_table(qtbot: Any) -> None:
    from beatneat.ui import review_messages as words

    page = mood_page(MoodRuns(few_songs()))
    qtbot.addWidget(page)
    page.show_view("map")
    page.map_view.show_as("table")
    outer = page.view_switch.button("map")
    chart = page.map_view.switch.button("map")
    assert outer is not None and chart is not None and page.map_view.as_table
    assert outer.text() == "Energy and feel" and chart.text() == "Map"
    for message in (words.TOOL_MOOD_MAP_WAIT, words.TOOL_MOOD_MAP_IDLE, words.TOOL_MOOD_MAP_NONE):
        assert "map" not in message().lower() and "draw" not in message().lower()
    page.shutdown()


def test_the_first_opening_shows_the_list_and_the_choice_is_remembered(
    qtbot: Any, tmp_path: Path
) -> None:
    engine = create_database(tmp_path / "moods.sqlite3")
    factory = create_session_factory(engine)
    try:
        page = _open(qtbot, MoodRuns(few_songs()), session_factory=factory)
        qtbot.waitUntil(lambda: not page._memory._runner.busy)
        assert not page.on_map and page.view_switch.isVisible()
        button = page.view_switch.button("map")
        assert button is not None
        button.click()
        page.map_view.switch.set_value("table")
        read(qtbot, page)
        qtbot.waitUntil(lambda: not page._memory._runner.busy)
        with factory() as session:
            state = MoodViewRepository(session).load()
        assert (state.view, state.as_table) == ("map", True)
        page.shutdown()

        again = mood_page(MoodRuns(few_songs()), session_factory=factory)
        qtbot.addWidget(again)
        qtbot.waitUntil(lambda: again.on_map)
        assert again.map_view.as_table
        again.shutdown()
    finally:
        engine.dispose()


def test_map_and_list_share_the_last_explicit_selection(qtbot: Any) -> None:
    page = _open(qtbot, MoodRuns(few_songs()))
    tick(page, "Lantern.mp3")
    page.show_view("map")
    read(qtbot, page)
    assert [row.data.title for row in page.chosen] == ["Lantern"]
    page.map_view.pick_corner("Tense")
    assert page.bar.apply_button.text() == "Fill 1 mood tag with Tense…"
    page.show_view("list")
    read(qtbot, page)
    assert [row.data.title for row in page.chosen] == ["Copper Wire"]
    page.show_view("map")
    assert page.map_view.mood == "Tense"
    page.map_view.clear_pick()
    page.show_view("list")
    assert not page.chosen


def test_calm_before_the_list_loads_never_adds_other_moods(qtbot: Any) -> None:
    page = _open(qtbot, MoodRuns(few_songs()), "map")
    page.pane.tiles["Calm"].click()
    page.show_view("list")
    read(qtbot, page)
    assert [row.data.title for row in page.chosen] == ["Quiet Hours", "Lantern"]


def test_nothing_is_picked_or_written_from_a_map_that_is_out_of_date(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service, "map")
    page.pane.tiles["Calm"].click()
    page.show_view("list")
    # The readings are read again while the map waits behind the list.
    page._reread()
    read(qtbot, page)
    service.item("Lantern")["mood_tag"] = "calm"
    page.show_view("map")
    assert not page.bar.apply_button.isEnabled()
    read(qtbot, page)
    assert not page.map_view.pick
    page.pane.tiles["Calm"].click()
    assert page.bar.apply_button.text() == "Fill 1 mood tag with Calm…"


def test_without_the_addon_saved_readings_can_still_be_used(qtbot: Any) -> None:
    page = mood_page(MoodRuns(few_songs()), addon_available=lambda: False)
    qtbot.addWidget(page)
    page.show()
    page.open_selection([], UserSettings())
    settle(qtbot, page)
    assert not page.summary.check_button.isEnabled()
    assert "mood add-on" in page.summary.note_label.text()
    assert page.addon_button.isVisible()
    page.saved_button.click()
    read(qtbot, page)
    assert page.bar.apply_button.isEnabled()


def test_the_settings_say_that_the_addon_is_missing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mood_settings, "mood_addon_available", lambda: False)
    settings = mood_settings.MoodSettingsGroup(UserSettings())
    qtbot.addWidget(settings.low_confidence)
    qtbot.addWidget(settings.folder)
    assert settings.folder.placeholderText() == ADDON_REQUIRED
    assert not settings.folder.isEnabled()
    assert not settings.low_confidence.isChecked()


def test_too_many_tracks_for_dots_are_shaded(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("beatneat.ui.mood_map.MOST_DOTS", 3)
    page = _open(qtbot, MoodRuns(few_songs()), "map")
    drawing: MoodMap = page.map_view.map
    # A stronger shade is lighter in the dark themes, so "darker" would be wrong there.
    assert drawing.shaded and "Stronger shade: more tracks" in page.map_view.legend.text()
    assert "1 track without a reading is only in the table: " in page.map_view.legend.text()
    drawing.grab()
    QTest.mouseClick(drawing, Qt.MouseButton.LeftButton, pos=_field(page, "Copper Wire").center())
    assert [song.title for song in page.map_view.picked_songs()] == ["Copper Wire"]


def _field(page: MoodPage, title: str) -> QRect:
    """The shaded field of this track, as the map draws it."""

    drawn = page.map_view.songs
    at = next(at for at, song in enumerate(drawn.songs) if song.title == title)
    place = drawn.places[at]
    assert place is not None
    across, up = page.map_view.map._edges()
    column, row = (min(len(across) - 2, int(part * (len(across) - 1))) for part in place)
    left, top = across[column], up[row + 1]
    return QRect(left, top, across[column + 1] - left, up[row] - top)


@pytest.mark.parametrize("width", [640, 797, 1003])
def test_every_pixel_of_a_shaded_field_belongs_to_it(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    monkeypatch.setattr("beatneat.ui.mood_map.MOST_DOTS", 3)
    page = _open(qtbot, MoodRuns(few_songs()), "map")
    drawing: MoodMap = page.map_view.map
    for size in range(width, width + 7):
        drawing.resize(size, size // 2)
        for at, drawn in enumerate(page.map_view.songs.songs):
            if page.map_view.songs.places[at] is None:
                continue
            field = _field(page, drawn.title)
            for corner in (field.topLeft(), field.topRight(), field.bottomLeft()):
                assert at in drawing._field_songs(QPointF(corner)), (size, drawn.title, corner)
            assert at in drawing._field_songs(QPointF(field.bottomRight()) + QPointF(0.9, 0.9))


@pytest.mark.parametrize("count", [10_000, 100_000])
def test_a_large_library_is_shaded_and_picked_at_once(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    service = MoodRuns(many_songs(count))
    songs = MoodSongs(song_of(item | {"group": service.group(item)}) for item in service.songs)
    view = MoodMapView(locked=lambda: False)
    qtbot.addWidget(view)
    view.resize(1000, 700)
    view.show()
    view.set_songs(songs)
    view.map.grab()
    assert view.map.shaded and songs.drawn == count
    assert sum(songs.fields(50).values()) == count

    view.pick_corner("Calm")
    calm = [song for song in songs.songs if song.corner == "Calm"]
    assert len(view.pick) == len(calm) > 0

    # Ctrl+A and Space pick every track. Qt asks the table for what it draws, not for every cell.
    asked: list[int] = []
    flags = MoodSongModel.flags
    monkeypatch.setattr(
        MoodSongModel, "flags", lambda model, index: asked.append(1) or flags(model, index)
    )
    view.show_as("table")
    view.clear_pick()
    view.table.selectAll()
    QTest.keyClick(view.table, Qt.Key.Key_Space)
    view.table.grab()
    assert len(view.picked_songs()) == count
    assert len(asked) < 2_000


def test_confirming_moves_only_the_confirmed_tracks_on_the_map() -> None:
    service = MoodRuns(few_songs())
    songs = MoodSongs(song_of(item | {"group": service.group(item)}) for item in service.songs)
    cinder = next(song for song in songs.songs if song.title == "Cinder")
    changed = songs.replace({cinder.path: cinder.confirmed("f" * 32, "High", "Positive")})
    again = MoodSongs(changed.songs)
    assert changed.corners == again.corners != songs.corners
    assert changed.places == again.places != songs.places
    assert changed.drawn == again.drawn


# What is said, and what is not picked ------------------------------------------------------------


def test_the_map_never_opens_with_tracks_the_person_did_not_pick(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    service.refused[service.item("Lantern")["path"]] = "The file changed."
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 3)
    assert page.model.left_out
    page.show_view("map")
    read(qtbot, page)
    assert not page.map_view.pick and page.pane.shown == "start"
    assert not page.bar.apply_button.isEnabled()


def test_a_percentage_is_cut_off_and_never_rounded_up_to_sure() -> None:
    almost = song_of(song("Almost", (None, 0.797), ("Positive", 0.8)) | {"group": "to_confirm"})
    assert almost.energy.text() == "Unknown · 79%"
    assert almost.feel.text() == "Positive · 80%"
    # 100 * 0.29 is a little less than 29 for the computer.
    assert [percent_of(value) for value in (0.29, 0.57, 0.999, 1.0)] == [29, 57, 99, 100]


def test_unsure_tracks_are_not_called_confirmed(qtbot: Any) -> None:
    page = _open(qtbot, MoodRuns(few_songs()), "map")
    view, pane = page.map_view, page.pane
    unsure = frozenset(
        at for at, item in enumerate(view.songs.songs) if item.title in {"Cinder", "Fieldnotes"}
    )
    view.map.picked.emit(unsure, "")
    # The high energy of one is sure. Their other readings are not.
    assert pane.confirm_pick_button.text() == "Confirm 1 track as measured"
    assert pane.unsure_note.text().startswith("2 tracks are unsure and stay open.")
    pane.confirm_pick_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and not page.outcome.isHidden())
    assert pane.confirm_pick_button.text() == "Nothing sure left to confirm"
    assert not pane.confirm_pick_button.isEnabled() and pane.unsure_note.isVisible()
    pane.confirm_as.setCurrentIndex(pane.confirm_as.findData("Calm"))
    assert pane.confirm_pick_button.text() == "Confirm Calm for 2"
    assert not pane.unsure_note.isVisible()


@pytest.mark.parametrize("arrived", [True, False], ids=["arrived", "never arrived"])
def test_a_lost_answer_while_confirming_reads_what_is_saved(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, arrived: bool
) -> None:
    monkeypatch.setattr("beatneat.ui.mood_page._LOOK_SECONDS", 0.01)
    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    page.group_chips.set_value("to_confirm")
    read(qtbot, page)
    page.table.selectRow(_titles(page).index("Driftwood"))
    real = service.answers[_CONFIRM]

    def lost(asked: dict[str, Any]) -> Any:
        if arrived:
            real(asked)
        raise OSError("no connection")

    service.answers[_CONFIRM] = lost
    page.pane.confirm_button.click()
    settle(qtbot, page, lambda: not page.outcome.isHidden())
    read(qtbot, page)
    text = page.outcome.message_label.text()
    assert "not confirmed" not in text
    if arrived:
        assert text == "Confirmed 1 track for playlists. No file was changed."
        assert page.outcome.tone == "ok"
    else:
        assert text.startswith("The background server didn't answer for 1 track.")
        assert page.outcome.tone == "danger"


def test_a_selection_names_the_file_that_is_gone(qtbot: Any) -> None:
    service = MoodRuns(few_songs()[:2])
    gone = {"path": r"D:\Music\Hollow Pines\Gone Away.mp3", "status": "gone"}
    service.missing = [gone]
    page = mood_page(service)
    qtbot.addWidget(page)
    page.show()
    paths = [Path(item["path"]) for item in (*service.songs, gone)]
    page.open_selection(paths, UserSettings())
    settle(qtbot, page)
    said = "1 chosen track is not measured. Gone Away: The file is no longer there."
    assert page.summary.headline_label.text() == "2 tracks to measure"
    assert said in page.summary.note_label.text()
    page.measure()
    qtbot.waitUntil(lambda: bool(service.runs))
    service.results[page.measure_operation] = lambda _asked: {
        "total": 2,
        "potential_count": 2,
        "completed_count": 2,
        "unreadable_count": 0,
        "not_measured": [gone],
    }
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")
    # It is still named beside the readings, not only before the start.
    assert said.rstrip(".") in page.summary.note_label.text()


def test_the_accuracy_is_in_sight_over_the_list_and_the_map(qtbot: Any) -> None:
    page = _open(qtbot, MoodRuns(few_songs()))
    for view in ("list", "map"):
        page.show_view(view)
        read(qtbot, page)
        assert page.summary.isVisible() and "49 of 59" in page.summary.note_label.text()


def test_review_says_that_a_measurement_runs(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = mood_page(service)
    qtbot.addWidget(page)
    page.show()
    page.open_selection([Path(item["path"]) for item in service.songs[:3]], UserSettings())
    settle(qtbot, page)
    page.measure()
    qtbot.waitUntil(lambda: page.stage == "measuring" and bool(service.runs))
    page.open_saved()
    assert page.stage == "measuring"
    assert page.outcome.message_label.text().startswith("This page is busy.")
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")


@pytest.mark.parametrize("view", ["list", "map"])
def test_both_views_count_what_has_no_reading_or_no_mood(qtbot: Any, view: str) -> None:
    songs = [
        *few_songs(),
        song("Far Away", outcome="unavailable"),
        song("Torn", outcome="decode_failed"),
        song("Broken", outcome="read_failed"),
    ]
    page = _open(qtbot, MoodRuns(songs), view)
    reached = page.reached()
    assert reached.left.unread_reasons == {"unreadable": 2, "too_short": 1, "unreachable": 1}
    assert (reached.read, reached.left.unread, reached.left.unsolved) == (8, 4, 3)
    assert reached.total == 12
    said = page.summary.note_label.text()
    assert "3 without a clear mood · 2 could not be read · 1 too short" in said


def test_a_chosen_file_that_no_measurement_took_is_open_too() -> None:
    before = [
        {"path": "a.mp3", "status": "unavailable"},
        {"path": "d.mp3", "status": "gone"},
        {"path": "b.wav", "status": "unsupported_format"},
        {"path": "c.mp3", "status": "measured_already"},
    ]
    found = open_of({"unread": {"unavailable": 2, "not_reached": 4}, "without_mood": 0}, before)
    assert found == LeftOpen(8, 0, {"not_measured": 4, "unreachable": 3, "format": 1})
    assert set(found.unread_reasons) - set(OPEN_WORDS) == {"unreachable"}
    # The measurement counts the other formats too: they are the same files.
    assert open_of({}, before, 3) == LeftOpen(4, 0, {"format": 3, "unreachable": 1})


# Each way a track can go without an answer: the outcome of its reading, or what the measurement
# says of the tracks it did not take. Then the words under the headline.
_OPEN: dict[str, tuple[str | None, dict[str, Any], str]] = {
    "whole": (None, {}, ""),
    "offline": ("unavailable", {}, "1 could not be reached"),
    "unreadable": ("decode_failed", {}, "1 could not be read"),
    "too short": ("too_short_or_unknown", {}, "1 too short"),
    "too quiet": ("insufficient_signal", {}, "1 too quiet"),
    "changed": ("source_changed", {}, "1 changed since the last scan"),
    "unsure": ("unsure", {}, "1 without a clear mood"),
    "other format": (None, {"total": 4, "potential_count": 2}, "2 in formats without mood tags"),
    "not taken": (
        None,
        {
            "out_of_reach_count": 1,
            "not_measured": [{"path": "D:/Music/Far Away.mp3", "status": "unavailable"}],
        },
        "1 chosen track is not measured. Far Away: Not there at the last scan",
    ),
    "drive away": (None, {"out_of_reach_count": 4}, "4 could not be reached"),
    "gone": (None, {"gone_count": 1}, "1 file is no longer there"),
    "chosen and gone": (
        None,
        {"gone_count": 1, "not_measured": [{"path": "D:/Gone Away.mp3", "status": "gone"}]},
        "1 chosen track is not measured. Gone Away: The file is no longer there",
    ),
}


@pytest.mark.parametrize("view", ["list", "map"])
@pytest.mark.parametrize("scope", ["paths", "album", "folder", "library", "saved"])
@pytest.mark.parametrize("way", list(_OPEN))
def test_nothing_found_needs_an_answer_for_every_track(
    qtbot: Any, way: str, scope: str, view: str
) -> None:
    outcome, finds, said = _OPEN[way]
    if scope == "saved" and finds:
        pytest.skip("Only a measurement leaves tracks out before it starts.")
    songs = [song("Paper Moons", tag="calm"), song("Lantern", tag="tense")]
    if outcome is not None:
        songs.append(song("Torn", outcome=None if outcome == "unsure" else outcome))
    service = MoodRuns(songs)
    page = mood_page(service)
    qtbot.addWidget(page)
    page.show()
    page.show_view(view)
    if scope == "saved":
        page.open_saved()
    else:
        page.open_selection([Path(item["path"]) for item in songs], UserSettings())
        page.tracks.choose(scope)
        page.tracks.album.setText("Tidewater")
        page.tracks.folder.setText("D:/Music")
        settle(qtbot, page)
        page.measure()
        qtbot.waitUntil(lambda: bool(service.runs))
        service.results[page.measure_operation] = lambda _asked: {
            "total": len(songs),
            "potential_count": len(songs),
            **finds,
        }
        service.finish()
    settle(qtbot, page, lambda: page.stage == "review" and not page.listing)
    read(qtbot, page)
    whole = way in {"whole", "gone", "chosen and gone"}
    assert (page.steps.fact(PAGE_REVIEW) == "Nothing found") == whole
    assert page.steps.partial == (frozenset() if whole else {PAGE_CHECK, PAGE_REVIEW})
    assert said in page.summary.note_label.text()
    assert page.steps.fact(PAGE_CHECK) == ("3 read" if way == "unsure" else "2 read")
    if whole and view == "list":
        assert page.bar.why_label.text() == "There is nothing to change."


@pytest.mark.parametrize("view", ["list", "map"])
def test_a_fill_ends_green_only_when_nothing_is_left_open(qtbot: Any, view: str) -> None:
    for songs, tone in ((few_songs()[:2], "ok"), (few_songs()[:4], "neutral")):
        page = _open(qtbot, MoodRuns(songs), view)
        if view == "map":
            page.pane.tiles["Calm"].click()
        page.bar.apply_button.click()
        settle(qtbot, page, lambda opened=page: bool(opened.changes) and not opened.write_run)
        read(qtbot, page)
        assert page.outcome.tone == tone and page.steps.current == PAGE_DONE


def test_a_visit_to_the_map_ticks_nothing_again(qtbot: Any) -> None:
    """The last pick replaces earlier ticks and the written song leaves the selection."""

    service = MoodRuns(few_songs())
    page = _open(qtbot, service)
    tick(page, "Lantern.mp3", "Copper Wire.mp3")
    page.show_view("map")
    read(qtbot, page)
    page.map_view.pick_corner("Tense")
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(service.written) and not page.write_run)
    read(qtbot, page)
    page.show_view("list")
    read(qtbot, page)
    assert [row.data.title for row in page.listed_rows] == ["Quiet Hours", "Lantern", "Tidewater"]
    assert not page.chosen


def test_a_track_left_out_on_the_map_waits_without_a_tick_in_the_list(qtbot: Any) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service, "map")
    page.pane.tiles["Calm"].click()
    service.refused[service.item("Lantern")["path"]] = "The file changed."
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(service.written) and not page.write_run)
    page.show_view("list")
    read(qtbot, page)
    assert not page.chosen
    lantern = next(at for at, row in enumerate(page.model.rows) if row.data.title == "Lantern")
    note = page.model.index(lantern, 4).data(CHANGE_ROLE)
    assert isinstance(note, CellNote) and note.why == "The file changed."
    # What an Undo brings back is not ticked for the next Apply either.
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: not service.written)
    read(qtbot, page)
    assert not page.chosen


def test_a_mood_tag_that_nobody_can_confirm_is_not_left_out(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = MoodRuns(few_songs()[:3])
    quiet, lantern, tidewater = (item["path"] for item in service.songs)
    service.failing = {lantern: "The Library is busy.", tidewater: "The file changed."}
    journal = (FileWrite(quiet, "written", "operation-1"), FileWrite(lantern, "unfinished", ""))
    monkeypatch.setattr(pages, "written_files", lambda *_asked: journal)
    page = _open(qtbot, service, "list")
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(service.written) and not page.write_run)
    read(qtbot, page)
    said = page.outcome.message_label.text()
    assert said.startswith("Filled 1 mood tag. Verified backup kept. 1 track was left as it is. Ti")
    assert said.endswith(
        "The file changed. 1 in doubt: Lantern.mp3. The Library is busy. "
        "Not known if it was changed. Look in Activity."
    )
    assert page.outcome.tone == "danger" and set(page.changes) == {quiet} and not page.chosen


@pytest.mark.parametrize("known", [True, False], ids=["settled", "unsettled"])
@pytest.mark.parametrize("status", ["failed", "cancelled"])
@pytest.mark.parametrize("view", ["list", "map"])
def test_a_fill_that_ends_early_shows_what_the_journal_knows(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, view: str, status: str, known: bool
) -> None:
    """Its run has no list of the files it wrote. The page counts only what is written."""

    service = MoodRuns(few_songs()[:3])
    service.session_factory = None
    service.at_once.discard(_EXECUTE)
    quiet, lantern, tidewater = (item["path"] for item in service.songs)
    journal = [FileWrite(quiet, "written", "operation-1")]
    if not known:
        journal.append(FileWrite(lantern, "unfinished", ""))
    monkeypatch.setattr(pages, "written_files", lambda *_asked: tuple(journal))
    page = _open(qtbot, service, view)
    if view == "map":
        page.map_view.map.picked.emit(frozenset(range(3)), "")
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "writing" and bool(page.write_run))
    service.item("Quiet Hours")["mood_tag"] = "calm"
    run_id = service.last
    service.fills[run_id] = [{"path": quiet, "operation_id": "operation-1", "undone": False}]
    service.written["operation-1"] = quiet
    error = {"message": "The disk is full."} if status == "failed" else None
    service.runs[run_id] |= {"status": status, "result": None, "error": error, "controls": {}}
    settle(qtbot, page, lambda: page.stage == "review" and not page.write_run)
    read(qtbot, page)
    said = page.outcome.message_label.text()
    assert "Filled 1 mood tag." in said and page.outcome.tone != "ok"
    assert ("1 in doubt: Lantern.mp3. Not known if it was changed." in said) == (not known)
    assert "Nothing was changed" not in said
    assert (page.bar.undo_button.text(), page.changes) == ("Undo 1 change…", {quiet: "operation-1"})
    # A track that the write never reached stays chosen. One that may be written does not.
    chosen = {row.key for row in page.chosen}
    assert chosen == ({lantern, tidewater} if known else {tidewater})


@pytest.mark.parametrize("view", ["list", "map"])
def test_apply_waits_for_the_tracks_that_were_chosen(qtbot: Any, view: str) -> None:
    service = MoodRuns(few_songs())
    page = _open(qtbot, service, view)
    if view == "map":
        page.pane.tiles["Calm"].click()
    assert page.bar.apply_button.isEnabled()
    page.tracks.choose("album")
    page.tracks.album.setText("Tidewater")
    settle(qtbot, page)
    assert not page.bar.apply_button.isEnabled()
    assert page.bar.why_label.text().startswith("You chose other tracks.")
    page.apply()
    assert not service.called("library.mood.batch.preview")


@pytest.mark.parametrize("view", ["list", "map"])
def test_what_one_apply_does_not_take_stays_for_the_next(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, view: str
) -> None:
    monkeypatch.setattr(MoodPage, "most_written", 2)
    service = MoodRuns(few_songs())
    page = _open(qtbot, service, view)
    if view == "map":
        page.map_view.map.picked.emit(frozenset(range(len(page.map_view.songs))), "")
    asked = 4  # the songs with an empty tag and a suggested mood
    assert "One Apply takes 2 at most." in page.bar.why_label.text()
    for filled in (2, 4):
        page.bar.apply_button.click()
        settle(qtbot, page, lambda n=filled: len(service.written) == n and not page.write_run)
        read(qtbot, page)
        left = {PureWindowsPath(row.key).stem for row in page.chosen}
        assert len(left) == asked - filled
        assert not left & {PureWindowsPath(path).stem for path in service.written.values()}
    assert not page.bar.apply_button.isEnabled()
