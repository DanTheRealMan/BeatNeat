"""Artist-name authority rules: one exact spelling per artist identity (0.7.46).

The library spells one act several ways: "blink<U+2010>182", "Blink<U+2010>182", "blink-182"
and "blink 182"; "Eagles" and "The Eagles"; "B.J. Thomas" and "B<U+2024>J<U+2024> Thomas", a
filename-safe look-alike an older tagger copied into the tag. Plex compares album-artist strings
exactly, so each spelling becomes its own Plex artist. These rules are pure:

- which spellings are one act without research (:func:`artist_spelling_key`): look-alike
  stand-ins, case, typographic or ASCII dashes, apostrophes and quotes, a leading "The" or a
  trailing ", The", "&"/"+"/"and", and spaces, dots or hyphens (spaced or dotted initials);
  every letter (with its diacritics) and digit must still agree, so "Dan O'Day" is not "Alan
  O'Day" and "Beyoncé" is not "Beyonce" (diacritics are a review relation,
  :func:`loose_spelling_key`);
- the primary act of a featured or guest credit (:func:`split_featured_credit`: "X feat. Y",
  "X ft. Y", "X featuring Y", "X (feat. Y)", "X with Y") and of an accompaniment credit
  (:func:`split_accompaniment`: "X & His Orchestra", "X and Her Band");
- what kind of difference separates a spelling from the canonical one (:func:`variant_kinds`);
- the order every place that writes an artist's name begins with (:func:`chosen_spelling`): your
  own pick, the band's preferred spelling, the name in your alphabet;
- which exact spelling is canonical, from which source, and when a person must decide
  (:func:`choose_canonical`): a user override; else (``preference="plex"``, the default) the
  title of the Plex agent-matched artist with its look-alikes written as the real characters;
  else MusicBrainz's name; else the most common clean spelling. A spelling that carries a
  look-alike is never canonical.

The library reads, the Plex reads and the writes live in ``application/artist_names`` and
``automation/artist_name_operations``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Final, Literal, NamedTuple

VariantClass = Literal["auto", "featured", "review", "needs_decision", "keep_separate"]
# 0.9.8: "alphabet" is a name in your alphabet (``domain/artist_alphabet``); it is never recorded
# in the artist-name authority, so the setting alone decides it.
CanonicalSource = Literal["user_override", "alphabet", "plex", "musicbrainz", "majority"]
CanonicalPreference = Literal["plex", "musicbrainz"]
IdentityStatus = Literal["ok", "needs_decision", "keep_separate"]
ArtistField = Literal["artist", "album_artist"]
# 0.9.10: which step of :func:`chosen_spelling` gave the name.
SpellingStep = Literal["own_pick", "preferred", "alphabet"]
# The spelling a person picked in Artist names for an identity key, or None.
OwnPicks = Callable[[str], str | None]

VARIANT_CLASSES: Final[tuple[VariantClass, ...]] = (
    "auto",
    "featured",
    "review",
    "needs_decision",
    "keep_separate",
)
CANONICAL_SOURCES: Final[tuple[CanonicalSource, ...]] = (
    "user_override",
    "alphabet",
    "plex",
    "musicbrainz",
    "majority",
)
# Guid prefixes of an online music-agent match (as ``domain/plex_album_duplicates``).
ONLINE_AGENT_GUID_PREFIXES: Final = (
    "plex://",
    "mbid://",
    "com.plexapp.agents.lastfm://",
    "com.plexapp.agents.plexmusic://",
)
MAX_NAME_LENGTH: Final = 500

# Filename-safe look-alikes an older tagger wrote for characters Windows filenames forbid (the
# 0.7.20 set of ``application/metadata_comparison`` plus the fullwidth colon). Plex shows them
# literally and treats "AC<U+2044>DC" and "AC/DC" as two artists.
_LOOKALIKES: Final = str.maketrans(
    {
        "\N{ONE DOT LEADER}": ".",
        "\N{RATIO}": ":",
        "\N{FRACTION SLASH}": "/",
        "\N{DIVISION SLASH}": "/",
        "\N{ASTERISK OPERATOR}": "*",
        "\N{REVERSE SOLIDUS OPERATOR}": "\\",
    }
)
# U+01C0 is a letter ("<U+01C0>Xam"); it stands for "|" only where no letter touches it.
_LOOKALIKE_PIPE: Final = re.compile(r"(?<![^\W\d_])\u01c0(?![^\W\d_])")
# The fullwidth question mark and colon are the right marks in Chinese, Japanese or Korean text.
_CJK_TEXT: Final = re.compile(
    r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff66-\uff9f]"
)
_FULLWIDTH_LOOKALIKES: Final = (("\N{FULLWIDTH QUESTION MARK}", "?"), ("\N{FULLWIDTH COLON}", ":"))

_DASHES: Final = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u2043\ufe58\ufe63\uff0d"
_SINGLE_QUOTES: Final = "\u2018\u2019\u201a\u201b\u2032\u02bc\uff07`\u00b4"
_DOUBLE_QUOTES: Final = "\u201c\u201d\u201e\u201f\u2033\uff02"
_SPACES: Final = "\u00a0\u2007\u202f"
_TYPOGRAPHY: Final = str.maketrans(
    {character: "-" for character in _DASHES}
    | {character: "'" for character in _SINGLE_QUOTES}
    | {character: '"' for character in _DOUBLE_QUOTES}
    | {character: " " for character in _SPACES}
)
# Letters an ASCII fold writes as other letters (Unicode does not decompose them).
_ASCII_FOLDED: Final = str.maketrans(
    {
        "\u00f8": "o",
        "\u0142": "l",
        "\u0111": "d",
        "\u0127": "h",
        "\u0167": "t",
        "\u0131": "i",
        "\u00f0": "d",
        "\u00fe": "th",
        "\u00e6": "ae",
        "\u0153": "oe",
    }
)

# "X feat. Y", "X ft Y", "X featuring Y" (a look-alike dot already repaired).
_FEATURE: Final = re.compile(r"\s+(?:feat(?:uring)?|ft)\b\.?\s+", re.IGNORECASE)
# "X (feat. Y)", "X [ft. Y]", "X (with Y)" at the end of the credit.
_BRACKETED_FEATURE: Final = re.compile(
    r"\s*[\(\[]\s*(?:feat(?:uring)?|ft|with)\b\.?\s+([^\(\)\[\]]+?)\s*[\)\]]\s*\Z",
    re.IGNORECASE,
)
# "X with Y", "X duet with Y": a guest joined without a featured-artist phrase.
_GUEST: Final = re.compile(r"\s+(?:duet\s+)?with\s+", re.IGNORECASE)
# "X & His Orchestra", "X and Her Band", "X & Their Boys".
_ACCOMPANIMENT: Final = re.compile(
    r"\A(?P<act>.+?)\s+(?:&|and)\s+(?P<band>(?:his|her|their)\s+.+)\Z", re.IGNORECASE
)
_ARTICLE_SUFFIX: Final = ", the"
_ARTICLE_PREFIX: Final = "the "
_CONJUNCTION: Final = re.compile(r"\s*[&+]\s*")


# 0.8.65: remembered by value (the Review queue asks for the same credits on every row).
@lru_cache(maxsize=32_768)
def repair_lookalikes(value: str) -> str:
    """``value`` with each filename-safe look-alike written as the real character."""

    repaired = _LOOKALIKE_PIPE.sub("|", value.translate(_LOOKALIKES))
    if not _CJK_TEXT.search(repaired):
        for lookalike, real in _FULLWIDTH_LOOKALIKES:
            repaired = repaired.replace(lookalike, real)
    return repaired


def has_lookalikes(value: str | None) -> bool:
    """Whether ``value`` carries a look-alike stand-in (it is then never canonical)."""

    return bool(value) and repair_lookalikes(str(value)) != value


def unify_typography(value: str) -> str:
    """Typographic dashes, apostrophes, quotes and no-break spaces as their ASCII forms."""

    return value.translate(_TYPOGRAPHY)


@lru_cache(maxsize=32_768)
def clean_spelling(value: str | None) -> str:
    """The exact spelling, trimmed to single spaces (nothing else changes)."""

    return " ".join(unicodedata.normalize("NFC", value or "").split())


def _folded(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", repair_lookalikes(clean_spelling(value)))
    return " ".join(unify_typography(text).casefold().split())


def folded_spelling(value: str | None) -> str:
    """The spelling as a look-alike-aware comparison sees it (0.7.68): look-alikes repaired,
    NFKC, typographic dashes, quotes and spaces unified, case folded, single spaces. "The",
    "&" and punctuation still count ("The 5th Dimension" is not "5th Dimension"), unlike
    :func:`artist_spelling_key`."""

    return _folded(value)


def _without_article(text: str) -> str:
    if text.endswith(_ARTICLE_SUFFIX) and len(text) > len(_ARTICLE_SUFFIX):
        text = text[: -len(_ARTICLE_SUFFIX)].strip()
    if text.startswith(_ARTICLE_PREFIX) and len(text) > len(_ARTICLE_PREFIX):
        text = text[len(_ARTICLE_PREFIX) :].strip()
    return text


def _with_conjunction(text: str) -> str:
    return " ".join(_CONJUNCTION.sub(" and ", text).split())


def _alphanumeric(text: str) -> str:
    # 0.8.12: ``filter`` keeps the same characters, without a Python step per character.
    return "".join(filter(str.isalnum, text))


@lru_cache(maxsize=16_384)
def artist_spelling_key(value: str | None) -> str:
    """The auto-safe identity of one artist spelling.

    "blink<U+2010>182", "Blink-182" and "blink 182" are ``blink182``; "The Eagles" and "Eagles, The"
    are ``eagles``; "B.J. Thomas", "B J Thomas" and "B<U+2024>J<U+2024> Thomas" are
    ``bjthomas``; "Booker T. & the M.G.'s" and "Booker T and The MG's" agree. Diacritics are
    kept ("Beyoncé" is not "Beyonce"). A name of punctuation only keeps its folded text.
    """

    text = _folded(value)
    if not text:
        return ""
    key = _alphanumeric(_with_conjunction(_without_article(text)))
    return key or text


def loose_spelling_key(value: str | None) -> str:
    """:func:`artist_spelling_key` without diacritics ("Beyoncé" = "Beyonce"); review only."""

    key = artist_spelling_key(value)
    decomposed = unicodedata.normalize("NFKD", key)
    return "".join(part for part in decomposed if not unicodedata.combining(part)).translate(
        _ASCII_FOLDED
    )


def is_multi_valued(value: str | None) -> bool:
    """A tag joined from several values ("A; B"): one act per value, not unified here."""

    return ";" in (value or "")


@dataclass(frozen=True, slots=True)
class FeaturedCredit:
    """The primary act and the guest of a featured or "with" credit."""

    primary: str
    guest: str
    form: Literal["featuring", "bracketed", "with"]


def split_featured_credit(value: str | None) -> FeaturedCredit | None:
    """ "Missy Elliott feat. Da Brat" -> ("Missy Elliott", "Da Brat"); ``None`` without a guest.

    "X ft. Y", "X featuring Y", "X (feat. Y)", "X [ft. Y]", "X (with Y)", "X with Y" and "X duet
    with Y" give their primary act X. A joint credit ("Hall & Oates", "Betty Everett & Jerry
    Butler") names one act and is not split.
    """

    text = clean_spelling(repair_lookalikes(clean_spelling(value)))
    if not text:
        return None
    bracketed = _BRACKETED_FEATURE.search(text)
    if bracketed is not None and text[: bracketed.start()].strip():
        return FeaturedCredit(
            primary=text[: bracketed.start()].strip(),
            guest=bracketed.group(1).strip(),
            form="bracketed",
        )
    parts = _FEATURE.split(text, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        primary = _GUEST.split(parts[0], maxsplit=1)[0].strip() or parts[0].strip()
        return FeaturedCredit(primary=primary, guest=parts[1].strip(), form="featuring")
    parts = _GUEST.split(text, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return FeaturedCredit(primary=parts[0].strip(), guest=parts[1].strip(), form="with")
    return None


def split_accompaniment(value: str | None) -> tuple[str, str] | None:
    """ "Benny Goodman and His Orchestra" -> ("Benny Goodman", "His Orchestra"); else ``None``.

    An accompaniment credit is often its own act ("Bob Wills & His Texas Playboys"); it is only
    ever related to the leader for review, never folded into it automatically.
    """

    text = clean_spelling(value)
    match = _ACCOMPANIMENT.match(text)
    if match is None or not match.group("act").strip():
        return None
    return match.group("act").strip(), match.group("band").strip()


# The steps that fold one spelling into another, in order; :func:`variant_kinds` names the steps
# a variant needs.
_FOLD_STEPS: Final = (
    ("lookalike", lambda text: repair_lookalikes(text)),
    ("typography", lambda text: unify_typography(unicodedata.normalize("NFKC", text))),
    ("case", lambda text: text.casefold()),
    ("article", _without_article),
    ("conjunction", _with_conjunction),
    ("punctuation", _alphanumeric),
)


def _edit_distance(left: str, right: str) -> int:
    """Levenshtein distance of two short strings (artist names are at most 500 characters)."""

    if left == right:
        return 0
    previous = list(range(len(right) + 1))
    for row, character in enumerate(left, start=1):
        current = [row]
        for column, other in enumerate(right, start=1):
            current.append(
                min(
                    previous[column] + 1,
                    current[column - 1] + 1,
                    previous[column - 1] + (character != other),
                )
            )
        previous = current
    return previous[-1]


def variant_kinds(value: str, canonical: str) -> tuple[str, ...]:
    """The fold steps that bring ``value`` closer to the canonical spelling, in order.

    "B<U+2024>J<U+2024> Thomas" -> ("lookalike",); "Bachman-Turner Overdrive" for the en-dash
    spelling -> ("typography",); "The Eagles" for "Eagles" -> ("article",); "blink 182" for
    "Blink<U+2010>182" -> ("case", "punctuation"). ``()`` when the spellings are equal. Raises
    ``ValueError`` when the two are not one auto-safe identity (:func:`artist_spelling_key`).
    """

    left, right = clean_spelling(value), clean_spelling(canonical)
    if left == right:
        return ()
    if artist_spelling_key(left) != artist_spelling_key(right):
        raise ValueError("The spellings are not one auto-safe artist identity.")
    kinds: list[str] = []
    for name, step in _FOLD_STEPS:
        if left == right:
            break
        next_left = " ".join(step(left).split())
        next_right = " ".join(step(right).split())
        if _edit_distance(next_left, next_right) < _edit_distance(left, right):
            kinds.append(name)
        left, right = next_left, next_right
    return tuple(kinds) or ("punctuation",)


@dataclass(frozen=True, slots=True)
class PreferredSpellings:
    """The band's preferred spellings of its name (0.7.90, ruling af,
    ``artist_name_preferred_spellings``): "98°", not "98 Degrees".

    ``by_key`` maps the identity key (:func:`artist_spelling_key`) of every listed variant and of
    the preferred spelling itself to the preferred spelling; ``remap`` maps a variant's key to the
    preferred spelling's key, so the artist-name authority treats them as one identity whose
    canonical spelling is the preferred one, ahead of Plex, MusicBrainz and the majority.
    """

    by_key: Mapping[str, str] = field(default_factory=dict)
    remap: Mapping[str, str] = field(default_factory=dict)
    # 0.9.8: the identity keys whose spelling is a name in your alphabet
    # (``artist_names_alphabet``), not one the band's list gives.
    alphabet: frozenset[str] = frozenset()
    # 0.9.8: the MusicBrainz artist of each of those keys.
    artist_ids: Mapping[str, str] = field(default_factory=dict)
    # 0.9.10: the identity keys the band's list names as one artist, by each of them; the
    # preferred spelling's comes first.
    one_artist: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @classmethod
    def of(cls, pairs: Iterable[tuple[str, str]]) -> PreferredSpellings:
        by_key: dict[str, str] = {}
        remap: dict[str, str] = {}
        for variant, preferred in pairs:
            clean = repair_lookalikes(clean_spelling(preferred))
            preferred_key = artist_spelling_key(clean)
            variant_key = artist_spelling_key(variant)
            if not clean or not preferred_key or not variant_key:
                continue
            by_key[preferred_key] = clean
            by_key[variant_key] = clean
            if variant_key != preferred_key:
                remap[variant_key] = preferred_key
        variants: dict[str, list[str]] = {}
        for variant_key, preferred_key in remap.items():
            variants.setdefault(preferred_key, []).append(variant_key)
        return cls(
            by_key=by_key,
            remap=remap,
            one_artist={
                key: (preferred_key, *sorted(variants[preferred_key]))
                for key in by_key
                if (preferred_key := remap.get(key, key)) in variants
            },
        )

    def key(self, value: str | None) -> str:
        """The identity key of ``value``, a listed variant's being the preferred spelling's."""

        key = artist_spelling_key(value)
        return self.remap.get(key, key)

    def spelling(self, value: str | None) -> str | None:
        """The preferred spelling of ``value``'s identity, or None when none is listed."""

        return self.by_key.get(artist_spelling_key(value)) if value else None

    def own_pick(self, key: str, picks: OwnPicks) -> str | None:
        """0.9.10: the spelling you picked for the artist ``key`` stands for: this identity's
        own, else the one you picked for another spelling the band's list names as the same
        artist ("Quiet Fox = Quiet Fox Collective": a pick of "Quiet Fox" decides both)."""

        for identity in (key, *self.one_artist.get(key, ())):
            name = picks(identity) if identity else None
            if name and artist_spelling_key(name) == identity:
                return name
        return None

    def with_picks(self, picks: OwnPicks) -> PreferredSpellings:
        """0.9.10: these spellings for the Artist names model, which keeps one identity per
        artist: a listed artist you picked a spelling for has that spelling's identity."""

        picked = {key: name for key in self.by_key if (name := self.own_pick(key, picks))}
        if not picked:
            return self
        remap = {key: target for key, target in self.remap.items() if key not in picked}
        for key, name in picked.items():
            if (target := artist_spelling_key(name)) != key:
                remap[key] = target
        return replace(self, by_key={**self.by_key, **picked}, remap=remap)

    def digest(self) -> list[list[str]]:
        return sorted(
            [
                key,
                value,
                *(["alphabet"] if key in self.alphabet else []),
                *([self.artist_ids[key]] if key in self.artist_ids else []),
            ]
            for key, value in self.by_key.items()
        )

    def from_alphabet(self, value: str | None) -> bool:
        """0.9.8: ``value``'s preferred spelling is a name in your alphabet."""

        return bool(value) and artist_spelling_key(value) in self.alphabet

    def with_alphabet(
        self,
        pairs: Iterable[tuple[str, str]],
        *,
        keep: Iterable[str] = (),
        overridden: Iterable[str] = (),
        ids: Mapping[str, str] | None = None,
    ) -> PreferredSpellings:
        """0.9.8: these preferred spellings and, below them, names in your alphabet.

        ``pairs`` are (original name, name in your alphabet). The band's own list wins: a pair
        whose original or name is already listed is left out. So is a pair whose original
        identity key is in ``keep`` (a spelling that stays first, such as Plex's under "Plex
        first"), or whose original or name has your own choice of spelling (``overridden``).
        ``ids`` gives each pair's MusicBrainz artist by its original name's key."""

        by_key = dict(self.by_key)
        remap = dict(self.remap)
        alphabet = set(self.alphabet)
        artist_ids = dict(self.artist_ids)
        kept = set(keep)
        chosen = set(overridden)
        for original, name in pairs:
            clean = repair_lookalikes(clean_spelling(name))
            original_key = artist_spelling_key(original)
            name_key = artist_spelling_key(clean)
            if (
                not clean
                or not original_key
                or not name_key
                or original_key == name_key
                or original_key in kept
                or original_key in chosen
                or name_key in chosen
                or original_key in self.by_key
                or original_key in self.remap
                or name_key in self.remap
                or (name_key in self.by_key and self.by_key[name_key] != clean)
            ):
                continue
            by_key.setdefault(name_key, clean)
            by_key[original_key] = clean
            remap[original_key] = name_key
            alphabet.add(original_key)
            if name_key not in self.by_key:
                alphabet.add(name_key)
            artist_id = (ids or {}).get(original_key)
            if artist_id:
                artist_ids[original_key] = artist_id
                if name_key not in self.by_key:
                    artist_ids.setdefault(name_key, artist_id)
        return replace(
            self,
            by_key=by_key,
            remap=remap,
            alphabet=frozenset(alphabet),
            artist_ids=artist_ids,
        )

    def only_artists(self, artist_ids: Container[str]) -> PreferredSpellings:
        """0.9.8: these spellings with only the names in your alphabet of these MusicBrainz
        artists (an approval's candidate artists): another artist's name is never converted."""

        drop = {key for key in self.alphabet if self.artist_ids.get(key) not in artist_ids}
        if not drop:
            return self
        return replace(
            self,
            by_key={key: value for key, value in self.by_key.items() if key not in drop},
            remap={key: value for key, value in self.remap.items() if key not in drop},
            alphabet=self.alphabet - drop,
            artist_ids={key: value for key, value in self.artist_ids.items() if key not in drop},
        )


NO_PREFERRED_SPELLINGS: Final = PreferredSpellings()


class ChosenSpelling(NamedTuple):
    """The name to write for one artist and the step of :func:`chosen_spelling` that gave it."""

    name: str
    step: SpellingStep


def chosen_spelling(
    keys: Sequence[str],
    *,
    picks: OwnPicks | None,
    preferred: PreferredSpellings = NO_PREFERRED_SPELLINGS,
) -> ChosenSpelling | None:
    """0.9.10: the one order in which an artist's spelling is decided, wherever a name is written:

    1. your own pick in Artist names (``picks``);
    2. the band's preferred spelling (``artist_name_preferred_spellings``);
    3. the name in your alphabet, while that setting is on (``artist_names_alphabet``).

    ``keys`` are the identity keys (:func:`artist_spelling_key`) of the names one artist goes by
    here; a step is asked for all of them before the next one. None: no step names a spelling,
    and the caller goes on with its own rest (the release's billing, Plex's name, the Library).

    Example: the list says "Тихий Лис = Quiet Fox" and MusicBrainz's English name is "Tikhiy
    Lis". "Quiet Fox" is written, also with your alphabet on; without the pair, "Tikhiy Lis";
    and with "Тихий Лис" as your own pick, that is written instead of either.
    """

    if picks is not None:
        for key in keys:
            if (name := preferred.own_pick(key, picks)) is not None:
                return ChosenSpelling(name, "own_pick")
    listed = [key for key in keys if key in preferred.by_key]
    for key in listed:
        if key not in preferred.alphabet:
            return ChosenSpelling(preferred.by_key[key], "preferred")
    return ChosenSpelling(preferred.by_key[listed[0]], "alphabet") if listed else None


def approval_artist_changed(shown: str, now: str) -> str:
    """0.9.10: why an approval of several tracks leaves one out: the artist Review showed is no
    longer the one an approval writes (you picked a spelling in between, or took one back)."""

    return (
        f'Review showed "{shown}" for this artist, but approving it now would write "{now}". '
        "Look at the track again, then approve it."
    )


def agent_artist_guid(guid: str | None) -> str | None:
    """The guid when it is an online agent match, else ``None`` (``local://``, "none" ...)."""

    if not guid:
        return None
    clean = guid.strip()
    return clean if clean.casefold().startswith(ONLINE_AGENT_GUID_PREFIXES) else None


@dataclass(frozen=True, slots=True)
class PlexArtistItem:
    """One Plex artist item: its rating key, title, guid and album count."""

    rating_key: str
    title: str
    guid: str | None = None
    album_count: int | None = None

    @property
    def agent_guid(self) -> str | None:
        return agent_artist_guid(self.guid)

    def document(self) -> dict[str, object]:
        return {
            "rating_key": self.rating_key,
            "title": self.title,
            "guid": self.guid,
            "agent_matched": self.agent_guid is not None,
            "album_count": self.album_count,
        }


@dataclass(frozen=True, slots=True)
class MusicBrainzArtist:
    """One MusicBrainz artist identity linked to a spelling, with its name and evidence."""

    mbid: str
    name: str | None
    files: int = 0
    via: Literal["research", "alias_graph", "tags"] = "research"


@dataclass(frozen=True, slots=True)
class CanonicalDecision:
    """The canonical spelling of one identity, its source, the alternatives and its status."""

    canonical: str | None
    source: CanonicalSource | None
    status: IdentityStatus
    reasons: tuple[str, ...] = ()
    alternatives: Mapping[str, str | None] = field(default_factory=dict)
    plex_guid: str | None = None
    musicbrainz_id: str | None = None

    def document(self) -> dict[str, object]:
        return {
            "canonical": self.canonical,
            "canonical_source": self.source,
            "status": self.status,
            "reasons": list(self.reasons),
            "alternatives": dict(self.alternatives),
            "plex_guid": self.plex_guid,
            "musicbrainz_id": self.musicbrainz_id,
        }


STATUS_REASONS: Final[Mapping[str, str]] = {
    "several_plex_artists": (
        "Plex matched spellings of this name to more than one online artist; choose the "
        "canonical spelling (an override) or keep them apart."
    ),
    "musicbrainz_name_differs": (
        "No Plex agent match, and MusicBrainz names the act differently from every library "
        "spelling (not only in styling); choose the canonical spelling."
    ),
    "distinct_musicbrainz_artists": (
        "Research links files of these spellings to different MusicBrainz artists; they are "
        "kept apart."
    ),
}


def majority_spelling(counts: Mapping[str, int]) -> str | None:
    """The most common clean spelling (no look-alike); ties: more capitals kept, then text.

    Without any clean spelling, the most common one with its look-alikes repaired.
    """

    clean = {value: count for value, count in counts.items() if value and not has_lookalikes(value)}
    if clean:
        return min(
            clean.items(), key=lambda item: (-item[1], item[0].casefold() == item[0], item[0])
        )[0]
    repaired: dict[str, int] = {}
    for value, count in counts.items():
        if value:
            fixed = repair_lookalikes(value)
            repaired[fixed] = repaired.get(fixed, 0) + count
    if not repaired:
        return None
    return min(repaired.items(), key=lambda item: (-item[1], item[0]))[0]


def choose_canonical(
    *,
    key: str,
    spellings: Mapping[str, int],
    plex_items: Sequence[PlexArtistItem] = (),
    musicbrainz: Sequence[MusicBrainzArtist] = (),
    override: str | None = None,
    preference: CanonicalPreference = "plex",
) -> CanonicalDecision:
    """The canonical spelling of the identity ``key`` (an :func:`artist_spelling_key`).

    Order: a user ``override``; then, with ``preference="plex"``, the title of the identity's
    one Plex agent-matched artist (look-alikes repaired), MusicBrainz's name, the majority clean
    spelling; with ``preference="musicbrainz"``, MusicBrainz first. Plex's name wins over a
    MusicBrainz name that differs only in styling ("Blink<U+2010>182" over "blink<U+2010>182");
    MusicBrainz's spelling is kept as an alternative.

    Status ``keep_separate``: research links the spellings to two or more MusicBrainz artists.
    Status ``needs_decision`` (unless overridden): two or more Plex agent-matched artists share
    the identity, or there is no Plex match and MusicBrainz's name differs from every library
    spelling beyond styling.
    """

    alternatives: dict[str, str | None] = {}
    matched = sorted(
        (item for item in plex_items if item.agent_guid and artist_spelling_key(item.title) == key),
        key=lambda item: (item.agent_guid or "", item.rating_key),
    )
    guids = sorted({item.agent_guid for item in matched if item.agent_guid})
    plex_name = repair_lookalikes(clean_spelling(matched[0].title)) if len(guids) == 1 else None
    if guids:
        alternatives["plex"] = plex_name if plex_name is not None else None
    mbids = sorted({artist.mbid for artist in musicbrainz})
    named = [artist for artist in musicbrainz if artist.name]
    musicbrainz_name = (
        repair_lookalikes(clean_spelling(named[0].name)) if len(mbids) == 1 and named else None
    )
    if musicbrainz_name is not None:
        alternatives["musicbrainz"] = musicbrainz_name
    majority = majority_spelling(spellings)
    if majority is not None:
        alternatives["majority"] = majority
    plex_guid = guids[0] if len(guids) == 1 else None
    musicbrainz_id = mbids[0] if len(mbids) == 1 else None
    if len(mbids) > 1:
        return CanonicalDecision(
            canonical=None,
            source=None,
            status="keep_separate",
            reasons=("distinct_musicbrainz_artists",),
            alternatives=alternatives,
            plex_guid=plex_guid,
        )
    clean_override = clean_spelling(override) if override else ""
    if clean_override:
        return CanonicalDecision(
            canonical=clean_override,
            source="user_override",
            status="ok",
            alternatives=alternatives,
            plex_guid=plex_guid,
            musicbrainz_id=musicbrainz_id,
        )
    if len(guids) > 1:
        return CanonicalDecision(
            canonical=None,
            source=None,
            status="needs_decision",
            reasons=("several_plex_artists",),
            alternatives=alternatives
            | {f"plex:{item.rating_key}": repair_lookalikes(item.title) for item in matched},
            musicbrainz_id=musicbrainz_id,
        )
    musicbrainz_in_identity = (
        musicbrainz_name is not None and artist_spelling_key(musicbrainz_name) == key
    )
    if (
        plex_name is None
        and musicbrainz_name is not None
        and not musicbrainz_in_identity
        and spellings
    ):
        return CanonicalDecision(
            canonical=None,
            source=None,
            status="needs_decision",
            reasons=("musicbrainz_name_differs",),
            alternatives=alternatives,
            musicbrainz_id=musicbrainz_id,
        )
    ordered: list[tuple[CanonicalSource, str | None]] = (
        [("plex", plex_name), ("musicbrainz", musicbrainz_name), ("majority", majority)]
        if preference == "plex"
        else [("musicbrainz", musicbrainz_name), ("plex", plex_name), ("majority", majority)]
    )
    for source, name in ordered:
        if name and (source != "musicbrainz" or musicbrainz_in_identity):
            return CanonicalDecision(
                canonical=name,
                source=source,
                status="ok",
                alternatives=alternatives,
                plex_guid=plex_guid,
                musicbrainz_id=musicbrainz_id,
            )
    return CanonicalDecision(
        canonical=None,
        source=None,
        status="ok",
        alternatives=alternatives,
        plex_guid=plex_guid,
        musicbrainz_id=musicbrainz_id,
    )


def featured_target(
    credit: FeaturedCredit,
    primary_canonical: str,
    *,
    field_name: ArtistField,
    policy: Literal["primary_only", "include_featured"],
    join_style: Literal["feat.", "featuring", "ft."] = "feat.",
) -> str:
    """The spelling a featured credit is written as.

    Album artist: always the primary act (Plex files the album under one artist). Track artist:
    the featured-artist setting decides: "primary_only" writes the primary act,
    "include_featured" the primary act, the join style and the guest.
    """

    if field_name == "album_artist" or policy == "primary_only":
        return primary_canonical
    return f"{primary_canonical} {join_style} {repair_lookalikes(credit.guest)}"


def identity_id(key: str) -> str:
    """The stable selector of one identity in the audit and unify calls."""

    return f"k:{key}"


def parse_identity_id(value: str) -> str:
    """``"k:<key>"`` -> the spelling key, validated."""

    text = str(value).strip()
    prefix, separator, key = text.partition(":")
    if prefix != "k" or not separator or not key or len(key) > MAX_NAME_LENGTH:
        raise ValueError(f"Invalid artist identity id: {value!r}.")
    if any(character.isspace() for character in key):
        raise ValueError(f"Invalid artist identity id: {value!r}.")
    return key


def sort_spellings(values: Iterable[str]) -> list[str]:
    return sorted(set(values), key=lambda value: (value.casefold(), value))


__all__ = [
    "CANONICAL_SOURCES",
    "NO_PREFERRED_SPELLINGS",
    "STATUS_REASONS",
    "VARIANT_CLASSES",
    "ArtistField",
    "CanonicalDecision",
    "CanonicalPreference",
    "CanonicalSource",
    "ChosenSpelling",
    "FeaturedCredit",
    "IdentityStatus",
    "MusicBrainzArtist",
    "OwnPicks",
    "PlexArtistItem",
    "PreferredSpellings",
    "SpellingStep",
    "VariantClass",
    "agent_artist_guid",
    "artist_spelling_key",
    "choose_canonical",
    "chosen_spelling",
    "clean_spelling",
    "featured_target",
    "folded_spelling",
    "has_lookalikes",
    "identity_id",
    "is_multi_valued",
    "loose_spelling_key",
    "majority_spelling",
    "parse_identity_id",
    "repair_lookalikes",
    "sort_spellings",
    "split_accompaniment",
    "split_featured_credit",
    "unify_typography",
    "variant_kinds",
]
