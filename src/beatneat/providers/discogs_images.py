"""Discogs image URLs: thumbnails and the stored image they show (0.7.83).

Discogs serves every image of a release through its image proxy (``i.discogs.com``) at two
renditions the API names: ``uri`` (the full image, up to 600 px) and ``uri150`` (a 150 x 150
thumbnail at JPEG quality 40). Both are signed URLs of the same stored image, for example::

    https://i.discogs.com/<signature>/rs:fit/g:sm/q:40/h:150/w:150/czM6Ly9kaXNjb2dz...LmpwZWc.jpeg
    https://i.discogs.com/<signature>/rs:fit/g:sm/q:90/h:600/w:600/czM6Ly9kaXNjb2dz...LmpwZWc.jpeg

The signature differs, so a thumbnail's full rendition cannot be built from the thumbnail; it
is found by the stored image's key (the encoded path after the processing options, which can
be split over several path segments). Older thumbor-style URLs
(``.../fit-in/150x150/filters:.../discogs-images/R-1-2.jpeg.jpg``) are recognised too.

Example: a reviewer pinned ``uri150`` thumbnails as album covers; Full Auto would have embedded
them. :func:`discogs_thumbnail_url` recognises such a pin so the full image can be
used when the tool's evidence has it, and the reviewed-cover minimum size refuses it otherwise.
"""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

__all__ = [
    "DISCOGS_REVIEWER_ACCEPTS",
    "DISCOGS_THUMBNAIL_MAX_PIXELS",
    "discogs_image_key",
    "discogs_signed_image_url",
    "discogs_thumbnail_url",
]

# 0.7.85: the Accept headers a reviewer's download of a Discogs image may have sent (none, as
# Python's urllib; curl's and requests' ``*/*``; a JPEG-only client; browsers' image requests).
# Discogs' image proxy answers one signed URL with other bytes by its Accept header: reviewed
# pins carried the SHA-256 of a plain download, while the tool's request got other bytes.
DISCOGS_REVIEWER_ACCEPTS: tuple[str | None, ...] = (
    None,
    "*/*",
    "image/jpeg",
    "image/webp,*/*",
    "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
)

# A rendition this small on both sides is a thumbnail (uri150 is 150 x 150).
DISCOGS_THUMBNAIL_MAX_PIXELS = 150
_HOSTS = frozenset({"i.discogs.com", "img.discogs.com"})
_OPTION = re.compile(r"^[a-z]{1,4}:[^/]*$", re.IGNORECASE)
_SIZE_OPTION = re.compile(r"^(?:h|w|height|width|s|size):(\d{1,5})(?::(\d{1,5}))?$", re.IGNORECASE)
_THUMBOR_SIZE = re.compile(r"^(\d{1,5})x(\d{1,5})$")
_EXTENSION = re.compile(r"\.(?:jpe?g|png|gif|webp)$", re.IGNORECASE)


def _segments(url: str) -> list[str] | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.casefold() != "https" or (parts.hostname or "").casefold() not in _HOSTS:
        return None
    return [unquote(segment) for segment in parts.path.split("/") if segment]


def _thumbor_index(segments: list[str]) -> int | None:
    return next(
        (index for index, segment in enumerate(segments) if segment == "discogs-images"), None
    )


def discogs_thumbnail_url(url: object) -> bool:
    """Whether ``url`` is a Discogs image proxy rendition of at most 150 px on each side."""

    if not isinstance(url, str):
        return False
    segments = _segments(url)
    if not segments:
        return False
    sizes: list[int] = []
    for segment in segments:
        option = _SIZE_OPTION.fullmatch(segment)
        if option is not None:
            sizes.extend(int(value) for value in option.groups() if value is not None)
            continue
        thumbor = _THUMBOR_SIZE.fullmatch(segment)
        if thumbor is not None:
            sizes.extend(int(value) for value in thumbor.groups())
    return bool(sizes) and max(sizes) <= DISCOGS_THUMBNAIL_MAX_PIXELS


def discogs_image_key(url: object) -> str | None:
    """The stored image a Discogs rendition URL shows (``None``: not a Discogs image URL).

    Two renditions of one image (``uri`` and ``uri150``) have the same key.
    """

    if not isinstance(url, str):
        return None
    segments = _segments(url)
    if not segments:
        return None
    thumbor = _thumbor_index(segments)
    if thumbor is not None:
        stored = "/".join(segments[thumbor + 1 :])
    else:
        # imgproxy: <signature>/<option:...>/.../<encoded source, maybe split>.<extension>
        body = segments[1:]
        start = next(
            (
                index
                for index in range(len(body) - 1, -1, -1)
                if _OPTION.fullmatch(body[index]) is not None
            ),
            None,
        )
        if start is None:
            return None
        stored = "".join(body[start + 1 :])
    stored = _EXTENSION.sub("", stored)
    stored = _EXTENSION.sub("", stored)  # thumbor keeps the source's extension, then adds one
    return stored or None


def discogs_signed_image_url(url: object) -> bool:
    """0.7.85: whether ``url`` is a signed Discogs image proxy URL of one stored image
    (``https://i.discogs.com/<signature>/<options>/<encoded source>``), the URL a Discogs API
    ``uri`` or ``uri150`` names; thumbor-style URLs are not."""

    if not isinstance(url, str):
        return False
    segments = _segments(url)
    if not segments or len(segments) < 3 or _thumbor_index(segments) is not None:
        return False
    if _OPTION.fullmatch(segments[0]) is not None:
        return False  # no signature before the processing options
    return discogs_image_key(url) is not None
