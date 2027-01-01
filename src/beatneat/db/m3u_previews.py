"""Expiring playlist previews: M3U files, one-use confirmations to keep unfinished lists, and
arranged playlists (0.9.11)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from time import time
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path

_STALE = "This playlist preview was replaced, used or expired. Preview the file again."


def _encode(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _identifier(nonce: str, encoded: str) -> str:
    return nonce + "." + hashlib.sha256((nonce + encoded).encode()).hexdigest()


def _save(factory: SessionFactory, key: str, identifier: str, document: str) -> None:
    """Keep the preview for an hour, instead of the last one of ``key``."""

    source = hashlib.sha256(key.encode()).hexdigest()
    now = int(time())
    with factory.begin() as session:
        session.execute(
            text("DELETE FROM plex_m3u_previews WHERE expires_at <= :now"), {"now": now}
        )
        session.execute(
            text("""
                INSERT INTO plex_m3u_previews
                    (source_key, preview_id, expires_at, report_document)
                VALUES (:source, :id, :expires, :document)
                ON CONFLICT (source_key) DO UPDATE SET
                    preview_id=excluded.preview_id, expires_at=excluded.expires_at,
                    report_document=excluded.report_document
            """),
            {"source": source, "id": identifier, "expires": now + 3600, "document": document},
        )


def _saved(factory: SessionFactory, identifier: str) -> dict[str, Any] | None:
    """None: replaced, used or expired."""

    with factory() as session:
        document = session.scalar(
            text("""
                SELECT report_document FROM plex_m3u_previews
                WHERE preview_id=:id AND expires_at > :now
            """),
            {"id": identifier, "now": int(time())},
        )
    if not isinstance(document, str) or _identifier(identifier[:32], document) != identifier:
        return None
    report: dict[str, Any] = json.loads(document)
    return report


class M3uPreviews:
    def __init__(self, factory: SessionFactory) -> None:
        self.factory = factory

    def issue(self, report: dict[str, Any]) -> str:
        document = _encode(report)
        if len(document.encode()) > 32 * 1024 * 1024:
            raise ValueError("The full preview exceeds 32 MB. Choose a smaller playlist.")
        identifier = _identifier(uuid4().hex, document)
        # NUL cannot occur in a file path. Keeping a playlist replaces only
        # the previous keep confirmation for this exact change.
        key = (
            "keep\0" + report["change_id"]
            if report.get("action") == "keep"
            else normalize_path(report["path"])
        )
        _save(self.factory, key, identifier, document)
        return identifier

    def get(self, identifier: str) -> dict[str, Any]:
        report = _saved(self.factory, identifier)
        if report is None:
            raise ValueError(_STALE)
        if "action" in report:
            raise ValueError("This confirmation is for keeping a playlist, not creating one.")
        return report

    @staticmethod
    def consume(session: Session, identifier: str, checked: dict[str, Any]) -> None:
        """Consume the exact rebuilt document inside the journal transaction."""
        document = _encode(checked)
        if checked["status"] != "ready" or _identifier(identifier[:32], document) != identifier:
            raise ValueError("The playlist changed. Preview the file again.")
        claimed = session.execute(
            text("""
                DELETE FROM plex_m3u_previews
                WHERE preview_id=:id AND expires_at > :now AND report_document=:report
                RETURNING preview_id
            """),
            {"id": identifier, "now": int(time()), "report": document},
        ).scalar_one_or_none()
        if claimed is None:
            raise ValueError(_STALE)


class SavedArrangements:
    """The confirmations of the Playlists page, one per playlist. An ID begins with the ID that
    the change will have in its writer's journal. ``action``: what it confirms (``arrange``, or
    ``export`` for a file for another program); one never passes for the other."""

    _STALE = "This preview was replaced, used or expired. Preview the playlist again."

    def __init__(self, factory: SessionFactory, action: str = "arrange") -> None:
        self.factory, self.action = factory, action

    def issue(self, key: str, document: Callable[[str], dict[str, Any]]) -> str:
        change_id = uuid4().hex
        encoded = _encode({"action": self.action, **document(change_id)})
        if len(encoded.encode()) > 32 * 1024 * 1024:
            raise ValueError("The full preview exceeds 32 MB. Choose a smaller playlist.")
        identifier = _identifier(change_id, encoded)
        _save(self.factory, key, identifier, encoded)
        return identifier

    def get(self, confirmation_id: str) -> dict[str, Any]:
        report = _saved(self.factory, confirmation_id)
        if report is None or report.get("action") != self.action:
            raise ValueError(self._STALE)
        return report

    def claim(self, confirmation_id: str) -> Callable[[Session], None]:
        """Uses it up in the transaction of the change's first record."""

        def use(session: Session) -> None:
            claimed = session.execute(
                text("""
                    DELETE FROM plex_m3u_previews WHERE preview_id=:id AND expires_at > :now
                    RETURNING preview_id
                """),
                {"id": confirmation_id, "now": int(time())},
            ).scalar_one_or_none()
            if claimed is None:
                raise ValueError(self._STALE)

        return use
