"""A whole-library Rename seals every album before a single choice can be consumed."""

from alembic import op
from sqlalchemy import inspect
from sqlalchemy.engine import Connection

revision = "0193_rename_batches"
down_revision = "0192_lyric_exports"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_TABLES = ("rename_batches", "rename_batch_albums", "rename_batch_claims", "rename_batch_receipts")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE rename_batches (
            preview_id TEXT PRIMARY KEY CHECK(length(preview_id)=64 AND
                preview_id NOT GLOB '*[^0-9a-f]*'),
            normal TEXT UNIQUE CHECK(length(normal)=64 AND normal NOT GLOB '*[^0-9a-f]*'),
            copies TEXT UNIQUE CHECK(length(copies)=64 AND copies NOT GLOB '*[^0-9a-f]*'),
            expires INTEGER NOT NULL CHECK(expires>0),
            header TEXT NOT NULL CHECK(json_valid(header) AND
                json_type(header,'$.count') IS 'integer' AND json_extract(header,'$.count')>=0),
            CHECK(normal!=copies AND normal!=preview_id AND copies!=preview_id)
        ) STRICT
    """)
    op.execute("CREATE INDEX ix_rename_batches_expiry ON rename_batches(expires)")
    op.execute("""
        CREATE TABLE rename_batch_albums (
            preview_id TEXT NOT NULL REFERENCES rename_batches(preview_id) ON DELETE CASCADE,
            ordinal INTEGER NOT NULL CHECK(ordinal>=0),
            document TEXT NOT NULL CHECK(json_valid(document) AND
                json_type(document,'$.status') IS 'text' AND
                json_extract(document,'$.status') IN ('move','unchanged','held','unavailable')),
            PRIMARY KEY(preview_id,ordinal)
        ) STRICT
    """)
    op.execute("""
        CREATE TABLE rename_batch_claims (
            preview_id TEXT PRIMARY KEY REFERENCES rename_batches(preview_id),
            confirmation TEXT NOT NULL UNIQUE,
            run_id TEXT NOT NULL UNIQUE CHECK(length(run_id)=32 AND run_id NOT GLOB '*[^0-9a-f]*')
        ) STRICT
    """)
    op.execute("""
        CREATE TABLE rename_batch_receipts (
            preview_id TEXT NOT NULL REFERENCES rename_batch_claims(preview_id),
            ordinal INTEGER NOT NULL,
            operation_id TEXT UNIQUE CHECK(length(operation_id)=32 AND
                operation_id NOT GLOB '*[^0-9a-f]*'),
            route TEXT NOT NULL CHECK(route IN ('copy','move','held')),
            reason TEXT NOT NULL,
            reviewed_plan_id TEXT CHECK(length(reviewed_plan_id)=64 AND
                reviewed_plan_id NOT GLOB '*[^0-9a-f]*'),
            execution_plan_id TEXT CHECK(length(execution_plan_id)=64 AND
                execution_plan_id NOT GLOB '*[^0-9a-f]*'),
            PRIMARY KEY(preview_id,ordinal),
            FOREIGN KEY(preview_id,ordinal) REFERENCES rename_batch_albums(preview_id,ordinal),
            CHECK((route='copy')=(reviewed_plan_id IS NOT NULL)
                AND (route='copy')=(execution_plan_id IS NOT NULL)),
            CHECK((route='held')=(operation_id IS NULL) AND (route='held')=(length(reason)>0))
        ) STRICT
    """)
    guards = (
        """EXISTS (SELECT 1 FROM rename_batches WHERE preview_id=NEW.preview_id
            OR normal IN (NEW.normal,NEW.copies) OR copies IN (NEW.normal,NEW.copies))""",
        """NOT EXISTS (SELECT 1 FROM rename_batches WHERE preview_id=NEW.preview_id
                AND NEW.ordinal<json_extract(header,'$.count'))
            OR EXISTS (SELECT 1 FROM rename_batch_claims WHERE preview_id=NEW.preview_id)
            OR EXISTS (SELECT 1 FROM rename_batch_albums
                       WHERE preview_id=NEW.preview_id AND ordinal=NEW.ordinal)""",
        """EXISTS (SELECT 1 FROM rename_batch_claims WHERE preview_id=NEW.preview_id
                   OR confirmation=NEW.confirmation OR run_id=NEW.run_id)
            OR NOT EXISTS (SELECT 1 FROM rename_batches WHERE preview_id=NEW.preview_id
                   AND NEW.confirmation IN (normal,copies)
                   AND expires>CAST(strftime('%s','now') AS INTEGER)
                   AND json_extract(header,'$.count')=(SELECT count(*) FROM rename_batch_albums
                                                       WHERE preview_id=NEW.preview_id))""",
        """EXISTS (SELECT 1 FROM rename_batch_receipts WHERE operation_id=NEW.operation_id
                    OR (preview_id=NEW.preview_id AND ordinal=NEW.ordinal))
            OR NOT EXISTS (SELECT 1 FROM rename_batch_albums a JOIN rename_batch_claims c
                   USING(preview_id) JOIN rename_batches b USING(preview_id)
                   WHERE a.preview_id=NEW.preview_id AND a.ordinal=NEW.ordinal
                   AND json_extract(a.document,'$.status')='move'
                   AND (NEW.route='held' OR
                     (NEW.route='move' AND c.confirmation=b.normal AND
                         json_type(a.document,'$.move')='object') OR
                     (NEW.route='copy' AND (c.confirmation=b.copies OR
                         json_extract(a.document,'$.move') IS NULL)
                      AND NEW.reviewed_plan_id=json_extract(a.document,'$.plan_id')
                      AND EXISTS (SELECT 1 FROM filename_rename_events e
                        WHERE e.operation_id=NEW.operation_id AND e.event_index=1 AND
                        e.transaction_kind='filename_apply' AND e.event_type='INTENT_RECORDED'
                        AND NOT EXISTS (SELECT 1 FROM filename_rename_events later
                            WHERE later.operation_id=e.operation_id AND later.event_index>1)
                        AND NEW.execution_plan_id=json_extract(e.payload_document,'$.plan_id')
                        AND NEW.execution_plan_id=json_extract(
                            json_extract(e.payload_document,'$.plan_document'),'$.plan_id')
                        AND json_array_length(json_extract(e.payload_document,'$.plan_document'),
                            '$.members')=json_extract(e.payload_document,'$.member_count')
                        AND json_extract(e.payload_document,'$.member_count')>0
                        AND json_extract(e.payload_document,'$.member_count')=(
                            SELECT count(*) FROM json_each(a.document,'$.songs') s
                            WHERE json_extract(s.value,'$.status')='move')
                        AND NOT EXISTS (
                            SELECT json_extract(s.value,'$.source'),
                                   json_extract(s.value,'$.target'), count(*)
                            FROM json_each(a.document,'$.songs') s
                            WHERE json_extract(s.value,'$.status')='move' GROUP BY 1,2
                            EXCEPT
                            SELECT json_extract(m.value,'$.source.path'),
                                   json_extract(m.value,'$.target_path'), count(*)
                            FROM json_each(json_extract(e.payload_document,'$.plan_document'),
                                           '$.members') m GROUP BY 1,2)))))""",
    )
    for table, guard in zip(_TABLES, guards, strict=True):
        op.execute(
            f"CREATE TRIGGER {table}_insert_guard BEFORE INSERT ON {table} WHEN {guard} "
            "BEGIN SELECT RAISE(ABORT,'Invalid whole-library Rename evidence'); END"
        )
        for action in ("UPDATE", "DELETE"):
            when = ""
            if action == "DELETE" and table in _TABLES[:2]:
                when = (
                    "WHEN EXISTS (SELECT 1 FROM rename_batch_claims "
                    "WHERE preview_id=OLD.preview_id)"
                )
            op.execute(
                f"CREATE TRIGGER {table}_{action.lower()}_guard BEFORE {action} ON {table} {when} "
                "BEGIN SELECT RAISE(ABORT,'Confirmed Rename evidence is immutable'); END"
            )


def refuse_downgrade(bind: Connection) -> None:
    if inspect(bind).has_table("rename_batch_claims") and (
        bind.exec_driver_sql("SELECT 1 FROM rename_batch_claims LIMIT 1").first()
    ):
        raise RuntimeError("Downgrade would discard a confirmed whole-library Rename.")


def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    for table in reversed(_TABLES):
        op.drop_table(table)
