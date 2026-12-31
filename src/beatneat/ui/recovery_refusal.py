"""Navigation for the capacity guard shared by local and server-backed writes."""

import re

from beatneat.ui import messages_pages as words


def recovery_refusal(message: str) -> tuple[str, str] | None:
    """The service task passes only exception text. Recognize the two capacity responses
    before translation. Other refusals, especially recovery-required outcomes, stay intact.
    """
    match = re.match(
        r"^(?:Recovery location limit reached: )?The recovery (file-count|disk-space) "
        r"limit would be exceeded \(([\d,. A-Za-z]+) projected; ([\d,. A-Za-z]+) allowed",
        message,
    )
    if not match:
        return None
    kind, needed, limit = match.groups()
    if kind == "file-count":
        return "recoveryMaxFileCountSpinBox", words.RECOVERY_COUNT_FULL(needed=needed, limit=limit)
    return "recoveryMaxGiBSpinBox", words.RECOVERY_BYTES_FULL(needed=needed, limit=limit)
