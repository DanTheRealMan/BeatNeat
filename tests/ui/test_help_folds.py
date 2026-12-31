"""Setting Help must keep its collapsed headers readable at the end of long pages."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QWidget

from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.help_panel import HelpPanel
from beatneat.ui.help_widgets import HelpFold
from beatneat.ui.theme import TEXT_SIZE_FACTORS, stylesheet_for_theme


@pytest.mark.parametrize(
    ("theme", "width", "height"),
    [("midnight", 1483, 891), ("light", 1080, 680)],
)
@pytest.mark.parametrize("font", TEXT_SIZE_FACTORS)
def test_backup_strategy_fold_labels_fit(
    qtbot: Any, theme: str, font: str, width: int, height: int
) -> None:
    register_bundled_fonts()
    host = QWidget()
    qtbot.addWidget(host)
    host.setStyleSheet(stylesheet_for_theme(theme, font))
    layout = QHBoxLayout(host)
    layout.setContentsMargins(0, 85, 0, 53)
    layout.addStretch()
    panel = HelpPanel()
    layout.addWidget(panel)
    host.resize(width, height)
    host.show()
    qtbot.waitExposed(host)
    try:
        panel.show_setting((SETTINGS_BY_FIELD["backup_strategy"],), contextual=True)
        panel.open_panel(focus=False)
        panel.ensure_built()
        folds = panel.content.findChildren(HelpFold)
        assert len(folds) == 4
        for opened in (False, True, False):
            if folds[0].is_open != opened:
                folds[0].header.click()
            QApplication.processEvents()
            bar = panel.page_scroll.verticalScrollBar()
            assert bar.maximum() > 0
            bar.setValue(bar.maximum())
            QApplication.processEvents()
            assert folds[0].is_open == opened
            for fold in folds:
                header = fold.header
                assert header.height() >= 24, (fold.title, header.height())
                for name in ("helpFoldTitle", "helpFoldSummary"):
                    label = header.findChild(QLabel, name)
                    assert label is not None and label.isVisible()
                    assert label.height() >= label.minimumSizeHint().height(), (fold.title, name)
    finally:
        panel.shutdown()
