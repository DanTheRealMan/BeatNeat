"""An upgrade clears the saved damage of FLAC files that their own checksum proves whole."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.db import sqlite_library
from beatneat.domain.decode_verify import DecodeMeasurement, Judgement, verdict

pytestmark = pytest.mark.migration_round_trip
_REVISION = "0203_proven_flac_decodes"
_BEFORE = "0202_file_comparison_decisions"

_WHOLE = DecodeMeasurement(
    status="decoded",
    codec="flac",
    header_seconds=200.0,
    decoded_seconds=200.0,
    decode_errors=30,
    md5="match",
)
_ERRORS = {"code": "decoder_errors", "severity": "damage", "text": "30 decoder errors"}
_SILENCE = {"code": "zero_runs", "severity": "damage", "text": "4 runs of digital silence"}


def _changed(**values: object) -> dict[str, object]:
    return _WHOLE.document() | values


# Name -> the saved measurement, status and findings, then the status and severities afterwards.
_ROWS: dict[str, tuple[object, str, object, str, list[str]]] = {
    "whole": (_changed(), "damaged", [_ERRORS], "verified", ["note"]),
    "few errors": (
        _changed(decode_errors=3),
        "attention",
        [_ERRORS | {"severity": "attention"}],
        "verified",
        ["note"],
    ),
    "silence": (
        _changed(zero_runs=4),
        "damaged",
        [_ERRORS, _SILENCE],
        "attention",
        ["note", "attention"],
    ),
    "no checksum": (_changed(md5="absent"), "damaged", [_ERRORS], "damaged", ["damage"]),
    "wrong checksum": (_changed(md5="mismatch"), "damaged", [_ERRORS], "damaged", ["damage"]),
    "short": (_changed(decoded_seconds=190.0), "damaged", [_ERRORS], "damaged", ["damage"]),
    "nothing decoded": (
        _changed(decoded_seconds=None),
        "damaged",
        [_ERRORS],
        "damaged",
        ["damage"],
    ),
    "something unknown": (_changed(), "damaged", ["decoder_errors"], "damaged", []),
}


def test_only_proven_files_lose_their_saved_damage(tmp_path: Path) -> None:
    path = tmp_path / "checks.sqlite"
    config = _config(path)
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    command.upgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db, db:
        saved = {
            name: (json.dumps(row[0]), row[1], json.dumps(row[2])) for name, row in _ROWS.items()
        }
        db.executemany(
            "INSERT INTO decode_verifications (normalized_path,path,size_bytes,modified_time_ns,"
            "verify_version,status,rules,header_wrong,measurement_document,findings_document,"
            "verified_at) VALUES (?1,?1,7,12,'decode-verify-v3',?3,'standard',0,?2,?4,"
            "'2026-12-02T00:00:00+00:00')",
            [(name, *values) for name, values in saved.items()],
        )
        columns = "normalized_path, measurement_document, rules, verified_at, generation"
        before = db.execute(f"SELECT {columns} FROM decode_verifications ORDER BY 1").fetchall()
    command.upgrade(config, _REVISION)
    command.downgrade(config, _BEFORE)
    command.upgrade(config, _REVISION)
    with closing(sqlite_library.connect(path)) as db:
        assert before == (
            db.execute(f"SELECT {columns} FROM decode_verifications ORDER BY 1").fetchall()
        )
        now = {
            name: (status, findings)
            for name, status, findings in db.execute(
                "SELECT normalized_path, status, findings_document FROM decode_verifications"
            )
        }
    for name, (_measured, _status, findings, status, severities) in _ROWS.items():
        saved_findings = json.loads(now[name][1])
        assert now[name][0] == status, name
        if name == "something unknown":
            assert saved_findings == findings
            continue
        assert [item["severity"] for item in saved_findings] == severities, name
        assert isinstance(findings, list)
        assert [item["text"] for item in saved_findings] == [item["text"] for item in findings]


@pytest.mark.parametrize("name", ["whole", "few errors", "silence", "no checksum", "short"])
def test_the_upgrade_judges_as_the_check_does(name: str) -> None:
    measured, _status, _findings, status, _severities = _ROWS[name]
    assert isinstance(measured, dict)
    judged: Judgement = verdict(DecodeMeasurement.from_document(measured), "strict")
    assert judged.verdict == status
