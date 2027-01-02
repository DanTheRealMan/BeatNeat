"""The search of the Tools page (0.9.9): it finds tools and opens them.

A tool is found by its name, by what it does and by other words for it
(``ToolEntry.search_aliases``), in English and in the reader's language. A search phrase that opens
a tool with a choice made (``ToolEntry.shortcut``, "Loudness tags") is a result of its own that says
what it opens, so nothing happens that the list did not announce.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Final

from beatneat.messages import Message
from beatneat.ui import messages_tool_places as places
from beatneat.ui import review_messages as m
from beatneat.ui.tool_catalog import TOOLS_BY_KEY, ToolEntry
from beatneat.ui.tool_places import PAGE_NAMES, TOOL_PLACES
from beatneat.ui.tool_words import tool_description, tool_name

# What a shortcut's result says it opens, by its action.
_SHORTCUT_NOTES: Final[Mapping[str, Message]] = {"audio_leveling_tags": m.TOOLS_LIST_TAGS_ONLY}
# These existing aliases also match another tool. Prefer joining a divided album
# and converting a lossless file, without changing longer queries or hiding alternatives.
_PREFERRED_ALIASES: Final = {"split albums": "album_duplicates", "lossless": "lossless"}
# "Closest" offers a tool for a word that is spelled at least this much like one of its words.
_LIKENESS: Final = 0.75
MAX_CLOSEST: Final = 3


@dataclass(frozen=True, slots=True)
class ToolMatch:
    """A search result: what it opens, its name and the line under it."""

    key: str
    name: str
    what: str
    # The command a shortcut opens instead of the tool itself.
    action: str = ""
    # The key that opens what the words name: one task of the tool (``ToolEntry.alias_keys``).
    opens: str = ""


def _placed(match: ToolMatch) -> ToolMatch:
    """Name the row and its part, keeping the original key for opening it."""

    place = TOOL_PLACES.get(match.key)
    if not place or (place.page == "tools" and place.row == match.key):
        return match
    if place.page != "tools":
        title = PAGE_NAMES[place.page]()
    elif place.row == "duplicates":
        title = m.TOOLS_LIST_DUPLICATES()
    else:
        title = tool_name(place.row, TOOLS_BY_KEY[place.row].name)
    if match.action:
        title = f"{title} · {match.name}"
    elif place.part:
        title = f"{title} · {place.part()}"
    old = tool_name(match.key, TOOLS_BY_KEY[match.key].name)
    return replace(
        match,
        key=place.row,
        name=f"{title} ({places.PLACE_WAS(name=old)})",
        opens=match.opens or match.key,
    )


def find_tools(query: str, entries: Iterable[ToolEntry]) -> tuple[ToolMatch, ...]:
    """Show shortcuts and preferred exact aliases before partial names and descriptions."""

    terms = query.casefold().split()
    if not terms:
        return ()
    phrase = " ".join(terms)
    ranked: list[tuple[int, int, ToolMatch]] = []
    for position, entry in enumerate(entries):
        name = tool_name(entry.key, entry.name)
        what = tool_description(entry.key, entry.what)
        if shortcut := entry.shortcut:
            phrases = (shortcut.phrase(), shortcut.phrase.text)
            if any(_has_all(terms, words) for words in phrases):
                note = _SHORTCUT_NOTES.get(shortcut.action)
                text = what if note is None else note()
                ranked.append(
                    (0, position, ToolMatch(entry.key, phrases[0], text, shortcut.action))
                )
        place = TOOL_PLACES.get(entry.key)
        if place and place.part:
            entry = replace(
                entry, search_aliases=(*entry.search_aliases, place.part.text, place.part())
            )
        rank = _rank(phrase, terms, entry, name, what)
        if rank is not None:
            task = _task_words(phrase, terms, entry, rank)
            alias = task or (_alias(terms, entry) if rank == 4 else "")
            shown = m.TOOLS_LIST_MATCHES(words=alias) if alias else what
            if task.casefold() == phrase:
                rank = 1
            if _PREFERRED_ALIASES.get(phrase) == entry.key:
                rank = 0
            opens = entry.alias_keys.get(task, "")
            ranked.append((rank, position, ToolMatch(entry.key, name, shown, opens=opens)))
    ranked.sort(key=lambda item: item[:2])
    return tuple(_placed(match) for _rank_, _position, match in ranked)


def closest_tools(query: str, entries: Iterable[ToolEntry]) -> tuple[ToolMatch, ...]:
    """The tools that share a word with ``query``, or a word spelled much like one of its words
    (a typing slip); best first, at most ``MAX_CLOSEST``."""

    terms = [term for term in query.casefold().split() if len(term) > 2]
    scored: list[tuple[float, int, ToolMatch]] = []
    for position, entry in enumerate(entries):
        name = tool_name(entry.key, entry.name)
        what = tool_description(entry.key, entry.what)
        # A word of the tool's name counts most, then another word for it, then its description.
        sources = (
            (1.0, _words(entry.name, name)),
            (0.8, _words(*entry.search_aliases)),
            (0.6, _words(entry.what, what)),
        )
        score = sum(
            max(weight * _likeness(term, word) for weight, words in sources for word in words)
            for term in terms
        )
        if score:
            scored.append((-score, position, ToolMatch(entry.key, name, what)))
    scored.sort(key=lambda item: item[:2])
    return tuple(_placed(match) for _score, _position, match in scored[:MAX_CLOSEST])


def _rank(phrase: str, terms: list[str], entry: ToolEntry, name: str, what: str) -> int | None:
    names = (name, entry.name)
    if any(words.casefold().startswith(phrase) for words in names):
        return 1
    if any(_has_all(terms, words) for words in names):
        return 2
    # A phrase such as "audio format" beats the same words scattered through a description.
    if len(terms) > 1 and (phrase in what.casefold() or phrase in entry.what.casefold()):
        return 2
    if any(_has_all(terms, f"{one} {other}") for one, other in ((name, what), names)):
        return 3
    if _has_all(terms, f"{entry.name} {entry.what}"):
        return 3
    if _has_all(terms, " ".join((name, what, entry.name, entry.what, *entry.search_aliases))):
        return 4
    return None


def _task_words(phrase: str, terms: list[str], entry: ToolEntry, rank: int) -> str:
    """The words for one task of the tool that the search names ("" for the tool itself, or when
    it fits several tasks). The tool's own name is never one of its tasks."""

    named = [words for words in entry.alias_keys if words.casefold() == phrase]
    if not named and rank > 2:
        named = [words for words in entry.alias_keys if _has_all(terms, words)]
    return named[0] if len({entry.alias_keys[words] for words in named}) == 1 else ""


def _alias(terms: list[str], entry: ToolEntry) -> str:
    """The other word that made the match, when one alone explains it."""

    return next((words for words in entry.search_aliases if _has_all(terms, words)), "")


def _has_all(terms: list[str], words: str) -> bool:
    text = words.casefold()
    return all(term in text for term in terms)


def _words(*texts: str) -> set[str]:
    return {
        word
        for text in texts
        for part in text.casefold().split()
        if len(word := part.strip(".,;:()\"'")) > 1
    }


def _likeness(term: str, word: str) -> float:
    if term == word:
        return 1.0
    if len(term) > 2 and word.startswith(term):
        return 0.9
    if len(term) < 4 or len(word) < 4:
        return 0.0
    ratio = SequenceMatcher(None, term, word).ratio()
    return ratio if ratio >= _LIKENESS else 0.0


__all__ = ["MAX_CLOSEST", "ToolMatch", "closest_tools", "find_tools"]
