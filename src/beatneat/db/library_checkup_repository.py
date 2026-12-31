"""Persist completed Library check-up counts in isolated, disposable settings rows."""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from beatneat.db.models import AppSettingModel
from beatneat.db.ui_state_repository import ToolAuditRecord, audit_revision

_PREFIX = "library-checkup-v1-"
RANGE_BITS = 10
RANGE_SIZE = 1 << RANGE_BITS
# When changes span many ranges, one grouped read has lower cost than many seeks.
MAX_RANGES_TO_REFRESH = 32


@dataclass(frozen=True, slots=True)
class CheckupGeneration:
    generation: int
    scope_generation: int


@dataclass(frozen=True, slots=True)
class CheckupRecord:
    generation: int
    audit: ToolAuditRecord
    scope: str = ""
    # 0.9.10: the files' clock when it was counted.
    files: int = 0


@dataclass(frozen=True, slots=True)
class CheckupFileClock:
    generation: int
    changed_at: datetime | None
    checked_generation: int | None
    checked_scope_generation: int | None
    checked_at: datetime | None
    checks: int
    scope_tracks: int
    elapsed_seconds: int


def _date(raw: str | None) -> datetime | None:
    return None if raw is None else datetime.fromisoformat(raw)


class CheckupRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self, keys: Collection[str]) -> dict[str, CheckupRecord]:
        result: dict[str, CheckupRecord] = {}
        model = AppSettingModel
        for key, value, checked_at in self._session.execute(
            select(model.key, model.value, model.updated_at).where(
                model.key.in_([_PREFIX + key for key in keys])
            )
        ):
            try:
                raw = json.loads(value)
                generation, found, summary = raw["generation"], raw["found"], raw["summary"]
                unread, never = raw.get("unread", 0), raw.get("never", 0)
                files = raw.get("files", 0)
            except (TypeError, KeyError, json.JSONDecodeError):
                continue
            if (
                type(generation) is int
                and type(found) is int
                and found >= 0
                and type(unread) is int
                and unread >= 0
                and type(never) is int
                and never >= 0
                and type(files) is int
                and isinstance(summary, str)
            ):
                result[key.removeprefix(_PREFIX)] = CheckupRecord(
                    generation,
                    ToolAuditRecord(
                        checked_at.replace(tzinfo=UTC),
                        found,
                        summary,
                        audit_revision(raw.get("revision")),
                        unread,
                        never=never,
                    ),
                    raw.get("scope") if isinstance(raw.get("scope"), str) else "",
                    files,
                )
        return result

    def save(self, key: str, record: CheckupRecord) -> None:
        model = AppSettingModel
        write = insert(model).values(
            key=_PREFIX + key,
            value=json.dumps(
                {
                    "generation": record.generation,
                    "found": record.audit.found,
                    "summary": record.audit.summary,
                    "scope": record.scope,
                    "files": record.files,
                    "revision": uuid4().hex,
                    **({"unread": record.audit.unread} if record.audit.unread else {}),
                    **({"never": record.audit.never} if record.audit.never else {}),
                }
            ),
            updated_at=record.audit.at,
        )
        self._session.execute(
            write.on_conflict_do_update(
                index_elements=[model.key],
                set_={"value": write.excluded.value, "updated_at": write.excluded.updated_at},
            )
        )

    def forget(self, key: str) -> None:
        """Drop a check's result: it counts as never run again."""

        self._session.execute(delete(AppSettingModel).where(AppSettingModel.key == _PREFIX + key))

    def generations(self) -> dict[str, CheckupGeneration]:
        return {
            str(tool): CheckupGeneration(int(generation), int(scope))
            for tool, generation, scope in self._session.execute(
                text("SELECT tool, generation, scope_generation FROM library_checkup_generations")
            )
        }

    def file_clock(self) -> CheckupFileClock:
        row = self._session.execute(
            text(
                "SELECT generation, changed_at, checked_generation, checked_scope_generation, "
                "checked_at, checks, scope_tracks, elapsed_seconds "
                "FROM library_checkup_file_clock WHERE singleton = 1"
            )
        ).one()
        return CheckupFileClock(
            int(row.generation),
            _date(row.changed_at),
            row.checked_generation,
            row.checked_scope_generation,
            _date(row.checked_at),
            int(row.checks),
            int(row.scope_tracks),
            int(row.elapsed_seconds),
        )

    def changed_files(self, checked_generation: int) -> int:
        return int(
            self._session.execute(
                text(
                    "SELECT count(*) FROM library_checkup_changed_files "
                    "WHERE generation > :generation"
                ),
                {"generation": checked_generation},
            ).scalar_one()
        )

    def complete_checkup(
        self,
        *,
        generation: int,
        scope_generation: int,
        checked_at: datetime,
        checks: int,
        scope_tracks: int,
        elapsed_seconds: int,
    ) -> None:
        # An earlier overlapping run cannot replace a checkpoint covering newer observations.
        saved = self._session.execute(
            text(
                "UPDATE library_checkup_file_clock SET checked_generation = :generation, "
                "checked_scope_generation = :scope_generation, checked_at = :checked_at, "
                "checks = :checks, scope_tracks = :scope_tracks, elapsed_seconds = :elapsed "
                "WHERE singleton = 1 AND "
                "(checked_generation IS NULL OR checked_generation < :generation "
                "OR (checked_generation = :generation AND "
                "checked_scope_generation <= :scope_generation)) "
                "RETURNING checked_generation"
            ),
            {
                "generation": generation,
                "scope_generation": scope_generation,
                "checked_at": checked_at.isoformat(),
                "checks": checks,
                "scope_tracks": scope_tracks,
                "elapsed": elapsed_seconds,
            },
        ).scalar_one_or_none()
        if saved is not None:
            self._session.execute(
                text("DELETE FROM library_checkup_changed_files WHERE generation <= :generation"),
                {"generation": generation},
            )

    def dirty_ranges(self, tool: str) -> dict[int, int]:
        return {
            int(partition): int(found)
            for partition, found in self._session.execute(
                text(
                    "SELECT partition, found FROM library_checkup_ranges "
                    "WHERE tool = :tool AND dirty = 1 ORDER BY partition LIMIT :limit"
                ),
                {"tool": tool, "limit": MAX_RANGES_TO_REFRESH + 1},
            )
        }

    def changed_ranges(self, tool: str, since: int) -> dict[int, int]:
        """0.9.10: like :meth:`dirty_ranges`, the ranges of the files that changed after the files'
        clock said ``since``. A file that got another place or another genre can come under a check
        or leave it, and only the clock of the files says so."""

        return {
            int(partition): int(found or 0)
            for partition, found in self._session.execute(
                text(
                    "SELECT moved.part, counted.found FROM (SELECT DISTINCT inventory_id >> :bits "
                    "AS part FROM library_checkup_changed_files WHERE generation > :since "
                    "LIMIT :limit) AS moved LEFT JOIN library_checkup_ranges AS counted "
                    "ON counted.tool = :tool AND counted.partition = moved.part"
                ),
                {
                    "bits": RANGE_BITS,
                    "since": since,
                    "limit": MAX_RANGES_TO_REFRESH + 1,
                    "tool": tool,
                },
            )
        }

    def save_ranges(self, tool: str, counts: dict[int, int], *, full: bool) -> None:
        if full:
            self._session.execute(
                text("DELETE FROM library_checkup_ranges WHERE tool = :tool"), {"tool": tool}
            )
        else:
            empty = [
                {"tool": tool, "partition": partition}
                for partition, found in counts.items()
                if not found
            ]
            if empty:
                self._session.execute(
                    text(
                        "DELETE FROM library_checkup_ranges "
                        "WHERE tool = :tool AND partition = :partition"
                    ),
                    empty,
                )

        nonempty = [
            {"tool": tool, "partition": partition, "found": found}
            for partition, found in counts.items()
            if found
        ]
        if nonempty:
            self._session.execute(
                text(
                    "INSERT INTO library_checkup_ranges (tool, partition, found, dirty) "
                    "VALUES (:tool, :partition, :found, 0) "
                    "ON CONFLICT(tool, partition) DO UPDATE SET found = excluded.found, dirty = 0"
                ),
                nonempty,
            )
