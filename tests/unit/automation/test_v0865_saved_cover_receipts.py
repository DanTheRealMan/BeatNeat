"""0.8.65: a cover that is already in its file is settled from its own write's receipt.

A cover write can finish and the record that it did be lost: the app stops right after it, or the
database is busy. The cover is then in the file and still reads as waiting. Every later look
(Write them now, the start, an Undo) must find that write in the journal, settle the cover and
write nothing. The Apply's one Undo must still put the file back byte for byte.

The fixtures are the part's own (``test_v0865_saved_cover_server_writes``). Invented names only.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TXXX
from sqlalchemy import text
from tests.unit.automation.test_v0865_saved_cover_confirmations import _execute
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _IMAGE,
    _ORIGINAL,
    _PICTURE,
    _PNG,
    _apply_with_a_failed_cover,
    _apply_without_embedding,
    _approve_with_cover,
    _cover,
    _embedded_by,
    _waits,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat.application import saved_cover_writes
from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.application.saved_cover_writes import lost_cover_write, owed_saved_covers
from beatneat.application.saved_covers import keep_picture, save_approved_cover
from beatneat.automation.service import AutomationService
from beatneat.db.artwork_transaction_repository import (
    _APPLY_UNDOS_SQL,
    _PROPOSAL_APPLIES_SQL,
    ArtworkTransactionEventStore,
)
from beatneat.db.engine import create_database


def _lose_settlement(*_arguments: object, **_keywords: object) -> bool:
    raise OSError("an invented busy database")


def _writes(service: AutomationService) -> list[str]:  # noqa: F811
    events = ArtworkTransactionEventStore(service.session_factory).list_recent()
    return [event.operation_id for event in events]


def _write_them_now(service: AutomationService) -> dict[str, Any]:  # noqa: F811
    preview = service.invoke("review.saved_covers.preview", {})
    assert preview["offered"] is True, preview
    return dict(
        service.invoke(
            "review.saved_covers.execute", {"confirmation_id": preview["confirmation_id"]}
        )
    )


def _lost(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> tuple[str, str, Path]:
    """A cover written with its record lost: by the Apply that listed it, by the catch-up of a
    confirmed one, or by Write them now. Returns its decision, its Apply and its file."""

    if route == "apply":
        decision_id = _approve_with_cover(service, seeded)
        with monkeypatch.context() as simulation:
            simulation.setattr(saved_cover_writes, "settle_embedded", _lose_settlement)
            target = Path(_execute(service, seeded)["target_path"])
    else:
        decision_id, target = (
            _apply_with_a_failed_cover(service, seeded, monkeypatch)
            if route == "catch-up"
            else _apply_without_embedding(service, seeded)
        )
        with monkeypatch.context() as simulation:
            simulation.setattr(saved_cover_writes, "settle_embedded", _lose_settlement)
            if route == "catch-up":
                service.invoke("review.saved_covers.catch_up", {})
            else:
                _write_them_now(service)
    with service.session_factory() as session:
        (owed,) = owed_saved_covers(session)
    assert owed.sealed is (route != "write them now")
    assert _cover(target) == _PNG and _waits(service, decision_id)  # written, not recorded
    return decision_id, str(owed.apply_operation_id), target


_ROUTES = ("apply", "catch-up", "write them now")


@pytest.mark.parametrize("route", _ROUTES)
def test_write_them_now_settles_a_cover_already_written_sealed_or_not(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> None:
    decision_id, _apply, target = _lost(service, seeded, monkeypatch, route)
    written, data = _writes(service), target.read_bytes()

    result = _write_them_now(service)

    assert result["failed_count"] == 0
    assert _writes(service) == written and target.read_bytes() == data
    assert _embedded_by(service, decision_id) == result["embedded"][0]["operation_id"]
    assert service.invoke("review.saved_covers.preview", {})["owed_count"] == 0


@pytest.mark.parametrize("route", _ROUTES)
def test_the_applys_one_undo_restores_the_file_while_the_covers_record_is_lost(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> None:
    """Nobody looked at the waiting covers in between: the Undo finds the cover's write itself."""

    before = seeded.source_path.read_bytes()
    _decision, apply_operation, _target = _lost(service, seeded, monkeypatch, route)

    undone = service.invoke("review.undo", {"operation_id": apply_operation})

    assert seeded.source_path.read_bytes() == before
    assert len(undone["saved_covers_undone"]) == 1
    assert service.invoke("review.saved_covers.preview", {})["owed_count"] == 0


def test_a_lost_record_is_logged_and_the_next_start_settles_it_without_a_write(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger=saved_cover_writes.__name__):
        decision_id, _apply, target = _lost(service, seeded, monkeypatch, "write them now")
    (record,) = [item for item in caplog.records if item.name == saved_cover_writes.__name__]
    assert "could not be recorded" in record.getMessage() and record.exc_info is not None
    written, data = _writes(service), target.read_bytes()
    monkeypatch.setattr(service, "_writes_accepted_for_runs", lambda: True)

    assert service.start_saved_cover_catch_up() is None  # nothing left to write: no run

    assert not _waits(service, decision_id) and _embedded_by(service, decision_id) in written
    assert _writes(service) == written and target.read_bytes() == data


def test_a_file_changed_since_that_still_has_the_cover_does_not_get_it_twice(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another program changed a tag after the cover was written, and the file was scanned."""

    decision_id, _apply, target = _lost(service, seeded, monkeypatch, "write them now")
    tags = ID3(target)
    tags.add(TXXX(encoding=3, desc="Invented note", text=["changed elsewhere"]))
    tags.save(target)
    service.scan(selected_files=[target])
    written, data = _writes(service), target.read_bytes()

    _write_them_now(service)

    assert _writes(service) == written and target.read_bytes() == data
    assert not _waits(service, decision_id)


def test_another_picture_saved_since_is_written_not_settled_from_the_earlier_write(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same address, other bytes, saved after the lost write: that write was not its own."""

    _decision, _apply, target = _lost(service, seeded, monkeypatch, "write them now")
    other = replace(_PICTURE, data=_PNG + b"\x00")
    keep_picture(reviewed_cover_store_for(service.paths.data_dir), _IMAGE, other)
    with service.session_factory.begin() as session:
        newer = save_approved_cover(
            session,
            path=target,
            candidate_id=seeded.candidate_id,
            image=_IMAGE,
            payload=other,
        )
    with service.session_factory() as session:
        (owed,) = owed_saved_covers(session)

    assert owed.decision_id == newer
    assert lost_cover_write(service.session_factory, owed) is None


def test_a_cover_write_that_was_undone_never_settles_its_cover(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision_id, _apply, target = _lost(service, seeded, monkeypatch, "write them now")
    service.invoke("artwork.undo", {"operation_id": _writes(service)[0]})
    assert _cover(target) == _ORIGINAL
    with service.session_factory() as session:
        (owed,) = owed_saved_covers(session)

    assert lost_cover_write(service.session_factory, owed) is None
    _write_them_now(service)
    assert _cover(target) == _PNG and not _waits(service, decision_id)


def test_the_receipt_lookup_reads_only_its_proposals_writes(tmp_path: Path) -> None:
    """Both statements go through their indexes, whatever SQLite's row counts say."""

    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        with engine.connect() as connection:
            plans = {
                name: " | ".join(
                    str(row[3])
                    for row in connection.execute(text("EXPLAIN QUERY PLAN " + sql), values)
                )
                for name, sql, values in (
                    ("writes", _PROPOSAL_APPLIES_SQL, {"candidate": "synthetic"}),
                    ("undos", _APPLY_UNDOS_SQL, {"operation": "0" * 32}),
                )
            }
    finally:
        engine.dispose()
    assert "SEARCH consent USING" in plans["writes"] and "SCAN" not in plans["writes"], plans
    assert "uq_artwork_apply_review_decision_id (review_decision_id=?)" in plans["writes"], plans
    assert "ix_artwork_event_undo_parent (parent_operation_id=?)" in plans["undos"], plans
