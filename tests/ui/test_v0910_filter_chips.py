"""0.9.10: the chosen filter of Activity, Albums and a Library drill-down is marked."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtWidgets import QPushButton, QToolButton, QVBoxLayout, QWidget

import beatneat.ui
from beatneat.ui.theme import stylesheet_for_theme

UI = Path(beatneat.ui.__file__).parent


def _picture(button: QPushButton | QToolButton) -> bytes:
    return bytes(button.grab().toImage().constBits())


@pytest.mark.parametrize("theme", ["light", "midnight"])
@pytest.mark.parametrize("kind", [QPushButton, QToolButton])
def test_a_chosen_filter_looks_chosen(
    qtbot, theme: str, kind: type[QPushButton | QToolButton]
) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    page.setStyleSheet(stylesheet_for_theme(theme))
    layout = QVBoxLayout(page)
    plain, chosen = kind(page), kind(page)
    for button in (plain, chosen):
        button.setText("Needs attention")
        button.setProperty("filterChip", True)
        button.setCheckable(True)
        layout.addWidget(button)
    chosen.setChecked(True)
    page.show()
    qtbot.waitExposed(page)

    assert _picture(plain) != _picture(chosen)


def test_every_look_a_widget_asks_for_is_in_a_style_sheet() -> None:
    """The style of ``reviewChip`` went with Review's old chips; three pages still asked for it."""

    sources = {path.name: path.read_text(encoding="utf-8") for path in UI.rglob("*.py")}
    styled = set(re.findall(r"\[(\w+)=", "\n".join(sources.values())))
    chips = {
        name: found
        for name, text in sources.items()
        if (found := set(re.findall(r'setProperty\(\s*"(\w*[cC]hip\w*)", True', text)) - styled)
    }

    assert chips == {}
