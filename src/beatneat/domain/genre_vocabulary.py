"""The genre vocabulary (0.8.21; the rules with codes (do) to (dr)).

* (do) Junk genres: the defaults of ``junk_genres`` (``genre_policy.DEFAULT_JUNK_GENRES``) and, with
  its "(garbled text)" entry, any value with mojibake characters (``looks_garbled``).
* (dp) Multiple genres are a choice (``genre_values``: ``multiple``, the default, or
  ``single``): a list value ("Pop Rock; Rock Music", "Blues Rock/Hard Rock") is canonicalised
  part by part; under ``single`` its most applicable part is kept.
* (dq) Descriptor genres (``genre_descriptor_values``: Live Performance, Ballad, Vocal,
  International, Oldies) keep the descriptor and add the real style (``genre_descriptors`` =
  ``add_style``) or are replaced by the style (``replace``; also under ``single``). Content
  labels (``genre_content_labels``: Sound Effects, Audio Test, ...) are never changed.
* (dr) Merges (``genre_merges``): one "From=To" per line, matched case-insensitively;
  "General *=*" and "* Music=*" are the two pattern forms (a line that maps a value to itself is
  an exception to them). Holiday stays Holiday; a Holiday track whose holiday is clear from its
  album or title gets that holiday's genre too, and "Christmas: <style>" is Christmas plus the
  style.

Pure: the plan (``application/genre_repair``) supplies the library and the evidence.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

from beatneat.domain.genre_text import compact_genre, genre_key

type GenreValues = Literal["multiple", "single"]
type GenreDescriptors = Literal["add_style", "replace"]
DEFAULT_DESCRIPTORS: Final[tuple[str, ...]] = (
    "Live Performance",
    "Ballad",
    "Vocal",
    "International",
    "Oldies",
)
DEFAULT_CONTENT_LABELS: Final[tuple[str, ...]] = (
    "Sound Effects",
    "Audio Test",
    "Radio Promos",
    "Science Fiction",
    "Religious/Nature",
    "Anime",
)
DEFAULT_MERGES: Final[tuple[str, ...]] = (
    # "General X" -> X and "X Music" -> X, with four exceptions.
    "General *=*",
    "* Music=*",
    "Contemporary Christian Music=Contemporary Christian Music",
    "Music Of Sweden=Music Of Sweden",
    "Music Of Latin America=Music Of Latin America",
    "World Music=World Music",
    "Rock/Pop=Pop Rock",
    "Pop/Rock=Pop Rock",
    "rock_pop=Pop Rock",
    "Pop-Rock=Pop Rock",
    "R&B/Soul=R&B",
    "RnB=R&B",
    "Rhythm And Blues=R&B",
    "Rhythm & Blues=R&B",
    "Hip Hop/Rap=Hip-Hop/Rap",
    "Hip-Hop/Rap=Hip-Hop/Rap",
    "Rap/Hip Hop=Hip-Hop/Rap",
    "Rap & Hip Hop=Hip-Hop/Rap",
    "Hip Hop=Hip-Hop/Rap",
    "Hip-Hop=Hip-Hop/Rap",
    "Rap=Hip-Hop/Rap",
    "rap_r_b=Hip-Hop/Rap",
    "Sound Track=Soundtrack",
    "Film Soundtrack=Soundtrack",
    "Film Score=Soundtrack",
    "Stage & Screen=Soundtrack",
    "Stage And Screen=Soundtrack",
    "Electronica=Electronic",
    "Electronica/Dance=Electronic",
    "Electronica & Dance=Electronic",
    "Dance/Disco=Dance",
    "Rock And Roll=Rock & Roll",
    "Rock N Roll=Rock & Roll",
    "Hard=Hard Rock",
    "Punk Rock=Punk",
    "Alternative & Punk=Alternative",
    "Alternate Rock=Alternative Rock",
    "Folk Comedy=Comedy",
    "Rock Comedy=Comedy",
    "Soundtrack/Comedy=Comedy",
    "Comedy Performance=Comedy",
    "Comedy Rock=Comedy",
    "Singer-Songwriter=Singer/Songwriter",
)
MAX_MERGES: Final = 500
MAX_LABELS: Final = 50
_MERGE_HOPS: Final = 4
# The holiday genres a "Holiday" track can resolve to, by the words of its album or title.
HOLIDAY_GENRE: Final = "Holiday"
_HOLIDAYS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        "Christmas",
        re.compile(
            r"\b(christmas|x-?mas|noel|nowell|santa|sleigh|jingle|rudolph|reindeer|yule|"
            r"silent night|holy night|winter wonderland|mistletoe|nativity|advent|carol(?:s|ing)?|"
            r"bethlehem|frosty|navidad|weihnacht\w*)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Halloween",
        re.compile(
            r"\b(halloween|monster(?:s)?|spooky|haunted|ghost(?:s|ly)?|witch(?:es)?|zombie(?:s)?|"
            r"vampire(?:s)?|werewolf|graveyard|ghoul(?:s)?|pumpkin|monster mash|trick or treat)\b",
            re.IGNORECASE,
        ),
    ),
)
_CHRISTMAS_STYLE: Final = re.compile(r"^\s*christmas\s*:\s*(.+?)\s*$", re.IGNORECASE)
# Mojibake: characters a wrong code page leaves in text (cp1252 / Shift-JIS read as Latin-1),
# the replacement character, control characters and private-use code points.
_GARBLED_CHARACTERS: Final = frozenset(
    chr(code)
    for code in (
        0x0192,
        0x201E,
        0x2020,
        0x2021,
        0x02C6,
        0x2030,
        0x0160,
        0x2039,
        0x0152,
        0x017D,
        0x02DC,
        0x2122,
        0x0161,
        0x203A,
        0x0153,
        0x017E,
        0x0178,
        0xFFFD,
    )
)
_UTF8_AS_LATIN1: Final = re.compile(
    "[" + chr(0xC3) + chr(0xC2) + "][" + chr(0x80) + "-" + chr(0xBF) + "]"
)


def looks_garbled(value: str) -> bool:
    """Whether a genre value is mojibake (a Shift-JIS name read as cp1252) rather than a name."""

    for character in value:
        code = ord(character)
        if character in _GARBLED_CHARACTERS:
            return True
        if code < 0x20 or 0x7F <= code < 0xA0 or 0xE000 <= code <= 0xF8FF:
            return True
    return bool(_UTF8_AS_LATIN1.search(value))


@dataclass(frozen=True, slots=True)
class MergeRule:
    """One ``genre_merges`` line."""

    source: str
    target: str

    @property
    def text(self) -> str:
        return f"{self.source}={self.target}"

    @property
    def prefix(self) -> str | None:
        """The prefix of a "General *=*" pattern."""

        return self.source[:-1] if self.source.endswith("*") and self.target == "*" else None

    @property
    def suffix(self) -> str | None:
        """The suffix of a "* Music=*" pattern."""

        return self.source[1:] if self.source.startswith("*") and self.target == "*" else None


def parse_merge_line(line: str) -> MergeRule:
    """``"Rock/Pop=Pop Rock"`` -> a rule; refuses anything else."""

    source, separator, target = line.partition("=")
    source = compact_genre(source) or ""
    target = compact_genre(target) or ""
    if not separator or not source or not target:
        raise ValueError("A genre merge is 'From=To', for example 'Rock/Pop=Pop Rock'.")
    if len(source) > 100 or len(target) > 100:
        raise ValueError("A genre merge's names are at most 100 characters.")
    stars = source.count("*") + target.count("*")
    if stars:
        pattern = (source.endswith("*") or source.startswith("*")) and source.count("*") == 1
        if not pattern or target != "*":
            raise ValueError(
                "A merge pattern is 'General *=*' (a prefix) or '* Music=*' (a suffix): one '*' "
                "at the start or end of From, and To is '*'."
            )
    return MergeRule(source, target)


@dataclass(frozen=True, slots=True)
class GenreMerges:
    """The merge map: exact rules first, then the prefix and suffix patterns."""

    exact: Mapping[str, str] = field(default_factory=dict)
    prefixes: tuple[str, ...] = ()
    suffixes: tuple[str, ...] = ()

    @classmethod
    def parse(cls, lines: Iterable[str]) -> GenreMerges:
        exact: dict[str, str] = {}
        prefixes: list[str] = []
        suffixes: list[str] = []
        for line in lines:
            if not line.strip():
                continue
            rule = parse_merge_line(line)
            if rule.prefix is not None:
                # "General *": the prefix keeps its space ("general " never matches
                # "generalized").
                prefixes.append(genre_key(rule.prefix) + (" " if rule.prefix.endswith(" ") else ""))
            elif rule.suffix is not None:
                suffixes.append(
                    (" " if rule.suffix.startswith(" ") else "") + genre_key(rule.suffix)
                )
            else:
                exact[genre_key(rule.source)] = rule.target
        return cls(exact=exact, prefixes=tuple(prefixes), suffixes=tuple(suffixes))

    def wholes(self) -> frozenset[str]:
        """Every name a rule names (its "/" is part of the name, never a list separator)."""

        return frozenset(self.exact) | frozenset(genre_key(value) for value in self.exact.values())

    def _once(self, value: str) -> str | None:
        key = genre_key(value)
        if key in self.exact:
            return self.exact[key]
        if "/" in key or ";" in key:
            return None  # a pattern never applies to a list value as a whole
        for prefix in self.prefixes:
            if key.startswith(prefix) and len(key) > len(prefix):
                rest = compact_genre(value[len(prefix) :])
                if rest:
                    return rest
        for suffix in self.suffixes:
            if key.endswith(suffix) and len(key) > len(suffix):
                rest = compact_genre(value[: len(value) - len(suffix)])
                if rest:
                    return rest
        return None

    def merged(self, value: str) -> str | None:
        """The merge target of ``value`` (``None``: no rule changes it)."""

        current = compact_genre(value)
        if current is None:
            return None
        changed = False
        for _hop in range(_MERGE_HOPS):
            target = self._once(current)
            if target is None:
                break
            if genre_key(target) == genre_key(current):
                # An exception ("World Music=World Music") or a respelling ends the chain.
                if target != current:
                    current, changed = target, True
                break
            current, changed = target, True
        return current if changed else None


def christmas_style(value: str) -> str | None:
    """The style of a "Christmas: Pop" value ("Pop")."""

    match = _CHRISTMAS_STYLE.match(value)
    return None if match is None else compact_genre(match.group(1))


def holiday_of(*texts: str | None) -> tuple[str, str] | None:
    """(the holiday genre, the word that names it) when an album or title names one holiday."""

    found: dict[str, str] = {}
    for text_value in texts:
        if not text_value:
            continue
        for genre, pattern in _HOLIDAYS:
            match = pattern.search(text_value)
            if match is not None:
                found.setdefault(genre, match.group(0))
    if len(found) != 1:
        return None  # none, or both (ambiguous)
    genre, word = next(iter(found.items()))
    return genre, word


def label_keys(values: Iterable[str]) -> frozenset[str]:
    return frozenset(genre_key(value) for value in values if compact_genre(value))


def validate_labels(values: Iterable[str]) -> list[str]:
    """A descriptor or content-label list: distinct names of 1-100 characters."""

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in values:
        name = compact_genre(item)
        if name is None:
            continue
        if len(name) > 100:
            raise ValueError("A genre name is at most 100 characters.")
        key = genre_key(name)
        if key not in seen:
            seen.add(key)
            cleaned.append(name)
    return cleaned


def validate_merges(values: Iterable[str]) -> list[str]:
    """``genre_merges``: each line parsed, distinct sources (case ignored)."""

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in values:
        if not item.strip():
            continue
        rule = parse_merge_line(item)
        key = genre_key(rule.source)
        if key in seen:
            raise ValueError(f"Genre merges names {rule.source!r} twice.")
        seen.add(key)
        cleaned.append(rule.text)
    return cleaned


__all__ = [
    "DEFAULT_CONTENT_LABELS",
    "DEFAULT_DESCRIPTORS",
    "DEFAULT_MERGES",
    "HOLIDAY_GENRE",
    "MAX_LABELS",
    "MAX_MERGES",
    "GenreDescriptors",
    "GenreMerges",
    "GenreValues",
    "MergeRule",
    "christmas_style",
    "holiday_of",
    "label_keys",
    "looks_garbled",
    "parse_merge_line",
    "validate_labels",
    "validate_merges",
]
