"""One current comparison after removing or restoring duplicate copies."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import Mock

import pytest
from tests.ui.test_v08xl_duplicates_refresh import DOWNLOAD, KEPT, RUN_ID, FakeService, _group
from tests.ui.test_v08xl_duplicates_refresh import window as window

from beatneat.application.home_overview import RecentChange
from beatneat.ui.duplicates_controller import removal_confirmation
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


class Comparison(FakeService):
    """One visible row, with the unfiltered count in the comparison's summary."""

    def __init__(self, total: int) -> None:
        super().__init__([_group()])
        self.total = total
        self.restored = 1
        self.paused = False

    def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("audit", options))
        return {
            "compared": True,
            "items": self.groups if self.total else [],
            "matching": self.total,
            "summary": {
                "patterns": [{"id": "exact", "label": "Exact", "groups": self.total, "rule": ""}]
            },
            "checkpoint": {"exists": self.paused, "can_continue": self.paused},
        }

    def restore_duplicate_copies(self, run_id: str, **_options: Any) -> dict[str, Any]:
        self.calls.append(("restore", {"run_id": run_id}))
        self.total += self.restored
        if not self.restored:
            return {"restored_count": 0, "recycle_bin": [KEPT]}
        return {"restored_count": self.restored}

    def audits(self) -> list[str]:
        return [options["patterns"] for kind, options in self.calls if kind == "audit"]


def _open(window: MainWindow, qtbot: Any, service: Comparison) -> None:
    controller = window.duplicates_controller
    controller._hooks = replace(
        controller._hooks,
        persistent_compare=True,
        service_factory=lambda: service,
        write_refusal=lambda *_args, **_options: None,
        confirm=lambda _spec: True,
        after_write=lambda: None,
    )
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    qtbot.waitUntil(lambda: not controller.busy())
    assert service.audits() == ["saved"]


def _counts(window: MainWindow, groups: int, past: int = 0) -> None:
    workspace = window.duplicates_workspace
    assert workspace.patterns.rail.item(0).text().split() == ["All", "waiting", str(groups)]
    assert window.tools_wiring._duplicate_counts == (groups, past)
    assert window.navigation_rail.overlays[Workspace.DUPLICATES].count == groups + past


def test_the_batch_result_opens_the_whole_list(window: MainWindow, qtbot: Any) -> None:
    from PySide6.QtWidgets import QPlainTextEdit

    _open(window, qtbot, Comparison(1))
    files = [f"Album/Song {n}.mp3" for n in range(7)]
    batch = {"groups": [{"removed": [{"path": name} for name in files]}]}
    outcome = {"files_removed": 7, "batches": [batch]}
    # The page itself shows its last removal. A message comes only when a file stayed.
    window.duplicates_controller._pattern_removed(outcome)
    assert window.shell.toast_host.toasts == ()
    window.duplicates_controller._pattern_removed({**outcome, "files_failed": 1})
    toast = window.shell.toast_host.toasts[-1].message
    assert "and 2 more" in toast.detail
    assert toast.view is not None
    toast.view()
    shown = window.findChild(QPlainTextEdit, "duplicateResultFiles")
    assert shown is not None and shown.toPlainText().splitlines() == files
    shown.window().close()
    qtbot.waitUntil(lambda: not window.duplicates_controller.busy())


def test_removal_recounts_the_saved_patterns_instead_of_the_visible_page(
    window: MainWindow, qtbot: Any
) -> None:
    service = Comparison(5)
    _open(window, qtbot, service)
    controller = window.duplicates_controller
    window.tools_wiring.update_duplicate_past_count(2)
    _counts(window, 5, 2)
    group = _group()["group_id"]
    for remaining in (4, 0):
        service.total = remaining
        controller._removed(
            group,
            {
                "files_removed": 1,
                "groups": [{"group_id": group, "status": "removed", "removed": [{"path": KEPT}]}],
            },
        )
        qtbot.waitUntil(lambda: not controller.busy())
        _counts(window, remaining, 2)
    assert service.audits().count("compare") == 2


def test_a_menu_read_started_before_the_new_count_only_supplies_past_removals(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = window.tools_wiring
    monkeypatch.setattr(tools._duplicate_menu_runner, "start", lambda phase, _read: True)
    tools.refresh_duplicates_menu()
    tools.update_duplicate_group_count(4)
    tools._on_duplicate_menu_read("duplicates menu", (5, 2))
    assert tools._duplicate_counts == (4, 2)


def test_activity_undo_refreshes_once_for_the_batch(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Comparison(0)
    _open(window, qtbot, service)
    operations = {"a" * 32: KEPT, "b" * 32: "M:/Music/Second.mp3"}
    delete = window.library_delete_controller
    delete.remember_restorable(operations, operations)
    now = datetime.now(UTC)
    change = RecentChange("duplicate_removal", False, "recovery", tuple(operations), 2, 0, now, now)
    rows = [
        {"operation_id": key, "path": path, "size_bytes": 10} for key, path in operations.items()
    ]

    class Restore:
        def preview_recovery_restore(self, **_options: Any) -> dict[str, Any]:
            return {"confirmation_id": "preview", "restorable": rows}

        def execute_recovery_restore(self, **_options: Any) -> dict[str, Any]:
            service.total = 2
            return {"restored": rows, "failed": []}

    monkeypatch.setattr(window, "_automation_service_for_window", Restore)
    monkeypatch.setattr(
        "beatneat.ui.library_delete_controller.confirm_write", lambda *_a, **_kw: True
    )
    route = window.shell.undo_route(change)
    assert route is not None
    route()
    qtbot.waitUntil(lambda: service.total == 2 and not delete.job.active())
    qtbot.waitUntil(lambda: not window.duplicates_controller.busy())
    _counts(window, 2)
    assert service.audits().count("compare") == 1


def test_notification_undo_during_a_saved_read_refreshes_when_it_ends(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Comparison(0)
    _open(window, qtbot, service)
    controller = window.duplicates_controller
    started, release = Event(), Event()
    audit = service.audit_duplicate_copies

    def slow(**options: Any) -> dict[str, Any]:
        result = audit(**options)
        if options["patterns"] == "saved":
            started.set()
            release.wait(10)
        return result

    monkeypatch.setattr(service, "audit_duplicate_copies", slow)
    controller._read_saved_filters()
    try:
        qtbot.waitUntil(started.is_set)
        controller.restore(RUN_ID)
        qtbot.waitUntil(lambda: service.total == 1 and not controller.write_running())
    finally:
        release.set()
    qtbot.waitUntil(lambda: not controller.busy())
    _counts(window, 1)
    assert service.audits().count("compare") == 1


def test_undo_names_the_playlist_it_left_as_it_is(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.10: the copies are back, a playlist that something else changed is not touched."""

    service = Comparison(0)
    _open(window, qtbot, service)
    controller = window.duplicates_controller
    said: list[str] = []
    controller._hooks = replace(
        controller._hooks, announce=lambda title, detail="", **_more: said.append(detail)
    )
    left = {"path": "C:/Music/Evening.m3u8", "code": "playlist_changed", "message": "changed"}

    def restore(_run_id: str) -> dict[str, Any]:
        rows = [{"path": KEPT, "playlists_left": [left]}, {"path": KEPT, "playlists_left": [left]}]
        return {"restored_count": 2, "restored": rows}

    monkeypatch.setattr(service, "restore_duplicate_copies", restore)
    controller.restore(RUN_ID)
    qtbot.waitUntil(lambda: bool(said) and not controller.busy())
    assert "1 playlist stays as it is now, without this change:" in said[0]
    assert "Evening.m3u8: it was changed by something else since." in said[0]
    assert "Afterglow.mp3" in said[0]


def test_recycle_only_undo_does_not_replace_a_comparison(window: MainWindow, qtbot: Any) -> None:
    service = Comparison(0)
    _open(window, qtbot, service)
    service.restored = 0
    window.duplicates_controller.restore(RUN_ID)
    qtbot.waitUntil(lambda: not window.duplicates_controller.busy())
    assert service.audits() == ["saved"]


def test_saving_recovery_ignores_an_old_plan_for_the_same_selection(
    window: MainWindow, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Comparison(1)
    _open(window, qtbot, service)
    controller = window.duplicates_controller
    group = _group()["group_id"]
    qtbot.waitUntil(lambda: group in controller._plans)
    qtbot.waitUntil(lambda: not controller.busy())
    started, release = Event(), Event()
    preview = service.preview_duplicate_copies_removal

    def slow(**options: Any) -> dict[str, Any]:
        if not started.is_set():
            started.set()
            release.wait(10)
            return {"refused": [{"group_id": group}], "old": True}
        return {**preview(**options), "new": True}

    monkeypatch.setattr(service, "preview_duplicate_copies_removal", slow)
    controller._read_selected_details()
    try:
        qtbot.waitUntil(started.is_set)
        settings = window._user_settings.model_copy(
            update={"backup_directory": str(tmp_path / "new")}
        )
        window.settings_form._apply_changed_settings(
            settings, ["backup_directory"], previous_cache_ttl=None
        )
        assert group not in controller._plans
    finally:
        release.set()
    qtbot.waitUntil(lambda: controller._plans.get(group) is not None)
    assert controller._plans[group].preview.get("new")
    assert window.duplicates_workspace.comparison.remove_button.isEnabled()


def test_removal_reports_only_plex_changes_the_receipt_confirms(window: MainWindow) -> None:
    controller = window.duplicates_controller
    announce = Mock()
    controller._hooks = replace(controller._hooks, announce=announce, after_write=lambda: None)
    done = {"group_id": "one", "status": "removed", "removed": [{"path": KEPT}]}
    blocked = {"group_id": "two", "status": "user_data_carry_failed", "removed": []}
    result = {"files_removed": 1, "groups": [done, blocked]}

    def detail(**extra: Any) -> str:
        controller._removed("one", {**result, **extra})
        return str(announce.call_args.args[1])

    assert "Plex" not in detail()
    assert "Plex" not in detail(user_data_carry={"status": "off", "carries": []})
    carried = {"group_id": "one", "state": "CARRIED", "applied": {"plays_added": 3}}
    assert "Plex" not in detail(
        user_data_carry={
            "carries": [
                {**carried, "state": "PARTIAL"},
                {**carried, "group_id": "two"},
                {"group_id": "two", "state": "FAILED", "compensation": ["undone"]},
                {**carried, "frames_written": True, "applied": {"plays_added": 0}},
            ]
        }
    )
    history = detail(user_data_carry={"carries": [carried]})
    assert "Plex" in history and "plays" in history and "playlist" not in history
    lists = detail(playlist_carry=[{"waiting_for_plex_count": 2}, {"carried_count": 1}])
    assert "Plex playlist" in lists and "plays " not in lists and "ratings" not in lists


def test_without_plex_the_confirmation_does_not_promise_a_transfer() -> None:
    preview = FakeService([_group()]).preview_duplicate_copies_removal(
        paths=[Path(KEPT), Path(DOWNLOAD)]
    )
    preview["user_data_carries"] = []
    preview["user_data"] = {"status": "off"}
    preview["groups"][0]["user_data"] = []
    assert "Plex" not in removal_confirmation(preview).plain_text()
