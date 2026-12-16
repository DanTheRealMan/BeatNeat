"""0.8.63: the SQL form of "is this saved verdict today's?" equals the Python rule.

``domain/audit_currency.audit_version_current`` decides in Python which saved audio-integrity
verdicts today's audit still stands behind; ``db/audit_currency_sql`` is the same rule in SQL for
the Library filters, Review's damaged sources, Home's count and the "check these again" job. This
test stores synthetic rows covering every branch (each audit version, the findings that make an
older verdict outdated, the lengths that show a wrong header or a duration mismatch, the failure
kinds the fingerprint service records) and compares both answers row by row.
"""

from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from beatneat.db.audit_currency_sql import (
    audit_current_expression,
    effective_state_expression,
    outdated_audit_expression,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audit_currency import (
    AUDIT_VERSION,
    audit_version_current,
    effective_integrity_state,
)


def _findings(*codes: str) -> str:
    return json.dumps(
        [{"code": code, "severity": "fail", "summary": code.replace("_", " ")} for code in codes],
        separators=(",", ":"),
    )


VERSIONS = (
    None,
    "media-structural-v3",
    "media-structural-v4",
    "media-structural-v5",
    "media-structural-v6",
    "media-structural-v7",
    "media-structural-v8",
    AUDIT_VERSION,
    "test-v1",
)
FINDINGS = (
    None,
    "[]",
    _findings("mpeg_header_missing"),
    _findings("asf_drm_protected"),
    _findings("mp4_structure_invalid"),
    _findings("duration_missing"),
    _findings("duration_mismatch"),
    _findings("not_audio"),
    _findings("truncated_final_frame"),
    "{not json",
)
# (header estimate, duration, decoded): agreeing, a wrong header, a duration mismatch, missing.
LENGTHS = (
    (None, None, None),
    (None, 200.0, 201.0),
    (90.0, 200.0, 202.0),
    (None, 100.0, 400.0),
    (100.0, 100.0, 400.0),
    (None, 0.0, 50.0),
    (395.0, 100.0, 400.0),
)
KINDS = (None, "not_audio", "drm_protected", "decoder_error")


def _rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for index, (version, findings, lengths, kind) in enumerate(
        itertools.product(VERSIONS, FINDINGS, LENGTHS, KINDS)
    ):
        estimate, duration, decoded = lengths
        rows.append(
            {
                "name": f"track-{index:05d}.mp3",
                "audio_integrity_state": ("pass", "attention", "fail", "not_checked")[index % 4],
                "audio_integrity_version": version,
                "audio_integrity_findings": findings,
                "header_duration_seconds": estimate,
                "duration_seconds": duration,
                "fingerprint_duration_seconds": decoded,
                "fingerprint_failure_kind": kind,
            }
        )
    return rows


def test_the_sql_rule_equals_the_python_rule_on_every_branch(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    rows = _rows()
    now = datetime(2026, 11, 29, tzinfo=UTC)
    with factory.begin() as session:
        session.add_all(
            InventoryRecordModel(
                path=str(tmp_path / str(row["name"])),
                normalized_path=str(tmp_path / str(row["name"])).casefold(),
                filename=str(row["name"]),
                size_bytes=10,
                modified_time_ns=1,
                status="ok",
                discovered_at=now,
                **{key: value for key, value in row.items() if key != "name"},
            )
            for row in rows
        )
    with factory() as session:
        found = {
            str(name): (bool(current), bool(outdated), str(state))
            for name, current, outdated, state in session.execute(
                select(
                    InventoryRecordModel.filename,
                    audit_current_expression(),
                    outdated_audit_expression(),
                    effective_state_expression(),
                )
            )
        }
    assert len(found) == len(rows)
    mismatches = []
    outdated_count = 0
    for row in rows:
        expected_current = audit_version_current(
            row["audio_integrity_version"],  # type: ignore[arg-type]
            row["header_duration_seconds"],  # type: ignore[arg-type]
            duration_seconds=row["duration_seconds"],  # type: ignore[arg-type]
            decoded_seconds=row["fingerprint_duration_seconds"],  # type: ignore[arg-type]
            findings=row["audio_integrity_findings"],
            fingerprint_failure_kind=row["fingerprint_failure_kind"],  # type: ignore[arg-type]
        )
        expected_state = effective_integrity_state(row)
        expected_outdated = expected_state == "outdated"
        outdated_count += expected_outdated
        current, outdated, state = found[str(row["name"])]
        if (current, outdated, state) != (expected_current, expected_outdated, expected_state):
            mismatches.append((row, (current, outdated, state)))
    assert not mismatches, mismatches[:5]
    # Every branch was reached: some verdicts are current, some outdated, some never checked.
    assert 0 < outdated_count < len(rows)
    assert any(state == "not_checked" for _current, _outdated, state in found.values())
