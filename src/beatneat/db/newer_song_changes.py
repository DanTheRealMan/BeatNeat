"""Whether BeatNeat itself took a song away after a change that is undone now (0.9.10).

An Undo that finds its place empty puts the original back when nobody knows where the song is: a
person deleted it. After a conversion or a removal of BeatNeat the song isn't lost, and a file put
back there would stand beside the converted one, or keep the removed one from coming back. So that
newer change is undone first. A song that BeatNeat renamed is found by its bytes
(``inventory_path_history.places_since``), unless another change of BeatNeat came after the rename.
A song that had the place later is another one: nothing that happened to it is named.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import DateTime, bindparam, text

from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import path_present
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_path_history import names_since, song_since
from beatneat.db.inventory_scope import normalize_path

# A conversion that still stands and took its original out of the Library.
_CONVERSIONS: Final = tuple(
    text(sql).bindparams(
        bindparam("names", expanding=True), bindparam("since", type_=DateTime(timezone=True))
    )
    for sql in (
        "SELECT began.source_path, json_extract(began.payload_document, '$.details.target') "
        "FROM format_conversion_events AS began WHERE began.event_type = 'STARTED' "
        "AND began.sequence > coalesce((SELECT sequence FROM format_conversion_events "
        "WHERE event_type = 'STARTED' AND occurred_at <= :since "
        "ORDER BY sequence DESC LIMIT 1), 0) "
        "AND began.source_path IN :names "
        "AND json_extract(began.payload_document, '$.details.retire_source') = 1 "
        "AND (SELECT event_type FROM format_conversion_events AS latest "
        "WHERE latest.conversion_id = began.conversion_id ORDER BY sequence DESC LIMIT 1) "
        "NOT IN ('STARTED', 'FAILED', 'UNDONE') ORDER BY began.sequence",
        "SELECT began.source_path, json_extract(began.payload_document, '$.details.target_path') "
        "FROM lossless_conversion_events AS began WHERE began.event_type = 'STARTED' "
        "AND began.sequence > coalesce((SELECT sequence FROM lossless_conversion_events "
        "WHERE event_type = 'STARTED' AND occurred_at <= :since "
        "ORDER BY sequence DESC LIMIT 1), 0) "
        "AND began.source_path IN :names "
        "AND EXISTS (SELECT 1 FROM lossless_conversion_events AS moved "
        "WHERE moved.operation_id = began.operation_id "
        "AND moved.event_type = 'ORIGINAL_RECOVERED') "
        "AND NOT EXISTS (SELECT 1 FROM lossless_conversion_events AS undone "
        "WHERE undone.operation_id = began.operation_id AND undone.event_type = 'UNDONE') "
        "ORDER BY began.sequence",
    )
)
# A removal that no restore took back.
_REMOVALS: Final = text(
    "SELECT json_extract(gone.payload_document, '$.source_path'), "
    "json_extract(gone.payload_document, '$.details.recovery_path') "
    "FROM duplicate_recovery_events AS gone "
    "WHERE gone.transaction_kind IN ('library_delete', 'duplicate_remove') "
    "AND gone.event_type = 'COMPLETED' "
    "AND json_extract(gone.payload_document, '$.source_path') IN :names "
    "AND gone.occurred_at > :since "
    "AND json_extract(gone.payload_document, '$.details.destination') = 'managed_recovery' "
    "AND NOT EXISTS (SELECT 1 FROM duplicate_recovery_events AS back "
    "WHERE back.transaction_kind = 'duplicate_restore' AND back.event_type = 'COMPLETED' "
    "AND json_extract(back.payload_document, '$.source_path') "
    "= json_extract(gone.payload_document, '$.source_path') "
    "AND json_extract(back.payload_document, '$.details.parent_operation_id') "
    "= gone.operation_id) ORDER BY gone.sequence"
).bindparams(bindparam("names", expanding=True), bindparam("since", type_=DateTime(timezone=True)))


def newer_song_change(sessions: SessionFactory, places: Collection[Path], since: datetime) -> str:
    """The sentence that names the newer change to undo first, or "". ``places``: where the change
    that is undone now left the song; a rename since is followed."""

    since = since.astimezone(UTC) if since.tzinfo else since.replace(tzinfo=UTC)
    with sessions() as session:
        names = list(
            dict.fromkeys(name for place in places for name in names_since(session, place, since))
        )
        asked = {"names": names, "since": since}
        renamed = [(place, now) for place in places for now in song_since(session, place, since)]
        converted = [row for query in _CONVERSIONS for row in session.execute(query, asked)]
        removed = list(session.execute(_REMOVALS, asked))
    for source, target in converted:
        if target and normalize_path(target) != normalize_path(source):
            return _first(f'BeatNeat converted "{Path(source).name}" to "{Path(target).name}".')
    for source, copy in removed:
        if _can_come_back(copy):
            return _first(f'BeatNeat removed "{Path(source).name}".')
    for before, now in renamed:
        if normalize_path(now) != normalize_path(before) and path_present(now):
            return _first(f'BeatNeat renamed "{before.name}". It is now "{now}".')
    return ""


def _first(change: str) -> str:
    return f"Undo the newer change first: {change} Nothing was changed."


def _can_come_back(copy: Any) -> bool:
    """A removed song whose copy is gone for good can't be restored any more."""

    return isinstance(copy, str) and (
        path_present(Path(copy)) or not availability.drives_answer([copy], again=True)
    )


__all__ = ["newer_song_change"]
