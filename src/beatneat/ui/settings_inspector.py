"""The selected setting's editor, explanation and related settings."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from html import escape

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor, QTextOption
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.action_icons import _theme_tokens
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details.render import location
from beatneat.ui.setting_info import (
    SettingInfoButton,
    SettingScriptNameButton,
    details_markup,
)
from beatneat.ui.settings_row_traits import setting_badges
from beatneat.ui.wrapping_row import WrappingRowLayout

_FIELD_CODE = re.compile(r"<code>([a-z][a-z0-9_]*)</code>")


@dataclass(slots=True)
class _BorrowedEditor:
    origin: SettingInfoButton
    form: QFormLayout
    editor: QWidget
    placeholder: QLabel


def _related_links(markup: str) -> str:
    def link(match: re.Match[str]) -> str:
        reference = SETTINGS_BY_FIELD.get(match[1])
        if reference is None:
            return match[0]
        return f'<a href="setting:{reference.field}">{escape(reference.topic)}</a>'

    return _FIELD_CODE.sub(link, markup)


class SettingInspector(QFrame):
    """Edit with the real form control so changes stay in Settings' existing draft."""

    close_requested = Signal()
    open_related = Signal(str)
    reset_requested = Signal(tuple)

    def __init__(self, parent: QWidget, show_help: Callable[[SettingInfoButton], None]) -> None:
        super().__init__(parent)
        self.setObjectName("settingsInspector")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Ignored)
        self._borrowed: _BorrowedEditor | None = None
        self._preview_source: QLabel | None = None
        self._preview_signals: list[QLineEdit | QComboBox] = []
        self._show_help = show_help

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        top = QHBoxLayout()
        self.heading = QLabel()
        self.heading.setProperty("typeStyle", "heading")
        self.heading.setWordWrap(True)
        top.addWidget(self.heading, 1)
        close_button = QPushButton("Close")
        close_button.setProperty("kind", "quiet")
        close_button.clicked.connect(self.close_requested)
        top.addWidget(close_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)

        self._details_scroll = QScrollArea()
        self._details_scroll.setObjectName("settingsInspectorScroll")
        self._details_scroll.setAccessibleName("Setting details")
        self._details_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._details_scroll.setWidgetResizable(True)
        self._details_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setProperty("settingsTransparent", True)
        self._details_scroll.setWidget(content)
        layout.addWidget(self._details_scroll, 1)
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        self.where = QLabel()
        self.where.setProperty("typeStyle", "caption")
        self.where.setWordWrap(True)
        body.addWidget(self.where)
        self.badges = QLabel()
        self.badges.setObjectName("settingsInspectorBadges")
        self.badges.setWordWrap(True)
        body.addWidget(self.badges)
        self._editor_box = QVBoxLayout()
        self._editor_box.setContentsMargins(0, 2, 0, 2)
        body.addLayout(self._editor_box)
        self.problem = QLabel()
        self.problem.setObjectName("settingsInspectorValidation")
        self.problem.setProperty("settingsValidation", True)
        self.problem.setTextFormat(Qt.TextFormat.PlainText)
        self.problem.setWordWrap(True)
        self.problem.hide()
        body.addWidget(self.problem)
        self.preview = QLabel()
        self.preview.setObjectName("settingsInspectorLiveExample")
        self.preview.setWordWrap(True)
        self.preview.setTextFormat(Qt.TextFormat.PlainText)
        self.preview.hide()
        body.addWidget(self.preview)
        self.text = QTextBrowser()
        self.text.setObjectName("settingsInspectorExplanation")
        self.text.setOpenLinks(False)
        self.text.setTabChangesFocus(True)
        self.text.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.text.anchorClicked.connect(self._follow_link)
        body.addWidget(self.text, 1)
        footer = WrappingRowLayout()
        self.reset_button = QPushButton("Reset")
        self.reset_button.clicked.connect(self._reset)
        footer.addWidget(self.reset_button)
        footer.addStretch()
        self.script_name = SettingScriptNameButton(self)
        footer.addWidget(self.script_name)
        help_button = QPushButton("Open in Help")
        help_button.setObjectName("settingsInspectorHelpButton")
        help_button.setProperty("kind", "quiet")
        help_button.clicked.connect(self._help)
        footer.addWidget(help_button)
        body.addLayout(footer)
        close_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        close_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        close_shortcut.activated.connect(self.close_requested)
        self.hide()

    @property
    def editor(self) -> QWidget | None:
        return self._borrowed.editor if self._borrowed is not None else None

    @property
    def origin(self) -> SettingInfoButton | None:
        return self._borrowed.origin if self._borrowed is not None else None

    def show_for(self, button: SettingInfoButton, form: QFormLayout, editor: QWidget) -> bool:
        """Borrow a complete control row for editing until another setting is selected."""

        self.release()
        placeholder = QLabel("Editing in details")
        placeholder.setProperty("typeStyle", "caption")
        placeholder.setWordWrap(True)
        removed = form.replaceWidget(editor, placeholder, Qt.FindChildOption.FindDirectChildrenOnly)
        if removed is None:
            placeholder.deleteLater()
            return False
        self._borrowed = _BorrowedEditor(button, form, editor, placeholder)
        self._editor_box.addWidget(editor)
        editor.show()
        self.heading.setText(button.topic)
        self.setAccessibleName(f"{button.topic} settings details")
        self.where.setText(location(button.references[0]))
        badges = setting_badges(reference.field for reference in button.references)
        self.badges.setText(" · ".join(badges))
        self.badges.setVisible(bool(badges))
        self.script_name.set_references(button.references)
        self.text.setAccessibleName(f"How {button.topic} works")
        self._show_explanation(button)
        self.show()
        return True

    def _show_explanation(self, button: SettingInfoButton) -> None:
        accent = _theme_tokens()["accent"]
        self.text.document().setDefaultStyleSheet(f"a {{ color: {accent}; }}")
        self.text.setHtml(_related_links(details_markup(button.references)))
        QTimer.singleShot(0, self, self._scroll_to_start)

    def _scroll_to_start(self) -> None:
        self.text.moveCursor(QTextCursor.MoveOperation.Start)
        self.text.verticalScrollBar().setValue(0)
        self._details_scroll.verticalScrollBar().setValue(0)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange and self.origin is not None:
            self._show_explanation(self.origin)

    def release(self) -> None:
        borrowed, self._borrowed = self._borrowed, None
        if borrowed is not None:
            self._editor_box.removeWidget(borrowed.editor)
            borrowed.form.replaceWidget(
                borrowed.placeholder, borrowed.editor, Qt.FindChildOption.FindDirectChildrenOnly
            )
            borrowed.editor.show()
            borrowed.placeholder.hide()
            borrowed.placeholder.deleteLater()
        for control in self._preview_signals:
            if isinstance(control, QLineEdit):
                control.textChanged.disconnect(self._refresh_preview)
            else:
                control.currentIndexChanged.disconnect(self._refresh_preview)
        self._preview_signals.clear()
        self._preview_source = None
        self.preview.hide()
        self.hide()

    def set_live_preview(self, source: QLabel, *controls: QLineEdit | QComboBox) -> None:
        self._preview_source = source
        self._preview_signals.extend(controls)
        for control in controls:
            if isinstance(control, QLineEdit):
                control.textChanged.connect(self._refresh_preview)
            else:
                control.currentIndexChanged.connect(self._refresh_preview)
        self._refresh_preview()
        self.preview.show()

    def show_problem(self, field: str | None, message: str) -> None:
        origin = self.origin
        visible = bool(
            message and origin is not None and any(ref.field == field for ref in origin.references)
        )
        self.problem.setText(message if visible else "")
        self.problem.setVisible(visible)

    def _refresh_preview(self, *_args: object) -> None:
        if self._preview_source is not None:
            self.preview.setText(f"Live example\n{self._preview_source.text()}")

    def _follow_link(self, url: QUrl) -> None:
        if url.scheme() == "setting" and url.path() in SETTINGS_BY_FIELD:
            self.open_related.emit(url.path())

    def _reset(self) -> None:
        if self.origin is not None:
            self.reset_requested.emit(
                tuple(reference.field for reference in self.origin.references)
            )

    def _help(self) -> None:
        if self.origin is not None:
            button = self.origin
            self.close_requested.emit()
            self._show_help(button)
