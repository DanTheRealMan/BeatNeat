"""The texts of the redesigned tool pages, found by their English words (0.9.9).

An adapter names its columns, filters and notes with a text of ``messages_tools_*.py``::

    columns = (words.RELEASE_IDS_FILE.text, words.RELEASE_IDS_CHANGES.text)

The adapter keeps the English words (filters, records and support output use them) and the page
shows them in the reader's language. A text that is declared needs no second list.
"""

from __future__ import annotations

from types import ModuleType
from typing import Final

from beatneat.messages import Message
from beatneat.ui import (
    messages_pages,
    messages_tools_audio,
    messages_tools_listening,
    messages_tools_plex,
    messages_tools_shared,
    messages_tools_split,
    messages_tools_tags,
)

# 0.9.10: some reworded tool texts live in ``messages_pages``; a tool file's own text comes first.
_MODULES: Final[tuple[ModuleType, ...]] = (
    messages_pages,
    messages_tools_shared,
    messages_tools_plex,
    messages_tools_tags,
    messages_tools_audio,
    messages_tools_listening,
    messages_tools_split,
)
_TEXTS: Final[dict[str, Message]] = {
    message.text: message
    for module in _MODULES
    for message in vars(module).values()
    if isinstance(message, Message) and not message.fields and not message.plural
}


def tool_text(original: str) -> str:
    """The words in the reader's language; words no tool text declares stay as they are."""

    message = _TEXTS.get(original)
    return original if message is None else message()


def is_tool_text(original: str) -> bool:
    return original in _TEXTS


__all__ = ["is_tool_text", "tool_text"]
