"""Deezer and Discogs track-to-album searches for Deep Research (0.7.8).

Both return ``WikidataOriginalAlbumMatch`` rows so they join the combined original-album catalogs
beside Wikidata and Apple. They widen what research can find when MusicBrainz knows no album for
a song (the largest "no candidate" group), and they never create automatic proposals by
themselves: the Full Auto gate only trusts MusicBrainz release chronology and the Wikidata/Apple
two-catalog proof.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from beatneat import __version__
from beatneat.providers.cache import ProviderCache
from beatneat.providers.deezer import _artist_matches, _key, deezer_search_words
from beatneat.providers.http import (
    HttpRequest,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_TIMEOUT_SECONDS = 12
_NEGATIVE_CACHE_HOURS = 12
_DEEZER_SEARCH_URL = "https://api.deezer.com/search"
_DEEZER_ALBUM_URL = "https://api.deezer.com/album/"
_DISCOGS_SEARCH_URL = "https://api.discogs.com/database/search"
_DISCOGS_MASTER_URL = "https://api.discogs.com/masters/"
# Master tracklists opened per search (0.7.11): the earliest album masters only.
_MAXIMUM_MASTER_LOOKUPS = 2
# A master's main-release tracklist almost never changes, so it is kept for at least a year
# (or the configured cache retention, when that is longer). Lowering Cache retention in
# Settings still prunes these entries like every other cached response.
_MASTER_TRACKLIST_CACHE_DAYS = 365
_MAXIMUM_ALBUM_LOOKUPS = 3
_COMPILATION_WORDS = re.compile(
    r"\b(best of|greatest hits|hits|collection|compilation|anthology|essential|gold|"
    r"number ones|various artists|karaoke|tribute)\b",
    re.IGNORECASE,
)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _name_of(value: object) -> str | None:
    return _optional_str(value.get("name")) if isinstance(value, Mapping) else None


def _title_matches(actual: str, expected: str) -> bool:
    def base(value: str) -> str:
        return _key(
            re.sub(
                r"\s*[\(\[][^\)\]]*(remaster|version|mono|stereo)[^\)\]]*[\)\]]",
                "",
                value,
                flags=re.I,
            )
        )

    return base(actual) == base(expected)


class _CachedCatalog:
    provider = ""

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 14,
    ) -> None:
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def _cached(self, key: str) -> list[WikidataOriginalAlbumMatch] | None:
        timestamp = _utc(self._now())
        cached = self._cache.get(provider=self.provider, key=key, now=timestamp)
        if cached is None:
            return None
        rows = cached.payload.get("matches")
        if not isinstance(rows, list):
            return None
        return [
            _match_from_cache(row, _utc(cached.retrieved_at))
            for row in rows
            if isinstance(row, Mapping)
        ]

    def _store(self, key: str, matches: list[WikidataOriginalAlbumMatch]) -> None:
        timestamp = _utc(self._now())
        self._cache.upsert(
            provider=self.provider,
            key=key,
            payload={"matches": [_match_to_cache(match) for match in matches]},
            retrieved_at=timestamp,
            expires_at=(
                timestamp + timedelta(hours=_NEGATIVE_CACHE_HOURS)
                if not matches
                else None
                if self._cache_days is None
                else timestamp + timedelta(days=self._cache_days)
            ),
        )

    def _get(
        self, url: str, headers: dict[str, str], is_cancelled: Callable[[], bool] | None
    ) -> Mapping[str, object]:
        return self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=url,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT, **headers},
                body=None,
                timeout=_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )


class DeezerOriginalAlbumGateway(_CachedCatalog):
    """Deezer track search, confirmed by the album's own record type and date."""

    provider = "deezer"
    provider_name = "Deezer catalog"

    def search_original_albums(
        self,
        *,
        title: str,
        artist: str,
        limit: int = 5,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[WikidataOriginalAlbumMatch, ...]:
        clean_title, clean_artist = " ".join(title.split()), " ".join(artist.split())
        if not clean_title or not clean_artist:
            return ()
        material = f"{clean_artist}\0{clean_title}".casefold().encode()
        # v2 (0.8.36, part RC): plain words; Deezer's ``artist:"..."`` filter finds nothing
        # (``deezer_search_words``), so v1 kept only empty answers.
        cache_key = "original-album-track-search:v2:" + hashlib.sha256(material).hexdigest()
        cached = self._cached(cache_key)
        if cached is not None:
            return tuple(cached[:limit])
        query = urlencode({"q": deezer_search_words(clean_artist, clean_title), "limit": "15"})
        payload = self._get(f"{_DEEZER_SEARCH_URL}?{query}", {}, is_cancelled)
        if payload.get("error") is not None:
            raise ProviderResponseError("Deezer catalog search returned a provider error.")
        rows = payload.get("data")
        if not isinstance(rows, list):
            raise ProviderResponseError("Deezer catalog search response is invalid.")
        matches: list[WikidataOriginalAlbumMatch] = []
        looked_up: set[int] = set()
        timestamp = _utc(self._now())
        for row in rows:
            if len(looked_up) >= _MAXIMUM_ALBUM_LOOKUPS or not isinstance(row, Mapping):
                continue
            track_title = row.get("title")
            track_artist = _name_of(row.get("artist"))
            album = row.get("album")
            album_id = album.get("id") if isinstance(album, Mapping) else None
            if (
                not isinstance(track_title, str)
                or not isinstance(track_artist, str)
                or not isinstance(album_id, int)
                or album_id in looked_up
                or not _title_matches(track_title, clean_title)
                or not _artist_matches(track_artist, clean_artist)
            ):
                continue
            looked_up.add(album_id)
            details = self._get(f"{_DEEZER_ALBUM_URL}{album_id}", {}, is_cancelled)
            if details.get("error") is not None:
                continue
            record_type = str(details.get("record_type") or "").casefold()
            album_title = details.get("title")
            album_artist = _name_of(details.get("artist"))
            if (
                record_type in {"compile", "compilation"}
                or not isinstance(album_title, str)
                or _COMPILATION_WORDS.search(album_title)
                or (
                    isinstance(album_artist, str)
                    and _key(album_artist) in {"various artists", "various"}
                )
            ):
                continue
            duration = row.get("duration")
            release_date = details.get("release_date")
            track_id = row.get("id")
            matches.append(
                WikidataOriginalAlbumMatch(
                    song_entity_id=f"deezer-track-{track_id}",
                    title=track_title,
                    artist=track_artist,
                    album_entity_id=f"deezer-album-{album_id}",
                    album=album_title,
                    musicbrainz_release_group_id=None,
                    retrieved_at=timestamp,
                    from_cache=False,
                    release_date=release_date
                    if isinstance(release_date, str) and release_date[:4].isdigit()
                    else None,
                    provider_key="deezer",
                    provider_name="Deezer",
                    provider_url=f"https://www.deezer.com/album/{album_id}",
                    duration_ms=duration * 1000
                    if isinstance(duration, int) and duration > 0
                    else None,
                    collection_verified=True,
                    album_kind=record_type or None,
                    performer_album_verified=bool(
                        isinstance(album_artist, str)
                        and _artist_matches(album_artist, clean_artist)
                    ),
                )
            )
        matches.sort(key=lambda match: match.release_date or "9999")
        self._store(cache_key, matches)
        return tuple(matches[:limit])


class DiscogsOriginalAlbumGateway(_CachedCatalog):
    """Discogs master search by artist and track (needs a Discogs personal access token).

    Search matches a track on *any* release of a master, so a reissue's bonus track also finds
    the original album. Since 0.7.11 the earliest album masters' own tracklists (the main
    release) are read: a song listed there is an exact original-tracklist match with its
    duration (``collection_verified``), like Apple's collection-verified tracks.
    """

    provider = "discogs"
    provider_name = "Discogs catalog"

    def __init__(self, *, token: str, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        if not token.strip():
            raise ValueError("Discogs catalog search requires a personal access token.")
        self._token = token.strip()

    def search_original_albums(
        self,
        *,
        title: str,
        artist: str,
        limit: int = 5,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[WikidataOriginalAlbumMatch, ...]:
        clean_title, clean_artist = " ".join(title.split()), " ".join(artist.split())
        if not clean_title or not clean_artist:
            return ()
        material = f"{clean_artist}\0{clean_title}".casefold().encode()
        cache_key = "original-album-master-search:v2:" + hashlib.sha256(material).hexdigest()
        cached = self._cached(cache_key)
        if cached is not None:
            return tuple(cached[:limit])
        query = urlencode(
            {"type": "master", "artist": clean_artist, "track": clean_title, "per_page": "15"}
        )
        payload = self._get(
            f"{_DISCOGS_SEARCH_URL}?{query}",
            {"Authorization": f"Discogs token={self._token}"},
            is_cancelled,
        )
        rows = payload.get("results")
        if not isinstance(rows, list):
            raise ProviderResponseError("Discogs catalog search response is invalid.")
        timestamp = _utc(self._now())
        matches: list[WikidataOriginalAlbumMatch] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            combined = row.get("title")
            year = row.get("year")
            formats = " ".join(str(item) for item in row.get("format") or ())
            master_id = row.get("master_id") or row.get("id")
            if not isinstance(combined, str) or " - " not in combined or not master_id:
                continue
            credited, album = combined.split(" - ", 1)
            if (
                "comp" in formats.casefold()
                or _COMPILATION_WORDS.search(album)
                or not _artist_matches(credited.rstrip("*").strip(), clean_artist)
            ):
                continue
            matches.append(
                WikidataOriginalAlbumMatch(
                    song_entity_id=f"discogs-master-{master_id}-{_key(clean_title)[:40]}",
                    title=clean_title,
                    artist=credited.rstrip("*").strip(),
                    album_entity_id=f"discogs-master-{master_id}",
                    album=album.strip(),
                    musicbrainz_release_group_id=None,
                    retrieved_at=timestamp,
                    from_cache=False,
                    release_date=str(year)
                    if isinstance(year, (int, str)) and str(year)[:4].isdigit()
                    else None,
                    provider_key="discogs",
                    provider_name="Discogs",
                    provider_url=f"https://www.discogs.com/master/{master_id}",
                    album_kind="single" if "single" in formats.casefold() else "album",
                    performer_album_verified=True,
                )
            )
        matches.sort(key=lambda match: match.release_date or "9999")
        matches = self._with_tracklist_proof(matches, clean_title, is_cancelled)
        self._store(cache_key, matches)
        return tuple(matches[:limit])

    def _with_tracklist_proof(
        self,
        matches: list[WikidataOriginalAlbumMatch],
        title: str,
        is_cancelled: Callable[[], bool] | None,
    ) -> list[WikidataOriginalAlbumMatch]:
        """Mark album masters whose own tracklist lists the song (0.7.11)."""

        opened = 0
        result: list[WikidataOriginalAlbumMatch] = []
        for match in matches:
            if match.album_kind != "album" or opened >= _MAXIMUM_MASTER_LOOKUPS:
                result.append(match)
                continue
            master_id = match.album_entity_id.removeprefix("discogs-master-")
            opened += 1
            tracks = self._master_tracks(master_id, is_cancelled)
            listed = next(
                (track for track in tracks or () if _title_matches(track[1], title)), None
            )
            if listed is None:
                result.append(match)
                continue
            position, _listed_title, duration_ms = listed
            result.append(
                replace(
                    match,
                    song_entity_id=f"discogs-master-track-{master_id}-{_key(position)[:12]}",
                    duration_ms=duration_ms,
                    collection_verified=True,
                )
            )
        return result

    def _master_tracks(
        self, master_id: str, is_cancelled: Callable[[], bool] | None
    ) -> tuple[tuple[str, str, int | None], ...] | None:
        """(position, title, duration ms) of a master's main-release tracklist, cached."""

        if not master_id.isdigit():
            return None
        timestamp = _utc(self._now())
        key = f"master-tracklist:v1:{master_id}"
        cached = self._cache.get(provider=self.provider, key=key, now=timestamp)
        if cached is not None:
            rows = cached.payload.get("tracks")
            if isinstance(rows, list):
                return tuple(
                    (str(row[0]), str(row[1]), row[2] if isinstance(row[2], int) else None)
                    for row in rows
                    if isinstance(row, list) and len(row) == 3
                )
        try:
            payload = self._get(
                f"{_DISCOGS_MASTER_URL}{master_id}",
                {"Authorization": f"Discogs token={self._token}"},
                is_cancelled,
            )
        except (ProviderHttpError, ProviderResponseError):
            return None
        tracklist = payload.get("tracklist")
        if not isinstance(tracklist, list):
            return None
        tracks = _discogs_tracks(tracklist)
        self._cache.upsert(
            provider=self.provider,
            key=key,
            payload={"tracks": [list(track) for track in tracks]},
            retrieved_at=timestamp,
            expires_at=None
            if self._cache_days is None
            else timestamp + timedelta(days=max(self._cache_days, _MASTER_TRACKLIST_CACHE_DAYS)),
        )
        return tracks


def _discogs_tracks(tracklist: list[object]) -> tuple[tuple[str, str, int | None], ...]:
    """Flatten a Discogs tracklist: tracks, and the sub-tracks of index tracks; no headings."""

    tracks: list[tuple[str, str, int | None]] = []
    for item in tracklist:
        if not isinstance(item, Mapping):
            continue
        kind = item.get("type_") or "track"
        if kind == "index" and isinstance(item.get("sub_tracks"), list):
            tracks.extend(_discogs_tracks(item["sub_tracks"]))
            continue
        title = item.get("title")
        if kind != "track" or not isinstance(title, str) or not title.strip():
            continue
        tracks.append(
            (str(item.get("position") or ""), title.strip(), _duration_ms(item.get("duration")))
        )
    return tuple(tracks)


def _duration_ms(value: object) -> int | None:
    """A Discogs "m:ss" / "h:mm:ss" duration in milliseconds."""

    if not isinstance(value, str) or not re.fullmatch(r"\d{1,3}(:\d{2}){1,2}", value.strip()):
        return None
    seconds = 0
    for part in value.strip().split(":"):
        seconds = seconds * 60 + int(part)
    return seconds * 1000 if seconds > 0 else None


def _match_to_cache(match: WikidataOriginalAlbumMatch) -> dict[str, object]:
    return {
        "song": match.song_entity_id,
        "title": match.title,
        "artist": match.artist,
        "album_id": match.album_entity_id,
        "album": match.album,
        "date": match.release_date,
        "provider": match.provider_key,
        "provider_name": match.provider_name,
        "url": match.provider_url,
        "duration": match.duration_ms,
        "verified": match.collection_verified,
        "kind": match.album_kind,
        "performer": match.performer_album_verified,
    }


def _match_from_cache(
    row: Mapping[str, object], retrieved_at: datetime
) -> WikidataOriginalAlbumMatch:
    duration = row.get("duration")
    return WikidataOriginalAlbumMatch(
        song_entity_id=str(row.get("song") or ""),
        title=str(row.get("title") or ""),
        artist=str(row.get("artist") or ""),
        album_entity_id=str(row.get("album_id") or ""),
        album=str(row.get("album") or ""),
        musicbrainz_release_group_id=None,
        retrieved_at=retrieved_at,
        from_cache=True,
        release_date=_optional_str(row.get("date")),
        provider_key=str(row.get("provider") or ""),
        provider_name=str(row.get("provider_name") or ""),
        provider_url=_optional_str(row.get("url")),
        duration_ms=duration if isinstance(duration, int) else None,
        collection_verified=bool(row.get("verified")),
        album_kind=_optional_str(row.get("kind")),
        performer_album_verified=bool(row.get("performer")),
    )
