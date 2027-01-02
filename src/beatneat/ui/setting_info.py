"""The captions, info button and details popup of every Settings row.

``install_setting_info`` walks one Settings tab's form and, for every row that holds a setting of
``SETTINGS_REFERENCE``, gives the row's label its captions (``install_row_captions``: the
description, a choice list's bullets and the chips) and attaches a round info button to it (just
after its text, so the label and the control keep their form roles). It gives the setting's
control:

* What's This help (Shift+F1 on the control) with the full informational;
* a tooltip with the one-line summary when the control has none (how to open the full text is
  said once, in the Settings header: ``SETTINGS_INFO_HINT``);
* the informational's plain text for the Settings search (``SEARCH_DETAILS_PROPERTY``);
* the description as its accessible description, for screen readers.

0.8.61: a row gets its button only where the informational adds something the row cannot show
(``row_has_info_button``). A row whose informational adds nothing beyond its default and its
scope (``SettingDetails.row_only``) shows the default as a chip instead and has no button; F1
and Shift+F1 on its control, the Settings search and Documentation > Settings in detail still
open the text, and the row's own control edits it.

The button is keyboard focusable (Tab reaches it just before the row's control; Space or Enter
opens it), named "About <setting>" for screen readers, says "More about <setting>" on hover
(never the description again), at least 24 x 24 pixels, drawn as an "i" in a circle (no
colour-only meaning) and opens ``SettingDetailsDialog``: a non-modal, resizable window whose text
is a read-only, keyboard-scrollable browser. Escape closes it and returns the focus to the
button. Rows built by the group helpers (``ui/*_settings.py``) get their buttons the same way,
since only the reference and the control's object name are needed; a new setting gets its button
from its reference row.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from functools import partial
from html import escape
from typing import cast

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtGui import QGuiApplication, QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSpinBox,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE, SettingReference
from beatneat.ui.documentation_model import setting_anchor
from beatneat.ui.layout_items import form_row_widget
from beatneat.ui.setting_details.render import (
    details_html,
    details_plain,
    location,
    portability,
)
from beatneat.ui.settings_marks import ChipRow, checkbox_value_text, value_text
from beatneat.ui.settings_row_label import SettingsRowLabel
from beatneat.ui.settings_row_traits import (
    CHIP_KINDS,
    DEFAULT_CHIP_KIND,
    DEPENDENT_SETTINGS,
    setting_badges,
)
from beatneat.ui.settings_subgroups import ChoiceBullets

# Said once, in the Settings header (0.8.20): how to open a setting's informational.
# No informational or tooltip repeats it. 0.8.61: F1 first, as it works on every setting (a row
# whose informational adds nothing beyond its default has no info button).
SETTINGS_INFO_HINT = (
    "Press F1 on a setting, or select the i beside its name, for every choice, its effect, the "
    "default and what never changes."
)
# The Settings search reads this property of a control: the plain text of its informational.
SEARCH_DETAILS_PROPERTY = "settingsSearchDetails"
# The fields an info button explains (two settings share a provider row).
SETTING_FIELDS_PROPERTY = "settingFields"
INFO_BUTTON_SUFFIX = "InfoButton"
# ui/job_controls.JOB_CONTROLS_PROPERTY, the mark of a job's Pause, Stop and Continue (not
# imported: the jobs' modules would join the Settings modules' import cycle; a test keeps the two
# equal).
JOB_CONTROLS_PROPERTY = "jobControls"
INFO_BUTTON_SIZE = 26
_LABEL_GAP = 6
_SUMMARY_LIMIT = 90


def info_button_name(control: str) -> str:
    """The object name of the info button of the row whose first setting is ``control``."""

    return f"{control}{INFO_BUTTON_SUFFIX}"


def _summary(reference: SettingReference) -> str:
    if reference.field == "main_menu_form":
        from beatneat.ui.messages_settings import MENU_SUMMARY

        return MENU_SUMMARY()
    if reference.field == "artwork_selection":
        from beatneat.ui.messages_pages import COVER_PICK_SUMMARY

        return COVER_PICK_SUMMARY()
    if reference.field == "artwork_replacement":
        from beatneat.ui.messages_pages import COVER_REPLACE_SUMMARY

        return COVER_REPLACE_SUMMARY()
    if reference.field == "tranche_filename_collisions":
        from beatneat.ui.messages_write_safety import TAKEN_NAME_SUMMARY

        return TAKEN_NAME_SUMMARY()
    if reference.field == "notification_sounds":
        from beatneat.ui.messages_pages import SOUNDS_DESCRIPTION

        return SOUNDS_DESCRIPTION()
    if reference.field == "trusted_tag_folders":
        from beatneat.ui.messages_folder_trust import FOLDER_TRUST_SUMMARY

        return FOLDER_TRUST_SUMMARY()
    if reference.field == "write_confirmation_policy":
        from beatneat.ui import messages_write_safety

        return messages_write_safety.QUESTIONS_HELP()
    return " ".join(reference.governs.split())


def _row_summary(reference: SettingReference) -> str:
    summary = _summary(reference).replace("`", "")
    if len(summary) <= _SUMMARY_LIMIT:
        return summary
    first, separator, _rest = summary.partition(". ")
    if separator and len(first) < _SUMMARY_LIMIT:
        return first + "."
    truncated = summary[: _SUMMARY_LIMIT - 1]
    return (truncated.rpartition(" ")[0] or truncated) + "…"


def _row_topic(references: tuple[SettingReference, ...], label: QLabel) -> str:
    if len(references) == 1:
        return references[0].topic
    return label.text().replace("&", "").strip() or references[0].label


def details_markup(references: tuple[SettingReference, ...]) -> str:
    """The rich text of one row's settings (a heading per setting when the row has several)."""

    blocks: list[str] = []
    for reference in references:
        details = reference.details
        if len(references) > 1:
            blocks.append(f"<h3>{escape(reference.topic, quote=False)}</h3>")
        if details is None:
            blocks.append(
                f"<p>{escape(_summary(reference), quote=False)}</p>"
                f"<p><i>{escape(location(reference), quote=False)} · default "
                f"{escape(reference.display_default, quote=False)} · "
                f"{portability(reference.field)}.</i></p>"
            )
        else:
            blocks.append(details_html(reference, details))
    return "".join(blocks)


# 0.8.60: a choice list's options become bullet lines under its description when it has this
# many choices at most; the property marks a list whose sub-group heading carries them instead.
CHOICE_BULLETS_MAX = 4
CHOICES_IN_HEADING_PROPERTY = "settingsChoicesInHeading"


def _choice_bullets(
    references: tuple[SettingReference, ...], editor: QWidget | None
) -> ChoiceBullets | None:
    """The bullet lines of a row's one choice list (each option's name and the first clause of
    its effect), or None (not a choice list, too many choices, or shown once for its sub-group)."""

    if len(references) != 1 or editor is None:
        return None
    reference = references[0]
    details = reference.details
    if details is None or not 2 <= len(details.options) <= CHOICE_BULLETS_MAX:
        return None
    if not all(option.value for option in details.options):
        return None
    control = (
        editor
        if editor.objectName() == reference.control
        else editor.findChild(QWidget, reference.control)
    )
    if not isinstance(control, QComboBox) or control.property(CHOICES_IN_HEADING_PROPERTY):
        return None
    return ChoiceBullets(control, details.options)


def row_has_info_button(references: Iterable[SettingReference]) -> bool:
    """0.8.61: whether a Settings row gets its info button: unless every setting on it is
    ``row_only`` (its informational adds nothing beyond the default and the scope)."""

    return not all(
        reference.details is not None and reference.details.row_only for reference in references
    )


def _row_control(editor: QWidget | None, control: str) -> QWidget | None:
    if editor is None:
        return None
    return editor if editor.objectName() == control else editor.findChild(QWidget, control)


def default_chip_text(reference: SettingReference, control: QWidget | None) -> str:
    """ "Default: 30 s": a setting's built-in default in its control's own words (the reference's
    plain default when the control cannot say it)."""

    words = reference.display_default
    model = UserSettings.model_fields.get(reference.field)
    if model is not None and not model.is_required():
        value = model.get_default(call_default_factory=True)
        if isinstance(control, QComboBox):
            if control.findData(value) >= 0:
                words = value_text(control, value)
        elif isinstance(control, QCheckBox):
            words = checkbox_value_text(control, value)
        elif (
            isinstance(control, (QSpinBox, QDoubleSpinBox))
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
            and control.minimum() <= value <= control.maximum()
        ):
            words = value_text(control, value)
    details = reference.details
    for option in details.options if details is not None else ():
        # A bare number takes the unit its choice names ("50" -> "50 groups").
        name = option.name.split(" · ")[0].split()
        if len(name) == 2 and name[0] == words:
            words = " ".join(name)
            break
    return f"Default: {words}"


class RowCaptions(QObject):
    """The lines under a Settings row's name, made for every row with or without its info button
    (0.8.61, out of the button): the description, a choice list's bullets and the chips (on a
    row without a button, its default first); and the greyed name of a dependent while its
    editor is disabled. Its control gets the description as its accessible description."""

    def __init__(
        self,
        references: tuple[SettingReference, ...],
        label: SettingsRowLabel,
        editor: QWidget | None,
    ) -> None:
        super().__init__(label)
        self.setObjectName("settingsRowCaptions")
        self.references = references
        self._label = label
        summary_text = _row_summary(references[0])
        if summary_text:
            description = QLabel(summary_text)
            description.setObjectName("settingsRowSummary")
            description.setTextFormat(Qt.TextFormat.PlainText)
            description.setToolTip(_summary(references[0]))
            description.setAccessibleName(summary_text)
            label.add_caption(description)
        choices = _choice_bullets(references, editor)
        if choices is not None:
            label.add_caption(choices)
        chips: list[tuple[str, str]] = []
        if not row_has_info_button(references):
            # The default is what its informational adds: the row says it.
            chips.extend(
                (
                    default_chip_text(reference, _row_control(editor, reference.control)),
                    DEFAULT_CHIP_KIND,
                )
                for reference in references
            )
        # 0.8.60: badges are chips; amber is the write chip's alone.
        badges = setting_badges(reference.field for reference in references)
        chips.extend((name, CHIP_KINDS[name]) for name in badges)
        if chips:
            label.add_caption(ChipRow(chips))
        for reference in references:
            control = _row_control(editor, reference.control)
            if control is not None and not control.accessibleDescription():
                # Screen readers read the row's description with its control.
                control.setAccessibleDescription(_summary(reference))
        dependency = next(
            (reference for reference in references if reference.field in DEPENDENT_SETTINGS),
            None,
        )
        self._dependent_editor = (
            None if dependency is None else _row_control(editor, dependency.control)
        )
        if self._dependent_editor is not None:
            # 0.8.60: the indent and connector of a dependent come from its form (a row that
            # hangs from its parent); the label still greys while the editor is disabled.
            self._dependent_editor.installEventFilter(self)
            self._reflect_editor_availability()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._dependent_editor and event.type() == QEvent.Type.EnabledChange:
            self._reflect_editor_availability()
        return False

    def _reflect_editor_availability(self) -> None:
        editor = self._dependent_editor
        if editor is None:
            return
        inactive = not editor.isEnabled()
        for widget in (self._label.title, self._label):
            widget.setProperty("settingsInert", inactive)
        title = self._label.title
        title.style().unpolish(title)
        title.style().polish(title)


def install_row_captions(
    references: tuple[SettingReference, ...], label: QLabel, editor: QWidget | None
) -> RowCaptions | None:
    """Give a Settings row's label its captions (``RowCaptions``); None: not a group row's
    label (a header row keeps its plain label)."""

    if not isinstance(label, SettingsRowLabel):
        return None
    return RowCaptions(references, label, editor)


class SettingInfoButton(QPushButton):
    """A round "i" beside a Settings row's label that opens the row's informational."""

    def __init__(
        self,
        references: tuple[SettingReference, ...],
        label: QLabel,
        open_details: Callable[[SettingInfoButton], None],
    ) -> None:
        super().__init__(label)
        self.references = references
        self.topic = _row_topic(references, label)
        self._whats_this_ready = False
        if isinstance(label, SettingsRowLabel):
            label.add_help(self)
        self.setObjectName(info_button_name(references[0].control))
        self.setProperty("settingInfo", True)
        self.setProperty(SETTING_FIELDS_PROPERTY, [reference.field for reference in references])
        set_action_icon(self, "setting info", size=18)
        self.setIconSize(QSize(16, 16))
        self.setFixedSize(INFO_BUTTON_SIZE, INFO_BUTTON_SIZE)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"About {self.topic}")
        # 0.8.61: neither the tooltip nor the accessible description repeats the description
        # (the row shows it, and its control reads it to screen readers).
        self.setAccessibleDescription(
            "Opens the full explanation: every choice and its effect, the default and why, an "
            "example and the settings it works with."
        )
        self.setToolTip(f"More about {self.topic}")
        self.clicked.connect(lambda _checked=False: open_details(self))
        if not isinstance(label, SettingsRowLabel):
            margins = label.contentsMargins()
            label.setContentsMargins(
                margins.left(),
                margins.top(),
                margins.right() + INFO_BUTTON_SIZE + _LABEL_GAP,
                margins.bottom(),
            )
            label.setMinimumHeight(max(label.minimumHeight(), INFO_BUTTON_SIZE))
            label.installEventFilter(self)
            self._place_header_button()

    @property
    def tab(self) -> str:
        """The key of the form that built the row (a documentation link's tab key)."""

        return self.references[0].tab

    @property
    def settings_group(self) -> str:
        """The key of the Settings group that shows the row (``ui/settings_layout.py``)."""

        return self.references[0].group

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.parentWidget() and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.LayoutRequest,
            QEvent.Type.StyleChange,
        ):
            self._place_header_button()
        return False

    def _prepare_whats_this(self) -> None:
        # 0.8.61: the informational's rich text is made when What's This asks for it, not for
        # every row when its group is first shown (the control already carries the same text).
        if not self._whats_this_ready:
            self._whats_this_ready = True
            super().setWhatsThis(details_markup(self.references))

    def whatsThis(self) -> str:
        self._prepare_whats_this()
        return super().whatsThis()

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.WhatsThis, QEvent.Type.QueryWhatsThis):
            self._prepare_whats_this()
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Space clicks a push button; Enter and Return open the details too (outside a dialog
        # a push button ignores them).
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            event.accept()
            self.click()
            return
        if event.key() == Qt.Key.Key_F1:
            self._prepare_whats_this()  # Shift+F1 reads it after this handler
        super().keyPressEvent(event)

    def _place_header_button(self) -> None:
        label = self.parentWidget()
        if label is None:
            return
        self.move(
            max(0, label.width() - self.width()),
            max(0, (label.height() - self.height()) // 2),
        )


class SettingScriptNameButton(QPushButton):
    """Copy the automation name of an explained setting."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Copy name for scripts", parent)
        self.setObjectName("settingDetailsScriptNameButton")
        self.setProperty("kind", "quiet")
        self.setAutoDefault(False)
        self.setMinimumHeight(24)
        self._name: str | None = None
        self._choices = QMenu(self)
        self.clicked.connect(self._copy_current_name)

    def set_references(self, references: tuple[SettingReference, ...]) -> None:
        self._name = references[0].field if len(references) == 1 else None
        self._choices.clear()
        if len(references) > 1:
            self.setMenu(self._choices)
            for reference in references:
                action = self._choices.addAction(reference.topic)
                action.triggered.connect(partial(self._copy_name, reference.field))
        else:
            self.setMenu(None)  # type: ignore[arg-type]  # Qt accepts nullptr.

    def _copy_current_name(self) -> None:
        if self._name is not None:
            self._copy_name(self._name)

    @staticmethod
    def _copy_name(field: str) -> None:
        QGuiApplication.clipboard().setText(field)


class SettingDetailsDialog(QDialog):
    """The informational of one Settings row: a readable, keyboard-scrollable window."""

    def __init__(self, parent: QWidget | None, open_documentation: Callable[[str], None]) -> None:
        super().__init__(parent)
        self.setObjectName("settingDetailsDialog")
        self.setModal(False)
        self.setMinimumSize(420, 320)
        self.resize(660, 580)
        self._open_documentation = open_documentation
        self._origin: SettingInfoButton | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(8)
        self.heading = QLabel()
        self.heading.setObjectName("settingDetailsHeading")
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)
        self.where = QLabel()
        self.where.setObjectName("settingDetailsLocation")
        self.where.setWordWrap(True)
        self.where.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.where)
        self.text = QTextBrowser()
        self.text.setObjectName("settingDetailsText")
        self.text.setOpenLinks(False)
        self.text.setTabChangesFocus(True)
        layout.addWidget(self.text, 1)
        buttons = QHBoxLayout()
        self.script_name_button = SettingScriptNameButton(self)
        buttons.addWidget(self.script_name_button)
        buttons.addStretch(1)
        self.documentation_button = QPushButton("Show in Documentation")
        self.documentation_button.setObjectName("settingDetailsDocumentationButton")
        self.documentation_button.setToolTip(
            "Open Documentation > Settings in detail at this setting's own entry."
        )
        self.documentation_button.clicked.connect(self._show_documentation)
        buttons.addWidget(self.documentation_button)
        self.close_button = QPushButton("Close")
        self.close_button.setObjectName("settingDetailsCloseButton")
        self.close_button.setToolTip("Close this window (Escape) and return to the setting.")
        self.close_button.setDefault(True)
        self.close_button.clicked.connect(self.reject)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)
        self.finished.connect(self._return_focus)

    @property
    def origin(self) -> SettingInfoButton | None:
        """The info button whose informational is shown."""

        return self._origin

    def show_for(self, button: SettingInfoButton) -> None:
        self._origin = button
        references = button.references
        self.setWindowTitle(f"About {button.topic}")
        self.setAccessibleName(f"About {button.topic}")
        self.heading.setText(f"About {button.topic}")
        if len(references) == 1:
            reference = references[0]
            self.where.setText(
                f"{location(reference)} · default {reference.display_default} · "
                f"{portability(reference.field)}"
            )
        else:
            self.where.setText(location(references[0]))
        self.text.setAccessibleName(f"How {button.topic} works")
        self.text.setAccessibleDescription(
            " ".join(
                details_plain(reference, reference.details) if reference.details else ""
                for reference in references
            ).strip()
        )
        self.text.setHtml(details_markup(references))
        self.text.verticalScrollBar().setValue(0)
        self.script_name_button.set_references(references)
        self.show()
        self.raise_()
        self.activateWindow()
        self.text.setFocus(Qt.FocusReason.OtherFocusReason)

    def _show_documentation(self) -> None:
        origin = self._origin
        group = origin.settings_group if origin is not None else "library"
        # 0.8.37 (part LE): the setting's own paragraph, not its group's heading.
        references = origin.references if origin is not None else ()
        self._origin = None
        self.accept()
        self._open_documentation(
            setting_anchor(references[0].group, references[0].field)
            if references
            else f"settings-details/{group}"
        )

    def _return_focus(self, _result: int) -> None:
        origin = self._origin
        if origin is not None and origin.isVisible():
            origin.setFocus(Qt.FocusReason.OtherFocusReason)


def _form_row(form: QFormLayout, page: QWidget, control: QWidget) -> int:
    """The row of ``form`` (on ``page``) whose field holds ``control``; -1 when none does."""

    node: QWidget | None = control
    while node is not None and node is not page:
        row, role = cast(tuple[int, QFormLayout.ItemRole], form.getWidgetPosition(node))
        if row >= 0 and role in (QFormLayout.ItemRole.FieldRole, QFormLayout.ItemRole.SpanningRole):
            return row
        node = node.parentWidget()
    return -1


def _tab_targets(field: QWidget) -> list[QWidget]:
    """The Tab-focusable widgets of a form row's field, in child order, in its own window.

    Found with ``findChildren`` on purpose: walking the focus chain (``previousInFocusChain``)
    makes PySide keep wrappers of Qt's internal widgets alive after Qt deletes them, and a later
    window whose widget reuses such an address is then found as the wrong type.
    """

    window = field.window()
    return [
        widget
        for widget in (field, *field.findChildren(QWidget))
        if widget.focusPolicy() & Qt.FocusPolicy.TabFocus and widget.window() is window
    ]


def _row_field(form: QFormLayout, row: int) -> QWidget | None:
    for role in (QFormLayout.ItemRole.FieldRole, QFormLayout.ItemRole.SpanningRole):
        widget = form_row_widget(form, row, role)
        if widget is not None:
            # 0.8.x: a job's Pause, Stop and Continue, a row the window adds once the form is
            # built (its buttons join the Tab order at the window's end): not a setting's row.
            return None if widget.property(JOB_CONTROLS_PROPERTY) else widget
    return None


def last_tab_target(page: QWidget) -> QWidget | None:
    """The last Tab-focusable widget of a Settings tab's form (the next tab's buttons follow it)."""

    form = page.layout()
    if not isinstance(form, QFormLayout):
        return None
    for row in reversed(range(form.rowCount())):
        field = _row_field(form, row)
        targets = [] if field is None else _tab_targets(field)
        if targets:
            return targets[-1]
    return None


def describe_control(control: QWidget, reference: SettingReference) -> None:
    """What's This help, a summary tooltip and the search text of one setting's control."""

    details = reference.details
    if details is not None:
        control.setProperty(SEARCH_DETAILS_PROPERTY, details_plain(reference, details))
    if not control.whatsThis():
        control.setWhatsThis(details_markup((reference,)))
    if not control.toolTip().strip():
        control.setToolTip(_summary(reference))
    if isinstance(control, QComboBox):
        show_choice_value_in_tooltip(control)


HELP_TEXT_PROPERTY = "settingsHelpText"


def setting_help_text(control: QWidget) -> str:
    """The help a setting's control was given, without the current choice its tooltip adds."""
    value = control.property(HELP_TEXT_PROPERTY)
    return value if isinstance(value, str) else control.toolTip()


def show_choice_value_in_tooltip(control: QComboBox) -> None:
    """Keep the full selection available when the closed choice box is narrow."""
    if control.isEditable() or control.property("settingsChoiceTooltip"):
        return
    control.setProperty("settingsChoiceTooltip", True)
    help_text = control.toolTip()
    control.setProperty(HELP_TEXT_PROPERTY, help_text)
    if help_text.lstrip().startswith("<"):
        markup = help_text
    else:
        markup = escape(help_text, quote=False).replace("\n", "<br>")
    refresh = partial(_show_full_choice, control, markup)
    control.currentTextChanged.connect(refresh)
    refresh(control.currentText())


def _show_full_choice(control: QComboBox, help_markup: str, choice: str) -> None:
    if not choice:
        control.setToolTip(f"<qt>{help_markup}</qt>" if help_markup else "")
        return
    separator = "<br><br>" if help_markup else ""
    # <qt> makes Qt render the tooltip as rich text, so escaped characters never show raw.
    control.setToolTip(
        f"<qt>{help_markup}{separator}<b>Current value</b><br>{escape(choice, quote=False)}</qt>"
    )


def install_setting_info(
    page: QWidget,
    tab: str | None,
    open_details: Callable[[SettingInfoButton], None],
    references: Iterable[SettingReference] = SETTINGS_REFERENCE,
    *,
    previous_focus: QWidget | None = None,
    describe: bool = True,
    buttons: bool = True,
    summaries: bool = False,
    lead: QWidget | None = None,
) -> tuple[SettingInfoButton, ...]:
    """Give every setting of ``tab`` (``None``: of ``references``) on ``page`` its info button
    and help (see the module).

    Tab order: each button follows the last focusable widget of the rows above it (or
    ``previous_focus``, the previous tab's last one, for a first row), so it comes just before
    its own row's control, as the label does on screen.

    0.8.x (faster start-up): Settings describes every control when it is built
    (``buttons=False``: the tooltip, What's This and search text) and adds a group's buttons
    when the group is first shown (``describe=False``).

    0.8.58: ``lead`` (a Settings group's column divider) takes the focus just before the first
    row (0.8.61: its button, or its control when the row has none).

    0.8.61: with ``summaries`` every row gets its captions (``install_row_captions``), and a
    button only where ``row_has_info_button``.
    """

    steps = setting_info_steps(
        page,
        tab,
        open_details,
        references,
        previous_focus=previous_focus,
        describe=describe,
        buttons=buttons,
        summaries=summaries,
        lead=lead,
    )
    return tuple(button for button in steps if button is not None)


def setting_info_steps(
    page: QWidget,
    tab: str | None,
    open_details: Callable[[SettingInfoButton], None],
    references: Iterable[SettingReference] = SETTINGS_REFERENCE,
    *,
    previous_focus: QWidget | None = None,
    describe: bool = True,
    buttons: bool = True,
    summaries: bool = False,
    lead: QWidget | None = None,
) -> Iterator[SettingInfoButton | None]:
    """Install one row per step, keeping the focus chain across turns."""
    form = page.layout()
    if not isinstance(form, QFormLayout):
        return
    rows: dict[int, list[SettingReference]] = {}
    for reference in references:
        if tab is not None and reference.tab != tab:
            continue
        control = page.findChild(QWidget, reference.control)
        if control is None:
            continue
        row = _form_row(form, page, control)
        if row < 0:
            continue
        rows.setdefault(row, []).append(reference)
        if describe:
            describe_control(control, reference)
    if not buttons:
        return
    previous = previous_focus
    lead_placed = False
    for row in range(form.rowCount()):
        added = None
        field = _row_field(form, row)
        label = form_row_widget(form, row, QFormLayout.ItemRole.LabelRole)
        if row in rows and isinstance(label, QLabel) and field is not None:
            on_row = tuple(rows[row])
            if summaries:
                install_row_captions(on_row, label, field)
            if lead is not None and not lead_placed:
                # The group's divider takes the focus just before its first row: that row's
                # button, or its control when it has no button.
                if previous is not None:
                    QWidget.setTabOrder(previous, lead)
                previous = lead
                lead_placed = True
            if row_has_info_button(on_row):
                button = SettingInfoButton(on_row, label, open_details)
                if label.isVisible():
                    # 0.8.x: added to a row already shown (its group's first show): Qt shows a
                    # child added to a shown widget only when asked.
                    button.show()
                if previous is not None:
                    QWidget.setTabOrder(previous, button)
                previous = button
                added = button
        # Rows built in separate turns can join Qt's focus chain in a different order.
        for target in () if field is None else _tab_targets(field):
            if previous is not None and previous is not target:
                QWidget.setTabOrder(previous, target)
            previous = target
        yield added


__all__ = [
    "INFO_BUTTON_SIZE",
    "INFO_BUTTON_SUFFIX",
    "SEARCH_DETAILS_PROPERTY",
    "SETTINGS_INFO_HINT",
    "SETTING_FIELDS_PROPERTY",
    "RowCaptions",
    "SettingDetailsDialog",
    "SettingInfoButton",
    "default_chip_text",
    "describe_control",
    "details_markup",
    "info_button_name",
    "install_row_captions",
    "install_setting_info",
    "last_tab_target",
    "row_has_info_button",
    "show_choice_value_in_tooltip",
]
