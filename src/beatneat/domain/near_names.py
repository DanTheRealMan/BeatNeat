"""Which names look like a typed one (0.9.10).

A person types a name; the list they mean has it in another spelling, or doesn't have it. Two
questions, both answered from names that BeatNeat already has. Nothing is sent anywhere:

* :class:`NameWords`: whether a typed name is one of these names, or a part of one. Case, accents,
  "The", "&" and "and", punctuation and spaces make no difference.
* :class:`NearNames`: the names that look most like a typed one that isn't there ("Santanna":
  "Santana"; "Vale Juniper": "Juniper Vale").
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Final

from beatneat.domain.artist_names import folded_spelling, loose_spelling_key

# How alike two names have to be, from 0 to 1.
_ALIKE: Final = 0.75
# So many names with the most pieces in common are compared letter by letter.
_COMPARED: Final = 40
_JOINED: Final = re.compile(r"\s*[&+]\s*")
_SILENT: Final = re.compile(r"['.]")
_GAP: Final = re.compile(r"[^\w]+")
# Words that a spelling may write another way or leave out.
_LOOSE: Final = frozenset({"and", "the"})


def plain_words(value: str | None) -> str:
    """The name in small letters without accents and punctuation, "&" and "+" as "and"."""

    text = _JOINED.sub(" and ", folded_spelling(value))
    text = "".join(
        part for part in unicodedata.normalize("NFKD", text) if not unicodedata.combining(part)
    )
    return " ".join(_GAP.sub(" ", _SILENT.sub("", text)).split())


@dataclass(frozen=True, slots=True)
class TypedName:
    """A name as typed, in the forms it is looked for."""

    text: str
    words: str
    key: str

    @classmethod
    def of(cls, value: str) -> TypedName:
        text = " ".join(value.split()).casefold()
        return cls(text, plain_words(value), loose_spelling_key(value))

    @property
    def longest(self) -> str:
        """The longest word that every spelling of the name has; "" when it has none."""

        return max(
            (w for w in self.words.replace("_", " ").split() if w not in _LOOSE),
            key=len,
            default="",
        )


def could_be(name: str, longest: str) -> bool:
    """A quick look before :class:`NameWords`, for a search through many thousands of names:
    False only when a name in plain letters doesn't have the ``longest`` word of a typed one."""

    if not longest or not name.isascii():
        return True
    return longest in "".join(filter(str.isalnum, name.casefold()))


@dataclass(frozen=True, slots=True)
class NameWords:
    """The names of one thing (a title and what its tags say), ready to be looked through."""

    text: str
    words: str
    keys: frozenset[str]

    @classmethod
    def of(cls, names: Iterable[str]) -> NameWords:
        known = list(dict.fromkeys(names))
        return cls(
            "\n".join(name.casefold() for name in known),
            "\n".join(plain_words(name) for name in known),
            frozenset(loose_spelling_key(name) for name in known),
        )

    def has(self, typed: TypedName) -> bool:
        """Whether ``typed`` is one of the names, or a part of one."""

        return (
            typed.text in self.text
            or (bool(typed.words) and typed.words in self.words)
            or (bool(typed.key) and typed.key in self.keys)
        )


def _pieces(words: str) -> set[str]:
    """The name in pieces of three letters, word by word: another order has the same ones."""

    padded = [f" {word} " for word in words.split()]
    return {word[at : at + 3] for word in padded for at in range(len(word) - 2)}


class NearNames:
    """Finds the names that look most like a typed one. The names are taken apart once."""

    def __init__(self, names: Iterable[str]) -> None:
        self._names = list(dict.fromkeys(name for name in names if name))
        self._words = [plain_words(name) for name in self._names]
        self._with: dict[str, list[int]] = defaultdict(list)
        self._sizes: list[int] = []
        for at, words in enumerate(self._words):
            pieces = _pieces(words)
            self._sizes.append(len(pieces))
            for piece in pieces:
                self._with[piece].append(at)

    def of(self, name: str, limit: int = 3) -> tuple[str, ...]:
        """At most ``limit`` names, the one that looks most like ``name`` first."""

        words = plain_words(name)
        pieces = _pieces(words)
        if not pieces:
            return ()
        shared: Counter[int] = Counter()
        for piece in pieces:
            shared.update(self._with.get(piece, ()))
        likely = sorted(shared, key=lambda at: (-shared[at] / (len(pieces) + self._sizes[at]), at))[
            :_COMPARED
        ]
        alike = [(_alike(words, self._words[at]), at) for at in likely]
        best = sorted((-ratio, at) for ratio, at in alike if ratio >= _ALIKE)
        return tuple(self._names[at] for _ratio, at in best[:limit])


def _alike(one: str, other: str) -> float:
    """How alike two names are: letter by letter, or by the words they share in any order."""

    letters = SequenceMatcher(None, one, other, autojunk=False).ratio()
    these, those = set(one.split()), set(other.split())
    return max(letters, 2 * len(these & those) / (len(these) + len(those)))


__all__ = ["NameWords", "NearNames", "TypedName", "plain_words"]
