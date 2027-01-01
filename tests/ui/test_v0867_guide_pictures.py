"""The guide should show the preview reached from a newly measured song."""

from __future__ import annotations

from pathlib import PureWindowsPath

from PySide6.QtWidgets import QWidget
from scripts import guide_widgets
from tests.ui.measuring_pages import listed

from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench


def test_bpm_picture_shows_one_selected_measurement(qtbot) -> None:
    pictures = []

    def inspect(widget: QWidget, name: str) -> None:
        if name != "bpm-key-preview":
            return
        pictures.append(name)
        # The picture shows the page in the window behind it.
        page = widget.findChild(TempoKeyWorkbench)
        assert page is not None and page.isVisible() and page.stage == "review"
        track = PureWindowsPath(str(guide_widgets._TRACKS[0])).name
        assert listed(page) == [
            (track, "(empty) \u2192 124", "(empty) \u2192 Cm", "BPM 3, key 2 of 3")
        ]

    guide_widgets._tools(inspect)
    assert pictures == ["bpm-key-preview"]
