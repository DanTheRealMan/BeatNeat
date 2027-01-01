"""Home reports present work, including both sides of an Undo."""

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from tests.ui.test_v08xy_unreadable_ui import _window
from tests.unit.application.library_analytics_support import seed_rows
from tests.unit.application.library_statistics_support import add_root
from tests.unit.application.test_v086_library_analytics import _event_at, _journal_engine

from beatneat.application.home_status import read_home_provider_health
from beatneat.application.jriver_follow_up import JRiverSettings
from beatneat.application.kodi_follow_up import kodi_devices
from beatneat.application.media_server_health import save_media_server_health
from beatneat.config import UserSettings
from beatneat.db.engine import create_session_factory
from beatneat.db.media_server_follow_up import MediaServerFollowUpJournal
from beatneat.ui.shell_wiring import ShellWiring
from beatneat.ui.unreadable_files_dialog import UnreadableFilesDialog
from beatneat.ui.unreadable_flow import row_words


def _history(tmp_path):
    engine = _journal_engine(tmp_path)
    factory = create_session_factory(engine)
    root = tmp_path / "Music"
    add_root(engine, root)
    seed_rows(engine, root, ({"relative": "One.mp3", "artist": "Artist", "album": "Album"},))
    path = str(root / "One.mp3")

    def record(op, parent=None, event="COMMITTED", *, at=None):
        table = "file_transaction_events"
        kind = "file_undo" if parent else "file_apply"
        payload = json.dumps({"source": path, "target": path})
        _event_at(engine, table, kind, event, op, at or datetime.now(UTC), payload)
        if parent:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE file_transaction_events SET parent_operation_id=:p "
                        "WHERE operation_id=:op"
                    ),
                    {"p": parent, "op": op},
                )

    return factory, path, record


def test_written_is_one_song_until_the_last_write_is_undone(tmp_path):
    factory, _, record = _history(tmp_path)

    def written():
        return ShellWiring._read_home_trends(factory, 7).health.recent_changes

    record("a" * 32)
    record("b" * 32)
    assert written() == 1
    record("c" * 32, "b" * 32)
    assert written() == 1
    record("d" * 32, "a" * 32, "ROLLED_BACK")
    assert written() == 1
    record("e" * 32, "a" * 32, "RECOVERED_COMMITTED")
    assert written() == 0
    assert sum(n for _, n in ShellWiring._read_home_trends(factory, 7).health.weekly_changes) == 4


def test_an_outside_change_retires_old_writes_but_not_the_next_one(tmp_path):
    from beatneat.application.home_files import written_songs

    factory, path, record = _history(tmp_path)
    seen = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
    record("a" * 32, at=seen - timedelta(seconds=1))
    with factory.begin() as session:
        session.execute(
            text(
                "UPDATE inventory_records SET outside_change_observed_at_ns=:seen WHERE path=:path"
            ),
            {"seen": int(seen.timestamp()) * 1_000_000_000, "path": path},
        )
    assert written_songs(factory, 7) == 0
    record("b" * 32)
    assert written_songs(factory, 7) == 1
    record("c" * 32, "b" * 32)
    assert written_songs(factory, 7) == 0


def test_written_drops_only_the_reversed_leveling_write(qtbot, tmp_path):
    from pathlib import Path

    from tests.ui.test_v0859_home_decisions_activity import _counts, _home, _panel
    from tests.unit.db.test_media_server_receipts import ENTRY, RUN, _conversion

    from beatneat.db.media_server_receipts import media_changes_for_operation
    from beatneat.db.plex_repair_journal import NewJournalEvent

    factory, name, record = _history(tmp_path)
    home = _home(qtbot)
    home.set_pipeline_counts(_counts(0, 0))
    panel = _panel(home)

    def written():
        home.set_health(ShellWiring._read_home_trends(factory, 7).health)
        return panel.written_stage.number.text()

    for earlier, op in enumerate((ENTRY, "f" * 32)):
        if earlier:
            record("c" * 32)
        journal = _conversion(
            factory,
            Path(name),
            Path(name),
            tmp_path / "Recovery",
            retire_source=True,
            operation_id=op,
            write_kind="audio_leveling",
        )
        assert written() == "1"
        for phase in ("UNDO_STARTED", "UNDONE"):
            proof = {"size": 12, "sha256": "d" * 64}
            journal.append(NewJournalEvent(op, phase, RUN, name, phase, proof))
        assert media_changes_for_operation(factory, op) == ((name, "modified"),)
        assert written() == str(earlier)
    with qtbot.waitSignal(home.history_requested):
        panel.activity_button.click()


def test_unsent_write_and_undo_cancel_but_undo_alone_waits(tmp_path):
    factory, path, record = _history(tmp_path)
    connection = {"enabled": True, "url": "https://example.invalid"}
    settings = UserSettings.model_validate(
        {
            "media_server_jriver": connection,
            "media_server_kodi": [dict(connection, username="example")],
        }
    )
    journal = MediaServerFollowUpJournal(factory)
    scopes = {"jriver": JRiverSettings.of(settings).scope, "kodi": kodi_devices(settings)[0].scope}
    save_media_server_health(
        tmp_path, settings, {s: dict(status="waiting", waiting=333) for s in scopes}
    )

    def counts():
        health = read_home_provider_health(settings, tmp_path, session_factory=factory)
        return [row.waiting for row in health.other_servers]

    def queue(op):
        for server, scope in scopes.items():
            journal.start(
                scope,
                "Waiting",
                dict(server=server, receipts=[op], changes=[dict(path=path, kind="modified")]),
            )

    assert counts() == [0, 0]
    record("a" * 32)
    queue("a" * 32)
    assert counts() == [1, 1]
    record("b" * 32, "a" * 32)
    queue("b" * 32)
    assert counts() == [0, 0]
    for server, scope in scopes.items():
        journal.start(
            scope,
            "Waiting",
            dict(
                server=server,
                receipts=["e" * 32, "f" * 32],
                changes=[
                    dict(path=path, kind="modified"),
                    dict(path=str(tmp_path / "Two.mp3"), kind="modified"),
                ],
            ),
        )
    record("e" * 32)
    record("1" * 32, "e" * 32)
    queue("1" * 32)
    assert counts() == [1, 1]
    record("c" * 32)
    record("d" * 32, "c" * 32)
    queue("d" * 32)
    assert counts() == [2, 2]
    assert len(journal.open_entries()) == 10


def test_home_opens_all_decode_findings_without_changing_library_ticks(
    qtbot, tmp_path, monkeypatch
):
    from tests.ui.test_v0834a_library_selection import _paged_window
    from tests.ui.test_v099k_decode_check import ITEMS, _Service

    from beatneat.ui.navigation_map import Workspace

    window = _paged_window(qtbot, tmp_path, count=2)
    window.show()
    service = _Service()
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    # The saved findings have synthetic names, not files to inspect for repairs.
    monkeypatch.setattr(
        window.integrity_recheck(), "fitting_repairs", lambda paths: {str(p): () for p in paths}
    )
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_page.inventory_table.selectAll()
    chosen = window.library_actions_controller.selected_inventory_paths
    paths = chosen()
    assert len(paths) == 2
    window.navigation.setCurrentRow(Workspace.HOME)
    panel = window.shell.home.health_panel
    panel.set_decode_line("3 files failed the full decode check")
    panel.decode_button.click()
    page = window.shell._decode_page
    assert not page._selection and page.mode.value() == "missing"
    qtbot.waitUntil(lambda: page.table.rowCount() == len(ITEMS))
    assert not service.audits
    page.header.back_button.click()
    assert chosen() == paths
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.shell.open_decode_verify(named=paths)
    assert page._selection == paths and page.mode.value() == "selected"


def test_home_accuracy_explains_the_comparison():
    from beatneat.ui.home_decisions import ACCURACY_DETAIL, ACCURACY_TEXT

    assert "cross-validation" not in ACCURACY_TEXT + ACCURACY_DETAIL
    assert "22,630" in ACCURACY_DETAIL


def test_empty_measurement_has_no_fingerprint_or_all_clear():
    empty = dict(
        path="Empty.mp3", empty=True, message="The file is empty.", status="measurement_failed"
    )
    summary = UnreadableFilesDialog._summary({"count": 0, "measurement_failures": {"count": 1}})
    assert "every file" not in summary
    assert "fingerprint" not in row_words(empty)[-1].lower()


def test_repair_from_unreadable_carries_only_selected_repairable_files(
    qtbot, tmp_path, monkeypatch
):
    from beatneat.ui import tools_open_audio

    window = _window(qtbot, tmp_path)
    dialog = UnreadableFilesDialog(window)
    qtbot.addWidget(dialog)
    sent = []
    monkeypatch.setattr(
        tools_open_audio, "open_flagged_repairs", lambda wiring, paths: sent.append(paths)
    )
    path = tmp_path / "Broken.flac"
    dialog.show_items(
        [
            dict(
                path="Empty.mp3",
                empty=True,
                message="The file is empty.",
                status="measurement_failed",
            ),
            dict(path=str(path), kind="damaged_frames", status="no_readable_copy"),
            dict(path="Other.mp3", kind="damaged_frames", status="no_readable_copy"),
        ]
    )
    dialog.table.selectRow(0)
    assert not dialog.repair_button.isEnabled()
    dialog.table.selectRow(1)
    dialog.repair_button.click()
    assert sent == [(path,)]
