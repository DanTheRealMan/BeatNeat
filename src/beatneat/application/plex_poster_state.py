"""Plex album posters: what fetching one says, the copy a cover is uploaded as, and an album's
majority cover (0.8.1).

Example: over a hundred recently added or changed albums pointed at poster images Plex no longer
had (``/library/metadata/<k>/thumb/<ts>`` answered HTTP 404) and some had none, while their files
embed good covers. ``plex.check`` said
``artwork_content_status`` ``presence_only`` when the poster could not be fetched and called the
album synchronized; ``plex.sync`` saw the poster as "present". No resync ever uploaded the cover.
Likewise, after a cover-only tranche Plex re-created one album under a new rating key with a
300 px poster instead of the reviewed 3000 px cover, and another album's poster link answered 404
right after the write.

* :func:`fetch_poster` (read-only): ``ok`` (the image decodes: its dHash and size), ``missing``
  (HTTP 404 or 410, or no bytes: Plex no longer has the image) or ``unreadable`` (any other
  failure: Plex did not answer, the image does not decode). Only ``missing`` is a verdict about
  the poster; ``unreadable`` says nothing (the check stays ``presence_only``).
* :func:`smaller_poster`: a poster less than half the size (longer side) of the cover the file
  embeds, the cover's size capped at the upload's ``max_pixels``, is not that cover
  (``plex_check_poster_size``).
* :func:`upload_copy`: what is sent to Plex for a cover: the bytes themselves when Plex takes them
  (at most :data:`MAX_PLEX_ARTWORK_UPLOAD_BYTES`, Plex's 10 MB limit: an 11 MB 2842 px PNG was
  refused), else a re-encoded JPEG copy at most ``max_pixels`` on its longer side at
  ``quality`` (``plex_poster_upload_max_pixels``, ``plex_poster_upload_jpeg_quality``), smaller
  copies only when that is still too big. The file's own cover is never touched.
* :func:`majority_cover`: the cover most of an album's tracks embed (perceptual hashes within
  :data:`MATCH_DISTANCE`): under ``strict_majority`` it must be more than half of the covered
  tracks, under ``plurality`` the largest group (a tie is ``covers_disagree``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Final, Literal

from PIL import Image, UnidentifiedImageError

from beatneat.application.plex_integration import (
    MAX_PLEX_ARTWORK_UPLOAD_BYTES,
    PlexIntegrationError,
)

MATCH_DISTANCE: Final = 8
# The most bytes one poster fetch reads (Plex's upload limit: a bigger poster is unreadable,
# as before 0.8.1).
MAX_POSTER_FETCH_BYTES: Final = MAX_PLEX_ARTWORK_UPLOAD_BYTES
_MISSING_HTTP: Final = ("HTTP 404", "HTTP 410")
_MAX_DECODE_SIDE: Final = 12_000
_MAX_DECODE_PIXELS: Final = 64_000_000
# Smaller copies tried after the setting's own copy is still over Plex's limit.
_FALLBACK_STEPS: Final = ((2400, 86), (2000, 82), (1600, 78), (1200, 74), (900, 68))

PosterState = Literal["ok", "missing", "unreadable"]


@dataclass(frozen=True, slots=True)
class PosterFetch:
    """What fetching one poster reference said."""

    state: PosterState
    fingerprint: str | None = None
    width: int | None = None
    height: int | None = None
    byte_count: int | None = None
    reason: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "width": self.width,
            "height": self.height,
            "bytes": self.byte_count,
            "reason": self.reason,
        }


def missing_answer(error: BaseException) -> bool:
    """A Plex answer that the image is gone (HTTP 404 or 410)."""

    text = str(error)
    return isinstance(error, PlexIntegrationError) and any(code in text for code in _MISSING_HTTP)


def fingerprint_image(data: bytes) -> tuple[str, int, int] | None:
    """The dHash (16 hex digits) and pixel size of image bytes, or None when they do not
    decode (the same dHash as ``reviewed_cover_evidence.cover_fingerprint``)."""

    from beatneat.automation.reviewed_cover_evidence import cover_fingerprint

    found = cover_fingerprint(data)
    return None if found is None else (found.perceptual_hash, found.width, found.height)


def image_size(data: bytes) -> tuple[int, int] | None:
    """An image's pixel size from its header (nothing decoded), or None."""

    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
    except (Image.DecompressionBombError, OSError, UnidentifiedImageError, ValueError):
        return None
    return (width, height) if width > 0 and height > 0 else None


def fetch_poster(client: Any, artwork_path: str) -> PosterFetch:
    """Fetch one poster reference and say what it is (see the module); never raises for a
    Plex or decode failure."""

    try:
        data = client.artwork_bytes(artwork_path, maximum_bytes=MAX_POSTER_FETCH_BYTES)
    except PlexIntegrationError as error:
        if missing_answer(error):
            return PosterFetch("missing", reason="http_404")
        return PosterFetch("unreadable", reason=str(error)[:200] or type(error).__name__)
    except (OSError, RuntimeError, ValueError) as error:
        return PosterFetch("unreadable", reason=str(error)[:200] or type(error).__name__)
    if not data:
        return PosterFetch("missing", reason="empty", byte_count=0)
    found = fingerprint_image(bytes(data))
    if found is None:
        return PosterFetch("unreadable", reason="undecodable", byte_count=len(data))
    fingerprint, width, height = found
    return PosterFetch("ok", fingerprint, width, height, len(data))


def hash_distance(left: str, right: str) -> int:
    if len(left) != 16 or len(right) != 16:
        raise ValueError("Artwork perceptual hashes must be 64-bit hexadecimal values.")
    return (int(left, 16) ^ int(right, 16)).bit_count()


def same_image(left: str | None, right: str | None) -> bool:
    return bool(left and right) and hash_distance(str(left), str(right)) <= MATCH_DISTANCE


def smaller_poster(
    poster: tuple[int, int] | None, cover: tuple[int, int] | None, *, max_pixels: int
) -> bool:
    """A poster less than half the size of the cover (its longer side capped at
    ``max_pixels``, what an upload sends at most): not the cover the file embeds."""

    if poster is None or cover is None:
        return False
    expected = min(max(cover), max(1, int(max_pixels)))
    return max(poster) * 2 < expected


@dataclass(frozen=True, slots=True)
class UploadCopy:
    """The bytes a cover is uploaded to Plex as."""

    data: bytes
    mime_type: str
    reencoded: bool
    width: int | None
    height: int | None

    def document(self) -> dict[str, Any]:
        return {
            "bytes": len(self.data),
            "mime_type": self.mime_type,
            "reencoded": self.reencoded,
            "width": self.width,
            "height": self.height,
        }


def upload_copy(
    data: bytes,
    mime_type: str,
    *,
    max_pixels: int = 3000,
    quality: int = 90,
    limit: int = MAX_PLEX_ARTWORK_UPLOAD_BYTES,
) -> UploadCopy:
    """The cover as Plex takes it (see the module); raises ``ValueError`` when no copy fits."""

    clean_mime = mime_type.strip().casefold()
    if clean_mime == "image/jpg":
        clean_mime = "image/jpeg"
    if data and len(data) <= limit and clean_mime in {"image/jpeg", "image/png", "image/webp"}:
        size = image_size(data)
        return UploadCopy(
            bytes(data),
            clean_mime,
            False,
            None if size is None else size[0],
            None if size is None else size[1],
        )
    try:
        with Image.open(BytesIO(data)) as source:
            width, height = source.size
            if (
                width < 1
                or height < 1
                or width > _MAX_DECODE_SIDE
                or height > _MAX_DECODE_SIDE
                or width * height > _MAX_DECODE_PIXELS
            ):
                raise ValueError("The cover exceeds the safe decoded-size limit.")
            source.load()
            image = source.convert("RGB")
    except (Image.DecompressionBombError, OSError, UnidentifiedImageError) as error:
        raise ValueError("The cover could not be decoded for the Plex upload.") from error
    steps = ((max(1, int(max_pixels)), max(1, min(100, int(quality)))), *_FALLBACK_STEPS)
    for maximum, step_quality in steps:
        scaled = image.copy()
        scaled.thumbnail((maximum, maximum), resample=Image.Resampling.LANCZOS)
        encoded = BytesIO()
        scaled.save(encoded, format="JPEG", quality=step_quality, optimize=True)
        payload = encoded.getvalue()
        if len(payload) <= limit:
            return UploadCopy(payload, "image/jpeg", True, scaled.width, scaled.height)
    raise ValueError("The cover could not be reduced below Plex's 10 MB upload limit.")


@dataclass(frozen=True, slots=True)
class CoverVote:
    """One track's embedded cover."""

    source_path: str
    fingerprint: str
    sha256: str
    byte_count: int
    mime_type: str
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class MajorityCover:
    """The cover an album's tracks agree on (or why none)."""

    status: Literal["chosen", "covers_disagree", "no_embedded_cover"]
    cover: CoverVote | None
    votes: int
    covered: int
    groups: tuple[int, ...]

    def document(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "votes": self.votes,
            "covered_tracks": self.covered,
            "groups": list(self.groups),
            "cover": None
            if self.cover is None
            else {
                "source_path": self.cover.source_path,
                "sha256": self.cover.sha256,
                "bytes": self.cover.byte_count,
                "mime_type": self.cover.mime_type,
                "width": self.cover.width,
                "height": self.cover.height,
            },
        }


def majority_cover(votes: Sequence[CoverVote], *, choice: str = "strict_majority") -> MajorityCover:
    """The cover most tracks embed (see the module); within the winning group the largest
    rendition (pixels, then bytes, then the path for a stable choice)."""

    if not votes:
        return MajorityCover("no_embedded_cover", None, 0, 0, ())
    groups: list[list[CoverVote]] = []
    for vote in sorted(votes, key=lambda item: item.source_path):
        for group in groups:
            if same_image(group[0].fingerprint, vote.fingerprint):
                group.append(vote)
                break
        else:
            groups.append([vote])
    groups.sort(key=lambda group: (-len(group), group[0].source_path))
    sizes = tuple(len(group) for group in groups)
    best = groups[0]
    tie = len(groups) > 1 and len(groups[1]) == len(best)
    agreed = len(best) * 2 > len(votes) if choice == "strict_majority" else not tie
    if not agreed:
        return MajorityCover("covers_disagree", None, len(best), len(votes), sizes)
    chosen = max(
        best,
        key=lambda item: (item.width * item.height, item.byte_count, item.source_path),
    )
    return MajorityCover("chosen", chosen, len(best), len(votes), sizes)


__all__ = [
    "MATCH_DISTANCE",
    "MAX_POSTER_FETCH_BYTES",
    "CoverVote",
    "MajorityCover",
    "PosterFetch",
    "UploadCopy",
    "fetch_poster",
    "fingerprint_image",
    "hash_distance",
    "image_size",
    "majority_cover",
    "missing_answer",
    "same_image",
    "smaller_poster",
    "upload_copy",
]
