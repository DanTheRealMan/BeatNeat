"""0.8.37 part RD2: the design conformance items 0.8.36 left (V-13 here; V-04 in
test_v08xu_table_fit.py, V-10 in the spacing check below).

* **V-13** The journal's times are the Windows short date and short time in local time, like
  Activity's, sorted by the moment (a localized date does not sort as text), the exact moment in
  the tool tip; the journal, Review's decisions, Activity's Undo and the recovery banner use real
  plurals instead of "(s)".
* **V-10** The modules 0.8.36 left to the parallel parts keep their margins and gaps on the 4 px
  grid (a border-compensating 3, 7 or 11 aside).
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QDate, QLocale, Qt, QTime
from PySide6.QtGui import QStandardItemModel

from beatneat.ui.history_controller import _resolution_text
from beatneat.ui.journal_time import JournalTimeItem, journal_time_text

_UI = Path(__file__).resolve().parents[2] / "src" / "beatneat" / "ui"


def test_a_journal_time_is_the_users_short_date_and_time_in_local_time(qtbot: Any) -> None:
    moment = datetime(2026, 11, 21, 15, 39, 12, tzinfo=UTC)
    local = moment.astimezone()
    locale = QLocale.system()
    expected = (
        locale.toString(QDate(local.year, local.month, local.day), QLocale.FormatType.ShortFormat)
        + " "
        + locale.toString(
            QTime(local.hour, local.minute, local.second), QLocale.FormatType.ShortFormat
        )
    )
    assert journal_time_text(moment) == expected
    # A naive value is UTC, as SQLite returns it.
    assert journal_time_text(moment.replace(tzinfo=None)) == expected
    item = JournalTimeItem(moment)
    assert item.text() == expected
    assert item.data(Qt.ItemDataRole.ToolTipRole) == local.strftime("%Y-%m-%d %H:%M:%S")


def test_journal_times_sort_by_the_moment_not_by_their_text(qtbot: Any) -> None:
    model = QStandardItemModel(0, 1)
    moments = [
        datetime(2026, 11, 3, 12, 0, tzinfo=UTC),
        datetime(2026, 11, 21, 12, 0, tzinfo=UTC),
        datetime(2025, 12, 31, 23, 0, tzinfo=UTC),
        datetime(2026, 1, 9, 8, 0, tzinfo=UTC),
    ]
    for moment in moments:
        model.appendRow([JournalTimeItem(moment)])
    model.sort(0, Qt.SortOrder.AscendingOrder)
    ordered = [model.item(row, 0).moment for row in range(model.rowCount())]  # type: ignore[union-attr]
    assert ordered == sorted(moments)
    model.sort(0, Qt.SortOrder.DescendingOrder)
    ordered = [model.item(row, 0).moment for row in range(model.rowCount())]  # type: ignore[union-attr]
    assert ordered == sorted(moments, reverse=True)


@pytest.mark.parametrize(
    ("kind", "count", "text"),
    [
        ("not_promoted", 1, "1 interrupted Apply recorded as not promoted"),
        ("not_promoted", 3, "3 interrupted Applies recorded as not promoted"),
        ("settled_partial", 1, "1 batch settled"),
        ("settled_partial", 2, "2 batches settled"),
        ("rolled_forward", 1_200, "1,200 committed writes recorded"),
        ("something_new", 2, "2 something_new"),
    ],
)
def test_reconcile_names_each_resolution_with_a_real_plural(
    kind: str, count: int, text: str
) -> None:
    assert _resolution_text(kind, count) == text


def test_retired_duplicate_page_is_not_shipped_with_maintenance_actions() -> None:
    from beatneat.ui import tool_adapters_duplicates, tool_catalog

    assert "duplicate_copies" not in tool_catalog.ADAPTERS
    assert not hasattr(tool_adapters_duplicates, "DuplicateCopiesTool")
    assert callable(tool_adapters_duplicates.broken_albums_outcome)
    assert callable(tool_adapters_duplicates.playlist_repair_preview)


def test_no_journal_or_decision_text_says_s_in_brackets() -> None:
    for name in (
        "history_controller.py",
        "reviewer_decisions.py",
        "activity_wiring.py",
        "window_banners.py",
        "credit_details.py",
        "plex_details.py",
        "tool_adapters_duplicates.py",
        "album_duplicates_tool.py",
        "plex_artists_tool.py",
    ):
        tree = ast.parse((_UI / name).read_text(encoding="utf-8"))
        texts = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ]
        assert not [text for text in texts if "(s)" in text or "(es)" in text], name


V10_MODULES = (
    "review_fields_controller.py",
    "review_hover_card.py",
    "review_page.py",
    "review_progress.py",
    "review_why_panel.py",
    "review_workspace.py",
    "library_workspace.py",
    "activity_workspace.py",
    "documentation_rendering.py",
    "history_workspace.py",
)


@pytest.mark.parametrize("name", V10_MODULES)
def test_margins_and_gaps_sit_on_the_4px_grid(name: str) -> None:
    """V-10: every literal margin and gap is a multiple of 4, or a grid step minus a 1 px border
    (3, 7, 11), or a 1 px hairline beside a border."""

    tree = ast.parse((_UI / name).read_text(encoding="utf-8"))
    off_grid = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"setContentsMargins", "setSpacing"}
        ):
            continue
        for argument in node.args:
            values = [argument]
            if isinstance(argument, ast.IfExp):
                values = [argument.body, argument.orelse]
            for value in values:
                if isinstance(value, ast.Constant) and isinstance(value.value, int):
                    number = value.value
                    if number % 4 and number not in {1, 3, 7, 11}:
                        off_grid.append((node.lineno, number))
    assert off_grid == [], name
