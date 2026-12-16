"""0.8.59: hand writing to a real local HTTP server, then route writes through it.

A synthetic database, the automation API app on a loopback listener in this process (its own
engine and writer lease), and the desktop window on a second engine holding the lease first. The
window finds the read-only server through its published connection and token files, hands
writing over (``POST /v1/system/take-writing``), and is then read-only beside the server, whose
verified connection the server-backed tools use.
"""

from __future__ import annotations

import socket
import threading
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from beatneat.automation.access import ApiTokens, publish_api_access
from beatneat.automation.api import create_api_app
from beatneat.automation.desktop_server import API_SERVER_KIND, DesktopServer
from beatneat.automation.service import AutomationService
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.config import AppPaths
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLease, live_holder_record
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.writer_handover import HANDED_OVER_TITLE, find_waiting_server

_ACCESS = "synthetic-local-api-access-0859"


class _Yes:
    @staticmethod
    def confirm(_parent: object) -> bool:
        return True

    @staticmethod
    def ask_wait(_parent: object, _work: object) -> bool:
        return True


@pytest.mark.allow_loopback
def test_the_window_hands_writing_to_a_live_server_and_routes_through_it(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect = socket.socket.connect

    def local_only(sock: socket.socket, address: Any) -> Any:
        assert address[0] in {"127.0.0.1", "::1"}
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    paths = AppPaths.from_base(tmp_path / "app")
    service = AutomationService.open(paths)
    service.update_settings(
        {
            "automation_token_file": str(tmp_path / "synthetic-api-access.txt"),
            "automation_playback_token_enabled": False,
        }
    )
    settings = service._settings()
    desktop_engine = create_database(paths.database_path)
    desktop_lease = WriterLease(
        desktop_engine, kind=DESKTOP_WRITER_KIND, acquire_in_background=False
    )
    writer = DesktopWriter(desktop_lease, recover=lambda: 0)
    assert writer.start()
    # Only the hand-over's request takes the lease (the heartbeat is slowed down).
    server_lease = WriterLease(service.engine, kind=API_SERVER_KIND, heartbeat_seconds=3600)
    readiness = WriterReadiness(
        recover=lambda: {}, writes_in_flight=service.activity.writes_in_flight
    )
    readiness.attach(server_lease)
    service.writer_lease = server_lease
    service.writer_readiness = readiness
    service.activity.write_gate = readiness.admit_operation
    assert not server_lease.start()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        published = publish_api_access(
            settings,
            ApiTokens(full=_ACCESS, full_source="argument"),
            host="127.0.0.1",
            port=port,
        )
        assert published.connection_file is not None and published.token_file is not None
        http_server = uvicorn.Server(
            uvicorn.Config(
                create_api_app(service, api_token=_ACCESS),
                host="127.0.0.1",
                port=port,
                log_level="error",
                ws="none",
            )
        )
        thread = threading.Thread(
            target=http_server.run, kwargs={"sockets": [listener]}, daemon=True
        )
        thread.start()
        try:
            qtbot.waitUntil(lambda: http_server.started, timeout=8000)
            # The server runs in this very process here, so the window's own-process check is
            # told another number; everything else is the real path.
            found = find_waiting_server(settings, own_pid=-1)
            assert found is not None and found.url == f"http://127.0.0.1:{port}"
            window = MainWindow(
                create_session_factory(desktop_engine),
                cache_dir=paths.cache_dir,
                user_settings=settings,
            )
            qtbot.addWidget(window)
            controller = window.writer_lease_controller
            controller.find_waiting_server = lambda value: find_waiting_server(value, own_pid=-1)
            controller.handover_dialogs = _Yes  # type: ignore[assignment]
            window.attach_database_writer(writer)
            qtbot.waitUntil(lambda: controller.handover_server is not None, timeout=20000)
            assert window.top_bar.writer_chip.text() == "Writing here"

            # Every status the window shows: the server-mode label can replace the hand-over's
            # within one event-loop pass once the tool server's probe connects.
            shown: list[str] = []
            show_status = window.status_label.setText

            def record_status(text: str) -> None:
                shown.append(text)
                show_status(text)

            monkeypatch.setattr(window.status_label, "setText", record_status)
            window.top_bar.hand_writing_action.trigger()
            qtbot.waitUntil(
                lambda: any(text.startswith(HANDED_OVER_TITLE) for text in shown), timeout=45000
            )

            record = live_holder_record(paths.database_path)
            assert record is not None and record.holder == server_lease.holder
            assert writer.state == "read_only" and writer.holder_record == record
            assert readiness.wait_for_recovery(20) and readiness.writes_accepted
            # The server-backed tools reach the server that writes now, with its binding.
            client = DesktopServer.connect(paths.database_path, record, settings)
            assert client.call("library.roots.list", {}) is not None
            qtbot.waitUntil(controller.tool_server_connected, timeout=20000)
            assert window.database_writer_state == "read_only"
        finally:
            http_server.should_exit = True
            thread.join(timeout=10)
            server_lease.stop()
            desktop_lease.stop()
