"""Third verification probe for the 0.8.65 Duplicates page
(codex/v08x-0865-duplicates-redesign at 5e9c8a648). Synthetic data only.
"""

from __future__ import annotations

import dataclasses
import threading
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_review_0865_duplicates_probes import _open_duplicates, _songs
from tests.ui.test_v08xl_duplicates_refresh import _groups_with_local_files, _settle
from tests.ui.test_v0864_duplicates_panes import SavedComparison

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow

_WAIT_MS = 15_000


@pytest.mark.parametrize("outcome", ["failed", "changed during"])
def test_a_byte_check_that_fails_while_another_group_is_shown_is_not_dropped(
    qtbot: Any, tmp_path: Path, outcome: str
) -> None:
    """A finished byte check is now remembered only with the file sizes and times it measured.
    A check that fails (or one whose files changed while it read) has none, so when it ends
    while another group is selected its sentence is shown nowhere, and the group says nothing
    when the person comes back: the check they asked for has vanished. The ruling on M3: a check
    that finishes while another group is selected is never dropped without a word. A fix must
    guarantee: a failed check says so under its group the next time that group is shown."""

    release = threading.Event()

    class FailingBytes(SavedComparison):
        def verify_duplicates(self, **options: Any) -> dict[str, Any]:
            assert release.wait(30)
            if outcome == "failed":
                raise OSError("The synthetic share stopped answering.")
            path = options["paths"][0]
            path.write_bytes(path.read_bytes() + b"synthetic change")
            return {"exact_groups": []}

    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    groups = _groups_with_local_files(tmp_path, _songs())
    _open_duplicates(window, qtbot, groups)
    workspace = window.duplicates_workspace
    comparison = workspace.comparison
    controller = window.duplicates_controller
    service = FailingBytes(groups)
    controller._hooks = dataclasses.replace(controller._hooks, service_factory=lambda: service)
    try:
        first = workspace.selected_group_id()
        comparison.byte_check_button.click()
        _settle(qtbot, lambda: controller._slots["bytes"].thread is not None, _WAIT_MS)
        workspace.group_list.selectRow(1)
        _settle(qtbot, lambda: workspace.selected_group_id() != first, _WAIT_MS)
        release.set()
        _settle(qtbot, lambda: controller._slots["bytes"].thread is None, _WAIT_MS)
        workspace.group_list.selectRow(0)
        _settle(qtbot, lambda: workspace.selected_group_id() == first, _WAIT_MS)
        qtbot.wait(600)  # the page's own recheck of a remembered result runs at once
        shown = (
            comparison.byte_result_label.text() if comparison.byte_result_label.isVisible() else ""
        )
        assert outcome in shown, f"under the checked group after coming back: {shown!r}"
    finally:
        release.set()
        _settle(qtbot, lambda: controller._slots["bytes"].thread is None, _WAIT_MS)
        window.close()
