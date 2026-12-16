"""Optional structured album-art sources and a guarded broad image fallback."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from urllib.parse import urlencode, urlsplit, urlunsplit
from uuid import UUID

from beatneat import __version__
from beatneat.domain.release_identity import canonical_uuid
from beatneat.providers import lastfm_credit
from beatneat.providers.artist_images import UNSPECIFIED_CC_LICENCE, ArtistImage
from beatneat.providers.artwork_policy import (
    FANART_TV_ARTIST_IMAGE_POLICY,
    THEAUDIODB_ARTIST_IMAGE_POLICY,
    provider_artwork_url_permitted,
)
from beatneat.providers.cache import ProviderCache
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.credentials import CredentialResolver
from beatneat.providers.http import (
    HttpRequest,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
)

_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_MAX_RESULTS = 40
_ARTWORK_REQUEST_TIMEOUT_SECONDS = 12


class _CachedGateway:
    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None,
    ) -> None:
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def _cached(self, provider: str, key: str) -> Mapping[str, object] | None:
        record = self._cache.get(provider=provider, key=key, now=_utc(self._now()))
        return None if record is None else record.payload

    def _store(self, provider: str, key: str, payload: Mapping[str, object]) -> None:
        timestamp = _utc(self._now())
        self._cache.upsert(
            provider=provider,
            key=key,
            payload=payload,
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )

    def _artist_artwork(
        self,
        provider: str,
        artist_id: str,
        read: Callable[[], str],
        parse: Callable[[Mapping[str, object], str], tuple[ArtistImage, ...]],
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[ArtistImage, ...]:
        cache_key = f"artist-artwork:v1:{artist_id}"
        cached = self._cached(provider, cache_key)
        if cached is not None:
            return _cached_artist_images(cached, provider, artist_id)
        try:
            payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=read(),
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                    deadline_seconds=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                    is_cancelled=is_cancelled,
                )
            )
        except ProviderHttpError as exc:
            if exc.status == 404:
                return ()
            raise
        images = parse(payload, artist_id)
        if images:
            self._store(provider, cache_key, {"images": [asdict(image) for image in images]})
        return images


class FanartTvArtworkGateway(_CachedGateway):
    """Resolve album covers from Fanart.tv using an exact MusicBrainz release group."""

    provider_name = "Fanart.tv album"

    def __init__(
        self,
        *,
        credentials: CredentialResolver,
        credential_reference: str,
        musicbrainz_http_client: JsonHttpClient | None = None,
        musicbrainz_base: str = "https://musicbrainz.org/ws/2",
        **kwargs: object,
    ) -> None:
        """``musicbrainz_http_client``/``musicbrainz_base`` (0.7.78): the release group's
        artist is read on MusicBrainz's own client (its rate and breaker, a configured
        mirror); without them on this gateway's client, as before."""

        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._credentials = credentials
        self._credential_reference = credential_reference
        self._musicbrainz_http_client = musicbrainz_http_client
        self._musicbrainz_base = musicbrainz_base.rstrip("/")

    def artist_artwork(
        self, artist_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[ArtistImage, ...]:
        identity = _uuid(artist_id, "Fanart.tv artist")

        def url() -> str:
            key = self._credentials.resolve(self._credential_reference)
            if not key:
                raise RuntimeError("Fanart.tv credential is unavailable.")
            query = urlencode({"source": "musicbrainz", "api_key": key})
            return f"https://webservice.fanart.tv/v3.2/music/{identity}?{query}"

        return self._artist_artwork("fanarttv", identity, url, _fanart_artist_images, is_cancelled)

    def release_group_artwork(
        self,
        release_group_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        group_id = _uuid(release_group_id, "Fanart.tv release group")
        cache_key = f"release-group:v1:{group_id}"
        cached = self._cached("fanarttv", cache_key)
        if cached is not None:
            return _cached_images(cached, "fanarttv")
        key = self._credentials.resolve(self._credential_reference)
        if not key:
            raise RuntimeError("Fanart.tv credential is unavailable.")
        group = (self._musicbrainz_http_client or self._http_client).request_json(
            HttpRequest(
                method="GET",
                url=(
                    f"{self._musicbrainz_base}/release-group/{group_id}?"
                    + urlencode({"inc": "artist-credits", "fmt": "json"})
                ),
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )
        artist_id, artist_name = _musicbrainz_artist(group, group_id)
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=(
                    f"https://webservice.fanart.tv/v3.2/music/{artist_id}?"
                    + urlencode({"api_key": key})
                ),
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )
        images = _fanart_images(payload, group_id, artist_id, artist_name)
        normalized = _image_cache(images)
        self._store("fanarttv", cache_key, normalized)
        return images


class TheAudioDbArtworkGateway(_CachedGateway):
    """Search TheAudioDB by an exact artist and album pair."""

    provider_name = "TheAudioDB album"

    def __init__(
        self,
        *,
        credentials: CredentialResolver,
        credential_reference: str,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._credentials = credentials
        self._credential_reference = credential_reference

    def artist_artwork(
        self, artist_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[ArtistImage, ...]:
        identity = _uuid(artist_id, "TheAudioDB artist")

        def url() -> str:
            key = self._credentials.resolve(self._credential_reference)
            if not key or not key.isalnum() or len(key) > 128:
                raise RuntimeError("TheAudioDB credential is unavailable.")
            return f"https://www.theaudiodb.com/api/v1/json/{key}/artist-mb.php?i={identity}"

        return self._artist_artwork(
            "theaudiodb", identity, url, _audiodb_artist_images, is_cancelled
        )

    def search(
        self,
        *,
        artist: str,
        album: str | None,
        title: str | None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        del title
        if not album:
            return ()
        safe_artist, safe_album = _cue(artist), _cue(album)
        cache_key = _query_key(safe_artist, safe_album)
        cached = self._cached("theaudiodb", cache_key)
        if cached is not None:
            return _cached_images(cached, "theaudiodb")
        key = self._credentials.resolve(self._credential_reference)
        if not key or not key.isalnum() or len(key) > 128:
            raise RuntimeError("TheAudioDB credential is unavailable.")
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=(
                    f"https://www.theaudiodb.com/api/v1/json/{key}/searchalbum.php?"
                    + urlencode({"s": safe_artist, "a": safe_album})
                ),
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )
        images = _audiodb_images(payload, safe_artist, safe_album)
        self._store("theaudiodb", cache_key, _image_cache(images))
        return images


class LastFmArtworkGateway(_CachedGateway):
    """Search Last.fm album.getInfo using an exact artist and album pair."""

    provider_name = "Last.fm album"

    def __init__(
        self,
        *,
        credentials: CredentialResolver,
        credential_reference: str,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._credentials = credentials
        self._credential_reference = credential_reference

    def search(
        self,
        *,
        artist: str,
        album: str | None,
        title: str | None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        del title
        if not album:
            return ()
        safe_artist, safe_album = _cue(artist), _cue(album)
        cache_key = _query_key(safe_artist, safe_album)
        cached = self._cached("lastfm", cache_key)
        if cached is not None:
            return _cached_images(cached, "lastfm")
        key = self._credentials.resolve(self._credential_reference)
        if not key:
            raise RuntimeError("Last.fm credential is unavailable.")
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=(
                    "https://ws.audioscrobbler.com/2.0/?"
                    + urlencode(
                        {
                            "method": "album.getinfo",
                            "api_key": key,
                            "artist": safe_artist,
                            "album": safe_album,
                            "autocorrect": "0",
                            "format": "json",
                        }
                    )
                ),
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )
        images = _lastfm_images(payload, safe_artist, safe_album)
        self._store("lastfm", cache_key, _image_cache(images))
        return images


class BraveArtworkGateway(_CachedGateway):
    """Return strict-safe-search web thumbnails as manual-review artwork candidates."""

    provider_name = "Brave image search (manual review)"

    def __init__(
        self,
        *,
        credentials: CredentialResolver,
        credential_reference: str,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._credentials = credentials
        self._credential_reference = credential_reference

    def search(
        self,
        *,
        artist: str,
        album: str | None,
        title: str | None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        subject = album or title
        if not subject:
            return ()
        safe_artist, safe_subject = _cue(artist), _cue(subject)
        cache_key = _query_key(safe_artist, safe_subject)
        cached = self._cached("brave-images", cache_key)
        if cached is not None:
            return _cached_images(cached, "brave")
        key = self._credentials.resolve(self._credential_reference)
        if not key:
            raise RuntimeError("Brave Search credential is unavailable.")
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=(
                    "https://api.search.brave.com/res/v1/images/search?"
                    + urlencode(
                        {
                            "q": f'"{safe_artist}" "{safe_subject}" album cover',
                            "count": "24",
                            "country": "ALL",
                            "search_lang": "en",
                            "safesearch": "strict",
                        }
                    )
                ),
                headers={
                    "Accept": "application/json",
                    "User-Agent": _USER_AGENT,
                    "X-Subscription-Token": key,
                },
                body=None,
                timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )
        images = _brave_images(payload, safe_artist, safe_subject)
        # Cache only normalized proxy/provenance metadata, never page or image bytes.
        self._store("brave-images", cache_key, _image_cache(images))
        return images


def _fanart_artist_images(payload: Mapping[str, object], artist_id: str) -> tuple[ArtistImage, ...]:
    if canonical_uuid(payload.get("mbid_id")) != artist_id:
        return ()
    found: dict[str, ArtistImage] = {}
    for row in _list(payload.get("artistthumb"), _MAX_RESULTS):
        if not isinstance(row, Mapping):
            continue
        image_url = _artist_image_url(row.get("url"), "fanarttv", artist_id)
        if image_url is None:
            continue
        holder = _artwork_credit(row.get("copyright"))
        found[image_url] = ArtistImage(
            artist_id=artist_id,
            provider="fanarttv",
            image_url=image_url,
            source_url=f"https://fanart.tv/artist/{artist_id}",
            thumbnail_url=image_url.replace("/fanart/", "/preview/", 1),
            author=holder if holder and holder.casefold() != "unknown" else None,
            original_source_url=_origin_url(row.get("copyright_link")),
        )
    return tuple(found.values())


def _audiodb_artist_images(
    payload: Mapping[str, object], artist_id: str
) -> tuple[ArtistImage, ...]:
    matches = [
        row
        for row in _list(payload.get("artists"), _MAX_RESULTS)
        if isinstance(row, Mapping) and canonical_uuid(row.get("strMusicBrainzID")) == artist_id
    ]
    if len(matches) != 1:
        return ()
    (row,) = matches
    artist_key = _positive_int(row.get("idArtist"))
    image_url = _artist_image_url(row.get("strArtistThumb"), "theaudiodb", artist_id)
    if not artist_key or image_url is None:
        return ()
    licence = _text(row.get("strCreativeCommons"), 100).casefold()
    return (
        ArtistImage(
            artist_id=artist_id,
            provider="theaudiodb",
            image_url=image_url,
            source_url=f"https://www.theaudiodb.com/artist/{artist_key}",
            thumbnail_url=f"{image_url}/small",
            license_name=UNSPECIFIED_CC_LICENCE if licence == "yes" else None,
            author=_artwork_credit(row.get("strCreativeCommonsAttribution")),
        ),
    )


def _cached_artist_images(
    payload: Mapping[str, object], provider: str, artist_id: str
) -> tuple[ArtistImage, ...]:
    images: list[ArtistImage] = []
    for row in _list(payload.get("images"), _MAX_RESULTS):
        if not isinstance(row, dict):
            continue
        try:
            image = ArtistImage(**row)
        except (TypeError, ValueError):
            continue
        if (
            image.artist_id == artist_id
            and image.provider == provider
            and _artist_image_url(image.image_url, provider, artist_id) == image.image_url
        ):
            images.append(image)
    return tuple(images)


def _artwork_credit(value: object) -> str | None:
    text = _optional_text(value, 500)
    return " ".join(text.split()) if text else None


def _origin_url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 2048 or not value.isascii():
        return None
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and "." in parsed.hostname
            and parsed.username is None
            and parsed.password is None
            and parsed.port in {None, 443}
            and not any(character.isspace() or ord(character) < 32 for character in value)
        ):
            return urlunsplit(("https", parsed.hostname, parsed.path, "", ""))
    except ValueError:
        pass
    return None


def _artist_image_url(value: object, provider: str, artist_id: str) -> str | None:
    policy = (
        FANART_TV_ARTIST_IMAGE_POLICY if provider == "fanarttv" else THEAUDIODB_ARTIST_IMAGE_POLICY
    )
    try:
        url = _normalized_https(value, hosts=set(policy.allowed_hosts))
    except (ValueError, ProviderResponseError):
        return None
    parsed = urlsplit(url)
    if parsed.query or not policy.permits(url):
        return None
    if provider == "fanarttv":
        prefix = f"/fanart/music/{artist_id}/artistthumb/"
    else:
        prefix = "/images/media/artist/thumb/"
    if not parsed.path.startswith(prefix):
        return None
    name = parsed.path.removeprefix(prefix)
    return url if re.fullmatch(r"[a-zA-Z0-9._%~-]+\.(?:jpg|jpeg|png)", name, re.I) else None


def _musicbrainz_artist(payload: Mapping[str, object], group_id: str) -> tuple[str, str]:
    if payload.get("id") != group_id:
        raise ProviderResponseError("MusicBrainz release-group identity is invalid.")
    credits = payload.get("artist-credit")
    if not isinstance(credits, list) or not credits or len(credits) > 64:
        raise ProviderResponseError("MusicBrainz release-group artist credit is invalid.")
    first = credits[0]
    artist = first.get("artist") if isinstance(first, Mapping) else None
    if not isinstance(artist, Mapping):
        raise ProviderResponseError("MusicBrainz release-group artist is invalid.")
    return _uuid(artist.get("id"), "MusicBrainz artist"), _text(artist.get("name"), 300)


def _fanart_images(
    payload: Mapping[str, object], group_id: str, artist_id: str, artist_name: str
) -> tuple[CoverArtImage, ...]:
    albums = payload.get("albums", [])
    if not isinstance(albums, list) or len(albums) > 2_000:
        raise ProviderResponseError("Fanart.tv album response is invalid.")
    output: list[CoverArtImage] = []
    for album in albums:
        if not isinstance(album, Mapping) or album.get("release_group_id") != group_id:
            continue
        raw_images = album.get("albumcover", [])
        if not isinstance(raw_images, list) or len(raw_images) > _MAX_RESULTS:
            raise ProviderResponseError("Fanart.tv album covers are invalid.")
        for raw in raw_images:
            if not isinstance(raw, Mapping):
                continue
            url = _provider_url(raw.get("url"), "fanarttv")
            width = _positive_int(raw.get("width"), default=1000)
            height = _positive_int(raw.get("height"), default=1000)
            output.append(
                CoverArtImage(
                    image_id=_stable_id(raw.get("id"), url),
                    image_url=url,
                    thumbnail_urls=((str(max(width, height)), url),),
                    types=("Front",),
                    front=True,
                    back=False,
                    approved=True,
                    comment=f"{artist_name} · MusicBrainz album group",
                    provider_key="fanarttv",
                    provider_name="Fanart.tv",
                    provider_url=f"https://fanart.tv/artist/{artist_id}",
                )
            )
    return tuple(output)


def _audiodb_images(
    payload: Mapping[str, object], artist: str, album: str
) -> tuple[CoverArtImage, ...]:
    records = payload.get("album") or []
    if not isinstance(records, list) or len(records) > _MAX_RESULTS:
        raise ProviderResponseError("TheAudioDB album response is invalid.")
    output: list[CoverArtImage] = []
    for record in records:
        if not isinstance(record, Mapping):
            continue
        found_artist = _optional_text(record.get("strArtist"), 300)
        found_album = _optional_text(record.get("strAlbum"), 300)
        if (
            not found_artist
            or not found_album
            or not _exactish(artist, found_artist)
            or not _exactish(album, found_album)
        ):
            continue
        album_id = _text(record.get("idAlbum"), 32)
        urls = [record.get("strAlbumThumbHQ"), record.get("strAlbumThumb")]
        for index, raw_url in enumerate(dict.fromkeys(url for url in urls if url)):
            url = _provider_url(raw_url, "theaudiodb")
            output.append(
                CoverArtImage(
                    image_id=_stable_id(f"{album_id}:{index}", url),
                    image_url=url,
                    thumbnail_urls=(),
                    types=("Front",),
                    front=True,
                    back=False,
                    approved=True,
                    comment=f"{found_artist} · {found_album}",
                    provider_key="theaudiodb",
                    provider_name="TheAudioDB",
                    provider_url=f"https://www.theaudiodb.com/album/{album_id}",
                )
            )
    return tuple(output)


def _lastfm_images(
    payload: Mapping[str, object], artist: str, album: str
) -> tuple[CoverArtImage, ...]:
    record = payload.get("album")
    if not isinstance(record, Mapping):
        return ()
    found_artist = _optional_text(record.get("artist"), 300)
    found_album = _optional_text(record.get("name"), 300)
    if (
        not found_artist
        or not found_album
        or not _exactish(artist, found_artist)
        or not _exactish(album, found_album)
    ):
        return ()
    provider_url = lastfm_credit.catalog_link(
        _normalized_https(record.get("url"), hosts={"www.last.fm", "last.fm"})
    )
    if provider_url == lastfm_credit.HOME:
        provider_url = lastfm_credit.music_page(found_artist, found_album)
    raw_images = record.get("image", [])
    if not isinstance(raw_images, list) or len(raw_images) > 12:
        raise ProviderResponseError("Last.fm album images are invalid.")
    sizes = {"small": 34, "medium": 64, "large": 174, "extralarge": 300, "mega": 600}
    output: list[CoverArtImage] = []
    for raw in raw_images:
        if not isinstance(raw, Mapping):
            continue
        raw_url = raw.get("#text")
        if not raw_url:
            continue
        url = _provider_url(raw_url, "lastfm")
        dimension = sizes.get(str(raw.get("size", "")).casefold(), 0)
        output.append(
            CoverArtImage(
                image_id=_stable_id(raw.get("size"), url),
                image_url=url,
                thumbnail_urls=((str(dimension), url),) if dimension else (),
                types=("Front",),
                front=True,
                back=False,
                approved=True,
                comment=f"{found_artist} · {found_album}",
                provider_key="lastfm",
                provider_name="Last.fm",
                provider_url=provider_url,
            )
        )
    return tuple(sorted(output, key=lambda image: -image.preferred_thumbnail_dimension))


def _brave_images(
    payload: Mapping[str, object], artist: str, subject: str
) -> tuple[CoverArtImage, ...]:
    results = payload.get("results", [])
    if not isinstance(results, list) or len(results) > 200:
        raise ProviderResponseError("Brave image response is invalid.")
    output: list[CoverArtImage] = []
    for raw in results[:_MAX_RESULTS]:
        if not isinstance(raw, Mapping):
            continue
        context = " ".join(
            value
            for key in ("title", "description")
            if (value := _optional_text(raw.get(key), 1000))
        )
        if not _contains_cue(context, artist) or not _contains_cue(context, subject):
            continue
        thumbnail = raw.get("thumbnail")
        thumbnail_url = thumbnail.get("src") if isinstance(thumbnail, Mapping) else thumbnail
        url = _provider_url(thumbnail_url, "brave")
        properties = raw.get("properties")
        width = (
            _positive_int(properties.get("width"), default=500)
            if isinstance(properties, Mapping)
            else 500
        )
        height = (
            _positive_int(properties.get("height"), default=500)
            if isinstance(properties, Mapping)
            else 500
        )
        ratio = width / height
        if min(width, height) < 300 or not 0.75 <= ratio <= 1.33:
            continue
        provider_url = _normalized_https(raw.get("url"), allow_any_public_host=True)
        output.append(
            CoverArtImage(
                image_id=_stable_id(None, url),
                image_url=url,
                thumbnail_urls=((str(max(width, height)), url),),
                types=("Front", "Manual review"),
                front=True,
                back=False,
                approved=False,
                comment=f"Manual web candidate · {context[:240]}",
                provider_key="brave",
                provider_name="Brave Image Search",
                provider_url=provider_url,
            )
        )
    return tuple(output[:8])


def _image_cache(images: tuple[CoverArtImage, ...]) -> dict[str, object]:
    return {
        "images": [
            {
                "image_id": image.image_id,
                "image_url": image.image_url,
                "thumbnail_urls": list(image.thumbnail_urls),
                "types": list(image.types),
                "front": image.front,
                "back": image.back,
                "approved": image.approved,
                "comment": image.comment,
                "provider_key": image.provider_key,
                "provider_name": image.provider_name,
                "provider_url": image.provider_url,
            }
            for image in images
        ]
    }


def _cached_images(
    payload: Mapping[str, object], expected_provider: str
) -> tuple[CoverArtImage, ...]:
    raw_images = payload.get("images")
    if not isinstance(raw_images, list) or len(raw_images) > _MAX_RESULTS:
        raise ProviderResponseError("Cached album artwork response is invalid.")
    output: list[CoverArtImage] = []
    for raw in raw_images:
        if not isinstance(raw, Mapping) or raw.get("provider_key") != expected_provider:
            raise ProviderResponseError("Cached album artwork provider identity is invalid.")
        image_url = _provider_url(raw.get("image_url"), expected_provider)
        provider_url = _normalized_https(raw.get("provider_url"), allow_any_public_host=True)
        if expected_provider == "lastfm":
            provider_url = lastfm_credit.catalog_link(provider_url)
        raw_thumbnails = raw.get("thumbnail_urls")
        if not isinstance(raw_thumbnails, list) or len(raw_thumbnails) > 12:
            raise ProviderResponseError("Cached album artwork thumbnails are invalid.")
        thumbnails = tuple(
            (_text(item[0], 20), _provider_url(item[1], expected_provider))
            for item in raw_thumbnails
            if isinstance(item, list) and len(item) == 2
        )
        output.append(
            CoverArtImage(
                image_id=_positive_int(raw.get("image_id")),
                image_url=image_url,
                thumbnail_urls=thumbnails,
                types=tuple(_text(value, 100) for value in _list(raw.get("types"), 16)),
                front=_bool(raw.get("front")),
                back=_bool(raw.get("back")),
                approved=_bool(raw.get("approved")),
                comment=_optional_text(raw.get("comment"), 600),
                provider_key=expected_provider,  # type: ignore[arg-type]
                provider_name=_text(raw.get("provider_name"), 100),
                provider_url=provider_url,
            )
        )
    return tuple(output)


def _provider_url(value: object, provider: str) -> str:
    url = _normalized_https(value, allow_any_public_host=True)
    if not provider_artwork_url_permitted(provider, url):
        raise ProviderResponseError("Album artwork URL is outside its provider policy.")
    return url


def _normalized_https(
    value: object,
    *,
    hosts: set[str] | None = None,
    allow_any_public_host: bool = False,
) -> str:
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ProviderResponseError("Artwork provenance URL is invalid.")
    parsed = urlsplit(value)
    host = (parsed.hostname or "").casefold()
    if (
        parsed.scheme.casefold() not in {"http", "https"}
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 443}
        or (hosts is not None and host not in hosts)
        or (not allow_any_public_host and hosts is None)
    ):
        raise ProviderResponseError("Artwork provenance URL is invalid.")
    return urlunsplit(("https", host, parsed.path or "/", parsed.query, ""))


def _cue(value: str) -> str:
    clean = " ".join(value.strip().split())
    if not clean or len(clean) > 300 or "\x00" in clean:
        raise ValueError("Artwork search cues must be non-empty bounded text.")
    return clean


def _query_key(*values: str) -> str:
    return "album-search:v1:" + hashlib.sha256("\0".join(values).casefold().encode()).hexdigest()


def _catalog(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).casefold()
    return " ".join(
        "".join(character if character.isalnum() else " " for character in normalized).split()
    )


def _exactish(expected: str, actual: str) -> bool:
    left, right = _catalog(expected), _catalog(actual)
    return left == right or SequenceMatcher(None, left, right).ratio() >= 0.94


def _contains_cue(context: str, cue: str) -> bool:
    context_words = set(_catalog(context).split())
    cue_words = [word for word in _catalog(cue).split() if len(word) > 1]
    return (
        bool(cue_words)
        and sum(word in context_words for word in cue_words) / len(cue_words) >= 0.75
    )


def _stable_id(value: object, url: str) -> int:
    if isinstance(value, str) and value.isdecimal() and 1 <= int(value) < 2**63:
        return int(value)
    return int.from_bytes(hashlib.sha256(url.encode()).digest()[:7], "big") + 1


def _positive_int(value: object, *, default: int | None = None) -> int:
    if isinstance(value, str) and value.isdecimal():
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value < 2**31:
        return value
    if default is not None:
        return default
    raise ProviderResponseError("Artwork numeric field is invalid.")


def _text(value: object, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise ProviderResponseError("Artwork text field is invalid.")
    return value.strip()


def _optional_text(value: object, maximum: int) -> str | None:
    if value is None or value == "":
        return None
    return _text(value, maximum)


def _list(value: object, maximum: int) -> list[object]:
    if not isinstance(value, list) or len(value) > maximum:
        raise ProviderResponseError("Artwork collection field is invalid.")
    return value


def _bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise ProviderResponseError("Artwork Boolean field is invalid.")
    return value


def _uuid(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise ProviderResponseError(f"{label} is invalid.")
    try:
        return str(UUID(value))
    except ValueError as exc:
        raise ProviderResponseError(f"{label} is invalid.") from exc


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
