"""0.8.9 (Activity and Tools): the Tools workspace and the reusable five-step page.

The list's groups and badges (Plex shown once Plex is set up), the five steps of a converted tool
(Audit off the GUI thread, Review results, Preview, Apply… only after a preview of the current
choice and through the one structured confirmation, Undo), cancelling an audit, the tools that
open today's window, and the audit memory behind a badge. Synthetic fixtures only; the adapters
here are fakes, so nothing touches a file.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLineEdit,
    QWidget,
)
from sqlalchemy import Engine
from tests.unit.application.library_analytics_support import seed_rows

from beatneat.application.research_outcomes import ResearchReport, ResearchState, ResearchTrack
from beatneat.application.tool_states import AUDITED_TOOLS, audit_state, read_tool_states
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.sync_tracks import ListedTracks
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.domain.sound_chain import StepKind
from beatneat.ui.design_system import STATE_BY_KEY
from beatneat.ui.job_choices import answer_with
from beatneat.ui.leveling_workbench import LevelingWorkbench
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_sidecars_page import PlexSidecarsPage
from beatneat.ui.repair_files_tool import KINDS
from beatneat.ui.research_page import ResearchPage
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.tool_catalog import (
    ADAPTERS,
    TOOL_GROUPS,
    TOOLS_BY_KEY,
    change_rows,
    value_text,
)
from beatneat.ui.tool_run import (
    STEP_APPLY,
    STEP_AUDIT,
    STEP_PREVIEW,
    STEP_REVIEW,
    STEP_UNDO,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    StepIndicator,
    ToolFilter,
    ToolRow,
    ToolRunPage,
)
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.window_jobs import WindowJob
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


class FakeTool:
    """A tool whose service calls are recorded; nothing is written anywhere."""

    key = "fake"
    name = "Fake tool"
    description = "A test tool."
    help_topic = "tools"
    columns = ("Use this", "Other", "Files")
    why_column = "Why"
    noun = "artist"
    cancellable = True

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def audit(
        self, service: Any, progress: Callable[[int, int, str], None], is_cancelled: Any
    ) -> AuditOutcome:
        self.calls.append("audit")
        self.started.set()
        self.release.wait(5)
        if is_cancelled():
            raise RuntimeError("cancelled")
        progress(1, 2, "reading")
        return AuditOutcome(
            rows=(
                ToolRow("a", ("Neon Atlas", "neon atlas", "3"), "Plex's matched artist"),
                ToolRow(
                    "b",
                    ("Mara Okafor", "Mara Okafor (UK)", "1"),
                    "two artists may share it",
                    needs_choice=True,
                    choices=("Mara Okafor (UK)",),
                ),
                ToolRow("c", ("Kept", "", "0"), "Keep separate", selectable=False),
            ),
            headline="2 artists spelled more than one way",
            read_note="4 files to change",
            found=2,
        )

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome:
        self.calls.append("preview:" + ",".join(row.key for row in rows))
        spec = WriteConfirmationSpec(
            title=f"Unify {len(rows)} files",
            summary="The artist tags change.",
            rows=(ChangeRow("a.mp3", "Artist", "neon atlas", "Neon Atlas"),),
            steps=("Back up.", "Write.", "Record."),
        )
        return PreviewOutcome(
            spec, len(rows), "Preview ready", context={"keys": [r.key for r in rows]}
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        self.calls.append("apply")
        return ApplyOutcome("Unified 1 file.", "c" * 32, 1)

    def undo(self, service: Any, operation_id: str) -> str:
        self.calls.append(f"undo:{operation_id}")
        return "Undo restored 1 file."

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return WriteConfirmationSpec(
            title="Undo 1 file", summary="Back to the backup.", rows=(), steps=("Restore.",)
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        self.calls.append(f"choose:{row.key}={value}")
        return "Saved."


def _page(qtbot: Any, confirm: Callable[[QWidget, WriteConfirmationSpec], bool]) -> ToolRunPage:
    page = ToolRunPage(lambda: object(), confirm=confirm)
    qtbot.addWidget(page)
    return page


def _wait_idle(qtbot: Any, page: ToolRunPage) -> None:
    qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
    QApplication.processEvents()


def test_preview_scope_and_result_stay_above_the_results_table(qtbot: Any) -> None:
    page = _page(qtbot, lambda _page, _spec: True)
    page.resize(804, 500)
    page.show()
    page.open_tool(FakeTool(), last_audit=None)  # type: ignore[arg-type]

    page.audit()
    _wait_idle(qtbot, page)
    page.preview()
    _wait_idle(qtbot, page)
    assert page.message_label.isVisible()
    assert page.message_label.y() < page.splitter.y()

    page.apply()
    _wait_idle(qtbot, page)
    assert page.message_label.isVisible()
    assert page.message_label.y() < page.splitter.y()


def test_the_five_steps_apply_only_after_a_preview_of_the_current_choice(qtbot: Any) -> None:
    asked: list[str] = []

    def confirm(_parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec.title)
        return True

    tool = FakeTool()
    page = _page(qtbot, confirm)
    page.open_tool(tool, last_audit=None)  # type: ignore[arg-type]
    assert page.steps.current == STEP_AUDIT
    assert not page.preview_button.isEnabled() and not page.apply_button.isEnabled()
    assert page.apply_button.property("kind") == "write"

    page.audit()
    _wait_idle(qtbot, page)
    assert page.steps.current == STEP_REVIEW
    assert page.headline_label.text() == "2 artists spelled more than one way"
    assert page.table.rowCount() == 3
    # A row that needs your choice starts unchecked; a row that cannot change has no box.
    states = [page.table.item(row, 0).checkState() for row in range(3)]
    assert states == [Qt.CheckState.Checked, Qt.CheckState.Unchecked, Qt.CheckState.Unchecked]
    assert page.table.item(1, 4).text().startswith("Needs your choice:")
    assert not page.table.item(2, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert page.preview_button.text() == "Preview 1 artist"
    assert not page.apply_button.isEnabled()  # no preview yet

    page.preview()
    _wait_idle(qtbot, page)
    assert tool.calls[-1] == "preview:a"
    assert page.steps.current == STEP_PREVIEW and page.apply_button.isEnabled()
    # Changing the choice after the preview turns Apply off again.
    page.table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    assert not page.apply_button.isEnabled() and page.steps.current == STEP_REVIEW
    assert "preview again" in page.selection_label.text()
    page.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    assert page.apply_button.isEnabled()

    page.apply()
    _wait_idle(qtbot, page)
    _wait_idle(qtbot, page)  # the audit that follows the write
    assert asked == ["Unify 1 files"]  # asked once, through the structured confirmation
    assert "apply" in tool.calls
    assert page.steps.current == STEP_UNDO
    assert page.undo_button.isVisible() or not page.isVisible()
    assert page.undo_button.isEnabled() and page.undo_button.property("kind") == "write"

    page.undo()
    _wait_idle(qtbot, page)
    _wait_idle(qtbot, page)
    assert f"undo:{'c' * 32}" in tool.calls
    assert asked == ["Unify 1 files", "Undo 1 file"]


def test_cancelling_the_confirmation_writes_nothing(qtbot: Any) -> None:
    tool = FakeTool()
    page = _page(qtbot, lambda _parent, _spec: False)
    page.open_tool(tool, last_audit=None)  # type: ignore[arg-type]
    page.audit()
    _wait_idle(qtbot, page)
    page.preview()
    _wait_idle(qtbot, page)
    page.apply()
    assert "apply" not in tool.calls
    assert page.message_label.text() == "Apply cancelled · nothing was written."


def test_tool_action_moves_with_the_stage_and_details_are_beside_the_results(qtbot: Any) -> None:
    page = _page(qtbot, lambda _parent, _spec: True)
    page.open_tool(FakeTool(), last_audit=None)
    page.show()
    assert page.audit_button.parentWidget() is page._footer_frame
    assert page.audit_button.property("kind") == "primary"
    assert not page.apply_button.isVisibleTo(page)

    page.audit()
    _wait_idle(qtbot, page)
    assert page.preview_button.isVisibleTo(page)
    assert page.audit_button.property("kind") == "quiet"
    assert page.select_key("a")
    assert page.details.parentWidget() is page.results_splitter
    assert "Neon Atlas" in page.details.toPlainText()
    assert "Plex's matched artist" in page.details.toPlainText()

    page.preview()
    _wait_idle(qtbot, page)
    assert page.apply_button.isVisibleTo(page)
    assert page.preview_button.property("kind") == "quiet"
    page.apply()
    _wait_idle(qtbot, page)
    assert page.undo_button.isVisibleTo(page)
    assert not page.apply_button.isVisibleTo(page)


def test_query_change_during_confirmation_requires_a_new_preview(qtbot: Any) -> None:
    class QueryTool(FakeTool):
        takes_query = True
        filters = (ToolFilter("artist", "Artist"),)

        def audit(self, service: Any, progress: Any, is_cancelled: Any, **_kw: Any) -> AuditOutcome:
            return super().audit(service, progress, is_cancelled)

        def preview(self, service: Any, rows: Sequence[ToolRow], **_kw: Any) -> PreviewOutcome:
            return super().preview(service, rows)

    def confirm(_parent: QWidget, _spec: WriteConfirmationSpec) -> bool:
        page.set_filter_values({"artist": "Mara Okafor"})
        return True

    tool = QueryTool()
    page = _page(qtbot, confirm)
    page.open_tool(tool, last_audit=None)
    page.audit()
    _wait_idle(qtbot, page)
    page.preview()
    _wait_idle(qtbot, page)

    page.apply()
    _wait_idle(qtbot, page)

    assert "apply" not in tool.calls
    assert page.current_step() == STEP_REVIEW
    assert not page.apply_button.isEnabled()
    assert "preview again" in page.message_label.text()


def test_tool_steps_mark_the_current_stage_and_the_write_boundary(qtbot: Any) -> None:
    page = _page(qtbot, lambda _parent, _spec: False)
    page.open_tool(FakeTool(), last_audit=None)  # type: ignore[arg-type]
    cards = page.steps.findChildren(QFrame, "toolRunStepCard")
    assert len(cards) == 5
    assert cards[STEP_AUDIT].property("step") == "now"
    assert [index for index, card in enumerate(cards) if card.property("writes")] == [STEP_APPLY]

    page.audit()
    _wait_idle(qtbot, page)
    page.preview()
    _wait_idle(qtbot, page)
    assert cards[STEP_PREVIEW].property("step") == "now"
    assert cards[STEP_REVIEW].property("step") == "done"

    read_only = StepIndicator(names=("Audit", "Review", "Preview", "Apply", "Undo"))
    qtbot.addWidget(read_only)
    assert not any(card.property("writes") for card in read_only.findChildren(QFrame))


def test_an_audit_can_be_cancelled_and_writes_nothing(qtbot: Any) -> None:
    tool = FakeTool()
    tool.release.clear()
    page = _page(qtbot, lambda _parent, _spec: True)
    page.open_tool(tool, last_audit=None)  # type: ignore[arg-type]
    page.audit()
    assert tool.started.wait(5)
    assert page.cancel_button.isVisibleTo(page)
    # This check only reads. There is no decision to discard.
    with answer_with(cancel=True) as asked:
        page.cancel()
    assert not asked
    tool.release.set()
    _wait_idle(qtbot, page)
    assert page.message_label.text() == "Audit cancelled · nothing was written."
    assert page.steps.current == STEP_AUDIT


def test_research_shows_three_steps_and_opens_a_proposal(qtbot: Any) -> None:
    """0.8.58: research writes no file, so it has three steps and its results open in Review
    directly. 0.9.9: on the redesigned page (``test_v099l_research``)."""

    running = [False]
    job: WindowJob[Any] = WindowJob("research", label="Research", busy=lambda: running[0])
    page = ResearchPage(lambda: [job])
    qtbot.addWidget(page)
    page.show()
    assert page.steps.current == PAGE_SCOPE
    opened: list[str] = []
    page.proposal_requested.connect(opened.append)
    first, second = Path("M:/Music/First.mp3"), Path("M:/Music/Second.mp3")
    page.set_pending_tracks((first, second))
    running[0] = True
    page.refresh_job()
    assert page.steps.current == PAGE_CHECK
    running[0] = False
    page.set_report(
        ResearchReport(
            tuple(ResearchTrack(path, ResearchState.READY, path.stem) for path in (first, second))
        )
    )
    assert page.steps.current == PAGE_REVIEW
    assert page.card.open_button.property("kind") == "primary"
    page.results_table.selectRow(1)
    page.results_table.activated.emit(page.results_model.index(1, 0))
    assert opened == [str(second)]


def test_a_partial_audit_does_not_replace_the_completed_audit_record(qtbot: Any) -> None:
    page = _page(qtbot, lambda _parent, _spec: False)
    page.open_tool(FakeTool(), last_audit=None)  # type: ignore[arg-type]
    reported: list[tuple[str, int, str]] = []
    page.audited.connect(lambda key, found, summary: reported.append((key, found, summary)))
    interrupted = AuditOutcome(
        rows=(),
        headline="Two files found so far",
        read_note="Some files remain",
        found=2,
        cancelled=True,
        next_offset=35,
        read=35,
        total=80,
    )
    page._on_done("audit", interrupted)
    assert reported == []

    completed = AuditOutcome((), "Three files found", "All files checked", found=3)
    page._on_done("audit", completed)
    assert reported == [("fake", 3, "Three files found")]


def test_choosing_another_value_is_a_decision_then_a_fresh_audit(qtbot: Any) -> None:
    tool = FakeTool()
    page = _page(qtbot, lambda _parent, _spec: True)
    page.open_tool(tool, last_audit=None)  # type: ignore[arg-type]
    page.audit()
    _wait_idle(qtbot, page)
    page.table.selectRow(1)
    assert page.choose_button.isEnabled()
    page.choose(page.rows[1], "Mara Okafor (UK)")
    _wait_idle(qtbot, page)
    _wait_idle(qtbot, page)
    assert "choose:b=Mara Okafor (UK)" in tool.calls
    assert tool.calls.count("audit") == 2


def test_the_list_maps_every_tool_into_groups_with_badges(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(int(Workspace.TOOLS))
        tools = window.tools_workspace
        assert window.workspace_stack.currentWidget() is tools
        assert [group.name for group in TOOL_GROUPS] == [
            "Covers, names and genres",
            "Files and sound",
            "Songs and albums",
            "Plex and players",
        ]
        assert set(tools.rows) == set(tool.key for group in TOOL_GROUPS for tool in group.tools)
        # All four start open. The group command acts on all four at once.
        assert all(group.open for group in tools.groups.values())
        tools.list_page.fold_button.click()
        assert not any(group.open for group in tools.groups.values())
        tools.list_page.fold_button.click()
        assert all(group.open for group in tools.groups.values())
        # Network Plex tools remain hidden, but local sidecars and other settings are reachable.
        tools._finder.setText("Plex music sidecars")
        assert tools.list_page.results.rows[0].isVisibleTo(tools)
        tools._finder.clear()
        assert tools.rows["media_servers"].isVisibleTo(tools)
        assert not tools.rows["plex_sync"].isVisibleTo(tools)
        assert tools.list_page.plex_note.isVisibleTo(tools)
        for key, row in tools.rows.items():
            badge = row.badge
            # A tool that keeps no history of its runs says nothing about them.
            if badge is None:
                assert tools.state(key).text == "No saved result", key
                continue
            assert badge.text(), key
            if badge.objectName() == "toolStateBadge":
                assert badge.property("tone") in {"neutral", "accent", "ok", "danger"}
                assert badge.property("stateKey") in STATE_BY_KEY
            assert row.open_button.objectName() == f"toolOpen_{key}"
        assert tools.rows["artist_names"].badge.text() == "Never run"
        window._user_settings = window._user_settings.model_copy(update={"plex_enabled": True})
        tools.refresh_states()
        assert tools.groups["plex"].isVisibleTo(tools)
        assert not tools.list_page.plex_note.isVisibleTo(tools)
        assert tools.rows["plex_sync"].badge.text() == "Never run"
        # A converted tool opens its five steps; More about this tool opens its Help topic.
        tools.open_tool("artist_names")
        assert tools.pages.currentWidget() is tools.run_page
        assert tools.run_page.adapter is ADAPTERS["artist_names"]
        tools.run_page.help_button.click()
        assert window.help_panel.isVisible() or not window.isVisible()
        tools.run_page.back_button.click()
        assert tools.pages.currentIndex() == 0
    finally:
        window.close()


def test_format_conversion_and_integrity_open_their_tool_pages(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(int(Workspace.TOOLS))
        window.tools_workspace._finder.setText("Format conversion")
        assert window.tools_workspace.list_page.results.matches[0].opens == "lossless"
        window.tools_workspace.rows["sound_workshop"].open_button.click()
        # 0.9.11: the Sound workshop does it, with its goal chosen.
        conversion = window.tools_workspace.pages.currentWidget()
        assert isinstance(conversion, SoundSteps)
        assert conversion.chain.kinds == (StepKind.SAVE,)
        conversion.header.back_button.click()
        assert window.tools_workspace.pages.currentIndex() == 0
        button = window.tools_workspace.rows["integrity"].open_button
        assert window.tools_workspace.rows["integrity"].touches == ("reads",)
        button.click()
        # 0.9.10: Integrity check has a page of its own.
        page = window._integrity_check_page
        assert page is not None and page.isVisibleTo(window.tools_workspace)
        assert not page.start_button.isEnabled() and page.start_button.toolTip()
        # 0.8.37 (part RD2, 6A stage 2): no converted tool keeps a window of its own any more
        # (Artist names, Release IDs and Credits in 0.8.36; Comment frames, Duplicate copies and
        # Plex artist items now): each page carries every option and shows no full tool.
        for key in ADAPTERS:
            window.tools_workspace.run_page.open_tool(ADAPTERS[key], last_audit=None)
            # Media servers' button opens their settings, not another tool.
            hidden = window.tools_workspace.run_page.full_tool_button.isHidden()
            assert hidden == (key != "media_servers"), key
        for retired in ("credits", "comment_frames", "plex_artists", "duplicate_copies"):
            assert not hasattr(window.tools_wiring, f"open_{retired}_dialog"), retired
    finally:
        window.close()


def test_fingerprint_look_alikes_returns_to_the_workspace_it_opened_from(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(Workspace.TOOLS)
        tools = window.tools_workspace
        tools._finder.setText("Fingerprint look-alikes")
        tools.list_page.results.rows[0].click()
        page = window.look_alikes_controller.page
        assert page is not None and tools.pages.currentWidget() is page
        back = page.header.back_button
        assert back.text() == "Back to Tools"
        back.click()
        assert window.navigation.currentRow() == Workspace.TOOLS
        assert tools.pages.currentIndex() == 0

        window.navigation.setCurrentRow(Workspace.DUPLICATES)
        duplicates = window.duplicates_workspace
        look = duplicates.more_menu.findChild(QAction, "duplicatesLookAlikesAction")
        assert look is not None
        look.trigger()
        assert window.navigation.currentRow() == Workspace.TOOLS
        assert tools.pages.currentWidget() is page
        assert back.text() == "Back to Duplicates"
        back.click()
        assert window.navigation.currentRow() == Workspace.DUPLICATES
        assert tools.pages.currentIndex() == 0
    finally:
        window.close()


def test_audio_leveling_opens_from_tools_and_loudness_tags_remain_available(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    try:
        window._user_settings = window._user_settings.model_copy(
            update={"audio_leveling_method": "reencode"}
        )
        selected = (tmp_path / "Example.mp3",)
        reported: list[str] = []
        monkeypatch.setattr(
            window.library_actions_controller, "selected_inventory_paths", lambda: selected
        )
        monkeypatch.setattr(
            window.library_actions_controller, "inventory_selection_count", lambda: 1
        )
        monkeypatch.setattr(
            window.tools_wiring, "open_loudness_dialog", lambda: reported.append("loudness_tags")
        )
        window.navigation.setCurrentRow(Workspace.TOOLS)
        tools = window.tools_workspace
        monkeypatch.setattr(tools, "_wrote", reported.append)

        tools._finder.setText("Audio leveling")
        leveling = tools.rows["sound_workshop"]
        for row in (leveling, tools.rows["tempo_key"]):
            assert row.badge.text() == "Never run"
        leveling.open_button.click()
        page = tools.pages.currentWidget()
        assert isinstance(page, LevelingWorkbench)
        # Tools ignores the one row Library marks by default. An explicit shortcut
        # for that same song must still be limited to the requested file.
        assert page.tracks.scope() == {"library": True}
        assert page.method_buttons["reencode"].isChecked()
        page.header.back_button.click()
        window.tools_wiring.open_for_files("audio_leveling", selected)
        assert tools.pages.currentWidget() is page
        assert page.tracks.value == "paths"
        assert page.tracks.scope() == {"paths": [str(selected[0])]}
        assert page.method_buttons["reencode"].isChecked()
        page.wrote.emit()
        assert reported == ["sound_leveling"]
        page.header.back_button.click()
        assert tools.pages.currentIndex() == 0

        finder = tools.findChild(QLineEdit, "toolsFinder")
        assert finder is not None
        finder.setText("Loudness tags")
        assert "loudness_tags" not in tools.rows
        result = tools.list_page.results.matches[0]
        assert (result.name, result.what) == (
            "Sound workshop · Loudness tags (was Audio leveling)",
            "Opens Audio leveling with Tags only chosen",
        )
        qtbot.keyClick(finder, Qt.Key.Key_Return)
        assert tools.pages.currentWidget() is page
        assert page.method_buttons["tags"].isChecked()
        page.header.back_button.click()
        tools.open_tool("loudness_tags")
        assert reported == ["sound_leveling", "loudness_tags"]
        assert window.navigation.currentRow() == Workspace.LIBRARY
        assert "loudness_tags" in window._SELECTION_TOOLS
    finally:
        window.close()


def test_tools_plex_sync_selects_scope_before_the_existing_preview(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window._user_settings = window._user_settings.model_copy(update={"plex_enabled": True})
    roots = (tmp_path / "Music",)
    reported: list[tuple[bool, tuple[Path, ...]]] = []
    controller = window.plex_sync_controller
    monkeypatch.setattr(controller, "selected_sync_roots", lambda: roots)
    monkeypatch.setattr(controller, "setup_reason", lambda: "")
    selected = tuple(roots[0] / f"{at:02d}.mp3" for at in range(12))
    library = window.library_actions_controller
    monkeypatch.setattr(library, "inventory_selection_count", lambda: len(selected))
    monkeypatch.setattr(library, "selected_inventory_paths", lambda: selected)

    def read(_session_factory: Any, folders: Any, tracks: Any, _tell: Any) -> Any:
        # 0.9.10: the page lists the tracks of a scope first. This window's database has none.
        named = selected if folders else tracks
        return ListedTracks.of((str(one), one.stem, "", "", None) for one in named), []

    monkeypatch.setattr("beatneat.ui.tools_open_plex._read_songs", read)
    monkeypatch.setattr(
        controller,
        "preview_tool_scope",
        lambda _form, folders, wanted, **_options: reported.append((folders, wanted)),
    )
    try:
        window.navigation.setCurrentRow(Workspace.TOOLS)
        tools = window.tools_workspace
        finder = tools.findChild(QLineEdit, "toolsFinder")
        assert finder is not None
        finder.setText("Sync a folder to Plex")
        assert "plex_folder_sync" not in tools.rows
        assert tools.list_page.results.matches[0].key == "plex_sync"
        tools.list_page.results.rows[0].click()
        form = tools.pages.currentWidget()
        assert not reported
        form.scope_cards.cards["folders"].button.click()
        form.compare_button.click()
        qtbot.waitUntil(lambda: reported == [(True, roots)])
        form.scope_cards.cards["tracks"].button.click()
        form.compare_button.click()
        qtbot.waitUntil(lambda: not form.reading and len(reported) > 1)
        assert reported == [(True, roots), (False, ())]
    finally:
        window.close()


def test_tools_open_existing_sidecar_settings_and_repair_entry_points(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    opened: list[str] = []
    track = tmp_path / "Example.mp3"
    monkeypatch.setattr(window.navigation_controller, "setup_open_settings", opened.append)
    monkeypatch.setattr(window.library_actions_controller, "inventory_selection_count", lambda: 1)
    monkeypatch.setattr(
        window.library_actions_controller, "selected_inventory_paths", lambda: [track]
    )
    try:
        window.navigation.setCurrentRow(Workspace.TOOLS)
        tools = window.tools_workspace
        tools.open_tool("media_servers")
        assert tools.run_page.adapter is not None
        assert tools.run_page.adapter.key == "media_servers"
        tools.run_page.full_tool_button.click()
        read: list[str] = []
        monkeypatch.setattr(PlexSidecarsPage, "_check", lambda page: read.append(str(page.track)))
        tools.open_tool("plex_sidecars")
        # The setting is off: the page says so and opens Settings with its button.
        sidecars = tools.pages.currentWidget()
        assert isinstance(sidecars, PlexSidecarsPage) and not sidecars.start_panel.isHidden()
        sidecars.settings_button.click()
        window._user_settings = window._user_settings.model_copy(
            update={"plex_music_nfo_enabled": True}
        )
        # Opening from a single selection hands that exact file to the one page and checks it.
        tools.open_tool("plex_sidecars")
        assert tools.pages.currentWidget() is sidecars and sidecars.track == track
        assert read[-1] == str(track)
        for key in ("duration_header", "flac_rebuild"):
            tools.open_tool(key)
            assert tools.pages.currentWidget() is tools.run_page
            assert tools.run_page.adapter.key == "repair_files"
            assert tools.run_page.adapter._paths == (track,)
            assert tools.run_page.query()[key] is True
            assert sum(tools.run_page.query()[kind] is True for kind in KINDS) == 1
            assert tools.run_page.audit_button.isEnabled()
            assert len(tools.run_page.steps.labels) == 5
        assert opened == ["media_server_jellyfin", "plex_music_nfo_enabled"]
    finally:
        window.close()


def test_library_sidecar_shortcut_opens_exact_tools_scope_and_goes_back(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window._user_settings = window._user_settings.model_copy(
        update={"plex_music_nfo_enabled": True}
    )
    track = tmp_path / "Example.mp3"
    audits: list[str] = []

    def audit(page: PlexSidecarsPage) -> None:
        audits.append(str(page.track))

    from beatneat.ui.plex_nfo_dialog import PlexNfoDialog

    monkeypatch.setattr(PlexNfoDialog, "exec", lambda _dialog: 0)
    monkeypatch.setattr(PlexSidecarsPage, "_check", audit)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        item = window.track_menu_controller._plex_nfo_item([track])
        assert item is not None
        item.trigger()
        assert audits == [str(track)]
        assert window.navigation.currentRow() == Workspace.TOOLS
        page = window.tools_workspace.pages.currentWidget()
        assert isinstance(page, PlexSidecarsPage)
        assert page.header.back_button.text() == "Back to Library"
        page.header.back_button.click()
        assert window.navigation.currentRow() == Workspace.LIBRARY
    finally:
        window.close()


def test_a_tools_audit_from_tools_sets_its_badge(
    session_factory: SessionFactory, tmp_path: Path
) -> None:
    now = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
    with session_factory() as session:
        engine = session.get_bind()
    assert isinstance(engine, Engine)
    # An empty Library is never "OK".
    seed_rows(engine, tmp_path, [{"relative": "Song.mp3", "audio_integrity_state": "not_checked"}])
    with session_factory.begin() as session:
        repository = ToolAuditRepository(session)
        repository.save("artist_names", ToolAuditRecord(now - timedelta(minutes=5), 4, "4 to fix"))
        repository.save("credits", ToolAuditRecord(now - timedelta(days=8), 0, "Nothing to repair"))
    states = read_tool_states(session_factory, now=now)
    assert states["artist_names"].text == "4 to fix" and states["artist_names"].state == "ready"
    assert states["credits"].text == "OK · 1 week ago" and states["credits"].state == "applied"
    assert states["release_ids"].text == "Never run"
    assert states["integrity"].text == "Never run"
    assert states["plex_sync"].text == "Never run"
    assert set(AUDITED_TOOLS) <= set(states)
    assert audit_state(None, now).state == "not_started"
    with session_factory() as session:
        records = ToolAuditRepository(session).load_all()
    assert records["artist_names"].found == 4
    with pytest.raises(ValueError), session_factory.begin() as session:
        ToolAuditRepository(session).save("not a key!", ToolAuditRecord(now, 0, ""))


def test_a_preview_lists_every_change_tags_and_paths_together() -> None:
    rows = change_rows(
        [
            {
                "path": "M:\\Music\\Downloads\\a.mp3",
                "target_path": "M:\\Music\\Neon Atlas\\Afterglow\\a.mp3",
                "changes": [
                    {"field": "artist", "from": "neon atlas", "to": "Neon Atlas"},
                    {"field": "producer", "before": ["A/B"], "after": ["A", "B"]},
                ],
            }
        ],
        label=lambda field: str(field),
    )
    assert [(row.field, row.before, row.after) for row in rows] == [
        ("Artist", "neon atlas", "Neon Atlas"),
        ("Producer", "A/B", "A; B"),
        ("Location", "Music / Downloads", "Neon Atlas / Afterglow"),
    ]
    assert value_text([]) is None and value_text(None) is None


def test_every_tools_more_about_opens_a_real_help_topic() -> None:
    from beatneat.ui.help_topics import help_topic

    for tool in TOOLS_BY_KEY.values():
        assert help_topic(tool.help_topic).topic_id == tool.help_topic, tool.key
    for adapter in ADAPTERS.values():
        assert help_topic(adapter.help_topic).topic_id == adapter.help_topic, adapter.key
    for topic in ("activity", "tools", "history"):
        assert help_topic(topic).topic_id == topic
