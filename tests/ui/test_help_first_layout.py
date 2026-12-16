"""The first visible Help page must fit the text, including the deferred cards."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.help_panel import HelpPanel, KeyHint
from beatneat.ui.help_topics import help_topic
from beatneat.ui.theme import stylesheet_for_theme


class _Frames(QObject):
    def __init__(self, panel: HelpPanel) -> None:
        super().__init__(panel)
        self.panel = panel
        self.paints: list[tuple[int, int, list[str]]] = []
        panel.content.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Paint:
            content = self.panel.content
            clipped = [
                w.objectName() or type(w).__name__
                for w in content.findChildren(QWidget)
                if w.isVisible() and w.height() < w.minimumSizeHint().height()
            ]
            keys = len(content.findChildren(QLabel, "keyHintAction"))
            self.paints.append((keys, content.height(), clipped))
        return False


@pytest.mark.parametrize(
    ("theme", "font", "width", "height", "finish"),
    [
        ("light", "medium", 1720, 1040, True),
        ("midnight", "large", 1080, 680, False),
    ],
)
def test_first_help_paint_already_has_room_for_the_cards(
    qtbot: Any, theme: str, font: str, width: int, height: int, finish: bool
) -> None:
    register_bundled_fonts()
    host = QWidget()
    qtbot.addWidget(host)
    host.setStyleSheet(stylesheet_for_theme(theme, font))
    layout = QHBoxLayout(host)
    layout.setContentsMargins(0, 56, 0, 54)
    layout.addStretch()
    panel = HelpPanel()
    layout.addWidget(panel)
    host.resize(width, height)
    host.show()
    qtbot.waitExposed(host)
    panel.show_topic("review", contextual=True)
    frames = _Frames(panel)
    panel.open_panel(focus=False)
    if finish:
        panel.ensure_built()
    qtbot.waitUntil(lambda: any(keys for keys, _, _ in frames.paints))
    qtbot.wait(80)
    panel.shutdown()
    assert all(not clipped for _, _, clipped in frames.paints), frames.paints
    full = [height for keys, height, _ in frames.paints if keys]
    assert set(full) == {panel.content.height()}, full


@pytest.mark.parametrize(("font", "width"), [("medium", 400), ("large", 360)])
def test_each_help_action_starts_just_after_its_own_keys(qtbot: Any, font: str, width: int) -> None:
    register_bundled_fonts()
    panel = HelpPanel()
    qtbot.addWidget(panel)
    panel.setStyleSheet(stylesheet_for_theme("midnight", font))
    panel.set_panel_width(width)
    panel.resize(width, 930)
    panel.show_topic("review", contextual=True)
    panel.open_panel(focus=False)
    panel.ensure_built()
    qtbot.waitExposed(panel)
    grid = panel.content.findChild(QWidget, "helpKeyHints")
    assert grid is not None
    keys = grid.findChildren(KeyHint)
    actions = grid.findChildren(QLabel, "keyHintAction")
    assert [hint.spec for hint in keys] == list(help_topic("review").keys)
    assert [action.text() for action in actions] == [key.spec.action for key in keys]
    starts = []
    for key, action in zip(keys, actions, strict=True):
        end = key.caps[-1].mapTo(grid, key.caps[-1].rect().topRight()).x()
        start = action.mapTo(grid, action.rect().topLeft()).x()
        assert 12 <= start - end <= 14, (key.spec.text, end, start)
        assert action.height() >= action.heightForWidth(action.width()), action.text()
        starts.append(start)
    assert min(starts) < max(starts)
    assert panel.content.minimumSizeHint().width() <= panel.page_scroll.viewport().width()
    panel.shutdown()
