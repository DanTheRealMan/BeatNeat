"""Discogs release data as research evidence (0.7.79, roadmap 23).

Deep Research's Discogs catalog (``catalog_search.DiscogsOriginalAlbumGateway``) finds the masters
whose releases carry a song and, since 0.7.11, reads the earliest album masters' tracklists. A
pre-1965 single or 78 that MusicBrainz lacks needs more: the master's own tracklist (its A and B
sides), its main release's formats (Shellac, 10", 78 RPM; 7", 45 RPM), label, catalog number,
release date and country. The gateway reads one master or release per request through the
existing rate limit. It sends the stored personal access token only in the ``Authorization``
header.

The established release and master facts use the one-year cache
(``DISCOGS_RELEASE_DATA_CACHE_DAYS``). The 0.7.11 master tracklist cache
(``master-tracklist:v1:``) provides tracklist-only facts with ``complete=False`` when a request
is disabled. Styles are available from fresh release responses.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from beatneat import __version__
from beatneat.domain.genre_text import compact_genre
from beatneat.providers.artwork_policy import provider_artwork_url_permitted
from beatneat.providers.cache import ProviderCache
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.http import (
    HttpRequest,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
)

_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_DISCOGS_API = "https://api.discogs.com"
_TIMEOUT_SECONDS = 12
DISCOGS_RELEASE_DATA_CACHE_DAYS = 365
_MASTER_CACHE_PREFIX = "master-facts:v1:"
_RELEASE_CACHE_PREFIX = "release-facts:v1:"
# The 0.7.11 catalog search's master tracklists (position, title, duration ms).
_LEGACY_TRACKLIST_PREFIX = "master-tracklist:v1:"
_MAX_TRACKS = 64
_MAX_FORMATS = 12
_MAX_LABELS = 12
_MAX_ARTISTS = 16
_MAX_STYLES = 32
_MAX_STYLE_LENGTH = 120
_DISCOGS_NAME_NUMBER = re.compile(r"\s*\(\d+\)$")
_SOURCE_EDITION_POSITION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.-]{0,15}")
_SOURCE_EDITION_DURATION = re.compile(r"(?:[0-9]{1,3}|[0-9]{1,3}:[0-5][0-9]):[0-5][0-9]")


@dataclass(frozen=True, slots=True)
class DiscogsTrack:
    """One track of a Discogs tracklist: its position ("A", "B", "A1", "1"), title and length."""

    position: str
    title: str
    duration_ms: int | None = None


@dataclass(frozen=True, slots=True)
class DiscogsFormat:
    """One format of a release: "Shellac" with ('10"', "78 RPM"), "Vinyl" with ('7"', "45 RPM",
    "Single"), and its free text ("Unofficial Release" is a format description on Discogs)."""

    name: str
    descriptions: tuple[str, ...] = ()
    text: str | None = None


@dataclass(frozen=True, slots=True)
class DiscogsLabel:
    name: str
    catalog_number: str | None = None


@dataclass(frozen=True, slots=True)
class DiscogsMasterFacts:
    """A master: its title, artists, year (its earliest release's), main release and tracklist.

    ``complete`` is False when only the 0.7.11 tracklist cache answered (no title, year or main
    release).
    """

    master_id: int
    title: str | None
    artists: tuple[str, ...]
    year: int | None
    main_release_id: int | None
    tracklist: tuple[DiscogsTrack, ...]
    image_url: str | None
    thumbnail_url: str | None
    retrieved_at: datetime
    from_cache: bool
    complete: bool = True

    @property
    def source_url(self) -> str:
        return f"https://www.discogs.com/master/{self.master_id}"


@dataclass(frozen=True, slots=True)
class DiscogsReleaseFacts:
    """One release: formats, labels and catalog numbers, date, country, tracklist, image."""

    release_id: int
    master_id: int | None
    title: str
    artists: tuple[str, ...]
    year: int | None
    released: str | None
    country: str | None
    formats: tuple[DiscogsFormat, ...]
    labels: tuple[DiscogsLabel, ...]
    tracklist: tuple[DiscogsTrack, ...]
    image_url: str | None
    thumbnail_url: str | None
    retrieved_at: datetime
    from_cache: bool
    source_edition_tracklist_verified: bool = False
    styles: tuple[str, ...] = field(default=(), repr=False)

    @property
    def source_url(self) -> str:
        return f"https://www.discogs.com/release/{self.release_id}"

    @property
    def format_markers(self) -> frozenset[str]:
        """Every format name and description, casefolded ("shellac", '10"', "78 rpm", ...)."""

        return frozenset(
            value.casefold()
            for item in self.formats
            for value in (item.name, *item.descriptions, *((item.text,) if item.text else ()))
            if value
        )


class DiscogsReleaseGateway:
    """Read one Discogs master or release, cached for a year (0.7.79, roadmap 23)."""

    provider_name = "Discogs release data"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        token: str | None = None,
        cache_days: int = DISCOGS_RELEASE_DATA_CACHE_DAYS,
    ) -> None:
        if cache_days < 1:
            raise ValueError("Discogs release data are cached for at least one day.")
        if http_client.requests_per_second > 1.0:
            raise ValueError("Discogs release lookups allow at most one request per second.")
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._token = (token or "").strip() or None
        self._cache_days = cache_days

    def master(
        self,
        master_id: int,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> DiscogsMasterFacts | None:
        """The master's facts; None when it is unknown or (``fetch`` False) not cached."""

        identity = _positive_id(master_id, "Discogs master")
        timestamp = _as_utc(self._now())
        cached = self._cache.get(
            provider="discogs", key=f"{_MASTER_CACHE_PREFIX}{identity}", now=timestamp
        )
        if cached is not None:
            return _master_from_cache(identity, cached.payload, cached.retrieved_at)
        if not fetch:
            legacy = self._cache.get(
                provider="discogs", key=f"{_LEGACY_TRACKLIST_PREFIX}{identity}", now=timestamp
            )
            return (
                None
                if legacy is None
                else _master_from_legacy_tracklist(identity, legacy.payload, legacy.retrieved_at)
            )
        payload = self._get(f"/masters/{identity}", is_cancelled)
        facts = _parse_master(identity, payload, timestamp)
        self._cache.upsert(
            provider="discogs",
            key=f"{_MASTER_CACHE_PREFIX}{identity}",
            payload=_master_to_cache(facts),
            retrieved_at=timestamp,
            expires_at=timestamp + timedelta(days=self._cache_days),
        )
        return facts

    def release(
        self,
        release_id: int,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
        require_source_edition_tracklist: bool = False,
    ) -> DiscogsReleaseFacts | None:
        """Read release facts, with a verified tracklist and token for a direct edition link."""

        if require_source_edition_tracklist and self._token is None:
            return None
        identity = _positive_id(release_id, "Discogs release")
        timestamp = _as_utc(self._now())
        cached = self._cache.get(
            provider="discogs", key=f"{_RELEASE_CACHE_PREFIX}{identity}", now=timestamp
        )
        if cached is not None and (
            not require_source_edition_tracklist or "source_edition_tracklist" in cached.payload
        ):
            facts = _release_from_cache(identity, cached.payload, cached.retrieved_at)
        else:
            if not fetch:
                return None
            payload = self._get(f"/releases/{identity}", is_cancelled)
            facts = _parse_release(identity, payload, timestamp)
            self._cache.upsert(
                provider="discogs",
                key=f"{_RELEASE_CACHE_PREFIX}{identity}",
                payload=_release_to_cache(facts),
                retrieved_at=timestamp,
                expires_at=timestamp + timedelta(days=self._cache_days),
            )
        return (
            facts
            if not require_source_edition_tracklist or facts.source_edition_tracklist_verified
            else None
        )

    def release_with_styles(
        self,
        release_id: int,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> DiscogsReleaseFacts | None:
        """Fetch fresh authenticated edition facts and styles for review."""
        if self._token is None or (is_cancelled is not None and is_cancelled()):
            return None
        identity = _positive_id(release_id, "Discogs release")
        timestamp = _as_utc(self._now())
        payload = self._get(f"/releases/{identity}", is_cancelled)
        if is_cancelled is not None and is_cancelled():
            return None
        facts = _parse_release(identity, payload, timestamp)
        return facts if facts.source_edition_tracklist_verified else None

    def _get(self, path: str, is_cancelled: Callable[[], bool] | None) -> Mapping[str, object]:
        headers = {"Accept": "application/json", "User-Agent": _USER_AGENT}
        if self._token:
            headers["Authorization"] = f"Discogs token={self._token}"
        return self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{_DISCOGS_API}{path}",
                headers=headers,
                body=None,
                timeout=_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )


DISCOGS_RELEASE_LOOKUP_ERRORS = (ProviderHttpError, ProviderResponseError, OSError, ValueError)


def discogs_proof_images(
    gateway: DiscogsReleaseGateway,
    release: str,
    is_cancelled: Callable[[], bool] | None = None,
) -> tuple[CoverArtImage, ...]:
    """The primary image of a Discogs proposal's release or master (0.7.79).

    ``release`` is the proposal's provider release ID: ``discogs-release-<id>`` (its image id is
    ``id * 100``, as the linked releases' primary image) or ``discogs-master-<id>`` (``id * 100 +
    99``, as the master search's). Cached for a year with the release data; an unknown ID or a
    failed lookup offers nothing.
    """

    kind, _, number = release.removeprefix("discogs-").partition("-")
    if not number.isdecimal() or kind not in {"release", "master"}:
        return ()
    identity = int(number)
    try:
        facts = (
            gateway.release(identity, is_cancelled=is_cancelled)
            if kind == "release"
            else gateway.master(identity, is_cancelled=is_cancelled)
        )
    except DISCOGS_RELEASE_LOOKUP_ERRORS:
        return ()
    if facts is None or facts.image_url is None or facts.thumbnail_url is None:
        return ()
    artist = ", ".join(facts.artists) or "Discogs"
    title = facts.title or "release"
    return (
        CoverArtImage(
            image_id=identity * 100 + (0 if kind == "release" else 99),
            image_url=facts.image_url,
            thumbnail_urls=(("150", facts.thumbnail_url),),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=f"{artist} · {title}"[:600],
            provider_key="discogs",
            provider_name="Discogs",
            provider_url=facts.source_url,
        ),
    )


def _parse_master(
    master_id: int, payload: Mapping[str, object], timestamp: datetime
) -> DiscogsMasterFacts:
    if payload.get("id") != master_id:
        raise ProviderResponseError("Discogs master response identity is invalid.")
    image_url, thumbnail_url = _primary_image(payload.get("images"))
    return DiscogsMasterFacts(
        master_id=master_id,
        title=_optional_text(payload.get("title"), 300),
        artists=_artist_names(payload.get("artists")),
        year=_year(payload.get("year")),
        main_release_id=_optional_id(payload.get("main_release")),
        tracklist=_tracklist(payload.get("tracklist")),
        image_url=image_url,
        thumbnail_url=thumbnail_url,
        retrieved_at=timestamp,
        from_cache=False,
    )


def _parse_release(
    release_id: int, payload: Mapping[str, object], timestamp: datetime
) -> DiscogsReleaseFacts:
    if _optional_id(payload.get("id")) != release_id:
        raise ProviderResponseError("Discogs release response identity is invalid.")
    title = _optional_text(payload.get("title"), 300)
    if title is None:
        raise ProviderResponseError("Discogs release title is invalid.")
    image_url, thumbnail_url = _primary_image(payload.get("images"))
    raw_artists = payload.get("artists")
    artists = _artist_names(raw_artists)
    raw_tracks = payload.get("tracklist")
    return DiscogsReleaseFacts(
        release_id=release_id,
        master_id=_optional_id(payload.get("master_id")),
        title=title,
        artists=artists,
        year=_year(payload.get("year")),
        released=release_date_text(payload.get("released")),
        country=_optional_text(payload.get("country"), 60),
        formats=_formats(payload.get("formats")),
        labels=_labels(payload.get("labels")),
        tracklist=_tracklist(raw_tracks),
        image_url=image_url,
        thumbnail_url=thumbnail_url,
        retrieved_at=timestamp,
        from_cache=False,
        source_edition_tracklist_verified=(
            isinstance(raw_artists, list)
            and len(raw_artists) == 1
            and _source_edition_tracklist(raw_tracks, artists)
        ),
        styles=_styles(payload.get("styles")),
    )


def _styles(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > _MAX_STYLES:
        return ()
    names: dict[str, str] = {}
    for item in value:
        if not isinstance(item, str) or len(item) > _MAX_STYLE_LENGTH or not item.isprintable():
            continue
        name = compact_genre(item)
        if name is not None:
            names.setdefault(name.casefold(), name)
    return tuple(names.values())


def _source_edition_tracklist(value: object, artists: tuple[str, ...]) -> bool:
    """Require a complete, flat tracklist attributable to the release's one credited artist."""
    if len(artists) != 1 or not isinstance(value, list) or not 1 <= len(value) <= _MAX_TRACKS:
        return False
    positions: set[str] = set()
    for item in value:
        if not isinstance(item, Mapping):
            return False
        kind = item.get("type_") or "track"
        if kind == "heading":
            continue
        position = item.get("position")
        duration = item.get("duration")
        title = item.get("title")
        track_artists = item.get("artists")
        if (
            kind != "track"
            or not isinstance(position, str)
            or not _SOURCE_EDITION_POSITION.fullmatch(position)
            or position.casefold() in positions
            or not isinstance(title, str)
            or not title.strip()
            or len(title) > 300
            or "\x00" in title
            or (
                track_artists is not None
                and (
                    not isinstance(track_artists, list)
                    or (
                        track_artists
                        and (len(track_artists) != 1 or _artist_names(track_artists) != artists)
                    )
                )
            )
            or (
                duration not in (None, "")
                and (
                    not isinstance(duration, str)
                    or not _SOURCE_EDITION_DURATION.fullmatch(duration)
                )
            )
        ):
            return False
        positions.add(position.casefold())
    return bool(positions)


def release_date_text(value: object) -> str | None:
    """A Discogs "released" value as a tag date: "1954-10-00" -> "1954-10", "1954" -> "1954"."""

    if not isinstance(value, str):
        return None
    found = re.fullmatch(r"\s*(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?\s*", value)
    if found is None or not 1000 <= int(found.group(1)) <= 9999:
        return None
    year, month, day = found.groups()
    if month is None or month == "00" or not 1 <= int(month) <= 12:
        return year
    if day is None or day == "00" or not 1 <= int(day) <= 31:
        return f"{year}-{month}"
    return f"{year}-{month}-{day}"


def _tracklist(value: object) -> tuple[DiscogsTrack, ...]:
    """Tracks and the sub-tracks of index tracks; headings left out (as 0.7.11's)."""

    if not isinstance(value, list):
        return ()
    tracks: list[DiscogsTrack] = []
    for item in value:
        if len(tracks) >= _MAX_TRACKS:
            break
        if not isinstance(item, Mapping):
            continue
        kind = item.get("type_") or "track"
        if kind == "index" and isinstance(item.get("sub_tracks"), list):
            tracks.extend(_tracklist(item["sub_tracks"])[: _MAX_TRACKS - len(tracks)])
            continue
        title = _optional_text(item.get("title"), 300)
        if kind != "track" or title is None:
            continue
        position = _optional_text(item.get("position"), 16) or ""
        tracks.append(DiscogsTrack(position, title, duration_ms(item.get("duration"))))
    return tuple(tracks)


def duration_ms(value: object) -> int | None:
    """A Discogs "m:ss" / "h:mm:ss" duration in milliseconds."""

    if not isinstance(value, str) or not re.fullmatch(r"\d{1,3}(:\d{2}){1,2}", value.strip()):
        return None
    seconds = 0
    for part in value.strip().split(":"):
        seconds = seconds * 60 + int(part)
    return seconds * 1000 if seconds > 0 else None


def _formats(value: object) -> tuple[DiscogsFormat, ...]:
    if not isinstance(value, list):
        return ()
    formats: list[DiscogsFormat] = []
    for item in value[:_MAX_FORMATS]:
        if not isinstance(item, Mapping):
            continue
        name = _optional_text(item.get("name"), 60)
        if name is None:
            continue
        raw = item.get("descriptions")
        descriptions = tuple(
            text
            for entry in (raw if isinstance(raw, list) else [])[:_MAX_FORMATS]
            if (text := _optional_text(entry, 60)) is not None
        )
        formats.append(DiscogsFormat(name, descriptions, _optional_text(item.get("text"), 120)))
    return tuple(formats)


def _labels(value: object) -> tuple[DiscogsLabel, ...]:
    if not isinstance(value, list):
        return ()
    labels: list[DiscogsLabel] = []
    for item in value[:_MAX_LABELS]:
        if not isinstance(item, Mapping):
            continue
        name = _optional_text(item.get("name"), 120)
        if name is None:
            continue
        catalog = _optional_text(item.get("catno"), 60)
        labels.append(
            DiscogsLabel(
                _DISCOGS_NAME_NUMBER.sub("", name).strip(),
                None if catalog is None or catalog.casefold() == "none" else catalog,
            )
        )
    return tuple(labels)


def _artist_names(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    names: list[str] = []
    for item in value[:_MAX_ARTISTS]:
        if not isinstance(item, Mapping):
            continue
        name = _optional_text(item.get("anv"), 300) or _optional_text(item.get("name"), 300)
        if name is not None:
            names.append(_DISCOGS_NAME_NUMBER.sub("", name.rstrip("*")).strip())
    return tuple(name for name in names if name)


def _primary_image(value: object) -> tuple[str | None, str | None]:
    """The primary image's URL and 150 px thumbnail, when Discogs' artwork policy permits them."""

    if not isinstance(value, list):
        return None, None
    ordered = sorted(
        (item for item in value if isinstance(item, Mapping)),
        key=lambda item: 0 if item.get("type") == "primary" else 1,
    )
    for item in ordered:
        uri = item.get("uri")
        thumb = item.get("uri150") or uri
        if (
            isinstance(uri, str)
            and isinstance(thumb, str)
            and provider_artwork_url_permitted("discogs", uri)
            and provider_artwork_url_permitted("discogs", thumb)
        ):
            return uri, thumb
    return None, None


def _master_to_cache(facts: DiscogsMasterFacts) -> dict[str, object]:
    return {
        "title": facts.title,
        "artists": list(facts.artists),
        "year": facts.year,
        "main_release": facts.main_release_id,
        "tracklist": [[t.position, t.title, t.duration_ms] for t in facts.tracklist],
        "image": facts.image_url,
        "thumbnail": facts.thumbnail_url,
    }


def _master_from_cache(
    master_id: int, payload: Mapping[str, object], retrieved_at: datetime
) -> DiscogsMasterFacts:
    image, thumbnail = _cached_image(payload)
    return DiscogsMasterFacts(
        master_id=master_id,
        title=_optional_text(payload.get("title"), 300),
        artists=_cached_strings(payload.get("artists")),
        year=_year(payload.get("year")),
        main_release_id=_optional_id(payload.get("main_release")),
        tracklist=_cached_tracks(payload.get("tracklist")),
        image_url=image,
        thumbnail_url=thumbnail,
        retrieved_at=_as_utc(retrieved_at),
        from_cache=True,
    )


def _master_from_legacy_tracklist(
    master_id: int, payload: Mapping[str, object], retrieved_at: datetime
) -> DiscogsMasterFacts | None:
    tracks = _cached_tracks(payload.get("tracks"))
    if not tracks:
        return None
    return DiscogsMasterFacts(
        master_id=master_id,
        title=None,
        artists=(),
        year=None,
        main_release_id=None,
        tracklist=tracks,
        image_url=None,
        thumbnail_url=None,
        retrieved_at=_as_utc(retrieved_at),
        from_cache=True,
        complete=False,
    )


def _release_to_cache(facts: DiscogsReleaseFacts) -> dict[str, object]:
    return {
        "master_id": facts.master_id,
        "title": facts.title,
        "artists": list(facts.artists),
        "year": facts.year,
        "released": facts.released,
        "country": facts.country,
        "formats": [[f.name, list(f.descriptions), f.text] for f in facts.formats],
        "labels": [[label.name, label.catalog_number] for label in facts.labels],
        "tracklist": [[t.position, t.title, t.duration_ms] for t in facts.tracklist],
        "source_edition_tracklist": facts.source_edition_tracklist_verified,
        "image": facts.image_url,
        "thumbnail": facts.thumbnail_url,
    }


def _release_from_cache(
    release_id: int, payload: Mapping[str, object], retrieved_at: datetime
) -> DiscogsReleaseFacts:
    title = _optional_text(payload.get("title"), 300)
    if title is None:
        raise ProviderResponseError("Cached Discogs release data are invalid.")
    image, thumbnail = _cached_image(payload)
    raw_formats = payload.get("formats")
    formats = tuple(
        DiscogsFormat(
            str(item[0])[:60],
            tuple(str(value)[:60] for value in item[1] if isinstance(value, str))
            if isinstance(item[1], list)
            else (),
            item[2] if isinstance(item[2], str) else None,
        )
        for item in (raw_formats if isinstance(raw_formats, list) else [])[:_MAX_FORMATS]
        if isinstance(item, list) and len(item) == 3 and isinstance(item[0], str)
    )
    raw_labels = payload.get("labels")
    labels = tuple(
        DiscogsLabel(str(item[0])[:120], item[1] if isinstance(item[1], str) else None)
        for item in (raw_labels if isinstance(raw_labels, list) else [])[:_MAX_LABELS]
        if isinstance(item, list) and len(item) == 2 and isinstance(item[0], str)
    )
    return DiscogsReleaseFacts(
        release_id=release_id,
        master_id=_optional_id(payload.get("master_id")),
        title=title,
        artists=_cached_strings(payload.get("artists")),
        year=_year(payload.get("year")),
        released=release_date_text(payload.get("released")),
        country=_optional_text(payload.get("country"), 60),
        formats=formats,
        labels=labels,
        tracklist=_cached_tracks(payload.get("tracklist")),
        image_url=image,
        thumbnail_url=thumbnail,
        retrieved_at=_as_utc(retrieved_at),
        from_cache=True,
        source_edition_tracklist_verified=payload.get("source_edition_tracklist") is True,
    )


def _cached_tracks(value: object) -> tuple[DiscogsTrack, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(
        DiscogsTrack(
            str(item[0])[:16],
            str(item[1])[:300],
            item[2] if isinstance(item[2], int) and item[2] > 0 else None,
        )
        for item in value[:_MAX_TRACKS]
        if isinstance(item, list) and len(item) == 3 and isinstance(item[1], str) and item[1]
    )


def _cached_strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item[:300] for item in value[:_MAX_ARTISTS] if isinstance(item, str) and item)


def _cached_image(payload: Mapping[str, object]) -> tuple[str | None, str | None]:
    image = payload.get("image")
    thumbnail = payload.get("thumbnail")
    if (
        isinstance(image, str)
        and isinstance(thumbnail, str)
        and provider_artwork_url_permitted("discogs", image)
        and provider_artwork_url_permitted("discogs", thumbnail)
    ):
        return image, thumbnail
    return None, None


def _optional_text(value: object, limit: int) -> str | None:
    if not isinstance(value, str) or "\x00" in value:
        return None
    text = " ".join(value.split())
    return text[:limit] if text else None


def _optional_id(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 10**12:
        return None
    return value


def _positive_id(value: int, label: str) -> int:
    identity = _optional_id(value)
    if identity is None:
        raise ValueError(f"{label} ID is invalid.")
    return identity


def _year(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1000 <= value <= 9999 else None
    if isinstance(value, str) and value.strip().isdecimal():
        number = int(value.strip())
        return number if 1000 <= number <= 9999 else None
    return None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
