"""Reduced motion for the desktop (0.7.71 part D, setting ``reduced_motion``).

The workbench animates in two places Qt owns: style animations (the moving chunk of every busy
progress bar, Qt's ``QStyleAnimation`` in the style and the style sheet) and the platform's UI
effects (menus, combo box popups, tooltips and tool boxes that slide or fade in, which Qt takes
from Windows' own animation settings). With ``reduced_motion`` on:

* an application event filter answers each ``StyleAnimationUpdate`` without accepting it, so Qt
  stops that animation at its first frame (``QStyleAnimation::updateTarget`` stops an animation
  whose update event comes back unaccepted): a busy bar shows a still bar and nothing repaints
  for motion; and
* the UI effects are turned off (``QApplication.setEffectEnabled``).

Off restores the effects as Qt first found them and removes the filter, so nothing else changes.
Elapsed-time counters and progress values still update: they are information, not motion.

The filter is one module-level object installed on and removed from the application: finding it
among the application's children would wrap Qt-internal objects in Python, which part B found to
leave stale wrappers behind (seen in the focus-chain walk).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication

UI_EFFECTS: Final[tuple[Qt.UIEffect, ...]] = (
    Qt.UIEffect.UI_AnimateMenu,
    Qt.UIEffect.UI_FadeMenu,
    Qt.UIEffect.UI_AnimateCombo,
    Qt.UIEffect.UI_AnimateTooltip,
    Qt.UIEffect.UI_FadeTooltip,
    Qt.UIEffect.UI_AnimateToolBox,
)


class ReducedMotionFilter(QObject):
    """Stop every style animation at its first frame by leaving its update unaccepted."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.StyleAnimationUpdate:
            event.ignore()
            return True
        return False


class _ReducedMotionState:
    """The one filter, the application it is installed on and the effects Qt first had."""

    def __init__(self) -> None:
        self.filter: ReducedMotionFilter | None = None
        self.installed_on: QCoreApplication | None = None
        self.original_effects: dict[Qt.UIEffect, bool] | None = None


_STATE: Final = _ReducedMotionState()


def reduced_motion_active(application: QCoreApplication | None = None) -> bool:
    """Whether the reduced-motion filter is installed on the application."""

    current = application or QCoreApplication.instance()
    return current is not None and _STATE.installed_on is current


def apply_reduced_motion(reduced: bool, application: QCoreApplication | None = None) -> None:
    """Install or remove reduced motion for the whole application (idempotent)."""

    current = application or QCoreApplication.instance()
    if current is None:
        return
    if reduced:
        if _STATE.original_effects is None:
            _STATE.original_effects = {
                effect: QApplication.isEffectEnabled(effect) for effect in UI_EFFECTS
            }
        for effect in UI_EFFECTS:
            QApplication.setEffectEnabled(effect, False)
        if _STATE.installed_on is not current:
            if _STATE.filter is None:
                _STATE.filter = ReducedMotionFilter()
            current.installEventFilter(_STATE.filter)
            _STATE.installed_on = current
        return
    if _STATE.installed_on is current and _STATE.filter is not None:
        current.removeEventFilter(_STATE.filter)
    _STATE.installed_on = None
    if _STATE.original_effects is not None:
        for effect, enabled in _STATE.original_effects.items():
            QApplication.setEffectEnabled(effect, enabled)


def motion_status_text(reduced: bool) -> str:
    """The Settings > Appearance & diagnostics "Motion status" line."""

    if reduced:
        return (
            "Status · Reduced: busy indicators stand still, and menus, lists and tooltips open "
            "without sliding or fading."
        )
    return (
        "Status · Standard: busy indicators move, and menus, lists and tooltips follow "
        "Windows' animation settings."
    )


__all__ = [
    "UI_EFFECTS",
    "ReducedMotionFilter",
    "apply_reduced_motion",
    "motion_status_text",
    "reduced_motion_active",
]
