"""Re-encoded and unavailable reviewed covers (0.7.92).

A reviewer pins a cover by its URL and the SHA-256 of the bytes they viewed. Such pins can be
refused for two reasons: the provider (Deezer, Apple) serves the same picture in other bytes on a
later fetch (a CDN re-encode), or a pinned Cover Art Archive rendition (``.../<id>-1200.jpg``)
answers HTTP 500 while the same image's 500 px rendition and its original answer.

This module holds what the writer needs to honour such pins without ever accepting another
picture:

* :class:`CoverFingerprint`: the 64-bit difference hash (the same dHash ``automation/service``
  has used since 0.7.69), the pixel size and a 32 x 32 grey sample of an image. A re-encode of
  the same pixels keeps the size, moves the dHash by 0-4 bits and every cell of the grey sample
  by at most 2 levels (JPEG quality 40-95, measured on 120 synthetic covers); a caption added
  to the same cover ("Remastered", 40 px) moves the dHash as little but a grey cell by 7 levels
  or more, and another cover moves the dHash by 20 bits or more. :func:`reencoded_match`
  therefore requires the same size, at most ``REENCODED_PIN_TOLERANCE`` (4) bits and at most
  ``REENCODED_GREY_TOLERANCE`` (6) grey levels: the match ``perceptual_reencoded``.
* :class:`PinFingerprints`: the fingerprints of bytes the tool knows by their SHA-256 (every
  preview ``artwork.discover`` and ``artwork.discover_representative`` document, kept 12 hours;
  the reference a reviewer decision recorded), so a pin whose bytes the provider no longer
  serves still has its picture to compare with.
* :class:`FailedRenditions`: pinned Cover Art Archive renditions that failed (404, 410, 5xx, a
  transport failure) recently, so a later fetch of the same pin (Full Auto's uncached refetch, a
  cover retry) tries the image's other renditions before the failing address again.

Nothing here fetches anything or writes media.
"""

from __future__ import annotations

import base64
import binascii
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Final

from PIL import Image, UnidentifiedImageError

# The match kinds this module adds to reviewed_cover_match (0.7.69: exact, held_preview,
# reviewed_cover_store, viewed_perceptual_hash; 0.7.85: discogs_same_url_variant).
MATCH_PERCEPTUAL_REENCODED: Final = "perceptual_reencoded"
MATCH_CAA_RENDITION_FALLBACK: Final = "caa_rendition_fallback"
# Bits of the 64-bit difference hash a re-encode of the same pixels may move (measured 0-4).
REENCODED_PIN_TOLERANCE: Final = 4
# Grey levels (of 255) one cell of the 32 x 32 sample may move (re-encodes 1-2, a caption 7+).
REENCODED_GREY_TOLERANCE: Final = 6
# A Cover Art Archive rendition of another size is the same picture within the tolerance the
# 0.7.86 larger-rendition rule uses (``_REVIEWED_ARTWORK_PIXEL_TOLERANCE``): resampling to
# another size moves the dHash a few bits, and the release and image id are the archive's own.
RENDITION_TOLERANCE: Final = 8
GREY_SIZE: Final = 32
# The preview fingerprints are kept as long as the 0.7.37 offer evidence; one is about 1.2 KB
# (the grey sample), so the newest 8,000 previews take about 10 MB. A reviewer decision keeps
# its pin's fingerprint for good (cover_reference).
PIN_FINGERPRINT_SECONDS: Final = 12 * 60 * 60
PIN_FINGERPRINT_MAX_ENTRIES: Final = 8_000
# A failed pinned rendition is tried after its siblings for this long (a retry's record of it
# seeds it again later).
FAILED_RENDITION_SECONDS: Final = 6 * 60 * 60
FAILED_RENDITION_MAX_ENTRIES: Final = 5_000
_MAX_DECODE_SIDE: Final = 8192
_MAX_DECODE_PIXELS: Final = 32_000_000


@dataclass(frozen=True, slots=True)
class CoverFingerprint:
    """What identifies one cover picture: its dHash, its pixel size and a 32 x 32 grey sample."""

    perceptual_hash: str
    width: int
    height: int
    grey: bytes

    def document(self) -> dict[str, Any]:
        return {
            "perceptual_hash": self.perceptual_hash,
            "width": self.width,
            "height": self.height,
            "grey": base64.b64encode(self.grey).decode("ascii"),
        }

    @classmethod
    def from_document(cls, value: object) -> CoverFingerprint | None:
        """A fingerprint a decision or a retry recorded, or None when it is not one."""

        if not isinstance(value, Mapping):
            return None
        perceptual_hash, width, height, grey = (
            value.get("perceptual_hash"),
            value.get("width"),
            value.get("height"),
            value.get("grey"),
        )
        if (
            not isinstance(perceptual_hash, str)
            or len(perceptual_hash) != 16
            or any(character not in "0123456789abcdef" for character in perceptual_hash)
            or isinstance(width, bool)
            or isinstance(height, bool)
            or not isinstance(width, int)
            or not isinstance(height, int)
            or not 1 <= width <= _MAX_DECODE_SIDE
            or not 1 <= height <= _MAX_DECODE_SIDE
            or not isinstance(grey, str)
        ):
            return None
        try:
            sample = base64.b64decode(grey, validate=True)
        except (binascii.Error, ValueError):
            return None
        if len(sample) != GREY_SIZE * GREY_SIZE:
            return None
        return cls(perceptual_hash=perceptual_hash, width=width, height=height, grey=sample)


def cover_fingerprint(data: bytes) -> CoverFingerprint | None:
    """The fingerprint of image bytes (one bounded decode), or None when they do not decode.

    The dHash is computed exactly as ``automation.service._artwork_perceptual_hash`` computes it
    (that function returns this one's ``perceptual_hash``): grey, 9 x 8 Lanczos, one bit per
    neighbouring pair of a row.
    """

    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
            if (
                width < 1
                or height < 1
                or width > _MAX_DECODE_SIDE
                or height > _MAX_DECODE_SIDE
                or width * height > _MAX_DECODE_PIXELS
            ):
                return None
            image.load()
            grey_image = image.convert("L")
            sample = grey_image.resize((9, 8), resample=Image.Resampling.LANCZOS)
            pixels = list(sample.tobytes())
            grey_sample = grey_image.resize((GREY_SIZE, GREY_SIZE), resample=Image.Resampling.BOX)
            grey = grey_sample.tobytes()
    except (Image.DecompressionBombError, OSError, UnidentifiedImageError, ValueError):
        return None
    if len(pixels) != 72 or len(grey) != GREY_SIZE * GREY_SIZE:
        return None
    bits = 0
    for y in range(8):
        offset = y * 9
        for x in range(8):
            bits = (bits << 1) | int(pixels[offset + x] > pixels[offset + x + 1])
    return CoverFingerprint(
        perceptual_hash=f"{bits:016x}", width=width, height=height, grey=bytes(grey)
    )


def hash_distance(left: str, right: str) -> int:
    """Bits that differ between two 64-bit difference hashes (16 hex digits each)."""

    if len(left) != 16 or len(right) != 16:
        raise ValueError("Artwork perceptual hashes must be 64-bit hexadecimal values.")
    return (int(left, 16) ^ int(right, 16)).bit_count()


def grey_difference(left: CoverFingerprint, right: CoverFingerprint) -> int:
    """The largest difference of one cell of the two grey samples (0-255)."""

    return max(abs(a - b) for a, b in zip(left.grey, right.grey, strict=True))


def reencoded_match(
    reference: CoverFingerprint, downloaded: CoverFingerprint
) -> dict[str, int] | None:
    """The distances when ``downloaded`` is ``reference`` re-encoded (same picture), else None.

    Same pixel size, dHash within ``REENCODED_PIN_TOLERANCE`` bits and every grey cell within
    ``REENCODED_GREY_TOLERANCE`` levels; anything else is another picture (or another size of
    it, which is not a re-encode).
    """

    if (reference.width, reference.height) != (downloaded.width, downloaded.height):
        return None
    distance = hash_distance(reference.perceptual_hash, downloaded.perceptual_hash)
    if distance > REENCODED_PIN_TOLERANCE:
        return None
    grey = grey_difference(reference, downloaded)
    if grey > REENCODED_GREY_TOLERANCE:
        return None
    return {"distance": distance, "grey_difference": grey}


@dataclass(frozen=True, slots=True)
class _Entry:
    fingerprint: CoverFingerprint
    source: str
    provider_key: str | None
    url: str | None
    expires_at: float


class PinFingerprints:
    """Fingerprints of bytes the tool knows by their SHA-256 (thread-safe, bounded, 12 hours).

    ``source`` says where one came from: ``discovery_preview`` (a preview an artwork discovery
    document showed a reviewer, whose SHA-256 a pin_target names) or ``decision_record`` (the
    reference a reviewer decision recorded, seeded when Full Auto reads the decision).
    """

    def __init__(
        self,
        *,
        seconds: float = PIN_FINGERPRINT_SECONDS,
        max_entries: int = PIN_FINGERPRINT_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._seconds = seconds
        self._max_entries = max_entries
        self._clock = clock
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._lock = threading.Lock()

    def record(
        self,
        sha256: str,
        fingerprint: CoverFingerprint,
        *,
        source: str,
        provider_key: str | None = None,
        url: str | None = None,
    ) -> None:
        key = sha256.lower()
        now = self._clock()
        with self._lock:
            self._entries.pop(key, None)
            self._entries[key] = _Entry(
                fingerprint=fingerprint,
                source=source,
                provider_key=provider_key,
                url=url,
                expires_at=now + self._seconds,
            )
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def get(self, sha256: str) -> tuple[CoverFingerprint, str] | None:
        """(fingerprint, source) of the bytes with this SHA-256, while it is kept."""

        key = sha256.lower() if isinstance(sha256, str) else ""
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.expires_at <= now:
                self._entries.pop(key, None)
                return None
            return entry.fingerprint, entry.source

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


class FailedRenditions:
    """Pinned Cover Art Archive renditions that failed recently: URL -> why (thread-safe)."""

    def __init__(
        self,
        *,
        seconds: float = FAILED_RENDITION_SECONDS,
        max_entries: int = FAILED_RENDITION_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._seconds = seconds
        self._max_entries = max_entries
        self._clock = clock
        self._entries: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._lock = threading.Lock()

    def record(self, url: str, failure: str) -> None:
        now = self._clock()
        with self._lock:
            self._entries.pop(url, None)
            self._entries[url] = (failure[:200], now + self._seconds)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def forget(self, url: str) -> None:
        with self._lock:
            self._entries.pop(url, None)

    def current(self) -> dict[str, str]:
        """The unexpired failures (URL -> why)."""

        now = self._clock()
        with self._lock:
            for url in [url for url, (_why, until) in self._entries.items() if until <= now]:
                self._entries.pop(url, None)
            return {url: why for url, (why, _until) in self._entries.items()}

    def documents(self, urls: Iterable[str]) -> list[dict[str, str]]:
        """The failures of ``urls`` this process remembers, for a retry's record."""

        current = self.current()
        return [{"url": url, "failure": current[url]} for url in urls if url in current]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


def caa_rendition_order(url: str, *, failed_earlier: bool) -> list[str]:
    """The addresses a reviewed Cover Art Archive pin is fetched from, in order (0.7.92).

    The pinned rendition first; when it fails (or ``failed_earlier``: it failed recently, a
    cover retry's record) the image's original (for a pinned thumbnail), then its 1200, 500 and
    250 px renditions, never the failed one; after an earlier failure the pinned URL comes last.
    Empty for a URL that names no Cover Art Archive image. The same order
    ``ArtworkDiscoveryService._archive_renditions`` follows.
    """

    from beatneat.providers.reviewer_artwork import cover_art_archive_thumbnail_urls

    renditions = dict(cover_art_archive_thumbnail_urls(url))
    if not renditions:
        return []
    siblings = [
        address
        for address in dict.fromkeys(
            [
                *(renditions[key] for key in ("original",) if key in renditions),
                *(renditions[key] for key in ("1200", "500", "250") if key in renditions),
            ]
        )
        if address != url
    ]
    return [*siblings, url] if failed_earlier else [url, *siblings]


def rendition_acceptor(
    references: Iterable[tuple[str, str]] | Callable[[], Iterable[tuple[str, str]]],
) -> tuple[Callable[[bytes], bool], dict[str, Any]]:
    """A check of another rendition of a pinned Cover Art Archive image, and what it found.

    ``references`` are (source, dHash) pairs known to be the pinned picture, or a function that
    returns them (called once, when a rendition is first checked: most fetches never need it).
    The check accepts bytes whose dHash is within ``RENDITION_TOLERANCE`` of one of them (the
    first that answers) and records the reference and the distance in the returned dict.
    """

    found: dict[str, Any] = {}
    gathered: list[list[tuple[str, str]]] = []

    def known_references() -> list[tuple[str, str]]:
        if not gathered:
            pairs = references() if callable(references) else references
            gathered.append([(source, value) for source, value in pairs if isinstance(value, str)])
        return gathered[0]

    def accept(data: bytes) -> bool:
        known = known_references()
        if not known:
            return False
        fingerprint = cover_fingerprint(data)
        if fingerprint is None:
            return False
        for source, value in known:
            try:
                distance = hash_distance(value, fingerprint.perceptual_hash)
            except ValueError:
                continue
            if distance <= RENDITION_TOLERANCE:
                found.clear()
                found.update(reference=source, distance=distance, tolerance=RENDITION_TOLERANCE)
                return True
        return False

    return accept, found


def rendition_fallback_evidence(
    report: Mapping[str, Any], acceptance: Mapping[str, Any]
) -> dict[str, Any]:
    """The ``caa_rendition_fallback`` evidence of one fallback report (which URL, and why)."""

    evidence: dict[str, Any] = {
        "match": MATCH_CAA_RENDITION_FALLBACK,
        "pinned_url": report.get("pinned_url"),
        "failure": report.get("failure"),
        "url": report.get("url"),
        "verified_by": report.get("verified_by"),
        "tried": list(report.get("tried") or ()),
    }
    if report.get("verified_by") == "perceptual_hash":
        evidence.update(
            {
                key: acceptance[key]
                for key in ("reference", "distance", "tolerance")
                if key in acceptance
            }
        )
    return evidence


__all__ = [
    "FAILED_RENDITION_SECONDS",
    "GREY_SIZE",
    "MATCH_CAA_RENDITION_FALLBACK",
    "MATCH_PERCEPTUAL_REENCODED",
    "PIN_FINGERPRINT_SECONDS",
    "REENCODED_GREY_TOLERANCE",
    "REENCODED_PIN_TOLERANCE",
    "RENDITION_TOLERANCE",
    "CoverFingerprint",
    "FailedRenditions",
    "PinFingerprints",
    "caa_rendition_order",
    "cover_fingerprint",
    "grey_difference",
    "hash_distance",
    "reencoded_match",
    "rendition_acceptor",
    "rendition_fallback_evidence",
]
