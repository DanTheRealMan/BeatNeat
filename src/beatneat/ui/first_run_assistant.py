"""The first start's Assistant step (0.8.67): where its AI runs, what may be sent, and one test.

Two places: a program on this computer (Ollama or LM Studio, found by asking their own addresses)
or a cloud service with a key. The test sends one fixed question that holds nothing about the
library. The step saves nothing: ``choice`` goes into the guide's plan, and finishing the guide
stores it. A key that the service refused is never part of it.

The step can be skipped. With a cloud service it can also be finished without an answer (no
internet now, or no credit yet): the key is then kept and can be tested later in Settings.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.assistant_setup import key_problem
from beatneat.application.assistant_trial import AssistantChoice, Trial
from beatneat.domain.ai_models import CLOUD_BASES
from beatneat.domain.assistant import CLAUDE_HOST, AssistantPrivacy, provider_label
from beatneat.providers.local_ai import LocalModel, LocalProgram, LocalState
from beatneat.ui.first_run_text import guide_label, set_tone
from beatneat.ui.service_task import TaskRunner

SETTINGS_PLACE: Final = "Settings > AI providers"
_AI_APPS: Final = "Settings > AI providers > AI apps"


@dataclass(frozen=True, slots=True)
class _Service:
    """A cloud service: its short name, where its key comes from, and another way in."""

    name: str
    key_at: str
    subscription: str
    instead: str


SERVICES: Final[dict[str, _Service]] = {
    "claude": _Service(
        "Claude",
        "platform.claude.com",
        "a Claude subscription",
        f"Have a subscription? Connect the Claude app instead: {_AI_APPS}.",
    ),
    "openai": _Service(
        "OpenAI",
        "platform.openai.com/api-keys",
        "a ChatGPT subscription",
        f"Have a subscription? Connect Codex or the ChatGPT app instead: {_AI_APPS}.",
    ),
    "xai": _Service(
        "Grok",
        "console.x.ai",
        "",
        f"Do you use Grok Build? It can work with BeatNeat without this key: {_AI_APPS}.",
    ),
    "gemini": _Service(
        "Gemini",
        "aistudio.google.com/apikey",
        "",
        "Google also gives free keys with limits. With a free key, Google may use what you send "
        "to improve its products.",
    ),
}
PROGRAMS: Final[dict[str, str]] = {"ollama": "Ollama", "lm_studio": "LM Studio"}

# What the cloud service gets, as the Assistant's privacy setting says (included, never).
_SENT: Final[dict[AssistantPrivacy, tuple[str, str]]] = {
    "tags": (
        "Titles, artists, albums and other tags.",
        "The music itself, file names and folder paths.",
    ),
    "tags_and_paths": (
        "Titles, artists, albums, other tags, and file and folder names.",
        "The music itself and full folder paths.",
    ),
    "tags_and_full_paths": (
        "Titles, artists, albums, other tags, file names and full folder paths.",
        "The music itself.",
    ),
}

# What to do in a program that can't answer yet.
_TODO: Final[dict[tuple[str, LocalState], str]] = {
    ("ollama", "stopped"): "Installed, not running. Open Ollama.",
    ("lm_studio", "stopped"): (
        "Installed, its server is off. Open LM Studio, go to Developer and turn on Start server."
    ),
    ("ollama", "no_model"): (
        "Running, but it has no model yet. Open Ollama and choose a model there, for example "
        "qwen3:8b (about 5 GB)."
    ),
    ("lm_studio", "no_model"): (
        "Running, but it has no model yet. Open LM Studio and download one there, for example "
        "Gemma 4 E4B."
    ),
    ("ollama", "no_tools"): (
        "Running, but none of its models can look things up in your library. Choose another one "
        "in Ollama, for example qwen3:8b (about 5 GB)."
    ),
    ("lm_studio", "no_tools"): (
        "Running, but none of its models can look things up in your library. Download another one "
        "in LM Studio, for example Gemma 4 E4B."
    ),
    ("lm_studio", "locked"): (
        "Asks for a key of its own, and BeatNeat can't send one. Turn off Require Authentication "
        "in LM Studio's server settings."
    ),
    ("ollama", "locked"): "Asks for a key of its own, and BeatNeat can't send one.",
}
_LM_STUDIO_LOCKED: Final = (
    "LM Studio asks for a key of its own, and BeatNeat can't send one. Turn off Require "
    "Authentication in LM Studio's server settings, then test again."
)
_TEST_NOTE: Final = "The test asks one fixed question. It holds nothing about your music."
_PASTE_FIRST: Final = "Paste your key first."
_LATER: Final = f"You can also do this later in {SETTINGS_PLACE}. BeatNeat works without it."


@dataclass(frozen=True, slots=True)
class AssistantFound:
    """What is on this computer: the AI programs, and the services that have a stored key."""

    programs: tuple[LocalProgram, ...] = ()
    stored_keys: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class AssistantStepCallbacks:
    """What the step asks for. Both run on a worker."""

    look: Callable[[], AssistantFound]
    test: Callable[[AssistantChoice, Callable[[], bool]], Trial]


_KEY_STORES: Final = {"win32": "Windows Credential Manager", "darwin": "the macOS Keychain"}


def key_store_name() -> str:
    return _KEY_STORES.get(sys.platform, "your system's password store")


def _model_text(model: LocalModel) -> str:
    size = model.size_bytes / 1_000_000_000
    note = "loaded" if model.loaded else f"{size:.1f} GB" if size >= 0.05 else ""
    return f"{model.label} · {note}" if note else model.label


class _Option(QFrame):
    """One of the two places; a click anywhere on it chooses it."""

    def __init__(self, key: str, name: str, note: str, found: str) -> None:
        super().__init__()
        self.setObjectName("firstRunOption")
        self.setProperty("chosen", False)
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 10)
        column.setSpacing(2)
        self.radio = QRadioButton(name)
        self.radio.setObjectName(f"firstRunAssistant-{key}")
        self.note = guide_label(note, "firstRunOptionNote")
        self.found = guide_label(found, "firstRunOptionNote")
        column.addWidget(self.radio)
        for label in (self.note, self.found):
            label.setContentsMargins(26, 0, 0, 0)
            column.addWidget(label)
        self.radio.toggled.connect(self._mark)
        self.show_found(found)

    def show_found(self, text: str) -> None:
        self.found.setText(text)
        self.radio.setAccessibleDescription(f"{self.note.text()} {text}")

    def _mark(self, chosen: bool) -> None:
        self.setProperty("chosen", chosen)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.radio.setFocus(Qt.FocusReason.MouseFocusReason)
        self.radio.setChecked(True)
        event.accept()


class _KeyEdit(QLineEdit):
    """Enter tests the key. It never reaches the guide, whose Next would skip the step."""

    entered = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self.entered.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class AssistantStep(QWidget):
    """The page's contents. ``changed`` says that ``ready`` or the summary may be different."""

    changed = Signal()
    # The test's answer is on the page (the guide scrolls to it).
    answered = Signal()

    def __init__(
        self,
        callbacks: AssistantStepCallbacks,
        *,
        already: str = "",
        sends: AssistantPrivacy = "tags",
        owner: QObject | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """``already``: who answers now, when the Assistant was set up before. ``owner``: the
        window that keeps a worker that outlives the guide."""

        super().__init__(parent)
        self.setObjectName("firstRunAssistantStep")
        self._callbacks = callbacks
        self._already = already
        self._where: Literal["", "local", "cloud"] = ""
        self._found: AssistantFound | None = None
        self._trial: Trial | None = None
        self._tested: AssistantChoice | None = None
        self._confirmed: set[str] = set()
        self._stop = threading.Event()
        self._look_runner = TaskRunner(owner or self)
        self._look_runner.succeeded.connect(self._show_found)
        self._look_runner.failed.connect(self._look_failed)
        self._test_runner = TaskRunner(owner or self)
        self._test_runner.succeeded.connect(self._show_trial)
        self._test_runner.failed.connect(self._test_failed)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        self.already_label = guide_label(
            f"Already set up: {already}. Choose a place below only to change that.", "firstRunBody"
        )
        self.already_label.setVisible(bool(already))
        column.addWidget(self.already_label)
        places = QHBoxLayout()
        places.setSpacing(10)
        self.local_option = _Option(
            "local", "On this computer", "Free. Nothing leaves this computer.", "Looking…"
        )
        self.cloud_option = _Option(
            "cloud",
            "A cloud service",
            "Needs a key. You pay for what you use.",
            "Claude, OpenAI, Grok or Gemini",
        )
        self._places = QButtonGroup(self)
        for option in (self.local_option, self.cloud_option):
            self._places.addButton(option.radio)
            places.addWidget(option, 1)
        self.local_option.radio.toggled.connect(lambda on: self._choose_place("local", on))
        self.cloud_option.radio.toggled.connect(lambda on: self._choose_place("cloud", on))
        column.addLayout(places)
        self.later_label = guide_label(_LATER, "firstRunCaption")
        column.addWidget(self.later_label)
        self.local_part = self._local_part()
        column.addWidget(self.local_part)
        self.cloud_part = self._cloud_part()
        column.addWidget(self.cloud_part)
        self.test_part = self._test_part()
        column.addWidget(self.test_part)
        column.addStretch(1)
        self.set_privacy(sends)
        self.service_box.currentIndexChanged.connect(lambda _index: self._service_changed())
        self.key_edit.textChanged.connect(lambda _text: self._edited())
        self.key_edit.entered.connect(self.test)
        self._service_changed()

    # -- parts --------------------------------------------------------------------------------
    @staticmethod
    def _part() -> tuple[QWidget, QVBoxLayout]:
        part = QWidget()
        part.setObjectName("firstRunAssistantPart")
        layout = QVBoxLayout(part)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        return part, layout

    def _local_part(self) -> QWidget:
        part, layout = self._part()
        self.local_text = guide_label("", "firstRunBody")
        layout.addWidget(self.local_text)
        self._program_grid = QGridLayout()
        self._program_grid.setHorizontalSpacing(12)
        self._program_grid.setVerticalSpacing(4)
        self._program_grid.setColumnStretch(1, 1)
        layout.addLayout(self._program_grid)
        self._program_group = QButtonGroup(self)
        self._program_buttons: dict[str, QRadioButton] = {}
        self.model_label = guide_label("Model", "firstRunFieldLabel")
        self.model_box = QComboBox()
        self.model_box.setObjectName("firstRunAssistantModel")
        self.model_box.setAccessibleName("Model")
        self.model_label.setBuddy(self.model_box)
        self.model_box.currentIndexChanged.connect(lambda _index: self._edited())
        self.model_note = guide_label("", "firstRunCaption")
        for widget in (self.model_label, self.model_box, self.model_note):
            layout.addWidget(widget)
        row = QHBoxLayout()
        self.look_button = QPushButton("Look again")
        self.look_button.setObjectName("firstRunAssistantLookAgain")
        self.look_button.setAccessibleName("Look for Ollama and LM Studio again")
        self.look_button.setAutoDefault(False)
        self.look_button.clicked.connect(self.look)
        row.addWidget(self.look_button)
        row.addStretch(1)
        layout.addLayout(row)
        return part

    def _cloud_part(self) -> QWidget:
        part, layout = self._part()
        fields = QGridLayout()
        fields.setHorizontalSpacing(10)
        fields.setVerticalSpacing(4)
        fields.setColumnStretch(0, 2)
        fields.setColumnStretch(1, 3)
        service_label = guide_label("Service", "firstRunFieldLabel")
        self.service_box = QComboBox()
        self.service_box.setObjectName("firstRunAssistantService")
        self.service_box.setAccessibleName("Service")
        for provider in SERVICES:
            self.service_box.addItem(provider_label(provider), provider)
        service_label.setBuddy(self.service_box)
        key_label = guide_label("API key", "firstRunFieldLabel")
        self.key_edit = _KeyEdit()
        self.key_edit.setObjectName("firstRunAssistantKey")
        self.key_edit.setAccessibleName("API key")
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setMaxLength(512)
        key_label.setBuddy(self.key_edit)
        fields.addWidget(service_label, 0, 0)
        fields.addWidget(key_label, 0, 1)
        fields.addWidget(self.service_box, 1, 0)
        fields.addWidget(self.key_edit, 1, 1)
        layout.addLayout(fields)
        self.key_note = guide_label("", "firstRunCaption")
        layout.addWidget(self.key_note)
        layout.addWidget(self._sent_box())
        return part

    def _sent_box(self) -> QFrame:
        box = QFrame()
        box.setObjectName("firstRunSent")
        sent = QGridLayout(box)
        sent.setContentsMargins(12, 10, 12, 10)
        sent.setHorizontalSpacing(12)
        sent.setVerticalSpacing(4)
        sent.setColumnStretch(1, 1)
        head = QHBoxLayout()
        self.sent_title = guide_label("", "firstRunStrong")
        self.confirmed_label = guide_label("✓ Confirmed", "firstRunStatus", wrap=False)
        set_tone(self.confirmed_label, "ok")
        head.addWidget(self.sent_title, 1)
        head.addWidget(self.confirmed_label)
        sent.addLayout(head, 0, 0, 1, 2)
        self.sent_rows: dict[str, QLabel] = {}
        each_time = (
            "Your question, the page you are on, up to 25 selected tracks, and what the Assistant "
            "reads for the answer."
        )
        rows = (("Each time", each_time), ("Included", ""), ("Never", ""))
        for row, (name, text) in enumerate(rows, start=1):
            title = guide_label(name, "firstRunSentName", wrap=False)
            value = guide_label(text, "firstRunCaption")
            sent.addWidget(title, row, 0, Qt.AlignmentFlag.AlignTop)
            sent.addWidget(value, row, 1)
            self.sent_rows[name] = value
        self.store_note = guide_label("", "firstRunCaption")
        sent.addWidget(self.store_note, len(rows) + 1, 0, 1, 2)
        return box

    def _test_part(self) -> QWidget:
        part, layout = self._part()
        row = QHBoxLayout()
        row.setSpacing(12)
        self.test_button = QPushButton("Test")
        self.test_button.setObjectName("firstRunAssistantTest")
        self.test_button.setAutoDefault(False)
        self.test_button.clicked.connect(self.test)
        self.test_note = guide_label(_TEST_NOTE, "firstRunCaption")
        row.addWidget(self.test_button)
        row.addWidget(self.test_note, 1)
        layout.addLayout(row)
        self.result_label = guide_label("", "firstRunStatus")
        self.result_label.setAccessibleName("Test result")
        layout.addWidget(self.result_label)
        return part

    def set_privacy(self, sends: AssistantPrivacy) -> None:
        included, never = _SENT[sends]
        self.sent_rows["Included"].setText(included)
        self.sent_rows["Never"].setText(never)

    # -- what is chosen -----------------------------------------------------------------------
    def _programs(self) -> tuple[LocalProgram, ...]:
        return self._found.programs if self._found is not None else ()

    def _program(self) -> LocalProgram | None:
        for program in self._programs():
            button = self._program_buttons.get(program.provider)
            if program.state == "ready" and (button is None or button.isChecked()):
                return program
        return None

    def _service(self) -> str:
        return str(self.service_box.currentData())

    def _has_stored_key(self) -> bool:
        return self._found is not None and self._service() in self._found.stored_keys

    def _current(self) -> AssistantChoice | None:
        """What the fields say now, when it is complete."""

        if self._where == "local":
            program, model = self._program(), self.model_box.currentData()
            if program is None or not isinstance(model, str):
                return None
            return AssistantChoice(program.provider, model)
        if self._where == "cloud" and not self._missing():
            return AssistantChoice(self._service(), key=self.key_edit.text().strip())
        return None

    def _missing(self) -> str:
        """Why the cloud service can't be tested yet."""

        key = self.key_edit.text().strip()
        if not key:
            return "" if self._has_stored_key() else _PASTE_FIRST
        return key_problem(key) or ""

    @property
    def busy(self) -> bool:
        return self._test_runner.busy

    @property
    def can_test(self) -> bool:
        return not self.busy and self._current() is not None

    @property
    def ready(self) -> bool:
        """The step is finished: an answer came, or a cloud key waits for a later test."""

        if self._trial is None or self._tested != self._current():
            return False
        return self._trial.state == "works" or (
            self._where == "cloud" and self._trial.state in {"no_answer", "problem"}
        )

    def choice(self) -> AssistantChoice | None:
        return self._current() if self.ready else None

    def summary_line(self) -> str:
        choice, trial = self.choice(), self._trial
        if choice is None or trial is None:
            if self._already:
                return f"Assistant: {self._already}, as before."
            return f"Assistant: not set up. You can do it later in {SETTINGS_PLACE}."
        if choice.provider in PROGRAMS:
            program = PROGRAMS[choice.provider]
            return f"Assistant: {program} with {choice.model}, on this computer. Tested."
        tested = "tested" if trial.state == "works" else "not tested yet"
        stored = f" The key will be stored in {key_store_name()}." if choice.key else ""
        return f"Assistant: {provider_label(choice.provider)}, {tested}.{stored}"

    # -- looking ------------------------------------------------------------------------------
    def begin(self) -> None:
        """The page is shown: look once."""

        if self._found is None:
            self.look()

    def look(self) -> None:
        look = self._callbacks.look
        if self._look_runner.start("look", lambda _progress: look()):
            self.local_option.show_found("Looking…")
            self._describe()

    def _look_failed(self, phase: str, _reason: str) -> None:
        self._show_found(phase, None)

    def _show_found(self, _phase: str, found: object) -> None:
        chosen = self._program_group.checkedButton()
        keep = chosen.property("provider") if chosen is not None else ""
        model = self.model_box.currentData()
        self._found = found if isinstance(found, AssistantFound) else AssistantFound()
        self._show_programs(str(keep))
        if isinstance(model, str) and (index := self.model_box.findData(model)) >= 0:
            self.model_box.setCurrentIndex(index)
        self._describe_service()
        self._edited()

    def _show_programs(self, keep: str) -> None:
        while item := self._program_grid.takeAt(0):
            if widget := item.widget():
                widget.setParent(None)
                widget.deleteLater()
        for button in self._program_buttons.values():
            self._program_group.removeButton(button)
        self._program_buttons = {}
        here = [program for program in self._programs() if program.state != "missing"]
        ready = [program for program in here if program.state == "ready"]
        chosen = next(
            (item for item in ready if item.provider == keep), ready[0] if ready else None
        )
        for row, program in enumerate(here):
            name = PROGRAMS[program.provider]
            if program.state == "ready":
                count = len(program.models)
                note = f"Running · {count} model{'s' if count != 1 else ''}"
            else:
                note = _TODO[program.provider, program.state]
            title: QWidget
            if len(ready) > 1 and program.state == "ready":
                button = QRadioButton(name)
                button.setObjectName(f"firstRunProgram-{program.provider}")
                button.setProperty("provider", program.provider)
                button.setAccessibleDescription(note)
                button.setChecked(program is chosen)
                button.toggled.connect(self._program_changed)
                self._program_group.addButton(button)
                self._program_buttons[program.provider] = button
                title = button
            else:
                title = guide_label(name, "firstRunStrong", wrap=False)
            self._program_grid.addWidget(title, row, 0, Qt.AlignmentFlag.AlignTop)
            self._program_grid.addWidget(guide_label(note, "firstRunCaption"), row, 1)
        self.local_option.show_found(self._found_words(here, ready))
        self.local_text.setText(self._local_words(here, ready))
        self._show_models()

    @staticmethod
    def _found_words(here: list[LocalProgram], ready: list[LocalProgram]) -> str:
        if not here:
            return "Nothing found yet"
        names = " and ".join(PROGRAMS[program.provider] for program in ready or here)
        states = {program.state for program in ready or here}
        if states == {"stopped"}:
            return "Found, but not running"
        return f"Found: {names}" + (", without a model" if states == {"no_model"} else "")

    @staticmethod
    def _local_words(here: list[LocalProgram], ready: list[LocalProgram]) -> str:
        if not here:
            return (
                "No Ollama and no LM Studio was found on this computer. Both are free programs "
                "that run an AI model on your own computer. Get one at ollama.com or lmstudio.ai, "
                "add a model in it, then choose Look again.\n\nA model needs several gigabytes of "
                "disk space. LM Studio advises at least 16 GB of memory."
            )
        if ready:
            return ""
        if all(program.state == "stopped" for program in here):
            return "Open the program you want to use, then choose Look again."
        return "Do what is written beside the program, then choose Look again."

    def _program_changed(self, on: bool) -> None:
        if on:
            self._show_models()
            self._edited()

    def _show_models(self) -> None:
        program = self._program()
        with QSignalBlocker(self.model_box):
            self.model_box.clear()
            for model in program.models if program is not None else ():
                self.model_box.addItem(_model_text(model), model.name)
        note = "You see only models that can look things up in your library."
        if program is not None and program.provider == "ollama":
            note += " Models that run in Ollama's cloud are left out."
        self.model_note.setText(note)

    # -- the cloud service --------------------------------------------------------------------
    def _service_changed(self) -> None:
        # A key belongs to one service: it is never tried at another.
        with QSignalBlocker(self.key_edit):
            self.key_edit.clear()
        self._describe_service()
        self._edited()

    def _describe_service(self) -> None:
        service = SERVICES[self._service()]
        self.key_edit.setPlaceholderText(
            "A key is stored. Paste a new one to replace it." if self._has_stored_key() else ""
        )
        apart = f", separately from {service.subscription}" if service.subscription else ""
        self.key_note.setText(
            f"Get a key at {service.key_at}. You pay the service for what you use{apart}. "
            f"{service.instead}"
        )
        self.sent_title.setText(f"What may be sent to {provider_label(self._service())}")
        self.store_note.setText(
            f"BeatNeat keeps the key in {key_store_name()} and uses it only for {service.name}."
        )

    def _choose_place(self, where: Literal["local", "cloud"], on: bool) -> None:
        if on:
            self._where = where
            self._edited()

    def _edited(self) -> None:
        """A field changed: an earlier answer no longer counts."""

        if self._tested is not None and self._tested != self._current():
            self._forget_test()
        self._describe()

    # -- the test -----------------------------------------------------------------------------
    def test(self) -> None:
        if self.busy:
            self.test_note.setText("An Assistant test is already running. Wait for it to finish.")
            self.test_button.setAccessibleDescription(self.test_note.text())
            return
        choice = self._current()
        if choice is None:
            return
        self._stop = stop = threading.Event()
        self._trial, self._tested = None, choice
        if self._where == "cloud":
            self._confirmed.add(choice.provider)
        test = self._callbacks.test
        self._test_runner.start("test", lambda _progress: test(choice, stop.is_set))
        self._describe()

    def _forget_test(self) -> None:
        """Stop a running test. What it still answers is ignored."""

        self._stop.set()
        self._test_runner.leave_read()
        self._trial = self._tested = None

    def leave(self) -> None:
        """Another page is shown: an unfinished test ends."""

        if self.busy:
            self._forget_test()
            self._describe()

    def close_work(self) -> None:
        """The guide closes: nothing may report to it any more."""

        self._forget_test()
        self._look_runner.leave_read()
        with QSignalBlocker(self.key_edit):
            self.key_edit.setText("")  # Also clears the line edit's undo history.

    def _test_failed(self, phase: str, _reason: str) -> None:
        self._show_trial(
            phase, Trial("problem", "The test failed. Check the service and try again.")
        )

    def _show_trial(self, _phase: str, trial: object) -> None:
        self._trial = trial if isinstance(trial, Trial) and trial.state != "stopped" else None
        if self._trial is None:
            self._tested = None
        self._describe()
        self.answered.emit()

    def _result(self) -> tuple[str, Literal["ok", "danger"]]:
        trial, choice = self._trial, self._tested
        if trial is None or choice is None:
            return "", "ok"
        cloud = choice.provider in SERVICES
        who = SERVICES[choice.provider].name if cloud else PROGRAMS[choice.provider]
        go_on = (
            " You can also go on: BeatNeat keeps the key, and you can test it later in "
            f"{SETTINGS_PLACE}."
        )
        if trial.state == "works":
            return f"{who} answered. The Assistant is ready.", "ok"
        if trial.state == "refused":
            again = f"{who} refused this key. Check it, paste it again, then test again."
            return again if cloud else _LM_STUDIO_LOCKED, "danger"
        if trial.state == "problem":
            return trial.message + (go_on if cloud else ""), "danger"
        if not cloud:
            return (
                f"{who} did not answer. A large model can need a minute to load. Wait a moment, "
                "then test again.",
                "danger",
            )
        host = CLAUDE_HOST
        if choice.provider != "claude":
            host = CLOUD_BASES[choice.provider].split("/")[2]
        return (
            f"No answer from {host}. Check your internet connection, then test again.{go_on}",
            "danger",
        )

    def _describe(self) -> None:
        local, cloud = self._where == "local", self._where == "cloud"
        self.later_label.setVisible(not self._where)
        self.local_part.setVisible(local)
        self.cloud_part.setVisible(cloud)
        looking = self._look_runner.busy
        program = self._program()
        waiting = any(item.state not in {"ready", "missing"} for item in self._programs())
        self.local_text.setVisible(bool(self.local_text.text()) and not looking)
        for widget in (self.model_label, self.model_box, self.model_note):
            widget.setVisible(program is not None)
        self.look_button.setVisible(looking or program is None or waiting)
        self.look_button.setText("Looking…" if looking else "Look again")
        self.look_button.setEnabled(not looking)

        self.test_part.setVisible(cloud or (local and program is not None))
        self.test_note.setText((self._missing() if cloud else "") or _TEST_NOTE)
        self.test_button.setEnabled(self.can_test)
        first = "Confirm and test" if cloud else "Test"
        self.test_button.setText(
            "Testing…" if self.busy else "Test again" if self._trial is not None else first
        )
        self.test_button.setAccessibleDescription(self.test_note.text())
        kind = "primary" if self.can_test and not self.ready else ""
        if self.test_button.property("kind") != kind:
            self.test_button.setProperty("kind", kind)
            self.test_button.style().unpolish(self.test_button)
            self.test_button.style().polish(self.test_button)
        words, tone = self._result()
        self.result_label.setText(f"{'✓' if tone == 'ok' else '✕'} {words}" if words else "")
        self.result_label.setAccessibleDescription(words)
        self.result_label.setVisible(bool(words))
        set_tone(self.result_label, tone)
        self.confirmed_label.setVisible(cloud and self._service() in self._confirmed)
        self.changed.emit()


__all__ = [
    "PROGRAMS",
    "SERVICES",
    "AssistantFound",
    "AssistantStep",
    "AssistantStepCallbacks",
    "key_store_name",
]
