"""Kodi album covers use one confirmed receipt per file and show the exact local scope."""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QLabel, QWidget
from pytestqt.qtbot import QtBot

from beatneat.ui import write_confirmation
from beatneat.ui.tool_catalog import TOOL_ALIASES
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.write_confirmation import WriteConfirmationPanel, WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.ui.kodi_album_cover_tool import KodiAlbumCoverTool

CHECK = "media_servers.kodi.album_covers.check"
PREVIEW = "media_servers.kodi.album_covers.preview"
EXECUTE = "media_servers.kodi.album_covers.execute"
UNDO = "media_servers.kodi.album_covers.undo"
SCAN_PREVIEW = "media_servers.kodi.album_covers.scan.preview"
SCAN = "media_servers.kodi.album_covers.scan"
GROUP = "media_servers.kodi.album_covers.group."
DEVICE = {"device": "Den"}


def _picture(colour: str) -> str:
    contents = BytesIO()
    Image.new("RGB", (40, 40), colour).save(contents, "JPEG")
    return base64.b64encode(contents.getvalue()).decode("ascii")


def _item(number: int, state: str = "new") -> dict[str, Any]:
    album = f"Clouds {number}"
    folder = f"M:/Music/Blue Bell/{album}"
    return {
        "album": album,
        "path": f"{folder}/01 Sun.mp3",
        "target": f"{folder}/{'Cover.JPG' if state == 'replace' else 'folder.jpg'}",
        "state": state,
        "reason": "This is a PNG." if state == "held" else state,
        "size_bytes": 1234,
        "existing_size_bytes": 456 if state == "replace" else None,
    }


class Service:
    def __init__(self, *items: dict[str, Any]) -> None:
        self.items = items
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.changes: dict[str, Any] = {}
        self.completed = 0
        self.fail_at = 0

    def check_kodi_album_covers(self, device: str, *, progress, is_cancelled) -> dict[str, Any]:
        return self.invoke(CHECK, {"device": device})

    def invoke(self, operation: str, arguments: dict[str, Any], *, controls=None) -> dict[str, Any]:
        self.calls.append((operation, arguments))
        if operation == GROUP + "preview":
            assert arguments == {**DEVICE, "paths": [item["path"] for item in self.items]}
            return {
                "confirmation_id": "selection",
                "group_id": "selection",
                "status": "ready",
                **DEVICE,
                "count": len(self.items),
                "items": [{**item, "operation_id": f"plan-{item['album']}"} for item in self.items],
            }
        if operation == GROUP + "execute":
            hooks = controls.hooks("items")
            problems = []
            ids = []
            for item in self.items:
                if hooks["is_cancelled"]():
                    break
                if self.completed + 1 == self.fail_at:
                    problems.append(f"{item['target']} folder changed")
                    break
                self.completed += 1
                ids.append(f"plan-{item['album']}")
                hooks["progress"](self.completed, len(self.items), "Saved")
            return {
                "group_id": "selection",
                "operation_ids": ids,
                "done_count": self.completed,
                "total": len(self.items),
                "problems": problems,
                "status": "written" if self.completed == len(self.items) else "stopped",
            }
        if operation == GROUP + "undo.preview":
            assert arguments == {"group_id": "selection"}
            return {
                "group_id": "selection",
                "confirmation_id": "matching",
                "status": "ready",
                "count": 1,
                "total": 2,
                "items": [{**self.items[0], "operation_id": "plan-Clouds 1"}],
                "skipped": [
                    {
                        **self.items[1],
                        "operation_id": "plan-Clouds 2",
                        "reason": "Changed since Save.",
                    }
                ],
            }
        if operation == GROUP + "undo.execute":
            assert arguments == {"confirmation_id": "matching"}
            return {
                "group_id": "selection",
                "operation_ids": ["plan-Clouds 1"],
                "total": 1,
                "done_count": 1,
                "status": "undone",
                "problems": [],
            }
        if operation == CHECK:
            return {"items": self.items}
        if operation == PREVIEW:
            item = next(item for item in self.items if item["path"] == arguments["path"])
            return {
                **item,
                "confirmation_id": f"plan-{item['album']}",
                "new_picture": _picture("blue"),
                "current_picture": _picture("red") if item["state"] == "replace" else None,
                **self.changes,
            }
        if operation == EXECUTE:
            if self.completed + 1 == self.fail_at:
                raise ValueError("The folder changed.")
            self.completed += 1
            return {
                "status": "written",
                "message": "Cover saved.",
                "operation_id": arguments["confirmation_id"],
            }
        assert operation == UNDO
        return {
            "message": "Original picture restored.",
            "operation_id": arguments["operation_id"],
            "status": "undone",
        }


def _progress(_done: int, _total: int, _text: str) -> None:
    pass


def _tool() -> KodiAlbumCoverTool:
    assert TOOL_ALIASES["kodi_album_covers"].key == "media_servers"
    from beatneat.ui.kodi_album_cover_tool import KodiAlbumCoverTool

    return KodiAlbumCoverTool()


def test_cover_check_keeps_the_reason_and_refuses_unrelated_or_mixed_scopes() -> None:
    tool = _tool()
    service = Service(_item(1), _item(2, "replace"), _item(3, "unchanged"), _item(4, "held"))
    with pytest.raises(ValueError, match="Name the Kodi device first"):
        tool.audit(service, _progress, lambda: False)
    assert not service.calls
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    assert [row.selectable for row in rows] == [True, True, False, False]
    assert "PNG" in tool.why(rows[3]).text
    assert not rows[0].needs_choice and rows[1].needs_choice
    for selected in (rows[:2], rows[2:], rows[:1] * 2):
        assert tool.preview(service, selected, query=DEVICE).spec is None
    assert tool.preview(service, rows[:1], query={"device": "Loft"}).spec is None
    assert service.calls == [(CHECK, DEVICE)]


def test_replacing_one_cover_requires_both_pictures_and_explicit_consent(qtbot: QtBot) -> None:
    tool = _tool()
    item = _item(1, "replace")
    service = Service(item)
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    preview = tool.preview(service, rows, query=DEVICE)
    assert preview.spec is not None
    panel = WriteConfirmationPanel(preview.spec)
    qtbot.addWidget(panel)
    panel.show()
    for kind, size in (("Current", "456 bytes"), ("New", "1.23 KB")):
        label = panel.findChild(QLabel, f"write{kind}Picture")
        assert label is not None and not label.pixmap().isNull()
        assert kind in label.accessibleName() and size in label.accessibleName()
        assert size in preview.spec.plain_text()
    assert not panel.confirm_button.isEnabled()
    assert panel.acknowledgement_box is not None
    qtbot.keyClick(panel.acknowledgement_box, Qt.Key.Key_Space)
    assert panel.confirm_button.isEnabled()
    assert item["target"] in preview.spec.plain_text()
    assert item["path"] in preview.spec.plain_text()
    outcome = tool.apply(service, preview, _progress)
    assert (outcome.count, outcome.undo_operation_id) == (1, "plan-Clouds 1")
    assert item["target"] in tool.undo_spec(outcome).plain_text()
    assert "restored" in tool.undo(service, outcome.undo_operation_id)
    assert service.calls == [
        (CHECK, DEVICE),
        (PREVIEW, {**DEVICE, "path": item["path"], "replace_existing": True}),
        (EXECUTE, {"confirmation_id": "plan-Clouds 1"}),
        (UNDO, {"operation_id": "plan-Clouds 1"}),
    ]


def test_an_undrawable_replacement_stays_blocked_after_consent(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _tool()
    service = Service(_item(1, "replace"))
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    preview = tool.preview(service, rows, query=DEVICE)
    assert preview.spec is not None
    monkeypatch.setattr(write_confirmation, "decode_image", lambda data: QImage())
    panel = WriteConfirmationPanel(preview.spec)
    qtbot.addWidget(panel)
    assert panel.acknowledgement_box is not None
    panel.acknowledgement_box.setChecked(True)
    assert not panel.confirm_button.isEnabled()
    assert "picture" in panel.blocked_reason()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("target", "M:/Music/Elsewhere/folder.jpg"),
        ("path", "M:/Music/Elsewhere/01.mp3"),
        ("state", "new"),
        ("album", "Changed"),
        ("existing_size_bytes", 4567),
        ("size_bytes", 7654),
        ("current_picture", None),
        ("new_picture", "!"),
        ("confirmation_id", ""),
    ],
)
def test_changed_or_incomplete_replacement_cannot_be_confirmed(field: str, value: Any) -> None:
    tool = _tool()
    service = Service(_item(1, "replace"))
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    service.changes[field] = value
    preview = tool.preview(service, rows, query=DEVICE)
    assert preview.spec is None and preview.count == 0 and preview.message
    assert not service.completed


def test_new_covers_list_all_targets_and_cancel_only_between_writes() -> None:
    tool = _tool()
    service = Service(*(_item(n) for n in range(1, 32)))
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    preview = tool.preview(service, rows, query=DEVICE)
    assert preview.spec is not None and len(preview.spec.rows) == 31
    assert "31" in preview.spec.summary
    assert "together" in preview.spec.plain_text()
    assert all(item["target"] in preview.spec.plain_text() for item in service.items)
    assert all(not args["replace_existing"] for op, args in service.calls if op == PREVIEW)
    progress: list[tuple[int, int]] = []
    outcome = tool.apply_with_stop(
        service,
        preview,
        lambda done, total, _: progress.append((done, total)),
        lambda: service.completed == 2,
    )
    assert (outcome.count, outcome.undo_operation_id) == (2, "selection")
    assert "2 of 31" in outcome.message
    assert "Scan saved folders in Kodi" in outcome.message
    assert progress[-1] == (2, 31)
    assert not any(op in {PREVIEW, EXECUTE} for op, _ in service.calls)
    assert [args for op, args in service.calls if op == GROUP + "execute"] == [
        {"confirmation_id": "selection"}
    ]
    assert all(item["target"] in "\n".join(outcome.lines) for item in service.items[:2])


def test_refresh_tool_explains_what_to_do_for_a_new_cover_even_when_nothing_is_cached() -> None:
    from beatneat.ui.kodi_library_tool import KodiCachedPicturesTool

    class NothingCached:
        def invoke(
            self, operation: str, arguments: dict[str, Any], *, controls=None
        ) -> dict[str, Any]:
            assert operation == "media_servers.kodi.covers.preview"
            return {"status": "nothing_cached", "headline": "No cover cached.", "lines": []}

    result = KodiCachedPicturesTool().audit(
        NothingCached(),
        _progress,
        lambda: False,
        query={"folder": "M:/Music/Clouds"},
    )
    assert not result.rows
    assert "scan" in result.read_note.lower() and "replac" in result.read_note.lower()


@pytest.mark.parametrize("phase", [EXECUTE, UNDO])
@pytest.mark.parametrize("fault", ["wrong_receipt", "unknown_status"])
def test_an_unknown_reply_cannot_announce_a_write_or_restore(phase: str, fault: str) -> None:
    class LostResult(Service):
        def invoke(
            self, operation: str, arguments: dict[str, Any], *, controls=None
        ) -> dict[str, Any]:
            answer = super().invoke(operation, arguments, controls=controls)
            if operation == phase:
                if fault == "wrong_receipt":
                    answer["operation_id"] = "other"
                else:
                    answer.pop("status")
            return answer

    tool = _tool()
    service = LostResult(_item(1))
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    chosen = tool.preview(service, rows, query=DEVICE)
    result = tool.apply(service, chosen, _progress)
    if phase == EXECUTE:
        assert result.problems and "Activity" in result.problems[0]
        assert result.undo_operation_id is None
        assert "verified" not in result.message.lower()
    else:
        with pytest.raises(ValueError, match="Activity"):
            tool.undo(service, result.undo_operation_id)
    assert sum(operation == phase for operation, _ in service.calls) == 1


def test_a_failed_write_keeps_the_first_receipt_and_stops_the_rest() -> None:
    tool = _tool()
    service = Service(_item(1), _item(2), _item(3))
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    preview = tool.preview(service, rows, query=DEVICE)
    service.fail_at = 2
    result = tool.apply(service, preview, _progress)
    assert (result.count, result.undo_operation_id) == (1, "selection")
    assert "1 of 3" in result.message
    assert "folder changed" in " ".join(result.problems)
    assert service.items[1]["target"] in " ".join(result.problems)
    assert sum(op == GROUP + "execute" for op, _ in service.calls) == 1


def test_device_change_during_modal_confirmation_blocks_execute(qtbot: QtBot) -> None:
    service = Service(_item(1))
    confirmations: list[WriteConfirmationSpec] = []

    def change_device(_parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        confirmations.append(spec)
        page.set_filter_values({"device": "Loft"})
        return True

    page = ToolRunPage(lambda: service, confirm=change_device)
    qtbot.addWidget(page)
    page.open_tool(_tool(), last_audit=None)
    page.set_filter_values(DEVICE)
    page.audit()
    qtbot.waitUntil(lambda: not page.busy and not page.filling, timeout=15000)
    assert page.rows, page.message_label.text()
    page.set_checked([page.rows[0].key])
    page.apply_button.click()
    qtbot.waitUntil(lambda: bool(confirmations) and not page.busy, timeout=15000)
    assert not service.completed
    page.shutdown()


class ScanService(Service):
    def invoke(self, operation: str, arguments: dict[str, Any], *, controls=None) -> dict[str, Any]:
        if operation != SCAN_PREVIEW:
            return super().invoke(operation, arguments, controls=controls)
        self.calls.append((operation, arguments))
        return {
            **arguments,
            "status": "ready",
            "folders": [
                str(Path(item["target"]).parent)
                for item in self.items
                if f"plan-{item['album']}" in arguments["operation_ids"]
            ],
            "confirmation_id": "scan-only",
            **self.changes,
        }

    def submit_operation_run(
        self, operation: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        assert transport == "desktop"
        self.calls.append((operation, arguments))
        return {"run_id": "synthetic"}


def test_offer_scan_after_partial_save_lists_only_confirmed_new_folders(qtbot: QtBot) -> None:
    service = ScanService(_item(1), _item(2), _item(3))
    service.fail_at = 3
    tool = _tool()
    confirmations: list[WriteConfirmationSpec] = []

    def confirm(_parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        confirmations.append(spec)
        return len(confirmations) != 2  # Cancel the first scan preview.

    page = ToolRunPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.open_tool(tool, last_audit=None)
    page.set_filter_values(DEVICE)

    def wait() -> None:
        qtbot.waitUntil(lambda: not page.busy and not page.filling, timeout=15000)

    page.audit()
    wait()
    page.set_checked([row.key for row in page.rows])
    page.apply_button.click()
    wait()
    assert "scan" in confirmations[0].plain_text().lower()
    assert service.completed == 2
    assert not any(op in (SCAN, SCAN_PREVIEW) for op, _ in service.calls)
    shown = page._view.shell.outcome.message_label.text()
    assert "Scan saved folders" in shown and "2 of 3" in shown
    undo = page._undo_operation
    assert any("Scan saved folders" in action.text() for action in page.more_menu.actions())
    page.run_action("scan")
    wait()
    assert confirmations[1].kind == "change"
    assert all(f"Clouds {n}" in confirmations[1].plain_text() for n in (1, 2))
    assert "Clouds 3" not in confirmations[1].plain_text()
    assert service.calls[-1] == (
        SCAN_PREVIEW,
        {**DEVICE, "operation_ids": ["plan-Clouds 1", "plan-Clouds 2"]},
    )
    page.run_action("scan")
    wait()
    assert [args for op, args in service.calls if op == SCAN] == [{"confirmation_id": "scan-only"}]
    assert page.job.unit == "folders"
    assert not page._view.done and page._view.following_check == page._check_number
    assert page._undo_operation == undo
    page.shutdown()


def test_scan_asks_about_folders_and_waits_for_the_answer() -> None:
    service = ScanService(_item(1))
    tool = _tool()
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    tool.on_applied(tool.apply(service, tool.preview(service, rows, query=DEVICE), _progress))
    plan = tool.run_action(service, "scan", (), DEVICE)
    assert plan.spec and not any(row.before for row in plan.spec.rows)
    assert "Clouds 1" in plan.spec.plain_text()
    events = []
    result = tool.apply_action(service, "scan", plan, lambda *event: events.append(event))
    assert events and "Kodi" in events[0][2] and "folder" in events[0][2]
    assert "started" not in result.message and result.context.run_id == "synthetic"
    assert "Waiting for Kodi" in tool.job_progress({})
    assert "scanning folder 1 of 1" in tool.job_progress({"message": "Kodi is scanning a folder"})
    for status, tone in (("requested", "neutral"), ("finished", "ok")):
        end = tool.job_ended(
            None,
            {
                "status": "completed",
                "result": {
                    "status": "completed",
                    "scan_status": status,
                    "done_count": 1,
                },
            },
        )
        assert end.tone == tone


def test_scan_requires_new_receipts_unchanged_device_and_the_same_returned_folders() -> None:
    service = ScanService(_item(1))
    tool = _tool()
    assert tool.run_action(service, "scan", (), DEVICE).spec is None
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    preview = tool.preview(service, rows, query=DEVICE)
    outcome = tool.apply(service, preview, _progress)
    tool.on_applied(outcome)
    assert tool.run_action(service, "scan", (), {"device": "Loft"}).spec is None
    assert not any(op == SCAN_PREVIEW for op, _ in service.calls)
    for changes in (
        {"device": "Loft"},
        {"operation_ids": ["another"]},
        {"folders": ["M:/Music/Elsewhere"]},
        {"confirmation_id": ""},
        {"status": "waiting"},
    ):
        service.changes = changes
        assert tool.run_action(service, "scan", (), DEVICE).spec is None
    replacement = ScanService(_item(2, "replace"))
    rows = tool.audit(replacement, _progress, lambda: False, query=DEVICE).rows
    preview = tool.preview(replacement, rows, query=DEVICE)
    assert preview.spec is not None and "refresh" in preview.spec.plain_text().lower()
    outcome = tool.apply(replacement, preview, _progress)
    assert "refresh" in outcome.message.lower()
    tool.on_applied(outcome)
    assert tool.run_action(replacement, "scan", (), DEVICE).spec is None
    assert not any(op in (SCAN, SCAN_PREVIEW) for op, _ in replacement.calls)


@pytest.mark.parametrize("approve", [False, True])
def test_picture_group_undo_confirms_only_current_matches(qtbot: QtBot, approve: bool) -> None:
    service = Service(_item(1), _item(2))
    asked = []

    def confirm(_parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return len(asked) == 1 or approve

    page = ToolRunPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.open_tool(_tool(), last_audit=None)
    page.set_filter_values(DEVICE)

    def wait():
        qtbot.waitUntil(lambda: not page.busy and not page.filling, timeout=15000)

    page.audit()
    wait()
    page.set_checked([row.key for row in page.rows])
    page.apply_button.click()
    wait()
    page.undo()
    wait()
    assert len(asked) == 2 and len(asked[1].rows) == 1
    assert "Undo 1 picture" in asked[1].confirm_label
    assert "Changed since Save." in asked[1].plain_text()
    assert service.items[1]["target"] in asked[1].plain_text()
    assert sum(op == GROUP + "undo.execute" for op, _ in service.calls) == int(approve)
    page.shutdown()


@pytest.mark.parametrize("cancel", [False, True])
def test_local_picture_selection_can_hold_between_writes_and_continue_or_cancel(
    qtbot: QtBot, cancel: bool
) -> None:
    import threading

    reached = threading.Event()
    release = threading.Event()

    class Hold(Service):
        def invoke(self, operation, arguments, *, controls=None):
            if operation == GROUP + "execute":
                old = controls.hooks("items")

                def step(done, total, text):
                    old["progress"](done, total, text)
                    if done == 1:
                        reached.set()
                        assert release.wait(timeout=10)

                from types import SimpleNamespace

                controls = SimpleNamespace(hooks=lambda _kind: dict(old, progress=step))
            return super().invoke(operation, arguments, controls=controls)

    service = Hold(_item(1), _item(2))
    page = ToolRunPage(lambda: service, confirm=lambda *_args: True)
    qtbot.addWidget(page)
    page.open_tool(_tool(), last_audit=None)
    page.set_filter_values(DEVICE)

    def wait():
        qtbot.waitUntil(lambda: not page.busy and not page.filling, timeout=15000)

    try:
        page.audit()
        wait()
        page.set_checked([row.key for row in page.rows])
        page.apply_button.click()
        qtbot.waitUntil(reached.is_set)
        assert page.job.pause()
        release.set()
        qtbot.waitUntil(lambda: page.job.shown_state() == "paused")
        assert page.job.can_continue() and service.completed == 1
        if cancel:
            assert page.job.cancel()
        else:
            assert page.job.continue_()
        wait()
        assert service.completed == (1 if cancel else 2)
    finally:
        release.set()
        page.shutdown()
