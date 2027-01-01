"""0.9.9: the shared parts of the redesigned tool pages, each on its own.

The page that fills them is tested in ``test_v099a_tool_page.py``.
"""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QPushButton,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import Catalog, using_catalog
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_action_bar import ToolActionBar
from beatneat.ui.tool_changes import LEFT_OUT_ROLE, CellNote, ChangeCellDelegate, change_item
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_header import TouchChips
from beatneat.ui.tool_inspector import InspectorAction, WhyInspector
from beatneat.ui.tool_model import Change, Why
from beatneat.ui.tool_read_only import ReadOnlyNotice
from beatneat.ui.tool_scope import CoverageLine, ScopeCards, ScopeChoice
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import OutcomeCard, RunLine
from beatneat.ui.tool_steps import (
    PAGE_APPLY,
    PAGE_CHECK,
    PAGE_DONE,
    PAGE_REVIEW,
    StepRail,
    page_step_names,
)


def test_a_reading_tool_ends_at_review_and_a_writing_tool_goes_on_to_done(qtbot: Any) -> None:
    assert page_step_names(writes=False) == ("Scope", "Check", "Review")
    assert page_step_names(writes=True) == ("Scope", "Check", "Review", "Apply", "Done")
    rail = StepRail(names=page_step_names(writes=False))
    qtbot.addWidget(rail)
    assert [label.text() for label in rail.labels] == ["Scope", "Check", "Review"]
    rail.set_names(page_step_names(writes=True))
    assert len(rail.labels) == 5 and rail.current == 0


def test_the_steps_say_their_state_and_fact_in_words(qtbot: Any) -> None:
    rail = StepRail()
    qtbot.addWidget(rail)
    rail.set_write_step("Apply", "Changes files")
    rail.set_current(PAGE_REVIEW)
    rail.set_facts({PAGE_CHECK: "214 read", PAGE_REVIEW: "14 found", PAGE_APPLY: "Changes files"})
    spoken = [label.accessibleName() for label in rail.labels]
    assert spoken[PAGE_CHECK] == "Step 2, Check: done. 214 read"
    assert spoken[PAGE_REVIEW] == "Step 3, Review: current step. 14 found"
    # The fact and the amber step say the same: it is said once.
    assert spoken[PAGE_APPLY] == "Step 4, Apply: to do. Changes files"
    assert rail.accessibleDescription() == "Step 3 of 5: Review"
    assert rail.fact(PAGE_DONE) == ""

    assert rail.marks[PAGE_CHECK].text() == "" and not rail.marks[PAGE_CHECK].pixmap().isNull()

    # The next tool starts without the checks of the last one, also when it is drawn anew.
    rail.set_names(page_step_names(writes=True))
    rail.setStyleSheet("QLabel { color: #123456 }")
    assert [mark.text() for mark in rail.marks] == ["1", "2", "3", "4", "5"]
    assert all(mark.pixmap().isNull() for mark in rail.marks)

    rail.set_current(PAGE_CHECK, stopped=True)
    assert rail.labels[PAGE_CHECK].accessibleName().startswith("Step 2, Check: stopped")
    assert rail.marks[PAGE_CHECK].text() == "!"


def test_the_chips_say_what_a_tool_touches(qtbot: Any) -> None:
    chips = TouchChips()
    qtbot.addWidget(chips)
    chips.set_touches(("files", "undo"))
    assert [chip.text() for chip in chips.chips] == ["Changes files", "Undo keeps backups"]
    chips.set_touches(("server", "no_undo"), server="Kodi")
    assert [chip.text() for chip in chips.chips] == ["Changes Kodi", "No Undo"]
    assert all(chip.toolTip() for chip in chips.chips)
    chips.set_touches(("reads",))
    assert [chip.text() for chip in chips.chips] == ["Reads only"]


def test_no_scope_is_chosen_for_the_person(qtbot: Any) -> None:
    cards = ScopeCards(
        [ScopeChoice("all", "The whole library", "Every file"), ScopeChoice("one", "One folder")]
    )
    qtbot.addWidget(cards)
    chosen: list[str] = []
    cards.changed.connect(chosen.append)
    assert cards.value() == ""
    cards.set_counts({"all": 2410})
    assert cards.cards["all"].note.text() == "2,410 · Every file"
    assert cards.cards["one"].note.isHidden()
    cards.resize(600, 100)
    cards.show()
    # The whole card is the target, not only its radio button.
    QTest.mouseClick(
        cards.cards["one"], Qt.MouseButton.LeftButton, pos=cards.cards["one"].rect().center()
    )
    assert cards.value() == "one" and chosen == ["one"]
    cards.set_value("one")
    assert chosen == ["one"], "a value that is chosen already changes nothing"

    page, line = QWidget(), CoverageLine()
    qtbot.addWidget(page)
    QVBoxLayout(page).addWidget(line)
    assert line.isHidden()
    line.show_text("2,410 files")
    assert not line.isHidden() and line.accessibleName() == "2,410 files"


def test_the_count_chips_show_only_numbers_that_are_known(qtbot: Any) -> None:
    chips = CountChips([CountChip("repair", "To repair"), CountChip("kept", "Yours & kept")])
    qtbot.addWidget(chips)
    chosen: list[str] = []
    chips.chosen.connect(chosen.append)
    assert chips.value() == "repair"
    assert chips.buttons["kept"].text() == "Yours && kept"
    chips.set_counts({"repair": 1298})
    assert chips.buttons["repair"].text().split() == ["To", "repair", "1,298"]
    assert chips.buttons["repair"].accessibleName() == "To repair, 1,298"
    assert chips.buttons["kept"].text() == "Yours && kept"
    chips.buttons["kept"].click()
    assert chips.value() == "kept" and chosen == ["kept"]
    chips.set_value("unknown")
    assert chips.value() == "kept" and chosen == ["kept"]


def _table(qtbot: Any, locked: Any = None) -> tuple[QTableWidget, ChangeCellDelegate]:
    table = QTableWidget(4, 2)
    qtbot.addWidget(table)
    delegate = ChangeCellDelegate(table, locked)
    table.setItemDelegate(delegate)
    contents = (
        Change("Best Of", "Paper Moons"),
        Change("Compilation", None),
        CellNote("choice", "two albums fit"),
        CellNote("left_out", "changed on disk since the check"),
    )
    for row, content in enumerate(contents):
        tick = QTableWidgetItem()
        tick.setCheckState(Qt.CheckState.Checked)
        tick.setData(LEFT_OUT_ROLE, row == 3)
        table.setItem(row, 0, tick)
        table.setItem(row, 1, change_item(content))
    table.resize(500, 200)
    table.show()
    return table, delegate


def test_a_change_cell_keeps_its_words_for_sorting_copying_and_screen_readers(qtbot: Any) -> None:
    table, _delegate = _table(qtbot)
    spoken = [
        table.item(row, 1).data(Qt.ItemDataRole.AccessibleTextRole)
        for row in range(table.rowCount())
    ]
    assert [table.item(row, 1).text() for row in range(4)] == [
        "Best Of → Paper Moons",
        "Compilation → removed",
        "Needs your choice: two albums fit",
        "Left out: changed on disk since the check",
    ]
    assert spoken[:2] == ["Now Best Of, after Paper Moons", "Now Compilation, after removed"]
    assert Change("", "Ivo Lenn").text() == "(empty) → Ivo Lenn"
    assert not table.grab().isNull()
    assert table.indexWidget(table.model().index(0, 1)) is None


def test_a_left_out_row_is_dimmed_and_locked_ticks_do_not_change(qtbot: Any) -> None:
    held = [True]
    table, delegate = _table(qtbot, lambda: held[0])
    colors = []
    for row in (0, 3):
        option = QStyleOptionViewItem()
        option.initFrom(table)
        delegate.initStyleOption(option, table.model().index(row, 1))
        colors.append(option.palette.text().color().name())
    assert colors[0] != colors[1]

    index = table.model().index(0, 0)
    table.setCurrentIndex(index)
    table.setFocus()
    QTest.keyClick(table, Qt.Key.Key_Space)
    assert table.item(0, 0).checkState() == Qt.CheckState.Checked
    held[0] = False
    QTest.keyClick(table, Qt.Key.Key_Space)
    assert table.item(0, 0).checkState() == Qt.CheckState.Unchecked


def test_the_pane_says_why_and_keeps_the_technical_facts_folded(qtbot: Any) -> None:
    pane = WhyInspector()
    qtbot.addWidget(pane)
    pane.show()
    assert pane.title.text() == "Select a row to see why."
    ran: list[str] = []
    pane.show_why(
        Why(
            "03 Lantern Song.mp3",
            "D:\\Music\\Mara Quill\\03 Lantern Song.mp3",
            "It kept the IDs of the compilation.",
            (("Album", Change("Best <Of>", "Paper Moons")),),
            (("Written", "12 March 2026"),),
            "Then merge the album in Plex.",
            (("Release", "synthetic-id"),),
        ),
        [InspectorAction("Play", lambda: ran.append("play"))],
    )
    assert pane.path.toolTip().endswith("03 Lantern Song.mp3")
    key, value = pane.changes.pairs[0]
    assert key.text() == "Album" and "Best &lt;Of&gt;" in value.text()
    assert value.accessibleName() == "Album: Now Best <Of>, after Paper Moons"
    assert pane.technical.isHidden()
    pane.more_button.click()
    assert not pane.technical.isHidden()
    pane.buttons[0].click()
    assert ran == ["play"]
    pane.show_why(None)
    assert not pane.buttons and pane.path.isHidden() and pane.more_button.isHidden()


def test_apply_stays_in_view_and_says_what_it_waits_for(qtbot: Any) -> None:
    bar = ToolActionBar()
    qtbot.addWidget(bar)
    bar.resize(900, 80)
    bar.show()
    bar.set_apply("Repair…", "Tick the changes you want first.", enabled=False)
    assert bar.apply_button.isVisible() and not bar.apply_button.isEnabled()
    assert bar.why_label.isVisible() and bar.why_label.text() == "Tick the changes you want first."
    assert bar.apply_button.accessibleDescription() == bar.why_label.text()
    assert bar.apply_button.property("kind") == "write"
    bar.set_apply("Save 2 choices…", "", enabled=True, kind="primary")
    assert bar.apply_button.property("writeAction") is None and bar.why_label.isHidden()
    # Narrow: the words stand above the buttons, which stay whole.
    bar.set_apply("Repair 9 files…", "Apply plans exactly these changes.", enabled=True)
    bar.resize(300, 200)
    qtbot.waitUntil(lambda: bar.buttons.y() > bar.selection_label.geometry().bottom())
    assert bar.apply_button.width() >= bar.apply_button.sizeHint().width()


def test_the_running_line_and_the_card_say_how_it_goes(qtbot: Any) -> None:
    line = RunLine()
    card = OutcomeCard()
    for widget in (line, card):
        qtbot.addWidget(widget)
    line.set_step("Repairing 9 files", "Changes already made stay made.", writes=True)
    assert line.property("writes") is True and line.title_label.text() == "Repairing 9 files"
    ran: list[bool] = []
    card.show_outcome(
        "Repaired 9 files.", "ok", [("Open Duplicate albums", lambda: ran.append(True))]
    )
    assert not card.isHidden() and card.mark.text() == "" and card.accessibleName()
    card.buttons[0].click()
    assert ran == [True]
    card.show_outcome("The check stopped.", "danger")
    assert card.mark.text() == "!" and not card.buttons
    shown: list[bool] = []
    card.log_toggled.connect(shown.append)
    card.set_log(True)
    card.log_button.click()
    assert shown == [True] and card.log_button.text() == "Hide the steps"
    card.set_log(False)
    assert shown == [True, False]
    card.show_outcome("")
    assert card.isHidden()


def test_the_notice_shows_only_while_the_window_reads(qtbot: Any) -> None:
    notice = ReadOnlyNotice()
    qtbot.addWidget(notice)
    assert notice.isHidden()
    asked: list[bool] = []
    notice.switch_requested.connect(lambda: asked.append(True))
    notice.set_reason("Another window writes to the library.")
    assert not notice.isHidden() and "only reads" in notice.accessibleName()
    notice.switch_button.click()
    assert asked == [True]
    notice.set_reason("Another window writes to the library.", check_writes=True)
    assert notice.note.text() == "Check and Apply need writing."
    # It names only what the page has.
    notice.set_reason("Another window writes to the library.", check_writes=True, applies=False)
    assert notice.note.text() == "Checking needs writing."
    assert notice.accessibleName() == "This window only reads. Checking needs writing."
    notice.set_reason("Another window writes to the library.", applies=False)
    assert notice.isHidden(), "all of a page that only reads works"
    notice.set_reason("Safe mode is on.", can_switch=False)
    assert notice.switch_button.isHidden() and notice.note.text() == "Safe mode is on."
    notice.set_reason(None)
    assert notice.isHidden()


@pytest.mark.parametrize(
    ("touches", "check_writes", "note"),
    [
        (("files", "undo"), False, "Checking works. Apply needs writing."),
        (("files", "undo"), True, "Check and Apply need writing."),
        (("reads",), True, "Checking needs writing."),
        (("reads",), False, None),
    ],
)
def test_a_page_says_which_of_its_steps_need_writing(
    qtbot: Any, touches: Any, check_writes: bool, note: str | None
) -> None:
    shell = ToolShell(
        "Example", "tools", touches=touches, writing=lambda: False, running=lambda: False
    )
    qtbot.addWidget(shell)
    shell.check_writes = check_writes
    shell.write_blocker = lambda _action, _retry: ReadOnlyReason(
        "Another window writes.", "write", lambda: None
    )
    shell.refresh_write_access()
    assert shell.notice.isHidden() is (note is None)
    if note is not None:
        assert shell.notice.note.text() == note


def test_the_shell_keeps_the_navigation_of_every_tool_page(qtbot: Any) -> None:
    running = [True]
    shell = ToolShell(
        "Trim silence",
        "audio-trim",
        touches=("files", "undo"),
        writing=lambda: False,
        running=lambda: running[0],
    )
    qtbot.addWidget(shell)
    shell.resize(1000, 700)
    shell.show()
    shell.activateWindow()
    qtbot.waitUntil(shell.isActiveWindow)
    went: list[str] = []
    shell.back_requested.connect(lambda: went.append("back"))
    shell.help_requested.connect(went.append)
    shell.header.help_button.click()
    shell.header.back_button.setFocus()
    # Escape does not leave a running step; Back does.
    QTest.keyClick(shell.header.back_button, Qt.Key.Key_Escape)
    assert went == ["audio-trim"]
    shell.header.back_button.click()
    running[0] = False
    QTest.keyClick(shell.header.back_button, Qt.Key.Key_Escape)
    assert went == ["audio-trim", "back", "back"]
    shell.set_origin("Duplicates")
    assert shell.header.back_button.text() == "Back to Duplicates"
    assert not shell.bar.isHidden()
    shell.set_tool("Full decode check", touches=("reads",))
    assert shell.bar.isHidden() and shell.steps.names == ("Scope", "Check", "Review")
    assert not shell.writing


def test_the_pane_moves_under_the_results_in_a_narrow_window(qtbot: Any) -> None:
    shell = ToolShell(
        "Release IDs", touches=("files", "undo"), writing=lambda: False, running=lambda: False
    )
    qtbot.addWidget(shell)
    table = QTableWidget(3, 3)
    pane = WhyInspector()
    shell.set_body(table)
    shell.set_inspector(pane)
    shell.resize(1100, 700)
    shell.show()
    qtbot.waitUntil(lambda: pane.x() >= table.geometry().right())
    shell.resize(560, 700)
    qtbot.waitUntil(lambda: pane.y() >= table.geometry().bottom())
    shell.set_inspector(None)
    assert pane.parent() is None or pane.isHidden()


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_long_words_and_large_text_wrap_and_are_not_cut(qtbot: Any, theme: str) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    register_bundled_fonts()
    app.setStyleSheet(stylesheet_for_theme(theme, "large"))
    try:
        # The pseudo language is a third longer than English, about as long as German.
        with using_catalog(Catalog("pseudo")):
            shell = ToolShell(
                "Release IDs",
                touches=("files", "undo"),
                writing=lambda: False,
                running=lambda: False,
            )
            shell.add_filters(
                CountChips([CountChip(str(n), "Changed since the write") for n in range(5)])
            )
            shell.bar.set_apply("Repair 1,204 files…", "One Apply takes 256.", enabled=True)
            shell.bar.choose_button.show()
            shell.bar.more_button.show()
        qtbot.addWidget(shell)
        shell.set_body(QTableWidget(2, 2))
        shell.resize(984, 620)
        shell.show()
        qtbot.wait(60)
        assert shell.minimumSizeHint().width() <= 984
        whole: list[QLabel | QPushButton] = [
            *shell.steps.labels,
            *shell.header.touches.chips,
            *shell.findChildren(QPushButton),
        ]
        for widget in whole:
            if widget.isVisible():
                assert widget.width() >= widget.minimumSizeHint().width() - 1, widget.text()
                right = widget.mapTo(shell, widget.rect().topRight()).x()
                assert right <= shell.width(), widget.text()
    finally:
        app.setStyleSheet("")


def test_a_press_that_leaves_the_card_chooses_nothing(qtbot: Any) -> None:
    cards = ScopeCards([ScopeChoice("all", "The whole library")])
    qtbot.addWidget(cards)
    cards.resize(300, 80)
    cards.show()
    card = cards.cards["all"]
    outside = QPointF(QRect(card.rect()).right() + 20, 5)
    card.mouseReleaseEvent(
        QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            outside,
            outside,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert cards.value() == ""
