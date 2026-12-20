"""Settings > Automation > Automation access: save BeatNeat for the Claude app."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QFileDialog, QFormLayout, QLabel, QPushButton, QWidget

from beatneat.automation import claude_extension
from beatneat.ui.claude_extension_settings import ClaudeExtensionRow
from beatneat.ui.settings_layout import PLACEMENTS


@pytest.fixture
def shown(qtbot: Any) -> Iterator[QWidget]:
    page = QWidget()
    row = ClaudeExtensionRow()
    row.add_rows(QFormLayout(page))
    qtbot.addWidget(page)
    page.show()
    yield page
    assert row.actions.parent() is page


def _parts(page: QWidget) -> tuple[QPushButton, QLabel]:
    button = page.findChild(QPushButton, "saveClaudeExtensionButton")
    status = page.findChild(QLabel, "claudeExtensionStatus")
    assert button is not None and status is not None
    return button, status


def test_the_button_saves_the_package_and_says_what_to_do_next(
    shown: QWidget, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "BeatNeat.mcpb"
    offered: list[str] = []

    def choose(_parent: QWidget, _title: str, name: str, _kinds: str) -> tuple[str, str]:
        offered.append(name)
        return str(target), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    button, status = _parts(shown)
    assert "can't change" in status.text()
    button.click()
    assert offered == ["BeatNeat.mcpb"]
    assert target.read_bytes() == claude_extension.package()
    assert "Settings > Extensions" in status.text()


def test_a_cancelled_choice_changes_nothing_and_a_failure_is_explained(
    shown: QWidget, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = iter([("", ""), (str(tmp_path / "BeatNeat.zip"), "")])
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_arguments: next(answers))
    button, status = _parts(shown)
    before = status.text()
    button.click()
    assert status.text() == before
    button.click()
    assert "Not saved" in status.text() and ".mcpb" in status.text()
    assert list(tmp_path.iterdir()) == []


def test_the_row_sits_beside_the_playback_token() -> None:
    row = PLACEMENTS["@claudeExtensionActions"]
    token = PLACEMENTS["automation_playback_token_enabled"]
    assert (row.group, row.section, row.tier) == (token.group, token.section, token.tier)
