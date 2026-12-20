"""Larger renditions of the same cover image (0.7.86, the cover size rule).

Higher resolution and quality are always preferred: a reviewed pin names one rendition of an
image (the one the reviewer viewed), and a provider often serves the same image larger at a
sibling address. :func:`larger_renditions` lists those addresses, largest first:

* Cover Art Archive: a thumbnail (``<image id>-250/-500/-1200.jpg``) has its larger thumbnails
  and the original (``<image id>.jpg``);
* Apple: an ``.../<W>x<H>bb.jpg`` rendition has the 3,000, 1,200 and 600 pixel ones above it;
* Deezer: a ``.../<N>x<N>-000000-80-0-0.jpg`` cover or artist picture has the 1,000 pixel one.

Discogs addresses are signed (a ``uri150`` thumbnail's full ``uri`` is found through a
discovery, ``reviewed_cover_discogs_full_size``); Commons renditions are chosen by discovery.
The writer fetches each larger address and keeps it only when it decodes, is larger, and is the
same image by its perceptual hash (``automation/representative_cover_operations``); nothing here
fetches anything.
"""

from __future__ import annotations

import re
from typing import Final

from beatneat.providers.reviewer_artwork import cover_art_archive_image_identity

_CAA_SIZES: Final = (1200, 500, 250)
_APPLE_SIZES: Final = (3000, 1200, 600)
_APPLE_RENDITION = re.compile(
    r"^(https://[a-z0-9-]+\.mzstatic\.com/image/.+/)(\d{2,4})x(\d{2,4})(?:bb|cc|sr)?"
    r"(?:-\d{1,3})?\.(?:jpe?g|png|webp)$",
    re.IGNORECASE,
)
_DEEZER_RENDITION = re.compile(
    r"^(https://cdn-images\.dzcdn\.net/images/(?:cover|artist)/[0-9a-f]{32}/)(\d{2,4})x(\d{2,4})"
    r"(-\d{6}-\d{1,3}-\d-\d\.(?:jpg|png))$",
    re.IGNORECASE,
)
_DEEZER_LARGEST: Final = 1000


def larger_renditions(provider_key: str, url: str | None) -> tuple[str, ...]:
    """Addresses of larger renditions of the image at ``url``, largest first (none known: ())."""

    if not url:
        return ()
    key = provider_key.casefold()
    if key == "coverartarchive":
        identity = cover_art_archive_image_identity(url)
        if identity is None:
            return ()
        mbid, image_id, rendition = identity
        if rendition is None:
            return ()
        size = int(rendition)
        base = f"https://coverartarchive.org/release/{mbid}/{image_id}"
        return (f"{base}.jpg", *(f"{base}-{other}.jpg" for other in _CAA_SIZES if other > size))
    if key == "itunes":
        match = _APPLE_RENDITION.match(url)
        if match is None:
            return ()
        prefix, width, height = match.group(1), int(match.group(2)), int(match.group(3))
        current = min(width, height)
        return tuple(f"{prefix}{size}x{size}bb.jpg" for size in _APPLE_SIZES if size > current)
    if key == "deezer":
        match = _DEEZER_RENDITION.match(url)
        if match is None:
            return ()
        prefix, width, suffix = match.group(1), int(match.group(2)), match.group(4)
        if width >= _DEEZER_LARGEST:
            return ()
        return (f"{prefix}{_DEEZER_LARGEST}x{_DEEZER_LARGEST}{suffix}",)
    return ()


__all__ = ["larger_renditions"]
