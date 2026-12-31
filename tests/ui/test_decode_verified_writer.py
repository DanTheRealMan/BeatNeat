"""Full Decode against a synthetic library and an authenticated ephemeral writer."""

from __future__ import annotations

import socket
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from sqlalchemy import event
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0837rp_decode_verify_runs import _Decoder

from beatneat.automation import decode_verify_runs, desktop_server
from beatneat.automation.access import ApiTokens, publish_api_access
from beatneat.automation.api import create_api_app
from beatneat.automation.desktop_server import API_SERVER_KIND
from beatneat.automation.service import AutomationService
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.config import AppPaths
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLease
from beatneat.ui.decode_verify_dialog import DecodeVerifyPage
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_ACCESS = "synthetic-decode-writer-test"
_AUDIT = "library.decode_verify.audit"


@dataclass
class _DecodeDesktop:
    window: MainWindow
    service: AutomationService
    files: tuple[Path, ...]
    decoder: _Decoder
    entered: tuple[threading.Event, ...]
    release: tuple[threading.Event, ...]
    writes: list[str]
    findings: list[int]

    def clear_selection(self) -> None:
        # The initial Library refresh selects the first track during fixture setup.
        # Clear it at the point of opening so we include the previously checked song.
        self.window.library_page.inventory_table.clearSelection()
        assert self.window.tools_wiring._selected_audio_scope() == ((), 0)

    def open_tool(self, qtbot: Any) -> DecodeVerifyPage:
        self.clear_selection()
        self.window.tools_wiring.open_tool_window("decode_verify")
        dialog = self.window.shell._decode_page
        assert dialog is not None, self.window.status_label.text()
        qtbot.waitUntil(lambda: not dialog._reader.busy, timeout=8000)
        return dialog

    def run(self) -> dict[str, Any]:
        runs = self.service.list_operation_runs(operation=_AUDIT, limit=1)["runs"]
        return runs[0] if runs else {}

    def pause_after_first(self, qtbot: Any, dialog: DecodeVerifyPage) -> dict[str, Any]:
        assert dialog.start()
        qtbot.waitUntil(self.entered[0].is_set, timeout=8000)
        dialog.toggle_pause()
        qtbot.waitUntil(lambda: self.run().get("control") == "pause", timeout=8000)
        self.release[0].set()
        qtbot.waitUntil(lambda: not dialog.running, timeout=10000)
        run = self.run()
        assert run["status"] == "paused"
        return run


@pytest.fixture
def held_decode(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    folder = tmp_path / "Music"
    titles = ("Clean One", "Bad Two", "Clean Three")
    files = tuple(
        _track(folder / f"{number:02} {title}.mp3", title=title, number=number)
        for number, title in enumerate(titles, start=1)
    )
    service.add_root(folder)
    service.scan(roots=[folder])
    service.update_settings(
        {
            "decode_verify_workers": 1,
            "automation_token_file": str(tmp_path / "synthetic-access.txt"),
            "automation_playback_token_enabled": False,
        }
    )
    decoder = _Decoder()
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decoder)
    monkeypatch.setattr(decode_verify_runs, "resolve_ffmpeg", lambda _executable: "fake-decoder")
    service.check_decodes([files[1]])
    service.update_settings({"decode_verify_sensitivity": "strict"})
    decoder.calls.clear()
    entered = (threading.Event(), threading.Event())
    release = (threading.Event(), threading.Event())

    def blocking_decode(path: str, ffmpeg: str | None) -> tuple[Any, ...]:
        position = len(decoder.calls)
        result = decoder(path, ffmpeg)
        if position < len(entered):
            entered[position].set()
            if not release[position].wait(15):
                raise RuntimeError("The synthetic decoder did not receive its test release.")
        return result

    monkeypatch.setattr(decode_verify_runs, "verify_detached", blocking_decode)
    findings: list[int] = []
    read_findings = AutomationService.decode_findings
    audit = AutomationService.audit_decodes

    def server_findings(owner: AutomationService, **kwargs: Any) -> dict[str, Any]:
        assert owner is service, "Findings must be read by the held writer."
        result = read_findings(owner, **kwargs)
        findings.append(int(result["rejudged"]))
        return result

    def server_audit(owner: AutomationService, **kwargs: Any) -> dict[str, Any]:
        assert owner is service, "Verify must run on the held writer."
        return audit(owner, **kwargs)

    monkeypatch.setattr(AutomationService, "decode_findings", server_findings)
    monkeypatch.setattr(AutomationService, "audit_decodes", server_audit)

    desktop_engine = create_database(service.paths.database_path)
    desktop_factory = create_session_factory(desktop_engine)
    lease = WriterLease(service.engine, kind=API_SERVER_KIND)
    readiness = WriterReadiness(
        recover=lambda: {}, writes_in_flight=service.activity.writes_in_flight
    )
    service.writer_lease = lease
    service.writer_readiness = readiness
    readiness.attach(lease)
    service.activity.write_gate = readiness.admit_operation
    assert lease.start() and readiness.writes_accepted
    service.operation_runs.background = True
    writer = DesktopWriter(
        WriterLease(desktop_engine, kind=DESKTOP_WRITER_KIND),
        recover=lambda: pytest.fail("Recovery must belong to the held writer."),
    )
    assert not writer.start()

    desktop_writes: list[str] = []

    @event.listens_for(desktop_engine, "before_cursor_execute")
    def record_writes(_conn, _cursor, statement, _parameters, _context, _many):
        verb = statement.lstrip().partition(" ")[0].upper()
        if verb in {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER"}:
            desktop_writes.append(verb)

    connect = socket.socket.connect
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        endpoint = listener.getsockname()
        assert endpoint[1] != 8765

        def synthetic_address_only(sock: socket.socket, address: Any) -> None:
            assert address == endpoint
            connect(sock, address)

        publication = publish_api_access(
            service._settings(),
            ApiTokens(full=_ACCESS, full_source="argument"),
            host=endpoint[0],
            port=endpoint[1],
        )
        assert publication.connection_file is not None
        http_server = uvicorn.Server(
            uvicorn.Config(
                create_api_app(service, api_token=_ACCESS),
                host=endpoint[0],
                port=endpoint[1],
                log_level="error",
                ws="none",
            )
        )
        thread = threading.Thread(
            target=http_server.run, kwargs={"sockets": [listener]}, daemon=True
        )
        thread.start()
        window = None
        try:
            qtbot.waitUntil(lambda: http_server.started, timeout=8000)
            monkeypatch.setattr(socket.socket, "connect", synthetic_address_only)
            window = MainWindow(desktop_factory, cache_dir=service.paths.cache_dir)
            window.attach_database_writer(writer)
            qtbot.addWidget(window)
            window.show()
            assert window.database_writer_state == "read_only"
            yield _DecodeDesktop(
                window, service, files, decoder, entered, release, desktop_writes, findings
            )
        finally:
            for signal in release:
                signal.set()
            if window is not None:
                window.close()
            http_server.should_exit = True
            thread.join(8)
            service.operation_runs.stop()
            writer.stop()
            lease.stop()
            desktop_engine.dispose()
            service.close()
    assert not thread.is_alive()


@pytest.mark.allow_loopback
def test_tools_checks_with_the_held_writer_and_controls_the_same_durable_run(
    qtbot: Any, held_decode: _DecodeDesktop
) -> None:
    dialog = held_decode.open_tool(qtbot)
    original = [path.read_bytes() for path in held_decode.files]
    assert dialog.mode.value() == "missing"
    assert held_decode.findings == [1]
    assert dialog.table.rowCount() == 1
    assert dialog.table.item(0, 0).text() == held_decode.files[1].name
    assert str(held_decode.files[1]) in dialog.table.item(0, 0).toolTip()
    assert not dialog.replace_button.isEnabled()
    dialog.table.selectRow(0)
    assert dialog.replace_button.isEnabled()
    # The window only reads; the server that writes takes the check, so nothing asks to switch.
    assert not dialog.notice.isVisible()
    assert "background server" in dialog.summary.note_label.text()
    dialog.mode.set_value("all")

    run = held_decode.pause_after_first(qtbot, dialog)
    assert dialog.continue_button.isVisible() and not dialog.pause_button.isVisible()
    assert held_decode.decoder.calls == [str(held_decode.files[0])]

    dialog.continue_button.click()
    qtbot.waitUntil(held_decode.entered[1].is_set, timeout=8000)
    assert held_decode.decoder.calls == [str(path) for path in held_decode.files[:2]]
    resumed = held_decode.run()
    assert resumed["segment"] == 2 and resumed["run_id"] == run["run_id"]
    assert held_decode.service.get_operation_run(run["run_id"])["arguments"] == {"mode": "all"}
    # 0.8.61: Cancel (asked first) instead of Stop.
    with answer_with(cancel=True):
        dialog.cancel()
    qtbot.waitUntil(lambda: held_decode.run().get("control") == "cancel", timeout=8000)
    held_decode.release[1].set()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10000)
    assert held_decode.run()["status"] == "cancelled"
    assert "Cancelled" in dialog.outcome.message_label.text()
    assert held_decode.decoder.calls == [str(path) for path in held_decode.files[:2]]
    assert [path.read_bytes() for path in held_decode.files] == original
    assert not held_decode.writes


@pytest.mark.allow_loopback
def test_home_refuses_unverified_writer_and_continue_never_falls_back(
    qtbot: Any, held_decode: _DecodeDesktop, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = held_decode.window
    held_decode.clear_selection()
    with monkeypatch.context() as unavailable:
        unavailable.setattr(window.writer_lease_controller, "tool_server_holder", lambda: None)
        window.tools_wiring.open_tool_window("decode_verify")
        assert window.shell._decode_page is None
        assert "Check the server" in window.status_label.text()
        assert "Take over writing" not in window.status_label.text()
        window.shell.open_decode_verify()
        dialog = window.shell._decode_page
        assert dialog is not None
        assert dialog.mode.value() == "missing"
        qtbot.waitUntil(lambda: not dialog._reader.busy, timeout=8000)
        assert "Check the server" in dialog.coverage.text()
        assert "Take over writing" not in dialog.coverage.text()
        assert dialog.start() is False
        assert not held_decode.decoder.calls and not held_decode.findings
    with monkeypatch.context() as invalid_connection:
        invalid_connection.setattr(desktop_server, "live_holder_record", lambda _database: None)
        dialog.refresh()
        qtbot.waitUntil(lambda: not dialog._reader.busy, timeout=8000)
        assert "no longer holds" in dialog.coverage.text()
        assert dialog.start()
        qtbot.waitUntil(lambda: not dialog.running, timeout=8000)
        assert "no longer holds" in dialog.status_text
        qtbot.waitUntil(lambda: not dialog._reader.busy, timeout=8000)
        assert not held_decode.findings and not held_decode.run()

    dialog.refresh()
    qtbot.waitUntil(lambda: not dialog._reader.busy, timeout=8000)
    assert held_decode.findings == [1]
    paused = held_decode.pause_after_first(qtbot, dialog)

    with monkeypatch.context() as writer_changed:
        writer_changed.setattr(desktop_server, "live_holder_record", lambda _database: None)
        dialog.toggle_pause()
        qtbot.waitUntil(lambda: not dialog.running, timeout=8000)
        assert "writer" in dialog.status_text.lower()
        assert "changed" in dialog.status_text.lower() or "no longer holds" in (
            dialog.status_text.lower()
        )
    assert held_decode.run()["run_id"] == paused["run_id"]
    assert held_decode.run()["status"] == "paused" and held_decode.run()["segment"] == 1
    assert len(held_decode.decoder.calls) == 1
    assert not held_decode.writes


@pytest.mark.allow_loopback
def test_home_reopens_a_paused_tool_and_cancel_ends_it_without_resubmitting(
    qtbot: Any, held_decode: _DecodeDesktop
) -> None:
    dialog = held_decode.open_tool(qtbot)
    paused = held_decode.pause_after_first(qtbot, dialog)
    held_decode.window.navigation.setCurrentRow(Workspace.HOME)
    held_decode.window.shell.open_decode_verify()
    assert held_decode.window.shell._decode_page is dialog
    assert dialog.isVisible() and dialog.continue_button.isVisible()
    assert dialog.cancel_button.isEnabled() and not dialog.start_button.isEnabled()
    assert not hasattr(dialog, "stop_button")
    with answer_with(cancel=False):
        dialog.cancel()
    assert held_decode.run()["status"] == "paused"
    with answer_with(cancel=True) as asked:
        dialog.cancel()
    assert "ends now" in asked[0].text
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=8000)
    run = held_decode.run()
    assert run["run_id"] == paused["run_id"] and run["segment"] == 1
    assert run["status"] == "cancelled"
    assert dialog.status_text.startswith("Cancelled after 1 file;")
    assert dialog.start_button.isEnabled()
    assert held_decode.decoder.calls == [str(held_decode.files[0])]
    assert not held_decode.writes
