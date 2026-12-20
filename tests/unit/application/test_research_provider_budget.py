"""Deep Research provider budget: Discogs gating, shared MusicBrainz reads and R8.

A small synthetic catalogue is served to the real MusicBrainz, Discogs and Deezer gateways
through fake HTTP clients (no network), so the tests count the requests each track really
makes, including the provider cache shared by the tracks of one batch.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from beatneat.application.deep_research_service import (
    DeepResearchService,
    TrackCue,
    _catalog_fallback_proposal,
    _CatalogCueSearch,
    _discogs_may_add_proof,
    _merged_catalog_answer,
    _Resolution,
    _unique_catalog_results,
)
from beatneat.application.provider_runtime import TransactionalProviderCache
from beatneat.application.release_policy import (
    CATALOG_DATE_CONFLICT_MARKER,
    CATALOG_DATE_CONSENSUS_MARKER,
    CATALOG_ONLY_MARKER,
    CATALOG_ONLY_PROVIDER,
    DISCOGS_TRACKLIST_CORROBORATION_MARKER,
    EARLIER_COMPILATION_DEBUT_MARKER,
    EDIT_ERA_UNPROVEN_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    EXACT_CATALOG_VERSION_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    LATER_REMAKE_MARKER,
    ORIGINAL_SINGLE_MARKER,
    POSTDATES_SOURCE_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    SOURCE_COMPILATION_DEBUT_MARKER,
    UNDATED_EDITION_MARKER,
    VA_ORIGINAL_MARKER,
)
from beatneat.automation.service import _full_auto_candidate_has_canonical_original_release
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    CandidateEvidenceModel,
    InventoryRecordModel,
    ProviderLookupJobModel,
)
from beatneat.db.repositories import InventoryRecord, InventoryRepository, ProviderCacheRecord
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, CandidateRecord
from beatneat.providers.catalog_search import (
    DeezerOriginalAlbumGateway,
    DiscogsOriginalAlbumGateway,
)
from beatneat.providers.http import HttpRequest, ProviderHttpError
from beatneat.providers.musicbrainz import MusicBrainzGateway
from beatneat.providers.original_album import CombinedOriginalAlbumGateway
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch
from beatneat.security import contains_sensitive_key

_NOW = datetime(2026, 9, 27, tzinfo=UTC)
_VA = "Various Artists"


def _id(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"mp3-cleaner-fixture:{name}"))


def _key(value: str | None) -> str:
    return "".join(character for character in (value or "").casefold() if character.isalnum())


def _base_key(value: str) -> str:
    return _key(re.sub(r"\s*[\(\[][^\)\]]*[\)\]]\s*$", "", value))


# ---- synthetic catalogue ---------------------------------------------------------------------


@dataclass(frozen=True)
class Group:
    title: str
    artist: str
    first_date: str
    primary: str = "Album"
    secondary: tuple[str, ...] = ()


@dataclass(frozen=True)
class Release:
    group: str
    date: str
    tracks: tuple[tuple[str, str], ...]  # (track title, recording name)


@dataclass(frozen=True)
class Recording:
    title: str
    artist: str
    length_ms: int


@dataclass(frozen=True)
class DiscogsMaster:
    master_id: int
    artist: str
    album: str
    year: int
    formats: tuple[str, ...]
    tracks: tuple[tuple[str, str, str], ...]  # (position, title, "m:ss") on the main release
    other_titles: tuple[str, ...] = ()  # titles found only on other releases of the master


@dataclass(frozen=True)
class DeezerAlbum:
    album_id: int
    title: str
    artist: str
    record_type: str
    release_date: str
    tracks: tuple[tuple[int, str, int], ...]  # (track id, title, seconds)


@dataclass
class World:
    groups: dict[str, Group] = field(default_factory=dict)
    releases: dict[str, Release] = field(default_factory=dict)
    recordings: dict[str, Recording] = field(default_factory=dict)
    masters: list[DiscogsMaster] = field(default_factory=list)
    deezer: list[DeezerAlbum] = field(default_factory=list)
    apple: list[WikidataOriginalAlbumMatch] = field(default_factory=list)
    wikidata: list[WikidataOriginalAlbumMatch] = field(default_factory=list)

    def releases_of_recording(self, recording: str) -> list[str]:
        return [
            name
            for name, release in self.releases.items()
            if any(item[1] == recording for item in release.tracks)
        ]


def _credit(name: str) -> list[dict[str, object]]:
    return [
        {
            "name": name,
            "artist": {"id": _id(f"artist:{name}"), "name": name, "sort-name": name},
            "joinphrase": "",
        }
    ]


_PHRASE = r'"((?:\\.|[^"\\])*)"'


def _phrase(query: str, name: str) -> str | None:
    found = re.search(rf"{name}:{_PHRASE}", query)
    if found is None:
        return None
    return found.group(1).replace('\\"', '"').replace("\\\\", "\\")


class _CountingClient:
    requests_per_second = 1.0

    def __init__(self, world: World) -> None:
        self.world = world
        self.urls: list[str] = []
        self._lock = threading.Lock()

    def request_json(self, request: HttpRequest) -> Mapping[str, object]:
        with self._lock:
            self.urls.append(request.url)
        parts = urlsplit(request.url)
        query = {name: values[0] for name, values in parse_qs(parts.query).items()}
        return self.answer(parts.path, query)

    def answer(self, path: str, query: dict[str, str]) -> Mapping[str, object]:
        raise NotImplementedError


class FakeMusicBrainz(_CountingClient):
    """MusicBrainz as it answers: a lookup embeds at most 25 releases, each with its release
    group, and each with its own artist credit only when ``inc`` asks for ``artist-credits``.

    ``embed_release_credits=False`` answers every lookup without release credits, as for the
    pre-0.7.19 lookup, so the gateway browses every recording's releases like before.
    """

    def __init__(self, world: World, *, embed_release_credits: bool = True) -> None:
        super().__init__(world)
        self.embed_release_credits = embed_release_credits

    def answer(self, path: str, query: dict[str, str]) -> Mapping[str, object]:
        path = path.removeprefix("/ws/2/")
        if path == "recording":
            return self._search_recordings(query)
        if path.startswith("recording/"):
            return self._recording(path.split("/", 1)[1], query)
        if path == "release" and "recording" in query:
            return self._page(
                [self._release(name) for name in self._recording_releases(query["recording"])],
                query,
            )
        if path == "release" and "release-group" in query:
            return self._page(self._group_editions(query["release-group"]), query)
        if path == "release-group":
            return self._search_groups(query)
        raise AssertionError(f"unexpected MusicBrainz request {path}")

    def _recording_name(self, recording_id: str) -> str:
        return next(name for name in self.world.recordings if _id(name) == recording_id)

    def _recording_releases(self, recording_id: str) -> list[str]:
        return self.world.releases_of_recording(self._recording_name(recording_id))

    def _group_json(self, name: str) -> dict[str, object]:
        group = self.world.groups[name]
        return {
            "id": _id(name),
            "title": group.title,
            "first-release-date": group.first_date,
            "primary-type": group.primary,
            "secondary-types": list(group.secondary),
            "artist-credit": _credit(group.artist),
        }

    def _release(self, name: str) -> dict[str, object]:
        release = self.world.releases[name]
        group = self.world.groups[release.group]
        return {
            "id": _id(name),
            "title": group.title,
            "date": release.date,
            "country": "US",
            "status": "Official",
            "artist-credit": _credit(group.artist),
            "release-group": self._group_json(release.group),
        }

    def _search_recordings(self, query: dict[str, str]) -> Mapping[str, object]:
        text = query["query"]
        title = _key(_phrase(text, "recording"))
        artist = _phrase(text, "artist")
        album_only = "primarytype:album" in text
        results = []
        for name, recording in sorted(self.world.recordings.items()):
            releases = self.world.releases_of_recording(name)
            if not _key(recording.title).startswith(title):
                continue
            if artist is not None and _key(recording.artist) != _key(artist):
                continue
            if album_only and not any(
                self.world.groups[self.world.releases[release].group].primary == "Album"
                and not self.world.groups[self.world.releases[release].group].secondary
                for release in releases
            ):
                continue
            exact = _key(recording.title) == title
            results.append(
                {
                    "id": _id(name),
                    "title": recording.title,
                    "length": recording.length_ms,
                    "score": 100 if exact else 90,
                    "artist-credit": _credit(recording.artist),
                    "releases": [
                        {"release-group": self._group_json(self.world.releases[release].group)}
                        for release in releases
                    ],
                }
            )
        results.sort(key=lambda item: -int(str(item["score"])))
        return {"recordings": results[: int(query.get("limit", "25"))]}

    def _recording(self, recording_id: str, query: dict[str, str]) -> Mapping[str, object]:
        recording = self.world.recordings[self._recording_name(recording_id)]
        includes = set(query.get("inc", "").split("+"))
        releases = []
        for name in self._recording_releases(recording_id)[:25]:
            release = self._release(name)
            if not (self.embed_release_credits and "artist-credits" in includes):
                del release["artist-credit"]
            releases.append(release)
        return {
            "id": recording_id,
            "title": recording.title,
            "length": recording.length_ms,
            "artist-credit": _credit(recording.artist),
            "genres": [{"name": "rock", "count": 3}],
            **({"releases": releases} if "releases" in includes else {}),
        }

    def _group_editions(self, group_id: str) -> list[dict[str, object]]:
        editions = []
        for name, release in sorted(self.world.releases.items(), key=lambda item: item[1].date):
            if _id(release.group) != group_id:
                continue
            editions.append(
                {
                    "id": _id(name),
                    "date": release.date,
                    "country": "US",
                    "media": [
                        {
                            "position": 1,
                            "track-count": len(release.tracks),
                            "tracks": [
                                {
                                    "title": title,
                                    "position": number,
                                    "length": self.world.recordings[recording].length_ms,
                                    "recording": {
                                        "id": _id(recording),
                                        "length": self.world.recordings[recording].length_ms,
                                    },
                                }
                                for number, (title, recording) in enumerate(release.tracks, 1)
                            ],
                        }
                    ],
                }
            )
        return editions

    @staticmethod
    def _page(items: list[dict[str, object]], query: dict[str, str]) -> Mapping[str, object]:
        offset = int(query.get("offset", "0"))
        limit = int(query.get("limit", "25"))
        return {"release-count": len(items), "releases": items[offset : offset + limit]}

    def _search_groups(self, query: dict[str, str]) -> Mapping[str, object]:
        text = query["query"]
        title = _key(_phrase(text, "releasegroup"))
        artist = _key(_phrase(text, "artist"))
        results = [
            self._group_json(name)
            for name, group in sorted(self.world.groups.items())
            if _key(group.artist) == artist
            and any(_key(side).startswith(title) for side in (group.title, *group.title.split("/")))
        ]
        return {"release-groups": results[: int(query.get("limit", "3"))]}


class FakeDiscogs(_CountingClient):
    def __init__(self, world: World, *, unavailable: bool = False) -> None:
        super().__init__(world)
        self.unavailable = unavailable

    def answer(self, path: str, query: dict[str, str]) -> Mapping[str, object]:
        if self.unavailable:
            raise ProviderHttpError("Discogs is unavailable.", status=503, retryable=True)
        if path == "/database/search":
            track = _base_key(query["track"])
            return {
                "results": [
                    {
                        "title": f"{master.artist} - {master.album}",
                        "year": master.year,
                        "master_id": master.master_id,
                        "format": list(master.formats),
                    }
                    for master in self.world.masters
                    if _key(master.artist) == _key(query["artist"])
                    and any(
                        _base_key(title) == track
                        for title in (*(item[1] for item in master.tracks), *master.other_titles)
                    )
                ]
            }
        if path.startswith("/masters/"):
            master_id = int(path.removeprefix("/masters/"))
            master = next(item for item in self.world.masters if item.master_id == master_id)
            return {
                "tracklist": [
                    {"position": position, "type_": "track", "title": title, "duration": length}
                    for position, title, length in master.tracks
                ]
            }
        raise AssertionError(f"unexpected Discogs request {path}")


class FakeDeezer(_CountingClient):
    def answer(self, path: str, query: dict[str, str]) -> Mapping[str, object]:
        if path == "/search":
            # 0.8.36 (part RC): the search is the act's and the title's plain words (Deezer's
            # artist filter finds nothing), so an act's song matches its words.
            assert "artist:" not in query["q"] and "track:" not in query["q"]
            words = _base_key(query["q"])
            return {
                "data": [
                    {
                        "id": track_id,
                        "title": title,
                        "duration": seconds,
                        "artist": {"name": album.artist},
                        "album": {"id": album.album_id},
                    }
                    for album in self.world.deezer
                    for track_id, title, seconds in album.tracks
                    if _key(album.artist) + _base_key(title) == words
                ]
            }
        if path.startswith("/album/"):
            album_id = int(path.removeprefix("/album/"))
            album = next(item for item in self.world.deezer if item.album_id == album_id)
            return {
                "record_type": album.record_type,
                "title": album.title,
                "artist": {"name": album.artist},
                "release_date": album.release_date,
            }
        raise AssertionError(f"unexpected Deezer request {path}")


class FakeCatalog:
    """Apple and Wikidata stand-ins: prepared matches for an artist and song title."""

    def __init__(
        self,
        matches: list[WikidataOriginalAlbumMatch],
        *,
        unavailable_artists: frozenset[str] = frozenset(),
    ) -> None:
        self.matches = matches
        self.unavailable = {_key(artist) for artist in unavailable_artists}
        self.calls: list[tuple[str, str]] = []

    def search_original_albums(
        self,
        *,
        title: str,
        artist: str,
        limit: int = 5,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[WikidataOriginalAlbumMatch, ...]:
        del is_cancelled
        self.calls.append((artist, title))
        if _key(artist) in self.unavailable:
            raise ProviderHttpError("Catalog is unavailable.", status=503, retryable=True)
        return tuple(
            match
            for match in self.matches
            if _key(match.artist) == _key(artist) and _base_key(match.title) == _base_key(title)
        )[:limit]


class JsonCache:
    """In-memory provider cache that round-trips payloads through JSON like SQLite does."""

    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ProviderCacheRecord] = {}
        self._lock = threading.Lock()

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        with self._lock:
            record = self.records.get((provider, key))
        if record is None or (
            record.expires_at is not None and now is not None and record.expires_at <= now
        ):
            return None
        return record

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: Mapping[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> ProviderCacheRecord:
        # Like ProviderCacheRepository: credential-named fields are refused.
        if contains_sensitive_key(payload):
            raise ValueError("Provider cache payload must not contain credential values.")
        record = ProviderCacheRecord(
            provider=provider,
            key=key,
            payload=json.loads(json.dumps(payload)),
            retrieved_at=retrieved_at or _NOW,
            expires_at=expires_at,
        )
        with self._lock:
            self.records[(provider, key)] = record
        return record


# ---- the fixture library ---------------------------------------------------------------------


def _apple(
    number: int, title: str, artist: str, album: str, date: str, length_ms: int | None
) -> WikidataOriginalAlbumMatch:
    return WikidataOriginalAlbumMatch(
        song_entity_id=f"itunes-track-{number}",
        title=title,
        artist=artist,
        album_entity_id=f"itunes-collection-{number + 5000}",
        album=album,
        musicbrainz_release_group_id=None,
        retrieved_at=_NOW,
        from_cache=False,
        release_date=date,
        provider_key="itunes",
        provider_name="Apple Music catalog",
        provider_url=f"https://music.apple.com/us/album/{number + 5000}",
        duration_ms=length_ms,
        collection_verified=True,
    )


def _wikidata(
    number: int, title: str, artist: str, album: str, date: str, group: str | None
) -> WikidataOriginalAlbumMatch:
    return WikidataOriginalAlbumMatch(
        song_entity_id=f"Q{number}",
        title=title,
        artist=artist,
        album_entity_id=f"Q{number + 1000}",
        album=album,
        musicbrainz_release_group_id=None if group is None else _id(group),
        retrieved_at=_NOW,
        from_cache=False,
        release_date=date,
        album_kind="studio",
        performer_album_verified=True,
    )


def fixture_world() -> World:
    """Ten representative songs: proven album tracks, edits, singles, catalog-only and more."""

    world = World()
    harbor, coastal, velvet, marlow, juniper, canyon = (
        "The Harbor Lights",
        "Coastal Drive",
        "Velvet Arcade",
        "Marlow Grey",
        "Juniper Hall",
        "Stone Canyon",
    )
    for name, recording in {
        "neon": Recording("Neon Tide", harbor, 245_000),
        "glass": Recording("Glass Harbor", harbor, 201_000),
        "paper": Recording("Paper Moon Radio", harbor, 222_000),
        "tidal-album": Recording("Tidal Hearts", harbor, 268_000),
        "tidal-edit": Recording("Tidal Hearts (Radio Edit)", harbor, 215_000),
        "salt": Recording("Salt Road", harbor, 190_000),
        "undertow": Recording("Undertow", harbor, 230_000),
        "theme": Recording("Harbor Lights Theme", harbor, 199_000),
        "b-side": Recording("Low Water", harbor, 180_000),
        "starlight": Recording("Starlight Drive", velvet, 233_000),
        "blue": Recording("Blue Horizon", velvet, 240_000),
        "train": Recording("Morning Train", marlow, 207_000),
        "first-light": Recording("First Light", marlow, 250_000),
        "cold": Recording("Cold Weather", juniper, 213_000),
        "houses": Recording("Paper Houses", juniper, 220_000),
        "dust": Recording("Dust Devil", canyon, 261_000),
        "dust-live": Recording("Dust Devil (Live)", canyon, 300_000),
        "filler": Recording("Summer Song", "Beach Band", 180_000),
    }.items():
        world.recordings[name] = recording
    world.groups.update(
        {
            "g-neon": Group("Neon Tide", harbor, "1984-06-01"),
            "g-tidal": Group("Tidal Hearts", harbor, "1984-03-01", "Single"),
            "g-theme": Group("Harbor Lights Theme", harbor, "1983-05-01", "Single"),
            "g-hits": Group("Greatest Hits", harbor, "1995-01-01", "Album", ("Compilation",)),
            "g-now84": Group("Now Hits '84", _VA, "1984-11-01", "Album", ("Compilation",)),
            "g-now85": Group("Now Hits '85", _VA, "1985-11-01", "Album", ("Compilation",)),
            "g-ost": Group(
                "Summer Waves (Original Soundtrack)", _VA, "1986-05-01", "Album", ("Soundtrack",)
            ),
            "g-blue": Group("Blue Horizon", velvet, "1987-02-01"),
            "g-first": Group("First Light", marlow, "1979-09-14"),
            "g-houses": Group("Paper Houses", juniper, "1992-04-01"),
            "g-canyon": Group("Canyon Songs", canyon, "1975-03-01"),
            "g-canyon-live": Group("Live at Red Rock", canyon, "1980-01-01", "Album", ("Live",)),
            "g-rock-comp": Group("Seventies Rock", _VA, "1990-01-01", "Album", ("Compilation",)),
        }
    )
    neon_tracks = (
        ("Neon Tide", "neon"),
        ("Glass Harbor", "glass"),
        ("Paper Moon Radio", "paper"),
        ("Tidal Hearts", "tidal-album"),
        ("Salt Road", "salt"),
        ("Undertow", "undertow"),
    )
    world.releases.update(
        {
            "r-neon-lp": Release("g-neon", "1984-06-01", neon_tracks),
            "r-neon-cd": Release("g-neon", "1986-01-01", neon_tracks),
            "r-neon-2010": Release("g-neon", "2010-05-01", neon_tracks),
            "r-tidal": Release(
                "g-tidal",
                "1984-03-01",
                (("Tidal Hearts (Radio Edit)", "tidal-edit"), ("Salt Road", "salt")),
            ),
            "r-theme": Release(
                "g-theme", "1983-05-01", (("Harbor Lights Theme", "theme"), ("Low Water", "b-side"))
            ),
            "r-hits": Release(
                "g-hits",
                "1995-01-01",
                (
                    ("Neon Tide", "neon"),
                    ("Tidal Hearts (Radio Edit)", "tidal-edit"),
                    ("Harbor Lights Theme", "theme"),
                    ("Glass Harbor", "glass"),
                ),
            ),
            "r-now84": Release(
                "g-now84",
                "1984-11-01",
                (
                    ("Neon Tide", "neon"),
                    ("Tidal Hearts (Radio Edit)", "tidal-edit"),
                    ("Summer Song", "filler"),
                ),
            ),
            "r-now85": Release(
                "g-now85",
                "1985-11-01",
                (
                    ("Paper Moon Radio", "paper"),
                    ("Glass Harbor", "glass"),
                    ("Harbor Lights Theme", "theme"),
                    ("Summer Song", "filler"),
                ),
            ),
            "r-ost": Release(
                "g-ost", "1986-05-01", (("Starlight Drive", "starlight"), ("Summer Song", "filler"))
            ),
            "r-blue": Release(
                "g-blue",
                "1987-02-01",
                (
                    ("Blue Horizon", "blue"),
                    ("Starlight Drive", "starlight"),
                    ("Salt Road", "salt"),
                    ("Summer Song", "filler"),
                ),
            ),
            "r-first": Release(
                "g-first",
                "1979-09-14",
                (
                    ("First Light", "first-light"),
                    ("Morning Train", "train"),
                    ("Summer Song", "filler"),
                    ("Low Water", "b-side"),
                ),
            ),
            "r-houses": Release(
                "g-houses",
                "1992-04-01",
                (
                    ("Paper Houses", "houses"),
                    ("Cold Weather", "cold"),
                    ("Summer Song", "filler"),
                    ("Low Water", "b-side"),
                ),
            ),
            "r-canyon-live": Release("g-canyon-live", "1980-01-01", (("Dust Devil", "dust-live"),)),
            "r-rock-comp": Release(
                "g-rock-comp",
                "1990-01-01",
                (("Dust Devil", "dust"), ("Morning Train", "train"), ("Summer Song", "filler")),
            ),
        }
    )
    world.apple.extend(
        [
            _apple(1, "Neon Tide", harbor, "Neon Tide", "1984-06-01", 245_000),
            _apple(2, "Glass Harbor", harbor, "Neon Tide", "1984-06-01", 201_000),
            _apple(3, "Paper Moon Radio", harbor, "Neon Tide", "1984-06-01", 222_000),
            _apple(4, "Tidal Hearts", harbor, "Neon Tide", "1984-06-01", 268_000),
            _apple(5, "Neon Tide", harbor, "Neon Tide (Deluxe Edition)", "2010-05-01", 246_000),
            _apple(6, "Midnight Ferry", coastal, "Night Crossing", "1991-08-01", 251_000),
            _apple(7, "Starlight Drive", velvet, "Blue Horizon", "1987-02-01", 233_000),
            _apple(8, "Morning Train", marlow, "First Light", "1978-11-01", 207_000),
            _apple(9, "Dust Devil", canyon, "Canyon Songs", "1975-03-01", 261_000),
        ]
    )
    world.wikidata.extend(
        [
            _wikidata(101, "Neon Tide", harbor, "Neon Tide", "1984-06-01", "g-neon"),
            _wikidata(102, "Cold Weather", juniper, "Paper Houses", "1992-04-01", "g-houses"),
        ]
    )
    world.deezer.extend(
        [
            DeezerAlbum(
                301,
                "Neon Tide",
                harbor,
                "album",
                "1984-06-01",
                (
                    (3011, "Neon Tide", 245),
                    (3012, "Glass Harbor", 201),
                    (3013, "Paper Moon Radio", 222),
                ),
            ),
            DeezerAlbum(
                302,
                "Neon Tide (Super Deluxe)",
                harbor,
                "album",
                "2010-05-01",
                (
                    (3021, "Neon Tide", 246),
                    (3022, "Glass Harbor", 201),
                    (3023, "Tidal Hearts", 268),
                ),
            ),
            DeezerAlbum(
                303,
                "Harbor Lights Theme",
                harbor,
                "single",
                "1983-05-01",
                ((3031, "Harbor Lights Theme", 199),),
            ),
            DeezerAlbum(
                304,
                "Night Crossing",
                coastal,
                "album",
                "1991-08-01",
                ((3041, "Midnight Ferry", 251),),
            ),
            DeezerAlbum(
                305, "Live at Red Rock", canyon, "album", "1980-01-01", ((3051, "Dust Devil", 300),)
            ),
        ]
    )
    world.masters.extend(
        [
            DiscogsMaster(
                401,
                harbor,
                "Neon Tide",
                1984,
                ("Vinyl", "LP", "Album"),
                (
                    ("A1", "Neon Tide", "4:05"),
                    ("A2", "Glass Harbor", "3:21"),
                    ("A3", "Paper Moon Radio", "3:42"),
                    ("B1", "Tidal Hearts", "4:28"),
                    ("B2", "Salt Road", "3:10"),
                ),
            ),
            DiscogsMaster(
                402,
                harbor,
                "Tidal Hearts",
                1984,
                ("Vinyl", '7"', "Single"),
                (("A", "Tidal Hearts (Radio Edit)", "3:35"), ("B", "Salt Road", "3:10")),
            ),
            DiscogsMaster(
                403,
                harbor,
                "Harbor Lights Theme",
                1983,
                ("Vinyl", '7"', "Single"),
                (("A", "Harbor Lights Theme", "3:19"), ("B", "Low Water", "3:00")),
            ),
            DiscogsMaster(
                404,
                harbor,
                "Harbor Nights",
                1990,
                ("CD", "Album"),
                (("1", "Harbor Nights", "4:00"), ("2", "Night Shift", "3:00")),
                other_titles=("Neon Tide", "Harbor Lights Theme"),
            ),
            DiscogsMaster(
                405,
                coastal,
                "Night Crossing",
                1991,
                ("CD", "Album"),
                (("1", "Night Crossing", "3:50"), ("2", "Midnight Ferry", "4:11")),
            ),
            DiscogsMaster(
                406,
                velvet,
                "Blue Horizon",
                1987,
                ("Vinyl", "LP", "Album"),
                (("A1", "Blue Horizon", "4:00"), ("A2", "Starlight Drive", "3:53")),
            ),
            DiscogsMaster(
                407,
                marlow,
                "First Light",
                1979,
                ("Vinyl", "LP", "Album"),
                (("A1", "First Light", "4:10"), ("A2", "Morning Train", "3:27")),
            ),
            DiscogsMaster(
                408,
                juniper,
                "Paper Houses",
                1992,
                ("CD", "Album"),
                (("1", "Paper Houses", "3:40"), ("2", "Cold Weather", "3:33")),
            ),
            DiscogsMaster(
                409,
                canyon,
                "Canyon Songs",
                1975,
                ("Vinyl", "LP", "Album"),
                (("A1", "Dust Devil", "4:21"),),
            ),
        ]
    )
    return world


@dataclass(frozen=True)
class Track:
    label: str
    filename: str
    title: str
    artist: str
    album: str
    album_artist: str
    year: int
    seconds: float


FIXTURE_TRACKS = (
    Track(
        "album track 1",
        "Neon Tide.mp3",
        "Neon Tide",
        "The Harbor Lights",
        "Now Hits '84",
        _VA,
        1984,
        245.0,
    ),
    Track(
        "album track 2",
        "Glass Harbor.mp3",
        "Glass Harbor",
        "The Harbor Lights",
        "Now Hits '85",
        _VA,
        1985,
        201.0,
    ),
    Track(
        "album track 3",
        "Paper Moon Radio.mp3",
        "Paper Moon Radio",
        "The Harbor Lights",
        "Now Hits '85",
        _VA,
        1985,
        222.0,
    ),
    Track(
        "radio edit",
        "Tidal Hearts (Radio Edit).mp3",
        "Tidal Hearts (Radio Edit)",
        "The Harbor Lights",
        "Now Hits '84",
        _VA,
        1984,
        215.0,
    ),
    Track(
        "single only",
        "Harbor Lights Theme.mp3",
        "Harbor Lights Theme",
        "The Harbor Lights",
        "Now Hits '85",
        _VA,
        1985,
        199.0,
    ),
    Track(
        "catalog only",
        "Midnight Ferry.mp3",
        "Midnight Ferry",
        "Coastal Drive",
        "Drive Time Classics",
        _VA,
        1999,
        250.5,
    ),
    Track(
        "soundtrack debut",
        "Starlight Drive.mp3",
        "Starlight Drive",
        "Velvet Arcade",
        "Movie Hits",
        _VA,
        1995,
        233.0,
    ),
    Track(
        "date conflict",
        "Morning Train.mp3",
        "Morning Train",
        "Marlow Grey",
        "Seventies Rock",
        _VA,
        1990,
        207.0,
    ),
    Track(
        "no exact store track",
        "Cold Weather.mp3",
        "Cold Weather",
        "Juniper Hall",
        "Nineties Mix",
        _VA,
        1996,
        213.0,
    ),
    Track(
        "web-only album",
        "Dust Devil.mp3",
        "Dust Devil",
        "Stone Canyon",
        "Seventies Rock",
        _VA,
        1990,
        261.0,
    ),
)


def _seed(factory: SessionFactory, path: Path, track: Track) -> None:
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=track.title,
            artist=track.artist,
            album=track.album,
            album_artist=track.album_artist,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=track.year,
            date=str(track.year),
            genre=None,
            artwork_count=1,
            duration_seconds=track.seconds,
            bitrate=192000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload=f"fingerprint-{track.label}",
            duration_seconds=track.seconds,
            generated_at=_NOW,
        )
        session.commit()


@dataclass
class BatchResult:
    requests: dict[str, Counter[str]]  # track label -> provider -> new requests
    proposals: dict[str, list[dict[str, Any]]]  # track label -> proposal snapshots
    urls: dict[str, list[str]]  # track label -> MusicBrainz and Discogs request URLs
    outcomes: dict[str, tuple[str, int, str, str]]  # disposition, count, summary, state
    catalog_jobs: dict[str, list[tuple[str, str | None]]]  # catalog job status and error


def _snapshot(path: Path, factory: SessionFactory) -> list[dict[str, Any]]:
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=20)
        evidence: dict[str, list[tuple[str, str, bool, str]]] = {}
        for row in session.scalars(
            select(CandidateEvidenceModel).where(
                CandidateEvidenceModel.candidate_id.in_([item.id for item in candidates])
            )
        ):
            evidence.setdefault(row.candidate_id, []).append(
                (row.source, row.kind, row.supports, row.summary)
            )
    return [
        {
            "provider": candidate.provider,
            "recording": candidate.provider_recording_id,
            "release": candidate.provider_release_id,
            "group": candidate.release_group_id,
            "title": candidate.title,
            "artist": candidate.artist,
            "album": candidate.album,
            "date": candidate.release_date,
            "original": candidate.original_release_date,
            "edition": candidate.edition,
            "summary": candidate.query_summary,
            "confidence": candidate.confidence_score,
            "release_confidence": candidate.release_confidence_score,
            "track": candidate.release_track_number,
            "evidence": sorted(evidence.get(candidate.id, [])),
        }
        for candidate in candidates
    ]


def _inventory_model(path: Path, session: Any) -> InventoryRecordModel:
    inventory = session.scalar(
        select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
    )
    assert inventory is not None
    return inventory  # type: ignore[no-any-return]


def _catalog_jobs(path: Path, factory: SessionFactory) -> list[tuple[str, str | None]]:
    with factory() as session:
        inventory = _inventory_model(path, session)
        return sorted(
            (job.status, job.last_error)
            for job in session.scalars(
                select(ProviderLookupJobModel).where(
                    ProviderLookupJobModel.fingerprint_id == inventory.current_fingerprint_id,
                    ProviderLookupJobModel.provider == "original-album-catalog",
                )
            )
        )


def _provider_state(path: Path, factory: SessionFactory) -> str:
    with factory() as session:
        return _inventory_model(path, session).provider_lookup_state


def run_batch(
    tmp_path: Path,
    *,
    discogs_mode: str,
    world: World | None = None,
    tracks: tuple[Track, ...] | None = None,
    unavailable_apple_artists: frozenset[str] = frozenset(),
    discogs_unavailable: bool = False,
    lookup_release_credits: bool = True,
) -> BatchResult:
    """Research the fixture tracks in order with one provider cache shared by the batch.

    ``discogs_mode="combined"`` wires Discogs into the parallel catalog search, as before
    0.7.17; ``"gated"`` passes it separately, so it is asked only when it can add proof.
    ``lookup_release_credits=False`` answers recording lookups without release credits, so
    every recording's releases are browsed as before 0.7.19.
    """

    world = world or fixture_world()
    factory = create_session_factory(create_database(tmp_path / f"{discogs_mode}.sqlite3"))
    cache = JsonCache()
    musicbrainz_http = FakeMusicBrainz(world, embed_release_credits=lookup_release_credits)
    discogs_http = FakeDiscogs(world, unavailable=discogs_unavailable)
    deezer_http = FakeDeezer(world)
    apple = FakeCatalog(world.apple, unavailable_artists=unavailable_apple_artists)
    wikidata = FakeCatalog(world.wikidata)
    musicbrainz = MusicBrainzGateway(
        http_client=musicbrainz_http,  # type: ignore[arg-type]
        cache=cache,
        now=lambda: _NOW,
    )
    deezer = DeezerOriginalAlbumGateway(
        http_client=deezer_http,  # type: ignore[arg-type]
        cache=cache,
        now=lambda: _NOW,
        cache_days=30,
    )
    discogs = DiscogsOriginalAlbumGateway(
        token="t0ken", http_client=discogs_http, cache=cache, now=lambda: _NOW, cache_days=30
    )
    if discogs_mode == "combined":
        catalogs: dict[str, Any] = {
            "original_album_web": CombinedOriginalAlbumGateway(wikidata, apple, deezer, discogs)
        }
    else:
        catalogs = {
            "original_album_web": CombinedOriginalAlbumGateway(wikidata, apple, deezer),
            "discogs_catalog": discogs,
        }
    service = DeepResearchService(
        session_factory=factory, musicbrainz=musicbrainz, now=lambda: _NOW, **catalogs
    )
    result = BatchResult({}, {}, {}, {}, {})

    def counts() -> dict[str, int]:
        return {
            "musicbrainz": len(musicbrainz_http.urls),
            "discogs": len(discogs_http.urls),
            "deezer": len(deezer_http.urls),
            "apple": len(apple.calls),
            "wikidata": len(wikidata.calls),
        }

    for track in tracks or FIXTURE_TRACKS:
        path = tmp_path / discogs_mode / track.filename
        _seed(factory, path, track)
        before = counts()
        outcome = service.identify(path)
        after = counts()
        result.requests[track.label] = Counter({name: after[name] - before[name] for name in after})
        result.urls[track.label] = (
            musicbrainz_http.urls[before["musicbrainz"] :] + discogs_http.urls[before["discogs"] :]
        )
        result.proposals[track.label] = _snapshot(path, factory)
        result.outcomes[track.label] = (
            outcome.disposition,
            outcome.candidate_count,
            outcome.summary,
            _provider_state(path, factory),
        )
        result.catalog_jobs[track.label] = _catalog_jobs(path, factory)
    return result


def _total(result: BatchResult, provider: str) -> int:
    return sum(counts[provider] for counts in result.requests.values())


# ---- P7: Discogs only when it can add proof --------------------------------------------------

# Top proposals already proven by MusicBrainz plus an exact original-year Apple track of the
# file's length; every other fixture leaves Discogs something to prove.
_PROVEN_WITHOUT_DISCOGS = {"album track 1", "album track 2", "album track 3"}


def test_discogs_is_asked_only_when_it_can_add_proof(tmp_path: Path) -> None:
    result = run_batch(tmp_path, discogs_mode="gated")

    for track in FIXTURE_TRACKS:
        discogs_urls = [url for url in result.urls[track.label] if "discogs.com" in url]
        if track.label in _PROVEN_WITHOUT_DISCOGS:
            assert not discogs_urls, track.label
        else:
            assert any("/database/search" in url for url in discogs_urls), track.label


def test_asking_discogs_later_changes_no_proposal_marker_or_outcome(tmp_path: Path) -> None:
    """Old wiring (Discogs in the parallel search) and gated wiring give identical results."""

    before = run_batch(tmp_path, discogs_mode="combined")
    after = run_batch(tmp_path, discogs_mode="gated")

    for track in FIXTURE_TRACKS:
        assert after.proposals[track.label] == before.proposals[track.label], track.label
        assert after.outcomes[track.label] == before.outcomes[track.label], track.label
        assert after.catalog_jobs[track.label] == before.catalog_jobs[track.label], track.label
    assert _total(after, "discogs") < _total(before, "discogs")


def test_batch_request_budget(tmp_path: Path) -> None:
    """Measured on the ten fixture tracks (one shared cache), before and after 0.7.17 and 0.7.19.

    Before 0.7.17: MusicBrainz 54, Discogs 17 (10 searches + 7 master tracklists), Deezer 19.
    0.7.17: MusicBrainz 52 (one release-group browse and one release-group search shared),
    Discogs 14 (no search for the three proven album tracks), Deezer 19.
    0.7.19: MusicBrainz 41: 15 recording searches, 11 recording lookups, 8 release-group
    searches and 7 edition pages; the 11 release browses behind the lookups are gone.
    """

    result = run_batch(tmp_path, discogs_mode="gated")

    assert _total(result, "musicbrainz") <= 41
    assert _total(result, "discogs") <= 14
    assert _total(result, "deezer") <= 19
    for label in _PROVEN_WITHOUT_DISCOGS:
        assert result.requests[label]["discogs"] == 0
    # The web-only album's original tracklist and its release positions share one browse.
    browses = [url for url in result.urls["web-only album"] if "release?release-group=" in url]
    assert len(browses) == len(set(browses)) == 1
    # Every fixture recording has fewer than 25 releases: its lookup is the whole chronology.
    assert not [url for urls in result.urls.values() for url in urls if "release?recording=" in url]


def test_complete_lookups_replace_release_browses_without_changing_research(
    tmp_path: Path,
) -> None:
    """0.7.19: the same proposals, evidence, outcomes and jobs, one request less per dossier."""

    (tmp_path / "browsed").mkdir()
    (tmp_path / "embedded").mkdir()
    before = run_batch(tmp_path / "browsed", discogs_mode="gated", lookup_release_credits=False)
    after = run_batch(tmp_path / "embedded", discogs_mode="gated")

    for track in FIXTURE_TRACKS:
        assert after.proposals[track.label] == before.proposals[track.label], track.label
        assert after.outcomes[track.label] == before.outcomes[track.label], track.label
        assert after.catalog_jobs[track.label] == before.catalog_jobs[track.label], track.label
        browses = [url for url in before.urls[track.label] if "release?recording=" in url]
        lookups = [url for url in after.urls[track.label] if "/ws/2/recording/" in url]
        assert len(browses) == len(lookups), track.label
        saved = (
            before.requests[track.label]["musicbrainz"] - after.requests[track.label]["musicbrainz"]
        )
        assert saved == len(browses), track.label
    assert (_total(before, "musicbrainz"), _total(after, "musicbrainz")) == (52, 41)
    for provider in ("discogs", "deezer", "apple", "wikidata"):
        assert _total(after, provider) == _total(before, provider), provider


def test_a_failed_catalog_search_still_asks_discogs_like_before(tmp_path: Path) -> None:
    """Discogs matches still stand in for a failed catalog, and the cue job succeeds."""

    world = fixture_world()
    world.deezer[:] = [album for album in world.deezer if album.artist != "Coastal Drive"]
    tracks = tuple(track for track in FIXTURE_TRACKS if track.label == "catalog only")
    unavailable = frozenset({"Coastal Drive"})

    before = run_batch(
        tmp_path,
        discogs_mode="combined",
        world=world,
        tracks=tracks,
        unavailable_apple_artists=unavailable,
    )
    after = run_batch(
        tmp_path,
        discogs_mode="gated",
        world=world,
        tracks=tracks,
        unavailable_apple_artists=unavailable,
    )

    assert after.proposals == before.proposals
    assert after.outcomes == before.outcomes
    assert after.catalog_jobs == before.catalog_jobs
    assert after.proposals["catalog only"][0]["provider"] == CATALOG_ONLY_PROVIDER
    assert all(status == "succeeded" for status, _error in after.catalog_jobs["catalog only"])


def test_an_unavailable_discogs_changes_nothing_when_other_catalogs_answered(
    tmp_path: Path,
) -> None:
    before = run_batch(tmp_path, discogs_mode="combined", discogs_unavailable=True)
    after = run_batch(tmp_path, discogs_mode="gated", discogs_unavailable=True)

    assert after.proposals == before.proposals
    assert after.outcomes == before.outcomes
    assert after.catalog_jobs == before.catalog_jobs


def _proposal(**changes: Any) -> CandidateProposal:
    summary = (
        "Deep Research used current tags (original-album verification v18), canonical "
        "primary Album release context, plus independent structured catalog evidence; "
        f"{EXACT_CATALOG_TRACK_MARKER}; {EXACT_CATALOG_VERSION_MARKER}. Human review remains "
        "required."
    )
    values: dict[str, Any] = {
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": _id("recording"),
        "provider_release_id": _id("release"),
        "title": "Song",
        "artist": "Act",
        "album": "Album",
        "release_group_id": _id("group"),
        "release_date": "1984-06-01",
        "original_release_date": "1984-06-01",
        "edition": None,
        "source_url": None,
        "confidence_score": 0.97,
        "recording_confidence_score": 0.97,
        "release_confidence_score": 0.6,
        "rank": 1,
        "query_summary": summary,
        "retrieved_at": _NOW,
    }
    values.update(changes)
    return CandidateProposal(**values)


def _resolution(*proposals: CandidateProposal, **changes: Any) -> _Resolution:
    values: dict[str, Any] = {
        "proposals": proposals,
        "provider_state": "completed",
        "summary": "",
        "progress": (),
        "web_failures": 0,
        "fallback_used": False,
        "filename_disagrees": False,
    }
    values.update(changes)
    return _Resolution(**values)


def test_discogs_is_skipped_only_for_a_proven_top_proposal() -> None:
    proven = _proposal()
    assert not _discogs_may_add_proof(_resolution(proven))
    independent = _proposal(
        provider="independent-original-album",
        query_summary="Deep Research verified independent studio album proof v1 (...).",
    )
    assert not _discogs_may_add_proof(_resolution(independent))

    assert _discogs_may_add_proof(_resolution())
    assert _discogs_may_add_proof(_resolution(proven, web_failures=1))
    assert _discogs_may_add_proof(_resolution(proven, fallback_used=True))
    assert _discogs_may_add_proof(_resolution(proven, filename_disagrees=True))
    # Research rank 1 decides, together with the proposal the Review queue shows first.
    assert _discogs_may_add_proof(_resolution(_proposal(provider_release_id=None), proven))
    rank_one = _proposal(confidence_score=0.80, release_confidence_score=0.40)
    queue_top = _proposal(rank=2, confidence_score=0.99, release_confidence_score=0.6)
    assert not _discogs_may_add_proof(_resolution(rank_one, queue_top))
    assert _discogs_may_add_proof(
        _resolution(rank_one, replace(queue_top, provider_release_id=None))
    )
    assert not _discogs_may_add_proof(
        _resolution(rank_one, replace(queue_top, confidence_score=0.60, provider_release_id=None))
    )


@pytest.mark.parametrize(
    "change",
    [
        {"provider_release_id": None},
        {"release_group_id": None},
        {"album": None},
        {"provider": "catalog-original-album"},
        {
            "query_summary": (
                f"independent structured catalog evidence; {EXACT_CATALOG_TRACK_MARKER}"
            )
        },
        {"query_summary": f"{EXACT_CATALOG_TRACK_MARKER}; {EXACT_CATALOG_VERSION_MARKER}"},
        {
            "query_summary": "Deep Research retained canonical primary Album release context; "
            f"independent structured catalog evidence; {EXACT_CATALOG_TRACK_MARKER}; "
            f"{EXACT_CATALOG_VERSION_MARKER}"
        },
    ],
)
def test_discogs_is_asked_without_full_independent_proof(change: dict[str, Any]) -> None:
    assert _discogs_may_add_proof(_resolution(_proposal(**change)))


@pytest.mark.parametrize(
    "marker",
    [
        CATALOG_DATE_CONFLICT_MARKER,
        CATALOG_DATE_CONSENSUS_MARKER,
        UNDATED_EDITION_MARKER,
        EARLIER_COMPILATION_DEBUT_MARKER,
        SOURCE_COMPILATION_DEBUT_MARKER,
        SOUNDTRACK_DEBUT_MARKER,
        VA_ORIGINAL_MARKER,
        ORIGINAL_SINGLE_MARKER,
        SINGLE_MUCH_LATER_ALBUM_MARKER,
        EDIT_ERA_UNPROVEN_MARKER,
        FINGERPRINT_DISAGREES_MARKER,
        POSTDATES_SOURCE_MARKER,
        LATER_REMAKE_MARKER,
    ],
)
def test_discogs_is_asked_while_a_date_debut_or_version_question_remains(marker: str) -> None:
    proposal = _proposal()
    doubtful = replace(proposal, query_summary=f"{proposal.query_summary} {marker}.")
    assert _discogs_may_add_proof(_resolution(doubtful))


def _error(retryable: bool) -> ProviderHttpError:
    return ProviderHttpError("Catalog unavailable.", status=503, retryable=retryable)


def test_catalog_answers_merge_under_the_combined_failure_rule() -> None:
    cue = TrackCue("Song", "Act", "current tags")
    match = fixture_world().apple[0]

    def search(
        *matches: WikidataOriginalAlbumMatch, error: ProviderHttpError | None = None
    ) -> _CatalogCueSearch:
        return _CatalogCueSearch(cue=cue, job=None, matches=matches, error=error)

    assert _merged_catalog_answer(search(error=_error(True)), search(match)) == ((match,), None)
    assert _merged_catalog_answer(search(match), search(error=_error(True))) == ((match,), None)
    assert _merged_catalog_answer(search(), search()) == ((), None)
    assert _merged_catalog_answer(search(), None) == ((), None)
    retryable = _error(True)
    assert _merged_catalog_answer(search(), search(error=retryable)) == ((), retryable)
    terminal = _error(False)
    assert _merged_catalog_answer(search(error=terminal), search(error=retryable)) == (
        (),
        retryable,
    )
    assert _merged_catalog_answer(search(error=terminal), search()) == ((), terminal)


def test_discogs_repeats_are_dropped_like_the_combined_search() -> None:
    match = replace(fixture_world().apple[0], provider_key="discogs")
    again = replace(match, album_entity_id="discogs-master-2", song_entity_id="other")
    assert _unique_catalog_results((match, again)) == (match,)


def test_the_service_asks_discogs_directly_when_no_other_catalog_is_configured(
    tmp_path: Path,
) -> None:
    factory = create_session_factory(create_database(tmp_path / "solo.sqlite3"))
    discogs = FakeCatalog([])
    service = DeepResearchService(
        session_factory=factory,
        musicbrainz=MusicBrainzGateway(
            http_client=FakeMusicBrainz(World()),  # type: ignore[arg-type]
            cache=JsonCache(),
            now=lambda: _NOW,
        ),
        discogs_catalog=discogs,
        now=lambda: _NOW,
    )
    assert service._original_album_web is discogs
    assert service._discogs_catalog is None


# ---- Discogs master tracklists are cached for a year ---------------------------------------


@pytest.mark.parametrize(("cache_days", "expected_days"), [(30, 365), (400, 400), (None, None)])
def test_discogs_master_tracklists_are_kept_at_least_a_year(
    cache_days: int | None, expected_days: int | None
) -> None:
    cache = JsonCache()
    gateway = DiscogsOriginalAlbumGateway(
        token="t0ken",
        http_client=FakeDiscogs(fixture_world()),
        cache=cache,
        now=lambda: _NOW,
        cache_days=cache_days,
    )

    gateway.search_original_albums(title="Neon Tide", artist="The Harbor Lights")

    tracklist = cache.records[("discogs", "master-tracklist:v1:401")]
    search = next(record for (_provider, key), record in cache.records.items() if "search" in key)
    if expected_days is None:
        assert tracklist.expires_at is None and search.expires_at is None
    else:
        assert tracklist.expires_at == _NOW + timedelta(days=expected_days)
        assert search.expires_at == _NOW + timedelta(days=cache_days or 0)


# ---- MusicBrainz: one read for the same release group or search ----------------------------


def _gateway(world: World) -> tuple[MusicBrainzGateway, FakeMusicBrainz]:
    client = FakeMusicBrainz(world)
    return (
        MusicBrainzGateway(
            http_client=client,  # type: ignore[arg-type]
            cache=JsonCache(),
            now=lambda: _NOW,
        ),
        client,
    )


def test_release_group_readers_share_one_edition_browse() -> None:
    world = fixture_world()
    group = _id("g-neon")
    shared, client = _gateway(world)

    titles = shared.original_edition_track_titles(group, first_release_year=1984)
    editions = shared.release_group_editions(group)
    earliest = shared.earliest_edition_tracks(group)

    assert len(client.urls) == 1
    # Each reader returns exactly what it returns on its own.
    alone = [_gateway(world)[0] for _index in range(3)]
    assert titles == alone[0].original_edition_track_titles(group, first_release_year=1984)
    assert editions == alone[1].release_group_editions(group)
    assert earliest == alone[2].earliest_edition_tracks(group)
    assert "Neon Tide" in titles and len(editions) == 3


def test_release_group_searches_share_one_answer() -> None:
    world = fixture_world()
    shared, client = _gateway(world)
    artist, title = "The Harbor Lights", "Harbor Lights Theme"

    any_side = shared.search_single_release_group_ids(
        artist=artist, title=title, limit=10, any_side=True
    )
    exact = shared.search_single_release_group_ids(artist=artist, title=title, limit=10)
    album = shared.search_original_album_release_groups(artist=artist, album=title, limit=5)
    artwork = shared.search_release_group_ids(artist=artist, album=title.upper(), limit=3)

    assert len(client.urls) == 1
    alone = [_gateway(world)[0] for _index in range(4)]
    assert any_side == alone[0].search_single_release_group_ids(
        artist=artist, title=title, limit=10, any_side=True
    )
    assert exact == alone[1].search_single_release_group_ids(artist=artist, title=title, limit=10)
    assert [item.release_group_id for item in album] == [
        item.release_group_id
        for item in alone[2].search_original_album_release_groups(
            artist=artist, album=title, limit=5
        )
    ]
    assert artwork == alone[3].search_release_group_ids(artist=artist, album=title.upper(), limit=3)
    assert any_side == exact == (_id("g-theme"),)


def test_shared_musicbrainz_reads_round_trip_the_sqlite_provider_cache(tmp_path: Path) -> None:
    world = fixture_world()
    client = FakeMusicBrainz(world)
    factory = create_session_factory(create_database(tmp_path / "cache.sqlite3"))
    gateway = MusicBrainzGateway(
        http_client=client,  # type: ignore[arg-type]
        cache=TransactionalProviderCache(factory),
        now=lambda: _NOW,
    )
    group = _id("g-neon")
    artist, title = "The Harbor Lights", "Harbor Lights Theme"

    first = (
        gateway.release_group_editions(group),
        gateway.search_single_release_group_ids(artist=artist, title=title, any_side=True),
    )
    second = (
        gateway.original_edition_track_titles(group, first_release_year=1984),
        gateway.earliest_edition_tracks(group),
        gateway.search_original_album_release_groups(artist=artist, album=title, limit=5),
        gateway.search_single_release_group_ids(artist=artist, title=title),
    )

    assert len(client.urls) == 2
    assert len(first[0]) == 3 and "Glass Harbor" in second[0]
    assert second[3] == (_id("g-theme"),)


def test_a_larger_search_limit_asks_again_only_when_the_answer_was_full() -> None:
    world = fixture_world()
    for index in range(4):
        world.groups[f"g-extra-{index}"] = Group(f"Neon Tide {index}", "The Harbor Lights", "1990")
    gateway, client = _gateway(world)

    gateway.search_original_album_release_groups(
        artist="The Harbor Lights", album="Neon Tide", limit=3
    )
    gateway.search_single_release_group_ids(artist="The Harbor Lights", title="Neon Tide")
    assert len(client.urls) == 2  # three of five groups were cached; ten were asked for

    gateway.search_original_album_release_groups(artist="Coastal Drive", album="Midnight", limit=3)
    gateway.search_single_release_group_ids(artist="Coastal Drive", title="Midnight")
    assert len(client.urls) == 3  # an answer shorter than its limit is complete


# ---- R8: Discogs tracklist corroboration of catalog-only proposals --------------------------


def test_catalog_only_proposal_shows_discogs_tracklist_corroboration(tmp_path: Path) -> None:
    result = run_batch(tmp_path, discogs_mode="gated")

    top = result.proposals["catalog only"][0]
    assert top["provider"] == CATALOG_ONLY_PROVIDER
    assert CATALOG_ONLY_MARKER in top["summary"]
    assert DISCOGS_TRACKLIST_CORROBORATION_MARKER in top["summary"]
    assert top["edition"] == "Catalog-only album · Discogs tracklist confirms · Review required"
    assert any(kind == "discogs_master_tracklist" for _s, kind, _ok, _t in top["evidence"])
    # Informational only: other proposals never carry it.
    for label, proposals in result.proposals.items():
        if label != "catalog only":
            assert all(
                DISCOGS_TRACKLIST_CORROBORATION_MARKER not in item["summary"] for item in proposals
            )


def _inventory(tmp_path: Path, seconds: float) -> InventoryRecord:
    factory = create_session_factory(create_database(tmp_path / "r8.sqlite3"))
    path = tmp_path / "Midnight Ferry.mp3"
    _seed(
        factory,
        path,
        Track("r8", path.name, "Midnight Ferry", "Coastal Drive", "Mix", _VA, 1999, seconds),
    )
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    assert inventory is not None
    return inventory


def _discogs_track(**changes: Any) -> WikidataOriginalAlbumMatch:
    values: dict[str, Any] = {
        "song_entity_id": "discogs-master-track-405-2",
        "title": "Midnight Ferry",
        "artist": "Coastal Drive",
        "album_entity_id": "discogs-master-405",
        "album": "Night Crossing",
        "musicbrainz_release_group_id": None,
        "retrieved_at": _NOW,
        "from_cache": False,
        "release_date": "1991",
        "provider_key": "discogs",
        "provider_name": "Discogs",
        "provider_url": "https://www.discogs.com/master/405",
        "duration_ms": 251_000,
        "collection_verified": True,
        "album_kind": "album",
        "performer_album_verified": True,
    }
    values.update(changes)
    return WikidataOriginalAlbumMatch(**values)


def _catalog_only(tmp_path: Path, seconds: float, **change: Any) -> CandidateProposal:
    apple = _apple(6, "Midnight Ferry", "Coastal Drive", "Night Crossing", "1991-08-01", 251_000)
    proposal = _catalog_fallback_proposal(
        inventory=_inventory(tmp_path, seconds),
        matches=(apple, _discogs_track(**change)),
        timestamp=_NOW,
        featured_artist_policy="primary_only",
        featured_artist_join_style="feat.",
    )
    assert proposal is not None and proposal.provider == CATALOG_ONLY_PROVIDER
    return proposal


@pytest.mark.parametrize(
    ("change", "seconds", "corroborated"),
    [
        ({}, 250.5, True),
        ({"duration_ms": 255_000}, 250.5, False),  # more than 3 s from the file
        ({"collection_verified": False, "song_entity_id": "discogs-master-405-x"}, 250.5, False),
        ({"album_kind": "single"}, 250.5, False),
        ({"album": "Later Album", "release_date": "1995"}, 250.5, False),  # not the proposal
        ({"duration_ms": None}, 250.5, False),
    ],
)
def test_discogs_corroboration_needs_the_album_masters_own_tracklist_and_length(
    tmp_path: Path, change: dict[str, Any], seconds: float, corroborated: bool
) -> None:
    proposal = _catalog_only(tmp_path, seconds, **change)

    assert (DISCOGS_TRACKLIST_CORROBORATION_MARKER in proposal.query_summary) is corroborated
    assert (
        any(item.kind == "discogs_master_tracklist" for item in proposal.evidence) is corroborated
    )
    assert ("Discogs tracklist confirms" in (proposal.edition or "")) is corroborated


def test_discogs_corroboration_does_not_make_a_catalog_only_proposal_writable(
    tmp_path: Path,
) -> None:
    proposal = _catalog_only(tmp_path, 250.5)
    assert DISCOGS_TRACKLIST_CORROBORATION_MARKER in proposal.query_summary
    candidate = CandidateRecord(
        id="candidate",
        inventory_record_id=1,
        provider=proposal.provider,
        provider_recording_id=proposal.provider_recording_id,
        provider_release_id=proposal.provider_release_id,
        title=proposal.title,
        artist=proposal.artist,
        album=proposal.album,
        release_group_id=proposal.release_group_id,
        release_date=proposal.release_date,
        original_release_date=proposal.original_release_date,
        edition=proposal.edition,
        source_url=proposal.source_url,
        confidence_score=proposal.confidence_score,
        recording_confidence_score=proposal.recording_confidence_score,
        release_confidence_score=proposal.release_confidence_score,
        rank=1,
        status="proposed",
        query_summary=proposal.query_summary,
        retrieved_at=_NOW,
    )
    for allow_replacing in (False, True):
        assert not _full_auto_candidate_has_canonical_original_release(
            candidate,
            current_album="Drive Time Classics",
            current_album_artist=_VA,
            current_date="1999",
            allow_replacing_automatic_release=allow_replacing,
        )
