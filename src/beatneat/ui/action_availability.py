"""Use the same available-at message in controls and their command handlers."""

from collections.abc import Callable
from enum import Enum, auto

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget

from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as words

_JOB_NAMES = {
    "scan": "scan",
    "scanning": "scan",
    "fingerprint": "fingerprinting",
    "fingerprinting": "fingerprinting",
    "identification": "research",
    "identifying": "research",
    "researching": "research",
    "audio_integrity": "audio check",
    "frame_repair": "final-frame repair",
    "lossless_repair": "audio repair",
    "library_processing": "library processing",
    "full_auto": "Full Auto run",
    "full_auto_end": "Full Auto run",
    "exact_duplicate": "duplicate check",
    "duplicate_write": "duplicate removal",
    "file_recovery": "file recovery",
    "duplicate_recycle": "duplicate removal",
    "removing duplicate copies": "duplicate removal",
    "auto_deduplicate": "duplicate removal",
    "library_delete": "library removal",
    "cover_art": "cover search",
    "artwork_preflight": "cover preview",
    "artwork_mutation": "cover write",
    "file_preflight": "Apply preview",
    "file_mutation": "Apply",
    "filename_preflight": "rename preview",
    "filename_mutation": "rename",
    "maintenance": "database maintenance",
    "plex_sync": "Plex synchronization",
}


def waits_for(job: str) -> str:
    label = job.strip()
    key = label.casefold()
    if key in _JOB_NAMES:
        label = f"the {_JOB_NAMES[key]}"
    elif not key.startswith(("the ", "opening ", "checking ", "reading ", "preparing ")):
        label = f"the {key}"
    return f"Available when {label} finishes."


class WriterOffer(Enum):
    """The action or explanation for this window, never authority to start a change."""

    TAKE_OVER = auto()
    CHECK = auto()
    CHECKING = auto()
    HELPER = auto()
    WINDOW = auto()
    SERVER = auto()
    PROCESS = auto()


_WRITER_REASONS = {
    WriterOffer.TAKE_OVER: words.WRITER_ANSWERED,
    WriterOffer.CHECK: words.WRITER_WAITING,
    WriterOffer.CHECKING: words.WRITER_CHECKING,
    WriterOffer.HELPER: words.WRITER_HELPER,
    WriterOffer.WINDOW: words.WRITER_WINDOW,
    WriterOffer.SERVER: words.WRITER_SERVER,
    WriterOffer.PROCESS: words.WRITER_PROCESS,
}


def read_only_reason(action: str = "", *, offer: WriterOffer = WriterOffer.PROCESS) -> str:
    """Use a complete translated explanation when the caller's verb is English."""
    if offer is WriterOffer.TAKE_OVER and action and not viewing_draft():
        return (
            "This window is read-only while the background server writes. "
            f"Take over writing to {action}."
        )
    return _WRITER_REASONS[offer]()


def display_writer_reason(message: str) -> str:
    """A worker has no draft catalog. Translate only our own full, known explanations."""
    for reason in _WRITER_REASONS.values():
        if reason.text == message:
            return reason()
    return message


def server_read_only_reason(action: str) -> str:
    """An established server connection cannot perform this particular operation."""
    return read_only_reason(action, offer=WriterOffer.TAKE_OVER)


class ShownAction(str):
    """0.9.9: an action named in the window's language ("make changes with this tool"). Any other
    action is an English phrase, which a translated sentence leaves out."""


class ReadOnlyReason(str):
    """Why a control can't act now, when the only reason is that this window is read-only
    (0.9.7, owner ruling): the control stays clickable, and its click asks to switch this
    window to writing (``ask``, for ``action``)."""

    action: str
    ask: Callable[[], object] | None

    def __new__(
        cls, text: str, action: str, ask: Callable[[], object] | None = None
    ) -> "ReadOnlyReason":
        reason = super().__new__(cls, text)
        reason.action = action
        reason.ask = ask
        return reason


def ask_at_click(reason: str | None) -> str | None:
    """``reason`` refused a click: when it is only that this window is read-only, ask whether
    to switch to writing (0.9.7). ``reason`` back, for the caller to show."""

    if isinstance(reason, ReadOnlyReason) and reason.ask is not None:
        ask, reason.ask = reason.ask, None  # one click asks once, however often it is shown
        ask()
    return reason


def report_blocker(reason: str, show: Callable[[str], object]) -> bool:
    """Show why a click can't act (at the click: a read-only reason also asks, 0.9.7)."""

    if reason:
        show(reason)
        ask_at_click(reason)
        return True
    return False


def set_action_blocker(control: QWidget | QAction, reason: str, *, enabled: bool = True) -> None:
    """Disable an unavailable command and restore its ordinary tooltip when it returns."""
    original = control.property("unblockedToolTip")
    if reason:
        if original is None:
            control.setProperty("unblockedToolTip", control.toolTip())
        control.setToolTip(reason)
    elif isinstance(original, str):
        control.setToolTip(original)
        control.setProperty("unblockedToolTip", None)
    # 0.9.7 (owner ruling): only read-only: clickable; the click reports it, and asks.
    control.setEnabled(enabled and (not reason or isinstance(reason, ReadOnlyReason)))
