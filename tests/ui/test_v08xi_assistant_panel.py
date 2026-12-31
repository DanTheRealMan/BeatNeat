"""The Assistant side panel in the main window: setup, privacy, questions with a fake provider,
the propose path, links, Settings rows and shutdown. No real AI provider, network or keyring:
the providers are scripted fakes and the keys live in memory (``isolate_assistant_keys``)."""

from __future__ import annotations

import dataclasses
import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from beatneat.application import assistant_setup
from beatneat.application.assistant_setup import MemoryAssistantKeys
from beatneat.application.assistant_tools import (
    PROPOSE_TOOL,
    ProposalCheck,
    ProposalOutcome,
    ProposalRequest,
)
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.ui_state_repository import AssistantPrivacyRepository
from beatneat.domain.assistant import AssistantError, ProviderReply, TokenUsage, ToolCall
from beatneat.providers.assistant_clients import ProviderRequest
from beatneat.ui import review_apply_controller
from beatneat.ui.assistant_panel import AssistantPanel, ProposalCard
from beatneat.ui.help_panel import PANEL_WIDTH
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

FAKE_KEY = "sk-ant-test-0000000000000000"


class ScriptedProvider:
    provider_id = "claude"
    model = "claude-sonnet-5-5"

    def __init__(self, *replies: ProviderReply | AssistantError) -> None:
        self.replies = list(replies)
        self.requests: list[ProviderRequest] = []

    def send(
        self, request: ProviderRequest, *, is_cancelled: Callable[[], bool] | None = None
    ) -> ProviderReply:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, AssistantError):
            raise reply
        return reply


def answer(text: str) -> ProviderReply:
    return ProviderReply(text=text, usage=TokenUsage(input_tokens=1200, output_tokens=30))


def tools(*calls: ToolCall) -> ProviderReply:
    return ProviderReply(
        text="", tool_calls=calls, stop="tool_use", usage=TokenUsage(input_tokens=900)
    )


def _window(qtbot: Any, database: Path, settings: UserSettings | None = None) -> MainWindow:
    session_factory = create_session_factory(create_database(database))
    if settings is not None:
        with session_factory() as session:
            UserSettingsRepository(session).save(settings)
            session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    return window


@pytest.fixture
def keys() -> MemoryAssistantKeys:
    store = assistant_setup.key_store_factory()
    assert isinstance(store, MemoryAssistantKeys)
    return store


@pytest.fixture
def seeded_database(tmp_path: Path) -> Path:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-assistant-panel")
    return seeded.app_paths.database_path


def _ready(qtbot: Any, database: Path, keys: MemoryAssistantKeys, **changes: Any) -> MainWindow:
    keys.keys["claude"] = FAKE_KEY
    window = _window(qtbot, database, UserSettings(assistant_provider="claude", **changes))
    window.assistant_hooks.toggle_assistant()
    panel = window.assistant_panel
    assert panel.setup_title.text() == "Confirm what is sent"
    panel.setup_button.click()
    assert panel.ready
    return window


def _ask(qtbot: Any, window: MainWindow, provider: ScriptedProvider, question: str) -> None:
    window.assistant._provider_factory = lambda _settings, _key: provider
    window.assistant_panel.input.setPlainText(question)
    window.assistant_panel.send_button.click()
    # The worker is done before its queued result reaches the GUI thread; the panel stops being
    # busy only in that slot, after it showed the answer (Linux CI read the panel in between).
    qtbot.waitUntil(
        lambda: not window.assistant.busy and not window.assistant_panel.busy, timeout=20_000
    )
    # That slot adds the answer's bubble to the visible panel, and Qt shows a widget added to a
    # visible layout by a queued call (QLayout::addChildWidget), one event-loop pass later: Linux
    # CI again read the labels (filtered by isVisible) in between, in 0.8.17's run.
    qtbot.wait(100)


def _close(window: MainWindow) -> None:
    window.close()
    QApplication.processEvents()


# ---- the shell ----------------------------------------------------------------------------------


def test_the_button_the_shortcut_and_one_side_panel_at_a_time(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path / "inventory.sqlite3")
    button = window.top_bar.assistant_button
    assert button.objectName() == "assistantButton"
    assert button.isVisible() and button.text() == "Assistant"
    layout = window.top_bar.layout()
    assert layout.indexOf(button) + 1 == layout.indexOf(window.top_bar.help_button)
    assert any(
        shortcut.key().toString() == "Ctrl+Shift+A" for shortcut in window.findChildren(QShortcut)
    )

    button.click()
    panel = window.assistant_panel
    assert panel.isVisible() and button.isChecked()
    assert panel.width() == PANEL_WIDTH
    assert panel.setup_title.text() == "Choose who answers"
    assert panel.sees_label.text().startswith("Sees: Home.")
    assert not panel.input.isEnabled() and not panel.send_button.isEnabled()

    window.guidance.toggle_help()
    assert window.help_panel.isVisible() and panel.isHidden() and not button.isChecked()
    window.assistant_hooks.toggle_assistant()
    assert panel.isVisible() and window.help_panel.isHidden()
    qtbot.keyClick(panel.setup_button, Qt.Key.Key_Escape)
    assert panel.isHidden()
    _close(window)


def test_switched_off_and_safe_mode(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path / "off.sqlite3", UserSettings(assistant_enabled=False))
    assert window.top_bar.assistant_button.isHidden()
    window.assistant_hooks.toggle_assistant()
    assert window.assistant_panel.isHidden()
    _close(window)

    other = _window(qtbot, tmp_path / "safe.sqlite3", UserSettings(assistant_provider="ollama"))
    other.set_safe_mode(True)
    other.assistant_hooks.toggle_assistant()
    assert other.assistant_panel.setup_title.text() == "Not available in Safe Mode"
    assert not other.assistant_panel.setup_button.isVisible()
    _close(other)


# ---- setup and privacy --------------------------------------------------------------------------


def test_a_key_then_one_privacy_confirmation_before_anything_is_sent(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys
) -> None:
    database = tmp_path / "inventory.sqlite3"
    window = _window(qtbot, database, UserSettings(assistant_provider="claude"))
    window.assistant_hooks.toggle_assistant()
    panel = window.assistant_panel
    assert panel.setup_title.text() == "Store your API key"

    asked: list[str] = []

    def secret(_parent: QWidget, provider: str) -> tuple[str, bool]:
        asked.append(provider)
        return FAKE_KEY, True

    window.assistant.ask_secret = secret
    panel.setup_button.click()
    assert asked == ["claude"]
    assert keys.keys == {"claude": FAKE_KEY}
    assert panel.setup_title.text() == "Confirm what is sent"
    assert "api.anthropic.com" in panel.setup_body.text()
    assert "folder paths hidden" in panel.setup_body.text()
    panel.setup_button.click()
    assert panel.ready and panel.input.isEnabled()
    assert "folder paths hidden" in panel.privacy_label.text()

    with window._session_factory() as session:
        consent = AssistantPrivacyRepository(session).load()
    assert consent is not None and (consent.provider, consent.privacy) == ("claude", "tags")
    # The key is in the credential store only: never in settings or a profile.
    assert FAKE_KEY not in json.dumps(window._user_settings.model_dump(mode="json"))
    target = tmp_path / "profile.json"
    SettingsProfileService().export(window._user_settings, target)
    assert FAKE_KEY not in target.read_text(encoding="utf-8")
    _close(window)

    # A new window remembers the confirmation; a different privacy level asks again.
    again = _window(qtbot, database)
    again.assistant_hooks.toggle_assistant()
    assert again.assistant_panel.ready
    controls = again.settings_controls.assistant_settings
    controls.privacy.setCurrentIndex(controls.privacy.findData("tags_and_paths"))
    again.save_settings()
    panel = again.assistant_panel
    assert panel.setup_title.text() == "Confirm what is sent"
    assert "file and folder names" in panel.setup_body.text()
    panel.setup_button.click()
    assert panel.ready
    controls.full_folder_paths.setChecked(True)
    again.save_settings()
    assert panel.setup_title.text() == "Confirm what is sent"
    assert "full folder paths" in panel.setup_body.text()
    panel.setup_button.click()
    assert panel.ready
    with again._session_factory() as session:
        consent = AssistantPrivacyRepository(session).load()
    assert consent is not None and consent.privacy == "tags_and_full_paths"
    _close(again)


# ---- questions ----------------------------------------------------------------------------------


def test_a_question_reads_the_library_and_shows_what_it_read(
    qtbot: Any, seeded_database: Path, keys: MemoryAssistantKeys
) -> None:
    window = _ready(qtbot, seeded_database, keys)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_page.inventory_table.selectRow(0)
    # What it sees follows the selection while the panel is open.
    assert window.assistant_panel.sees_label.text().startswith("Sees: Library · 1 selected track.")
    provider = ScriptedProvider(
        tools(ToolCall("c1", "library_albums", {"covers": "any"})),
        answer("You have 1 album, and it has a cover."),
    )

    _ask(qtbot, window, provider, "Which of my albums have no cover?")

    panel = window.assistant_panel
    texts = [label.text() for label in panel.messages.findChildren(QLabel) if label.isVisible()]
    assert "Which of my albums have no cover?" in texts
    assert "You have 1 album, and it has a cover." in texts
    assert "Read: albums" in texts
    assert "this chat: 2,130 tokens" in panel.privacy_label.text()
    links = [
        button.text() for button in panel.messages.findChildren(QPushButton, "assistantResultLink")
    ]
    assert links == ["Show the 1 album in Library"]
    # What was sent: the context and the album list, never a path.
    first = provider.requests[0].messages[0].text
    assert "<context>" in first and '"workspace":"Library"' in first
    assert "Synthetic Source" in first
    sent = json.dumps([message.text for message in provider.requests[1].messages])
    sent += provider.requests[1].messages[-1].tool_results[0].content
    assert "Synthetic Source Album" in sent
    assert ".mp3" not in sent and "media" not in sent
    assert panel.input.toPlainText() == ""

    # The link shows exactly those tracks in Library; Clear filters ends it.
    window.navigation.setCurrentRow(Workspace.HOME)
    next(iter(panel.messages.findChildren(QPushButton, "assistantResultLink"))).click()
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.inventory_model.rowCount() == 1
    assert "from the Assistant" in window.library_page.inventory_filter_count.text()
    window.library_page.clear_inventory_filters_button.click()
    assert "from the Assistant" not in window.library_page.inventory_filter_count.text()
    _close(window)


def test_prepared_apply_can_only_write_after_the_window_confirms(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-assistant-preview")
    path = seeded.source_path
    original = path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(path, seeded.candidate_id)
    finally:
        service.close()

    window = _ready(
        qtbot,
        seeded.app_paths.database_path,
        keys,
        backup_directory=str(seeded.backup_directory),
        apply_changes_immediately=True,
    )
    confirmations = iter((False, True))
    reviewed = []

    def confirm(_parent: Any, spec: Any, **_options: object) -> bool:
        reviewed.append(spec)
        return next(confirmations)

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    provider = ScriptedProvider(
        tools(ToolCall("find", "library_search", {"limit": 1})),
        tools(ToolCall("preview", "prepare_apply_preview", {"track": "t1"})),
        answer("The preview is ready."),
    )
    try:
        _ask(qtbot, window, provider, "Prepare the approved tag changes")
        button = window.assistant_panel.messages.findChild(
            QPushButton, "assistantReviewApplyPreviewButton"
        )
        assert button is not None, provider.requests[-1].messages[-1].tool_results
        assert path.read_bytes() == original
        assert reviewed == []
        result = provider.requests[-1].messages[-1].tool_results[0].content
        assert seeded.candidate_id not in result and path.name not in result

        button.click()
        assert len(reviewed) == 1
        assert str(path) == reviewed[0].scope
        assert path.read_bytes() == original
        button.click()
        assert len(reviewed) == 2
        assert not button.isEnabled()
        qtbot.waitUntil(lambda: not window.review_apply_controller.busy(), timeout=20_000)
        assert path.read_bytes() != original
        assert [item for item in seeded.media_directory.iterdir() if item.suffix == ".mp3"] == [
            path
        ]
    finally:
        _close(window)


def test_errors_are_banners_and_stop_is_a_note(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys
) -> None:
    window = _ready(qtbot, tmp_path / "inventory.sqlite3", keys)
    _ask(
        qtbot,
        window,
        ScriptedProvider(AssistantError("busy", "Claude is busy. Nothing was retried.")),
        "Hello?",
    )
    panel = window.assistant_panel
    assert panel.banner_message == "Claude is busy. Nothing was retried."
    assert panel.send_button.isEnabled()
    assert window.assistant._chat is not None and window.assistant._chat.messages == ()

    window.assistant.new_chat()
    _ask(
        qtbot,
        window,
        ScriptedProvider(AssistantError("cancelled", "Stopped. Nothing more was sent.")),
        "Again",
    )
    notes = panel.messages.findChildren(QLabel, "assistantStoppedNote")
    assert [note.text() for note in notes] == ["Stopped. Nothing more was sent."]
    assert panel.banner_message == ""
    _close(window)


def test_stop_cancels_a_running_question(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys
) -> None:
    window = _ready(qtbot, tmp_path / "inventory.sqlite3", keys)
    started: list[bool] = []

    class Waiting:
        provider_id = "claude"
        model = "claude-sonnet-5-5"

        def send(
            self, request: ProviderRequest, *, is_cancelled: Callable[[], bool] | None = None
        ) -> ProviderReply:
            started.append(True)
            assert is_cancelled is not None
            while not is_cancelled():
                time.sleep(0.01)
            raise AssistantError("cancelled", "Stopped. Nothing more was sent.")

    window.assistant._provider_factory = lambda _settings, _key: Waiting()
    window.assistant_panel.input.setPlainText("Slow question")
    window.assistant_panel.send_button.click()
    qtbot.waitUntil(lambda: bool(started), timeout=10_000)
    assert window.assistant_panel.stop_button.isVisible()
    window.assistant_panel.stop_button.click()
    qtbot.waitUntil(
        lambda: not window.assistant.busy and not window.assistant_panel.busy, timeout=10_000
    )
    assert window.assistant_panel.stop_button.isHidden()
    _close(window)


def test_stop_frees_the_assistant_when_a_reply_never_arrives(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys
) -> None:
    window = _ready(qtbot, tmp_path / "inventory.sqlite3", keys)
    started, release, returned = threading.Event(), threading.Event(), threading.Event()

    class Waiting:
        provider_id = "claude"
        model = "example"

        def send(self, request: ProviderRequest, **options: Any) -> ProviderReply:
            started.set()
            release.wait(12)
            returned.set()
            return answer("Late reply")

    panel = window.assistant_panel
    window.assistant._provider_factory = lambda *_: Waiting()
    try:
        panel.input.setPlainText("Slow question")
        panel.send_button.click()
        qtbot.waitUntil(started.is_set)
        pending = panel.findChild(QLabel, "assistantPendingText")
        qtbot.waitUntil(lambda: "seconds" in pending.text(), timeout=2900)
        panel.stop_button.click()
        qtbot.waitUntil(lambda: not window.assistant.busy and not panel.busy, timeout=1900)
        assert not returned.is_set()
        assert panel.findChild(QLabel, "assistantStoppedNote") is not None
    finally:
        release.set()
        qtbot.waitUntil(returned.is_set)
        qtbot.wait(100)
        _close(window)


class _Research:
    """Stands in for the window's research checks and start; records every start."""

    def __init__(self, window: MainWindow, *, refuse_start: str = "") -> None:
        self.window = window
        self.checked: list[ProposalRequest] = []
        self.started: list[ProposalRequest] = []
        self.refuse_start = refuse_start

    def check(self, request: ProposalRequest) -> ProposalCheck:
        self.checked.append(request)
        return ProposalCheck(True, "", len(request.paths))

    def start(self, request: ProposalRequest) -> ProposalOutcome:
        if self.refuse_start:
            return ProposalOutcome(False, self.refuse_start)
        self.started.append(request)
        self.window.assistant_hooks._assistant_research_paths = request.paths
        return ProposalOutcome(True, "Deep Research started.")

    def install(self) -> None:
        self.window.assistant.host = dataclasses.replace(
            self.window.assistant.host,
            check_research=self.check,
            start_research=self.start,
            waiting_in_review=lambda paths: len(paths),
        )


def _offer(qtbot: Any, window: MainWindow, reason: str = "Find its album.") -> ProposalCard:
    provider = ScriptedProvider(
        tools(ToolCall("c1", "library_search", {"text": "synthetic"})),
        tools(ToolCall("c2", PROPOSE_TOOL, {"tracks": ["t1"], "reason": reason})),
        answer("I can research that track for you: start Deep Research below."),
    )
    _ask(qtbot, window, provider, "Fix that album")
    # The model was told the offer has not started.
    told = provider.requests[2].messages[-1].tool_results[0].content
    assert "not started yet" in told
    cards = window.assistant_panel.messages.findChildren(ProposalCard, "assistantProposalCard")
    return cards[-1]


def test_nothing_starts_without_the_users_click(
    qtbot: Any, seeded_database: Path, keys: MemoryAssistantKeys
) -> None:
    window = _ready(qtbot, seeded_database, keys)
    research = _Research(window)
    research.install()

    card = _offer(qtbot, window)

    assert len(research.checked) == 1
    assert research.started == []  # offered, not started
    assert window._identification_thread is None
    assert card.offered
    assert card.title.text() == "Prepare proposals for 1 track with Deep Research?"
    assert card.start_button.isVisible() and card.start_button.text() == "Start Deep Research"
    assert card.decline_button.isVisible() and card.decline_button.text() == "Not now"
    assert card.review_button.isHidden()
    assert card.status.text().startswith("Nothing has started.")
    panel = window.assistant_panel
    activity = [label.text() for label in panel.messages.findChildren(QLabel, "assistantActivity")]
    assert activity == ["Read: library search · Offered Deep Research of 1 track (not started)"]
    assert window.assistant.offer is not None

    # The click starts it; the card follows the research to its end.
    card.start_button.click()
    assert len(research.started) == 1
    assert research.started[0].paths[0].endswith("Synthetic Source.mp3")
    assert card.state == "started" and card.title.text() == "Deep Research of 1 track started"
    assert card.status.text().startswith("Researching")
    assert not card.start_button.isVisible() and card.review_button.isVisible()
    assert window.assistant.offer is None
    # A second click cannot start it again.
    assert window.assistant.start_offer(card) is False
    assert len(research.started) == 1
    window.assistant.research_finished(research.started[0].paths)
    assert card.status.text().startswith("Prepared: 1 proposal in Review")
    card.review_button.click()
    assert window.current_workspace() == Workspace.REVIEW
    _close(window)


def test_not_now_ends_the_offer_and_a_newer_offer_or_a_new_chat_expires_it(
    qtbot: Any, seeded_database: Path, keys: MemoryAssistantKeys
) -> None:
    window = _ready(qtbot, seeded_database, keys)
    research = _Research(window)
    research.install()

    declined = _offer(qtbot, window, "First.")
    declined.decline_button.click()
    assert declined.state == "declined" and declined.status.text() == "Not started."
    assert not declined.start_button.isVisible()
    assert window.assistant.offer is None
    assert window.assistant.start_offer(declined) is False

    window.assistant.new_chat()
    expired_by_chat = _offer(qtbot, window, "Second.")
    window.assistant.new_chat()
    assert window.assistant.offer is None
    assert window.assistant.start_offer(expired_by_chat) is False
    newer_first = _offer(qtbot, window, "Third.")
    window.assistant._chat = None  # the next question starts its own scripted chat
    replacing = _offer(qtbot, window, "Fourth.")
    assert newer_first.state == "expired"
    assert newer_first.status.text() == "Not started: a newer offer replaced this one."
    assert not newer_first.start_button.isVisible()
    assert window.assistant.start_offer(newer_first) is False
    assert window.assistant.offer is not None and window.assistant.offer.reason == "Fourth."
    assert replacing.offered
    # A new chat ends the offer.
    window.assistant.new_chat()
    assert window.assistant.offer is None
    assert window.assistant.start_offer(replacing) is False
    assert research.started == []
    _close(window)


def test_the_click_checks_again_and_shows_a_refusal(
    qtbot: Any, seeded_database: Path, keys: MemoryAssistantKeys
) -> None:
    window = _ready(qtbot, seeded_database, keys)
    research = _Research(window, refuse_start="Another job is running in the window.")
    research.install()
    card = _offer(qtbot, window)

    card.start_button.click()

    assert research.started == []
    assert card.offered
    assert card.status.text() == "Not started: Another job is running in the window."
    assert card.start_button.isVisible()
    # Once the state allows it, the same offer starts.
    research.refuse_start = ""
    card.start_button.click()
    assert len(research.started) == 1 and card.state == "started"
    _close(window)


def test_an_offer_the_window_refuses_is_not_shown(
    qtbot: Any, seeded_database: Path, keys: MemoryAssistantKeys
) -> None:
    window = _ready(qtbot, seeded_database, keys, online_lookup_enabled=False)
    provider = ScriptedProvider(
        tools(ToolCall("c1", "library_search", {"text": "synthetic"})),
        tools(ToolCall("c2", PROPOSE_TOOL, {"tracks": ["t1"], "reason": "x"})),
        answer("Deep Research needs online lookup first."),
    )
    _ask(qtbot, window, provider, "Fix that album")
    told = json.loads(provider.requests[2].messages[-1].tool_results[0].content)
    assert told["status"] == "not_offered" and "Network privacy" in told["message"]
    assert window.assistant_panel.messages.findChildren(ProposalCard) == []
    assert window.assistant.offer is None
    _close(window)


def test_the_real_research_checks_refuse_plainly(
    qtbot: Any, seeded_database: Path, keys: MemoryAssistantKeys
) -> None:
    window = _window(qtbot, seeded_database, UserSettings(online_lookup_enabled=False))
    request = ProposalRequest(paths=("C:/nowhere.mp3",), reason="x")
    check = window.assistant_hooks.check_assistant_research(request)
    assert not check.allowed and "Network privacy" in check.message
    outcome = window.assistant_hooks.start_assistant_research(request)
    assert not outcome.started and "Network privacy" in outcome.message
    window.set_safe_mode(True)
    assert "Safe Mode" in window.assistant_hooks.check_assistant_research(request).message
    assert "Safe Mode" in window.assistant_hooks.start_assistant_research(request).message
    assert window._identification_thread is None
    _close(window)


def test_a_new_provider_starts_a_new_chat(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys
) -> None:
    window = _ready(qtbot, tmp_path / "inventory.sqlite3", keys)
    _ask(qtbot, window, ScriptedProvider(answer("Hi.")), "Hello")
    assert window.assistant_panel.answers()
    window.settings_controls.assistant_settings.claude_model.setCurrentIndex(
        window.settings_controls.assistant_settings.claude_model.findData("claude-opus-5-5")
    )
    window.save_settings()
    assert window.assistant._chat is None
    assert window.assistant_panel.answers() == []
    assert "Opus 5.5" in window.assistant_panel.identity_button.text()
    _close(window)


def test_closing_the_window_cancels_a_running_question(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys
) -> None:
    window = _ready(qtbot, tmp_path / "inventory.sqlite3", keys)

    class Waiting:
        provider_id = "claude"
        model = "claude-sonnet-5-5"

        def send(
            self, request: ProviderRequest, *, is_cancelled: Callable[[], bool] | None = None
        ) -> ProviderReply:
            assert is_cancelled is not None
            while not is_cancelled():
                time.sleep(0.01)
            raise AssistantError("cancelled", "Stopped.")

    window.assistant._provider_factory = lambda _settings, _key: Waiting()
    window.assistant_panel.input.setPlainText("Slow")
    window.assistant_panel.send_button.click()
    assert window.assistant.busy
    window.close()
    assert window.assistant.cancellation.cancelled
    qtbot.waitUntil(lambda: not window.assistant.busy, timeout=10_000)
    assert window.assistant_panel.answers() == []
    QApplication.processEvents()


# ---- Settings -----------------------------------------------------------------------------------


def test_the_settings_rows_save_and_store_keys(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys
) -> None:
    window = _window(qtbot, tmp_path / "inventory.sqlite3")
    group = window.settings_controls.assistant_settings
    for name in (
        "assistantEnabledCheckBox",
        "assistantProviderComboBox",
        "assistantClaudeModelComboBox",
        "assistantModelEdit",
        "assistantEndpointEdit",
        "assistantPrivacyComboBox",
        "storeAssistantKeyButton",
        "removeAssistantKeyButton",
    ):
        assert window.findChild(QWidget, name) is not None, name
    assert not group.claude_model.isEnabled() and not group.store_key_button.isEnabled()

    group.provider.setCurrentIndex(group.provider.findData("ollama"))
    assert group.model.isEnabled() and group.endpoint.isEnabled()
    assert group.key_status.text() == "Not set"
    assert "Ollama takes no key." in group.key_status.toolTip()
    group.model.setText("llama3.1:8b")
    group.endpoint.setText("http://localhost:11434")
    window.save_settings()
    with window._session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert (saved.assistant_provider, saved.assistant_model) == ("ollama", "llama3.1:8b")
    assert saved.assistant_endpoint_url == "http://localhost:11434"

    group.endpoint.setText("http://192.0.2.10:11434")
    window.save_settings()
    assert window.settings_save_status.text().startswith("Not saved")
    group.endpoint.setText("")

    group.provider.setCurrentIndex(group.provider.findData("claude"))
    group.ask_secret = lambda _parent, _provider: ("short", True)
    group.store_key_button.click()
    assert keys.keys == {} and group.key_status.text() == "Not set"
    assert "not stored" in group.key_status.toolTip()
    group.ask_secret = lambda _parent, _provider: (FAKE_KEY, True)
    group.store_key_button.click()
    assert keys.keys == {"claude": FAKE_KEY}
    assert group.key_status.text() == "Set"
    assert "Claude" in group.key_status.toolTip()
    assert FAKE_KEY not in group.key_status.text()
    group.confirm_removal = lambda _parent, _provider: True
    group.remove_key_button.click()
    assert keys.keys == {}
    _close(window)


def test_the_panel_holds_at_small_and_large_text(qtbot: Any) -> None:
    from beatneat.ui.appearance import appearance_stylesheet

    application = QApplication.instance()
    assert isinstance(application, QApplication)
    previous = application.styleSheet()
    try:
        for size in ("small", "large"):
            application.setStyleSheet(appearance_stylesheet("midnight", size))
            panel = AssistantPanel()
            qtbot.addWidget(panel)
            panel.resize(PANEL_WIDTH, 800)
            panel.show()
            panel.set_identity("Claude · Claude Sonnet 5.5")
            panel.set_sees("Library · 3 selected tracks")
            panel.set_privacy("Sends titles, artists and albums; folder paths hidden")
            assert panel.minimumSizeHint().width() <= PANEL_WIDTH, size
            assert panel.send_button.geometry().right() <= panel.width(), size
            panel.close()
    finally:
        application.setStyleSheet(previous)


def test_assistant_cover_card_opens_the_pinned_image_and_only_confirm_writes(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys
) -> None:
    from PIL import Image

    from beatneat.audio.media import read_media_embedded_front_cover
    from beatneat.ui.write_cover_cards import CoverCards
    from beatneat.ui.write_cover_page import WriteCoverTool

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-assistant-cover")
    path = seeded.source_path
    cover = tmp_path / "reviewed.png"
    Image.new("RGB", (320, 320), "teal").save(cover)
    service = AutomationService.open(seeded.app_paths)
    try:
        decision = service.record_reviewer_decision(
            path, kind="cover", note="Reviewed artwork.", cover={"image_path": str(cover)}
        )
    finally:
        service.close()
    original = path.read_bytes()
    window = _ready(
        qtbot,
        seeded.app_paths.database_path,
        keys,
        backup_directory=str(seeded.backup_directory),
        backup_strategy="full_file",
        embed_artwork=True,
        apply_changes_immediately=True,
    )
    provider = ScriptedProvider(
        tools(ToolCall("find", "library_search", {"limit": 1})),
        tools(ToolCall("prepare", "prepare_review_cover_preview", {"track": "t1"})),
        answer("The cover is ready for review."),
    )
    try:
        _ask(qtbot, window, provider, "Prepare the saved Review cover")
        card = window.assistant_panel.messages.findChild(
            QPushButton, "assistantReviewCoverPreviewButton"
        )
        result = provider.requests[-1].messages[-1].tool_results[0].content
        assert card is not None, result
        assert str(decision["decision"]["id"]) not in result and cover.name not in result
        assert path.read_bytes() == original

        card.click()
        page = window.tools_workspace.run_page
        qtbot.waitUntil(lambda: not page.busy and page.apply_button.isEnabled())
        assert [row.payload.path for row in page.checked_rows()] == [path]
        panel = page.picture_panel
        assert isinstance(panel, CoverCards)
        (cover_card,) = panel.cards.values()
        # The Assistant's cover stands in the card, and no other one can be chosen.
        assert cover_card.new.covers and cover_card.sources is None
        assert not cover_card.choose.isEnabled()
        assert path.read_bytes() == original
        confirm = iter((False, True))
        specifications: list[Any] = []

        def check(_parent: QWidget, spec: Any) -> bool:
            specifications.append(spec)
            assert page._preview is not None
            assert page._preview.context.albums[0]["cohort_paths"] == [str(path)]
            return next(confirm)

        page._confirm = check
        page.apply_button.click()
        qtbot.waitUntil(lambda: not page.busy and len(specifications) == 1, timeout=20_000)
        assert path.read_bytes() == original
        page.apply_button.click()
        qtbot.waitUntil(lambda: not page.busy, timeout=20_000)
        assert len(specifications) == 2
        assert page._applied is not None, page.message_label.text()
        embedded = read_media_embedded_front_cover(path)
        assert embedded is not None and embedded.data == cover.read_bytes()
        tool = page.adapter
        assert isinstance(tool, WriteCoverTool)
        (operation,) = tool._pending_undo
        window._create_ui_automation_service().undo_artwork(operation)
        assert path.read_bytes() == original
        page.back_button.click()
    finally:
        _close(window)


def test_assistant_genre_card_requires_confirmation_and_writes_only_named_file(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v08xp2_genre_repair import _copy, _genre

    from beatneat.application.assistant_tools import AssistantContext, ContextTrack

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-assistant-genre")
    service = AutomationService.open(seeded.app_paths)
    try:
        named = _copy(service, seeded, "Named", "Rock Music")
        other = _copy(service, seeded, "Other", "Rock Music")
    finally:
        service.close()
    before = (named.read_bytes(), other.read_bytes())
    window = _ready(
        qtbot,
        seeded.app_paths.database_path,
        keys,
        backup_directory=str(seeded.backup_directory),
        apply_changes_immediately=True,
    )
    window.assistant.host = dataclasses.replace(
        window.assistant.host,
        context=lambda: AssistantContext("Library", (ContextTrack(str(named)),)),
    )
    confirmations = iter((False, True))
    reviewed: list[Any] = []

    def confirm(_parent: QWidget, spec: Any, **_options: object) -> bool:
        reviewed.append(spec)
        return next(confirmations)

    monkeypatch.setattr("beatneat.ui.genres_page.confirm_write", confirm)
    provider = ScriptedProvider(
        tools(ToolCall("prepare", "prepare_genre_repair_preview", {"tracks": ["t1"]})),
        answer("The genre repair is ready for review."),
    )
    try:
        _ask(qtbot, window, provider, "Prepare genre repair for this track")
        card = window.assistant_panel.messages.findChild(
            QPushButton, "assistantReviewGenrePreviewButton"
        )
        result = provider.requests[-1].messages[-1].tool_results[0].content
        assert card is not None, result
        assert named.name not in result and not reviewed
        assert (named.read_bytes(), other.read_bytes()) == before

        card.click()
        assert (named.read_bytes(), other.read_bytes()) == before
        (row,) = reviewed[0].rows
        assert str(named) in row.tooltip
        card.click()
        assert len(reviewed) == 2 and not card.isEnabled()
        qtbot.waitUntil(lambda: not window.tools_workspace.show_genres().running, timeout=20_000)
        assert _genre(named) == "Rock" and other.read_bytes() == before[1]
    finally:
        _close(window)


def test_assistant_duplicate_card_executes_only_its_named_preview_after_confirmation(
    qtbot: Any, tmp_path: Path, keys: MemoryAssistantKeys, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = "private-approved-swap"
    restored = str(tmp_path / "Restored.mp3")
    recycled = str(tmp_path / "Recycled.mp3")
    item = {
        "key": key,
        "state": "approved",
        "verdict": "swap",
        "keep": [{"path": restored, "restored": True}],
        "recycle": [{"path": recycled}],
    }
    document = {
        "confirmation_id": "private-confirmation",
        "group_keys": [key],
        "items": [item],
        "actionable_count": 1,
        "files_restored": 1,
        "files_removed": 1,
    }
    prepared: list[dict[str, Any]] = []
    executed: list[dict[str, Any]] = []
    reviewed: list[Any] = []
    confirmations = iter((False, True))

    def preview(_service: AutomationService, **kwargs: Any) -> dict[str, Any]:
        prepared.append(kwargs)
        return document

    def execute(_service: AutomationService, **kwargs: Any) -> dict[str, Any]:
        executed.append(kwargs)
        return {"files_restored": 1, "files_removed": 1}

    def confirm(_parent: QWidget, spec: Any, **_options: object) -> bool:
        reviewed.append(spec)
        return next(confirmations)

    monkeypatch.setattr(AutomationService, "preview_duplicates_reaudit", preview)
    monkeypatch.setattr(AutomationService, "execute_duplicates_reaudit", execute)
    monkeypatch.setattr(
        AutomationService,
        "duplicates_reaudit_proposals",
        lambda _service, **_kwargs: {"proposals": [item], "total": 1},
    )
    monkeypatch.setattr("beatneat.ui.duplicate_swaps_dialog.confirm_write", confirm)
    window = _ready(qtbot, tmp_path / "inventory.sqlite3", keys)
    provider = ScriptedProvider(
        tools(ToolCall("list", "approved_duplicate_swaps", {})),
        tools(ToolCall("prepare", "prepare_duplicate_reaudit_preview", {"swaps": ["d1"]})),
        answer("The approved swap is ready to review."),
    )
    try:
        _ask(qtbot, window, provider, "Preview this approved duplicate swap")
        card = window.assistant_panel.messages.findChild(
            QPushButton, "assistantReviewDuplicatePreviewButton"
        )
        result = provider.requests[-1].messages[-1].tool_results[0].content
        assert card is not None, result
        assert key not in result and document["confirmation_id"] not in result
        assert prepared == [{"approved": True, "group_keys": (key,)}]
        assert not reviewed and not executed

        card.click()
        assert not executed and len(reviewed) == 1
        assert {row.field for row in reviewed[0].rows} == {"Restored", "Removed from the Library"}
        card.click()
        qtbot.waitUntil(lambda: bool(executed), timeout=20_000)
        (request,) = executed
        assert request["approved"] is True
        assert request["group_keys"] == [key]
        assert request["confirmation_id"] == document["confirmation_id"]
        assert len(reviewed) == 2 and not card.isEnabled()
    finally:
        _close(window)
