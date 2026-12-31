"""Desktop: the duplicate-copies tool, the audit and confirmed removal of duplicate copies of one
recording (0.7.61), driven against a fake automation service; and Settings > Library > Duplicate
copies.

0.8.37 (part RD2): the tool's window retired onto the five-step tool
page (opened from Duplicates > More and Library > More, Back returning there), with every option
it had; these tests drive the page."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from pathlib import Path, PureWindowsPath
from typing import Any

from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton
from tests.ui.tool_pages import audit, cell, headers, idle, log, open_page, preview

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.duplicate_details import group_details_text, why_text
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.path_words import path_end
from beatneat.ui.tool_adapters_duplicates import DuplicateCopiesTool

RUN_ID = "f" * 32
KEPT = "C:/Music/Main Library/B-52s/Love Shack.mp3"
COPY = "C:/Music/Device Copies/iPod-1/Love Shack.mp3"
OTHER_KEPT = "C:/Music/Main Library/Toto/Africa.mp3"
OTHER_COPY = "C:/Music/Main Library/Toto/Africa-Copy(1).mp3"
LIVE = "C:/Music/Assorted/Love Shack (Live).mp3"


def _member(path: str, *, kept: bool, rank: int, **extra: Any) -> dict[str, Any]:
    return {
        "path": path,
        "format": "mp3",
        "lossless": False,
        "bitrate_kbps": 192,
        "duration_seconds": 321.5,
        "integrity": "pass",
        "tag_status": "none",
        "size_bytes": 7_700_000,
        "kept": kept,
        "rank": rank,
        "decided_by": "location",
        **extra,
    }


def _groups() -> list[dict[str, Any]]:
    return [
        {
            "group_id": "dup-aaaaaaaaaaaaaaaaaaaa",
            "status": "copies",
            "status_message": "Proven copies of one recording.",
            "proof_kind": "identical_audio",
            "folder_relation": "cross_folder",
            "album_relation": "same_album",
            "members": [
                _member(KEPT, kept=True, rank=1),
                _member(COPY, kept=False, rank=2, tag_status="written"),
            ],
            "kept_path": KEPT,
            "kept_because": "The copies' audio ranks equal; this copy has the preferred location.",
            "remove_paths": [COPY],
            "bytes_freed": 7_700_000,
            "carry": {
                "source_path": COPY,
                "kind": "written",
                "enabled": True,
                "changes": [{"field": "album", "from": "Hits", "to": "Cosmic Thing"}],
            },
            "removable": True,
            "not_removable": [],
            "reasons": [],
        },
        {
            "group_id": "dup-bbbbbbbbbbbbbbbbbbbb",
            "status": "copies",
            "status_message": "Proven copies of one recording.",
            "proof_kind": "same_recording",
            "folder_relation": "same_folder",
            "album_relation": "same_album",
            "members": [
                _member(OTHER_KEPT, kept=True, rank=1),
                _member(OTHER_COPY, kept=False, rank=2, decided_by="standard_name"),
            ],
            "kept_path": OTHER_KEPT,
            "kept_because": "The copies' audio ranks equal; this copy has the standard file name.",
            "remove_paths": [OTHER_COPY],
            "bytes_freed": 5_000_000,
            "carry": None,
            "removable": False,
            "not_removable": ["proof_below_required"],
            "reasons": [],
        },
        {
            "group_id": "dup-cccccccccccccccccccc",
            "status": "keep_separate",
            "status_message": "Different versions.",
            "proof_kind": None,
            "members": [
                _member(KEPT, kept=False, rank=None),
                _member(LIVE, kept=False, rank=None),
            ],
            "kept_path": None,
            "bytes_freed": 0,
            "removable": False,
            "not_removable": [],
            "reasons": [
                {
                    "code": "version_differs",
                    "message": "The titles name different versions.",
                    "paths": [KEPT, LIVE],
                    "detail": {"versions": [[], ["live"]]},
                }
            ],
        },
    ]


class FakeDuplicatesService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.threads: set[int] = set()

    def _record(self, name: str, **arguments: Any) -> None:
        self.threads.add(threading.get_ident())
        self.calls.append((name, arguments))

    def audit_duplicate_copies(
        self,
        *,
        statuses: Sequence[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        progress: Callable[[int, int | None, str], None] | None = None,
        **_unused: Any,
    ) -> dict[str, Any]:
        self._record("audit", statuses=statuses, limit=limit, offset=offset)
        if progress is not None:
            progress(3, 3, "Look-alike groups compared.")
        items = [group for group in _groups() if statuses is None or group["status"] in statuses]
        return {
            "items": items,
            "count": len(items),
            "clusters_total": 3,
            "scanned": 3,
            "offset": 0,
            "limit": limit,
            "next_offset": None,
            "summary": {
                "by_status": {"copies": 2, "keep_separate": 1, "unproven": 0},
                "removable_groups": 1,
                "removable_bytes": 7_700_000,
            },
        }

    def preview_duplicate_copies_removal(
        self, *, paths: Sequence[Path], group_ids: Sequence[str] | None = None, **_unused: Any
    ) -> dict[str, Any]:
        self._record("preview", paths=list(paths), group_ids=group_ids)
        group = _groups()[0]
        companion = str(Path(COPY).with_suffix(".lrc"))
        group["members"][1]["companion_paths"] = [companion]
        return {
            "confirmation_id": "c" * 64,
            "groups": [group],
            "removal_destinations": {COPY: "managed_recovery"},
            "companions": [{"path": companion, "destination": "managed_recovery"}],
            "group_count": 1,
            "files_removed": 1,
            "bytes_freed": 7_700_000,
            "carry_count": 1,
            "refused": [],
            "recovery_capacity": {"allowed": True},
            "undo": {"available": True, "note": "library.duplicates.restore restores a run."},
        }

    def execute_duplicate_copies_removal(
        self,
        *,
        paths: Sequence[Path],
        confirmation_id: str,
        group_ids: Sequence[str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        **_unused: Any,
    ) -> dict[str, Any]:
        self._record(
            "execute", paths=list(paths), confirmation_id=confirmation_id, group_ids=group_ids
        )
        if progress is not None:
            progress(1, 1, "Copies removed.")
        return {
            "run_id": RUN_ID,
            "status": "completed",
            "groups": [
                {
                    "group_id": "dup-aaaaaaaaaaaaaaaaaaaa",
                    "status": "removed",
                    "kept_path": KEPT,
                    "removed": [
                        {
                            "path": COPY,
                            "destination": "managed_recovery",
                            "companion_paths": [str(Path(COPY).with_suffix(".lrc"))],
                        }
                    ],
                    "failed": [],
                }
            ],
            "group_count": 1,
            "files_removed": 1,
            "files_failed": 0,
            "companion_completed": [{"path": str(Path(COPY).with_suffix(".lrc"))}],
            "bytes_freed": 7_700_000,
            "metadata_carry": {"file_count": 1, "failed_count": 0},
            "plex_sync": {"status": "completed"},
            "undo": {"available": True, "run_id": RUN_ID, "note": ""},
        }

    def restore_duplicate_copies(self, run_id: str) -> dict[str, Any]:
        self._record("restore", run_id=run_id)
        return {
            "run_id": run_id,
            "restored": [{"path": COPY, "operation_id": "1" * 32}],
            "restored_count": 1,
            "recycle_bin": [],
            "failed": [],
            "metadata_carry_undo": [{"operation_id": "2" * 32, "status": "undone"}],
        }


def test_page_audits_previews_removes_and_restores(qtbot: Any) -> None:
    service = FakeDuplicatesService()
    page, specs = open_page(qtbot, service, DuplicateCopiesTool())
    assert page.title_label.text() == "Duplicate copies"
    # V-01: a removal is the red button, its Undo restores the copies.
    assert page.apply_button.text() == "Remove copies…"
    assert page.apply_button.property("kind") == "remove"
    assert page.undo_button.text() == "Restore…"
    statuses = page.findChild(QComboBox, "toolRunFilter_statuses")
    assert isinstance(statuses, QComboBox) and statuses.currentText() == "Copies of one recording"

    audit(qtbot, page, 2)
    assert threading.get_ident() not in service.threads
    assert list(service.calls[0][1]["statuses"]) == ["copies"]
    assert headers(page) == [
        "",
        "Kept copy",
        "Status",
        "Proof",
        "Copies",
        "Frees",
        "Kept because / why not",
    ]
    assert cell(page, 0, 1) == "Love Shack.mp3"
    assert cell(page, 0, 2) == "Copies of one recording"
    assert cell(page, 0, 3) == "identical audio"
    assert cell(page, 0, 4) == "2 (cross folder)"
    assert cell(page, 0, 5) == "7.7 MB"
    assert cell(page, 1, 6) == "not removed: proof below required"
    assert "1 removable" in log(page)
    assert [row.selectable for row in page.rows] == [True, False]
    # The window's folder box: the listed groups narrow at once, by their kept copy.
    folder = page.findChild(QLineEdit, "toolRunFilter_folder")
    assert isinstance(folder, QLineEdit)
    folder.setText("C:/Music/Main Library/Toto")
    assert page.table.rowCount() == 1 and cell(page, 0, 1) == "Africa.mp3"
    folder.setText("")
    assert page.table.rowCount() == 2

    assert page.select_key(page.rows[0].key)
    details = page.details.toPlainText()
    assert "[KEEP] " + KEPT in details and "[remove] " + COPY in details
    assert "album: 'Hits' -> 'Cosmic Thing'" in details

    preview(qtbot, page)
    page.apply_button.click()
    idle(qtbot, page, lambda: page.undo_button.isVisible())
    [spec] = specs
    assert spec.kind == "remove" and spec.title == "Remove 1 copy"
    assert "1 copy to the recovery folder" in spec.summary
    assert "1 companion to the recovery folder" in spec.summary
    assert "Recovery folder" in spec.plain_text()
    assert str(Path(COPY).with_suffix(".lrc")) in spec.plain_text()
    preview_call = service.calls[1][1]
    assert [Path(path) for path in preview_call["paths"]] == [Path(KEPT), Path(COPY)]
    assert preview_call["group_ids"] == ["dup-aaaaaaaaaaaaaaaaaaaa"]
    execute = next(arguments for name, arguments in service.calls if name == "execute")
    assert execute["group_ids"] == ["dup-aaaaaaaaaaaaaaaaaaaa"]
    assert execute["confirmation_id"] == "c" * 64
    assert "Removed 1 copy from 1 group" in page.message_label.text()
    assert f"removed {COPY} → managed_recovery" in log(page)
    assert f"companion recovered · {Path(COPY).with_suffix('.lrc')}" in log(page)

    page.undo_button.click()
    idle(qtbot, page, lambda: "Restored 1 copy" in page.message_label.text())
    [restore_spec] = specs[1:]
    assert restore_spec.title == "Restore 1 copy"
    assert restore_spec.rows[0].after == path_end(PureWindowsPath(COPY).parent)
    assert restore_spec.rows[0].tooltip == COPY  # the whole path on hover
    restore = next(arguments for name, arguments in service.calls if name == "restore")
    assert restore["run_id"] == RUN_ID


def test_removal_question_and_result_name_the_proposal_count() -> None:
    from beatneat.ui.duplicate_swaps_flow import confirmation, execute_outcome
    from beatneat.ui.duplicates_controller import _removal_detail, removal_confirmation

    document = {"proposals_removed": 2, "files_removed": 3}
    assert "2 proposals" in removal_confirmation(document).summary
    assert "2 proposals" in _removal_detail(document)
    assert "2 proposals" in confirmation(document).summary
    assert "2 proposals" in execute_outcome(document)


def test_text_helpers_explain_why_files_are_kept_apart() -> None:
    separate = _groups()[2]
    assert why_text(separate) == "version differs"
    text = group_details_text(separate)
    assert "Why the files are not grouped:" in text and LIVE in text
    assert why_text(_groups()[0]) == _groups()[0]["kept_because"]
    assert why_text(_groups()[1]) == "not removed: proof below required"


def test_duplicate_copies_tool_blocks_confirmation_without_needed_capacity() -> None:
    class MissingCapacity(FakeDuplicatesService):
        def preview_duplicate_copies_removal(self, **options: Any) -> dict[str, Any]:
            return {
                **super().preview_duplicate_copies_removal(**options),
                "recovery_capacity": None,
            }

    tool = DuplicateCopiesTool()
    service = MissingCapacity()
    audited = tool.audit(service, lambda *_args: None, lambda: False)

    result = tool.preview(service, audited.rows)

    assert result.spec is None
    assert "could not check space in the recovery folder" in result.message


def test_main_window_opens_duplicates_from_library(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    button = window.findChild(QPushButton, "duplicateCopiesButton")
    assert button is not None and button.accessibleName() and button.toolTip()
    window.navigation.setCurrentRow(int(Workspace.LIBRARY))
    button.click()
    assert window.navigation.currentRow() == Workspace.DUPLICATES
    names = {action.objectName() for action in window.duplicates_workspace.more_menu.actions()}
    assert "duplicatesCopiesToolAction" not in names
    assert {"duplicatesBrokenAlbumsAction", "duplicatesRepairPlaylistsAction"} <= names


def test_the_duplicate_copies_settings_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    group = window.settings_controls.duplicate_copies_settings
    # The default names no machine folder: only "*", which prefers no location.
    assert group.location_priority.toPlainText().splitlines() == ["*"]
    assert group.quality_order.currentData() == "lossless_bitrate_integrity"
    assert group.tolerance.value() == 2.0
    assert group.required_proof.currentData() == "recording"
    assert group.carry_metadata.isChecked()
    assert group.max_hashed_gb.value() == 1000
    assert group.album_scope.currentData() == "same_album"
    for control in (
        group.location_priority,
        group.quality_order,
        group.tolerance,
        group.required_proof,
        group.carry_metadata,
        group.max_hashed_gb,
        group.album_scope,
    ):
        assert control.accessibleName() and control.toolTip()

    group.location_priority.setPlainText("D:\\Music\\Best\n*\n\nD:\\Music\\Old")
    group.quality_order.setCurrentIndex(group.quality_order.findData("lossless_integrity_bitrate"))
    group.tolerance.setValue(1.5)
    group.required_proof.setCurrentIndex(group.required_proof.findData("identical_audio"))
    group.carry_metadata.setChecked(False)
    group.max_hashed_gb.setValue(50)
    group.album_scope.setCurrentIndex(group.album_scope.findData("any_album"))
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.duplicate_copies_location_priority == ["D:\\Music\\Best", "*", "D:\\Music\\Old"]
    assert settings.duplicate_copies_quality_order == "lossless_integrity_bitrate"
    assert settings.duplicate_copies_duration_tolerance_seconds == 1.5
    assert settings.duplicate_copies_required_proof == "identical_audio"
    assert settings.duplicate_copies_carry_metadata is False
    assert settings.duplicate_copies_max_hashed_gb == 50
    assert settings.duplicate_copies_album_scope == "any_album"

    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.duplicate_copies_settings.tolerance.value() == 1.5
    assert (
        reloaded.settings_controls.duplicate_copies_settings.album_scope.currentData()
        == "any_album"
    )

    group.location_priority.setPlainText("relative\\folder")
    window.save_settings()
    with session_factory() as session:
        unchanged = UserSettingsRepository(session).load()
    assert unchanged.duplicate_copies_location_priority == [
        "D:\\Music\\Best",
        "*",
        "D:\\Music\\Old",
    ]
