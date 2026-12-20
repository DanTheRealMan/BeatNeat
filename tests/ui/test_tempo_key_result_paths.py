"""Songs in one long folder must be distinguishable before opening the details."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QPlainTextEdit, QStyleOptionViewItem

from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.tempo_key_page import TempoKeyPage


@pytest.mark.parametrize("separator", ["\\", "/"])
def test_failed_tracks_show_the_file_name_and_both_ends_of_the_folder(
    qapp, qtbot, separator
) -> None:
    register_bundled_fonts()
    apply_appearance(qapp, "light", "medium")
    page = TempoKeyPage(lambda: pytest.fail("Only saved results should be needed"))
    qtbot.addWidget(page)
    page.resize(1080, 680)
    page.show()
    root = "M:" if separator == "\\" else "/music"
    folder = separator.join((root, "Albums", "A long album title " * 10, "Disc A"))
    names = ("01 Dusk.mp3", "02 Dawn.mp3")
    paths = [folder + separator + name for name in names]
    page._show_results(
        {
            "total": len(paths),
            "suggestion_count": 0,
            "items": [{"path": path, "status": "decode_failed"} for path in paths],
        }
    )

    table = page.results
    qtbot.waitUntil(table.isVisible)
    details = table.parentWidget().findChild(QPlainTextEdit, "toolRunDetails")
    for row, (name, path) in enumerate(zip(names, paths, strict=True)):
        index = table.model().index(row, 0)
        option = QStyleOptionViewItem()
        option.initFrom(table)
        option.widget = table
        option.rect = table.visualRect(index)
        option.text = index.data()
        if delegate := table.itemDelegateForColumn(0):
            delegate.initStyleOption(option, index)
        assert option.text.startswith(name)
        assert root in option.text and option.text.endswith("Disc A")
        assert "…" in option.text or "..." in option.text
        assert option.fontMetrics.horizontalAdvance(option.text) <= option.rect.width()
        assert table.item(row, 0).toolTip() == path
        table.selectRow(row)
        assert path in details.toPlainText()
        assert not page.preview_button.isEnabled()
