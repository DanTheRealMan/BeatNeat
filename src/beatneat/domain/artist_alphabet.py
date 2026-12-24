"""Artist names in your own alphabet (0.9.8): pure rules.

A person who reads only Latin letters can have "Тихий Лис" written as "Tikhiy Lis" and
"ひかり森" as "Hikari Mori". The name always comes from MusicBrainz: the artist's *primary*
alias for a language the person chose (``artist_names_alphabet_languages``), never a transliteration
BeatNeat computes, a sort name turned around or a guess. Without such an alias the original
name stays.

These rules are pure:

- which alphabet (script) each letter of a name is written in (:func:`scripts_of`), and whether
  a name is written only in alphabets the person reads (:func:`is_readable`); digits,
  punctuation, spaces and marks belong to no alphabet, so "2814" never changes;
- which alias of one MusicBrainz artist is the name in the person's alphabet
  (:func:`choose_alias`): primary, not ended, not a search hint, its locale the chosen language
  (an exact locale such as ``en_GB`` before the language part ``en``), and readable;
- which library names become which name (:func:`build_pairs`): a name maps only when exactly one
  looked-up artist carries it, and :func:`guard_pairs` keeps only the pairs the library's own
  evidence allows (no other artist behind either name);
- where the alphabet stands against Plex's spelling (:data:`ALPHABET_BEFORE_PLEX`, the one place
  that order lives).

The reads, the lookups and the writes live in ``application/artist_alphabet``,
``automation/artist_alphabet_operations`` and ``automation/artist_name_operations``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Container, Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Final, NamedTuple

from beatneat.domain.artist_names import artist_spelling_key, clean_spelling

# The order against Plex's spelling (the owner decided on 23 Dec 2026: your alphabet first while
# the setting is on): True puts a name in your alphabet after your own choices and preferred
# spellings but before Plex's spelling; False ("Plex first") keeps the spelling of an artist
# Plex's agent matched, and the alphabet applies only to artists Plex has no spelling for. Every
# rule reads :func:`alphabet_before_plex`.
ALPHABET_BEFORE_PLEX: bool = True


def alphabet_before_plex() -> bool:
    """Whether a name in your alphabet wins over Plex's spelling of the artist."""

    return ALPHABET_BEFORE_PLEX


# The alphabets a person can choose, by key, with their plain names.
SCRIPT_NAMES: Final[Mapping[str, str]] = {
    "latin": "Latin",
    "cyrillic": "Cyrillic",
    "greek": "Greek",
    "arabic": "Arabic",
    "hebrew": "Hebrew",
    "han": "Chinese characters",
    "kana": "Japanese kana",
    "hangul": "Korean",
    "thai": "Thai",
    "devanagari": "Devanagari",
    "armenian": "Armenian",
    "georgian": "Georgian",
}
OTHER_SCRIPT: Final = "other"
DEFAULT_SCRIPTS: Final = "Latin"
DEFAULT_LANGUAGES: Final = "en"
MAX_LANGUAGES: Final = 8
# Unicode character-name prefixes, longest first where one is a prefix of another.
_PREFIXES: Final[tuple[tuple[str, str], ...]] = (
    ("FULLWIDTH LATIN", "latin"),
    ("LATIN", "latin"),
    ("CYRILLIC", "cyrillic"),
    ("GREEK", "greek"),
    ("COPTIC", "greek"),
    ("ARABIC", "arabic"),
    ("HEBREW", "hebrew"),
    ("CJK UNIFIED IDEOGRAPH", "han"),
    ("CJK COMPATIBILITY IDEOGRAPH", "han"),
    ("HIRAGANA", "kana"),
    ("KATAKANA", "kana"),
    ("HALFWIDTH KATAKANA", "kana"),
    ("HANGUL", "hangul"),
    ("HALFWIDTH HANGUL", "hangul"),
    ("THAI", "thai"),
    ("DEVANAGARI", "devanagari"),
    ("ARMENIAN", "armenian"),
    ("GEORGIAN", "georgian"),
)
# Letters that count: upper, lower, title and other letters. Modifier letters (the Japanese
# long-vowel mark, the modifier apostrophe) and marks belong to no alphabet.
_LETTER_CATEGORIES: Final = frozenset({"Lu", "Ll", "Lt", "Lo"})
_LOCALE: Final = re.compile(r"^[a-z]{2,3}(?:_[A-Za-z0-9]{2,8}){0,2}$")
_SEARCH_HINT: Final = "search hint"


@lru_cache(maxsize=65_536)
def _script_of_letter(character: str) -> str | None:
    if unicodedata.category(character) not in _LETTER_CATEGORIES:
        return None
    name = unicodedata.name(character, "")
    for prefix, script in _PREFIXES:
        if name.startswith(prefix):
            return script
    return OTHER_SCRIPT


@lru_cache(maxsize=32_768)
def scripts_of(name: str | None) -> frozenset[str]:
    """The alphabets the letters of ``name`` are written in (empty without letters)."""

    found: set[str] = set()
    for character in unicodedata.normalize("NFC", name or ""):
        script = _script_of_letter(character)
        if script is not None:
            found.add(script)
    return frozenset(found)


def is_readable(name: str | None, scripts: frozenset[str]) -> bool:
    """``name`` is written only in alphabets of ``scripts`` (a name without letters is)."""

    return scripts_of(name) <= scripts


def parse_scripts(text: str | None) -> frozenset[str]:
    """The alphabet keys of a setting such as "Latin, Cyrillic" (names or keys, any case).

    Raises ``ValueError`` for an unknown name or an empty choice."""

    by_name = {label.casefold(): key for key, label in SCRIPT_NAMES.items()}
    by_name.update({key: key for key in SCRIPT_NAMES})
    chosen: set[str] = set()
    for part in re.split(r"[,;]", text or ""):
        word = " ".join(part.split()).casefold()
        if not word:
            continue
        key = by_name.get(word)
        if key is None:
            raise ValueError(
                f"Unknown alphabet {part.strip()!r}. Choose from: "
                + ", ".join(SCRIPT_NAMES.values())
                + "."
            )
        chosen.add(key)
    if not chosen:
        raise ValueError("Choose at least one alphabet you read.")
    return frozenset(chosen)


def scripts_text(scripts: Iterable[str]) -> str:
    """The setting's text for alphabet keys, in the order of :data:`SCRIPT_NAMES`."""

    wanted = set(scripts)
    return ", ".join(label for key, label in SCRIPT_NAMES.items() if key in wanted)


def parse_languages(text: str | None) -> tuple[str, ...]:
    """MusicBrainz locales in order ("en", "en_GB", "ja"); a hyphen reads as "_".

    Raises ``ValueError`` for a value that is not a locale or for none at all."""

    found: list[str] = []
    for part in re.split(r"[,;\s]+", text or ""):
        word = part.strip().replace("-", "_")
        if not word:
            continue
        head, *subtags = word.split("_")
        # "en_gb" -> "en_GB", "zh_hans" -> "zh_Hans": MusicBrainz's own spelling.
        locale = "_".join(
            [
                head.lower(),
                *(
                    tag.upper() if len(tag) == 2 else tag.title() if len(tag) == 4 else tag
                    for tag in subtags
                ),
            ]
        )
        if not _LOCALE.fullmatch(locale):
            raise ValueError(
                f"{part.strip()!r} is not a language code. Use codes such as en, de or ja."
            )
        if locale not in found:
            found.append(locale)
    if not found:
        raise ValueError("Choose at least one language, such as en.")
    if len(found) > MAX_LANGUAGES:
        raise ValueError(f"Choose at most {MAX_LANGUAGES} languages.")
    return tuple(found)


@dataclass(frozen=True, slots=True)
class AliasEntry:
    """One MusicBrainz alias of an artist (``/ws/2/artist/<id>?inc=aliases``)."""

    name: str
    sort_name: str | None = None
    locale: str | None = None
    primary: bool = False
    alias_type: str | None = None
    ended: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "sort_name": self.sort_name,
            "locale": self.locale,
            "primary": self.primary,
            "type": self.alias_type,
            "ended": self.ended,
        }

    @classmethod
    def from_document(cls, value: object) -> AliasEntry | None:
        if not isinstance(value, Mapping):
            return None
        name = _text(value.get("name"))
        if name is None:
            return None
        return cls(
            name=name,
            sort_name=_text(value.get("sort_name")),
            locale=_text(value.get("locale")),
            primary=value.get("primary") is True,
            alias_type=_text(value.get("type")),
            ended=value.get("ended") is True,
        )


@dataclass(frozen=True, slots=True)
class ArtistAliases:
    """One MusicBrainz artist's own name and every alias, as looked up."""

    artist_id: str
    name: str | None
    sort_name: str | None = None
    aliases: tuple[AliasEntry, ...] = ()
    # The artist MusicBrainz merged this one into (its answer for this ID), or None.
    merged_into: str | None = None

    def names(self) -> tuple[str, ...]:
        """The artist's own name and every alias name, once each."""

        seen: list[str] = []
        for value in (self.name, *(alias.name for alias in self.aliases)):
            if value and value not in seen:
                seen.append(value)
        return tuple(seen)

    def document(self) -> dict[str, Any]:
        return {
            "artist_id": self.artist_id,
            "name": self.name,
            "sort_name": self.sort_name,
            "aliases": [alias.document() for alias in self.aliases],
            **({"merged_into": self.merged_into} if self.merged_into else {}),
        }

    @classmethod
    def from_document(cls, artist_id: str, value: object) -> ArtistAliases | None:
        if not isinstance(value, Mapping) or value.get("artist_id") != artist_id:
            return None
        raw = value.get("aliases")
        aliases = tuple(
            alias
            for item in (raw if isinstance(raw, list) else [])[:256]
            if (alias := AliasEntry.from_document(item)) is not None
        )
        merged = value.get("merged_into")
        return cls(
            artist_id=artist_id,
            name=_text(value.get("name")),
            sort_name=_text(value.get("sort_name")),
            aliases=aliases,
            merged_into=merged if isinstance(merged, str) and merged else None,
        )


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = clean_spelling(value)
    return text[:500] or None


def _locale_parts(value: str | None) -> tuple[str, str]:
    text = (value or "").strip().replace("-", "_")
    head, _sep, rest = text.partition("_")
    return head.lower(), rest.casefold()


def choose_alias(
    artist: ArtistAliases, languages: Iterable[str], scripts: frozenset[str]
) -> AliasEntry | None:
    """The artist's name in your alphabet: the primary alias of the first chosen language.

    For each language in order: an alias whose locale is exactly that language ("en_GB" for
    "en_GB", "en" for "en"), then one whose locale has the same language part ("en_US" for "en").
    Only primary aliases count; ended aliases, search hints and names outside ``scripts`` are
    skipped. ``None`` when MusicBrainz has no such alias (the original name then stays).
    """

    usable = [
        alias
        for alias in artist.aliases
        if alias.primary
        and not alias.ended
        and (alias.alias_type or "").casefold() != _SEARCH_HINT
        and alias.locale
        and clean_spelling(alias.name)
        and scripts_of(alias.name)
        and is_readable(alias.name, scripts)
    ]
    for language in languages:
        head, rest = _locale_parts(language)
        exact = [alias for alias in usable if _locale_parts(alias.locale) == (head, rest)]
        same_language = [
            alias
            for alias in usable
            if _locale_parts(alias.locale)[0] == head and alias not in exact
        ]
        for alias in (*exact, *same_language):
            return alias
    return None


class AlphabetPair(NamedTuple):
    """One name in another alphabet and the name it is written as."""

    original: str
    name: str
    artist_id: str
    locale: str | None


@dataclass(frozen=True, slots=True)
class AlphabetPairs:
    """Every library name written in your alphabet, and why the others stay."""

    pairs: tuple[AlphabetPair, ...] = ()
    # The looked-up artists MusicBrainz names in no chosen language.
    without_name: frozenset[str] = frozenset()
    # Names more than one looked-up artist carries: they stay as they are.
    ambiguous: frozenset[str] = frozenset()
    by_key: Mapping[str, AlphabetPair] = field(default_factory=dict)
    # The original names :func:`guard_pairs` keeps as they are, and why ("two_artists": research
    # ties the name to another artist too; "name_taken": the name in your alphabet belongs to
    # another artist, or to files nothing proves are this artist).
    refused: Mapping[str, str] = field(default_factory=dict)
    # The refused pairs themselves, by original key.
    blocked: Mapping[str, AlphabetPair] = field(default_factory=dict)

    def pair_for(self, value: str | None) -> AlphabetPair | None:
        """The pair whose original name ``value`` spells (``artist_spelling_key``)."""

        return self.by_key.get(artist_spelling_key(value)) if value else None


def build_pairs(
    names_by_artist: Mapping[str, Iterable[str]],
    artists: Mapping[str, ArtistAliases],
    *,
    languages: tuple[str, ...],
    scripts: frozenset[str],
) -> AlphabetPairs:
    """Which names become which name in your alphabet.

    ``names_by_artist`` maps a looked-up MusicBrainz artist ID to the names that are proven to
    be that artist (its own name and aliases at MusicBrainz, and library spellings research tied
    to it). A name already in your alphabet is never a pair. A name two artists carry is left
    out (``ambiguous``): BeatNeat cannot tell which artist a file means.
    """

    chosen: dict[str, AliasEntry] = {}
    without: set[str] = set()
    for artist_id, artist in artists.items():
        alias = choose_alias(artist, languages, scripts)
        if alias is None:
            without.add(artist_id)
        else:
            chosen[artist_id] = alias
    owners: dict[str, set[str]] = {}
    spelled: dict[tuple[str, str], str] = {}
    for artist_id, names in names_by_artist.items():
        for value in names:
            clean = clean_spelling(value)
            key = artist_spelling_key(clean)
            if not clean or not key or is_readable(clean, scripts):
                continue
            owners.setdefault(key, set()).add(artist_id)
            spelled.setdefault((key, artist_id), clean)
    pairs: list[AlphabetPair] = []
    by_key: dict[str, AlphabetPair] = {}
    ambiguous: set[str] = set()
    for key in sorted(owners):
        ids = owners[key]
        if len(ids) > 1:
            ambiguous.add(key)
            continue
        artist_id = next(iter(ids))
        alias = chosen.get(artist_id)
        if alias is None:
            continue
        pair = AlphabetPair(
            original=spelled[(key, artist_id)],
            name=clean_spelling(alias.name),
            artist_id=artist_id,
            locale=alias.locale,
        )
        pairs.append(pair)
        by_key[key] = pair
    return AlphabetPairs(
        pairs=tuple(pairs),
        without_name=frozenset(without),
        ambiguous=frozenset(ambiguous),
        by_key=by_key,
    )


@dataclass(frozen=True, slots=True)
class NameEvidence:
    """What the library proves about its names, by spelling key (``artist_spelling_key``).

    ``matched``: the MusicBrainz artists research gave the files of a spelling, when research
    names the act exactly so. ``proof``: every artist the files of a spelling are proven to be
    (each file's research under any name, and the files a confirmed conversion wrote); a key the
    library uses is always listed. ``unproven``: the keys with a file nothing proves.
    ``plex``: the agent guids of Plex's artists of a spelling. ``files`` (the Artist names model
    only): by key and proven artist ("" when unproven), how many files and the first paths."""

    matched: Mapping[str, frozenset[str]] = field(default_factory=dict)
    proof: Mapping[str, frozenset[str]] = field(default_factory=dict)
    unproven: frozenset[str] = frozenset()
    plex: Mapping[str, frozenset[str]] = field(default_factory=dict)
    files: Mapping[str, Mapping[str, tuple[int, tuple[str, ...]]]] = field(default_factory=dict)

    @property
    def present(self) -> Container[str]:
        return self.proof


def guard_pairs(pairs: AlphabetPairs, evidence: NameEvidence) -> AlphabetPairs:
    """The pairs the library's evidence allows; the others stay as they are (``refused``).

    A pair converts one MusicBrainz artist (its ID) only. It is refused when research ties its
    original name to another artist too (``two_artists``), or when its name in your alphabet is
    taken (``name_taken``): research proves a file of that name is another artist, another
    pair's artist also takes it, a file of that name is one nothing proves, or Plex's agent
    matched the two names to two different artists. Checked again on every read, so an artist
    proven for the name after a conversion stops it."""

    claims: dict[str, set[str]] = {}
    for pair in pairs.pairs:
        claims.setdefault(artist_spelling_key(pair.name), set()).add(pair.artist_id)
    kept: list[AlphabetPair] = []
    refused = dict(pairs.refused)
    blocked = dict(pairs.blocked)
    for pair in pairs.pairs:
        original, name = artist_spelling_key(pair.original), artist_spelling_key(pair.name)
        own = {pair.artist_id}
        if evidence.matched.get(original, frozenset()) - own:
            refused[original] = "two_artists"
            blocked[original] = pair
            continue
        named = evidence.matched.get(name, frozenset())
        proof = evidence.proof.get(name, frozenset())
        theirs = evidence.plex.get(name, frozenset())
        ours = evidence.plex.get(original, frozenset())
        if (
            len(claims[name]) > 1
            or named - own
            or proof - own
            or name in evidence.unproven
            or (name in evidence.present and pair.artist_id not in proof)
            or (theirs and ours and not theirs & ours)
        ):
            refused[original] = "name_taken"
            blocked[original] = pair
            continue
        kept.append(pair)
    return AlphabetPairs(
        pairs=tuple(kept),
        without_name=pairs.without_name,
        ambiguous=pairs.ambiguous,
        by_key={artist_spelling_key(pair.original): pair for pair in kept},
        refused=refused,
        blocked=blocked,
    )


def blocking_files(
    evidence: NameEvidence, pair: AlphabetPair, status: str
) -> tuple[int, tuple[str, ...]]:
    """The files that keep ``pair`` from converting (``status`` from :func:`guard_pairs`): how
    many, and the first paths. ``two_artists``: files of the original name another artist;
    ``name_taken``: files of the name in your alphabet that are another artist or unproven."""

    key = artist_spelling_key(pair.original if status == "two_artists" else pair.name)
    count = 0
    paths: list[str] = []
    for artist_id, (files, examples) in sorted(evidence.files.get(key, {}).items()):
        if artist_id == pair.artist_id or (status == "two_artists" and not artist_id):
            continue
        count += files
        paths.extend(examples[: max(0, 10 - len(paths))])
    return count, tuple(paths)


# -- the same artist under two names -------------------------------------------------------------

# 0.9.8: the spelling keys of names and their names in your alphabet, of the alias data last read
# while the setting is on (``application/artist_alphabet``): only pairs :func:`guard_pairs`
# allows, so no other artist uses either name. The comparisons that decide whether two credits
# name one act read it, so a song written "Tikhiy Lis" still names the act research calls
# "Тихий Лис". Empty while the setting is off. Replaced in one assignment, never edited.
_SAME_ARTIST: Mapping[str, frozenset[str]] = {}


def remember_same_artists(pairs: Iterable[AlphabetPair]) -> None:
    """Replace the known pairs of names that are one artist (``Тихий Лис`` and ``Tikhiy Lis``)."""

    known: dict[str, set[str]] = {}
    for pair in pairs:
        original, name = artist_spelling_key(pair.original), artist_spelling_key(pair.name)
        if not original or not name or original == name:
            continue
        known.setdefault(original, set()).add(name)
        known.setdefault(name, set()).add(original)
    global _SAME_ARTIST
    _SAME_ARTIST = {key: frozenset(values) for key, values in known.items()}


def forget_same_artists() -> None:
    global _SAME_ARTIST
    if _SAME_ARTIST:
        _SAME_ARTIST = {}


def same_artist_in_another_alphabet(left: str | None, right: str | None) -> bool:
    """``left`` and ``right`` name one MusicBrainz artist in two alphabets ("Tikhiy Lis" and
    "Тихий Лис")."""

    known = _SAME_ARTIST
    if not known or not left or not right:
        return False
    return artist_spelling_key(right) in known.get(artist_spelling_key(left), frozenset())


def musicbrainz_artist_url(artist_id: str) -> str:
    """The artist's page at MusicBrainz, where anyone can add a missing alias."""

    return f"https://musicbrainz.org/artist/{artist_id}/aliases"


__all__ = [
    "ALPHABET_BEFORE_PLEX",
    "DEFAULT_LANGUAGES",
    "DEFAULT_SCRIPTS",
    "SCRIPT_NAMES",
    "AliasEntry",
    "AlphabetPair",
    "AlphabetPairs",
    "ArtistAliases",
    "NameEvidence",
    "alphabet_before_plex",
    "blocking_files",
    "build_pairs",
    "choose_alias",
    "forget_same_artists",
    "guard_pairs",
    "is_readable",
    "musicbrainz_artist_url",
    "parse_languages",
    "parse_scripts",
    "remember_same_artists",
    "same_artist_in_another_alphabet",
    "scripts_of",
    "scripts_text",
]
