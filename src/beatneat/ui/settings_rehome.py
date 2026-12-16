"""Move the rows the Settings forms build into the Settings groups (``ui/settings_layout.py``).

The rows of Settings are built by the forms of the former tabs (``SettingsTabFactories``: the
window's tab builders and the ``ui/*_settings.py`` group helpers, each adding rows to one
``QFormLayout``). ``collect_rows`` reads every row of those forms: its label, its field and the
settings whose controls it holds (found by each setting's control object name in
``SETTINGS_REFERENCE``). ``arrange`` gives every row its place from the one layout table: a
setting row by its first setting's line, a row without a setting by its own ``@`` line or after
the setting row above it in its form. ``take_row`` then moves a row's widgets out of its form
without deleting them, so the workspace can add them to the group's section form; the
controls, their object names, signals and the window's attributes stay exactly as built.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field

from PySide6.QtWidgets import QFormLayout, QLabel, QWidget
from shiboken6 import delete, isValid

from beatneat.ui.documentation_business_logic import SettingReference
from beatneat.ui.layout_items import form_row_widget
from beatneat.ui.settings_deferred import DeferredSettingsRows
from beatneat.ui.settings_layout import (
    GROUPS_BY_KEY,
    PLACEMENTS,
    SettingPlacement,
    placement,
    row_key,
)


@dataclass(slots=True)
class SourceRow:
    """One row of a former tab's form, and where it goes."""

    tab: str
    form: QFormLayout
    label: QWidget | None
    field: QWidget
    spanning: bool
    # The settings whose controls the row holds, in reference order (empty: no setting).
    references: tuple[SettingReference, ...]
    # The row's index in its form when it was read (the form's order).
    index: int
    key: str = ""
    place: SettingPlacement | None = None
    # Rows without a setting that follow this one (their own lines name none).
    companions: list[SourceRow] = dataclass_field(default_factory=list)

    @property
    def label_text(self) -> str:
        return self.label.text().replace("&", "").strip() if isinstance(self.label, QLabel) else ""

    @property
    def fields(self) -> tuple[str, ...]:
        return tuple(reference.field for reference in self.references)


def _row_widgets(form: QFormLayout, row: int) -> tuple[QWidget | None, QWidget | None, bool]:
    label = form_row_widget(form, row, QFormLayout.ItemRole.LabelRole)
    widget = form_row_widget(form, row, QFormLayout.ItemRole.FieldRole)
    spanning = False
    if widget is None:
        widget = form_row_widget(form, row, QFormLayout.ItemRole.SpanningRole)
        spanning = widget is not None
    return label, widget, spanning


def collect_rows(
    pages: Sequence[tuple[str, QWidget]], references: Iterable[SettingReference]
) -> list[SourceRow]:
    """Every row of the forms of ``pages`` (tab key, form page), with the settings it holds."""

    rows: list[SourceRow] = []
    by_field_widget: dict[int, SourceRow] = {}
    references = tuple(references)
    by_key = {reference.field: reference for reference in references}
    for tab, page in pages:
        form = page.layout()
        if not isinstance(form, QFormLayout):
            continue
        for index in range(form.rowCount()):
            label, widget, spanning = _row_widgets(form, index)
            if widget is None:
                continue
            deferred = (
                tuple(by_key[field] for field in widget.fields if field in by_key)
                if isinstance(widget, DeferredSettingsRows)
                else ()
            )
            row = SourceRow(tab, form, label, widget, spanning, deferred, index)
            rows.append(row)
            by_field_widget[id(widget)] = row
    found: dict[int, list[SettingReference]] = {}
    pending = list(references)
    for tab, page in pages:
        remaining: list[SettingReference] = []
        for reference in pending:
            # A setting is looked for on its own tab first; the others are searched afterwards.
            if reference.tab != tab and any(reference.tab == key for key, _ in pages):
                remaining.append(reference)
                continue
            control = page.findChild(QWidget, reference.control)
            owner = _owning_row(control, page, by_field_widget)
            if owner is None:
                remaining.append(reference)
                continue
            found.setdefault(id(owner), []).append(reference)
        pending = remaining
    for _tab, page in pages:
        for reference in list(pending):
            control = page.findChild(QWidget, reference.control)
            owner = _owning_row(control, page, by_field_widget)
            if owner is not None:
                found.setdefault(id(owner), []).append(reference)
                pending.remove(reference)
    for row in rows:
        if not row.references:
            row.references = tuple(found.get(id(row), ()))
    return rows


def _owning_row(
    control: QWidget | None, page: QWidget, rows: Mapping[int, SourceRow]
) -> SourceRow | None:
    node = control
    while node is not None and node is not page:
        row = rows.get(id(node))
        if row is not None:
            return row
        node = node.parentWidget()
    return None


def arrange(rows: Sequence[SourceRow]) -> list[SourceRow]:
    """Give every row its place and return the rows that lead (setting rows and rows with an
    ``@`` line), each with the rows that follow it; a follower is never returned on its own."""

    leaders: list[SourceRow] = []
    previous: dict[int, SourceRow] = {}
    orphans: list[SourceRow] = []
    for row in rows:
        if row.references:
            row.key = row.references[0].field
            row.place = placement(row.key, row.tab)
        else:
            marker = row.field
            object_name = (
                marker.displays[0].control
                if isinstance(marker, DeferredSettingsRows) and marker.displays
                else marker.objectName()
            )
            row.key = row_key(object_name, row.tab, row.label_text)
            row.place = PLACEMENTS.get(row.key)
        form_id = id(row.form)
        if row.place is not None:
            leaders.append(row)
            for orphan in orphans:
                if id(orphan.form) == form_id:
                    # A form's first rows without a setting go before the row below them.
                    row.companions.append(orphan)
            orphans = [orphan for orphan in orphans if id(orphan.form) != form_id]
            previous[form_id] = row
            continue
        anchor = previous.get(form_id)
        if anchor is None:
            orphans.append(row)
        else:
            anchor.companions.append(row)
    for orphan in orphans:
        # A form with no setting row at all: its rows stay together, folded under Library.
        orphan.place = placement("", orphan.tab)
        leaders.append(orphan)
    return leaders


def ordered(leaders: Iterable[SourceRow], group: str) -> list[tuple[SettingPlacement, SourceRow]]:
    """One group's leading rows in display order: essentials first, then section by section,
    each section in table order."""

    sections = [section.key for section in GROUPS_BY_KEY[group].sections]
    items = [
        (row.place, row) for row in leaders if row.place is not None and row.place.group == group
    ]
    items.sort(
        key=lambda item: (
            not item[0].essential,
            sections.index(item[0].section),
            item[0].position,
            item[1].index,
        )
    )
    return items


def take_row(row: SourceRow) -> tuple[QWidget | None, QWidget]:
    """Remove ``row`` from its form without deleting its widgets; return its label and field."""

    for index in range(row.form.rowCount()):
        label, widget, _spanning = _row_widgets(row.form, index)
        if widget is row.field:
            taken = row.form.takeRow(index)
            # 0.8.58: the taken layout items are deleted (never their widgets). Kept alive, each
            # stayed the item its widget tells when its size changes, so the form the row moves to
            # never heard of it: a row measured before its style sheet kept that height and a
            # description lost its last line.
            for item in (taken.labelItem, taken.fieldItem):
                if item is not None and isValid(item):
                    delete(item)
            return label, widget
    return row.label, row.field


__all__ = ["SourceRow", "arrange", "collect_rows", "ordered", "take_row"]
