"""Picture panels use the shared review step and keep its preview bound to the choice."""

from __future__ import annotations

from dataclasses import replace
from threading import get_ident
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidgetItem, QWidget

from beatneat.ui.tool_run import AuditOutcome, PreviewOutcome, ToolFilter, ToolRow, ToolRunPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec


class _PicturePanel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.row: ToolRow | None = None

    def show_row(self, row: ToolRow | None) -> None:
        self.row = row

    def decorate_row(self, row: ToolRow, cells: list[QTableWidgetItem]) -> None:
        cells[1].setData(Qt.ItemDataRole.AccessibleDescriptionRole, f"Picture for {row.key}")


class _Pictures:
    key = "pictures"
    name = "Pictures"
    description = "Audit pictures."
    help_topic = "artwork"
    columns = ("Album",)
    why_column = "State"
    noun = "album"
    cancellable = False
    has_details = True
    filters = (
        ToolFilter(
            "state",
            "State",
            kind="choice",
            choices=(("All", ""), ("To decide", "waiting")),
            live=True,
            match=lambda row, _: row.needs_choice,
        ),
    )

    def build_picture_panel(self, _page: ToolRunPage) -> _PicturePanel:
        self.panel = _PicturePanel()
        return self.panel

    def details_text(self, row: ToolRow) -> str:
        return row.why

    def audit(self, *_args: object) -> AuditOutcome:
        return AuditOutcome(
            (ToolRow("first", ("First",), "Waiting", needs_choice=True),),
            "One album",
            "one picture",
            1,
        )

    def preview(self, _service: Any, rows: list[ToolRow]) -> PreviewOutcome:
        self.preview_thread = get_ident()
        self.previewed = rows
        return PreviewOutcome(
            WriteConfirmationSpec("Write cover", "Write cover", (), ()), 1, "Ready"
        )


def test_picture_panel_displays_selection_and_local_choice_stales_preview(qtbot: Any) -> None:
    adapter = _Pictures()
    page = ToolRunPage(object)
    qtbot.addWidget(page)
    page.show()
    page.open_tool(adapter, last_audit=None)
    page.audit()
    qtbot.waitUntil(lambda: bool(page.rows) and not page.busy)
    assert page.select_key("first")
    assert adapter.panel.row is page.rows[0]
    assert page.table.item(0, 1).data(Qt.ItemDataRole.AccessibleDescriptionRole) == (
        "Picture for first"
    )
    assert page.lower_tabs.indexOf(page.details) == -1
    assert adapter.panel.geometry().left() > page.table.geometry().left()

    page.update_review_rows((replace(page.rows[0], why="Approved", needs_choice=False),))
    assert adapter.panel.row is page.rows[0]
    page.set_filter_values({"state": "waiting"})
    assert page.rows and not page.visible_rows()
    assert page.preview_button.isEnabled()
    page.preview()
    qtbot.waitUntil(lambda: not page.busy and page.apply_button.isEnabled())
    assert adapter.preview_thread != get_ident()
    assert [row.key for row in adapter.previewed] == ["first"]

    page.update_review_rows((replace(page.rows[0], payload="different cover"),))
    assert not page.apply_button.isEnabled()
