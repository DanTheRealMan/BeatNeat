"""Compare written fields with the current Plex item for the exact mapped track."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexTrack,
    normalize_plex_path,
)
from beatneat.domain.plex_music_nfo import AlbumNfo, ArtistNfo
from beatneat.domain.release_identity import canonical_uuid

_ARTIST_NAME = "name"
_ARTIST_SORT = "sortname"
_ARTIST_ID = "musicBrainzArtistID"
_ALBUM_TITLE = "title"
_RELEASE_ID = "musicbrainzalbumid"
_RELEASE_GROUP_ID = "musicbrainzreleasegroupid"
_CREDIT_NAME = "albumArtistCredits/artist"
_CREDIT_ID = "albumArtistCredits/musicBrainzArtistID"

type ObservedValue = str | tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class PlexNfoRead:
    rating_key: str | None
    observed: Mapping[str, ObservedValue]
    message: str | None = None


def inspect_plex_nfo(
    client: PlexClient, *, library_key: str, path: str, payload: ArtistNfo | AlbumNfo
) -> PlexNfoRead:
    """Observe one exact physical track and its current album or artist hierarchy."""

    expected = normalize_plex_path(path)
    try:
        matches = client.list_tracks_for_paths(
            library_key, path_titles={path: None}, allow_catalog_fallback=False
        )
        if len(matches) != 1 or not _exact_track(matches[0], expected):
            return PlexNfoRead(None, {}, "Plex has no exact match for the mapped track.")
        track = matches[0]
        if isinstance(payload, ArtistNfo):
            return _artist_fields(client, track, payload)
        return _album_fields(client, track, payload)
    except PlexIntegrationError:
        return PlexNfoRead(None, {}, "Plex could not return this music item's metadata.")


def _exact_track(track: PlexTrack, expected: str) -> bool:
    return (
        track.match_strategy == "exact_path"
        and track.matched_path == expected
        and any(
            normalize_plex_path(path) == expected for path in track.file_paths or (track.file_path,)
        )
    )


def _artist_fields(client: PlexClient, track: PlexTrack, payload: ArtistNfo) -> PlexNfoRead:
    key = track.artist_rating_key
    if key is None:
        return PlexNfoRead(None, {}, "Plex did not identify an artist for the mapped track.")
    result = client.read_artist_details((key,))
    if len(result) != 1 or result[0].rating_key != key:
        return PlexNfoRead(None, {}, "Plex did not return the exact artist.")
    artist = result[0]
    ids = _ids(client, (key,)).get(key, ()) if payload.musicbrainz_id is not None else ()
    return PlexNfoRead(
        key, {_ARTIST_NAME: artist.title, _ARTIST_SORT: artist.title_sort, _ARTIST_ID: ids}
    )


def _album_fields(client: PlexClient, track: PlexTrack, payload: AlbumNfo) -> PlexNfoRead:
    key = track.parent_rating_key
    if key is None:
        return PlexNfoRead(None, {}, "Plex did not identify an album for the mapped track.")
    result = client.read_albums((key,))
    if len(result) != 1 or result[0].rating_key != key:
        return PlexNfoRead(None, {}, "Plex did not return the exact album.")
    album = result[0]
    wanted = []
    if payload.release_id is not None or payload.release_group_id is not None:
        wanted.append(key)
    artist_key = album.artist_rating_key
    if (
        payload.artist.musicbrainz_id is not None
        and artist_key is not None
        and track.artist_rating_key == artist_key
    ):
        wanted.append(artist_key)
    ids = _ids(client, tuple(wanted))
    return PlexNfoRead(
        key,
        {
            _ALBUM_TITLE: album.title,
            _CREDIT_NAME: album.artist_title,
            _CREDIT_ID: () if artist_key is None else ids.get(artist_key, ()),
            _RELEASE_ID: ids.get(key, ()),
            _RELEASE_GROUP_ID: ids.get(key, ()),
        },
    )


def _ids(client: PlexClient, keys: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    if not keys:
        return {}
    try:
        rows = client.read_agent_identities(keys)
    except PlexIntegrationError:
        return {}
    identities: dict[str, tuple[str, ...]] = {}
    for key in keys:
        matching = tuple(row for row in rows if row.rating_key == key)
        if len(matching) == 1:
            identities[key] = tuple(
                identifier
                for value in matching[0].musicbrainz_ids
                if (identifier := canonical_uuid(value)) is not None
            )
    return identities


def field_comparison(
    payload: ArtistNfo | AlbumNfo, observed: Mapping[str, ObservedValue]
) -> list[dict[str, object]]:
    """Report values Plex exposes, without inferring the source or kind of an album GUID."""

    if isinstance(payload, ArtistNfo):
        expected = {
            _ARTIST_NAME: payload.name,
            _ARTIST_SORT: payload.sort_name,
            _ARTIST_ID: payload.musicbrainz_id,
        }
    else:
        expected = {
            _ALBUM_TITLE: payload.title,
            _CREDIT_NAME: payload.artist.name,
            _CREDIT_ID: payload.artist.musicbrainz_id,
            _RELEASE_ID: payload.release_id,
            _RELEASE_GROUP_ID: payload.release_group_id,
        }
    result: list[dict[str, object]] = []
    for field, written in expected.items():
        if written is None:
            continue
        actual = observed.get(field)
        if isinstance(actual, tuple):
            if written in actual:
                status = "matched"
            elif actual and field not in {_RELEASE_ID, _RELEASE_GROUP_ID}:
                status = "different"
            else:
                status = "unavailable"
            display: object = list(actual) if actual else None
        else:
            status = (
                "unavailable" if not actual else "matched" if actual == written else "different"
            )
            display = actual or None
        result.append({"field": field, "written": written, "observed": display, "status": status})
    return result
