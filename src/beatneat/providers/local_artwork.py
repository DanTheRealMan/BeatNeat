"""Bounded artwork reuse from a track folder and exact-album sibling MP3s."""

from __future__ import annotations

import base64
import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote, urlsplit

from mutagen import MutagenError

from beatneat.audio.media import (
    inspect_media,
    is_supported_media_path,
    read_media_embedded_front_cover,
)
from beatneat.providers.artwork import ArtworkImageBytes, validate_artwork_bytes
from beatneat.providers.coverartarchive import CoverArtImage

_FOLDER_ART_NAMES = (
    "cover.jpg",
    "cover.jpeg",
    "cover.png",
    "folder.jpg",
    "folder.jpeg",
    "folder.png",
    "front.jpg",
    "front.jpeg",
    "front.png",
    "album.jpg",
    "album.png",
)
_MAX_DIRECTORY_ENTRIES = 2_000
_MAX_SIBLING_MP3S = 32


class LocalArtworkGateway:
    """Find local images without searching outside the selected track's directory."""

    provider_name = "Local album artwork"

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
        """Folder images of a directory named for the album, and same-album siblings' covers.

        A sibling counts only when its own album tag is the candidate's album and its artist
        tags include the candidate's artist; folder art only when the directory names the album.
        Discovery drops an image that is only the file's own embedded cover (0.7.35).
        """

        del title, album_artist
        source = source_path.absolute()
        if source.is_symlink() or not source.is_file():
            return ()
        entries: list[Path] = []
        try:
            with os.scandir(source.parent) as iterator:
                for index, entry in enumerate(iterator):
                    if index >= _MAX_DIRECTORY_ENTRIES:
                        break
                    if is_cancelled is not None and is_cancelled():
                        return ()
                    try:
                        if entry.is_file(follow_symlinks=False):
                            entries.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            return ()
        by_name = {entry.name.casefold(): entry for entry in entries}
        images: list[CoverArtImage] = []
        # A generic library bucket such as ``Unsorted`` can contain a leftover
        # ``folder.jpg`` for one unrelated album.  Never let that image compete for every
        # track in the directory.  Folder artwork is authoritative only when the directory
        # hierarchy itself identifies the requested album; exact-tag sibling artwork below
        # remains available in heterogeneous folders.
        if album and _folder_identifies_album(source.parent, artist=artist, album=album):
            for rank, name in enumerate(_FOLDER_ART_NAMES):
                path = by_name.get(name)
                if path is None:
                    continue
                url = path.as_uri()
                images.append(
                    CoverArtImage(
                        image_id=_stable_id(url),
                        image_url=url,
                        thumbnail_urls=(),
                        types=("Front", "Folder"),
                        front=True,
                        back=False,
                        approved=True,
                        comment=f"Local folder artwork · {path.name}",
                        provider_key="local",
                        provider_name="Local folder",
                        provider_url=source.parent.as_uri(),
                    )
                )
                if rank >= 2:
                    break
        if not album:
            return tuple(images)
        sibling_count = 0
        for sibling in sorted(entries, key=lambda item: item.name.casefold()):
            if sibling == source or not is_supported_media_path(sibling):
                continue
            sibling_count += 1
            if sibling_count > _MAX_SIBLING_MP3S:
                break
            try:
                metadata = inspect_media(sibling).metadata
                if _catalog(metadata.album or "") != _catalog(album) or not any(
                    _catalog(value) == _catalog(artist) for value in metadata.artists
                ):
                    continue
                preview = read_media_embedded_front_cover(sibling, maximum_bytes=25_000_000)
            except (MutagenError, OSError, ValueError):
                continue
            if preview is None:
                continue
            url = _embedded_url(sibling)
            images.append(
                CoverArtImage(
                    image_id=_stable_id(url),
                    image_url=url,
                    thumbnail_urls=(),
                    types=("Front", "Sibling track"),
                    front=True,
                    back=False,
                    approved=True,
                    comment=f"Embedded in same-album track · {sibling.name}",
                    provider_key="local",
                    provider_name="Local sibling track",
                    provider_url=sibling.as_uri(),
                )
            )
            if len(images) >= 6:
                break
        return tuple(images)


class LocalArtworkImageClient:
    """Read only the internally discovered local file or embedded-artwork references."""

    def fetch(
        self,
        url: str,
        *,
        maximum_bytes: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ArtworkImageBytes:
        if not 1 <= maximum_bytes <= 25_000_000:
            raise ValueError("Artwork size limit must be between 1 byte and 25 MB.")
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("Local artwork lookup was cancelled.")
        parsed = urlsplit(url)
        if parsed.scheme == "file":
            if parsed.netloc:
                path = Path(f"//{parsed.netloc}{unquote(parsed.path)}")
            elif (
                not parsed.netloc
                and os.name == "nt"
                and len(parsed.path) >= 4
                and parsed.path[0] == "/"
            ):
                path = Path(unquote(parsed.path[1:]))
            else:
                path = Path(unquote(parsed.path))
            if path.name.casefold() not in _FOLDER_ART_NAMES:
                raise ValueError("Local artwork filename is outside the approved set.")
            data = _read_regular(path, maximum_bytes)
            content_type = _content_type(path.suffix)
        elif parsed.scheme == "mp3art":
            path = _embedded_path(parsed.path)
            if not is_supported_media_path(path):
                raise ValueError("Embedded artwork source is not a supported media file.")
            if path.is_symlink() or not path.is_file():
                raise ValueError("Embedded artwork source is unavailable.")
            preview = read_media_embedded_front_cover(path, maximum_bytes=maximum_bytes)
            if preview is None:
                raise ValueError("Embedded artwork source no longer has a cover.")
            data, content_type = preview.data, preview.mime_type
        else:
            raise ValueError("Local artwork reference is invalid.")
        if len(data) > maximum_bytes:
            raise ValueError("Local artwork exceeded the configured size limit.")
        return validate_artwork_bytes(
            url=url,
            content_type=content_type,
            data=data,
            final_url=url,
        )


def _read_regular(path: Path, maximum_bytes: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Local artwork source is unavailable or indirect.")
    with path.open("rb") as handle:
        data = handle.read(maximum_bytes + 1)
    if not data or len(data) > maximum_bytes:
        raise ValueError("Local artwork is empty or exceeds the configured limit.")
    return data


def _content_type(suffix: str) -> str:
    return {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}.get(
        suffix.casefold(), ""
    )


def _embedded_url(path: Path) -> str:
    token = base64.urlsafe_b64encode(str(path.absolute()).encode("utf-8")).decode("ascii")
    return f"mp3art:///{token.rstrip('=')}"


def embedded_artwork_url(path: Path) -> str:
    """The internal ``mp3art:`` reference of the picture embedded in ``path`` (0.8.17: the
    provenance of an album's main cover written from one of its own files)."""

    return _embedded_url(path)


def embedded_artwork_path(url: str) -> Path:
    """Resolve an internal embedded-artwork reference back to its exact file."""
    parsed = urlsplit(url)
    if parsed.scheme != "mp3art" or parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("Embedded artwork reference is invalid.")
    return _embedded_path(parsed.path)


def _embedded_path(value: str) -> Path:
    token = value.lstrip("/")
    try:
        decoded = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode("utf-8")
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("Embedded artwork reference is invalid.") from exc
    return Path(decoded).absolute()


def _stable_id(value: str) -> int:
    return int.from_bytes(hashlib.sha256(value.encode()).digest()[:7], "big") + 1


def _catalog(value: str) -> str:
    return " ".join(
        "".join(character if character.isalnum() else " " for character in value.casefold()).split()
    )


def _folder_identifies_album(directory: Path, *, artist: str, album: str) -> bool:
    """Require an album-specific directory before trusting generic folder artwork names."""

    album_key = _catalog(album)
    artist_key = _catalog(artist)
    if not album_key:
        return False
    directory_keys = tuple(_catalog(parent.name) for parent in (directory, directory.parent))
    if any(key == album_key for key in directory_keys):
        return True
    # Common layouts use ``Artist - Album`` or ``Artist/Album``.  Requiring both cues for
    # a partial directory match prevents a short/generic album word from granting authority.
    return any(album_key in key and artist_key and artist_key in key for key in directory_keys)
