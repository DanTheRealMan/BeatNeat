"""The Playlists page: three switches, one question, and an honest end (0.9.11)."""

from __future__ import annotations

import itertools
from threading import Event
from time import perf_counter
from typing import Any

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QWidget
from tests.fake_playlists import FakePlaylists, FakePlaylistServer, songs
from tests.ui.playlists_page_fakes import Asked, open_named, playlists_page, ready

from beatneat.application.playlist_contract import blocked
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import messages_tools_plex as words
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.playlist_picker import (
    COLUMN_NAME,
    COLUMN_NOTE,
    COLUMN_PICK,
    COLUMN_SONGS,
    COLUMN_WHERE,
    PlaylistPicker,
    PlaylistsModel,
    where_words,
)
from beatneat.ui.playlists_page import BUILD, HISTORY, PlaylistsPage
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE

LONG = "Long drive"


def said(page: PlaylistsPage) -> str:
    return "" if page.outcome.isHidden() else page.outcome.message_label.text()


def press(page: PlaylistsPage, words: str) -> None:
    next(button for button in page.outcome.buttons if button.text() == words).click()


def actions(page: PlaylistsPage) -> list[str]:
    return [button.text() for button in page.outcome.buttons]


def state(page: PlaylistsPage, step: int) -> str:
    return page.steps._state(step)


def one_server(entries: Any = "aabbcA", **options: Any) -> FakePlaylistServer:
    plex = FakePlaylists("plex", **options)
    plex.add(LONG, entries)
    return FakePlaylistServer(plex)


# ---- the list ------------------------------------------------------------------------------------
def test_the_list_shows_every_playlist_and_how_old_the_file_list_is(qtbot: Any) -> None:
    page, _service, _asked = playlists_page(qtbot)
    names = [page.picker.filter.index(row, COLUMN_NAME).data() for row in range(9)]
    assert names[:3] == ["Everything", "Kitchen", LONG]
    assert page.summary.headline_label.text() == "9 playlists"
    assert "BeatNeat last looked for playlist files" in page.summary.note_label.text()
    assert page.picker.chips.count("blocked") == 5
    assert state(page, PAGE_SCOPE) == "now" and not page.bar.apply_button.isVisible()
    # A playlist that can't be opened has no tick, and its whole reason stands under the list.
    page.picker.table.setCurrentIndex(page.picker.filter.index(0, COLUMN_NOTE))
    assert "12,345 songs" in page.picker.detail.text()
    page.picker.table.tick(0)
    assert page.picker.picked == [] and not page.arrange_button.isEnabled()


def _lists(count: int) -> list[Any]:
    """Every third without a known length, and two with each name."""

    return [
        {
            "playlist": f"list {number}",
            "program": "file",
            "place": f"Lists/{'East' if number % 2 else 'west'}/{number}.m3u8",
            "name": f"{'evening' if number % 4 < 2 else 'Evening'} {number * 7 % count // 2:04}",
            "songs": None if number % 3 == 0 else number % 11,
            "blocked": None,
        }
        for number in range(count)
    ]


def _shown(picker: PlaylistPicker) -> list[str]:
    rows = range(picker.filter.rowCount())
    return [str(picker._row(row)["playlist"]) for row in rows]  # type: ignore[index]


@pytest.mark.parametrize("down", [False, True])
def test_every_column_sorts_the_list_and_equal_rows_stand_by_name(qtbot: Any, down: bool) -> None:
    picker = PlaylistPicker()
    qtbot.addWidget(picker)
    rows = _lists(24)
    picker.show_playlists(rows)
    picker.set_picked(["list 5", "list 2"])
    keys: dict[int, Any] = {
        COLUMN_PICK: lambda row: row["playlist"] not in {"list 5", "list 2"},
        COLUMN_NAME: lambda row: row["name"].casefold(),
        COLUMN_WHERE: lambda row: where_words(row).casefold(),
        COLUMN_SONGS: lambda row: -1 if row["songs"] is None else row["songs"],
    }
    order = Qt.SortOrder.DescendingOrder if down else Qt.SortOrder.AscendingOrder
    for column, key in keys.items():
        picker.table.sortByColumn(column, order)
        equal_by_name = rows if column == COLUMN_NAME else sorted(rows, key=keys[COLUMN_NAME])
        expected = [row["playlist"] for row in sorted(equal_by_name, key=key, reverse=down)]
        assert _shown(picker) == expected, column
        # The same after a new answer and with a search.
        picker.show_playlists(rows)
        assert _shown(picker) == expected, column
        picker.search.setText("east")
        assert _shown(picker) == [name for name in expected if int(name[5:]) % 2], column
        picker.search.clear()
    # The arranging takes the ticked ones in the order of the answer, not in the sorted one.
    assert [row["playlist"] for row in picker.picked] == ["list 2", "list 5"]


def test_the_chosen_row_and_a_tick_follow_the_sorted_list(qtbot: Any) -> None:
    picker = PlaylistPicker()
    qtbot.addWidget(picker)
    picker.show_playlists(_lists(24))
    picker.table.setCurrentIndex(picker.filter.index(7, COLUMN_NAME))
    chosen = _shown(picker)[7]
    picker.table.sortByColumn(COLUMN_SONGS, Qt.SortOrder.DescendingOrder)
    assert _shown(picker)[picker.table.currentIndex().row()] == chosen
    picker.table.sortByColumn(COLUMN_PICK, Qt.SortOrder.AscendingOrder)
    last = _shown(picker)[-1]
    picker.table.tick(len(_shown(picker)) - 1)
    assert [row["playlist"] for row in picker.picked] == [last]
    assert _shown(picker)[0] == last


def test_many_playlists_are_shown_without_thousands_of_questions(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Qt's own sorting asked 110,000 times for 2,000 playlists: the window stood still for it."""

    picker = PlaylistPicker()
    qtbot.addWidget(picker)
    asked = []
    data = PlaylistsModel.data

    def counted(self: PlaylistsModel, *what: Any) -> object:
        asked.append(what)
        return data(self, *what)

    monkeypatch.setattr(PlaylistsModel, "data", counted)
    picker.show_playlists(_lists(2_000))
    assert len(_shown(picker)) == 2_000
    assert len(asked) < 2_000, len(asked)


def test_keys_alone_pick_open_and_arrange(qtbot: Any) -> None:
    page, service, asked = playlists_page(qtbot, one_server())
    table = page.picker.table
    table.setFocus()
    table.setCurrentIndex(page.picker.filter.index(0, COLUMN_NAME))
    QTest.keyClick(table, Qt.Key.Key_Space)
    assert page.arrange_button.isEnabled() and page.arrange_button.text() == "Arrange playlist"
    QTest.keyClick(table, Qt.Key.Key_Return)
    ready(qtbot, page)
    assert page.panel.name.text() == LONG
    QTest.keyClick(page.panel.repeats, Qt.Key.Key_Space)
    ready(qtbot, page)
    assert page.bar.selection_label.text() == f"{LONG} · 1 repeat leaves"
    songs_table = page.one.table
    songs_table.setCurrentIndex(page.one.songs.index(1, 2))
    QTest.keyClick(songs_table, Qt.Key.Key_Space)
    ready(qtbot, page)
    assert page.one.songs.counts["kept"] == 1
    assert songs_table.currentIndex().row() == 1  # the focus stays on its song
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    page.bar.apply_button.setFocus()
    QTest.keyClick(page.bar.apply_button, Qt.Key.Key_Return)
    ready(qtbot, page)
    assert len(asked.specs) == 1 and len(service.named("execute")) == 1


def test_finding_and_filtering_the_list(qtbot: Any) -> None:
    page, _service, _asked = playlists_page(qtbot)
    page.picker.chips.set_value("file")
    assert page.picker.filter.rowCount() == 2
    page.picker.search.setText("kitch")
    assert page.picker.filter.rowCount() == 1
    page.picker.search.setText("nothing like this")
    assert page.picker.empty.isVisible()
    assert page.picker.empty.text() == "No playlist fits this filter."


# ---- the switches --------------------------------------------------------------------------------
def test_every_switch_starts_off_and_shows_what_it_does_at_once(qtbot: Any) -> None:
    page, service, _asked = playlists_page(qtbot)
    open_named(qtbot, page, LONG)
    assert not page.panel.switches.on and page.panel.strength.value() == 70
    assert page.panel.repeats_count.text() == "2 repeats"
    assert page.bar.why_label.text() == "Turn on a switch to see a new order."
    assert not page.bar.apply_button.isEnabled()
    assert page.one.figures.texts[1] == ("8", "times the same artist twice in a row")
    asked_for = len(service.server.calls)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    # What the order reaches, and the most there is: from the order itself.
    after = page._items[0].after
    assert page.panel.reach.text() == (
        f"At least {after.between} song between two by the same artist. "
        f"The most possible here is {after.possible}."
    )
    assert page.one.figures.texts[0][0] == f"0 → {after.between}"
    assert page.bar.apply_button.isEnabled()
    # The server is not asked while the switches move.
    assert len(service.server.calls) == asked_for


def test_the_most_possible_is_not_promised_for_songs_that_are_kept_in_place(qtbot: Any) -> None:
    page, _service, _asked = playlists_page(qtbot)
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    entries = page._playlists[0].entries
    page.one.songs.kept.emit(entries[0]["entry"], True)
    ready(qtbot, page)
    # One kept song is not in the way here: what is reached is the most there is, or said so.
    page.panel.strength.setValue(100)
    ready(qtbot, page)
    after = page._items[0].after
    assert after.between == after.possible
    assert page.panel.reach.text().endswith(f"The most possible here is {after.possible}.")
    # Two kept ones of an artist, side by side: that much is only possible without them.
    page.one.songs.kept.emit(entries[1]["entry"], True)
    ready(qtbot, page)
    after = page._items[0].after
    assert after.between == 0 and after.possible == 2
    assert page.panel.reach.text() == (
        "Some songs by the same artist still stand side by side. "
        "With no song kept in place, the most possible is 2."
    )


def test_one_artist_with_most_songs_is_said_plainly(qtbot: Any) -> None:
    page, _service, _asked = playlists_page(qtbot)
    open_named(qtbot, page, "Mostly one artist")
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    assert page.panel.reach.text() == (
        "Artist A has 10 of the songs, so some must stand side by side."
    )


def test_the_slider_turns_spread_on_and_shuffle_can_be_drawn_again(qtbot: Any) -> None:
    seeds = itertools.count(1)
    page, _service, _asked = playlists_page(qtbot, seed=lambda: next(seeds))
    open_named(qtbot, page, LONG)
    page.panel.strength.setValue(30)
    assert page.panel.spread.isChecked()
    assert not page.panel.again.isVisible()
    page.panel.shuffle.setChecked(True)
    ready(qtbot, page)
    first = page._items[0].order
    page.panel.again.click()
    ready(qtbot, page)
    assert page._items[0].order != first


def test_spreading_by_genre_reads_the_songs_again_and_counts_the_unknown(qtbot: Any) -> None:
    server = one_server("aabb")
    server.values["genre"] = {1: ("Rock",), 2: ("Rock",), 3: ("Jazz",)}
    page, service, _asked = playlists_page(qtbot, server)
    open_named(qtbot, page, LONG)
    page.panel.field.setCurrentIndex(page.panel.field.findData("genre"))
    ready(qtbot, page)
    assert service.named("read")[-1]["spread_by"] == "genre"
    assert "BeatNeat does not know this about 1 song" in page.one.facts.text()
    assert page.panel.spread.isChecked()
    assert page.steps.partial >= {PAGE_CHECK}  # one song could not be judged


def test_the_old_name_of_the_repeats_tool_turns_its_switch_on(qtbot: Any) -> None:
    page, _service, _asked = playlists_page(qtbot)
    page.turn_on_repeats()
    open_named(qtbot, page, LONG)
    assert page.panel.repeats.isChecked()
    assert page.one.figures.texts[-1] == ("2", "repeats that leave")


def test_repeats_switch_keeps_one_translation_after_refresh(qtbot: Any) -> None:
    with using_catalog(load_catalog("pseudo")):
        page, _service, _asked = playlists_page(qtbot)
        page.turn_on_repeats()
        open_named(qtbot, page, LONG)
        assert page.panel.repeats.text() == words.LISTS_REPEATS() != words.LISTS_REPEATS.text


# ---- changing ------------------------------------------------------------------------------------
def test_a_change_from_the_question_to_undo(qtbot: Any) -> None:
    page, service, asked = playlists_page(qtbot, one_server())
    before = service.plex.order(next(iter_refs(service)))
    open_named(qtbot, page, LONG)
    page.panel.repeats.setChecked(True)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    wanted = page._items[0].order
    page.bar.apply_button.click()
    ready(qtbot, page)
    preview = service.named("preview")[0]
    assert preview["playlists"][0]["digest"] and preview["include_order"] is True
    assert (preview["remove_repeats"], preview["spread"], preview["shuffle"]) == (True, True, False)
    spec = asked.specs[0]
    assert spec.title == f"Change {LONG}"
    assert "1 repeat leaves" in spec.summary and "6 songs now, 5 songs after." in spec.summary
    assert spec.extra_details == "Song 2 (number 6)"
    # In view, not folded under "How this is done": it can say that an older Undo has to wait.
    assert "BeatNeat keeps a copy, empties the playlist and fills it again." in spec.summary
    # "Read back" is the writer's own sentence.
    assert said(page) == f"{LONG} is in its new order. The new order was read back."
    assert page.outcome.tone == "ok" and state(page, PAGE_APPLY) == "done"
    assert not page.panel.switches.on  # the same switches would move the songs once more
    assert len(wanted) == 5 == len(page._items[0].playlist.entries)
    page.bar.undo_button.click()
    ready(qtbot, page)
    assert asked.specs[1].title == f"Undo the change of {LONG}"
    assert service.plex.order(next(iter_refs(service))) == before
    assert said(page) == f"{LONG} is as it was before. The old order is back."
    assert page.bar.done.isHidden()


def iter_refs(service: Any) -> Any:
    from beatneat.application.playlist_contract import PlaylistRef

    return iter([PlaylistRef("plex", key) for key in service.plex.lists])


def test_a_no_to_the_question_changes_nothing_and_keeps_the_switches(qtbot: Any) -> None:
    page, service, asked = playlists_page(qtbot, one_server(), confirm=Asked(answer=False))
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert len(asked.specs) == 1 and service.named("execute") == []
    assert said(page) == "Nothing was changed. The new order is still here."
    assert page.panel.spread.isChecked() and page.bar.apply_button.isEnabled()
    assert state(page, PAGE_REVIEW) == "now"


def test_a_window_that_only_reads_shows_everything_and_asks_at_the_click(qtbot: Any) -> None:
    page, service, asked = playlists_page(qtbot, one_server())
    wanted: list[tuple[str, Any]] = []

    def blocker(action: str, retry: Any) -> str:
        reason = ReadOnlyReason("Another window writes.", action)
        reason.ask = lambda: wanted.append((action, retry))
        return reason

    page.write_blocker = blocker
    page.refresh_write_access()
    assert page.notice.isVisible()
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    assert page._items[0].changes
    page.bar.apply_button.click()
    assert service.named("preview") == [] and asked.specs == []
    assert "Another window writes." in said(page)
    # The same click goes on once the window writes.
    page.write_blocker = lambda _action, _retry: None
    wanted[0][1]()
    ready(qtbot, page)
    assert len(service.named("execute")) == 1


def test_a_service_that_may_not_write_any_more_stops_before_the_preview(qtbot: Any) -> None:
    page, service, _asked = playlists_page(qtbot, one_server())
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    service.writes_allowed = False
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert service.named("preview") == []
    assert said(page) == "Another window writes now. Read the playlist again."


@pytest.mark.parametrize(
    ("name", "words"), [("Recently added", "smart playlist"), ("Nineties by rule", "Nineties")]
)
def test_a_playlist_that_fills_itself_can_only_be_copied(qtbot: Any, name: str, words: str) -> None:
    page, service, asked = playlists_page(qtbot)
    open_named(qtbot, page, name)
    page.panel.shuffle.setChecked(True)
    ready(qtbot, page)
    assert not page.bar.apply_button.isVisible()
    assert words in page.bar.why_label.text()
    page.copy_button.click()
    ready(qtbot, page)
    assert service.named("preview")[0]["playlists"][0]["copy_name"] == f"{name} (arranged)"
    assert asked.specs[0].title == f"Make the playlist {name} (arranged)"
    assert said(page).startswith(f"The new playlist {name} (arranged) is ready.")
    page.bar.undo_button.click()
    ready(qtbot, page)
    assert asked.specs[1].title == f"Remove the playlist {name} (arranged)"
    assert f"{name} (arranged)" not in [row.name for row in service.plex.lists.values()]


def test_a_program_that_can_not_be_changed_yet_says_so(qtbot: Any) -> None:
    server = one_server()
    server.arranger.writers = {}
    page, service, asked = playlists_page(qtbot, server)
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert asked.specs == [] and service.named("execute") == []
    assert "Nothing was changed." in said(page)
    assert "You can look at the new order, but not apply it." in said(page)
    assert page.outcome.tone == "neutral"


def test_a_playlist_that_changed_meanwhile_is_read_again(qtbot: Any) -> None:
    page, service, asked = playlists_page(qtbot, one_server())
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    service.plex.lists["41"].entries.pop()
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert asked.specs == [] and "changed after it was read" in said(page)
    press(page, "Read again")
    ready(qtbot, page)
    assert len(page._items[0].playlist.entries) == 5 and page.panel.spread.isChecked()


def test_an_order_that_was_not_on_screen_is_never_confirmed(qtbot: Any) -> None:
    server = one_server("aabb")
    server.values["genre"] = {1: ("Rock",), 2: ("Rock",), 3: ("Jazz",), 4: ("Jazz",)}
    page, service, asked = playlists_page(qtbot, server)
    open_named(qtbot, page, LONG)
    page.panel.field.setCurrentIndex(page.panel.field.findData("genre"))
    ready(qtbot, page)
    # The Library learns another genre between the look and the click.
    server.values["genre"] = {1: ("Rock",), 2: ("Jazz",), 3: ("Jazz",), 4: ("Rock",)}
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert asked.specs == [] and service.named("execute") == []
    assert "Look at it, then choose the button again." in said(page)


# ---- several at once -----------------------------------------------------------------------------
def test_several_playlists_share_the_switches_and_one_question(qtbot: Any) -> None:
    page, service, asked = playlists_page(qtbot)
    open_named(qtbot, page, LONG, "Kitchen", "Recently added")
    assert page.panel.name.text() == "3 playlists"
    page.panel.repeats.setChecked(True)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    assert page.bar.apply_button.text() == "Change 2 playlists…"
    assert page.bar.why_label.text() == "1 playlist stays as it is."
    assert "smart playlist" in page.many.rows["plex:44"].about.text()
    page.many.rows["file:C:\\Music\\Lists\\Kitchen.m3u8"].open_button.click()
    assert page.panel.name.text() == "Kitchen" and page.one.isVisible()
    page.panel.others.click()
    assert page.many.isVisible()
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert [len(call["confirmation_ids"]) for call in service.named("execute")] == [2]
    assert asked.specs[0].title == "Change 2 playlists"
    assert asked.specs[0].eyebrow == "Changes playlists"
    # Two of the three picked: said with the reason, and never as if all were done.
    assert said(page).startswith("2 of 3 playlists are in their new order.")
    assert "Recently added: " in said(page) and page.outcome.tone == "neutral"
    assert state(page, PAGE_DONE) == "now" and state(page, PAGE_APPLY) == "partial"


# ---- what a stopped change leaves ----------------------------------------------------------------
@pytest.mark.parametrize("break_at", ["empty", "half", "lost"])
@pytest.mark.parametrize("way", ["Continue", "Put the old order back…", "Keep it as it is…"])
def test_a_change_that_stopped_halfway_offers_its_ways_on(
    qtbot: Any, break_at: Any, way: str
) -> None:
    page, service, asked = playlists_page(qtbot, one_server())
    ref = next(iter_refs(service))
    before = service.plex.order(ref)
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    titles = [entry["title"] for entry in page._items[0].playlist.entries]
    wanted = [titles[place] for place in page._items[0].arranged.order]
    service.plex.break_at = break_at
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert page.outcome.tone == "danger" and "The change stopped with" in said(page)
    assert "Nothing was" not in said(page)
    assert state(page, PAGE_APPLY) == "stopped" and page.bar.done.isHidden()
    assert actions(page) == ["Continue", "Put the old order back…", "Keep it as it is…"]
    press(page, way)
    ready(qtbot, page)
    held = service.plex.order(ref)
    if way == "Continue":
        assert held == wanted and page.outcome.tone == "ok"
        assert len(asked.specs) == 1  # it was confirmed before
    elif way.startswith("Put"):
        assert held == before and "is as it was before" in said(page)
    else:
        assert len(held) < len(before) and "stays as it is now" in said(page)
    assert page.arranged.open_count == 0


def test_a_change_of_yesterday_is_announced_when_the_page_opens(qtbot: Any) -> None:
    page, service, _asked = playlists_page(qtbot)
    assert said(page).startswith("A change of Stopped yesterday stopped before it was finished.")
    assert page.views.buttons[HISTORY].text() == "History (1 not finished)"
    page.show_view(HISTORY)
    assert page.arranged.current is not None and page.arranged.buttons["continue"].isVisible()
    page.arranged.buttons["put_back"].click()
    ready(qtbot, page)
    assert service.named("resolve")[0]["choice"] == "put_back"
    assert page.views.buttons[HISTORY].text() == "History"
    page.arranged.table.selectRow(0)
    assert page.arranged.hint.isVisible() and page.arranged.hint.text().startswith("Nothing is")


def test_a_failure_before_the_first_write_says_that_nothing_changed(qtbot: Any) -> None:
    page, service, _asked = playlists_page(qtbot, one_server(break_at="start"))
    before = service.plex.order(next(iter_refs(service)))
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert said(page) == f"{LONG}: Nothing was changed. The program did not answer."
    assert page.outcome.tone == "danger"
    assert service.plex.order(next(iter_refs(service))) == before


ALONE = "Don't change this playlist in Plex until BeatNeat is done."


@pytest.mark.parametrize(("method", "said_so"), [("refill", True), ("moves", False)])
def test_the_question_asks_to_leave_a_playlist_alone_only_while_it_is_emptied(
    qtbot: Any, method: Any, said_so: bool
) -> None:
    page, _service, asked = playlists_page(qtbot, one_server(method=method))
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    page.bar.apply_button.click()
    ready(qtbot, page)
    # In the open part of the question, not under "How this is done".
    assert (ALONE in asked.specs[0].summary) == said_so


def test_with_many_playlists_one_sentence_stands_for_what_each_program_says(qtbot: Any) -> None:
    plex = FakePlaylists("plex", method="refill")
    names = [f"Mix {number}" for number in range(4)]
    for name in names:
        plex.add(name, "aabbcA")
    page, service, asked = playlists_page(qtbot, FakePlaylistServer(plex))
    real = service.server.invoke

    def named(operation: str, arguments: Any, **more: Any) -> Any:
        answer = real(operation, arguments, **more)
        if operation.endswith("arrange.preview"):
            for row in answer["playlists"]:
                row["message"] = f"BeatNeat writes {row['name']} again."
        return answer

    service.server.invoke = named  # type: ignore[method-assign]
    open_named(qtbot, page, *names)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    page.bar.apply_button.click()
    ready(qtbot, page)
    spec = asked.specs[0]
    assert "Mix 3" not in spec.summary and "BeatNeat writes Mix 3 again." in spec.steps
    assert "An older Undo of these playlists may have to wait or stop working." in spec.summary


def test_the_steps_of_the_writer_are_no_number_on_screen(qtbot: Any) -> None:
    """For a refill they count songs, so they would say nothing about steps or time."""

    page, service, asked = playlists_page(qtbot, one_server())
    real = service.server.invoke

    def many(operation: str, arguments: Any, **more: Any) -> Any:
        answer = real(operation, arguments, **more)
        if operation.endswith("arrange.preview"):
            for row in answer["playlists"]:
                row["steps"] = 20_000
        return answer

    service.server.invoke = many  # type: ignore[method-assign]
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    page.bar.apply_button.click()
    ready(qtbot, page)
    shown = f"{asked.specs[0]} {said(page)} {page.run_line.progress_label.text()}"
    assert "20,000" not in shown and "20000" not in shown


def test_a_refused_continue_says_only_what_the_writer_says(qtbot: Any) -> None:
    """The playlist is still as the stop left it, so "Nothing was changed" would be false."""

    page, service, _asked = playlists_page(qtbot, one_server())
    open_named(qtbot, page, LONG)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    service.plex.break_at = "half"
    page.bar.apply_button.click()
    ready(qtbot, page)
    real = service.server.invoke

    def refuse(operation: str, arguments: Any, **more: Any) -> Any:
        if not operation.endswith("arrange.resolve"):
            return real(operation, arguments, **more)
        return {
            "playlist": "plex:41",
            "program": "plex",
            "name": LONG,
            "copy_name": None,
            "status": "refused",
            "message": "Somebody changed the playlist since.",
            "help": "Put the old order back, or keep it as it is.",
            "change_id": arguments["change_id"],
            "choices": ["put_back", "keep"],
        }

    service.server.invoke = refuse  # type: ignore[method-assign]
    press(page, "Continue")
    ready(qtbot, page)
    assert said(page) == (
        f"{LONG}: Somebody changed the playlist since. Put the old order back, or keep it as it is."
    )
    assert actions(page) == ["Put the old order back…", "Keep it as it is…"]
    assert page.outcome.tone == "danger"
    # It is as the stop left it: no switch shows another new order over it.
    assert not page.panel.switches.on


def slow_list(service: Any) -> tuple[Event, Event]:
    entered, go_on = Event(), Event()

    def wait(operation: str) -> None:
        if operation == "library.playlists.list" and not go_on.is_set():
            entered.set()
            go_on.wait(15)

    service.before_call = wait
    return entered, go_on


def test_recovery_stays_visible_when_read_again_fails(qtbot: Any) -> None:
    page, service, _ = playlists_page(qtbot)
    service.errors["list"] = ValueError("Plex is offline.")
    page.summary.check_button.click()
    ready(qtbot, page)
    assert "Stopped yesterday" in said(page)
    assert actions(page)[:2] == ["Continue", "Put the old order back…"]


def test_reread_can_stop_and_finds_new_files(qtbot: Any) -> None:
    page, _, _ = playlists_page(qtbot, one_server())
    fields: list[str] = []
    page.settings_requested.connect(fields.append)
    assert page.picker.search.placeholderText() == "Find a playlist"
    page.find_files.click()
    assert fields == ["playlist_index_check_mode"]
    page._show_progress("again", 2, 10, "Reading")
    assert "20" in page.run_line.progress_label.text()


def test_review_after_refusal_counts_the_new_order(qtbot: Any) -> None:
    page, service, asked = playlists_page(qtbot, one_server())
    open_named(qtbot, page, LONG)
    page.panel.repeats.setChecked(True)
    ready(qtbot, page)
    before = page._reviewed()
    service.before_call = lambda op: (
        service.plex.lists["41"].entries.pop() if op.endswith(".execute") else None
    )
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert asked.specs and page._reviewed() != before


def test_cancel_drops_the_last_answer(qtbot: Any) -> None:
    page, service, _ = playlists_page(qtbot, one_server())
    entered, release = Event(), Event()

    invoke = service.invoke

    def wait(operation: str, *args: Any, **kwargs: Any) -> Any:
        result = invoke(operation, *args, **kwargs)
        if operation.endswith(".read"):
            entered.set()
            release.wait(8)
        return result

    service.invoke = wait
    page.open_playlists([str(next(iter_refs(service)))])
    try:
        qtbot.waitUntil(entered.is_set)
        page.run_line.cancel_button.click()
    finally:
        release.set()
    ready(qtbot, page)
    assert not page._playlists and page.picker.isVisible()


def test_an_unfinished_change_stands_first_before_plex_was_even_asked(qtbot: Any) -> None:
    page, service, _asked = playlists_page(qtbot, wait=False)
    entered, go_on = slow_list(service)
    page.show()
    try:
        qtbot.waitUntil(entered.is_set, timeout=10_000)
        # The list still waits for Plex. The decision doesn't.
        assert said(page).startswith("A change of Stopped yesterday stopped")
        assert page._listed is None and actions(page)[0] == "Continue"
        press(page, "Put the old order back…")
        qtbot.waitUntil(lambda: bool(service.named("resolve")), timeout=10_000)
    finally:
        go_on.set()
    ready(qtbot, page)
    assert "is as it was before" in said(page) and page.arranged.open_count == 0


def test_escape_leaves_while_a_slow_plex_still_lists_its_playlists(qtbot: Any) -> None:
    page, service, _asked = playlists_page(qtbot, wait=False)
    entered, go_on = slow_list(service)
    left: list[bool] = []
    page.back_requested.connect(lambda: left.append(True))
    page.show()
    try:
        qtbot.waitUntil(entered.is_set, timeout=10_000)
        QTest.keyClick(page.header.help_button, Qt.Key.Key_Escape)
        assert left == [True]
    finally:
        go_on.set()
    ready(qtbot, page)


def test_a_playlist_opened_while_the_list_is_read_again_asks_to_wait(qtbot: Any) -> None:
    page, service, _asked = playlists_page(qtbot)
    entered, go_on = slow_list(service)
    ref = str(page.picker.model.rows[0]["playlist"])
    page.read_list()
    try:
        qtbot.waitUntil(entered.is_set, timeout=10_000)
        assert page.run_line.note_label.text() == ""
        page.picker.opened.emit(ref)
        assert page.run_line.note_label.text() == "Wait until this is done, then try again."
        page.refresh()
        assert page.run_line.note_label.isVisibleTo(page)
    finally:
        go_on.set()
    ready(qtbot, page)
    assert not page._playlists  # it was said, and nothing opens later by itself
    page.read_list()
    assert page.run_line.note_label.text() == ""
    ready(qtbot, page)


@pytest.mark.parametrize("view", [BUILD, HISTORY])
def test_an_unfinished_change_is_said_in_every_view_and_on_every_opening(
    qtbot: Any, view: str
) -> None:
    page, _service, _asked = playlists_page(qtbot, wait=False)
    page.show_view(view)
    page.show()
    ready(qtbot, page)
    assert said(page).startswith("A change of Stopped yesterday stopped")
    page.outcome.close_button.click()
    assert said(page) == ""
    page.hide()
    page.show()
    assert said(page).startswith("A change of Stopped yesterday stopped")


# ---- an honest end -------------------------------------------------------------------------------
WAYS = ("unreachable", "not_checked", "unreadable", "no artist", "outside", "list failed")


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("scope", ["list", "one", "many"])
def test_nothing_that_went_unchecked_looks_like_all_is_well(
    qtbot: Any, way: str, scope: str
) -> None:
    plex, files = FakePlaylists("plex"), FakePlaylists("file", "file")
    entries = songs("ab-b" if way == "no artist" else "abcd")
    if way == "outside":
        entries = [*entries[:3], *songs("e", first=9)]
        entries[3] = type(entries[3])(
            entry_id="", song="file:c:\\other.mp3", key="other", title="Other"
        )
    plex.add(LONG, entries)
    files.add("Kitchen", "abcd")
    if way == "unreadable":
        files.add("Old list", (), block=blocked("unreadable", detail="It has no song lines."))
    if way in {"unreachable", "not_checked"}:
        program = plex if way == "unreachable" else files
        program.problem = blocked(way, program="Plex")
        if way == "unreachable":
            plex.lists.clear()
            files.add(LONG, "abcd")
    page, service, _asked = playlists_page(qtbot, FakePlaylistServer(plex, files))
    if way == "list failed":
        service.errors["list"] = ValueError("The music program closed the connection.")
        page.read_list()
        ready(qtbot, page)
    if scope != "list" and page._listed is not None:
        open_named(qtbot, page, *([LONG] if scope == "one" else [LONG, "Kitchen"]))
        page.panel.repeats.setChecked(True)
        page.panel.spread.setChecked(True)
        ready(qtbot, page)
    shown = [
        label.text()
        for label in (page.summary.headline_label, page.summary.note_label, page.one.facts)
    ]
    assert page.outcome.isHidden() or page.outcome.tone != "ok"
    assert "No playlists yet" not in shown
    if way in {"unreachable", "not_checked"}:
        assert "Some playlists may be missing here." in shown[1]
        assert state(page, PAGE_SCOPE) in {"now", "partial"}
        if scope == "list":
            assert page.filters.isVisible()
    if way == "unreadable" and scope == "list":
        assert page.picker.chips.count("blocked") == 1
    if way == "no artist" and scope != "list":
        assert state(page, PAGE_CHECK) == "partial"
        if scope == "one":
            assert "1 song has no artist" in shown[2]
    if way == "outside" and scope == "one":
        assert "1 song is not in your Library." in shown[2]
    if way == "list failed" and scope == "list":
        assert shown[0] == "Your playlists could not be read"
        assert "closed the connection" in shown[1]


def test_no_playlists_at_all_is_only_said_when_every_program_was_read(qtbot: Any) -> None:
    plex = FakePlaylists("plex")
    page, _service, _asked = playlists_page(qtbot, FakePlaylistServer(plex))
    assert page.summary.headline_label.text() == "No playlists yet"
    plex.problem = blocked("unreachable", program="Plex")
    page.read_list()
    ready(qtbot, page)
    assert page.summary.headline_label.text() == "0 playlists"
    assert (
        "could not reach Plex" in page.filters.findChild(QWidget, "plexPlaylistWarning").text.text()
    )


def test_earlier_changes_that_could_not_be_read_are_not_none(qtbot: Any) -> None:
    page, service, _asked = playlists_page(qtbot, one_server())
    service.errors["changes"] = ValueError("The record is busy.")
    page.read_list()
    ready(qtbot, page)
    page.show_view(HISTORY)
    assert page.arranged.empty.text() == (
        "The earlier changes could not be read. The record is busy."
    )


# ---- Build and History ---------------------------------------------------------------------------
def test_build_is_the_recipe_builder_inside_this_page(qtbot: Any) -> None:
    from tests.ui.plex_playlist_page import settle

    page, _service, _asked = playlists_page(qtbot)
    page.show_view(BUILD)
    builder = page.builder
    assert builder is not None and builder.isVisible()
    assert builder.header.isHidden() and builder.view.isHidden()
    assert not page.steps.isVisible() and not page.bar.isVisible()
    left: list[bool] = []
    page.back_requested.connect(lambda: left.append(True))
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    # Embedding the builder re-reads the lists. Escape intentionally stays
    # on a page with a running job, so exercise Back only once it is idle.
    settle(qtbot, builder)
    builder.recipe.setFocus()
    QTest.keyClick(builder.recipe, Qt.Key.Key_Escape)
    assert left == [True]
    # Its own changes are one of the two kinds in History.
    page.show_view(HISTORY)
    page.history_body.kind.buttons["built"].click()
    assert builder.isVisible() and builder.history.isVisible()
    page.history_body.kind.buttons["arranged"].click()
    assert not builder.isVisible() and page.arranged.isVisible()
    # The builder leads to one of its changes: the page's own switch follows.
    page.show_view(BUILD)
    settle(qtbot, builder)
    # The embedded selector is hidden. Follow the recovery route, which
    # notifies the parent, then switch back as when opening a playlist file.
    builder._set_view("history")
    assert page.view == HISTORY and builder.history.isVisible()
    assert page.history_body.kind.value() == "built"
    settle(qtbot, builder)
    builder._show_file_source()
    assert page.view == BUILD and builder is page.builder and not builder.history.isVisible()
    assert builder.builder.isVisible()


def test_a_write_of_the_builder_keeps_the_window_open(qtbot: Any, monkeypatch: Any) -> None:
    page, _service, _asked = playlists_page(qtbot)
    page.show_view(BUILD)
    assert not page.writing
    builder = page.builder
    assert builder is not None
    monkeypatch.setattr(builder, "_writing", lambda: True)
    assert page.writing


# ---- a big playlist and a small window -----------------------------------------------------------
def test_ten_thousand_songs_never_freeze_the_window(qtbot: Any) -> None:
    letters = "abcdefghijklmnopqrstuvwxyz"
    entries = songs("".join(letters[number * 7 % 26] for number in range(10_000)))
    page, _service, _asked = playlists_page(qtbot, one_server(entries))
    gaps, last = [], [perf_counter()]

    def tick() -> None:
        now = perf_counter()
        gaps.append(now - last[0])
        last[0] = now

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(10)
    open_named(qtbot, page, LONG)
    page.panel.repeats.setChecked(True)
    page.panel.shuffle.setChecked(True)
    page.panel.spread.setChecked(True)
    ready(qtbot, page)
    timer.stop()
    assert page.one.picture.per_bar > 1
    assert "Each bar stands for" in page.one.bars_note.text()
    assert len(page.one.songs.rows) == 10_000
    # One pass of the screen; the drawing itself takes longer and runs beside it.
    assert max(gaps) < 1.0, f"{max(gaps):.2f} s"


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_everything_fits_a_narrow_window_with_large_text(qtbot: Any, theme: str) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    old = app.styleSheet()
    register_bundled_fonts()
    app.setStyleSheet(stylesheet_for_theme(theme, "large"))
    try:
        page, _service, _asked = playlists_page(qtbot, width=800, height=700)
        for names in ((), (LONG,), (LONG, "Kitchen")):
            if names:
                open_named(qtbot, page, *names)
                page.panel.shuffle.setChecked(True)
                page.panel.spread.setChecked(True)
                ready(qtbot, page)
            qtbot.wait(120)
            assert page.minimumSizeHint().width() <= 800
            for part in page.findChildren(QWidget):
                if part.isVisibleTo(page) and part.window() is page:
                    right = part.mapTo(page, part.rect().topRight()).x()
                    inside = part.parentWidget()
                    table = inside is not None and "viewport" in inside.objectName()
                    assert right <= 800 or table, (part.objectName(), type(part).__name__)
        # The picture keeps its two rows whole.
        rows = next(iter(page.many.rows.values()))
        assert rows.picture.height() >= rows.picture.sizeHint().height()
        # Also when every sign is in its legend, which then takes two lines.
        open_named(qtbot, page, LONG)
        page.panel.shuffle.setChecked(False)
        page.panel.repeats.setChecked(True)
        ready(qtbot, page)
        page.one.songs.kept.emit(page._playlists[0].entries[0]["entry"], True)
        ready(qtbot, page)
        qtbot.wait(120)
        one = page.one
        assert one.legend.height() > 1.5 * one.legend.findChildren(QLabel)[0].height()
        for part in (one.picture, *one.figures.captions):
            needed = part.heightForWidth(part.width()) if part.hasHeightForWidth() else 0
            assert part.height() >= (needed or part.sizeHint().height()), part
        assert one.table.height() >= one.table.minimumHeight()
    finally:
        app.setStyleSheet(old)
