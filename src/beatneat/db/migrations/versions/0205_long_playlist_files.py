"""Keep the same playlist journal up to the reader's eight MiB bound."""

from __future__ import annotations

from alembic import op
from sqlalchemy.engine import Connection

from beatneat.db.migrations.atomic import atomic_step

revision = "0205_long_playlist_files"
down_revision = "0204_playlist_versions_kept"
branch_labels = None
depends_on = None
# Only the size bound changes. The playlist journal has no foreign keys in either direction.
FOREIGN_KEY_CHECK_AFTER = False


def _resize(old: int, new: int) -> None:
    # SQLite cannot alter a CHECK in place. Preserve sequence numbers, unique constraints,
    # indexes and all three append-only guards. Copy within the atomic migration.
    db = op.get_bind()
    table = "playlist_file_events"
    sql = db.exec_driver_sql(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,)
    ).scalar_one()
    extra = (
        db.exec_driver_sql(
            "SELECT sql FROM sqlite_schema WHERE tbl_name=? AND type IN ('index','trigger') "
            "AND sql IS NOT NULL",
            (table,),
        )
        .scalars()
        .all()
    )
    anchor = f"BETWEEN 8 AND {old} "
    if sql.count(anchor) != 1 or not all(
        any(f"playlist_file_events_{action}_guard" in item for item in extra)
        for action in ("insert", "update", "delete")
    ):
        raise RuntimeError("Unexpected playlist file journal.")
    create = "CREATE TABLE playlist_file_events_next " + sql[sql.index("(") :]
    db.exec_driver_sql(create.replace(anchor, f"BETWEEN 8 AND {new} "))
    db.exec_driver_sql("INSERT INTO playlist_file_events_next SELECT * FROM playlist_file_events")
    db.exec_driver_sql("DROP TABLE playlist_file_events")
    db.exec_driver_sql("ALTER TABLE playlist_file_events_next RENAME TO playlist_file_events")
    for statement in extra:
        db.exec_driver_sql(statement)


def refuse_downgrade(bind: Connection) -> None:
    if (
        bind.exec_driver_sql(
            "SELECT 1 FROM playlist_file_events WHERE "
            "json_extract(plan_document, '$.size_bytes') > 2100000 OR "
            "json_extract(plan_document, '$.existing.identity.size_bytes') > 2100000 LIMIT 1"
        ).first()
        is not None
    ):
        raise RuntimeError("The playlist journal holds larger files than older versions can read.")


@atomic_step
def upgrade() -> None:
    _resize(2_100_000, 8_388_608)


@atomic_step
def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    _resize(8_388_608, 2_100_000)
