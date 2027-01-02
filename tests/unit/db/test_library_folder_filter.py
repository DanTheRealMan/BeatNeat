"""A browse choice narrows the saved scope by the indexed normalized path."""

from sqlalchemy import select

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import scope_expressions
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot


def test_folder_uses_path_range_and_respects_saved_recursion(tmp_path):
    factory = create_session_factory(create_database(tmp_path / "folders.sqlite3"))
    root = tmp_path / "Bay"
    browse = InventoryFilter(
        scope_required=True,
        scope_roots=(ScanRoot(root, recursive=False), ScanRoot(tmp_path / "Bay Two")),
        include_unavailable=False,
        folder=ScanRoot(root),
    )
    with factory.begin() as session:
        repo = InventoryRepository(session)
        for parent in (root, root / "Child", tmp_path / "Bay Two"):
            repo.upsert_discovered_file(
                path=parent / "Song.mp3", size_bytes=1, modified_time_ns=2, status="ok"
            )
        assert repo.count(inventory_filter=browse) == 1
        statement = select(InventoryRecordModel.id).where(*scope_expressions(browse))
        sql = str(statement.compile(session.get_bind(), compile_kwargs={"literal_binds": True}))
        plan = session.connection().exec_driver_sql("EXPLAIN QUERY PLAN " + sql)
        assert any("SEARCH" in row[3] and "normalized_path>?" in row[3] for row in plan)
