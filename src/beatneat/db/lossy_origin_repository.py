"""Lossy-origin audit evidence bound to the scanned file snapshot."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import TableClause

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audio_quality import ANALYSIS_VERSION, QualityProfile
from beatneat.domain.lossy_origin import ORIGIN_LABELS, OriginAssessment

_UNAVAILABLE: Final = ("unavailable", "missing", "error")
_BATCH: Final = 350
_results = sa.table(
    "lossy_origin_results",
    sa.column("normalized_path", sa.Text),
    sa.column("size_bytes", sa.BigInteger),
    sa.column("modified_time_ns", sa.BigInteger),
    sa.column("analysis_version", sa.String),
    sa.column("sensitivity", sa.String),
    sa.column("verdict", sa.String),
    sa.column("confidence", sa.String),
    sa.column("cutoff_hz", sa.Float),
    sa.column("evidence", sa.Text),
    sa.column("profile_document", sa.Text),
)
_inventory = InventoryRecordModel
_available = _inventory.status.not_in(_UNAVAILABLE)
_current_result = sa.and_(
    _inventory.normalized_path == _results.c.normalized_path,
    _inventory.size_bytes == _results.c.size_bytes,
    _inventory.modified_time_ns == _results.c.modified_time_ns,
    _results.c.analysis_version == ANALYSIS_VERSION,
)
_current_results = sa.join(_inventory, _results, _current_result)


def origin_verdict_facts() -> tuple[TableClause, ColumnElement[bool], ColumnElement[str]]:
    """The cache and its current-snapshot join for the Analytics inventory scan."""

    return _results, sa.and_(_current_result, _available), _results.c.verdict


@dataclass(frozen=True, slots=True)
class OriginSource:
    path: str
    key: str
    size_bytes: int
    modified_time_ns: int
    sensitivity: str | None
    verdict: str | None

    @property
    def identity(self) -> tuple[int, int]:
        return self.size_bytes, self.modified_time_ns


class OriginRepository:
    def __init__(self, session: Session, scope: Sequence[ColumnElement[bool]] = ()) -> None:
        self._session = session
        self._scope = (_available, *scope)

    def sources(self, paths: Sequence[Path] | None) -> list[OriginSource]:
        table = _inventory
        statement = (
            sa.select(
                table.path,
                table.normalized_path,
                table.size_bytes,
                table.modified_time_ns,
                _results.c.sensitivity,
                _results.c.verdict,
            )
            .select_from(sa.outerjoin(table, _results, _current_result))
            .where(*self._scope)
        )
        if paths is None:
            return [
                OriginSource(*row)
                for row in self._session.execute(statement.order_by(table.normalized_path))
            ]
        keys = sorted({normalize_path(path) for path in paths})
        return [
            OriginSource(*row)
            for batch in batched(keys, _BATCH)
            for row in self._session.execute(
                statement.where(table.normalized_path.in_(batch)).order_by(table.normalized_path)
            )
        ]

    def profiles(self, identities: Sequence[tuple[str, int, int]]) -> dict[str, QualityProfile]:
        wanted = {normalize_path(Path(path)): (size, mtime) for path, size, mtime in identities}
        found: dict[str, QualityProfile] = {}
        statement = sa.select(
            _results.c.normalized_path,
            _results.c.size_bytes,
            _results.c.modified_time_ns,
            _results.c.profile_document,
        ).where(_results.c.analysis_version == ANALYSIS_VERSION)
        for batch in batched(wanted, _BATCH):
            for row in self._session.execute(
                statement.where(_results.c.normalized_path.in_(batch))
            ):
                if (row.size_bytes, row.modified_time_ns) == wanted[row.normalized_path]:
                    try:
                        profile = QualityProfile.from_document(json.loads(row.profile_document))
                    except (TypeError, ValueError):
                        continue
                    if profile.version == ANALYSIS_VERSION:
                        found[row.normalized_path] = profile
        return found

    def save(
        self,
        items: Sequence[tuple[OriginSource, QualityProfile, OriginAssessment]],
        *,
        sensitivity: str,
    ) -> set[str]:
        supplied = {
            column.name: sa.bindparam(f"source_{column.name}", type_=column.type)
            for column in _results.c
        }
        snapshot = sa.exists().where(
            _inventory.normalized_path == supplied["normalized_path"],
            _inventory.size_bytes == supplied["size_bytes"],
            _inventory.modified_time_ns == supplied["modified_time_ns"],
            *self._scope,
        )
        statement = insert(_results).from_select(
            list(supplied), sa.select(*supplied.values()).where(snapshot)
        )
        incoming = statement.excluded
        upsert = statement.on_conflict_do_update(
            index_elements=[_results.c.normalized_path],
            set_={name: incoming[name] for name in supplied if name != "normalized_path"},
        ).returning(_results.c.normalized_path)
        saved: set[str] = set()
        for source, profile, assessment in items:
            updated = self._session.scalar(
                upsert,
                {
                    "source_normalized_path": source.key,
                    "source_size_bytes": source.size_bytes,
                    "source_modified_time_ns": source.modified_time_ns,
                    "source_analysis_version": profile.version,
                    "source_sensitivity": sensitivity,
                    "source_verdict": assessment.verdict,
                    "source_confidence": assessment.confidence,
                    "source_cutoff_hz": assessment.cutoff_hz,
                    "source_evidence": assessment.evidence,
                    "source_profile_document": json.dumps(
                        profile.document(), ensure_ascii=True, separators=(",", ":")
                    ),
                },
            )
            if updated is not None:
                saved.add(updated)
        return saved

    def page(
        self, *, limit: int, offset: int, flagged_only: bool
    ) -> tuple[list[dict[str, Any]], int]:
        where = list(self._scope)
        if flagged_only:
            where.append(_results.c.verdict.not_in(("genuine_lossless", "uncertain")))
        query = (
            sa.select(
                _inventory.path,
                _results.c.verdict,
                _results.c.confidence,
                _results.c.cutoff_hz,
                _results.c.evidence,
                _results.c.sensitivity,
            )
            .select_from(_current_results)
            .where(*where)
        )
        values = self._session.execute(
            query.order_by(_inventory.normalized_path).limit(limit).offset(offset)
        )
        items = [{**row._mapping, "label": ORIGIN_LABELS[row.verdict]} for row in values]
        total = self._session.scalar(
            sa.select(sa.func.count()).select_from(_current_results).where(*where)
        )
        return items, int(total or 0)
