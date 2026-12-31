"""0.8.36 part DQ in the desktop: the duplicate ranking and proof settings rows, and
Duplicates > More > Past removals to review (the re-audit's swap proposals).

Synthetic data and fake services only; no real library.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QPushButton, QSpinBox, QWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import duplicate_swaps_dialog as dialog_module
from beatneat.ui import duplicate_swaps_flow as flow
from beatneat.ui.duplicate_swaps_dialog import DuplicateSwapsDialog
from beatneat.ui.main_window import MainWindow

KEEP = {
    "path": "D:\\Music\\Assorted\\Brothers Four - Greenfields.mp3",
    "quality": "MP3 192 kbps, 44.1 kHz",
    "integrity": "repairable",
    "repair": True,
    "restored": True,
}
RECYCLE = {
    "path": "D:\\Music\\Main Library\\Brothers Four\\13 Greenfields.mp3",
    "quality": "MP3 128 kbps, 44.1 kHz",
    "integrity": "pass",
    "repair": False,
}
PROPOSAL = {
    "key": "run:dup-1",
    "verdict": "swap",
    "state": "proposed",
    "reason": "Kept MP3 192 kbps; removed MP3 128 kbps: the kept copy has a higher bit rate.",
    "keep": [KEEP],
    "recycle": [RECYCLE],
}


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    return window


def test_the_new_settings_have_rows_with_their_choices_and_no_codes(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    try:
        expected = {
            "duplicateQualityRepairableComboBox": ["repair_better_copy", "prefer_no_repair"],
            "duplicateQualityRepairKeptComboBox": ["repair", "leave"],
            "duplicateCopiesRecordingProofComboBox": ["fingerprints_agree", "recording_id"],
            "duplicateCopiesOtherMixComboBox": ["different_recording", "same_recording"],
            "duplicateReauditExecuteComboBox": ["approved_proposals", "confirmed_page"],
        }
        for name, values in expected.items():
            combo = window.findChild(QComboBox, name)
            assert combo is not None, name
            assert [combo.itemData(index) for index in range(combo.count())] == values
            assert combo.currentData() == values[0] and "Recommended" in combo.itemText(0)
            for index in range(combo.count()):
                assert "(" not in combo.itemText(index).split("·")[0]
        steps = window.findChild(QSpinBox, "duplicateQualityRepairStepsSpinBox")
        assert steps is not None and steps.value() == 1
        assert (steps.minimum(), steps.maximum()) == (0, 6)
    finally:
        window.close()


def test_the_words_of_a_proposal_and_its_confirmation() -> None:
    words = flow.row_words(PROPOSAL)
    assert words[0] == "Waiting for review"
    assert words[1] == "Swap in the better copy"
    assert flow.row_words(dict(PROPOSAL, verdict="album_swap"))[1] == "Swap in the better album"
    assert (
        words[2] == "Brothers Four - Greenfields.mp3 · MP3 192 kbps, 44.1 kHz · restored · repaired"
    )
    assert words[3] == "13 Greenfields.mp3 · MP3 128 kbps, 44.1 kHz"
    assert "Remove from Library: D:\\Music\\Main Library" in flow.row_tooltip(PROPOSAL)
    assert "To recovery folder: D:\\Music\\Main Library" in flow.row_tooltip(
        PROPOSAL, recovery_folder=True
    )
    preview = {
        "items": [PROPOSAL],
        "files_restored": 1,
        "files_removed": 1,
        "files_repaired": 1,
    }
    spec = flow.confirmation(preview)
    assert spec.title == "Carry out 1 swap" and spec.kind == "write"
    assert [row.field for row in spec.rows] == ["Restored and repaired", "Removed from the Library"]
    assert "1 copy leaves the Library" in spec.summary
    assert spec.rows[1].after == "Removal destination from Settings"
    reviewed = flow.confirmation(preview, confirm_review=True)
    assert [row.field for row in reviewed.rows] == [
        "Restored and repaired",
        "Moved to the recovery folder",
    ]
    assert "1 copy moves to the recovery folder" in reviewed.summary
    assert reviewed.rows[1].after == "Recovery folder"
    for code in ("restore_keep_both", "different_recording", "_"):
        assert code not in spec.title
    assert flow.summary({"counts": {}}).startswith("No suggested changes")
    assert flow.summary({"counts": {"proposed": {"swap": 2}, "approved": {"swap": 1}}}) == (
        "2 waiting for review · 1 approved"
    )
    assert flow.decide_outcome({"decision": "approve", "decided": 2, "refused": {}}) == (
        "2 swaps approved"
    )
    assert "3 new" in flow.propose_outcome({"actionable": 3, "recorded": {"new": 3}})


@pytest.mark.parametrize(
    ("destination", "description"),
    [
        ("managed_recovery", "moved to the recovery folder"),
        ("windows_recycle_bin", "sent to the Windows Recycle Bin"),
        (None, "removed from the Library"),
    ],
)
def test_completion_describes_only_the_destination_in_the_removal_receipt(
    destination: str | None, description: str
) -> None:
    reported = {
        "files_restored": 1,
        "files_removed": 1,
        "files_repaired": 1,
        "duplicates_removal": (
            {"groups": [{"removed": [{"destination": destination}]}]} if destination else None
        ),
    }
    assert (
        flow.execute_outcome(reported)
        == f"1 copy restored · 1 copy {description} · 1 copy repaired"
    )


class _Service:
    """A stand-in automation service for the reviewed list."""

    def __init__(self) -> None:
        self.proposals = [dict(PROPOSAL, pattern="decoder_errors")]
        self.patterns_requested: list[str | None] = []
        self.list_requests: list[dict[str, Any]] = []
        self.preview_requests: list[dict[str, Any]] = []
        self.calls: list[str] = []
        self.executed: list[dict[str, Any]] = []

    def duplicates_reaudit_proposals(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append("list")
        self.list_requests.append(kwargs)
        states = kwargs.get("states")
        rows = [row for row in self.proposals if not states or row["state"] in states]
        verdicts = kwargs.get("verdicts")
        rows = [row for row in rows if not verdicts or row["verdict"] in verdicts]
        pattern = kwargs.get("pattern")
        self.patterns_requested.append(pattern)
        matching = [row for row in rows if not pattern or row["pattern"] == pattern]
        offset = kwargs.get("offset", 0)
        return {
            "proposals": matching[offset : offset + kwargs.get("limit", 200)],
            "total": len(matching),
            "pattern_counts": {"decoder_errors": len(rows)},
            "counts": {row["state"]: {row["verdict"]: 1} for row in self.proposals},
        }

    def propose_duplicates_reaudit(self, **_kwargs: Any) -> dict[str, Any]:
        self.calls.append("propose")
        return {"actionable": 1, "recorded": {"new": 0, "unchanged": 1}}

    def decide_duplicates_reaudit(self, *, keys: list[str], decision: str) -> dict[str, Any]:
        self.calls.append(f"decide:{decision}")
        for row in self.proposals:
            if row["key"] in keys:
                row["state"] = "approved" if decision == "approve" else "rejected"
        return {"decision": decision, "decided": len(keys), "refused": {}}

    def preview_duplicates_reaudit(self, **_kwargs: Any) -> dict[str, Any]:
        self.calls.append("preview")
        self.preview_requests.append(_kwargs)
        return {
            "confirmation_id": "c" * 64,
            "group_keys": ["run:dup-1"],
            "items": [PROPOSAL],
            "files_restored": 1,
            "files_removed": 1,
            "files_repaired": 1,
        }

    def execute_duplicates_reaudit(self, **kwargs: Any) -> dict[str, Any]:
        self.executed.append(kwargs)
        return {"files_restored": 1, "files_removed": 1, "files_repaired": 1}


def test_the_list_approves_and_carries_out_swaps(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    service = _Service()
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    confirmations: list[Any] = []

    def confirm(_parent: QWidget, spec: Any, **_options: object) -> bool:
        confirmations.append(spec)
        return True

    monkeypatch.setattr(dialog_module, "confirm_write", confirm)
    try:
        dialog = DuplicateSwapsDialog(window)
        qtbot.addWidget(dialog)
        dialog.show()
        dialog.refresh()
        qtbot.waitUntil(lambda: dialog.table.rowCount() == 1, timeout=5_000)
        assert dialog.table.item(0, 0).text() == "Waiting for review"
        assert dialog.table.horizontalHeaderItem(3).text() == "Remove from Library"
        approve = dialog.findChild(QPushButton, "duplicateSwapsApproveButton")
        apply = dialog.findChild(QPushButton, "duplicateSwapsApplyButton")
        assert approve is not None and apply is not None
        assert not approve.isEnabled()  # nothing selected
        assert apply.property("kind") == "write"
        assert "leave the Library" in apply.toolTip()
        dialog.table.selectRow(0)
        assert approve.isEnabled() and approve.text() == "Approve 1 swap"
        approve.click()
        qtbot.waitUntil(lambda: "decide:approve" in service.calls, timeout=5_000)
        qtbot.waitUntil(lambda: service.calls.count("list") >= 2, timeout=5_000)
        # The list read is still finishing when the call is seen: a click on the disabled
        # button would be ignored, so wait until the dialog is idle again.
        qtbot.waitUntil(apply.isEnabled, timeout=5_000)
        apply.click()
        qtbot.waitUntil(lambda: bool(service.executed), timeout=5_000)
        (spec,) = confirmations
        assert spec.title == "Carry out 1 swap"
        assert "Activity shows how to bring back" in spec.reversibility
        assert "library.duplicates.restore" not in spec.plain_text()
        assert "run id" not in spec.plain_text()
        assert service.executed[0]["confirmation_id"] == "c" * 64
        assert service.executed[0]["group_keys"] == ["run:dup-1"]
        assert service.executed[0]["approved"] is True
        find = dialog.findChild(QPushButton, "duplicateSwapsFindButton")
        assert find is not None
        qtbot.waitUntil(find.isEnabled, timeout=5_000)
        find.click()
        qtbot.waitUntil(lambda: "propose" in service.calls, timeout=5_000)
        dialog.shutdown()
    finally:
        window.close()


def test_past_removals_previews_the_first_swap_of_the_filtered_pattern(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    window._user_settings = window._user_settings.model_copy(
        update={"duplicate_copies_pattern_pilot_groups": 1}
    )
    service = _Service()
    service.proposals = [
        dict(
            PROPOSAL,
            key="run:skipped-outcome",
            verdict="different_recording",
            pattern="decoder_errors",
        ),
        dict(PROPOSAL, key="run:dup-1", pattern="decoder_errors"),
        dict(PROPOSAL, key="run:another-swap", pattern="decoder_errors"),
        dict(PROPOSAL, key="run:carried-out", pattern="decoder_errors", state="applied"),
    ]
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    confirmations: list[Any] = []

    def decline(_parent: QWidget, spec: Any, **_options: object) -> bool:
        confirmations.append(spec)
        return False

    monkeypatch.setattr(dialog_module, "confirm_write", decline)
    dialog = DuplicateSwapsDialog(window, embedded=True)
    qtbot.addWidget(dialog)
    try:
        dialog.refresh()
        qtbot.waitUntil(lambda: dialog.table.rowCount() == 3, timeout=5_000)
        dialog.verdict_filter.setCurrentIndex(1)
        qtbot.waitUntil(lambda: dialog.table.rowCount() == 2, timeout=5_000)
        dialog.reason_filter.setCurrentIndex(dialog.reason_filter.findData("decoder_errors"))
        qtbot.waitUntil(dialog.reason_filter.isEnabled, timeout=5_000)
        qtbot.waitUntil(dialog.pattern_apply_button.isEnabled, timeout=5_000)
        assert dialog.pilot.isChecked()
        assert dialog.table.horizontalHeaderItem(3).text() == "To recovery folder"
        assert "To recovery folder:" in dialog.table.item(0, 3).toolTip()
        assert "to the recovery folder" in dialog.pattern_apply_button.toolTip()
        dialog.pattern_apply_button.click()
        qtbot.waitUntil(lambda: bool(confirmations), timeout=5_000)
        assert service.list_requests[-1] == {
            "states": ["proposed", "approved", "failed"],
            "verdicts": ["swap", "album_swap"],
            "pattern": "decoder_errors",
            "offset": 0,
            "limit": 1,
        }
        # 0.8.61: the check reports reading past renames and stops with Stop.
        (request,) = service.preview_requests
        assert request["group_keys"] == ["run:dup-1"]
        assert callable(request["progress"]) and request["is_cancelled"]() is False
        assert len(confirmations) == 1
        assert service.executed == []
        assert "decide:approve" not in service.calls
    finally:
        dialog.shutdown()
        window.close()


def test_past_samples_offer_only_visible_waiting_swaps(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    received: list[list[str]] = []
    samples: list[tuple[str, bool]] = []
    services: list[object] = []

    def automation() -> object:
        service = SimpleNamespace(
            play_duplicate_swap_sample=lambda key, preferred, is_cancelled: samples.append(
                (key, preferred)
            )
        )
        services.append(service)
        return service

    def play_samples(keys: list[str], play: Any) -> None:
        received.append(keys)
        play(keys[0], False, lambda: False)
        play(keys[0], True, lambda: False)

    monkeypatch.setattr(window, "_create_ui_automation_service", automation)
    player = SimpleNamespace(
        status_changed=SimpleNamespace(connect=lambda _handler: None),
        play_swap_samples=play_samples,
    )
    monkeypatch.setattr(window, "_desktop_playback", lambda: player)
    dialog = DuplicateSwapsDialog(window, embedded=True)
    qtbot.addWidget(dialog)
    try:
        dialog.show_proposals(
            [
                dict(PROPOSAL, key="different", verdict="different_recording"),
                dict(PROPOSAL, key="applied", state="applied"),
                *(dict(PROPOSAL, key=f"waiting-{index}") for index in range(7)),
            ]
        )
        assert dialog.play_samples_button.isEnabled()
        dialog.play_samples_button.click()
        assert received == [[f"waiting-{index}" for index in range(5)]]
        assert samples == [("waiting-0", False), ("waiting-0", True)]
        assert len(services) == 1
        assert window._playback_surface == "past_removals"
        dialog.show_proposals([dict(PROPOSAL, key="applied", state="applied")])
        assert not dialog.play_samples_button.isEnabled()
        assert dialog.table.horizontalHeaderItem(3).text() == "Remove from Library"
        assert "Remove from Library:" in dialog.table.item(0, 3).toolTip()
    finally:
        dialog.shutdown()
        window.close()


def test_the_duplicates_more_menu_opens_the_list(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    opened: list[bool] = []
    monkeypatch.setattr(window.shell, "open_duplicate_swaps", lambda: opened.append(True))
    try:
        window.look_alikes_controller._open_duplicate_tool("past_removals")
        assert opened == [True]
    finally:
        window.close()


def test_playlist_repair_from_duplicates_previews_and_confirms_the_same_plan(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.ui.lazy_pages import Workspace, build_page

    from beatneat.ui import duplicate_maintenance_dialog as maintenance

    class RepairService:
        def __init__(self) -> None:
            self.executed: list[str] = []
            self.undone: list[str] = []

        def preview_duplicate_removal_playlist_repair(self) -> dict[str, Any]:
            return {
                "confirmation_id": "a" * 64,
                "counts": {"stale_entries": 1, "playlists": 1, "replace": 1},
                "items": [
                    {
                        "playlist_title": "Sample playlist",
                        "position": 2,
                        "removed_path": "M:/Music/Removed.mp3",
                        "target_path": "M:/Music/Kept.mp3",
                    }
                ],
            }

        def execute_duplicate_removal_playlist_repair(self, **arguments: Any) -> dict[str, Any]:
            self.executed.append(arguments["confirmation_id"])
            return {
                "counts": {"replaced": 1},
                "undo": {"available": True, "operation_id": "b" * 32},
            }

        def undo_duplicate_removal_playlist_repair(self, operation_id: str) -> dict[str, Any]:
            self.undone.append(operation_id)
            return {"counts": {"undone": 1}}

    window = _window(qtbot, tmp_path)
    build_page(window, Workspace.DUPLICATES)
    service = RepairService()
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    monkeypatch.setattr(
        window.look_alikes_controller, "_duplicate_write_refusal", lambda *_a, **_k: None
    )
    prompts: list[str] = []

    def confirm(_parent: QWidget, spec: Any, **_options: object) -> bool:
        prompts.append(spec.title)
        return len(prompts) > 1

    monkeypatch.setattr(maintenance, "confirm_write", confirm)
    try:
        action = next(
            entry
            for entry in window.duplicates_workspace.more_menu.actions()
            if entry.objectName() == "duplicatesRepairPlaylistsAction"
        )
        action.trigger()
        dialog = window.findChild(maintenance.DuplicateMaintenanceDialog)
        assert dialog is not None
        qtbot.waitUntil(lambda: dialog.apply_button.isVisible(), timeout=5_000)
        assert "Sample playlist #2" in dialog.details.toPlainText()
        assert not prompts and not service.executed
        dialog.apply_button.click()
        assert prompts == ["Repair 1 playlist entry"] and not service.executed
        dialog.apply_button.click()
        qtbot.waitUntil(lambda: dialog.undo_button.isVisible(), timeout=5_000)
        assert service.executed == ["a" * 64]
        dialog.undo_button.click()
        qtbot.waitUntil(lambda: dialog.undo_button.isHidden(), timeout=5_000)
        assert service.undone == ["b" * 32]
        dialog.reject()
    finally:
        window.close()


def test_past_removals_tab_confirms_a_selected_swap_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.ui.lazy_pages import Workspace, build_page

    window = _window(qtbot, tmp_path)
    build_page(window, Workspace.DUPLICATES)
    service = _Service()
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    confirmations: list[Any] = []

    def confirm(_parent: QWidget, spec: Any, **_options: object) -> bool:
        confirmations.append(spec)
        return True

    monkeypatch.setattr(dialog_module, "confirm_write", confirm)
    try:
        window.navigation.setCurrentRow(Workspace.DUPLICATES)
        workspace = window.duplicates_workspace
        workspace.tabs.setCurrentIndex(1)
        dialog = window.shell._embedded_swaps
        assert dialog is not None
        qtbot.waitUntil(lambda: dialog.table.rowCount() == 1, timeout=5_000)
        assert workspace.tabs.tabText(1) == "Past removals  1"
        reason = dialog.reason_filter.findData("decoder_errors")
        assert dialog.reason_filter.itemText(reason) == "Fewer decoder errors (1)"
        dialog.reason_filter.setCurrentIndex(reason)
        qtbot.waitUntil(lambda: "decoder_errors" in service.patterns_requested, timeout=5_000)
        qtbot.waitUntil(lambda: dialog.reason_filter.isEnabled(), timeout=5_000)
        assert dialog.reason_filter.currentData() == "decoder_errors"
        assert dialog.approve_button.isHidden()
        assert not dialog.apply_button.isEnabled()
        dialog.table.selectRow(0)
        dialog.apply_button.click()
        qtbot.waitUntil(lambda: bool(service.executed), timeout=5_000)
        assert len(confirmations) == 1
        assert "decide:approve" not in service.calls
        assert service.executed[0]["confirm_review"] is True
        assert service.executed[0]["group_keys"] == ["run:dup-1"]
    finally:
        window.close()


def test_swap_list_restores_page_size_and_uses_filtered_total(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QComboBox, QLabel, QToolButton

    from beatneat.ui.page_controls import PageControls

    window = _window(qtbot, tmp_path)
    service = _Service()
    service.proposals = [dict(PROPOSAL, key=f"run:swap-{index}") for index in range(51)]
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)

    def open_dialog() -> DuplicateSwapsDialog:
        dialog = DuplicateSwapsDialog(window)
        dialog.show()
        dialog.refresh()
        return dialog

    dialog = open_dialog()
    pager = dialog.findChild(PageControls)
    picker = pager.findChild(QComboBox)
    label = pager.findChild(QLabel, "pageControlsStatus")
    qtbot.waitUntil(lambda: pager.isEnabled() and dialog.table.rowCount() == 51)
    picker.setCurrentIndex(picker.findData(25))
    qtbot.waitUntil(lambda: pager.isEnabled() and label.text() == "Page 1 of 3")
    pager.findChild(QToolButton, "pageControlsLast").click()
    qtbot.waitUntil(lambda: pager.isEnabled() and label.text() == "Page 3 of 3")
    assert service.list_requests[-1]["limit"] == 25
    assert service.list_requests[-1]["offset"] == 50
    dialog.table.selectRow(0)
    assert dialog.selected_proposals()[0]["key"] == "run:swap-50"
    dialog.close()

    reopened = open_dialog()
    qtbot.waitUntil(lambda: reopened.table.rowCount() == 25)
    assert reopened.findChild(PageControls).findChild(QComboBox).currentData() == 25
    reopened.close()
    window.close()
