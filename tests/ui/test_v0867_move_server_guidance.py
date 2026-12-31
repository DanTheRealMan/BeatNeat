"""Use the desktop's real labels, a simulated writer and no server connection."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtWidgets import QComboBox
from tests.ui.test_v0864_settings_takeover import _committed, _read_only_desktop, _take_over

from beatneat.application import data_move as move
from beatneat.application.upgrade_reservation import API_SERVER_KIND
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui.settings_layout import setting_location
from beatneat.ui.writer_takeover_dialog import WAIT_TEXT

_FIELD = "restart_drained_server_on_close"


def test_move_advice_follows_the_real_buttons_in_order():
    from beatneat.ui.window_banners import TAKE_OVER_LABEL

    text = str(move._busy(LeaseHolder(API_SERVER_KIND, 57, "invented")))
    path = setting_location(_FIELD, "After a take-over, on close").split(" → ")
    for step in (
        "Try again at the next start",
        "Read-only",
        TAKE_OVER_LABEL,
        WAIT_TEXT,
        *path,
        "Leave it stopped",
        "Save",
        "Close",
        "without signing out",
    ):
        assert step in text, step
        text = text.split(step, 1)[1]


def test_saving_leave_it_stopped_after_takeover_prevents_restart_before_the_next_start(
    qtbot, tmp_path
):
    window, database, lease, threads = _read_only_desktop(qtbot, tmp_path)
    assert window._user_settings.restart_drained_server_on_close == "restart"
    _take_over(qtbot, lease, threads)
    settings = window.settings_workspace
    settings.open_field(_FIELD)
    menu = window.findChild(QComboBox, "restartDrainedServerOnCloseComboBox")
    assert menu.currentText() == "Start the server again"
    menu.setCurrentText("Leave it stopped")
    # Settings compares what was entered a moment later. Only then does Save know of it.
    qtbot.waitUntil(lambda: settings.save_button.text() == "Save 1 change")
    settings.save_button.click()
    qtbot.waitUntil(lambda: _committed(database).restart_drained_server_on_close == "leave")

    controller = window.writer_lease_controller
    controller.drained_server = SimpleNamespace(holder=LeaseHolder(API_SERVER_KIND, 57, "invented"))
    controller.process_exists = Mock(return_value=True)
    controller.start_server = Mock()
    window.close()
    assert controller.drained_server is None
    controller.process_exists.assert_not_called()
    controller.start_server.assert_not_called()
