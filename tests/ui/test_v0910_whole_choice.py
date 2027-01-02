"""A single desktop choice can span many transport requests."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import write_cover_page as covers


@pytest.mark.parametrize("stop,expected", [(500, [500]), (1000, [500, 500]), (None, [500, 500, 1])])
def test_cover_dispatch_after_progress(tmp_path: Path, request, stop, expected):
    # Each part rechecks the saved cover decisions before handing off its files.
    engine = create_database(tmp_path / "covers.sqlite3")
    request.addfinalizer(engine.dispose)
    service = Mock(session_factory=create_session_factory(engine))
    tool = covers.WriteCoverTool(
        Mock(plex_enabled=False, backup_strategy="full_file"), lambda: service
    )
    albums = tuple(
        dict(
            cohort_count=1,
            cohort_paths=[str(tmp_path / f"{i}.mp3")],
            source=str(tmp_path / f"{i}.mp3"),
            confirmation_id=str(i),
        )
        for i in range(1001)
    )
    requests = []

    def submit(docs, **kwargs):
        requests.append(len(docs))
        return dict(
            status="completed",
            run_id=str(len(requests)),
            result=dict(
                completed_count=len(docs),
                receipts=[
                    dict(source_path=d["path"], operation_id=d["confirmation_id"]) for d in docs
                ],
            ),
        )

    def progress(done, total, label):
        assert total == 1001
        if done == stop:
            tool.apply_control("cancel")

    service.execute_cover_only_batch = submit
    result = tool.apply(
        service, SimpleNamespace(context=covers._HeldWrite(service, albums, False)), progress
    )
    assert requests == expected
    assert result.count == sum(expected)
    assert len(result.not_reached) == 1001 - sum(expected)
    tool.undo(service, result.undo_operation_id)
    assert service.undo_artwork.call_count == sum(expected)


@pytest.mark.parametrize(
    "delay,second,counts",
    [(601, "a", [501]), (0, "b", [1, 500]), (601, None, [1, 500]), (0, None, [501])],
)
def test_cover_activity_and_home_use_selection_across_parts(delay, second, counts):
    from datetime import UTC, datetime, timedelta

    from beatneat.application import activity_feed as activity

    start = datetime.now(UTC)
    heads = [
        SimpleNamespace(
            journal="artwork",
            operation_id=str(i),
            transaction_kind="artwork_apply",
            event_type="COMMITTED",
            sequence=i,
            parent_operation_id=None,
            occurred_at=start + timedelta(seconds=i + (delay if i == 500 else 0)),
            source=f"song{i}.mp3",
            target=None,
            format_rename=False,
            removal_batch=None,
            selection_id=None if second is None else (second if i == 500 else "a") * 32,
        )
        for i in range(501)
    ]
    assert [c.count for c in activity.recent_changes(heads, {})] == counts
    changes = activity.recent_changes(heads, {}, source_of=activity._Sources({}, {}).of)
    rows = [activity._change_entry(c, facts={}, members={}, targets={}, unify={}) for c in changes]
    collected = SimpleNamespace(
        cover_parents={}, parents={}, put_back={}, backups={}, cover_songs={}
    )
    sessions = Mock()
    assert [
        len(activity._cover_undo_row(sessions, row, collected, {}).undo_parts)
        for row in activity._join_steps(rows, collected)
    ] == counts
    sessions.assert_not_called()


@pytest.mark.parametrize("action", ["deep_research", "research", "show_in_review", "copy"])
def test_album_action_reads_every_track_off_window_thread(qtbot, tmp_path, action):
    from threading import get_ident

    from PySide6.QtCore import QObject
    from PySide6.QtGui import QGuiApplication
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from beatneat.ui.albums_controller import AlbumsController
    from beatneat.ui.service_task import TaskRunner
    from beatneat.ui.track_menu_controller import TrackMenuController

    engine = create_engine("sqlite:///" + str(tmp_path / "songs.db"))
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE inventory_records(id INTEGER PRIMARY KEY,path)")
        conn.exec_driver_sql(
            "INSERT INTO inventory_records(id,path) VALUES(?,?)",
            [(i, f"song{i}.mp3") for i in range(1, 1002)],
        )
    seen = []
    event.listen(engine, "before_cursor_execute", lambda *args: seen.append(get_ident()))
    entries = [
        SimpleNamespace(record_ids=tuple(range(i, i + 11)), tracks=11) for i in range(1, 1002, 11)
    ]
    controller = AlbumsController.__new__(AlbumsController)
    QObject.__init__(controller)
    controller._closed = False
    controller.view = Mock()
    controller.host = Mock()
    controller.host.session_factory.return_value = sessionmaker(engine)
    controller.selected_entries = lambda: entries
    controller.path_runner = TaskRunner(controller)
    if action == "copy":
        menu = Mock(_window=SimpleNamespace(albums_controller=controller))
        QGuiApplication.clipboard().clear()
        TrackMenuController._album_copy_item(menu, entries).trigger()
    else:
        controller.act(action)
    qtbot.waitUntil(lambda: not controller.path_runner.busy)
    if action == "copy":
        assert len(QGuiApplication.clipboard().text().splitlines()) == 1001
    else:
        assert len(getattr(controller.host, action).call_args.args[0]) == 1001
    assert seen and get_ident() not in seen
    engine.dispose()


def test_large_album_handoff(qtbot, tmp_path):
    """Use an isolated synthetic inventory or a disposable copy of a scale fixture."""
    import os
    from itertools import pairwise
    from time import monotonic

    from PySide6.QtCore import QObject, QTimer
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from beatneat.db.inventory_scope import library_files
    from beatneat.db.models import InventoryRecordModel
    from beatneat.ui.albums_controller import AlbumsController
    from beatneat.ui.service_task import TaskRunner

    fixture = os.environ.get("BEATNEAT_COPIED_SYNTHETIC_INVENTORY")
    database = Path(fixture) if fixture else tmp_path / "selection.db"
    engine = create_engine("sqlite:///" + str(database))
    factory = sessionmaker(engine)
    if fixture:
        with factory() as session:
            ids = tuple(
                session.scalars(
                    select(InventoryRecordModel.id).where(*library_files(session)).limit(300000)
                )
            )
    else:
        ids = tuple(range(1, 300001))
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE inventory_records(id INTEGER PRIMARY KEY,path)")
            conn.exec_driver_sql(
                "INSERT INTO inventory_records(id,path) VALUES(?,?)",
                [(i, f"song{i}.mp3") for i in ids],
            )
    assert len(ids) == 300000
    controller = AlbumsController.__new__(AlbumsController)
    QObject.__init__(controller)
    controller._closed = False
    controller.view = Mock()
    controller.host = Mock()
    controller.host.session_factory.return_value = factory
    controller.path_runner = TaskRunner(controller)
    controller.selected_entries = lambda: [SimpleNamespace(tracks=len(ids), record_ids=ids)]
    ticks = []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(monotonic()))
    timer.start(10)
    ticks.append(monotonic())
    controller.act("deep_research")
    qtbot.waitUntil(lambda: not controller.path_runner.busy, timeout=90000)
    ticks.append(monotonic())
    timer.stop()
    engine.dispose()
    assert len(controller.host.deep_research.call_args.args[0]) == len(ids)
    gap = max(b - a for a, b in pairwise(ticks))
    print(f"window gap {gap:.3f}s")
    if fixture:
        assert gap < 0.25


@pytest.mark.parametrize("action", ["rename", "remove", "repair", "frames", "playlist"])
def test_library_selection_reaches_preview(action, tmp_path):
    from beatneat.ui.audio_tools_controller import AudioToolsController
    from beatneat.ui.library_actions_controller import LibraryActionsController
    from beatneat.ui.library_delete_controller import LibraryDeleteController
    from beatneat.ui.track_menu_controller import TrackMenuController

    paths = tuple(tmp_path / f"{i}.mp3" for i in range(501))
    w = Mock(_safe_mode=False)
    w._reject_start_while_busy.return_value = False
    w._background_processing_conflicts.return_value = False
    w.track_menu_controller.server_change_blocker.return_value = None
    w.writer_lease_controller.server_click.return_value = False
    w._user_settings.media_server_navidrome.mappings = ("local",)
    w.library_actions_controller.inventory_selection_count.return_value = len(paths)
    w.library_actions_controller.selected_inventory_paths.return_value = paths
    controller = Mock(_window=w, _lossless_phase=None, _frame_phase=None)
    controller.job.thread = None
    if action == "rename":
        assert LibraryActionsController.rename_readiness(
            controller, len(paths), "Library", busy=False
        )[0]
    elif action == "remove":
        LibraryDeleteController.start_recoverable_library_delete(controller, paths)
        controller._start_removal_preview.assert_called_once_with(paths)
    elif action == "repair":
        AudioToolsController._start_lossless_repair(controller, "flac")
        controller._run_lossless_worker.assert_called_once()
    elif action == "frames":
        AudioToolsController.repair_selected_truncated_frames(controller)
        controller._start_frame_worker.assert_called_once()
    else:
        item = TrackMenuController._plex_playlist_item(controller, paths)
        assert item.enabled
        item.trigger()
        w.tools_wiring.open_plex_playlists.assert_called_once_with(paths=paths)
        w._user_settings.media_server_navidrome.mappings = ()
        w.plex_sync_controller.plex_setup_blocker.return_value = "Connect first"
        item = TrackMenuController._plex_playlist_item(controller, paths)
        assert not item.enabled and "Connect first" in item.text


@pytest.mark.parametrize("tool", ["LibraryDelete", "AudioRepair", "TruncatedFrameRepair"])
def test_large_preview_transport(tool):
    from beatneat.automation import api

    model = getattr(api, tool + ("Request" if tool == "TruncatedFrameRepair" else "PreviewRequest"))
    args = {"paths": [f"song{i}.mp3" for i in range(257)]}
    if tool == "TruncatedFrameRepair":
        args["preview_id"] = "preview"
    assert len(model.model_validate(args).paths) == 257


def test_large_rename_keeps_selected_paths_in_batch_preview(monkeypatch, tmp_path):
    from beatneat.domain.rename_batch_requests import RenameBatchPreviewRequest
    from beatneat.ui import filename_rename_controller as renames

    paths = tuple(tmp_path / f"{i}.mp3" for i in range(257))
    window = Mock(_safe_mode=False)
    window._blocking_job_key.return_value = None
    renames.FilenameRenameController._rename(Mock(_window=window), paths, "Library")
    window.library_page.show_whole_rename.assert_called_once_with(selected=paths)
    request = RenameBatchPreviewRequest(selected_paths=list(map(str, paths)))
    assert request.selected_paths == list(map(str, paths))
    with pytest.raises(ValueError):
        RenameBatchPreviewRequest(selected_paths=[])


def test_no_rename_of_unselected_album_members():
    from beatneat.application.whole_rename import _selected_groups

    rows = [
        SimpleNamespace(path=Path(f"{i}.mp3"), record_id=i + 1, album="Album") for i in range(4)
    ]
    groups = {0: rows[:2], 1: rows[2:3], 2: rows[3:]}
    chosen, held = _selected_groups(groups, [rows[0].path, rows[2].path])
    assert chosen == {1: rows[2:3]}
    assert [song.source for album in held for song in album.songs] == [rows[0].path]
    assert all(album.reason for album in held)


def test_show_in_library_passes_every_path_through_all_three_layers(tmp_path):
    from beatneat.ui.assistant_hooks import AssistantHooks
    from beatneat.ui.library_page import LibraryPage
    from beatneat.ui.track_menu_controller import TrackMenuController

    paths = tuple(tmp_path / f"{i}.mp3" for i in range(1001))
    w = Mock()
    owner = Mock(_window=w)
    w.library_page.show_tracks_in_library.side_effect = lambda *args, **kwargs: (
        LibraryPage.show_tracks_in_library(owner, *args, **kwargs)
    )
    w.assistant_hooks.show_assistant_tracks_in_library.side_effect = lambda *args: (
        AssistantHooks.show_assistant_tracks_in_library(owner, *args)
    )
    TrackMenuController.show_in_library_item(owner, paths, source="Albums").trigger()
    assert w.inventory_model.set_filter.call_args.args[0].scope_files == paths


def test_sqlite_matches_the_last_selected_file(tmp_path):
    from sqlalchemy import create_engine, select

    from beatneat.db.inventory_scope import normalize_path, scope_expressions
    from beatneat.db.models import InventoryRecordModel
    from beatneat.domain.library import InventoryFilter

    paths = tuple(tmp_path / f"{i}.mp3" for i in range(1001))
    scope = InventoryFilter(scope_files=paths, scope_required=True)
    with create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE inventory_records(id INTEGER,normalized_path,status,filename)"
        )
        conn.exec_driver_sql(
            "INSERT INTO inventory_records VALUES(1,?,'ok','song.mp3')",
            (normalize_path(paths[-1]),),
        )
        assert conn.scalar(select(InventoryRecordModel.id).where(*scope_expressions(scope))) == 1


def test_no_silent_shortening_subset():
    from beatneat.ui.filename_rename_controller import FilenameRenameController

    owner = Mock()
    paths = tuple(Path(f"{i}.mp3") for i in range(257))
    FilenameRenameController.shorten_paths(owner, paths)
    assert owner._rename.call_args.args[0] == paths


def test_disabled_playlist_always_names_the_blocker(qtbot):
    from PySide6.QtWidgets import QWidget

    from beatneat.ui.track_context_menu import TrackMenuItem, TrackMenuSpec, build_track_menu
    from beatneat.ui.track_menu_controller import PLEX

    parent = QWidget()
    qtbot.addWidget(parent)
    item = TrackMenuItem(
        key="plex_playlists", text="Playlists", group=PLEX, changes="records", trigger=Mock()
    )
    reason = "Another copy is updating the Library."
    menu = build_track_menu(TrackMenuSpec("library", 501, [item]), parent, blocker=lambda _: reason)
    (action,) = menu.actions()
    assert not action.isEnabled()
    assert reason in action.text()


@pytest.mark.parametrize("with_ready", [True, False])
def test_frame_preview_never_calls_an_unreadable_selection_clear(with_ready, monkeypatch):
    from beatneat.ui import audio_tools_controller as tools

    files = [dict(path="missing.mp3", repairable=False, message="offline")]
    if with_ready:
        files.append(dict(path="song.mp3", repairable=True, removed_bytes=1))
    preview = dict(items=files, backup_strategy="full_file", repairable_count=int(with_ready))
    window = Mock()
    prepared = tools._RepairPreview(None, None, tuple(Path(row["path"]) for row in files), preview)
    ask = Mock(return_value=False)
    monkeypatch.setattr(tools, "confirm_write", ask)
    tools.AudioToolsController._confirm_frame_repair(Mock(_window=window), prepared)
    if with_ready:
        assert "missing.mp3" in " ".join(ask.call_args.args[1].problems)
    else:
        ask.assert_not_called()
        label = window.library_page.audio_integrity_status
        assert label.setText.call_args.args[0] != tools.words.AUDIO_AUDIT_NONE()
        assert "missing.mp3" in label.setToolTip.call_args.args[0]
