"""One scale for the size of a file or a drive: decimal units and three figures."""

from __future__ import annotations

from typing import Final

UNITS: Final = ("KB", "MB", "GB", "TB", "PB")


def scaled(value: float) -> tuple[float, int, str]:
    """The number to show, how many decimals it gets, and its unit (empty: plain bytes)."""

    amount, unit = float(value), ""
    for larger in UNITS:
        if abs(amount) < 1000:
            break
        amount, unit = amount / 1000, larger
    if not unit:
        return amount, 0, unit
    return amount, 2 if abs(amount) < 10 else 1 if abs(amount) < 100 else 0, unit


def size_text(value: int) -> str:
    """``5.37 GB``, ``980 KB``, ``1 byte``: what a service answers. The window translates it."""

    amount, digits, unit = scaled(value)
    if not unit:
        return "1 byte" if value == 1 else f"{value:,} bytes"
    return f"{amount:,.{digits}f} {unit}"


def shown_bytes(text: str) -> float:
    """The number of bytes that ``size_text`` showed, as near as its figures go."""

    number, unit = text.split(" ")
    factor = 1000 ** (UNITS.index(unit) + 1) if unit in UNITS else 1
    return float(number.replace(",", "")) * factor
