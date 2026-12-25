"""Independent review probe for the 0.8.65 Plex playlists tool (expected to fail at 14154bbac).

No silent refusals: a right-click "Plex playlists" while the open tool is busy must not show
the earlier scope as if it were the new one.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from beatneat.ui import plex_playlists_dialog
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot

    from beatneat.automation.service import AutomationService


def test_a_new_selection_while_the_tool_is_busy_is_used_or_explained(
    qtbot: QtBot, tmp_path: Path, monkeypatch: Any
) -> None:
    """ToolsWiring.open_plex_playlists reuses the open page and calls reload_scope only when
    the dialog is available (ui/tools_wiring.py:890-893); reload_scope itself returns silently
    when it is not (ui/plex_playlists_dialog.py:448-449). With a tag read running, a new
    right-click selection opens the earlier scope with no message, and Save would save the
    earlier tracks. A fix must either apply the new scope, or keep it and say plainly that the
    new selection waits (or is not used) until the running work finishes."""

    def invoke(operation: str, _args: dict[str, Any]) -> dict[str, Any]:
        assert operation.endswith(".list")
        return {"recipes": [], "targets": [], "changes": []}

    service = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    monkeypatch.setattr(plex_playlists_dialog, "_selected_tracks", lambda *_args: ())
    dialog = PlexPlaylistsDialog(lambda: cast("AutomationService", service))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.available, timeout=30_000)
    dialog.outcome.show_outcome("")
    # A tag read across the Library (started from Tools) is running.
    dialog._run = {"status": "running", "run_id": "synthetic-run"}
    selected = (tmp_path / "Night Harbor.mp3", tmp_path / "Dawn Lights.mp3")
    dialog.reload_scope(selected, from_selection=True)
    applied = dialog._paths == selected and dialog._from_selection
    explained = bool(dialog.outcome.message_label.text().strip())
    assert applied or explained
    if not applied:
        assert "Your new selection waits until" in dialog.outcome.message_label.text()
    dialog._show_run({"status": "completed"})
    qtbot.waitUntil(lambda: dialog.available and dialog._paths == selected, timeout=10_000)
    assert dialog._from_selection
