"""The same decimal size labels in charts, previews and settings."""

from decimal import Decimal

from beatneat.domain.byte_sizes import UNITS, scaled
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words


def storage_size(value: float) -> str:
    amount, digits, unit = scaled(value)
    if not unit:
        return (
            f"{display_number(amount, decimals=0)} B"
            if viewing_draft()
            else words.ACTIVITY_SETTLE_BYTES(n=int(amount))
        )
    label = words.SOUND_MB() if unit == "MB" else unit
    return f"{display_number(amount, decimals=digits)} {label}"


def removal_size(value: int, *, include_rounded: bool = False) -> str:
    """Keep exact bytes whenever rounding understates a removal, optionally beside the estimate."""
    amount, digits, unit = scaled(value)
    if unit:
        shown = Decimal(f"{amount:.{digits}f}") * 1000 ** (UNITS.index(unit) + 1)
        if shown < value:
            exact = words.ACTIVITY_SETTLE_BYTES(n=value)
            return f"{storage_size(value)} ({exact})" if include_rounded else exact
    return storage_size(value)


def two_sizes(one: int, other: int) -> tuple[str, str]:
    """Two sizes to compare. Different ones that round to the same label are given exactly."""

    labels = storage_size(one), storage_size(other)
    if one == other or labels[0] != labels[1]:
        return labels
    return words.ACTIVITY_SETTLE_BYTES(n=one), words.ACTIVITY_SETTLE_BYTES(n=other)
