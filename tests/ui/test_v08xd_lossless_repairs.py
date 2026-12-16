"""The lossless audio repairs in the desktop (0.8.x, part D): Library's Check and repair files group
holds Repair duration header…, Repair FLAC… and Take audio from a backup copy…; each runs its
preview off the GUI thread, asks once through the structured write confirmation and executes on the
window's job base; Settings > Safety holds Wrong duration header; Activity lists a repair with Undo.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QPushButton

from beatneat.application.activity_feed import ActivityEntry, ActivityTrack
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.writer_lease import LeaseHolder
from beatneat.domain.scope import ScanRoot
from beatneat.ui import activity_wiring
from beatneat.ui import audio_tools_controller as controller_module
from beatneat.ui import lossless_repair_flow as flow
from beatneat.ui.library_workspace import SelectionActionBar
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.track_context_menu import menu_action
from beatneat.ui.write_confirmation import WriteConfirmationSpec

BUTTONS = ("repairDurationHeaderButton", "repairFlacButton", "replaceFromBackupButton")


def _seed(session_factory: SessionFactory, root: Path) -> list[Path]:
    paths = [
        root / "Guess Who" / "The Guess Who - Bus Rider.mp3",
        root / "Kinks" / "The Kinks - Lola (live).mp3",
    ]
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
        inventory = InventoryRepository(session)
        for index, path in enumerate(paths):
            inventory.upsert_discovered_file(
                path=path, size_bytes=1000 + index, modified_time_ns=index, status="ok"
            )
        session.commit()
    return paths


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


class _FakeService:
    def __init__(self, paths: list[Path], ready: bool = True) -> None:
        self.paths = paths
        self.ready = ready
        self.executed: list[tuple[list[Path], str]] = []
        self.closed = False

    def _item(self, path: Path) -> dict[str, Any]:
        if not self.ready:
            return {"path": str(path), "status": "not_needed", "reason": "header_matches_audio"}
        return {
            "path": str(path),
            "status": "ready",
            "problems": ["vbr_header_missing"],
            "reader_before": {"seconds": 126.95},
            "reader_after": {"seconds": 177.35},
            "plan": {"action": "inserted"},
        }

    def preview_duration_header_repair(self, paths: list[Path]) -> dict[str, Any]:
        items = [self._item(path) for path in paths]
        ready = any(item["status"] == "ready" for item in items)
        return {"items": items, "confirmation_id": "c" * 32 if ready else None}

    def execute_duration_header_repair(
        self, paths: list[Path], *, confirmation_id: str, progress: Any = None
    ) -> dict[str, Any]:
        self.executed.append((list(paths), confirmation_id))
        if progress is not None:
            progress(len(paths), len(paths), "done")
        return {"repaired_count": len(paths), "failed_count": 0, "results": []}

    def close(self) -> None:
        self.closed = True


def _window(qtbot: Any, session_factory: SessionFactory) -> MainWindow:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    qtbot.wait(50)
    return window


def test_the_repairs_sit_in_check_and_repair_files(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    _seed(session_factory, tmp_path / "Music")
    window = _window(qtbot, session_factory)
    try:
        bar = window.findChild(SelectionActionBar, "librarySelectionActions")
        assert bar is not None
        for name in BUTTONS:
            button = window.findChild(QPushButton, name)
            assert button is not None and button.window() is window
        window.library_page.inventory_table.selectRow(0)
        window.library_actions_controller.update_library_actions()
        bar.more_menu.aboutToShow.emit()
        listed = {action.objectName(): action for action in bar.more_menu.actions()}
        for name in BUTTONS:
            assert f"{name}MenuAction" in listed
            assert listed[f"{name}MenuAction"].isEnabled()
        assert window.library_page.repair_duration_header_button.text() == (
            "Repair duration header…"
        )
    finally:
        window.close()


def test_repair_duration_header_previews_confirms_and_executes(
    qtbot: Any,
    session_factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _seed(session_factory, tmp_path / "Music")
    window = _window(qtbot, session_factory)
    fake = _FakeService(paths)
    asked: list[WriteConfirmationSpec] = []
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: fake)
    monkeypatch.setattr(
        controller_module,
        "confirm_write",
        lambda _parent, spec, **_options: asked.append(spec) or True,
    )
    try:
        window.library_page.inventory_table.selectAll()
        window.library_page.repair_duration_header_button.click()
        controller = window.audio_tools_controller
        qtbot.waitUntil(lambda: bool(fake.executed), timeout=10_000)
        qtbot.waitUntil(lambda: controller.lossless_repair_job.thread is None, timeout=10_000)
        status = window.status_label.text()
        toasts = [toast.message.title for toast in window.shell.toast_host.toasts]
    finally:
        window.close()

    (spec,) = asked
    assert spec.title == "Repair 2 duration headers" and spec.button_label == spec.title
    assert [row.before for row in spec.rows] == ["2:07", "2:07"]
    assert [row.after for row in spec.rows] == ["2:57", "2:57"]
    assert "the audio" in spec.unchanged
    ((executed_paths, confirmation),) = fake.executed
    assert sorted(executed_paths) == sorted(paths) and confirmation == "c" * 32
    assert status == "Duration header repair complete · 2 repaired · Undo is in Activity"
    assert "Repaired 2 duration headers." in toasts
    assert fake.closed


def test_nothing_to_repair_says_why_and_asks_nothing(
    qtbot: Any,
    session_factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _seed(session_factory, tmp_path / "Music")
    window = _window(qtbot, session_factory)
    fake = _FakeService(paths, ready=False)
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: fake)
    monkeypatch.setattr(
        controller_module,
        "confirm_write",
        lambda *_args, **_options: pytest.fail("asked to confirm"),
    )
    try:
        window.library_page.inventory_table.selectRow(0)
        window.library_page.repair_duration_header_button.click()
        qtbot.waitUntil(lambda: fake.closed, timeout=10_000)
        status = window.library_page.audio_integrity_status
        text, tooltip = status.text(), status.toolTip()
    finally:
        window.close()

    assert text == flow.ACTIONS["duration_header"].nothing
    assert "its header already gives the right playing time" in tooltip
    assert fake.executed == []


def test_the_flac_confirmation_names_the_metadata_block_repair() -> None:
    preview = {
        "items": [
            {
                "path": r"M:\Music\John Coltrane\01. Part I- Acknowledgement.flac",
                "status": "ready",
                "plan": {"method": "metadata_block_repair", "dropped_samples": 0},
            },
            {
                "path": r"M:\Music\John Coltrane\cover.flac",
                "status": "skipped",
                "reason": "not_a_flac",
            },
        ],
        "confirmation_id": "d" * 32,
    }
    spec = flow.confirmation("flac_rebuild", preview)
    assert spec.title == "Repair 1 FLAC file"
    assert "nothing is re-encoded and no sample is lost" in spec.summary
    assert spec.rows[0].after == "padding joined to the tags"
    assert spec.problems == ("cover.flac: not a FLAC file",)


def test_mp3_confirmation_shows_crc_work_even_when_playing_time_is_the_same() -> None:
    preview = {
        "items": [
            {
                "path": r"M:\Music\Artist\Album\01 Title.mp3",
                "status": "ready",
                "reader_before": {"seconds": 42},
                "reader_after": {"seconds": 42},
                "plan": {"action": "unchanged", "mpeg_checksums_repaired": 2},
            }
        ]
    }
    spec = flow.confirmation("duration_header", preview)
    assert spec.title == "Repair 1 MP3 file"
    (row,) = spec.rows
    assert row.field == "Frame checksums"
    assert row.before == "2 mismatches"
    assert row.after == "2 checksums recalculated"
    assert "byte for byte" not in spec.summary


def test_settings_offer_wrong_duration_header(qtbot: Any, session_factory: SessionFactory) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    try:
        box = window.findChild(QComboBox, "durationHeaderHandlingComboBox")
        assert box is not None
        assert [box.itemData(index) for index in range(box.count())] == [
            "repair",
            "write_as_is",
            "skip",
        ]
        assert box.currentData() == "repair"
        assert box.itemText(0) == "Repair, then write · Recommended"
    finally:
        window.close()


class _RepairServer:
    def __init__(self, preview: dict[str, Any], *, undone_count: int = 1) -> None:
        self.preview = preview
        self.undone_count = undone_count
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.runs: list[tuple[str, dict[str, Any]]] = []

    def call(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((operation, arguments))
        if operation.endswith(".preview"):
            return self.preview
        return {"undone_count": self.undone_count}

    def run_operation(
        self, operation: str, arguments: dict[str, Any], *, progress: Any, **_kwargs: Any
    ) -> dict[str, Any]:
        self.runs.append((operation, arguments))
        progress(1, 1, "done")
        return {"repaired_count": 1, "failed_count": 0, "results": []}


def _mock_writer(window: MainWindow, patch: pytest.MonkeyPatch, server: _RepairServer) -> None:
    lease = window.writer_lease_controller
    holder = LeaseHolder("automation API server", 123, "synthetic-fixture")
    patch.setattr(MainWindow, "database_writer_state", property(lambda _window: "read_only"))
    patch.setattr(lease, "tool_server_holder", lambda: holder)
    patch.setattr(lease, "tool_server_connected", lambda: True)
    patch.setattr(lease, "change_refused", lambda _show: True)

    def connect(*, expected_holder: LeaseHolder | None = None) -> _RepairServer | None:
        assert expected_holder == holder
        return server if lease.tool_server_holder() == holder else None

    patch.setattr(lease, "connect_tool_server", connect)


@pytest.mark.parametrize(
    ("kind", "operation", "blocker"),
    [
        ("duration_header", "audio.repair_duration_header", None),
        ("flac_rebuild", "audio.rebuild_flac", None),
        ("backup_replacement", "audio.replace_from_backup", None),
        ("duration_header", "audio.repair_duration_header", "writer"),
        ("duration_header", "audio.repair_duration_header", "selection"),
        ("duration_header", "audio.repair_duration_header", "scope"),
    ],
)
def test_lossless_repair_uses_held_server_for_the_exact_confirmed_paths(
    qtbot: Any,
    session_factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    operation: str,
    blocker: str | None,
) -> None:
    _seed(session_factory, tmp_path / "Music")
    window = _window(qtbot, session_factory)
    table = window.library_page.inventory_table
    table.selectRow(0)
    (path,) = window.library_actions_controller.selected_inventory_paths()
    preview_path = tmp_path / "Unselected.mp3" if blocker == "scope" else path
    item = _FakeService([preview_path])._item(preview_path)
    item["plan"].update(method="metadata_block_repair", copy=str(path))
    server = _RepairServer({"kind": kind, "items": [item], "confirmation_id": "c" * 32})
    _mock_writer(window, monkeypatch, server)
    asked: list[WriteConfirmationSpec] = []

    def confirm(_window: MainWindow, spec: WriteConfirmationSpec, **_options: object) -> bool:
        asked.append(spec)
        assert not server.runs
        if blocker == "writer":
            monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: None)
        if blocker == "selection":
            table.clearSelection()
        return True

    monkeypatch.setattr(controller_module, "confirm_write", confirm)
    try:
        if kind == "duration_header":
            window.audio_tools_controller.repair_selected_duration_headers()
        elif kind == "flac_rebuild":
            menu = window.track_menu_controller.installers["library"].build()
            assert menu is not None
            repair = menu_action(menu, "repair_flac")
            assert repair is not None and repair.isEnabled()
            repair.trigger()
        else:
            window.library_page.replace_from_backup_button.click()
        controller = window.audio_tools_controller
        qtbot.waitUntil(lambda: controller.lossless_repair_job.thread is None, timeout=15_000)
        status = window.library_page.audio_integrity_status.text()
    finally:
        window.close()

    assert server.calls == [(operation + ".preview", {"paths": [str(path)]})]
    if blocker == "scope":
        assert asked == []
        assert "preview did not match" in status
    else:
        (spec,) = asked
        assert spec.rows[0].tooltip == str(path)
    if blocker is None:
        assert server.runs == [
            (operation + ".execute", {"paths": [str(path)], "confirmation_id": "c" * 32})
        ]
        assert "1 repaired" in status
    else:
        assert server.runs == []
        if blocker == "writer":
            assert "database writer changed" in status
        if blocker == "selection":
            assert "selected files changed" in status


@pytest.mark.parametrize("blocker", [None, "writer", "undo"])
def test_activity_undo_sends_only_the_repair_receipt_to_the_held_writer(
    qtbot: Any,
    session_factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    blocker: str | None,
) -> None:
    path = _seed(session_factory, tmp_path / "Music")[0]
    window = _window(qtbot, session_factory)
    server = _RepairServer({}, undone_count=0 if blocker == "undo" else 1)
    _mock_writer(window, monkeypatch, server)
    receipt = "a" * 32
    now = datetime.now(UTC)
    entry = ActivityEntry(
        key=f"lossless_repair:{receipt}",
        kind="tool",
        filters=("tools", "file_changes"),
        title="Repaired a FLAC file",
        detail="Repaired indexed track",
        at=now,
        first_at=now,
        source="lossless_audio_repair",
        operation_ids=(receipt,),
        writes_files=True,
        undo_operation="audio.lossless_repairs.undo",
        undo_operation_id=receipt,
        tracks=(ActivityTrack(path.name, "Repaired", str(path)),),
    )
    warnings: list[str] = []

    def confirm(_window: MainWindow, spec: WriteConfirmationSpec, **_options: object) -> bool:
        assert spec.rows[0].tooltip == str(path)
        if blocker == "writer":
            monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: None)
        return True

    monkeypatch.setattr(activity_wiring, "confirm_write", confirm)
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda _title, reason: warnings.append(reason)
    )

    def forbidden_local_service() -> Any:
        raise AssertionError("Activity attempted to open a local writer.")

    monkeypatch.setattr(window, "_create_ui_automation_service", forbidden_local_service)
    try:
        window.activity_controller.undo(entry)
        qtbot.waitUntil(lambda: not window.activity_controller.busy, timeout=10_000)
    finally:
        window.close()

    if blocker == "writer":
        assert not server.calls and warnings and "database writer changed" in warnings[0]
    else:
        assert server.calls == [("audio.lossless_repairs.undo", {"repair_ids": [receipt]})]
        if blocker == "undo":
            assert warnings and "Undo is incomplete" in warnings[0]
        else:
            assert not warnings
