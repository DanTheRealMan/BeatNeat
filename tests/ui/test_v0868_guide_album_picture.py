"""The guide shows the real confirmation before a grouped album picture Undo."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from beatneat.ui.write_confirmation import StructuredWriteDialog


def test_guide_lists_only_matching_pictures_and_names_the_changed_one(
    qtbot, tmp_path: Path
) -> None:
    from scripts.guide_album_picture import capture

    captured = []

    def inspect(widget: QWidget, name: str) -> None:
        captured.append(name)
        assert isinstance(widget, StructuredWriteDialog)
        assert widget.isVisible() and widget.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        panel = widget.panel
        assert panel.confirm_button.isVisible() and panel.confirm_button.isEnabled()
        assert panel.confirm_button.text() == "Undo 2 pictures"
        assert panel.problems_label.isVisible()
        assert r"C:\Music\Autumn Lights\folder.jpg" in panel.problems_label.text()
        assert "changed after the write" in panel.problems_label.text()
        table = panel.table
        assert table.isVisible() and table.rowCount() == 2
        for row, album in enumerate(("Harbor Lines", "Low Tide")):
            assert table.item(row, 0).text() == album
            assert table.item(row, 2).text() == rf"C:\Music\{album}\folder.jpg"
            assert table.item(row, 3).text() == "Move to the recovery folder"

    root = tmp_path / "no-library-needed"
    capture(root, inspect)
    assert captured == ["album-picture-undo"]
    assert not root.exists()
