"""A fake Plex Media Server for the 0.7.82 Plex check tests (transport level).

``FakePlex`` answers the requests ``PlexClient`` sends (``/``, ``/library/sections``,
``/library/sections/<key>/all`` with ``type`` 10 or 8 and the ``file``, ``title`` and
``addedAt>>`` filters, ``/library/metadata/<ids>``, ``/library/metadata/<id>/allLeaves``,
``/activities``) from an in-memory library of tracks, albums and artists, with paging. ``file``
is a case-insensitive substring of any media part, as on the real server. Every request is
recorded; nothing is ever written.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse


@dataclass(slots=True)
class FakeTrack:
    rating_key: str
    parts: list[str]
    title: str
    artist: str | None
    album_key: str
    date: str | None = None
    thumb: str | None = None
    locks: set[str] = field(default_factory=set)


@dataclass(slots=True)
class FakeAlbum:
    rating_key: str
    title: str
    artist_key: str
    year: int | None = None


@dataclass(slots=True)
class FakeArtist:
    rating_key: str
    title: str
    guid: str | None = None
    added_at: int = 0


@dataclass(slots=True)
class FakePlex:
    library_key: str = "1"
    location: str = "/music"
    tracks: dict[str, FakeTrack] = field(default_factory=dict)
    albums: dict[str, FakeAlbum] = field(default_factory=dict)
    artists: dict[str, FakeArtist] = field(default_factory=dict)
    requests: list[str] = field(default_factory=list)
    scanning: bool = False

    # -- building the library ----------------------------------------------------------------

    def artist(self, key: str, title: str, *, guid: str | None = None, added_at: int = 0) -> str:
        self.artists[key] = FakeArtist(key, title, guid, added_at)
        return key

    def album(self, key: str, title: str, artist_key: str, *, year: int | None = None) -> str:
        self.albums[key] = FakeAlbum(key, title, artist_key, year)
        return key

    def track(
        self,
        key: str,
        parts: Sequence[str],
        *,
        title: str,
        album_key: str,
        artist: str | None = None,
        date: str | None = None,
    ) -> str:
        self.tracks[key] = FakeTrack(key, list(parts), title, artist, album_key, date)
        return key

    # -- documents --------------------------------------------------------------------------

    def _track_document(self, track: FakeTrack) -> dict[str, Any]:
        album = self.albums[track.album_key]
        artist = self.artists[album.artist_key]
        document: dict[str, Any] = {
            "type": "track",
            "ratingKey": track.rating_key,
            "title": track.title,
            "parentRatingKey": album.rating_key,
            "parentTitle": album.title,
            "grandparentRatingKey": artist.rating_key,
            "grandparentTitle": artist.title,
            "Media": [{"Part": [{"file": part} for part in track.parts]}],
        }
        if track.artist is not None:
            document["originalTitle"] = track.artist
        if track.date is not None:
            document["originallyAvailableAt"] = track.date
        if track.thumb is not None:
            document["thumb"] = track.thumb
        return document

    def _album_document(self, album: FakeAlbum) -> dict[str, Any]:
        artist = self.artists[album.artist_key]
        document: dict[str, Any] = {
            "type": "album",
            "ratingKey": album.rating_key,
            "title": album.title,
            "parentRatingKey": artist.rating_key,
            "parentTitle": artist.title,
        }
        if album.year is not None:
            document["year"] = album.year
        return document

    @staticmethod
    def _artist_document(artist: FakeArtist) -> dict[str, Any]:
        document: dict[str, Any] = {
            "type": "artist",
            "ratingKey": artist.rating_key,
            "title": artist.title,
            "addedAt": artist.added_at,
        }
        if artist.guid:
            document["guid"] = artist.guid
        return document

    # -- the transport ----------------------------------------------------------------------

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _timeout: float, _size: int
    ) -> bytes:
        self.requests.append(f"{method} {url}")
        if method != "GET":
            return b"{}"
        parsed = urlparse(url)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        start = int(headers.get("X-Plex-Container-Start", "0"))
        size = int(headers.get("X-Plex-Container-Size", "100000"))
        if path in {"", "/"}:
            return self._container(
                {"friendlyName": "Fake Plex", "version": "1.0", "machineIdentifier": "fake"}
            )
        if path == "/library/sections":
            return self._container(
                {
                    "Directory": [
                        {
                            "key": self.library_key,
                            "title": "Music",
                            "type": "artist",
                            "refreshing": self.scanning,
                            "Location": [{"path": self.location}],
                        }
                    ]
                }
            )
        if path == "/activities":
            return self._container({"Activity": []})
        if path == f"/library/sections/{self.library_key}/all":
            kind = (query.get("type") or ["10"])[0]
            if kind == "8":
                since = int((query.get("addedAt>>") or ["0"])[0])
                items = [
                    self._artist_document(artist)
                    for artist in sorted(self.artists.values(), key=lambda item: item.rating_key)
                    if artist.added_at >= since
                ]
                return self._page(items, start, size)
            tracks = sorted(self.tracks.values(), key=lambda item: int(item.rating_key))
            if "file" in query:
                needle = query["file"][0].casefold()
                tracks = [
                    track
                    for track in tracks
                    if any(needle in part.casefold() for part in track.parts)
                ]
            if "title" in query:
                needle = query["title"][0].casefold()
                tracks = [track for track in tracks if needle in track.title.casefold()]
            if (query.get("sort") or [""])[0] == "id:desc":
                tracks = list(reversed(tracks))
            return self._page([self._track_document(track) for track in tracks], start, size)
        if path.startswith("/library/metadata/"):
            rest = path.removeprefix("/library/metadata/")
            if rest.endswith("/allLeaves"):
                artist_key = rest.removesuffix("/allLeaves")
                items = [
                    self._track_document(track)
                    for track in sorted(self.tracks.values(), key=lambda item: int(item.rating_key))
                    if self.albums[track.album_key].artist_key == artist_key
                ]
                return self._page(items, start, size)
            documents: list[dict[str, Any]] = []
            for key in rest.split(","):
                if key in self.tracks:
                    documents.append(self._track_document(self.tracks[key]))
                elif key in self.albums:
                    documents.append(self._album_document(self.albums[key]))
                elif key in self.artists:
                    documents.append(self._artist_document(self.artists[key]))
            return self._container({"size": len(documents), "Metadata": documents})
        return self._container({})

    @staticmethod
    def _container(values: Mapping[str, Any]) -> bytes:
        return json.dumps({"MediaContainer": dict(values)}).encode()

    def _page(self, items: list[dict[str, Any]], start: int, size: int) -> bytes:
        page = items[start : start + size]
        return self._container(
            {"offset": start, "size": len(page), "totalSize": len(items), "Metadata": page}
        )

    def queries(self, fragment: str) -> list[str]:
        return [request for request in self.requests if fragment in request]


class UpdatingPlex(FakePlex):
    """The fake Plex, also applying the metadata PUTs a sync sends (so it can verify them)."""

    def _track_document(self, track: FakeTrack) -> dict[str, Any]:
        return super()._track_document(track) | {
            "librarySectionID": self.library_key,
            "Field": [{"name": key, "locked": True} for key in sorted(track.locks)],
        }

    def __call__(self, method: str, url: str, headers: Any, _timeout: float, _size: int) -> bytes:
        if method == "PUT":
            query = parse_qs(urlparse(url).query, keep_blank_values=True)
            key = (query.get("id") or [""])[0]
            track = self.tracks.get(key)
            if track is not None:
                for name, values in query.items():
                    if name.endswith(".locked"):
                        change = track.locks.add if values == ["1"] else track.locks.discard
                        change(name.removesuffix(".locked"))
                if "title.value" in query:
                    track.title = query["title.value"][0]
                if "originalTitle.value" in query:
                    track.artist = query["originalTitle.value"][0]
                if "originallyAvailableAt.value" in query:
                    track.date = query["originallyAvailableAt.value"][0]
                if "album.title.value" in query:
                    self.albums[track.album_key].title = query["album.title.value"][0]
                if "artist.title.value" in query:
                    album = self.albums[track.album_key]
                    self.artists[album.artist_key].title = query["artist.title.value"][0]
        return super().__call__(method, url, headers, _timeout, _size)
