"""Plain Review values with an optional accessible comparison highlight."""

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from beatneat.application.metadata_comparison import DifferenceRun


def highlighted_difference(runs: tuple[DifferenceRun, ...], label: str = "") -> str:
    formatted = []
    for text, changed in runs:
        escaped = escape(text).replace("\n", "<br>")
        if changed:
            escaped = escaped.replace(" ", "&nbsp;")
            formatted.append(f"<b><u>{escaped}</u></b>")
        else:
            formatted.append(escaped)
    highlighted = "".join(formatted)
    return f"{highlighted}<br><small>{escape(label)}</small>" if label else highlighted


class ReviewComparisonLabel(QLabel):
    _kept = False

    def set_kept(self, kept: bool) -> None:
        if self._kept != kept:
            self._kept = kept
            self._render()

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self._shown_text = text
        self._different_text = ""
        self._difference_runs: tuple[DifferenceRun, ...] = ()
        self._difference_label = ""
        self.setTextFormat(Qt.TextFormat.PlainText)

    def text(self) -> str:
        return self._shown_text

    def setText(self, text: str) -> None:
        self._different_text = ""
        self._difference_runs = ()
        self._difference_label = ""
        self._set_display_text(text)

    def _set_display_text(self, text: str) -> None:
        self._shown_text = text
        self._render()

    def set_difference(self, value: str, runs: tuple[DifferenceRun, ...], label: str = "") -> None:
        self._different_text = value
        self._difference_runs = runs
        self._difference_label = label
        self._render()

    def _render(self) -> None:
        text = self._shown_text
        if self._kept:
            from beatneat.ui.messages_review import KEPT_INSTEAD

            self.setTextFormat(Qt.TextFormat.PlainText)
            super().setText(KEPT_INSTEAD(value=text))
            self.setAccessibleDescription(KEPT_INSTEAD(value=text))
            return
        label = self._difference_label
        highlighted = self._difference_runs if text == self._different_text else ()
        if not highlighted and not label:
            self.setTextFormat(Qt.TextFormat.PlainText)
            super().setText(text)
        else:
            self.setTextFormat(Qt.TextFormat.RichText)
            markup = highlighted_difference(highlighted or ((text, False),), label)
            super().setText(markup)
        self.setProperty("differenceLabel", label)
        self.setAccessibleDescription(label)
