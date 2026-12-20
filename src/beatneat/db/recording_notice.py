"""Remember one Full Auto setup notice, independent of per-song Review decisions."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import AppSettingModel, InventoryRecordModel
from beatneat.domain.pipeline import RECORDING_CHECK_REASONS, recording_hold, recording_messages

_NOTICE_KEY = "full-auto-fpcalc-notice-v1"
# Only an actual difference settles a recording check. Timeouts are retried.
_RETRY = tuple(
    reason
    for reason in RECORDING_CHECK_REASONS
    if reason != recording_hold(recording_messages(reason)[1], reason)
)


class FullAutoRecordingNotice:
    """One claim per run, including a plan split into separately executed batches.

    The digest affects only the attention flag. It carries no authority to skip
    measuring a song or to write it. Never save the paths or fingerprint data.
    """

    def __init__(
        self, session_factory: sessionmaker[Session], planned_paths: Iterable[str] = ()
    ) -> None:
        self._factory = session_factory
        self._planned_paths = planned_paths
        self._claimed = False

    def claim(self, missing: set[Path]) -> bool:
        """Claim only when delivering a refusal, never during a cancelled check."""
        if self._claimed:
            return False
        self._claimed = True
        pending = {normalize_path(path) for path in missing}
        with self._factory.begin() as session:
            # The rest of the plan has yet to run. Read just the pending path keys,
            # once, so a changed set is visible even with one song per batch.
            row = InventoryRecordModel
            for chunk in batched(map(normalize_path, self._planned_paths), 500):
                pending.update(
                    session.scalars(
                        select(row.normalized_path).where(
                            row.normalized_path.in_(chunk),
                            row.unresolved_reason.in_(_RETRY),
                            row.fingerprint_state == "ready",
                            row.fingerprint.is_not(None),
                            row.fingerprint_duration_seconds > 0,
                        )
                    )
                )
            digest = hashlib.sha256(json.dumps(sorted(pending)).encode()).hexdigest()
            value = json.dumps({"pending": digest})
            now = datetime.now(UTC)
            # Competing scheduled and interactive runs can claim the same notice.
            change = (
                insert(AppSettingModel)
                .values(key=_NOTICE_KEY, value=value, updated_at=now)
                .on_conflict_do_update(
                    index_elements=[AppSettingModel.key],
                    set_={"value": value, "updated_at": now},
                    where=AppSettingModel.value != value,
                )
                .returning(AppSettingModel.key)
            )
            return session.scalar(change) is not None

    def finish(self) -> None:
        """Rearm if a completed run found the program or had no songs left to check."""
        if not self._claimed:
            with self._factory.begin() as session:
                previous = session.get(AppSettingModel, _NOTICE_KEY)
                if previous is not None:
                    session.delete(previous)
