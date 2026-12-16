"""Live Music Archive lookups for live shows and bootlegs (0.8.37 part AC, off by default).

The Internet Archive's Live Music Archive (the ``etree`` collection) holds taper recordings of
trade-friendly artists. Its advanced search (https://archive.org/help/aboutsearch.htm) finds a
show by performer (``creator``) and date; an item's metadata (``/metadata/<identifier>``) lists
each file with its title, track number and length, and the item its date, venue and location.

Only text leaves the machine: an artist name and a date. The archive asks automated clients for
a descriptive User-Agent, to honour HTTP 429 and ``Retry-After`` and to cache
(https://archive.org/developers/bots.html); the gateway refuses a client faster than one request
a second and caches every answer.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode

from beatneat import __version__
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import HttpRequest, JsonHttpClient

PROVIDER = "internet-archive"
_SEARCH_URL = "https://archive.org/advancedsearch.php"
_METADATA_URL = "https://archive.org/metadata/"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_MAX_TEXT = 200
_MAX_SHOWS = 10
_MAX_TRACKS = 200
_MAX_RESPONSE_BYTES = 8_000_000
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_IDENTIFIER = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_AUDIO_FORMATS = ("flac", "shorten", "vbr mp3", "mp3", "ogg vorbis", "wave", "24bit flac")
MAX_REQUESTS_PER_SECOND = 1.0


@dataclass(frozen=True, slots=True)
class LiveShow:
    """One Live Music Archive item: a recording of one show."""

    identifier: str
    title: str
    creator: str
    date: str
    venue: str | None
    coverage: str | None


@dataclass(frozen=True, slots=True)
class LiveShowTrack:
    """One track of a show: its title, set/track number and length."""

    title: str
    track: str | None
    length_seconds: float | None


def _clean(value: object) -> str | None:
    if isinstance(value, list):
        value = value[0] if value else None
    text = " ".join(str(value or "").split())
    if not text or len(text) > _MAX_TEXT or any(ord(ch) < 32 for ch in text):
        return None
    return text


def parse_length(value: object) -> float | None:
    """Seconds from ``394.68`` or ``6:34`` / ``1:02:03`` (both forms appear)."""

    text = str(value or "").strip()
    if not text:
        return None
    try:
        if ":" in text:
            seconds = 0.0
            for part in text.split(":"):
                seconds = seconds * 60 + float(part)
            return seconds
        return float(text)
    except ValueError:
        return None


_SEGUE = re.compile(r"\s*(?:->|>|\*+|%|#)\s*$")


def clean_track_title(title: str) -> str:
    """A taper's title without segue and footnote marks ("Alabama Getaway >")."""

    return _SEGUE.sub("", title).strip()


class LiveMusicArchiveGateway:
    """Bounded, cached Live Music Archive searches (text only, no key)."""

    provider_name = "Internet Archive (Live Music Archive)"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        now: Callable[[], datetime],
        cache: ProviderCache | None = None,
        cache_days: int | None = 30,
    ) -> None:
        if http_client.requests_per_second > MAX_REQUESTS_PER_SECOND:
            raise ValueError("Internet Archive lookups allow at most one request per second.")
        if cache_days is not None and cache_days < 1:
            raise ValueError("Internet Archive cache duration must be at least one day.")
        self._http_client = http_client
        self._now = now
        self._cache = cache
        self._cache_days = cache_days

    def shows(
        self,
        *,
        artist: str,
        date: str,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[LiveShow, ...]:
        """The archive's recordings of ``artist``'s show on ``date`` (YYYY-MM-DD)."""

        safe_artist = _clean(artist)
        if safe_artist is None or not _DATE.match(date):
            return ()
        # A leading "The" is left out: the phrase then matches both "The String Cheese
        # Incident" and "String Cheese Incident" as tapers credit the act.
        name = re.sub(r"^the\s+", "", safe_artist.replace('"', " "), flags=re.IGNORECASE)
        query = (
            f'collection:etree AND creator:"{name}" AND date:[{date}T00:00:00Z TO {date}T23:59:59Z]'
        )
        parameters = [
            ("q", query),
            ("fl[]", "identifier"),
            ("fl[]", "title"),
            ("fl[]", "creator"),
            ("fl[]", "date"),
            ("fl[]", "venue"),
            ("fl[]", "coverage"),
            ("rows", str(_MAX_SHOWS)),
            ("output", "json"),
        ]
        payload = self._json(_SEARCH_URL + "?" + urlencode(parameters), is_cancelled)
        response = payload.get("response") if payload else None
        documents = response.get("docs") if isinstance(response, Mapping) else None
        shows: list[LiveShow] = []
        for document in documents if isinstance(documents, list) else ():
            if not isinstance(document, Mapping):
                continue
            identifier = _clean(document.get("identifier"))
            title = _clean(document.get("title"))
            creator = _clean(document.get("creator"))
            if identifier is None or not _IDENTIFIER.match(identifier) or not title or not creator:
                continue
            shows.append(
                LiveShow(
                    identifier=identifier,
                    title=title,
                    creator=creator,
                    date=str(_clean(document.get("date")) or date)[:10],
                    venue=_clean(document.get("venue")),
                    coverage=_clean(document.get("coverage")),
                )
            )
        return tuple(shows[:_MAX_SHOWS])

    def tracks(
        self,
        identifier: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[LiveShowTrack, ...]:
        """The show's audio tracks in order (one entry per original audio file)."""

        if not _IDENTIFIER.match(identifier):
            return ()
        payload = self._json(
            _METADATA_URL + quote(identifier, safe="._-") + "/files", is_cancelled, _audio_files
        )
        files = payload.get("result") if payload else None
        tracks: list[tuple[str, LiveShowTrack]] = []
        seen: set[str] = set()
        for entry in files if isinstance(files, list) else ():
            if not isinstance(entry, Mapping):
                continue
            title = _clean(entry.get("title"))
            fmt = str(entry.get("format") or "").casefold()
            if title is None or not any(fmt.startswith(kind) for kind in _AUDIO_FORMATS):
                continue
            track = _clean(entry.get("track"))
            key = (track or "") + "\0" + title.casefold()
            if key in seen:
                continue
            seen.add(key)
            tracks.append(
                (
                    str(entry.get("name") or ""),
                    LiveShowTrack(
                        title=clean_track_title(title),
                        track=track,
                        length_seconds=parse_length(entry.get("length")),
                    ),
                )
            )
        tracks.sort(key=lambda item: (_track_order(item[1].track), item[0]))
        return tuple(track for _name, track in tracks[:_MAX_TRACKS])

    def _json(
        self,
        url: str,
        is_cancelled: Callable[[], bool] | None,
        reduce: Callable[[dict[str, object]], dict[str, object]] | None = None,
    ) -> dict[str, object] | None:
        key = "v1:" + hashlib.sha256(url.encode()).hexdigest()
        timestamp = self._now()
        if self._cache is not None:
            cached = self._cache.get(provider=PROVIDER, key=key, now=timestamp)
            if cached is not None:
                return dict(cached.payload)
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=url,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=30,
                maximum_response_bytes=_MAX_RESPONSE_BYTES,
                is_cancelled=is_cancelled,
            )
        )
        if reduce is not None:
            payload = reduce(payload)
        if self._cache is not None:
            self._cache.upsert(
                provider=PROVIDER,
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


def _audio_files(payload: dict[str, object]) -> dict[str, object]:
    """Only what :meth:`LiveMusicArchiveGateway.tracks` reads of each audio file (cache size)."""

    files = payload.get("result")
    kept: list[dict[str, object]] = []
    for entry in files if isinstance(files, list) else ():
        if not isinstance(entry, Mapping):
            continue
        fmt = str(entry.get("format") or "").casefold()
        if entry.get("title") and any(fmt.startswith(kind) for kind in _AUDIO_FORMATS):
            kept.append(
                {key: entry.get(key) for key in ("name", "title", "track", "length", "format")}
            )
    return {"result": kept[: _MAX_TRACKS * 3]}


def _track_order(track: str | None) -> tuple[int, str]:
    digits = re.match(r"\d+", track or "")
    return (int(digits.group()) if digits else 1_000_000, track or "")
