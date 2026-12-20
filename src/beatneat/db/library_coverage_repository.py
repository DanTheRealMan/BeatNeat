"""Which library roots a completed scan covered, and under which scan rules (0.7.88 part A).

One versioned JSON document in ``app_settings`` (key ``library-scan-coverage-v1``), so no
migration is needed: per scanned root (by normalized path) the rules signature
(``application.library_coverage.ScanRules``), whether the scan was recursive, its scan job and
when it completed. ``application.library_coverage.rescan_status`` compares it with the saved
roots and the current rules: a release that adds a format (or changes the discovery rules) makes
every root's record stale, so the roots are reported as needing a rescan until one runs.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy.orm import Session

from beatneat.db.models import AppSettingModel

LIBRARY_SCAN_COVERAGE_KEY: Final = "library-scan-coverage-v1"
# The newest entries kept (a scan of a subfolder records the subfolder too).
MAX_COVERED_ROOTS: Final = 2_000


@dataclass(frozen=True, slots=True)
class CoveredRoot:
    """One root a completed scan walked whole, and the rules it walked by."""

    path: str
    normalized_path: str
    recursive: bool
    rules_signature: str
    rules_version: int
    job_id: str | None
    completed_at: datetime

    def document(self) -> dict[str, object]:
        return {
            "path": self.path,
            "normalized_path": self.normalized_path,
            "recursive": self.recursive,
            "rules_signature": self.rules_signature,
            "rules_version": self.rules_version,
            "job_id": self.job_id,
            "completed_at": self.completed_at.isoformat(),
        }


class LibraryCoverageRepository:
    """Read and update the covered-roots document (read failures read as empty)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> dict[str, CoveredRoot]:
        model = self._session.get(AppSettingModel, LIBRARY_SCAN_COVERAGE_KEY)
        if model is None:
            return {}
        try:
            raw = json.loads(model.value)
        except (TypeError, ValueError):
            return {}
        if not isinstance(raw, dict) or raw.get("schema_version") != 1:
            return {}
        found: dict[str, CoveredRoot] = {}
        for item in raw.get("roots") or []:
            entry = _entry(item)
            if entry is not None:
                found[entry.normalized_path] = entry
        return found

    def record(self, entries: Iterable[CoveredRoot]) -> None:
        current = self.load()
        for entry in entries:
            current[entry.normalized_path] = entry
        kept = sorted(current.values(), key=lambda item: item.completed_at, reverse=True)
        kept = kept[:MAX_COVERED_ROOTS]
        model = self._session.get(AppSettingModel, LIBRARY_SCAN_COVERAGE_KEY)
        if model is None:
            model = AppSettingModel(key=LIBRARY_SCAN_COVERAGE_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {
                "schema_version": 1,
                "roots": [item.document() for item in sorted(kept, key=lambda e: e.path)],
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        model.updated_at = datetime.now(UTC)


def _entry(item: object) -> CoveredRoot | None:
    if not isinstance(item, dict):
        return None
    try:
        completed = datetime.fromisoformat(str(item["completed_at"]))
        path = item["path"]
        normalized = item["normalized_path"]
        recursive = item["recursive"]
        signature = item["rules_signature"]
        version = item["rules_version"]
        job_id = item.get("job_id")
    except (KeyError, TypeError, ValueError):
        return None
    if (
        not isinstance(path, str)
        or not isinstance(normalized, str)
        or not isinstance(recursive, bool)
        or not isinstance(signature, str)
        or isinstance(version, bool)
        or not isinstance(version, int)
        or (job_id is not None and not isinstance(job_id, str))
    ):
        return None
    if completed.tzinfo is None:
        completed = completed.replace(tzinfo=UTC)
    return CoveredRoot(
        path=path,
        normalized_path=normalized,
        recursive=recursive,
        rules_signature=signature,
        rules_version=version,
        job_id=job_id,
        completed_at=completed.astimezone(UTC),
    )


__all__ = [
    "LIBRARY_SCAN_COVERAGE_KEY",
    "MAX_COVERED_ROOTS",
    "CoveredRoot",
    "LibraryCoverageRepository",
]
