"""Activity reads the exact album cover receipt and explains its local file change."""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from unittest.mock import Mock

import pytest
from tests.unit.application.test_album_cover_plan import picture, saved_album

from beatneat.application import album_cover_transactions
from beatneat.application.activity_feed import (
    ActivityEntry,
    ActivityTrack,
    find_entry,
    read_activity_detail,
)
from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.ui import activity_wiring, activity_workspace, home_activity
from beatneat.ui.activity_wiring import ActivityController, tool_undo_spec

_COVERS = "media_servers.kodi.album_covers."


@pytest.mark.parametrize("replace", [False, True])
def test_activity_names_the_album_and_follows_its_one_receipt(
    tmp_path: Path, replace: bool
) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        target = path.parent / ("Cover.JPG" if replace else "folder.jpg")
        if replace:
            target.write_bytes(picture("blue"))
        preview = service.invoke(
            _COVERS + "preview",
            {"device": device, "path": str(path), "replace_existing": replace},
        )
        receipt = preview["confirmation_id"]
        key = f"album_cover_file:{receipt}"
        factory = service.session_factory
        assert find_entry(factory, key) is None
        service.invoke(_COVERS + "execute", {"confirmation_id": receipt})
        row = find_entry(factory, key)
        assert row is not None and row.outcome == "done"
        assert row.writes_files and row.in_filter("artwork") and row.in_filter("file_changes")
        assert "Synthetic Source Album" in row.title and row.matches(device)
        assert row.undo_operation == _COVERS + "undo" and row.undo_operation_id == receipt
        assert row.journal in activity_workspace.STEP_JOURNALS
        assert home_activity.needs_detail(row) and home_activity.row_shape(row) == "picture"
        detail = read_activity_detail(factory, row)
        assert len(detail.tracks) == 1 and detail.tracks[0].path == str(target)
        assert ("original" if replace else "recovery folder") in detail.tracks[0].detail.lower()
        spec = tool_undo_spec(row)
        assert str(target) in spec.scope and "Synthetic Source Album" in spec.title
        assert spec.summary == detail.tracks[0].detail
        assert "audio files" in spec.unchanged and "Kodi's cover cache" in spec.unchanged
        assert {step.journal for step in detail.steps} == {"album_cover_file"}
        assert {step.operation_id for step in detail.steps} == {receipt}
        assert [step.event_type for step in detail.steps] == [
            "PREVIEWED",
            "INTENT_RECORDED",
            "PREPARED",
            "COMMITTED",
        ]
        assert "cover" in activity_workspace.step_words(detail.steps[2]).lower()
        service.invoke(_COVERS + "undo", {"operation_id": receipt})
        undone = find_entry(factory, key)
        assert undone is not None and undone.outcome == "undone"
        assert "Synthetic Source Album" in undone.title
        assert not undone.undo_operation and not undone.undo_operation_id
        assert read_activity_detail(factory, undone).steps[-1].event_type == "UNDONE"


def test_unsettled_cover_identifies_album_and_withholds_undo(tmp_path: Path) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        preview = service.invoke(
            _COVERS + "preview",
            {"device": device, "path": str(path), "replace_existing": False},
        )
        receipt = preview["confirmation_id"]
        key = f"album_cover_file:{receipt}"
        factory = service.session_factory
        store = album_cover_transactions.album_cover_store(factory)
        service.invoke(_COVERS + "execute", {"confirmation_id": receipt})
        intent = store.advance(store.transaction(receipt)[-1], "UNDO_INTENT")
        waiting = find_entry(factory, key)
        assert waiting is not None and waiting.outcome == "interrupted"
        assert "Synthetic Source Album" in waiting.title and not waiting.undo_operation
        retry = store.advance(intent, "UNDO_ABORTED")
        ready = find_entry(factory, key)
        assert ready is not None and ready.undo_operation_id == receipt
        store.advance(store.advance(retry, "UNDO_INTENT"), "RECOVERY_REQUIRED")
        refused = find_entry(factory, key)
        assert refused is not None and refused.outcome == "failed"
        assert "Synthetic Source Album" in refused.title and "recovery" in refused.title.lower()
        assert refused.undo_operation == "history.sidecar_settlement.preview"
        assert refused.undo_operation_id == receipt
        assert receipt in refused.tracks[0].detail


def _activity_undo(
    monkeypatch: pytest.MonkeyPatch, *, accept: bool = True, local: bool = False
) -> Mock:
    """Drive the real controller methods on a stub window, recording the one worker."""
    controller = Mock()
    controller._closed = False
    controller._window.shell.undo_blocked_reason.return_value = ""
    controller._window.writer_lease_controller.server_click.return_value = False
    if local:
        lease = controller._window.writer_lease_controller
        lease.tool_server_holder.return_value = None
        lease.unrouted_tool_reason.return_value = None
        lease.change_refused.return_value = False
    controller._undo_runner.busy = False
    controller._tool_undo = ActivityController._tool_undo
    controller._undo_writer_blocker = partial(ActivityController._undo_writer_blocker, controller)
    controller._on_tool_undo_failed = partial(ActivityController._on_tool_undo_failed, controller)
    monkeypatch.setattr(activity_wiring, "confirm_write", lambda *_args: accept)
    now = datetime.now(UTC)
    entry = ActivityEntry(
        "album_cover_file:one",
        "tool",
        ("artwork",),
        "Saved an album cover · Album",
        "folder.jpg",
        now,
        now,
        journal="album_cover_file",
        source="album_cover_file",
        operation_ids=("one",),
        undo_operation=_COVERS + "undo",
        undo_operation_id="one",
        tracks=(ActivityTrack("Album", "Undo moves the picture to recovery.", "folder.jpg"),),
    )
    assert ActivityController.can_undo(controller, entry)
    ActivityController.undo(controller, entry)
    return controller


def test_undo_uses_the_expected_writer_and_verifies_the_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller = _activity_undo(monkeypatch)
    window = controller._window
    lease = window.writer_lease_controller
    server = lease.connect_tool_server.return_value
    server.run_operation.return_value = {
        "status": "undone",
        "operation_id": "one",
        "message": "Verified.",
    }
    controller._plex_after.return_value = ("", None)  # a cover file tells Plex nothing here
    operation, work = controller._undo_runner.start.call_args.args
    reply = work(Mock())
    assert operation == _COVERS + "undo"
    lease.connect_tool_server.assert_called_once_with(
        expected_holder=lease.tool_server_holder.return_value
    )
    server.call.assert_not_called()
    server.run_operation.assert_called_once()
    assert server.run_operation.call_args.args == (operation, {"operation_id": "one"})
    window._create_ui_automation_service.assert_not_called()
    ActivityController._on_tool_undone(controller, operation, reply)
    assert window.shell.announce.call_args.args[1] == "Verified."
    window.tools_wiring.after_tool_write.assert_called_once_with("album_cover_file")


def test_desktop_writer_checks_its_lease_then_undoes_just_this_cover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller = _activity_undo(monkeypatch, local=True)
    window = controller._window
    _, work = controller._undo_runner.start.call_args.args
    work(Mock())
    window.writer_lease_controller.change_refused.assert_called_once()
    window.writer_lease_controller.connect_tool_server.assert_not_called()
    service = window._create_ui_automation_service.return_value
    service.invoke.assert_called_once_with(_COVERS + "undo", {"operation_id": "one"})
    service.close.assert_called_once()


def test_cancel_or_lost_writer_never_falls_back_to_a_local_cover_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cancelled = _activity_undo(monkeypatch, accept=False)
    cancelled._undo_runner.start.assert_not_called()
    controller = _activity_undo(monkeypatch)
    window = controller._window
    window.writer_lease_controller.connect_tool_server.return_value = None
    _, work = controller._undo_runner.start.call_args.args
    with pytest.raises(DesktopServerUnavailable):
        work(Mock())
    window._create_ui_automation_service.assert_not_called()


@pytest.mark.parametrize(
    "reply",
    [
        None,
        {"status": "undone"},
        {"status": "undone", "operation_id": "two"},
        {"status": "failed", "operation_id": "one"},
    ],
)
def test_unverified_undo_never_announces_success(
    monkeypatch: pytest.MonkeyPatch, reply: object
) -> None:
    controller = _activity_undo(monkeypatch)
    ActivityController._on_tool_undone(controller, _COVERS + "undo", reply)
    controller._window.shell.announce.assert_not_called()
    controller._window._show_operation_warning.assert_called_once()
    assert "Look in Activity" in controller.workspace.show_notice.call_args.args[0]
    controller.mark_stale.assert_called_once()


@pytest.mark.parametrize("changed_writer", [False, True])
def test_activity_undo_compares_the_subset_before_using_the_same_writer(
    monkeypatch: pytest.MonkeyPatch, changed_writer: bool
) -> None:
    controller = _activity_undo(monkeypatch)
    controller._undo_runner.reset_mock()
    window = controller._window
    lease = window.writer_lease_controller
    lease.tool_server_holder.return_value = "writer"
    server = lease.connect_tool_server.return_value
    preview = _COVERS + "group.undo.preview"
    execute = _COVERS + "group.undo.execute"
    row = replace(
        controller._undo_entry,
        source="album_cover_group",
        key="album_cover_group:selection",
        operation_ids=("one", "two"),
        undo_operation_id="selection",
        undo_operation=preview,
        tracks=(
            ActivityTrack("Album", "Saved.", "folder.jpg"),
            ActivityTrack("Second", "Saved.", "two.jpg"),
        ),
    )
    controller._confirm_picture_group = partial(
        ActivityController._confirm_picture_group, controller
    )
    asked = []

    def confirm(_parent, spec):
        asked.append(spec)
        if changed_writer:
            lease.tool_server_holder.return_value = "different"
        return True

    monkeypatch.setattr(activity_wiring, "confirm_write", confirm)
    ActivityController.undo(controller, row)
    assert not asked
    phase, read = controller._undo_runner.start.call_args.args
    assert phase == preview
    server.run_operation.return_value = {
        "group_id": "selection",
        "status": "ready",
        "confirmation_id": "matching",
        "count": 1,
        "total": 2,
        "items": [{"operation_id": "one", "album": "Album", "target": "folder.jpg"}],
        "skipped": [
            {"operation_id": "two", "album": "Second", "target": "two.jpg", "reason": "Changed."}
        ],
    }
    result = read(Mock())
    assert server.run_operation.call_args.args == (preview, {"group_id": "selection"})
    server.call.assert_not_called()
    ActivityController._on_tool_undone(controller, phase, result)
    assert len(asked) == 1 and "Changed." in asked[0].plain_text()
    assert len(asked[0].rows) == 1 and "Undo 1 picture" in asked[0].confirm_label
    if changed_writer:
        assert controller._undo_runner.start.call_count == 1
    else:
        phase, write = controller._undo_runner.start.call_args.args
        assert phase == execute
        server.run_operation.return_value = {
            "status": "undone",
            "operation_ids": ["one"],
            "group_id": "selection",
            "total": 1,
            "done_count": 1,
            "problems": [],
        }
        reply = write(Mock())
        assert server.run_operation.call_args.args[:2] == (execute, {"confirmation_id": "matching"})
        ActivityController._on_tool_undone(controller, phase, reply)
        assert window.shell.announce.called
