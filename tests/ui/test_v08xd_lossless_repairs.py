"""The lossless audio repairs in the desktop (0.8.x, part D): Library's Check and repair files group
holds Repair duration header…, Repair FLAC… and Take audio from a backup copy…; each runs its
preview off the GUI thread, asks once through the structured write confirmation and executes on the
window's job base; Settings > Safety holds Wrong duration header; Activity lists a repair with Undo.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import Any

import pytest
import shiboken6
from PySide6.QtWidgets import QComboBox, QPushButton

from beatneat.application.activity_feed import ActivityEntry, ActivityTrack
from beatneat.automation.desktop_server import LONG_PREVIEW_TIMEOUT_SECONDS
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
from beatneat.ui.tool_adapters_audio_repairs import AudioRepairTool
from beatneat.ui.tool_server_service import ToolServerService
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

    def preview_duration_header_repair(
        self, paths: list[Path], *, manual: bool = False
    ) -> dict[str, Any]:
        assert manual
        items = [self._item(path) for path in paths]
        ready = any(item["status"] == "ready" for item in items)
        return {
            "kind": "duration_header",
            "items": items,
            "executable": ready,
            "confirmation_id": "c" * 32 if ready else None,
        }

    def execute_duration_header_repair(
        self, paths: list[Path], *, confirmation_id: str, progress: Any = None, manual: bool = False
    ) -> dict[str, Any]:
        assert manual
        self.executed.append((list(paths), confirmation_id))
        if progress is not None:
            progress(len(paths), len(paths), "done")
        return {"repaired_count": len(paths), "failed_count": 0, "results": []}

    def close(self) -> None:
        self.closed = True


def test_tools_page_explicitly_requests_manual_repairs(tmp_path: Path) -> None:
    paths = (tmp_path / "Echoes.mp3",)
    fake = _FakeService(list(paths))
    tool = AudioRepairTool(
        "duration_header",
        "Repair duration header",
        paths,
        1,
        service_factory=lambda: fake,
        blocker=lambda: None,
    )
    audit = tool.audit(fake, lambda *_: None, lambda: False)
    plan = tool.preview(fake, audit.rows)
    assert plan.spec is not None
    assert tool.apply(fake, plan, lambda *_: None).count == 1
    assert fake.executed == [(list(paths), "c" * 32)]


def test_mp3_confirmation_lists_length_tag_changes_including_unreadable_values() -> None:
    preview = {
        "items": [
            {
                "status": "ready",
                "path": f"File {index}.mp3",
                "plan": {"action": "inserted", "tlen_before_ms": old, "tlen_after_ms": 28682},
            }
            for index, old in enumerate((3000, None, 28682))
        ]
    }
    spec = flow.confirmation("duration_header", preview)
    changes = [row for row in spec.rows if "TLEN" in row.field]
    assert [(row.before, row.after) for row in changes] == [
        ("3,000 ms", "28,682 ms"),
        ("Unreadable", "28,682 ms"),
    ]
    assert not any("tags" in field for field in spec.unchanged)
    assert "TLEN" in spec.plain_text() and "28,682 ms" in spec.plain_text()


def test_mp3_refusal_keeps_the_amount_of_missing_audio_without_guessing_where() -> None:
    amount = "About 17.6 s of audio appears to be missing. Replace this file with a complete copy."
    item = {
        "status": "refused",
        "path": "Cut.mp3",
        "reason": "header_claims_longer_stream",
        "messages": [amount],
    }
    assert amount in flow.left_out([item])[0]


def test_the_gap_refusal_explains_trailing_data_or_an_incomplete_start() -> None:
    for reason, detail in (
        ("gap_borrowed_start", "before the start"),
        ("gap_trailing_data", "after the last frame"),
    ):
        item = {"path": "Recording.mp3", "status": "refused", "reason": reason}
        (explanation,) = flow.left_out([item])
        assert detail in explanation and "complete copy" not in explanation


def test_confirming_a_zeroed_start_names_the_size_and_warns_before_the_first_frame() -> None:
    preview = {
        "items": [
            {
                "status": "ready",
                "path": "Recording.mp3",
                "plan": {
                    "action": "unchanged",
                    "manual_repair": "remove_zero_gaps",
                    "length_evidence": "unknown",
                    "damage": [{"kind": "leading_zeros", "message": "126,828 bytes"}],
                },
            }
        ]
    }
    words = flow.confirmation("duration_header", preview).plain_text()
    assert "126,828 bytes" in words and "May be missing audio" in words
    assert "before the first frame" in words and "between frames" not in words


def test_combined_confirmation_names_both_the_vbri_replacement_and_the_gap() -> None:
    preview = {
        "items": [
            {
                "status": "ready",
                "path": "File.mp3",
                "layout": {"vbr_header": {"kind": "VBRI"}},
                "plan": {
                    "manual_repair": "remove_zero_gaps",
                    "action": "replaced",
                    "header": "Xing",
                    "damage": [{"message": "At 1:02.034, zero bytes interrupt the frames."}],
                    "length_evidence": "matches",
                },
            },
        ]
    }
    spec = flow.confirmation("duration_header", preview)
    assert "VBRI" in spec.plain_text() and "Xing" in spec.plain_text()
    assert "1:02.034" in spec.plain_text()
    assert "delay" in spec.plain_text() and "quality" in spec.plain_text()


def test_a_retained_long_tag_is_visible_in_the_file_choice_and_confirmation(tmp_path: Path) -> None:
    path = tmp_path / "Recording.mp3"
    warning = "May be missing audio. TLEN says 60,029 ms. The file plays for 28,682 ms."
    plan = {
        "action": "replaced",
        "header": "Info",
        "manual_repair": "replace_vbri",
        "length_evidence": "unknown",
        "tlen_before_ms": 60029,
        "tlen_after_ms": 60029,
        "tlen_warning": warning,
    }
    item = {
        "path": str(path),
        "status": "needs_choice",
        "reason": "may_be_missing_audio",
        "plan": plan,
    }
    tool = AudioRepairTool(
        "duration_header",
        "Repair duration header",
        (path,),
        1,
        service_factory=lambda: None,
        blocker=lambda: None,
    )
    (row,) = tool._rows({"items": [item]})
    assert row.needs_choice and warning in row.why
    assert "zero bytes" not in flow.left_out([item])[0]
    spec = flow.confirmation("duration_header", {"items": [{**item, "status": "ready"}]})
    assert warning in spec.plain_text() and "Keep" in spec.plain_text()
    kept = {
        "status": "not_needed",
        "reason": "long_length_tag_kept",
        "path": str(path),
        "messages": [warning],
    }
    assert warning in flow.left_out([kept])[0]


def test_mp3_confirmation_names_the_vbri_replacement_per_file() -> None:
    preview = {
        "items": [
            {
                "path": r"M:\Music\Cloud.mp3",
                "status": "ready",
                "plan": {"action": "replaced", "header": "Info", "manual_repair": "replace_vbri"},
            }
        ]
    }
    spec = flow.confirmation("duration_header", preview)
    _, change = spec.rows
    assert change.field == "VBRI header" and "Info" in change.after
    assert "delay" in change.before and "quality" in change.before
    assert "VBRI" in spec.plain_text() and "Info" in spec.plain_text()


def test_mp3_confirmation_names_dropped_and_refused_frame_locations() -> None:
    location = "At 0:00.000, frame 1 (96 bytes, 26.12 ms), the first frame is cut short."
    inside = "At 0:07.310, frame 280 (417 bytes, 26.12 ms), the frame overlaps another."
    preview = {
        "items": [
            {
                "path": r"M:\Music\Cloud.mp3",
                "status": "ready",
                "plan": {
                    "action": "inserted",
                    "header": "Info",
                    "manual_repair": "drop_leading_frame",
                    "damage": [{"message": location}],
                },
            },
            {
                "path": r"M:\Music\Frost.mp3",
                "status": "refused",
                "reason": "damaged_audio_frames",
                "layout": {"damage": [{"message": inside}]},
            },
        ]
    }
    spec = flow.confirmation("duration_header", preview)
    assert any(row.before == location and "Remove" in row.after for row in spec.rows)
    assert location in spec.plain_text() and "Remove" in spec.plain_text()
    assert "every audio frame" not in spec.summary.casefold()
    assert inside in spec.problems[0] and "complete copy" in spec.problems[0]
    assert "damaged_audio_frames" not in spec.problems[0]


def test_tools_leave_uncertain_gaps_unchecked_and_bind_only_the_chosen_path(tmp_path: Path) -> None:
    paths = (tmp_path / "Echoes.mp3", tmp_path / "Orbit.mp3")
    calls: list[tuple[list[Path], tuple[Path, ...]]] = []
    location = "At 0:01.000, before frame 40 (1,600 bytes, about 100 ms)."

    class Service:
        def preview_duration_header_repair(
            self,
            paths: list[Path],
            *,
            manual: bool = False,
            accept_uncertain_gaps: tuple[Path, ...] = (),
        ) -> dict[str, Any]:
            assert manual
            calls.append((paths, tuple(accept_uncertain_gaps)))
            return {
                "kind": "duration_header",
                "items": [
                    {
                        "path": str(path),
                        "status": "ready" if path in accept_uncertain_gaps else "needs_choice",
                        "reason": "may_be_missing_audio",
                        "plan": {
                            "action": "unchanged",
                            "manual_repair": "remove_zero_gaps",
                            "damage": [{"message": location}],
                            "length_evidence": "unknown",
                        },
                    }
                    for path in paths
                ],
                "confirmation_id": "bound" if accept_uncertain_gaps else None,
                "executable": bool(accept_uncertain_gaps),
            }

        def execute_duration_header_repair(
            self,
            paths: list[Path],
            *,
            manual: bool = False,
            accept_uncertain_gaps: tuple[Path, ...],
            confirmation_id: str,
            progress: Any,
        ) -> dict[str, Any]:
            assert manual and confirmation_id == "bound"
            calls.append((paths, tuple(accept_uncertain_gaps)))
            return {"results": [], "failed_count": 0, "repaired_count": 1}

    fake = Service()
    tool = AudioRepairTool(
        "duration_header",
        "Repair duration header",
        paths,
        2,
        service_factory=lambda: fake,
        blocker=lambda: None,
    )
    audit = tool.audit(fake, lambda *_: None, lambda: False)
    for row in audit.rows:
        assert row.needs_choice and row.selectable
        assert "May be missing audio" in row.why and location in row.why
    chosen = paths[1]
    preview = tool.preview(fake, [audit.rows[1]])
    assert preview.spec is not None
    assert "May be missing audio" in preview.spec.plain_text()
    assert location in preview.spec.plain_text()
    assert tool.apply(fake, preview, lambda *_: None).count == 1
    assert calls == [(list(paths), ()), ([chosen], (chosen,)), ([chosen], (chosen,))]

    # The same choice travels over the held writer without the internal manual flag.
    server = _RepairServer(
        fake.preview_duration_header_repair([chosen], manual=True, accept_uncertain_gaps=(chosen,))
    )
    remote = ToolServerService(fake, server)
    preview = tool.preview(remote, [audit.rows[1]])
    assert tool.apply(remote, preview, lambda *_: None).count == 1
    args = {"paths": [str(chosen)], "accept_uncertain_gaps": [str(chosen)]}
    assert server.calls == [("audio.repair_duration_header.preview", args)]
    assert server.runs == [
        ("audio.repair_duration_header.execute", {**args, "confirmation_id": "bound"})
    ]


def _window(
    qtbot: Any, session_factory: SessionFactory, *, delete_in_test: bool = False
) -> MainWindow:
    window = MainWindow(session_factory)
    if not delete_in_test:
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


@pytest.mark.parametrize("outcome", ["ready", "error", "deleted", "confirm"])
def test_closing_library_drops_the_late_repair_preview(
    qtbot: Any,
    session_factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
) -> None:
    paths = _seed(session_factory, tmp_path / "Music")
    window = _window(qtbot, session_factory, delete_in_test=outcome == "deleted")
    controller = window.audio_tools_controller
    job = controller.lossless_repair_job
    started, resume = Event(), Event()
    late: list[str] = []
    closed: list[bool] = []

    class DelayedService(_FakeService):
        def preview_duration_header_repair(
            self, paths: list[Path], *, manual: bool = False
        ) -> dict[str, Any]:
            started.set()
            assert resume.wait(30)
            if outcome == "error":
                raise RuntimeError("The preview failed after closing")
            return super().preview_duration_header_repair(paths, manual=manual)

        def close(self) -> None:
            closed.append(True)
            super().close()

    def close_window() -> None:
        assert window.close()
        monkeypatch.setattr(controller, "_lossless_status", lambda *_: late.append("status"))
        monkeypatch.setattr(
            window.library_actions_controller, "update_library_actions", lambda: late.append("UI")
        )

    def confirm(*_args: Any, **_options: Any) -> bool:
        if outcome == "confirm":
            close_window()
            return True
        late.append("confirmation")
        return False

    fake = DelayedService(paths)
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: fake)
    monkeypatch.setattr(controller_module, "confirm_write", confirm)
    window.library_page.inventory_table.selectAll()
    window.library_page.repair_duration_header_button.click()
    try:
        qtbot.waitUntil(started.is_set, timeout=10_000)
        if outcome != "confirm":
            close_window()
            if outcome == "deleted":
                monkeypatch.setattr(window, "_DESTRUCTION_THREAD_WAIT_MS", 1)
                window.deleteLater()
                qtbot.waitUntil(lambda: not shiboken6.isValid(window), timeout=10_000)
    finally:
        resume.set()
    if outcome != "deleted":
        qtbot.waitUntil(lambda: job.thread is None, timeout=10_000)
        assert job.worker is None and not controller._lossless_phase
    qtbot.waitUntil(lambda: bool(closed), timeout=5_000)
    assert closed == [True]
    assert not late and not fake.executed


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

    def call(
        self, operation: str, arguments: dict[str, Any], *, timeout: float | None = None
    ) -> dict[str, Any]:
        if operation == "audio.repair_duration_header.preview":
            assert timeout == LONG_PREVIEW_TIMEOUT_SECONDS
        else:
            assert timeout is None
        self.calls.append((operation, arguments))
        if operation.endswith(".preview"):
            return self.preview
        raise AssertionError(f"{operation} is a run")

    def run_operation(
        self, operation: str, arguments: dict[str, Any], *, progress: Any, **_kwargs: Any
    ) -> dict[str, Any]:
        self.runs.append((operation, arguments))
        progress(1, 1, "done")
        if operation.endswith(".undo"):
            return {"undone_count": self.undone_count}
        return {"repaired_count": 1, "failed_count": 0, "results": []}


def _mock_writer(window: MainWindow, patch: pytest.MonkeyPatch, server: _RepairServer) -> None:
    lease = window.writer_lease_controller
    holder = LeaseHolder("automation API server", 123, "synthetic-fixture")
    patch.setattr(MainWindow, "database_writer_state", property(lambda _window: "read_only"))
    patch.setattr(lease, "tool_server_holder", lambda: holder)
    patch.setattr(lease, "tool_server_connected", lambda: True)
    patch.setattr(lease, "change_refused", lambda _show, **_options: True)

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
        ("duration_header", "audio.repair_duration_header", "uncertain"),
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
    if blocker == "uncertain":
        item.update(status="needs_choice", reason="may_be_missing_audio")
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
        note = window.library_page.audio_integrity_status.toolTip()
    finally:
        window.close()

    assert server.calls == [(operation + ".preview", {"paths": [str(path)]})]
    if blocker == "uncertain":
        assert asked == [] and server.runs == []
        assert "May be missing audio" in status and "Tools" in status and path.name in note
        return
    if blocker == "scope":
        assert asked == []
        assert "preview did not match" in status
    else:
        (spec,) = asked
        # Both name the whole path; a copy's row says everything a screen reader needs.
        assert spec.rows[0].tooltip.splitlines()[0] == str(path)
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
        assert not server.runs and warnings and "database writer changed" in warnings[0]
    else:
        assert server.runs == [("audio.lossless_repairs.undo", {"repair_ids": [receipt]})]
        if blocker == "undo":
            assert warnings and "Undo is incomplete" in warnings[0]
        else:
            assert not warnings


@pytest.mark.parametrize("outcome", ["late", "error", "confirm"])
def test_closing_library_drops_the_late_final_frame_preview(
    qtbot: Any,
    session_factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
) -> None:
    """0.9.1: the older Repair final frames asked after its window was closed, and then wrote."""

    paths = _seed(session_factory, tmp_path / "Music")
    window = _window(qtbot, session_factory)
    controller = window.audio_tools_controller
    started, resume = Event(), Event()
    log: list[str] = []

    class DelayedService(_FakeService):
        def preview_truncated_frame_repair(self, paths: list[Path]) -> dict[str, Any]:
            started.set()
            assert resume.wait(30)
            if outcome == "error":
                raise RuntimeError("The preview failed after closing")
            return {
                "items": [{"path": str(path), "repairable": True} for path in paths],
                "repairable_count": len(paths),
                "backup_strategy": "full_file",
                "preview_id": "p" * 32,
            }

        def execute_truncated_frame_repair(self, *_args: Any) -> dict[str, Any]:
            log.append("written")
            return {"items": [], "repaired_count": 0, "failed_count": 0}

    def confirm(*_args: Any, **_options: Any) -> bool:
        if outcome == "confirm":
            assert window.close()
        else:
            log.append("asked")
        return True

    fake = DelayedService(paths)
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: fake)
    monkeypatch.setattr(controller_module, "confirm_write", confirm)
    window.library_page.inventory_table.selectAll()
    controller.repair_selected_truncated_frames()
    job = controller.frame_repair_job
    try:
        qtbot.waitUntil(started.is_set, timeout=10_000)
        if outcome != "confirm":
            assert window.close()
    finally:
        resume.set()
    qtbot.waitUntil(lambda: job.thread is None, timeout=10_000)
    qtbot.wait(50)
    assert not log and not controller._frame_phase
