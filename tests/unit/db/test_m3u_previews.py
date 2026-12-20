"""Expiring previews survive another process and are consumed with a journal write."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_repair_journal import PLAYLIST_RECIPE_SPEC, NewJournalEvent, RepairJournal


def test_preview_expiry_replacement_tampering_and_single_claim(tmp_path: Path) -> None:
    from beatneat.db.m3u_previews import M3uPreviews

    engine = create_database(tmp_path / "library.sqlite3")
    try:
        factory = create_session_factory(engine)
        store = M3uPreviews(factory)
        path = tmp_path / "Morning.m3u"
        document = {"path": str(path), "status": "ready", "entries": [{"line": 2}]}
        old = store.issue(document)
        current = store.issue(document)
        assert current != old
        with pytest.raises(ValueError):
            store.get(old)
        assert M3uPreviews(factory).get(current) == document
        with factory.begin() as session:
            session.execute(text("UPDATE plex_m3u_previews SET expires_at=1"))
        with pytest.raises(ValueError):
            store.get(current)
        tampered = store.issue(document)
        with factory.begin() as session:
            session.execute(text("UPDATE plex_m3u_previews SET report_document='{}'"))
        with pytest.raises(ValueError):
            store.get(tampered)
        valid = store.issue(document)
        journal = RepairJournal(factory, PLAYLIST_RECIPE_SPEC)
        identifier = valid[:32]
        event = NewJournalEvent(identifier, "STARTED", identifier, "a" * 64, "M3U")
        with pytest.raises(ValueError):
            journal.append(event, project=lambda session: store.consume(session, old, document))
        assert journal.entry(identifier) is None
        assert store.get(valid) == document
        journal.append(event, project=lambda session: store.consume(session, valid, document))
        with pytest.raises(ValueError):
            store.get(valid)
        with pytest.raises(ValueError), factory.begin() as session:
            store.consume(session, valid, document)
        assert journal.entry(identifier).state == "STARTED"
    finally:
        engine.dispose()
