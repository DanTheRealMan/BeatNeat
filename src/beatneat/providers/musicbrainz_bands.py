"""The bands one MusicBrainz artist is a member of (0.7.84, ruling s).

Rule (s): when a song's original release is credited to a band while
the file names its singer (Them's 1964 single "Baby, Please Don't Go", tagged Van Morrison; Stone
Sour's album, tagged Corey Taylor), the band is credited and its release is the album. MusicBrainz
records membership as the artist's "member of band" relationship; one artist lookup
(``inc=artist-rels``) names every band, cached like MusicBrainz's other fixed-ID lookups.

0.7.91 (rule bg): the same lookup gives the artist's country (its
ISO code, or its area's), which decides between the act's albums of two countries of one year
(Herman's Hermits: the UK "Herman's Hermits", not the US "Introducing Herman's Hermits"). An entry
cached before 0.7.91 has no country; ``country`` reads the artist again once to learn it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from uuid import UUID

from beatneat import __version__
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderResponseError

_MUSICBRAINZ_BASE = "https://musicbrainz.org/ws/2"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_CACHE_PREFIX = "artist-bands:v1:"
_MAX_RELATIONS = 256
_MAX_BANDS = 32


@dataclass(frozen=True, slots=True)
class BandMembership:
    """One band the artist is (or was) a member of."""

    band_id: str
    name: str


@dataclass(frozen=True, slots=True)
class ArtistBands:
    """The bands of one MusicBrainz artist."""

    artist_id: str
    bands: tuple[BandMembership, ...]
    retrieved_at: datetime
    from_cache: bool
    # 0.7.91 (ruling bg): the artist's ISO country code ("GB", "US"), None when MusicBrainz names
    # none; ``country_known`` is False for an entry cached before 0.7.91 (never asked).
    country: str | None = None
    country_known: bool = True

    def names(self) -> tuple[str, ...]:
        return tuple(band.name for band in self.bands)


class MusicBrainzBandMembershipGateway:
    """Read the bands one artist is a member of, cached (0.7.84)."""

    provider_name = "MusicBrainz band membership"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int = 180,
        base_url: str | None = None,
    ) -> None:
        """``base_url`` (0.7.78's mirror): a self-hosted MusicBrainz mirror's web service
        (``.../ws/2``); only then may the client's rate exceed one request per second. The cache
        keys are the same either way."""

        if cache_days < 1:
            raise ValueError("MusicBrainz band memberships are cached for at least one day.")
        base = _MUSICBRAINZ_BASE if base_url is None else base_url.rstrip("/")
        if base == _MUSICBRAINZ_BASE and http_client.requests_per_second > 1.0:
            raise ValueError("MusicBrainz allows at most one request per second.")
        if not base.endswith("/ws/2"):
            raise ValueError("A MusicBrainz web service base ends with /ws/2.")
        self._artist_url = f"{base}/artist"
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def bands(
        self,
        artist_id: str,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ArtistBands | None:
        """The artist's bands; None when not cached and ``fetch`` is False."""

        identity = _canonical_mbid(artist_id)
        timestamp = _as_utc(self._now())
        cached = self._cache.get(
            provider="musicbrainz", key=_CACHE_PREFIX + identity, now=timestamp
        )
        if cached is not None:
            return _from_cache(identity, cached.payload, cached.retrieved_at)
        if not fetch:
            return None
        return self._fetch(identity, timestamp, is_cancelled)

    def country(
        self,
        artist_id: str,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> str | None:
        """The artist's ISO country code (0.7.91, ruling bg), from the cached lookup; an entry
        cached before 0.7.91 is read again once (``fetch``)."""

        identity = _canonical_mbid(artist_id)
        timestamp = _as_utc(self._now())
        cached = self._cache.get(
            provider="musicbrainz", key=_CACHE_PREFIX + identity, now=timestamp
        )
        if cached is not None:
            found = _from_cache(identity, cached.payload, cached.retrieved_at)
            if found.country_known or not fetch:
                return found.country
        elif not fetch:
            return None
        return self._fetch(identity, timestamp, is_cancelled).country

    def _fetch(
        self,
        identity: str,
        timestamp: datetime,
        is_cancelled: Callable[[], bool] | None,
    ) -> ArtistBands:
        query = urlencode({"inc": "artist-rels", "fmt": "json"})
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._artist_url}/{identity}?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        bands = parse_band_memberships(identity, payload, timestamp)
        self._cache.upsert(
            provider="musicbrainz",
            key=_CACHE_PREFIX + identity,
            payload={
                "bands": [[band.band_id, band.name] for band in bands.bands],
                "country": bands.country,
            },
            retrieved_at=timestamp,
            expires_at=timestamp + timedelta(days=self._cache_days),
        )
        return bands


def parse_band_memberships(
    artist_id: str, payload: Mapping[str, object], timestamp: datetime
) -> ArtistBands:
    """The bands an artist lookup's "member of band" relationships name (the artist is the
    member: the relationship points forward, to the group)."""

    if payload.get("id") != artist_id:
        raise ProviderResponseError("MusicBrainz artist response identity is invalid.")
    relations = payload.get("relations")
    if not isinstance(relations, list) or len(relations) > _MAX_RELATIONS:
        relations = []
    bands: list[BandMembership] = []
    for relation in relations:
        if (
            not isinstance(relation, Mapping)
            or relation.get("target-type") != "artist"
            or str(relation.get("type") or "").casefold() != "member of band"
            or str(relation.get("direction") or "forward").casefold() != "forward"
        ):
            continue
        band = relation.get("artist")
        if not isinstance(band, Mapping):
            continue
        band_id = band.get("id")
        name = band.get("name")
        if not isinstance(band_id, str) or not isinstance(name, str) or not name.strip():
            continue
        try:
            canonical = _canonical_mbid(band_id)
        except ValueError:
            continue
        if any(existing.band_id == canonical for existing in bands):
            continue
        bands.append(BandMembership(canonical, " ".join(name.split())[:300]))
    return ArtistBands(
        artist_id=artist_id,
        bands=tuple(bands[:_MAX_BANDS]),
        retrieved_at=timestamp,
        from_cache=False,
        country=_artist_country(payload),
    )


def _artist_country(payload: Mapping[str, object]) -> str | None:
    """The artist's ISO 3166-1 country code: its own, else its area's (0.7.91)."""

    country = payload.get("country")
    if isinstance(country, str) and len(country.strip()) == 2:
        return country.strip().upper()
    area = payload.get("area")
    if isinstance(area, Mapping):
        codes = area.get("iso-3166-1-codes")
        if isinstance(codes, list) and codes and isinstance(codes[0], str):
            code = codes[0].strip()
            if len(code) == 2:
                return code.upper()
    return None


def _from_cache(
    artist_id: str, payload: Mapping[str, object], retrieved_at: datetime
) -> ArtistBands:
    found: list[BandMembership] = []
    raw = payload.get("bands")
    for item in (raw if isinstance(raw, list) else [])[:_MAX_BANDS]:
        if (
            isinstance(item, list)
            and len(item) == 2
            and isinstance(item[0], str)
            and isinstance(item[1], str)
            and item[1].strip()
        ):
            found.append(BandMembership(item[0], item[1][:300]))
    country = payload.get("country")
    return ArtistBands(
        artist_id=artist_id,
        bands=tuple(found),
        retrieved_at=_as_utc(retrieved_at),
        from_cache=True,
        country=country.upper() if isinstance(country, str) and len(country) == 2 else None,
        country_known="country" in payload,
    )


def _canonical_mbid(value: str) -> str:
    return str(UUID(value.strip()))


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


__all__ = [
    "ArtistBands",
    "BandMembership",
    "MusicBrainzBandMembershipGateway",
    "parse_band_memberships",
]
