"""Desktop: Tools > Comment frames, the audit and confirmed removal of ID3v1 comments earlier
writes copied into the ID3v2 tag (0.7.57), driven against a fake automation service.

0.8.37 (part RD2): the Comment Frames window retired onto the
five-step tool page, with every option it had (the status filter, the folder that narrows the
listed files, Load more, the frame and trailer columns, the file in full); these tests drive the
page."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton
from tests.ui.tool_pages import audit, cell, headers, idle, log, open_page, preview, row_of

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.credit_details import frame_details_text, reasons_text
from beatneat.ui.main_window import MainWindow
from beatneat.ui.tool_catalog import CommentFramesTool

UNDO_ID = "e" * 32
COPIED = "C:/Music/A/01 Copied.mp3"
EMPTIED = "C:/Music/A/02 Emptied.mp3"
UNPROVEN = "C:/Music/B/03 Unproven.mp3"
COMMENT = "Ripped by EAC"


def _item(path: str, status: str, *, restore: bool = False, **extra: Any) -> dict[str, Any]:
    repairable = status == "copied"
    return {
        "path": path,
        "record_id": abs(hash(path)) % 1000,
        "format": "mp3",
        "status": status,
        "status_message": f"The {status} message.",
        "reason": "no_evidence" if status == "unproven" else None,
        "frame": {"key": "COMM:ID3v1 Comment:eng", "value": COMMENT},
        "trailer": {"present": True, "comment": None if restore else COMMENT},
        "writes": [
            {
                "operation_id": "a" * 32,
                "kind": "metadata",
                "occurred_at": "2026-09-02T03:04:05",
                "credit_fields": [],
                "journaled_before_state": True,
            }
        ],
        "evidence": (
            {
                "kind": "journal_before_state",
                "path": None,
                "operation_id": "a" * 32,
                "occurred_at": "2026-09-02T03:04:05",
                "frame_present": False,
                "trailer_merged_capture": False,
                "trailer_comment": COMMENT,
            }
            if repairable
            else None
        ),
        "planned": (
            {
                "remove_frame": "COMM:ID3v1 Comment:eng",
                "value": COMMENT,
                "restore_trailer_comment": COMMENT if restore else None,
            }
            if repairable
            else None
        ),
        "not_repaired": [],
        "reasons": (
            [{"code": "no_evidence", "message": "No evidence remains."}]
            if status == "unproven"
            else []
        ),
        "repairable": repairable,
        **extra,
    }


def _spelling(path: Path) -> str:
    """The path as the service returns it: the inventory's spelling."""

    return next(text for text in (COPIED, EMPTIED, UNPROVEN) if Path(text) == Path(path))


class FakeCommentFramesService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.threads: set[int] = set()

    def _record(self, name: str, **arguments: Any) -> None:
        self.threads.add(threading.get_ident())
        self.calls.append((name, arguments))

    def audit_comment_frames(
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
            progress(3, 3, "Comment frames compared.")
        items = [
            _item(COPIED, "copied"),
            _item(EMPTIED, "copied", restore=True),
            _item(UNPROVEN, "unproven"),
        ]
        return {
            "items": items,
            "count": 3,
            "written_files_total": 3,
            "scanned": 3,
            "offset": 0,
            "limit": limit,
            "next_offset": None,
            "summary": {
                "files_with_frame": 3,
                "by_status": {"copied": 2, "unproven": 1},
                "repairable": 2,
                "not_repaired": {},
            },
        }

    def preview_comment_frames_repair(self, *, paths: Sequence[Path]) -> dict[str, Any]:
        self._record("preview", paths=list(paths))
        return {
            "confirmation_id": "c" * 64,
            "files": [{"path": str(path), "target_path": str(path)} for path in paths],
            "file_count": len(paths),
            "trailer_comments_restored": 1,
            "refused": [],
            "skipped_count": 0,
            "recovery_capacity": {"allowed": True, "low_disk_warning": False},
            "undo": {"available": True, "note": "Undo restores every file of one repair."},
        }

    def execute_comment_frames_repair(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path],
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        self._record("execute", confirmation_id=confirmation_id, paths=list(paths))
        if progress is not None:
            progress(2, 2, "Written.")
        return {
            "status": "completed",
            "files": [{"path": _spelling(path)} for path in paths],
            "file_count": len(paths),
            "failed_count": 0,
            "failed_files": [],
            "isolated_failures": [],
            "not_written": [],
            "refused": [],
            "undo": {"available": True, "operation_id": UNDO_ID, "kind": "bulk", "note": ""},
        }

    def undo_comment_frames_repair(self, operation_id: str) -> dict[str, Any]:
        self._record("undo", operation_id=operation_id)
        return {"operation_id": operation_id, "restored_count": 2, "restored": [COPIED, EMPTIED]}


def test_page_audits_previews_removes_and_undoes(qtbot: Any) -> None:
    service = FakeCommentFramesService()
    page, specs = open_page(qtbot, service, CommentFramesTool())
    assert page.title_label.text() == "Comment frames"
    assert page.full_tool_button.isHidden()
    statuses = page.findChild(QComboBox, "toolRunFilter_statuses")
    assert isinstance(statuses, QComboBox) and statuses.currentText() == "Copied by a write"
    assert statuses.count() == 7
    folder = page.findChild(QLineEdit, "toolRunFilter_folder")
    assert isinstance(folder, QLineEdit)

    audit(qtbot, page, 3)
    assert threading.get_ident() not in service.threads
    assert service.calls[0][0] == "audit" and list(service.calls[0][1]["statuses"]) == ["copied"]
    text = log(page)
    assert "3 with the frame" in text and "2 copied by a write (2 repairable)" in text
    assert headers(page)[1:] == [
        "File",
        "Frame value",
        "ID3v1 comment",
        "Evidence",
        "Kept because",
        "Why",
    ]
    copied = row_of(page, COPIED)
    assert cell(page, copied, 6) == "Copied by a write"
    assert cell(page, copied, 2) == f'"{COMMENT}"'
    assert cell(page, row_of(page, EMPTIED), 3) == "(none)"
    assert cell(page, row_of(page, UNPROVEN), 5) == "no evidence"
    assert [row.selectable for row in page.rows] == [True, True, False]

    # The folder narrows the listed files at once.
    folder.setText("C:/Music/B")
    assert page.table.rowCount() == 1
    folder.setText("")
    assert page.table.rowCount() == 3

    assert page.select_key(EMPTIED)
    details = page.details.toPlainText()
    assert "first write the ID3v1 comment back" in details
    assert "had no such frame" in details and "Produced by 1 write of the tool" in details

    preview(qtbot, page, [COPIED, EMPTIED])
    page.apply_button.click()
    idle(qtbot, page, lambda: page.undo_button.isVisible())
    [spec] = specs
    assert spec.title == "Repair 2 files"
    assert "Only the copied comment frame is removed from 2 files." in spec.summary
    assert "1 file first gets its emptied ID3v1 comment written back" in spec.summary
    preview_call = next(arguments for name, arguments in service.calls if name == "preview")
    assert [Path(path) for path in preview_call["paths"]] == [Path(COPIED), Path(EMPTIED)]
    assert "Removed the copied frame of 2 files." in page.message_label.text()
    assert "Removed the copied frame of 2 files ·" in log(page)

    page.undo_button.click()
    idle(qtbot, page, lambda: "Undo restored 2" in page.message_label.text())
    assert service.calls[-2][0] == "undo" or any(name == "undo" for name, _ in service.calls)
    undo = next(arguments for name, arguments in service.calls if name == "undo")
    assert undo["operation_id"] == UNDO_ID


def test_text_helpers_explain_why_a_frame_is_kept() -> None:
    unproven = _item(UNPROVEN, "unproven")
    assert reasons_text(unproven) == "no evidence"
    text = frame_details_text(unproven)
    assert "Why it is kept:" in text and "No evidence remains." in text
    merged = _item(COPIED, "copied")
    merged["evidence"]["trailer_merged_capture"] = True
    assert "a listed frame proves nothing" in frame_details_text(merged)


def test_main_window_opens_comment_frames_from_library(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    button = window.findChild(QPushButton, "commentFramesButton")
    assert button is not None and button.accessibleName() and button.toolTip()
    button.click()
    # 0.8.10: Library > More opens the tool as Tools does; 0.8.37: its page has every option
    # and no window.
    from beatneat.ui.navigation_map import Workspace

    assert window.navigation.currentRow() == Workspace.TOOLS
    run_page = window.tools_workspace.run_page
    assert run_page.adapter is not None and run_page.adapter.key == "comment_frames"
    assert run_page.full_tool_button.isHidden()


def test_the_restore_setting_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.db.settings_repository import UserSettingsRepository

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    checkbox = window.settings_controls.write_safety_settings.restore_copied_comment
    assert checkbox.objectName() == "commentFramesRestoreTrailerCheckBox"
    assert checkbox.isChecked() and "only copy" in checkbox.toolTip()

    checkbox.setChecked(False)
    window.save_settings()

    with session_factory() as session:
        assert UserSettingsRepository(session).load().comment_frames_restore_trailer is False
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert not reloaded.settings_controls.write_safety_settings.restore_copied_comment.isChecked()
