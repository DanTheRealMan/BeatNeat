"""Test helpers: a tool's five-step page on its own, driven against a fake automation service.

0.8.37 (part RD2, 6A stage 2): the comment-frames, duplicate-copies and Plex-artist windows
retired onto the page; their tests drive the page with these helpers. Every write confirmation is
recorded (and accepted unless ``confirm`` says otherwise); nothing touches a real file.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from beatneat.ui.tool_run import _ROW_KEY_ROLE, STEP_PREVIEW, ToolRunPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec

WAIT_MS = 30_000


def open_page(
    qtbot: Any,
    service: Any,
    adapter: Any,
    *,
    confirm: Callable[[WriteConfirmationSpec], bool] | None = None,
    ask: bool = True,
) -> tuple[ToolRunPage, list[WriteConfirmationSpec]]:
    """The page with ``adapter`` open, its confirmations recorded in the returned list."""

    specs: list[WriteConfirmationSpec] = []

    def confirmed(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        specs.append(spec)
        return True if confirm is None else confirm(spec)

    page = ToolRunPage(
        lambda: service,
        confirm=confirmed,
        ask=lambda *_args: ask,
        ask_text=lambda *_args: None,
    )
    qtbot.addWidget(page)
    page.resize(1200, 800)
    page.show()
    page.open_tool(adapter, last_audit=None)
    return page, specs


def idle(qtbot: Any, page: ToolRunPage, check: Callable[[], bool] = lambda: True) -> None:
    """Wait until the page's step ended and ``check`` holds."""

    qtbot.waitUntil(lambda: not page.busy and check(), timeout=WAIT_MS)


def audit(qtbot: Any, page: ToolRunPage, rows: int) -> None:
    """Audit and wait for ``rows`` listed results."""

    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == rows)


def preview(qtbot: Any, page: ToolRunPage, keys: list[str] | None = None) -> None:
    """Preview the checked selection and wait for it to be ready for Apply."""

    if keys is not None:
        page.set_checked(keys)
    page.preview_button.click()
    idle(qtbot, page, page.apply_button.isEnabled)
    assert page.current_step() == STEP_PREVIEW


def cell(page: ToolRunPage, row: int, column: int) -> str:
    item = page.table.item(row, column)
    return "" if item is None else item.text()


def headers(page: ToolRunPage) -> list[str]:
    return [
        page.table.horizontalHeaderItem(column).text() for column in range(page.table.columnCount())
    ]


def row_of(page: ToolRunPage, key: str) -> int:
    for index in range(page.table.rowCount()):
        item = page.table.item(index, 0)
        if item is not None and item.data(_ROW_KEY_ROLE) == key:
            return index
    raise AssertionError(key)


def log(page: ToolRunPage) -> str:
    return page.log.toPlainText()


def run_menu_action(qtbot: Any, page: ToolRunPage, key: str) -> None:
    """Trigger the More menu's action ``key`` as the menu does (enabled per the selection)."""

    page._refresh_more_menu()
    action = next(a for a in page.more_menu.actions() if a.objectName() == f"toolRunAction_{key}")
    assert action.isEnabled(), key
    action.trigger()


__all__ = [
    "WAIT_MS",
    "audit",
    "cell",
    "headers",
    "idle",
    "log",
    "open_page",
    "preview",
    "row_of",
    "run_menu_action",
]
