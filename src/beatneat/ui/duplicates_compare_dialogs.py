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

UNIT = "groups of copies"


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def progress_words(status: Mapping[str, Any]) -> str:
    """ "4,000 of 12,000 groups of copies done · 33 %"."""

    done = _int(status.get("groups_done"))
    total = _int(status.get("groups_total"))
    percent = status.get("percent")
    words = f"{done:,} of {total:,} {UNIT} done"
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
        return (
            "A comparison is running in the automation server or another window: "
            f"{progress_words(status)}."
        )
    if not status.get("can_continue"):
        reason = str(status.get("reason") or "")
        return f"A paused comparison can't continue: {reason} Compare copies starts over."
    at = _local_time(status.get("paused_at"))
    if status.get("paused"):
        when = f" at {at}" if at else ""
        return (
            f"Comparison paused{when}: {progress_words(status)}. Continue picks up at the next "
            "group, also after you close BeatNeat."
        )
    return (
        f"A comparison was interrupted when BeatNeat or the automation server closed: "
        f"{progress_words(status)}. Continue picks up there."
    )


def next_group_words(status: Mapping[str, Any]) -> str:
    """ "Continue from group 4,001 of 12,000"."""

    done = _int(status.get("groups_done"))
    total = _int(status.get("groups_total"))
    return f"Continue from group {min(done + 1, total):,} of {total:,}"


def ask_paused_comparison(parent: QWidget | None, status: Mapping[str, Any]) -> str:
    """Start with a paused comparison: ``"continue"`` (the default), ``"start_over"`` or ``""``
    (not now). One that can't continue offers Start over only, and says why."""

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    if not status.get("can_continue"):
        box.setWindowTitle("The paused comparison can't continue")
        box.setText(f"It paused at {progress_words(status)}. {status.get('reason') or ''}")
        box.setInformativeText(
            "Start over compares every group again. The groups listed now stay listed until "
            "the new comparison replaces them."
        )
        start = box.addButton("Start over", QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(later)
        box.setEscapeButton(later)
        box.exec()
        return "start_over" if box.clickedButton() is start else ""
    box.setWindowTitle("Continue the paused comparison?")
    paused = "paused" if status.get("paused") else "was interrupted"
    box.setText(f"A comparison of the library's copies {paused} at {progress_words(status)}.")
    box.setInformativeText(
        "Continue picks up at the next group and keeps the groups compared so far. Start over "
        "compares every group again."
    )
    resume = box.addButton(next_group_words(status), QMessageBox.ButtonRole.AcceptRole)
    again = box.addButton("Start over…", QMessageBox.ButtonRole.DestructiveRole)
    later = box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(resume)
    box.setEscapeButton(later)
    box.exec()
    clicked = box.clickedButton()
    if clicked is resume:
        return "continue"
    return "start_over" if clicked is again else ""


def confirm_start_over(parent: QWidget | None, status: Mapping[str, Any]) -> bool:
    """Start over discards the paused comparison's progress: asked first."""

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle("Start the comparison over?")
    box.setText(
        f"The paused comparison's progress ({progress_words(status)}) is discarded, and the "
        "comparison begins at the first group."
    )
    box.setInformativeText(
        "The groups listed now stay listed until the new comparison replaces them. No file is "
        "changed."
    )
    start = box.addButton("Start over", QMessageBox.ButtonRole.DestructiveRole)
    keep = box.addButton("Keep the paused comparison", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(keep)
    box.setEscapeButton(keep)
    box.exec()
    return box.clickedButton() is start


def confirm_cancel(parent: QWidget | None, status: Mapping[str, Any]) -> bool:
    """Cancel discards the comparison's progress: asked first."""

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle("Cancel the comparison?")
    done = f" ({progress_words(status)})" if status.get("exists") else ""
    box.setText(
        f"Its progress{done} is discarded, and the next Compare starts at the first group. "
        "Pause keeps it instead."
    )
    box.setInformativeText(
        "The groups listed now stay listed until a new comparison replaces them. No file is "
        "changed."
    )
    cancel = box.addButton("Cancel the comparison", QMessageBox.ButtonRole.DestructiveRole)
    keep = box.addButton("Keep it", QMessageBox.ButtonRole.RejectRole)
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
