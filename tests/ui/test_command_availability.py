"""Feedback for forced desktop commands while a synthetic job holds the control."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtWidgets import QWidget

from beatneat.automation.browser_review import broker
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.browser_review_launch import BrowserReviewLauncher
from beatneat.ui.recovery_check_dialog import RecoveryCheckDialog
from beatneat.ui.toast import CompletionMessage


def test_browser_commands_report_a_launch_in_progress(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    started, release = Event(), Event()
    messages: list[CompletionMessage] = []

    def launch(_settings: UserSettings) -> broker.Launch:
        started.set()
        if not release.wait(5):
            raise RuntimeError("The held browser request was never released.")
        return broker.Launch(
            "https://synthetic.invalid/review", "https://synthetic.invalid", 5, (), "view_only"
        )

    monkeypatch.setattr(broker, "request_launch", launch)
    launcher = BrowserReviewLauncher(parent, UserSettings, messages.append, open_url=lambda _: True)
    try:
        assert launcher.open_review()
        qtbot.waitUntil(started.is_set)
        assert not launcher.open_review()
        assert not launcher.sign_out_all()
        assert [message.detail for message in messages] == [
            "Available when opening Review in the browser finishes.",
            "Available when opening Review in the browser finishes.",
        ]
    finally:
        release.set()
        qtbot.waitUntil(lambda: not launcher.busy)
    assert launcher.open_review()
    qtbot.waitUntil(lambda: not launcher.busy)


@pytest.mark.parametrize(
    ("command", "button", "arguments"),
    (
        ("start_check", "check_again_button", ()),
        ("mark_resolved", "mark_button", ()),
        ("undo", "undo_button", ()),
        ("settle", "settle_button", ()),
        ("_step", "next_button", (1,)),
        ("_review", "review_button", ()),
    ),
)
def test_recovery_commands_explain_the_held_check(
    qtbot: Any, command: str, button: str, arguments: tuple[int, ...]
) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    releases = Event()
    started = Event()
    opened: list[list[str]] = []
    dialog = RecoveryCheckDialog(
        parent, ["synthetic-a", "synthetic-b"], open_in_review=opened.append
    )
    dialog.check = {
        "operation_id": "synthetic-a",
        "facts_token": "synthetic-facts",
        "can_mark_resolved": True,
        "can_undo": True,
        "can_settle_automatically": True,
        "paths": [{"path": "invented-song.flac"}],
    }

    def hold(_progress: object) -> None:
        started.set()
        if not releases.wait(5):
            raise RuntimeError("The held recovery check was never released.")

    assert dialog._runner.start("check", hold)
    try:
        qtbot.waitUntil(started.is_set)
        control = getattr(dialog, button)
        assert not control.isEnabled()
        assert "checking the recovery entry" in control.toolTip()
        getattr(dialog, command)(*arguments)
        assert "checking the recovery entry" in dialog.status.text()
        assert opened == []
    finally:
        releases.set()
        qtbot.waitUntil(lambda: not dialog.busy)
    assert control.isEnabled()
    assert "checking the recovery entry" not in control.toolTip()
    dialog.close()


def test_assistant_send_explains_a_pending_answer_and_recovers(qtbot: Any) -> None:
    from beatneat.application.assistant_setup import Readiness
    from beatneat.ui.assistant_panel import AssistantPanel

    panel = AssistantPanel()
    qtbot.addWidget(panel)
    questions: list[str] = []
    panel.send_requested.connect(questions.append)
    panel.set_setup(Readiness("ready", "", ""))
    panel.input.setPlainText("Where are my scanned tracks?")
    panel.set_busy(True)

    assert not panel.send_button.isEnabled()
    assert "the Assistant's answer" in panel.send_button.toolTip()
    panel._send()
    assert "the Assistant's answer" in panel.banner_text.text()
    assert questions == []

    panel.set_busy(False)
    assert panel.send_button.isEnabled()
    panel.send_button.click()
    assert questions == ["Where are my scanned tracks?"]


@pytest.mark.parametrize(
    ("command", "button"),
    (("_search", "search"), ("_preview", "preview"), ("_apply", "apply"), ("_undo", "undo")),
)
def test_artist_image_commands_explain_a_held_search(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, command: str, button: str
) -> None:
    from pathlib import Path

    from beatneat.ui import artist_images_dialog

    def never_confirm(*_args: object, **_options: object) -> bool:
        pytest.fail("A held worker must prevent a write confirmation.")

    monkeypatch.setattr(artist_images_dialog, "confirm_write", never_confirm)
    dialog = artist_images_dialog.ArtistImagesDialog(
        lambda: pytest.fail("No provider or write should be reached."),
        Path("invented-song.flac"),
        write_blocker=lambda: None,
    )
    qtbot.addWidget(dialog)
    started, release = Event(), Event()

    def hold(_progress: object) -> None:
        started.set()
        if not release.wait(5):
            raise RuntimeError("The synthetic artist search did not finish.")

    assert dialog._runner.start(artist_images_dialog._DISCOVER, hold)
    monkeypatch.setattr(
        dialog, "_selected", lambda: {"selection_id": "fixture", "save_allowed": True}
    )
    dialog._review = {"confirmation_id": "fixture"}
    dialog._receipt = {"operation_id": "fixture"}
    dialog._buttons()
    try:
        qtbot.waitUntil(started.is_set)
        control = getattr(dialog, button)
        assert not control.isEnabled()
        assert "artist image search" in control.toolTip()
        getattr(dialog, command)()
        assert "artist image search" in dialog.status.text()
    finally:
        release.set()
        qtbot.waitUntil(lambda: not dialog._runner.busy)
    assert control.isEnabled()


@pytest.mark.parametrize(
    ("command", "button"),
    (
        ("_preview", "preview_button"),
        ("_write", "write_button"),
        ("_check", "check_button"),
        ("_undo", "undo_button"),
    ),
)
def test_sidecar_commands_explain_a_held_preview(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, command: str, button: str
) -> None:
    from pathlib import Path

    from beatneat.ui import plex_nfo_dialog
    from beatneat.ui.write_confirmation import WriteConfirmationSpec

    def never_confirm(*_args: object, **_options: object) -> bool:
        pytest.fail("A held preview must prevent a second command.")

    monkeypatch.setattr(plex_nfo_dialog, "confirm_write", never_confirm)
    operation_id = "synthetic" if command in {"_check", "_undo"} else None
    dialog = plex_nfo_dialog.PlexNfoDialog(
        lambda: pytest.fail("No server or write should be reached."),
        Path("invented-song.flac"),
        write_blocker=lambda: None,
        operation_id=operation_id,
    )
    qtbot.addWidget(dialog)
    if command == "_write":
        dialog._reviewed = ("fixture", WriteConfirmationSpec("Fixture", "Fixture", (), ()))
    started, release = Event(), Event()

    def hold(_progress: object) -> None:
        started.set()
        if not release.wait(5):
            raise RuntimeError("The synthetic sidecar preview did not finish.")

    assert dialog._runner.start(plex_nfo_dialog._PREVIEW, hold)
    try:
        qtbot.waitUntil(started.is_set)
        control = getattr(dialog, button)
        assert not control.isEnabled()
        assert "the sidecar preview" in control.toolTip()
        getattr(dialog, command)()
        assert "the sidecar preview" in dialog.status.text()
    finally:
        release.set()
        qtbot.waitUntil(lambda: not dialog._runner.busy)
    assert control.isEnabled()


def test_integrity_start_explains_a_held_check_and_can_restart(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.integrity_check_page import SELECTED, IntegrityCheckPage
    from beatneat.ui.integrity_recheck import IntegrityRecheck

    recheck = IntegrityRecheck(lambda: pytest.fail("No service should be reached."))
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    page = IntegrityCheckPage(recheck, factory)
    qtbot.addWidget(page)
    page.set_scope(SELECTED, (tmp_path / "synthetic.mp3",), 1)
    activated: list[object] = []
    monkeypatch.setattr(recheck.run_job, "start_or_continue", lambda *args: activated.append(args))
    running = True
    monkeypatch.setattr(IntegrityCheckPage, "running", property(lambda _: running))
    page._update()
    assert not page.start_button.isEnabled()
    held = page.start_button.toolTip()
    assert "checking the files" in held
    page.press_check()
    assert page.outcome.message_label.text() == held
    assert activated == []

    running = False
    page._update()
    assert page.start_button.isEnabled()
    page.start_button.click()
    qtbot.waitUntil(lambda: len(activated) == 1, timeout=10_000)
    page.shutdown()


def test_folder_artwork_shortcut_explains_a_held_audit(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.folder_art_panel import FolderArtworkPanel
    from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
    from beatneat.ui.tool_run import AuditOutcome, ToolRunPage

    monkeypatch.setattr(FolderArtworkPanel, "_load_history", lambda _panel: None)
    started, release = Event(), Event()

    class HeldAudit(FolderArtworkTool):
        def audit(self, *_args: Any, **_kwargs: Any) -> AuditOutcome:
            started.set()
            if not release.wait(10):
                raise RuntimeError("The held folder artwork audit never finished.")
            return AuditOutcome((), "No findings", "Read-only", 0)

    page = ToolRunPage(object)
    qtbot.addWidget(page)
    page.open_tool(HeldAudit(), last_audit=None)
    page.show()
    panel = page.picture_panel
    assert isinstance(panel, FolderArtworkPanel)
    opened: list[bool] = []

    page.audit()
    try:
        qtbot.waitUntil(started.is_set)
        panel._shortcut(lambda: opened.append(True))
        assert panel.reason.text() == "Available when the check ends."
        assert not opened
    finally:
        release.set()
        qtbot.waitUntil(lambda: not page.busy)

    panel._shortcut(lambda: opened.append(True))
    assert opened == [True]


def test_research_counts_its_tracks_before_it_can_start(qtbot: Any, tmp_path: Any) -> None:
    """0.9.9: the page says it is counting; Research appears with the number of tracks. A count
    of an earlier choice that comes back late is not shown."""

    from beatneat.application.research_outcomes import ResearchScope
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.research_page import CHOSEN, NEW

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    controller = window.identification_controller
    page = window.research_workspace
    controller._scope_kind = CHOSEN
    page.set_scope(CHOSEN, None)
    assert page.summary.headline_label.text() == "Counting the tracks…"
    assert page.research_button.isHidden()
    obsolete = ResearchScope((tmp_path / "obsolete.flac",))
    controller._research_scope_ready("research_scope", (NEW, obsolete))
    assert page.research_button.isHidden()
    controller._research_scope_ready("research_scope", (CHOSEN, obsolete))
    assert not page.research_button.isHidden() and page.research_button.isEnabled()
    assert page.research_button.text() == "Research 1 track"


def test_recognition_preview_reports_the_pending_evidence_read(qtbot: Any, tmp_path: Any) -> None:
    from types import SimpleNamespace

    from beatneat.ui.recognition_review import RecognitionReviewDialog

    parent = QWidget()
    qtbot.addWidget(parent)
    started, release = Event(), Event()

    def evidence(_path: Any) -> None:
        started.set()
        if not release.wait(5):
            raise RuntimeError("The synthetic evidence read did not finish.")

    prepared: list[Any] = []
    pilot = SimpleNamespace(
        read_evidence=evidence,
        prepare=lambda *args, **kwargs: prepared.append((args, kwargs)),
    )
    dialog = RecognitionReviewDialog(parent, pilot, tmp_path / "invented-song.flac")
    try:
        qtbot.waitUntil(started.is_set)
        assert not dialog.prepare.isEnabled()
        assert "saved recognition evidence" in dialog.prepare.toolTip()
        dialog._prepare()
        assert "saved recognition evidence" in dialog.status.text()
        assert not prepared
    finally:
        release.set()
        qtbot.waitUntil(lambda: not dialog._runner.busy)
    assert dialog.prepare.isEnabled()
    dialog.prepare.click()
    qtbot.waitUntil(lambda: bool(prepared) and not dialog._runner.busy)
    dialog.close()


def _cover_page(qtbot: Any, title: str = "Album") -> tuple[Any, Any, Any]:
    """Write a cover with one made-up track: its page, its cards and the album's card."""

    from pathlib import Path

    from beatneat.ui.tool_run import ToolRunPage
    from beatneat.ui.write_cover_cards import CoverCards
    from beatneat.ui.write_cover_page import AuditedCover, WriteCoverTool

    page = ToolRunPage(object)
    qtbot.addWidget(page)
    tool = WriteCoverTool(UserSettings(), object)
    page.open_tool(tool, last_audit=None)
    panel = page.picture_panel
    assert isinstance(panel, CoverCards)
    track = AuditedCover(Path("synthetic.flac"), "Song", title, "captured-album")
    page.update_review_rows(tool._review_rows([track], shared=False))
    return page, panel, panel.cards["captured-album"]


def test_write_cover_explains_why_a_cover_has_to_wait_for_the_running_read(qtbot: Any) -> None:
    _page, _panel, card = _cover_page(qtbot)
    sources = card.sources
    assert sources is not None
    started, release = Event(), Event()

    def hold(_progress: object) -> None:
        started.set()
        if not release.wait(5):
            raise RuntimeError("The synthetic cover search did not finish.")

    sources._start("search", "Searching", hold)
    try:
        qtbot.waitUntil(started.is_set)
        assert not sources.use.isEnabled()
        assert "the cover search" in sources.use.toolTip()
        assert not sources.picker.isEnabled() and sources.stop.isEnabled()
        sources.review()
        assert "the cover search" in sources.status.text()
    finally:
        release.set()
        qtbot.waitUntil(lambda: not sources._runner.busy)
    assert sources.use.isEnabled() and sources.picker.isEnabled()


@pytest.mark.parametrize("command", ("stop_writer_takeover", "_drain_writer_takeover_now"))
def test_writer_commands_report_when_takeover_already_ended(
    qtbot: Any, tmp_path: Any, command: str
) -> None:
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)

    getattr(window.writer_lease_controller, command)()

    assert window.status_label.text() == "There is no request to take over writing in progress."


def test_open_in_review_explains_a_resolved_recovery_entry(qtbot: Any) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    opened: list[list[str]] = []
    dialog = RecoveryCheckDialog(parent, ["synthetic"], open_in_review=opened.append)
    dialog.check = {
        "marked_resolved": True,
        "paths": [{"path": "synthetic.mp3"}],
    }

    dialog._review()

    assert dialog.status.text() == "This recovery entry is already resolved."
    assert not opened


def test_a_chosen_cover_goes_to_the_album_it_was_chosen_for(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.write_cover_page import ReviewedCover

    page, _panel, card = _cover_page(qtbot)
    assigned: list[str] = []
    monkeypatch.setattr(
        page.adapter, "assign", lambda group, _cover, *, shared: assigned.append(group)
    )
    assert card.sources is not None
    page.table.clearSelection()  # what the person looks at now does not matter

    card.sources.chosen.emit(ReviewedCover({}, (1, 1), "fixture", b"", "test cover"))

    assert assigned == ["captured-album"]
