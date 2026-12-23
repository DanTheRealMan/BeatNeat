"""One file's cover facts: the picture its tags embed (0.8.14: cover facts).

The Albums view flags *Small cover* and *Mixed covers* from facts about each track's embedded
picture, which the inventory never held (it counts pictures, ``artwork_count``, nothing more).
:func:`read_cover_facts` reads them from one file:

* **What is read:** only the file's tag, where the picture is, through the same reader the app
  shows covers with (``audio/media.read_media_embedded_front_cover``: the front cover, else the
  first picture; a tag of another container under an ``.mp3`` name is read with that container's
  reader). Never the audio; nothing is written next to the file.
* **What is kept:** the picture's width and height (from the image header, nothing decoded), its
  bytes and type, the SHA-256 of its bytes and its difference hash (``plex_poster_state
  .fingerprint_image``, the one decode, the same 64-bit dHash the Plex poster checks and the
  reviewed-cover evidence use). No picture bytes are kept.

:func:`facts_from_picture` derives the same facts from picture bytes already in memory (a scan's
inspection, ``scan_service``).

Outcomes (:data:`CoverFactStatus`): ``picture`` (the facts), ``no_picture`` (the tag embeds none),
``picture_unreadable`` (a picture whose image header does not read, or that the reader refuses:
empty, over 25 MB, or of a type its bytes contradict) and ``tag_unreadable`` (the tag itself
does not parse). A file that cannot be opened (missing, its volume not answering) raises
``OSError``: nothing is known, so nothing is stored.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Mapping
from os import PathLike
from typing import Any, Final

from mutagen import MutagenError

from beatneat.application.plex_poster_state import fingerprint_image, image_size
from beatneat.audio.id3_reader import EmbeddedPictureRefused
from beatneat.domain.cover_facts import FACTS_VERSION, STATUSES, CoverFacts, CoverFactStatus

MAX_MIME_LENGTH: Final = 64
# A header claiming a side longer than this is not a picture anyone embeds (the table's check).
MAX_SIDE: Final = 1_000_000

type FileIdentity = tuple[int, int, int]


def facts_from_picture(data: bytes, mime_type: str) -> CoverFacts:
    """The facts of picture bytes: the header's size, the bytes' SHA-256, one decode for the
    difference hash (None when the pixels do not decode although the header reads)."""

    payload = bytes(data)
    clean_mime = " ".join(str(mime_type).split()).casefold()[:MAX_MIME_LENGTH] or None
    if not payload:
        return CoverFacts("picture_unreadable", byte_count=0, mime_type=clean_mime)
    digest = hashlib.sha256(payload).hexdigest()
    size = image_size(payload)
    if size is None or max(size) > MAX_SIDE:
        return CoverFacts(
            "picture_unreadable", byte_count=len(payload), mime_type=clean_mime, sha256=digest
        )
    found = fingerprint_image(payload)
    return CoverFacts(
        "picture",
        width=int(size[0]),
        height=int(size[1]),
        byte_count=len(payload),
        mime_type=clean_mime,
        sha256=digest,
        fingerprint=None if found is None else found[0],
    )


def facts_from_inspection(result: object, inspected: Mapping[str, Any]) -> CoverFacts | None:
    """The cover facts a scan's inspection already holds (``inspect_media(...,
    keep_front_cover=True)``), or None when it holds none: an ID3 tag's front cover (its facts),
    a picture that reader refused, or no picture at all (``artwork_count`` 0, any format). A
    tag of another format with pictures holds no bytes here: the read job reads it."""

    cover = getattr(result, "front_cover", None)
    if cover is not None:
        return facts_from_picture(bytes(cover.data), str(cover.mime_type))
    if getattr(result, "front_cover_refused", False):
        return CoverFacts("picture_unreadable")
    status = str(inspected.get("status") or "")
    if status in {"ok", "no_id3"} and int(inspected.get("artwork_count") or 0) == 0:
        return CoverFacts("no_picture")
    return None


def file_identity(path: str | PathLike[str]) -> FileIdentity | None:
    """The size, modification time (ns) and file id of a file, or None when it cannot be read.

    A write promotes a new file over the old one, which changes the file id even when a tag
    write keeps the size and the time; a file system without file ids reports 0."""

    try:
        info = os.stat(path)
    except OSError:
        return None
    return int(info.st_size), int(info.st_mtime_ns), int(getattr(info, "st_ino", 0) or 0)


def changed_between(before: FileIdentity | None, after: FileIdentity | None) -> bool:
    """Whether a file changed between two :func:`file_identity` reads."""

    if before is None or after is None:
        return True
    if before[:2] != after[:2]:
        return True
    return bool(before[2] and after[2] and before[2] != after[2])


def _opening_failure(error: BaseException) -> OSError | None:
    """The ``OSError`` behind a reader's failure (mutagen wraps an ``IOError`` in its own
    ``MutagenError``): the file could not be read at all, so nothing is known."""

    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, OSError):
            return current
        for argument in getattr(current, "args", ()):
            if isinstance(argument, OSError):
                return argument
        current = current.__cause__ or current.__context__
    return None


def _front_picture(path: str | PathLike[str]) -> Any:
    """The front-cover preview of the file's own tag format (None: no picture); raises."""

    from mutagen.id3 import ID3NoHeaderError

    from beatneat.audio.formats import media_backend
    from beatneat.audio.media import content_mismatch, read_media_embedded_front_cover

    try:
        return read_media_embedded_front_cover(path)
    except ID3NoHeaderError:
        # No ID3 tag: no picture, unless the bytes are another container BeatNeat reads
        # (inspect_media reads those with that container's reader, and so does this).
        mismatch = content_mismatch(path)
        if mismatch is None or mismatch.readable_as is None:
            return None
        return media_backend(mismatch.readable_as).read_front_cover(path)


def read_front_picture(path: str | PathLike[str]) -> Any:
    """The picture the cover facts read from a file (the front cover, else the first picture;
    a tag of another container under an ``.mp3`` name with that container's reader), or None;
    raises as the reader does. 0.8.17: the mixed-covers fix reads the album's main cover's
    bytes with it, so they are exactly the bytes whose facts chose it."""

    return _front_picture(path)


def read_cover_facts(
    path: str | PathLike[str], *, reader: Callable[[str | PathLike[str]], Any] | None = None
) -> CoverFacts:
    """The cover facts of one file (see the module). Raises ``OSError`` when the file cannot be
    opened or read; every other failure is an outcome."""

    read = _front_picture if reader is None else reader
    try:
        preview = read(path)
    except OSError:
        raise
    except (MutagenError, ValueError, TypeError, KeyError, IndexError, EOFError) as error:
        opening = _opening_failure(error)
        if opening is not None:
            raise opening from error
        if isinstance(error, EmbeddedPictureRefused):
            # The reader found a picture and refused it (empty, over 25 MB, or a type its
            # bytes contradict).
            return CoverFacts("picture_unreadable")
        return CoverFacts("tag_unreadable")
    if preview is None:
        return CoverFacts("no_picture")
    return facts_from_picture(bytes(preview.data), str(preview.mime_type))


__all__ = [
    "FACTS_VERSION",
    "MAX_SIDE",
    "STATUSES",
    "CoverFactStatus",
    "CoverFacts",
    "FileIdentity",
    "changed_between",
    "facts_from_inspection",
    "facts_from_picture",
    "file_identity",
    "read_cover_facts",
    "read_front_picture",
]
