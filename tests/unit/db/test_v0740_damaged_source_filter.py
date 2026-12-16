"""The Library's damaged/repairable filters agree with domain.source_damage (0.7.40)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import update

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.library import InventoryFilter
from beatneat.domain.source_damage import classify_source_integrity


def _finding(code: str, severity: str = "fail") -> dict[str, str]:
    return {"code": code, "severity": severity, "summary": code.replace("_", " ")}


CASES: dict[str, tuple[str, str | None]] = {
    "damaged-mp4.m4a": ("fail", json.dumps([_finding("mp4_structure_invalid")])),
    "damaged-header.mp3": (
        "fail",
        json.dumps([_finding("mpeg_header_missing"), _finding("tail_unconfirmed", "attention")]),
    ),
    "damaged-with-frame.mp3": (
        "fail",
        json.dumps([_finding("truncated_final_frame"), _finding("fingerprint_duration_mismatch")]),
    ),
    "repairable.mp3": ("fail", json.dumps([_finding("truncated_final_frame")])),
    "repairable-short.mp3": (
        "fail",
        json.dumps([_finding("truncated_final_frame"), _finding("very_short_audio", "attention")]),
    ),
    "stale.mp3": ("fail", json.dumps([_finding("stale_inventory")])),
    "malformed.mp3": ("fail", "{not json"),
    "object-document.mp3": ("fail", json.dumps({"code": "mpeg_header_missing"})),
    "strings.mp3": ("fail", json.dumps(["mpeg_header_missing", 3, None])),
    "no-code.mp3": ("fail", json.dumps([{"severity": "fail"}])),
    "attention.mp3": ("attention", json.dumps([_finding("very_short_audio", "attention")])),
    "pass.mp3": ("pass", "[]"),
    "unchecked.mp3": ("not_checked", None),
}


def test_sql_filters_match_the_python_rule(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        repository = InventoryRepository(session)
        for name, (state, findings) in CASES.items():
            record = repository.upsert_discovered_file(
                path=tmp_path / name, size_bytes=10, modified_time_ns=1, status="ok"
            )
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.id == record.id)
                .values(
                    audio_integrity_state=state,
                    audio_integrity_findings=findings,
                    # 0.8.63: today's audit version (an older one reads as outdated).
                    audio_integrity_version=AUDIT_VERSION,
                )
            )

    def names(pipeline: str) -> set[str]:
        with session_factory() as session:
            records = InventoryRepository(session).list_page(
                limit=100,
                offset=0,
                inventory_filter=InventoryFilter(pipeline=pipeline),  # type: ignore[arg-type]
            )
            count = InventoryRepository(session).count(
                inventory_filter=InventoryFilter(pipeline=pipeline)  # type: ignore[arg-type]
            )
        assert count == len(records)
        return {record.filename for record in records}

    expected = {
        name: classify_source_integrity(state, findings).classification
        for name, (state, findings) in CASES.items()
    }
    damaged = names("damaged_source")
    repairable = names("integrity_repairable")

    assert damaged == {name for name, value in expected.items() if value == "damaged"}
    assert damaged == {"damaged-mp4.m4a", "damaged-header.mp3", "damaged-with-frame.mp3"}
    assert repairable == {name for name, value in expected.items() if value == "repairable"}
    assert repairable == {"repairable.mp3", "repairable-short.mp3"}
    assert damaged | repairable < names("integrity_fail")
    with session_factory() as session:
        for record in InventoryRepository(session).list_page(limit=100, offset=0):
            assert record.integrity_class == expected[record.filename]
            assert record.damaged_source is (expected[record.filename] == "damaged")
            assert (record.damage_summary is not None) is record.damaged_source


def test_unknown_pipeline_filter_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown inventory pipeline filter"):
        InventoryFilter(pipeline="damaged")  # type: ignore[arg-type]
