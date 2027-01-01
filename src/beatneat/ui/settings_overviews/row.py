"""A plain sentence and an optional route to an existing control."""

from dataclasses import dataclass

from beatneat.ui import messages_settings_overviews as msg


@dataclass(frozen=True, slots=True)
class Row:
    field: str
    text: str
    advanced: bool = False
    control: str = ""


def state(enabled: bool) -> str:
    return msg.ON() if enabled else msg.OFF()
