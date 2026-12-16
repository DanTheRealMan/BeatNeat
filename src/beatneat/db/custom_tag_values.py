"""Bounded current custom text for database-backed views and exports."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Final

from sqlalchemy import and_, column, select, table
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.models import InventoryRecordModel
from beatneat.domain.tag_editor import TagValue, readable_custom_text

MAX_DOCUMENT_BYTES: Final = 65_536
TOO_LONG_CUSTOM_TAG: Final = "Too long to show"
_MAX_FIELDS: Final = 256
_BATCH: Final = 128
CUSTOM_TAG_VALUES = table(
    "inventory_custom_tag_values",
    column("inventory_record_id"),
    column("normalized_path"),
    column("size_bytes"),
    column("modified_time_ns"),
    column("document"),
)
_SAVED_VIEW_GENERATION = table("saved_view_custom_generation", column("id"), column("generation"))


@dataclass(frozen=True, slots=True)
class CustomTagSnapshot:
    inventory_id: int
    normalized_path: str
    size_bytes: int
    modified_time_ns: int
    values: Mapping[str, TagValue]
    too_long: tuple[str, ...] = ()


def saved_view_custom_generation(session: Session) -> int:
    """The independent counter changed only by actual projection insert, update or delete."""
    generation = session.execute(
        select(_SAVED_VIEW_GENERATION.c.generation).where(_SAVED_VIEW_GENERATION.c.id == 1)
    ).scalar_one()
    return int(generation)


def custom_tag_identity_match() -> ColumnElement[bool]:
    table_columns = CUSTOM_TAG_VALUES.c
    inventory = InventoryRecordModel
    return and_(
        table_columns.inventory_record_id == inventory.id,
        table_columns.normalized_path == inventory.normalized_path,
        table_columns.size_bytes == inventory.size_bytes,
        table_columns.modified_time_ns == inventory.modified_time_ns,
        inventory.status.in_(("ok", "no_tags", "no_id3")),
    )


def _document(values: Mapping[str, TagValue]) -> str:
    slots: list[tuple[str, TagValue]] = []
    remaining = MAX_DOCUMENT_BYTES - 2  # Opening and closing braces.
    for name, entries in values.items():
        if not name or len(name) > 128 or not name.isprintable() or not entries:
            continue
        entries = readable_custom_text(entries)
        key = json.dumps(name, ensure_ascii=False) + ":"
        slot_size = len(key.encode("utf-8")) + len("null") + bool(slots)
        if slot_size > remaining:
            continue
        slots.append((key, entries))
        remaining -= slot_size
        if len(slots) == _MAX_FIELDS:
            break

    # Reserve the names first so an earlier long value cannot hide a later omitted field.
    encoded: list[str] = []
    for key, entries in slots:
        value = "null"
        if sum(map(len, entries)) <= remaining + len(value):
            candidate = json.dumps(entries, ensure_ascii=False, separators=(",", ":"))
            extra_bytes = len(candidate.encode("utf-8")) - len(value)
            if extra_bytes <= remaining:
                value = candidate
                remaining -= extra_bytes
        encoded.append(key + value)
    return "{" + ",".join(encoded) + "}"


def store_custom_tag_snapshots(session: Session, snapshots: Iterable[CustomTagSnapshot]) -> None:
    """Store inspected text for exact inventory identities in bounded writer batches."""
    for batch in batched(snapshots, _BATCH):
        statement = insert(CUSTOM_TAG_VALUES).values(
            [
                {
                    "inventory_record_id": snapshot.inventory_id,
                    "normalized_path": snapshot.normalized_path,
                    "size_bytes": snapshot.size_bytes,
                    "modified_time_ns": snapshot.modified_time_ns,
                    "document": _document(snapshot.values),
                }
                for snapshot in batch
            ]
        )
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[CUSTOM_TAG_VALUES.c.inventory_record_id],
                set_={
                    "normalized_path": statement.excluded.normalized_path,
                    "size_bytes": statement.excluded.size_bytes,
                    "modified_time_ns": statement.excluded.modified_time_ns,
                    "document": statement.excluded.document,
                },
            )
        )


def decode_custom_tag_document(document: str | None) -> dict[str, TagValue | None]:
    if document is None:
        return {}
    raw = json.loads(document)
    values: dict[str, TagValue | None] = {}
    for name, entries in raw.items():
        if entries is None:
            values[name] = None
        elif isinstance(entries, list) and all(isinstance(value, str) for value in entries):
            values[name] = tuple(entries)
    return values


def read_custom_tag_snapshots(
    session: Session, inventory_ids: Sequence[int]
) -> dict[int, CustomTagSnapshot]:
    """Read only current snapshots. Callers also match identity against their page rows."""
    columns = CUSTOM_TAG_VALUES.c
    output: dict[int, CustomTagSnapshot] = {}
    for batch in batched(dict.fromkeys(inventory_ids), _BATCH):
        rows = session.execute(
            select(CUSTOM_TAG_VALUES)
            .join(InventoryRecordModel, custom_tag_identity_match())
            .where(columns.inventory_record_id.in_(batch))
        )
        for inventory_id, normalized_path, size_bytes, modified_time_ns, document in rows:
            values = decode_custom_tag_document(document)
            output[inventory_id] = CustomTagSnapshot(
                inventory_id,
                normalized_path,
                size_bytes,
                modified_time_ns,
                {name: entries for name, entries in values.items() if entries is not None},
                tuple(name for name, entries in values.items() if entries is None),
            )
    return output
