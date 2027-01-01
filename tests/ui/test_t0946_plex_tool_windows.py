"""The shared steps and exact actions in the Plex tools."""

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QInputDialog
from tests.ui.test_t0946_tool_windows import _focus

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.playlists_page import PlaylistsPage
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
from beatneat.ui.plex_sync_controller import _SyncService
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def test_plex_playlist_recipe_opens_inside_tools(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    service = SimpleNamespace(
        invoke=lambda _operation, _arguments: {"recipes": [], "targets": [], "changes": []},
        operation_runs=SimpleNamespace(background=False, stop=lambda: None),
    )
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    modal = []
    monkeypatch.setattr(QDialog, "exec", lambda _dialog: modal.append(True))

    window.tools_wiring.open_plex_playlists(paths=(tmp_path / "sample.mp3",))

    assert not modal
    assert window.navigation.currentRow() == Workspace.TOOLS
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, PlaylistsPage)
    body = page.builder  # 0.9.11: Build on the Playlists page
    assert isinstance(body, PlexPlaylistsDialog) and not body.isWindow()
    assert body._paths == (tmp_path / "sample.mp3",)
    assert body._from_selection
    assert len(body.steps.labels) == 5 and body.steps.isVisible() and not page.steps.isVisible()
    back = page.header.back_button
    assert back.text() == "Back to Library" and back.isEnabled()
    _focus(qtbot, back)
    qtbot.keyClick(back, Qt.Key.Key_Tab)
    assert page.header.help_button.hasFocus()
    qtbot.keyClick(page.header.help_button, Qt.Key.Key_Escape)
    assert window.navigation.currentRow() == Workspace.LIBRARY
    assert TOOLS_BY_KEY["playlists"].opens == "run"


def test_plex_sync_reviews_changes_in_tools_before_confirmed_apply(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.TOOLS)

    chooser = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *_args: (chooser.append(True) or "", False))

    window.tools_wiring.open_plex_sync_scope()

    assert not chooser
    page = window.tools_workspace.pages.currentWidget()
    assert len(page.steps.labels) == 5
    assert page.steps.names[-1] == "Done"
    assert page.steps.current == 0
    assert not page.apply_button.isEnabled()
    assert TOOLS_BY_KEY["plex_sync"].opens == "run"
    _focus(qtbot, page.header.back_button)
    qtbot.keyClick(page.header.back_button, Qt.Key.Key_Escape)
    assert window.tools_workspace.pages.currentWidget() is not page


def test_plex_sync_reuses_its_comparison_only_after_current_confirmation(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    path = tmp_path / "Track.mp3"
    previewed = []
    applied = []

    def preview(paths: list[Path], **_arguments: Any) -> dict[str, Any]:
        previewed.append(paths)
        return {
            "confirmation_id": "held-comparison",
            "preview": {
                "sources": [str(path)],
                "comparisons": [
                    {
                        "source_path": str(path),
                        "rating_key": "7",
                        "status": "different",
                        "expected": {"title": "Current file title"},
                        "differences": {"title": ("Current file title", "Old Plex title")},
                    }
                ],
            },
        }

    def apply(paths: list[Path], confirmation_id: str, **_arguments: Any) -> dict[str, Any]:
        applied.append((paths, confirmation_id))
        # Only a song that was read back counts as done.
        read = {"items": [{"source_path": str(path), "status": "synchronized"}]}
        return {"track_count": 1, "metadata_update_count": 1, "verification": read}

    fake = SimpleNamespace(preview_plex_sync=preview, execute_plex_sync=apply)
    holder = _SyncService(lambda: fake)
    controller = window.plex_sync_controller
    monkeypatch.setattr(controller, "plex_setup_blocker", lambda: None)
    monkeypatch.setattr(controller, "_new_sync_service", lambda: holder)
    selection = window.library_actions_controller
    monkeypatch.setattr(selection, "inventory_selection_count", lambda: 1)
    monkeypatch.setattr(selection, "selected_inventory_paths", lambda: (path,))
    window.tools_wiring.open_plex_sync_scope()
    page = window.tools_workspace.pages.currentWidget()
    form = page

    def compare() -> None:
        _focus(qtbot, form.compare_button)
        qtbot.keyClick(form.compare_button, Qt.Key.Key_Return)
        qtbot.waitUntil(
            lambda: not form.busy and form.table.model().rowCount() == 1, timeout=20_000
        )
        assert form.apply_button.isEnabled()
        model = form.table.model()
        assert model.rowCount() == 1
        assert model.index(0, 3).data() == "Current file title"
        assert model.index(0, 4).data() == "Old Plex title"

    compare()
    assert page.steps.current == 2 and previewed == [[path]]
    assert not applied
    confirm = "beatneat.ui.plex_sync_controller.confirm_write"
    monkeypatch.setattr(confirm, lambda *_a, **_k: False)
    form.apply_button.click()
    # What is ticked is compared once more before the question.
    qtbot.waitUntil(lambda: not form.busy, timeout=20_000)
    assert not applied and len(previewed) == 2

    def change_setup(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        [row] = spec.rows
        assert (row.track, row.field) == ("Current file title", "Title")
        assert (row.before, row.after) == ("Old Plex title", "Current file title")
        window._user_settings = window._user_settings.model_copy(
            update={"plex_server_root": "/changed-mapping"}
        )
        return True

    monkeypatch.setattr(confirm, change_setup)
    form.apply_button.click()
    qtbot.waitUntil(lambda: not form.busy, timeout=20_000)
    assert not applied
    assert "Compare the scope again" in form.outcome.message_label.text()
    assert not form.apply_button.isEnabled()

    compare()
    monkeypatch.setattr(confirm, lambda *_a, **_k: True)
    form.apply_button.click()
    qtbot.waitUntil(lambda: not form.busy and page.steps.current == 4, timeout=20_000)
    assert applied == [([path], "held-comparison")]
    assert form.outcome.message_label.text().startswith(
        "Plex confirmed the chosen changes for 1 track."
    )
    assert "Plex Sync verified" in form.log.toPlainText(), "the full counts are in the log"


def test_window_waits_for_the_confirmed_plex_playlist_write(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    recipe = {"name": "Synthetic playlist", "recipe_id": "a" * 32, "track_ids": [1]}
    started, release = threading.Event(), threading.Event()

    def invoke(
        operation: str, _arguments: dict[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        if operation.endswith(".list"):
            return {"recipes": [recipe], "targets": [], "changes": []}
        if operation.endswith(".preview"):
            return {
                "name": recipe["name"],
                "before": [],
                "after": [],
                "status": "ready",
                "confirmation_id": "fake-confirmation",
            }
        assert operation.endswith(".execute")
        started.set()
        assert release.wait(20)
        return {"status": "applied"}

    service = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    window.tools_wiring.open_plex_playlists()
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, PlaylistsPage)
    body = page.builder
    assert isinstance(body, PlexPlaylistsDialog)
    qtbot.waitUntil(
        lambda: not body._runner.busy and body.recipe.findData(recipe["recipe_id"]) >= 0
    )
    assert body.recipe.count() == 1
    body.recipe.setCurrentIndex(body.recipe.findData(recipe["recipe_id"]))
    qtbot.waitUntil(body.apply_button.isEnabled, timeout=15_000)
    body._confirm = lambda _parent, _spec: True
    body.apply_button.click()
    try:
        qtbot.waitUntil(started.is_set)
        assert not window.close()
        assert "Waiting for the tool's write" in window.status_label.text()
    finally:
        release.set()
        qtbot.waitUntil(lambda: not body._runner.busy)
