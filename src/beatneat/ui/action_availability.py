"""Use the same available-at message in controls and their command handlers."""

from collections.abc import Callable

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget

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


def read_only_reason(action: str, *, holder: str = "the automation server") -> str:
    return f"This window is read-only while {holder} writes. Take over writing to {action}."


def report_blocker(reason: str, show: Callable[[str], object]) -> bool:
    if reason:
        show(reason)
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
    control.setEnabled(enabled and not reason)
