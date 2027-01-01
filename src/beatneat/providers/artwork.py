"""Bounded HTTPS image retrieval for validated cover-art provider URLs."""

from __future__ import annotations

import warnings
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from threading import Lock

from PIL import Image, UnidentifiedImageError

from beatneat import __version__
from beatneat.providers.http import (
    HttpRequest,
    HttpTransport,
    ProviderCircuitBreaker,
    ProviderHttpError,
    ProviderResponseError,
    ProviderResponseSizeError,
    RateLimiter,
    RedirectPolicy,
    _asked_wait,
    _is_web_page,
    _rate_limited,
)

_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_ALLOWED_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
# The Accept header of every image request; 0.7.85: ``fetch(accept=...)`` may send another (or
# none) to reproduce a reviewer's download of an image proxy that varies its bytes by it.
DEFAULT_IMAGE_ACCEPT = "image/jpeg, image/png, image/webp"
_MAXIMUM_DECODED_DIMENSION = 16_384
_MAXIMUM_DECODED_PIXELS = 40_000_000


class ArtworkUnsafeDimensionsError(ProviderResponseSizeError):
    """Raised when valid image bytes exceed the bounded decode envelope."""


@dataclass(frozen=True, slots=True)
class ArtworkImageBytes:
    """One decode-ready provider image with bounded provenance."""

    url: str
    content_type: str
    data: bytes
    width: int
    height: int
    final_url: str | None = None


class ArtworkImageMemoryCache:
    """Thread-safe byte-bounded LRU for already validated artwork images."""

    def __init__(self, *, maximum_bytes: int = 48_000_000) -> None:
        if maximum_bytes < 1 or maximum_bytes > 256_000_000:
            raise ValueError("Artwork memory cache must be between 1 byte and 256 MB.")
        self._maximum_bytes = maximum_bytes
        self._entries: OrderedDict[str, ArtworkImageBytes] = OrderedDict()
        self._stored_bytes = 0
        self._lock = Lock()
        self._breakers: dict[RedirectPolicy, ProviderCircuitBreaker] = {}

    def breaker(self, policy: RedirectPolicy) -> ProviderCircuitBreaker:
        """Jobs share a cooldown per configured picture service, independent of metadata."""
        with self._lock:
            if policy not in self._breakers:
                self._breakers[policy] = ProviderCircuitBreaker("Artwork")
            return self._breakers[policy]

    def get(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes | None:
        """Return a compatible validated image and refresh its LRU position."""

        with self._lock:
            image = self._entries.get(url)
            if image is None or len(image.data) > maximum_bytes:
                return None
            self._entries.move_to_end(url)
            return image

    def evict(self, url: str) -> bool:
        """Forget the image held for ``url`` (0.7.65); whether one was held."""

        with self._lock:
            previous = self._entries.pop(url, None)
            if previous is None:
                return False
            self._stored_bytes -= len(previous.data)
            return True

    def put(self, url: str, image: ArtworkImageBytes) -> None:
        """Retain a validated image while keeping the cache within its byte ceiling."""

        image_bytes = len(image.data)
        if image_bytes > self._maximum_bytes:
            return
        with self._lock:
            previous = self._entries.pop(url, None)
            if previous is not None:
                self._stored_bytes -= len(previous.data)
            self._entries[url] = image
            self._stored_bytes += image_bytes
            while self._stored_bytes > self._maximum_bytes:
                _old_url, old_image = self._entries.popitem(last=False)
                self._stored_bytes -= len(old_image.data)


class ArtworkImageClient:
    """Fetch only allowlisted HTTPS image bytes with cardinality and size enforced by callers."""

    def __init__(
        self,
        *,
        transport: HttpTransport,
        rate_limiter: RateLimiter,
        url_policy: RedirectPolicy,
        request_timeout_seconds: int = 30,
        memory_cache: ArtworkImageMemoryCache | None = None,
    ) -> None:
        if not 5 <= request_timeout_seconds <= 30:
            raise ValueError("Artwork request timeout must be between 5 and 30 seconds.")
        self._transport = transport
        self._rate_limiter = rate_limiter
        self._url_policy = url_policy
        self._request_timeout_seconds = request_timeout_seconds
        self._memory_cache = memory_cache
        self._breaker = (
            memory_cache.breaker(url_policy) if memory_cache else ProviderCircuitBreaker("Artwork")
        )

    def fetch(
        self,
        url: str,
        *,
        maximum_bytes: int,
        is_cancelled: Callable[[], bool] | None = None,
        use_cache: bool = True,
        accept: str | None = DEFAULT_IMAGE_ACCEPT,
    ) -> ArtworkImageBytes:
        """Return one signature-validated image or fail without exposing response data.

        ``use_cache=False`` (0.7.65) evicts the image the memory cache holds for ``url`` and
        downloads it again; the fresh bytes then replace it. A reviewed cover whose SHA-256 did
        not match is fetched this way once: the cache keeps an image for the life of the
        process, and a CDN can serve another rendition at the same address later (Deezer).

        ``accept`` (0.7.85): the Accept header sent (``None``: none). Discogs' image proxy
        serves other bytes for the same signed URL by it (a reviewer's plain download got a
        JPEG, the tool's ``image/webp``-accepting request other bytes); a request with another
        Accept than the default neither reads nor fills the memory cache.
        """

        if maximum_bytes < 1 or maximum_bytes > 25_000_000:
            raise ValueError("Artwork size limit must be between 1 byte and 25 MB.")
        if not self._url_policy.permits(url):
            raise ValueError("Artwork URL is outside the provider allowlist.")
        variant = accept != DEFAULT_IMAGE_ACCEPT
        headers = {"User-Agent": _USER_AGENT}
        if accept is not None:
            headers = {"Accept": accept, **headers}
        if self._memory_cache is not None and not variant:
            if not use_cache:
                self._memory_cache.evict(url)
            else:
                cached = self._memory_cache.get(url, maximum_bytes=maximum_bytes)
                if cached is not None:
                    return cached
        self._rate_limiter.acquire(is_cancelled=is_cancelled)
        self._breaker.before_request()
        try:
            response = self._transport.send(
                HttpRequest(
                    method="GET",
                    url=url,
                    headers=headers,
                    body=None,
                    timeout=self._request_timeout_seconds,
                    maximum_response_bytes=maximum_bytes,
                    is_cancelled=is_cancelled,
                )
            )
            final_url = response.final_url or url
            if not self._url_policy.permits(final_url):
                raise ProviderResponseError(
                    "Artwork response final destination is outside the provider allowlist."
                )
        except ProviderHttpError as exc:
            self._breaker.record_failure(exc)
            raise
        except BaseException:
            self._breaker.record_neutral()
            raise
        if not 200 <= response.status < 300:
            limited = _rate_limited(response)
            error = ProviderHttpError(
                f"Artwork provider returned HTTP {response.status}.",
                status=response.status,
                retryable=limited or response.status in {500, 502, 503, 504},
                rate_limited=limited,
            )
            if error.retryable and (wait := _asked_wait(response)) is not None:
                self._breaker.hold(wait)
                self._rate_limiter.hold(wait)
            if response.status == 403:
                self._breaker.record_refusal()
            else:
                self._breaker.record_failure(error)
            raise error
        if _is_web_page(response):
            self._breaker.record_refusal()
            raise ProviderResponseError("Artwork provider returned an unsupported media type.")
        self._breaker.record_success()
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().casefold()
        if content_type not in _ALLOWED_IMAGE_TYPES:
            raise ProviderResponseError("Artwork provider returned an unsupported media type.")
        if not response.body or len(response.body) > maximum_bytes:
            raise ProviderResponseSizeError(
                "Artwork image was empty or exceeded the configured limit."
            )
        image = validate_artwork_bytes(
            url=url,
            content_type=content_type,
            data=response.body,
            final_url=final_url,
        )
        if self._memory_cache is not None and not variant:
            self._memory_cache.put(url, image)
        return image


def validate_artwork_bytes(
    *,
    url: str,
    content_type: str,
    data: bytes,
    final_url: str | None = None,
) -> ArtworkImageBytes:
    """Signature-check and fully decode bounded artwork bytes from a trusted local source."""

    normalized_type = content_type.split(";", 1)[0].strip().casefold()
    if normalized_type not in _ALLOWED_IMAGE_TYPES:
        raise ProviderResponseError("Artwork source returned an unsupported media type.")
    if not data or len(data) > 25_000_000:
        raise ProviderResponseSizeError("Artwork image was empty or exceeded the configured limit.")
    if _image_type_from_signature(data) != normalized_type:
        raise ProviderResponseError("Artwork media type did not match its byte signature.")
    width, height = _decode_image_dimensions(data, expected_content_type=normalized_type)
    return ArtworkImageBytes(
        url=url,
        content_type=normalized_type,
        data=data,
        width=width,
        height=height,
        final_url=final_url or url,
    )


def _image_type_from_signature(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _decode_image_dimensions(data: bytes, *, expected_content_type: str) -> tuple[int, int]:
    """Inspect dimensions before allocation, then require a complete successful decode."""

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                decoder_format = (image.format or "").casefold()
                width, height = image.size
                expected_format = {
                    "image/jpeg": "jpeg",
                    "image/png": "png",
                    "image/webp": "webp",
                }[expected_content_type]
                if decoder_format != expected_format:
                    raise ProviderResponseError(
                        "Artwork decoder format did not match its media type and byte signature."
                    )
                if (
                    width < 1
                    or height < 1
                    or width > _MAXIMUM_DECODED_DIMENSION
                    or height > _MAXIMUM_DECODED_DIMENSION
                    or width * height > _MAXIMUM_DECODED_PIXELS
                ):
                    raise ArtworkUnsafeDimensionsError(
                        "Artwork decoded dimensions exceeded the safe limit."
                    )
                image.load()
    except (ArtworkUnsafeDimensionsError, ProviderResponseError):
        raise
    except (Image.DecompressionBombError, OSError, UnidentifiedImageError, ValueError) as exc:
        raise ProviderResponseError("Artwork image could not be decoded completely.") from exc
    return width, height
