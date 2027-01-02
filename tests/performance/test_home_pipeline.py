"""Time the live read and delivery, including the scope predicate, after a committed change."""

from time import perf_counter

import pytest

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot
from beatneat.ui.home_workspace import HomeWorkspace
from beatneat.ui.pipeline_ribbon import PipelineCounts

pytestmark = pytest.mark.performance


@pytest.mark.parametrize("size", [161, 300_000])
def test_current_counts_after_each_change(qtbot, tmp_path, size):
    home = HomeWorkspace()
    qtbot.addWidget(home)
    root = tmp_path / "Songs"
    scope = InventoryFilter(
        scope_roots=(ScanRoot(root, recursive=True),),
        scope_required=True,
        include_unavailable=False,
    )
    factory = create_session_factory(create_database(tmp_path / "scope.sqlite3"))
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=root / "one.flac", size_bytes=42, modified_time_ns=100, status="ok"
        )
        conn = session.connection()
        # Clone only synthetic rows. Leave the production generation triggers in place.
        cols = [
            row[1]
            for row in conn.exec_driver_sql("PRAGMA table_info(inventory_records)")
            if row[1] != "id"
        ]
        values = [
            f"{key} || n" if key in {"path", "normalized_path", "filename"} else key for key in cols
        ]
        conn.exec_driver_sql(
            "WITH RECURSIVE numbers(n) AS (SELECT 2 UNION ALL SELECT n+1 FROM numbers WHERE n < ?) "
            f"INSERT INTO inventory_records({','.join(cols)}) SELECT {','.join(values)} "
            "FROM inventory_records CROSS JOIN numbers WHERE id=1",
            (size,),
        )
    _check_written_count(factory, root / "one.flac", tmp_path / "Recovery", size)
    for step, change, expected in [
        ("scan", "", (size, 0, 0)),
        ("fingerprint", "fingerprint_state='ready'", (size, 1, 0)),
        ("identify", "identification_state='identified'", (size, 1, 1)),
        ("apply projection", "title='Corrected'", (size, 1, 1)),
        ("undo projection", "title=NULL", (size, 1, 1)),
        ("removal", "status='unavailable'", (size - 1, 0, 0)),
    ]:
        if change:
            with factory.begin() as session:
                session.connection().exec_driver_sql(
                    f"UPDATE inventory_records SET {change} WHERE id=1"
                )
        start = perf_counter()
        with factory() as session:
            read = InventoryRepository(session).pipeline_counts(
                inventory_filter=scope, remember=True
            )
        summary = read.summary
        assert (summary.total, summary.fingerprint_ready, read.identified) == expected
        home.set_pipeline_counts(
            PipelineCounts(
                summary.total,
                summary.total - summary.fingerprint_ready,
                read.ready_to_identify,
                0,
                0,
                1,
                fingerprint_ready=summary.fingerprint_ready,
                identified=read.identified,
            )
        )
        for key, n in zip(("fingerprinted", "identified"), expected[1:], strict=True):
            card = home._figures._cards[key]
            left = f"of {summary.total:,} · {summary.total - n:,} left to "
            assert card.figure.text() == f"{n:,}" and card.detail.text().startswith(left)
        elapsed = perf_counter() - start
        print(f"{step} {size}: {elapsed:.3f}s")
        assert elapsed < 2
    with factory() as session:
        paths = InventoryRepository(session).processing_paths(scope)
        assert len(paths) == size - 1
        assert root / "one.flac" not in paths


def _check_written_count(factory, path, recovery, size):
    from tests.unit.db.test_media_server_receipts import ENTRY, RUN, _conversion

    from beatneat.application.home_files import written_songs
    from beatneat.db.plex_repair_journal import NewJournalEvent

    journal = _conversion(
        factory, path, path, recovery, retire_source=True, write_kind="audio_leveling"
    )
    start = perf_counter()
    assert written_songs(factory, 7) == 1
    elapsed = perf_counter() - start
    for phase in ("UNDO_STARTED", "UNDONE"):
        proof = {"size": 12, "sha256": "d" * 64}
        journal.append(NewJournalEvent(ENTRY, phase, RUN, str(path), phase, proof))
    start = perf_counter()
    assert written_songs(factory, 7) == 0
    elapsed += perf_counter() - start
    print(f"Written before and after Undo {size}: {elapsed:.3f}s")
    assert elapsed < 2


def test_processing_path_snapshot_keeps_library_order_and_scope(tmp_path):
    music = tmp_path / "Songs"
    scope = InventoryFilter(
        scope_roots=(ScanRoot(music, recursive=True),),
        scope_required=True,
        include_unavailable=False,
    )
    factory = create_session_factory(create_database(tmp_path / "selection.sqlite3"))
    with factory.begin() as session:
        inventory = InventoryRepository(session)
        for path in (
            music / "B.flac",
            tmp_path / "Elsewhere.flac",
            music / "A.flac",
            music / "C.flac",
        ):
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=42,
                modified_time_ns=100,
                status="unavailable" if path.name == "C.flac" else "ok",
            )
        page = inventory.list_page(limit=10, offset=0, inventory_filter=scope)
        assert [row.path for row in page] == [music / "A.flac", music / "B.flac"]
        assert inventory.processing_paths(scope) == tuple(row.path for row in page)
