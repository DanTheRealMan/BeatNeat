"""Store song searches for hard-track identification evidence (0.8.37 part AC, off by default).

Apple's iTunes Search (``entity=song``), asked with plain words ("artist title"): every song with
its album, release date, length and track position, singles and compilations included
(``application.hard_track_evidence.catalog_suggestions`` prefers an artist album and checks the
length). Research's original-album catalogue (``itunes.ItunesOriginalAlbumGateway``) keeps only
verified artist albums.

Deezer is not used for identification (its terms), so 0.8.59
removed Deezer's song search and the Apple and Deezer choice of
``research_catalog_identity_evidence``.

Only text leaves the machine (an artist and a title). Apple documents about 20 calls a minute.
Answers are cached.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlencode

from beatneat import __version__
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import HttpRequest, JsonHttpClient

_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_MAX_TEXT = 200
APPLE_MAX_REQUESTS_PER_SECOND = 0.34


@dataclass(frozen=True, slots=True)
class StoreSong:
    """One store song: its title, artist, album, release date and length."""

    source: str
    title: str
    artist: str
    album: str | None
    release_date: str | None
    duration_seconds: float | None
    url: str | None = None
    verified_album: bool = False


def _clean(value: object) -> str | None:
    text = " ".join(str(value or "").split())
    if not text or len(text) > _MAX_TEXT or any(ord(ch) < 32 for ch in text):
        return None
    return text


class _CachedSearch:
    provider = ""

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        now: Callable[[], datetime],
        cache: ProviderCache | None = None,
        cache_days: int | None = 30,
    ) -> None:
        self._http_client = http_client
        self._now = now
        self._cache = cache
        self._cache_days = cache_days

    def _json(self, url: str) -> dict[str, object]:
        key = "song-search:v1:" + hashlib.sha256(url.encode()).hexdigest()
        timestamp = self._now()
        if self._cache is not None:
            cached = self._cache.get(provider=self.provider, key=key, now=timestamp)
            if cached is not None:
                return dict(cached.payload)
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=url,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                maximum_response_bytes=2_000_000,
            )
        )
        if self._cache is not None:
            self._cache.upsert(
                provider=self.provider,
                key=key,
                payload=payload,
                retrieved_at=timestamp,
                expires_at=(
                    None
                    if self._cache_days is None
                    else timestamp + timedelta(days=self._cache_days)
                ),
            )
        return payload


class AppleSongSearch(_CachedSearch):
    """iTunes Search for songs (US store), every collection kind."""

    provider = "itunes"
    provider_name = "Apple Music catalog"

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        if self._http_client.requests_per_second > APPLE_MAX_REQUESTS_PER_SECOND:
            raise ValueError("Apple's song search allows about 20 requests a minute.")

    def songs(self, *, title: str, artist: str) -> Sequence[StoreSong]:
        safe_title, safe_artist = _clean(title), _clean(artist)
        if safe_title is None or safe_artist is None:
            return ()
        query = urlencode(
            {
                "term": f"{safe_artist} {safe_title}",
                "media": "music",
                "entity": "song",
                "limit": "25",
                "country": "US",
            }
        )
        payload = self._json(f"https://itunes.apple.com/search?{query}")
        results = payload.get("results")
        songs: list[StoreSong] = []
        for item in results if isinstance(results, list) else ():
            if not isinstance(item, Mapping) or item.get("wrapperType") != "track":
                continue
            name, performer = _clean(item.get("trackName")), _clean(item.get("artistName"))
            if name is None or performer is None:
                continue
            millis = item.get("trackTimeMillis")
            songs.append(
                StoreSong(
                    source=self.provider_name,
                    title=name,
                    artist=performer,
                    album=_clean(item.get("collectionName")),
                    release_date=str(item.get("releaseDate") or "")[:10] or None,
                    duration_seconds=millis / 1000 if isinstance(millis, int) else None,
                    url=_clean(item.get("trackViewUrl")),
                    verified_album=str(item.get("collectionArtistName") or "") == "",
                )
            )
        return songs
