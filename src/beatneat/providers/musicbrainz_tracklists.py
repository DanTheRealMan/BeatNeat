"""MusicBrainz release tracklists for album duration-sequence evidence (0.8.37 part AC).

A release's tracklist (``/ws/2/release/<id>?inc=recordings+artist-credits``) and a release
search by album title, artist and track count (``/ws/2/release?query=...``). The album sequence
evidence (``application.hard_track_evidence.sequence_match``) compares a folder's track lengths
with these. Requests go through the MusicBrainz client the rest of research uses (the local
mirror when one is configured, else musicbrainz.org at one request a second); answers are cached.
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

_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_MBID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_MAX_TEXT = 200
_MAX_TRACKS = 400
_EXACT_EDITION_LIMIT = 4
_MAX_TRACK_MILLISECONDS = 24 * 60 * 60 * 1000
_EXACT_INCLUDES = "recordings artist-credits release-groups labels discids"
_RELEASE_KEYS = {"barcode": "barcode", "catalog_number": "catno"}
_EDITION_KEY_PATTERNS = {
    "album_id": _MBID,
    "barcode": re.compile(r"(?:[0-9]{8}|[0-9]{12,14})"),
    "catalog_number": re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._/#()+-]{0,63}"),
    "disc_id": re.compile(r"[A-Za-z0-9._]{27}-"),
}


@dataclass(frozen=True, slots=True)
class ReleaseTrack:
    disc: int
    position: int
    title: str
    artist: str
    length_seconds: float | None
    recording_id: str | None


@dataclass(frozen=True, slots=True)
class ReleaseTracklist:
    release_id: str
    title: str
    artist: str
    date: str | None
    release_group_id: str | None
    tracks: tuple[ReleaseTrack, ...]


def _release_tracklist_url(base_url: str, release_id: str) -> str:
    return f"{base_url.rstrip('/')}/release/{quote(release_id)}?" + urlencode(
        {"inc": "recordings artist-credits release-groups", "fmt": "json"}
    )


def _exact_edition_url(base_url: str, release_id: str) -> str:
    query = urlencode({"inc": _EXACT_INCLUDES, "fmt": "json"})
    return f"{base_url.rstrip('/')}/release/{release_id}?{query}"


def _cache_key(kind: str, url: str) -> str:
    return f"{kind}:v1:" + hashlib.sha256(url.encode()).hexdigest()


def release_tracklist_cache_key(base_url: str, release_id: str) -> str | None:
    """Locate an existing cached exact edition without requesting it."""

    if not _MBID.fullmatch(release_id):
        return None
    return _cache_key("release-tracklist", _release_tracklist_url(base_url, release_id))


def exact_edition_cache_key(base_url: str, release_id: str) -> str | None:
    """Identify the cached full release after an exact-edition match."""
    if not _MBID.fullmatch(release_id):
        return None
    return _cache_key("exact-edition-release", _exact_edition_url(base_url, release_id))


def _credit(value: object) -> str:
    if not isinstance(value, list):
        return ""
    parts: list[str] = []
    for item in value:
        if isinstance(item, Mapping):
            parts.append(str(item.get("name") or "") + str(item.get("joinphrase") or ""))
    return "".join(parts).strip()


def _clean(value: object) -> str | None:
    text = " ".join(str(value or "").split())
    if not text or len(text) > _MAX_TEXT or any(ord(ch) < 32 for ch in text):
        return None
    return text


def parse_tracklist(payload: Mapping[str, object]) -> ReleaseTracklist | None:
    release_id = str(payload.get("id") or "")
    title = _clean(payload.get("title"))
    if not _MBID.match(release_id) or title is None:
        return None
    artist = _credit(payload.get("artist-credit"))
    group = payload.get("release-group")
    group_id = group.get("id") if isinstance(group, Mapping) else None
    tracks: list[ReleaseTrack] = []
    media = payload.get("media")
    for disc_index, medium in enumerate(media if isinstance(media, list) else (), start=1):
        if not isinstance(medium, Mapping):
            continue
        disc = medium.get("position") if isinstance(medium.get("position"), int) else disc_index
        for item in medium.get("tracks") or ():
            if not isinstance(item, Mapping) or len(tracks) >= _MAX_TRACKS:
                continue
            recording = item.get("recording")
            track_title = _clean(item.get("title")) or (
                _clean(recording.get("title")) if isinstance(recording, Mapping) else None
            )
            position = item.get("position")
            if track_title is None or not isinstance(position, int):
                continue
            length = item.get("length")
            tracks.append(
                ReleaseTrack(
                    disc=int(disc) if isinstance(disc, int) else disc_index,
                    position=position,
                    title=track_title,
                    artist=_credit(item.get("artist-credit")) or artist,
                    length_seconds=length / 1000 if isinstance(length, int) else None,
                    recording_id=(
                        str(recording.get("id"))
                        if isinstance(recording, Mapping) and recording.get("id")
                        else None
                    ),
                )
            )
    date = _clean(payload.get("date"))
    return ReleaseTracklist(
        release_id=release_id,
        title=title,
        artist=artist,
        date=date,
        release_group_id=str(group_id) if isinstance(group_id, str) else None,
        tracks=tuple(tracks),
    )


class MusicBrainzTracklistGateway:
    """Release tracklists and release searches, cached, through the MusicBrainz client."""

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        base_url: str,
        now: Callable[[], datetime],
        cache: ProviderCache | None = None,
        cache_days: int | None = 180,
    ) -> None:
        self._http_client = http_client
        self._base_url = base_url.rstrip("/")
        self._now = now
        self._cache = cache
        self._cache_days = cache_days

    def tracklist(
        self, release_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> ReleaseTracklist | None:
        if not _MBID.match(release_id):
            return None
        payload = self._json(
            _release_tracklist_url(self._base_url, release_id), "release-tracklist", is_cancelled
        )
        return None if not payload else parse_tracklist(payload)

    def exact_editions(
        self, kind: str, value: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[ReleaseTracklist, ...]:
        """Find bounded release tracklists and require the exact key in the full response."""

        pattern = _EDITION_KEY_PATTERNS.get(kind)
        if pattern is None or pattern.fullmatch(value) is None:
            return ()
        if kind == "disc_id":
            query = urlencode({"inc": _EXACT_INCLUDES, "fmt": "json", "cdstubs": "no"})
            payload = self._json(
                f"{self._base_url}/discid/{quote(value, safe='')}?{query}",
                "exact-edition-disc",
                is_cancelled,
            )
            releases = payload.get("releases") if payload else None
            if not isinstance(releases, list) or len(releases) > _EXACT_EDITION_LIMIT:
                return ()
            return tuple(
                found
                for release in releases
                if isinstance(release, Mapping)
                if (found := _exact_tracklist(release, kind, value)) is not None
            )

        ids: tuple[str, ...]
        if kind == "album_id":
            ids = (value,)
        else:
            query = urlencode(
                {
                    "query": f'{_RELEASE_KEYS[kind]}:"{value}"',
                    "limit": _EXACT_EDITION_LIMIT,
                    "fmt": "json",
                }
            )
            payload = self._json(
                f"{self._base_url}/release?{query}", "exact-edition-search", is_cancelled
            )
            hits = payload.get("releases") if payload else None
            count = payload.get("count") if payload else None
            if (
                not isinstance(hits, list)
                or type(count) is not int
                or len(hits) != count
                or count > _EXACT_EDITION_LIMIT
            ):
                return ()
            ids = tuple(
                dict.fromkeys(
                    str(hit["id"])
                    for hit in hits
                    if isinstance(hit, Mapping) and _MBID.fullmatch(str(hit.get("id") or ""))
                )
            )
            if len(ids) != count:
                return ()

        editions: list[ReleaseTracklist] = []
        for release_id in ids:
            payload = self._json(
                _exact_edition_url(self._base_url, release_id),
                "exact-edition-release",
                is_cancelled,
            )
            if payload is None or payload.get("id") != release_id:
                return ()
            edition = _exact_tracklist(payload, kind, value)
            if edition is not None:
                editions.append(edition)
        return tuple(editions)

    def search_release_ids(
        self,
        *,
        album: str,
        artist: str | None,
        track_count: int | None,
        limit: int = 5,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, ...]:
        safe_album = _clean(album)
        if safe_album is None:
            return ()
        terms = [f'release:"{safe_album.replace(chr(34), " ")}"']
        safe_artist = _clean(artist)
        if safe_artist is not None:
            terms.append(f'artist:"{safe_artist.replace(chr(34), " ")}"')
        if track_count is not None and 1 <= track_count <= 200:
            terms.append(f"tracks:{track_count}")
        url = f"{self._base_url}/release?" + urlencode(
            {"query": " AND ".join(terms), "limit": str(limit), "fmt": "json"}
        )
        payload = self._json(url, "release-search", is_cancelled)
        releases = payload.get("releases") if payload else None
        ids: list[str] = []
        for item in releases if isinstance(releases, list) else ():
            if isinstance(item, Mapping) and _MBID.match(str(item.get("id") or "")):
                ids.append(str(item.get("id")))
        return tuple(ids[:limit])

    def _json(
        self, url: str, kind: str, is_cancelled: Callable[[], bool] | None
    ) -> dict[str, object] | None:
        key = _cache_key(kind, url)
        timestamp = self._now()
        if self._cache is not None:
            cached = self._cache.get(provider="musicbrainz", key=key, now=timestamp)
            if cached is not None:
                return dict(cached.payload)
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=url,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=30,
                deadline_seconds=30 if kind.startswith("exact-edition") else None,
                maximum_response_bytes=4_000_000,
                is_cancelled=is_cancelled,
            )
        )
        if self._cache is not None:
            self._cache.upsert(
                provider="musicbrainz",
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


def _exact_tracklist(
    release: Mapping[str, object], kind: str, value: str
) -> ReleaseTracklist | None:
    media = release.get("media")
    if not isinstance(media, list) or any(not isinstance(item, Mapping) for item in media):
        return None
    if kind == "barcode" and release.get("barcode") != value:
        return None
    if kind == "catalog_number":
        labels = release.get("label-info")
        if not isinstance(labels, list) or not any(
            isinstance(label, Mapping)
            and isinstance(number := label.get("catalog-number"), str)
            and number.casefold() == value.casefold()
            for label in labels
        ):
            return None
    if kind == "disc_id":
        media = [
            medium
            for medium in media
            if isinstance(returned_discs := medium.get("discs"), list)
            and any(
                isinstance(disc, Mapping) and disc.get("id") == value for disc in returned_discs
            )
        ]
        if len(media) != 1:
            return None
    discs: set[int] = set()
    track_count = 0
    for medium in media:
        disc = medium.get("position")
        tracks = medium.get("tracks")
        if type(disc) is not int or not 1 <= disc <= 9999 or disc in discs:
            return None
        if not isinstance(tracks, list):
            return None
        discs.add(disc)
        track_count += len(tracks)
        if track_count > _MAX_TRACKS:
            return None
        positions: set[int] = set()
        for track in tracks:
            if not isinstance(track, Mapping):
                return None
            position = track.get("position")
            if type(position) is not int or not 1 <= position <= 9999 or position in positions:
                return None
            length = track.get("length")
            if isinstance(length, int) and not 0 <= length <= _MAX_TRACK_MILLISECONDS:
                return None
            positions.add(position)
    return parse_tracklist({**release, "media": media})
