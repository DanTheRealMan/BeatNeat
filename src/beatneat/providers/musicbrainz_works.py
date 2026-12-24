"""MusicBrainz work and performer relationships of one recording (0.7.79, roadmap 24).

A recording's ``performance`` relationship names its work; the work's own relationships name its
composer, lyricist and writer, and the recording's artist relationships its performers (vocal,
instrument, performer, conductor, performing orchestra, chorus master). The credit model reads
them to tell the song's composer from its performer. One lookup per recording
(``inc=work-rels+work-level-rels+artist-rels``), cached like MusicBrainz's other fixed-ID lookups.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlencode
from uuid import UUID

from beatneat import __version__
from beatneat.domain.classical_tags import ClassicalTags
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderResponseError

if TYPE_CHECKING:
    from beatneat.db.repositories import ProviderCacheRecord

_MUSICBRAINZ_BASE = "https://musicbrainz.org/ws/2"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_CACHE_PREFIX = "recording-work-credits:v1:"
_COMPOSER_TYPES = frozenset({"composer", "lyricist", "writer", "librettist"})
# https://musicbrainz.org/relationships/artist-recording
_PERFORMANCE_TYPES = {
    "vocal": "0fdbe3c6-7700-4a31-ae54-b53f06ae1cfa",
    "instrument": "59054b12-01ac-43ee-a618-285fd397e461",
    "performer": "628a9658-f54c-4142-b0c0-95f031b544da",
    "conductor": "234670ce-5f22-4fd0-921b-ef1662695c5d",
    "performing orchestra": "3b6616c5-88ba-4341-b4ee-81ce1e6d7ebb",
    "chorus master": "45115945-597e-4cb9-852f-4e6ba583fcc8",
    "performance": "a3005666-a872-32c3-ad06-98af558e99b0",
}
_PERFORMER_TYPES = frozenset(_PERFORMANCE_TYPES) - {"performance"}
_ROLES_FIELD = "performance_roles_v1"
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


@dataclass(frozen=True, slots=True)
class ConductorEvidence:
    """Recording evidence only. The caller checks the approval and any library spelling."""

    status: Literal["needs_research", "unknown", "conflict", "ready"]
    evidence_digest: str | None = None
    has_work: bool = False
    name: str | None = None
    artist_id: str | None = None
    credited_name: str | None = None
    conflict: str | None = None


@dataclass(frozen=True, slots=True)
class CreditPerson:
    """One credited artist. ``role`` is the instrument or voice; empty for an orchestra."""

    artist_id: str
    name: str
    credited_name: str | None
    role: str


@dataclass(frozen=True, slots=True)
class CreditEvidence:
    """The orchestra or the soloists of one recording. The caller checks approval and spelling."""

    status: Literal["needs_research", "unknown", "conflict", "ready"]
    evidence_digest: str | None = None
    has_work: bool = False
    people: tuple[CreditPerson, ...] = ()
    conflict: str | None = None
    # Classical evidence for the soloists: a conductor or an orchestra on the same recording,
    # and the composers of its linked works, from the same saved answer.
    ensemble_led: bool = False
    composers: tuple[str, ...] = ()


# The soloists of a recording are people. Orchestras are typed by MusicBrainz.
_ENSEMBLE_TYPES = frozenset({"orchestra", "choir", "group"})
_SOLOIST_KINDS = frozenset({"instrument", "vocal", "performer"})
# Attributes that qualify a credit rather than naming an instrument or a voice.
_QUALIFIERS = frozenset(
    {"additional", "assistant", "associate", "co", "executive", "guest", "minor", "solo"}
)
MAX_SOLOISTS = 32


@dataclass(frozen=True, slots=True)
class _PerformanceRelation:
    """One recording-to-work or recording-to-artist relationship, in provider order."""

    kind: str
    target_id: str
    attributes: tuple[str, ...]
    begin: str | None
    end: str | None
    name: str | None = None
    artist_type: str | None = None
    credited_name: str = ""

    def document(self) -> dict[str, object]:
        work = self.kind == "performance"
        relation: dict[str, object] = {
            "type": self.kind,
            "type-id": _PERFORMANCE_TYPES[self.kind],
            "direction": "forward" if work else "backward",
            "target-type": "work" if work else "artist",
            "attributes": list(self.attributes),
        }
        if self.begin is not None:
            relation["begin"] = self.begin
        if self.end is not None:
            relation["end"] = self.end
        if work:
            relation["work"] = {"id": self.target_id}
        else:
            relation["artist"] = {
                "id": self.target_id,
                "name": self.name,
                "type": self.artist_type,
            }
            relation["target-credit"] = self.credited_name
        return relation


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
        require_performance: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> RecordingWorkCredits | None:
        """Only a confirmed Research refresh asks to replace a still-current v1-only answer."""

        identity = _canonical_mbid(recording_id)
        timestamp = _as_utc(self._now())
        # Test the typed answer first during Research. Older or unreadable payloads
        # cannot answer the role question and need no second read before replacement.
        if (
            not require_performance
            or cached_conductor(self._cache, identity, now=timestamp).status != "needs_research"
        ):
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
        expires_at = timestamp + timedelta(days=self._cache_days)
        # A single upsert binds the two projections to the same response and expiry. Even a
        # malformed refresh must retire the previous performance evidence.
        roles = _performance_relations(payload)
        self._cache.upsert(
            provider="musicbrainz",
            key=_CACHE_PREFIX + identity,
            payload={
                "works": list(credits.works),
                "composers": list(credits.composers),
                "performers": list(credits.performers),
                _ROLES_FIELD: (
                    _performance_document(identity, roles, timestamp, expires_at)
                    if roles is not None
                    else None
                ),
                "classical_movement": (
                    credits.classical_movement.document()
                    if credits.classical_movement is not None
                    else None
                ),
            },
            retrieved_at=timestamp,
            expires_at=expires_at,
        )
        return credits


def _role_text(value: object, *, limit: int = 300) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= limit
        or value.strip() != value
        or not value.isprintable()
    ):
        raise ValueError("Expected a bounded MusicBrainz relationship value.")
    return value


def _role_id(value: object) -> str:
    identity = _role_text(value, limit=36)
    parsed = UUID(identity)
    if not parsed.int or identity != str(parsed):
        raise ValueError("Expected a canonical MusicBrainz identifier.")
    return identity


def _performance_relation(item: object) -> _PerformanceRelation | None:
    if not isinstance(item, Mapping):
        raise ValueError("Expected a recording relationship.")
    kind = _role_text(item.get("type"), limit=100)
    relationship_id = _role_id(item.get("type-id"))
    target = _role_text(item.get("target-type"), limit=40)
    if (
        kind.casefold() not in _PERFORMANCE_TYPES
        and relationship_id not in _PERFORMANCE_TYPES.values()
    ):
        return None
    work = kind == "performance"
    entity = item.get(target)
    attributes = item.get("attributes")
    if (
        _PERFORMANCE_TYPES.get(kind) != relationship_id
        or target != ("work" if work else "artist")
        or item.get("direction") != ("forward" if work else "backward")
        or not isinstance(entity, Mapping)
        or not isinstance(attributes, list)
        or len(attributes) > 32
    ):
        raise ValueError("Inconsistent performance relationship.")
    labels = tuple(_role_text(value, limit=100) for value in attributes)
    for field in ("attribute-ids", "attribute-values", "attribute-credits"):
        details = item.get(field, {})
        if (
            not isinstance(details, Mapping)
            or len(details) > len(labels)
            or any(key not in labels for key in details)
        ):
            raise ValueError("Relationship attributes are incomplete.")
    begin, end = item.get("begin"), item.get("end")
    artist_type = None if work else entity.get("type")
    credit = "" if work else item.get("target-credit", "")
    return _PerformanceRelation(
        kind=kind,
        target_id=_role_id(entity.get("id")),
        attributes=labels,
        begin=None if begin is None else _role_text(begin, limit=32),
        end=None if end is None else _role_text(end, limit=32),
        name=None if work else _role_text(entity.get("name")),
        artist_type=None if artist_type is None else _role_text(artist_type, limit=40),
        credited_name="" if credit == "" else _role_text(credit),
    )


def _performance_relations(
    payload: Mapping[str, object],
) -> tuple[_PerformanceRelation, ...] | None:
    """Reject the whole projection on invalid input. A skipped row could hide a conductor."""

    relations = payload.get("relations")
    if not isinstance(relations, list) or len(relations) > _MAX_RELATIONS:
        return None
    for prefix in ("relation", "relations"):
        count = payload.get(f"{prefix}-count", len(relations))
        offset = payload.get(f"{prefix}-offset", 0)
        if type(count) is not int or count != len(relations) or type(offset) is not int or offset:
            return None
    try:
        return tuple(
            role for item in relations if (role := _performance_relation(item)) is not None
        )
    except ValueError:
        return None


def _performance_document(
    identity: str, roles: tuple[_PerformanceRelation, ...], retrieved: datetime, expires: datetime
) -> dict[str, object]:
    document: dict[str, object] = {
        "recording_id": identity,
        "relations": [role.document() for role in roles],
    }
    evidence = [_ROLES_FIELD, retrieved.isoformat(), expires.isoformat(), document]
    encoded = json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    document["evidence_digest"] = hashlib.sha256(encoded).hexdigest()
    return document


def _partial_span(conductor: _PerformanceRelation, work: _PerformanceRelation | None) -> bool:
    """Session dates alone are normal. A time range or narrower credit is ambiguous."""

    def calendar(value: str | None) -> str:
        if value is None:
            return ""
        # MusicBrainz dates can omit the day or both month and day.
        padded = value + {4: "-01-01", 7: "-01", 10: ""}[len(value)]
        if date.fromisoformat(padded).isoformat() != padded:
            raise ValueError("Expected a calendar date.")
        return value

    try:
        start, end = calendar(conductor.begin), calendar(conductor.end)
        first = calendar(work.begin) if work is not None else ""
        last = calendar(work.end) if work is not None else ""
    except (KeyError, ValueError):
        return True

    def later(a: str, b: str) -> bool:
        precision = min(len(a), len(b))
        return a[:precision] > b[:precision]

    return (
        later(start, end)
        or later(first, last)
        or any(later(start, bound) or later(bound, end) for bound in (first, last))
    )


def recording_work_cache_key(recording_id: str) -> str:
    """The work and typed performance answers share one key per recording."""
    return _CACHE_PREFIX + recording_id


def cached_conductor(
    cache: ProviderCache, recording_id: str, *, now: datetime
) -> ConductorEvidence:
    """Read fresh, intact evidence from one exact recording, without a provider request."""

    try:
        identity = _role_id(recording_id)
        record = cache.get(
            provider="musicbrainz", key=recording_work_cache_key(identity), now=_as_utc(now)
        )
    except ValueError:
        return ConductorEvidence("needs_research")
    return stored_conductor(record, identity, now=now)


def _stored_roles(
    record: ProviderCacheRecord | None, recording_id: str, now: datetime
) -> tuple[str, tuple[_PerformanceRelation, ...]] | None:
    """The digest and relations of fresh, intact evidence for this exact recording."""
    timestamp = _as_utc(now)
    try:
        identity = _role_id(recording_id)
    except ValueError:
        return None
    if (
        record is None
        or record.provider != "musicbrainz"
        or record.key != recording_work_cache_key(identity)
        or record.expires_at is None
    ):
        return None
    retrieved, expires = _as_utc(record.retrieved_at), _as_utc(record.expires_at)
    if not retrieved <= timestamp < expires:
        return None
    saved = record.payload.get(_ROLES_FIELD)
    if not isinstance(saved, Mapping) or saved.get("recording_id") != identity:
        return None
    roles = _performance_relations(saved)
    if roles is None or saved != _performance_document(identity, roles, retrieved, expires):
        return None
    return str(saved["evidence_digest"]), roles


def stored_conductor(
    record: ProviderCacheRecord | None, recording_id: str, *, now: datetime
) -> ConductorEvidence:
    """Validate single and batched answers against the same recording and time bounds."""
    found = _stored_roles(record, recording_id, now)
    if found is None:
        return ConductorEvidence("needs_research")
    digest, roles = found
    conductors = [role for role in roles if role.kind == "conductor"]
    works = [role for role in roles if role.kind == "performance"]
    if not conductors:
        return ConductorEvidence("unknown", digest, bool(works))
    conductor = conductors[0]
    work = works[0] if works else None
    attributes = {a.casefold() for link in (*works, conductor) for a in link.attributes}
    if len({credit.target_id for credit in conductors}) > 1:
        conflict = "conductors"
    elif len(conductors) > 1:
        conflict = "duplicate_conductor"
    elif "medley" in attributes:
        conflict = "medley"
    elif len({link.target_id for link in works}) > 1:
        conflict = "works"
    elif "partial" in attributes or _partial_span(conductor, work):
        conflict = "partial"
    elif conductor.attributes:
        conflict = "qualified"
    elif len(works) > 1:
        # Repeated links to one work do not prove that there is a second work.
        return ConductorEvidence("conflict", digest, bool(works))
    else:
        return ConductorEvidence(
            "ready",
            digest,
            bool(works),
            name=conductor.name,
            artist_id=conductor.target_id,
            credited_name=conductor.credited_name or None,
        )
    return ConductorEvidence("conflict", digest, bool(works), conflict=conflict)


def cached_credits(
    cache: ProviderCache, recording_id: str, *, now: datetime
) -> dict[str, CreditEvidence]:
    """The orchestra and soloists from saved evidence, without a provider request."""
    try:
        identity = _role_id(recording_id)
        record = cache.get(
            provider="musicbrainz", key=recording_work_cache_key(identity), now=_as_utc(now)
        )
    except ValueError:
        record, identity = None, recording_id
    return stored_credits(record, identity, now=now)


def stored_credits(
    record: ProviderCacheRecord | None, recording_id: str, *, now: datetime
) -> dict[str, CreditEvidence]:
    """Read both roles from one validated answer, keyed ``orchestra`` and ``soloists``."""
    found = _stored_roles(record, recording_id, now)
    if found is None:
        missing = CreditEvidence("needs_research")
        return {"orchestra": missing, "soloists": missing}
    digest, roles = found
    works = [role for role in roles if role.kind == "performance"]
    work = works[0] if works else None
    has_work = bool(works)
    saved_composers = (record.payload.get("composers") if record is not None else None) or []
    composers = tuple(
        name[:300]
        for name in (saved_composers if isinstance(saved_composers, list) else [])[:32]
        if isinstance(name, str) and name.strip()
    )
    shared = None
    if any("medley" in {a.casefold() for a in link.attributes} for link in works):
        shared = "medley"
    elif len({link.target_id for link in works}) > 1:
        shared = "works"
    elif any("partial" in {a.casefold() for a in link.attributes} for link in works):
        shared = "partial"

    def result(people: list[CreditPerson], conflict: str | None) -> CreditEvidence:
        led = ensemble_led
        if not people and conflict is None:
            return CreditEvidence(
                "unknown", digest, has_work, ensemble_led=led, composers=composers
            )
        if conflict is not None:
            return CreditEvidence(
                "conflict",
                digest,
                has_work,
                conflict=conflict,
                ensemble_led=led,
                composers=composers,
            )
        if len(works) > 1:
            # Repeated links to one work do not prove that there is a second work.
            return CreditEvidence(
                "conflict", digest, has_work, ensemble_led=led, composers=composers
            )
        return CreditEvidence(
            "ready", digest, has_work, tuple(people), ensemble_led=led, composers=composers
        )

    def person(link: _PerformanceRelation, role: str) -> CreditPerson:
        return CreditPerson(link.target_id, str(link.name), link.credited_name or None, role)

    def ensemble(link: _PerformanceRelation) -> bool:
        return (link.artist_type or "").casefold() in _ENSEMBLE_TYPES

    orchestras = [
        link
        for link in roles
        if link.kind == "performing orchestra"
        or (
            link.kind in {"instrument", "performer"}
            and (link.artist_type or "").casefold() == "orchestra"
        )
    ]
    ensemble_led = bool(orchestras) or any(link.kind == "conductor" for link in roles)
    conflict = None
    if orchestras:
        if len({link.target_id for link in orchestras}) > 1:
            conflict = "orchestras"
        elif len(orchestras) > 1:
            conflict = "duplicate"
        elif shared:
            conflict = shared
        elif _partial_span(orchestras[0], work):
            conflict = "partial"
        elif (orchestras[0].kind == "performing orchestra" and orchestras[0].attributes) or {
            a.casefold() for a in orchestras[0].attributes
        } & (_QUALIFIERS - {"solo"}):
            conflict = "qualified"
    orchestra = result(
        [person(link, "") for link in orchestras[:1]], conflict if orchestras else None
    )

    players = [link for link in roles if link.kind in _SOLOIST_KINDS and not ensemble(link)]
    people: list[CreditPerson] = []
    conflict = None
    for link in players:
        role = _soloist_role(link)
        if shared or _partial_span(link, work):
            conflict = shared or "partial"
            break
        if role is None:
            conflict = "roles"
            break
        entry = person(link, role)
        if any((p.artist_id, p.role) == (entry.artist_id, entry.role) for p in people):
            continue
        people.append(entry)
    if conflict is None and len(people) > MAX_SOLOISTS:
        conflict = "many"
    soloists = result(people if conflict is None else [], conflict if players else None)
    return {"orchestra": orchestra, "soloists": soloists}


def _soloist_role(link: _PerformanceRelation) -> str | None:
    """Name the instrument or voice like MusicBrainz Picard: "guest cello", "soprano vocals"."""
    prefixes = [a for a in link.attributes if a.casefold() in _QUALIFIERS - {"solo"}]
    nouns = [a for a in link.attributes if a.casefold() not in _QUALIFIERS]
    if len(nouns) > 1:
        noun = ", ".join(nouns[:-1]) + " and " + nouns[-1]
    elif nouns:
        noun = nouns[0]
    else:
        noun = {"vocal": "vocals", "instrument": "instruments"}.get(link.kind, "performer")
    role = " ".join([*prefixes, noun])
    # The role is written in parentheses after the name. It must not contain its own.
    if "(" in role or ")" in role or len(role) > 200 or not role.isprintable():
        return None
    return role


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
