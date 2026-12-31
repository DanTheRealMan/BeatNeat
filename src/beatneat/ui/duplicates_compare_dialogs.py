"""Duplicates' words and questions for a paused comparison (0.8.61).

Every long job has Start, Pause, Continue and Cancel. A comparison of the library's copies keeps
its progress when it pauses (``automation/duplicate_compare_checkpoint``), also when the app
closes, so:

* **Start** (Compare copies, Compare again) asks first when a paused comparison exists: Continue
  from the next group (the default) or Start over, which asks again before it discards the
  progress. One that can't continue says why, and offers Start over.
* **Cancel** asks before it discards the progress.

The questions are plain message boxes; the window passes them as the controller's hooks, so the
tests answer them.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from PySide6.QtWidgets import QMessageBox, QWidget

from beatneat.ui import review_messages as msg
from beatneat.ui.notices import show_notice

UNIT = "groups of copies"


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def progress_words(status: Mapping[str, Any]) -> str:
    """ "4,000 of 12,000 groups of copies done · 33 %"."""

    done = _int(status.get("groups_done"))
    total = _int(status.get("groups_total"))
    percent = status.get("percent")
    words = msg.DUP_PAUSE_PROGRESS(done=done, total=total)
    return f"{words} · {percent} %" if isinstance(percent, int) else words


def _local_time(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return f"{datetime.fromisoformat(value).astimezone():%H:%M}"
    except ValueError:
        return None


def paused_sentence(status: Mapping[str, Any]) -> str:
    """The status line's words for a paused comparison (or one that can't continue)."""

    if not status.get("exists"):
        return ""
    if status.get("running"):
        return msg.DUP_PAUSE_RUNNING(progress=progress_words(status))
    if not status.get("can_continue"):
        reason = str(status.get("reason") or "")
        return msg.DUP_PAUSE_UNAVAILABLE(reason=reason)
    at = _local_time(status.get("paused_at"))
    if status.get("paused"):
        when = msg.DUP_PAUSE_AT(time=at) if at else ""
        return msg.DUP_PAUSE_PAUSED(when=when, progress=progress_words(status))
    return msg.DUP_PAUSE_STOPPED(progress=progress_words(status))


def next_group_words(status: Mapping[str, Any]) -> str:
    """ "Continue from group 4,001 of 12,000"."""

    done = _int(status.get("groups_done"))
    total = _int(status.get("groups_total"))
    return msg.DUP_PAUSE_NEXT(index=min(done + 1, total), total=total)


def ask_paused_comparison(parent: QWidget | None, status: Mapping[str, Any]) -> str:
    """Start with a paused comparison: ``"continue"`` (the default), ``"start_over"`` or ``""``
    (not now). One that can't continue offers Start over only, and says why."""

    box = show_notice("box", parent)
    box.setIcon(QMessageBox.Icon.Question)
    if not status.get("can_continue"):
        box.setWindowTitle(msg.DUP_PAUSE_NO_RESUME())
        box.setText(
            msg.DUP_PAUSE_REASON(
                progress=progress_words(status), reason=str(status.get("reason") or "")
            )
        )
        box.setInformativeText(msg.DUP_PAUSE_FROM_START())
        start = box.addButton(msg.DUP_PAUSE_RESTART(), QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton(msg.DUP_PAUSE_LATER(), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(later)
        box.setEscapeButton(later)
        box.exec()
        return "start_over" if box.clickedButton() is start else ""
    box.setWindowTitle(msg.DUP_PAUSE_CONTINUE())
    opening = msg.DUP_PAUSE_WHERE if status.get("paused") else msg.DUP_PAUSE_INTERRUPTED
    box.setText(opening(progress=progress_words(status)))
    box.setInformativeText(msg.DUP_PAUSE_EXPLAINED())
    resume = box.addButton(next_group_words(status), QMessageBox.ButtonRole.AcceptRole)
    again = box.addButton(msg.DUP_PAUSE_AGAIN(), QMessageBox.ButtonRole.DestructiveRole)
    later = box.addButton(msg.DUP_PAUSE_LATER(), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(resume)
    box.setEscapeButton(later)
    box.exec()
    clicked = box.clickedButton()
    if clicked is resume:
        return "continue"
    return "start_over" if clicked is again else ""


def confirm_start_over(parent: QWidget | None, status: Mapping[str, Any]) -> bool:
    """Start over discards the paused comparison's progress: asked first."""

    box = show_notice("box", parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(msg.DUP_PAUSE_ASK_RESTART())
    box.setText(msg.DUP_PAUSE_DISCARD(progress=progress_words(status)))
    box.setInformativeText(msg.DUP_PAUSE_STAYS())
    start = box.addButton(msg.DUP_PAUSE_RESTART(), QMessageBox.ButtonRole.DestructiveRole)
    keep = box.addButton(msg.DUP_PAUSE_KEEP_PAUSED(), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(keep)
    box.setEscapeButton(keep)
    box.exec()
    return box.clickedButton() is start


def confirm_cancel(parent: QWidget | None, status: Mapping[str, Any]) -> bool:
    """Cancel discards the comparison's progress: asked first."""

    box = show_notice("box", parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(msg.DUP_PAUSE_CANCEL())
    done = f" ({progress_words(status)})" if status.get("exists") else ""
    box.setText(msg.DUP_PAUSE_DISCARD_CANCEL(done=done))
    box.setInformativeText(msg.DUP_PAUSE_STAYS_CANCEL())
    cancel = box.addButton(msg.DUP_PAUSE_STOP(), QMessageBox.ButtonRole.DestructiveRole)
    keep = box.addButton(msg.DUP_PAUSE_KEEP(), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(keep)
    box.setEscapeButton(keep)
    box.exec()
    return box.clickedButton() is cancel


__all__ = [
    "ask_paused_comparison",
    "confirm_cancel",
    "confirm_start_over",
    "next_group_words",
    "paused_sentence",
    "progress_words",
]
