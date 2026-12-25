"""0.8.x (unreleased; part C): values that match their approval, in the desktop.

* Settings > Library & files: Kept album after an identity-only write
  (``kept_release_follow_up``, Full Auto section) and Files named as another format
  (``content_mismatch_files``, Formats section) read and write the saved values.
* Tools > Audio files > Files named as another format: the five steps with the content-mismatch
  audit, the rename preview (one write confirmation naming each new name), the rename and its Undo.
* Review's Why area shows the plain reason of a proposal sent back to Review.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox

from beatneat.application.approval_divergence import (
    REOPEN_COMPILATION_MARKER,
    REOPEN_COMPILATION_REASON,
)
from beatneat.application.why_builder import WhyCandidate, build_why
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.settings_layout import placement
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY, ContentMismatchTool
from beatneat.ui.tool_run import ToolRow


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def test_the_two_rows_round_trip_and_sit_in_their_sections(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    try:
        kept = window.findChild(QComboBox, "keptReleaseFollowUpComboBox")
        named = window.findChild(QComboBox, "contentMismatchFilesComboBox")
        assert kept is not None and named is not None
        assert kept.currentData() == "review" and named.currentData() == "rename"
        assert [kept.itemData(i) for i in range(kept.count())] == ["review", "audit_only"]
        assert [named.itemData(i) for i in range(named.count())] == ["rename", "leave"]
        assert "Recommended" in kept.itemText(0) and "Recommended" in named.itemText(0)
        kept.setCurrentIndex(kept.findData("audit_only"))
        named.setCurrentIndex(named.findData("leave"))
        settings = window.settings_form.settings_from_controls()
        assert settings.kept_release_follow_up == "audit_only"
        assert settings.content_mismatch_files == "leave"
        window.settings_form._set_settings_controls(
            settings.model_copy(
                update={"kept_release_follow_up": "review", "content_mismatch_files": "rename"}
            )
        )
        assert kept.currentData() == "review" and named.currentData() == "rename"
    finally:
        window.close()

    full_auto = placement("kept_release_follow_up")
    assert (full_auto.section, full_auto.tier) == ("full_auto", "essential")
    assert full_auto.position == placement("full_auto_moderate_evidence").position + 1
    formats = placement("content_mismatch_files")
    assert formats.section == "formats"
    assert formats.position == placement("mp2_conversion_bitrate").position + 1
    for field, control in (
        ("kept_release_follow_up", "keptReleaseFollowUpComboBox"),
        ("content_mismatch_files", "contentMismatchFilesComboBox"),
    ):
        (row,) = [item for item in SETTINGS_REFERENCE if item.field == field]
        assert row.control == control
        details = SETTING_DETAILS[field]
        assert len(details.options) == 2 and details.example
        text = " ".join(details.texts())
        assert "(dj)" not in text and "rule code" not in text


class _Service:
    """The service calls the tool makes; nothing touches a file."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def content_mismatch_audit(self, **_kwargs: Any) -> dict[str, Any]:
        self.calls.append("audit")
        return {
            "counts": {"files": 3, "checked": 3, "mismatched": 3, "to_rename": 1},
            "items": [
                {
                    "path": "M:\\Music\\Conway Twitty\\27 Don't Cry Joni.mp3",
                    "content": "mp4",
                    "content_label": "an MP4 container",
                    "suggested_path": "M:\\Music\\Conway Twitty\\27 Don't Cry Joni.m4a",
                    "suggested_path_exists": False,
                    "next_step": {"operation": "library.content_mismatch.rename.preview"},
                },
                {
                    "path": "M:\\Music\\Marty Stuart\\High On A Mountain Top.mp3",
                    "content": "mpeg_layer_2",
                    "content_label": "MPEG Layer II audio",
                    "suggested_path": "M:\\Music\\Marty Stuart\\High On A Mountain Top.mp2",
                    "suggested_path_exists": False,
                    "next_step": {"operation": "library.mp2_in_mp3.preview"},
                },
                {
                    "path": "M:\\Music\\Don Williams\\15 Love Is On A Roll.mp3",
                    "content": "mp4",
                    "content_label": "an MP4 container",
                    "suggested_path": "M:\\Music\\Don Williams\\15 Love Is On A Roll.m4a",
                    "suggested_path_exists": True,
                    "next_step": {"operation": "library.content_mismatch.rename.preview"},
                },
            ],
            "truncated": False,
        }

    def preview_content_mismatch_rename(self, paths: list[Path]) -> dict[str, Any]:
        self.calls.append(f"preview:{len(paths)}")
        return {
            "items": [
                {
                    "path": str(paths[0]),
                    "target_path": str(paths[0].with_suffix(".m4a")),
                    "status": "ready",
                }
            ],
            "confirmation_id": "c" * 32,
            "recovery_capacity": {"allowed": True},
        }

    def execute_content_mismatch_rename(
        self, paths: list[Path], *, confirmation_id: str, progress: Any
    ) -> dict[str, Any]:
        self.calls.append(f"execute:{confirmation_id[:4]}")
        return {
            "file_count": 1,
            "undo": {"available": True, "operation_id": "d" * 32},
        }

    def undo_content_mismatch_rename(self, operation_id: str) -> dict[str, Any]:
        self.calls.append(f"undo:{operation_id[:4]}")
        return {"restored_count": 1}


def test_the_tool_audits_previews_renames_and_undoes_through_its_service() -> None:
    tool = ADAPTERS["content_mismatch"]
    assert isinstance(tool, ContentMismatchTool)
    assert TOOLS_BY_KEY["content_mismatch"].group == "audio"
    assert TOOLS_BY_KEY["content_mismatch"].opens == "run"
    service = _Service()
    audit = tool.audit(service, lambda *_a: None, lambda: False)
    assert audit.found == 1
    assert [row.selectable for row in audit.rows] == [True, False, False]
    assert audit.rows[0].cells == (
        "27 Don't Cry Joni.mp3",
        "AAC or ALAC",
        ".mp3 → .m4a",
    )
    assert "MPEG audio (Layer II)" in tool.why(audit.rows[1]).text
    assert "taken" in tool.why(audit.rows[2]).text
    preview = tool.preview(service, [audit.rows[0]])
    assert preview.spec is not None and preview.count == 1
    assert preview.spec.title == "Rename 1 file"
    (row,) = preview.spec.rows
    assert (row.field, row.before, row.after) == (
        "File name",
        "27 Don't Cry Joni.mp3",
        "27 Don't Cry Joni.m4a",
    )
    assert "audio" in preview.spec.unchanged and "tags" in preview.spec.unchanged
    applied = tool.apply(service, preview, lambda *_a: None)
    assert applied.message == "Renamed 1 file." and applied.undo_operation_id == "d" * 32
    assert tool.undo(service, "d" * 32) == "Undo restored 1 file."
    assert tool.undo_spec(applied).title == "Undo 1 file"
    assert service.calls == ["audit", "preview:1", "execute:cccc", "undo:dddd"]
    path = "M:\\Music\\x.mp3"
    listed = ToolRow(path, ("x.mp3", "", ""), "why", selectable=True)
    named = replace(listed, payload={"path": path, "suggested_path": "M:\\Music\\x.m4a"})
    assert tool.preview(_Service(), [named]).spec is not None  # the stub prepares any named file
    # A file that would get another name than the list showed is left out.
    assert tool.preview(_Service(), [listed]).spec is None


def test_the_tool_opens_its_five_steps_from_tools(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(int(Workspace.TOOLS))
        tools = window.tools_workspace
        assert tools.rows["content_mismatch"].open_button.objectName() == (
            "toolOpen_content_mismatch"
        )
        assert tools.rows["content_mismatch"].badge.text() == "Never run"
        tools.open_tool("content_mismatch")
        assert tools.run_page.adapter is ADAPTERS["content_mismatch"]
        assert not tools.run_page.full_tool_button.isVisibleTo(tools.run_page)
        # 0.8.37 (6A stage 2): Comment frames' window retired too; its page has every option.
        tools.open_tool("comment_frames")
        assert not tools.run_page.full_tool_button.isVisibleTo(tools.run_page)
    finally:
        window.close()


def test_the_why_area_names_the_reason_of_a_reopened_proposal() -> None:
    why = build_why(
        WhyCandidate(
            provider="musicbrainz-deep-research",
            query_summary=(
                "Deep Research used canonical recording data (original-album verification v18). "
                f"Human review remains required. {REOPEN_COMPILATION_MARKER}."
            ),
            title="There Is a Kind of Hush",
            artist="Herman's Hermits",
            album="There Is a Kind of Hush All Over the World",
            date="1967",
            confidence=0.99,
        )
    )
    assert why.review.required
    assert REOPEN_COMPILATION_REASON in [reason.text for reason in why.review.reasons]
    assert not any("v1" in note for note in why.notes)
