"""0.9.9: a tool page fits the smallest window (1080 x 680) with Large text and long words, and
the narrower room that 200% scaling leaves. Its filters and options wrap instead of making the
page wider than its window. Everything is synthetic."""

from __future__ import annotations

import copy
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)
from tests.ui.test_v0827u_activity_chips import register_bundled_fonts
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.tool_pages import audit, open_page

from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import Catalog, using_catalog
from beatneat.ui.table_fit import fitter_for
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_adapters_audio_repairs import AudioRepairTool
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY
from beatneat.ui.tool_chips import FilterRow, OptionRow
from beatneat.ui.tool_model import ToolAction, ToolFilter, ToolOption
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tools_wiring import _SCOPED_AUDIO_TOOLS

# The room a tool page has in the smallest window (1080 x 680) beside the navigation, and in the
# half of a 1920 x 1080 screen that 200% scaling leaves (960 x 540).
SMALLEST = (860, 600)
SCALED = (740, 460)


class _WordyTool(_LabelTool):
    key = "example_wordy"
    actions = (ToolAction("journal", "Show the journal", "Reads.", reads_only=True),)
    free_choice = "Type another value…"
    filters = (
        ToolFilter(
            "folder", "Look in this folder", browse="folder", placeholder="Every file it wrote"
        ),
        ToolFilter(
            "kind",
            "Kind of credit",
            kind="choice",
            choices=(("Composers and lyricists", "a"), ("Conductors and orchestras", "b")),
        ),
        ToolFilter(
            "source",
            "Where the name comes from",
            kind="choice",
            choices=(("The database and the file", "a"), ("Only what the file says", "b")),
        ),
        *_LabelTool.filters,
    )
    options = (
        ToolOption("ids", "Also remove the IDs of files nothing explains", "Example."),
        ToolOption(
            "changed", "Include files that were changed since they were written", "Example."
        ),
        ToolOption("again", "Read files again although nothing changed", "Example."),
    )


@pytest.fixture
def large_text(qtbot: Any) -> Iterator[None]:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    register_bundled_fonts()
    app.setStyleSheet(stylesheet_for_theme("midnight", "large"))
    yield
    app.setStyleSheet("")


def _cut(root: QWidget, inside: QWidget) -> list[str]:
    """The visible controls that end outside ``inside`` or are squeezed under their words."""

    found = []
    for widget in root.findChildren(QWidget):
        if not widget.isVisible() or not isinstance(
            widget, (QPushButton, QLabel, QCheckBox, QComboBox, QLineEdit)
        ):
            continue
        area = QRect(widget.mapTo(inside, QPoint(0, 0)), widget.size())
        name = f"{widget.objectName()} {getattr(widget, 'text', lambda: '')()}"
        if area.right() > inside.width():
            found.append(f"cut: {name}")
        elif isinstance(widget, (QPushButton, QCheckBox)) and (
            widget.width() < widget.minimumSizeHint().width() - 1
        ):
            found.append(f"squeezed: {name}")
    return found


@pytest.mark.parametrize("language", ["en", "pseudo"])
@pytest.mark.parametrize("room", [SMALLEST, SCALED])
def test_a_tool_with_many_filters_fits_with_large_text(
    qtbot: Any, large_text: None, room: tuple[int, int], language: str
) -> None:
    # The pseudo language is a third longer than English, about as long as German. A tool's own
    # words are made longer the same way.
    with using_catalog(Catalog(language)):
        tool = _WordyTool()
        if language == "pseudo":
            tool.options = tuple(
                ToolOption(spec.key, spec.label + " und vorher noch einmal", spec.tooltip)
                for spec in tool.options
            )
        page, _specs = open_page(qtbot, _Service(40), tool)
        page.resize(*room)
        audit(qtbot, page, 41)
        qtbot.wait(60)
        shell = page._view.shell  # type: ignore[union-attr]
        content = shell.page_scroll.widget()
        assert page.width() == room[0]
        assert content.minimumSizeHint().width() <= shell.page_scroll.viewport().width()
        assert _cut(shell, shell) == []
        # Nothing lies on top of something else in the rows that wrapped.
        rows = [page._view.scope_row, page._view.options_row]  # type: ignore[union-attr]
        for row in rows:
            areas = [
                child.geometry() for child in row.findChildren(QWidget) if child.parent() is row
            ]
            assert len(areas) >= 3
            for index, area in enumerate(areas):
                assert row.rect().contains(area)
                assert not any(area.intersects(other) for other in areas[index + 1 :])


@pytest.mark.parametrize("room", [SMALLEST, SCALED])
def test_every_tool_fits_with_large_text_on_the_new_page(
    qtbot: Any, large_text: None, room: tuple[int, int]
) -> None:
    """Missing albums' filters needed 949 of 798 pixels: no tool may push its page wider."""

    repairs = {
        key: AudioRepairTool(
            key,
            TOOLS_BY_KEY[key].name,
            (Path("C:/Synthetic/track.flac"),),
            1,
            service_factory=lambda: object(),  # type: ignore[arg-type,return-value]
            blocker=lambda: None,
        )
        for key in _SCOPED_AUDIO_TOOLS
        if key in TOOLS_BY_KEY and key != "integrity"
    }
    wide = []
    for key, adapter in sorted({**ADAPTERS, **repairs}.items()):
        tool = copy.copy(adapter)
        tool.page_style = "scope"  # type: ignore[attr-defined]
        page = ToolRunPage(lambda: object(), confirm=lambda *_args: False)
        qtbot.addWidget(page)
        page.resize(*room)
        page.show()
        page.open_tool(tool, last_audit=None)
        qtbot.wait(10)
        scroll = page._view.shell.page_scroll  # type: ignore[union-attr]
        needed = scroll.widget().minimumSizeHint().width()
        if needed > scroll.viewport().width():
            wide.append(f"{key}: {needed} of {scroll.viewport().width()}")
        page.shutdown()
        page.hide()
    assert wide == []


class _FiveColumns(_LabelTool):
    """Synthetic: a name, three facts and what changes."""

    key = "example_columns"
    columns = ("File", "Album", "Year", "Source", "What changes")


class _OlderColumns(_FiveColumns):
    key = "example_older_columns"
    page_style = ""


class _OwnWidths(_FiveColumns):
    """Synthetic: it says how wide its columns usually are; the last keeps the page's width."""

    key = "example_own_widths"
    column_widths = (300, 200, 60, 60)


@pytest.mark.parametrize("remembers", [True, False], ids=["as in the app", "without a layout"])
@pytest.mark.parametrize(
    ("tool", "shares"),
    [
        (_FiveColumns, (2, 1, 1, 1, 2)),
        (_OlderColumns, (2, 2, 1, 1, 1)),
        (_OwnWidths, (300, 200, 60, 60, 220)),
    ],
)
def test_the_names_and_the_change_get_the_most_room(
    qtbot: Any, tmp_path: Path, tool: Any, shares: tuple[int, ...], remembers: bool
) -> None:
    """In the app a table remembers its layout, and there every other column weighed 110 against
    the 2 of the name and the change: both were six letters wide."""

    factory = (
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
        if remembers
        else None
    )
    page, _specs = open_page(qtbot, _Service(6), tool(), session_factory=factory)
    page.resize(1040, 700)
    audit(qtbot, page, 7)
    header = page.table.horizontalHeader()
    fitter = fitter_for(page.table)
    assert fitter is not None

    def widths() -> list[int]:
        return [header.sectionSize(column) for column in range(1, 6)]

    fitter.apply()
    room = sum(widths())
    assert abs(room + header.sectionSize(0) - page.table.viewport().width()) <= 2
    expected = [share * room / sum(shares) for share in shares]
    # A narrow column keeps its six letters; that costs the others a little.
    found = zip(widths(), expected, strict=True)
    assert all(abs(width - share) <= 0.06 * room for width, share in found), widths()
    names = page.table.horizontalHeaderItem(1), page.table.horizontalHeaderItem(5)
    assert [item.text() for item in names if item is not None] == ["File", "What changes"]


def test_the_rows_use_the_width_and_wrap_when_it_ends(qtbot: Any) -> None:
    row = FilterRow(browse=True)
    qtbot.addWidget(row)
    row.build(_WordyTool.filters[:3], str)
    row.resize(1400, 40)
    row.show()
    folder, kind = row.widgets["folder"], row.widgets["kind"]
    button = row.findChild(QPushButton, "toolRunBrowse_folder")
    assert button is not None
    # On one line the text field takes the room that is left; a choice keeps its own width.
    assert row.heightForWidth(1400) == row.heightForWidth(1500)
    qtbot.waitUntil(lambda: folder.width() > folder.sizeHint().width() + 100)
    assert kind.width() <= kind.sizeHint().width() + 1
    assert row.heightForWidth(500) > row.heightForWidth(1400)
    # A field stays with its name and its button.
    row.resize(500, row.heightForWidth(500))
    label = row.findChild(QLabel, "toolRunFilterLabel_folder")
    assert label is not None
    tops = {widget.mapTo(row, widget.rect().center()).y() for widget in (label, folder, button)}
    assert max(tops) - min(tops) <= 2
    options = OptionRow()
    qtbot.addWidget(options)
    options.build(_WordyTool.options, str)
    assert options.heightForWidth(420) > options.heightForWidth(1600)


def test_a_tool_page_fits_at_200_percent_scaling(tmp_path: Path) -> None:
    """The scale factor is read when Qt starts, so this runs in a process of its own."""

    script = tmp_path / "scaled.py"
    script.write_text(
        "import sys, pytest\n"
        "sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider', '-W', 'ignore', sys.argv[1],\n"
        "    '-k', 'test_a_tool_with_many_filters_fits_with_large_text']))\n",
        encoding="utf-8",
    )
    if os.environ.get("QT_SCALE_FACTOR"):
        pytest.skip("this is the scaled process")
    done = subprocess.run(
        [sys.executable, str(script), __file__],
        cwd=Path(__file__).parents[2],
        env={**os.environ, "QT_SCALE_FACTOR": "2", "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-3000:]
    assert "4 passed" in done.stdout
