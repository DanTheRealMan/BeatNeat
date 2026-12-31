"""Test helpers: a tool's five-step page on its own, driven against a fake automation service.

0.8.37 (part RD2, 6A stage 2): the comment-frames, duplicate-copies and Plex-artist windows
retired onto the page; their tests drive the page with these helpers. Every write confirmation is
recorded (and accepted unless ``confirm`` says otherwise); nothing touches a real file.

0.9.9: a tool with the redesigned page (``page_style = "scope"``) has no Preview button. For it
``preview`` ticks the rows and waits for Apply to be ready; the plan and its confirmation follow
the click on Apply. ``apply`` drives both looks from the ticks to the end of the write.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import _ROW_KEY_ROLE, STEP_PREVIEW, ToolRunPage
from beatneat.ui.tool_steps import PAGE_DONE, PAGE_REVIEW
from beatneat.ui.write_confirmation import WriteConfirmationSpec

WAIT_MS = 30_000


def folder_holds(monkeypatch: Any, *paths: str, more: bool = False) -> None:
    """0.9.10: the Library's files in the folder that a test chooses (``more``: too many for a
    line for each)."""

    if paths or more:
        monkeypatch.setattr("beatneat.ui.whole_check_tool.folder_is_gone", lambda _folder: False)
    monkeypatch.setattr(
        "beatneat.ui.named_files.files_of",
        lambda _service, _folder: None if more else list(paths),
    )


def without_all(counts: dict[str, int | None]) -> dict[str, int | None]:
    """0.9.10: a tool's chips without **All**, which is only there after a check of what the person
    named (``ToolFilter.named``)."""

    return {value: count for value, count in counts.items() if value != "named"}


def open_page(
    qtbot: Any,
    service: Any,
    adapter: Any,
    *,
    confirm: Callable[[WriteConfirmationSpec], bool] | None = None,
    ask: bool = True,
    session_factory: Any = None,
) -> tuple[ToolRunPage, list[WriteConfirmationSpec]]:
    """The page with ``adapter`` open, its confirmations recorded in the returned list.

    With a ``session_factory`` its table remembers its layout, as in the app: a test or a
    picture of the column widths needs one."""

    specs: list[WriteConfirmationSpec] = []

    def confirmed(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        specs.append(spec)
        return True if confirm is None else confirm(spec)

    page = ToolRunPage(
        lambda: service,
        confirm=confirmed,
        ask=lambda *_args: ask,
        ask_text=lambda *_args: None,
        session_factory=session_factory,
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
    if on_new_page(page.adapter):
        # Apply plans by itself; here it only has to be ready for the click.
        assert page.apply_button.isEnabled(), page.apply_button.toolTip()
        assert page.current_step() in {PAGE_REVIEW, PAGE_DONE}
        return
    page.preview_button.click()
    idle(qtbot, page, page.apply_button.isEnabled)
    assert page.current_step() == STEP_PREVIEW


def apply(qtbot: Any, page: ToolRunPage, keys: list[str] | None = None) -> None:
    """Tick ``keys`` (None: as they are), and go through the plan, the confirmation and the
    write until the page is idle again. Works for both looks."""

    preview(qtbot, page, keys)
    page.apply_button.click()
    idle(qtbot, page)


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


def spoken(widget: QWidget) -> str:
    """The name a screen reader says for ``widget``."""

    interface = QAccessible.queryAccessibleInterface(widget)
    return "" if interface is None else interface.text(QAccessible.Text.Name).strip()


def tab_stops(
    qtbot: Any, start: QWidget, goal: QWidget, *, back: bool = False, most: int = 60
) -> list[QWidget]:
    """Press Tab (``back``: Shift+Tab) from ``start`` until ``goal`` has the focus; every stop from
    the first to the last. Each can be seen and has a name for a screen reader, and none keeps
    the focus: a page of its own (``ToolShell``) is tested with this too."""

    window = start.window()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow, timeout=WAIT_MS)
    start.setFocus(Qt.FocusReason.TabFocusReason)
    found = [start]
    while found[-1] is not goal:
        focus = QApplication.focusWidget()
        assert focus is found[-1], f"{found[-1]!r} doesn't take the focus"
        if back:
            QTest.keyClick(focus, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        else:
            QTest.keyClick(focus, Qt.Key.Key_Tab)
        reached = QApplication.focusWidget()
        assert reached is not None and reached is not focus, f"{focus!r} keeps the focus"
        assert reached.isVisible() and spoken(reached), f"a stop without a name: {reached!r}"
        found.append(reached)
        assert len(found) <= most, f"never reached {goal!r}: {[w.objectName() for w in found]}"
    return found


__all__ = [
    "WAIT_MS",
    "apply",
    "audit",
    "cell",
    "headers",
    "idle",
    "log",
    "open_page",
    "preview",
    "row_of",
    "run_menu_action",
    "spoken",
    "tab_stops",
]
