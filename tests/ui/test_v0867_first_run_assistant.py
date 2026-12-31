"""The first start's Assistant step, and when the guide opens by itself (0.8.67)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from beatneat.application import assistant_setup, assistant_trial
from beatneat.application.assistant_setup import Consent, MemoryAssistantKeys
from beatneat.application.assistant_trial import AssistantChoice, Trial
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.ui_state_repository import FirstStartRepository
from beatneat.providers import local_ai
from beatneat.providers.local_ai import LocalModel, LocalProgram
from beatneat.ui.app import guide_waits
from beatneat.ui.first_run import ASSISTANT_STEP, FirstRunDialog
from beatneat.ui.first_run_assistant import AssistantStep
from beatneat.ui.main_window import MainWindow

KEY = "sk-synthetic-0123456789"
OLLAMA = LocalProgram(
    "ollama",
    "ready",
    (
        LocalModel("qwen3:8b", "qwen3:8b", 5_200_000_000),
        LocalModel("llama3.1:8b", "llama3.1:8b", 4_900_000_000),
    ),
)
LM_STUDIO = LocalProgram(
    "lm_studio", "ready", (LocalModel("google/gemma-4-e4b", "Gemma 4 E4B", 1, loaded=True),)
)


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def window(qtbot: Any, session_factory: SessionFactory) -> MainWindow:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    return window


class Guide:
    """The open guide at its Assistant step, with what this computer and the service answer."""

    def __init__(self, qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> None:
        self.qtbot, self.window = qtbot, window
        self.programs: tuple[LocalProgram, ...] = ()
        self.answer: Trial | Callable[[], Trial] = Trial("works")
        self.asked: list[AssistantChoice] = []
        monkeypatch.setattr(local_ai, "find_local_ai", lambda: self.programs)
        monkeypatch.setattr(assistant_trial, "try_assistant", self._try)

    def _try(self, _settings: Any, choice: AssistantChoice, **_more: Any) -> Trial:
        self.asked.append(choice)
        return self.answer() if callable(self.answer) else self.answer

    def open(self, *programs: LocalProgram) -> AssistantStep:
        self.programs = programs
        dialog = self.window.guidance.show_first_run()
        assert dialog is not None
        self.dialog: FirstRunDialog = dialog
        self.step = dialog.assistant_step
        while dialog.page_index < ASSISTANT_STEP:
            dialog.go_next()
        self.qtbot.waitUntil(lambda: not self.step._look_runner.busy)
        return self.step

    def test(self) -> str:
        self.step.test_button.click()
        self.qtbot.waitUntil(lambda: not self.step.busy)
        return self.step.result_label.text()

    def summary(self) -> str:
        while self.dialog.next_button.isVisible():
            self.dialog.go_next()
        label = self.dialog.findChild(QLabel, "firstRunSummaryText")
        assert label is not None
        return next(line for line in label.text().splitlines() if line.startswith("Assistant:"))


@pytest.fixture
def guide(qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> Guide:
    return Guide(qtbot, window, monkeypatch)


def _keys() -> MemoryAssistantKeys:
    store = assistant_setup.key_store_factory()
    assert isinstance(store, MemoryAssistantKeys)
    return store


def test_the_step_can_be_skipped_and_changes_nothing(
    guide: Guide, session_factory: SessionFactory
) -> None:
    step = guide.open()
    assert guide.dialog.next_button.text() == "Skip this step"
    assert guide.dialog.next_button.property("kind") == ""
    assert step.later_label.isVisible() and not step.test_part.isVisible()
    assert guide.summary() == (
        "Assistant: not set up. You can do it later in Settings > AI providers."
    )
    guide.dialog.finish(start_tour=False)
    with session_factory() as session:
        assert UserSettingsRepository(session).load().assistant_provider == "none"
    assert guide.asked == [] and _keys().keys == {}


def test_a_model_on_this_computer_is_tested_and_saved(
    guide: Guide, window: MainWindow, session_factory: SessionFactory
) -> None:
    step = guide.open(OLLAMA, LM_STUDIO)
    assert step.local_option.found.text() == "Found: Ollama and LM Studio"
    step.local_option.radio.click()
    assert [step.model_box.itemText(index) for index in range(step.model_box.count())] == [
        "qwen3:8b · 5.2 GB",
        "llama3.1:8b · 4.9 GB",
    ]
    assert "cloud are left out" in step.model_note.text()
    step._program_buttons["lm_studio"].click()
    assert step.model_box.itemText(0) == "Gemma 4 E4B · loaded"
    assert "cloud are left out" not in step.model_note.text()
    step._program_buttons["ollama"].click()
    step.model_box.setCurrentIndex(1)

    assert guide.test() == "✓ Ollama answered. The Assistant is ready."
    assert guide.asked == [AssistantChoice("ollama", "llama3.1:8b")]
    assert guide.dialog.next_button.text() == "Next"
    assert guide.dialog.next_button.property("kind") == "primary"
    assert guide.summary() == "Assistant: Ollama with llama3.1:8b, on this computer. Tested."
    guide.dialog.finish(start_tour=False)

    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert (saved.assistant_provider, saved.assistant_model) == ("ollama", "llama3.1:8b")
    assert window.assistant.consent_store.load() == Consent(
        "ollama", "tags", "http://127.0.0.1:11434"
    )
    assert window.assistant.refresh().ready


def test_a_cloud_key_is_confirmed_tested_and_stored_only_at_the_end(
    guide: Guide, window: MainWindow
) -> None:
    step = guide.open()
    step.cloud_option.radio.click()
    assert not step.test_button.isEnabled() and step.test_note.text() == "Paste your key first."
    step.service_box.setCurrentIndex(step.service_box.findData("openai"))
    assert step.sent_title.text() == "What may be sent to OpenAI"
    assert "separately from a ChatGPT subscription" in step.key_note.text()
    assert not step.confirmed_label.isVisible()
    step.key_edit.setText("short")
    assert not step.test_button.isEnabled() and "characters" in step.test_note.text()
    step.key_edit.setText(KEY)
    assert step.test_button.text() == "Confirm and test"
    assert guide.test() == "✓ OpenAI answered. The Assistant is ready."
    assert step.confirmed_label.isVisible()
    assert _keys().keys == {}
    assert guide.summary().startswith("Assistant: OpenAI, tested. The key will be stored in ")
    guide.dialog.finish(start_tour=False)
    assert _keys().keys == {"openai": KEY}
    assert window.assistant.refresh().ready
    assert step.key_edit.text() == ""


def test_a_refused_key_is_never_stored(guide: Guide) -> None:
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(KEY)
    guide.answer = Trial("refused")
    assert guide.test().startswith("✕ Claude refused this key.")
    assert step.test_button.text() == "Test again"
    assert guide.dialog.next_button.text() == "Skip this step"
    assert guide.summary().startswith("Assistant: not set up.")
    guide.dialog.finish(start_tour=False)
    assert _keys().keys == {}


@pytest.mark.parametrize(
    ("trial", "words"),
    [
        (Trial("no_answer"), "✕ No answer from api.anthropic.com. Check your internet"),
        (Trial("problem", "Your credit is too low."), "✕ Your credit is too low. You can also go"),
    ],
)
def test_a_cloud_key_may_wait_for_a_later_test(guide: Guide, trial: Trial, words: str) -> None:
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(KEY)
    guide.answer = trial
    assert guide.test().startswith(words)
    assert guide.dialog.next_button.text() == "Next"
    assert "not tested yet" in guide.summary()
    guide.dialog.finish(start_tour=False)
    assert _keys().keys == {"claude": KEY}


def test_a_local_model_without_an_answer_does_not_count(guide: Guide) -> None:
    step = guide.open(OLLAMA)
    step.local_option.radio.click()
    guide.answer = Trial("no_answer")
    assert guide.test().startswith("✕ Ollama did not answer. A large model can need a minute")
    assert guide.dialog.next_button.text() == "Skip this step"


def test_a_change_after_the_test_needs_a_new_test(guide: Guide) -> None:
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(KEY)
    guide.test()
    assert step.ready
    step.key_edit.setText(f"{KEY}x")
    assert not step.ready and not step.result_label.isVisible()
    # Another service never gets this service's key.
    step.service_box.setCurrentIndex(step.service_box.findData("gemini"))
    assert step.key_edit.text() == ""


def test_enter_in_the_key_field_tests_and_never_skips_the_step(guide: Guide) -> None:
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setFocus()
    guide.qtbot.keyClick(step.key_edit, Qt.Key.Key_Return)
    assert guide.dialog.page_index == ASSISTANT_STEP and guide.asked == []
    step.key_edit.setText(KEY)
    assert step.test_button.isDefault()
    guide.qtbot.keyClick(step.key_edit, Qt.Key.Key_Return)
    guide.qtbot.waitUntil(lambda: step.ready)
    assert guide.dialog.page_index == ASSISTANT_STEP and len(guide.asked) == 1
    assert guide.dialog.next_button.isDefault()


def test_leaving_or_closing_during_a_test_ignores_its_answer(guide: Guide) -> None:
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(KEY)
    release = threading.Event()

    def slow() -> Trial:
        assert release.wait(20)
        return Trial("works")

    guide.answer = slow
    try:
        step.test_button.click()
        assert step.test_button.text() == "Testing…" and not step.test_button.isEnabled()
        guide.qtbot.waitUntil(lambda: "seconds" in step.test_note.text(), timeout=2900)
        assert step.test_button.accessibleDescription() == step.test_note.text()
        guide.dialog.go_next()
        assert not step.busy
        guide.dialog.go_back()
        step.test_button.click()
        guide.dialog.close_button.click()
    finally:
        release.set()
    QApplication.processEvents()
    assert _keys().keys == {}


@pytest.mark.parametrize(
    ("programs", "option", "words"),
    [
        ((), "Nothing found yet", "Both are free programs"),
        (
            (LocalProgram("ollama", "missing"), LocalProgram("lm_studio", "missing")),
            "Nothing found yet",
            "Both are free programs",
        ),
        (
            (LocalProgram("ollama", "stopped"), LocalProgram("lm_studio", "stopped")),
            "Found, but not running",
            "Open the program you want to use",
        ),
        (
            (LocalProgram("ollama", "no_model"),),
            "Found: Ollama, without a model",
            "Do what is written beside the program",
        ),
        (
            (LocalProgram("lm_studio", "locked"),),
            "Found: LM Studio",
            "Do what is written beside the program",
        ),
    ],
)
def test_what_is_missing_on_this_computer_is_explained(
    guide: Guide, programs: tuple[LocalProgram, ...], option: str, words: str
) -> None:
    step = guide.open(*programs)
    assert step.local_option.found.text() == option
    step.local_option.radio.click()
    assert words in step.local_text.text()
    assert not step.model_box.isVisible() and not step.test_part.isVisible()
    # The program was opened meanwhile.
    guide.programs = (OLLAMA,)
    step.look_button.click()
    guide.qtbot.waitUntil(lambda: not step._look_runner.busy)
    assert step.model_box.isVisible() and step.test_button.isEnabled()
    assert not step.look_button.isVisible()


def test_an_assistant_that_works_already_is_kept(
    guide: Guide, window: MainWindow, session_factory: SessionFactory
) -> None:
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(KEY)
    guide.test()
    guide.summary()
    guide.dialog.finish(start_tour=False)

    step = guide.open()
    assert "Already set up: Claude (Anthropic)" in step.already_label.text()
    assert guide.dialog.next_button.text() == "Next"
    assert guide.summary() == "Assistant: Claude (Anthropic), as before."
    while guide.dialog.page_index > ASSISTANT_STEP:
        guide.dialog.go_back()
    step.cloud_option.radio.click()
    # Its key is stored: it can be tested again without typing it.
    assert "A key is stored" in step.key_edit.placeholderText()
    assert guide.test().startswith("✓ Claude answered")
    assert guide.asked[-1] == AssistantChoice("claude")
    guide.summary()
    guide.dialog.finish(start_tour=False)
    assert _keys().keys == {"claude": KEY}


def test_a_key_that_cannot_be_stored_leaves_the_assistant_as_it_is(
    guide: Guide, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_provider: str, _secret: str) -> None:
        raise ValueError("The Windows Credential Manager is unavailable.")

    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(KEY)
    guide.test()
    guide.summary()
    monkeypatch.setattr(_keys(), "store", refuse)
    guide.dialog.finish(start_tour=False)
    assert "key was not stored" in guide.dialog.finish_status.text()
    assert KEY not in guide.dialog.finish_status.text()
    with session_factory() as session:
        assert UserSettingsRepository(session).load().assistant_provider == "none"


# -- when the guide opens by itself ---------------------------------------------------------------


def test_the_guide_waits_until_it_was_finished_or_closed_once(
    qtbot: Any, window: MainWindow, session_factory: SessionFactory
) -> None:
    assert guide_waits(session_factory)
    # A start that ended before the guide was answered asks again.
    assert guide_waits(session_factory)
    dialog = window.guidance.show_first_run()
    assert dialog is not None
    dialog.close_button.click()
    assert not guide_waits(session_factory)
    assert not guide_waits(session_factory)


def test_setups_new_library_leaves_the_guide_waiting(session_factory: SessionFactory) -> None:
    with session_factory.begin() as session:
        FirstStartRepository(session).expect()
    assert guide_waits(session_factory)
    with session_factory.begin() as session:
        assert FirstStartRepository(session).finish()
        FirstStartRepository(session).expect()  # an update never asks again
    assert not guide_waits(session_factory)
