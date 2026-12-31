"""The spelling an approved album title and album artist are written in: the Library's own for that
album (0.7.91).

Plex files an album by its exact title and album-artist strings, so copies of one album written
with different spellings split it: "Joan Jett" and "Joan Jett & The Blackhearts", "Martha and the
Vandellas" and "Martha Reeves and the Vandellas", "Janet" and "Janet Jackson" (The Velvet Rope),
a ratio colon (U+2236) or a curly apostrophe in the title. Reviewers used to converge each row by
hand to the spelling most library copies of that album use.

:func:`library_album_spelling` gives the spelling to write under ``approved_album_spelling``
``library_majority`` (the default):

1. the copies of the same release group that BeatNeat wrote (applied proposals with that
   MusicBrainz release group), else the Library's copies whose album title has the same key
   (``album_title_key``: case, accents, punctuation, "&"/"and" and a leading "The") and whose album
   artist names a related act (the same words, one name's words within the other's: "Janet" and
   "Janet Jackson");
2. the album title most of them use (a title of that key), the album artist most of the related
   ones use; a tie, a look-alike stand-in or a change between Various Artists and an act is never
   a spelling to converge to (the album choice decides those).

The file being written is left out (a file being corrected is no evidence). The Library's album
spellings are read once and kept for :data:`CACHE_SECONDS`. Read-only.

0.7.97 part A (the (cl) frames rewrite skipped files whose write would change the album
artist, e.g. MC Hammer to "hammer", Brandy and Monica to Brandy, and past writes had changed
decided album artists):

* ``scope`` (``album_artist_convergence_scope``): ``same_act`` (default) counts a copy's album
  artist only when it names the same act: the same spelling key, or a related name tied by the
  same release group (the release-group copies) or the same MusicBrainz artist (``same_artist``);
  ``album_title`` is 0.7.91-0.7.96 (the album title and a related name);
* ``owner_spelling`` (``album_artist_convergence_spelling`` = ``owner_order``, the default)
  takes the act's spelling from the owner's order (:func:`owner_order_spelling`: your own pick,
  the preferred spelling, the name in your alphabet, the release's billing, the recorded Plex
  name) and converges nothing without one of them; without it the majority decides
  (``library_majority``, 0.7.91-0.7.96), after your own pick for that artist (0.9.10). The
  result names its ``rule``.

0.9.10: your own pick of an artist's spelling (Artist names) comes before the band's preferred
spelling. The first three steps are ``domain/artist_names.chosen_spelling``, which Artist names,
approvals and the check of approved values ask too.
"""

from __future__ import annotations

import json
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.single_flight import SingleFlightCache, SpellingSource
from beatneat.application.worker_reads import inventory_rows_estimate, read_in_worker
from beatneat.db.inventory_scope import library_sql
from beatneat.domain.album_title import album_title_key
from beatneat.domain.artist_names import (
    NO_PREFERRED_SPELLINGS,
    OwnPicks,
    PreferredSpellings,
    SpellingStep,
    artist_spelling_key,
    chosen_spelling,
    clean_spelling,
    has_lookalikes,
)
from beatneat.domain.spelling_splits import is_billing_form

# 0.7.97 part A: the rules that may choose a converged album artist.
RULE_LIBRARY_MAJORITY: Final = "library_majority"
# 0.8.36: a step names its governing setting in parentheses, never a rule code.
RULE_PREFERRED: Final = "preferred_spelling (artist_name_preferred_spellings)"
RULE_ALPHABET: Final = "alphabet (artist_names_alphabet)"
RULE_OVERRIDE: Final = "user_override"
RULE_AUTHORITY: Final = "name_authority (artist_name_canonical_source)"
RULE_BILLING: Final = "release_billing (artist_name_release_billing)"
# The rule each step of ``chosen_spelling`` is named by.
STEP_RULES: Final[Mapping[SpellingStep, str]] = {
    "own_pick": RULE_OVERRIDE,
    "preferred": RULE_PREFERRED,
    "alphabet": RULE_ALPHABET,
}
type SameArtist = Callable[[str, str], bool]
type OwnerSpelling = Callable[[str, Sequence[str]], tuple[str, str] | None]

CACHE_SECONDS: Final = 300.0
_VARIOUS: Final = frozenset({"various artists", "various artist", "various"})
_STOP_WORDS: Final = frozenset({"the", "and", "feat", "featuring", "ft", "with", "his", "her"})


@lru_cache(maxsize=32_768)
def _words(value: str | None) -> frozenset[str]:
    folded = "".join(
        character if character.isalnum() else " "
        for character in unicodedata.normalize("NFKD", (value or "").casefold().replace("&", " "))
        if not unicodedata.combining(character)
    )
    return frozenset(word for word in folded.split() if word not in _STOP_WORDS)


@lru_cache(maxsize=32_768)
def related_acts(left: str | None, right: str | None) -> bool:
    """Two album artists name one act in two spellings (0.7.91): the same words, or one name's
    words all within the other's ("Joan Jett" / "Joan Jett & The Blackhearts", "Nilsson" / "Harry
    Nilsson"), or most of their words shared ("DJ Jazzy Jeff & the Fresh Prince" / "Jazzy Jeff &
    Fresh Prince"). Various Artists relates only to itself."""

    a, b = clean_spelling(left), clean_spelling(right)
    if not a or not b:
        return False
    va_a, va_b = a.casefold() in _VARIOUS, b.casefold() in _VARIOUS
    if va_a or va_b:
        return va_a and va_b
    words_a, words_b = _words(a), _words(b)
    if not words_a or not words_b:
        return False
    if words_a <= words_b or words_b <= words_a:
        return True
    shared = len(words_a & words_b)
    return shared >= 2 and shared / min(len(words_a), len(words_b)) >= 0.66


@dataclass(slots=True)
class LibraryAlbumSpellings:
    """The Library's (album, album artist) spellings by album title key."""

    by_key: MutableMapping[str, Counter[tuple[str, str]]] = field(default_factory=dict)

    @classmethod
    def read(cls, session_factory: sessionmaker[Session]) -> LibraryAlbumSpellings:
        with session_factory() as session:
            return cls.read_session(session)

    @classmethod
    def read_session(cls, session: Session) -> LibraryAlbumSpellings:
        spellings = cls()
        library, values = library_sql(session, intake=True)
        rows = session.execute(
            text(
                "SELECT album, album_artist, COUNT(*) FROM inventory_records "  # nosec B608
                f"WHERE status <> 'error' AND album IS NOT NULL AND {library} "
                "GROUP BY album, album_artist"
            ),
            values,
        )
        for album, album_artist, count in rows:
            spellings.add(album, album_artist, int(count))
        return spellings

    @classmethod
    def of(cls, *pairs: tuple[str, str | None]) -> LibraryAlbumSpellings:
        spellings = cls()
        for album, album_artist in pairs:
            spellings.add(album, album_artist, 1)
        return spellings

    def add(self, album: object, album_artist: object, count: int) -> None:
        title = clean_spelling(str(album or ""))
        key = album_title_key(title)
        if not key:
            return
        artist = clean_spelling(str(album_artist or ""))
        self.by_key.setdefault(key, Counter())[(title, artist)] += count

    def peers(
        self, album: str, album_artist: str | None, *, excluding: tuple[str | None, str | None]
    ) -> Counter[tuple[str, str]]:
        """The Library's copies of this album (its key, a related album artist), without one copy
        of ``excluding`` (the written file's current album and album artist)."""

        found = self.by_key.get(album_title_key(album))
        if not found:
            return Counter()
        own = (clean_spelling(excluding[0]), clean_spelling(excluding[1]))
        return Counter(
            {
                pair: remaining
                for pair, count in found.items()
                if (remaining := count - (pair == own)) > 0
                and (not album_artist or related_acts(pair[1], album_artist))
            }
        )


def read_library_album_spellings(
    session_factory: sessionmaker[Session],
) -> LibraryAlbumSpellings:
    """``LibraryAlbumSpellings.read`` as a module-level read (a worker process runs it)."""

    return LibraryAlbumSpellings.read(session_factory)


@dataclass(frozen=True, slots=True)
class AlbumSpelling:
    """The album title and album artist to write, and where they came from (``release_group``,
    ``album_key``; ``None``: as researched). ``rule`` (0.7.97): what chose a changed album artist
    (``library_majority`` or a rule of the preferred spelling order)."""

    album: str | None
    album_artist: str | None
    source: str | None = None
    rule: str | None = None


def same_act(left: str, right: str, *, same_artist: SameArtist | None = None) -> bool:
    """0.7.97 part A: two album-artist spellings name one act: the same spelling
    key (case, "The", "&"/"and", typography: "The Go-Go's" / "Go-Go's"), or the same MusicBrainz
    artist (``same_artist``: "Hammer" is an alias of MC Hammer). A related name alone ("Brandy"
    within "Brandy and Monica", "The Velvet Underground" within "The Velvet Underground & Nico")
    is not one act."""

    key_left, key_right = artist_spelling_key(left), artist_spelling_key(right)
    if key_left and key_left == key_right:
        return True
    return bool(same_artist is not None and same_artist(left, right))


def owner_order_spelling(
    value: str,
    spellings: Sequence[str],
    *,
    preferred: PreferredSpellings = NO_PREFERRED_SPELLINGS,
    override: OwnPicks | None = None,
    authority: Callable[[str], str | None] | None = None,
    release_credit: str | None = None,
    keep_billing: bool = False,
) -> tuple[str, str] | None:
    """0.7.97 part A: the spelling of one act the owner's order gives among
    ``value`` (the written album artist) and ``spellings`` (the act's other spellings on the
    album's copies), with its rule; None when no rule names one (the value then stays). The
    order is the rule-conflict detector's ``artist_spelling`` precedence:

    1. your own pick, the band's preferred spelling, the name in your alphabet
       (``domain/artist_names.chosen_spelling``; ``override`` gives your picks);
    2. the release's own billing (ruling cg) when it is one of the spellings or bills the act
       by a shorter name ("Hammer" on Too Legit to Quit);
    3. the recorded authority (``authority``: the Plex artist's name, 0.7.46).

    The Library's majority is no rule of the order (``library_majority`` is the 0.7.96 choice);
    a joint album's credit (ruling cj) and the plain name (ruling bn) are applied by the caller.
    """

    names: list[str] = []
    for name in (value, *spellings):
        clean = clean_spelling(name)
        if clean and clean not in names:
            names.append(clean)

    # 0.9.10: spellings of one act share their key, so each key is asked once.
    keys = tuple(dict.fromkeys(key for name in names if (key := artist_spelling_key(name))))
    chosen = chosen_spelling(keys, picks=override, preferred=preferred)
    if chosen is not None:
        return chosen.name, STEP_RULES[chosen.step]
    credit = clean_spelling(release_credit)
    if (
        keep_billing
        and credit
        and (
            credit in names
            or any(is_billing_form(credit, name, credited_as=True) for name in names)
        )
    ):
        return credit, RULE_BILLING
    if authority is not None:
        for key in keys:
            plex = authority(key)
            if plex and artist_spelling_key(plex) == key:
                return plex, RULE_AUTHORITY
    return None


def _majority(counts: Counter[str]) -> str | None:
    """The value most of ``counts`` agree on (no look-alike, a positive count); None for none
    or a tie at the top. 0.8.65: one pass instead of two copies and a sort."""

    best: str | None = None
    best_count = 0
    tied = False
    for value, count in counts.items():
        if not value or count <= 0 or has_lookalikes(value):
            continue
        if count > best_count:
            best, best_count, tied = value, count, False
        elif count == best_count:
            tied = True
    return None if tied else best


def musicbrainz_same_artist(session_factory: sessionmaker[Session]) -> SameArtist:
    """0.7.97 part A: whether two names belong to one MusicBrainz artist (each an
    exact alias of exactly one identity in the provider alias graph, or the artist-name
    authority's recorded MusicBrainz artist for its spelling key); False when unknown or
    unreadable. Used by ``same_act`` (``album_artist_convergence_scope`` = ``same_act``)."""

    from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
    from beatneat.db.identification_repository import IdentificationWorkRepository

    def identity(name: str) -> str | None:
        try:
            with session_factory() as session:
                found = IdentificationWorkRepository(session).provider_artist_id_for_name(
                    provider="musicbrainz", alias=name
                )
            if found:
                return found
            entry = ArtistNameAuthorityStore(session_factory).canonical_for_key(
                artist_spelling_key(name)
            )
        except (SQLAlchemyError, OSError, ValueError):
            return None
        return None if entry is None else entry.musicbrainz_artist_id

    def same(left: str, right: str) -> bool:
        first = identity(left)
        return first is not None and first == identity(right)

    return same


def owner_spelling_order(
    session_factory: sessionmaker[Session],
    *,
    preferred: PreferredSpellings,
    release_credit: str | None,
    keep_billing: bool,
) -> OwnerSpelling:
    """0.7.97 part A: :func:`owner_order_spelling` over the artist-name authority
    (its user overrides, then its recorded spellings: the Plex name) for one write."""

    from beatneat.db.artist_name_repository import ArtistNameAuthorityStore, AuthorityEntry

    store = ArtistNameAuthorityStore(session_factory)

    def choose(value: str, spellings: Sequence[str]) -> tuple[str, str] | None:
        # 0.9.10: your pick and the Plex name are one entry, read once for one choice.
        entries: dict[str, AuthorityEntry | None] = {}

        def entry(key: str) -> AuthorityEntry | None:
            if key not in entries:
                try:
                    entries[key] = store.canonical_for_key(key)
                except (SQLAlchemyError, OSError, ValueError):
                    entries[key] = None
            return entries[key]

        def own_pick(key: str) -> str | None:
            found = entry(key)
            return None if found is None else found.own_pick

        def plex_name(key: str) -> str | None:
            found = entry(key)
            return None if found is None or found.is_override else found.canonical_name

        return owner_order_spelling(
            value,
            spellings,
            preferred=preferred,
            override=own_pick,
            authority=plex_name,
            release_credit=release_credit,
            keep_billing=keep_billing,
        )

    return choose


def library_album_spelling(
    album: str | None,
    album_artist: str | None,
    peers: Counter[tuple[str, str]],
    *,
    source: str,
    keep_billing: bool = False,
    release_credit: str | None = None,
    act_filter: Callable[[str, str], bool] | None = None,
    owner_spelling: OwnerSpelling | None = None,
    own_pick: OwnerSpelling | None = None,
) -> AlbumSpelling:
    """The album title and album artist the ``peers`` (copies of the same album) agree on.

    0.7.95 (ruling cg, ``keep_billing``): an album artist that bills the act by a shorter name
    than a peer's ("Nilsson" / "Harry Nilsson") is no spelling of it to converge to: the release's
    billing stays. A first-name billing ("Janet" / "Janet Jackson") counts only when the album
    artist is the release's own credit (``release_credit``).

    0.7.97 part A: ``act_filter(peer, album_artist)`` keeps only the peers of the
    same act (``album_artist_convergence_scope`` = ``same_act``); ``owner_spelling`` chooses among
    the act's spellings instead of the majority (``album_artist_convergence_spelling`` =
    ``owner_order``). 0.9.10: ``own_pick`` gives the spelling you picked for one of them; the
    majority is a setting for every artist, so the pick for this one comes first."""

    if not album or not peers:
        return AlbumSpelling(album, album_artist)
    key = album_title_key(album)
    titles: Counter[str] = Counter()
    artists: Counter[str] = Counter()
    for (title, artist), count in peers.items():
        if album_title_key(title) == key:
            titles[title] += count
        if artist and album_artist and related_acts(artist, album_artist):
            if keep_billing and is_billing_form(
                album_artist,
                artist,
                credited_as=bool(
                    release_credit
                    and clean_spelling(release_credit) == clean_spelling(album_artist)
                ),
            ):
                continue
            if act_filter is not None and not act_filter(artist, album_artist):
                continue
            artists[artist] += count
    new_album = _majority(titles) or album
    new_artist = album_artist
    rule: str | None = None
    if album_artist and owner_spelling is not None:
        chosen = owner_spelling(album_artist, sorted(artists)) if artists else None
        if chosen is not None:
            new_artist, rule = chosen
    elif album_artist:
        picked = own_pick(album_artist, sorted(artists)) if own_pick and artists else None
        new_artist, rule = picked or (
            _majority(artists) or album_artist,
            RULE_LIBRARY_MAJORITY,
        )
    if new_album == album and new_artist == album_artist:
        return AlbumSpelling(album, album_artist)
    return AlbumSpelling(
        new_album, new_artist, source, rule if new_artist != album_artist else None
    )


@dataclass(slots=True)
class ReleaseGroupSpellings:
    """The Library's applied copies of the release groups present on a queue page."""

    groups: dict[str, Counter[tuple[str, str | None]]] = field(default_factory=dict)
    records: dict[tuple[str, int], int] = field(default_factory=dict)

    @classmethod
    def read(cls, session: Session, release_groups: set[str]) -> ReleaseGroupSpellings:
        found = cls()
        if release_groups:
            for group_id, record_id, album, artist, count in session.execute(
                text(
                    "SELECT c.release_group_id, i.id, i.album, i.album_artist, COUNT(*) "
                    "FROM json_each(:groups) AS wanted "
                    "CROSS JOIN identification_candidates AS c "
                    "INDEXED BY ix_candidates_applied_release_group "
                    "ON c.release_group_id = wanted.value AND c.status = 'applied' "
                    # Equal rowid bounds keep both supported SQLite planners on the rowid seek.
                    "CROSS JOIN inventory_records AS i NOT INDEXED "
                    "ON i.id BETWEEN c.inventory_record_id AND c.inventory_record_id "
                    "WHERE i.album IS NOT NULL AND i.status NOT IN ('unavailable', 'error') "
                    "GROUP BY c.release_group_id, i.id"
                ),
                {"groups": json.dumps(sorted(release_groups))},
            ):
                found.groups.setdefault(group_id, Counter())[(album, artist)] += count
                found.records[group_id, record_id] = count
        return found

    def peers(
        self, group: str, record: int | None, current: tuple[str | None, str | None]
    ) -> list[tuple[str, str | None, int]]:
        copies = self.groups.get(group)
        if not copies:
            return []
        own = self.records.get((group, record), 0) if record is not None else 0
        peers = []
        for (album, artist), count in copies.items():
            remaining = count - own if (album, artist) == current else count
            if remaining > 0:
                peers.append((album, artist, remaining))
        return peers


def converged_album_spelling(
    album: str | None,
    album_artist: str | None,
    *,
    session_factory: sessionmaker[Session],
    cache: SpellingSource[LibraryAlbumSpellings],
    release_group_id: str | None,
    inventory_id: int | None,
    current: tuple[str | None, str | None],
    keep_billing: bool = False,
    release_credit: str | None = None,
    scope: str = "album_title",
    same_artist: SameArtist | None = None,
    owner_spelling: OwnerSpelling | None = None,
    own_pick: OwnerSpelling | None = None,
    group_spellings: ReleaseGroupSpellings | None = None,
) -> AlbumSpelling:
    """The spelling an approved album is written in (see the module); never raises for a
    database it cannot read (the values are then written as they are). ``keep_billing`` and
    ``release_credit``: ruling cg (0.7.95, :func:`library_album_spelling`).

    0.7.97 part A: ``scope`` ``same_act`` keeps, of the copies found by album title
    (not of the release group's, which the release ties), only the same act's spellings
    (:func:`same_act` with ``same_artist``); ``owner_spelling`` replaces the majority, and
    ``own_pick`` (0.9.10) comes before it."""

    if not album:
        return AlbumSpelling(album, album_artist)
    try:
        if release_group_id:
            rows: list[tuple[Any, Any, Any]] | None
            if group_spellings is not None:
                rows = group_spellings.peers(release_group_id, inventory_id, current)
            else:
                memo = _RELEASE_GROUP_MEMO.get()
                key = (release_group_id, inventory_id or -1)
                rows = None if memo is None else memo.get(key)
                if rows is None:
                    with session_factory() as session:
                        rows = [
                            (row[0], row[1], row[2])
                            for row in session.execute(
                                text(
                                    # 0.8.63: named, since migration 0160's index of the
                                    # applied matches by track also starts with the status and
                                    # a database without statistics would take that one instead.
                                    "SELECT i.album, i.album_artist, COUNT(*) "
                                    "FROM identification_candidates c "
                                    "INDEXED BY ix_candidates_applied_release_group "
                                    "CROSS JOIN inventory_records i NOT INDEXED "
                                    "ON i.id BETWEEN c.inventory_record_id "
                                    "AND c.inventory_record_id "
                                    "WHERE c.status = 'applied' AND c.release_group_id = :group "
                                    "AND i.id != :id AND i.album IS NOT NULL "
                                    "AND i.status NOT IN ('unavailable', 'error') "
                                    "GROUP BY i.album, i.album_artist"
                                ),
                                {"group": release_group_id, "id": inventory_id or -1},
                            ).all()
                        ]
                    if memo is not None:
                        memo[key] = rows
            group_peers: Counter[tuple[str, str]] = Counter()
            for peer_album, peer_artist, count in rows:
                if album_title_key(str(peer_album or "")) == album_title_key(album):
                    group_peers[
                        (clean_spelling(str(peer_album)), clean_spelling(str(peer_artist or "")))
                    ] += int(count)
            if group_peers:
                found = library_album_spelling(
                    album,
                    album_artist,
                    group_peers,
                    source="release_group",
                    keep_billing=keep_billing,
                    release_credit=release_credit,
                    owner_spelling=owner_spelling,
                    own_pick=own_pick,
                )
                if found.source is not None:
                    return found
        peers = cache.get().peers(album, album_artist, excluding=current)

        def one_act(peer: str, own: str) -> bool:
            return same_act(peer, own, same_artist=same_artist)

        return library_album_spelling(
            album,
            album_artist,
            peers,
            source="album_key",
            keep_billing=keep_billing,
            release_credit=release_credit,
            act_filter=one_act if scope == "same_act" else None,
            owner_spelling=owner_spelling,
            own_pick=own_pick,
        )
    except (SQLAlchemyError, OSError, ValueError):
        return AlbumSpelling(album, album_artist)


class LibraryAlbumSpellingCache:
    """The Library's album spellings read at most every :data:`CACHE_SECONDS` (thread-safe).

    0.7.94 (part A, F3): one read at a time (``application/single_flight``; see
    ``credit_spelling.LibrarySpellingCache``)."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        clock: Callable[[], float] = time.monotonic,
        seconds: float = CACHE_SECONDS,
        background: bool = True,
    ) -> None:
        self._session_factory = session_factory
        self._cache: SingleFlightCache[LibraryAlbumSpellings] = SingleFlightCache(
            # 0.8.37 (part SC, U-01): in a worker process of the shared pool.
            lambda: read_in_worker(
                read_library_album_spellings,
                self._session_factory,
                rows=inventory_rows_estimate(self._session_factory),
            ),
            seconds=seconds,
            clock=clock,
            background=background,
            name="mp3-cleaner-album-spellings",
        )

    def get(self) -> LibraryAlbumSpellings:
        return self._cache.get()

    def invalidate(self) -> None:
        self._cache.invalidate()


# 0.7.94 (part A, F3): the release-group spelling of one track, read 3-5 times while Full Auto
# decides it (66 ms each in a measured library), memoised for the batch: (release group, the track's
# inventory id) -> the peers' (album, album artist, count) rows.
_RELEASE_GROUP_MEMO: ContextVar[dict[tuple[str, int], list[tuple[Any, Any, Any]]] | None] = (
    ContextVar("mp3_cleaner_release_group_spellings", default=None)
)


@contextmanager
def release_group_memo() -> Iterator[None]:
    """Memoise the release-group spelling rows for the duration (a Full Auto batch)."""

    token = _RELEASE_GROUP_MEMO.set({})
    try:
        yield
    finally:
        _RELEASE_GROUP_MEMO.reset(token)


__all__ = [
    "CACHE_SECONDS",
    "RULE_ALPHABET",
    "RULE_AUTHORITY",
    "RULE_BILLING",
    "RULE_LIBRARY_MAJORITY",
    "RULE_OVERRIDE",
    "RULE_PREFERRED",
    "AlbumSpelling",
    "LibraryAlbumSpellingCache",
    "LibraryAlbumSpellings",
    "converged_album_spelling",
    "library_album_spelling",
    "musicbrainz_same_artist",
    "owner_order_spelling",
    "owner_spelling_order",
    "related_acts",
    "release_group_memo",
    "same_act",
]
