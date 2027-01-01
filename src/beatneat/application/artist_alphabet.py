"""Artist names in your own alphabet: the one rule every route reads (0.9.8).

With ``artist_names_alphabet`` on, a name written in an alphabet you don't read
(``artist_names_alphabet_scripts``) is written as its artist's primary MusicBrainz alias for the
first language of ``artist_names_alphabet_languages`` that has one. The rule is a set of
*preferred spellings* (``domain/artist_names.PreferredSpellings.with_alphabet``) below the band's
own list and your choices, so every route that already follows preferred spellings follows it:

- Library > Artist names (``automation/artist_name_operations``): the canonical spelling of each
  artist, so one confirmed unification converts a whole artist (all its files, Rename, Plex);
- approvals (``application/review_album_artist``, the service and the desktop): new songs;
- the spelling audits (approved contradictions, spelling splits): they never propose the old
  spelling back;
- the Plex check and the "same act" comparisons: "Tikhiy Lis" and "Тихий Лис" are one artist.

Where it stands against Plex's spelling is :func:`domain.artist_alphabet.alphabet_before_plex`.

A pair converts one MusicBrainz artist only. The library's evidence decides which pairs stand
(``domain/artist_alphabet.guard_pairs``): research of the files, the names confirmed conversions
wrote and, in Artist names, Plex's agent matches. An approval converts a name only when the
pair's artist is one of the candidate's MusicBrainz artists (:func:`for_candidate`).

Full Auto converts an artist value only when it writes that value anyway
(:func:`full_auto_alphabet`, :func:`written_artist`), and the album artist follows the artist:
it never writes a song, or a field, only to convert a name, and never mixes two alphabets.

The names come from saved MusicBrainz answers only (``db/artist_alphabet``); nothing here looks
anything up. ``automation/artist_alphabet_operations`` counts and, after your confirmation, looks
up the artists that still need it.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field, replace
from functools import partial
from threading import Lock
from typing import Any, Final

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import gui_yield
from beatneat.application.artist_names import (
    ArtistNameModel,
    IdentityAnalysis,
    LibrarySpellings,
    ResearchEvidence,
    VariantPlan,
)
from beatneat.config import UserSettings
from beatneat.db import artist_alphabet as saved
from beatneat.db.artist_alphabet import ConvertedName
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.artist_alphabet import (
    AlphabetPair,
    AlphabetPairs,
    ArtistAliases,
    NameEvidence,
    alphabet_before_plex,
    blocking_files,
    build_pairs,
    forget_same_artists,
    guard_pairs,
    is_readable,
    musicbrainz_artist_url,
    parse_languages,
    parse_scripts,
    remember_same_artists,
)
from beatneat.domain.artist_names import (
    ArtistField,
    CanonicalDecision,
    PlexArtistItem,
    PreferredSpellings,
    artist_spelling_key,
    clean_spelling,
    is_multi_valued,
    split_featured_credit,
)

# The Artist names audit's filter of the artists written in another alphabet than yours.
ALPHABET_CLASS: Final = "alphabet"
_CACHE_SECONDS: Final = 2.0
_CACHE: dict[tuple[str, str], tuple[float, tuple[object, ...], AlphabetNames]] = {}
# The merged preferred spellings of the cached names (2 seconds), and an approval's narrowing of
# them to its candidate's artists.
_MERGED: dict[tuple[object, ...], tuple[float, PreferredSpellings]] = {}
_NARROWED: dict[tuple[int, frozenset[str]], PreferredSpellings] = {}
_LOCK = Lock()
_FULL_AUTO: ContextVar[bool] = ContextVar("artist_alphabet_full_auto", default=False)


@dataclass(frozen=True, slots=True)
class AlphabetChoice:
    """The three settings, read once."""

    enabled: bool
    languages: tuple[str, ...]
    scripts: frozenset[str]

    @classmethod
    def of(cls, settings: UserSettings) -> AlphabetChoice:
        return cls(
            enabled=bool(settings.artist_names_alphabet),
            languages=parse_languages(settings.artist_names_alphabet_languages),
            scripts=parse_scripts(settings.artist_names_alphabet_scripts),
        )

    def digest(self) -> str:
        document = [self.enabled, list(self.languages), sorted(self.scripts)]
        return hashlib.sha256(json.dumps(document).encode()).hexdigest()[:24]

    def readable(self, value: str | None) -> bool:
        return is_readable(value, self.scripts)


@dataclass(frozen=True, slots=True)
class AlphabetNames:
    """The names that are written in your alphabet, from saved MusicBrainz answers."""

    choice: AlphabetChoice
    pairs: AlphabetPairs
    looked_up: frozenset[str]
    artists: Mapping[str, ArtistAliases]
    # Library names research tied to a looked-up artist (name -> artist ID).
    library_names: Mapping[str, str] = field(default_factory=dict)
    # Artists MusicBrainz merged into another (old ID -> new ID).
    merges: Mapping[str, str] = field(default_factory=dict)

    def pair_for(self, value: str | None) -> AlphabetPair | None:
        return self.pairs.pair_for(value)

    def spelling_pairs(self) -> list[tuple[str, str]]:
        return [(pair.original, pair.name) for pair in self.pairs.pairs]

    def pair_ids(self) -> dict[str, str]:
        return {artist_spelling_key(pair.original): pair.artist_id for pair in self.pairs.pairs}

    def guarded(self, evidence: NameEvidence) -> AlphabetNames:
        """These names with only the pairs ``evidence`` allows (``guard_pairs``)."""

        return replace(self, pairs=guard_pairs(self.pairs, evidence))

    def preferred(
        self,
        user: PreferredSpellings,
        *,
        overrides: Iterable[str] = (),
        plex_keys: Iterable[str] = (),
    ) -> PreferredSpellings:
        """``user`` (the band's list) and, below it, the names in your alphabet. An artist you
        chose a spelling for (``overrides``) keeps it. With "Plex first"
        (:func:`alphabet_before_plex` False) an artist whose spelling Plex decided keeps it."""

        keep = () if alphabet_before_plex() else tuple(plex_keys)
        return user.with_alphabet(
            self.spelling_pairs(), keep=keep, overridden=overrides, ids=self.pair_ids()
        )

    def same_artist(self, left: str | None, right: str | None) -> bool:
        """``left`` and ``right`` are one artist written in two alphabets."""

        if not left or not right:
            return False
        for first, second in ((left, right), (right, left)):
            pair = self.pair_for(first)
            if pair is not None and artist_spelling_key(pair.name) == artist_spelling_key(second):
                return True
        return False

    def summary(self) -> dict[str, Any]:
        return {
            "enabled": self.choice.enabled,
            "languages": list(self.choice.languages),
            "artists_looked_up": len(self.looked_up),
            "names_in_your_alphabet": len(self.pairs.pairs),
            "artists_without_a_name": len(self.pairs.without_name),
            "names_kept_for_two_artists": len(self.pairs.ambiguous),
            "names_kept_for_another_artist": sum(
                status == "name_taken" for status in self.pairs.refused.values()
            ),
        }

    def without_name(self) -> list[dict[str, Any]]:
        """The looked-up artists MusicBrainz names in none of your languages, with the page
        where anyone can add the alias."""

        return [
            {
                "artist_id": artist_id,
                "name": artist.name if (artist := self.artists.get(artist_id)) else None,
                "musicbrainz_url": musicbrainz_artist_url(artist_id),
            }
            for artist_id in sorted(self.pairs.without_name)
        ]


def names_from(
    choice: AlphabetChoice,
    artists: Mapping[str, ArtistAliases],
    library_names: Mapping[str, str],
    evidence: NameEvidence | None = None,
) -> AlphabetNames:
    """The pairs of these saved answers: each artist's own names at MusicBrainz and the library
    names research tied to it, only those ``evidence`` allows when given (pure)."""

    names_by_artist: dict[str, list[str]] = {
        artist_id: list(artist.names()) for artist_id, artist in artists.items()
    }
    for name, artist_id in library_names.items():
        if artist_id in names_by_artist:
            names_by_artist[artist_id].append(name)
    pairs = build_pairs(
        names_by_artist, artists, languages=choice.languages, scripts=choice.scripts
    )
    if evidence is not None:
        pairs = guard_pairs(pairs, evidence)
    return AlphabetNames(
        choice=choice,
        pairs=pairs,
        looked_up=frozenset(artists),
        artists=dict(artists),
        library_names=dict(library_names),
        merges={
            artist_id: artist.merged_into
            for artist_id, artist in artists.items()
            if artist.merged_into
        },
    )


def evidence_keys(
    values: Iterable[str], choice: AlphabetChoice, artists: Mapping[str, ArtistAliases]
) -> set[str]:
    """The spelling keys a pair can stand on: the library's names outside your alphabets and
    every name the saved artists carry (a name in your alphabet included)."""

    keys = {artist_spelling_key(value) for value in values if not choice.readable(value)}
    keys |= {artist_spelling_key(name) for artist in artists.values() for name in artist.names()}
    return keys


def name_evidence(
    library: LibrarySpellings,
    research: ResearchEvidence,
    *,
    converted: Mapping[str, ConvertedName] | None = None,
    plex_items: Sequence[PlexArtistItem] = (),
    keys: Container[str] | None = None,
) -> NameEvidence:
    """What the library proves about its names, file by file (only ``keys`` when given): each
    file's research under any name, the files confirmed conversions wrote, and Plex's agent
    matches (pure). A file nothing proves marks its name ``unproven``."""

    matched: dict[str, set[str]] = {}
    for value, counts in research.by_value.items():
        key = artist_spelling_key(value)
        if key and (keys is None or key in keys):
            matched.setdefault(key, set()).update(counts)
    proof: dict[str, set[str]] = {}
    files: dict[str, dict[str, list[Any]]] = {}
    spelled: dict[str, str] = {}
    written = converted or {}
    for row in library.rows:
        gui_yield.pause_for_gui()
        researched = research.row_ids.get(row.record_id)
        seen: set[str] = set()
        for spelling in (row.artist, row.album_artist):
            if not spelling:
                continue
            key = spelled.get(spelling, "")
            if spelling not in spelled:
                key = spelled[spelling] = artist_spelling_key(spelling)
            if not key or key in seen or (keys is not None and key not in keys):
                continue
            seen.add(key)
            ids: set[str] = set()
            if researched:
                ids.add(researched)
            if (name := written.get(key)) is not None and name.wrote(
                row.record_id, partial(normalize_path, row.path)
            ):
                ids.add(name.artist_id)
            found = proof.setdefault(key, set())
            found.update(ids)
            by_artist = files.setdefault(key, {})
            for artist_id in ids or {""}:
                entry = by_artist.setdefault(artist_id, [0, []])
                entry[0] += 1
                if len(entry[1]) < 10:
                    entry[1].append(row.path)
    plex: dict[str, set[str]] = {}
    for item in plex_items:
        if item.agent_guid and item.title:
            plex.setdefault(artist_spelling_key(item.title), set()).add(item.agent_guid)
    return NameEvidence(
        matched={key: frozenset(ids) for key, ids in matched.items()},
        proof={key: frozenset(ids) for key, ids in proof.items()},
        unproven=frozenset(key for key, by_artist in files.items() if "" in by_artist),
        plex={key: frozenset(ids) for key, ids in plex.items()},
        files={
            key: {artist: (count, tuple(paths)) for artist, (count, paths) in by_artist.items()}
            for key, by_artist in files.items()
        },
    )


def _database_key(source: sessionmaker[Session] | Session) -> str:
    if isinstance(source, Session):
        bind: Any = source.get_bind()
        return f"session:{getattr(bind, 'url', None)}"
    bound = getattr(source, "kw", {}).get("bind")
    return f"{id(source)}:{getattr(bound, 'url', None)}"


def alphabet_names(
    source: sessionmaker[Session] | Session, settings: UserSettings
) -> AlphabetNames | None:
    """The names in your alphabet, or ``None`` while the setting is off (no read at all).

    ``source`` is a session factory or an open session (left open). Read once and kept; a new
    or expired saved answer is seen within two seconds. Never raises for a database it cannot
    read: no name is then converted."""

    if not settings.artist_names_alphabet:
        # Off: no two names are one artist any more.
        forget_same_artists()
        return None
    try:
        choice = AlphabetChoice.of(settings)
    except ValueError:
        return None
    cache_key = (_database_key(source), choice.digest())
    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(cache_key)
    if cached is not None and cached[0] > now:
        return cached[2]
    try:
        if isinstance(source, Session):
            mark, names = _read_names(source, choice, cached)
        else:
            with source() as session:
                mark, names = _read_names(session, choice, cached)
    except (SQLAlchemyError, OSError, ValueError):
        return None
    remember_same_artists(names.pairs.pairs)
    with _LOCK:
        _CACHE[cache_key] = (now + _CACHE_SECONDS, mark, names)
    return names


def _read_names(
    session: Session,
    choice: AlphabetChoice,
    cached: tuple[float, tuple[object, ...], AlphabetNames] | None,
) -> tuple[tuple[object, ...], AlphabetNames]:
    mark = saved.watermark(session)
    if cached is not None and cached[1] == mark:
        return mark, cached[2]
    names = names_from(
        choice,
        saved.read_alias_entries(session),
        saved.read_library_names(session),
        saved.read_name_evidence(session),
    )
    return mark, names


def invalidate_alphabet_names() -> None:
    """Forget the kept names (after a lookup saved new answers, and in tests)."""

    with _LOCK:
        _CACHE.clear()
        _MERGED.clear()
        _NARROWED.clear()
    forget_same_artists()


def preferred_spellings(
    session_factory: sessionmaker[Session] | Session,
    settings: UserSettings,
    user: PreferredSpellings,
    *,
    authority: Callable[[], AuthorityKeys] | None = None,
) -> PreferredSpellings:
    """``user`` (the band's list) and the names in your alphabet below it; ``user`` itself while
    the setting is off. ``authority`` gives the identities with your own spelling and those whose
    spelling Plex decided (:func:`authority_keys`); read only while names are converted."""

    names = alphabet_names(session_factory, settings)
    if names is None or not names.pairs.pairs:
        return user
    # Kept two seconds, like the names: the authority is read once, not on every call.
    cache_key = (_database_key(session_factory), id(names), json.dumps(user.digest()))
    now = time.monotonic()
    with _LOCK:
        cached = _MERGED.get(cache_key)
    if cached is not None and cached[0] > now:
        return cached[1]
    keys = authority() if authority is not None else AuthorityKeys()
    merged = names.preferred(user, overrides=keys.overrides, plex_keys=keys.plex)
    with _LOCK:
        if len(_MERGED) > 64:
            _MERGED.clear()
        _MERGED[cache_key] = (now + _CACHE_SECONDS, merged)
    return merged


def for_candidate(
    preferred: PreferredSpellings,
    artist_ids: Callable[[], Iterable[str]] | Iterable[str] | None,
    merges: Mapping[str, str] | None = None,
) -> PreferredSpellings:
    """``preferred`` with the names in your alphabet of the candidate's MusicBrainz artists only
    (``artist_ids``: read only when a name could change; None: no artist is known, so no name
    is converted). An artist MusicBrainz merged into a candidate's artist counts as it."""

    if not preferred.alphabet:
        return preferred
    found = artist_ids() if callable(artist_ids) else artist_ids
    ids = frozenset(found or ())
    if merges:
        ids |= {old for old, new in merges.items() if new in ids}
    cache_key = (id(preferred), ids)
    with _LOCK:
        narrowed = _NARROWED.get(cache_key)
    if narrowed is not None:
        return narrowed
    narrowed = preferred.only_artists(ids)
    with _LOCK:
        if len(_NARROWED) > 256:
            _NARROWED.clear()
        # Keyed by the merged spellings' identity, which the merged cache keeps alive.
        _NARROWED[cache_key] = narrowed
    return narrowed


@dataclass(frozen=True, slots=True)
class AuthorityKeys:
    """The identities you chose a spelling for, and those whose spelling Plex decided."""

    overrides: frozenset[str] = frozenset()
    plex: frozenset[str] = frozenset()

    @classmethod
    def of(cls, entries: Iterable[Any]) -> AuthorityKeys:
        overrides: set[str] = set()
        plex: set[str] = set()
        for entry in entries:
            if entry.source == "user_override":
                overrides.add(entry.spelling_key)
            elif entry.source == "plex":
                plex.add(entry.spelling_key)
        return cls(frozenset(overrides), frozenset(plex))


def authority_keys(session_factory: sessionmaker[Session]) -> Callable[[], AuthorityKeys]:
    """The artist-name authority's keys (read on call; nothing on a read failure)."""

    def read() -> AuthorityKeys:
        try:
            with session_factory() as session:
                rows = session.connection().exec_driver_sql(
                    "SELECT spelling_key, source FROM artist_name_authority "
                    "WHERE source IN ('user_override', 'plex')"
                )
                overrides: set[str] = set()
                plex: set[str] = set()
                for key, source in rows:
                    (overrides if source == "user_override" else plex).add(str(key))
        except (SQLAlchemyError, OSError, ValueError):
            return AuthorityKeys()
        return AuthorityKeys(frozenset(overrides), frozenset(plex))

    return read


def alphabet_credit(value: str | None, preferred: PreferredSpellings) -> str | None:
    """``value`` with each act a name in your alphabet stands for written in it: the whole
    credit ("Тихий Лис" -> "Tikhiy Lis"), or the primary act and the guest of a featured
    credit ("Тихий Лис feat. Белая Сова" -> "Tikhiy Lis feat. Belaya Sova"); the join and any
    other act stay exactly as they are. A joint credit ("A & B") is one act of its own and stays
    unless it has its own name."""

    text = clean_spelling(value)
    if not text or not preferred.alphabet:
        return value
    if preferred.from_alphabet(text):
        return preferred.spelling(text) or value
    credit = split_featured_credit(text)
    if credit is None:
        return value
    result = text
    if preferred.from_alphabet(credit.primary) and result.startswith(credit.primary):
        named = preferred.spelling(credit.primary) or credit.primary
        result = named + result[len(credit.primary) :]
    if preferred.from_alphabet(credit.guest):
        named = preferred.spelling(credit.guest) or credit.guest
        index = result.rfind(credit.guest)
        if index >= 0:
            result = result[:index] + named + result[index + len(credit.guest) :]
    return result if result != text else value


def could_convert(value: str | None, preferred: PreferredSpellings) -> bool:
    """Whether a name in your alphabet could change ``value`` (the whole credit or one act)."""

    return bool(preferred.alphabet) and (
        preferred.from_alphabet(value) or alphabet_credit(value, preferred) != value
    )


# -- Full Auto -----------------------------------------------------------------------------------


def enter_full_auto() -> Token[bool]:
    """From here on (one Full Auto track), a name is converted only in an artist value the write
    changes anyway; :func:`leave_full_auto` with the token ends it."""

    return _FULL_AUTO.set(True)


def leave_full_auto(token: Token[bool]) -> None:
    _FULL_AUTO.reset(token)


@contextmanager
def full_auto_alphabet() -> Iterator[None]:
    """:func:`enter_full_auto` for one block."""

    token = enter_full_auto()
    try:
        yield
    finally:
        leave_full_auto(token)


def in_full_auto() -> bool:
    return _FULL_AUTO.get()


def written_artist(current: str | None, plain: str | None, converted: str | None) -> str | None:
    """The artist value an approval writes: ``converted`` (in your alphabet), except within Full
    Auto when the value without the conversion (``plain``) is exactly the file's own: then the
    file keeps it, and nothing is written for the alphabet alone. A file already in your
    alphabet keeps that name, so Full Auto never writes the old name back."""

    if not in_full_auto() or converted == plain:
        return converted
    current_value = clean_spelling(current)
    if current_value and current_value == clean_spelling(converted):
        return converted
    if current_value and current_value == clean_spelling(plain):
        return plain
    return converted


# -- what to look up ------------------------------------------------------------------------------


def library_names_to_look_up(
    spellings: Iterable[str],
    research_ids: Mapping[str, Mapping[str, int]],
    unique_artist: Callable[[str], str | None],
    choice: AlphabetChoice,
) -> dict[str, str]:
    """Each library name outside your alphabets and the one MusicBrainz artist it is proven to
    be: research of its files (one artist only: research naming two artists for it proves
    nothing), else the alias graph's one artist. A featured credit counts its primary act."""

    found: dict[str, str] = {}
    for value in spellings:
        clean = clean_spelling(value)
        if not clean or is_multi_valued(clean) or choice.readable(clean):
            continue
        credit = split_featured_credit(clean)
        name = clean_spelling(credit.primary) if credit is not None else clean
        if not name or choice.readable(name) or name in found:
            continue
        counts = research_ids.get(name) or research_ids.get(clean) or {}
        if len(counts) > 1:
            continue
        artist_id = next(iter(counts), None) or unique_artist(name)
        if artist_id:
            found[name] = artist_id
    return found


def restore_plans(
    library: LibrarySpellings,
    converted: Mapping[str, ConvertedName],
    research: ResearchEvidence | None = None,
) -> dict[int, dict[ArtistField, VariantPlan]]:
    """While the setting is off: the files a confirmed conversion wrote that still hold the
    written name, and the original name each field goes back to (pure). No other file, even one
    of the same name, is planned; nor is one whose research names another artist."""

    plans: dict[int, dict[ArtistField, VariantPlan]] = {}
    if not converted:
        return plans
    # Only the spellings whose key a conversion wrote (each spelling's key computed once).
    written = {
        value: key
        for value in {*library.counts["artist"], *library.counts["album_artist"]}
        if (key := artist_spelling_key(value)) in converted
    }
    for row in library.rows:
        gui_yield.pause_for_gui()
        if row.artist not in written and row.album_artist not in written:
            continue
        researched = None if research is None else research.row_ids.get(row.record_id)
        values: tuple[tuple[ArtistField, str | None], ...] = (
            ("artist", row.artist),
            ("album_artist", row.album_artist),
        )
        for field_name, value in values:
            name = converted.get(written[value]) if value in written else None
            if (
                name is None
                or not name.original
                or not value
                or (researched is not None and researched != name.artist_id)
                or not name.wrote(row.record_id, partial(normalize_path, row.path))
            ):
                continue
            plans.setdefault(row.record_id, {})[field_name] = VariantPlan(
                field=field_name,
                value=value,
                files=1,
                target=name.original,
                variant_class="auto",
                kinds=("alphabet",),
                identity_key=artist_spelling_key(name.original),
            )
    return plans


def add_restores(
    model: ArtistNameModel, plans: Mapping[int, Mapping[ArtistField, VariantPlan]]
) -> None:
    """Offer ``plans`` (:func:`restore_plans`) in ``model`` (in place): each original name's
    identity lists exactly those files, as a change to the artist's own MusicBrainz name."""

    model.restore = {record_id: dict(fields) for record_id, fields in plans.items()}
    counts: dict[tuple[str, ArtistField, str], tuple[VariantPlan, int]] = {}
    rows: dict[str, set[int]] = {}
    for record_id, fields in plans.items():
        for field_name, plan in fields.items():
            slot = (plan.identity_key, field_name, plan.value)
            known = counts.get(slot)
            counts[slot] = (plan, 1 if known is None else known[1] + 1)
            rows.setdefault(plan.identity_key, set()).add(record_id)
    for (key, field_name, value), (plan, files) in sorted(counts.items()):
        identity = model.identities.get(key)
        if identity is None:
            identity = model.identities[key] = IdentityAnalysis(
                key=key,
                decision=CanonicalDecision(
                    canonical=plan.target,
                    source="musicbrainz",
                    status="ok",
                    alternatives={"alphabet": value},
                ),
                spellings=Counter(),
                field_counts={"artist": Counter(), "album_artist": Counter()},
            )
        identity.variants = [
            variant
            for variant in identity.variants
            if (variant.field, variant.value) != (field_name, value)
        ]
        identity.variants.append(replace(plan, files=files))
        identity.alphabet = {
            "status": "restore",
            "message": ALPHABET_STATUS["restore"],
            "name": value,
            "original": plan.target,
            "artist_id": None,
            "language": None,
        }
    for key, found in rows.items():
        identity = model.identities[key]
        identity.distinct_files = max(identity.distinct_files, len(found))
        changes = dict(identity.distinct_changes)
        changes["auto"] = changes.get("auto", 0) + len(found)
        changes["executable"] = changes.get("executable", 0) + len(found)
        identity.distinct_changes = changes


# -- the Artist names page ---------------------------------------------------------------------

# Why an artist written in another alphabet keeps its own name, in plain words.
ALPHABET_STATUS: Final[Mapping[str, str]] = {
    "in_your_alphabet": "Written in your alphabet: MusicBrainz's name for your language.",
    "needs_lookup": "Not looked up yet: look up names in your alphabet.",
    "no_name": "MusicBrainz has no name for this artist in your languages: it stays as it is.",
    "two_artists": "Two MusicBrainz artists use this name: it stays as it is.",
    "name_taken": (
        "Another artist in your library may use the name in your alphabet, or nothing proves "
        "those files are this artist: it stays as it is."
    ),
    "no_artist_id": "No research proves which MusicBrainz artist this is: it stays as it is.",
    "kept": "Kept as it is: another spelling rule decides this artist.",
    "restore": (
        "BeatNeat wrote these songs in your alphabet. With the setting off, they can go back "
        "to the original name."
    ),
}


def describe_alphabet(
    model: ArtistNameModel,
    names: AlphabetNames,
    live: Mapping[str, str],
    evidence: NameEvidence | None = None,
) -> None:
    """Give each artist written in another alphabet its ``alphabet`` account (in place); a
    refused one names the files that keep it (``evidence``)."""

    for identity in model.identities.values():
        gui_yield.pause_for_gui()
        identity.alphabet = _account(identity, names, live, evidence)
        # A personal spelling takes precedence without erasing the proven
        # alternative. Blocked or ambiguous pairs never enter this lookup.
        decision = identity.decision
        if (
            decision.source == "user_override"
            and identity.key in model.preferred.alphabet
            and (pair := names.pair_for(decision.canonical))
            and decision.canonical == pair.original
            and pair.name != pair.original
        ):
            identity.decision = replace(
                decision, alternatives={**decision.alternatives, "alphabet": pair.name}
            )


def _account(
    identity: IdentityAnalysis,
    names: AlphabetNames,
    live: Mapping[str, str],
    evidence: NameEvidence | None = None,
) -> dict[str, Any] | None:
    decision = identity.decision
    if decision.source == "alphabet":
        original = decision.alternatives.get("original")
        pair = names.pair_for(original) or next(
            (match for value in identity.spellings if (match := names.pair_for(value))), None
        )
        return {
            "status": "in_your_alphabet",
            "message": ALPHABET_STATUS["in_your_alphabet"],
            "name": decision.canonical,
            "original": original,
            "artist_id": None if pair is None else pair.artist_id,
            "language": None if pair is None else pair.locale,
        }
    others = [value for value in identity.spellings if not names.choice.readable(value)]
    if not others and names.choice.readable(identity.display_name):
        return None
    original = others[0] if others else identity.display_name
    artist_id = next(
        (
            artist
            for value in (*others, identity.display_name)
            if (artist := live.get(value) or names.library_names.get(value))
        ),
        None,
    )
    refused = names.pairs.refused.get(artist_spelling_key(original))
    if refused is not None:
        status = refused
    elif artist_spelling_key(original) in names.pairs.ambiguous:
        status = "two_artists"
    elif artist_id is None:
        status = "no_artist_id"
    elif artist_id in names.pairs.without_name:
        status = "no_name"
    elif artist_id not in names.looked_up:
        status = "needs_lookup"
    else:
        status = "kept"
    account: dict[str, Any] = {
        "status": status,
        "message": ALPHABET_STATUS[status],
        "name": None,
        "original": original,
        "artist_id": artist_id,
        "language": None,
    }
    if artist_id is not None:
        account["musicbrainz_url"] = musicbrainz_artist_url(artist_id)
    pair = names.pairs.blocked.get(artist_spelling_key(original))
    if refused is not None and pair is not None and evidence is not None:
        # The files that keep the name as it is, so they can be opened and checked.
        count, paths = blocking_files(evidence, pair, refused)
        account["name"] = pair.name
        account["blocking"] = {"files": count, "paths": list(paths)}
    return account


def alphabet_summary(model: ArtistNameModel, names: AlphabetNames) -> dict[str, Any]:
    """The audit's account: counts by status and the artists MusicBrainz names in none of your
    languages (at most 100, each with its page)."""

    counts: dict[str, int] = {}
    for identity in model.identities.values():
        if identity.alphabet is not None:
            status = str(identity.alphabet["status"])
            counts[status] = counts.get(status, 0) + 1
    return {
        **names.summary(),
        "artists_by_status": dict(sorted(counts.items())),
        "needs_lookup": counts.get("needs_lookup", 0),
        "without_name": names.without_name()[:100],
        "order": "before_plex" if alphabet_before_plex() else "plex_first",
    }


__all__ = [
    "ALPHABET_CLASS",
    "ALPHABET_STATUS",
    "AlphabetChoice",
    "AlphabetNames",
    "AuthorityKeys",
    "add_restores",
    "alphabet_credit",
    "alphabet_names",
    "alphabet_summary",
    "authority_keys",
    "could_convert",
    "describe_alphabet",
    "enter_full_auto",
    "evidence_keys",
    "for_candidate",
    "full_auto_alphabet",
    "in_full_auto",
    "invalidate_alphabet_names",
    "leave_full_auto",
    "library_names_to_look_up",
    "name_evidence",
    "names_from",
    "preferred_spellings",
    "restore_plans",
    "written_artist",
]
