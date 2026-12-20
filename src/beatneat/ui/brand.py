"""Theme-aware artwork with an accessible plain-text fallback."""

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPaintEvent
from PySide6.QtWidgets import QLabel, QSizePolicy

from beatneat import APP_NAME
from beatneat.ui.widget_paint import widget_painter

_ASSETS = Path(__file__).resolve().parents[1] / "assets"


class Wordmark(QLabel):
    """Render vector outlines at the current screen density and follow live palette changes."""

    def __init__(self, *, height: int = 18, with_icon: bool = False) -> None:
        super().__init__(APP_NAME)
        self.setAccessibleName(APP_NAME)
        kind = "lockup" if with_icon else "wordmark"
        self._dark = QIcon(str(_ASSETS / f"beatneat-{kind}-dark.svg"))
        self._light = QIcon(str(_ASSETS / f"beatneat-{kind}-light.svg"))
        # Keep the artwork's proportions while leaving room for a larger fallback font.
        self.setMinimumSize(QSize(round(height * (4 if with_icon else 5.41)), height))
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def paintEvent(self, event: QPaintEvent) -> None:
        ink = self.palette().color(self.foregroundRole())
        art = self._dark if ink.lightness() > 127 else self._light
        if art.isNull():
            super().paintEvent(event)
            return
        with widget_painter(self) as painter:
            art.paint(painter, self.rect(), Qt.AlignmentFlag.AlignCenter)
