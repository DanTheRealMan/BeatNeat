"""What the walk through the trial notes on a page, and the index it leaves behind."""

from __future__ import annotations

import sys
import time
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, create_autospec

import pytest
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from scripts.trial import look, walk, walk_index, walk_window

from beatneat.ui.navigation_map import Workspace
from beatneat.ui.toast import CompletionMessage, ToastHost
from beatneat.ui.write_confirmation import (
    ChangeRow,
    WriteConfirmationPanel,
    WriteConfirmationSpec,
)


@pytest.fixture
def page(qtbot: Any) -> QWidget:
    page = QWidget()
    qtbot.addWidget(page)
    page.resize(600, 400)
    return page


def faults(page: QWidget) -> list[str]:
    page.show()
    return [fault.text for fault in look.look(page).faults]


def test_a_page_in_order_has_no_faults(page: QWidget) -> None:
    column = QVBoxLayout(page)
    column.addWidget(QLabel("9 files to repair"))
    long = QLabel("Every song was read, and each one has a cover of its own. " * 6)
    long.setWordWrap(True)
    column.addWidget(long)
    apply = QPushButton("Apply…")
    apply.setEnabled(False)
    apply.setToolTip("Tick a file first.")
    column.addWidget(apply)
    page.show()
    sight = look.look(page)
    assert sight.faults == []
    assert sight.words[0] == "9 files to repair"
    assert sight.buttons == [look.Button("Apply…", False, "Tick a file first.")]


def test_it_sees_words_that_are_cut_off(page: QWidget) -> None:
    narrow = QLabel("Files that were read and found damaged", page)
    narrow.setGeometry(0, 0, 60, 20)
    low = QLabel("Every song was read and each one has a cover. " * 5, page)
    low.setWordWrap(True)
    low.setGeometry(0, 40, 200, 20)
    button = QPushButton("Repair the ticked files", page)
    button.setGeometry(0, 80, 50, 24)
    table = QTableWidget(1, 1, page)
    table.setGeometry(0, 120, 300, 90)
    table.setHorizontalHeaderLabels(["Where the lost names come back from"])
    table.setColumnWidth(0, 40)
    found = faults(page)
    assert [text for text in found if text.startswith("Cut off: ")] == [
        "Cut off: “Files that were read and found damaged”",
        f"Cut off: “{look.short(low.text())}”",
        "Cut off: “Repair the ticked files”",
        "Cut off: “Where the lost names come back from (a column's heading)”",
    ]


def test_shortened_words_are_fine_while_most_is_left(page: QWidget) -> None:
    column = QVBoxLayout(page)
    for text, whole in (
        ("Library mani…", "Library manifest check"),
        ("Three healthy songs an earl…", "Three healthy songs an earlier check"),
        ("C:\\Music\\…\\01 Dawn.mp3", "C:\\Music\\Juniper Vale\\Weathervane\\01 Dawn.mp3"),
    ):
        label = QLabel(text)
        label.setToolTip(whole)
        column.addWidget(label)
    assert faults(page) == ["Little is left of “Library manifest check”: “Library mani…”"]


def test_it_sees_words_on_top_of_each_other(page: QWidget) -> None:
    QLabel("Where to look", page).setGeometry(10, 10, 200, 20)
    QLabel("What was found", page).setGeometry(12, 14, 200, 20)
    QLabel("Beside them", page).setGeometry(250, 10, 200, 20)
    assert faults(page) == ["Overlaps: “Where to look” and “What was found”"]


def test_it_sees_gaps_and_buttons_that_say_nothing(page: QWidget) -> None:
    row = QHBoxLayout(page)
    row.addWidget(QLabel("{n} files to repair"))
    undo = QPushButton("Undo")
    undo.setEnabled(False)
    undo.setToolTip("Undo. Press F1 for help.")
    row.addWidget(undo)
    row.addWidget(QPushButton())
    table = QTableWidget(1, 1)
    row.addWidget(table)
    table.setItem(0, 0, QTableWidgetItem("None"))
    assert faults(page) == [
        "Gap “{n}” in “{n} files to repair”",
        "Off without a reason: “Undo”",
        "A button without words ()",
        "Gap “None” in the list: “None”",
    ]


@pytest.mark.parametrize(
    ("said", "rows", "differs"),
    [
        ("9 files to repair", 9, False),
        ("1,204 of 9,100 files", 1204, False),
        ("9 files to repair", 7, True),
        ("Nothing to repair", 0, False),
        ("2 files to repair", 0, True),
        ("Checked today at 15:44", 3, False),
    ],
)
def test_the_heading_counts_what_is_listed(said: str, rows: int, differs: bool) -> None:
    assert look.counts_differ([said], rows) is differs


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        ("Preview 3 entrys", ["entrys"]),
        ("5 track(s) still need you", ["track(s)"]),
        ("1 files read", ["1 files"]),
        ("11 files, 2 entries, 1 album that plays always", []),
    ],
)
def test_it_sees_a_wrong_plural(text: str, wrong: list[str]) -> None:
    assert look.plurals(text) == wrong


def test_a_page_without_a_list_has_no_rows_to_compare(page: QWidget) -> None:
    row = QVBoxLayout(page)
    row.addWidget(QLabel("5 songs in 2 groups"))
    assert look.rows_of(page) is None
    row.addWidget(QTableWidget(3, 1))
    assert look.rows_of(page) == 3


@pytest.mark.parametrize(("narrow", "step"), [(False, "open"), (True, "results")])
@pytest.mark.parametrize("key", walk_window.NARROW_PLACES)
def test_each_page_beside_the_tools_gets_its_picture(key: str, narrow: bool, step: str) -> None:
    walked = create_autospec(walk_window.Walk, instance=True, seconds=1, tools=MagicMock())
    walked.plan = {"results_only": narrow, "keep": False}
    walked.go.return_value = walked.shoot_the_rest.return_value = ()
    list(walk_window.Walk.place(walked, key))
    assert walked.shoot.call_args.args == (step,)


@pytest.mark.parametrize("count", [0, 1, 2, 5, 38])
def test_the_last_stop_opens_every_tool_after_every_other_one_once(count: int) -> None:
    order = walk_window.every_pair(count)
    pairs = list(pairwise(order))
    assert set(order) == set(range(count))
    assert len(pairs) == len(set(pairs)) == max(0, count * (count - 1))
    assert all(before != after for before, after in pairs)


@pytest.mark.parametrize("what", ["renames", "removes", "changes"])
@pytest.mark.parametrize("obeys", [True, False])
def test_an_undo_is_asked_for_while_another_program_had_the_file(
    tmp_path: Path, what: str, obeys: bool
) -> None:
    song, kept = tmp_path / "music" / "01 Wave.flac", tmp_path / "walk"
    kept.mkdir()
    song.parent.mkdir()
    song.write_bytes(b"sound")
    seen: list[tuple[list[str], bytes]] = []

    def press(_button: object) -> tuple[()]:
        files = sorted(song.parent.iterdir())
        seen.append(([file.name for file in files], files[0].read_bytes() if files else b""))
        if not obeys:
            (song.parent / "something.flac").touch()
        return ()

    walked = create_autospec(walk_window.Walk, instance=True, folder=kept)
    walked.press.side_effect, walked.answer_all.return_value = press, ()
    walked.sentences.return_value = {"Undo changed nothing. The song was changed since."}
    list(walk_window.Walk.undo_refused(walked, what, song))
    assert (
        seen
        == {
            "renames": [(["01 Wave (renamed).flac"], b"sound")],
            "removes": [([], b"")],
            "changes": [(["01 Wave.flac"], b"soundchanged by another program")],
        }[what]
    )
    assert song.read_bytes() == b"sound"
    assert not (song.parent / "01 Wave (renamed).flac").exists()
    blamed = [call for call in walked.shoot.call_args_list if len(call.args) > 1]
    assert bool(blamed) is not obeys


@pytest.mark.parametrize("takes", [False, True])
def test_an_undo_that_works_brings_the_original_back_and_takes_nothing_else(
    tmp_path: Path, takes: bool
) -> None:
    song, kept = tmp_path / "music" / "01 Wave.flac", tmp_path / "walk"
    kept.mkdir()
    song.parent.mkdir()
    song.write_bytes(b"sound")

    def press(_button: object) -> tuple[()]:
        (song.parent / "01 Wave.wav").write_bytes(b"original")
        if takes:
            (song.parent / "01 Wave (renamed).flac").unlink()
        return ()

    walked = create_autospec(walk_window.Walk, instance=True, folder=kept)
    walked.press.side_effect, walked.answer_all.return_value = press, ()
    walked.sentences.return_value = {"The conversion was undone."}
    list(walk_window.Walk.undo_refused(walked, "renames", song))
    blamed = [call for call in walked.shoot.call_args_list if len(call.args) > 1]
    assert bool(blamed) is takes


def test_what_kodi_forgets_for_good_comes_after_the_other_tools() -> None:
    order = walk.in_order(["plex_sync", "media_servers.kodi_clean", "lossless"])
    assert order[0] == "home"
    assert order[-4:] == ["lossless", "lossless+replace", "media_servers.kodi_clean", "order"]


def test_a_page_that_can_no_longer_be_read_is_noted_once() -> None:
    walked = create_autospec(walk_window.Walk, instance=True, _known=set())
    walked.sentences.return_value = {"3 files could not be read.", "3 files"}
    walk_window.Walk.note_unreadable(walked, "Home", [], note=False)
    walked.sentences.return_value = {"4 files could not be read."}
    walk_window.Walk.note_unreadable(walked, "Home", [], note=True)
    walked.shoot.assert_not_called()
    walked.sentences.return_value = {"Activity could not be read · try again."}
    for _write in range(2):
        walk_window.Walk.note_unreadable(walked, "Activity", [], note=True)
    step, faults = walked.shoot.call_args.args
    assert walked.shoot.call_count == 1
    assert (step, faults[0][0]) == ("after-activity", 1)


def test_a_song_is_chosen_by_its_name(page: QWidget) -> None:
    songs = QTableWidget(3, 1)
    QVBoxLayout(page).addWidget(songs)
    for row, name in enumerate(("01 Wave.wav", "02 AIFF.aiff", "03 Opus.opus")):
        songs.setItem(row, 0, QTableWidgetItem(name))
    page.show()
    walked = create_autospec(walk_window.Walk, instance=True)
    walked.page.return_value = page
    assert walk_window.Walk.choose_row(walked, "02 AIFF")
    assert songs.currentRow() == 1
    assert walk_window.Walk.choose_row(walked, "", but=("01 Wave", "02 AIFF"))
    assert songs.currentRow() == 2
    assert not walk_window.Walk.choose_row(walked, "04 AAC")


def test_the_two_views_of_playlists_are_stops_and_have_their_old_names() -> None:
    all_stops = walk.tools_of(Path(sys.executable))
    assert {"lossless", "credits", "plex_sidecars", "cover_facts"} <= set(all_stops)
    stops = [s for s in all_stops if walk.is_wanted(s, ["playlists"])]
    assert stops == ["playlists.arrange", "playlists.build"]
    assert walk_window.OLD_NAMES["Plex playlists"] == "playlists.build"
    assert walk_window.OLD_NAMES["Plex playlist repeats"] == "playlists.arrange"
    names = [walk_window.Walk.tool_name(create_autospec(walk_window.Walk), s) for s in stops]
    assert names == ["Playlists · Arrange", "Playlists · Build"]


def test_every_tab_of_media_servers_is_a_stop_and_has_an_old_name() -> None:
    stops = walk.tools_of(Path(sys.executable))
    tabs = [stop for stop in stops if walk.is_wanted(stop, ["media_servers"])]
    assert len(tabs) == 7
    assert "media_servers" not in stops
    assert walk.is_wanted("lossless+replace", ["lossless"])
    assert not walk.is_wanted("lossless", ["lossless+replace"])
    assert set(walk_window.OLD_NAMES.values()) <= set(stops)
    names = {walk_window.Walk.tool_name(create_autospec(walk_window.Walk), tab) for tab in tabs}
    assert "Media servers · Kodi · Clean library" in names


@pytest.mark.parametrize(
    ("finds", "opens", "noted"),
    [
        ("media_servers", "kodi_clean", ""),
        ("media_servers", "overview", "opens All servers · Overview, not its own tab"),
        ("plex_sync", "", "finds plex_sync first"),
    ],
)
def test_an_old_name_has_to_lead_to_its_tab(
    monkeypatch: pytest.MonkeyPatch, finds: str, opens: str, noted: str
) -> None:
    monkeypatch.setattr(walk_window, "OLD_NAMES", {"Kodi library": "media_servers.kodi_clean"})
    walked = create_autospec(walk_window.Walk, instance=True, seconds=1, tools=MagicMock())
    walked.tools.list_page.results.matches = [SimpleNamespace(key=finds)]
    walked.task_shown.return_value = opens
    list(walk_window.Walk.old_names(walked))
    said = [text for call in walked.shoot.call_args_list for _weight, text in call.args[1]]
    assert said == ([f"“Kodi library” in the Tools search {noted}"] if noted else [])


def test_a_question_says_what_changes_what_stays_and_whether_there_is_an_undo(
    page: QWidget,
) -> None:
    column = QVBoxLayout(page)

    def noted(**said: Any) -> list[str]:
        spec = WriteConfirmationSpec("Clean Kodi", "8 songs go.", steps=("Ask Kodi.",), **said)
        panel = WriteConfirmationPanel(spec, page)
        column.addWidget(panel)
        sight = look.Sight()
        walk_window.Walk.question(create_autospec(walk_window.Walk), page, sight, look, undo=False)
        assert "Ask Kodi." in sight.words[-1]
        panel.setObjectName("")
        return [fault.text for fault in sight.faults]

    row = ChangeRow("Beam", "Song", "In Kodi", "Gone")
    assert noted(rows=(row,), unchanged=("music files",), reversibility="There is no Undo.") == []
    assert noted(rows=()) == [
        "The question doesn't list what changes",
        "The question doesn't say what stays unchanged",
        "The question doesn't say whether there is an Undo",
    ]


def test_the_page_of_another_tool_is_noted(page: QWidget) -> None:
    QVBoxLayout(page).addWidget(QLabel("Write a cover"))
    walked: Any = SimpleNamespace(
        key="genres",
        name="Genres",
        page=lambda: page,
        sentences=lambda: {"Write a cover"},
        shown=SimpleNamespace(navigation=SimpleNamespace(currentRow=lambda: Workspace.TOOLS)),
    )
    said = [fault.text for fault in walk_window.Walk.strangers(walked, look)]
    assert said == ["The page of “Genres” has the title “Write a cover”"]


def test_only_the_change_the_walk_made_is_undone(page: QWidget) -> None:
    applied = datetime(2026, 12, 24, 12, tzinfo=UTC)
    rows = QVBoxLayout(page)
    for minutes, change, kind in ((2, None, "read"), (-5, object(), "tool")):
        row = QFrame()
        row.setObjectName("activityRow")
        QVBoxLayout(row).addWidget(QPushButton("Undo…", objectName="activityRowUndo"))
        at = applied + timedelta(minutes=minutes)
        vars(row)["entry"] = SimpleNamespace(change=change, undo_operation=None, at=at, kind=kind)
        rows.addWidget(row)
    page.show()
    walked: Any = SimpleNamespace(page=lambda: page, _applied_at=applied)
    walked.rows = lambda: walk_window.Walk.rows(walked)
    assert walk_window.Walk.newest_undo(walked) is None
    assert not walk_window.Walk.is_listed(walked)
    walked._applied_at = applied - timedelta(minutes=5)
    assert walk_window.Walk.newest_undo(walked) is row.findChild(QPushButton)
    assert walk_window.Walk.is_listed(walked)


@pytest.mark.parametrize("inside", [False, True])
def test_an_opened_row_of_activity_is_asked_for_the_undo_of_its_files(inside: bool) -> None:
    row = MagicMock(entry=SimpleNamespace(kind="tool", at=datetime.now(UTC)))
    row.findChildren.return_value = [
        MagicMock(**{"objectName.return_value": f"activity{'UndoItem' if inside else 'Expand'}"})
    ]
    scan = MagicMock(entry=SimpleNamespace(kind="read", at=datetime.now(UTC)))
    walked = create_autospec(walk_window.Walk, instance=True)
    walked.rows.return_value, walked._applied_at = [scan, row], datetime.min.replace(tzinfo=UTC)
    steps = walk_window.Walk.undo_in_the_opened_row(walked)
    with pytest.raises(StopIteration) as ended:
        while True:
            next(steps)
    assert ended.value.value is inside
    row.set_expanded.assert_called_once_with(True)
    scan.set_expanded.assert_not_called()


@pytest.mark.parametrize(("wanted", "chosen"), [("", "A folder"), ("Recent writes",) * 2])
def test_a_page_that_asks_what_to_check_gets_an_answer(
    page: QWidget, wanted: str, chosen: str
) -> None:
    rows = QVBoxLayout(page)
    for words in ("Recent writes", "A folder"):
        card = QRadioButton(words)
        card.setObjectName("toolPageScopeButton")
        rows.addWidget(card)
    page.show()
    walked: Any = SimpleNamespace(page=lambda: page)
    assert walk_window.Walk.choose_scope(walked, wanted)
    assert [card.text() for card in page.findChildren(QRadioButton) if card.isChecked()] == [chosen]
    assert not walk_window.Walk.choose_scope(walked, wanted)  # the person's choice stays


def test_a_message_that_stays_is_noted_and_put_away(page: QWidget) -> None:
    messages = ToastHost(page)
    old, new = (messages.show_message(CompletionMessage(title)) for title in ("Old.", "New."))
    seen = {old: time.monotonic() - 60, new: time.monotonic()}
    walked: Any = SimpleNamespace(_messages=seen, _held={old})
    said = [fault.text for fault in walk_window.Walk.old_messages(walked, look)]
    held = "the keyboard was put into it, so its clock stood still"
    assert said == [f"The message “Old.” stays over the page: {held}"]
    assert messages.toasts == (new,)


def test_after_a_tool_that_ended_the_window_the_walk_goes_on() -> None:
    todo = [(5, "credits"), (6, "genres"), (7, "research")]
    assert walk.still_to_do(todo, "genres") == [(7, "research")]
    assert walk.still_to_do(todo, "") == []


def step(number: int, tool: str, name: str, *found: tuple[int, str]) -> dict[str, Any]:
    return {
        "number": number,
        "tool": tool,
        "name": name,
        "step": "open",
        "picture": f"{number:02}-{tool}-1-open.png",
        "size": [1280, 800],
        "seconds": 2.0,
        "words": ["3 <songs>"],
        "buttons": [{"text": "Undo", "on": False, "says": "Nothing was written yet."}],
        "lists": [],
        "faults": [{"weight": weight, "text": text} for weight, text in found],
    }


def test_the_index_lists_each_fault_once_and_the_worst_first() -> None:
    steps = [
        step(1, "genres", "Genres", (5, "Cut off: “Kind”")),
        step(2, "credits", "Credits", (5, "Cut off: “Kind”"), (1, "KeyError: 'x'")),
        walk.ended_early(3, "mood", 73),
    ]
    assert [(weight, text) for weight, text, _shown in walk_index.wrongs(steps)] == [
        (1, "KeyError: 'x'"),
        (1, "The window no longer answered in “mood”"),
        (5, "Cut off: “Kind”"),
    ]
    page = walk_index.page(steps, version="BeatNeat of a worktree")
    assert page.count("Cut off: “Kind”") == 3  # once in the list, and with its two pictures
    assert "3 &lt;songs&gt;" in page
    assert "2 pictures of 1280 x 800." in page
    assert "Undo</b> (off): Nothing was written yet." in page
    assert '<img loading="lazy" src=""' not in page
