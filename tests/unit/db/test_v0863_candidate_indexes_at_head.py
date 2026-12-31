"""0.8.63: the indexes of identification_candidates keep their queries at the head.

0.8.62's 0137 (``ix_review_candidate_scope``: track, status, run, scores...) and 0.8.63's 0160
(``ix_candidates_applied_original``: status, track, original date) both start with the track
and the status, in different orders; 0.7.94's partial ``ix_candidates_applied_release_group``
holds the applied matches by release group. Each migration's own test checks its query at its
own revision. Here every query is planned with all of them present and no statistics (a
desktop-only database that never ran ANALYZE):

* the Review queue's range read still uses both 0137 indexes, covering, and still finds its
  own candidates by their status (0160's index replaces ``ix_identification_candidates_status``
  there: the same status search through a wider entry);
* the Genre explorer's original years still read 0160's index alone;
* the per-track album spelling stays on its release-group index (it names it).
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.sqlite import dialect

from beatneat.application.genre_history.cube import original_statement
from beatneat.db import sqlite_library
from beatneat.db.compressed_text import register_sql_function
from beatneat.db.engine import create_database
from beatneat.db.review_repository import _queue_range_statement


def _plan(path: Path, statement: Any, parameters: tuple[Any, ...] = ()) -> str:
    with closing(sqlite_library.connect(path)) as connection:
        register_sql_function(connection)
        rows = connection.execute("EXPLAIN QUERY PLAN " + statement, parameters).fetchall()
    return " | ".join(str(row[-1]) for row in rows)


def _compiled(statement: Any) -> tuple[str, tuple[Any, ...]]:
    compiled = statement.compile(dialect=dialect(), compile_kwargs={"literal_binds": True})
    return str(compiled), tuple(compiled.params[name] for name in compiled.positiontup or ())


def test_each_candidate_query_keeps_its_index_with_0137_and_0160(tmp_path: Path) -> None:
    path = tmp_path / "head.sqlite3"
    create_database(path).dispose()
    with closing(sqlite_library.connect(path)) as connection:
        names = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'index' "
                "AND tbl_name = 'identification_candidates'"
            )
        }
        assert not connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE name = 'sqlite_stat1'"
        ).fetchall()
    assert {
        "ix_review_candidate_scope",
        "ix_candidates_applied_original",
        "ix_candidates_applied_release_group",
    } <= names

    for low, high in ((1, 1024), (5000, 9000)):
        for flags in ((False, False), (True, False), (False, True)):
            statement, parameters = _compiled(
                _queue_range_statement(*flags).params(low_id=low, high_id=high)
            )
            plan = _plan(path, statement, parameters)
            assert "USING COVERING INDEX ix_review_candidate_scope" in plan, plan
            assert "USING COVERING INDEX ix_review_evidence_kind" in plan, plan
            # The queue's own candidates are still found by their status: at 0140 through
            # ix_identification_candidates_status, at the head through 0160's index, which
            # also starts with the status (the same search, a wider entry).
            # (The damaged-only read starts from the integrity state instead.)
            outer = plan.split(" | CORRELATED", 1)[0]
            if flags[0]:
                assert "ix_inventory_records_audio_integrity_state" in outer, plan
                continue
            assert "SEARCH identification_candidates USING INDEX" in outer, plan
            assert "(status=?)" in outer, plan

    statement, parameters = _compiled(original_statement())
    plan = _plan(path, statement, parameters)
    assert "USING COVERING INDEX ix_candidates_applied_original" in plan, plan

    spelling = str(
        text(
            "SELECT i.album, i.album_artist, COUNT(*) FROM identification_candidates c "
            "INDEXED BY ix_candidates_applied_release_group "
            "JOIN inventory_records i ON i.id = c.inventory_record_id "
            "WHERE c.status = 'applied' AND c.release_group_id = 'rg' AND i.id != 1 "
            "AND i.album IS NOT NULL AND i.status NOT IN ('unavailable', 'error') "
            "GROUP BY i.album, i.album_artist"
        )
    )
    assert "ix_candidates_applied_release_group" in _plan(path, spelling)


def test_the_applied_flag_reads_stay_index_only_at_the_head(tmp_path: Path) -> None:
    """T1002: Home's and Library's pipeline counts (the tracks with an applied match, one list
    subquery) and Library's applied flag for a page of tracks (status and 500 ids). At 0140 the
    counts searched ``ix_identification_candidates_status`` and read each match's row; 0160's
    status-first index answers both from the index alone, with both terms on the paged read."""

    from sqlalchemy import func, select

    from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel

    path = tmp_path / "flags.sqlite3"
    create_database(path).dispose()
    applied = InventoryRecordModel.id.in_(
        select(IdentificationCandidateModel.inventory_record_id).where(
            IdentificationCandidateModel.status == "applied"
        )
    )
    counts = select(func.count()).select_from(InventoryRecordModel).where(applied)
    paged = (
        select(IdentificationCandidateModel.inventory_record_id)
        .where(
            IdentificationCandidateModel.inventory_record_id.in_(list(range(1, 501))),
            IdentificationCandidateModel.status == "applied",
        )
        .distinct()
    )
    plan = _plan(path, *_compiled(counts))
    assert "SEARCH identification_candidates USING COVERING INDEX" in plan, plan
    assert "(status=?)" in plan, plan
    plan = _plan(path, *_compiled(paged))
    assert "SEARCH identification_candidates USING COVERING INDEX" in plan, plan
    assert "status=?" in plan and "inventory_record_id=?" in plan, plan
