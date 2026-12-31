"""A control gives back the stored value until a person changes it (0.9.10).

A control may show less than the stored value holds: a field with one decimal, a size in whole
GiB, a value outside its range. ``ShownValues`` keeps what a group of controls was given beside
what they read back for it; while a control still reads the same, its setting is the stored value
itself. Every group of Settings' editors uses it (``settings_deferred.DeferredSettingsGroup``).

``show_number`` and ``show_lines`` fill the fields that would otherwise hide a part of the value:
a number is shown with all its decimals, and a list has one entry per line.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from decimal import Decimal
from typing import Any, Final

from PySide6.QtWidgets import QDoubleSpinBox, QPlainTextEdit, QSpinBox

from beatneat.domain.name_lists import join_names, split_names

GIB: Final = 1024**3
_OWN_DECIMALS: Final = "ownDecimals"
_MOST_DECIMALS: Final = 6


class ShownValues:
    """The stored values some controls show, each with what its control read back."""

    def __init__(self) -> None:
        self._given: dict[str, tuple[Any, Any]] = {}

    def show(self, stored: Callable[[str], Any], read: Mapping[str, Any]) -> None:
        """The controls were just filled: ``read`` is what they give for ``stored`` (by name)."""

        self._given = {field: (deepcopy(value), stored(field)) for field, value in read.items()}

    def forget(self, field: str) -> None:
        """What ``field``'s control shows now was chosen."""

        self._given.pop(field, None)

    def exact(self, read: Mapping[str, Any]) -> dict[str, Any]:
        """``read``, with the stored value of every control that reads as it was filled."""

        values = dict(read)
        for field, (shown, stored) in self._given.items():
            if field in values and values[field] == shown:
                values[field] = stored
        return values


def show_number(field: QDoubleSpinBox, value: float) -> None:
    """Show ``value`` with every decimal it has, and at least the field's own number of them."""

    own = field.property(_OWN_DECIMALS)
    if own is None:
        own = field.decimals()
        field.setProperty(_OWN_DECIMALS, own)
    exponent = Decimal(repr(round(float(value), _MOST_DECIMALS))).normalize().as_tuple().exponent
    needed = max(int(own), -exponent if isinstance(exponent, int) else 0)
    # Widened before the value and narrowed after it: Qt rounds a field to its decimals.
    field.setDecimals(max(field.decimals(), needed))
    field.setValue(value)
    field.setDecimals(needed)


def show_gib(field: QSpinBox, size: int) -> None:
    """Show ``size`` bytes in whole GiB, at least one."""

    field.setValue(max(1, round(size / GIB)))


def show_lines(field: QPlainTextEdit, entries: Iterable[str]) -> None:
    field.setPlainText("\n".join(entries))


def entered_lines(field: QPlainTextEdit) -> list[str]:
    """One entry per line, trimmed, without empty lines."""

    return [entry for line in field.toPlainText().split("\n") if (entry := line.strip())]


def show_names(field: QPlainTextEdit, text: str) -> None:
    """Show the names of a text that holds several (``domain/name_lists``), one per line."""

    show_lines(field, (name for part in split_names(text) if (name := part.strip())))


def entered_names(field: QPlainTextEdit) -> str:
    return join_names(entered_lines(field))


__all__ = [
    "GIB",
    "ShownValues",
    "entered_lines",
    "entered_names",
    "show_gib",
    "show_lines",
    "show_names",
    "show_number",
]
