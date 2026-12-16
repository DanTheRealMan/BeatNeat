"""The Assistant side panel: the view only (``ui/assistant_controller`` drives it).

The panel opens beside the current workspace, on the right side it shares with Help (one at a
time), and pushes the workspace aside like Help (``help_panel.PANEL_WIDTH``). From the top:

* the header: ASSISTANT, the provider and model (a menu: New chat, Assistant settings…, Store
  key…) and Close;
* what it sees ("Sees: Library · 3 selected tracks") and its authority in one line;
* an error banner (errors are banners, never completion messages), hidden until needed;
* the setup card while the Assistant is not ready (choose a provider, store a key, confirm the
  privacy choice), else the conversation: your questions, its answers, what it read and
  offered ("Read: library search, albums · Offered Deep Research of 43 tracks (not started)"),
  result links ("Show the 38 albums in Library") and the offer's card: "Prepare proposals for 43
  tracks with Deep Research?" with Start Deep Research and Not now (nothing starts without the
  click), then the research's progress, "Prepared: N proposals in Review" and Review them;
* the input (Enter sends, Shift+Enter starts a new line), the line that says what is sent and
  the chat's token count, Stop while it works and Send.

Answers are plain text. Escape closes the panel and returns the focus where it was. Every colour
and type style comes from the theme (``ui/guidance_theme``).
"""

from __future__ import annotations

from typing import Literal

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QAction, QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.assistant_chat import TurnResult
from beatneat.application.assistant_setup import Readiness
from beatneat.application.assistant_tools import (
    ApplyPreview,
    ChangePreview,
    GenreRepairPreview,
    ResultLink,
    ReviewCoverPreview,
)
from beatneat.domain.ai_evidence import dollars
from beatneat.domain.assistant import TokenUsage
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.action_icons import NO_ACTION_ICON
from beatneat.ui.help_panel import PANEL_WIDTH

AUTHORITY_LINE = "Reads and proposes; you decide what runs and confirm every write."
INPUT_PLACEHOLDER = "Ask about your library…"


def _label(text: str, object_name: str, *, selectable: bool = False) -> QLabel:
    label = QLabel(text)
    label.setObjectName(object_name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if selectable:
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
    return label


def _button(text: str, object_name: str, *, kind: str | None = None, icon: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(object_name)
    if kind is not None:
        button.setProperty("kind", kind)
    if icon:
        button.setProperty("actionIcon", icon)
    else:
        # Words only (decorate_action_buttons skips it).
        button.setProperty("documentationLink", True)
    button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return button


def usage_text(usage: TokenUsage) -> str:
    """ "this chat: 4,210 tokens" ("at least" when a provider reported no usage)."""

    if not usage.total and usage.reported:
        return "this chat: no tokens yet"
    prefix = "" if usage.reported else "at least "
    cost = f" · estimated {dollars(usage.cost_microusd)}" if usage.cost_microusd else ""
    return f"this chat: {prefix}{usage.total:,} tokens{cost}"


type OfferState = Literal["offered", "started", "finished", "declined", "expired"]


class ProposalCard(QFrame):
    """An offer to prepare proposals with Deep Research, and what became of it.

    Nothing starts until the user clicks Start Deep Research (``start_requested``); Not now
    (``decline_requested``) ends the offer. A started research shows its progress and Review
    them; a newer offer or a new chat expires an offer that was not started.
    """

    start_requested = Signal()
    decline_requested = Signal()
    review_requested = Signal()

    def __init__(self, tracks: int, reason: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("assistantProposalCard")
        self.setAccessibleName("Offer to prepare proposals")
        self.tracks = tracks
        self.state: OfferState = "offered"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        self.title = _label(
            f"Prepare proposals for {_tracks(tracks)} with Deep Research?",
            "assistantProposalTitle",
        )
        layout.addWidget(self.title)
        self.reason = _label(reason, "assistantProposalReason", selectable=True)
        layout.addWidget(self.reason)
        self.status = _label(
            "Nothing has started. Deep Research looks each track up online under your album "
            "rules and puts its results in Review; no file changes until you approve and apply.",
            "assistantProposalStatus",
        )
        layout.addWidget(self.status)
        self.action_row = QWidget()
        self.action_row.setObjectName("assistantProposalActions")
        actions = QHBoxLayout(self.action_row)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.start_button = _button(
            "Start Deep Research", "assistantStartResearchButton", kind="primary"
        )
        self.start_button.setAccessibleName(f"Start Deep Research of {_tracks(tracks)}")
        self.start_button.setToolTip(
            "Research these tracks now; the results become proposals in Review. Nothing is written "
            "to a file."
        )
        self.start_button.clicked.connect(self.start_requested)
        actions.addWidget(self.start_button)
        self.decline_button = _button("Not now", "assistantDeclineResearchButton", kind="quiet")
        self.decline_button.setAccessibleName("Do not start the research")
        self.decline_button.clicked.connect(self.decline_requested)
        actions.addWidget(self.decline_button)
        actions.addStretch(1)
        layout.addWidget(self.action_row)
        self.review_button = _button(
            "Review them", "assistantReviewProposalsButton", kind="primary"
        )
        self.review_button.setAccessibleName("Review the prepared proposals")
        self.review_button.clicked.connect(self.review_requested)
        self.review_button.hide()
        layout.addWidget(self.review_button, 0, Qt.AlignmentFlag.AlignLeft)

    @property
    def offered(self) -> bool:
        return self.state == "offered"

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def set_refused(self, message: str) -> None:
        """The click found the research could not start: the offer stays, with the reason."""

        self.set_status(f"Not started: {message}")

    def set_started(self) -> None:
        self.state = "started"
        self.setAccessibleName("Deep Research started")
        self.title.setText(f"Deep Research of {_tracks(self.tracks)} started")
        self.set_status(
            "Researching… proposals appear in Review as each track finishes. Nothing is written "
            "until you approve and apply."
        )
        self.action_row.hide()
        self.review_button.show()

    def set_finished(self, text: str) -> None:
        self.state = "finished"
        self.set_status(text)

    def set_declined(self) -> None:
        self.state = "declined"
        self.set_status("Not started.")
        self.action_row.hide()

    def set_expired(self, reason: str) -> None:
        self.state = "expired"
        self.set_status(f"Not started: {reason}")
        self.action_row.hide()


def _tracks(count: int) -> str:
    return f"{count:,} track" if count == 1 else f"{count:,} tracks"


class AssistantPanel(QFrame):
    """The Assistant beside the workspace: setup, the conversation and the input."""

    closed = Signal()
    send_requested = Signal(str)
    stop_requested = Signal()
    new_chat_requested = Signal()
    settings_requested = Signal()
    store_key_requested = Signal()
    # The setup card's action: "settings", "store_key" or "confirm".
    setup_action_requested = Signal(str)
    link_activated = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("assistantPanel")
        self.setAccessibleName("Assistant")
        self.setFixedWidth(PANEL_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("ASSISTANT")
        title.setObjectName("assistantPanelLabel")
        title.setAccessibleName("Assistant")
        header.addWidget(title)
        self.identity_button = QToolButton()
        self.identity_button.setObjectName("assistantIdentityButton")
        self.identity_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.identity_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.identity_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.identity_button.setAccessibleName("Provider and model")
        self.identity_button.setToolTip("Who answers. Start a new chat or change the provider.")
        self.menu = QMenu(self.identity_button)
        self.menu.setObjectName("assistantMenu")
        self.new_chat_action = QAction("New chat", self.menu)
        self.new_chat_action.setObjectName("assistantNewChatAction")
        self.new_chat_action.triggered.connect(self.new_chat_requested)
        self.settings_action = QAction("Assistant settings…", self.menu)
        self.settings_action.setObjectName("assistantSettingsAction")
        self.settings_action.triggered.connect(self.settings_requested)
        self.store_key_action = QAction("Store key…", self.menu)
        self.store_key_action.setObjectName("assistantStoreKeyAction")
        self.store_key_action.triggered.connect(self.store_key_requested)
        for action in (self.new_chat_action, self.settings_action, self.store_key_action):
            action.setProperty("actionIcon", NO_ACTION_ICON)
            self.menu.addAction(action)
        self.identity_button.setMenu(self.menu)
        header.addWidget(self.identity_button)
        header.addStretch(1)
        self.close_button = _button("Close", "assistantCloseButton", kind="quiet")
        self.close_button.setAccessibleName("Close the Assistant")
        self.close_button.setToolTip(
            "Close the Assistant (Esc); the chat stays until you close the window."
        )
        self.close_button.clicked.connect(self.close_panel)
        header.addWidget(self.close_button)
        layout.addLayout(header)

        self.sees_label = _label("", "assistantSeesLabel")
        self.sees_label.setAccessibleName("What the Assistant sees")
        layout.addWidget(self.sees_label)

        self.banner = QFrame()
        self.banner.setObjectName("assistantBanner")
        self.banner.setAccessibleName("Assistant error")
        banner_layout = QHBoxLayout(self.banner)
        banner_layout.setContentsMargins(10, 8, 8, 8)
        banner_layout.setSpacing(8)
        self.banner_text = _label("", "assistantBannerText", selectable=True)
        banner_layout.addWidget(self.banner_text, 1)
        self.banner_dismiss = _button("Dismiss", "assistantBannerDismissButton", kind="quiet")
        self.banner_dismiss.setAccessibleName("Dismiss the error")
        self.banner_dismiss.clicked.connect(self.clear_banner)
        banner_layout.addWidget(self.banner_dismiss, 0, Qt.AlignmentFlag.AlignTop)
        self.banner.hide()
        layout.addWidget(self.banner)

        self.pages = QStackedWidget()
        self.pages.setObjectName("assistantPages")
        # The setup card.
        self.setup_page = QWidget()
        self.setup_page.setObjectName("assistantSetupPage")
        setup_layout = QVBoxLayout(self.setup_page)
        setup_layout.setContentsMargins(0, 4, 0, 0)
        setup_layout.setSpacing(10)
        self.setup_card = QFrame()
        self.setup_card.setObjectName("assistantSetupCard")
        card_layout = QVBoxLayout(self.setup_card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(8)
        self.setup_title = _label("", "assistantSetupTitle")
        card_layout.addWidget(self.setup_title)
        self.setup_body = _label("", "assistantSetupBody", selectable=True)
        card_layout.addWidget(self.setup_body)
        self.setup_button = _button("", "assistantSetupButton", kind="primary")
        self.setup_button.clicked.connect(self._on_setup_action)
        card_layout.addWidget(self.setup_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.setup_settings_button = _button(
            "Change what is sent…", "assistantSetupSettingsButton", kind="quiet"
        )
        self.setup_settings_button.clicked.connect(self.settings_requested)
        card_layout.addWidget(self.setup_settings_button, 0, Qt.AlignmentFlag.AlignLeft)
        setup_layout.addWidget(self.setup_card)
        setup_layout.addStretch(1)
        self.pages.addWidget(self.setup_page)
        # The conversation.
        self.conversation = QScrollArea()
        self.conversation.setObjectName("assistantConversation")
        self.conversation.setAccessibleName("Conversation with the Assistant")
        self.conversation.setWidgetResizable(True)
        self.conversation.setFrameShape(QFrame.Shape.NoFrame)
        self.conversation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.messages = QWidget()
        self.messages.setObjectName("assistantMessages")
        self.messages_layout = QVBoxLayout(self.messages)
        self.messages_layout.setContentsMargins(0, 4, 4, 4)
        self.messages_layout.setSpacing(12)
        self.empty_hint = _label(
            "Ask about your library: which albums have no cover, what is waiting in Review, "
            "which tracks are on live albums. The Assistant reads; to change anything it "
            "offers Deep Research, which you start, and its proposals wait in Review.",
            "assistantEmptyHint",
        )
        self.messages_layout.addWidget(self.empty_hint)
        self.messages_layout.addStretch(1)
        self.conversation.setWidget(self.messages)
        self.conversation.verticalScrollBar().rangeChanged.connect(self._follow_bottom)
        self._stick_to_bottom = True
        self.pages.addWidget(self.conversation)
        layout.addWidget(self.pages, 1)

        self.input = QPlainTextEdit()
        self.input.setObjectName("assistantInput")
        self.input.setAccessibleName("Message the Assistant")
        self.input.setPlaceholderText(INPUT_PLACEHOLDER)
        self.input.setTabChangesFocus(True)
        self.input.setToolTip("Enter sends; Shift+Enter starts a new line.")
        self.input.setFixedHeight(self.input.fontMetrics().lineSpacing() * 3 + 18)
        self.input.installEventFilter(self)
        layout.addWidget(self.input)
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.privacy_label = _label("", "assistantPrivacyLine")
        self.privacy_label.setAccessibleName("What is sent")
        footer.addWidget(self.privacy_label, 1)
        self.stop_button = _button("Stop", "assistantStopButton", icon="stop")
        self.stop_button.setAccessibleName("Stop the answer")
        self.stop_button.setToolTip("Stop now; nothing more is sent.")
        self.stop_button.clicked.connect(self.stop_requested)
        self.stop_button.hide()
        footer.addWidget(self.stop_button, 0, Qt.AlignmentFlag.AlignTop)
        self.send_button = _button("Send", "assistantSendButton", kind="primary", icon="forward")
        self.send_button.setAccessibleName("Send the question")
        self.send_button.clicked.connect(self._send)
        footer.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(footer)

        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.activated.connect(self.close_panel)
        self._return_focus: QWidget | None = None
        self._pending: QFrame | None = None
        self._pending_label: QLabel | None = None
        self._busy = False
        self._ready = False
        self._usage = TokenUsage()
        self._privacy = ""
        self.set_setup(None)
        self.hide()

    # -- opening and closing ------------------------------------------------------------------

    def open_panel(self, *, return_focus: QWidget | None = None, focus: bool = True) -> None:
        if return_focus is not None and not self.isAncestorOf(return_focus):
            self._return_focus = return_focus
        self.show()
        if focus:
            target = self.input if self._ready else self.setup_button
            target.setFocus(Qt.FocusReason.OtherFocusReason)

    def close_panel(self) -> None:
        if self.isHidden():
            return
        self.hide()
        self.closed.emit()
        target = self._return_focus
        self._return_focus = None
        if target is not None and shiboken6.isValid(target) and not target.isHidden():
            target.setFocus(Qt.FocusReason.OtherFocusReason)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and not event.modifiers():
            event.accept()
            self.close_panel()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            watched is self.input
            and event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}
            and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self._send()
            return True
        return super().eventFilter(watched, event)

    # -- state --------------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def ready(self) -> bool:
        return self._ready

    def set_identity(self, text: str) -> None:
        self.identity_button.setText(f"{text} ▾")
        self.identity_button.setAccessibleDescription(text)

    def set_sees(self, text: str) -> None:
        self.sees_label.setText(f"Sees: {text}. {AUTHORITY_LINE}")

    def set_privacy(self, text: str) -> None:
        self._privacy = text
        self._refresh_footer()

    def set_usage(self, usage: TokenUsage) -> None:
        self._usage = usage
        self._refresh_footer()

    def _refresh_footer(self) -> None:
        line = f"{self._privacy} · {usage_text(self._usage)}" if self._privacy else ""
        self.privacy_label.setText(line)
        self.privacy_label.setToolTip(line)

    def set_setup(self, readiness: Readiness | None) -> None:
        """Show the setup card for ``readiness`` (not ready) or the conversation (ready/None)."""

        self._ready = readiness is not None and readiness.ready
        if readiness is None or readiness.ready:
            self.pages.setCurrentWidget(self.conversation)
        else:
            self.setup_title.setText(readiness.title)
            self.setup_body.setText(readiness.body)
            self.setup_button.setText(readiness.action_label)
            self.setup_button.setProperty("setupAction", readiness.action)
            self.setup_button.setVisible(bool(readiness.action))
            self.setup_button.setAccessibleName(readiness.action_label or readiness.title)
            self.setup_settings_button.setVisible(readiness.action == "confirm")
            self.setup_card.setAccessibleName(readiness.title)
            self.pages.setCurrentWidget(self.setup_page)
        self._refresh_input()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.stop_button.setVisible(busy)
        self._refresh_input()

    def send_blocker(self) -> str:
        if self._busy:
            return waits_for("the Assistant's answer")
        if not self._ready:
            return "Set up the Assistant before sending a question."
        return ""

    def _refresh_input(self) -> None:
        reason = self.send_blocker()
        self.input.setEnabled(self._ready)
        self.input.setReadOnly(bool(reason))
        set_action_blocker(self.send_button, reason)
        set_action_blocker(
            self.new_chat_action, waits_for("the Assistant's answer") if self._busy else ""
        )

    def _on_setup_action(self) -> None:
        action = self.setup_button.property("setupAction")
        if isinstance(action, str) and action:
            self.setup_action_requested.emit(action)

    def _send(self) -> None:
        if report_blocker(self.send_blocker(), self.show_banner):
            return
        text = self.input.toPlainText().strip()
        if text:
            self.send_requested.emit(text)
        else:
            self.show_banner("Enter a question first.")

    def take_input(self) -> str:
        text = self.input.toPlainText().strip()
        self.input.clear()
        return text

    # -- banner -------------------------------------------------------------------------------

    def show_banner(self, text: str) -> None:
        self.banner_text.setText(text)
        self.banner.show()

    def clear_banner(self) -> None:
        self.banner_text.clear()
        self.banner.hide()

    @property
    def banner_message(self) -> str:
        return self.banner_text.text() if not self.banner.isHidden() else ""

    # -- the conversation ---------------------------------------------------------------------

    def _append(self, widget: QWidget) -> None:
        self.empty_hint.hide()
        self._stick_to_bottom = True
        self.messages_layout.insertWidget(self.messages_layout.count() - 1, widget)

    def _follow_bottom(self, _minimum: int, maximum: int) -> None:
        if self._stick_to_bottom:
            self.conversation.verticalScrollBar().setValue(maximum)

    def add_question(self, text: str) -> QFrame:
        bubble = QFrame()
        bubble.setObjectName("assistantQuestion")
        bubble.setAccessibleName("You asked")
        row = QVBoxLayout(bubble)
        row.setContentsMargins(12, 8, 12, 8)
        row.addWidget(_label(text, "assistantQuestionText", selectable=True))
        holder = QWidget()
        holder.setObjectName("assistantQuestionRow")
        holder_layout = QHBoxLayout(holder)
        holder_layout.setContentsMargins(36, 0, 0, 0)
        holder_layout.addWidget(bubble)
        self._append(holder)
        return bubble

    def begin_answer(self) -> None:
        bubble = QFrame()
        bubble.setObjectName("assistantPending")
        bubble.setAccessibleName("The Assistant is working")
        layout = QVBoxLayout(bubble)
        layout.setContentsMargins(12, 8, 12, 8)
        self._pending_label = _label("Thinking…", "assistantPendingText")
        layout.addWidget(self._pending_label)
        self._pending = bubble
        self._append(bubble)

    def set_progress(self, text: str) -> None:
        if self._pending_label is not None and shiboken6.isValid(self._pending_label):
            self._pending_label.setText(text)

    def _end_pending(self) -> None:
        pending = self._pending
        self._pending = None
        self._pending_label = None
        if pending is not None and shiboken6.isValid(pending):
            pending.hide()
            pending.setParent(None)
            pending.deleteLater()

    def add_apply_preview(self, preview: ApplyPreview) -> QPushButton:
        card = QFrame()
        card.setObjectName("assistantApplyPreviewCard")
        layout = QVBoxLayout(card)
        layout.addWidget(
            _label(f"Approved tags for {preview.path.name}", "assistantApplyPreviewTrack")
        )
        review = _button("Review tag changes", "assistantReviewApplyPreviewButton")
        review.setMinimumHeight(24)
        layout.addWidget(review)
        self._append(card)
        return review

    def add_change_preview(self, preview: ChangePreview) -> QPushButton:
        """Show the local action without using the model's prose or tool result."""
        if isinstance(preview, GenreRepairPreview):
            count = int(preview.document["file_count"])
            label = f"Genre repair for {count:,} " + ("track" if count == 1 else "tracks")
            button_text, name = "Review genre changes", "assistantReviewGenrePreviewButton"
        elif isinstance(preview, ReviewCoverPreview):
            label = f"Reviewed cover for {preview.path.name}"
            button_text, name = "Review cover", "assistantReviewCoverPreviewButton"
        else:
            count = int(preview.document["actionable_count"])
            label = f"{count:,} approved duplicate " + ("swap" if count == 1 else "swaps")
            button_text, name = "Review duplicate swaps", "assistantReviewDuplicatePreviewButton"
        card = QFrame()
        card.setObjectName("assistantChangePreviewCard")
        layout = QVBoxLayout(card)
        layout.addWidget(_label(label, "assistantChangePreviewLabel"))
        review = _button(button_text, name)
        review.setMinimumHeight(24)
        layout.addWidget(review)
        self._append(card)
        return review

    def add_answer(self, result: TurnResult) -> ProposalCard | None:
        """Show one answer; returns its proposal card when it offered Deep Research."""

        self._end_pending()
        bubble = QFrame()
        bubble.setObjectName("assistantAnswer")
        bubble.setAccessibleName("The Assistant answered")
        layout = QVBoxLayout(bubble)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        if result.text:
            layout.addWidget(_label(result.text, "assistantAnswerText", selectable=True))
        if result.note:
            layout.addWidget(_label(result.note, "assistantAnswerNote"))
        card: ProposalCard | None = None
        if result.proposal is not None:
            # An offer: the controller starts the research only on its Start button.
            card = ProposalCard(len(result.proposal.paths), result.proposal.reason)
            layout.addWidget(card)
        links = list(result.links)
        if links:
            row = QWidget()
            row.setObjectName("assistantLinks")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)
            for link in links:
                row_layout.addWidget(self._link_button(link))
            row_layout.addStretch(1)
            layout.addWidget(row)
        if result.activity_line:
            activity = _label(result.activity_line, "assistantActivity")
            activity.setAccessibleName(f"What the Assistant did: {result.activity_line}")
            layout.addWidget(activity)
        holder = QWidget()
        holder.setObjectName("assistantAnswerRow")
        holder_layout = QHBoxLayout(holder)
        holder_layout.setContentsMargins(0, 0, 16, 0)
        holder_layout.addWidget(bubble)
        self._append(holder)
        return card

    def _link_button(self, link: ResultLink) -> QPushButton:
        button = _button(link.label, "assistantResultLink")
        button.setAccessibleName(link.label)
        button.clicked.connect(lambda _checked=False, chosen=link: self.link_activated.emit(chosen))
        return button

    def answer_failed(self, message: str) -> None:
        """An error: the working bubble goes and the banner says what happened."""

        self._end_pending()
        self.show_banner(message)

    def answer_stopped(self, message: str) -> None:
        """A stop is no error: a quiet note in the conversation instead of the answer."""

        self._end_pending()
        note = _label(message, "assistantStoppedNote")
        note.setAccessibleName(message)
        self._append(note)

    def clear_conversation(self) -> None:
        self._end_pending()
        while self.messages_layout.count() > 2:
            item = self.messages_layout.takeAt(1)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.empty_hint.show()

    def answers(self) -> list[QFrame]:
        return [
            frame
            for frame in self.messages.findChildren(QFrame, "assistantAnswer")
            if frame.parentWidget() is not None and not frame.isHidden()
        ]


__all__ = ["AUTHORITY_LINE", "AssistantPanel", "OfferState", "ProposalCard", "usage_text"]
