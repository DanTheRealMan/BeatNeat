"""Keep a person's last written choice while the file still contains that value."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from beatneat.db.identification_carry import PRIOR_EVIDENCE
from beatneat.db.models import FileTransactionEventModel as Event
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.proposal_continuity import NOW_FIELDS
from beatneat.db.review_queue_values import QueueInventoryValues
from beatneat.domain.identification import (
    ARTIST_NAMES_PROVIDER,
    MANUAL_VALUES_PROVIDER,
    TAG_EDITOR_WRITE_PROVIDER,
)

type OwnEdits = tuple[tuple[str, str], ...]
type Song = InventoryRecordModel | QueueInventoryValues
_FIELDS = "edited_by_hand"


def note_edits(
    session: Session, decision_id: str, after: Mapping[str, Any], payload: dict[str, object]
) -> None:
    """Journal the inspected values, including clears. A decision alone is not a write."""
    decision = session.scalar(
        select(ReviewDecisionModel).where(ReviewDecisionModel.id == decision_id)
    )
    if not decision or decision.origin != "manual":
        return
    if decision.provider not in (
        TAG_EDITOR_WRITE_PROVIDER,
        MANUAL_VALUES_PROVIDER,
        ARTIST_NAMES_PROVIDER,
    ):
        return
    song = session.get(InventoryRecordModel, decision.inventory_record_id)
    if song is None or song.path != decision.path:
        return
    changed = {
        name: after[name]
        for name in NOW_FIELDS
        if name in after and after[name] != getattr(song, name)
    }
    if not changed:
        return
    if decision.provider == ARTIST_NAMES_PROVIDER:
        from beatneat.config import UserSettings
        from beatneat.db.artist_name_repository import RecordedArtistSpellings
        from beatneat.db.settings_repository import UserSettingsRepository
        from beatneat.domain.artist_names import PreferredSpellings, artist_spelling_key
        from beatneat.domain.curation_rules import preferred_spellings

        settings = UserSettingsRepository(session).read()
        pairs = preferred_spellings(settings.artist_name_preferred_spellings)
        defaults = UserSettings.model_fields["artist_name_preferred_spellings"].default
        picks = set(pairs).difference(preferred_spellings(defaults))
        names = PreferredSpellings.of(pairs)
        authority = RecordedArtistSpellings(session)

        def chosen(key: str) -> str | None:
            entry = authority.entry(key)
            return entry.own_pick if entry is not None else None

        changed = {
            name: value
            for name, value in changed.items()
            if name in {"artist", "album_artist"}
            and value
            and (
                (getattr(song, name), value) in picks
                or names.own_pick(artist_spelling_key(getattr(song, name)), chosen) == value
            )
        }
    if changed:
        from beatneat.db.file_transaction_repository import MAXIMUM_PAYLOAD_CHARACTERS

        prior = payload.get(PRIOR_EVIDENCE, {})
        if isinstance(prior, dict):
            evidence = {**prior, _FIELDS: changed}
            document = json.dumps(
                {**payload, PRIOR_EVIDENCE: evidence}, separators=(",", ":"), ensure_ascii=True
            )
            if len(document) <= MAXIMUM_PAYLOAD_CHARACTERS:
                payload[PRIOR_EVIDENCE] = evidence


# Drive the two partial journal indexes from a bounded set of songs.
# A failed Undo attempt does not supersede a successful Apply.
_WRITES = text("""
SELECT e.sequence, d.inventory_record_id, d.provider
FROM json_each(:ids) ids
CROSS JOIN review_decisions d INDEXED BY ix_review_decisions_record_sequence
CROSS JOIN file_transaction_events e INDEXED BY ix_file_event_apply_decision_id
WHERE d.inventory_record_id=ids.value AND d.decision='approved' AND d.origin='manual'
AND d.provider IN (:editor,:manual,:names)
AND e.transaction_kind='file_apply' AND e.manifest_decision_id=d.id
AND e.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
AND NOT EXISTS (
    SELECT 1 FROM file_transaction_events u INDEXED BY ix_file_event_undo_parent
    WHERE u.transaction_kind='file_undo' AND u.parent_operation_id=e.operation_id
    AND u.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
)
""")


def _written(event: Event, provider: str) -> dict[str, Any]:
    payload = json.loads(event.payload_document)
    prior = payload.get(PRIOR_EVIDENCE)
    fields = prior.get(_FIELDS) if isinstance(prior, dict) else None
    if isinstance(fields, dict):
        return fields
    # Older editor receipts already identify exactly which fields were patched.
    if provider != TAG_EDITOR_WRITE_PROVIDER:
        return {}
    values = json.loads(payload["manifest_document"])["managed_values"]
    if values.get("letter_run_id"):
        return {}
    patch = values.get("tag_patch") or {}
    result: dict[str, Any] = {}
    for name, parts in patch.items():
        if name in NOW_FIELDS and len(parts) <= 1:
            value = parts[0] if parts else None
            if name.endswith(("_number", "_total")) and value:
                value = int(value)
            result[name] = value
    return result


def own_edits(session: Session, songs: Sequence[Song]) -> dict[int, OwnEdits]:
    found: dict[int, OwnEdits] = {}
    for start in range(0, len(songs), 400):
        by_id = {row.id: row for row in songs[start : start + 400]}
        writes = {
            seq: (key, provider)
            for seq, key, provider in session.execute(
                _WRITES,
                dict(
                    ids=json.dumps(list(by_id)),
                    editor=TAG_EDITOR_WRITE_PROVIDER,
                    manual=MANUAL_VALUES_PROVIDER,
                    names=ARTIST_NAMES_PROVIDER,
                ),
            )
        }
        latest: dict[int, dict[str, tuple[object, str]]] = {}
        keys = sorted(writes)
        for offset in range(0, len(keys), 400):
            for event in session.scalars(
                select(Event)
                .where(Event.sequence.in_(keys[offset : offset + 400]))
                .order_by(Event.sequence)
            ):
                key, provider = writes[event.sequence]
                written = event.occurred_at.replace(tzinfo=UTC).astimezone()
                day = written.strftime("%d %b").lstrip("0")
                for name, value in _written(event, provider).items():
                    if name in NOW_FIELDS:
                        latest.setdefault(key, {})[name] = (value, day)
        for key, history in latest.items():
            kept = {}
            for name, (value, day) in history.items():
                if getattr(by_id[key], name) == value:
                    kept[name.split("_")[0] if name.startswith(("track_", "disc_")) else name] = day
            if kept:
                found[key] = tuple(sorted(kept.items()))
    return found
