"""Short-lived conductor research consent and cached MusicBrainz recording retirements."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from itertools import batched
from uuid import uuid4

from sqlalchemy import delete, or_
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.models import AppSettingModel
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.domain.release_identity import canonical_uuid

_PREFIX = "conductor-count:"
_LIFETIME = timedelta(hours=1)
_STALE = "The research count changed, expired or was already used. Count the missing credits again."
# The recording: prefix gives this answer the same pruning rules as other fixed-ID lookups.
_RETIRED = "recording:conductor-retired-v1:"


def _key(scope: str) -> str:
    # The key fits the 64-character column. The plan digest covers the entire exact scope.
    return _PREFIX + hashlib.sha256(scope.encode()).hexdigest()[:48]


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
                    model.key.startswith(_PREFIX, autoescape=True)
                    & (model.updated_at <= now - _LIFETIME),
                )
            )
        )
        if plan is None:
            return None
        confirmation = uuid4().hex + uuid4().hex
        # Local operational state only. Never store paths or reusable consent in a profile.
        document = {"id": hashlib.sha256(confirmation.encode()).hexdigest(), "plan": plan}
        session.add(AppSettingModel(key=key, value=json.dumps(document), updated_at=now))
    return confirmation


def consume(sessions: SessionFactory, scope: str, confirmation: str) -> str:
    """Spend the count before recounting or looking anything up, including across processes."""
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
            # An older or unrelated confirmation cannot consume the current count.
            raise ValueError(_STALE)
    return plan


def remember_retired(
    session: Session,
    recording_id: str,
    status: int,
    *,
    cache_days: int,
    now: datetime | None = None,
) -> None:
    """Keep a permanent absence apart from any saved work or performance evidence."""
    if not recording_id or recording_id != canonical_uuid(recording_id) or status not in (404, 410):
        raise ValueError("A retired recording needs its exact MusicBrainz ID and status.")
    instant = now or datetime.now(UTC)
    ProviderCacheRepository(session).upsert(
        provider="musicbrainz",
        key=_RETIRED + recording_id,
        payload={"recording_id": recording_id, "status": status},
        retrieved_at=instant,
        expires_at=instant + timedelta(days=cache_days),
    )


def retired_recordings(
    session: Session, recordings: Iterable[str], *, now: datetime | None = None
) -> set[str]:
    """Check missing IDs in bounded pages without reading a file or contacting a provider."""
    instant = now or datetime.now(UTC)
    cache = ProviderCacheRepository(session)
    result: set[str] = set()
    for group in batched(recordings, 256):
        keys = {
            _RETIRED + identity: identity for item in group if (identity := canonical_uuid(item))
        }
        rows = cache.get_many(provider="musicbrainz", keys=list(keys), now=instant)
        for key, record in rows.items():
            identity = keys[key]
            status = record.payload.get("status")
            if (
                record.expires_at is not None
                and record.retrieved_at <= instant < record.expires_at
                and record.payload.get("recording_id") == identity
                and type(status) is int
                and status in (404, 410)
            ):
                result.add(identity)
    return result
