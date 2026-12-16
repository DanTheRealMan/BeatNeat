"""The guide shows the working status menu without creating a tray icon or a server."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from beatneat.ui.appearance import apply_appearance
from beatneat.ui.tray import Menu


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_guide_shows_the_complete_working_menu(
    qapp: QApplication, tmp_path: Path, theme: str
) -> None:
    from scripts.guide_status_icon import capture

    saved: list[Menu] = []

    def inspect(widget: QWidget, name: str) -> None:
        assert name == "status-icon" and isinstance(widget, Menu)
        saved.append(widget)
        assert widget.isVisible() and widget.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        assert widget.accessibleName() == "BeatNeat status"
        assert [item.text() for item in widget.details if item.isVisible()] == [
            "Server working",
            "Verifying a manifest: 3,600 of 6,000",
            "60% · 2 min left",
            "1 waiting",
        ]
        assert widget.activeAction() == widget.stop
        assert widget.stop.isEnabled() and widget.stop.text() == "Stop server…"
        assert widget.restart.isEnabled() and widget.restart.text() == "Restart server…"
        assert not widget.start.isVisible() and not widget.keep.isVisible()
        for item in widget.actions():
            if item.isVisible() and not item.isSeparator():
                rect = widget.actionGeometry(item)
                assert not rect.isEmpty() and widget.rect().contains(rect)
                assert str(tmp_path) not in item.text()
        assert not widget.grab().isNull()

    original = qapp.styleHints().colorScheme()
    try:
        apply_appearance(qapp, theme, "medium")
        capture(tmp_path, inspect)
    finally:
        qapp.styleHints().setColorScheme(original)
    assert len(saved) == 1 and not isValid(saved[0])
    assert not list(tmp_path.iterdir())


def test_guide_explains_the_menu_and_both_stop_choices() -> None:
    guide = Path("docs/user-guide/automation-server.md").read_text(encoding="utf-8")
    chapter = guide.split("## See what is running", 1)[1].split("### Choose what starts", 1)[0]
    for theme in ("daylight", "midnight"):
        assert chapter.count(f"../images/status-icon-{theme}.png") == 1
    text = " ".join(chapter.split())
    assert "3,600 of 6,000" in text and "60%" in text
    assert "Pause work and restart" in text and "Restart after this job" in text
    assert "Pause work and stop" in text and "Stop after this job" in text
    assert "Enter" in text and "Esc" in text
    assert "Click the taskbar arrow and drag the BeatNeat icon next to the clock." in text
