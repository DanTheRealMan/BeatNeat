"""The spelling an approved credit is written in: the Library's own (0.7.90 part B).

Plex files albums and artists by the exact album-artist string, so a write that spells an act
differently from the rest of the Library creates a second Plex artist. Researched candidates
carried credits such as Missy "Misdemeanor" Elliott (the Library and Plex
say Missy Elliott), Zhane (Zhané), Tony Toni Tone (Tony! Toni! Toné!), T'Pau with a straight
apostrophe (the Library's has a typographic one), Miracles (The Miracles), Bruce Hornsby and
the Range (Bruce Hornsby & The Range) and Louis Jordan and His Tympany Five (Louis Jordan & His
Tympany Five). 0.7.46's
artist-name authority converged a credit only to a spelling it had recorded (a user override or
a confirmed unification), so these were written as researched.

:func:`library_credit_spelling` gives the spelling to write, under the setting
``approved_credit_spelling`` ``library`` (the default):

1. the authority's recorded spelling of the credit's identity (``artist_spelling_key``: case,
   "The", "&"/"and"/"+", typographic marks, spacing, look-alikes), as 0.7.46;
2. else the spelling the Library already uses most for that identity, album-artist tags first
   (they name Plex's artists), never a spelling with a filename-safe look-alike;
3. else the identity of the credit without a quoted nickname (Missy "Misdemeanor" Elliott ->
   Missy Elliott) when the Library knows it;
4. else, for a credit without diacritics, the one Library identity that differs from it only by
   them (Zhane -> Zhané: a provider that dropped the accents; never the reverse);
5. else a MusicBrainz alias of the credit's artist (the provider alias graph, one identity only)
   the Library knows. 0.7.91 (ruling bd, ``album_choice_credited_name``
   ``credited_name``): only an alias that shares a word with the credit (a spelling of the same
   name: "Pras" for "Pras Michel"); a credit the release gives under another name ("Bill Parsons"
   for Bobby Bare's "All American Boy") keeps it.

A multi-valued credit ("A; B") is left alone; a featured credit converges its primary act ("Tony
Toni Tone feat. X" -> "Tony! Toni! Toné! feat. X"). The Library's spellings are read once and
kept for :data:`CACHE_SECONDS`.

0.9.10: before all of these, an artist the band's list or your alphabet names is written as
:func:`chosen_credit` says, on every route that writes a credit.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections import ChainMap, Counter
from collections.abc import Callable, Iterable, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.single_flight import SingleFlightCache, SpellingSource
from beatneat.application.worker_reads import inventory_rows_estimate, read_in_worker
from beatneat.db.inventory_scope import library_sql
from beatneat.domain.artist_names import (
    ChosenSpelling,
    OwnPicks,
    PreferredSpellings,
    artist_spelling_key,
    chosen_spelling,
    clean_spelling,
    has_lookalikes,
    is_multi_valued,
    loose_spelling_key,
    split_featured_credit,
)
from beatneat.domain.curation_rules_0791 import split_accompaniment
from beatneat.domain.spelling_splits import is_billing_form

CACHE_SECONDS: Final = 300.0
# 0.7.92: typographic dashes in a credit ("Artist <en dash> Other") are
# written as the ASCII hyphen the Library spells credits with, unless the Library already spells
# that identity with them.
_TYPOGRAPHIC_DASHES: Final = str.maketrans(
    {chr(code): "-" for code in (0x2012, 0x2013, 0x2014, 0x2015)}
)
# A quoted nickname between a first and a last name: Missy "Misdemeanor" Elliott, Marshall
# "Marz" Mason, Edward "Kid" Ory (straight or typographic quotes).
_QUOTES: Final = "\"'" + "".join(chr(code) for code in (0x201C, 0x201D, 0x2018, 0x2019))
_NICKNAME: Final = re.compile(rf"\s+[{_QUOTES}][^{_QUOTES}]{{1,40}}[{_QUOTES}]\s+")


@dataclass(slots=True)
class LibraryArtistSpellings:
    """The Library's artist and album-artist spellings by identity (``artist_spelling_key``)."""

    album_artists: MutableMapping[str, Counter[str]] = field(default_factory=dict)
    artists: MutableMapping[str, Counter[str]] = field(default_factory=dict)
    loose: MutableMapping[str, set[str]] = field(default_factory=dict)

    @classmethod
    def read(cls, session_factory: sessionmaker[Session]) -> LibraryArtistSpellings:
        """One grouped read of the library's two artist columns."""

        with session_factory() as session:
            return cls.read_session(session)

    @classmethod
    def read_session(cls, session: Session) -> LibraryArtistSpellings:
        spellings = cls()
        library, values = library_sql(session, intake=True)
        rows = session.execute(
            text(
                "SELECT album_artist, artist, COUNT(*) FROM inventory_records "  # nosec B608
                f"WHERE status <> 'error' AND {library} GROUP BY album_artist, artist"
            ),
            values,
        )
        for album_artist, artist, count in rows:
            spellings._add(spellings.album_artists, album_artist, int(count))
            spellings._add(spellings.artists, artist, int(count))
        return spellings

    @classmethod
    def of(
        cls, album_artists: Iterable[str] = (), artists: Iterable[str] = ()
    ) -> LibraryArtistSpellings:
        """Spellings from plain lists (tests and callers that already hold them)."""

        spellings = cls()
        for value in album_artists:
            spellings._add(spellings.album_artists, value, 1)
        for value in artists:
            spellings._add(spellings.artists, value, 1)
        return spellings

    def _add(self, table: MutableMapping[str, Counter[str]], value: object, count: int) -> None:
        spelling = clean_spelling(str(value or ""))
        if not spelling or is_multi_valued(spelling) or has_lookalikes(spelling):
            return
        key = artist_spelling_key(spelling)
        if not key:
            return
        table.setdefault(key, Counter())[spelling] += count
        self.loose.setdefault(loose_spelling_key(spelling), set()).add(key)

    def excluding(
        self, *, album_artist: str | None = None, artist: str | None = None
    ) -> LibraryArtistSpellings:
        """These spellings without one file's own (the file an approval writes): a file research
        corrects is no evidence of the Library's spelling (".38 Special" for a file tagged "38
        Special" is written when no other file names the act)."""

        def without_one(
            table: MutableMapping[str, Counter[str]], value: str | None
        ) -> MutableMapping[str, Counter[str]]:
            spelling = clean_spelling(value)
            key = artist_spelling_key(spelling) if spelling else ""
            counts = table.get(key) if key else None
            if counts is None or spelling not in counts:
                return ChainMap({}, table)
            reduced = Counter(
                {
                    name: remaining
                    for name, count in counts.items()
                    if (remaining := count - (name == spelling)) > 0
                }
            )
            # An empty counter masks a key whose only copy is this file.
            return ChainMap({key: reduced}, table)

        return LibraryArtistSpellings(
            without_one(self.album_artists, album_artist),
            without_one(self.artists, artist),
            self.loose,
        )

    def knows(self, key: str) -> bool:
        return bool(self.album_artists.get(key) or self.artists.get(key))

    def spelling(
        self, key: str, *, excluding: tuple[str | None, str | None] = (None, None)
    ) -> str | None:
        """The Library's spelling of one identity: its most common album-artist spelling, else
        its most common artist spelling (ties: the alphabetically first).

        A one-key lookup can subtract the file's own vote without making an overlay for every
        alias and spelling key.
        """
        for table, own in zip((self.album_artists, self.artists), excluding, strict=True):
            counts = table.get(key)
            if not counts:
                continue
            ignored = clean_spelling(own)
            if len(counts) == 1:
                name, count = next(iter(counts.items()))
                if count > (name == ignored):
                    return name
                continue
            first = min(
                (
                    (-remaining, name)
                    for name, count in counts.items()
                    if (remaining := count - (name == ignored)) > 0
                ),
                default=None,
            )
            if first is not None:
                return first[1]
        return None


@dataclass(frozen=True, slots=True)
class CreditSpelling:
    """The spelling to write and why (``authority``, ``library``, ``nickname``, ``diacritics``,
    ``alias``; ``None``: kept as it is)."""

    value: str
    source: str | None = None


def _has_diacritics(value: str) -> bool:
    return any(unicodedata.combining(part) for part in unicodedata.normalize("NFKD", value))


def library_credit_spelling(
    value: str | None,
    spellings: LibraryArtistSpellings,
    *,
    authority: Callable[[str], str | None] | None = None,
    aliases: Callable[[str], Iterable[str]] | None = None,
    keep_credited_names: bool = True,
    keep_billing: bool = False,
) -> CreditSpelling | None:
    """The spelling an approved credit is written in (see the module); ``None`` for no value.

    ``authority`` returns the recorded canonical spelling of a spelling key (or ``None``);
    ``aliases`` the MusicBrainz aliases of the artist a name belongs to.
    ``keep_credited_names`` (0.7.91, ruling bd): an alias must share a word with the credit.
    ``keep_billing`` (0.7.95, ruling cg, ``artist_name_release_billing`` ``release_credit``): a
    credit that bills its act by a shorter name than an alias of the same artist ("Nilsson" for
    "Harry Nilsson") stays as credited.
    """

    clean = clean_spelling(value)
    if not clean:
        return None
    if is_multi_valued(clean):
        return CreditSpelling(clean)
    featured = split_featured_credit(clean)
    if featured is not None and clean.startswith(featured.primary):
        primary = _primary_spelling(
            featured.primary, spellings, authority, aliases, keep_credited_names, keep_billing
        )
        if primary.source is None:
            return CreditSpelling(clean)
        return CreditSpelling(primary.value + clean[len(featured.primary) :], primary.source)
    return _primary_spelling(
        clean, spellings, authority, aliases, keep_credited_names, keep_billing
    )


def _shares_a_word(left: str, right: str) -> bool:
    """Two names share a word of three or more letters (0.7.91, ruling bd)."""

    def words(value: str) -> set[str]:
        folded = "".join(
            character if character.isalnum() else " "
            for character in unicodedata.normalize("NFKD", value.casefold())
            if not unicodedata.combining(character)
        )
        return {word for word in folded.split() if len(word) >= 3 and word != "the"}

    return bool(words(left) & words(right))


def _primary_spelling(
    clean: str,
    spellings: LibraryArtistSpellings,
    authority: Callable[[str], str | None] | None,
    aliases: Callable[[str], Iterable[str]] | None,
    keep_credited_names: bool = True,
    keep_billing: bool = False,
) -> CreditSpelling:
    key = artist_spelling_key(clean)
    if not key:
        return CreditSpelling(clean)
    recorded = None if authority is None else authority(key)
    if recorded and artist_spelling_key(recorded) == key:
        return CreditSpelling(recorded, None if recorded == clean else "authority")
    known = spellings.spelling(key)
    if known is not None:
        return CreditSpelling(known, None if known == clean else "library")
    nickless = _NICKNAME.sub(" ", f" {clean} ").strip()
    if nickless != clean:
        nickname_key = artist_spelling_key(nickless)
        found = spellings.spelling(nickname_key)
        if found is not None:
            return CreditSpelling(found, "nickname")
    if not _has_diacritics(clean):
        keys = {
            item
            for item in spellings.loose.get(loose_spelling_key(clean), set())
            if item != key and spellings.knows(item)
        }
        if len(keys) == 1:
            found = spellings.spelling(next(iter(keys)))
            if found is not None and _has_diacritics(found):
                return CreditSpelling(found, "diacritics")
    if aliases is not None:
        candidates = {
            artist_spelling_key(alias)
            for alias in aliases(clean)
            if artist_spelling_key(alias)
            and (not keep_credited_names or _shares_a_word(alias, clean))
        } - {key}
        known_keys = [item for item in sorted(candidates) if spellings.knows(item)]
        if len(known_keys) == 1:
            found = spellings.spelling(known_keys[0])
            if (
                found is not None
                and keep_billing
                and is_billing_form(clean, found, credited_as=True)
            ):
                # 0.7.95 (ruling cg): the release bills the act by a shorter name than the
                # Library's spelling of the same MusicBrainz artist ("Nilsson" on Nilsson
                # Schmilsson, "Harry Nilsson" elsewhere): the credit stays as billed.
                return CreditSpelling(clean)
            if found is not None:
                return CreditSpelling(found, "alias")
    plain = clean.translate(_TYPOGRAPHIC_DASHES)
    if plain != clean:
        # 0.7.92: an en or em dash written as the Library's hyphen.
        return CreditSpelling(" ".join(plain.split()), "dash")
    return CreditSpelling(clean)


def _edit_distance(left: str, right: str, limit: int) -> int:
    """The Levenshtein distance of two keys, or ``limit + 1`` once it exceeds ``limit``."""

    if abs(len(left) - len(right)) > limit:
        return limit + 1
    previous = list(range(len(right) + 1))
    for row, left_char in enumerate(left, start=1):
        current = [row]
        for column, right_char in enumerate(right, start=1):
            current.append(
                min(
                    previous[column] + 1,
                    current[column - 1] + 1,
                    previous[column - 1] + (left_char != right_char),
                )
            )
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1]


def near_library_spelling(
    value: str | None, spellings: LibraryArtistSpellings, names: Iterable[str | None] = ()
) -> str | None:
    """0.7.92 ("Bob Seeger" from a file name for the Library's Bob Seger): the
    one Library or Plex spelling (``names``: the file's own artist and album-artist tags, then the
    Library's identities) a credit misses by one letter (two from nine letters on), when the
    Library does not know the credit as spelled; None otherwise. Only for a credit taken from a
    file name: a release credit is never respelled by its distance."""

    clean = clean_spelling(value)
    if not clean or is_multi_valued(clean):
        return None
    key = loose_spelling_key(clean)
    if len(key) < 5 or spellings.knows(artist_spelling_key(clean)):
        return None
    limit = 1 if len(key) < 9 else 2
    found: dict[str, str] = {}
    for name in names:
        spelled = clean_spelling(name)
        if not spelled or is_multi_valued(spelled):
            continue
        other = loose_spelling_key(spelled)
        if other and other != key and _edit_distance(key, other, limit) <= limit:
            found.setdefault(other, spelled)
    for other, keys in spellings.loose.items():
        if (
            other == key
            or other[:1] != key[:1]
            or abs(len(other) - len(key)) > limit
            or _edit_distance(key, other, limit) > limit
        ):
            continue
        for item in sorted(keys):
            spelled_key = spellings.spelling(item)
            if spelled_key is not None:
                found[other] = spelled_key
                break
    if len(found) != 1:
        return None
    return next(iter(found.values()))


# 0.7.92: providers whose credit is a release's or a reviewer's, never a file
# name's ("written-twin", "manual-values").
_RELEASE_CREDIT_PROVIDERS: Final = frozenset(
    {
        "musicbrainz-deep-research",
        "acoustid+musicbrainz",
        "library-copy",
        # 0.7.94 (A2): an approved twin's decision.
        "library-twin",
        "written-twin",
        "manual-values",
    }
)


def credit_from_file_name(provider: str | None, artist: str | None, path: Path | None) -> bool:
    """0.7.92 ("Bob Seeger" reached the tags from a file name): a candidate's
    artist came from the file's name: a Deep Research file-name fallback (a "Filename ..."
    provider), or a candidate of no release credit whose artist is the file name's
    (``explicit_filename_identity``)."""

    if (provider or "").casefold().startswith("filename"):
        return True
    if provider in _RELEASE_CREDIT_PROVIDERS or path is None or not artist:
        return False
    from beatneat.application.proposal_quality import explicit_filename_identity

    named = explicit_filename_identity(path)
    key = artist_spelling_key(named[0]) if named is not None else ""
    return bool(key) and key == artist_spelling_key(artist)


def chosen_credit(
    value: str | None, preferred: PreferredSpellings, picks: OwnPicks
) -> ChosenSpelling | None:
    """0.9.10: the spelling your pick, the band's list or your alphabet gives a credited artist
    that ``preferred`` names (``domain/artist_names.chosen_spelling``). None for any other
    artist: :func:`converged_credit` asks the authority first, where your pick is."""

    key = "" if is_multi_valued(value) else artist_spelling_key(value)
    if key not in preferred.by_key:
        return None
    return chosen_spelling((key,), picks=picks, preferred=preferred)


def converged_credit(
    value: str | None,
    *,
    session_factory: sessionmaker[Session],
    cache: SpellingSource[LibraryArtistSpellings],
    use_library: bool,
    current: tuple[str | None, str | None] | None = None,
    keep_credited_names: bool = True,
    file_name_credit: bool = False,
    keep_billing: bool = False,
    recorded_name: Callable[[str], str | None] | None = None,
    known_aliases: Callable[[str], tuple[str, ...]] | None = None,
) -> str | None:
    """The spelling an approved credit is written in, on every route that writes one (the
    service's approvals and Apply manifest, the desktop's Apply manifest): the authority's
    recorded spelling (0.7.46), else with ``use_library`` (``approved_credit_spelling``
    ``library``) :func:`library_credit_spelling`. ``current`` is the written file's own album
    artist and artist, left out of the Library's counts (a file being corrected is no evidence).
    Never raises for a database it cannot read: the value is then written as it is.

    0.7.92: ``file_name_credit`` (the credit came from the file's name, not a
    release) also respells a credit the Library does not know into the one Library or Plex
    spelling it misses by a letter (:func:`near_library_spelling`; the file's own tags in
    ``current`` count there), whatever ``use_library`` says: a file-name parse that contradicts
    both the release credit and the Library's name is never written."""

    if not value or is_multi_valued(value):
        return value
    from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
    from beatneat.db.identification_repository import IdentificationWorkRepository

    def authority(spelling_key: str) -> str | None:
        if recorded_name is not None:
            return recorded_name(spelling_key)
        found = ArtistNameAuthorityStore(session_factory).canonical_for_key(spelling_key)
        return None if found is None else found.canonical_name

    key = artist_spelling_key(value)
    try:
        canonical = authority(key)
    except (SQLAlchemyError, OSError, ValueError):
        return value
    if canonical is not None and artist_spelling_key(canonical) == key:
        return value if canonical == " ".join(value.split()) else canonical
    if not use_library and not file_name_credit:
        return value
    try:
        whole = cache.get()
    except (SQLAlchemyError, OSError, ValueError):
        return value

    if current is not None and use_library and not file_name_credit:
        clean = clean_spelling(value)
        try:
            if split_featured_credit(clean) is None:
                known = whole.spelling(key, excluding=current)
                if known is not None:
                    # An exact known spelling needs no nickname, diacritic or alias lookup.
                    return value if known == clean else known
        except (SQLAlchemyError, OSError, ValueError):
            return value

    spellings = whole
    if current is not None:
        spellings = spellings.excluding(album_artist=current[0], artist=current[1])
    if file_name_credit:
        near = near_library_spelling(value, whole, () if current is None else current)
        if near is not None:
            return near
    if not use_library:
        return value

    def aliases(name: str) -> tuple[str, ...]:
        if known_aliases is not None:
            return known_aliases(name)
        with session_factory() as session:
            return IdentificationWorkRepository(session).provider_artist_aliases_for_name(
                provider="musicbrainz", alias=name
            )

    try:
        converged = library_credit_spelling(
            value,
            spellings,
            authority=authority,
            aliases=aliases,
            keep_credited_names=keep_credited_names,
            # 0.7.95 (ruling cg): a file-name credit is no release billing.
            keep_billing=keep_billing and not file_name_credit,
        )
    except (SQLAlchemyError, OSError, ValueError):
        return value
    if converged is None or converged.source is None:
        return value
    return converged.value


def plain_album_artist(
    value: str | None, *, spellings: LibraryArtistSpellings | None = None
) -> str | None:
    """0.7.91 (ruling bn): the album artist as the act's plain name, without an
    orchestra or accompaniment credit ("Neil Sedaka", not "Neil Sedaka with Stan Applebaum and
    His Orchestra"), so the act's albums do not split in Plex.

    A "with ...", "accompanied by ..." or "conducted by ..." credit naming an orchestra, chorus,
    singers or the like always gives the plain name. A credit of the act's own ensemble ("Count
    Basie and His Orchestra") gives it only when the Library already knows the plain name (an
    album artist or artist of that spelling key), since many acts are named that way. Without an
    accompaniment credit the value is returned unchanged."""

    if not value:
        return value
    split = split_accompaniment(value)
    if split is None:
        return value
    plain, _accompaniment, explicit = split
    if explicit:
        return plain
    if spellings is not None and spellings.knows(artist_spelling_key(plain)):
        return plain
    return value


def read_library_artist_spellings(
    session_factory: sessionmaker[Session],
) -> LibraryArtistSpellings:
    """``LibraryArtistSpellings.read`` as a module-level read (a worker process runs it)."""

    return LibraryArtistSpellings.read(session_factory)


class LibrarySpellingCache:
    """The Library's spellings read at most every :data:`CACHE_SECONDS` (thread-safe).

    0.7.94 (part A, F3): one read at a time (``application/single_flight``): the first read is
    shared, an expired or invalidated value is refreshed by one background read while the
    callers keep the old one; :meth:`invalidate` after a write changed a spelling."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        clock: Callable[[], float] = time.monotonic,
        seconds: float = CACHE_SECONDS,
        background: bool = True,
    ) -> None:
        self._session_factory = session_factory
        # 0.8.37 (part SC, U-01): the read and its spelling keys in a worker process of the
        # shared pool (every refresh after a write grouped the whole Library's names here).
        self._cache: SingleFlightCache[LibraryArtistSpellings] = SingleFlightCache(
            lambda: read_in_worker(
                read_library_artist_spellings,
                self._session_factory,
                rows=inventory_rows_estimate(self._session_factory),
            ),
            seconds=seconds,
            clock=clock,
            background=background,
            name="mp3-cleaner-credit-spellings",
        )

    def get(self) -> LibraryArtistSpellings:
        return self._cache.get()

    def invalidate(self) -> None:
        self._cache.invalidate()


__all__ = [
    "CACHE_SECONDS",
    "CreditSpelling",
    "LibraryArtistSpellings",
    "LibrarySpellingCache",
    "converged_credit",
    "credit_from_file_name",
    "library_credit_spelling",
    "near_library_spelling",
    "plain_album_artist",
]
