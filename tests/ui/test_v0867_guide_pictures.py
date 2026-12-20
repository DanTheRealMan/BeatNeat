"""The guide should show the preview reached from a newly measured song."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QWidget
from scripts import guide_widgets

from beatneat.ui.tempo_key_page import TempoKeyPage


def test_bpm_picture_shows_one_selected_measurement(qtbot) -> None:
    pictures = []

    def inspect(widget: QWidget, name: str) -> None:
        if name != "bpm-key-preview":
            return
        pictures.append(name)
        assert isinstance(widget, TempoKeyPage)
        assert widget.batch_details.isVisible()
        assert not widget.changes.isVisible()
        model = widget.batch_preview_table.model()
        rows = [
            [model.index(row, column).data() for column in range(model.columnCount())]
            for row in range(model.rowCount())
        ]
        track = Path(str(guide_widgets._TRACKS[0])).name
        assert rows == [
            [track, "BPM", "Empty", "124", "Ready"],
            [track, "Initial key", "Empty", "Cm", "Ready"],
        ]
        assert widget.backup.text().endswith("01 Soundings.flac")

    guide_widgets._tools(inspect)
    assert pictures == ["bpm-key-preview"]
