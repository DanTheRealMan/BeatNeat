"""Language changes at the edge of the desktop and its workers."""

from contextvars import Context
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QFormLayout, QLabel, QWidget

from beatneat.application.service_control import Work
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import data_move, tray, tray_panel, writer_lease_controller
from beatneat.ui import messages_writer_access as access
from beatneat.ui.maintenance_controller import MaintenanceController
from beatneat.ui.writer_handover_settings import WriterHandoverRow
from beatneat.ui.writer_lease_controller import WriterLeaseController


@pytest.fixture
def desktop(qtbot):
    with using_catalog(load_catalog("fr")):
        window = QWidget()
        qtbot.addWidget(window)
        window.status_label = QLabel(window)
        window.database_writer_state = "checking"
        window._user_settings = None
        yield window


def test_default_action_uses_the_language_at_the_click(desktop, monkeypatch):
    controller = WriterLeaseController(desktop)
    monkeypatch.setattr(controller, "_review_reason", lambda action: action)
    assert controller.unrouted_tool_reason() == access.WRITER_ACCESS_RUN()


def test_failed_takeover_keeps_the_reason_once(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.status_label = QLabel(window)
    controller = WriterLeaseController(window)
    text = "Scan did not start: answer the open question first"
    window.status_label.setText(text)
    controller._say_not_started(SimpleNamespace(action="Scan"))
    assert window.status_label.text() == text


def test_connection_error_uses_the_window_language(desktop, monkeypatch):
    controller = WriterLeaseController(desktop)
    monkeypatch.setattr(controller, "tool_server_holder", lambda: None)
    with pytest.raises(writer_lease_controller.DesktopWriterChanged) as error:
        Context().run(controller.connect_tool_server, expected_holder=object())
    assert str(error.value) == access.WRITER_ACCESS_WRITER_CHANGED()


def test_give_back_worker_uses_the_window_language(desktop, monkeypatch):
    controller = WriterLeaseController(desktop)
    monkeypatch.setattr(controller, "_playback_token", lambda _: None)
    monkeypatch.setattr(controller, "_data_dir", lambda: None)
    monkeypatch.setattr(controller, "_start_drained", Mock(side_effect=OSError))
    progress = Mock()
    results = []

    def runner(_phase, work):
        results.append(Context().run(work, progress))
        return False

    monkeypatch.setattr(controller._give_back_runner, "start", runner)
    controller._start_give_back(Mock(), Mock())
    progress.assert_called_once_with(0, 2, access.WRITER_ACCESS_START_SERVER())
    assert results[0].reason == access.WRITER_ACCESS_ERROR(error="OSError")


def test_move_review_uses_the_window_language(desktop, qtbot, monkeypatch, tmp_path):
    runner = Mock()
    monkeypatch.setattr(data_move.TaskRunner, "start", runner)
    monkeypatch.setattr(data_move.move, "preview", lambda *_: SimpleNamespace(back=True))
    item = SimpleNamespace(back=False, source=tmp_path, old=tmp_path, new=tmp_path / "new")
    window = data_move.MoveDialog(item)
    qtbot.addWidget(window)
    with pytest.raises(data_move.DataFolderStartupError) as error:
        Context().run(runner.call_args.args[1], Mock())
    assert str(error.value) == data_move.msg.DATA_MOVE_CHANGED()


def test_who_writes_row_uses_the_window_language(desktop):
    form = QFormLayout(desktop)
    row = WriterHandoverRow(Mock(), Mock(), Mock())
    row.add_rows(form)
    assert form.labelForField(row.actions).text() == "Qui écrit"


def test_acoustid_warning_uses_the_dialog_title(desktop):
    from beatneat.ui.messages_acoustid_link import ACOUSTID_LINK_TITLE

    desktop._show_operation_warning = Mock()
    obj = SimpleNamespace(_window=desktop, begin_acoustid_connection=lambda: "Busy")
    MaintenanceController.connect_acoustid_account(obj)
    desktop._show_operation_warning.assert_called_once_with(ACOUSTID_LINK_TITLE(), "Busy")


def test_panel_keeps_german_capitals_in_the_estimate(qtbot):
    with using_catalog(load_catalog("de")):
        menu = tray.Menu(dispatch=Mock())
        qtbot.addWidget(menu)
        panel = tray_panel.TrayPanel(menu)
        qtbot.addWidget(panel)
        panel._job(Work(job="Scanning", done=1, total=4, eta_seconds=45))
        assert panel.estimate.text() == "Noch etwa eine Minute"
