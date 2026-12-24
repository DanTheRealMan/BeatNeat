"""Saved data for artist names in your own alphabet (0.9.8).

* The aliases one MusicBrainz artist lookup gave (``artist-aliases:v1:<id>``, provider
  ``musicbrainz``; written by ``MusicBrainzArtistProfileGateway.aliases``), read here in one query.
* The library's names that research tied to a looked-up artist (``library-names:v1``, provider
  ``artist-alphabet``): spellings such as a credited name that MusicBrainz does not list as an
  alias, still proven to be that artist; and, by spelling key, which artists research ties the
  library's names to (the evidence ``domain/artist_alphabet.guard_pairs`` reads).
* The names a confirmed Artist names unification wrote in your alphabet (``converted:v1``), with
  the files it wrote (their inventory record IDs, which a later Rename or move keeps, and their
  paths, which older records hold alone): proof that exactly those files are that artist, also
  without research, and the only files whose original name goes back when the setting is off.
* An approval candidate's MusicBrainz artists (:func:`candidate_artist_ids`).
* The short-lived consent of a counted lookup (``app_settings`` key ``alphabet-lookup:...``), like
  the conductor research's: only the newest count can be confirmed, once, within one hour.

An aliases answer stays in effect after its cache days (expiry only marks it for the next
lookup to refresh), so a converted name never goes back on its own. No media and no tags are read
or written here.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Final, NamedTuple
from uuid import uuid4

from sqlalchemy import ColumnElement, delete, func, or_, select, text
from sqlalchemy.orm import Session

from beatneat.db.compressed_text import sql_text
from beatneat.db.engine import SessionFactory
from beatneat.db.models import AppSettingModel, ProviderCacheEntryModel
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.domain.artist_alphabet import ArtistAliases, NameEvidence
from beatneat.providers.musicbrainz_artist_profile import ALIASES_PREFIX

LIBRARY_PROVIDER: Final = "artist-alphabet"
LIBRARY_KEY: Final = "library-names:v1"
CONVERTED_KEY: Final = "converted:v1"
MAX_EVIDENCE_KEYS: Final = 200_000
MAX_CONVERTED_PATHS: Final = 200_000


class ConvertedName(NamedTuple):
    """A name a confirmed conversion wrote: its artist, the original name, and the files it
    wrote: their inventory record IDs (``records``; kept when a file moves) and the
    ``normalize_path`` keys of where they were written (``paths``; all a record written before
    0.9.8's final build holds)."""

    artist_id: str
    original: str | None
    paths: frozenset[str] = frozenset()
    records: frozenset[int] = frozenset()

    def wrote(self, record_id: int, path_key: Callable[[], str]) -> bool:
        """Whether this conversion wrote the file: by its record ID; by its path only for a
        record that holds no IDs (written before them). Another song at a converted file's old
        place, after a Rename moved it, is not that file."""

        if self.records:
            return record_id in self.records
        return bool(self.paths) and path_key() in self.paths


MAX_LIBRARY_NAMES: Final = 200_000
_CONSENT_PREFIX: Final = "alphabet-lookup:"
_LIFETIME: Final = timedelta(hours=1)
_STALE: Final = (
    "The count changed, expired or was already used. Count the artists to look up again."
)
# The key range of every aliases answer (":" is followed by ";" in code-point order).
_ALIASES_END: Final = ALIASES_PREFIX[:-1] + ";"


def _alias_rows() -> tuple[ColumnElement[bool], ...]:
    entry = ProviderCacheEntryModel
    return (
        entry.provider == "musicbrainz",
        entry.cache_key >= ALIASES_PREFIX,
        entry.cache_key < _ALIASES_END,
    )


def read_alias_entries(session: Session) -> dict[str, ArtistAliases]:
    """Every saved aliases answer by artist ID, expired or not (a damaged one is left out): an
    answer stays in effect until a new lookup replaces it."""

    entry = ProviderCacheEntryModel
    found: dict[str, ArtistAliases] = {}
    for key, payload in session.execute(
        select(entry.cache_key, entry.payload).where(*_alias_rows())
    ):
        artist_id = str(key)[len(ALIASES_PREFIX) :]
        try:
            document = json.loads(payload)
        except (TypeError, ValueError, RecursionError):
            continue
        artist = ArtistAliases.from_document(artist_id, document)
        if artist is not None:
            found[artist_id] = artist
    return found


def expired_alias_ids(session: Session, *, now: datetime | None = None) -> set[str]:
    """The artists whose saved aliases answer is past its cache days (to refresh)."""

    instant = now or datetime.now(UTC)
    entry = ProviderCacheEntryModel
    return {
        str(key)[len(ALIASES_PREFIX) :]
        for key in session.scalars(
            select(entry.cache_key).where(
                *_alias_rows(), entry.expires_at.is_not(None), entry.expires_at <= instant
            )
        )
    }


def watermark(session: Session) -> tuple[object, ...]:
    """What changes when an aliases answer, the library names or a conversion is saved."""

    entry = ProviderCacheEntryModel
    count, newest = session.execute(
        select(func.count(), func.max(entry.retrieved_at)).where(*_alias_rows())
    ).one()
    local = tuple(
        str(value)
        for value in session.execute(
            select(entry.cache_key, entry.retrieved_at)
            .where(
                entry.provider == LIBRARY_PROVIDER,
                entry.cache_key.in_((LIBRARY_KEY, CONVERTED_KEY)),
            )
            .order_by(entry.cache_key)
        ).all()
    )
    return int(count or 0), str(newest), local


def read_library_names(session: Session) -> dict[str, str]:
    """The library's names research tied to a looked-up artist: name -> artist ID."""

    record = ProviderCacheRepository(session).get(provider=LIBRARY_PROVIDER, key=LIBRARY_KEY)
    if record is None:
        return {}
    raw = record.payload.get("names")
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(name): str(artist_id)
        for name, artist_id in list(raw.items())[:MAX_LIBRARY_NAMES]
        if isinstance(name, str) and isinstance(artist_id, str) and name and artist_id
    }


def read_name_evidence(session: Session) -> NameEvidence:
    """The saved evidence of the library's names (research at the last count or lookup) and
    the names confirmed conversions wrote."""

    repository = ProviderCacheRepository(session)
    record = repository.get(provider=LIBRARY_PROVIDER, key=LIBRARY_KEY)
    payload = {} if record is None else record.payload
    matched = _key_sets(payload.get("matched"))
    proof = _key_sets(payload.get("proof"))
    raw = payload.get("unproven")
    unproven = frozenset(
        key
        for key in (raw if isinstance(raw, list) else [])[:MAX_EVIDENCE_KEYS]
        if isinstance(key, str)
    )
    for key, converted in read_converted(session).items():
        proof[key] = proof.get(key, frozenset()) | {converted.artist_id}
    return NameEvidence(matched=matched, proof=proof, unproven=unproven)


def _key_sets(raw: object) -> dict[str, frozenset[str]]:
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(key): frozenset(str(value) for value in values if isinstance(value, str) and value)
        for key, values in list(raw.items())[:MAX_EVIDENCE_KEYS]
        if isinstance(key, str) and key and isinstance(values, list)
    }


def store_library_names(
    session: Session,
    names: Mapping[str, str],
    *,
    evidence: NameEvidence | None = None,
    now: datetime | None = None,
) -> None:
    """Replace the saved library names and their evidence (local data, kept until the next
    count or lookup)."""

    bounded = dict(sorted(names.items())[:MAX_LIBRARY_NAMES])
    payload: dict[str, object] = {"names": bounded}
    if evidence is not None:
        for label, value in (("matched", evidence.matched), ("proof", evidence.proof)):
            payload[label] = {
                key: sorted(ids) for key, ids in sorted(value.items())[:MAX_EVIDENCE_KEYS]
            }
        payload["unproven"] = sorted(evidence.unproven)[:MAX_EVIDENCE_KEYS]
    ProviderCacheRepository(session).upsert(
        provider=LIBRARY_PROVIDER,
        key=LIBRARY_KEY,
        payload=payload,
        retrieved_at=now or datetime.now(UTC),
        expires_at=None,
    )


def read_converted(session: Session) -> dict[str, ConvertedName]:
    """The names confirmed conversions wrote, by spelling key."""

    record = ProviderCacheRepository(session).get(provider=LIBRARY_PROVIDER, key=CONVERTED_KEY)
    raw = None if record is None else record.payload.get("names")
    if not isinstance(raw, Mapping):
        return {}
    found: dict[str, ConvertedName] = {}
    for key, value in list(raw.items())[:MAX_EVIDENCE_KEYS]:
        if not isinstance(key, str) or not isinstance(value, Mapping):
            continue
        artist_id, original, paths, records = (
            value.get("artist_id"),
            value.get("original"),
            value.get("paths"),
            value.get("records"),
        )
        if isinstance(artist_id, str) and artist_id:
            found[key] = ConvertedName(
                artist_id,
                original if isinstance(original, str) else None,
                frozenset(
                    path
                    for path in (paths if isinstance(paths, list) else [])[:MAX_CONVERTED_PATHS]
                    if isinstance(path, str) and path
                ),
                frozenset(
                    record
                    for record in (records if isinstance(records, list) else [])[
                        :MAX_CONVERTED_PATHS
                    ]
                    if isinstance(record, int) and not isinstance(record, bool) and record > 0
                ),
            )
    return found


def _store_converted(
    session: Session, names: Mapping[str, ConvertedName], now: datetime | None
) -> None:
    ProviderCacheRepository(session).upsert(
        provider=LIBRARY_PROVIDER,
        key=CONVERTED_KEY,
        payload={
            "names": {
                key: {
                    "artist_id": name.artist_id,
                    "original": name.original,
                    "paths": sorted(name.paths)[:MAX_CONVERTED_PATHS],
                    "records": sorted(name.records)[:MAX_CONVERTED_PATHS],
                }
                for key, name in sorted(names.items())[:MAX_EVIDENCE_KEYS]
                if name.paths or name.records
            }
        },
        retrieved_at=now or datetime.now(UTC),
        expires_at=None,
    )


def record_converted(
    session: Session, names: Mapping[str, ConvertedName], *, now: datetime | None = None
) -> None:
    """Add the files a confirmed unification wrote in your alphabet, by the written name's
    spelling key. A name recorded for another artist is left as it is."""

    if not names:
        return
    current = read_converted(session)
    for key, name in names.items():
        known = current.get(key)
        if known is None:
            current[key] = name
        elif known.artist_id == name.artist_id:
            current[key] = known._replace(
                original=known.original or name.original,
                paths=known.paths | name.paths,
                records=known.records | name.records,
            )
    _store_converted(session, current, now)


def candidate_artist_ids(session: Session, candidate_id: str) -> frozenset[str]:
    """The MusicBrainz artists of one candidate's recording credit (empty when unknown)."""

    raw = session.execute(
        text(
            f"SELECT json_extract({sql_text('result.payload')}, '$.artist_identities') "  # nosec B608
            "FROM identification_candidates c JOIN provider_results AS result "
            "ON result.identification_run_id = c.identification_run_id "
            "AND result.provider = 'musicbrainz' AND result.result_kind = 'recording' "
            "AND result.external_id = c.provider_recording_id "
            f"WHERE c.id = :candidate AND json_valid({sql_text('result.payload')}) LIMIT 1"
        ),
        {"candidate": candidate_id},
    ).scalar_one_or_none()
    if not isinstance(raw, str):
        return frozenset()
    try:
        identities = json.loads(raw)
    except (ValueError, RecursionError):
        return frozenset()
    return frozenset(
        str(item["artist_id"]).strip()
        for item in (identities if isinstance(identities, list) else [])[:64]
        if isinstance(item, Mapping)
        and isinstance(item.get("artist_id"), str)
        and 0 < len(item["artist_id"].strip()) <= 128
    )


def _key(scope: str) -> str:
    return _CONSENT_PREFIX + hashlib.sha256(scope.encode()).hexdigest()[:48]


def issue(sessions: SessionFactory, scope: str, plan: str | None) -> str | None:
    """A completed count supersedes the previous consent for this scope, even when empty."""

    key = _key(scope)
    now = datetime.now(UTC)
    model = AppSettingModel
    with sessions.begin() as session:
        session.execute(
            delete(model).where(
                or_(
                    model.key == key,
                    model.key.startswith(_CONSENT_PREFIX, autoescape=True)
                    & (model.updated_at <= now - _LIFETIME),
                )
            )
        )
        if plan is None:
            return None
        confirmation = uuid4().hex + uuid4().hex
        document = {"id": hashlib.sha256(confirmation.encode()).hexdigest(), "plan": plan}
        session.add(AppSettingModel(key=key, value=json.dumps(document), updated_at=now))
    return confirmation


def consume(sessions: SessionFactory, scope: str, confirmation: str) -> str:
    """Spend the count before looking anything up, also across processes."""

    model = AppSettingModel
    now = datetime.now(UTC)
    with sessions.begin() as session:
        raw = session.scalar(
            delete(model)
            .where(
                model.key == _key(scope),
                model.updated_at > now - _LIFETIME,
                model.updated_at <= now,
            )
            .returning(model.value)
        )
        if raw is None:
            raise ValueError(_STALE)
        try:
            document = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise ValueError(_STALE) from exc
        if (
            not isinstance(document, dict)
            or document.get("id") != hashlib.sha256(confirmation.encode()).hexdigest()
            or not isinstance(plan := document.get("plan"), str)
        ):
            raise ValueError(_STALE)
    return plan


__all__ = [
    "CONVERTED_KEY",
    "LIBRARY_KEY",
    "LIBRARY_PROVIDER",
    "ConvertedName",
    "candidate_artist_ids",
    "consume",
    "expired_alias_ids",
    "issue",
    "read_alias_entries",
    "read_converted",
    "read_library_names",
    "read_name_evidence",
    "record_converted",
    "store_library_names",
    "watermark",
]
