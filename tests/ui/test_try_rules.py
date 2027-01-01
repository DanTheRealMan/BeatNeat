"""Settings reads its draft, keeps the selection and drops a cancelled result."""

from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtWidgets import QLineEdit, QPushButton, QWidget
from tests.ui.test_v08xs_settings_workspace import _open_settings, _saved, _window
from tests.unit.automation.test_try_rules import _pair
from tests.unit.automation.test_try_rules import library as library

from beatneat.automation.service import AutomationService
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import rule_trial_dialog
from beatneat.ui.rule_trial_dialog import RuleTrialDialog


def test_try_button_does_not_save(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path / "inventory.sqlite3")
    _open_settings(window)
    before = _saved(window)
    button = window.settings_workspace.findChild(QPushButton, "tryRulesButton")
    assert button is not None
    button.click()
    assert "Library" in window.settings_workspace.save_status.text()
    assert _saved(window) == before


def test_compare_real_rankings_in_french(
    qtbot: Any, library: tuple[AutomationService, Path]
) -> None:
    service, root = library
    ids = _pair(service, root)
    paths = [root / name / "Light.mp3" for name in ("Main Library", "Device Copies")]
    records = tuple(zip(ids, paths, strict=True))
    parent = QWidget()
    qtbot.addWidget(parent)
    with using_catalog(load_catalog("fr")):
        dialog = RuleTrialDialog(
            parent,
            service.session_factory,
            lambda: records,
            2,
            {"duplicate_copies_location_priority": [str(paths[1].parent), "*"]},
        )
        dialog.open()
        try:
            qtbot.waitUntil(dialog.table.isVisible, timeout=10000)
            assert dialog.table.horizontalHeaderItem(2).text() == "Brouillon"
            assert dialog.table.item(5, 1).text() == f"{paths[0]}\nPriorité des dossiers"
            assert dialog.table.item(5, 2).text() == f"{paths[1]}\nPriorité des dossiers"
            dialog.tracks.setCurrentIndex(1)
            assert "Blue" in dialog.table.item(0, 1).text()
            assert "Tag enregistré" in dialog.table.item(0, 1).text()
            dialog._put(0, 1, "<b>Blue</b>")
            assert dialog.table.item(0, 1).text() == "<b>Blue</b>"
            assert "&lt;b&gt;Blue" in dialog.table.item(0, 1).toolTip()
        finally:
            dialog.reject()


def test_window_uses_draft_and_cancels(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path / "inventory.sqlite3")
    _open_settings(window)
    before = _saved(window)
    workspace = window.settings_workspace
    template = workspace.open_field("naming_template")
    assert isinstance(template, QLineEdit)
    template.setText("{artist} - {title}.mp3")
    window.settings_change_tracker.refresh()
    actions = window.library_actions_controller
    monkeypatch.setattr(actions, "inventory_selection_count", lambda: 1)
    monkeypatch.setattr(
        actions, "tag_editor_track_source", lambda **_: lambda: ((8, Path("Song.mp3")),)
    )
    button = workspace.findChild(QPushButton, "tryRulesButton")
    assert button.isVisible()
    started, ended = Event(), Event()
    seen = []

    def work(
        factory: Any, ids: list[int], saved: Any, changes: Any, **kwargs: Any
    ) -> dict[str, Any]:
        seen.append((ids, changes["naming_template"]))
        started.set()
        if len(seen) == 1:
            while not kwargs["stopped"]() and not ended.wait(0.01):
                pass
            ended.set()
        return {"tracks": [{"record_id": 8, "path": None, "saved": None, "draft": None}]}

    monkeypatch.setattr(rule_trial_dialog, "compare_rules", work)
    try:
        button.click()
        dialog = window.findChild(RuleTrialDialog)
        qtbot.waitUntil(started.is_set, timeout=5000)
        dialog.close_button.click()
        qtbot.waitUntil(ended.is_set, timeout=2000)
        button.click()
        # Delete-on-close can leave the first dialog parented until the next event loop.
        (next_dialog,) = [d for d in window.findChildren(RuleTrialDialog) if d.isVisible()]
        assert next_dialog is not dialog
        qtbot.waitUntil(next_dialog.table.isVisible, timeout=5000)
        assert next_dialog.table.item(0, 1).text() == "Unknown"
        assert seen == [([8], template.text())] * 2
        assert _saved(window) == before
        next_dialog.reject()
    finally:
        ended.set()
        workspace.discard_button.click()
