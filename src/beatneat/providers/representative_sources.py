"""Catalog reads for representative covers: the act's albums and the act's pictures (0.7.86).

Three small gateways over sources BeatNeat already uses, each through the caller's
rate-limited JSON client and the provider cache (no new keys):

* :class:`DeezerArtistGateway`: an artist's picture (``picture_xl``, 1000 px), the artist's
  albums with their release dates and covers (``/artist/{id}/albums``) and the albums a song of
  the artist appears on (the track search);
* :class:`DiscogsArtistImageGateway`: the images of an artist's Discogs page (the stored
  token's database search, then ``/artists/{id}``);
* :class:`MusicBrainzArtistGateway`: an artist's MusicBrainz identity, the Wikidata item its
  page links (``inc=url-rels``; the item's image, P18, is read through
  ``WikidataGateway.entity_image_files``) and its album and EP release groups with their first
  release dates (their Cover Art Archive fronts are read by the existing gateway).

An artist matches only by its normalized name ("The", accents, "&"/"and" and punctuation folded),
never another act of a similar name.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, cast
from urllib.parse import urlencode
from uuid import UUID

from beatneat import __version__
from beatneat.providers.artwork_policy import provider_artwork_url_permitted
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import (
    HttpRequest,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
)

_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_DEEZER_API: Final = "https://api.deezer.com"
_DISCOGS_API: Final = "https://api.discogs.com"
_MUSICBRAINZ_BASE: Final = "https://musicbrainz.org/ws/2"
_NEGATIVE_CACHE_HOURS: Final = 6
_MAX_ROWS: Final = 100
_MAX_TEXT: Final = 500
_TIMEOUT: Final = 15
_WIKIDATA_ITEM = re.compile(r"^https?://(?:www\.)?wikidata\.org/wiki/(Q[1-9][0-9]{0,15})$")
_DATE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")


def artist_key(value: str | None) -> str:
    """An act's name folded for matching: accents, case, "The", "&"/"and", punctuation."""

    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = text.casefold().replace("&", " and ").replace("+", " and ")
    text = re.sub(r"[^\w\s]", " ", text)
    words = [word for word in text.split() if word]
    if words and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def year_of(value: str | None) -> int | None:
    match = _DATE.match((value or "").strip())
    return None if match is None else int(match.group(1))


@dataclass(frozen=True, slots=True)
class DeezerArtist:
    artist_id: int
    name: str
    picture_url: str | None


@dataclass(frozen=True, slots=True)
class DeezerAlbum:
    album_id: int
    title: str
    cover_url: str
    release_date: str | None = None
    record_type: str | None = None
    artist: str | None = None

    @property
    def year(self) -> int | None:
        return year_of(self.release_date)


@dataclass(frozen=True, slots=True)
class DiscogsArtistImage:
    artist_id: int
    artist: str
    image_url: str
    width: int | None
    height: int | None
    primary: bool
    position: int


@dataclass(frozen=True, slots=True)
class MusicBrainzArtist:
    artist_id: str
    name: str
    score: int


@dataclass(frozen=True, slots=True)
class MusicBrainzArtworkArtist:
    artist_id: str
    name: str
    wikidata_item: str | None


@dataclass(frozen=True, slots=True)
class MusicBrainzReleaseGroup:
    release_group_id: str
    title: str
    first_release_date: str | None
    primary_type: str | None
    secondary_types: tuple[str, ...] = ()

    @property
    def year(self) -> int | None:
        return year_of(self.first_release_date)


class _CachedJson:
    """One provider's cached JSON reads (positive results for ``cache_days``, misses 6 h)."""

    def __init__(
        self,
        provider: str,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None,
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("Provider cache duration must be at least one day.")
        self._provider = provider
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def read(
        self,
        key: str,
        url: str,
        parse: Callable[[Mapping[str, object]], Mapping[str, Any]],
        *,
        headers: Mapping[str, str] | None = None,
        empty: Callable[[Mapping[str, Any]], bool],
        is_cancelled: Callable[[], bool] | None = None,
        missing_is_empty: bool = False,
    ) -> Mapping[str, Any]:
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider=self._provider, key=key, now=timestamp)
        if cached is not None:
            return cached.payload
        try:
            payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=url,
                    headers={
                        "Accept": "application/json",
                        "User-Agent": _USER_AGENT,
                        **dict(headers or {}),
                    },
                    body=None,
                    timeout=_TIMEOUT,
                    is_cancelled=is_cancelled,
                )
            )
        except ProviderHttpError as exc:
            if not (missing_is_empty and exc.status == 404):
                raise
            payload = {}
        parsed = parse(payload)
        self._cache.upsert(
            provider=self._provider,
            key=key,
            payload=dict(parsed),
            retrieved_at=timestamp,
            expires_at=(
                timestamp + timedelta(hours=_NEGATIVE_CACHE_HOURS)
                if empty(parsed)
                else None
                if self._cache_days is None
                else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return parsed


class DeezerArtistGateway:
    """Deezer's artist search, artist albums and track search (no key; at most 2 per second)."""

    provider_name = "Deezer artist"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 30,
    ) -> None:
        if http_client.requests_per_second > 2.0:
            raise ValueError("Deezer allows at most two requests per second.")
        self._json = _CachedJson(
            "deezer", http_client=http_client, cache=cache, now=now, cache_days=cache_days
        )

    def artist(
        self, name: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> DeezerArtist | None:
        """The Deezer artist whose name is ``name`` (normalized), or None."""

        found = self.artists(name, is_cancelled=is_cancelled)
        return found[0] if found else None

    def artists(
        self, name: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> list[DeezerArtist]:
        """0.7.96 part B: every Deezer artist named ``name`` (normalized), in
        Deezer's order: same-name acts (a rap duo called "South Park") are weighed by the
        caller (same response and cache as :meth:`artist`)."""

        wanted = artist_key(name)
        if not wanted or len(name) > 300:
            return []
        payload = self._json.read(
            "representative-artist:v1:" + _digest(wanted),
            f"{_DEEZER_API}/search/artist?" + urlencode({"q": name, "limit": "10"}),
            lambda raw: {"artists": _deezer_artists(raw)},
            empty=lambda parsed: not parsed["artists"],
            is_cancelled=is_cancelled,
        )
        found: list[DeezerArtist] = []
        for row in payload.get("artists", []):
            if isinstance(row, Mapping) and artist_key(str(row.get("name"))) == wanted:
                picture = row.get("picture_url")
                found.append(
                    DeezerArtist(
                        artist_id=int(row["artist_id"]),
                        name=str(row["name"]),
                        picture_url=picture if isinstance(picture, str) else None,
                    )
                )
        return found

    def albums(
        self, artist_id: int, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[DeezerAlbum, ...]:
        """The artist's albums, EPs and singles with covers, as Deezer lists them."""

        if isinstance(artist_id, bool) or not isinstance(artist_id, int) or artist_id < 1:
            raise ValueError("A Deezer artist id is a positive integer.")
        payload = self._json.read(
            f"representative-artist-albums:v1:{artist_id}",
            f"{_DEEZER_API}/artist/{artist_id}/albums?" + urlencode({"limit": str(_MAX_ROWS)}),
            lambda raw: {"albums": _deezer_albums(raw, nested=False)},
            empty=lambda parsed: not parsed["albums"],
            is_cancelled=is_cancelled,
        )
        return _albums_from(payload)

    def song_albums(
        self, artist: str, title: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[DeezerAlbum, ...]:
        """The albums a song of ``artist`` titled ``title`` appears on (the track search)."""

        if not artist.strip() or not title.strip() or len(artist) > 300 or len(title) > 300:
            return ()
        query = f'artist:"{artist}" track:"{title}"'
        payload = self._json.read(
            "representative-song-albums:v1:" + _digest(f"{artist_key(artist)}\0{title.casefold()}"),
            f"{_DEEZER_API}/search?" + urlencode({"q": query, "limit": "25"}),
            lambda raw: {"albums": _deezer_albums(raw, nested=True)},
            empty=lambda parsed: not parsed["albums"],
            is_cancelled=is_cancelled,
        )
        wanted = artist_key(artist)
        return tuple(album for album in _albums_from(payload) if artist_key(album.artist) == wanted)


class DiscogsArtistImageGateway:
    """The images of an artist's Discogs page (database search needs the stored token)."""

    provider_name = "Discogs artist"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        token: str,
        cache_days: int | None = 30,
    ) -> None:
        if not token:
            raise ValueError("Discogs artist images need the stored Discogs token.")
        if http_client.requests_per_second > 1.0:
            raise ValueError("Discogs allows at most one authenticated request per second.")
        self._json = _CachedJson(
            "discogs", http_client=http_client, cache=cache, now=now, cache_days=cache_days
        )
        self._token = token

    def artist_images(
        self, name: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[DiscogsArtistImage, ...]:
        wanted = artist_key(name)
        if not wanted or len(name) > 300:
            return ()
        headers = {"Authorization": f"Discogs token={self._token}"}
        search = self._json.read(
            "representative-artist-search:v1:" + _digest(wanted),
            f"{_DISCOGS_API}/database/search?"
            + urlencode({"type": "artist", "q": name, "per_page": "10"}),
            lambda raw: {"artists": _discogs_artists(raw)},
            headers=headers,
            empty=lambda parsed: not parsed["artists"],
            is_cancelled=is_cancelled,
        )
        match = next(
            (
                row
                for row in search.get("artists", [])
                if isinstance(row, Mapping) and artist_key(_discogs_name(row.get("name"))) == wanted
            ),
            None,
        )
        if match is None:
            return ()
        artist_id = int(match["artist_id"])
        page = self._json.read(
            f"representative-artist-images:v1:{artist_id}",
            f"{_DISCOGS_API}/artists/{artist_id}",
            lambda raw: {"name": raw.get("name"), "images": _discogs_images(raw)},
            headers=headers,
            empty=lambda parsed: not parsed["images"],
            is_cancelled=is_cancelled,
            missing_is_empty=True,
        )
        images = page.get("images", [])
        result = [
            DiscogsArtistImage(
                artist_id=artist_id,
                artist=str(page.get("name") or match["name"]),
                image_url=str(image["image_url"]),
                width=image.get("width") if isinstance(image.get("width"), int) else None,
                height=image.get("height") if isinstance(image.get("height"), int) else None,
                primary=bool(image.get("primary")),
                position=position,
            )
            for position, image in enumerate(images)
            if isinstance(image, Mapping)
            and provider_artwork_url_permitted("discogs", str(image.get("image_url")))
        ]
        return tuple(sorted(result, key=lambda item: (not item.primary, item.position)))


class MusicBrainzArtistGateway:
    """An artist's MusicBrainz id, its Wikidata item and its album release groups."""

    provider_name = "MusicBrainz artist"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 30,
        base_url: str | None = None,
    ) -> None:
        base = _MUSICBRAINZ_BASE if base_url is None else base_url.rstrip("/")
        if base == _MUSICBRAINZ_BASE and http_client.requests_per_second > 1.0:
            raise ValueError("MusicBrainz allows at most one request per second.")
        if not base.endswith("/ws/2"):
            raise ValueError("A MusicBrainz web service base ends with /ws/2.")
        self._base = base
        self._json = _CachedJson(
            "musicbrainz", http_client=http_client, cache=cache, now=now, cache_days=cache_days
        )

    def artist(
        self, name: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> MusicBrainzArtist | None:
        """The MusicBrainz artist named ``name`` (normalized, search score at least 90)."""

        wanted = artist_key(name)
        if not wanted or len(name) > 300:
            return None
        escaped = name.replace("\\", "\\\\").replace('"', '\\"')
        payload = self._json.read(
            "representative-artist:v1:" + _digest(wanted),
            f"{self._base}/artist?"
            + urlencode({"query": f'artist:"{escaped}"', "fmt": "json", "limit": "5"}),
            lambda raw: {"artists": _musicbrainz_artists(raw)},
            empty=lambda parsed: not parsed["artists"],
            is_cancelled=is_cancelled,
        )
        for row in payload.get("artists", []):
            if (
                isinstance(row, Mapping)
                and int(row.get("score", 0)) >= 90
                and artist_key(str(row.get("name"))) == wanted
            ):
                return MusicBrainzArtist(
                    artist_id=str(row["artist_id"]), name=str(row["name"]), score=int(row["score"])
                )
        return None

    def wikidata_item(
        self, artist_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> str | None:
        """The Wikidata item (``Q...``) the artist's MusicBrainz page links, or None."""

        identity = _mbid(artist_id)
        payload = self._json.read(
            f"representative-artist-wikidata:v1:{identity}",
            f"{self._base}/artist/{identity}?" + urlencode({"inc": "url-rels", "fmt": "json"}),
            lambda raw: {"wikidata": _wikidata_relation(raw)},
            empty=lambda parsed: parsed["wikidata"] is None,
            is_cancelled=is_cancelled,
            missing_is_empty=True,
        )
        item = payload.get("wikidata")
        return item if isinstance(item, str) else None

    def artwork_artist(
        self, artist_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> MusicBrainzArtworkArtist | None:
        """Look up a supplied artist ID without following a name search or a merged ID."""
        identity = _mbid(artist_id)
        payload = self._json.read(
            f"artist-artwork:v1:{identity}",
            f"{self._base}/artist/{identity}?" + urlencode({"inc": "url-rels", "fmt": "json"}),
            lambda raw: _artwork_artist(raw, identity),
            empty=lambda parsed: not parsed,
            is_cancelled=is_cancelled,
            missing_is_empty=True,
        )
        name = _optional_text(payload.get("name"))
        if name is None or payload.get("id") != identity:
            return None
        item = _optional_text(payload.get("wikidata"))
        return MusicBrainzArtworkArtist(identity, name, item)

    def release_groups(
        self, artist_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[MusicBrainzReleaseGroup, ...]:
        """The artist's album and EP release groups (at most 100), with first release dates."""

        identity = _mbid(artist_id)
        payload = self._json.read(
            f"representative-artist-groups:v1:{identity}",
            f"{self._base}/release-group?"
            + urlencode(
                {"artist": identity, "type": "album|ep", "fmt": "json", "limit": str(_MAX_ROWS)}
            ),
            lambda raw: {"groups": _musicbrainz_groups(raw)},
            empty=lambda parsed: not parsed["groups"],
            is_cancelled=is_cancelled,
            missing_is_empty=True,
        )
        groups: list[MusicBrainzReleaseGroup] = []
        for row in payload.get("groups", []):
            if not isinstance(row, Mapping):
                continue
            groups.append(
                MusicBrainzReleaseGroup(
                    release_group_id=str(row["release_group_id"]),
                    title=str(row["title"]),
                    first_release_date=_optional_text(row.get("first_release_date")),
                    primary_type=_optional_text(row.get("primary_type")),
                    secondary_types=tuple(
                        str(item) for item in row.get("secondary_types") or () if item
                    ),
                )
            )
        return tuple(groups)


# -- parsing -----------------------------------------------------------------------------------


def _rows(payload: Mapping[str, object], key: str, label: str) -> list[Mapping[str, object]]:
    if "error" in payload and key not in payload:
        raise ProviderResponseError(f"{label} returned a provider error.")
    rows = payload.get(key, [])
    if rows is None:
        return []
    if not isinstance(rows, list) or len(rows) > 2 * _MAX_ROWS:
        raise ProviderResponseError(f"{label} response is invalid or too large.")
    return [cast(Mapping[str, object], row) for row in rows if isinstance(row, Mapping)]


def _deezer_artists(payload: Mapping[str, object]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in _rows(payload, "data", "Deezer artist search"):
        artist_id, name = row.get("id"), _optional_text(row.get("name"))
        if not _positive(artist_id) or name is None:
            continue
        picture = row.get("picture_xl")
        result.append(
            {
                "artist_id": artist_id,
                "name": name,
                "picture_url": (
                    picture
                    if isinstance(picture, str)
                    and "/images/artist//" not in picture
                    and provider_artwork_url_permitted("deezer", picture)
                    else None
                ),
            }
        )
    return result


def _deezer_albums(payload: Mapping[str, object], *, nested: bool) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[int] = set()
    for row in _rows(payload, "data", "Deezer albums"):
        album = row.get("album") if nested else row
        if not isinstance(album, Mapping):
            continue
        album_id, title = album.get("id"), _optional_text(album.get("title"))
        cover = album.get("cover_xl")
        if (
            not _positive(album_id)
            or title is None
            or not isinstance(cover, str)
            or "/images/cover//" in cover
            or not provider_artwork_url_permitted("deezer", cover)
            or cast(int, album_id) in seen
        ):
            continue
        seen.add(cast(int, album_id))
        artist = row.get("artist")
        result.append(
            {
                "album_id": album_id,
                "title": title,
                "cover_url": cover,
                "release_date": _optional_text(album.get("release_date")),
                "record_type": _optional_text(album.get("record_type")),
                "artist": _optional_text(artist.get("name"))
                if isinstance(artist, Mapping)
                else None,
            }
        )
    return result


def _albums_from(payload: Mapping[str, Any]) -> tuple[DeezerAlbum, ...]:
    albums: list[DeezerAlbum] = []
    for row in payload.get("albums", []):
        if not isinstance(row, Mapping):
            continue
        albums.append(
            DeezerAlbum(
                album_id=int(row["album_id"]),
                title=str(row["title"]),
                cover_url=str(row["cover_url"]),
                release_date=_optional_text(row.get("release_date")),
                record_type=_optional_text(row.get("record_type")),
                artist=_optional_text(row.get("artist")),
            )
        )
    return tuple(albums)


def _discogs_name(value: object) -> str:
    """A Discogs artist name without its disambiguation number ("Prince (2)")."""

    return re.sub(r"\s+\(\d+\)$", "", str(value or ""))


def _discogs_artists(payload: Mapping[str, object]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in _rows(payload, "results", "Discogs artist search"):
        artist_id, name = row.get("id"), _optional_text(row.get("title"))
        if row.get("type") not in {None, "artist"} or not _positive(artist_id) or name is None:
            continue
        result.append({"artist_id": artist_id, "name": name})
    return result


def _discogs_images(payload: Mapping[str, object]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in _rows(payload, "images", "Discogs artist"):
        uri = row.get("uri")
        if not isinstance(uri, str) or not provider_artwork_url_permitted("discogs", uri):
            continue
        width, height = row.get("width"), row.get("height")
        result.append(
            {
                "image_url": uri,
                "width": width if _positive(width) else None,
                "height": height if _positive(height) else None,
                "primary": row.get("type") == "primary",
            }
        )
    return result[:12]


def _musicbrainz_artists(payload: Mapping[str, object]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in _rows(payload, "artists", "MusicBrainz artist search"):
        name = _optional_text(row.get("name"))
        score = row.get("score")
        try:
            identity = _mbid(str(row.get("id")))
        except ValueError:
            continue
        if name is None or not isinstance(score, int) or isinstance(score, bool):
            continue
        result.append({"artist_id": identity, "name": name, "score": score})
    return result


def _wikidata_relation(payload: Mapping[str, object]) -> str | None:
    return next(iter(_wikidata_relations(payload)), None)


def _wikidata_relations(payload: Mapping[str, object]) -> tuple[str, ...]:
    items: dict[str, None] = {}
    for relation in _rows(payload, "relations", "MusicBrainz artist relations"):
        if relation.get("type") != "wikidata":
            continue
        url = relation.get("url")
        resource = url.get("resource") if isinstance(url, Mapping) else None
        match = _WIKIDATA_ITEM.match(str(resource or ""))
        if match is not None:
            items[match.group(1)] = None
    return tuple(items)


def _artwork_artist(payload: Mapping[str, object], identity: str) -> Mapping[str, object]:
    name = _optional_text(payload.get("name"))
    if payload.get("id") != identity or name is None:
        return {}
    items = _wikidata_relations(payload)
    return {"id": identity, "name": name, "wikidata": items[0] if len(items) == 1 else None}


def _musicbrainz_groups(payload: Mapping[str, object]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in _rows(payload, "release-groups", "MusicBrainz release groups"):
        title = _optional_text(row.get("title"))
        try:
            identity = _mbid(str(row.get("id")))
        except ValueError:
            continue
        if title is None:
            continue
        secondary = row.get("secondary-types")
        result.append(
            {
                "release_group_id": identity,
                "title": title,
                "first_release_date": _optional_text(row.get("first-release-date")),
                "primary_type": _optional_text(row.get("primary-type")),
                "secondary_types": [str(item) for item in secondary or () if isinstance(item, str)][
                    :8
                ]
                if isinstance(secondary, list)
                else [],
            }
        )
    return result


def _mbid(value: str) -> str:
    try:
        return str(UUID(value))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("A MusicBrainz id is a UUID.") from exc


def _optional_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text[:_MAX_TEXT] or None


def _positive(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


__all__ = [
    "DeezerAlbum",
    "DeezerArtist",
    "DeezerArtistGateway",
    "DiscogsArtistImage",
    "DiscogsArtistImageGateway",
    "MusicBrainzArtist",
    "MusicBrainzArtistGateway",
    "MusicBrainzReleaseGroup",
    "artist_key",
    "year_of",
]
