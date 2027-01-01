"""An error of the system in the desktop's language, with what to do about it (0.9.12).

A server record says it in English, either with the system's code or already in the sentences of
``application/system_errors``. Both are known in whole, so the words around them stay as they are.
"""

from __future__ import annotations

import re
from typing import Final

from beatneat.application.system_errors import (
    CONVERTED_FILE_MISSED,
    ORIGINAL_MISSING,
    SENTENCES,
    SystemProblem,
    plain_system_errors,
)
from beatneat.domain.not_in_library import NO_RECORD, NOT_IN_LIBRARY
from beatneat.messages import Message, viewing_draft
from beatneat.ui import messages_tools_shared as msg

_WORDS: Final = {
    SystemProblem.MISSING: msg.SYSTEM_MISSING,
    SystemProblem.MISSING_FILE: msg.SYSTEM_MISSING_FILE,
    SystemProblem.NO_ACCESS: msg.SYSTEM_NO_ACCESS,
    SystemProblem.FULL: msg.SYSTEM_FULL,
    SystemProblem.AWAY: msg.SYSTEM_AWAY,
    SystemProblem.OCCUPIED: msg.SYSTEM_OCCUPIED,
    SystemProblem.NAME: msg.SYSTEM_NAME,
}
_SENTENCES: Final = (
    *(
        (_WORDS[problem], sentence)
        for problem, sentence in SENTENCES.items()
        if problem is not SystemProblem.MISSING_FILE
    ),
    (msg.CHANGE_NOT_RECORDED, NO_RECORD),
)
_FILE_SENTENCES: Final = (
    (msg.SYSTEM_MISSING_FILE, SENTENCES[SystemProblem.MISSING_FILE]),
    (msg.SONG_NOT_SCANNED, NOT_IN_LIBRARY),
    (msg.CONVERTED_FILE_MISSED, CONVERTED_FILE_MISSED),
    (msg.ORIGINAL_MISSING, ORIGINAL_MISSING),
)
_FIELD: Final = re.compile(r"\{(\w+)\}")


def _say(problem: SystemProblem, file: str) -> str:
    message = _WORDS[problem]
    return message(file=file) if problem is SystemProblem.MISSING_FILE else message()


def plain_words(text: str) -> str:
    """``text`` without codes of the system."""

    text = plain_system_errors(text, _say)
    if not viewing_draft():
        return text
    for message, sentence in _SENTENCES:
        text = text.replace(sentence, message())
    for message, sentence in _FILE_SENTENCES:
        parts = _FIELD.split(sentence)  # words, a field's name, words, ...
        pattern = "".join(
            rf"(?P<{part}>[^\"\n]+)" if index % 2 else re.escape(part)
            for index, part in enumerate(parts)
        )

        def translated(match: re.Match[str], message: Message = message) -> str:
            return message(**match.groupdict())

        text = re.sub(pattern, translated, text)
    return text
