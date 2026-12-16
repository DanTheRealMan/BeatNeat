"""Cover-only retries of reviewed covers Full Auto could not obtain (0.7.69).

When a reviewed cover (``artwork_choices``) cannot be fetched or matched at the write, Full Auto
writes the approved album and tags and leaves the cover for a later cover-only write instead of
deferring the album change (deferred album changes had to be finished by hand). Each
pending retry names the file as written, the reviewed choice, the Review candidate it was
approved under and why the cover failed; ``artwork.cover_retries.*`` lists, previews, runs and
dismisses them.

The list is one versioned JSON document in ``app_settings`` (key
``reviewed-cover-retries-v1``), like the processing checkpoint: no schema migration. It holds no
authority of its own: a retry runs only through the confirmed ``artwork.embed`` path of the file
as it is then (exact scope, its own backup, verification, journal and Undo).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from beatneat.db.models import AppSettingModel
from beatneat.db.repositories import normalize_path

REVIEWED_COVER_RETRIES_KEY = "reviewed-cover-retries-v1"
_MAX_RETRIES = 10_000
_MAX_TEXT = 2_000


@dataclass(frozen=True, slots=True)
class CoverRetry:
    """One pending cover-only retry of a reviewed cover."""

    path: str
    choice: dict[str, Any]
    candidate_id: str | None
    reason: str
    message: str
    created_at: str
    updated_at: str
    source_path: str | None = None
    album: str | None = None
    attempts: int = 0
    last_error: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def document(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "source_path": self.source_path,
            "choice": dict(self.choice),
            "candidate_id": self.candidate_id,
            "album": self.album,
            "reason": self.reason,
            "message": self.message,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "attempts": self.attempts,
            "last_error": self.last_error,
            "details": dict(self.details),
        }

    @classmethod
    def from_document(cls, value: Mapping[str, Any]) -> CoverRetry | None:
        path = value.get("path")
        choice = value.get("choice")
        if not isinstance(path, str) or not path or not isinstance(choice, dict):
            return None
        attempts = value.get("attempts", 0)
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
            attempts = 0
        details = value.get("details")
        return cls(
            path=path,
            choice=dict(choice),
            candidate_id=_optional_text(value.get("candidate_id")),
            reason=_optional_text(value.get("reason")) or "provider_error",
            message=_optional_text(value.get("message")) or "",
            created_at=_optional_text(value.get("created_at")) or "",
            updated_at=_optional_text(value.get("updated_at")) or "",
            source_path=_optional_text(value.get("source_path")),
            album=_optional_text(value.get("album")),
            attempts=attempts,
            last_error=_optional_text(value.get("last_error")),
            details=dict(details) if isinstance(details, dict) else {},
        )


class ReviewedCoverRetryRepository:
    """The pending cover-only retries, read and written inside the caller's session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def pending(self) -> list[CoverRetry]:
        model = self._session.get(AppSettingModel, REVIEWED_COVER_RETRIES_KEY)
        if model is None:
            return []
        try:
            raw = json.loads(model.value)
        except (TypeError, ValueError):
            return []
        if not isinstance(raw, dict) or raw.get("schema_version") != 1:
            return []
        items = raw.get("items")
        retries = [
            retry
            for value in (items if isinstance(items, list) else [])
            if isinstance(value, dict) and (retry := CoverRetry.from_document(value)) is not None
        ]
        return retries

    def get(self, path: Path | str) -> CoverRetry | None:
        key = normalize_path(Path(path))
        return next(
            (retry for retry in self.pending() if normalize_path(Path(retry.path)) == key), None
        )

    def record(
        self,
        *,
        path: Path | str,
        choice: Mapping[str, Any],
        candidate_id: str | None,
        reason: str,
        message: str,
        source_path: Path | str | None = None,
        album: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> CoverRetry:
        """Add (or refresh) the pending retry of one file; the newest replaces an older one."""

        now = datetime.now(UTC).isoformat()
        key = normalize_path(Path(path))
        source_key = None if source_path is None else normalize_path(Path(source_path))
        retries = self.pending()
        previous = next(
            (retry for retry in retries if normalize_path(Path(retry.path)) in {key, source_key}),
            None,
        )
        kept = [
            retry for retry in retries if normalize_path(Path(retry.path)) not in {key, source_key}
        ]
        retry = CoverRetry(
            path=str(path),
            source_path=None if source_path is None else str(source_path),
            choice={**dict(choice), "path": str(path)},
            candidate_id=candidate_id,
            album=album,
            reason=reason,
            message=message[:_MAX_TEXT],
            created_at=previous.created_at if previous is not None else now,
            updated_at=now,
            attempts=0 if previous is None else previous.attempts,
            last_error=None if previous is None else previous.last_error,
            details=dict(details or {}),
        )
        kept.append(retry)
        self._save(kept[-_MAX_RETRIES:])
        return retry

    def mark_failed(self, path: Path | str, error: str) -> CoverRetry | None:
        """Count one failed attempt of a pending retry and keep why."""

        key = normalize_path(Path(path))
        retries = self.pending()
        updated: CoverRetry | None = None
        result: list[CoverRetry] = []
        for retry in retries:
            if normalize_path(Path(retry.path)) == key:
                retry = CoverRetry(
                    path=retry.path,
                    source_path=retry.source_path,
                    choice=retry.choice,
                    candidate_id=retry.candidate_id,
                    album=retry.album,
                    reason=retry.reason,
                    message=retry.message,
                    created_at=retry.created_at,
                    updated_at=datetime.now(UTC).isoformat(),
                    attempts=retry.attempts + 1,
                    last_error=error[:_MAX_TEXT],
                    details=retry.details,
                )
                updated = retry
            result.append(retry)
        if updated is not None:
            self._save(result)
        return updated

    def remove(self, paths: Iterable[Path | str]) -> int:
        keys = {normalize_path(Path(path)) for path in paths}
        retries = self.pending()
        kept = [retry for retry in retries if normalize_path(Path(retry.path)) not in keys]
        if len(kept) != len(retries):
            self._save(kept)
        return len(retries) - len(kept)

    def _save(self, retries: list[CoverRetry]) -> None:
        now = datetime.now(UTC)
        model = self._session.get(AppSettingModel, REVIEWED_COVER_RETRIES_KEY)
        if model is None:
            model = AppSettingModel(key=REVIEWED_COVER_RETRIES_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {"schema_version": 1, "items": [retry.document() for retry in retries]},
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        model.updated_at = now


def _optional_text(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value[:_MAX_TEXT]


__all__ = ["REVIEWED_COVER_RETRIES_KEY", "CoverRetry", "ReviewedCoverRetryRepository"]
