"""Verify client mode with a synthetic inventory, fake Plex, and a real local HTTP listener."""

from __future__ import annotations

import hashlib
import shutil
import socket
import threading
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2
from PySide6.QtWidgets import QDialog
from sqlalchemy import event
from tests.ui.test_desktop_server_tools import approved_folder_row
from tests.ui.test_v08xo_plex_after_writes import _UpdatingPlex
from tests.unit.application.test_v0711_truncated_frame_repair import _mp3
from tests.unit.application.test_v0743_folder_art import cover_image
from tests.unit.automation.test_v0757_comment_frames import _frame, _written
from tests.unit.automation.test_v0837rp_backup_md5 import FFMPEG, MD5_OFFSET, _flac

from beatneat.application.activity_feed import read_activity
from beatneat.application.library_checkup import read_checkup_summary
from beatneat.application.plex_integration import PlexClient
from beatneat.automation.access import ApiTokens, publish_api_access
from beatneat.automation.api import create_api_app
from beatneat.automation.desktop_server import API_SERVER_KIND, SERVER_MODE_LABEL
from beatneat.automation.service import AutomationService
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLease
from beatneat.ui.decode_verify_dialog import DecodeVerifyPage
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.folder_art_review import FolderPicture
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_nfo_dialog import PlexNfoDialog
from beatneat.ui.plex_sidecars_page import PlexSidecarsPage
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tools_workspace import ToolsWorkspace
from beatneat.ui.track_context_menu import menu_action
from beatneat.ui.unreadable_files_dialog import UnreadableFilesDialog
from beatneat.ui.write_confirmation import StructuredWriteDialog, WriteConfirmationSpec

_TEST_ACCESS = "synthetic-local-api-access"


@pytest.mark.allow_loopback
def test_read_only_desktop_syncs_checks_and_applies_and_undoes_through_http(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect = socket.socket.connect

    def local_only(sock: socket.socket, address):
        assert address[0] in {"127.0.0.1", "::1"}
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    service, seeded, target = _written(tmp_path, monkeypatch, valid_mpeg=True)
    service.update_settings(
        {
            "automation_token_file": str(tmp_path / "synthetic-api-access.txt"),
            "automation_playback_token_enabled": False,
            "plex_enabled": True,
            "plex_music_nfo_enabled": True,
            "plex_sync_mode": "manual",
            "plex_library_key": "1",
            "plex_server_url": "http://127.0.0.1:32855",
            "plex_windows_root": str(seeded.media_directory),
            "plex_server_root": "/synthetic",
            "plex_credential_ref": "keyring:beatneat/synthetic-plex",
        }
    )
    settings = service._settings()
    from_file = target.relative_to(seeded.media_directory).as_posix()
    plex = _UpdatingPlex()
    plex.artist("100", "Synthetic Artist")
    plex.album("200", "Synthetic Album", "100")
    plex.track("300", [f"/synthetic/{from_file}"], title="Before Sync", album_key="200")
    plex.tracks["300"].thumb = "/library/metadata/200/thumb/1"

    def make_plex(owner, _settings, **_kwargs):
        assert owner is service, "Only the HTTP server may reach fake Plex."
        return PlexClient(
            "http://127.0.0.1:32855",
            token="synthetic-plex-token",
            transport=plex,
            upload_transport=lambda *_args: b"{}",
        )

    monkeypatch.setattr(AutomationService, "_plex_client", make_plex)
    desktop_engine = create_database(seeded.app_paths.database_path)
    desktop_factory = create_session_factory(desktop_engine)
    lease = WriterLease(service.engine, kind=API_SERVER_KIND)
    readiness = WriterReadiness(
        recover=lambda: {}, writes_in_flight=service.activity.writes_in_flight
    )
    readiness.attach(lease)
    service.writer_lease = lease
    service.writer_readiness = readiness
    service.activity.write_gate = readiness.admit_operation
    assert lease.start() and readiness.writes_accepted
    service.operation_runs.background = True

    local_lease = WriterLease(desktop_engine, kind=DESKTOP_WRITER_KIND)
    writer = DesktopWriter(local_lease, recover=lambda: pytest.fail("Desktop must stay read-only."))
    assert not writer.start()

    desktop_writes: list[str] = []

    @event.listens_for(desktop_engine, "before_cursor_execute")
    def capture_writes(_conn, _cursor, statement, _parameters, _context, _many):
        verb = statement.lstrip().partition(" ")[0].upper()
        if verb in {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER"}:
            desktop_writes.append(verb)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        published = publish_api_access(
            settings,
            ApiTokens(full=_TEST_ACCESS, full_source="argument"),
            host="127.0.0.1",
            port=port,
        )
        assert published.connection_file is not None and published.token_file is not None
        http_server = uvicorn.Server(
            uvicorn.Config(
                create_api_app(service, api_token=_TEST_ACCESS),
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
        window = None
        try:
            qtbot.waitUntil(lambda: http_server.started, timeout=8000)
            window = MainWindow(desktop_factory, cache_dir=seeded.app_paths.cache_dir)
            window.attach_database_writer(writer)
            qtbot.addWidget(window)
            ctrl = window.plex_sync_controller
            confirmed = []

            def accept(preview, _notes):
                assert preview.review.compared
                confirmed.append(preview)
                return True

            with monkeypatch.context() as patch:
                patch.setattr(ctrl, "_confirm_tool_sync", accept)
                patch.setattr(ctrl, "plex_setup_blocker", lambda: None)
                selection = window.library_actions_controller
                patch.setattr(selection, "inventory_selection_count", lambda: 1)
                patch.setattr(selection, "selected_inventory_paths", lambda: (target,))
                patch.setattr(ctrl, "selected_sync_roots", lambda: (seeded.media_directory,))
                ctrl.start_manual_plex_sync()
                page = window.tools_workspace.pages.currentWidget()
                page._count_tracks = None
                qtbot.waitUntil(page.apply_button.isEnabled, timeout=45000)
                page.apply_button.click()
                # "finished", not "verified": this Plex gives no picture to compare the cover with.
                qtbot.waitUntil(
                    lambda: "Plex Sync finished" in window.status_label.text(), timeout=45000
                )
                assert len(confirmed) == 1
                assert plex.queries("PUT ")
                assert SERVER_MODE_LABEL in window.status_label.text()
                qtbot.waitUntil(lambda: not ctrl.sync_job.active(), timeout=45000)
                ctrl.start_manual_plex_folder_sync()
                qtbot.waitUntil(page.apply_button.isEnabled, timeout=45000)
                page.apply_button.click()
                qtbot.waitUntil(lambda: len(confirmed) == 2, timeout=45000)
                qtbot.waitUntil(lambda: not ctrl.sync_job.active(), timeout=45000)
                assert "Plex Sync finished" in window.status_label.text()

            checkup = window.tools_wiring._library_checkup()
            with qtbot.waitSignal(checkup.results_changed, timeout=20000):
                checkup.start(["genres"])
            assert checkup.run["status"] == "completed"
            assert read_checkup_summary(desktop_factory).checks == 1

            workspace = window.tools_wiring.build_tools_page()
            assert isinstance(workspace, ToolsWorkspace)
            workspace.open_tool("comment_frames")
            page = workspace.current_moved_page()  # 0.9.13: it opens in Activity
            assert page is not None
            ask, page._confirm = page._confirm, lambda _window, _spec: True
            assert _frame(target) is not None
            before = target.read_bytes()
            page.audit()
            qtbot.waitUntil(lambda: bool(page.checked_rows()) and not page.busy, timeout=20000)
            page.apply_checked()  # 0.9.9: plans, asks and writes in one go
            qtbot.waitUntil(
                lambda: page._undo_operation is not None and not page.busy, timeout=20000
            )
            assert _frame(target) is None
            page.undo()
            qtbot.waitUntil(lambda: page._undo_operation is None and not page.busy, timeout=20000)
            assert target.read_bytes() == before
            page._confirm = ask  # the later tools open on the same page

            artwork = seeded.media_directory / "Cover.jpg"
            image = cover_image(44, size=640)
            artwork.write_bytes(image)
            digest = hashlib.sha256(image).hexdigest()
            picture = FolderPicture(artwork, "file", (digest, None, 640, 640, len(image)), b"")
            backend = window.tools_wiring._tool_workflow_service()
            covers = FolderArtworkTool()
            # 0.9.9: the server plans a big album as a run; here every album counts as big.
            monkeypatch.setattr("beatneat.ui.tool_adapters_folder_art.ONE_REQUEST_TRACKS", 0)
            cover = covers.preview(backend, [approved_folder_row(target, picture)])
            assert cover.spec is not None, cover.lines
            runs = service.operation_runs.list_runs(limit=20)["runs"]
            assert "artwork.cover_only.preview" in {run["operation"] for run in runs}
            assert cover.count == 1
            assert target.read_bytes() == before
            written = covers.apply(backend, cover, lambda *_values: None)
            assert written.count == 1 and written.undo_operation_id
            assert target.read_bytes() != before
            covers.undo(backend, written.undo_operation_id)
            assert target.read_bytes() == before
            service.update_settings({"backup_strategy": "database_history"})
            _repair_and_undo_final_frame(qtbot, window, target, monkeypatch)
            _was_a_run(service, "audio.repair.undo")
            _undo_sidecar_from_activity(qtbot, window, service, target, monkeypatch)
            if FFMPEG is not None:
                _replace_audio_and_undo(
                    qtbot, window, service, target.parent, tmp_path, monkeypatch
                )
            assert window.database_writer_state == "read_only"
            assert not desktop_writes
            assert writer.holder_record is not None and writer.holder_record.holder == lease.holder

            # 0.9.7: Research opens read-only beside the server (its runs go to the server);
            # it no longer refuses to open with a status line.
            opened: list[str] = []
            monkeypatch.setattr(
                window.tools_wiring, "show_research_page", lambda *_args: opened.append("x")
            )
            window.tools_wiring.open_tool_window("research")
            assert opened == ["x"]
            assert "Take over writing to run this tool" not in window.status_label.text()
        finally:
            if window is not None:
                window.close()
            http_server.should_exit = True
            thread.join(10)
            service.operation_runs.stop()
            writer.stop()
            lease.stop()
            desktop_engine.dispose()
            service.engine.dispose()
    assert not thread.is_alive()


def _was_a_run(service: AutomationService, operation: str) -> None:
    """0.9.9: Activity sent it as a run, not as one request that is given up on."""

    run = service.list_operation_runs(operation=operation, limit=1)["runs"][0]
    assert run["status"] == "completed", run


def _undo_sidecar_from_activity(
    qtbot: Any,
    window: MainWindow,
    service: AutomationService,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = target.parent / "Sidecar proof" / target.name
    source.parent.mkdir()
    source.write_bytes(_mp3(partial=0))
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Synthetic track"]))
    tags.add(TALB(encoding=3, text=["Synthetic album"]))
    tags.add(TPE1(encoding=3, text=["Synthetic artist"]))
    tags.add(TPE2(encoding=3, text=["Synthetic artist"]))
    tags.save(source)
    service.scan(selected_files=[source])
    sidecar = source.parent / "album.nfo"
    original = b"<?xml version='1.0' encoding='utf-8'?><album><title>Before</title></album>"
    sidecar.write_bytes(original)

    def replace() -> str:
        reviewed = service.invoke(
            "plex.nfo.preview", {"path": str(source), "kind": "album", "replace_existing": True}
        )
        assert reviewed["path"] == str(sidecar)
        assert reviewed["action"] == "replace"
        assert sidecar.read_bytes() == original
        applied = service.invoke(
            "plex.nfo.execute", {"confirmation_id": reviewed["confirmation_id"]}
        )
        assert applied["status"] == "committed"
        assert sidecar.read_bytes() != original
        return str(applied["operation_id"])

    with monkeypatch.context() as patch:
        lease = window.writer_lease_controller
        warnings: list[str] = []
        patch.setattr(
            window, "_show_operation_warning", lambda _title, message: warnings.append(message)
        )
        patch.setattr(StructuredWriteDialog, "exec", lambda _dialog: QDialog.DialogCode.Accepted)
        window.library_page.show_tracks_in_library((source,), "Sidecar proof", source="Test")
        qtbot.waitUntil(
            lambda: window.library_actions_controller.selected_inventory_paths() == (source,),
            timeout=10000,
        )
        window.tools_wiring.open_plex_sidecars()
        page = window.tools_workspace.pages.currentWidget()
        assert isinstance(page, PlexSidecarsPage)
        # The page asks nothing while nobody can see it.
        window.show()
        qtbot.waitUntil(lambda: bool(page._proposal), timeout=12000)
        # The page reads the file itself and shows what is there.
        assert page.table.item(0, 1).text() == "Before"
        page.replace_box.setChecked(True)
        assert page.apply_button.isEnabled(), page.bar.why_label.text()
        assert sidecar.read_bytes() == original
        page.apply_button.click()
        qtbot.waitUntil(lambda: bool(page._written), timeout=12000)
        assert sidecar.read_bytes() != original
        receipt = page._written["operation_id"]
        entry = next(
            row
            for row in read_activity(window._session_factory).entries
            if row.undo_operation_id == receipt
        )
        assert entry.undo_operation == "plex.nfo.undo"
        window.activity_controller.undo(entry)
        qtbot.waitUntil(lambda: not window.activity_controller.busy, timeout=12000)
        assert not warnings
        assert sidecar.read_bytes() == original
        _was_a_run(service, "plex.nfo.undo")

        receipt = replace()

        def visit(dialog: PlexNfoDialog) -> QDialog.DialogCode:
            with patch.context() as stale:

                def lose_writer(_dialog: StructuredWriteDialog) -> QDialog.DialogCode:
                    stale.setattr(lease, "tool_server_holder", lambda: None)
                    return QDialog.DialogCode.Accepted

                stale.setattr(StructuredWriteDialog, "exec", lose_writer)
                dialog.undo_button.click()
                assert "write access changed" in dialog.status.text().lower()
                assert sidecar.read_bytes() != original
            dialog.undo_button.click()
            qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=10000)
            assert "Undo complete" in dialog.status.text(), dialog.status.text()
            assert sidecar.read_bytes() == original
            return QDialog.DialogCode.Accepted

        patch.setattr(PlexNfoDialog, "exec", visit)
        window.track_menu_controller._open_plex_nfo(sidecar, receipt)


def _replace_audio_and_undo(
    qtbot: Any,
    window: MainWindow,
    service: AutomationService,
    music: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    damaged = _flac(music / "Backup replacement.flac")
    mirror = tmp_path / "replacement mirror"
    mirror.mkdir()
    copy = mirror / damaged.name
    shutil.copyfile(damaged, copy)
    copy_bytes = copy.read_bytes()
    damaged_bytes = bytearray(copy_bytes)
    damaged_bytes[MD5_OFFSET : MD5_OFFSET + 16] = bytes(range(16))
    damaged.write_bytes(damaged_bytes)
    service.update_settings(
        {
            "backup_strategy": "full_file",
            "genre_restore_mirror_roots": [f"{music}={mirror}"],
        }
    )
    service.scan(selected_files=[damaged])
    assert service.check_decodes([damaged])["results"][0]["status"] == "damaged"

    with monkeypatch.context() as patch:
        warnings: list[str] = []
        confirmations: list[WriteConfirmationSpec] = []
        patch.setattr(
            window, "_show_operation_warning", lambda _title, reason: warnings.append(reason)
        )

        def confirm(dialog: StructuredWriteDialog) -> QDialog.DialogCode:
            confirmations.append(dialog.spec)
            return QDialog.DialogCode.Accepted

        patch.setattr(StructuredWriteDialog, "exec", confirm)
        decode = DecodeVerifyPage(window)
        unreadable = UnreadableFilesDialog(window)
        for dialog in (decode, unreadable):
            qtbot.addWidget(dialog)
        decode.show()  # it asks to confirm only while the person is on the page
        patch.setattr(
            decode, "selected_items", lambda: [{"path": str(damaged), "status": "damaged"}]
        )
        patch.setattr(
            unreadable,
            "selected_items",
            lambda: [
                {"path": str(damaged), "backup": {"status": "backup_better", "replace": True}}
            ],
        )
        try:
            lease = window.writer_lease_controller
            with patch.context() as stale:

                def lose_writer(_dialog: StructuredWriteDialog) -> QDialog.DialogCode:
                    stale.setattr(lease, "tool_server_holder", lambda: None)
                    return QDialog.DialogCode.Accepted

                stale.setattr(StructuredWriteDialog, "exec", lose_writer)
                decode.replace_from_backup()
                qtbot.waitUntil(
                    lambda: "write access changed" in decode.status_text.lower(),
                    timeout=12000,
                )
                assert damaged.read_bytes() == damaged_bytes
            for dialog in (decode, unreadable):
                count = len(confirmations)
                dialog.replace_from_backup()
                qtbot.waitUntil(
                    lambda expected=count + 1: len(confirmations) == expected, timeout=12000
                )
                assert len(confirmations[-1].rows) == 1
                qtbot.waitUntil(lambda active=dialog: not active._runner.busy, timeout=20000)
                assert damaged.read_bytes() != damaged_bytes
                assert copy.read_bytes() == copy_bytes
                entry = next(
                    entry
                    for entry in read_activity(window._session_factory).entries
                    if entry.undo_operation == "audio.lossless_repairs.undo"
                    and entry.undo_operation_id
                )
                if dialog is decode:
                    # 0.9.9: the page's own Undo, from the same receipt as Activity's.
                    assert [receipt.repair_id for receipt in decode._receipts] == [
                        entry.undo_operation_id
                    ]
                    decode.undo_button.click()
                    qtbot.waitUntil(lambda: not decode._runner.busy, timeout=20000)
                    assert not decode._receipts and not decode.undo_button.isVisible()
                    assert confirmations[-1].title == "Undo 1 replacement"
                else:
                    window.activity_controller.undo(entry)
                    qtbot.waitUntil(lambda: not window.activity_controller.busy, timeout=12000)
                assert not warnings
                assert damaged.read_bytes() == damaged_bytes
            # 0.9.9: whatever can take long is a run on the server, not one request that the
            # window gives up on after half a minute.
            for operation in (
                "audio.replace_from_backup.preview",
                "audio.replace_from_backup.execute",
                "audio.lossless_repairs.undo",
            ):
                run = service.list_operation_runs(operation=operation, limit=1)["runs"][0]
                assert run["status"] == "completed" and run["progress"]["total"] == 1, run
        finally:
            decode.shutdown()
            unreadable.shutdown()


def _repair_and_undo_final_frame(
    qtbot: Any, window: MainWindow, target: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    damaged = _mp3()
    target.write_bytes(damaged)
    window.library_page.show_tracks_in_library((target,), "Fixture", source="Test")
    qtbot.waitUntil(
        lambda: window.library_actions_controller.selected_inventory_paths() == (target,),
        timeout=8000,
    )
    confirmations: list[WriteConfirmationSpec] = []
    warnings: list[str] = []
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda _title, reason: warnings.append(reason)
    )
    lease = window.writer_lease_controller

    def change_holder_at_confirmation(patch: pytest.MonkeyPatch) -> None:
        def confirm_with_no_writer(_dialog: StructuredWriteDialog) -> QDialog.DialogCode:
            patch.setattr(lease, "tool_server_holder", lambda: None)
            return QDialog.DialogCode.Accepted

        patch.setattr(StructuredWriteDialog, "exec", confirm_with_no_writer)

    # 0.8.60 (tool windows): the final-frame repair opens on the shared Tools steps, routed to the
    # connected server; a writer change during its confirmation stops the apply there.
    qtbot.waitUntil(lease.tool_server_connected, timeout=12000)
    with monkeypatch.context() as stale:
        change_holder_at_confirmation(stale)
        window.tools_wiring.open_scoped_audio_tool_from_library("final_frames")
        page = window.tools_workspace.run_page
        assert page.adapter is not None and page.adapter.key == "repair_files"
        page.audit_button.click()
        qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 1, timeout=20_000)
        # Sound may be missing at a broken ending, so the row waits for the person's tick.
        assert not page.checked_rows()
        page.set_checked([row.key for row in page.rows])
        # 0.9.10: Apply plans on the server, then asks.
        page.apply_button.click()
        # The recheck after the confirmation refuses: the server no longer holds the writer.
        qtbot.waitUntil(
            lambda: any(
                words in page.message_label.text().lower()
                for words in ("write access changed", "check the server")
            ),
            timeout=12000,
        )
        assert not page.busy
        assert "take over writing" not in page.message_label.text().lower()
        assert target.read_bytes() == damaged
    window.navigation.setCurrentRow(Workspace.LIBRARY)

    def confirm(dialog: StructuredWriteDialog) -> QDialog.DialogCode:
        spec = dialog.spec
        confirmations.append(spec)
        assert target.read_bytes() == (damaged if len(confirmations) == 1 else _mp3(partial=0))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(StructuredWriteDialog, "exec", confirm)
    qtbot.waitUntil(lease.tool_server_connected, timeout=12000)
    menu = window.track_menu_controller.installers["library"].build()
    assert menu is not None
    repair = menu_action(menu, "repair_frames")
    assert repair is not None and repair.isEnabled()
    repair.trigger()
    assert "Take over writing" not in window.status_label.text()
    qtbot.waitUntil(
        lambda: window.audio_tools_controller.frame_repair_job.thread is None, timeout=12000
    )
    assert target.read_bytes() == _mp3(partial=0)
    assert len(confirmations) == 1
    assert len(confirmations[0].rows) == 1 and confirmations[0].rows[0].tooltip == str(target)
    assert "A full-file backup is kept, so each repair can be undone." in confirmations[0].summary

    entry = next(
        entry
        for entry in read_activity(window._session_factory).entries
        if entry.undo_operation == "audio.repair.undo"
    )
    with monkeypatch.context() as stale:
        change_holder_at_confirmation(stale)
        window.activity_controller.undo(entry)
        qtbot.waitUntil(lambda: bool(warnings) and not window.activity_controller.busy)
        assert "database writer changed" in warnings.pop()
        assert target.read_bytes() == _mp3(partial=0)

    window.activity_controller.undo(entry)
    qtbot.waitUntil(lambda: not window.activity_controller.busy, timeout=12000)
    assert not warnings
    assert target.read_bytes() == damaged
    assert len(confirmations) == 2
    assert "original audio bytes" in confirmations[1].summary
