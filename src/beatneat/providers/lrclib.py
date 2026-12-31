"""LRCLIB lookups for sung-word evidence and for reviewed additions to lyrics tags.

LRCLIB (https://lrclib.net/docs) is a keyless lyrics database: ``/api/get`` returns one
record for a title, artist, optional album and duration; ``/api/search`` returns up to 20 records
whose title, artist or album contain the words of ``q`` (or of ``track_name`` /
``artist_name``). It does **not** search lyric text, so research uses it two ways: to fetch a
candidate's lyrics and compare them with a transcript of the file's vocals (verification), and to
look up the transcript's repeated phrases as titles (choruses usually carry the title).

Only text leaves the machine: a title, an artist, an album and a duration, or a phrase of the
transcript. LRCLIB asks clients to identify themselves and to honour ``Retry-After``; its limits
are about 45 requests a minute for generic clients and 90 for identified ones, so the gateway
refuses a client faster than one request a second.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from threading import Lock
from unicodedata import normalize
from urllib.parse import urlencode

from beatneat import __version__
from beatneat.domain.lyrics import lyric_text, timed_lyric_text
from beatneat.domain.outgoing_text import song_fact
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    HttpTransport,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
)

PROVIDER = "lrclib"
_BASE_URL = "https://lrclib.net/api"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_MAX_TEXT = 200
_MAX_RESPONSE_BYTES = 2_000_000
MAX_REQUESTS_PER_SECOND = 1.0
_THROTTLE_KEY = "retry-after:v1"
_THROTTLE_LOCK = Lock()


class LrclibCooldownTransport:
    """Keep LRCLIB's rate-limit response across lookups and process restarts."""

    def __init__(
        self, transport: HttpTransport, *, cache: ProviderCache, now: Callable[[], datetime]
    ) -> None:
        self._transport = transport
        self._cache = cache
        self._now = now

    def send(self, request: HttpRequest) -> HttpResponse:
        if self._cache.get(provider=PROVIDER, key=_THROTTLE_KEY, now=self._now()) is not None:
            raise ProviderHttpError(
                "LRCLIB requests are paused after a rate limit.",
                status=429,
                retryable=False,
                rate_limited=True,
            )
        response = self._transport.send(request)
        if response.status == 429:
            now = self._now()
            header = next(
                (
                    value
                    for key, value in response.headers.items()
                    if key.casefold() == "retry-after"
                ),
                "",
            )
            expires = _retry_after(header, now)
            with _THROTTLE_LOCK:
                current = self._cache.get(provider=PROVIDER, key=_THROTTLE_KEY, now=now)
                if current is None or (
                    current.expires_at is not None and current.expires_at < expires
                ):
                    self._cache.upsert(
                        provider=PROVIDER,
                        key=_THROTTLE_KEY,
                        payload={"rate_limited": True},
                        retrieved_at=now,
                        expires_at=expires,
                    )
        return response


def _retry_after(header: str, now: datetime) -> datetime:
    raw = header.strip()
    try:
        if raw.isascii() and raw.isdecimal():
            return now + timedelta(seconds=int(raw))
        retry = parsedate_to_datetime(raw)
        if retry.tzinfo is None:
            retry = retry.replace(tzinfo=UTC)
        return max(now, retry)
    except OverflowError:
        return datetime.max.replace(tzinfo=UTC)
    except ValueError:
        return now + timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class LyricsRecord:
    """One LRCLIB record with bounded plain and optional line-timed lyrics."""

    record_id: int
    title: str
    artist: str
    album: str | None
    duration_seconds: float | None
    instrumental: bool
    lyrics: str
    synced_lyrics: str | None = None

    @property
    def source_url(self) -> str:
        return f"https://lrclib.net/tracks/{self.record_id}"


def _clean(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text or len(text) > _MAX_TEXT or any(ord(ch) < 32 for ch in text):
        return None
    return song_fact(text)


def _record(payload: Mapping[str, object]) -> LyricsRecord | None:
    title = _clean(payload.get("trackName"))
    artist = _clean(payload.get("artistName"))
    record_id = payload.get("id")
    if (
        title is None
        or artist is None
        or type(record_id) is not int
        or not 1 <= record_id <= 2**63 - 1
    ):
        return None
    duration = payload.get("duration")
    instrumental = payload.get("instrumental")
    if type(instrumental) is not bool:
        return None
    timed = None if instrumental else timed_lyric_text(payload.get("syncedLyrics"))
    plain = None if instrumental else lyric_text(payload.get("plainLyrics"))
    return LyricsRecord(
        record_id=record_id,
        title=title,
        artist=artist,
        album=_clean(payload.get("albumName")),
        duration_seconds=_duration(duration),
        instrumental=instrumental,
        lyrics=plain or (timed[1] if timed else ""),
        synced_lyrics=timed[0] if timed else None,
    )


def _duration(value: object) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool) and 1 <= value <= 3600:
        return float(value)
    return None


def _same_name(left: str | None, right: str) -> bool:
    return (
        left is not None and normalize("NFC", left).casefold() == normalize("NFC", right).casefold()
    )


class LrclibGateway:
    """Bounded, cached LRCLIB lookups (text only, no key)."""

    provider_name = "LRCLIB"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        now: Callable[[], datetime],
        cache: ProviderCache | None = None,
        cache_days: int | None = 30,
    ) -> None:
        if http_client.requests_per_second > MAX_REQUESTS_PER_SECOND:
            raise ValueError("LRCLIB lookups allow at most one request per second.")
        if cache_days is not None and cache_days < 1:
            raise ValueError("LRCLIB cache duration must be at least one day.")
        self._http_client = http_client
        self._now = now
        self._cache = cache
        self._cache_days = cache_days

    def lyrics(
        self,
        *,
        title: str,
        artist: str,
        album: str | None = None,
        duration_seconds: float | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> LyricsRecord | None:
        """The record LRCLIB matches to this title and artist, or ``None``."""

        safe_title, safe_artist = _clean(title), _clean(artist)
        if safe_title is None or safe_artist is None:
            return None
        query: dict[str, str] = {"track_name": safe_title, "artist_name": safe_artist}
        safe_album = _clean(album)
        if safe_album is not None:
            query["album_name"] = safe_album
        if duration_seconds is not None and 1 <= duration_seconds <= 3600:
            query["duration"] = str(round(duration_seconds))
        payload = self._get("get", query, is_cancelled=is_cancelled)
        if not payload:
            return None
        return _record(payload)

    def lyrics_for_tags(
        self,
        *,
        title: str,
        artist: str,
        album: str | None,
        duration_seconds: float | None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> LyricsRecord | None:
        """Require the full local track signature and verify the returned recording version."""

        safe_title, safe_artist, safe_album = _clean(title), _clean(artist), _clean(album)
        duration = _duration(duration_seconds)
        if safe_title is None or safe_artist is None or safe_album is None or duration is None:
            return None
        found = self.lyrics(
            title=safe_title,
            artist=safe_artist,
            album=safe_album,
            duration_seconds=duration,
            is_cancelled=is_cancelled,
        )
        if (
            found is None
            or found.instrumental
            or not found.lyrics
            or found.duration_seconds is None
            or abs(found.duration_seconds - duration) > 2
            or not _same_name(found.title, safe_title)
            or not _same_name(found.artist, safe_artist)
            or not _same_name(found.album, safe_album)
        ):
            return None
        return found

    def search(
        self,
        *,
        query: str | None = None,
        title: str | None = None,
        artist: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[LyricsRecord, ...]:
        """Up to 20 records whose title, artist or album contain the words asked."""

        parameters: dict[str, str] = {}
        if (safe := _clean(query)) is not None:
            parameters["q"] = safe
        if (safe := _clean(title)) is not None:
            parameters["track_name"] = safe
        if (safe := _clean(artist)) is not None:
            parameters["artist_name"] = safe
        if "q" not in parameters and "track_name" not in parameters:
            return ()
        payload = self._get("search", parameters, is_cancelled=is_cancelled)
        items = payload.get("items") if payload else None
        if not isinstance(items, list):
            return ()
        records = [_record(item) for item in items if isinstance(item, Mapping)]
        return tuple(record for record in records if record is not None)[:20]

    def _get(
        self,
        endpoint: str,
        query: Mapping[str, str],
        *,
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[str, object] | None:
        url = f"{_BASE_URL}/{endpoint}?{urlencode(sorted(query.items()))}"
        key = f"{endpoint}:v1:" + hashlib.sha256(url.encode()).hexdigest()
        timestamp = self._now()
        if self._cache is not None:
            cached = self._cache.get(provider=PROVIDER, key=key, now=timestamp)
            if cached is not None:
                return dict(cached.payload) if cached.payload.get("found") else None
        request = HttpRequest(
            method="GET",
            url=url,
            headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
            body=None,
            timeout=20,
            deadline_seconds=20,
            maximum_response_bytes=_MAX_RESPONSE_BYTES,
            is_cancelled=is_cancelled,
        )
        payload: dict[str, object] | None
        try:
            if endpoint == "search":
                payload = {"found": True, "items": self._http_client.request_json_array(request)}
            else:
                payload = {"found": True, **self._http_client.request_json(request)}
        except ProviderHttpError as error:
            if error.status != 404:
                raise
            payload = None
        except ProviderResponseError:
            payload = None
        if self._cache is not None:
            self._cache.upsert(
                provider=PROVIDER,
                key=key,
                payload=payload or {"found": False},
                retrieved_at=timestamp,
                expires_at=(
                    None
                    if self._cache_days is None
                    else timestamp + timedelta(days=self._cache_days)
                ),
            )
        return payload
