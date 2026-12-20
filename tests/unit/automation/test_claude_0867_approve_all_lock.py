"""Claude's second file-safety review of the server-owned Review (0.8.67): while a confirmed
Approve all records its decisions, the server's other work goes on. The older Approve all commits
500 decisions at a time. The confirmed one keeps the database's one write place from its first
read to its last decision, so a file being written at the same time waits with its journal (and
gives up after a minute)."""

from __future__ import annotations

import time
from contextlib import closing
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4

from sqlalchemy import text
from tests.unit.automation.test_rv1_probe_server_dates import _seed

from beatneat.application.release_policy import ORIGINAL_ALBUM_VERIFICATION_MARKER
from beatneat.automation.review_bulk_approval import ReviewBulkApproval
from beatneat.automation.service import AutomationService

ROWS = 2_500


def _fill_review(service: AutomationService) -> None:
    """``ROWS`` more invented proposals, copies of the seeded one."""

    with service.session_factory.begin() as session:
        tables = {}
        for table in ("inventory_records", "identification_candidates"):
            columns = [
                str(row.name)
                for row in session.execute(text(f"PRAGMA table_xinfo({table})"))
                if not row.hidden
            ]
            found = session.execute(text(f"SELECT {','.join(columns)} FROM {table}")).mappings()
            tables[table] = (columns, dict(found.one()))
        tracks, proposals = [], []
        track, proposal = tables["inventory_records"][1], tables["identification_candidates"][1]
        for number in range(ROWS):
            copy = {
                key: value.replace("Synthetic Source", f"Harbour {number:05}").replace(
                    "synthetic source", f"harbour {number:05}"
                )
                if isinstance(value, str) and "path" in key
                else value
                for key, value in track.items()
            }
            copy["id"] = track["id"] + 1 + number
            tracks.append(copy)
            proposals.append({**proposal, "id": str(uuid4()), "inventory_record_id": copy["id"]})
        for table, rows in (
            ("inventory_records", tracks),
            ("identification_candidates", proposals),
        ):
            columns = tables[table][0]
            session.execute(
                text(
                    f"INSERT INTO {table} ({','.join(columns)}) "
                    f"VALUES ({','.join(':' + name for name in columns)})"
                ),
                rows,
            )


def test_approve_all_leaves_room_for_another_write(tmp_path: Path) -> None:
    _seeded, service = _seed(
        tmp_path, "approve-all-lock", query_summary=ORIGINAL_ALBUM_VERIFICATION_MARKER
    )
    with closing(service):
        _fill_review(service)
        approvals = ReviewBulkApproval(service)
        preview = approvals.preview()
        assert preview["proposal_count"] == ROWS + 1
        stop = Event()
        waits: list[float] = []

        def another_write() -> None:
            while not stop.is_set():
                before = time.perf_counter()
                with service.session_factory.begin() as session:
                    session.execute(text("UPDATE inventory_records SET id = id WHERE id = 1"))
                waits.append(time.perf_counter() - before)
                stop.wait(0.02)

        other = Thread(target=another_write)
        other.start()
        time.sleep(0.2)
        started = time.perf_counter()
        result = approvals.record(preview["confirmation_id"])
        took = time.perf_counter() - started
        stop.set()
        other.join()
        assert result["approved"] == ROWS + 1
        assert max(waits) < took / 2, (
            f"another write waited {max(waits):.1f} s of the {took:.1f} s Approve all took"
        )
