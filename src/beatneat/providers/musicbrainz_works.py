"""MusicBrainz work and performer relationships of one recording (0.7.79, roadmap 24).

A recording's ``performance`` relationship names its work; the work's own relationships name its
composer, lyricist and writer, and the recording's artist relationships its performers (vocal,
instrument, performer, conductor, performing orchestra, chorus master). The credit model reads
them to tell the song's composer from its performer. One lookup per recording
(``inc=work-rels+work-level-rels+artist-rels``), cached like MusicBrainz's other fixed-ID lookups.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from uuid import UUID

from beatneat import __version__
from beatneat.domain.classical_tags import ClassicalTags
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderResponseError

_MUSICBRAINZ_BASE = "https://musicbrainz.org/ws/2"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_CACHE_PREFIX = "recording-work-credits:v1:"
_COMPOSER_TYPES = frozenset({"composer", "lyricist", "writer", "librettist"})
_PERFORMER_TYPES = frozenset(
    {
        "vocal",
        "instrument",
        "performer",
        "conductor",
        "performing orchestra",
        "chorus master",
    }
)
_MAX_RELATIONS = 128
_PARTS_RELATIONSHIP = "ca8d3642-ce5f-49f8-91f2-125d72524e6a"
_INCOMPLETE_PERFORMANCES = frozenset({"medley", "partial"})


@dataclass(frozen=True, slots=True)
class ClassicalMovement:
    """An explicit work-to-movement hierarchy in a recording's MusicBrainz response."""

    tags: ClassicalTags
    work_id: str
    movement_id: str

    def document(self) -> dict[str, object]:
        return {
            "tags": self.tags.document(),
            "work_id": self.work_id,
            "movement_id": self.movement_id,
        }


@dataclass(frozen=True, slots=True)
class RecordingWorkCredits:
    """The composers (composer, lyricist, writer, librettist) of the recording's works, and its
    performers."""

    recording_id: str
    works: tuple[str, ...]
    composers: tuple[str, ...]
    performers: tuple[str, ...]
    retrieved_at: datetime
    from_cache: bool
    classical_movement: ClassicalMovement | None = None


class MusicBrainzWorkCreditsGateway:
    """Read one recording's work and performer relationships, cached (0.7.79)."""

    provider_name = "MusicBrainz work relationships"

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
            raise ValueError("MusicBrainz work relationships are cached for at least one day.")
        base = _MUSICBRAINZ_BASE if base_url is None else base_url.rstrip("/")
        if base == _MUSICBRAINZ_BASE and http_client.requests_per_second > 1.0:
            raise ValueError("MusicBrainz allows at most one request per second.")
        if not base.endswith("/ws/2"):
            raise ValueError("A MusicBrainz web service base ends with /ws/2.")
        self._recording_url = f"{base}/recording"
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def work_credits(
        self,
        recording_id: str,
        *,
        fetch: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> RecordingWorkCredits | None:
        """The recording's work credits; None when not cached and ``fetch`` is False."""

        identity = _canonical_mbid(recording_id)
        timestamp = _as_utc(self._now())
        cached = _cached_work_credits(self._cache, identity, timestamp)
        if cached is not None:
            return cached
        if not fetch:
            return None
        query = urlencode({"inc": "work-rels+work-level-rels+artist-rels", "fmt": "json"})
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._recording_url}/{identity}?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        credits = parse_work_credits(identity, payload, timestamp)
        self._cache.upsert(
            provider="musicbrainz",
            key=_CACHE_PREFIX + identity,
            payload={
                "works": list(credits.works),
                "composers": list(credits.composers),
                "performers": list(credits.performers),
                "classical_movement": (
                    credits.classical_movement.document()
                    if credits.classical_movement is not None
                    else None
                ),
            },
            retrieved_at=timestamp,
            expires_at=timestamp + timedelta(days=self._cache_days),
        )
        return credits


def cached_classical_movement(
    cache: ProviderCache, recording_id: str, *, now: datetime
) -> ClassicalMovement | None:
    """Read existing work evidence for a recording without requesting fresh provider data."""

    try:
        identity = _canonical_mbid(recording_id)
    except ValueError:
        return None
    cached = _cached_work_credits(cache, identity, now)
    return None if cached is None else cached.classical_movement


def _cached_work_credits(
    cache: ProviderCache, identity: str, timestamp: datetime
) -> RecordingWorkCredits | None:
    cached = cache.get(provider="musicbrainz", key=_CACHE_PREFIX + identity, now=timestamp)
    return None if cached is None else _from_cache(identity, cached.payload, cached.retrieved_at)


def parse_work_credits(
    recording_id: str, payload: Mapping[str, object], timestamp: datetime
) -> RecordingWorkCredits:
    """The composers and performers a recording lookup's relationships name."""

    if payload.get("id") != recording_id:
        raise ProviderResponseError("MusicBrainz work-relationship response identity is invalid.")
    relations = payload.get("relations")
    if not isinstance(relations, list) or len(relations) > _MAX_RELATIONS:
        relations = []
    works: list[str] = []
    composers: list[str] = []
    performers: list[str] = []
    for relation in relations:
        if not isinstance(relation, Mapping):
            continue
        kind = str(relation.get("type") or "").casefold()
        if relation.get("target-type") == "work" and kind == "performance":
            work = relation.get("work")
            if not isinstance(work, Mapping):
                continue
            title = work.get("title")
            if isinstance(title, str) and title.strip():
                works.append(" ".join(title.split())[:300])
            inner = work.get("relations")
            for item in inner if isinstance(inner, list) else []:
                if (
                    isinstance(item, Mapping)
                    and item.get("target-type") == "artist"
                    and str(item.get("type") or "").casefold() in _COMPOSER_TYPES
                ):
                    name = _artist_name(item.get("artist"))
                    if name and name not in composers:
                        composers.append(name)
        elif relation.get("target-type") == "artist" and kind in _PERFORMER_TYPES:
            name = _artist_name(relation.get("artist"))
            if name and name not in performers:
                performers.append(name)
    return RecordingWorkCredits(
        recording_id=recording_id,
        works=tuple(works[:16]),
        composers=tuple(composers[:32]),
        performers=tuple(performers[:32]),
        retrieved_at=timestamp,
        from_cache=False,
        classical_movement=_classical_movement(relations),
    )


def _classical_movement(relations: list[object]) -> ClassicalMovement | None:
    performances = [
        relation
        for relation in relations
        if isinstance(relation, Mapping)
        and relation.get("target-type") == "work"
        and relation.get("type") == "performance"
    ]
    if len(performances) != 1:
        return None
    performance = performances[0]
    attributes = performance.get("attributes", [])
    if not isinstance(attributes, list) or any(
        not isinstance(attribute, str) or attribute in _INCOMPLETE_PERFORMANCES
        for attribute in attributes
    ):
        return None
    movement = performance.get("work")
    if not isinstance(movement, Mapping):
        return None
    inner = movement.get("relations")
    if not isinstance(inner, list) or len(inner) > _MAX_RELATIONS:
        return None
    parents = [
        relation
        for relation in inner
        if isinstance(relation, Mapping)
        and relation.get("target-type") == "work"
        and relation.get("type") == "parts"
        and relation.get("direction") == "backward"
    ]
    if len(parents) != 1:
        return None
    parent = parents[0]
    parent_attributes = parent.get("attributes")
    if (
        parent.get("type-id") != _PARTS_RELATIONSHIP
        or not isinstance(parent_attributes, list)
        or "movement" not in parent_attributes
        or "part of collection" in parent_attributes
    ):
        return None
    work = parent.get("work")
    if not isinstance(work, Mapping):
        return None
    work_title = _work_title(work.get("title"))
    movement_title = _work_title(movement.get("title"))
    if not work_title or not movement_title or work_title == movement_title:
        return None
    # Strip only an exact repeated parent title from the child work's title.
    prefix = work_title + ":"
    movement_name = movement_title.removeprefix(prefix).strip()
    return _valid_classical_movement(
        work.get("id"),
        movement.get("id"),
        {
            "work": work_title,
            "movement_name": movement_name,
            "movement_number": parent.get("ordering-key"),
        },
    )


def _work_title(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 1000:
        return None
    return " ".join(value.split()) or None


def _valid_classical_movement(
    work: object, movement: object, document: object
) -> ClassicalMovement | None:
    if not isinstance(work, str) or not isinstance(movement, str) or work == movement:
        return None
    try:
        # Only canonical, non-nil MusicBrainz work identifiers count as hierarchy evidence.
        work_id, movement_id = UUID(work), UUID(movement)
        if (
            not work_id.int
            or not movement_id.int
            or work != str(work_id)
            or movement != str(movement_id)
        ):
            return None
        tags = ClassicalTags.from_document(document)
    except ValueError:
        return None
    return ClassicalMovement(tags, work, movement)


def _from_cache(
    recording_id: str, payload: Mapping[str, object], retrieved_at: datetime
) -> RecordingWorkCredits:
    def strings(value: object) -> tuple[str, ...]:
        return tuple(
            item[:300]
            for item in (value if isinstance(value, list) else [])[:32]
            if isinstance(item, str) and item.strip()
        )

    movement = payload.get("classical_movement")
    return RecordingWorkCredits(
        recording_id=recording_id,
        works=strings(payload.get("works")),
        composers=strings(payload.get("composers")),
        performers=strings(payload.get("performers")),
        retrieved_at=_as_utc(retrieved_at),
        from_cache=True,
        classical_movement=(
            _valid_classical_movement(
                movement.get("work_id"), movement.get("movement_id"), movement.get("tags")
            )
            if isinstance(movement, Mapping)
            else None
        ),
    )


def _artist_name(value: object) -> str | None:
    if not isinstance(value, Mapping):
        return None
    name = value.get("name")
    return " ".join(name.split())[:300] if isinstance(name, str) and name.strip() else None


def _canonical_mbid(value: str) -> str:
    try:
        parsed = UUID(value)
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("MusicBrainz work relationships need a recording MBID.") from exc
    return str(parsed)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
