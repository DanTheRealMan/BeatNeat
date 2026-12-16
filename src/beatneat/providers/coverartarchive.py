"""Bounded, normalized Cover Art Archive release metadata gateway."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from beatneat import __version__
from beatneat.providers.artwork_policy import provider_artwork_url_permitted
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import (
    HttpRequest,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
)

_CAA_BASE = "https://coverartarchive.org"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_ARTWORK_REQUEST_TIMEOUT_SECONDS = 12
_MAX_IMAGES_PER_RELEASE = 64
_MAX_TYPES_PER_IMAGE = 16
_MAX_THUMBNAILS_PER_IMAGE = 8
_ALLOWED_THUMBNAIL_KEYS = frozenset({"250", "500", "1200", "small", "large"})
type ArtworkProviderKey = Literal[
    "coverartarchive",
    "itunes",
    "deezer",
    "discogs",
    "fanarttv",
    "theaudiodb",
    "lastfm",
    "brave",
    "local",
    "plex",
    # 0.7.52: a local image file a reviewer chose (never offered by discovery).
    "reviewer_file",
    # 0.7.86: representative covers: a free-licensed Wikimedia Commons image and a generated
    # text cover (only ever embedded through a reviewed pin).
    "wikimedia",
    "generated",
]
# 0.7.69: a store's parental advisory for an album edition: "explicit", "clean" (an edited
# edition: Apple "cleaned") or "not_explicit" (no advisory: Apple "notExplicit", Deezer
# explicit_lyrics false).
type ArtworkExplicitness = Literal["explicit", "clean", "not_explicit"]


@dataclass(frozen=True, slots=True)
class CoverArtImage:
    """Validated read-only artwork metadata and provenance URLs."""

    image_id: int
    image_url: str
    thumbnail_urls: tuple[tuple[str, str], ...]
    types: tuple[str, ...]
    front: bool
    back: bool
    approved: bool
    comment: str | None
    provider_key: ArtworkProviderKey = "coverartarchive"
    provider_name: str = "Cover Art Archive"
    provider_url: str | None = None
    # 0.7.69: the album edition's advisory as the store states it (Deezer explicit_lyrics,
    # Apple collectionExplicitness); None when the provider says nothing.
    explicitness: ArtworkExplicitness | None = None
    license_name: str | None = None
    license_url: str | None = None
    attribution_required: bool = False

    @property
    def preferred_thumbnail_url(self) -> str:
        """Return the highest-resolution validated thumbnail, falling back to the original."""

        thumbnails = dict(self.thumbnail_urls)
        numeric = sorted((int(key), url) for key, url in self.thumbnail_urls if key.isdecimal())
        if numeric:
            return numeric[-1][1]
        return thumbnails.get("large") or thumbnails.get("small") or self.image_url

    @property
    def preferred_thumbnail_dimension(self) -> int:
        """Return the declared square thumbnail dimension used for deterministic ranking."""

        dimensions = [int(key) for key, _url in self.thumbnail_urls if key.isdecimal()]
        if dimensions:
            return max(dimensions)
        keys = {key for key, _url in self.thumbnail_urls}
        return 500 if "large" in keys else 250 if "small" in keys else 0


@dataclass(frozen=True, slots=True)
class CoverArtRelease:
    """Artwork metadata for one canonical MusicBrainz release."""

    release_id: str
    images: tuple[CoverArtImage, ...]
    retrieved_at: datetime
    from_cache: bool

    @property
    def provenance_url(self) -> str:
        """Canonical human/provider evidence URL for this release lookup."""

        return f"{_CAA_BASE}/release/{self.release_id}"

    @property
    def preferred_front(self) -> CoverArtImage | None:
        """Prefer approved front artwork, then any explicitly front image."""

        for image in self.images:
            if image.front and image.approved:
                return image
        return next((image for image in self.images if image.front), None)

    @property
    def ranked_images(self) -> tuple[CoverArtImage, ...]:
        """Rank release-matched artwork with approved front covers and resolution first."""

        return tuple(
            sorted(
                self.images,
                key=lambda image: (
                    not (image.front and image.approved),
                    not image.front,
                    not image.approved,
                    -image.preferred_thumbnail_dimension,
                    image.image_id,
                ),
            )
        )


class CoverArtArchiveGateway:
    """Rate-limited release artwork metadata lookup; it never downloads image bytes."""

    provider_name = "Cover Art Archive album"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 30,
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("Cover Art Archive cache duration must be at least one day.")
        if http_client.requests_per_second > 1.0:
            raise ValueError("Cover Art Archive lookups allow at most one request per second.")
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def release(
        self,
        release_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> CoverArtRelease:
        """Fetch validated image metadata for one MusicBrainz release identity."""

        canonical_id = _canonical_release_id(release_id)
        cache_key = f"release:normalized-v1:{canonical_id}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="coverartarchive", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_release_artwork(
                cached.payload,
                cached.retrieved_at,
                expected_release_id=canonical_id,
                from_cache=True,
            )

        try:
            payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=f"{_CAA_BASE}/release/{canonical_id}",
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                    is_cancelled=is_cancelled,
                )
            )
        except ProviderHttpError as error:
            if error.status != 404:
                raise
            payload = {
                "release": f"https://musicbrainz.org/release/{canonical_id}",
                "images": [],
            }
        artwork = _parse_release_artwork(
            payload,
            timestamp,
            expected_release_id=canonical_id,
            from_cache=False,
        )
        cache_record = self._cache.upsert(
            provider="coverartarchive",
            key=cache_key,
            payload=_normalized_cache_payload(artwork),
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return CoverArtRelease(
            release_id=artwork.release_id,
            images=artwork.images,
            retrieved_at=cache_record.retrieved_at,
            from_cache=False,
        )

    def release_group_artwork(
        self,
        release_group_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        """Return CAA's representative cover for a MusicBrainz release group."""

        canonical_id = _canonical_release_id(release_group_id)
        cache_key = f"release-group:normalized-v1:{canonical_id}"
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="coverartarchive", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_release_group_artwork(cached.payload, expected_group_id=canonical_id)
        try:
            payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=f"{_CAA_BASE}/release-group/{canonical_id}",
                    headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                    body=None,
                    timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                    is_cancelled=is_cancelled,
                )
            )
        except ProviderHttpError as error:
            if error.status != 404:
                raise
            payload = {"release_group_id": canonical_id, "images": []}
        images = _parse_release_group_artwork(payload, expected_group_id=canonical_id)
        normalized = {
            "release_group_id": canonical_id,
            "images": [_normalized_image_payload(image) for image in images],
        }
        self._cache.upsert(
            provider="coverartarchive",
            key=cache_key,
            payload=normalized,
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return images


def _parse_release_artwork(
    payload: Mapping[str, object],
    retrieved_at: datetime,
    *,
    expected_release_id: str,
    from_cache: bool,
) -> CoverArtRelease:
    release_id = _release_id_from_url(payload.get("release"))
    if release_id != expected_release_id:
        raise ProviderResponseError(
            "Cover Art Archive response did not match the requested release."
        )
    raw_images = payload.get("images")
    if not isinstance(raw_images, list):
        raise ProviderResponseError("Cover Art Archive images must be a list.")
    if len(raw_images) > _MAX_IMAGES_PER_RELEASE:
        raise ProviderResponseError("Cover Art Archive response contains too many images.")
    images: list[CoverArtImage] = []
    image_ids: set[int] = set()
    for raw_image in raw_images:
        image = _parse_image(raw_image)
        if image.image_id in image_ids:
            raise ProviderResponseError("Cover Art Archive response contains duplicate image IDs.")
        image_ids.add(image.image_id)
        images.append(image)
    return CoverArtRelease(
        release_id=release_id,
        images=tuple(images),
        retrieved_at=_as_utc(retrieved_at),
        from_cache=from_cache,
    )


def _parse_release_group_artwork(
    payload: Mapping[str, object], *, expected_group_id: str
) -> tuple[CoverArtImage, ...]:
    cached_group_id = payload.get("release_group_id")
    if cached_group_id is not None and cached_group_id != expected_group_id:
        raise ProviderResponseError("Cover Art Archive release-group identity is invalid.")
    raw_images = payload.get("images")
    if not isinstance(raw_images, list) or len(raw_images) > _MAX_IMAGES_PER_RELEASE:
        raise ProviderResponseError("Cover Art Archive release-group images are invalid.")
    images: list[CoverArtImage] = []
    seen: set[int] = set()
    provenance = f"{_CAA_BASE}/release-group/{expected_group_id}"
    for raw_image in raw_images:
        image = _parse_image(raw_image)
        if image.image_id in seen:
            raise ProviderResponseError(
                "Cover Art Archive release-group response contains duplicate image IDs."
            )
        seen.add(image.image_id)
        images.append(replace(image, provider_url=provenance))
    return tuple(
        sorted(
            images,
            key=lambda image: (
                not (image.front and image.approved),
                not image.front,
                not image.approved,
                -image.preferred_thumbnail_dimension,
                image.image_id,
            ),
        )
    )


def _parse_image(value: object) -> CoverArtImage:
    if not isinstance(value, Mapping):
        raise ProviderResponseError("Cover Art Archive image must be an object.")
    raw_image_id = value.get("id")
    image_id = (
        int(raw_image_id)
        if isinstance(raw_image_id, str) and raw_image_id.isascii() and raw_image_id.isdigit()
        else raw_image_id
    )
    if isinstance(image_id, bool) or not isinstance(image_id, int) or not 1 <= image_id < 2**63:
        raise ProviderResponseError("Cover Art Archive image ID is invalid.")
    image_url = _normalized_https_url(value.get("image"), label="image URL")
    raw_thumbnails = value.get("thumbnails")
    if not isinstance(raw_thumbnails, Mapping):
        raise ProviderResponseError("Cover Art Archive thumbnails must be an object.")
    if len(raw_thumbnails) > _MAX_THUMBNAILS_PER_IMAGE:
        raise ProviderResponseError("Cover Art Archive image contains too many thumbnails.")
    thumbnails: list[tuple[str, str]] = []
    for raw_key, raw_url in raw_thumbnails.items():
        if not isinstance(raw_key, str) or raw_key not in _ALLOWED_THUMBNAIL_KEYS:
            raise ProviderResponseError("Cover Art Archive thumbnail size is invalid.")
        thumbnails.append((raw_key, _normalized_https_url(raw_url, label="thumbnail URL")))
    thumbnails.sort(key=lambda item: item[0])
    raw_types = value.get("types")
    if not isinstance(raw_types, list) or len(raw_types) > _MAX_TYPES_PER_IMAGE:
        raise ProviderResponseError("Cover Art Archive image types are invalid.")
    types: list[str] = []
    for raw_type in raw_types:
        types.append(_bounded_text(raw_type, label="image type", maximum=100))
    front = _strict_bool(value.get("front"), label="front flag")
    back = _strict_bool(value.get("back"), label="back flag")
    approved = _strict_bool(value.get("approved"), label="approval flag")
    return CoverArtImage(
        image_id=image_id,
        image_url=image_url,
        thumbnail_urls=tuple(thumbnails),
        types=tuple(types),
        front=front,
        back=back,
        approved=approved,
        comment=_optional_bounded_text(value.get("comment"), label="comment", maximum=500),
    )


def _normalized_cache_payload(artwork: CoverArtRelease) -> dict[str, object]:
    return {
        "release": f"https://musicbrainz.org/release/{artwork.release_id}",
        "images": [_normalized_image_payload(image) for image in artwork.images],
    }


def _normalized_image_payload(image: CoverArtImage) -> dict[str, object]:
    return {
        "id": image.image_id,
        "image": image.image_url,
        "thumbnails": dict(image.thumbnail_urls),
        "types": list(image.types),
        "front": image.front,
        "back": image.back,
        "approved": image.approved,
        "comment": image.comment,
    }


def _canonical_release_id(value: object) -> str:
    if not isinstance(value, str):
        raise ProviderResponseError("Cover Art Archive release ID must be a UUID.")
    try:
        return str(UUID(value))
    except ValueError as exc:
        raise ProviderResponseError("Cover Art Archive release ID must be a UUID.") from exc


def _release_id_from_url(value: object) -> str:
    if not isinstance(value, str) or len(value) > 2048:
        raise ProviderResponseError("Cover Art Archive release provenance is invalid.")
    parsed = urlsplit(value)
    if (
        parsed.scheme.casefold() not in {"http", "https"}
        or parsed.hostname is None
        or parsed.hostname.casefold() != "musicbrainz.org"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 443}
        or parsed.query
        or parsed.fragment
    ):
        raise ProviderResponseError("Cover Art Archive release provenance is invalid.")
    parts = tuple(part for part in parsed.path.split("/") if part)
    if len(parts) != 2 or parts[0].casefold() != "release":
        raise ProviderResponseError("Cover Art Archive release provenance is invalid.")
    return _canonical_release_id(parts[1])


def _normalized_https_url(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ProviderResponseError(f"Cover Art Archive {label} is invalid.")
    parsed = urlsplit(value)
    hostname = parsed.hostname.casefold() if parsed.hostname is not None else None
    scheme = parsed.scheme.casefold()
    try:
        port = parsed.port
    except ValueError as exc:
        raise ProviderResponseError(f"Cover Art Archive {label} is invalid.") from exc
    if (
        scheme not in {"http", "https"}
        or hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 443}
        or not parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise ProviderResponseError(f"Cover Art Archive {label} is invalid.")
    netloc = hostname if port is None else f"{hostname}:{port}"
    normalized = urlunsplit(("https", netloc, parsed.path, "", ""))
    if not provider_artwork_url_permitted("coverartarchive", normalized):
        raise ProviderResponseError(f"Cover Art Archive {label} is invalid.")
    return normalized


def _bounded_text(value: object, *, label: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProviderResponseError(f"Cover Art Archive {label} must not be blank.")
    clean = value.strip()
    if len(clean) > maximum:
        raise ProviderResponseError(f"Cover Art Archive {label} is too long.")
    return clean


def _optional_bounded_text(value: object, *, label: str, maximum: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ProviderResponseError(f"Cover Art Archive {label} must be text.")
    clean = value.strip()
    if not clean:
        return None
    if len(clean) > maximum:
        raise ProviderResponseError(f"Cover Art Archive {label} is too long.")
    return clean


def _strict_bool(value: object, *, label: str) -> bool:
    if not isinstance(value, bool):
        raise ProviderResponseError(f"Cover Art Archive {label} is invalid.")
    return value


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
