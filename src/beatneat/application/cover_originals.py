"""Prove an exact larger cover exists in each current single-album folder."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from beatneat.application.artwork_mutation import (
    ArtworkMutationError,
    _assert_no_reparse_components,
    _open_stable_source_handle,
)
from beatneat.application.folder_art import FolderArtAuditService
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path

_COVER_NAMES: Final = frozenset({"folder.jpg", "folder.jpeg", "folder.png"})
_MAX_BYTES: Final = 25_000_000


@dataclass(frozen=True, slots=True)
class PreservedCover:
    sha256: str
    size: int
    paths: tuple[Path, ...]


def require_folder_originals(
    factory: SessionFactory, tracks: Sequence[Path], digest: str, size: int
) -> tuple[Path, ...]:
    """Require current inventory and a byte-identical original in each affected folder."""

    if not 0 < size <= _MAX_BYTES:
        raise ValueError("The full-size original is outside the supported image size.")
    auditor = FolderArtAuditService(factory, intake_folders=(), max_tag_reads_per_folder=0)
    folders: dict[Path, set[str]] = {}
    for track in tracks:
        folders.setdefault(track.parent, set()).add(normalize_path(track))
    originals = []
    for folder, expected_tracks in sorted(folders.items()):
        try:
            _assert_no_reparse_components(folder)
        except ArtworkMutationError as error:
            raise ValueError(
                "The album folder could not be verified without following a link."
            ) from error
        listing = auditor.list_folder(folder)
        album = auditor.analyze(listing)
        available = {normalize_path(track) for track, _, _ in listing.audio_files}
        if (
            listing.error is not None
            or album.album_count != 1
            or album.unread_track_count
            or album.untitled_track_count
            or not expected_tracks <= available
        ):
            raise ValueError("Scan the whole folder and confirm it contains a single album.")
        original = next(
            (
                entry.path
                for entry in listing.art_files
                if entry.name.casefold() in _COVER_NAMES
                and entry.size_bytes == size
                and _matches(entry.path, digest, size)
            ),
            None,
        )
        if original is None:
            raise ValueError(
                "Keep the exact full-size original as Folder.jpg or Folder.png in each "
                "album folder before embedding a smaller cover."
            )
        originals.append(original)
    return tuple(originals)


def _matches(path: Path, digest: str, size: int) -> bool:
    try:
        descriptor = _open_stable_source_handle(path)
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(stream.fileno())
            if before.st_size != size:
                return False
            data = stream.read(size + 1)
            after = os.fstat(stream.fileno())
            _assert_no_reparse_components(path)
            return (
                len(data) == size == after.st_size
                and after.st_mtime_ns == before.st_mtime_ns
                and os.path.samestat(path.lstat(), descriptor.info)
                and hashlib.sha256(data).hexdigest() == digest
            )
    except (ArtworkMutationError, OSError):
        return False
