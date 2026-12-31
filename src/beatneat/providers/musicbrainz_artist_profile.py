"""Who one MusicBrainz artist is: name, disambiguation, country, areas, life span (0.7.98 B).

0.7.98 part B. Example: Plex matched a local artist "The Other Ones" to the Australian-German band
of that name (MusicBrainz 221bdb79...), and some of its files carried the same wrong MusicBrainz id,
so the agent-match check called the match confirmed. The right entry (a4c13824..., "American rock
band formed by former Grateful Dead members", 1998-2002) was among Plex's Fix Match candidates.
Telling such acts apart needs what MusicBrainz says about each: its disambiguation, country, areas
and active years, weighed against the files' folders, tags and dates
(``domain/plex_agent_identity``). One artist lookup by id (no ``inc``) gives them, cached like
MusicBrainz's other fixed-id lookups.

0.8.1: :meth:`MusicBrainzArtistProfileGateway.search_artists`, the
artists an artist search finds for a name (``artist:`` and ``alias:`` phrases, "&" and "and"
spelt both ways), each with its id, name, sort name, aliases and score, cached under the
whole name (an empty answer too): whether ONE artist carries a joint-looking credit ("Neil Young
& Crazy Horse", "Sugarloaf / Jerry Corbetta") as its name or an alias
(``domain/joint_credit_ids.whole_credit_artist``). Through the same MusicBrainz client (its
limiter, breaker and the mirror when configured).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from urllib.parse import urlencode
from uuid import UUID

from beatneat import __version__
from beatneat.domain.artist_alphabet import AliasEntry, ArtistAliases
from beatneat.domain.outgoing_text import is_private
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderResponseError

_MUSICBRAINZ_BASE: Final = "https://musicbrainz.org/ws/2"
_USER_AGENT: Final = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_CACHE_PREFIX: Final = "artist-profile:v1:"
# 0.7.99: an artist's release-group and recording titles (one browse page each).
_CATALOG_PREFIX: Final = "artist-catalog-titles:v1:"
# 0.7.99: a release's or recording's artist credit with the artists' ids.
_CREDIT_PREFIX: Final = "artist-credit:v1:"
# 0.8.0: the entities whose artist credit is looked up.
_CREDIT_ENTITIES: Final = frozenset({"release", "release-group", "recording"})
_BROWSE_LIMIT: Final = 100
_MAX_TEXT: Final = 300
# 0.8.1: an artist search by name (the candidates of one page).
_SEARCH_PREFIX: Final = "artist-search:v1:"
# 0.9.8: an artist's aliases with their locales (``inc=aliases``), for artist names in your own
# alphabet (``domain/artist_alphabet``).
ALIASES_PREFIX: Final = "artist-aliases:v1:"
_MAX_ALIAS_ENTRIES: Final = 256
_SEARCH_LIMIT: Final = 10
_MAX_ALIASES: Final = 50
_AMPERSAND: Final = re.compile(r"\s*&\s*")
_AND: Final = re.compile(r"\s+and\s+", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ArtistProfile:
    """What MusicBrainz says about one artist (every text bounded; ``None``: not given)."""

    artist_id: str
    name: str | None
    disambiguation: str | None = None
    artist_type: str | None = None
    country: str | None = None
    area: str | None = None
    begin_area: str | None = None
    life_begin: str | None = None
    life_end: str | None = None
    from_cache: bool = False

    def years(self) -> tuple[int | None, int | None]:
        """The first and last active year (``None``: open or unknown)."""

        return _year(self.life_begin), _year(self.life_end)

    def document(self) -> dict[str, Any]:
        return {
            "musicbrainz_id": self.artist_id,
            "name": self.name,
            "disambiguation": self.disambiguation,
            "type": self.artist_type,
            "country": self.country,
            "area": self.area,
            "begin_area": self.begin_area,
            "life_span": {"begin": self.life_begin, "end": self.life_end},
        }

    def payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "disambiguation": self.disambiguation,
            "type": self.artist_type,
            "country": self.country,
            "area": self.area,
            "begin_area": self.begin_area,
            "life_begin": self.life_begin,
            "life_end": self.life_end,
        }


def _year(value: str | None) -> int | None:
    if not value or len(value) < 4 or not value[:4].isdigit():
        return None
    return int(value[:4])


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text[:_MAX_TEXT] or None


def _area_name(value: object) -> str | None:
    return _text(value.get("name")) if isinstance(value, Mapping) else None


def parse_artist_profile(artist_id: str, payload: Mapping[str, object]) -> ArtistProfile:
    """The profile an artist lookup's JSON describes (its id must be ``artist_id``)."""

    if payload.get("id") != artist_id:
        raise ProviderResponseError("MusicBrainz artist response identity is invalid.")
    country = payload.get("country")
    life = payload.get("life-span")
    life_span = life if isinstance(life, Mapping) else {}
    return ArtistProfile(
        artist_id=artist_id,
        name=_text(payload.get("name")),
        disambiguation=_text(payload.get("disambiguation")),
        artist_type=_text(payload.get("type")),
        country=(
            country.strip().upper()
            if isinstance(country, str) and len(country.strip()) == 2
            else None
        ),
        area=_area_name(payload.get("area")),
        begin_area=_area_name(payload.get("begin-area")),
        life_begin=_text(life_span.get("begin")),
        life_end=_text(life_span.get("end")),
    )


class MusicBrainzArtistProfileGateway:
    """Read one artist's profile by its MusicBrainz id, cached (0.7.98 part B)."""

    provider_name = "MusicBrainz artist profile"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int = 180,
        base_url: str | None = None,
        aliases_never_expire: bool = False,
    ) -> None:
        if cache_days < 1:
            raise ValueError("MusicBrainz artist profiles are cached for at least one day.")
        base = _MUSICBRAINZ_BASE if base_url is None else base_url.rstrip("/")
        if base == _MUSICBRAINZ_BASE and http_client.requests_per_second > 1.0:
            raise ValueError("MusicBrainz allows at most one request per second.")
        if not base.endswith("/ws/2"):
            raise ValueError("A MusicBrainz web service base ends with /ws/2.")
        self._base = base
        self._artist_url = f"{base}/artist"
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days
        # 0.9.8: the cache never expires (``cache_ttl_days`` unlimited): nor do aliases answers.
        self._never_expires = aliases_never_expire

    def profile(
        self,
        artist_id: str,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ArtistProfile | None:
        """The artist's profile; ``None`` when not cached and ``fetch`` is False."""

        identity = str(UUID(artist_id.strip()))
        timestamp = _as_utc(self._now())
        cached = self._cache.get(
            provider="musicbrainz", key=_CACHE_PREFIX + identity, now=timestamp
        )
        if cached is not None:
            payload = cached.payload
            return ArtistProfile(
                artist_id=identity,
                name=_text(payload.get("name")),
                disambiguation=_text(payload.get("disambiguation")),
                artist_type=_text(payload.get("type")),
                country=_text(payload.get("country")),
                area=_text(payload.get("area")),
                begin_area=_text(payload.get("begin_area")),
                life_begin=_text(payload.get("life_begin")),
                life_end=_text(payload.get("life_end")),
                from_cache=True,
            )
        if not fetch:
            return None
        query = urlencode({"fmt": "json"})
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._artist_url}/{identity}?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        profile = parse_artist_profile(identity, payload)
        self._cache.upsert(
            provider="musicbrainz",
            key=_CACHE_PREFIX + identity,
            payload=profile.payload(),
            retrieved_at=timestamp,
            expires_at=timestamp + timedelta(days=self._cache_days),
        )
        return profile

    def aliases(
        self,
        artist_id: str,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ArtistAliases | None:
        """0.9.8: the artist's own name and every alias with its locale, primary mark and type
        (``/ws/2/artist/<id>?inc=aliases``), cached like the other fixed-ID lookups; ``None`` when
        not cached and ``fetch`` is False."""

        identity = str(UUID(artist_id.strip()))
        timestamp = _as_utc(self._now())
        cached = self._cache.get(
            provider="musicbrainz", key=ALIASES_PREFIX + identity, now=timestamp
        )
        if cached is not None:
            found = ArtistAliases.from_document(identity, cached.payload)
            if found is not None:
                return found
        if not fetch:
            return None
        query = urlencode({"inc": "aliases", "fmt": "json"})
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._artist_url}/{identity}?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        artist = parse_artist_aliases(identity, payload)
        self._cache.upsert(
            provider="musicbrainz",
            key=ALIASES_PREFIX + identity,
            payload=artist.document(),
            retrieved_at=timestamp,
            # A cache that never expires keeps the answer; an expired answer still stands until
            # a new lookup replaces it (``db/artist_alphabet``).
            expires_at=None
            if self._never_expires
            else timestamp + timedelta(days=self._cache_days),
        )
        return artist

    def catalog_titles(
        self,
        artist_id: str,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ArtistCatalogTitles | None:
        """0.7.99: the titles of the artist's release groups and recordings (the
        first page of each browse, at most 100 apiece), cached; ``None`` when not cached and
        ``fetch`` is False."""

        identity = str(UUID(artist_id.strip()))
        timestamp = _as_utc(self._now())
        key = _CATALOG_PREFIX + identity
        cached = self._cache.get(provider="musicbrainz", key=key, now=timestamp)
        if cached is not None:
            return ArtistCatalogTitles.from_payload(identity, cached.payload, from_cache=True)
        if not fetch:
            return None
        lists: dict[str, tuple[str, ...]] = {}
        counts: dict[str, int | None] = {}
        for entity, field in (("release-group", "release-groups"), ("recording", "recordings")):
            query = urlencode({"artist": identity, "limit": _BROWSE_LIMIT, "fmt": "json"})
            payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=f"{self._base}/{entity}?{query}",
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=20,
                    is_cancelled=is_cancelled,
                )
            )
            entries = payload.get(field)
            if not isinstance(entries, list):
                raise ProviderResponseError(f"MusicBrainz {entity} browse response is invalid.")
            lists[field] = tuple(
                dict.fromkeys(
                    title
                    for entry in entries
                    if isinstance(entry, Mapping) and (title := _text(entry.get("title")))
                )
            )
            count = payload.get(f"{entity}-count")
            counts[field] = (
                count if isinstance(count, int) and not isinstance(count, bool) else None
            )
        titles = ArtistCatalogTitles(
            artist_id=identity,
            release_groups=lists["release-groups"],
            recordings=lists["recordings"],
            release_group_count=counts["release-groups"],
            recording_count=counts["recordings"],
        )
        self._cache.upsert(
            provider="musicbrainz",
            key=key,
            payload=titles.payload(),
            retrieved_at=timestamp,
            expires_at=timestamp + timedelta(days=self._cache_days),
        )
        return titles

    def artist_credit(
        self,
        entity: str,
        entity_id: str,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CreditedArtist, ...] | None:
        """0.7.99: a release's or recording's artist credit (``entity`` ``release``
        or ``recording``), each credited name with its artist id, in credit order, cached;
        ``None`` when not cached and ``fetch`` is False. 0.8.0: a release group's
        too (``release-group``; the credited-name check of ``plex.check``)."""

        if entity not in _CREDIT_ENTITIES:
            raise ValueError("An artist credit is a release's, a release group's or a recording's.")
        identity = str(UUID(entity_id.strip()))
        timestamp = _as_utc(self._now())
        key = f"{_CREDIT_PREFIX}{entity}:{identity}"
        cached = self._cache.get(provider="musicbrainz", key=key, now=timestamp)
        if cached is not None:
            entries = cached.payload.get("credit")
            return tuple(
                CreditedArtist(
                    name=str(entry["name"]),
                    artist_id=str(entry["artist_id"]),
                    artist_name=entry.get("artist_name"),
                    join_phrase=str(entry.get("join_phrase") or ""),
                )
                for entry in (entries if isinstance(entries, list) else [])
                if isinstance(entry, Mapping) and entry.get("name") and entry.get("artist_id")
            )
        if not fetch:
            return None
        query = urlencode({"inc": "artist-credits", "fmt": "json"})
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._base}/{entity}/{identity}?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        if payload.get("id") != identity:
            raise ProviderResponseError(f"MusicBrainz {entity} response identity is invalid.")
        credit = parse_artist_credit(payload)
        self._cache.upsert(
            provider="musicbrainz",
            key=key,
            payload={"credit": [entry.payload() for entry in credit]},
            retrieved_at=timestamp,
            expires_at=timestamp + timedelta(days=self._cache_days),
        )
        return credit

    def search_artists(
        self,
        name: str,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[ArtistCandidate, ...] | None:
        """0.8.1: the artists a MusicBrainz artist search finds for
        ``name`` (its name or an alias; at most ``_SEARCH_LIMIT``, best score first), cached
        under the name (an empty answer too); ``None`` when not cached and ``fetch`` is False.
        A name too long to search, or one that must stay on this computer
        (``domain.outgoing_text``), finds nothing (``()``) without a request."""

        clean = _search_name(name)
        if not clean or len(clean) > _MAX_TEXT or is_private(clean):
            return ()
        timestamp = _as_utc(self._now())
        key = _SEARCH_PREFIX + hashlib.sha256(clean.casefold().encode()).hexdigest()
        cached = self._cache.get(provider="musicbrainz", key=key, now=timestamp)
        if cached is not None:
            entries = cached.payload.get("artists")
            return tuple(
                candidate
                for entry in (entries if isinstance(entries, list) else [])
                if (candidate := ArtistCandidate.from_payload(entry, from_cache=True)) is not None
            )
        if not fetch:
            return None
        query = urlencode(
            {"query": artist_search_query(clean), "limit": _SEARCH_LIMIT, "fmt": "json"}
        )
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._artist_url}?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        candidates = parse_artist_search(payload)
        self._cache.upsert(
            provider="musicbrainz",
            key=key,
            payload={"name": clean, "artists": [entry.payload() for entry in candidates]},
            retrieved_at=timestamp,
            expires_at=timestamp + timedelta(days=self._cache_days),
        )
        return candidates


def _search_name(value: str) -> str:
    """A name as it is searched: compatibility-folded (look-alike punctuation), spaces
    collapsed."""

    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split())


def _lucene_phrase(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def artist_search_query(name: str) -> str:
    """0.8.1: the Lucene query of an artist search for ``name``: its
    phrase as the artist's name or an alias, with "&" and "and" spelt both ways ("Bruce Hornsby
    & the Range" finds "Bruce Hornsby and the Range")."""

    clean = _search_name(name)
    spellings = dict.fromkeys((clean, _AMPERSAND.sub(" and ", clean), _AND.sub(" & ", clean)))
    return " OR ".join(
        f'{field}:"{_lucene_phrase(spelling)}"'
        for spelling in spellings
        for field in ("artist", "alias")
    )


@dataclass(frozen=True, slots=True)
class ArtistCandidate:
    """0.8.1: one artist an artist search found (every text bounded)."""

    artist_id: str
    name: str
    sort_name: str | None = None
    aliases: tuple[str, ...] = ()
    score: int | None = None
    disambiguation: str | None = None
    artist_type: str | None = None
    from_cache: bool = False

    def payload(self) -> dict[str, Any]:
        return {
            "artist_id": self.artist_id,
            "name": self.name,
            "sort_name": self.sort_name,
            "aliases": list(self.aliases),
            "score": self.score,
            "disambiguation": self.disambiguation,
            "type": self.artist_type,
        }

    def document(self) -> dict[str, Any]:
        return {"musicbrainz_id": self.artist_id, **self.payload()}

    @classmethod
    def from_payload(cls, value: object, *, from_cache: bool = False) -> ArtistCandidate | None:
        if not isinstance(value, Mapping):
            return None
        identity = _uuid(value.get("artist_id"))
        name = _text(value.get("name"))
        if identity is None or name is None:
            return None
        aliases = value.get("aliases")
        return cls(
            artist_id=identity,
            name=name,
            sort_name=_text(value.get("sort_name")),
            aliases=tuple(
                text
                for alias in (aliases if isinstance(aliases, list) else [])[:_MAX_ALIASES]
                if (text := _text(alias))
            ),
            score=_score(value.get("score")),
            disambiguation=_text(value.get("disambiguation")),
            artist_type=_text(value.get("type")),
            from_cache=from_cache,
        )


def parse_artist_aliases(artist_id: str, payload: Mapping[str, object]) -> ArtistAliases:
    """0.9.8: the aliases an ``inc=aliases`` artist lookup's JSON lists; an alias without a name
    is left out, at most 256 are kept. An answer for another artist means MusicBrainz merged
    ``artist_id`` into it: the answer is kept for ``artist_id`` with ``merged_into``, so the
    lookup is not asked again on every run."""

    answered = _uuid(payload.get("id"))
    if answered is None:
        raise ProviderResponseError("MusicBrainz artist response identity is invalid.")
    raw = payload.get("aliases")
    if raw is not None and not isinstance(raw, list):
        raise ProviderResponseError("MusicBrainz artist aliases are invalid.")
    aliases: list[AliasEntry] = []
    for entry in (raw or [])[:_MAX_ALIAS_ENTRIES]:
        if not isinstance(entry, Mapping):
            continue
        name = _text(entry.get("name"))
        if name is None:
            continue
        locale = entry.get("locale")
        aliases.append(
            AliasEntry(
                name=name,
                sort_name=_text(entry.get("sort-name")),
                locale=(locale.strip()[:32] or None) if isinstance(locale, str) else None,
                primary=entry.get("primary") is True,
                alias_type=_text(entry.get("type")),
                ended=entry.get("ended") is True,
            )
        )
    return ArtistAliases(
        artist_id=artist_id,
        name=_text(payload.get("name")),
        sort_name=_text(payload.get("sort-name")),
        aliases=tuple(aliases),
        merged_into=None if answered == artist_id else answered,
    )


def _uuid(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(UUID(value.strip()))
    except ValueError:
        return None


def _score(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def parse_artist_search(payload: Mapping[str, object]) -> tuple[ArtistCandidate, ...]:
    """0.8.1: the candidates of an artist search's JSON (``artists``:
    id, name, sort-name, aliases, score); an entry without a valid id or name is left out."""

    artists = payload.get("artists")
    if not isinstance(artists, list):
        raise ProviderResponseError("MusicBrainz artist search response is invalid.")
    found: list[ArtistCandidate] = []
    for entry in artists[:_SEARCH_LIMIT]:
        if not isinstance(entry, Mapping):
            continue
        aliases = entry.get("aliases")
        candidate = ArtistCandidate.from_payload(
            {
                "artist_id": entry.get("id"),
                "name": entry.get("name"),
                "sort_name": entry.get("sort-name"),
                "aliases": [
                    alias.get("name")
                    for alias in (aliases if isinstance(aliases, list) else [])
                    if isinstance(alias, Mapping)
                ],
                "score": entry.get("score"),
                "disambiguation": entry.get("disambiguation"),
                "type": entry.get("type"),
            }
        )
        if candidate is not None:
            found.append(candidate)
    return tuple(found)


@dataclass(frozen=True, slots=True)
class CreditedArtist:
    """0.7.99: one name of a release's or recording's artist credit."""

    name: str
    artist_id: str
    artist_name: str | None = None
    join_phrase: str = ""

    def payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "artist_id": self.artist_id,
            "artist_name": self.artist_name,
            "join_phrase": self.join_phrase,
        }


def parse_artist_credit(payload: Mapping[str, object]) -> tuple[CreditedArtist, ...]:
    """The credited artists of a release or recording lookup (``inc=artist-credits``)."""

    credit = payload.get("artist-credit")
    if not isinstance(credit, list):
        raise ProviderResponseError("MusicBrainz artist-credit response is invalid.")
    found: list[CreditedArtist] = []
    for entry in credit:
        if not isinstance(entry, Mapping):
            raise ProviderResponseError("MusicBrainz artist-credit response is invalid.")
        artist = entry.get("artist")
        identifier = artist.get("id") if isinstance(artist, Mapping) else None
        name = _text(entry.get("name")) or (
            _text(artist.get("name")) if isinstance(artist, Mapping) else None
        )
        if not isinstance(identifier, str) or name is None:
            raise ProviderResponseError("MusicBrainz artist-credit response is invalid.")
        joined = entry.get("joinphrase")
        found.append(
            CreditedArtist(
                name=name,
                artist_id=str(UUID(identifier)),
                artist_name=_text(artist.get("name")) if isinstance(artist, Mapping) else None,
                join_phrase=joined if isinstance(joined, str) else "",
            )
        )
    return tuple(found)


@dataclass(frozen=True, slots=True)
class ArtistCatalogTitles:
    """0.7.99: what one artist released, by title (the first browse page of its
    release groups and recordings): enough to tell which of two same-named acts a file's title
    or album belongs to (the Australian-German band's single "Holiday")."""

    artist_id: str
    release_groups: tuple[str, ...] = ()
    recordings: tuple[str, ...] = ()
    release_group_count: int | None = None
    recording_count: int | None = None
    from_cache: bool = False

    def payload(self) -> dict[str, Any]:
        return {
            "release_groups": list(self.release_groups),
            "recordings": list(self.recordings),
            "release_group_count": self.release_group_count,
            "recording_count": self.recording_count,
        }

    @classmethod
    def from_payload(
        cls, artist_id: str, payload: Mapping[str, Any], *, from_cache: bool = False
    ) -> ArtistCatalogTitles:
        def titles(name: str) -> tuple[str, ...]:
            values = payload.get(name)
            if not isinstance(values, list):
                return ()
            return tuple(text for value in values[:_BROWSE_LIMIT] if (text := _text(value)))

        def count(name: str) -> int | None:
            value = payload.get(name)
            return value if isinstance(value, int) and not isinstance(value, bool) else None

        return cls(
            artist_id=artist_id,
            release_groups=titles("release_groups"),
            recordings=titles("recordings"),
            release_group_count=count("release_group_count"),
            recording_count=count("recording_count"),
            from_cache=from_cache,
        )


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


__all__ = [
    "ALIASES_PREFIX",
    "ArtistCandidate",
    "ArtistCatalogTitles",
    "ArtistProfile",
    "CreditedArtist",
    "MusicBrainzArtistProfileGateway",
    "artist_search_query",
    "parse_artist_aliases",
    "parse_artist_credit",
    "parse_artist_profile",
    "parse_artist_search",
]
