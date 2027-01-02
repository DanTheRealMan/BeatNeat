"""One database's explicit decisions to keep exact pairs of copies apart."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy import inspect, text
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
    entry_id: str | None = None
    kept_mask: int = 3

    def document(self) -> dict[str, object]:
        return {
            "id": self.id,
            "paths": [self.first.path, self.second.path],
            "bases": [self.first.basis, self.second.basis],
            "remembered_at": self.remembered_at,
        }


def exclusion_id(first: ExcludedCopy, second: ExcludedCopy, entry: str | None = None) -> str:
    """The ID of a pair, whichever is named first."""

    authority = sorted((first.authority, second.authority), key=json.dumps)
    pair = hashlib.sha256(json.dumps(authority).encode()).hexdigest()
    return hashlib.sha256((entry + pair).encode()).hexdigest() if entry else pair


@dataclass(frozen=True, slots=True)
class ExclusionEntry:
    pairs: tuple[ExcludedPair, ...]

    def document(self) -> dict[str, object]:
        first = self.pairs[0]
        files: dict[str, ExcludedCopy] = {}
        kept: set[str] = set()
        for pair in self.pairs:
            for bit, copy in ((1, pair.first), (2, pair.second)):
                files[copy.path] = copy
                if pair.kept_mask & bit:
                    kept.add(copy.path)
        paths = sorted(files, key=str.casefold)
        return {
            "id": first.entry_id,
            "paths": paths,
            "bases": [files[path].basis for path in paths],
            "remembered_at": first.remembered_at,
            "kept_paths": [path for path in paths if path in kept],
        }


def _has_entries(session: Session) -> bool:
    # The original 0117 store is used during upgrades too.
    return any(
        c["name"] == "entry_id"
        for c in inspect(session.connection()).get_columns("duplicate_exclusions")
    )


def protects_copy(session: Session, record_id: int | None, normalized_path: str) -> bool:
    # Either side of a saved decision can be the last copy a person kept.

    return (
        session.scalar(
            text(
                "SELECT 1 FROM duplicate_exclusions WHERE first_record_id=:id "
                "OR second_record_id=:id "
                "OR first_key=:path OR second_key=:path LIMIT 1"
            ),
            {"id": record_id, "path": normalized_path},
        )
        is not None
    )


class DuplicateExclusionStore:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def remember(self, first: ExcludedCopy, second: ExcludedCopy) -> tuple[ExcludedPair, bool]:
        parameters = self._parameters(first, second, datetime.now(UTC).isoformat())
        return self._save_pair(parameters)

    @staticmethod
    def _parameters(first: ExcludedCopy, second: ExcludedCopy, when: str) -> dict[str, Any]:
        a, b = sorted((first, second), key=lambda item: normalize_path(Path(item.path)))
        a_key, b_key = normalize_path(Path(a.path)), normalize_path(Path(b.path))
        if a_key == b_key or a.lookup_key == b.lookup_key:
            raise ValueError("Choose two different copies to keep apart.")
        key = exclusion_id(a, b)
        return {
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
            "remembered_at": when,
        }

    def _save_pair(self, parameters: dict[str, Any]) -> tuple[ExcludedPair, bool]:
        key = parameters["id"]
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

    def remember_group(
        self, copies: Sequence[ExcludedCopy], kept: set[int | str]
    ) -> tuple[ExcludedPair | ExclusionEntry, bool]:
        keys = {copy.lookup_key for copy in copies}
        if (
            len(copies) < 2
            or len(keys) != len(copies)
            or not 1 <= len(kept) <= 30
            or not kept <= keys
        ):
            raise ValueError("Choose 2 to 30 different copies from one group.")
        if len(copies) == len(kept) == 2:
            return self.remember(*copies)
        # Separate decisions can overlap. Scope even identical pairs to their decision so
        # forgetting one cannot undo another. The digest survives a managed rename.
        identities = sorted(
            ((copy.authority, copy.lookup_key in kept) for copy in copies), key=json.dumps
        )
        entry = hashlib.sha256(json.dumps(identities).encode()).hexdigest()
        ordered = sorted(copies, key=lambda copy: normalize_path(Path(copy.path)))
        now = datetime.now(UTC).isoformat()
        rows = []
        for a, b in combinations(ordered, 2):
            mask = int(a.lookup_key in kept) + 2 * int(b.lookup_key in kept)
            if mask:
                row = self._parameters(a, b, now)
                row.update(
                    entry_id=entry,
                    kept_mask=mask,
                    id=exclusion_id(a, b, entry),
                )
                rows.append(row)
        with self._factory.begin() as session:
            inserted = session.connection().execute(
                text(
                    f"INSERT INTO duplicate_exclusions ({_FIELDS}, entry_id, kept_mask) "  # nosec B608
                    "VALUES (:id, :first_key, :second_key, :first_path, :second_path, "
                    ":first_size, :second_size, :first_sha256, :second_sha256, "
                    ":first_record_id, :second_record_id, :remembered_at, :entry_id, :kept_mask) "
                    "ON CONFLICT(id) DO NOTHING"
                ),
                rows,
            )
            saved = tuple(
                _pair(row)
                for row in session.execute(
                    text("SELECT * FROM duplicate_exclusions WHERE entry_id=:entry ORDER BY id"),
                    {"entry": entry},
                ).mappings()
            )
            if len(saved) != len(rows):
                raise ValueError("The saved copies changed. Check them again.")
            return ExclusionEntry(saved), bool(inserted.rowcount)

    def forget(self, key: str) -> bool:
        with self._factory.begin() as session:
            delete = (
                "DELETE FROM duplicate_exclusions WHERE entry_id=:id "
                "OR (entry_id IS NULL AND id=:id) RETURNING id"
                if _has_entries(session)
                else "DELETE FROM duplicate_exclusions WHERE id=:id RETURNING id"
            )
            return session.execute(text(delete), {"id": key}).first() is not None

    def listing(
        self, *, limit: int, offset: int
    ) -> tuple[tuple[ExcludedPair | ExclusionEntry, ...], int]:
        with self._factory() as session:
            entries_kept = _has_entries(session)
            key = "coalesce(entry_id,id)" if entries_kept else "id"
            # Each half finds its pairs through its own index.
            found = "SELECT d.*, decision, saved FROM page JOIN duplicate_exclusions d ON "
            pairs = (
                f"{found} d.entry_id=decision UNION ALL "
                f"{found} d.id=decision AND d.entry_id IS NULL"
                if entries_kept
                else f"{found} d.id=decision"
            )
            total = session.execute(
                text(f"SELECT count(DISTINCT {key}) FROM duplicate_exclusions")  # nosec B608
            ).scalar_one()
            rows = session.execute(
                text(
                    f"WITH page AS MATERIALIZED (SELECT {key} AS decision, "  # nosec B608
                    "max(remembered_at) AS saved "
                    f"FROM duplicate_exclusions GROUP BY {key} "
                    "ORDER BY saved DESC, decision LIMIT :limit OFFSET :offset) "
                    f"{pairs} ORDER BY saved DESC, decision, id"
                ),
                {"limit": limit, "offset": offset},
            ).mappings()
            entries: dict[str, list[ExcludedPair]] = {}
            for row in rows:
                entries.setdefault(row["decision"], []).append(_pair(row))
            return tuple(
                ExclusionEntry(tuple(group)) if group[0].entry_id else group[0]
                for group in entries.values()
            ), int(total)

    def snapshot(self) -> tuple[ExcludedPair, ...]:
        with self._factory() as session:
            rows = session.execute(
                text("SELECT * FROM duplicate_exclusions ORDER BY id")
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
        row.get("entry_id"),
        row.get("kept_mask", 3),
    )
