"""0.9.10: who types names gets an answer for each, on the pages of the tools.

An artist that is right has its line with a green check mark, a name that Plex doesn't have says
so in plain words with what can be done about it, and one sentence above sums it up. A check of
the whole library lists as before.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton
from tests.ui import test_v099e_duplicate_albums as albums
from tests.ui import test_v099e_plex_artists as artists
from tests.ui import test_v099i_artist_names as names
from tests.ui.tool_pages import apply, cell, idle, open_page

from beatneat.ui import messages_tools_plex as words
from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool
from beatneat.ui.artist_names_tool import ArtistNamesTool
from beatneat.ui.plex_artists_tool import PlexArtistsTool
from beatneat.ui.tool_changes import CHANGE_ROLE, CellNote
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW

RIGHT = "Matches"


def field(page: ToolRunPage) -> QLineEdit:
    fields = ("toolRunFilter_artists", "toolRunFilter_query")
    return next(filter(None, (page.findChild(QLineEdit, name) for name in fields)))


def look_up(qtbot: Any, page: ToolRunPage, names: str) -> None:
    """Type names and press Enter, as a person does."""

    box = field(page)
    box.setFocus()
    box.setText(names)
    before = page._check_number
    QTest.keyClick(box, Qt.Key.Key_Return)
    idle(qtbot, page, lambda: page._check_number > before)


def checked(
    qtbot: Any, names: str, items: list[dict[str, Any]] | None = None, **more: Any
) -> tuple[ToolRunPage, artists.Service]:
    service = artists.Service(items)
    for key, value in more.items():
        setattr(service, key, value)
    page, _specs = open_page(qtbot, service, PlexArtistsTool())
    look_up(qtbot, page, names)
    return page, service


def heading(page: ToolRunPage) -> str:
    assert page._view is not None
    return str(page._view.shell.summary.headline_label.text())


def note(page: ToolRunPage) -> str:
    assert page._view is not None
    return str(page._view.shell.summary.note_label.text())


def lines(page: ToolRunPage) -> list[tuple[str, ...]]:
    return [
        tuple(cell(page, row, column) for column in range(1, 4))
        for row in range(page.table.rowCount())
    ]


def said(page: ToolRunPage) -> str:
    """All that the detail pane says."""

    assert page._view is not None
    pane = page._view.why
    return " ".join(label.text() for label in pane.findChildren(QLabel) if not label.isHidden())


def buttons(page: ToolRunPage) -> dict[str, Any]:
    assert page._view is not None
    return {button.text(): button for button in page._view.why.buttons}


def done(page: ToolRunPage) -> str:
    """What the page says about the finished change."""

    return str(page.message_label.text())


def chips_shown(page: ToolRunPage) -> list[str]:
    assert page._view is not None
    buttons = page._view.chips["show"].buttons.values()
    return [" ".join(button.text().split()) for button in buttons if not button.isHidden()]


def test_an_artist_that_is_right_has_its_line(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Artist 001")
    assert lines(page) == [("Artist 001", RIGHT, "")]
    assert heading(page) == "Artist 001: everything is right."
    assert note(page).endswith("1 name looked up · 1 artist read")
    assert page.steps.fact(PAGE_CHECK) == "1 name looked up"
    assert page.steps.fact(PAGE_REVIEW) == "1 is right"
    assert str(page.steps.marks[PAGE_CHECK].property("step")) == "done"
    # A green check mark, and nothing to tick or to apply.
    given = page.table.item(0, 2).data(CHANGE_ROLE)
    assert given == CellNote("right", RIGHT)
    box = page.table.item(0, 0)
    assert box.data(Qt.ItemDataRole.CheckStateRole) is None
    assert box.data(Qt.ItemDataRole.AccessibleTextRole) == "Artist 001"
    assert not page.apply_button.isEnabled()
    for fact in ("Tracks compared", "10", "Checked", "just now", "Matched online"):
        assert fact in said(page), fact


def test_a_name_plex_does_not_have_says_so_once(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Santana")
    assert heading(page) == "Plex has no artist called “Santana”."
    assert lines(page) == [
        ("Santana", "Not in Plex yet", "Your library has no tracks by this name either.")
    ]
    everything = " ".join((heading(page), note(page), said(page), page.steps.fact(PAGE_CHECK)))
    assert "0 read" not in everything and "such a name" not in everything
    assert "name not found" not in everything
    assert note(page).endswith("1 name looked up")
    assert "Your library has no tracks by this name either." in said(page)
    assert not buttons(page) and page.table.item(0, 0).data(Qt.ItemDataRole.CheckStateRole) is None
    # The answer to the question is known: nothing is left open by the check.
    assert str(page.steps.marks[PAGE_CHECK].property("step")) == "done"


def test_a_near_name_is_one_click_away(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Artist 001; Coper Kite")
    assert lines(page)[1] == ("Coper Kite", "Not in Plex yet", "Plex has: Copper Kite")
    page.table.selectRow(1)
    button = buttons(page)["Check Copper Kite"]
    before = page._check_number
    button.click()
    idle(qtbot, page, lambda: page._check_number > before)
    # The other names stay in the question.
    assert field(page).text() == "Artist 001; Copper Kite"
    assert [line[0] for line in lines(page)] == ["Artist 001", "Copper Kite"]
    assert heading(page) == "2 artists checked: 1 to repair, 1 is right."


def test_tracks_that_plex_does_not_list_lead_to_the_sync(qtbot: Any) -> None:
    paths = [f"M:/Music/Santana/{index}.mp3" for index in range(42)]
    page, _service = checked(qtbot, "Santana", library={"Santana": paths})
    sentence = "Your library has 42 tracks by Santana. Plex doesn't list them yet."
    assert lines(page) == [("Santana", "Not in Plex yet", sentence)]
    assert sentence in said(page)
    asked: list[tuple[str, tuple[Path, ...]]] = []
    page.files_requested.connect(lambda tool, files: asked.append((tool, files)))
    buttons(page)["Open Sync to Plex"].click()
    assert asked == [("plex_sync", tuple(map(Path, paths)))]


def test_a_guest_on_other_albums_is_explained(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Santana", elsewhere={"Santana": 2})
    [(_name, _wrong, words)] = lines(page)
    assert words.startswith("Your library has 2 tracks by Santana on albums of other artists.")
    assert "Open Sync to Plex" not in buttons(page)


def test_several_names_are_answered_in_the_order_they_were_typed(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Santana; Copper Kite; Artist 002; No One; Ferry Lights")
    assert [line[0] for line in lines(page)] == [
        "Santana",
        "Copper Kite",
        "Artist 002",
        "No One",
        "Ferry Lights",
    ]
    assert heading(page) == (
        "5 artists checked: 1 to repair, 1 to merge, 1 is right, 2 are not in Plex."
    )
    chips = page._view.chips["show"]
    assert not chips.buttons["named"].isHidden() and chips.buttons["named"].isChecked()
    assert chips.count("named") == 5
    # What needs something is ticked as before, and a chip still narrows the list.
    assert [row.key for row in page.checked_rows()] == ["12"]
    chips.buttons["repairs"].click()
    assert [line[0] for line in lines(page)] == ["Copper Kite"]
    chips.buttons["agree"].click()
    assert [line[0] for line in lines(page)] == ["Artist 002"]


BOTH = ["12", "merge:k:ferrylights"]


def test_a_repair_and_a_merge_are_one_question_and_one_result(qtbot: Any) -> None:
    service = artists.Service()
    page, specs = open_page(qtbot, service, PlexArtistsTool())
    look_up(qtbot, page, "Copper Kite; Ferry Lights; Santana")
    assert page.apply_button.text() == "Repair 1 artist…"
    page.set_checked(BOTH)
    assert page.apply_button.text() == "Repair 1, merge 1…" and page.apply_button.isEnabled()
    shown: list[tuple[int, int]] = []
    page._runner.progress.connect(lambda _phase, done, total, _text: shown.append((done, total)))
    apply(qtbot, page, BOTH)
    # One question that names what can be undone and what can't.
    [spec] = specs
    assert spec.title == spec.confirm_label == "Plex artists: repair 1, merge 1"
    assert spec.no_undo and spec.required_acknowledgement
    assert "Can be undone: Copper Kite. No Undo: Ferry Lights." in spec.reversibility
    assert {row.track for row in spec.rows} == {"Copper Kite", "Ferry Lights"}
    # The repairs go first, and both are in the one result.
    names = [name for name, _arguments in service.calls if name in {"repair", "merge"}]
    assert names == ["repair", "merge"]
    assert "Repaired 1 artist." in done(page) and "Merged 1 artist." in done(page)
    assert {total for _done, total in shown} <= {0, 2}
    assert page._undoable is not None and page._undoable[0] == artists.BATCH


def test_no_merge_starts_after_a_repair_that_failed(qtbot: Any) -> None:
    page, service = checked(qtbot, "Copper Kite; Ferry Lights", outcome="failed")
    apply(qtbot, page, BOTH)
    assert len(service.called("repair")) == 1 and not service.called("merge")
    assert "Nothing was merged" in done(page)
    # It is still there to merge, as it was.
    row = next(row for row in page._rows if row.key == BOTH[1])
    assert row.selectable and not row.unread


def test_a_merge_that_breaks_off_leaves_the_repairs_their_undo(qtbot: Any) -> None:
    page, service = checked(qtbot, "Copper Kite; Ferry Lights")

    def broken(*_keys: Any, **_more: Any) -> dict[str, Any]:
        raise RuntimeError("Plex did not answer.")

    service.execute_plex_artist_merge = broken
    apply(qtbot, page, BOTH)
    assert "Repaired 1 artist." in done(page)
    assert "The merge after it broke off: Plex did not answer." in done(page)
    assert page._undoable is not None and page._undoable[0] == artists.BATCH


def test_only_chips_that_hold_something_are_there(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Artist 001; Copper Kite; Santana")
    other = f"{words.PLEX_ARTISTS_OTHER()} 1"
    assert chips_shown(page) == ["All 3", "To repair 1", other, "Agree 1"]
    look_up(qtbot, page, "Santana")
    assert chips_shown(page) == ["All 1"]
    # In the whole library too, but the first one always stays.
    look_up(qtbot, page, "")
    assert not any(chip.endswith(" 0") for chip in chips_shown(page))
    page, _specs = artists.checked(qtbot, artists.Service(artists.FINE))
    assert chips_shown(page)[0] == "To repair 0" and len(chips_shown(page)) == 2


def test_a_name_that_finds_several_artists_lists_them_all(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Artist 0")
    assert [line[0] for line in lines(page)] == ["Artist 000", "Artist 001", "Artist 002"]
    assert heading(page) == "3 artists checked: 3 are right."


def test_the_whole_library_lists_as_before(qtbot: Any) -> None:
    page, _specs = artists.checked(qtbot, artists.Service())
    chips = page._view.chips["show"]
    assert chips.buttons["named"].isHidden() and chips.buttons["repairs"].isChecked()
    assert [line[0] for line in lines(page)] == [
        "PAPER MOON5",
        "Copper Kite",
        "Marlow Finch",
        "The Glass Pines",
    ]
    assert heading(page).startswith("5 artists to repair or merge")
    assert page.steps.fact(PAGE_CHECK).endswith("read")


def test_the_chip_with_all_answers_goes_when_the_names_go(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Santana")
    chips = page._view.chips["show"]
    assert chips.value() == "named"
    look_up(qtbot, page, "")
    assert chips.buttons["named"].isHidden() and chips.value() == "repairs"
    assert page.table.rowCount() == 4


def test_checking_the_same_names_again_keeps_the_chosen_chip(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Artist 001; Copper Kite")
    chips = page._view.chips["show"]
    chips.buttons["agree"].click()
    look_up(qtbot, page, "Artist 001; Copper Kite")
    assert chips.value() == "agree"
    look_up(qtbot, page, "Santana")
    assert chips.value() == "named"


def test_a_repaired_artist_stays_listed_as_right(qtbot: Any) -> None:
    page, service = checked(qtbot, "Copper Kite; Santana")
    apply(qtbot, page, ["12"])
    idle(qtbot, page, lambda: len(service.called("again")) == 1)
    assert [line[0] for line in lines(page)] == ["Copper Kite", "Santana"]
    assert lines(page)[0][1] == RIGHT
    assert heading(page) == "2 artists checked: 1 is right, 1 is not in Plex."


def test_enter_in_the_field_leads_to_the_answers(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Artist 001")
    page.activateWindow()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is page.table, timeout=5_000)
    assert page.table.currentRow() == 0


def test_a_named_check_is_not_saved_as_the_result_of_the_tool(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Santana")
    assert not page.checked_whole


def test_two_hundred_names_are_listed_without_a_freeze(qtbot: Any) -> None:
    items = [artists.item(str(index), f"Artist {index:03d}", "ok") for index in range(150)]
    names = "; ".join(entry["title"] for entry in items)
    names += "; " + "; ".join(f"Nobody {index:03d}" for index in range(50))
    page, _service = checked(qtbot, names, items)
    assert page.table.rowCount() == 200
    assert heading(page) == "200 artists checked: 150 are right, 50 are not in Plex."
    longest = 0.0
    for act in (
        lambda: page._view.chips["show"].buttons["agree"].click(),
        lambda: page._view.chips["show"].buttons["named"].click(),
        lambda: page.table.selectRow(199),
        lambda: page.table.viewport().grab(),
    ):
        started = time.perf_counter()
        act()
        QApplication.processEvents()
        longest = max(longest, time.perf_counter() - started)
    assert longest < 0.25


def test_a_click_on_an_answer_ticks_nothing(qtbot: Any) -> None:
    page, _service = checked(qtbot, "Artist 001; Copper Kite")
    row = page.table.visualItemRect(page.table.item(0, 0))
    QTest.mouseClick(
        page.table.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(row.left() + 14, row.center().y()),
    )
    assert [entry.key for entry in page.checked_rows()] == ["12"]


# Duplicate albums -----------------------------------------------------------------------------


def albums_of(
    qtbot: Any, names: str, groups: list[dict[str, Any]], *, nobody: tuple[str, ...] = ()
) -> tuple[ToolRunPage, albums.Service]:
    service = albums.Service(groups)
    service.nobody, service.near = list(nobody), ["Copper Kite"]
    page, _specs = open_page(qtbot, service, AlbumDuplicatesTool())
    look_up(qtbot, page, names)
    return page, service


def test_an_artist_whose_albums_are_there_once_has_its_line(qtbot: Any) -> None:
    page, _service = albums_of(qtbot, "Tin Harbor", [])
    [row] = page.rows
    assert row.cells == ("12 albums", "Tin Harbor", "", "Each album is there once", "")
    assert page.table.item(0, 4).data(CHANGE_ROLE).kind == "right"
    assert heading(page) == "Tin Harbor: everything is right."
    assert "Plex lists each of the 12 albums of this artist once." in said(page)
    assert page.steps.fact(PAGE_CHECK) == "1 name looked up"


def test_every_typed_artist_of_duplicate_albums_is_answered(qtbot: Any) -> None:
    page, _service = albums_of(
        qtbot, "Coper Kite; Tin Harbor; Ferry Lights", [albums.group(1)], nobody=("Coper Kite",)
    )
    assert [(row.cells[1], row.answer) for row in page.rows] == [
        ("Coper Kite", "absent"),
        ("Tin Harbor", "right"),
        ("Ferry Lights", ""),
    ]
    assert heading(page) == (
        "3 artists checked: 1 album to put right, 1 is right, 1 is not in Plex."
    )
    assert chips_shown(page) == ["All 3", "Can merge 1"]
    page.table.selectRow(0)
    before = page._check_number
    buttons(page)["Check Copper Kite"].click()
    idle(qtbot, page, lambda: page._check_number > before)
    assert field(page).text() == "Copper Kite; Tin Harbor; Ferry Lights"


def test_duplicate_albums_of_the_whole_library_list_as_before(qtbot: Any) -> None:
    page, _service = albums_of(qtbot, "", [albums.group(1)])
    assert [row.cells[1] for row in page.rows] == ["Ferry Lights"]
    assert page._view.chips["show"].buttons["named"].isHidden()
    assert heading(page).startswith("1 album to put right")


# Artist names ---------------------------------------------------------------------------------


def names_of(
    qtbot: Any, text: str, items: list[dict[str, Any]], answer: dict[str, Any], **more: Any
) -> ToolRunPage:
    service = names._Service(items, looked_up={text: answer}, **more)
    page, _specs = open_page(qtbot, service, ArtistNamesTool())
    look_up(qtbot, page, text)
    return page


TIN = {"identity_id": "k:tin", "name": "Tin Harbor", "files": 12}


def test_an_artist_with_one_spelling_has_its_line(qtbot: Any) -> None:
    page = names_of(qtbot, "Tin Harbor", [], {"right": [TIN]})
    [row] = page.rows
    assert row.cells == ("Tin Harbor", "", "One spelling") and row.answer == "right"
    assert page.table.item(0, 3).data(CHANGE_ROLE) == CellNote("right", "One spelling")
    assert heading(page) == "Tin Harbor: everything is right."
    why = page.adapter.why(row)
    assert why.text == "All 12 files spell this artist the same way."
    assert not page.apply_button.isEnabled() and not page.checked_rows()


def test_files_that_were_not_compared_keep_an_artist_from_being_called_right(qtbot: Any) -> None:
    sources = {"library_rows": 90, "plex": {"status": "read"}, "files_unread": 2}
    page = names_of(qtbot, "Tin Harbor", [], {"right": [TIN]}, sources=sources)
    assert heading(page) == "Tin Harbor: one spelling in the files checked"
    assert [row.answer for row in page.rows] == ["right"]


def test_an_artist_that_no_file_has_is_told_with_near_names(qtbot: Any) -> None:
    page = names_of(qtbot, "Tin Harbour", [], {"near": ("Tin Harbor",)})
    assert heading(page) == "Your library has no artist called “Tin Harbour”."
    [row] = page.rows
    assert row.cells == ("Tin Harbour", "", "Your library has: Tin Harbor")
    panel = page._view.shell
    [button] = [one for one in panel.findChildren(QPushButton) if one.text() == "Check Tin Harbor"]
    before = page._check_number
    button.click()
    idle(qtbot, page, lambda: page._check_number > before)
    assert field(page).text() == "Tin Harbor"


def test_right_artists_stand_below_those_to_change(qtbot: Any) -> None:
    page = names_of(qtbot, "a", [names._STATIC], {"right": [TIN]})
    assert [row.answer for row in page.rows] == ["", "right"]
    assert heading(page) == (
        "2 artists checked: 1 artist is spelled more than one way, 1 is right."
    )
    assert [row.key for row in page.checked_rows()] == [names._STATIC["identity_id"]]


def test_an_artist_with_differences_of_another_kind_is_not_called_right(qtbot: Any) -> None:
    page = names_of(qtbot, "Tin Harbor", [], {"other": [TIN]})
    assert heading(page) == "Tin Harbor has several spellings, but not of the kind you look for."
    [row] = page.rows
    assert row.cells == ("Tin Harbor", "", "Differs in another way")
    [step] = page.adapter.why(row).steps
    assert step.check == {"query": "Tin Harbor", "artist_class": None}
