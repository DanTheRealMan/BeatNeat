"""Representative cover discovery for tracks whose release has no original cover (0.7.86).

For tracks for which no cover exists, this looks up an image for the cover that is
representative of the song title, album or artist.
:meth:`RepresentativeArtworkService.discover` returns ranked candidates, each typed
representative (never the release's original front), in the kinds the setting
``representative_cover_kinds`` names and in its order (nearest first):

1. ``artist_album``: the act's own album closest in time to the track's date, an album that
   carries the song first (the album the song appeared on later): Deezer's artist albums and
   track search, MusicBrainz's album and EP release groups with their Cover Art Archive fronts;
2. ``artist_photo``: a picture of the performing act: the Wikidata item MusicBrainz links (its
   image, P18, a free-licensed Commons file), Deezer's artist picture, the Discogs artist page's
   images (the stored token);
3. ``keyword_image``: free-licensed Wikimedia Commons images of what the title, album or artist
   names (``domain/cover_keywords``: themes such as Christmas, Easter or a wedding, places, the
   remaining words), filtered by ``representative_cover_license``;
4. ``generated_text_cover``: last, when ``representative_cover_generated`` is on, a locally drawn
   square text cover of the album and artist (``providers/generated_cover``).

Within a kind a candidate at least ``reviewed_cover_min_pixels`` on its short side ranks before
a smaller one; a smaller one is still offered when nothing larger is (the cover size rule).
Each candidate's preview is downloaded (bounded, through the provider's image client and rate
limit) so a reviewer can look at it; a candidate whose preview cannot be read is left
out and counted in its source's outcome. Nothing is written: a representative cover is only ever
embedded through an explicit reviewed pin (``artwork.cover_only``, Full Auto ``artwork_choices``,
a tranche cover pin) or Full Auto's ``automatic_when_none`` choice of the setting
``full_auto_representative_covers`` (default: never automatic).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from time import monotonic
from typing import Any, Final, Literal, Protocol

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkImageGateway,
    ArtworkSourceOutcome,
)
from beatneat.application.artwork_service import _preview_dhash as _preview_dhash
from beatneat.application.release_policy import (
    looks_like_compilation_title,
    looks_like_soundtrack_title,
)
from beatneat.application.show_poster_evidence import (
    ShowPosterQuery,
    commons_poster_license_url,
    eligible_show_posters,
)
from beatneat.domain.cover_keywords import (
    CoverKeywords,
    cover_keywords,
    significant_words,
    themes_of,
)
from beatneat.domain.curation_rules_0794 import film_key
from beatneat.domain.representative_cover import (
    CONTEXT_PREFIX,
    DEFAULT_SEARCHED_KINDS,
    KIND_LABELS,
    SHOW_POSTER_KIND,
    representative_types,
    searched_kinds,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.generated_cover import (
    GENERATED_PROVIDER,
    GENERATED_PROVIDER_NAME,
    GeneratedCoverSpec,
)
from beatneat.providers.http import (
    ObservedCancellation,
    current_limiter_caller,
    tagged_cancellation,
)
from beatneat.providers.presence import ProviderAwayError
from beatneat.providers.representative_sources import (
    DeezerArtistGateway,
    DiscogsArtistImageGateway,
    MusicBrainzArtistGateway,
    MusicBrainzReleaseGroup,
    artist_key,
    year_of,
)
from beatneat.providers.wikimedia import (
    WIKIMEDIA_PROVIDER,
    WIKIMEDIA_PROVIDER_NAME,
    CommonsImage,
    WikimediaCommonsGateway,
    license_allowed,
)

_MAX_PREVIEW_BYTES: Final = 3_000_000
_MAX_PREVIEW_BYTES_TOTAL: Final = 16_000_000
_DEFAULT_SEARCH_SECONDS: Final = 55.0
_PREVIEW_WORKERS: Final = 4
_KIND_LIMITS: Final[dict[str, int]] = {
    "artist_album": 4,
    "artist_photo": 3,
    "keyword_image": 4,
    "generated_text_cover": 1,
    SHOW_POSTER_KIND: 3,
}
_MUSICBRAINZ_GROUPS: Final = 3
# The reviewed-cover pixel tolerance: two previews this close are one picture.
_SAME_PICTURE_BITS: Final = 8
_KEYWORD_QUERIES: Final = 4
_KEYWORD_PER_QUERY: Final = 2
_GENERIC_ACTS: Final = frozenset(
    {"various artists", "various", "va", "unknown artist", "unknown", "soundtrack", "cast"}
)
_RECORD_TYPE_RANK: Final[dict[str, int]] = {"album": 0, "ep": 1, "single": 2, "compile": 3}
# 0.7.90 (part B): what a generated text cover shows (``representative_generated_cover_text``):
# the album (or title) and the act with the year (0.7.86), the act alone (a cover an act's loose
# tracks share), or the album alone with its year.
GENERATED_TEXT_CHOICES: Final = ("album_and_artist", "artist_only", "album_only")
DEFAULT_GENERATED_TEXT: Final = "album_and_artist"
# Titles of collections, which are no album of the act's own era (a live measurement:
# Bob Wills' "100 Golden Greats (Remastered)" and "Legends of Country Music" ranked first).
_COLLECTION_TITLE = re.compile(
    r"(?<![\w'])(?:greatest|greats|best of|very best|the best|hits|collection|anthology|"
    r"essentials?|legends? of|golden|ultimate|definitive|platinum|classics|retrospective|"
    r"treasury|gold|story of|the story|portrait of|introducing|presenting)(?![\w'])",
    re.IGNORECASE,
)
type CandidateSource = Literal[
    "deezer", "musicbrainz", "wikidata", "discogs", "wikimedia", "generated"
]


class ReleaseGroupArtworkGateway(Protocol):
    def release_group_artwork(
        self, release_group_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[CoverArtImage, ...]: ...


class EntityImageGateway(Protocol):
    def entity_image_files(
        self, entity_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[str, ...]: ...


# 0.7.96 part B: the content classes of shows, films and brands (domain/content_class)
# whose same-named music acts are weighed before their albums represent them.
_NON_MUSIC_CLASSES: Final = frozenset(
    {"clip", "sound_bite", "radio_bit", "commercial", "radio_promo", "tv_theme"}
)


@dataclass(frozen=True, slots=True)
class RepresentativePolicy:
    """The settings representative discovery reads (``representative_cover_*``)."""

    kinds: tuple[str, ...] = DEFAULT_SEARCHED_KINDS
    generated: bool = True
    license_filter: str = "free"
    preferred_minimum: int = 300
    # 0.7.95 (ruling ck): representative_cover_tie_in (avoid_tie_in: a film or TV
    # tie-in cover ranks after every other own cover, photo and keyword image, before the
    # generated cover; nearest_first: the 0.7.86 order, tie-ins only labelled).
    tie_in: str = "avoid_tie_in"
    # 0.7.96 part B: "source = keywords" pairs the keyword-image search uses instead
    # of the title's words (representative_cover_keyword_overrides), and whether same-name acts
    # are weighed (representative_cover_same_name_acts: disambiguate, first_match).
    keyword_overrides: str = ""
    same_name_acts: str = "disambiguate"
    show_posters: bool = False

    def __post_init__(self) -> None:
        searched_kinds(self.kinds)
        license_allowed("cc0", self.license_filter)
        if not 0 <= self.preferred_minimum <= 3000:
            raise ValueError("The preferred minimum is 0-3,000 pixels.")

    def ordered_kinds(self) -> tuple[str, ...]:
        return (*self.kinds, *(("generated_text_cover",) if self.generated else ()))


@dataclass(frozen=True, slots=True)
class RepresentativeQuery:
    """The texts a representative cover represents: the reviewer's values or the file's tags."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    date: str | None = None
    # 0.7.90 (part B): what a generated text cover shows (GENERATED_TEXT_CHOICES) and which of
    # the texts above the reviewer passed (``reviewer_values``): theirs win on the cover.
    generated_text: str = DEFAULT_GENERATED_TEXT
    reviewer_fields: frozenset[str] = frozenset()
    # 0.7.96 part B: the caller's keyword-image queries (they replace the title's
    # words), and the content class of non-music content (a show, film or brand: same-name
    # music acts are weighed against it).
    keywords: tuple[str, ...] = ()
    content_class: str | None = None
    allow_show_posters: bool = True

    def __post_init__(self) -> None:
        if len(self.keywords) > 4 or any(
            not isinstance(item, str) or not item.strip() or len(item) > 200
            for item in self.keywords
        ):
            raise ValueError("keywords are 1-4 texts of at most 200 characters.")
        for name in ("title", "artist", "album", "album_artist", "date"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or len(value) > 500):
                raise ValueError(f"A representative cover's {name} is text of at most 500.")
        if not any((self.title, self.artist, self.album, self.album_artist)):
            raise ValueError(
                "A representative cover search needs a title, an artist or an album to represent."
            )
        if self.generated_text not in GENERATED_TEXT_CHOICES:
            raise ValueError("generated_text is one of " + ", ".join(GENERATED_TEXT_CHOICES) + ".")

    def _slot(self, *names: str) -> str | None:
        """The first text of ``names`` the reviewer passed, else the file's first."""

        passed = [name for name in names if name in self.reviewer_fields]
        for name in passed or names:
            value = " ".join(str(getattr(self, name) or "").split())
            if value:
                return value
        return None

    def generated_cover_texts(self) -> tuple[str, str, str | None]:
        """The headline, the artist line and the date of the generated text cover (0.7.90 part
        B): the reviewer's texts first (an ASCII spelling the reviewer passed wins over the
        file's accented tag), the album (else the title) and the album artist (else the
        artist); ``artist_only`` shows the act alone and ``album_only`` the album alone."""

        album = self._slot("album", "title")
        act = self._slot("album_artist", "artist")
        if self.generated_text == "artist_only" and act:
            return act, "", None
        headline = album or act or ""
        if self.generated_text == "album_only":
            return headline, "", self.date
        return headline, (act or "") if album else "", self.date

    @property
    def act(self) -> str | None:
        """The performing act whose albums and pictures represent the track (not "Various")."""

        for value in (self.artist, self.album_artist):
            if value and artist_key(value) not in _GENERIC_ACTS and artist_key(value):
                return value
        return None

    def show(self) -> ShowPosterQuery | None:
        """Use the album's performing act first, including a reviewer's album artist."""
        return ShowPosterQuery.from_album(
            act=self._slot("album_artist", "artist"), album=self.album
        ) or ShowPosterQuery.from_album(act=self.act, album=self.album)

    @property
    def year(self) -> int | None:
        return year_of(self.date)

    def document(self) -> dict[str, str | None]:
        return {
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "album_artist": self.album_artist,
            "date": self.date,
        }

    def context_id(self) -> str:
        """``representative:`` and a digest of the texts: the remembered discovery's context."""

        document: dict[str, Any] = dict(self.document())
        if self.generated_text != DEFAULT_GENERATED_TEXT:
            document["generated_text"] = self.generated_text  # 0.7.90 (part B)
        if self.keywords:
            document["keywords"] = list(self.keywords)  # 0.7.96 part B
        if self.content_class:
            document["content_class"] = self.content_class
        material = json.dumps(document, sort_keys=True, separators=(",", ":"))
        return CONTEXT_PREFIX + hashlib.sha256(material.encode("utf-8")).hexdigest()[:40]


@dataclass(frozen=True, slots=True)
class RepresentativeCandidate:
    """One representative image, its preview and where it came from (never an original)."""

    kind: str
    candidate: ArtworkCandidate
    source: CandidateSource
    reason: str
    title: str | None = None
    year: int | None = None
    query: str | None = None
    license_name: str | None = None
    license_class: str | None = None
    license_url: str | None = None
    author: str | None = None
    attribution: str | None = None
    attribution_required: bool | None = None
    restrictions: str | None = None
    carries_song: bool = False
    same_title: bool = False
    generated: bool = False
    # 0.7.95 (ruling ck): why the cover is a film or TV tie-in, else None.
    tie_in: str | None = None

    @property
    def short_side(self) -> int | None:
        preview = self.candidate.thumbnail
        return None if preview is None else min(preview.width, preview.height)

    def license_document(self) -> dict[str, Any] | None:
        if self.license_name is None and self.license_class is None:
            return None
        return {
            "name": self.license_name,
            "class": self.license_class,
            "url": self.license_url,
            "author": self.author,
            "attribution_required": self.attribution_required,
            "restrictions": self.restrictions,
        }


@dataclass(frozen=True, slots=True)
class RepresentativeDiscovery:
    """Ranked representative candidates of one query, and what each source answered."""

    query: RepresentativeQuery
    keywords: CoverKeywords
    kinds: tuple[str, ...]
    candidates: tuple[RepresentativeCandidate, ...]
    source_outcomes: tuple[ArtworkSourceOutcome, ...] = ()
    elapsed_seconds: float = 0.0

    @property
    def context_id(self) -> str:
        context = self.query.context_id()
        if SHOW_POSTER_KIND in self.kinds:
            digest = hashlib.sha256(f"{context}:show-poster".encode()).hexdigest()
            return CONTEXT_PREFIX + digest[:40]
        return context

    def artwork_discovery(self, context_id: str | None = None) -> ArtworkDiscovery:
        """The candidates as an artwork discovery (remembered for the file, pinned by id)."""

        return ArtworkDiscovery(
            release=None,
            candidates=tuple(item.candidate for item in self.candidates),
            context_id=context_id or self.context_id,
            sources=tuple(dict.fromkeys(outcome.source for outcome in self.source_outcomes))
            or ("Representative covers",),
            source_outcomes=self.source_outcomes,
        )


@dataclass(slots=True)
class _Pending:
    """A candidate before its preview: the image to fetch and what the preview URL is."""

    kind: str
    image: CoverArtImage
    preview_url: str
    source: CandidateSource
    reason: str
    order: tuple[Any, ...]
    extras: dict[str, Any] = field(default_factory=dict)
    preview: ArtworkImageBytes | None = None


class RepresentativeArtworkService:
    """Search the configured sources for representative covers of one track (read-only)."""

    def __init__(
        self,
        *,
        policy: RepresentativePolicy,
        image_clients: Mapping[str, ArtworkImageGateway],
        deezer: DeezerArtistGateway | None = None,
        musicbrainz: MusicBrainzArtistGateway | None = None,
        cover_art: ReleaseGroupArtworkGateway | None = None,
        wikidata: EntityImageGateway | None = None,
        commons: WikimediaCommonsGateway | None = None,
        discogs: DiscogsArtistImageGateway | None = None,
        maximum_search_seconds: float = _DEFAULT_SEARCH_SECONDS,
        monotonic_clock: Callable[[], float] = monotonic,
    ) -> None:
        if not 5.0 <= maximum_search_seconds <= 85.0:
            raise ValueError("Representative cover searches take 5-85 seconds.")
        self._policy = policy
        self._image_clients = dict(image_clients)
        self._deezer = deezer
        self._musicbrainz = musicbrainz
        self._cover_art = cover_art
        self._wikidata = wikidata
        self._commons = commons
        self._discogs = discogs
        self._maximum_search_seconds = maximum_search_seconds
        self._clock = monotonic_clock

    @property
    def policy(self) -> RepresentativePolicy:
        return self._policy

    def discover(
        self,
        query: RepresentativeQuery,
        *,
        kinds: Sequence[str] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> RepresentativeDiscovery:
        """Ranked representative candidates of ``query`` (``kinds``: a subset, else the policy)."""

        # 0.7.90 (part B): its provider requests (in its own threads too) name their caller for
        # the shared rate limiters: the caller's scope (interactive for a single search), else
        # discovery.
        is_cancelled = tagged_cancellation(
            ObservedCancellation(
                is_cancelled if is_cancelled is not None else _not_cancelled,
                getattr(is_cancelled, "observer", None),
                caller=getattr(is_cancelled, "limiter_caller", None) or current_limiter_caller(),
            ),
            "discovery",
        )
        started = self._clock()
        ordered = self._policy.ordered_kinds()
        show = (
            query.show()
            if self._policy.show_posters
            and self._commons is not None
            and query.allow_show_posters
            and (kinds is None or SHOW_POSTER_KIND in kinds)
            else None
        )
        if show is not None:
            ordered = tuple(dict.fromkeys((SHOW_POSTER_KIND, "artist_album", *ordered)))
        if kinds is not None:
            wanted = set(kinds)
            unknown = wanted - set(KIND_LABELS)
            if unknown:
                raise ValueError(
                    f"Unknown representative cover kinds: {', '.join(sorted(unknown))}"
                )
            ordered = tuple(kind for kind in ordered if kind in wanted)
        keywords = self._keywords(query)
        outcomes: dict[str, ArtworkSourceOutcome] = {}

        def outcome(source: str, state: str, summary: str) -> None:
            if state not in {"succeeded", "no_match", "failed", "away"}:
                raise AssertionError(state)
            previous = outcomes.get(source)
            if previous is not None and previous.state == "succeeded" and state != "failed":
                return
            outcomes[source] = ArtworkSourceOutcome(
                source=source,
                state=state,  # type: ignore[arg-type]
                summary=summary[:300],
            )

        searches: dict[str, Callable[[], list[_Pending]]] = {
            "artist_album": lambda: self._artist_albums(query, outcome, is_cancelled),
            "artist_photo": lambda: self._artist_photos(query, outcome, is_cancelled),
            "keyword_image": lambda: self._keyword_images(keywords, outcome, is_cancelled),
        }
        if show is not None:
            # An album fallback is dated by the concert, which can predate the tape's release.
            album_query = replace(
                query,
                title=None,
                album=None,
                artist=show.act,
                album_artist=show.act,
                date=show.date,
            )
            searches["artist_album"] = lambda: self._artist_albums(
                album_query, outcome, is_cancelled
            )
            searches[SHOW_POSTER_KIND] = lambda: self._show_posters(show, outcome, is_cancelled)
        pending: dict[str, list[_Pending]] = {kind: [] for kind in ordered}
        deadline = started + self._maximum_search_seconds
        searched = [kind for kind in ordered if kind in searches]
        if searched:
            with ThreadPoolExecutor(
                max_workers=len(searched), thread_name_prefix="representative-cover"
            ) as pool:
                futures: dict[Future[list[_Pending]], str] = {
                    pool.submit(searches[kind]): kind for kind in searched
                }
                remaining = set(futures)
                while remaining:
                    timeout = deadline - self._clock()
                    if timeout <= 0:
                        break
                    done, remaining = wait(remaining, timeout=timeout, return_when=FIRST_COMPLETED)
                    for future in done:
                        kind = futures[future]
                        try:
                            pending[kind] = future.result()
                        except Exception as exc:  # one kind's failure never ends the search
                            outcome(
                                KIND_LABELS[kind],
                                "failed",
                                f"{type(exc).__name__}: {exc}",
                            )
                for future in remaining:
                    future.cancel()
                    outcome(KIND_LABELS[futures[future]], "failed", "the search time ran out")
        self._fetch_previews(
            [item for kind in searched for item in pending[kind]], outcome, is_cancelled, deadline
        )
        candidates: list[RepresentativeCandidate] = []
        pictures: list[str] = []
        avoid = self._policy.tie_in == "avoid_tie_in"
        _mark_tie_ins(query, [item for kind in searched for item in pending[kind]])
        tie_in_pictures = [
            fingerprint
            for kind in searched
            for item in pending[kind]
            if item.extras.get("tie_in")
            and item.preview is not None
            and (fingerprint := _preview_dhash(item.preview.data)) is not None
        ]
        held: list[_Pending] = []
        for kind in ordered:
            if kind == "generated_text_cover":
                if avoid and held:
                    # Ruling ck: the act's tie-in cover only when nothing else was found,
                    # still before a generated text cover.
                    candidates.extend(_candidate(item) for item in held)
                    held = []
                generated = self._generated(query, outcome)
                if generated is not None:
                    candidates.append(generated)
                continue
            ready = [item for item in pending[kind] if item.preview is not None]
            for item in ready:
                fingerprint = None if item.preview is None else _preview_dhash(item.preview.data)
                if (
                    not item.extras.get("tie_in")
                    and fingerprint is not None
                    and any(
                        _hash_distance(fingerprint, seen) <= _SAME_PICTURE_BITS
                        for seen in tie_in_pictures
                    )
                ):
                    # The tie-in picture at another source (Deezer's artist picture is often
                    # an album's front): the same tie-in.
                    item.extras["tie_in"] = "the same picture as a film or TV tie-in cover"

            minimum = self._policy.preferred_minimum if show is None else 0
            ready.sort(
                key=lambda item: (
                    minimum > 0
                    and item.preview is not None
                    and min(item.preview.width, item.preview.height) < minimum,
                    item.order,
                )
            )
            taken = 0
            for item in _unique_images(ready):
                if taken >= _KIND_LIMITS[kind]:
                    break
                fingerprint = None if item.preview is None else _preview_dhash(item.preview.data)
                if fingerprint is not None and any(
                    _hash_distance(fingerprint, seen) <= _SAME_PICTURE_BITS for seen in pictures
                ):
                    # The same picture at another source or kind (Deezer's artist picture is
                    # often an album's front): offered once, where it ranks first.
                    continue
                if fingerprint is not None:
                    pictures.append(fingerprint)
                if avoid and item.extras.get("tie_in"):
                    held.append(item)
                else:
                    candidates.append(_candidate(item))
                taken += 1
        if held:
            candidates.extend(_candidate(item) for item in held)
        return RepresentativeDiscovery(
            query=query,
            keywords=keywords,
            kinds=ordered,
            candidates=tuple(candidates),
            source_outcomes=tuple(outcomes.values()),
            elapsed_seconds=round(self._clock() - started, 3),
        )

    # -- artist_album ------------------------------------------------------------------------

    def _artist_albums(
        self,
        query: RepresentativeQuery,
        outcome: Callable[[str, str, str], None],
        is_cancelled: Callable[[], bool] | None,
    ) -> list[_Pending]:
        act = query.act
        if act is None:
            outcome("Artist albums", "no_match", "no performing act to search (Various Artists)")
            return []
        target = query.year
        album_key = _title_key(query.album)
        pending: list[_Pending] = []
        if self._deezer is not None:
            refused: str | None = None
            try:
                artist, refused = self.chosen_deezer_artist(query, act, is_cancelled)
                pending.extend(
                    self._deezer_albums(query, act, artist, target, album_key, is_cancelled)
                )
            except ProviderAwayError as exc:
                outcome("Deezer artist", "away", str(exc))
            except Exception as exc:
                outcome("Deezer artist", "failed", f"{type(exc).__name__}: {exc}")
            else:
                outcome(
                    "Deezer artist",
                    "succeeded" if pending else "no_match",
                    refused or f"{len(pending)} album cover(s) of {act}",
                )
        if self._musicbrainz is not None and self._cover_art is not None:
            found: list[_Pending] = []
            try:
                found = self._musicbrainz_albums(act, target, album_key, is_cancelled)
            except Exception as exc:
                outcome("MusicBrainz artist", "failed", f"{type(exc).__name__}: {exc}")
            else:
                outcome(
                    "MusicBrainz artist",
                    "succeeded" if found else "no_match",
                    f"{len(found)} album front(s) of {act} on the Cover Art Archive",
                )
            pending.extend(found)
        # 0.7.95 (ruling ck): the tie-ins are told before collections are dropped, while the
        # soundtracks that name a film or show are still in the list.
        _mark_tie_ins(query, pending)
        # A collection is never the act's own album when one of its own albums is offered.
        if any(not item.extras.get("collection") for item in pending):
            pending = [item for item in pending if not item.extras.get("collection")]
        # One cover per album title: the nearest (Deezer and MusicBrainz often both have it).
        pending.sort(key=lambda item: item.order)
        seen: set[str] = set()
        unique: list[_Pending] = []
        for item in pending:
            key = _title_key(item.extras.get("title"))
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
        return unique[: _KIND_LIMITS["artist_album"] + 2]

    def _keywords(self, query: RepresentativeQuery) -> CoverKeywords:
        """The keyword-image queries: the caller's, else a source's override
        (``representative_cover_keyword_overrides``), else the title's own words."""

        from beatneat.domain.content_class import keywords_for

        chosen = list(query.keywords)
        if not chosen and self._policy.keyword_overrides:
            # A grouping album ("Caddyshack \u2013 Clips") names its source before the dash.
            source = (query.album or "").split(" \u2013 ")[0].strip() or None
            override = keywords_for(
                self._policy.keyword_overrides,
                query.artist,
                query.album_artist,
                query.album,
                source,
                query.title,
            )
            if override:
                chosen = [override]
        found = cover_keywords(
            title=query.title,
            album=query.album,
            artist=query.artist or query.album_artist,
            max_queries=_KEYWORD_QUERIES,
        )
        if not chosen:
            return found
        return replace(found, queries=tuple(chosen)[:_KEYWORD_QUERIES])

    def chosen_deezer_artist(
        self,
        query: RepresentativeQuery,
        act: str,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[Any | None, str | None]:
        """0.7.96 part B (``representative_cover_same_name_acts``): the Deezer act
        whose albums represent ``act``, and why another was refused. With ``disambiguate`` every
        exact-name act is weighed: one act stands for a music track; several acts, or a show,
        film or brand (``query.content_class``), need albums sharing the query's words or
        naming the act; none does: ``same_name_act_rejected``."""

        deezer = self._deezer
        if deezer is None:
            return None, None
        if self._policy.same_name_acts != "disambiguate":
            return deezer.artist(act, is_cancelled=is_cancelled), None
        finder = getattr(deezer, "artists", None)
        if finder is not None:
            candidates = list(finder(act, is_cancelled=is_cancelled))
        else:
            single = deezer.artist(act, is_cancelled=is_cancelled)
            candidates = [] if single is None else [single]
        if not candidates:
            return None, None
        non_music = query.content_class in _NON_MUSIC_CLASSES
        if len(candidates) == 1 and not non_music:
            return candidates[0], None
        affinity = _Affinity.of(query)
        act_key = _title_key(act)
        best: Any | None = None
        best_score = 0
        for candidate in candidates[:3]:
            albums = deezer.albums(candidate.artist_id, is_cancelled=is_cancelled)
            score = sum(
                1
                for album in albums
                if affinity.matches(album.title) or (act_key and act_key in _title_key(album.title))
            )
            if score > best_score:
                best, best_score = candidate, score
        if best is None:
            return None, (
                f"same_name_act_rejected: {len(candidates)} Deezer act(s) named {act!r}, none of "
                "whose releases share the track's words"
            )
        return best, None

    def _deezer_albums(
        self,
        query: RepresentativeQuery,
        act: str,
        artist: Any,
        target: int | None,
        album_key: str,
        is_cancelled: Callable[[], bool] | None,
    ) -> list[_Pending]:
        deezer = self._deezer
        if deezer is None or artist is None:
            return []
        albums = list(deezer.albums(artist.artist_id, is_cancelled=is_cancelled))
        song_ids: set[int] = set()
        disambiguated = (
            self._policy.same_name_acts == "disambiguate"
            and query.content_class in _NON_MUSIC_CLASSES
        )
        if query.title and not disambiguated:
            song_albums = deezer.song_albums(act, query.title, is_cancelled=is_cancelled)
            song_ids = {album.album_id for album in song_albums}
            known = {album.album_id for album in albums}
            albums.extend(album for album in song_albums if album.album_id not in known)
        result: list[_Pending] = []
        affinity = _Affinity.of(query)
        for album in albums:
            year = album.year
            carries = album.album_id in song_ids
            result.append(
                _Pending(
                    kind="artist_album",
                    image=CoverArtImage(
                        image_id=album.album_id,
                        image_url=album.cover_url,
                        thumbnail_urls=(("1000", album.cover_url),),
                        types=representative_types("artist_album"),
                        front=False,
                        back=False,
                        approved=True,
                        comment=f"{artist.name} · {album.title}",
                        provider_key="deezer",
                        provider_name="Deezer album",
                        provider_url=f"https://www.deezer.com/album/{album.album_id}",
                    ),
                    preview_url=album.cover_url,
                    source="deezer",
                    reason=_album_reason(
                        act, album.title, year, target, carries, affinity.shared(album.title)
                    ),
                    order=_album_order(
                        carries,
                        affinity.matches(album.title),
                        year,
                        target,
                        album.record_type,
                        album.album_id,
                    ),
                    extras={
                        "title": album.title,
                        "year": year,
                        "carries_song": carries,
                        "same_title": bool(album_key) and _title_key(album.title) == album_key,
                        "collection": _is_collection(album.title, album.record_type),
                    },
                )
            )
        return result

    def _musicbrainz_albums(
        self,
        act: str,
        target: int | None,
        album_key: str,
        is_cancelled: Callable[[], bool] | None,
    ) -> list[_Pending]:
        musicbrainz, cover_art = self._musicbrainz, self._cover_art
        if musicbrainz is None or cover_art is None:
            return []
        artist = musicbrainz.artist(act, is_cancelled=is_cancelled)
        if artist is None:
            return []
        groups = [
            group
            for group in musicbrainz.release_groups(artist.artist_id, is_cancelled=is_cancelled)
            if not set(group.secondary_types)
            & {"Compilation", "Live", "DJ-mix", "Mixtape/Street", "Remix", "Interview"}
            and not _is_collection(group.title, None)
        ]
        affinity = _Affinity.of_texts(album_key)
        groups.sort(
            key=lambda group: (not affinity.matches(group.title), _group_order(group, target))
        )
        result: list[_Pending] = []
        for group in groups[:_MUSICBRAINZ_GROUPS]:
            images = cover_art.release_group_artwork(
                group.release_group_id, is_cancelled=is_cancelled
            )
            front = next((image for image in images if image.front), None)
            if front is None:
                continue
            year = group.year
            result.append(
                _Pending(
                    kind="artist_album",
                    image=replace(
                        front,
                        types=representative_types("artist_album"),
                        front=False,
                        comment=f"{artist.name} · {group.title}",
                    ),
                    preview_url=front.preferred_thumbnail_url,
                    source="musicbrainz",
                    reason=_album_reason(
                        act, group.title, year, target, False, affinity.shared(group.title)
                    ),
                    order=_album_order(
                        False,
                        affinity.matches(group.title),
                        year,
                        target,
                        (group.primary_type or "album").casefold(),
                        front.image_id,
                    ),
                    extras={
                        "title": group.title,
                        "year": year,
                        "carries_song": False,
                        "same_title": bool(album_key) and _title_key(group.title) == album_key,
                        "release_group_id": group.release_group_id,
                        # 0.7.95 (ruling ck): a Soundtrack-typed group is a tie-in.
                        "secondary_types": tuple(group.secondary_types),
                    },
                )
            )
        return result

    # -- artist_photo ------------------------------------------------------------------------

    def _artist_photos(
        self,
        query: RepresentativeQuery,
        outcome: Callable[[str, str, str], None],
        is_cancelled: Callable[[], bool] | None,
    ) -> list[_Pending]:
        act = query.act
        if act is None:
            outcome("Artist pictures", "no_match", "no performing act to search (Various Artists)")
            return []
        pending: list[_Pending] = []
        if self._musicbrainz is not None and self._wikidata is not None and self._commons:
            found: list[_Pending] = []
            try:
                found = self._wikidata_images(act, is_cancelled)
            except Exception as exc:
                outcome("Wikidata image", "failed", f"{type(exc).__name__}: {exc}")
            else:
                outcome(
                    "Wikidata image",
                    "succeeded" if found else "no_match",
                    f"{len(found)} free-licensed image(s) of {act} (Wikidata P18)",
                )
            pending.extend(found)
        if self._deezer is not None:
            try:
                artist, refused = self.chosen_deezer_artist(query, act, is_cancelled)
            except ProviderAwayError as exc:
                outcome("Deezer artist", "away", str(exc))
            except Exception as exc:
                outcome("Deezer artist", "failed", f"{type(exc).__name__}: {exc}")
            else:
                if refused is not None:
                    outcome("Deezer artist", "no_match", refused)
                if artist is not None and artist.picture_url is not None:
                    pending.append(
                        _Pending(
                            kind="artist_photo",
                            image=CoverArtImage(
                                image_id=_stable_id(f"deezer-artist:{artist.artist_id}"),
                                image_url=artist.picture_url,
                                thumbnail_urls=(("1000", artist.picture_url),),
                                types=representative_types("artist_photo"),
                                front=False,
                                back=False,
                                approved=True,
                                comment=f"{artist.name} · artist picture",
                                provider_key="deezer",
                                provider_name="Deezer artist",
                                provider_url=f"https://www.deezer.com/artist/{artist.artist_id}",
                            ),
                            preview_url=artist.picture_url,
                            source="deezer",
                            reason=f"Deezer's picture of {artist.name}",
                            order=(1, 0),
                        )
                    )
                    outcome("Deezer artist", "succeeded", f"the picture of {artist.name}")
        if self._discogs is not None:
            try:
                images = self._discogs.artist_images(act, is_cancelled=is_cancelled)
            except Exception as exc:
                outcome("Discogs artist", "failed", f"{type(exc).__name__}: {exc}")
            else:
                outcome(
                    "Discogs artist",
                    "succeeded" if images else "no_match",
                    f"{len(images)} image(s) of {act}'s Discogs page",
                )
                for image in images[:2]:
                    pending.append(
                        _Pending(
                            kind="artist_photo",
                            image=CoverArtImage(
                                image_id=_stable_id(
                                    f"discogs-artist:{image.artist_id}:{image.position}"
                                ),
                                image_url=image.image_url,
                                thumbnail_urls=(),
                                types=representative_types("artist_photo"),
                                front=False,
                                back=False,
                                approved=True,
                                comment=f"{image.artist} · Discogs artist image",
                                provider_key="discogs",
                                provider_name="Discogs artist",
                                provider_url=f"https://www.discogs.com/artist/{image.artist_id}",
                            ),
                            preview_url=image.image_url,
                            source="discogs",
                            reason=f"an image of {image.artist}'s Discogs page",
                            order=(2, image.position),
                        )
                    )
        return pending

    def _wikidata_images(self, act: str, is_cancelled: Callable[[], bool] | None) -> list[_Pending]:
        musicbrainz, wikidata, commons = self._musicbrainz, self._wikidata, self._commons
        if musicbrainz is None or wikidata is None or commons is None:
            return []
        artist = musicbrainz.artist(act, is_cancelled=is_cancelled)
        if artist is None:
            return []
        item = musicbrainz.wikidata_item(artist.artist_id, is_cancelled=is_cancelled)
        if item is None:
            return []
        files = wikidata.entity_image_files(item, is_cancelled=is_cancelled)
        if not files:
            return []
        images = [
            image
            for image in commons.file_images(files, is_cancelled=is_cancelled)
            if license_allowed(image.license_class, self._policy.license_filter)
        ]
        return [
            _commons_pending(
                image,
                kind="artist_photo",
                source="wikidata",
                reason=f"{artist.name}'s image on Wikidata ({item}, P18)",
                order=(0, position),
            )
            for position, image in enumerate(images)
        ]

    def _show_posters(
        self,
        show: ShowPosterQuery,
        outcome: Callable[[str, str, str], None],
        is_cancelled: Callable[[], bool] | None,
    ) -> list[_Pending]:
        if self._commons is None:
            return []
        search = show.search_text()
        images = self._commons.search_show_posters(search, is_cancelled=is_cancelled)
        licensed = eligible_show_posters(show, images, self._policy.license_filter)
        outcome(
            "Wikimedia Commons show posters",
            "succeeded" if licensed else "no_match",
            f"{len(licensed)} poster(s) with an exact show match and a compatible licence.",
        )
        return [
            _commons_pending(
                image,
                kind=SHOW_POSTER_KIND,
                source="wikimedia",
                reason=f"{show.act} at {show.venue} on {show.date}",
                order=(image.rank,),
            )
            for image in licensed
        ]

    # -- keyword_image -----------------------------------------------------------------------

    def _keyword_images(
        self,
        keywords: CoverKeywords,
        outcome: Callable[[str, str, str], None],
        is_cancelled: Callable[[], bool] | None,
    ) -> list[_Pending]:
        commons = self._commons
        if commons is None:
            outcome("Wikimedia Commons", "no_match", "online lookups are off")
            return []
        if not keywords.queries:
            outcome("Wikimedia Commons", "no_match", "the texts name no subject to search")
            return []
        pending: list[_Pending] = []
        refused = 0
        for query_index, query in enumerate(keywords.queries):
            images = commons.search_images(query, limit=8, is_cancelled=is_cancelled)
            allowed = [
                image
                for image in images
                if license_allowed(image.license_class, self._policy.license_filter)
            ]
            refused += len(images) - len(allowed)
            minimum = self._policy.preferred_minimum
            allowed.sort(key=lambda image: (minimum > 0 and image.short_side < minimum, image.rank))
            for position, image in enumerate(allowed[:_KEYWORD_PER_QUERY]):
                pending.append(
                    _commons_pending(
                        image,
                        kind="keyword_image",
                        source="wikimedia",
                        reason=f'a free-licensed Commons image for "{query}"',
                        order=(query_index, position),
                        query=query,
                    )
                )
        outcome(
            "Wikimedia Commons",
            "succeeded" if pending else "no_match",
            f"{len(pending)} image(s) for {len(keywords.queries)} search(es)"
            + (f"; {refused} refused by the licence filter" if refused else ""),
        )
        return pending

    # -- generated_text_cover ----------------------------------------------------------------

    def _generated(
        self, query: RepresentativeQuery, outcome: Callable[[str, str, str], None]
    ) -> RepresentativeCandidate | None:
        client = self._image_clients.get(GENERATED_PROVIDER)
        if client is None:
            outcome(GENERATED_PROVIDER_NAME, "failed", "no generated-cover client")
            return None
        try:
            # 0.7.90 (part B): the reviewer's texts first; artist-only and album-only covers.
            headline, byline, date = query.generated_cover_texts()
            spec = GeneratedCoverSpec.of(album=headline, artist=byline, date=date)
            url = spec.url()
            preview = client.fetch(url, maximum_bytes=_MAX_PREVIEW_BYTES)
        except Exception as exc:
            outcome(GENERATED_PROVIDER_NAME, "failed", f"{type(exc).__name__}: {exc}")
            return None
        shown = {
            "artist_only": "a text cover of the artist",
            "album_only": "a text cover of the album",
        }.get(query.generated_text, "a text cover of the album and artist")
        outcome(GENERATED_PROVIDER_NAME, "succeeded", shown)
        image = CoverArtImage(
            image_id=spec.image_id(),
            image_url=url,
            thumbnail_urls=((str(min(preview.width, preview.height)), url),),
            types=representative_types("generated_text_cover"),
            front=False,
            back=False,
            approved=True,
            comment=f"Generated text cover · {spec.album}"
            + (f" · {spec.artist}" if spec.artist else ""),
            provider_key="generated",
            provider_name=GENERATED_PROVIDER_NAME,
            provider_url=None,
        )
        return RepresentativeCandidate(
            kind="generated_text_cover",
            candidate=ArtworkCandidate(image=image, thumbnail=preview),
            source="generated",
            reason=f"{shown}, drawn locally (generated)",
            title=spec.album,
            year=None if spec.year is None else int(spec.year),
            generated=True,
        )

    # -- previews ----------------------------------------------------------------------------

    def _fetch_previews(
        self,
        items: list[_Pending],
        outcome: Callable[[str, str, str], None],
        is_cancelled: Callable[[], bool] | None,
        deadline: float,
    ) -> None:
        if not items:
            return
        budget = [_MAX_PREVIEW_BYTES_TOTAL]

        def fetch(item: _Pending) -> None:
            if self._clock() >= deadline or (is_cancelled is not None and is_cancelled()):
                return
            client = self._image_clients.get(item.image.provider_key)
            if client is None:
                return
            try:
                preview = client.fetch(
                    item.preview_url, maximum_bytes=_MAX_PREVIEW_BYTES, is_cancelled=is_cancelled
                )
            except Exception as exc:
                outcome(
                    f"{item.image.provider_name} previews",
                    "failed",
                    f"{type(exc).__name__}: {exc}",
                )
                return
            if len(preview.data) > budget[0]:
                return
            budget[0] -= len(preview.data)
            item.preview = preview

        with ThreadPoolExecutor(
            max_workers=min(_PREVIEW_WORKERS, len(items)),
            thread_name_prefix="representative-preview",
        ) as pool:
            list(pool.map(fetch, items))


def _not_cancelled() -> bool:
    return False


def _candidate(item: _Pending) -> RepresentativeCandidate:
    extras = item.extras
    return RepresentativeCandidate(
        kind=item.kind,
        candidate=ArtworkCandidate(image=item.image, thumbnail=item.preview),
        source=item.source,
        reason=item.reason,
        title=extras.get("title"),
        year=extras.get("year"),
        query=extras.get("query"),
        license_name=extras.get("license_name"),
        license_class=extras.get("license_class"),
        license_url=extras.get("license_url"),
        author=extras.get("author"),
        attribution=extras.get("attribution"),
        attribution_required=extras.get("attribution_required"),
        restrictions=extras.get("restrictions"),
        carries_song=bool(extras.get("carries_song")),
        same_title=bool(extras.get("same_title")),
        tie_in=extras.get("tie_in") if isinstance(extras.get("tie_in"), str) else None,
    )


def tie_in_reason(
    title: str | None,
    *,
    secondary_types: tuple[str, ...] = (),
    film_keys: frozenset[str] = frozenset(),
) -> str | None:
    """0.7.95 (ruling ck): why an album or single of the act is a film or TV tie-in
    (its cover then usually shows the film's or show's image or another person), else None: a
    soundtrack title ("... (Music from the Television Series)"), MusicBrainz's Soundtrack type,
    or a title naming a film or show a soundtrack of the act's song is titled after (the act's
    "Tru Calling" single beside the "Tru Calling" television soundtrack)."""

    if not title:
        return None
    if looks_like_soundtrack_title(title):
        return f'"{title}" is titled as a film or TV soundtrack'
    if any(kind.casefold() == "soundtrack" for kind in secondary_types):
        return f'MusicBrainz types "{title}" a soundtrack'
    key = film_key(title)
    for film in film_keys:
        if film and key and (key == film or key.startswith(f"{film} ") or film in key.split(" - ")):
            return f'"{title}" names the film or show "{film}" a soundtrack of the song is from'
    return None


def _mark_tie_ins(query: RepresentativeQuery, items: list[_Pending]) -> None:
    """Ruling ck: label each candidate that is a film or TV tie-in (``extras["tie_in"]``)."""

    films = {
        film_key(str(item.extras.get("title")))
        for item in items
        if looks_like_soundtrack_title(str(item.extras.get("title") or ""))
    }
    if looks_like_soundtrack_title(query.album or ""):
        films.add(film_key(query.album))
    film_keys = frozenset(film for film in films if len(film) >= 3)
    for item in items:
        if item.kind != "artist_album" or item.extras.get("tie_in"):
            continue
        reason = tie_in_reason(
            str(item.extras.get("title") or "") or None,
            secondary_types=tuple(item.extras.get("secondary_types") or ()),
            film_keys=film_keys,
        )
        if reason is not None:
            item.extras["tie_in"] = reason


def _commons_pending(
    image: CommonsImage,
    *,
    kind: str,
    source: CandidateSource,
    reason: str,
    order: tuple[Any, ...],
    query: str | None = None,
) -> _Pending:
    show_poster = kind == SHOW_POSTER_KIND
    license_url = commons_poster_license_url(image) if show_poster else image.license_url
    attribution_required = image.license_class in {"attribution", "share_alike"}
    return _Pending(
        kind=kind,
        image=CoverArtImage(
            image_id=image.image_id,
            image_url=image.image_url,
            thumbnail_urls=((str(max(image.width, image.height)), image.image_url),),
            types=representative_types(kind),
            front=False,
            back=False,
            approved=True,
            comment=image.attribution(),
            provider_key=WIKIMEDIA_PROVIDER,
            provider_name=WIKIMEDIA_PROVIDER_NAME,
            provider_url=image.description_url,
            license_name=image.license_name if show_poster else None,
            license_url=license_url if show_poster else None,
            attribution_required=show_poster and attribution_required,
        ),
        preview_url=image.image_url,
        source=source,
        reason=reason,
        order=order,
        extras={
            "title": image.title.removeprefix("File:"),
            "query": query,
            "license_name": image.license_name,
            "license_class": image.license_class,
            "license_url": license_url,
            "author": image.author,
            "attribution": image.attribution(),
            "attribution_required": (
                attribution_required if show_poster else image.attribution_required
            ),
            "restrictions": image.restrictions,
        },
    )


def _unique_images(items: list[_Pending]) -> list[_Pending]:
    seen: set[tuple[str, int]] = set()
    result: list[_Pending] = []
    for item in items:
        key = (item.image.provider_key, item.image.image_id)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _album_order(
    carries: bool,
    related: bool,
    year: int | None,
    target: int | None,
    record_type: str | None,
    tie: int,
) -> tuple[Any, ...]:
    distance = abs(year - target) if year is not None and target is not None else 500
    later = 0 if year is None or target is None or year >= target else 1
    return (
        0 if carries else 1,
        0 if related else 1,
        distance,
        later,
        _RECORD_TYPE_RANK.get((record_type or "album").casefold(), 2),
        year if year is not None else 9999,
        tie,
    )


def _group_order(group: MusicBrainzReleaseGroup, target: int | None) -> tuple[Any, ...]:
    year = group.year
    distance = abs(year - target) if year is not None and target is not None else 500
    return (
        distance,
        0 if (group.primary_type or "").casefold() == "album" else 1,
        year if year is not None else 9999,
        group.release_group_id,
    )


def _album_reason(
    act: str,
    title: str,
    year: int | None,
    target: int | None,
    carries: bool,
    shared: str | None = None,
) -> str:
    dated = f"{title} ({year})" if year is not None else title
    if carries:
        return f"{act}'s album that carries the song: {dated}"
    if shared:
        return f"{act}'s own album that also names {shared}: {dated}"
    if target is not None and year is not None:
        return f"{act}'s own album closest in time to {target}: {dated}"
    return f"{act}'s own album: {dated}"


def _is_collection(title: str, record_type: str | None) -> bool:
    return (
        record_type == "compile"
        or looks_like_compilation_title(title)
        or _COLLECTION_TITLE.search(title) is not None
    )


@dataclass(frozen=True, slots=True)
class _Affinity:
    """The words and themes of the track's album and title, to find the act's related albums
    (The Hit Crew's own Christmas album for "Music For My 1st Christmas")."""

    words: frozenset[str]
    themes: frozenset[str]

    @classmethod
    def of(cls, query: RepresentativeQuery) -> _Affinity:
        return cls.of_texts(" ".join(part for part in (query.album, query.title) if part))

    @classmethod
    def of_texts(cls, text: str | None) -> _Affinity:
        return cls(
            words=frozenset(word.casefold() for word in significant_words(text) if len(word) >= 4),
            themes=frozenset(themes_of(text)),
        )

    def shared(self, title: str) -> str | None:
        """The theme or word ``title`` shares with the track, or None."""

        theme = next((item for item in themes_of(title) if item in self.themes), None)
        if theme is not None:
            return theme.replace("_", " ")
        return next(
            (
                word
                for word in significant_words(title)
                if len(word) >= 4 and word.casefold() in self.words
            ),
            None,
        )

    def matches(self, title: str) -> bool:
        return self.shared(title) is not None


def _hash_distance(left: str, right: str) -> int:
    return (int(left, 16) ^ int(right, 16)).bit_count()


def _title_key(value: object) -> str:
    return artist_key(str(value)) if isinstance(value, str) else ""


def _stable_id(value: str) -> int:
    return int.from_bytes(hashlib.sha256(value.encode("utf-8")).digest()[:7], "big") + 1


__all__ = [
    "RepresentativeArtworkService",
    "RepresentativeCandidate",
    "RepresentativeDiscovery",
    "RepresentativePolicy",
    "RepresentativeQuery",
]
