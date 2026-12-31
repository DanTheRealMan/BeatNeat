"""Draft-backed Settings groups that construct their editors on first category open."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Protocol, cast

from PySide6.QtWidgets import QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.ui.exact_values import ShownValues


class SettingsGroupForm(Protocol):
    def add_rows(self, form: QFormLayout) -> None: ...

    def set_values(self, settings: UserSettings) -> None: ...

    def values(self) -> Mapping[str, Any]: ...


class SettingsEditorRow(Protocol):
    @property
    def field(self) -> str: ...

    @property
    def terms(self) -> tuple[str, ...]: ...


@dataclass(frozen=True, slots=True)
class DeferredDisplayRow:
    control: str
    topic: str
    description: str = ""
    advanced: bool | None = None
    # Keep the English topic searchable before the editor is built. Resolve the
    # optional display caption in the viewer's language when building the index.
    caption: Callable[[], str] | None = None

    @property
    def title(self) -> str:
        return self.caption() if self.caption is not None else self.topic


class DeferredSettingsRows(QWidget):
    """Location and search metadata for a group before its widgets exist."""

    def __init__(
        self,
        fields: tuple[str, ...],
        build_rows: Callable[[QFormLayout], None],
        search_terms: Mapping[str, tuple[str, ...]] | None = None,
        *,
        displays: tuple[DeferredDisplayRow, ...] = (),
    ) -> None:
        super().__init__()
        self.fields = fields
        self.build_rows = build_rows
        self.search_terms = search_terms or {}
        self.displays = displays


@dataclass(slots=True)
class DeferredEditorForm:
    fields: tuple[str, ...]
    factory: Callable[[UserSettings], SettingsGroupForm]
    search_terms: Mapping[str, tuple[str, ...]] | None = None
    displays: tuple[DeferredDisplayRow, ...] = ()
    editors: SettingsGroupForm | None = None
    shown: ShownValues = field(default_factory=ShownValues)


class DeferredSettingsGroup:
    """Supply untouched draft values without requiring the editor for every category."""

    def __init__(
        self,
        settings: UserSettings,
        forms: tuple[DeferredEditorForm, ...],
    ) -> None:
        if not forms or any(not form.fields for form in forms):
            raise ValueError("A deferred Settings group needs at least one field.")
        self._settings = settings
        self._forms = forms

    def add_rows(self, form: QFormLayout) -> None:
        for source in self._forms:
            form.addRow(
                DeferredSettingsRows(
                    source.fields,
                    partial(self._build, source),
                    source.search_terms,
                    displays=source.displays,
                )
            )

    def _build(self, source: DeferredEditorForm, form: QFormLayout) -> None:
        editors = source.factory(self._settings)
        editors.add_rows(form)
        source.editors = editors
        self._shows_stored(source)

    def _shows_stored(self, source: DeferredEditorForm) -> None:
        """0.9.10: an editor nobody touched gives back exactly the stored value."""

        if source.editors is not None:
            settings = self._settings
            source.shown.show(lambda name: getattr(settings, name), source.editors.values())

    def set_values(self, settings: UserSettings) -> None:
        self._settings = settings
        for source in self._forms:
            if source.editors is not None:
                source.editors.set_values(settings)
                self._shows_stored(source)

    def values(self) -> Mapping[str, Any]:
        values: dict[str, Any] = {}
        for source in self._forms:
            if source.editors is None:
                values.update((field, getattr(self._settings, field)) for field in source.fields)
            else:
                values.update(source.shown.exact(source.editors.values()))
        return values

    def built_editors(self) -> tuple[SettingsGroupForm, ...]:
        """The editors built so far (a category opened once)."""

        return tuple(source.editors for source in self._forms if source.editors is not None)

    def field_widgets(self) -> Mapping[str, QWidget]:
        widgets: dict[str, QWidget] = {}
        for source in self._forms:
            getter = getattr(source.editors, "field_widgets", None)
            if getter is not None:
                widgets.update(cast(Mapping[str, QWidget], getter()))
        return widgets
