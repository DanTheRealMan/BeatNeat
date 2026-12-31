"""Cold page builders must yield even inside an individual long form."""

from typing import Any

from PySide6.QtWidgets import QFormLayout, QLineEdit, QWidget


def test_leveling_yields_before_constructing_the_table(qtbot: Any) -> None:
    from beatneat.ui.leveling_workbench import LevelingWorkbench

    page = LevelingWorkbench(lambda: None, staged=True)
    qtbot.addWidget(page)
    assert not hasattr(page, "table")
    turns = list(page.build_steps())
    assert len(turns) >= 3
    assert page.table is page.results
    assert page.job is not None
    page.shutdown()


def test_setting_rows_yield_without_losing_tab_order(qtbot: Any) -> None:
    from beatneat.ui.setting_info import setting_info_steps

    form = QWidget()
    qtbot.addWidget(form)
    layout = QFormLayout(form)
    fields = [QLineEdit() for _ in range(30)]
    for field in fields:
        layout.addRow("Choice", field)
    steps = list(setting_info_steps(form, None, lambda _button: None, ()))
    assert len(steps) == len(fields)
    assert fields[1].nextInFocusChain().nextInFocusChain() is fields[2]


def test_incomplete_leveling_selection_still_refuses_a_count(qtbot: Any) -> None:
    from pathlib import Path

    import pytest

    from beatneat.ui.measuring_parts import MeasureScope

    tracks = MeasureScope()
    qtbot.addWidget(tracks)
    tracks.open_with([Path("Song.flac")], 3, "")
    with pytest.raises(ValueError):
        tracks.scope()
