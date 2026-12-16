"""Spelling splits between a file's tags and Plex (0.7.93).

After a batch of writes, Plex's check found written tracks whose album, album artist or artist
differ from Plex's only by spelling: Plex had merged each into an existing album or artist, so
Plex shows one name and the file carries another ("The Chicago Transit Authority" / "Chicago
Transit Authority", "Sérgio Mendes" / "Sergio Mendes", "Thirty Eight Special" / "38 Special",
a typographic ellipsis and curly quotes against three dots and straight quotes in '... "Let Me
Sing"', "Miss E [ellipsis] So Addictive" / "Miss E ...So Addictive"). The spelling rule: an
artist is spelled as Plex names it, and an album title converges to the Library's / Plex's
spelling.

:func:`classify_split` compares one field's file and Plex values:

* ``spelling``: the same name once case, diacritics, quote, ellipsis and colon styles (U+2236 and
  the fullwidth colon read ":"), a leading "The", "&" / "+" / "and", numerals against number words
  ("Thirty Eight" = "38") and the remaining punctuation and spacing are folded away
  (:func:`spelling_key`); :func:`spelling_differences` names which of these differ;
* ``name_form`` (artists only): the shorter name is the longer one's last words and the longer
  is no joint credit ("Nilsson" / "Harry Nilsson"): the same act under a shorter name;
* ``credit_differs``: one side is a joint credit and the other one of its acts ("Jimmy Gilmer &
  The Fireballs" / "The Fireballs"): a credit, never a spelling, so it is reported, not
  rewritten;
* ``None``: a different name (Plex's check reports it as it does today).

Pure functions; no I/O.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from functools import lru_cache
from typing import Final

SPLIT_FIELDS: Final = ("album", "album_artist", "artist")
SPLIT_KINDS: Final = ("spelling", "name_form", "credit_differs")
# The kinds a rewrite takes the Plex value for; a credit is only reported.
REWRITABLE_KINDS: Final = frozenset({"spelling", "name_form"})
_ARTIST_FIELDS: Final = frozenset({"album_artist", "artist"})

_SINGLE_QUOTES: Final = "\u2018\u2019\u201a\u201b\u2032\u02bc\uff07`\u00b4"
_DOUBLE_QUOTES: Final = "\u201c\u201d\u201e\u201f\u2033\uff02\u00ab\u00bb"
_DASHES: Final = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"
_COLONS: Final = "\u2236\uff1a\ua789\ufe55\ufe13"
_QUOTES: Final = str.maketrans(
    {**dict.fromkeys(_SINGLE_QUOTES, "'"), **dict.fromkeys(_DOUBLE_QUOTES, '"')}
)
_COLON_STYLES: Final = str.maketrans(dict.fromkeys(_COLONS, ":"))
_DASH_STYLES: Final = str.maketrans(dict.fromkeys(_DASHES, "-"))
_ELLIPSIS: Final = re.compile(r"\u2026|\.{3,}")
# A private-use character that stands for the ellipsis while the width is folded.
_GUARD: Final = chr(0xE000)

_UNITS: Final = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_TENS: Final = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_JOINT_CREDIT: Final = re.compile(
    r"\s*(?:&|\+|/|,|;|\band\b|\bwith\b|\bfeat(?:uring)?\b\.?|\bft\b\.?|\bvs\b\.?|\bx\b)\s*",
    re.IGNORECASE,
)


def _case(value: str) -> str:
    return value.casefold()


def _diacritics(value: str) -> str:
    decomposed = unicodedata.normalize("NFD", value)
    return unicodedata.normalize(
        "NFC",
        "".join(character for character in decomposed if not unicodedata.combining(character)),
    )


def _quotes(value: str) -> str:
    return value.translate(_QUOTES)


def _ellipsis(value: str) -> str:
    return _ELLIPSIS.sub("...", value)


def _colon(value: str) -> str:
    return value.translate(_COLON_STYLES)


def _leading_the(value: str) -> str:
    return re.sub(r"^\s*the\s+", "", value, flags=re.IGNORECASE)


def _and(value: str) -> str:
    return re.sub(r"\s*[&+]\s*", " and ", value)


def _number(words: list[str]) -> tuple[int, int] | None:
    """The number the first words name ("thirty eight" -> 38) and how many words it took."""

    if not words:
        return None
    first = words[0]
    if first in _TENS:
        if len(words) > 1 and words[1] in _UNITS and 0 < _UNITS[words[1]] < 10:
            return _TENS[first] + _UNITS[words[1]], 2
        return _TENS[first], 1
    if first in _UNITS:
        return _UNITS[first], 1
    return None


def _numerals(value: str) -> str:
    tokens = re.split(r"([\s\-]+)", value)
    words = [token for token in tokens if token and not re.fullmatch(r"[\s\-]+", token)]
    result: list[str] = []
    index = 0
    while index < len(words):
        found = _number([word.casefold() for word in words[index : index + 2]])
        if found is None:
            result.append(words[index])
            index += 1
            continue
        number, used = found
        result.append(str(number))
        index += used
    return " ".join(result)


def _width(value: str) -> str:
    # Compatibility forms (fullwidth letters, ligatures); the ellipsis is its own step.
    protected = value.replace("\N{HORIZONTAL ELLIPSIS}", _GUARD)
    return unicodedata.normalize("NFKC", protected).replace(_GUARD, "\N{HORIZONTAL ELLIPSIS}")


def _spacing(value: str) -> str:
    return "".join(value.split())


def _punctuation(value: str) -> str:
    return "".join(character for character in value if character.isalnum())


# The folding steps, in order; each can be left out to see whether it is needed. The last step
# is the punctuation (the key) or only the spacing (to name the differences).
_STEPS: Final[tuple[tuple[str, Callable[[str], str]], ...]] = (
    ("case", _case),
    ("diacritics", _diacritics),
    ("quotes", _quotes),
    ("ellipsis", _ellipsis),
    ("colon", _colon),
    ("width", _width),
    ("leading_the", _leading_the),
    ("and", _and),
    ("numerals", _numerals),
)
DIFFERENCE_KINDS: Final = (*(name for name, _step in _STEPS), "spacing", "punctuation")


def _folded(value: str | None, *, skip: str | None = None, strict: bool = False) -> str:
    text = " ".join((value or "").translate(_DASH_STYLES).split())
    for name, step in _STEPS:
        if name != skip:
            text = step(text)
    if strict:
        return text if skip == "spacing" else _spacing(text)
    return _punctuation(text)


def spelling_key(value: str | None) -> str:
    """The identity of a name across spellings (see the module): "Thirty Eight Special" and
    "38 Special" are ``38special``; "Sérgio Mendes" and "Sergio Mendes" ``sergiomendes``."""

    return _folded(value)


def same_spelling(left: str | None, right: str | None) -> bool:
    """Two non-empty names that differ only by spelling (or not at all)."""

    key = spelling_key(left)
    return bool(key) and key == spelling_key(right)


def spelling_differences(left: str | None, right: str | None) -> tuple[str, ...]:
    """Which foldings two same-spelling names need (``case``, ``diacritics``, ``quotes``,
    ``ellipsis``, ``colon``, ``width``, ``leading_the``, ``and``, ``numerals``, ``spacing``,
    ``punctuation``): a folding is named when the names differ without it; ``punctuation`` when
    they differ by other punctuation. Empty for different names or equal values."""

    if left == right or not same_spelling(left, right):
        return ()
    names = (*(name for name, _step in _STEPS), "spacing")
    if _folded(left, strict=True) != _folded(right, strict=True):
        found = [
            name for name in names[:-1] if _folded(left, skip=name) != _folded(right, skip=name)
        ]
        return (*found, "punctuation")
    return tuple(
        name
        for name in names
        if _folded(left, skip=name, strict=True) != _folded(right, skip=name, strict=True)
    )


@lru_cache(maxsize=32_768)
def _words(value: str) -> tuple[str, ...]:
    return tuple(word for word in re.split(r"[^\w]+", _folded_words(value)) if word)


def _folded_words(value: str) -> str:
    text = " ".join(value.translate(_DASH_STYLES).split())
    for _name, step in _STEPS:
        text = step(text)
    return text


def joint_credit_acts(value: str | None) -> tuple[str, ...]:
    """The acts of a joint credit ("Jimmy Gilmer & The Fireballs" -> both), or ``()``."""

    parts = tuple(part.strip() for part in _JOINT_CREDIT.split(value or "") if part.strip())
    return parts if len(parts) >= 2 else ()


def classify_split(field: str, file_value: str | None, plex_value: str | None) -> str | None:
    """How one field's file value differs from Plex's: ``spelling``, ``name_form``,
    ``credit_differs`` or None (see the module). None for equal or empty values."""

    file_text = " ".join((file_value or "").split())
    plex_text = " ".join((plex_value or "").split())
    if not file_text or not plex_text or file_text == plex_text:
        return None
    if same_spelling(file_text, plex_text):
        return "spelling"
    if field not in _ARTIST_FIELDS:
        return None
    shorter, longer = sorted((file_text, plex_text), key=lambda text: len(_words(text)))
    acts = joint_credit_acts(longer)
    if acts:
        if any(same_spelling(act, shorter) for act in acts):
            return "credit_differs"
        return None
    if joint_credit_acts(shorter):
        return None
    if is_billing_form(shorter, longer):
        return "name_form"
    return None


def is_billing_form(short: str | None, long: str | None, *, credited_as: bool = False) -> bool:
    """Whether ``short`` bills the act of ``long`` by a shorter name (0.7.95, ruling cg).

    Surname billing always: ``short``'s words are ``long``'s last words, one or two words fewer,
    one of them at least four letters ("Nilsson" / "Harry Nilsson"; 0.7.93's ``name_form``).
    First-name billing ("Janet" / "Janet Jackson") only with ``credited_as``: evidence that a
    release credits that act under ``short`` (a MusicBrainz artist credit, a provider alias of
    the same artist), since a leading part alone also names other acts ("Jimi Hendrix" / "The
    Jimi Hendrix Experience"). Neither may be a joint credit.
    """

    short_text = " ".join((short or "").split())
    long_text = " ".join((long or "").split())
    if not short_text or not long_text or short_text == long_text or joint_credit_acts(short_text):
        return False
    if joint_credit_acts(long_text):
        return False
    short_words, long_words = _words(short_text), _words(long_text)
    if (
        not short_words
        or not len(short_words) < len(long_words) <= len(short_words) + 2
        or max(len(word) for word in short_words) < 4
    ):
        return False
    if long_words[-len(short_words) :] == short_words:
        return True
    return credited_as and long_words[: len(short_words)] == short_words


# 0.7.96 part A: the second act of a band billing ("Smokey
# Robinson & The Miracles", "Lisa Loeb & Nine Stories", "Diana Ross & The Supremes"): a group
# ("The ..."), an accompaniment ("His Orchestra") or a band noun.
_BAND_NOUNS: Final = frozenset(
    {
        "band", "orchestra", "stories", "group", "gang", "crew", "boys", "girls", "brothers",
        "sisters", "family", "singers", "players", "experience", "trio", "quartet", "quintet",
        "combo", "ensemble", "allstars", "all-stars", "posse", "revue", "waves", "news",
        "heartbreakers", "wailers", "attractions", "crickets", "comets", "pips", "vandellas",
    }
)  # fmt: skip
_INITIALISM_SKIP: Final = frozenset({"the", "and", "of", "a", "an"})


def _is_group(name: str) -> bool:
    words = [word for word in re.split(r"[^\w-]+", name.casefold()) if word]
    return bool(words) and (words[0] in {"the", "his", "her", "their"} or words[-1] in _BAND_NOUNS)


def _band_billing(longer: str, shorter: str) -> bool:
    """``longer`` is a band billing of ``shorter``'s act: exactly two acts, one of them
    ``shorter``, and a leader with a group, an accompaniment or a band (either of the two is
    the group: "Lisa Loeb & Nine Stories" for Lisa Loeb, "Smokey Robinson & The Miracles" for
    The Miracles)."""

    acts = joint_credit_acts(longer)
    if len(acts) != 2:
        return False
    return any(same_spelling(act, shorter) for act in acts) and any(_is_group(act) for act in acts)


def _initialism(short: str, long: str) -> bool:
    """``short`` is the initials of ``long``'s words ("EBN" / "Emergency Broadcast Network")."""

    letters = "".join(character for character in short if character.isalnum())
    if len(letters) < 3 or not letters.isupper() or not letters.isalpha():
        return False
    initials = "".join(
        word[0] for word in _words(long) if word not in _INITIALISM_SKIP and word[:1].isalpha()
    )
    return len(initials) >= 3 and initials.casefold() == letters.casefold()


def is_act_billing(file_value: str | None, plex_value: str | None) -> bool:
    """Whether two artist names are billing forms of one act (0.7.96, rule cg in the Plex
    check and the spelling audit): a surname billing in either direction
    ("Nilsson" / "Harry Nilsson"), a band billing ("Smokey Robinson & The Miracles" / "The
    Miracles", "Lisa Loeb & Nine Stories" / "Lisa Loeb") or an initialism ("EBN" / "Emergency
    Broadcast Network"). A duet ("Queen & David Bowie" / "Queen") is no billing form."""

    left = " ".join((file_value or "").split())
    right = " ".join((plex_value or "").split())
    if not left or not right or left == right:
        return False
    if is_billing_form(left, right) or is_billing_form(right, left):
        return True
    if _band_billing(left, right) or _band_billing(right, left):
        return True
    return _initialism(left, right) or _initialism(right, left)


__all__ = [
    "DIFFERENCE_KINDS",
    "REWRITABLE_KINDS",
    "SPLIT_FIELDS",
    "SPLIT_KINDS",
    "classify_split",
    "is_act_billing",
    "is_billing_form",
    "joint_credit_acts",
    "same_spelling",
    "spelling_differences",
    "spelling_key",
]
