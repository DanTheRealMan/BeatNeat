"""The Assistant side panel wired to one main window.

``AssistantController`` owns the panel's behaviour; the window passes the few things it needs
(``AssistantHost``): its settings, Safe Mode, what the user looks at, the automation service's
``invoke`` for reads, the propose path (whether the window's Deep Research of exact tracks could
start, and starting it on the user's click) and the navigation the result links open.

* **Before anything is sent** the panel shows one setup step (``assistant_setup.readiness``):
  choose a provider (Settings), enter a model or endpoint, store a key (Store key…, into the
  Windows Credential Manager), and confirm the privacy choice for this provider and privacy
  level once (stored as interface state, ``AssistantPrivacyRepository``).
* **A question** runs off the GUI thread on a ``TaskRunner`` (``AssistantChat.ask``): the key is
  read there, the provider called there and every tool's read made there through the shared
  automation service. The answer, an error (a banner in the panel) or a stop arrives on the GUI
  thread after the worker's thread ended. Stop cancels at once; nothing is retried.
* **The propose path is an offer**: when the model calls prepare_proposals, the worker asks
  the GUI thread (``_ProposalBridge``, a queued signal and an event) only whether the window's
  Deep Research of those tracks could start (another job, a read-only window, lookups off, no
  fingerprints refuse it), and the model is told "offered to the user; not started yet". The
  answer's card asks "Prepare proposals for 43 tracks with Deep Research?" with Start Deep
  Research and Not now. Nothing starts without the click; the click checks again (the state may
  have changed), then the card follows the research to its end ("Prepared: 12 proposals in
  Review"). Not now says "Not started"; a newer offer or a new chat expires the offer.
* **One side panel at a time**: showing Help closes the Assistant and showing the Assistant
  closes Help.
* **Closing the window** (``shutdown``) cancels a running question and drops its result; the
  conversation lives only in memory for the window's session.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QInputDialog, QLineEdit, QPushButton, QWidget
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application import assistant_setup
from beatneat.application.assistant_chat import AssistantChat, TurnResult
from beatneat.application.assistant_setup import (
    Consent,
    Readiness,
    build_provider,
    chat_identity,
    configured_model,
    consent_for,
    destination_address,
    effective_privacy,
    privacy_line,
    readiness,
    takes_key,
)
from beatneat.application.assistant_tools import (
    ApplyPreview,
    AssistantContext,
    AssistantToolbox,
    ChangePreview,
    DuplicateReauditPreview,
    GenreRepairPreview,
    ProposalCheck,
    ProposalOutcome,
    ProposalRequest,
    ResultLink,
    ReviewCoverPreview,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.ui_state_repository import AssistantPrivacyConsent, AssistantPrivacyRepository
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.assistant import (
    AssistantError,
    TokenUsage,
    model_label,
    provider_label,
)
from beatneat.providers.assistant_clients import AssistantProvider
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.assistant_panel import AssistantPanel, ProposalCard
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_credentials import SAFE_MODE_KEY_REASON

type Invoke = Callable[[str, dict[str, Any]], dict[str, Any]]
# How long the worker waits for the GUI thread to start a research, checking for a stop.
_BRIDGE_POLL_SECONDS = 0.1
_BRIDGE_LIMIT_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class AssistantHost:
    """What the window lends the Assistant."""

    settings: Callable[[], UserSettings]
    safe_mode: Callable[[], bool]
    context: Callable[[], AssistantContext]
    # Called on the worker thread: the shared automation service's ``invoke``.
    reads: Callable[[], Invoke]
    # Called on the GUI thread: whether Deep Research of exact tracks could start now (it starts
    # nothing), and starting it (only on the user's click).
    check_research: Callable[[ProposalRequest], ProposalCheck]
    start_research: Callable[[ProposalRequest], ProposalOutcome]
    # How many of these tracks have proposals waiting in Review.
    waiting_in_review: Callable[[tuple[str, ...]], int]
    show_tracks: Callable[[tuple[str, ...], str], None]
    library_search: Callable[[str], None]
    review_tracks: Callable[[tuple[str, ...]], None]
    open_workspace: Callable[[str], None]
    open_settings: Callable[[], None]
    setting_labels: Mapping[str, str] = field(default_factory=dict)
    confirm_apply: Callable[[ApplyPreview], bool] | None = None
    preview_apply: Callable[[Path, str], dict[str, Any]] | None = None
    preview_genres: Callable[[tuple[Path, ...]], GenreRepairPreview] | None = None
    preview_cover: Callable[[Path], ReviewCoverPreview] | None = None
    preview_swaps: Callable[[tuple[str, ...]], DuplicateReauditPreview] | None = None
    confirm_change: Callable[[ChangePreview], bool] | None = None


class ConsentStore(Protocol):
    def load(self) -> Consent | None: ...

    def save(self, consent: Consent) -> bool | None: ...


class MemoryConsentStore:
    """The confirmed privacy choice for this session only (tests, embedders)."""

    def __init__(self, consent: Consent | None = None) -> None:
        self.consent = consent

    def load(self) -> Consent | None:
        return self.consent

    def save(self, consent: Consent) -> None:
        self.consent = consent


class DatabaseConsentStore:
    """The confirmed privacy choice in the application database; a window that may not write
    keeps it for this session instead (interface state, never worth an error)."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory
        self._unsaved: Consent | None = None

    def load(self) -> Consent | None:
        if self._unsaved is not None:
            return self._unsaved
        try:
            with self._session_factory() as session:
                stored = AssistantPrivacyRepository(session).load()
                if stored is not None and not stored.address:
                    # Kept before 0.9.10, without its address: it holds for the one of now.
                    settings = UserSettingsRepository(session).load()
                    stored = replace(stored, address=destination_address(settings))
                    unbound = True
                else:
                    unbound = False
        except (SQLAlchemyError, ValueError):
            return None
        if stored is None:
            return None
        if unbound:
            self._keep(stored)
        return Consent(stored.provider, stored.privacy, stored.address)

    def save(self, consent: Consent) -> bool:
        """False means the confirmation is usable only in this session."""

        return self._keep(
            AssistantPrivacyConsent(consent.provider, consent.privacy, address=consent.address)
        )

    def _keep(self, consent: AssistantPrivacyConsent) -> bool:
        try:
            with self._session_factory() as session:
                AssistantPrivacyRepository(session).save(consent)
                session.commit()
        except (WriterLeaseUnavailableError, SQLAlchemyError):
            self._unsaved = Consent(consent.provider, consent.privacy, consent.address)
            return False
        self._unsaved = None
        return True


class AssistantCancellation:
    """Stops the running question (Stop, closing the window). The window's thread release asks
    every ``*_cancellation`` attribute to ``request_cancel``."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def renew(self) -> threading.Event:
        self._event = threading.Event()
        return self._event

    def request_cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


@dataclass(slots=True)
class _PendingProposal:
    request: ProposalRequest
    done: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    outcome: ProposalCheck | None = None
    abandoned: bool = False


class _ProposalBridge(QObject):
    """Checks a proposal request on the GUI thread (the window's state lives there) for a
    worker that waits for the answer. It never starts anything."""

    requested = Signal(object)

    def __init__(self, check: Callable[[ProposalRequest], ProposalCheck], parent: QObject) -> None:
        super().__init__(parent)
        self._check = check
        self.requested.connect(self._on_requested, Qt.ConnectionType.QueuedConnection)

    @Slot(object)
    def _on_requested(self, pending: object) -> None:
        if not isinstance(pending, _PendingProposal):
            return
        with pending.lock:
            if pending.abandoned:
                return
            try:
                outcome = self._check(pending.request)
            except Exception as error:  # reported to the model as a refusal, never raised
                outcome = ProposalCheck(False, f"The research cannot start: {error}")
            pending.outcome = outcome
            pending.done.set()


class _BridgedProposals:
    """The toolbox's ``ProposalSink`` on the worker thread."""

    def __init__(self, bridge: _ProposalBridge, is_cancelled: Callable[[], bool]) -> None:
        self._bridge = bridge
        self._is_cancelled = is_cancelled

    def check(self, request: ProposalRequest) -> ProposalCheck:
        pending = _PendingProposal(request)
        self._bridge.requested.emit(pending)
        waited = 0.0
        while not pending.done.wait(_BRIDGE_POLL_SECONDS):
            waited += _BRIDGE_POLL_SECONDS
            if self._is_cancelled() or waited >= _BRIDGE_LIMIT_SECONDS:
                with pending.lock:
                    if pending.outcome is None:
                        pending.abandoned = True
                        return ProposalCheck(False, "Stopped before the offer was made.")
                break
        outcome = pending.outcome
        if outcome is None:  # ``done`` is set only with an outcome; a refusal, never a crash
            return ProposalCheck(False, "The research cannot start.")
        return outcome


def ask_secret(parent: QWidget, provider: str) -> tuple[str, bool]:
    """The password dialog of Store key… (replaceable in tests)."""

    return QInputDialog.getText(
        parent,
        "Store the Assistant's key",
        f"{provider_label(provider)} API key (kept in the Windows Credential Manager; never "
        "shown again)",
        QLineEdit.EchoMode.Password,
    )


class AssistantController(QObject):
    """The Assistant panel of one window: setup, questions, answers and links."""

    def __init__(
        self,
        parent: QObject,
        panel: AssistantPanel,
        host: AssistantHost,
        *,
        button: QPushButton | None = None,
        consent_store: ConsentStore | None = None,
        provider_factory: Callable[[UserSettings, str | None], AssistantProvider] = build_provider,
    ) -> None:
        super().__init__(parent)
        self.panel = panel
        self.host = host
        self._button = button
        self.key_store = assistant_setup.key_store_factory()
        self.consent_store: ConsentStore = consent_store or MemoryConsentStore()
        self._provider_factory = provider_factory
        self.runner = TaskRunner(self)
        self.runner.succeeded.connect(self._on_answered)
        self.runner.failed.connect(self._on_failed)
        self.runner.progress.connect(self._on_progress)
        self._question_step = ""
        self.runner.show_elapsed(self._waiting)
        self.cancellation = AssistantCancellation()
        self._bridge = _ProposalBridge(self._check_on_gui_thread, self)
        self._chat: AssistantChat | None = None
        self._chat_key: tuple[str, ...] | None = None
        self._building: dict[str, AssistantChat] = {}
        self._invoke: Invoke | None = None
        self._invoke_lock = threading.Lock()
        # The offer the user may still start (its card and its tracks), and the card of the
        # research a click started, until it ends.
        self._offer: tuple[ProposalCard, ProposalRequest] | None = None
        self._preview_offer: tuple[QPushButton, ApplyPreview | ChangePreview] | None = None
        self._research_card: ProposalCard | None = None
        self._research_paths: tuple[str, ...] = ()
        self.ask_secret: Callable[[QWidget, str], tuple[str, bool]] = ask_secret
        self._other_panel: QWidget | None = None
        self._shut_down = False
        panel.closed.connect(self._sync_button)
        panel.send_requested.connect(self.send)
        panel.stop_requested.connect(self.stop)
        panel.new_chat_requested.connect(self.new_chat)
        panel.settings_requested.connect(self._open_settings)
        panel.store_key_requested.connect(self.store_key)
        panel.setup_action_requested.connect(self._setup_action)
        panel.link_activated.connect(self._follow_link)
        panel.installEventFilter(self)
        # The setup state is read when the panel opens (the credential store is not touched at
        # the window's start); only the button follows the switch now.
        self._show_button(self.host.settings().assistant_enabled)

    # -- the window ---------------------------------------------------------------------------

    def share_side_with(self, other: QWidget) -> None:
        """One side panel at a time: showing ``other`` (Help) closes the Assistant, and the
        other way round."""

        self._other_panel = other
        other.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show:
            other = self._other_panel
            if watched is other and not self.panel.isHidden():
                self.panel.close_panel()
            elif watched is self.panel and other is not None and not other.isHidden():
                close = getattr(other, "close_panel", None)
                if callable(close):
                    close()
                else:
                    other.hide()
            if watched is self.panel:
                self._sync_button()
        return False

    def _sync_button(self) -> None:
        button = self._button
        if button is not None and shiboken6.isValid(button):
            button.setChecked(not self.panel.isHidden())

    @property
    def available(self) -> bool:
        """Whether the window offers the Assistant (its switch)."""

        return bool(self.host.settings().assistant_enabled)

    def toggle(self) -> None:
        if not self.panel.isHidden():
            self.panel.close_panel()
            return
        self.open()

    def open(self, *, return_focus: QWidget | None = None) -> None:
        if not self.available or self._shut_down:
            return
        self.refresh()
        self.panel.open_panel(return_focus=return_focus)
        self._sync_button()

    def refresh(self) -> Readiness:
        """Bring the panel up to date: setup step or conversation, identity, context, privacy."""

        settings = self.host.settings()
        state = readiness(
            settings,
            safe_mode=self.host.safe_mode(),
            has_key=self.key_store.has_key,
            consent=self.consent_store.load(),
        )
        provider = settings.assistant_provider
        model = model_label(provider, settings.assistant_claude_model, configured_model(settings))
        identity = (
            "Not set up"
            if provider == "none"
            else model
            if provider == "claude"
            else f"{provider_label(provider).split(' (')[0]} · {model}"
        )
        self.panel.set_identity(identity)
        self.panel.store_key_action.setVisible(takes_key(provider))
        self.panel.set_setup(state)
        self.panel.set_privacy(privacy_line(settings))
        self.context_changed()
        self._show_button(settings.assistant_enabled)
        if not settings.assistant_enabled and not self.panel.isHidden():
            self.panel.close_panel()
        return state

    def _show_button(self, shown: bool) -> None:
        button = self._button
        if button is not None and shiboken6.isValid(button):
            button.setVisible(shown)

    def context_changed(self) -> None:
        if self.panel.isHidden() and self.panel.sees_label.text():
            return
        try:
            context = self.host.context()
        except Exception:  # the context is a courtesy; a window mid-change has none
            return
        self.panel.set_sees(context.summary)

    def settings_changed(self) -> None:
        """Settings were saved: a new provider, model, endpoint or privacy level starts a new
        chat; the panel shows the next setup step if one is missing."""

        settings = self.host.settings()
        key = self._identity(settings)
        if self._chat_key is not None and key != self._chat_key:
            self.new_chat()
        self.refresh()

    @staticmethod
    def _identity(settings: UserSettings) -> tuple[str, ...]:
        return (*chat_identity(settings), effective_privacy(settings))

    # -- setup --------------------------------------------------------------------------------

    def _setup_action(self, action: str) -> None:
        if action == "settings":
            self._open_settings()
        elif action == "store_key":
            self.store_key()
        elif action == "confirm":
            self.confirm_privacy()

    def _open_settings(self) -> None:
        self.host.open_settings()

    def confirm_privacy(self) -> None:
        settings = self.host.settings()
        if settings.assistant_provider == "none":
            return
        self.consent_store.save(consent_for(settings))
        if self.refresh().ready:
            self.panel.input.setFocus(Qt.FocusReason.OtherFocusReason)

    def store_key(self, provider: str | None = None) -> bool:
        """Store key…: ask for the key (hidden as typed) and keep it in the credential store."""

        if self.host.safe_mode():
            # 0.8.64 (owner, T1019b): Safe Mode offers no key storage.
            self.panel.show_banner(SAFE_MODE_KEY_REASON)
            return False
        chosen = provider or self.host.settings().assistant_provider
        if not takes_key(chosen):
            self.panel.show_banner(f"{provider_label(chosen)} takes no key.")
            return False
        secret, accepted = self.ask_secret(self.panel.window(), chosen)
        if not accepted:
            return False
        try:
            self.key_store.store(chosen, secret)
        except ValueError as error:
            # Never echoed: only its required form is named.
            self.panel.show_banner(f"The key was not stored: {error}")
            return False
        self.panel.clear_banner()
        self.new_chat()
        self.refresh()
        return True

    # -- questions ----------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self.runner.busy

    def send(self, _text: str = "") -> bool:
        """Send the input's question (False when nothing was started)."""

        if self._shut_down:
            return False
        if self.runner.busy:
            self.panel.show_banner(waits_for("the Assistant's answer"))
            return False
        if not self.refresh().ready:
            return False
        question = self.panel.take_input()
        if not question:
            self.panel.show_banner("Enter a question first.")
            return False
        self._expire_preview()
        settings = self.host.settings()
        context = self.host.context()
        self.panel.set_sees(context.summary)
        key = self._identity(settings)
        chat = self._chat if self._chat_key == key else None
        if chat is None and self._chat is not None:
            self.new_chat()
        self.panel.clear_banner()
        self.panel.add_question(question)
        self.panel.begin_answer()
        self.panel.set_busy(True)
        event = self.cancellation.renew()
        self._question_step = words.ASSISTANT_WAITING()
        self._building = {}
        building = self._building
        labels = dict(self.host.setting_labels)

        def work(progress: Callable[[int, int, str], None]) -> object:
            active = chat
            try:
                if active is None:
                    secret = self.key_store.key(settings.assistant_provider)
                    provider = self._provider_factory(settings, secret)
                    toolbox = AssistantToolbox(
                        self._reads(),
                        privacy=effective_privacy(settings),
                        proposals=_BridgedProposals(self._bridge, event.is_set),
                        setting_labels=labels,
                        preview_apply=self.host.preview_apply,
                        preview_genres=self.host.preview_genres,
                        preview_cover=self.host.preview_cover,
                        preview_swaps=self.host.preview_swaps,
                    )
                    active = AssistantChat(provider, toolbox)
                building["chat"] = active
                result = active.ask(
                    question,
                    context,
                    is_cancelled=event.is_set,
                    progress=lambda text: progress(0, 0, text),
                )
            except AssistantError as error:
                return ("error", error)
            return ("answer", result)

        self._chat_key = key
        self.runner.start("ask", work)
        return True

    def _reads(self) -> Invoke:
        with self._invoke_lock:
            if self._invoke is None:
                self._invoke = self.host.reads()
            return self._invoke

    def stop(self) -> None:
        if self.runner.busy:
            self.cancellation.request_cancel()
            # A chat accumulates provider replies. Never hand a still-running
            # conversation or its result mailbox to the next question.
            self.runner.leave_read()
            self._chat = None
            self._building = {}
            self.panel.set_busy(False)
            self.panel.answer_stopped(words.ASSISTANT_LEFT())

    def new_chat(self) -> None:
        """Forget the conversation (and a running answer's result)."""

        if self.runner.busy:
            self.cancellation.request_cancel()
            self.runner.leave_read()
            self.panel.set_busy(False)
        self._chat = None
        self._chat_key = None
        # The conversation goes, and with it the offer (a running research keeps going; its card
        # goes with the conversation).
        self._offer = None
        self._research_card = None
        self._expire_preview()
        self.panel.clear_conversation()
        self.panel.clear_banner()
        self.panel.set_usage(TokenUsage())

    @Slot(str, int, int, str)
    def _on_progress(self, _phase: str, _done: int, _total: int, text: str) -> None:
        self._question_step = text or words.ASSISTANT_WAITING()
        self.panel.set_progress(text)

    def _waiting(self, seconds: int) -> None:
        self.panel.set_progress(f"{self._question_step} · {words.WORK_ELAPSED(n=seconds)}")

    @Slot(str, object)
    def _on_answered(self, _phase: str, value: object) -> None:
        self.panel.set_busy(False)
        chat = self._building.get("chat")
        if chat is not None:
            self._chat = chat
            self.panel.set_usage(chat.usage)
        if not isinstance(value, tuple) or len(value) != 2:
            return
        kind, payload = value
        if kind == "error" and isinstance(payload, AssistantError):
            if payload.kind == "cancelled":
                self.panel.answer_stopped(payload.message)
                return
            if payload.kind in {"no_key", "key_refused"}:
                self.refresh()
            self.panel.answer_failed(payload.message)
            return
        if kind == "answer" and isinstance(payload, TurnResult):
            card = self.panel.add_answer(payload)
            if card is not None and payload.proposal is not None:
                self._offer_research(card, payload.proposal)
            if payload.apply_preview is not None and self.host.confirm_apply is not None:
                button = self.panel.add_apply_preview(payload.apply_preview)
                self._show_preview_offer(button, payload.apply_preview)
            elif payload.change_preview is not None and self.host.confirm_change is not None:
                button = self.panel.add_change_preview(payload.change_preview)
                self._show_preview_offer(button, payload.change_preview)

    def _show_preview_offer(
        self, button: QPushButton, preview: ApplyPreview | ChangePreview
    ) -> None:
        self._preview_offer = (button, preview)
        button.clicked.connect(lambda checked=False: self._confirm_preview(button))

    def _expire_preview(self) -> None:
        offer, self._preview_offer = self._preview_offer, None
        if offer is not None and shiboken6.isValid(offer[0]):
            set_action_blocker(offer[0], "This preview expired. Preview the change again.")

    def _confirm_preview(self, button: QPushButton) -> None:
        offer = self._preview_offer
        if self._shut_down:
            return
        reason = ""
        if self.busy:
            reason = waits_for("the Assistant's answer")
        elif offer is None or offer[0] is not button:
            reason = "This preview expired. Preview the change again."
        if report_blocker(reason, self.panel.show_banner) or offer is None:
            return
        button.setEnabled(False)
        preview = offer[1]
        if isinstance(preview, ApplyPreview):
            started = self.host.confirm_apply is not None and self.host.confirm_apply(preview)
        else:
            started = self.host.confirm_change is not None and self.host.confirm_change(preview)
        if started:
            if self._preview_offer is offer:
                self._expire_preview()
            if shiboken6.isValid(button):
                status = {
                    ApplyPreview: "Apply started",
                    GenreRepairPreview: "Repair started",
                    ReviewCoverPreview: "Preview opened",
                    DuplicateReauditPreview: "Swaps started",
                }
                button.setText(status[type(preview)])
        elif self._preview_offer is offer and shiboken6.isValid(button):
            button.setEnabled(True)

    @Slot(str, str)
    def _on_failed(self, _phase: str, message: str) -> None:
        self.panel.set_busy(False)
        chat = self._building.get("chat")
        if chat is not None:
            self.panel.set_usage(chat.usage)
        self.panel.answer_failed(f"The Assistant could not answer: {message}")

    # -- the propose path ---------------------------------------------------------------------

    def _check_on_gui_thread(self, request: ProposalRequest) -> ProposalCheck:
        if self._shut_down:
            return ProposalCheck(False, "The window is closing.")
        return self.host.check_research(request)

    @property
    def offer(self) -> ProposalRequest | None:
        """The offer the user may still start, if any."""

        return None if self._offer is None else self._offer[1]

    def _offer_research(self, card: ProposalCard, request: ProposalRequest) -> None:
        previous = self._offer
        if previous is not None and shiboken6.isValid(previous[0]) and previous[0].offered:
            previous[0].set_expired("a newer offer replaced this one.")
        self._offer = (card, request)
        card.start_requested.connect(lambda chosen=card: self.start_offer(chosen))
        card.decline_requested.connect(lambda chosen=card: self.decline_offer(chosen))
        card.review_requested.connect(lambda paths=request.paths: self.host.review_tracks(paths))

    def start_offer(self, card: ProposalCard) -> bool:
        """Start Deep Research: the user's click on the current offer, checked again now."""

        offer = self._offer
        if offer is None or offer[0] is not card or not card.offered or self._shut_down:
            return False
        request = offer[1]
        outcome = self.host.start_research(request)
        if not outcome.started:
            card.set_refused(outcome.message)
            return False
        self._offer = None
        card.set_started()
        self._research_card = card
        self._research_paths = request.paths
        return True

    def decline_offer(self, card: ProposalCard) -> None:
        """Not now: the offer ends and nothing starts."""

        offer = self._offer
        if offer is None or offer[0] is not card:
            return
        self._offer = None
        card.set_declined()

    def research_finished(self, paths: tuple[str, ...]) -> None:
        """The window's Deep Research the user started from an offer ended: update its card."""

        card = self._research_card
        if not paths or card is None or not shiboken6.isValid(card):
            return
        if not {path.casefold() for path in paths} <= {
            path.casefold() for path in self._research_paths
        }:
            return
        waiting = self.host.waiting_in_review(paths)
        if waiting:
            noun = "proposal" if waiting == 1 else "proposals"
            card.set_finished(
                f"Prepared: {waiting:,} {noun} in Review. Nothing is written until you approve "
                "and apply."
            )
        else:
            card.set_finished("Deep Research finished: nothing to propose for these tracks.")
        self._research_card = None

    # -- links --------------------------------------------------------------------------------

    def _follow_link(self, link: object) -> None:
        if not isinstance(link, ResultLink):
            return
        if link.kind == "library_search":
            self.host.library_search(link.text)
        elif link.kind == "library_tracks":
            self.host.show_tracks(link.paths, link.label)
        elif link.kind == "review_tracks":
            self.host.review_tracks(link.paths)
        elif link.kind == "workspace":
            self.host.open_workspace(link.workspace)

    # -- the window closes --------------------------------------------------------------------

    def shutdown(self) -> None:
        """Cancel a running question and drop its result; the window is closing."""

        self._shut_down = True
        self._expire_preview()
        self.cancellation.request_cancel()
        if self.runner.busy:
            self.runner.discard()
        if shiboken6.isValid(self.panel):
            self.panel.hide()


__all__ = [
    "AssistantCancellation",
    "AssistantController",
    "AssistantHost",
    "ConsentStore",
    "DatabaseConsentStore",
    "MemoryConsentStore",
    "ask_secret",
]
