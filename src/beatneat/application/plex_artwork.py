"""Exact path-mapped artwork reuse from the user's configured Plex library."""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from beatneat.application.plex_integration import PlexClient, PlexPathMapper
from beatneat.application.proposal_quality import tags_name_another_act
from beatneat.domain.album_title import album_title_key, base_album_title
from beatneat.providers.artwork import ArtworkImageBytes, validate_artwork_bytes
from beatneat.providers.coverartarchive import CoverArtImage


class PlexArtworkGateway:
    provider_name = "Current Plex artwork"

    def __init__(self, client: PlexClient, mapper: PlexPathMapper, library_key: str) -> None:
        self._client = client
        self._mapper = mapper
        self._library_key = library_key

    def search_context(
        self,
        *,
        source_path: Path,
        artist: str,
        album: str | None,
        title: str | None,
        is_cancelled: Callable[[], bool] | None = None,
        album_artist: str | None = None,
    ) -> tuple[CoverArtImage, ...]:
        """The poster of the Plex album the file is in, when that album is the candidate's.

        0.7.35: with a candidate album, the Plex album must have the same title
        (``album_title_key`` of ``base_album_title``: case, punctuation, diacritics, a leading
        "The" and a trailing qualifier aside) and its album artist must not be another act than
        the candidate's artist and album artist (``tags_name_another_act``; "Various Artists"
        names no act). A Plex track without an album is not the candidate's album. Discovery
        drops a poster that is only the file's own embedded cover
        (``ArtworkDiscoveryService.discover``).
        """

        if is_cancelled is not None and is_cancelled():
            return ()
        if not title:
            return ()
        plex_path = self._mapper.to_plex(source_path)
        tracks = self._client.list_tracks(
            self._library_key,
            wanted_paths={plex_path},
            title=title,
        )
        track = next((item for item in tracks if item.file_path == plex_path), None)
        if track is None or not track.artwork_path:
            return ()
        if track.artist and _catalog(track.artist) != _catalog(artist):
            return ()
        if album and not _same_album(track.album, album):
            return ()
        if album and track.album_artist and _another_act(track.album_artist, artist, album_artist):
            return ()
        token = base64.urlsafe_b64encode(track.artwork_path.encode()).decode().rstrip("=")
        url = f"plexart:///{token}"
        return (
            CoverArtImage(
                image_id=int.from_bytes(hashlib.sha256(url.encode()).digest()[:7], "big") + 1,
                image_url=url,
                thumbnail_urls=(),
                types=("Front", "Plex"),
                front=True,
                back=False,
                approved=True,
                comment=f"Current Plex artwork · {track.artist or artist} · {track.album or album}",
                provider_key="plex",
                provider_name="Plex",
                provider_url=self._client.server_url,
            ),
        )


class PlexArtworkImageClient:
    def __init__(self, client: PlexClient) -> None:
        self._client = client

    def fetch(
        self,
        url: str,
        *,
        maximum_bytes: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ArtworkImageBytes:
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("Plex artwork lookup was cancelled.")
        parsed = urlsplit(url)
        if parsed.scheme != "plexart" or parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError("Plex artwork reference is invalid.")
        token = parsed.path.lstrip("/")
        try:
            artwork_path = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("Plex artwork reference is invalid.") from exc
        data = self._client.artwork_bytes(artwork_path, maximum_bytes=maximum_bytes)
        content_type = (
            "image/jpeg"
            if data.startswith(b"\xff\xd8\xff")
            else "image/png"
            if data.startswith(b"\x89PNG\r\n\x1a\n")
            else "image/webp"
            if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP"
            else ""
        )
        return validate_artwork_bytes(
            url=url,
            content_type=content_type,
            data=data,
            final_url=url,
        )


def _same_album(plex_album: str | None, album: str) -> bool:
    """The Plex album has the candidate album's title (0.7.35)."""

    key = album_title_key(base_album_title(album))
    return bool(key and plex_album and album_title_key(base_album_title(plex_album)) == key)


def _another_act(plex_album_artist: str, artist: str, album_artist: str | None) -> bool:
    """The Plex album's artist is another act than each of the candidate's (0.7.35)."""

    acts = [value for value in (artist, album_artist) if value and value.strip()]
    return bool(acts) and all(tags_name_another_act(plex_album_artist, act) for act in acts)


def _catalog(value: str) -> str:
    return " ".join(
        "".join(character if character.isalnum() else " " for character in value.casefold()).split()
    )
