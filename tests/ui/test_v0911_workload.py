"""Presets are previews of existing controls, including in a deferred Settings page."""

from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event

from PySide6.QtWidgets import QPushButton, QTableWidget

from beatneat.application import parallel_work as work
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.settings_repository import apply_changed_process_settings
from beatneat.ui.main_window import MainWindow


def test_choices_start_with_own_values_and_only_change_the_draft(qtbot, tmp_path):
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    own = {"nas_read_lanes": 11, "conversion_workers": 7, "worker_processes": 0}
    try:
        service.invoke("settings.update", {"changes": own})
        preview = service.invoke("settings.presets")["workload"]
        assert preview["own"].items() >= own.items()
        assert set(preview) == {"own", "quiet", "balanced", "fast"}
        assert all(v == 1 for v in preview["quiet"].values())
        assert UserSettings(**preview["balanced"]) == UserSettings()
        assert UserSettings(**preview["fast"]).nas_read_lanes > 8
        saved = UserSettings(**service.invoke("settings.get"))
        window = MainWindow(service.session_factory, user_settings=saved)
        qtbot.addWidget(window)
        window.findChild(QPushButton, "workloadPreview").click()
        table = window.findChild(QTableWidget, "workloadComparison")
        assert table.rowCount() == 5 and table.item(1, 0).text() == "11"
        assert window.settings_form.settings_from_controls() == saved
        window.findChild(QPushButton, "workload_quiet").click()
        assert window.settings_form.settings_from_controls() == saved.model_copy(
            update=preview["quiet"]
        )
        assert service.invoke("settings.get")["nas_read_lanes"] == 11
        window.settings_form.discard_settings_changes()
        assert window.settings_form.settings_from_controls() == saved
        window.close()
    finally:
        service.close()


def test_running_worker_and_inline_tool_share_one_lane_even_after_cancel():
    one = UserSettings(nas_read_lanes=1)
    apply_changed_process_settings(UserSettings(), one)
    pending = Future()
    pending.set_running_or_notify_cancel()
    started = Event()
    entered = Event()

    def other_tool():
        started.set()
        return list(work.ordered_map(lambda _: entered.set(), [1], processes=1, shared_reads=True))

    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            assert work.submit_read(lambda: pending) is pending
            assert not pending.cancel()
            other = pool.submit(other_tool)
            assert started.wait(2)
            assert not entered.wait(0.1)
        finally:
            pending.set_result(None)
        assert other.result(timeout=2) == [None] and entered.is_set()


def test_shared_wait_is_cancellable_and_failure_releases_the_lane():
    import pytest

    work.configure_worker_processes(UserSettings(nas_read_lanes=1))
    with pytest.raises(OSError):
        work.submit_read(lambda: (_ for _ in ()).throw(OSError()))
    with work.read_slot():
        assert work.submit_read(lambda: Future(), should_stop=lambda: True) is None
