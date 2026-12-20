"""Where a setting's row sits in the Settings workspace (0.8.11).

The rows used to follow their neighbours in one tab's form; the workspace now places every row by
its line in ``ui/settings_layout.py``. ``assert_placed`` checks that each setting's control sits in
the section form its line names (essentials, or the group's Advanced fold), and that settings
sharing a form keep the table's order.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QFormLayout, QWidget

from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.settings_layout import placement
from beatneat.ui.settings_workspace import section_form_name


def form_of(window: Any, field: str) -> QWidget:
    """The section form that holds ``field``'s row, as its table line names it."""

    place = placement(field)
    name = section_form_name(place.group, place.section, advanced=not place.essential)
    form = window.findChild(QWidget, name)
    assert form is not None, (field, name)
    return form


def assert_placed(window: Any, *fields: str) -> None:
    """Each field's control is in the form its line names; shared forms keep the table order."""

    rows: dict[int, list[tuple[int, int, str]]] = {}
    for field in fields:
        control = window.settings_workspace.find_control(SETTINGS_BY_FIELD[field].control)
        assert control is not None, field
        form = form_of(window, field)
        assert form.isAncestorOf(control), (field, form.objectName())
        layout = form.layout()
        assert isinstance(layout, QFormLayout)
        node: QWidget | None = control
        row = -1
        while node is not None and node is not form:
            row, _role = layout.getWidgetPosition(node)
            if row >= 0:
                break
            node = node.parentWidget()
        assert row >= 0, field
        rows.setdefault(id(form), []).append((placement(field).position, row, field))
    for placed in rows.values():
        by_table = [field for _position, _row, field in sorted(placed)]
        by_form = [field for _position, _row, field in sorted(placed, key=lambda item: item[1])]
        assert by_form == by_table, by_form
