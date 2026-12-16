"""One database's explicit decisions to keep exact pairs of copies apart."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.repositories import normalize_path

_FIELDS: Final = (
    "id, first_key, second_key, first_path, second_path, first_size, second_size, "
    "first_sha256, second_sha256, first_record_id, second_record_id, remembered_at"
)


@dataclass(frozen=True, slots=True)
class ExcludedCopy:
    path: str
    size_bytes: int
    sha256: str
    record_id: int | None = None

    @property
    def lookup_key(self) -> int | str:
        return self.record_id if self.record_id is not None else normalize_path(Path(self.path))

    @property
    def basis(self) -> Literal["inventory_audio", "exact_file"]:
        return "inventory_audio" if self.record_id is not None else "exact_file"

    @property
    def authority(self) -> tuple[object, ...]:
        if self.record_id is not None:
            return (self.basis, self.record_id, self.sha256)
        return (self.basis, self.lookup_key, self.size_bytes, self.sha256)


@dataclass(frozen=True, slots=True)
class ExcludedPair:
    id: str
    first: ExcludedCopy
    second: ExcludedCopy
    remembered_at: str

    def document(self) -> dict[str, object]:
        return {
            "id": self.id,
            "paths": [self.first.path, self.second.path],
            "bases": [self.first.basis, self.second.basis],
            "remembered_at": self.remembered_at,
        }


class DuplicateExclusionStore:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def remember(self, first: ExcludedCopy, second: ExcludedCopy) -> tuple[ExcludedPair, bool]:
        a, b = sorted((first, second), key=lambda item: normalize_path(Path(item.path)))
        a_key, b_key = normalize_path(Path(a.path)), normalize_path(Path(b.path))
        if a_key == b_key or a.lookup_key == b.lookup_key:
            raise ValueError("Choose two different copies to keep apart.")
        authority = sorted((a.authority, b.authority), key=json.dumps)
        key = hashlib.sha256(json.dumps(authority).encode()).hexdigest()
        parameters = {
            "id": key,
            "first_key": a_key,
            "second_key": b_key,
            "first_path": a.path,
            "second_path": b.path,
            "first_size": a.size_bytes,
            "second_size": b.size_bytes,
            "first_sha256": a.sha256,
            "second_sha256": b.sha256,
            "first_record_id": a.record_id,
            "second_record_id": b.record_id,
            "remembered_at": datetime.now(UTC).isoformat(),
        }
        insert = text(
            f"INSERT INTO duplicate_exclusions ({_FIELDS}) "  # nosec B608 # fixed columns
            "VALUES (:id, :first_key, :second_key, :first_path, :second_path, "
            ":first_size, :second_size, :first_sha256, :second_sha256, "
            ":first_record_id, :second_record_id, :remembered_at) "
            "ON CONFLICT(id) DO NOTHING RETURNING id"
        )
        with self._factory.begin() as session:
            created = session.execute(insert, parameters).first() is not None
            row = session.execute(
                text(f"SELECT {_FIELDS} FROM duplicate_exclusions WHERE id = :id"),  # nosec B608
                {"id": key},
            ).one()
        return _pair(row._mapping), created

    def forget(self, key: str) -> bool:
        with self._factory.begin() as session:
            return (
                session.execute(
                    text("DELETE FROM duplicate_exclusions WHERE id = :id RETURNING id"),
                    {"id": key},
                ).first()
                is not None
            )

    def listing(self, *, limit: int, offset: int) -> tuple[tuple[ExcludedPair, ...], int]:
        with self._factory() as session:
            total = session.execute(text("SELECT count(*) FROM duplicate_exclusions")).scalar_one()
            rows = session.execute(
                text(
                    f"SELECT {_FIELDS} FROM duplicate_exclusions "  # nosec B608 # fixed columns
                    "ORDER BY remembered_at DESC, id LIMIT :limit OFFSET :offset"
                ),
                {"limit": limit, "offset": offset},
            ).mappings()
            return tuple(_pair(row) for row in rows), int(total)

    def snapshot(self) -> tuple[ExcludedPair, ...]:
        with self._factory() as session:
            rows = session.execute(
                text(f"SELECT {_FIELDS} FROM duplicate_exclusions ORDER BY id")  # nosec B608
            ).mappings()
            return tuple(_pair(row) for row in rows)


def _pair(row: Any) -> ExcludedPair:
    return ExcludedPair(
        row["id"],
        ExcludedCopy(
            row["first_path"], row["first_size"], row["first_sha256"], row["first_record_id"]
        ),
        ExcludedCopy(
            row["second_path"], row["second_size"], row["second_sha256"], row["second_record_id"]
        ),
        row["remembered_at"],
    )
