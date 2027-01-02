"""Ask at the click when an action needs writing and this window is read-only (0.9.7).

Owner ruling (21 Dec 2026): when the user starts anything that needs to write while this window
is read-only, BeatNeat says at the click why it is blocked (which program writes now) and asks
whether to switch this window to writing. A status-bar line alone is not enough.

* One box. Before it opens, the window reads what the background server is doing (as Take over
  writing does). When the server has no work in flight, **Yes** switches at once: the drain, the
  exit and the lease of Take over writing, with startup recovery first. When it has work in
  flight, the same box offers **Switch when the server is idle** (the take-over's recommended
  wait) and **Switch now** (its Drain now). **No** is the default button and changes nothing.
  Once this window writes, the action that asked starts again (it checks everything again, and
  asks its own confirmations); any other ending says that it did not start.
* A retry bound to what was clicked (``SameClick``: the selection, a preview, the dialog) runs
  only when that is still what is selected; else the window says to click again.
* 0.9.13 (owner, 2 Jan 2027): a click whose change the background server would make asks the
  same before anything starts (``WriterLeaseController.server_click``), with a third answer,
  **Let the server do it**. That answer counts until this window writes, so it is asked once.
* When this window cannot take writing over (another BeatNeat window, an AI app's helper, a
  server on another computer, a server whose status cannot be read, another program), the box
  says who writes and how writing is freed, with one OK button.
* ``ReadOnlyReason``: a control's reason that is only "this window is read-only". Such a control
  stays clickable, and its click asks.

``WriteAccessDialogs.ask`` builds the box and opens it without blocking (window-modal, as the
window's other answers to a click); tests replace ``ask``. The writer-lease controller decides
when to ask (``WriterLeaseController.ask_to_write``).
"""

from __future__ import annotations

import socket
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, Protocol

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QMessageBox, QWidget

from beatneat.db.writer_lease import LeaseHolder
from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import ReadOnlyReason, ShownAction, WriterOffer, ask_at_click
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND
from beatneat.ui.notices import show_notice
from beatneat.ui.writer_takeover import API_SERVER_KIND, MCP_SERVER_KIND

if TYPE_CHECKING:
    from beatneat.ui.writer_takeover_dialog import TakeoverChoice

    # How the box was answered: the way to switch, or the server makes the change.
    type WriteAnswer = TakeoverChoice | Literal["server"]

__all__ = [
    "GONE",
    "NOW_QUIET_TEXT",
    "NOW_RUNNING_TEXT",
    "QUESTION_NAME",
    "QUESTION_TITLE",
    "SWITCH_QUESTION",
    "WAIT_SWITCH_TEXT",
    "ReadOnlyReason",
    "SameClick",
    "WriteAccessAsk",
    "WriteAccessDialogs",
    "WriteBlocked",
    "WriteRefusal",
    "ask_at_click",
    "read_targets",
    "who_writes",
]

QUESTION_NAME: Final = "writeAccessQuestion"
QUESTION_TITLE: Final = words.WRITE_ASK_TITLE
SWITCH_QUESTION: Final = words.WRITE_ASK_SWITCH
WAIT_SWITCH_TEXT: Final = words.WRITE_ASK_WAIT
NOW_RUNNING_TEXT: Final = words.WRITE_ASK_NOW_RUNNING
NOW_QUIET_TEXT: Final = words.WRITE_ASK_NOW_QUIET


class WriteRefusal(Protocol):
    """Why a write may not start now, else ``None`` (0.9.7): at a click (``ask``) a refusal
    because this window is read-only also asks whether to switch to writing (``retry``: what
    starts again once it writes). A check that only reads the reason passes ``ask=False``."""

    def __call__(
        self, action: str = ..., *, ask: bool, retry: Callable[[], None] | None = ...
    ) -> str | None: ...


# 0.9.8: a page's hook for a click that writes: ``True`` when it may not write now (it said why
# and, read-only, asked whether to switch this window to writing; ``retry`` starts once it does).
type WriteBlocked = Callable[[str, Callable[[], None] | None], bool]


GONE: Final = object()  # what was clicked is gone (its window closed)


def read_targets(targets: Callable[[], object]) -> object:
    """What ``targets`` says is clicked now; ``GONE`` once its widget was deleted."""

    try:
        return targets()
    except RuntimeError:  # "Internal C++ object already deleted"
        return GONE


@dataclass(frozen=True, slots=True)
class SameClick:
    """A retry for what was clicked (0.9.7): ``targets`` (the selection, the preview, the
    dialog) is read when the question opens and again just before ``run``. The take-over can
    take minutes and its progress window is not modal: when what is selected changed, or the
    widget is gone, nothing runs and the window says to click ``button`` again."""

    run: Callable[[], None]
    targets: Callable[[], object]
    button: str

    def __call__(self) -> None:
        self.run()


@dataclass(frozen=True, slots=True)
class WriteAccessAsk:
    """What the box says: the action, who writes now, and whether this window can switch."""

    action: str
    holder: LeaseHolder | None
    offer: WriterOffer
    can_switch: bool
    continues: bool
    # What switching does to the server and what it is doing (the take-over's confirmation).
    details: str = ""
    # The server has work in flight: switch when it is idle, or now (else Yes switches at once).
    waits: bool = False
    running: bool = False  # an operation runs on the server now
    unreadable: str = ""  # why the server's status could not be read (no switch offered)
    server_can: bool = False  # the background server can make this change itself (0.9.13)

    @property
    def text(self) -> str:
        # Most callers name their action in English: a translation says the rest without it.
        if isinstance(self.action, ShownAction) or not viewing_draft():
            needs = words.WRITE_ASK_NEEDS(action=self.action.strip() or "make this change")
        else:
            needs = words.WRITE_ASK_NEEDS_PLAIN()
        return f"{needs} {who_writes(self.holder)}"

    @property
    def informative(self) -> str:
        if self.can_switch:
            then = words.WRITE_ASK_CONTINUES() if self.continues else words.WRITE_ASK_AGAIN()
            # The details name the two ways to switch when the server has work in flight.
            how = "" if self.waits else f"{words.WRITE_ASK_YES()} "
            details = f"{self.details}\n\n" if self.details else ""
            server = f"{words.WRITE_ASK_SERVER_DOES()}\n" if self.server_can else ""
            return f"{SWITCH_QUESTION()}\n\n{details}{how}{then}\n{server}{words.WRITE_ASK_NO()}"
        if self.server_can:
            return (
                f"{self._why_no_switch}\n\n{words.WRITE_ASK_SERVER_DOES()}\n{words.WRITE_ASK_NO()}"
            )
        return self._why_no_switch

    @property
    def _why_no_switch(self) -> str:
        if self.unreadable:
            return words.WRITE_ASK_UNREADABLE(reason=self.unreadable)
        return {
            WriterOffer.HELPER: words.WRITER_HELPER,
            WriterOffer.WINDOW: words.WRITER_WINDOW,
            WriterOffer.SERVER: words.WRITER_SERVER,
            WriterOffer.PROCESS: words.WRITER_PROCESS,
            WriterOffer.TAKE_OVER: words.WRITER_SERVER,
            WriterOffer.CHECK: words.WRITER_SERVER,
            WriterOffer.CHECKING: words.WRITER_SERVER,
        }[self.offer]()

    @property
    def now_text(self) -> str:
        return NOW_RUNNING_TEXT() if self.running else NOW_QUIET_TEXT()


def who_writes(holder: LeaseHolder | None, *, host: str | None = None) -> str:
    """Which program writes the library now, in plain words (one sentence)."""

    if holder is None:
        return words.WRITE_ASK_WRITES_NOW(program=words.WRITE_ASK_PROGRAM())
    process = (
        words.WRITE_ASK_PROCESS(id=str(holder.process_id))
        if holder.process_id
        else words.WRITE_ASK_ITS_PROCESS()
    )
    if holder.kind == API_SERVER_KIND:
        here = socket.gethostname() if host is None else host
        if holder.host and holder.host.casefold() != here.casefold():
            name = words.WRITE_ASK_SERVER_ON(host=holder.host, process=process)
        else:
            name = words.WRITE_ASK_SERVER(process=process)
    elif holder.kind == MCP_SERVER_KIND:
        name = words.WRITE_ASK_HELPER(process=process)
    elif holder.kind == DESKTOP_WRITER_KIND:
        name = words.WRITE_ASK_WINDOW(process=process)
    else:
        name = words.WRITE_ASK_PROGRAM_NAMED(kind=holder.kind, process=process)
    sentence = words.WRITE_ASK_WRITES_NOW(program=name)
    if holder.quiet_since:
        sentence += f" {words.WRITE_ASK_QUIET(when=str(holder.quiet_since))}"
    return sentence


class WriteAccessDialogs:
    """Builds and opens the question (tests replace ``ask``)."""

    @staticmethod
    def build(parent: QWidget | None, ask: WriteAccessAsk) -> QMessageBox:
        box = show_notice(
            "box",
            (QMessageBox.Icon.Warning if ask.waits else QMessageBox.Icon.Question)
            if ask.can_switch
            else QMessageBox.Icon.Information,
            QUESTION_TITLE(),
            ask.text,
            parent=parent,
        )
        box.setObjectName(QUESTION_NAME)
        box.setInformativeText(ask.informative)
        if ask.can_switch and ask.waits:
            wait = box.addButton(WAIT_SWITCH_TEXT(), QMessageBox.ButtonRole.AcceptRole)
            wait.setObjectName("writeAccessWaitButton")
            now = box.addButton(ask.now_text, QMessageBox.ButtonRole.DestructiveRole)
            now.setObjectName("writeAccessNowButton")
            keep = box.addButton(QMessageBox.StandardButton.No)
            keep.setText(f"&{words.WRITE_ASK_NO_BUTTON()}")
            keep.setObjectName("writeAccessKeepButton")
            box.setDefaultButton(keep)
            box.setEscapeButton(keep)
        elif ask.can_switch:
            box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            # The question's text names both buttons, so they speak its language.
            for button, name, text in (
                (
                    QMessageBox.StandardButton.Yes,
                    "writeAccessSwitchButton",
                    words.WRITE_ASK_YES_BUTTON,
                ),
                (QMessageBox.StandardButton.No, "writeAccessKeepButton", words.WRITE_ASK_NO_BUTTON),
            ):
                box.button(button).setObjectName(name)
                box.button(button).setText(f"&{text()}")
            # As the take-over's confirmation: Enter asks nothing of the server.
            box.setDefaultButton(QMessageBox.StandardButton.No)
            box.setEscapeButton(QMessageBox.StandardButton.No)
        elif ask.server_can:
            box.setStandardButtons(QMessageBox.StandardButton.No)
            box.button(QMessageBox.StandardButton.No).setObjectName("writeAccessKeepButton")
            box.button(QMessageBox.StandardButton.No).setText(f"&{words.WRITE_ASK_NO_BUTTON()}")
            box.setDefaultButton(QMessageBox.StandardButton.No)
            box.setEscapeButton(QMessageBox.StandardButton.No)
        else:
            box.setStandardButtons(QMessageBox.StandardButton.Ok)
        if ask.server_can:
            server = box.addButton(
                words.WRITE_ASK_SERVER_BUTTON(), QMessageBox.ButtonRole.AcceptRole
            )
            server.setObjectName("writeAccessServerButton")
        box.setAccessibleName(QUESTION_TITLE())
        box.setAccessibleDescription(f"{ask.text} {ask.informative}")
        return box

    @staticmethod
    def choice(box: QMessageBox, ask: WriteAccessAsk) -> WriteAnswer | None:
        """``wait``, ``now`` or ``server`` as the box was answered; ``None`` for No (or OK)."""

        if not ask.can_switch and not ask.server_can:
            return None
        # No button when the box closed with its window (the window's close): nothing.
        clicked: object = box.clickedButton()
        name = clicked.objectName() if isinstance(clicked, QAbstractButton) else ""
        if name == "writeAccessWaitButton":
            return "wait"
        if name == "writeAccessNowButton":
            return "now"
        if name == "writeAccessServerButton":
            return "server"
        # Yes while the server has no work in flight: the take-over's idle wait passes at once.
        return "wait" if name == "writeAccessSwitchButton" else None

    @classmethod
    def ask(
        cls,
        parent: QWidget | None,
        ask: WriteAccessAsk,
        answered: Callable[[WriteAnswer | None], None],
    ) -> QMessageBox:
        """Open the box without blocking; ``answered`` gets the way to switch, else ``None``."""

        box = cls.build(parent, ask)

        def finished(_result: int) -> None:
            answered(cls.choice(box, ask))

        box.finished.connect(finished)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()
        return box
