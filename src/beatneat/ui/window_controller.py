"""The base of the objects that own one group of the main window's slots (main window split).

``MainWindow`` was one class of about 24,000 lines. Its cohesive groups of methods now live in
controllers (``docs/developer/main-window-map.md`` lists them and what each owns): a
``WindowController`` subclass per group, created by ``MainWindow.__init__`` before the window
builds its pages, with the window as its parent.

* **Ownership.** A controller owns the group's slots, the widgets its builders create and the
  private state only its methods write. State several groups read, and every job's
  ``*_thread``, ``*_worker`` and ``*_cancellation`` attribute (found by name when the window is
  deleted), stays on the window.
* **The window.** ``self._window`` is the ``MainWindow``. It is typed for mypy only, so a
  controller module never imports ``main_window`` at run time (no import cycle).
* **Lifetime.** As a child of the window a controller is deleted with it, by Qt, on the GUI
  thread. ``shutdown`` runs when the window closes, or is deleted without a close
  (``MainWindow._shut_down_components``); a controller that runs a timer or a read stops it
  there. ``MainWindow._adopt_parentless_objects`` also parents the parentless widgets a
  controller holds, as it does the window's own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QObject

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


def registered_controllers(window: QObject) -> tuple[WindowController, ...]:
    """The controllers created for ``window``, in creation order (0.8.34)."""

    return tuple(getattr(window, _REGISTRY, ()))


# The window attribute that lists its controllers (``registered_controllers``).
_REGISTRY = "_window_controller_registry"


class WindowController(QObject):
    """One group of the main window's slots, a child of the window."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._window = window
        # 0.8.34 (part SA): the window lists its controllers without searching its children.
        registry = getattr(window, _REGISTRY, None)
        if registry is None:
            registry = []
            setattr(window, _REGISTRY, registry)
        registry.append(self)

    def shutdown(self) -> None:
        """The window is closing (or deleted without a close): stop timers, drop later results.

        Called once. Nothing to stop by default.
        """
