"""The latest single-use Recovery attention preview for each stopped album."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from beatneat.db.models import AppSettingModel

_PREFIX = "album-move-keep-v1-"
_LIFETIME = timedelta(minutes=10)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Confirmation:
    issued: datetime
    binding: str

    def current(self, now: datetime) -> bool:
        return timedelta() <= now - self.issued < _LIFETIME

    def matches(self, identifier: str, facts: str) -> bool:
        return self.binding == _binding(identifier, self.issued, facts)


def _binding(identifier: str, issued: datetime, facts: str) -> str:
    return _digest(json.dumps([identifier, issued.isoformat(), facts]))


def issue(session: Session, operation_id: str, sequence: int, facts: str, *, now: datetime) -> str:
    """After the writer check takes the lock, ensure this is still the displayed stop."""
    latest = session.scalar(
        text(
            "SELECT sequence FROM album_move_events WHERE operation_id=:operation "
            "ORDER BY event_index DESC LIMIT 1"
        ),
        {"operation": operation_id},
    )
    if latest != sequence:
        raise ValueError("This album move changed. Preview it again.")
    identifier = uuid4().hex
    value = json.dumps({"id": _digest(identifier), "binding": _binding(identifier, now, facts)})
    statement = insert(AppSettingModel).values(
        key=_PREFIX + operation_id, value=value, updated_at=now
    )
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[AppSettingModel.key], set_={"value": value, "updated_at": now}
        )
    )
    return identifier


def claim(session: Session, operation_id: str, identifier: str) -> Confirmation | None:
    """The caller holds the writer lock. Consume even a stale choice before rechecking files."""
    row = session.get(AppSettingModel, _PREFIX + operation_id)
    if row is None or not isinstance(row.value, str) or len(row.value) > 256:
        return None
    try:
        document = json.loads(row.value)
    except ValueError:
        return None
    if not isinstance(document, dict) or document.get("id") != _digest(identifier):
        return None
    session.delete(row)
    binding = document.get("binding")
    if not isinstance(binding, str) or len(binding) != 64:
        return None
    return Confirmation(row.updated_at.replace(tzinfo=UTC), binding)
