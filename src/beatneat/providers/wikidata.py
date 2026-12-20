"""Structured Wikidata research and separate Review release evidence."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from difflib import SequenceMatcher
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from beatneat import __version__
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderResponseError

_API_URL = "https://www.wikidata.org/w/api.php"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_ENTITY_ID = re.compile(r"^Q[1-9][0-9]{0,15}$")
_WIKIDATA_TIME = re.compile(
    r"^\+(?P<year>[0-9]{4})-(?P<month>[0-9]{2})-(?P<day>[0-9]{2})T"
    r"00:00:00Z$"
)
_MAX_RESULTS = 10
_MAX_ENTITY_REQUEST_IDS = 50
_MAX_ENTITY_LOOKUP_IDS = 256
_RELEASE_KINDS = frozenset(
    {
        "Q482994",  # album
        "Q169930",  # extended play
        "Q134556",  # single
        "Q2031291",  # music release
        "Q208569",  # studio album
        "Q209939",  # live album
        "Q222910",  # compilation album
        "Q4176708",  # soundtrack album
        "Q963099",  # remix album
        "Q723849",  # greatest hits album
    }
)
_RELEASE_SEARCH_LIMIT = 8
_RELEASE_MAXLAG = 5
_RELEASE_UNSAFE_TEXT = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]")
# A Wikipedia article title tells an album from its title song or a film of the same name: "Car
# Wash (soundtrack)", "Thriller (album)", "Blue (EP)", "Heroes (David Bowie album)", "Weezer (1994
# album)". Wikidata labels can carry it; the release itself is titled without it (0.7.23).
_WIKIPEDIA_DISAMBIGUATOR = re.compile(
    r"\s*\(\s*(?:(?P<qualifier>[^()]{1,80}?)\s+)?"
    r"(?P<kind>album|ep|soundtrack|mixtape)\s*\)\s*$",
    re.IGNORECASE,
)
_DISAMBIGUATOR_YEAR = re.compile(r"(?:19|20)\d{2}")
# 0.7.96 (ruling cp): the items whose first year a grouping takes: film (Q11424), animated film
# (Q202866), short film (Q24862), television film (Q506240), television series (Q5398426),
# animated television series (Q581714), television program (Q15416), miniseries (Q1259759),
# sitcom (Q170238), web series (Q526877) and radio program (Q1555508).
_SOURCE_KINDS = frozenset(
    {
        "Q11424",
        "Q202866",
        "Q24862",
        "Q506240",
        "Q5398426",
        "Q581714",
        "Q15416",
        "Q1259759",
        "Q170238",
        "Q526877",
        "Q1555508",
    }
)


@dataclass(frozen=True, slots=True)
class WikidataOriginalAlbumMatch:
    """One structured song-to-album statement suitable for review evidence."""

    song_entity_id: str
    title: str
    artist: str
    album_entity_id: str
    album: str
    musicbrainz_release_group_id: str | None
    retrieved_at: datetime
    from_cache: bool
    release_date: str | None = None
    genre: str | None = None
    composer: str | None = None
    producer: str | None = None
    publisher: str | None = None
    provider_key: str = "wikidata"
    provider_name: str = "Wikidata"
    provider_url: str | None = None
    duration_ms: int | None = None
    collection_verified: bool = False
    album_kind: str | None = None
    performer_album_verified: bool = False
    musicbrainz_classification_verified: bool = False
    # First-release date of the classified MusicBrainz release group, kept separately so a
    # catalog's own album date can be checked against it.
    musicbrainz_first_release_date: str | None = None

    @property
    def source_url(self) -> str:
        return self.provider_url or f"https://www.wikidata.org/wiki/{self.song_entity_id}"


@dataclass(frozen=True, slots=True)
class WikidataReleaseCorroboration:
    """One sourced release credit. This is separate from original-album matches."""

    entity_id: str
    title: str
    artist: str
    statement_id: str
    source_urls: tuple[str, ...]
    retrieved_at: datetime
    from_cache: bool = False

    @property
    def statement_url(self) -> str:
        return f"https://www.wikidata.org/wiki/{self.entity_id}#{self.statement_id}"


class WikidataGateway:
    """Search Wikidata using structured claims and exact entity identities."""

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 30,
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("Wikidata cache duration must be at least one day.")
        if http_client.requests_per_second > 1.0:
            raise ValueError("Wikidata research allows at most one request per second.")
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def corroborate_release(
        self, *, title: str, artist: str, is_cancelled: Callable[[], bool] | None = None
    ) -> WikidataReleaseCorroboration | None:
        """Find one release with an exact title and a sourced performer statement."""
        try:
            title = _bounded_release_text(title, "release title")
            artist = _bounded_release_text(artist, "release performer")
        except ProviderResponseError:
            return None
        identity = hashlib.sha256(
            f"{_exact_release_text(title)}\0{_exact_release_text(artist)}".encode()
        ).hexdigest()
        cache_key = f"review-release:v2:{identity}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="wikidata", key=cache_key, now=timestamp)
        if cached is not None:
            cached_match = _cached_release(cached.payload, cached.retrieved_at)
            if cached_match is not None and (
                _exact_release_text(cached_match.title) != _exact_release_text(title)
                or _exact_release_text(cached_match.artist) != _exact_release_text(artist)
            ):
                raise ProviderResponseError("The cached Wikidata release identity does not match.")
            return cached_match
        payload = self._request(
            {
                "action": "wbsearchentities",
                "search": title,
                "language": "en",
                "uselang": "en",
                "type": "item",
                "limit": _RELEASE_SEARCH_LIMIT,
                "maxlag": _RELEASE_MAXLAG,
                "format": "json",
            },
            is_cancelled=is_cancelled,
        )
        results = payload.get("search")
        if (
            not isinstance(results, list)
            or len(results) > _RELEASE_SEARCH_LIMIT
            or not all(isinstance(result, Mapping) for result in results)
        ):
            raise ProviderResponseError("Wikidata release search response is invalid.")
        ids = tuple(dict.fromkeys(_qid(result.get("id")) for result in results))
        candidates: list[tuple[str, str, str, tuple[str, ...]]] = []
        for entity_id, entity in self._entities(
            ids, is_cancelled=is_cancelled, maxlag=_RELEASE_MAXLAG
        ).items():
            if (candidate := _sourced_release(entity_id, entity, title, artist)) is not None:
                candidates.append(candidate)
        performer_ids = tuple(dict.fromkeys(row[0] for row in candidates))
        performers = self._entities(
            performer_ids, is_cancelled=is_cancelled, maxlag=_RELEASE_MAXLAG, labels_only=True
        )
        matches = []
        for performer_id, entity_id, statement_id, sources in candidates:
            try:
                performer = _bounded_release_text(
                    _entity_label(_required_entity(performers, performer_id)), "performer label"
                )
            except ProviderResponseError:
                continue
            if _exact_release_text(performer) == _exact_release_text(artist):
                matches.append(
                    WikidataReleaseCorroboration(
                        entity_id, title, performer, statement_id, sources, timestamp
                    )
                )
        match = matches[0] if len(matches) == 1 else None
        self._cache.upsert(
            provider="wikidata",
            key=cache_key,
            payload={}
            if match is None
            else {
                "entity_id": match.entity_id,
                "title": match.title,
                "artist": match.artist,
                "statement_id": match.statement_id,
                "source_urls": list(match.source_urls),
            },
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return match

    def search_original_albums(
        self,
        *,
        title: str,
        artist: str,
        limit: int = 5,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[WikidataOriginalAlbumMatch, ...]:
        """Return exact, structured song/performer/originating-album relationships.

        0.7.29: a blank title or artist, or one longer than 500 characters, is not asked and
        has no match (like Apple's 300-character bound); it used to raise as if Wikidata had
        returned an invalid response.
        """

        if not 1 <= limit <= _MAX_RESULTS:
            raise ValueError(f"Wikidata result limit must be 1-{_MAX_RESULTS}.")
        try:
            clean_title = _bounded_text(title, "title")
            clean_artist = _bounded_text(artist, "artist")
        except ProviderResponseError:
            return ()
        identity = hashlib.sha256(
            f"{_normalize(clean_title)}\0{_normalize_artist(clean_artist)}\0{limit}".encode()
        ).hexdigest()
        cache_key = f"original-album:normalized-v5:{identity}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="wikidata", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_cached_matches(cached.payload, cached.retrieved_at)

        search_payload = self._request(
            {
                "action": "wbsearchentities",
                "search": clean_title,
                "language": "en",
                "uselang": "en",
                "type": "item",
                "limit": limit,
                "format": "json",
            },
            is_cancelled=is_cancelled,
        )
        entity_ids = _search_entity_ids(search_payload, title=clean_title, limit=limit)
        matches: tuple[WikidataOriginalAlbumMatch, ...] = ()
        if entity_ids:
            song_entities = {
                entity_id: entity
                for entity_id, entity in self._entities(
                    entity_ids, is_cancelled=is_cancelled
                ).items()
                if _song_matches_title(entity, clean_title)
            }
            references = _referenced_entity_ids(song_entities)
            referenced_entities = (
                self._entities(references, is_cancelled=is_cancelled) if references else {}
            )
            nested_references = tuple(
                item
                for item in _album_credit_entity_ids(song_entities, referenced_entities)
                if item not in referenced_entities and item not in song_entities
            )
            if nested_references:
                referenced_entities = dict(referenced_entities) | dict(
                    self._entities(nested_references, is_cancelled=is_cancelled)
                )
            matches = _parse_matches(
                song_entities,
                referenced_entities,
                title=clean_title,
                artist=clean_artist,
                retrieved_at=timestamp,
                from_cache=False,
            )

        cache_record = self._cache.upsert(
            provider="wikidata",
            key=cache_key,
            payload={"matches": [_cache_document(match) for match in matches]},
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return tuple(
            WikidataOriginalAlbumMatch(
                song_entity_id=item.song_entity_id,
                title=item.title,
                artist=item.artist,
                album_entity_id=item.album_entity_id,
                album=item.album,
                musicbrainz_release_group_id=item.musicbrainz_release_group_id,
                retrieved_at=cache_record.retrieved_at,
                from_cache=False,
                release_date=item.release_date,
                genre=item.genre,
                composer=item.composer,
                producer=item.producer,
                publisher=item.publisher,
                album_kind=item.album_kind,
                performer_album_verified=item.performer_album_verified,
            )
            for item in matches
        )

    def entity_image_files(
        self,
        entity_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, ...]:
        """The Commons file names of an item's image statements (P18), cached (0.7.86).

        A representative cover of kind ``artist_photo``: MusicBrainz links an artist's page to
        its Wikidata item; the item's image is a free-licensed Commons file, read with
        ``WikimediaCommonsGateway.file_images`` (licence and author included).
        """

        identity = _qid(entity_id)
        cache_key = f"entity-images:v1:{identity}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="wikidata", key=cache_key, now=timestamp)
        if cached is not None:
            stored = cached.payload.get("files")
            return (
                tuple(item for item in stored if isinstance(item, str))
                if isinstance(stored, list)
                else ()
            )
        entities = self._entities((identity,), is_cancelled=is_cancelled)
        entity = entities.get(identity)
        files: list[str] = []
        raw = _claims(entity).get("P18") if isinstance(entity, Mapping) else None
        if isinstance(raw, list):
            for statement in raw[:8]:
                value = _claim_value(statement)
                if isinstance(value, str) and 0 < len(value) <= 250 and "|" not in value:
                    files.append(value)
        self._cache.upsert(
            provider="wikidata",
            key=cache_key,
            payload={"files": files},
            retrieved_at=timestamp,
            expires_at=(
                timestamp + timedelta(hours=6)
                if not files
                else None
                if self._cache_days is None
                else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return tuple(files)

    def source_first_year(
        self,
        name: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> int | None:
        """The year a film, TV series or radio show named ``name`` first appeared (0.7.96,
        ruling cp): its publication date (P577) or start time (P580), the earliest among items
        whose English label is the name and that are instances of a film, a TV series or
        program, or a radio program; None when none is. Cached."""

        try:
            clean = _bounded_text(name, "source name")
        except ProviderResponseError:
            return None
        identity = hashlib.sha256(_normalize(clean).encode()).hexdigest()
        cache_key = f"source-first-year:v1:{identity}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="wikidata", key=cache_key, now=timestamp)
        if cached is not None:
            stored = cached.payload.get("year")
            return stored if isinstance(stored, int) and not isinstance(stored, bool) else None
        payload = self._request(
            {
                "action": "wbsearchentities",
                "search": clean,
                "language": "en",
                "uselang": "en",
                "type": "item",
                "limit": 7,
                "format": "json",
            },
            is_cancelled=is_cancelled,
        )
        candidates: list[str] = []
        raw = payload.get("search")
        if isinstance(raw, list):
            for item in raw[:7]:
                if not isinstance(item, Mapping):
                    continue
                label = item.get("label")
                entity_id = item.get("id")
                if (
                    isinstance(label, str)
                    and isinstance(entity_id, str)
                    and _ENTITY_ID.fullmatch(entity_id)
                    and _normalize(label) == _normalize(clean)
                ):
                    candidates.append(entity_id)
        years: list[int] = []
        if candidates:
            entities = self._entities(tuple(candidates), is_cancelled=is_cancelled)
            for entity in entities.values():
                if not isinstance(entity, Mapping):
                    continue
                claims = _claims(entity)
                try:
                    kinds = set(_claim_entity_ids(claims, "P31"))
                except ProviderResponseError:
                    continue
                if not kinds & _SOURCE_KINDS:
                    continue
                for property_id in ("P577", "P580"):
                    try:
                        found = _claim_release_date(claims, property_id)
                    except ProviderResponseError:
                        found = None
                    if found:
                        years.append(int(found[:4]))
                        break
        year = min(years) if years else None
        self._cache.upsert(
            provider="wikidata",
            key=cache_key,
            payload={"year": year},
            retrieved_at=timestamp,
            expires_at=(
                timestamp + timedelta(hours=6)
                if year is None
                else None
                if self._cache_days is None
                else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return year

    def _entities(
        self,
        entity_ids: tuple[str, ...],
        *,
        is_cancelled: Callable[[], bool] | None,
        maxlag: int | None = None,
        labels_only: bool = False,
    ) -> Mapping[str, object]:
        if len(entity_ids) > _MAX_ENTITY_LOOKUP_IDS:
            raise ProviderResponseError("Wikidata entity lookup exceeds the bounded ID budget.")
        requested = tuple(dict.fromkeys(_qid(item) for item in entity_ids))
        result: dict[str, object] = {}
        for start in range(0, len(requested), _MAX_ENTITY_REQUEST_IDS):
            batch = requested[start : start + _MAX_ENTITY_REQUEST_IDS]
            payload = self._request(
                {
                    "action": "wbgetentities",
                    "ids": "|".join(batch),
                    "props": "labels" if labels_only else "labels|claims",
                    "languages": "en",
                    "languagefallback": "1",
                    "format": "json",
                    **({"maxlag": maxlag} if maxlag is not None else {}),
                },
                is_cancelled=is_cancelled,
            )
            entities = payload.get("entities")
            if not isinstance(entities, Mapping) or set(entities) != set(batch):
                raise ProviderResponseError(
                    "Wikidata entity response does not match requested IDs."
                )
            for entity_id in batch:
                entity = entities[entity_id]
                if not isinstance(entity, Mapping) or entity.get("id", entity_id) != entity_id:
                    raise ProviderResponseError("Wikidata entity response identity is invalid.")
                result[entity_id] = entity
        return result

    def _request(
        self,
        parameters: Mapping[str, str | int],
        *,
        is_cancelled: Callable[[], bool] | None,
    ) -> Mapping[str, object]:
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{_API_URL}?{urlencode(parameters)}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        if "maxlag" in parameters and "error" in payload:
            raise ProviderResponseError("Wikidata could not complete this release lookup.")
        return payload


def _exact_release_text(value: str) -> str:
    return " ".join(value.casefold().split())


def _bounded_release_text(value: object, label: str) -> str:
    text = _bounded_text(value, label)
    if _RELEASE_UNSAFE_TEXT.search(text):
        raise ProviderResponseError(f"Wikidata {label} contains invalid characters.")
    return text


def _best_statements(
    claims: Mapping[str, object], property_id: str
) -> tuple[Mapping[str, object], ...]:
    raw = claims.get(property_id, [])
    if not isinstance(raw, list) or len(raw) > 32:
        return ()
    statements = tuple(
        item
        for item in raw
        if isinstance(item, Mapping) and item.get("rank", "normal") in ("normal", "preferred")
    )
    preferred = tuple(item for item in statements if item.get("rank") == "preferred")
    return preferred or statements


def _sourced_release(
    entity_id: str, entity: object, title: str, artist: str
) -> tuple[str, str, str, tuple[str, ...]] | None:
    if not isinstance(entity, Mapping):
        return None
    try:
        claims = _claims(entity)
        if not any(
            _RELEASE_KINDS.intersection(
                _claim_entity_ids({key: list(_best_statements(claims, key))}, key)
            )
            for key in ("P31", "P7937")
        ):
            return None
        titles = {
            _exact_release_text(value["text"])
            for item in _best_statements(claims, "P1476")
            if isinstance(value := _claim_value(item), Mapping)
            and value.get("language") == "en"
            and isinstance(value.get("text"), str)
        }
        if not titles:
            label = without_catalog_disambiguator(_entity_label(entity), artist=artist)
            titles = {_exact_release_text(label)}
        if titles != {_exact_release_text(title)}:
            return None
        statements = _best_statements(claims, "P175")
        if len(statements) != 1:
            return None
        performer = _claim_value(statements[0])
        if not isinstance(performer, Mapping):
            return None
        performer_id = _qid(performer.get("id"))
        statement_id = statements[0].get("id")
        if not isinstance(statement_id, str) or not _release_statement_id(entity_id, statement_id):
            return None
        sources = _release_sources(statements[0])
        return (performer_id, entity_id, statement_id, sources) if sources else None
    except ProviderResponseError:
        return None


def _release_statement_id(entity_id: str, statement: str) -> bool:
    prefix, separator, suffix = statement.partition("$")
    if prefix != entity_id or not separator or len(suffix) != 36:
        return False
    try:
        return str(UUID(suffix)) == suffix.lower()
    except ValueError:
        return False


def _release_sources(statement: Mapping[str, object]) -> tuple[str, ...]:
    references = statement.get("references")
    if not isinstance(references, list) or len(references) > 32:
        return ()
    sources = []
    for reference in references:
        if not isinstance(reference, Mapping) or not isinstance(
            snaks := reference.get("snaks"), Mapping
        ):
            continue
        for prop in ("P248", "P854"):
            raw = snaks.get(prop)
            if not isinstance(raw, list) or len(raw) > 32:
                continue
            for snak in raw:
                value = _claim_value({"mainsnak": snak})
                if prop == "P248" and isinstance(value, Mapping):
                    item = value.get("id")
                    if isinstance(item, str) and _ENTITY_ID.fullmatch(item):
                        sources.append(f"https://www.wikidata.org/wiki/{item}")
                elif isinstance(value, str) and _release_source_link(value):
                    sources.append(value)
    return tuple(dict.fromkeys(sources))[:4]


def _release_source_link(value: str) -> bool:
    # Source citations are browser links only. The app never fetches their contents.
    if len(value) > 1024 or any(ord(char) <= 32 or char in '<>"\\' for char in value):
        return False
    try:
        url = urlsplit(value)
        return (
            url.scheme == "https"
            and url.username is None
            and url.port in (None, 443)
            and not url.query
            and re.fullmatch(
                r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", url.hostname or ""
            )
            is not None
            and not (url.hostname or "").endswith(
                (".localhost", ".local", ".internal", ".test", ".lan", ".home", ".onion")
            )
        )
    except ValueError:
        return False


def _cached_release(
    payload: Mapping[str, object], timestamp: datetime
) -> WikidataReleaseCorroboration | None:
    if not payload:
        return None
    entity_id = _qid(payload.get("entity_id"))
    statement_id = payload.get("statement_id")
    sources = payload.get("source_urls")
    if (
        not isinstance(statement_id, str)
        or not _release_statement_id(entity_id, statement_id)
        or not isinstance(sources, list)
        or not 1 <= len(sources) <= 4
        or not all(isinstance(url, str) and _release_source_link(url) for url in sources)
    ):
        raise ProviderResponseError("The cached Wikidata release had invalid source links.")
    return WikidataReleaseCorroboration(
        entity_id,
        _bounded_release_text(payload.get("title"), "cached release title"),
        _bounded_release_text(payload.get("artist"), "cached release performer"),
        statement_id,
        tuple(sources),
        timestamp,
        from_cache=True,
    )


def _search_entity_ids(payload: Mapping[str, object], *, title: str, limit: int) -> tuple[str, ...]:
    raw = payload.get("search")
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > limit:
        raise ProviderResponseError("Wikidata search results are invalid.")
    result: list[str] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise ProviderResponseError("Wikidata search result is invalid.")
        entity_id = _qid(item.get("id"))
        label = _bounded_text(item.get("label"), "search label")
        if _similarity(title, label) >= 0.90:
            result.append(entity_id)
    return tuple(dict.fromkeys(result))


def _referenced_entity_ids(entities: Mapping[str, object]) -> tuple[str, ...]:
    referenced: list[str] = []
    for entity in entities.values():
        if not isinstance(entity, Mapping):
            raise ProviderResponseError("Wikidata song entity is invalid.")
        claims = _claims(entity)
        referenced.extend(_claim_entity_ids(claims, "P175"))
        referenced.extend(_claim_entity_ids(claims, "P13602"))
        for property_id in ("P86", "P162", "P136", "P264"):
            referenced.extend(_claim_entity_ids(claims, property_id))
    return tuple(dict.fromkeys(referenced))


def _song_matches_title(entity: object, title: str) -> bool:
    """An unlabeled search hit cannot establish song identity or poison another hit."""
    if not isinstance(entity, Mapping):
        raise ProviderResponseError("Wikidata song entity is invalid.")
    labels = entity.get("labels", {})
    if isinstance(labels, Mapping) and "en" not in labels:
        return False
    return _similarity(title, _entity_label(entity)) >= 0.90


def _album_credit_entity_ids(
    songs: Mapping[str, object], entities: Mapping[str, object]
) -> tuple[str, ...]:
    """Expand only album credits consumed below, never artist/genre biographies."""
    references: list[str] = []
    for song in songs.values():
        if not isinstance(song, Mapping):
            raise ProviderResponseError("Wikidata song entity is invalid.")
        for album_id in _claim_entity_ids(_claims(song), "P13602"):
            claims = _claims(_required_entity(entities, album_id))
            for property_id in ("P136", "P162", "P264"):
                references.extend(_claim_entity_ids(claims, property_id)[:8])
    return tuple(dict.fromkeys(references))


def catalog_album_disambiguator(album: str | None, *, artist: str | None = None) -> str | None:
    """The Wikipedia-style disambiguator closing a catalog album title, or None (0.7.23).

    "(album)", "(EP)", "(soundtrack)", "(mixtape)", optionally qualified by a year, the album's
    act or "film": "Car Wash (soundtrack)", "Heroes (David Bowie album)", "Weezer (1994 album)",
    "(film soundtrack)". Other wording ("Grease (Original Soundtrack Album)") is part of a
    release title and is not one.
    """

    if not album:
        return None
    match = _WIKIPEDIA_DISAMBIGUATOR.search(album)
    if match is None or not album[: match.start()].strip():
        return None
    qualifier = " ".join((match.group("qualifier") or "").split())
    if (
        qualifier
        and qualifier.casefold() != "film"
        and not _DISAMBIGUATOR_YEAR.fullmatch(qualifier)
        and not (artist and _artist_similarity(qualifier, artist) >= 0.80)
    ):
        return None
    return match.group(0).strip()


def without_catalog_disambiguator(
    album: str, *, artist: str | None = None, release_title: str | None = None
) -> str:
    """``album`` without its Wikipedia disambiguator, unless the release's own title has it."""

    marker = catalog_album_disambiguator(album, artist=artist)
    if marker is None or (
        release_title is not None
        and " ".join(release_title.split()).casefold() == " ".join(album.split()).casefold()
    ):
        return album
    return album.rstrip()[: -len(marker)].rstrip() or album


def _parse_matches(
    song_entities: Mapping[str, object],
    referenced_entities: Mapping[str, object],
    *,
    title: str,
    artist: str,
    retrieved_at: datetime,
    from_cache: bool,
) -> tuple[WikidataOriginalAlbumMatch, ...]:
    matches: list[WikidataOriginalAlbumMatch] = []
    for raw_song_id, entity in song_entities.items():
        song_id = _qid(raw_song_id)
        if not isinstance(entity, Mapping):
            raise ProviderResponseError("Wikidata song entity is invalid.")
        song_title = _entity_label(entity)
        if _similarity(title, song_title) < 0.90:
            continue
        claims = _claims(entity)
        performer_ids = _claim_entity_ids(claims, "P175")
        performers = {
            item: _entity_label(_required_entity(referenced_entities, item))
            for item in performer_ids
        }
        matching_ids = frozenset(
            item for item, label in performers.items() if _artist_similarity(artist, label) >= 0.90
        )
        if not matching_ids:
            continue
        for album_id in _performer_album_ids(claims, matching_ids):
            album_entity = _required_entity(referenced_entities, album_id)
            album_claims = _claims(album_entity)
            owners = _claim_entity_ids(album_claims, "P175")
            # A composition can name many performers and many source albums. Their
            # Cartesian product is not recording membership: bind the album's own
            # performer IDs to this requested performer, without guessing from dates.
            if not owners or not set(owners).issubset(matching_ids):
                continue
            # A label is Wikipedia's article title, not the release's (0.7.23).
            album = without_catalog_disambiguator(
                _entity_label(album_entity), artist=performers[owners[0]]
            )
            release_group_id = _claim_external_id(_claims(album_entity), "P436")
            release_date = _claim_release_date(_claims(album_entity), "P577")
            genres = _claim_labels(claims, "P136", referenced_entities) + _claim_labels(
                album_claims, "P136", referenced_entities
            )
            composers = _claim_labels(claims, "P86", referenced_entities)
            producers = _claim_labels(claims, "P162", referenced_entities) + _claim_labels(
                album_claims, "P162", referenced_entities
            )
            publishers = _claim_labels(album_claims, "P264", referenced_entities)
            matches.append(
                WikidataOriginalAlbumMatch(
                    song_entity_id=song_id,
                    title=song_title,
                    artist=performers[owners[0]],
                    album_entity_id=album_id,
                    album=album,
                    musicbrainz_release_group_id=release_group_id,
                    retrieved_at=_as_utc(retrieved_at),
                    from_cache=from_cache,
                    release_date=release_date,
                    genre=_joined_labels(genres),
                    composer=_joined_labels(composers),
                    producer=_joined_labels(producers),
                    publisher=_joined_labels(publishers),
                    performer_album_verified=True,
                    album_kind=(
                        "studio"
                        if "Q208569"
                        in (
                            _claim_entity_ids(album_claims, "P7937")
                            + _claim_entity_ids(album_claims, "P31")
                        )
                        # 0.7.97 part A (P3-11): a film or
                        # TV entity linked as the album; its publication date is the premiere.
                        else "film"
                        if set(_claim_entity_ids(album_claims, "P31")) & _SOURCE_KINDS
                        else None
                    ),
                )
            )
    return tuple(
        sorted(
            matches,
            key=lambda item: (
                item.album.casefold(),
                item.song_entity_id,
                item.album_entity_id,
            ),
        )
    )


def _parse_cached_matches(
    payload: Mapping[str, object], retrieved_at: datetime
) -> tuple[WikidataOriginalAlbumMatch, ...]:
    raw = payload.get("matches")
    if not isinstance(raw, list) or len(raw) > _MAX_RESULTS:
        raise ProviderResponseError("Cached Wikidata album matches are invalid.")
    matches: list[WikidataOriginalAlbumMatch] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise ProviderResponseError("Cached Wikidata album match is invalid.")
        if item.get("performer_album_verified") is not True:
            raise ProviderResponseError("Cached Wikidata performer-album proof is unavailable.")
        group_id = item.get("musicbrainz_release_group_id")
        matches.append(
            WikidataOriginalAlbumMatch(
                song_entity_id=_qid(item.get("song_entity_id")),
                title=_bounded_text(item.get("title"), "cached title"),
                artist=_bounded_text(item.get("artist"), "cached artist"),
                album_entity_id=_qid(item.get("album_entity_id")),
                # Answers cached before 0.7.23 kept the label's disambiguator.
                album=without_catalog_disambiguator(
                    _bounded_text(item.get("album"), "cached album"),
                    artist=_bounded_text(item.get("artist"), "cached artist"),
                ),
                musicbrainz_release_group_id=(
                    None if group_id is None else _uuid(group_id, "release-group ID")
                ),
                retrieved_at=_as_utc(retrieved_at),
                from_cache=True,
                release_date=_optional_partial_date(item.get("release_date")),
                genre=_optional_cached_text(item.get("genre"), "genre"),
                composer=_optional_cached_text(item.get("composer"), "composer"),
                producer=_optional_cached_text(item.get("producer"), "producer"),
                publisher=_optional_cached_text(item.get("publisher"), "publisher"),
                album_kind=(
                    str(item.get("album_kind"))
                    if item.get("album_kind") in {"studio", "film"}
                    else None
                ),
                performer_album_verified=True,
            )
        )
    return tuple(matches)


def _cache_document(match: WikidataOriginalAlbumMatch) -> dict[str, object]:
    return {
        "song_entity_id": match.song_entity_id,
        "title": match.title,
        "artist": match.artist,
        "album_entity_id": match.album_entity_id,
        "album": match.album,
        "musicbrainz_release_group_id": match.musicbrainz_release_group_id,
        "release_date": match.release_date,
        "genre": match.genre,
        "composer": match.composer,
        "producer": match.producer,
        "publisher": match.publisher,
        "album_kind": match.album_kind,
        "performer_album_verified": match.performer_album_verified,
    }


def _claims(entity: Mapping[str, object]) -> Mapping[str, object]:
    claims = entity.get("claims")
    if claims is None:
        return {}
    if not isinstance(claims, Mapping):
        raise ProviderResponseError("Wikidata claims are invalid.")
    return claims


def _performer_album_ids(
    claims: Mapping[str, object], performer_ids: frozenset[str]
) -> tuple[str, ...]:
    """Respect performer qualifiers on source-album statements as well as ownership."""
    _claim_entity_ids(claims, "P13602")  # Validate the bounded statement collection first.
    raw = claims.get("P13602", [])
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ProviderResponseError("Wikidata entity claims are invalid.")
    result: list[str] = []
    for statement in raw:
        value = _claim_value(statement)
        if not isinstance(value, Mapping):
            continue
        if not isinstance(statement, Mapping):
            raise ProviderResponseError("Wikidata claim statement is invalid.")
        qualifiers = statement.get("qualifiers", {})
        if not isinstance(qualifiers, Mapping):
            raise ProviderResponseError("Wikidata album qualifiers are invalid.")
        if "P175" in qualifiers:
            snaks = qualifiers["P175"]
            if not isinstance(snaks, list) or not 1 <= len(snaks) <= 32:
                raise ProviderResponseError("Wikidata album performer qualifiers are invalid.")
            qualified = _claim_entity_ids({"P175": [{"mainsnak": snak} for snak in snaks]}, "P175")
            if not qualified or not set(qualified).issubset(performer_ids):
                continue
            if any(_claim_value({"mainsnak": snak}) is None for snak in snaks):
                continue
        result.append(_qid(value.get("id")))
    return tuple(dict.fromkeys(result))


def _claim_entity_ids(claims: Mapping[str, object], property_id: str) -> tuple[str, ...]:
    raw = claims.get(property_id)
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > 32:
        raise ProviderResponseError("Wikidata entity claims are invalid.")
    result: list[str] = []
    for statement in raw:
        value = _claim_value(statement)
        if not isinstance(value, Mapping):
            continue
        result.append(_qid(value.get("id")))
    return tuple(dict.fromkeys(result))


def _claim_external_id(claims: Mapping[str, object], property_id: str) -> str | None:
    raw = claims.get(property_id)
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) > 32:
        raise ProviderResponseError("Wikidata external-ID claims are invalid.")
    for statement in raw:
        value = _claim_value(statement)
        if isinstance(value, str):
            return _uuid(value, "release-group ID")
    return None


def _claim_labels(
    claims: Mapping[str, object], property_id: str, entities: Mapping[str, object]
) -> tuple[str, ...]:
    return tuple(
        _entity_label(_required_entity(entities, entity_id))
        for entity_id in _claim_entity_ids(claims, property_id)[:8]
    )


def _joined_labels(values: tuple[str, ...]) -> str | None:
    unique = tuple(dict.fromkeys(values))
    joined = "; ".join(unique)
    if len(joined) > 4096:
        raise ProviderResponseError("Wikidata credit metadata is too long.")
    return joined or None


def _optional_cached_text(value: object, label: str) -> str | None:
    if value is None:
        return None
    return _bounded_text(value, f"cached {label}")


def _claim_release_date(claims: Mapping[str, object], property_id: str) -> str | None:
    raw = claims.get(property_id)
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) > 32:
        raise ProviderResponseError("Wikidata release-date claims are invalid.")
    for statement in raw:
        value = _claim_value(statement)
        if value is None:
            continue
        if not isinstance(value, Mapping):
            raise ProviderResponseError("Wikidata release-date claim is invalid.")
        raw_time = value.get("time")
        precision = value.get("precision")
        if (
            not isinstance(raw_time, str)
            or isinstance(precision, bool)
            or not isinstance(precision, int)
        ):
            raise ProviderResponseError("Wikidata release-date claim is invalid.")
        match = _WIKIDATA_TIME.fullmatch(raw_time)
        if match is None or precision not in (9, 10, 11):
            raise ProviderResponseError("Wikidata release date is unsupported.")
        year = int(match.group("year"))
        month = int(match.group("month"))
        day = int(match.group("day"))
        if not 1 <= year <= 9999:
            raise ProviderResponseError("Wikidata release date is invalid.")
        if precision == 9:
            return f"{year:04d}"
        if not 1 <= month <= 12:
            raise ProviderResponseError("Wikidata release date is invalid.")
        if precision == 10:
            return f"{year:04d}-{month:02d}"
        try:
            parsed = date(year, month, day)
        except ValueError as error:
            raise ProviderResponseError("Wikidata release date is invalid.") from error
        return parsed.isoformat()
    return None


def _optional_partial_date(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ProviderResponseError("Cached Wikidata release date is invalid.")
    patterns = (r"[0-9]{4}", r"[0-9]{4}-[0-9]{2}", r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
    if not any(re.fullmatch(pattern, value) for pattern in patterns):
        raise ProviderResponseError("Cached Wikidata release date is invalid.")
    year = int(value[:4])
    month = int(value[5:7]) if len(value) >= 7 else 1
    day = int(value[8:10]) if len(value) == 10 else 1
    try:
        date(year, month, day)
    except ValueError as error:
        raise ProviderResponseError("Cached Wikidata release date is invalid.") from error
    return value


def _claim_value(statement: object) -> object | None:
    if not isinstance(statement, Mapping):
        raise ProviderResponseError("Wikidata claim statement is invalid.")
    if statement.get("rank") == "deprecated":
        return None
    snak = statement.get("mainsnak")
    if not isinstance(snak, Mapping) or snak.get("snaktype") != "value":
        return None
    datavalue = snak.get("datavalue")
    if not isinstance(datavalue, Mapping):
        return None
    return datavalue.get("value")


def _required_entity(entities: Mapping[str, object], entity_id: str) -> Mapping[str, object]:
    entity = entities.get(entity_id)
    if not isinstance(entity, Mapping):
        raise ProviderResponseError("Wikidata referenced entity is unavailable.")
    return entity


def _entity_label(entity: Mapping[str, object]) -> str:
    labels = entity.get("labels")
    if not isinstance(labels, Mapping):
        raise ProviderResponseError("Wikidata entity label is unavailable.")
    english = labels.get("en")
    if not isinstance(english, Mapping):
        raise ProviderResponseError("Wikidata English entity label is unavailable.")
    return _bounded_text(english.get("value"), "entity label")


def _bounded_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProviderResponseError(f"Wikidata {label} must not be blank.")
    clean = value.strip()
    if len(clean) > 500:
        raise ProviderResponseError(f"Wikidata {label} is too long.")
    return clean


def _qid(value: object) -> str:
    if not isinstance(value, str) or _ENTITY_ID.fullmatch(value) is None:
        raise ProviderResponseError("Wikidata entity ID is invalid.")
    return value


def _uuid(value: object, label: str) -> str:
    try:
        return str(UUID(value))  # type: ignore[arg-type]
    except (ValueError, AttributeError, TypeError) as error:
        raise ProviderResponseError(f"Wikidata {label} is invalid.") from error


def _artist_similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, _normalize_artist(left), _normalize_artist(right)).ratio()


def _similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, _normalize(left), _normalize(right)).ratio()


def _normalize_artist(value: str) -> str:
    normalized = _normalize(value)
    return normalized[4:] if normalized.startswith("the ") else normalized


def _normalize(value: str) -> str:
    return " ".join(value.casefold().replace("&", " and ").replace("+", " and ").split())


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
