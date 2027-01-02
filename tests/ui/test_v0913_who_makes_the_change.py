"""0.9.13 (owner, 2 Jan 2027): a click asks who makes the change before anything starts.

"I tried to approve and apply changes before I had taken over writing, and BeatNeat allowed me
to click the button and start the process." While the background server writes, such a click went
to the server at once. The window prepared the change, then stood at the write behind the
server's other work, and nothing had said that another program writes. Now the click asks first:
this window takes writing over and goes on, the server makes the change, or nothing happens.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox
from tests.ui.test_v0775_writer_takeover_window import (
    SERVER,
    _flush,
    _idle,
    _no_confirmation,
    _publish,
    _window,
)

from beatneat.ui.action_availability import ReadOnlyReason, WriterOffer, ask_at_click
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_access_question import SameClick, WriteAccessAsk, WriteAccessDialogs

pytestmark = pytest.mark.server_question

_SOURCE = Path(__file__).resolve().parents[2] / "src" / "beatneat" / "ui"
_SONG = Path("C:/Synthetic/Example Band/Example Song.mp3")


@dataclass
class _Answers:
    """The question's box: it notes what was asked and gives ``answer`` (None: No)."""

    answer: str | None = None
    asked: list[WriteAccessAsk] = field(default_factory=list)

    def ask(self, _parent: object, ask: WriteAccessAsk, answered: Callable[[Any], None]) -> object:
        self.asked.append(ask)
        answered(self.answer)
        return None


def _while_the_server_writes(
    qtbot: Any, tmp_path: Path, answer: str | None = None
) -> tuple[MainWindow, Any, Any, Any, _Answers]:
    window, writer, _lease, threads, transport = _window(qtbot, tmp_path, SERVER)
    answers = _Answers(answer)
    lease = window.writer_lease_controller
    lease.write_access_dialogs = answers  # type: ignore[assignment]
    _publish(tmp_path)
    lease._server_holder = SERVER.holder  # the window has reached the server
    assert lease.tool_server_connected()
    return window, writer, threads, transport, answers


# -- the box ------------------------------------------------------------------------------------


def _ask(**changes: Any) -> WriteAccessAsk:
    facts: dict[str, Any] = {"can_switch": True, "continues": True, "server_can": True, **changes}
    return WriteAccessAsk("apply", SERVER, WriterOffer.TAKE_OVER, **facts)


@pytest.mark.parametrize(
    ("ask", "names"),
    [
        (_ask(), {"writeAccessSwitchButton", "writeAccessServerButton", "writeAccessKeepButton"}),
        (
            _ask(waits=True, running=True),
            {
                "writeAccessWaitButton",
                "writeAccessNowButton",
                "writeAccessServerButton",
                "writeAccessKeepButton",
            },
        ),
        (_ask(can_switch=False), {"writeAccessServerButton", "writeAccessKeepButton"}),
    ],
)
def test_the_box_also_offers_the_server(qtbot: Any, ask: WriteAccessAsk, names: set[str]) -> None:
    box = WriteAccessDialogs.build(None, ask)
    qtbot.addWidget(box)
    buttons = {button.objectName(): button for button in box.buttons()}
    assert set(buttons) == names
    assert buttons["writeAccessServerButton"].text() == "Let the server do it"
    assert "Let the server do it: it makes this change" in box.informativeText()
    assert "No: nothing changes." in box.informativeText()
    # Enter and Esc change nothing.
    assert box.defaultButton() is buttons["writeAccessKeepButton"]
    assert box.escapeButton() is buttons["writeAccessKeepButton"]


def test_the_boxes_answers(qtbot: Any, tmp_path: Path) -> None:
    window, *_rest = _window(qtbot, tmp_path)
    window.show()
    seen: list[Any] = []
    for name in ("writeAccessServerButton", "writeAccessSwitchButton", "writeAccessKeepButton"):
        box = WriteAccessDialogs.ask(window, _ask(), seen.append)
        assert isinstance(box, QMessageBox)
        next(button for button in box.buttons() if button.objectName() == name).click()
    assert seen == ["server", "wait", None]


# -- the answers --------------------------------------------------------------------------------


def test_no_starts_nothing(qtbot: Any, tmp_path: Path) -> None:
    window, writer, _threads, transport, answers = _while_the_server_writes(qtbot, tmp_path)
    ran: list[str] = []
    lease = window.writer_lease_controller
    assert lease.server_click("apply", lambda: ran.append("apply"))
    assert window.status_label.text().startswith("Not started yet")
    _idle(qtbot, window)
    _flush(qtbot)
    [ask] = answers.asked
    assert ask.server_can and ask.can_switch and ask.continues
    assert ran == [] and transport.drains() == 0 and writer.state == "read_only"
    assert "nothing changed" in window.status_label.text()
    assert lease.server_click("apply", lambda: ran.append("apply")), "the next click asks again"


def test_the_server_makes_this_change_and_the_later_ones(qtbot: Any, tmp_path: Path) -> None:
    window, _writer, _threads, transport, answers = _while_the_server_writes(
        qtbot, tmp_path, "server"
    )
    ran: list[str] = []
    lease = window.writer_lease_controller

    def click() -> None:
        if not lease.server_click("apply", click):
            ran.append("apply")

    click()
    assert ran == [], "nothing starts before the answer"
    qtbot.waitUntil(lambda: ran == ["apply"], timeout=10_000)
    click()
    assert ran == ["apply", "apply"] and len(answers.asked) == 1, "asked once, not each time"
    assert transport.drains() == 0


def test_this_window_takes_over_and_goes_on(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, threads, transport, answers = _while_the_server_writes(qtbot, tmp_path, "wait")
    _no_confirmation(monkeypatch)
    transport.release.set()
    ran: list[str] = []
    lease = window.writer_lease_controller

    def click() -> None:
        if not lease.server_click("apply", click):
            ran.append(window.database_writer_state)

    click()
    _idle(qtbot, window)  # the status read
    _idle(qtbot, window)  # the take-over
    assert transport.drains() == 1 and ran == []
    threads.targets[0]()  # startup recovery ends
    qtbot.waitUntil(lambda: ran == ["ready"], timeout=10_000)
    assert writer.state == "ready" and len(answers.asked) == 1


def test_a_selection_that_changed_meanwhile_starts_nothing(qtbot: Any, tmp_path: Path) -> None:
    window, _writer, _threads, _transport, _answers = _while_the_server_writes(
        qtbot, tmp_path, "server"
    )
    ran: list[str] = []
    chosen = ["one"]
    retry = SameClick(lambda: ran.append("apply"), lambda: tuple(chosen), "Apply")
    window.writer_lease_controller.server_click("apply", retry)
    chosen.append("two")
    _idle(qtbot, window)
    _flush(qtbot)
    assert ran == [] and "Apply" in window.status_label.text()


def test_a_tool_pages_button_asks_and_its_notice_does_not(qtbot: Any, tmp_path: Path) -> None:
    window, _writer, _threads, _transport, answers = _while_the_server_writes(qtbot, tmp_path)
    blocker = window.tools_wiring._tool_page_write_blocker
    assert blocker("make changes with this tool", window.show) is None  # the page's notice
    reason = blocker("level 3 files", SameClick(lambda: None, lambda: None, "Apply"))
    assert isinstance(reason, ReadOnlyReason)
    ask_at_click(reason)
    _idle(qtbot, window)
    assert len(answers.asked) == 1 and answers.asked[0].server_can


# -- every button that changes songs ------------------------------------------------------------

_CLICKS: dict[str, Callable[[MainWindow], object]] = {
    "apply the approved": lambda w: w.review_queue_controller.apply_approved_from_bar(),
    "apply the selected": lambda w: w.review_apply_controller._apply_on_server(),
    "remove songs": lambda w: w.library_delete_controller.start_recoverable_library_delete(
        (_SONG,)
    ),
    "full auto": lambda w: w.full_auto_controller._start_full_auto((_SONG,)),
    "repair final frames": lambda w: w.audio_tools_controller.repair_selected_truncated_frames(),
    "repair audio": lambda w: w.audio_tools_controller._start_lossless_repair("strip_id3"),
    "edit tags": lambda w: w.library_page.open_tag_editor(),
    "fill release details": lambda w: w.library_page.open_release_fill(),
    "add lyrics": lambda w: w.library_page.open_local_lyrics(),
    "import tags": lambda w: w.library_page.import_tags(),
    "undo a rename": lambda w: w.filename_rename_controller._undo_filename_change("a" * 32),
    "undo an album of full auto": lambda w: w.full_auto_controller.undo_full_auto_album("a" * 32),
    "a track job": lambda w: w.track_menu_controller.run_selected_on_server(
        "library.fingerprint", (_SONG,), retry=lambda: None
    ),
    "a page of Tools": lambda w: w.tools_wiring._page_write_blocked("level files", lambda: None),
}


@pytest.mark.parametrize("name", sorted(_CLICKS))
def test_the_click_asks_before_anything_starts(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    window, writer, _threads, transport, answers = _while_the_server_writes(qtbot, tmp_path)
    if name == "apply the selected":
        monkeypatch.setattr(window.review_apply_controller, "server_apply_blocker", lambda: None)
    _CLICKS[name](window)
    _idle(qtbot, window)
    _flush(qtbot)
    [ask] = answers.asked
    assert ask.server_can and ask.can_switch
    assert not window._has_active_job()
    assert transport.drains() == 0 and writer.state == "read_only"


# -- no later button skips the question ---------------------------------------------------------

_ASKS = {"server_click", "server_click_reason", "refuse_without_server", "_refuse_routed_tool"}
_ROUTES = {
    "tool_server_connected",
    "tool_server_holder",
    "connect_tool_server",
    "server_change_blocker",
    "run_operation",
}

# Ways to the server that ask nothing, by the reason why.
_WITHOUT: dict[str, set[str]] = {
    "a step behind the click that asked, or a run that goes on": {
        "ActivityController._addition_undo",
        "ActivityController._album_undo",
        "ActivityController._batch_undo_writer_blocker",
        "ActivityController._choose_sidecar",
        "ActivityController._confirm_batch_undo",
        "ActivityController._confirm_picture_group",
        "ActivityController._review_on_server",
        "ActivityController._undo_review_item",
        "ActivityController._undo_writer_blocker",
        "AudioToolsController._confirm_frame_repair",
        "AudioToolsController._lossless_context_current",
        "AudioToolsController._preview_frames",
        "AudioToolsController._preview_lossless",
        "FilenameRenameController._remote_writer",
        "FilenameRenameController._server_rename_receipt",
        "FullAutoController._connect_full_auto_writer",
        "FullAutoController._connect_paused_writer",
        "FullAutoController._on_album_undo_previewed",
        "HomeRunControls._server",
        "LibraryDeleteController._confirm_restore",
        "LibraryDeleteController._continue_remaining",
        "LibraryDeleteController._forget_remaining",
        "LibraryDeleteController._on_library_delete_thread_finished",
        "LibraryDeleteController._server_preview",
        "LibraryPage._whole_rename_blocker",
        "PlexSyncController._new_sync_service",
        "PlexSyncController._on_plex_sync_thread_finished",
        "PlexSyncController._tool_writer_current",
        "PlexSyncController.start_plex_sync_worker",
        "ServerFullAuto.execute",
        "ServerReviewApply._connect",
        "ServerReviewApply._run_review",
        "ServerReviewApply.start",
        "ServerReviewApply.start_confirmed",
        "ServerReviewApply.undo",
        "ToolServerService.__getattr__",
        "ToolServerService._followed",
        "ToolServerService.follow_playlist_recipe",
        "ToolServerService.invoke",
        "ToolWriteRoute.allows_apply",
        "ToolWriteRoute.answered",
        "ToolWriteRoute.connect_server",
        "TrackServerRuns._cancel_paused",
        "TrackServerRuns._start",
        "WholeRenameDialog.__init__",
        "_PartCalls._on_server",
        "_ScopedRoute.__init__",
        "_ScopedRoute.restart",
    },
    "leads to a method or a page that asks": {
        "MainWindow.cover_facts_read",
        "MainWindow.integrity_recheck",
        "MainWindow.open_changed_files",
        "ReviewApplyController._preview_remaining",
        "ReviewApplyController.apply_review_selection",
        "ReviewApplyController.apply_selected_file_changes",
        "ReviewApplyController.bulk_apply_selected_file_changes",
        "ReviewApplyController.queue_review_action",
        "ReviewApplyController.start_bulk_apply",
        "ToolsWiring.__init__",
        "ToolsWiring._audio_repair_write_blocker",
        "ToolsWiring._library_checkup",
        "ToolsWiring._page_service",
        "ToolsWiring._tool_workflow_service",
        "ToolsWiring.build_tools_page",
        "ToolsWiring.musicbrainz_recheck_job",
        "ToolsWiring.open_tool_window",
        "TrackMenuController.server_change_blocker",
    },
    "a decision, a setting or BeatNeat's own records: no song changes": {
        "AccuracyController._server",
        "ActivityController._keep_lyrics",
        "AiAppSettings._storer",
        "ApprovalCoverSaves._ask_server_after",
        "ApprovalCoverSaves.start",
        "CredentialReferences._next",
        "CredentialReferences.settle",
        "KeepAlbumMoveDialog.__init__",
        "LibraryPage.index_custom_tags",
        "MaintenanceController._database_access_blocker",
        "MaintenanceController.activity",
        "MenuFormSaver._save",
        "ReviewApprovalsController._approve_inline_values",
        "ReviewApprovalsController._approve_several_as_is",
        "ReviewApprovalsController._server_decision",
        "ReviewApprovalsController.approve_all_proposals",
        "ReviewApprovalsController.approve_selected_candidates",
        "ReviewApprovalsController.approve_selected_values",
        "ReviewApprovalsController.keep_selected_unresolved",
        "ReviewApprovalsController.review_letters",
        "ReviewApprovalsController.withdraw_on_server",
        "ReviewQueueController.withdraw_selected_approval",
        "ReviewerDecisionsController.capture_decision_service",
        "ReviewerDecisionsController.open_cover_tool",
        "ReviewerDecisionsController.record_decision_blocker",
        "SavedViewServices.__init__",
        "SavedViewServices.writer",
    },
    "only shows or reads something": {
        "ActivityController._on_saved_covers_written",
        "ArtworkApplyController._owed_saved_covers_read",
        "ArtworkApplyController.window_writes",
        "DecodeVerifyPage._reading_note",
        "DecodeVerifyPage.refresh",
        "DesktopPlexPlays._server_for",
        "LibraryPage.why_split",
        "LookAlikesController._read_duplicate_plex_facts",
        "MainWindow._browser_review_launcher",
        "ReviewSelectionController.update_review_decision_actions",
        "ReviewSelectionController.update_review_operator_guidance",
        "TrackMenuController._add_to_playlist",
        "TrackMenuController._combined_server_approval_item",
        "TrackMenuController._decisions_item",
        "TrackMenuController._desktop_only_item",
        "TrackMenuController._library_rename_item",
        "TrackMenuController._plex_playlist_item",
        "TrackMenuController._review_apply_item",
        "TrackMenuController._review_approval_item",
        "TrackMenuController._review_rename_item",
        "TrackMenuController._server_item",
        "TrackMenuController._server_tooltip",
        "TrackMenuController._single_server_decision_item",
        "TrackMenuController._withdraw_item",
        "TrackMenuController.plex_sync_paths_item",
    },
}


def _reads_who_writes(function: ast.FunctionDef) -> bool:
    return any(
        isinstance(node, ast.Attribute) and node.attr in _ROUTES for node in ast.walk(function)
    )


def _asks(function: ast.FunctionDef) -> bool:
    return any(
        (isinstance(node, ast.Attribute) and node.attr in _ASKS)
        or (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and ast.unparse(node.func) == "ToolWriteRoute.at_click"
        )
        for node in ast.walk(function)
    )


def test_each_way_to_the_server_asks_or_says_why_not() -> None:
    """The source itself: a method that sends work to the background server asks at its click
    (``server_click``), or stands in the list below with the reason why it needs no question.
    A new button that changes songs fails here until it asks."""

    found = set()
    for path in sorted(_SOURCE.glob("*.py")):
        if path.name == "writer_lease_controller.py":
            continue  # the question and the connection themselves
        for kind in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(kind, ast.ClassDef):
                found |= {
                    f"{kind.name}.{step.name}"
                    for step in kind.body
                    if isinstance(step, ast.FunctionDef)
                    and _reads_who_writes(step)
                    and not _asks(step)
                }
    known = set().union(*_WITHOUT.values())
    assert found == known, (
        f"ask here, or say why not: {sorted(found - known)}; "
        f"no longer there: {sorted(known - found)}"
    )
