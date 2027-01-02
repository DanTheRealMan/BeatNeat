"""A keeper preference survives either way back, including a fresh window."""

from datetime import UTC, datetime
from typing import Any

import pytest
from tests.ui.test_t1090_duplicates import Comparison, _open
from tests.ui.test_v08xl_duplicates_refresh import COMPILATION, KEPT, RUN_ID, _group
from tests.ui.test_v08xl_duplicates_refresh import window as window

from beatneat.application.home_overview import RecentChange
from beatneat.ui.duplicates_presenter import trash_label
from beatneat.ui.main_window import MainWindow


@pytest.mark.parametrize("activity", [True, False])
def test_undo_recompare_and_remove_again_keep_my_copy(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, activity: bool
) -> None:
    service = Comparison(1)
    _open(window, qtbot, service)
    controller = window.duplicates_controller
    comparison = window.duplicates_workspace.comparison
    controller.choose_keep(COMPILATION)
    qtbot.waitUntil(lambda: not controller.busy())
    service.total = 0
    controller._removed(
        _group()["group_id"],
        {
            "files_removed": 1,
            "run_id": RUN_ID,
            "groups": [{"status": "removed", "removed": [{"path": KEPT}]}],
        },
    )
    qtbot.waitUntil(lambda: not controller.busy())
    if activity:
        operation = "a" * 32
        now = datetime.now(UTC)
        change = RecentChange("duplicate_removal", False, "recovery", (operation,), 1, 0, now, now)
        rows = [{"operation_id": operation, "path": KEPT, "size_bytes": 10}]
        delete = window.library_delete_controller
        delete.remember_restorable([operation], {operation: KEPT})

        class Restore:
            def preview_recovery_restore(self, **options: Any) -> dict[str, Any]:
                return {"confirmation_id": "preview", "restorable": rows}

            def execute_recovery_restore(self, **options: Any) -> dict[str, Any]:
                service.total = 1
                return {"restored": rows, "failed": []}

        monkeypatch.setattr(window, "_automation_service_for_window", Restore)
        monkeypatch.setattr(
            "beatneat.ui.library_delete_controller.confirm_write", lambda *_a, **_kw: True
        )
        route = window.shell.undo_route(change)
        assert route is not None
        route()
        qtbot.waitUntil(lambda: service.total == 1 and not delete.job.active())
    else:
        controller.restore(RUN_ID)
    qtbot.waitUntil(lambda: not controller.busy())
    controller.refresh()
    qtbot.waitUntil(lambda: not controller.busy())
    assert comparison.cards[0].copy.path == COMPILATION
    assert "Keep a different copy" in comparison.note_label.text()
    controller.remove()
    qtbot.waitUntil(lambda: any(key == "execute" for key, _ in service.calls))
    execute = next(args for key, args in service.calls if key == "execute")
    assert str(next(iter(execute["keep"].values()))).replace(chr(92), "/") == COMPILATION
    qtbot.waitUntil(lambda: not controller.busy())


def test_fresh_window_reads_and_can_release_the_choice(window: MainWindow, qtbot: Any) -> None:
    from tests.ui.test_v08xl_duplicates_refresh import build_page

    from beatneat.ui.navigation_map import Workspace

    _open(window, qtbot, Comparison(1))
    window.duplicates_controller.choose_keep(COMPILATION)
    qtbot.waitUntil(lambda: not window.duplicates_controller.busy())
    window.close()
    for expected in (COMPILATION, KEPT):
        again = MainWindow(window._session_factory, user_settings=window._user_settings)
        qtbot.addWidget(again)
        build_page(again, Workspace.DUPLICATES)
        _open(again, qtbot, Comparison(1))
        comparison = again.duplicates_workspace.comparison
        assert comparison.cards[0].copy.path == expected
        if expected == COMPILATION:
            next(
                a
                for a in comparison.keep_menu.actions()
                if a.objectName() == "duplicatesKeepRankedAction"
            ).trigger()
        qtbot.waitUntil(lambda again=again: not again.duplicates_controller.busy())
        again.close()


def test_conflicting_preview_never_reaches_confirmation(window: MainWindow, qtbot: Any) -> None:
    service = Comparison(1)
    _open(window, qtbot, service)
    controller = window.duplicates_controller
    controller.choose_keep(COMPILATION)
    qtbot.waitUntil(lambda: not controller.busy())
    assert controller.protected_removal({"groups": [{"remove_paths": [COMPILATION]}]})
    assert not controller.protected_removal({"groups": [{"remove_paths": [KEPT]}]})


def _event(window: MainWindow, key: str, path: str, **details: Any) -> None:
    from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

    store = DuplicateRecoveryEventStore(window._session_factory)
    for event in ("STARTED", "COMPLETED"):
        store.append(
            operation_id=key * 32,
            transaction_kind=(
                "duplicate_restore" if "parent_operation_id" in details else "library_delete"
            ),
            event_type=event,
            source_path=path,
            message="Test",
            details={"path": path, **details},
        )


def _receipt(tmp_path, key):
    from hashlib import sha256

    path = tmp_path / key
    path.write_bytes(b"copy")
    return dict(recovery_path=str(path), size_bytes=4, recovery_sha256=sha256(b"copy").hexdigest())


def test_last_and_past_removals_follow_journal_not_suggestions(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _event(window, "a", "M:/Bird.mp3", duplicate_run_id="first", destination="windows_recycle_bin")
    for key, name in (("b", "Sun"), ("c", "Moon")):
        _event(
            window,
            key,
            f"M:/{name}.mp3",
            duplicate_run_id="second",
            destination="managed_recovery",
            **_receipt(tmp_path, key),
        )
    _event(window, "d", "M:/Other.mp3", destination="managed_recovery")
    _open(window, qtbot, Comparison(0))
    page = window.duplicates_workspace
    assert "2 copies" in page.last_removal.text()
    assert not page.last_undo.isHidden()
    calls = []
    monkeypatch.setattr(
        window.library_delete_controller,
        "undo_library_removal",
        lambda ops, **kwargs: calls.append((ops, kwargs)),
    )
    page.last_undo.click()
    assert set(calls[0][0]) == {"b" * 32, "c" * 32}
    assert calls[0][1]["duplicate_copies"]
    table = page.removals.table
    assert table.rowCount() == 2
    assert "Sun" in table.item(0, 1).text() and "Moon" in table.item(0, 1).text()
    assert trash_label() in table.item(1, 3).text()
    for key, old, name in (("e", "b", "Sun"), ("f", "c", "Moon")):
        _event(window, key, f"M:/{name}.mp3", parent_operation_id=old * 32)
        window.duplicates_controller.refresh_after_copies_changed()
        qtbot.waitUntil(lambda: not window.duplicates_controller.busy())
        if key == "e":
            page.last_undo.click()
            assert calls[-1][0] == ("c" * 32,)
    assert page.last_undo.isHidden()
    assert "Restored" in table.item(0, 3).text()


def test_empty_history_explains_what_will_appear(window: MainWindow, qtbot: Any) -> None:
    _open(window, qtbot, Comparison(0))
    assert "Undo" in window.duplicates_workspace.removals.empty.text()


def test_held_groups_and_read_only_are_explained(window: MainWindow, qtbot: Any) -> None:
    from dataclasses import replace

    service = Comparison(2)
    controller = window.duplicates_controller
    _open(window, qtbot, service)
    page = window.duplicates_workspace
    patterns = page.patterns
    patterns.set_counts(
        [dict(id="bitrate", label="Quality", rule="", groups=9, removable_groups=2)],
        None,
        pilot_count=10,
        stale=False,
    )
    assert patterns.rail.item(0).text().endswith("2")
    assert "Nothing to remove" in patterns.subset_buttons["kept"].text()
    controller._hooks = replace(
        controller._hooks, write_refusal=lambda *_a, **_k: "Read-only window"
    )
    controller._show(_group()["group_id"])
    assert not page.comparison.remove_button.isEnabled()
    assert "Read-only" in page.comparison.note_label.text()
    assert not patterns.action_bar.more_button.isVisibleTo(page)


def test_album_settings(window: MainWindow, qtbot: Any) -> None:
    from tests.ui.test_v08xl_duplicates_refresh import _whole_album_group

    service = Comparison(1)
    service.groups = [_whole_album_group()]
    service.groups[0]["removable"] = False
    _open(window, qtbot, service)
    assert not window.duplicates_workspace.comparison.album_settings.isHidden()


def test_undo_fits_and_confirmation_uses_the_recovery_unit(
    window: MainWindow, qtbot: Any, tmp_path
) -> None:
    from beatneat.ui.duplicates_controller import removal_confirmation

    _event(
        window,
        "a",
        "M:/Sun.mp3",
        duplicate_run_id="one",
        destination="managed_recovery",
        **_receipt(tmp_path, "a"),
    )
    _open(window, qtbot, Comparison(0))
    page = window.duplicates_workspace
    assert not page.last_removal.wordWrap()
    button = page.removals.table.cellWidget(0, 4)
    assert page.removals.table.columnWidth(4) >= button.sizeHint().width()
    spec = removal_confirmation(
        {
            "files_removed": 2,
            "bytes_freed": 11520000,
            "recovery_capacity": {"allowed": True, "message": "11.0 MiB"},
        }
    )
    assert "11,520,000 bytes" in spec.summary and "11.0 MiB" in spec.summary


def test_no_matches_keeps_filter_and_names_hidden_groups(window, qtbot):
    class Filtered(Comparison):
        def audit_duplicate_copies(self, **options):
            result = super().audit_duplicate_copies(**options)
            result["summary"]["patterns"][0].update(groups=9, removable_groups=2)
            if "many_copies" in options.get("subsets", ()):
                result.update(items=[], matching=0)
            return result

    _open(window, qtbot, Filtered(2))
    page = window.duplicates_workspace
    chip = page.patterns.subset_buttons["many_copies"]
    assert page.patterns.rail.item(0).text().endswith("2")
    chip.click()
    qtbot.waitUntil(lambda: page.group_model.rowCount() == 0)
    assert "hide 2 groups" in page.comparison.empty_label.text()
    assert chip.text().replace("&", "") in page.comparison.empty_label.text()
    assert not page.comparison.clear_filters.isHidden()
    page.comparison.clear_filters.click()
    assert not page.patterns.has_filters()
    qtbot.waitUntil(lambda: page.group_model.rowCount() == 1)
    assert page.comparison.clear_filters.isHidden()


def test_partial_restore_counts_only_remaining_undo_candidates(window):
    from beatneat.db.duplicate_removal_history import Removal
    from beatneat.ui.duplicate_history_view import location

    row = Removal(datetime.now(UTC), ("Song",), 10, {"one": "a", "two": "b"}, 1, 7)
    history = window.duplicates_workspace.removals
    history.show_rows([row], False, 0)
    assert "7" in location(row) and "2" in location(row)
    assert history.table.cellWidget(0, 4).text() == "Undo the other 2…"
