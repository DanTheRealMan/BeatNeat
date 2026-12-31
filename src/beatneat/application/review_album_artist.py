"""Resolve the same album artist for Review comparisons, Apply and Full Auto."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.album_spelling import (
    RULE_OVERRIDE,
    STEP_RULES,
    LibraryAlbumSpellingCache,
    LibraryAlbumSpellings,
    ReleaseGroupSpellings,
    converged_album_spelling,
    musicbrainz_same_artist,
    owner_order_spelling,
    owner_spelling_order,
)
from beatneat.application.artist_alphabet import (
    AuthorityKeys,
    alphabet_credit,
    alphabet_names,
    authority_keys,
    could_convert,
    for_candidate,
    in_full_auto,
    written_artist,
)
from beatneat.application.artist_alphabet import preferred_spellings as alphabet_preferred
from beatneat.application.credit_spelling import (
    LibraryArtistSpellings,
    LibrarySpellingCache,
    chosen_credit,
    converged_credit,
    credit_from_file_name,
    plain_album_artist,
)
from beatneat.application.metadata_comparison import (
    keep_file_display_spelling,
    metadata_change_proposed,
    metadata_values_differ,
    repair_lookalike_punctuation,
    with_file_spelling,
)
from beatneat.application.release_album_credit import credit_names, is_joint_credit
from beatneat.application.release_identity import (
    CandidateReleaseDocument,
    candidate_artist_album_release,
    candidate_is_various_artists_release,
    candidate_joint_album_credit,
    candidate_release_album_credit,
    candidate_release_documents,
)
from beatneat.application.review_rows import (
    album_artist_kept_with_artist,
    charity_ensemble_uses_various_artists,
)
from beatneat.application.review_spellings import review_spelling_sources
from beatneat.application.single_flight import SpellingSource
from beatneat.db import artist_alphabet as saved_alphabet
from beatneat.db.artist_name_repository import (
    ArtistNameAuthorityStore,
    AuthorityEntry,
    RecordedArtistSpellings,
)
from beatneat.db.identification_repository import ArtistAliasIndex, IdentificationWorkRepository
from beatneat.db.models import IdentificationCandidateModel
from beatneat.domain.album_title import album_title_key, base_album_title
from beatneat.domain.artist_credit import artist_credit_for_policy, primary_artist_credit
from beatneat.domain.artist_names import (
    ChosenSpelling,
    OwnPicks,
    PreferredSpellings,
    artist_spelling_key,
    chosen_spelling,
    clean_spelling,
)
from beatneat.domain.artist_names import is_multi_valued as is_multi_valued_artist
from beatneat.domain.curation_rules import preferred_spellings
from beatneat.domain.identification import (
    MANUAL_VALUES_PROVIDER,
    WRITTEN_TWIN_PROVIDER,
    CandidateRecord,
)
from beatneat.domain.various_artists import VARIOUS_ARTISTS_TITLE, is_various_artists_name

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from beatneat.application.review_spellings import ReviewSpellingSnapshot
    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory
    from beatneat.db.models import InventoryRecordModel
    from beatneat.db.repositories import InventoryRecord
    from beatneat.db.review_queue_values import QueueCandidateValues, QueueInventoryValues
    from beatneat.db.review_repository import CandidateReleaseContext, ReviewDecisionRecord
    from beatneat.domain.review_release_fields import KeptReleaseValues


@dataclass(frozen=True, slots=True)
class ReviewAlbumArtistEvidence:
    """The local release and spelling evidence used by one Review page or queue range."""

    releases: dict[str, CandidateReleaseDocument]
    authority: RecordedArtistSpellings
    aliases: ArtistAliasIndex
    groups: ReleaseGroupSpellings
    preferred: PreferredSpellings

    @classmethod
    def read(
        cls,
        session: Session,
        settings: UserSettings,
        candidates: Sequence[IdentificationCandidateModel | QueueCandidateValues],
        names: Iterable[str] = (),
    ) -> ReviewAlbumArtistEvidence:
        """``names`` are the rows' artists and album artists, looked up together here; any other
        name is looked up when a rule asks for it."""
        asked = set(names)
        authority = RecordedArtistSpellings(session)
        authority.prepare(artist_spelling_key(name) for name in asked)
        aliases = IdentificationWorkRepository(session).artist_alias_index(provider="musicbrainz")
        aliases.prepare(asked)
        return cls(
            candidate_release_documents(session, candidates),
            authority,
            aliases,
            ReleaseGroupSpellings.read(
                session,
                {group for candidate in candidates if (group := candidate.release_group_id)}
                if settings.approved_album_spelling == "library_majority"
                else set(),
            ),
            # 0.9.8: and below it the names in your alphabet (artist_names_alphabet).
            alphabet_preferred(
                session,
                settings,
                _preferred_artist_spellings(settings.artist_name_preferred_spellings),
                authority=lambda: AuthorityKeys(authority.override_keys(), authority.plex_keys()),
            ),
        )

    def authority_entry(self, key: str) -> AuthorityEntry | None:
        return self.authority.entry(key)

    def recorded_name(self, key: str) -> str | None:
        entry = self.authority_entry(key)
        return None if entry is None else entry.canonical_name

    def own_pick(self, key: str) -> str | None:
        """0.9.10: the spelling you picked for this identity in Artist names."""
        entry = self.authority_entry(key)
        return None if entry is None else entry.own_pick

    def plex_name(self, key: str) -> str | None:
        entry = self.authority_entry(key)
        return None if entry is None or entry.is_override else entry.canonical_name

    def same_provider_artist(self, left: str, right: str) -> bool:
        first = self.aliases.identity(left)
        return first is not None and first == self.aliases.identity(right)

    def musicbrainz_identity(self, name: str) -> str | None:
        identity = self.aliases.identity(name)
        if identity is not None:
            return identity
        entry = self.authority_entry(artist_spelling_key(name))
        return None if entry is None else entry.musicbrainz_artist_id


class ReviewAlbumArtistRules:
    """The album artist rules and their read-only release and Library evidence."""

    _source_session: Session | None = None
    _queue_evidence: ReviewAlbumArtistEvidence | None = None
    _review_artist_spellings: SpellingSource[LibraryArtistSpellings] | None = None
    _review_album_spellings: SpellingSource[LibraryAlbumSpellings] | None = None

    def __init__(
        self,
        session_factory: SessionFactory,
        settings: Callable[[], UserSettings],
        *,
        artist_cache: LibrarySpellingCache | None = None,
        album_cache: LibraryAlbumSpellingCache | None = None,
        source_session: Session | None = None,
        queue_evidence: ReviewAlbumArtistEvidence | None = None,
        indexed_spellings: bool = False,
        shared_spellings: ReviewSpellingSnapshot | None = None,
        spelling_credits: set[str] | None = None,
        spelling_albums: set[str] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self._album_artist_settings = settings
        if source_session is not None and artist_cache is None and album_cache is None:
            self._review_artist_spellings, self._review_album_spellings = review_spelling_sources(
                source_session,
                indexed=indexed_spellings,
                shared=shared_spellings,
                credits=spelling_credits,
                album_titles=spelling_albums,
            )
        else:
            self._library_spellings = artist_cache or LibrarySpellingCache(session_factory)
            self._library_albums = album_cache or LibraryAlbumSpellingCache(session_factory)
        self._source_session = source_session
        self._queue_evidence = queue_evidence
        self._projected_album_artists: dict[tuple[object, ...], str | None] = {}
        self._projected_artist_spellings: dict[tuple[object, ...], str | None] = {}
        self._album_convergence: dict[tuple[object, ...], tuple[str | None, str | None]] = {}
        self._owner_album_spellings: dict[tuple[object, ...], tuple[str, str] | None] = {}

    def _release_document(self, candidate_id: str) -> CandidateReleaseDocument | None:
        evidence = self._queue_evidence
        return None if evidence is None else evidence.releases.get(candidate_id)

    def _settings(self) -> UserSettings:
        return self._album_artist_settings()

    @contextmanager
    def _album_artist_session(self) -> Iterator[Session]:
        if self._source_session is not None:
            yield self._source_session
        else:
            with self.session_factory() as session:
                yield session

    def _candidate_artist_ids(self, candidate_id: str | None) -> frozenset[str]:
        """0.9.8: the MusicBrainz artists of a candidate's credit (read once per candidate; empty
        when unknown or unreadable)."""

        if not candidate_id:
            return frozenset()
        known: dict[str, frozenset[str]] | None = getattr(self, "_candidate_ids", None)
        if known is None:
            known = {}
            self._candidate_ids = known
        if candidate_id not in known:
            try:
                with self._album_artist_session() as session:
                    found = saved_alphabet.candidate_artist_ids(session, candidate_id)
            except (SQLAlchemyError, OSError, ValueError):
                found = frozenset()
            if len(known) > 4096:
                known.clear()
            known[candidate_id] = found
        return known[candidate_id]

    def _candidate_spellings(
        self,
        spellings: PreferredSpellings,
        artist_ids: Callable[[], Iterable[str]] | None,
        value: str | None = None,
    ) -> PreferredSpellings:
        """0.9.8: ``spellings`` with the names in your alphabet of the candidate's artists only
        (``artist_ids``; none known: no name converts). ``value``: narrowed only when a name in
        it could convert, so the candidate's artists are read only then."""

        if not spellings.alphabet or (value is not None and not could_convert(value, spellings)):
            return spellings
        names = alphabet_names(self.session_factory, self._settings())
        return for_candidate(spellings, artist_ids, None if names is None else names.merges)

    def _converged_artist_spelling(
        self,
        value: str | None,
        *,
        current: tuple[str | None, str | None] | None = None,
        file_name_credit: bool = False,
        alphabet: bool = True,
        artist_ids: Callable[[], Iterable[str]] | None = None,
    ) -> str | None:
        """``value``, or its identity's recorded canonical spelling when they fold equal (0.7.46).

        The artist-name authority (``artist_name_authority``: user overrides and the spellings
        confirmed unifications wrote) holds one exact spelling per identity
        (``artist_spelling_key``: look-alikes, case, typography, "The", "&"/"and", spacing).
        A different identity, a multi-valued tag or an identity without a recorded spelling
        keeps ``value``. The folded comparison still decides identity everywhere else.

        0.7.90 (part B, ``approved_credit_spelling`` ``library``, the default): an identity
        without a recorded spelling takes the spelling the Library already uses for it, or for
        the credit without a quoted nickname, without the diacritics a provider dropped, or for
        one of its MusicBrainz aliases (``application/credit_spelling``), so a candidate's
        "Tony Toni Tone" or "Miracles" is written as the Library's "Tony! Toni! Toné!" and "The
        Miracles" and Plex keeps one artist.
        """

        if not value or is_multi_valued_artist(value):
            return value
        # 0.7.90 (ruling af): the band's preferred spelling ("98°" for "98 Degrees") first. 0.9.8:
        # then the name in your alphabet (artist_names_alphabet) of the candidate's own artists
        # (``artist_ids``), which ``alphabet`` False leaves out (Full Auto's value without the
        # conversion). 0.9.10: your own pick before both (``chosen_spelling``).
        spellings = (
            self._candidate_spellings(self._preferred_spellings(), artist_ids, value)
            if alphabet
            else _preferred_artist_spellings(self._settings().artist_name_preferred_spellings)
        )
        key = (value, current, file_name_credit, alphabet, spellings.alphabet)
        if self._queue_evidence is not None and key in self._projected_artist_spellings:
            return self._projected_artist_spellings[key]
        chosen = self._chosen_spelling(value, spellings)
        if chosen is not None:
            return chosen.name
        value = alphabet_credit(value, spellings) if alphabet else value
        result = converged_credit(
            value,
            session_factory=self.session_factory,
            cache=self._review_artist_spellings or self._library_spellings,
            use_library=self._settings().approved_credit_spelling == "library",
            current=current,
            # 0.7.91 (ruling bd): a name the release credits stays that name.
            keep_credited_names=self._settings().album_choice_credited_name == "credited_name",
            # 0.7.92 (review group 38): a file-name credit takes the Library's spelling.
            file_name_credit=file_name_credit,
            # 0.7.95 (ruling cg): an act the release bills by a shorter name keeps that billing.
            keep_billing=self._settings().artist_name_release_billing == "release_credit",
            recorded_name=None
            if self._queue_evidence is None
            else self._queue_evidence.recorded_name,
            known_aliases=None
            if self._queue_evidence is None
            else self._queue_evidence.aliases.aliases,
        )
        if self._queue_evidence is not None and len(self._projected_artist_spellings) < 32768:
            self._projected_artist_spellings[key] = result
        return result

    def _chosen_spelling(
        self, value: str | None, spellings: PreferredSpellings
    ) -> ChosenSpelling | None:
        """0.9.10: ``credit_spelling.chosen_credit`` with your picks (the queue's evidence, or
        the authority itself)."""

        return chosen_credit(value, spellings, self._picks())

    def _candidate_release_group(self, candidate_id: str) -> str | None:
        """The MusicBrainz release group of one candidate (0.7.91), or None."""

        document = self._release_document(candidate_id)
        if document is not None:
            return document.candidate.release_group_id or None
        try:
            with self._album_artist_session() as session:
                candidate = session.get(IdentificationCandidateModel, candidate_id)
                found = None if candidate is None else candidate.release_group_id
        except (SQLAlchemyError, OSError, ValueError):
            return None
        return found if isinstance(found, str) and found else None

    def _converged_album_spelling(
        self,
        album: str | None,
        album_artist: str | None,
        *,
        release_group_id: str | None,
        inventory_id: int | None,
        current: tuple[str | None, str | None],
        release_credit: str | None = None,
        trace: list[dict[str, Any]] | None = None,
        spellings: PreferredSpellings | None = None,
    ) -> tuple[str | None, str | None]:
        """0.7.91 (``approved_album_spelling`` ``library_majority``): the album title and album
        artist the Library's other copies of the same album use (``application/album_spelling``);
        ``as_researched`` writes them as they are. ``release_credit`` (0.7.95, ruling cg): the
        release's own album credit, when known.

        0.7.97 part A: the album artist converges only within one act
        (``album_artist_convergence_scope`` = ``same_act``: the same spelling, or a related name
        tied by the release group or the same MusicBrainz artist) and to the preferred spelling
        order (``album_artist_convergence_spelling`` = ``owner_order``), never to another act
        whose album shares the title; ``trace`` records a change with its rule. 0.9.8:
        ``spellings`` are the preferred spellings the order reads (the candidate's names in your
        alphabet only; without them in Full Auto when the artist keeps its own alphabet); None:
        the preferred spellings without any name in your alphabet."""

        settings = self._settings()
        if settings.approved_album_spelling != "library_majority":
            return album, album_artist
        cache = self._review_album_spellings or getattr(self, "_library_albums", None)
        if cache is None:
            return album, album_artist
        order = spellings if spellings is not None else self._plain_spellings()
        evidence = self._queue_evidence
        groups = None if evidence is None else evidence.groups
        key: tuple[object, ...] | None = None
        if groups is not None and trace is None:
            group = release_group_id if release_group_id in groups.groups else None
            own = groups.records.get((group, inventory_id), 0) if group and inventory_id else 0
            album_key = album_title_key(album)
            group_copy = (
                (current, own) if own and album_title_key(current[0]) == album_key else None
            )
            current_album = clean_spelling(current[0])
            library_copy = (
                (current_album, clean_spelling(current[1]))
                if album_title_key(current_album) == album_key
                else None
            )
            # An unrelated current album cannot subtract a copy from either group of peers.
            key = (
                album,
                album_artist,
                group,
                group_copy,
                library_copy,
                release_credit,
                order.alphabet,
            )
            if key in self._album_convergence:
                return self._album_convergence[key]
        keep_billing = settings.artist_name_release_billing == "release_credit"
        found = converged_album_spelling(
            album,
            album_artist,
            session_factory=self.session_factory,
            cache=cache,
            release_group_id=release_group_id,
            inventory_id=inventory_id,
            current=current,
            # 0.7.95 (ruling cg): the release's own billing stays (Nilsson Schmilsson).
            keep_billing=keep_billing,
            release_credit=release_credit,
            scope=settings.album_artist_convergence_scope,
            group_spellings=groups,
            same_artist=self._same_musicbrainz_artist,
            owner_spelling=(
                self._owner_spelling(release_credit, keep_billing=keep_billing, spellings=order)
                if settings.album_artist_convergence_spelling == "owner_order"
                else None
            ),
            own_pick=self._own_pick,
        )
        if found.album_artist != album_artist:
            _trace_change(
                trace,
                f"album_spelling: {found.rule or found.source or 'library'}",
                album_artist,
                found.album_artist,
            )
        result = found.album, found.album_artist
        if key is not None and len(self._album_convergence) < 32_768:
            self._album_convergence[key] = result
        return result

    def _same_musicbrainz_artist(self, left: str, right: str) -> bool:
        """0.7.97 part A: two names belong to one MusicBrainz artist
        (``album_spelling.musicbrainz_same_artist``)."""

        evidence = self._queue_evidence
        if evidence is not None:
            first = evidence.musicbrainz_identity(left)
            return first is not None and first == evidence.musicbrainz_identity(right)
        return musicbrainz_same_artist(self.session_factory)(left, right)

    def _own_pick(self, value: str, spellings: Sequence[str]) -> tuple[str, str] | None:
        """0.9.10: the spelling you picked for this act, with its rule; None: you picked none."""

        chosen = chosen_spelling(
            [key for name in (value, *spellings) if (key := artist_spelling_key(name))],
            picks=self._picks(),
            preferred=self._plain_spellings(),
        )
        return (chosen.name, RULE_OVERRIDE) if chosen and chosen.step == "own_pick" else None

    def _picks(self) -> OwnPicks:
        evidence = self._queue_evidence
        return (
            ArtistNameAuthorityStore(self.session_factory).own_pick
            if evidence is None
            else evidence.own_pick
        )

    def _plain_spellings(self) -> PreferredSpellings:
        """0.9.8: the band's preferred spellings without any name in your alphabet."""

        return self._preferred_spellings().only_artists(())

    def _owner_spelling(
        self,
        release_credit: str | None,
        *,
        keep_billing: bool,
        spellings: PreferredSpellings | None = None,
    ) -> Callable[[str, Sequence[str]], tuple[str, str] | None]:
        """0.7.97 part A: the owner's order over one act's spellings
        (``album_spelling.owner_spelling_order``): your own pick, the preferred spelling, the name
        in your alphabet, the release's billing, the recorded Plex name."""

        evidence = self._queue_evidence
        if evidence is not None:
            preferred = spellings if spellings is not None else self._plain_spellings()

            def choose(value: str, candidates: Sequence[str]) -> tuple[str, str] | None:
                key = (value, tuple(candidates), release_credit, keep_billing, preferred.alphabet)
                if key in self._owner_album_spellings:
                    return self._owner_album_spellings[key]
                result = owner_order_spelling(
                    value,
                    candidates,
                    preferred=preferred,
                    override=evidence.own_pick,
                    authority=evidence.plex_name,
                    release_credit=release_credit,
                    keep_billing=keep_billing,
                )
                if len(self._owner_album_spellings) < 32_768:
                    self._owner_album_spellings[key] = result
                return result

            return choose

        return owner_spelling_order(
            self.session_factory,
            preferred=spellings if spellings is not None else self._plain_spellings(),
            release_credit=release_credit,
            keep_billing=keep_billing,
        )

    def _various_artists_release(self, candidate_id: str, current_album_artist: str | None) -> bool:
        """0.7.92 (review group 38): the candidate's release is a soundtrack or compilation
        credited to Various Artists (``candidate_is_various_artists_release``); False when it
        cannot be read."""

        try:
            with self._album_artist_session() as session:
                return candidate_is_various_artists_release(
                    session,
                    candidate_id,
                    current_album_artist=current_album_artist,
                    document=self._release_document(candidate_id),
                )
        except (OSError, RuntimeError, ValueError, SQLAlchemyError):
            return False

    def _joint_album_credit(self, candidate_id: str | None) -> str | None:
        """0.7.95 (ruling cj; ``album_artist_joint_album = joint_credit``): the joint
        credit of the candidate's joint album (``candidate_joint_album_credit``), else None."""

        if candidate_id is None or self._settings().album_artist_joint_album != "joint_credit":
            return None
        try:
            with self._album_artist_session() as session:
                return candidate_joint_album_credit(
                    session, candidate_id, document=self._release_document(candidate_id)
                )
        except (OSError, RuntimeError, ValueError, SQLAlchemyError):
            return None

    def _artist_album_release(self, candidate_id: str) -> tuple[str | None, str] | None:
        """0.7.96 (follow-up f finding 4): the candidate's release credit and title when its
        release is the act's own album, EP or single (``candidate_artist_album_release``); None
        when it is not or cannot be read."""

        try:
            with self._album_artist_session() as session:
                return candidate_artist_album_release(
                    session, candidate_id, document=self._release_document(candidate_id)
                )
        except (OSError, RuntimeError, ValueError, SQLAlchemyError):
            return None

    def _release_album_credit(self, candidate_id: str) -> str | None:
        """0.7.94 (A7): the candidate's artist-album release credit for a joint track credit
        (``candidate_release_album_credit``); None when it cannot be read."""

        try:
            with self._album_artist_session() as session:
                return candidate_release_album_credit(
                    session, candidate_id, document=self._release_document(candidate_id)
                )
        except (OSError, RuntimeError, ValueError, SQLAlchemyError):
            return None

    def _known_spellings(self) -> LibraryArtistSpellings | None:
        """The Library's artist spellings (0.7.91, ruling bn), or None when unreadable."""

        cache = self._review_artist_spellings or getattr(self, "_library_spellings", None)
        if cache is None:
            return None
        try:
            return cast(LibraryArtistSpellings, cache.get())
        except (SQLAlchemyError, OSError, ValueError):
            return None

    def _candidate_ids_reader(self, candidate_id: str | None) -> Callable[[], Iterable[str]] | None:
        """0.9.8: reads the candidate's MusicBrainz artists when a name could convert."""

        if not candidate_id:
            return None
        return lambda: self._candidate_artist_ids(candidate_id)

    def _artist_kept_original(
        self, artist: str | None, artist_ids: Callable[[], Iterable[str]] | None
    ) -> bool:
        """0.9.8: Full Auto kept the approved artist in its own alphabet although it has a name
        in yours (the song had nothing else to write in it)."""

        if not artist or not in_full_auto() or not self._settings().artist_names_alphabet:
            return False
        spellings = self._candidate_spellings(self._preferred_spellings(), artist_ids, artist)
        key = artist_spelling_key(artist)
        return spellings.from_alphabet(artist) and key in spellings.remap

    def _full_auto_album_artist(
        self,
        artist: str | None,
        current_album_artist: str | None,
        plain: str | None,
        converted: str | None,
        artist_ids: Callable[[], Iterable[str]] | None,
    ) -> str | None:
        """0.9.8: the album artist Full Auto writes: in its own alphabet while the artist stays
        in its own, in yours when the artist is written in yours, else only when the album
        artist changes anyway (``written_artist``)."""

        if self._artist_kept_original(artist, artist_ids):
            return plain
        spellings = self._candidate_spellings(self._preferred_spellings(), artist_ids, artist)
        if artist and spellings.from_alphabet(artist):
            return converted
        return written_artist(current_album_artist, plain, converted)

    def artist_reapproval(
        self, decision: ReviewDecisionRecord, current_artist: str | None
    ) -> str | None:
        """0.9.10: why an approval is made again before it is written, or None.

        An approval holds the exact values that are written. One recorded while the band's list
        came before your own pick (until 0.9.9), or before you picked the spelling, can hold the
        list's spelling of an artist you spell another way: it is never written so. An artist the
        file or the proposal itself spells like that was no choice of the list and stays."""

        approved = decision.proposed_artist
        listed = _preferred_artist_spellings(self._settings().artist_name_preferred_spellings)
        if (
            "artist" in (decision.keep_current_text_fields or ())
            or approved == current_artist
            or listed.spelling(approved) != approved
        ):
            return None
        chosen = self._chosen_spelling(approved, listed)
        if chosen is None or chosen.name == approved:
            return None
        with self._album_artist_session() as session:
            candidate = session.get(IdentificationCandidateModel, decision.candidate_id)
            proposed = None if candidate is None else candidate.artist
        settings = self._settings()
        if proposed is not None and approved in (
            proposed,
            artist_credit_for_policy(
                proposed, settings.featured_artist_policy, settings.featured_artist_join_style
            ),
        ):
            return None
        return (
            f'This approval says "{approved}", but you picked "{chosen.name}" for this artist in '
            "Artist names. Undo the approval, then approve the track again."
        )

    def _preferred_spellings(self) -> PreferredSpellings:
        """0.7.90 (ruling af): ``artist_name_preferred_spellings``."""

        if self._queue_evidence is not None:
            return self._queue_evidence.preferred
        settings = self._settings()
        # 0.9.8: and below it the names in your alphabet (artist_names_alphabet).
        return alphabet_preferred(
            self.session_factory,
            settings,
            _preferred_artist_spellings(settings.artist_name_preferred_spellings),
            authority=authority_keys(self.session_factory),
        )

    def _decision_album_artist(
        self,
        *,
        current_artist: str | None,
        current_album_artist: str | None,
        decision_album: str | None,
        researched: CandidateReleaseContext | None,
        artist: str | None,
        lock_artist: bool = False,
        lock_album: bool = False,
        finish: bool = True,
        featured_credit: str | None = None,
        allow_fallback: bool = True,
        candidate_id: str | None = None,
        trace: list[dict[str, Any]] | None = None,
    ) -> tuple[str | None, bool]:
        """The album artist an approved decision writes, and whether its album is kept.

        0.7.97 part A (``manual_value_convergence`` = ``write_as_given``, the
        default): a reviewer's own album artist (a ``manual-values`` candidate:
        ``review.approve_values``, a values decision, a tranche values or ``frames_only`` row)
        is written as given, whether the approval keeps the album or not: no credit spelling,
        plain name or album convergence replaces it (an approved "The Go-Go's" is never
        written as the Library's "Go-Go's"). ``trace`` collects each step that changed
        the value (``rule``, ``from``, ``to``) for the preview's ``value_convergence``.

        0.7.92 (review group 38): with ``candidate_id``, a candidate without a researched album
        artist whose release is a soundtrack or compilation credited to Various Artists
        (``_various_artists_release``) writes Various Artists, never the performer.

        0.7.77 (group-30 fix f, ``album_artist_featured_credit=primary_artist``; ``featured_credit``
        overrides the setting): an album artist that follows the written artist, or that research
        or a byte-identical twin carried, is its primary act without a featured or "with" guest
        ("Louis Armstrong Feat. The Commanders" -> "Louis Armstrong"); a reviewer's own album-artist
        value (``review.approve_values``) is written as it stands.

        ``finish=False`` leaves out the look-alike repair and the canonical spelling, which a
        write adds to whatever it writes: the value an approval chose, for a change check.

        The one rule of the Apply manifest (0.7.73: shared with Full Auto's change check,
        ``_planned_album_artist``). A kept album (a Review lock, or an approval that kept the
        current album instead of the researched one) keeps an album artist of its own; a
        researched or reviewer-supplied album artist (a soundtrack or compilation original,
        0.7.8; ``review.approve_values``) is written as it stands, in the file's spelling when
        research only drops its diacritics (0.7.25); otherwise the album artist follows the
        written artist.
        """

        researched_album = None if researched is None else researched.album
        # An approval that kept the current album (Review lock or a Full Auto confident-field
        # approval) records the current album instead of the researched one.
        album_locked = lock_album or bool(
            researched_album
            # The file's spelling of the researched album is that album (0.7.25).
            and metadata_change_proposed(decision_album, researched_album)
        )
        given = _reviewer_album_artist(researched)
        if given is not None and self._settings().manual_value_convergence == "write_as_given":
            # 0.7.97 part A: the reviewer's album artist as given (the look-alike
            # repair every approval applies to its title, artist and album aside).
            return (repair_lookalike_punctuation(given) if finish else given), album_locked
        featured = (
            featured_credit
            if featured_credit is not None
            else self._settings().album_artist_featured_credit
        )
        album_artist = current_album_artist
        if allow_fallback:
            album_artist = _approved_album_artist(
                current_artist=current_artist,
                current_album_artist=current_album_artist,
                artist=artist,
                album_locked=album_locked,
                featured_credit=featured,
            )
        settings = self._settings()
        if (
            not album_locked
            and (researched is None or not researched.album_artist)
            and charity_ensemble_uses_various_artists(
                artist,
                policy=settings.album_choice_charity_ensemble,
                additional_names=settings.album_choice_charity_ensemble_names,
            )
        ):
            # 0.7.90 (ruling ag): a charity ensemble's recording keeps album artist Various
            # Artists (USA for Africa "We Are the World"), also for research saved before it.
            album_artist = VARIOUS_ARTISTS_TITLE
        if (
            not album_locked
            and (researched is None or not researched.album_artist)
            and candidate_id is not None
            and self._various_artists_release(candidate_id, current_album_artist)
        ):
            # 0.7.92 (review group 38, Animal House: Otis Day and the Knights): the decided
            # release is a soundtrack or compilation credited to Various Artists; a candidate
            # without an album artist no longer writes the performer.
            album_artist = VARIOUS_ARTISTS_TITLE
        joint = (
            self._joint_album_credit(candidate_id)
            if not album_locked and getattr(researched, "provider", None) != MANUAL_VALUES_PROVIDER
            else None
        )
        if joint is not None:
            # 0.7.95 (ruling cj): a joint album's album artist is the whole joint
            # credit ("Diana Ross & The Supremes and The Temptations"): no "with" cut, no plain
            # name (ruling bn: no accompaniment), no Library convergence to one act.
            album_artist = joint
        elif not album_locked and researched is not None and researched.album_artist:
            # A soundtrack or compilation original keeps its own album artist (0.7.8), in the
            # file's spelling when research only drops its diacritics (0.7.25).
            album_artist = _researched_album_artist(
                current_album_artist=current_album_artist,
                artist=artist,
                researched=researched.album_artist,
                featured_credit=(
                    "as_credited"
                    if getattr(researched, "provider", None) == MANUAL_VALUES_PROVIDER
                    else featured
                ),
            )
        if (
            album_artist is not None
            and joint is None
            and not album_locked
            and candidate_id is not None
            and settings.album_artist_joint_track_credit == "release_credit"
            and getattr(researched, "provider", None) != MANUAL_VALUES_PROVIDER
            and is_joint_credit(album_artist)
        ):
            # 0.7.94 part B, A7: an artist album's album artist is the release's
            # own credit, the track's joint credit staying the track artist (Queen for Hot
            # Space, "Under Pressure" by Queen & David Bowie); research saved before 0.7.94
            # carries no such album artist, so the stored release credit decides here too.
            credit = self._release_album_credit(candidate_id)
            if credit is not None and artist_spelling_key(credit) in {
                artist_spelling_key(name) for name in credit_names(album_artist)
            }:
                album_artist = credit
        if (
            album_artist is not None
            and joint is None
            and candidate_id is not None
            and is_various_artists_name(album_artist)
            and settings.album_artist_various_on_artist_album == "release_credit"
            and getattr(researched, "provider", None) != MANUAL_VALUES_PROVIDER
        ):
            # 0.7.96 part A, follow-up f finding 4: the approved candidate's release
            # is the act's own album (Louisiana Red's Hot Sauce) while the album artist kept the
            # compilation rip's "Various Artists": the release credits the act, so its credit
            # (else the written artist's act) is the album artist, when the written album is
            # that release.
            found = self._artist_album_release(candidate_id)
            if found is not None:
                credit, title = found
                written = album_title_key(base_album_title(decision_album or ""))
                released = album_title_key(base_album_title(title or researched_album or ""))
                if written and written in {
                    released,
                    album_title_key(base_album_title(researched_album or "")),
                }:
                    album_artist = credit or _approved_album_artist(
                        current_artist=current_artist,
                        current_album_artist=None,
                        artist=artist,
                        album_locked=False,
                        featured_credit=featured,
                    )
        if (
            album_artist is not None
            and joint is None
            and not album_locked
            and settings.album_artist_accompaniment_credit == "plain_name"
            and getattr(researched, "provider", None) != MANUAL_VALUES_PROVIDER
        ):
            # 0.7.91 (ruling bn): the act's plain name, without the orchestra or accompaniment
            # credit ("Neil Sedaka", not "Neil Sedaka with Stan Applebaum and His Orchestra"). A
            # reviewer's own value stands. 0.7.95 (ruling cj): a joint album's credit is no
            # accompaniment.
            plain = plain_album_artist(album_artist, spellings=self._known_spellings())
            _trace_change(
                trace, "plain_name (album_artist_accompaniment_credit)", album_artist, plain
            )
            album_artist = plain
        if album_artist_kept_with_artist(
            artist_kept=lock_artist,
            album_kept=album_locked,
            artist=artist,
            current_album_artist=current_album_artist,
            proposed_album_artist=album_artist,
        ):
            return current_album_artist, album_locked
        if album_artist is not None and finish:
            # The approval repaired the title, artist and album it keeps; the album artist it
            # does not record is repaired here, so a written file keeps no filename-safe
            # look-alike ("Sammy Davis Jr<U+2024>"), which Plex shows literally (0.7.20).
            album_artist = repair_lookalike_punctuation(album_artist)
            if not (lock_artist or lock_album):
                # 0.7.46: the album artist converges to the identity's canonical spelling too
                # (Plex files albums by the exact album-artist string).
                ids = self._candidate_ids_reader(candidate_id)
                spelled = self._converged_artist_spelling(
                    album_artist, current=(current_album_artist, current_artist), artist_ids=ids
                )
                if in_full_auto() and self._settings().artist_names_alphabet:
                    # 0.9.8: Full Auto converts a name only in a song it writes anyway, and the
                    # album artist follows the artist, so the two never mix alphabets.
                    plain = self._converged_artist_spelling(
                        album_artist,
                        current=(current_album_artist, current_artist),
                        alphabet=False,
                    )
                    if plain != spelled:
                        spelled = self._full_auto_album_artist(
                            artist, current_album_artist, plain, spelled, ids
                        )
                if trace is not None and album_artist != spelled:
                    chosen = self._chosen_spelling(album_artist, self._preferred_spellings())
                    _trace_change(
                        trace,
                        "credit_spelling (approved_credit_spelling)"
                        if chosen is None
                        else STEP_RULES[chosen.step],
                        album_artist,
                        spelled,
                    )
                album_artist = spelled
        return album_artist, album_locked

    def approval_artist(
        self,
        inventory: InventoryRecordModel | QueueInventoryValues,
        candidate: CandidateRecord | IdentificationCandidateModel | QueueCandidateValues,
        artist: str | None,
    ) -> str | None:
        """0.9.10: ``artist`` in the spelling an approval of ``candidate`` records. Review shows
        it, and an approval of several tracks records what Review shows."""

        return self._converged_artist_spelling(
            artist,
            current=(inventory.album_artist, inventory.artist),
            file_name_credit=credit_from_file_name(
                candidate.provider, candidate.artist, Path(inventory.path)
            ),
            artist_ids=self._candidate_ids_reader(candidate.id),
        )

    def preview_album_artist_keeps(
        self,
        inventory: InventoryRecordModel,
        candidate: CandidateRecord,
        researched: CandidateReleaseContext,
    ) -> dict[str, str | None]:
        """Plan the Album artist for each Keep combination on a single open Review card."""
        settings = self._settings()
        spelling = settings.write_display_only_spelling
        artist: str | None = candidate.artist
        album = candidate.album
        if candidate.provider != WRITTEN_TWIN_PROVIDER:
            artist = self.approval_artist(
                inventory, candidate, with_file_spelling(inventory.artist, artist, credit=True)
            )
            album = with_file_spelling(
                inventory.album, album, plain_punctuation=settings.research_punctuation == "plain"
            )
        artist = keep_file_display_spelling(inventory.artist, artist, spelling) or artist
        choices: dict[str, str | None] = {}
        for key, keep_album, keep_artist in (
            ("album", True, False),
            ("artist", False, True),
            ("both", True, True),
        ):
            decision_album = inventory.album if keep_album else album
            written, _, _ = self.plan_album_artist(
                inventory=inventory,
                decision_album=decision_album,
                album=keep_file_display_spelling(
                    inventory.album, decision_album or inventory.album, spelling
                ),
                researched=researched,
                artist=inventory.artist if keep_artist else artist,
                lock_album=keep_album,
                lock_artist=keep_artist,
                candidate_id=candidate.id,
                report_convergence=False,
            )
            choices[key] = keep_file_display_spelling(inventory.album_artist, written, spelling)
        return choices

    def projected_album_artist(
        self,
        inventory: InventoryRecordModel | QueueInventoryValues,
        candidate: IdentificationCandidateModel | QueueCandidateValues,
        *,
        researched: CandidateReleaseContext | None,
        album: str | None,
        artist: str | None,
        lock_album: bool,
        lock_artist: bool,
        kept_release: KeptReleaseValues,
        allow_fallback: bool,
    ) -> str | None:
        """Use the same plan for rows with the same effective album and artist evidence."""

        if "album_artist" in kept_release:
            return kept_release["album_artist"]
        evidence = self._queue_evidence
        document = self._release_document(candidate.id)
        key: tuple[object, ...] | None = None
        if evidence is not None and document is not None:
            group = candidate.release_group_id
            if group not in evidence.groups.groups:
                group = None
            own_group_copies = evidence.groups.records.get((group, inventory.id), 0) if group else 0
            key = (
                inventory.artist,
                inventory.album_artist,
                inventory.album,
                artist,
                album,
                candidate.album,
                candidate.album_artist,
                candidate.provider,
                group,
                own_group_copies,
                lock_artist,
                lock_album,
                allow_fallback,
                document.album_artist_key(),
            )
            if key in self._projected_album_artists:
                return self._projected_album_artists[key]
        planned, _, _ = self.plan_album_artist(
            inventory=inventory,
            decision_album=album,
            album=album or inventory.album,
            researched=researched,
            artist=artist,
            lock_artist=lock_artist,
            lock_album=lock_album,
            candidate_id=candidate.id,
            report_convergence=False,
            allow_fallback=allow_fallback,
        )
        if key is not None and len(self._projected_album_artists) < 32_768:
            self._projected_album_artists[key] = planned
        return planned

    def plan_album_artist(
        self,
        *,
        inventory: InventoryRecord | InventoryRecordModel | QueueInventoryValues,
        decision_album: str | None,
        album: str | None,
        researched: CandidateReleaseContext | None,
        artist: str | None,
        lock_artist: bool,
        lock_album: bool,
        candidate_id: str,
        kept_release: KeptReleaseValues | None = None,
        report_convergence: bool = True,
        allow_fallback: bool = True,
    ) -> tuple[str | None, bool, dict[str, Any] | None]:
        """The album artist an Apply manifest writes, whether its album is kept, and how the
        value converged (0.7.97 part A: shared by the manifest and Full Auto's planned value,
        which until 0.7.97 left out the album convergence and so did not name the value Apply
        wrote).

        ``value_convergence`` (``None`` when nothing changed the approval's value):
        ``{"album_artist": {"approved", "written", "rule", "steps"}}``; for a reviewer's own value
        under ``manual_value_convergence`` = ``record_substitution`` it adds ``substituted``.
        """

        settings = self._settings()
        trace: list[dict[str, Any]] | None = [] if report_convergence else None
        approved = None
        if report_convergence:
            approved, _locked = self._decision_album_artist(
                current_artist=inventory.artist,
                current_album_artist=inventory.album_artist,
                decision_album=decision_album,
                researched=researched,
                artist=artist,
                lock_artist=lock_artist,
                lock_album=lock_album,
                finish=False,
                allow_fallback=allow_fallback,
                candidate_id=candidate_id,
            )
        album_artist, album_locked = self._decision_album_artist(
            current_artist=inventory.artist,
            current_album_artist=inventory.album_artist,
            decision_album=decision_album,
            researched=researched,
            artist=artist,
            lock_artist=lock_artist,
            lock_album=lock_album,
            candidate_id=candidate_id,
            allow_fallback=allow_fallback,
            trace=trace,
        )
        given = _reviewer_album_artist(researched)
        as_given = given is not None and settings.manual_value_convergence == "write_as_given"
        if (
            not as_given
            and not (lock_album or album_locked or lock_artist)
            and (album_artist is None or album_artist != self._joint_album_credit(candidate_id))
        ):
            # 0.7.91 (approved_album_spelling): the album artist the Library's other copies of
            # the same album already use, so Plex keeps one album. The album title converged
            # when the approval was recorded (``_approval_values``): Apply writes exactly the
            # approved title, as the transaction's durable authority requires. 0.7.95 (ruling
            # cj): a joint album's credit never converges to one act's spelling. 0.7.97 part A:
            # within one act and in the preferred spelling order; a reviewer's own value is
            # written as given (manual_value_convergence).
            ids = self._candidate_ids_reader(candidate_id)
            _album, album_artist = self._converged_album_spelling(
                album,
                album_artist,
                release_group_id=self._candidate_release_group(candidate_id),
                inventory_id=inventory.id,
                current=(inventory.album, inventory.album_artist),
                # 0.7.95 (ruling cg): the release's own credit proves a first-name billing.
                release_credit=self._release_album_credit(candidate_id),
                trace=trace,
                # 0.9.8: the candidate's names in your alphabet; none in Full Auto while the
                # artist keeps its own alphabet.
                spellings=self._plain_spellings()
                if self._artist_kept_original(artist, ids)
                else self._candidate_spellings(self._preferred_spellings(), ids, album_artist),
            )
            if (
                album_artist is not None
                and settings.album_artist_accompaniment_credit == "plain_name"
                and getattr(researched, "provider", None) != MANUAL_VALUES_PROVIDER
            ):
                # 0.7.92 (review group 38): the Library's spelling of the album never brings
                # back an orchestra credit ruling bn removed.
                plain = plain_album_artist(album_artist, spellings=self._known_spellings())
                _trace_change(
                    trace, "plain_name (album_artist_accompaniment_credit)", album_artist, plain
                )
                album_artist = plain
        if kept_release is not None and "album_artist" in kept_release:
            return kept_release["album_artist"], album_locked, None
        # A new pick can reach the album credit through either artist or album
        # convergence. It cannot change just half of an already approved credit.
        if (
            artist
            and album_artist
            and artist != album_artist
            and not (as_given or lock_artist or lock_album or album_locked)
            and (key := artist_spelling_key(artist))
            and key == artist_spelling_key(album_artist)
            and self._own_pick(artist, ()) is not None
        ):
            _trace_change(trace, "approved_artist", album_artist, artist)
            album_artist = artist
        convergence: dict[str, Any] | None = None
        steps = [step for step in trace or () if step.get("from") != step.get("to")]
        if steps and metadata_values_differ(approved, album_artist):
            entry: dict[str, Any] = {
                "approved": approved,
                "written": album_artist,
                "rule": steps[-1]["rule"],
                "steps": steps,
            }
            if given is not None:
                # manual_value_convergence = record_substitution: the reviewer's own value was
                # replaced by the write's convergence (P3-11, follow-up i finding 3: Chicago).
                entry["substituted"] = True
            convergence = {"album_artist": entry}
        return album_artist, album_locked, convergence


@lru_cache(maxsize=32)
def _preferred_artist_spellings(settings_value: str) -> PreferredSpellings:
    return PreferredSpellings.of(preferred_spellings(settings_value))


def _reviewer_album_artist(researched: object) -> str | None:
    """0.7.97 part A: the album artist a reviewer gave (a ``manual-values``
    candidate's), whitespace normalized; None for any other candidate or none given."""

    if researched is None or getattr(researched, "provider", None) != MANUAL_VALUES_PROVIDER:
        return None
    value = getattr(researched, "album_artist", None)
    clean = " ".join(str(value).split()) if value else ""
    return clean or None


def _trace_change(
    trace: list[dict[str, Any]] | None, rule: str, before: str | None, after: str | None
) -> None:
    """0.7.97 part A: record one convergence step that changed a value."""

    if trace is None or before == after:
        return
    trace.append({"rule": rule, "from": before, "to": after})


def _approved_album_artist(
    *,
    current_artist: str | None,
    current_album_artist: str | None,
    artist: str | None,
    album_locked: bool,
    featured_credit: str = "primary_artist",
) -> str | None:
    """Album Artist follows the written artist unless a kept album belongs to someone else.

    A kept compilation ("Various Artists" on "Now That's What I Call Music! 34") is not
    re-credited to one track's artist, which would split it into a one-track album. An album
    artist that mirrored the old artist follows the correction, and a changed album always
    takes the written artist. 0.7.77 (``album_artist_featured_credit``): the written artist's
    primary act, without a featured or "with" guest, unless ``featured_credit`` is
    "as_credited".
    """

    if album_locked and current_album_artist and not metadata_values_differ(current_artist, artist):
        return current_album_artist
    kept = (current_album_artist or "").strip()
    if album_locked and kept and metadata_values_differ(kept, current_artist):
        return kept
    if artist and featured_credit == "primary_artist":
        return primary_artist_credit(artist)
    return artist


def _researched_album_artist(
    *,
    current_album_artist: str | None,
    artist: str | None,
    researched: str | None,
    featured_credit: str = "primary_artist",
) -> str | None:
    """A researched album artist, spelled as the file (or the written artist) spells it when
    research only drops its diacritics (0.7.25) or its edge punctuation (0.7.26). 0.7.77: its
    primary act without a featured or "with" guest unless ``featured_credit`` is
    "as_credited"."""

    if researched and featured_credit == "primary_artist":
        researched = primary_artist_credit(researched)
    return with_file_spelling(
        artist,
        with_file_spelling(current_album_artist, researched, credit=True),
        credit=True,
    )
