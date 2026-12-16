"""The shared pager reports accepted state and emits navigation requests."""

from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QComboBox, QLabel, QToolButton

from beatneat.ui.page_controls import PageControls


@pytest.mark.parametrize(
    ("page", "total", "label", "enabled"),
    [
        (0, 100, "Page 1 of 4", (False, False, True, True)),
        (1, 100, "Page 2 of 4", (True, True, True, True)),
        (3, 100, "Page 4 of 4", (True, True, False, False)),
        (1, None, "Page 2", (True, True, True, False)),
        (0, 0, "Page 1 of 1", (False, False, False, False)),
    ],
)
def test_page_controls_display_state(
    qtbot: Any, page: int, total: int | None, label: str, enabled: tuple[bool, ...]
) -> None:
    controls = PageControls()
    qtbot.addWidget(controls)
    controls.set_state(page, 25, total)

    assert controls.objectName() == "pageControls"
    assert controls.findChild(QLabel, "pageControlsStatus").text() == label
    buttons = controls.findChildren(QToolButton)
    assert tuple(button.isEnabled() for button in buttons) == enabled
    sizes = controls.findChild(QComboBox)
    assert tuple(sizes.itemData(index) for index in range(sizes.count())) == controls.page_sizes
    for control in (*buttons, sizes):
        assert control.toolTip() and control.accessibleName()
        assert control.focusPolicy() == Qt.FocusPolicy.StrongFocus
    assert all(button.minimumHeight() == button.maximumHeight() == 24 for button in buttons)
    assert sizes.minimumHeight() >= 24
    assert sizes.maximumHeight() >= sizes.sizeHint().height()
    assert all(not button.icon().isNull() for button in buttons)


def test_page_controls_emit_requests_without_changing_accepted_state(qtbot: Any) -> None:
    controls = PageControls()
    qtbot.addWidget(controls)
    controls.show()
    pages = QSignalSpy(controls.page_requested)
    sizes = QSignalSpy(controls.page_size_changed)

    controls.set_state(2, 25, 151)
    assert not pages.count()
    assert not sizes.count()
    for name in ("First", "Back", "Next", "Last"):
        button = controls.findChild(QToolButton, f"pageControls{name}")
        qtbot.keyClick(button, Qt.Key.Key_Space)
    assert [pages.at(index)[0] for index in range(pages.count())] == [0, 1, 3, 6]
    assert controls.findChild(QLabel, "pageControlsStatus").text() == "Page 3 of 7"

    size_picker = controls.findChild(QComboBox)
    qtbot.keyClick(size_picker, Qt.Key.Key_Down)
    assert sizes.count() == 1
    assert sizes.at(0) == [50]
    controls.set_state(0, 50, 151)
    assert sizes.count() == 1
    assert size_picker.currentData() == 50
