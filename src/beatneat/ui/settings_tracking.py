"""Keep the Settings save bar and the profile marks current while settings are edited.

``SettingsChangeTracker`` watches every control of the Settings groups. A change schedules one
refresh (debounced, ``DELAY_MS``): it reads the settings the controls show (the window's
validated ``collect``, the same one Save uses), compares them with the saved settings and with
the chosen starting profile, and hands the workspace the unsaved changes, old value to new, and
the settings changed from the profile, each value in the words its control shows. Nothing is
saved here. ``shutdown`` stops the timer when the window closes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from pydantic import ValidationError
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QComboBox,
    QDoubleSpinBox,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QTextEdit,
    QWidget,
)

from beatneat.application.named_settings_profiles import (
    NamedSettingsProfile,
    differing_settings,
)
from beatneat.application.settings_presets import (
    PRESETS_BY_KEY,
    changed_from_profile,
    preset,
    preset_value,
)
from beatneat.config import UserSettings
from beatneat.domain.naming import NamingError
from beatneat.messages import viewing_draft
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.naming_errors import naming_error_text
from beatneat.ui.settings_marks import PendingChange, checkbox_value_text
from beatneat.ui.settings_workspace import SettingsWorkspace

DELAY_MS: Final = 150
# Saved the moment it is switched, so never an unsaved change.
_NOT_PENDING: Final[frozenset[str]] = frozenset({"settings_show_advanced"})


def _gibibytes(value: object) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value / 1024**3:g} GiB"
    return str(value)


# Settings whose control shows another unit than the stored value.
_FORMATTERS: Final[dict[str, Callable[[object], str]]] = {"recovery_max_bytes": _gibibytes}


class SettingsInputError(ValueError):
    """A Settings control holds a value that cannot be saved; ``field`` names its setting."""

    def __init__(self, error: ValueError, field: str | None) -> None:
        super().__init__(str(error))
        self.error = error
        self.field = field


def problem_text(error: ValueError) -> str:
    """A refused value in one plain line: "Path template: …"."""

    source = error.error if isinstance(error, SettingsInputError) else error
    if isinstance(source, ValidationError):
        errors = source.errors()
        if errors:
            first = errors[0]
            location = first.get("loc") or ()
            name = str(location[0]) if location else ""
            reference = SETTINGS_BY_FIELD.get(name)
            label = reference.topic if reference is not None else name.replace("_", " ")
            message = str(first.get("msg", "invalid value")).removeprefix("Value error, ")
            return f"{label}: {message}" if label else message
    field = error.field if isinstance(error, SettingsInputError) else None
    reference = SETTINGS_BY_FIELD.get(field or "")
    if field == "naming_template" and isinstance(source, NamingError) and viewing_draft():
        # Spaces inside a template token belong to the user's input.
        message = naming_error_text(str(source))
    else:
        message = " ".join(str(source).split())
    return f"{reference.topic}: {message}" if reference is not None else message


class SettingsChangeTracker(QObject):
    """Watch the Settings controls; show unsaved changes and changes from the profile."""

    draft_changed = Signal(object)

    def __init__(
        self,
        workspace: SettingsWorkspace,
        *,
        collect: Callable[[], UserSettings],
        saved: Callable[[], UserSettings],
        named_baseline: Callable[[], tuple[NamedSettingsProfile, UserSettings] | None] = lambda: (
            None
        ),
        named_change: Callable[[], PendingChange | None] = lambda: None,
    ) -> None:
        super().__init__(workspace)
        self._workspace = workspace
        self._collect = collect
        self._saved = saved
        workspace.show_overview_settings(saved())
        self._named = named_baseline
        self._named_change = named_change
        self._stopped = False
        self._pending: tuple[PendingChange, ...] = ()
        self._folder_changes: tuple[PendingChange, ...] = ()
        self._candidate: UserSettings | None = None
        self._problem = ""
        self._controls: dict[str, QWidget | None] = {}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DELAY_MS)
        self._timer.timeout.connect(self.refresh)
        workspace.deferred_editors_ready.connect(self._watch)
        workspace.unread_choice_edited.connect(self.schedule)
        for form in workspace.edit_surfaces():
            self._watch(form)

    def _watch(self, root: QWidget) -> None:
        for widget in root.findChildren(QWidget):
            if isinstance(widget, QAbstractButton):
                widget.toggled.connect(self.schedule)
                widget.clicked.connect(self.schedule)
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self.schedule)
                widget.editTextChanged.connect(self.schedule)
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox, QAbstractSlider)):
                widget.valueChanged.connect(self.schedule)
            elif isinstance(widget, (QLineEdit, QPlainTextEdit, QTextEdit)):
                widget.textChanged.connect(self.schedule)
            elif isinstance(widget, QAbstractItemView):
                model = widget.model()
                if model is not None:
                    model.dataChanged.connect(self.schedule)
                    model.rowsInserted.connect(self.schedule)
                    model.rowsRemoved.connect(self.schedule)
                    model.modelReset.connect(self.schedule)

    def schedule(self, *_args: object) -> None:
        """Refresh soon (several edits in a row refresh once)."""

        if not self._stopped:
            self._timer.start()

    def shutdown(self) -> None:
        """The window is closing: no refresh runs again."""

        self._stopped = True
        self._workspace.stop_overviews()
        self._timer.stop()

    @property
    def pending(self) -> tuple[PendingChange, ...]:
        named_change = self._named_change()
        pending = self._pending + self._folder_changes
        return pending if named_change is None else (*pending, named_change)

    @property
    def problem(self) -> str:
        return self._problem

    @property
    def candidate(self) -> UserSettings | None:
        """The settings the controls showed at the last refresh (``None``: not valid)."""

        return self._candidate

    def control(self, field: str) -> QWidget | None:
        if (existing := self._controls.get(field)) is not None:
            return existing
        reference = SETTINGS_BY_FIELD.get(field)
        if reference is None:
            return None
        control = self._workspace.find_control(reference.control, build=False)
        if control is not None:
            self._controls[field] = control
        return control

    def value_text(self, field: str, value: Any) -> str:
        """``value`` of ``field`` as its control shows it."""

        if field.endswith("_credential_ref"):
            return "Set" if value else "Not set"
        if field == "settings_starting_profile" and isinstance(value, str):
            known = PRESETS_BY_KEY.get(value)
            return known.label if known is not None else value
        formatter = _FORMATTERS.get(field)
        if formatter is not None:
            return formatter(value)
        control = self.control(field)
        if control is None and isinstance(value, str):
            reference = SETTINGS_BY_FIELD.get(field)
            details = reference.details if reference is not None else None
            if details is not None:
                option = next((item for item in details.options if item.value == value), None)
                if option is not None:
                    return option.name
        return checkbox_value_text(control, value)

    def refresh(self) -> None:
        """Read the controls now and show what is unsaved and what differs from the profile."""

        if self._stopped:
            return
        self._timer.stop()
        saved = self._saved()
        self._workspace.show_overview_settings(saved)
        invalid_field = None
        try:
            candidate: UserSettings | None = self._collect()
            self._problem = ""
        except (ValueError, TypeError) as error:
            candidate = None
            self._problem = problem_text(error) if isinstance(error, ValueError) else str(error)
            if isinstance(error, SettingsInputError):
                invalid_field = error.field
            elif isinstance(error, ValidationError) and error.errors():
                location = error.errors()[0].get("loc") or ()
                invalid_field = str(location[0]) if location else None
        self._candidate = candidate
        self.draft_changed.emit(candidate)
        if candidate is not None:
            self._pending = tuple(
                PendingChange(
                    field,
                    setting_topic(field),
                    self.value_text(field, getattr(saved, field)),
                    self.value_text(field, getattr(candidate, field)),
                )
                for field in UserSettings.model_fields
                if field not in _NOT_PENDING
                and (
                    field in self._workspace.confirmed_choices
                    or getattr(saved, field) != getattr(candidate, field)
                )
            )
        panel = self._workspace.inbox_panel
        if panel is not None:
            self._folder_changes = panel.changes()
            if panel.problem:
                self._problem = panel.problem
                invalid_field = "intake_folders"
        self._workspace.show_pending(self.pending, self._problem, invalid_field=invalid_field)
        current = candidate if candidate is not None else saved
        key = preset(current.settings_starting_profile).key
        named = self._named()
        if named is not None:
            baseline = named[1]
            changed = differing_settings(current, baseline)
            comparison = {field: getattr(baseline, field) for field in changed}
        else:
            changed = changed_from_profile(current, key)
            comparison = {field: preset_value(key, field) for field in changed}
        self._workspace.show_profile_state(
            key,
            changed,
            {field: self.value_text(field, value) for field, value in comparison.items()},
            saved_values={
                field: self.value_text(field, getattr(saved, field)) for field in changed
            },
            name=named[0].name if named is not None else None,
        )


def setting_topic(field: str) -> str:
    """The plain name a setting goes by in the save bar (its topic, never its key)."""

    reference = SETTINGS_BY_FIELD.get(field)
    return reference.topic if reference is not None else field.replace("_", " ").capitalize()


__all__ = [
    "DELAY_MS",
    "SettingsChangeTracker",
    "SettingsInputError",
    "problem_text",
    "setting_topic",
]
