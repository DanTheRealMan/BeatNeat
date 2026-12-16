"""Each track's artist credit on one MusicBrainz release (0.7.90 part A, ruling ah).

Rule (ah): a soundtrack MusicBrainz credits only to Various Artists is
its lead act's album for that act's songs (Buster, 1988: Phil Collins; La Bamba, 1987: Los Lobos;
Two of a Kind, 1983: Olivia Newton-John), as ruling (i) already made a soundtrack credited to the
act and to Various Artists. Who leads it shows only in the tracks' own credits, which the
release-group browses research reads do not include; one release lookup
(``inc=recordings+artist-credits``) names them, cached like MusicBrainz's other fixed-ID lookups.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from uuid import UUID

from beatneat import __version__
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderResponseError

_MUSICBRAINZ_BASE = "https://musicbrainz.org/ws/2"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_CACHE_PREFIX = "release-track-credits:v1:"
_MAX_TRACKS = 200
_MAX_NAMES = 12
# The lead act of a soundtrack: credited on at least this many tracks ...
LEAD_ACT_MINIMUM_TRACKS = 2
# ... on at least this share of them, and on more tracks than any other act.
LEAD_ACT_MINIMUM_SHARE = 0.25
_GENERIC = frozenset({"various artists", "various", "[unknown]", "unknown artist"})


@dataclass(frozen=True, slots=True)
class TrackCredit:
    """One track of the release: its title and the names its artist credit gives."""

    title: str
    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReleaseTrackCredits:
    """The tracks' credits of one MusicBrainz release."""

    release_id: str
    tracks: tuple[TrackCredit, ...]
    retrieved_at: datetime
    from_cache: bool

    def lead_act(self) -> str | None:
        """The act credited on the most tracks: at least ``LEAD_ACT_MINIMUM_TRACKS`` of them,
        at least ``LEAD_ACT_MINIMUM_SHARE`` of the release, and more than any other act; None
        otherwise (Various Artists and unknown credits never lead)."""

        return lead_act(self.tracks)


def lead_act(tracks: Sequence[TrackCredit]) -> str | None:
    """See ``ReleaseTrackCredits.lead_act``."""

    if not tracks:
        return None
    counts: Counter[str] = Counter()
    spelling: dict[str, str] = {}
    for track in tracks:
        seen: set[str] = set()
        for name in track.names:
            key = " ".join(name.casefold().split())
            if not key or key in _GENERIC or key in seen:
                continue
            seen.add(key)
            counts[key] += 1
            spelling.setdefault(key, " ".join(name.split()))
    ranked = counts.most_common(2)
    if not ranked:
        return None
    key, count = ranked[0]
    if count < LEAD_ACT_MINIMUM_TRACKS or count < LEAD_ACT_MINIMUM_SHARE * len(tracks):
        return None
    if len(ranked) > 1 and ranked[1][1] == count:
        return None
    return spelling[key]


class MusicBrainzReleaseCreditsGateway:
    """Read the tracks' artist credits of one release, cached (0.7.90, ruling ah)."""

    provider_name = "MusicBrainz release track credits"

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
            raise ValueError("MusicBrainz track credits are cached for at least one day.")
        base = _MUSICBRAINZ_BASE if base_url is None else base_url.rstrip("/")
        if base == _MUSICBRAINZ_BASE and http_client.requests_per_second > 1.0:
            raise ValueError("MusicBrainz allows at most one request per second.")
        if not base.endswith("/ws/2"):
            raise ValueError("A MusicBrainz web service base ends with /ws/2.")
        self._release_url = f"{base}/release"
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def track_credits(
        self,
        release_id: str,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ReleaseTrackCredits | None:
        """The release's tracks and their credits; None when not cached and ``fetch`` is False."""

        identity = _canonical_mbid(release_id)
        timestamp = _as_utc(self._now())
        cached = self._cache.get(
            provider="musicbrainz", key=_CACHE_PREFIX + identity, now=timestamp
        )
        if cached is not None:
            return _from_cache(identity, cached.payload, cached.retrieved_at)
        if not fetch:
            return None
        query = urlencode({"inc": "recordings+artist-credits", "fmt": "json"})
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._release_url}/{identity}?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        credits = parse_track_credits(identity, payload, timestamp)
        self._cache.upsert(
            provider="musicbrainz",
            key=_CACHE_PREFIX + identity,
            payload={"tracks": [[track.title, list(track.names)] for track in credits.tracks]},
            retrieved_at=timestamp,
            expires_at=timestamp + timedelta(days=self._cache_days),
        )
        return credits


def _credit_names(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    names: list[str] = []
    for part in raw[:_MAX_NAMES]:
        if not isinstance(part, Mapping):
            continue
        name = part.get("name")
        if not isinstance(name, str) or not name.strip():
            artist = part.get("artist")
            name = artist.get("name") if isinstance(artist, Mapping) else None
        if isinstance(name, str) and name.strip():
            names.append(" ".join(name.split())[:300])
    return tuple(names)


def parse_track_credits(
    release_id: str, payload: Mapping[str, object], timestamp: datetime
) -> ReleaseTrackCredits:
    """The tracks of a release lookup with their artist credits (a track's own credit, else its
    recording's)."""

    if payload.get("id") != release_id:
        raise ProviderResponseError("MusicBrainz release response identity is invalid.")
    tracks: list[TrackCredit] = []
    media = payload.get("media")
    for medium in media if isinstance(media, list) else []:
        if not isinstance(medium, Mapping):
            continue
        raw_tracks = medium.get("tracks")
        for track in raw_tracks if isinstance(raw_tracks, list) else []:
            if not isinstance(track, Mapping) or len(tracks) >= _MAX_TRACKS:
                continue
            recording = track.get("recording")
            names = _credit_names(track.get("artist-credit")) or (
                _credit_names(recording.get("artist-credit"))
                if isinstance(recording, Mapping)
                else ()
            )
            title = track.get("title")
            tracks.append(
                TrackCredit(
                    title=" ".join(title.split())[:300] if isinstance(title, str) else "",
                    names=names,
                )
            )
    return ReleaseTrackCredits(
        release_id=release_id, tracks=tuple(tracks), retrieved_at=timestamp, from_cache=False
    )


def _from_cache(
    release_id: str, payload: Mapping[str, object], retrieved_at: datetime
) -> ReleaseTrackCredits:
    found: list[TrackCredit] = []
    raw = payload.get("tracks")
    for item in (raw if isinstance(raw, list) else [])[:_MAX_TRACKS]:
        if (
            isinstance(item, list)
            and len(item) == 2
            and isinstance(item[0], str)
            and isinstance(item[1], list)
        ):
            found.append(
                TrackCredit(item[0], tuple(str(name) for name in item[1] if isinstance(name, str)))
            )
    return ReleaseTrackCredits(
        release_id=release_id,
        tracks=tuple(found),
        retrieved_at=_as_utc(retrieved_at),
        from_cache=True,
    )


def _canonical_mbid(value: str) -> str:
    return str(UUID(value.strip()))


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


__all__ = [
    "LEAD_ACT_MINIMUM_SHARE",
    "LEAD_ACT_MINIMUM_TRACKS",
    "MusicBrainzReleaseCreditsGateway",
    "ReleaseTrackCredits",
    "TrackCredit",
    "lead_act",
    "parse_track_credits",
]
