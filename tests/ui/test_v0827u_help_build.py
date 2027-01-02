"""0.8.x (unreleased), part U (U4): Help's full guide opens looking complete.

On 0.8.26 the full Help seemed to stream its content in over time, slowly building out the
content window. The guide is built as it is read (0.8.26): it built six blocks of the part
it opened on, then one piece per event-loop turn near the view, and a long Settings group one
paragraph per turn, the scroll range growing with each piece (59 times opening Settings in
detail > Albums, 5,138 to 58,346 px). Now opening a part builds about two screens from it at
once, what is not built yet keeps a placeholder of about its height, what scrolling brings
near is built in batches before it is seen, each batch keeping the view where it was. A
synthetic database only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.documentation_estimates import (
    LineScale,
    block_lines,
    paragraph_lines,
    text_length,
    text_lines,
)
from beatneat.ui.documentation_model import (
    DocCollapsible,
    DocDiagram,
    DocHeading,
    DocItem,
    DocList,
    DocTable,
    DocText,
)
from beatneat.ui.documentation_rendering import CollapsibleWidget
from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS, DocumentationWorkspace
from beatneat.ui.main_window import MainWindow


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def window(qtbot: Any, session_factory: SessionFactory) -> Any:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1366, 800)
    window.show()
    qtbot.waitExposed(window)
    yield window
    window.close()


def _settled(qtbot: Any, docs: DocumentationWorkspace) -> None:
    qtbot.waitUntil(lambda: not docs._filler.isActive(), timeout=60_000)
    QApplication.processEvents()


def _view(docs: DocumentationWorkspace) -> tuple[int, int]:
    bar = docs.content_scroll.verticalScrollBar()
    return bar.value(), bar.value() + docs.content_scroll.viewport().height()


def _placeholders_in_view(docs: DocumentationWorkspace) -> list[QWidget]:
    top, bottom = _view(docs)
    holders = [holder for _, holder in docs._placeholders()]
    holders.extend(group.placeholder for group in docs._collapsibles.values())
    found = []
    for holder in holders:
        height = holder.height()
        if holder.isVisible() and height > 0:
            y = holder.mapTo(docs._content, QPoint(0, 0)).y()
            if y < bottom and y + height > top:
                found.append(holder)
    return found


# -- the estimates ---------------------------------------------------------------------------


def test_the_estimates_count_what_a_reader_sees() -> None:
    assert text_length("<b>Bold</b> &amp; plain") == len("Bold & plain")
    assert text_lines("x" * 100, 50) == 2.0 and text_lines("", 50) == 1.0
    assert block_lines(DocHeading("A heading"), 80) > 1
    short, long = DocText("a" * 80), DocText("a" * 800)
    assert block_lines(long, 80) > block_lines(short, 80)
    nested = DocList((DocItem("one", (DocItem("two"),)), DocItem("three")))
    assert block_lines(nested, 80) > block_lines(DocList((DocItem("one"),)), 80)
    table = DocTable(("A", "B"), (("x" * 200, "y"), ("z", "w")))
    assert block_lines(table, 80) > block_lines(DocTable(("A", "B"), (("x", "y"),)), 80)
    assert block_lines(DocDiagram("x.svg", "t", "d"), 80) > 10
    # A closed Show/Hide group is its button, whatever it holds.
    group = DocCollapsible("Group", tuple(DocText("p" * 900) for _ in range(40)))
    assert block_lines(group, 80) == block_lines(DocCollapsible("Group", ()), 80)
    assert paragraph_lines("x" * 160, 80) > text_lines("x" * 160, 80)


def test_the_line_scale_learns_from_what_is_built_within_bounds() -> None:
    scale = LineScale(16.0)
    assert scale.per_line == 16.0 and scale.to_pixels(10) == 160
    scale.observe(10, 200)
    assert scale.per_line == 20.0
    scale.observe(1, 100_000)  # one odd part cannot swing every placeholder
    assert scale.per_line == 64.0
    scale.reset()
    assert scale.per_line == 16.0


# -- opening the guide -----------------------------------------------------------------------


@pytest.mark.parametrize("section", ["overview", "business-logic", "settings-details/albums"])
def test_the_guide_opens_complete_with_its_whole_height(
    qtbot: Any, window: MainWindow, section: str
) -> None:
    docs = window.documentation_workspace
    window.show_documentation(section)
    group = docs._collapsibles.get(section)
    # Settle the opening layout without dispatching either of the guide's filler timers.
    # Opening a settings group posts its layout request after the guide is fitted.
    if group is not None:
        for widget in (group.body, group):
            QCoreApplication.sendPostedEvents(widget, QEvent.Type.LayoutRequest)
            layout = widget.layout()
            assert layout is not None
            layout.activate()
    docs._settle_layout()
    docs._scroll_to_top_of(docs._section_widgets[section])
    # What the view shows is built at the first paint.
    assert _placeholders_in_view(docs) == []
    shown = docs._topmost_shown()
    assert shown is not None
    bar = docs.content_scroll.verticalScrollBar()
    # The guide can recalibrate distant sections' placeholders while filling around an opened
    # group. Measure that group's own height for a settings deep link.
    first_extent = bar.maximum() if group is None else group.height()
    assert first_extent > 0
    if group is None:
        _settled(qtbot, docs)
    else:
        _group_settled(qtbot, docs, group)
    assert _placeholders_in_view(docs) == []
    # The opened content is close to its settled size at the first paint.
    settled_extent = bar.maximum() if group is None else group.height()
    assert abs(settled_extent - first_extent) <= 0.05 * first_extent
    if group is None:
        docs.build_all()
        _settled(qtbot, docs)
        final = bar.maximum()
        assert 0.6 * final < first_extent < 1.6 * final, (first_extent, final)


def test_each_missing_piece_keeps_a_placeholder_in_its_place(window: MainWindow) -> None:
    docs = window.documentation_workspace
    window.show_documentation("plex")
    index = next(
        position
        for position, section in enumerate(DOCUMENTATION_SECTIONS)
        if section.section_id == "plex"
    )
    build = docs._sections[index]
    assert build.panel is not None and build.placeholder is None
    missing = [position for position, widget in enumerate(build.blocks) if widget is None]
    assert missing
    for position in missing:
        holder = build.holders[position]
        assert holder is not None and holder.objectName() == "documentationPlaceholder"
        assert holder.parentWidget() is build.panel.findChild(QWidget, "documentationBody")
        assert holder.height() > 0
    # A section not built yet: one placeholder in the column, as tall as all of it.
    later = docs._sections[index + 1]
    if later.panel is None:
        assert later.placeholder is not None and later.placeholder.height() > 100
    docs.build_all()
    assert docs.is_built()
    assert not [holder for _piece, holder in docs._placeholders()]
    assert not [
        holder
        for holder in docs._content.findChildren(QWidget, "documentationPlaceholder")
        if holder.isVisible()
    ]


def test_scrolling_builds_what_comes_near_and_keeps_the_view(
    qtbot: Any, window: MainWindow
) -> None:
    docs = window.documentation_workspace
    window.show_documentation("business-logic")
    _settled(qtbot, docs)
    bar = docs.content_scroll.verticalScrollBar()
    # Up into the sections not built yet: they are built before they are seen, and the
    # piece at the top of the view stays where it is while pieces are placed above it.
    for _turn in range(6):
        bar.setValue(max(0, bar.value() - docs.content_scroll.viewport().height()))
        QApplication.processEvents()
        shown = docs._topmost_shown()
        assert shown is not None
        before = shown[1].mapTo(docs._content, QPoint(0, 0)).y() - bar.value()
        _settled(qtbot, docs)
        after = shown[1].mapTo(docs._content, QPoint(0, 0)).y() - bar.value()
        assert abs(after - before) <= 2
        assert _placeholders_in_view(docs) == []
    assert not docs.is_built()  # the rest waits until it is read


def test_a_late_layout_above_the_view_keeps_the_part_being_read(
    qtbot: Any, window: MainWindow
) -> None:
    """0.8.61: Qt lays out what lies inside a block on a later event-loop turn, which under load
    came after the guide's last batch (Linux CI): a section above the view ended 78 px shorter
    and the part being read slid up the screen until a later batch put it back. The piece the
    guide keeps is now put back as the layout moves it, before the next paint."""

    docs = window.documentation_workspace
    window.show_documentation("business-logic")
    _settled(qtbot, docs)
    index = next(
        position
        for position, section in enumerate(DOCUMENTATION_SECTIONS)
        if section.section_id == "business-logic"
    )
    build = docs._sections[index]
    # A block of the part with the block before it built, a little below the view's top, and
    # the last block of the part before it built.
    position = next(
        position
        for position in range(2, len(build.blocks))
        if build.blocks[position] is not None and build.blocks[position - 1] is not None
    )
    kept = build.blocks[position]
    assert kept is not None
    bar = docs.content_scroll.verticalScrollBar()
    bar.setValue(kept.mapTo(docs._content, QPoint(0, 0)).y() - 10)
    _settled(qtbot, docs)
    earlier = docs._sections[index - 1]
    docs._build_piece(index - 1, len(earlier.blocks) - 1)
    _settled(qtbot, docs)
    shown = docs._topmost_shown()
    assert shown is not None and shown[1] is kept

    def offset() -> int:
        return kept.mapTo(docs._content, QPoint(0, 0)).y() - bar.value()

    before = offset()
    # One in the part before (its frame moves) and the one just above (its frame is resized).
    for block in (earlier.blocks[-1], build.blocks[position - 1]):
        assert block is not None
        for change in (-78, 78):
            block.setFixedHeight(block.height() + change)
            # Only the layouts, up to the column's: no batch runs in between.
            for _turn in range(8):
                QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            assert abs(offset() - before) <= 2, (block.objectName(), change)
    # Once the reader scrolls, the view is theirs: nothing is put back.
    bar.setValue(bar.value() + 40)
    block = build.blocks[position - 1]
    assert block is not None
    block.setFixedHeight(block.height() + 50)
    for _turn in range(8):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
    assert offset() == before - 40 + 50


def test_a_long_group_opens_with_two_screens_and_a_placeholder_for_the_rest(
    qtbot: Any, window: MainWindow
) -> None:
    docs = window.documentation_workspace
    window.show_documentation("settings-details/albums")
    group = docs._collapsibles["settings-details/albums"]
    assert isinstance(group, CollapsibleWidget)
    assert group.expanded and 0 < group._next < len(group._block.blocks)
    assert group.placeholder.isVisible() and group.placeholder.height() > 2_000
    # 0.8.35 (part QA): settled means the group's own batches too. The group builds on its own
    # timer until its placeholder is out of reach; on a loaded machine its first build is a
    # screen (``FIRST_SECONDS``) and the batches after it ran past the guide's settling.
    _group_settled(qtbot, docs, group)
    built = group._next
    assert not group._rest_needed()  # its placeholder is beyond reach of the view
    qtbot.wait(300)
    # Out of reach of the view, the rest waits (it built one paragraph per turn on 0.8.26).
    assert group._next == built
    # Scrolling to its end builds what comes near.
    bar = docs.content_scroll.verticalScrollBar()
    end = group.placeholder.mapTo(docs._content, QPoint(0, 0)).y()
    bar.setValue(min(bar.maximum(), end))
    assert group._rest_needed() and group._filler.isActive()
    qtbot.waitUntil(lambda: group._next > built, timeout=30_000)
    group.build_rest()
    assert group.built and group.placeholder.isHidden()


def _group_settled(qtbot: Any, docs: DocumentationWorkspace, group: CollapsibleWidget) -> None:
    """The guide's batches and the group's own ones done (each starts the other's timer)."""

    def idle() -> bool:
        return not docs._filler.isActive() and not group._filler.isActive()

    qtbot.waitUntil(idle, timeout=60_000)
    QApplication.processEvents()
    qtbot.waitUntil(idle, timeout=60_000)


def test_the_guide_asks_once_how_wide_its_lines_are(
    qtbot: Any, window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.13: the guide's first opening sized a placeholder for each section not built yet, and
    asked Qt for the column's width and the font again for each of their blocks: a tenth of a
    second beside busy workers, before the first page was to be seen."""

    docs = window.documentation_workspace
    assert not docs._started
    asked = 0
    measured = DocumentationWorkspace._column_width

    def counted(self: DocumentationWorkspace) -> int:
        nonlocal asked
        asked += 1
        return measured(self)

    monkeypatch.setattr(DocumentationWorkspace, "_column_width", counted)
    docs._start()
    blocks = sum(len(build.pieces) for build in docs._sections)
    assert blocks > 500 and asked < 10, (asked, blocks)
    heights = {piece: holder.height() for piece, holder in docs._placeholders()}
    docs._lines = {}  # each piece asks for itself again, and finds the same height
    assert heights == {piece: docs._placeholder_height(piece) for piece in heights}
