"""Expiring M3U previews and separate one-use confirmations to keep unfinished lists."""

from __future__ import annotations

import hashlib
import json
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
        source = hashlib.sha256(key.encode()).hexdigest()
        now = int(time())
        with self.factory.begin() as session:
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
        return identifier

    def get(self, identifier: str) -> dict[str, Any]:
        with self.factory() as session:
            document = session.scalar(
                text("""
                    SELECT report_document FROM plex_m3u_previews
                    WHERE preview_id=:id AND expires_at > :now
                """),
                {"id": identifier, "now": int(time())},
            )
        if not isinstance(document, str) or _identifier(identifier[:32], document) != identifier:
            raise ValueError(_STALE)
        report: dict[str, Any] = json.loads(document)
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
