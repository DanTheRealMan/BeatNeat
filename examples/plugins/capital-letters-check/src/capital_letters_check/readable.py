"""Readable capitals: what to make of a title or an album name written all in capitals or all in
lower case. Pure Python, standard library only.

:func:`assess` answers one of three things:

* ``keep``: leave the text as it is (mixed case, no letters with case, a script whose casing
  this check does not touch, or a word it keeps as written);
* ``propose``: a readable version, in title case (small words such as "of" and "the" in lower
  case inside a title, "feat." in lower case), keeping acronyms, Roman numerals and listed
  stylised names ("AC/DC", "iPhone") as they are written;
* ``attention``: the text is in capitals or lower case, but something about it makes the check
  unsure (a short word that may be an acronym, Greek or Turkish letters, a script whose casing it
  leaves to you); nothing is proposed.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

Verdict = Literal["keep", "propose", "attention"]

# Stylised names written exactly so, whatever case the text uses. A plugin option adds more.
STYLISED_NAMES: tuple[str, ...] = (
    "AC/DC",
    "R&B",
    "iPhone",
    "iPod",
    "eBay",
    "OK",
    "UK",
    "USA",
    "UFO",
    "EP",
    "LP",
)
# Words title case keeps in lower case inside a title (never first, last or after a bracket).
SMALL_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "but",
        "by",
        "for",
        "from",
        "in",
        "into",
        "nor",
        "of",
        "on",
        "or",
        "per",
        "so",
        "the",
        "to",
        "up",
        "via",
        "vs.",
        "vs",
        "with",
        "yet",
    }
)
# Written in lower case wherever they are.
ALWAYS_LOWER: frozenset[str] = frozenset({"feat.", "ft.", "feat", "ft", "featuring"})
# Words without a vowel that are words, not acronyms (Mr, Dr, St, vs.).
NO_VOWEL_WORDS: frozenset[str] = frozenset(
    {
        "mr",
        "mr.",
        "mrs",
        "mrs.",
        "ms",
        "ms.",
        "dr",
        "dr.",
        "st",
        "st.",
        "jr",
        "jr.",
        "sr",
        "sr.",
        "vs",
        "vs.",
        "ft",
        "ft.",
        "hmm",
        "shh",
        "brr",
        "grr",
        "psst",
        "tsk",
        "nth",
        "pt",
        "pt.",
    }
)
# Letters whose casing is special in Turkish and Azerbaijani: a text holding them is left alone.
TURKISH_LETTERS: frozenset[str] = frozenset("İ\u0131ĞğŞş")
_ROMAN = re.compile(r"^(?=[IVX]{2,})X{0,3}(?:IX|IV|V?I{0,3})$")
_TOKEN = re.compile(r"[\w'\u2019&./]+|[^\w'\u2019&./]+")
_OPENERS = frozenset('([{:-\u2013\u2014"“/')
_VOWELS = frozenset("aeiouyàáâãäåæèéêëìíîïòóôõöøùúûüýÿœ")


@dataclass(frozen=True)
class Assessment:
    """What to do with one text, and why, in plain words."""

    verdict: Verdict
    proposal: str | None
    reason: str


def _script(character: str) -> str:
    try:
        return unicodedata.name(character).split(" ", 1)[0]
    except ValueError:
        return ""


def _cased(character: str) -> bool:
    return character.upper() != character.lower()


def _stylised(names: Iterable[str]) -> dict[str, str]:
    return {name.casefold(): name for name in names if name}


def _abbreviation(token: str) -> bool:
    """A token such as S.O.S or U.S.A.: letters with dots between them."""

    return bool(re.fullmatch(r"(?:\w\.){2,}\w?\.?", token))


def _capitalise(word: str) -> str:
    """One word in title case: its first letter upper, the rest lower; after a one-letter
    prefix and an apostrophe (O'Brien, L'Amour) the part after it too, when it is long."""

    if not word:
        return word
    for apostrophe in ("'", "\u2019"):
        if apostrophe in word:
            head, _, tail = word.partition(apostrophe)
            if len(head) == 1 and head.casefold() not in {"y", "i"} and len(tail) >= 3:
                return head.upper() + apostrophe + tail[:1].upper() + tail[1:].lower()
            return _capitalise(head) + apostrophe + tail.lower() if head else word.lower()
    if "-" in word:
        return "-".join(_capitalise(part) for part in word.split("-"))
    if word[:2].casefold() == "ij" and len(word) > 2:
        return "IJ" + word[2:].lower()
    return word[:1].upper() + word[1:].lower()


def _word_kind(token: str, names: Mapping[str, str], *, single: bool) -> str:
    """How a word of an all-capitals text is read: listed, roman, acronym, unsure or word."""

    folded = token.casefold()
    if folded in names:
        return "listed"
    if folded in NO_VOWEL_WORDS:
        return "word"
    if _ROMAN.fullmatch(token.upper()):
        return "roman"
    if _abbreviation(token) or any(character.isdigit() for character in token):
        return "acronym"
    letters = [character for character in folded if character.isalpha()]
    if letters and not any(character in _VOWELS for character in letters):
        return "acronym"  # no vowel: BBC, NYC, MTV, XTC
    if single and len(letters) <= 4:
        return "unsure"  # one short word on its own may well be an acronym
    return "word"


def assess(text: str, *, names: Iterable[str] = STYLISED_NAMES, what: str = "title") -> Assessment:
    """What to make of ``text`` (a title or an album name; ``what`` names it)."""

    value = unicodedata.normalize("NFC", text or "").strip()
    cased = [character for character in value if _cased(character)]
    if not cased:
        return Assessment("keep", None, f"The {what} has no letters with case.")
    upper = all(character == character.upper() for character in cased)
    lower = all(character == character.lower() for character in cased)
    if not upper and not lower:
        return Assessment("keep", None, f"The {what} mixes capitals and small letters already.")
    if any(character in TURKISH_LETTERS for character in value):
        return Assessment(
            "attention",
            None,
            f"The {what} holds Turkish letters, whose capitals follow their own rules: left as "
            "it is for you to decide.",
        )
    scripts = {_script(character) for character in cased}
    if "GREEK" in scripts:
        return Assessment(
            "attention",
            None,
            f"The {what} is written in Greek {'capitals' if upper else 'small letters'}; Greek "
            "casing (its accents and final sigma) is left as it is for you to decide.",
        )
    if scripts - {"LATIN"}:
        return Assessment(
            "attention",
            None,
            f"The {what} is written all in {'capitals' if upper else 'small letters'} in a "
            "script whose casing this check leaves to you.",
        )
    listed = _stylised(names)
    if value.casefold() in listed:
        styled = listed[value.casefold()]
        if styled == value:
            return Assessment("keep", None, f"The {what} is a listed name, written as listed.")
        return Assessment(
            "propose",
            styled,
            f"The {what} is a listed name, written {styled}.",
        )
    tokens = _TOKEN.findall(value)
    words = [token for token in tokens if any(_cased(character) for character in token)]
    single = len(words) == 1
    pieces: list[str] = []
    word_index = 0
    after_opener = True
    for token in tokens:
        if not any(_cased(character) for character in token):
            pieces.append(token)
            if token.strip() and token.strip()[-1:] in _OPENERS:
                after_opener = True
            continue
        word_index += 1
        last = word_index == len(words)
        folded = token.casefold()
        if folded in listed:
            kind = "listed"
        elif upper:
            kind = _word_kind(token, listed, single=single)
        else:
            kind = "word"
        if kind == "listed":
            pieces.append(listed[folded])
        elif kind in {"roman", "acronym"}:
            pieces.append(token.upper())
        elif kind == "unsure":
            return Assessment(
                "attention",
                None,
                f"The {what} is one short word in capitals, which may be an acronym or a "
                "stylised name: left as it is for you to decide.",
            )
        elif folded in ALWAYS_LOWER or (folded in SMALL_WORDS and not after_opener and not last):
            pieces.append(folded)
        else:
            pieces.append(_capitalise(token))
        after_opener = token[-1:] in _OPENERS
    proposal = "".join(pieces)
    if proposal == value:
        return Assessment("keep", None, f"The {what} is already as this check would write it.")
    written = "capital letters" if upper else "small letters"
    return Assessment("propose", proposal, f"The {what} is written all in {written}.")


__all__ = ["STYLISED_NAMES", "Assessment", "assess"]
