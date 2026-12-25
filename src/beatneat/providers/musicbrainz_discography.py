"""An artist's release groups from MusicBrainz, one browse page at a time (0.8.61).

The Missing albums report (``application/missing_albums.py``) reads the release groups an artist
is credited with: ``/ws/2/release-group?artist=<id>``, 100 per page, through the shared
MusicBrainz client (its limiter, breaker and coalescer, and the mirror when one is configured).
Each release group gives its id, title, primary type, secondary types and first release date.

Official releases only sends MusicBrainz's ``release-group-status=website-default``: the
release groups whose every release is a promotion, a bootleg or a pseudo-release are left out,
as the MusicBrainz website's discography leaves them out by default. ``all`` lists every one.

Each page is cached under the artist, the status and the page's offset, so Continue and a
second run with another filter read no page again until the cache expires. While the database
is read-only (another process holds the writer lease) the cache keeps the pages in this
process's memory instead (``application/missing_albums.BestEffortCache``). Nothing is downloaded
but the browse's JSON.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from urllib.parse import urlencode
from uuid import UUID

from beatneat import __version__
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderResponseError

_MUSICBRAINZ_BASE: Final = "https://musicbrainz.org/ws/2"
_USER_AGENT: Final = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_CACHE_PREFIX: Final = "artist-discography:v1:"
# MusicBrainz's largest browse page.
PAGE_SIZE: Final = 100
_MAX_TITLE: Final = 500
_MAX_TYPE: Final = 64


@dataclass(frozen=True, slots=True)
class DiscographyReleaseGroup:
    """One release group of an artist's discography (every text bounded)."""

    release_group_id: str
    title: str
    primary_type: str | None
    secondary_types: tuple[str, ...]
    first_release_date: str | None

    @property
    def year(self) -> int | None:
        date = self.first_release_date or ""
        return int(date[:4]) if len(date) >= 4 and date[:4].isdigit() else None

    def payload(self) -> dict[str, object]:
        return {
            "id": self.release_group_id,
            "title": self.title,
            "primary-type": self.primary_type,
            "secondary-types": list(self.secondary_types),
            "first-release-date": self.first_release_date,
        }


@dataclass(frozen=True, slots=True)
class DiscographyPage:
    """One browse page: its release groups and how many the artist has in all."""

    offset: int
    release_groups: tuple[DiscographyReleaseGroup, ...]
    total: int
    from_cache: bool = False


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text[:limit] or None


def parse_release_group(raw: object) -> DiscographyReleaseGroup | None:
    """A browsed release group, or ``None`` when it has no valid id or title."""

    if not isinstance(raw, Mapping):
        return None
    identifier = raw.get("id")
    title = _text(raw.get("title"), _MAX_TITLE)
    if not isinstance(identifier, str) or title is None:
        return None
    try:
        canonical = str(UUID(identifier))
    except ValueError:
        return None
    secondary = raw.get("secondary-types")
    secondary_types = (
        tuple(text for item in secondary if (text := _text(item, _MAX_TYPE)) is not None)
        if isinstance(secondary, list)
        else ()
    )
    date = _text(raw.get("first-release-date"), 10)
    return DiscographyReleaseGroup(
        release_group_id=canonical,
        title=title,
        primary_type=_text(raw.get("primary-type"), _MAX_TYPE),
        secondary_types=secondary_types,
        first_release_date=date if date and date[:4].isdigit() else None,
    )


def parse_page(payload: Mapping[str, object], offset: int) -> DiscographyPage:
    """A browse answer as a page; an answer without its list or count is invalid."""

    raw_groups = payload.get("release-groups")
    total = payload.get("release-group-count")
    if (
        not isinstance(raw_groups, list)
        or not isinstance(total, int)
        or isinstance(total, bool)
        or total < 0
        or len(raw_groups) > PAGE_SIZE
    ):
        raise ProviderResponseError("MusicBrainz artist release-group browse is invalid.")
    groups = tuple(group for raw in raw_groups if (group := parse_release_group(raw)) is not None)
    return DiscographyPage(offset=offset, release_groups=groups, total=total)


class MusicBrainzDiscographyGateway:
    """Browse an artist's release groups by MusicBrainz artist id, one cached page per call."""

    provider_name = "MusicBrainz artist release groups"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 30,
        base_url: str | None = None,
        browse_time_limit_seconds: float | None = None,
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("MusicBrainz cache duration must be at least one day.")
        base = _MUSICBRAINZ_BASE if base_url is None else base_url.rstrip("/")
        if base == _MUSICBRAINZ_BASE and http_client.requests_per_second > 1.0:
            raise ValueError("MusicBrainz allows at most one request per second.")
        if not base.endswith("/ws/2"):
            raise ValueError("A MusicBrainz web service base ends with /ws/2.")
        if browse_time_limit_seconds is not None and browse_time_limit_seconds <= 0:
            raise ValueError("A browse time limit must be positive.")
        self._base = base
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days
        self._browse_seconds = browse_time_limit_seconds

    def page(
        self,
        artist_id: str,
        *,
        official_only: bool,
        offset: int,
        is_cancelled: Callable[[], bool] | None = None,
        refresh: bool = False,
    ) -> DiscographyPage:
        """The release groups of ``artist_id`` from ``offset`` (a multiple of 100), cached.
        ``refresh`` (0.9.9) asks MusicBrainz again and keeps its answer instead."""

        identity = str(UUID(artist_id.strip()))
        if offset < 0 or offset % PAGE_SIZE:
            raise ValueError(f"A discography page starts at a multiple of {PAGE_SIZE}.")
        status = "website-default" if official_only else "all"
        key = f"{_CACHE_PREFIX}{identity}:{status}:{offset}"
        timestamp = _as_utc(self._now())
        cached = (
            None if refresh else self._cache.get(provider="musicbrainz", key=key, now=timestamp)
        )
        if cached is not None:
            try:
                page = parse_page(cached.payload, offset)
            except ProviderResponseError:
                page = None
            if page is not None:
                return DiscographyPage(offset, page.release_groups, page.total, from_cache=True)
        query = urlencode(
            {
                "artist": identity,
                "release-group-status": status,
                "limit": PAGE_SIZE,
                "offset": offset,
                "fmt": "json",
            }
        )
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._base}/release-group?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
                deadline_seconds=self._browse_seconds,
            )
        )
        page = parse_page(payload, offset)
        if not page.release_groups and offset < page.total:
            # An empty page before the end is MusicBrainz's slip, not the discography: it is
            # not kept, so the next run asks again.
            return page
        self._cache.upsert(
            provider="musicbrainz",
            key=key,
            payload={
                "release-groups": [group.payload() for group in page.release_groups],
                "release-group-count": page.total,
            },
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return page


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


__all__ = [
    "PAGE_SIZE",
    "DiscographyPage",
    "DiscographyReleaseGroup",
    "MusicBrainzDiscographyGateway",
    "parse_page",
    "parse_release_group",
]
