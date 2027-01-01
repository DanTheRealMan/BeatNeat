"""The same decimal size labels in charts, previews and settings."""

from beatneat.domain.byte_sizes import scaled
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


def two_sizes(one: int, other: int) -> tuple[str, str]:
    """Two sizes to compare. Different ones that round to the same label are given exactly."""

    labels = storage_size(one), storage_size(other)
    if one == other or labels[0] != labels[1]:
        return labels
    return words.ACTIVITY_SETTLE_BYTES(n=one), words.ACTIVITY_SETTLE_BYTES(n=other)
