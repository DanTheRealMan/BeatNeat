"""Only the current ticks can reach a confirmed duplicate removal."""

from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from tests.ui.test_t1090_duplicates import Comparison, _open
from tests.ui.test_v08xl_duplicates_refresh import COMPILATION, DOWNLOAD, KEPT
from tests.ui.test_v08xl_duplicates_refresh import window as window

from beatneat.ui.duplicate_step_keys import step_sequences
from beatneat.ui.duplicates_controller import _matches_ticks, _Plan, _save_survivors
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_confirmation import StructuredWriteDialog


class Copies(Comparison):
    def __init__(self) -> None:
        super().__init__(1)
        self.extra = ""
        self.remember_duplicate_exclusion = Mock(return_value={"id": "saved"})
        self.duplicate_exclusion_evidence = Mock(side_effect=self._read)

    def _read(self, *, paths: list[Path]) -> tuple[str, ...]:
        # Only before the removal: these copies are gone after it.
        assert not hasattr(self, "options")
        return tuple(path.name for path in paths)

    def preview_duplicate_copies_removal(self, **options: Any) -> dict[str, Any]:
        paths = [path for path in options["paths"] if path not in options.get("kept_paths", [])]
        result = super().preview_duplicate_copies_removal(**{**options, "paths": paths})
        if self.extra and options.get("recovery_capacity", True):
            result["groups"][0]["remove_paths"].append(self.extra)
            result["files_removed"] += 1
            result["removal_destinations"][self.extra] = "windows_recycle_bin"
        return result

    def execute_duplicate_copies_removal(self, **options: Any) -> dict[str, Any]:
        self.options = options
        paths = [path for path in options["paths"] if path not in options.get("kept_paths", [])]
        return super().execute_duplicate_copies_removal(**{**options, "paths": paths})


@pytest.fixture
def copies(window: MainWindow, qtbot: Any) -> Copies:
    service = Copies()
    _open(window, qtbot, service)
    controller = window.duplicates_controller
    controller._hooks = replace(
        controller._hooks, ensure_removal_location=lambda _: True, confirm=Mock(return_value=True)
    )
    return service


def test_an_unticked_file_in_the_preview_stops_removal(window, copies, qtbot):
    controller = window.duplicates_controller
    controller.set_remove(COMPILATION, False)
    copies.extra = COMPILATION
    controller.remove()
    qtbot.waitUntil(lambda: not controller.busy())
    assert not any(kind == "execute" for kind, _ in copies.calls)
    controller._hooks.confirm.assert_not_called()


def test_the_last_copy_cannot_go_even_if_the_preview_names_it(window, copies, qtbot):
    copies.extra = KEPT
    controller = window.duplicates_controller
    controller.remove()
    qtbot.waitUntil(lambda: not controller.busy())
    assert not any(kind == "execute" for kind, _ in copies.calls)
    controller._hooks.confirm.assert_not_called()


def test_changing_a_tick_and_back_during_approval_voids_that_approval(window, copies, qtbot):
    controller = window.duplicates_controller

    def answer(_spec):
        assert _spec.revise_label == "Change the list"
        dialog = StructuredWriteDialog(_spec, window)
        qtbot.addWidget(dialog)
        dialog.show()
        dialog.panel.revise_button.click()
        assert not dialog.isVisible()
        assert dialog.result() == dialog.DialogCode.Rejected
        # Even a late positive reply must not authorise a changed selection.
        controller.set_remove(DOWNLOAD, False)
        controller.set_remove(DOWNLOAD, True)
        return True

    controller._hooks = replace(controller._hooks, confirm=answer)
    controller.remove()
    qtbot.waitUntil(lambda: not controller.busy())
    assert not any(kind == "execute" for kind, _ in copies.calls)
    controller._hooks = replace(controller._hooks, confirm=Mock(return_value=True))
    controller.remove()
    qtbot.waitUntil(lambda: not controller.busy())
    controller._hooks.confirm.assert_called_once()
    assert set(copies.options["paths"]) == {Path(KEPT), Path(COMPILATION), Path(DOWNLOAD)}


def test_tick_in_three_places_and_remember_only_survivors(window, copies, qtbot):
    controller = window.duplicates_controller
    comparison = window.duplicates_workspace.comparison
    table = comparison.copy_table
    assert table.cellWidget(0, 1).text() == "Keep"
    tick = table.cellWidget(1, 1)
    assert tick.isChecked() and "ticked" in tick.accessibleName()
    tick.click()
    assert not comparison.why.removed_rows[0].tick.isChecked()
    assert not comparison.cards[1].remove_check.isChecked()
    assert table.cellWidget(1, 1).text() == "Keep"
    assert comparison.view.bytes_freed == 7_100_000
    assert comparison.remove_button.text() == "Remove 1 copy…"
    assert comparison.remember.isChecked()
    comparison.why.removed_rows[0].tick.click()
    assert table.cellWidget(1, 1).isChecked()
    comparison.cards[1].remove_check.click()
    table.sortItems(1, Qt.SortOrder.DescendingOrder)
    assert table.cellWidget(0, 1).path == DOWNLOAD
    assert table.cellWidget(0, 1).isChecked()
    controller.remove()
    qtbot.waitUntil(lambda: not controller.busy())
    assert copies.options["kept_paths"] == [Path(COMPILATION)]
    assert set(copies.options["paths"]) - set(copies.options["kept_paths"]) == {
        Path(KEPT),
        Path(DOWNLOAD),
    }
    copies.remember_duplicate_exclusion.assert_called_once_with(
        paths=[Path(KEPT), Path(COMPILATION)],
        kept_paths=[Path(COMPILATION)],
        gone=(Path(DOWNLOAD).name,),
    )


@pytest.mark.parametrize("remember", [True, False])
def test_keep_all_without_file_changes(window, copies, qtbot, remember):
    controller = window.duplicates_controller
    controller._hooks = replace(controller._hooks, remember_exclusions=lambda: remember)
    comparison = window.duplicates_workspace.comparison
    table = comparison.copy_table
    for row in (2, 1):
        table.setCurrentCell(row, 0)
        qtbot.keyClick(table, Qt.Key.Key_Space)
    assert comparison.remember.isChecked() == remember
    assert comparison.remove_button.text() == "Keep all 3 files"
    assert comparison.remove_button.isEnabled()
    assert "nothing to remove" in window.duplicates_workspace.copy_count.text()
    comparison.remove_button.click()
    qtbot.waitUntil(lambda: not controller.busy())
    assert copies.remember_duplicate_exclusion.call_count == int(remember)
    assert not hasattr(copies, "options")
    controller._hooks.confirm.assert_not_called()


def test_preview_in_flight_and_step_shortcuts(window, copies, qtbot):
    controller = window.duplicates_controller
    controller.remove()
    controller.set_remove(DOWNLOAD, False)
    qtbot.waitUntil(lambda: not controller.busy())
    controller._hooks.confirm.assert_not_called()
    controller._hooks = replace(controller._hooks, play=Mock())
    controller.start_step()
    comparison = window.duplicates_workspace.comparison
    comparison.copy_table.setCurrentCell(2, 0)
    keys = dict(step_sequences())
    controller.step_action(keys["Space"])
    controller._hooks.play.assert_called_once()
    assert not comparison.copy_table.cellWidget(2, 1).isChecked()
    controller.step_action(keys["T"])
    assert comparison.copy_table.cellWidget(2, 1).isChecked()


def test_album_ticks_stay_together(window, copies, qtbot):
    controller = window.duplicates_controller
    first = controller._items[0]
    first.update(album_cluster_id="album", album_rule="whole_album")
    sibling = {
        **first,
        "group_id": "other",
        "members": [
            {**member, "path": "Second/" + Path(member["path"]).name} for member in first["members"]
        ],
    }
    controller._items.append(sibling)
    controller._show(first["group_id"])
    comparison = window.duplicates_workspace.comparison
    assert comparison.album_table.rowCount() == 4
    comparison.album_table.cellWidget(3, 1).click()
    assert all(not comparison.album_table.cellWidget(row, 1).isChecked() for row in range(4))
    assert controller._plan_for(first["group_id"]) is None
    assert controller._plan_for("other") is None
    comparison.album_table.cellWidget(0, 1).click()
    assert controller._plan_for("other") is not None


def test_failed_or_partial_removal_never_saves_a_decision():
    plan = _Plan(
        (KEPT, COMPILATION, DOWNLOAD),
        None,
        None,
        checked=(DOWNLOAD,),
        kept=(COMPILATION,),
        remember=True,
    )
    service = Mock()
    receipt = {"status": "removed", "removed": [{"path": DOWNLOAD}]}
    for result in (
        {"status": "partial", "groups": [receipt]},
        {"status": "completed", "groups": []},
        {"status": "completed", "files_failed": 1, "groups": [receipt]},
    ):
        _save_survivors(service, result, [plan], [()])
    service.remember_duplicate_exclusion.assert_not_called()


def test_only_the_listed_ticks_with_a_survivor_match():
    plan = _Plan(
        (KEPT, COMPILATION, DOWNLOAD), None, None, checked=(DOWNLOAD,), kept=(COMPILATION,)
    )
    group = {"kept_paths": [KEPT, COMPILATION], "remove_paths": [DOWNLOAD]}
    preview = {"groups": [group], "files_removed": 1}
    assert _matches_ticks(preview, [plan])
    for changed in (
        {"kept_paths": []},
        {"kept_paths": [DOWNLOAD]},
        {"remove_paths": [COMPILATION]},
        {"remove_paths": [DOWNLOAD, DOWNLOAD]},
        {"members": [{"path": DOWNLOAD, "kept": True}]},
    ):
        assert not _matches_ticks({**preview, "groups": [{**group, **changed}]}, [plan])


def test_preview_cannot_borrow_the_survivor_of_another_song():
    first = _Plan((KEPT, DOWNLOAD), None, None, checked=(DOWNLOAD,))
    second = _Plan(("Music/Two.mp3", "Copy/Two.mp3"), None, None, checked=("Copy/Two.mp3",))
    preview = {
        "groups": [
            {"kept_path": KEPT, "remove_paths": [DOWNLOAD]},
            {"kept_path": KEPT, "remove_paths": ["Copy/Two.mp3"]},
        ],
        "files_removed": 2,
    }
    assert not _matches_ticks(preview, [first, second])
