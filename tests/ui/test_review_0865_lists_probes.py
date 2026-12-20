"""Review probes for the 0.8.65 lists part (branch codex/v08x-0865-lists at 501ae1e2a).

Each test states what the part must guarantee and fails on that head. Synthetic data only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QTableWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.ui.page_controls import PageControls
from beatneat.ui.table_widgets import PersistentTableBehavior, remember_table_layout

_WAIT = 30_000


def _factory(tmp_path: Path) -> Any:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _store(factory: Any, list_id: str, value: str) -> None:
    with factory.begin() as session:
        session.merge(
            AppSettingModel(key=f"ui-list:{list_id}", value=value, updated_at=datetime.now(UTC))
        )


# -- The pager under the application's own stylesheet ---------------------------------------------


@pytest.mark.parametrize("text_size", ("small", "medium", "large"))
def test_rows_per_page_picker_is_not_clipped_under_the_app_stylesheet(
    qtbot: Any, text_size: str
) -> None:
    """The pager fixes its picker at 24 px, but the app's stylesheet gives every combo box a
    24 px minimum content height plus padding and border (36 px). The picker then hangs out of
    the pager's row: its lower edge and border are cut off on every paged list."""

    from beatneat.ui.theme import stylesheet_for_theme

    app = QApplication.instance()
    assert isinstance(app, QApplication)
    before = app.styleSheet()
    app.setStyleSheet(stylesheet_for_theme("light", text_size))
    try:
        host = QWidget()
        qtbot.addWidget(host)
        layout = QVBoxLayout(host)
        layout.addWidget(QTableWidget(3, 3), 1)
        pager = PageControls()
        pager.set_state(2, 250, 12_345)
        layout.addWidget(pager)
        host.resize(620, 220)
        host.show()
        qtbot.waitExposed(host)
        picker = pager.findChild(QComboBox)
        assert picker.geometry().bottom() <= pager.rect().bottom(), (
            f"picker {picker.geometry().getRect()} leaves the pager {pager.rect().getRect()}"
        )
    finally:
        app.setStyleSheet(before)


# -- Saved layouts that must never stop a list from opening ---------------------------------------


def test_a_long_column_title_does_not_stop_a_remembered_table_from_opening(
    qtbot: Any, tmp_path: Path
) -> None:
    """Column IDs default to the header titles. Charts, the genre tables and saved-view previews
    take titles from library data (a genre, a custom tag). A title over 160 characters makes
    ``ListLayoutRepository.load`` raise, and the binding lets it escape into the view."""

    table = QTableWidget(0, 2)
    qtbot.addWidget(table)
    table.setHorizontalHeaderLabels(["Genre", "Experimental " * 14])
    assert remember_table_layout(table, _factory(tmp_path), "probe-long-title") is not None


def test_more_than_400_columns_do_not_stop_a_remembered_table_from_opening(
    qtbot: Any, tmp_path: Path
) -> None:
    """The Genre explorer's tables have one column per period; the store refuses over 400."""

    table = QTableWidget(0, 401)
    qtbot.addWidget(table)
    table.setHorizontalHeaderLabels(
        [f"{1990 + index // 12}-{index % 12 + 1:02d}" for index in range(401)]
    )
    assert remember_table_layout(table, _factory(tmp_path), "probe-many-columns") is not None


def test_deeply_nested_damage_in_one_record_does_not_stop_its_list_from_opening(
    qtbot: Any, tmp_path: Path
) -> None:
    """Damaged text is read as "no layout"; a deeply nested value raises RecursionError, which is
    not a ValueError, so it escapes ``load`` and the table's constructor."""

    factory = _factory(tmp_path)
    _store(factory, "probe-damaged", "[" * 100_000)
    table = QTableWidget(0, 2)
    qtbot.addWidget(table)
    table.setHorizontalHeaderLabels(["Title", "Artist"])
    behavior = PersistentTableBehavior(
        table,
        factory,
        table_id="probe-damaged",
        default_widths=(140, 150),
        default_sort_column=-1,
        remember_order=True,
    )
    assert behavior is not None


# -- Tools: a sort now covers one page of the loaded results --------------------------------------


def _artist_service(count: int) -> Any:
    class Service:
        def audit_artist_names(self, **kwargs: Any) -> dict[str, Any]:
            rows = [
                {
                    "identity_id": f"k:{index}",
                    "name": f"Act {index:03}",
                    "canonical": f"Act {index:03}",
                    "classes": ["auto"],
                    "status": "ok",
                    "spellings": [{"value": f"Act {index:03}"}],
                    "files_to_change": 1,
                }
                for index in range(count)
            ]
            return {
                "items": rows,
                "summary": {"reportable_identities": count},
                "total": count,
                "next_offset": None,
            }

    return Service


def test_tools_sort_orders_every_loaded_result_not_one_page(qtbot: Any, tmp_path: Path) -> None:
    """Released 0.8.64 listed every loaded result in one table, so a click on a column title
    sorted all of them. The part shows 250 at a time and sorts inside the page: the first row
    after a descending sort is no longer the last name of the list, and nothing says so."""

    from beatneat.ui.tool_catalog import ArtistNamesTool
    from beatneat.ui.tool_run import ToolRunPage

    page = ToolRunPage(_artist_service(60), session_factory=_factory(tmp_path))
    qtbot.addWidget(page)
    page.resize(1200, 800)
    page.show()
    page.open_tool(ArtistNamesTool(), last_audit=None)
    page.audit_button.click()
    qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 60, timeout=_WAIT)
    picker = page.results_pager.findChild(QComboBox)
    picker.setCurrentIndex(picker.findData(25))
    page.table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
    assert page.table.item(0, 1).text() == "Act 059"
    page.close()


def test_tools_last_page_explains_a_capped_result(qtbot: Any, tmp_path: Path) -> None:
    """Folder artwork reports ``more_available`` with no ``next_offset`` once its 5,000-folder
    input is used up (ui/tool_adapters_folder_art.py:293-294). Last then stays disabled for
    good, yet its tooltip promises it "once all results are counted". A disabled control must
    say why, and this reason can never come true."""

    from beatneat.ui.tool_catalog import ArtistNamesTool
    from beatneat.ui.tool_run import AuditOutcome, ToolRow, ToolRunPage

    class Capped(ArtistNamesTool):
        def audit(self, *_args: Any, **_kwargs: Any) -> AuditOutcome:
            rows = tuple(
                ToolRow(f"k:{index}", (f"Act {index:03}", "", "1"), "why") for index in range(60)
            )
            return AuditOutcome(rows, "60 listed", "read", 60, more_available=True)

    page = ToolRunPage(object, session_factory=_factory(tmp_path))
    qtbot.addWidget(page)
    page.show()
    page.open_tool(Capped(), last_audit=None)
    page.audit_button.click()
    qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 60, timeout=_WAIT)
    picker = page.results_pager.findChild(QComboBox)
    picker.setCurrentIndex(picker.findData(25))
    last = page.results_pager.findChild(QToolButton, "pageControlsLast")
    assert not page.load_more_button.isVisible()  # nothing more can be read
    assert last.isEnabled() or "once all results are counted" not in last.toolTip()
    page.close()


# -- The public limit ---------------------------------------------------------------------------


def test_exclusions_list_describes_the_limit_it_enforces(tmp_path: Path) -> None:
    """The limit became 250 in the validation and the guide, but the operation's own description
    (what MCP and the generated reference show) still says 1 to 200."""

    from beatneat.automation import service as automation_service
    from beatneat.automation.duplicate_copy_operations import EXCLUSION_PAGE_LIMIT
    from beatneat.config import AppPaths

    paths = AppPaths(
        tmp_path, tmp_path / "cache", tmp_path / "logs", tmp_path / "inventory.sqlite3"
    )
    engine = create_database(paths.database_path)
    service = automation_service.AutomationService(
        paths=paths, engine=engine, session_factory=create_session_factory(engine)
    )
    assert service.duplicate_exclusions(limit=250)["exclusions"] == []
    with pytest.raises(ValueError, match="1 to 250"):
        service.duplicate_exclusions(limit=251)

    capability = next(
        item
        for item in automation_service._CAPABILITIES
        if item.name == "library.duplicates.exclusions.list"
    )
    assert f"1 to {EXCLUSION_PAGE_LIMIT}" in capability.summary
    reference = Path("docs/automation/reference/duplicate-operations.md").read_text("utf-8")
    assert "1 to 200, default 50" not in reference


# -- Result tables stop fitting their content after the first fill --------------------------------


def test_chart_table_shows_whole_numbers_after_its_data_grows(qtbot: Any, tmp_path: Path) -> None:
    """Released 0.8.64 fitted the columns to their content on every refresh. With a remembered
    layout the fit runs once per schema (ui/charts.py:1491-1498), so a later result with wider
    values is cut off although the person never resized the column. The same pattern is in
    home_health.py:630, genres_time_section.py:606, genre_relations/panels.py:279,
    plugin_manager.py:533 and accuracy_report_panel.py:239."""

    from beatneat.application.library_analytics import MetricResult, MetricRow, MetricSeries
    from beatneat.ui.charts import ChartTable

    factory = _factory(tmp_path)

    class Window(QWidget):
        _session_factory = factory

    def data(values: tuple[int, int]) -> MetricResult:
        return MetricResult(
            metric="counts",
            title="Audio files",
            form="bar",
            unit="tracks",
            source="inventory",
            filtered=False,
            series=(MetricSeries("total", "Tracks"),),
            rows=(
                MetricRow("first", "First", (values[0],)),
                MetricRow("second", "Second", (values[1],)),
            ),
        )

    window = Window()
    qtbot.addWidget(window)
    window.resize(900, 400)
    window.show()
    table = ChartTable(window)
    table.show()
    table.set_result(data((2, 8)))
    table.set_result(data((123_456_789_012, 987_654_321_098)))
    assert table.columnWidth(1) >= table.sizeHintForColumn(1), (
        f"the value column is {table.columnWidth(1)} px wide; its values need "
        f"{table.sizeHintForColumn(1)} px"
    )


# -- Tag Editor: one stored layout for four different column sets ---------------------------------


def test_tag_editor_keeps_the_changes_layout_after_another_list_is_adjusted(
    qtbot: Any, tmp_path: Path
) -> None:
    """The preview shows Changes, Left out and Unchanged in one table under one list ID. Each has
    its own columns, so adjusting one replaces the other's stored record: the Changes layout the
    person set is gone the next time Changes is shown."""

    from beatneat.ui.tag_editor_dialog import TagEditorDialog

    factory = _factory(tmp_path)
    tracks = tuple((i, tmp_path / f"Song {i:03}.flac") for i in range(6))
    dialog = TagEditorDialog(tracks, lambda: None, session_factory=factory)  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._batch = {
        "items": [
            {
                "path": str(path),
                "changes": [{"field": "title", "before": ["Old"], "after": ["New"]}],
            }
            for _, path in tracks[:3]
        ],
        "unchanged": [{"path": str(path)} for _, path in tracks[3:]],
    }
    dialog.preview_box.show()
    dialog._load_page(0)
    assert dialog.page_rows.headers == ("Track", "Field", "Before", "After")
    dialog.page_table.setColumnWidth(2, 311)
    dialog.page_table.horizontalHeader().moveSection(3, 0)

    dialog.page_kind.setCurrentIndex(dialog.page_kind.findData("unchanged"))
    assert dialog.page_rows.headers == ("Track", "Path")
    dialog.page_table.setColumnWidth(0, 222)

    dialog.page_kind.setCurrentIndex(dialog.page_kind.findData("changes"))
    assert dialog.page_rows.headers == ("Track", "Field", "Before", "After")
    header = dialog.page_table.horizontalHeader()
    assert (dialog.page_table.columnWidth(2), header.logicalIndex(0)) == (311, 3)
    dialog.close()


# -- Fixed result dialogs lost their fit to content -----------------------------------------------


def test_unreadable_files_columns_still_fit_what_they_list(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """Released 0.8.64 fitted the columns to the rows after every read. The part binds the
    layout while the table is still empty and then skips that fit for good
    (ui/unreadable_files_dialog.py:133, 249), so every column opens at Qt's 100 px default and
    the file column is cut off. Decode verification (decode_verify_dialog.py:689, 830) and the
    confidence refit (refit_dialog.py:258, 358) have the same change."""

    from tests.ui.test_v08xy_unreadable_ui import ITEMS, _Service, _window

    from beatneat.ui.unreadable_files_dialog import UnreadableFilesDialog

    window = _window(qtbot, tmp_path)
    service = _Service(ITEMS)
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    dialog = UnreadableFilesDialog(window)
    qtbot.addWidget(dialog)
    dialog.resize(1200, 500)
    dialog.show()
    dialog.refresh()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 2, timeout=5_000)
    try:
        assert dialog.table.columnWidth(0) >= dialog.table.sizeHintForColumn(0), (
            f"the first column is {dialog.table.columnWidth(0)} px wide; its text needs "
            f"{dialog.table.sizeHintForColumn(0)} px"
        )
    finally:
        dialog.shutdown()
        window.close()


# -- A window that cannot write yet --------------------------------------------------------------


def test_layout_survives_reopening_while_the_database_stays_read_only(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """Reopen through a separate factory while all database writes are refused."""

    from beatneat.db.ui_state_repository import ListLayoutRepository
    from beatneat.ui import table_widgets

    real = _factory(tmp_path)

    class Factory:
        def __call__(self) -> Any:
            return real()

        def begin(self) -> Any:
            raise PermissionError("another process holds the database writer lease")

    monkeypatch.setattr(table_widgets, "gui_tracked", lambda: True)

    def bind(factory: Factory) -> tuple[QTableWidget, PersistentTableBehavior]:
        table = QTableWidget(0, 3)
        qtbot.addWidget(table)
        table.setHorizontalHeaderLabels(["Title", "Artist", "Album"])
        behavior = PersistentTableBehavior(
            table,
            factory,  # type: ignore[arg-type]
            table_id="probe-read-only",
            default_widths=(140, 150, 160),
            default_sort_column=-1,
            remember_order=True,
            default_page_size=100,
        )
        table.show()
        return table, behavior

    table, behavior = bind(Factory())
    behavior.set_page_size(25)
    table.horizontalHeader().moveSection(2, 0)
    table.horizontalHeader().setSortIndicator(1, Qt.SortOrder.DescendingOrder)
    table.setColumnWidth(1, 240)
    behavior.flush()
    table_widgets._layout_saver().submit(lambda: None).result(timeout=10)
    table.hide()

    reopened, restored = bind(Factory())
    assert restored.page_size == 25
    assert reopened.columnWidth(1) == 240
    assert reopened.horizontalHeader().logicalIndex(0) == 2
    assert reopened.horizontalHeader().sortIndicatorSection() == 1
    assert reopened.horizontalHeader().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    assert (tmp_path / "list-layouts.json").is_file()
    with real() as session:
        assert (
            ListLayoutRepository(session).load("probe-read-only", ("Title", "Artist", "Album"))
            is None
        )


# -- Lists that lead to a write no longer use their width ----------------------------------------


def _columns_width(table: Any) -> int:
    return sum(table.columnWidth(column) for column in range(table.model().columnCount()))


def test_tag_editor_preview_columns_still_fill_the_table(qtbot: Any, tmp_path: Path) -> None:
    """Released 0.8.64 stretched Track, Field, Before and After across the preview
    (tag_editor_dialog.py:364 and :955 there). The part gives each a fixed 140 px with no
    stretch (ui/tag_editor_dialog.py:1006-1014), so the values to check before a write are cut
    off beside an empty half of the table."""

    from beatneat.ui.tag_editor_dialog import TagEditorDialog

    tracks = tuple((i, tmp_path / f"Song {i:03}.flac") for i in range(3))
    dialog = TagEditorDialog(tracks, lambda: None, session_factory=_factory(tmp_path))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    dialog.resize(1300, 800)
    dialog.show()
    dialog._batch = {
        "items": [
            {
                "path": str(path),
                "changes": [
                    {
                        "field": "title",
                        "before": ["An Invented Song Title That Is Fairly Long (Live)"],
                        "after": [
                            "An Invented Song Title That Is Fairly Long (Live in Example City)"
                        ],
                    }
                ],
            }
            for _, path in tracks
        ],
    }
    dialog.preview_box.show()
    dialog._load_page(0)
    qtbot.waitExposed(dialog)
    table = dialog.page_table
    assert _columns_width(table) >= table.viewport().width() - 4, (
        f"the columns take {_columns_width(table)} px of {table.viewport().width()} px"
    )
    dialog.close()


def test_swap_proposals_columns_still_fill_the_table(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """Released 0.8.64 stretched the last column, and fitted the others to their text (or shared
    the width when embedded in Duplicates). ``PersistentTableBehavior`` switches the stretch off
    unless asked (ui/table_widgets.py:1306) and the dialog does not ask
    (ui/duplicate_swaps_dialog.py:221-230): five fixed columns of 900 px in all, whatever the
    width, with the copies' names cut off."""

    from tests.ui.test_v0836dq_duplicate_swaps_ui import PROPOSAL, _Service, _window

    from beatneat.ui.duplicate_swaps_dialog import DuplicateSwapsDialog

    window = _window(qtbot, tmp_path)
    service = _Service()
    service.proposals = [dict(PROPOSAL, key=f"run:swap-{index}") for index in range(5)]
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    dialog = DuplicateSwapsDialog(window)
    dialog.resize(1500, 600)
    dialog.show()
    dialog.refresh()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 5, timeout=10_000)
    try:
        table = dialog.table
        assert _columns_width(table) >= table.viewport().width() - 4, (
            f"the columns take {_columns_width(table)} px of {table.viewport().width()} px"
        )
    finally:
        dialog.close()
        window.close()


def test_pressed_tool_commands_explain_the_held_audit(qtbot: Any, tmp_path: Path) -> None:
    from threading import Event

    from beatneat.ui.tool_catalog import ArtistNamesTool
    from beatneat.ui.tool_run import AuditOutcome, ToolRunPage

    started, release = Event(), Event()

    class HeldAudit(ArtistNamesTool):
        def audit(self, *_args: Any, **_kwargs: Any) -> AuditOutcome:
            started.set()
            if not release.wait(10):
                raise RuntimeError("The synthetic audit never finished.")
            return AuditOutcome((), "No findings", "Read-only", 0)

    page = ToolRunPage(object, session_factory=_factory(tmp_path))
    qtbot.addWidget(page)
    page.open_tool(HeldAudit(), last_audit=None)
    page.show()
    page.audit_button.click()
    try:
        qtbot.waitUntil(started.is_set)
        assert not page.audit_button.isEnabled()
        assert "Artist names" in page.audit_button.toolTip()
        for command in (
            page.restart_or_audit,
            page.load_more,
            page.continue_audit,
            page.preview,
            page.apply,
            page.undo,
            page.choose_typed,
        ):
            command()
            assert "Artist names" in page.message_label.text()
    finally:
        release.set()
        qtbot.waitUntil(lambda: not page.busy)
    assert page.audit_button.isEnabled()
    assert "Artist names" not in page.audit_button.toolTip()


@pytest.mark.parametrize(
    ("module", "class_name", "command", "fields", "status_name", "words"),
    (
        (
            "decode_verify_dialog",
            "DecodeVerifyDialog",
            "start",
            {"_closed": False, "_runner": "busy", "_paused_run": None},
            "status_label",
            "decode check",
        ),
        (
            "unreadable_files_dialog",
            "UnreadableFilesDialog",
            "_start",
            {"_closed": False, "_runner": "busy"},
            "status",
            "unreadable files",
        ),
        (
            "duplicate_swaps_dialog",
            "DuplicateSwapsDialog",
            "_start",
            {"_closed": False, "_runner": "busy"},
            "status",
            "swap job",
        ),
        (
            "refit_dialog",
            "RefitDialog",
            "apply",
            {"preview": None, "_call": "busy"},
            "status",
            "confidence refit",
        ),
        (
            "tag_editor_dialog",
            "TagEditorDialog",
            "reject",
            {"_runner": "busy"},
            "status",
            "tag edit",
        ),
        (
            "saved_views_dialog",
            "SavedViewsDialog",
            "_add_custom_column",
            {"_runner": "busy"},
            "_status",
            "saved view",
        ),
    ),
)
def test_list_commands_explain_a_held_job(
    qtbot: Any,
    module: str,
    class_name: str,
    command: str,
    fields: dict[str, Any],
    status_name: str,
    words: str,
) -> None:
    from importlib import import_module
    from types import SimpleNamespace

    from PySide6.QtWidgets import QLabel

    dialog_class = getattr(import_module(f"beatneat.ui.{module}"), class_name)
    status = QLabel()
    qtbot.addWidget(status)
    state = {
        key: SimpleNamespace(busy=True, phase="held") if value == "busy" else value
        for key, value in fields.items()
    }
    dialog = SimpleNamespace(**state, **{status_name: status})
    method = getattr(dialog_class, command)
    if command == "_start":
        method(dialog, "test", lambda _: None)
    else:
        method(dialog)
    assert words in status.text()
