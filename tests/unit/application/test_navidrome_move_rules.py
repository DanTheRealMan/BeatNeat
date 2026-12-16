"""Only moves into a folder being reread wait for the scanner."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import PureWindowsPath
from threading import Event

import pytest
from sqlalchemy import event
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.application.test_format_conversion_transactions import _OPTIONS, FakeCodec, _setup
from tests.unit.application.test_metadata_mutation import (
    _approve_manifest,
    _complete_projection,
    _decision_id,
    _identity,
    _managed_values,
    _write_source,
)
from tests.unit.application.test_navidrome_scan_worker import (
    _connection,
    _save,
    _Scanner,
    _status,
    _undo,
    _worker,
    database,
)
from tests.unit.application.test_v0742_lossless_conversion_service import Harness, _convert
from tests.unit.db.test_navidrome_scan_state import SCOPE

from beatneat.application.filename_rename import FilenameRenameError, FilenameRenameService
from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.mutation_plan import MutationAuthorization, build_mutation_manifest
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.navidrome_scan_state import read_scan_snapshot
from beatneat.providers.media_server_http import MediaServerRequestError

__all__ = ["database"]


def _rename(database, tmp_path):
    source = _seed_track(database, tmp_path / "Music" / "Album")
    service = FilenameRenameService(database)
    plan = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "Recovery",
    ).plan
    return (
        source,
        plan.members[0].target_path,
        lambda: service.execute(plan, confirmation_id=plan.plan_id),
    )


def test_move_waits_only_for_the_running_folder_and_until_its_proof(database, tmp_path):
    from beatneat.application.navidrome_moves import move_intent

    connection = _connection(tmp_path)
    _save(database, connection)
    _undo(database, tmp_path)
    scanner = _Scanner(_status(), _status(1), _status(2, "full-selective"))
    worker = _worker(database, scanner, connection)
    entered, finished = Event(), Event()
    music = tmp_path / "Music"

    def incoming():
        entered.set()
        with move_intent(database, (music / "Album" / "Disc" / "New.mp3",)):
            finished.set()

    with ThreadPoolExecutor(max_workers=1) as executor:

        def during():
            if len(scanner.requests) == 2:
                with move_intent(database, (music / "Albums" / "Other.mp3",)):
                    assert scanner.reads == 2
                executor.submit(incoming)
                assert entered.wait(2) and not finished.wait(0.05)

        scanner.at_start = during
        assert worker.scan()["status"] == "proven"
        assert finished.wait(2)
    assert scanner.reads == 3


def test_a_timeout_leaves_no_rename_intent_or_backup(database, tmp_path, monkeypatch):
    from beatneat.application import navidrome_moves

    monkeypatch.setattr(navidrome_moves, "_WAIT_SECONDS", 0.01)
    connection = _connection(tmp_path)
    _save(database, connection)
    _undo(database, tmp_path)
    source, target, rename = _rename(database, tmp_path)
    scanner = _Scanner(_status(), _status(1), _status(2, "full-selective"))
    worker = _worker(database, scanner, connection)

    def during():
        if len(scanner.requests) == 2:
            with pytest.raises(FilenameRenameError, match=r"Navidrome.*Try again"):
                rename()
            assert source.exists() and not target.exists()
            assert (
                dict(read_scan_snapshot(database, SCOPE).positions)["filename_rename_events"] == 0
            )
            assert not (tmp_path / "Recovery" / "filename-renames").exists()

    scanner.at_start = during
    assert worker.scan()["status"] == "proven"
    rename()
    assert target.exists()


@pytest.mark.parametrize("state", ["idle", "running", "away", "expired", "off"])
def test_a_new_writer_checks_only_a_recent_reread_in_a_mapped_library(state, database, tmp_path):
    from beatneat.application.navidrome_moves import move_intent

    connection = _connection(tmp_path)
    _save(database, connection)
    _undo(database, tmp_path)
    scanner = _Scanner(_status(), _status(1))
    scanner.at_start = lambda: setattr(scanner, "stopped", len(scanner.requests) == 2)
    assert (
        _worker(database, scanner, connection).scan(cancelled=lambda: scanner.stopped)["status"]
        == "stopped"
    )
    if state == "off":
        connection = connection.model_copy(update={"enabled": False})
        _save(database, connection)
    reply = (
        MediaServerRequestError("Away", reason="unreachable")
        if state == "away"
        else _status(1, state="running" if state == "running" else "idle")
    )
    resumed = _Scanner(reply)
    if state == "expired":
        resumed.now += 600
    worker = _worker(database, resumed, connection)
    worker.resume_move_guard()
    with move_intent(database, (tmp_path / "Outside" / "Song.mp3",)):
        assert resumed.reads == 0
    mapped = (tmp_path / "Music" / "Different" / "Song.mp3",)
    if state in {"running", "away"}:
        with (
            pytest.raises(ValueError, match=r"Navidrome.*Try again"),
            move_intent(database, mapped),
        ):
            pytest.fail("admitted during a possible selective scan")
        assert resumed.reads > 0 and resumed.now <= 1010
        resumed.now += 600
    with move_intent(database, mapped):
        pass
    if state == "idle":
        assert resumed.reads == 1 and read_scan_snapshot(database, SCOPE).reread_started_at is None
    if state in {"expired", "off"}:
        assert not resumed.reads
    assert not resumed.requests


def test_a_move_entering_its_journal_defers_the_reread(database, tmp_path):
    from beatneat.application.navidrome_moves import move_intent

    connection = _connection(tmp_path)
    _save(database, connection)
    _undo(database, tmp_path)
    scanner = _Scanner(_status(), _status(1))
    worker = _worker(database, scanner, connection)
    worker.resume_move_guard()
    with move_intent(database, (tmp_path / "Music" / "Album" / "Song.mp3",)):
        assert worker.scan()["reason"] == "busy"
    assert scanner.requests == [()]


def test_off_path_checks_no_database_and_takes_no_lock(database, tmp_path):
    from beatneat.application.navidrome_moves import move_intent

    def forbid(*_):
        pytest.fail("disabled Navidrome queried the journal")

    engine = database.kw["bind"]
    event.listen(engine, "before_cursor_execute", forbid)
    try:
        with move_intent(database, (tmp_path / "Music" / "Track.mp3",)):
            pass
    finally:
        event.remove(engine, "before_cursor_execute", forbid)


@pytest.mark.parametrize("program", ["filename", "apply", "format", "lossless"])
def test_all_path_changes_and_their_undo_pass_their_destination_at_durable_intent(
    program, database, tmp_path, monkeypatch
):
    from contextlib import contextmanager

    from beatneat.application import navidrome_moves

    recorded, active = [], []

    @contextmanager
    def watch(factory, paths, **kwargs):
        assert factory is database
        active.extend(paths)
        try:
            yield
        finally:
            active.clear()

    def intent(connection, cursor, sql, params, context, many):
        if sql.startswith("INSERT INTO") and (
            "INTENT_RECORDED" in params or "STARTED" in params or "UNDO_STARTED" in params
        ):
            recorded.extend(active)

    monkeypatch.setattr(navidrome_moves, "move_intent", watch)
    engine = database.kw["bind"]
    event.listen(engine, "before_cursor_execute", intent)
    try:
        if program == "filename":
            source, target, rename = _rename(database, tmp_path)
            FilenameRenameService(database).undo(rename().operation_id)
        elif program == "apply":
            library = tmp_path / "Music"
            library.mkdir()
            source = library / "Original.mp3"
            _write_source(source)
            store = FileTransactionEventStore(database)
            manifest = build_mutation_manifest(
                decision_id=_decision_id("reviewed-track"),
                source=_identity(source),
                managed_values=_managed_values(),
                library_root=library,
                target_relative_path=PureWindowsPath("Album/Track.mp3"),
                backup_root=tmp_path / "Recovery",
            )
            target = manifest.target_path
            _approve_manifest(store, manifest)
            executor = MetadataMutationExecutor(event_store=store)
            receipt = executor.apply(
                manifest=manifest,
                authorization=MutationAuthorization(
                    manifest.manifest_id, True, True, "candidate-1"
                ),
            )
            _complete_projection(store, receipt.operation_id)
            executor.undo(receipt)
        elif program == "format":
            codec = FakeCodec()
            other, root, item, _ = _setup(tmp_path, "Song.wav", codec)
            other.kw["bind"].dispose()
            source, target = item.source, item.target
            transaction = FormatConversionTransactions(database)
            result = transaction.execute(
                item,
                options=_OPTIONS,
                recovery_root=root,
                run_id="e" * 32,
                codec=codec,
                apply_tags=lambda *_: None,
            )
            transaction.undo(result.entry_id)
        else:
            root = tmp_path / "Lossless"
            root.mkdir()
            harness = Harness(root)
            harness.engine.dispose()
            harness.store = LosslessConversionEventStore(database)
            source = harness.media / "Song.wav"
            target = source.with_suffix(".flac")
            write_wav(source)
            service = harness.service()
            operation = _convert(service, source)["items"][0]
            service.undo(operation["operation_id"])
        assert recorded == [target, source]
    finally:
        event.remove(engine, "before_cursor_execute", intent)
