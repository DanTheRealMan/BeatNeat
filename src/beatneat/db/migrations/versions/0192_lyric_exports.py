"""Record each offline lyric export, its exact file and its Undo."""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect
from sqlalchemy.engine import Connection

revision = "0192_lyric_exports"
down_revision = "0191_file_comparisons"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    # Device and file numbers can exceed SQLite's signed 64-bit range on Windows.
    op.execute("""
        CREATE TABLE lyric_export_events (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT CHECK(sequence > 0),
            operation_id TEXT NOT NULL CHECK(length(operation_id)=32 AND
                operation_id NOT GLOB '*[^0-9a-f]*'),
            event_index INTEGER NOT NULL CHECK(event_index > 0),
            phase TEXT NOT NULL CHECK(phase IN (
                'INTENT_RECORDED','STAGING','PREPARED','COMMITTED','ABORTED','MOVED',
                'RECOVERY_REQUIRED','KEPT',
                'UNDO_INTENT','UNDO_PREPARED','UNDO_ABORTED','UNDONE')),
            occurred_at INTEGER NOT NULL CHECK(occurred_at>0),
            owner_path TEXT NOT NULL CHECK(length(owner_path) BETWEEN 1 AND 32767),
            owner_size INTEGER NOT NULL CHECK(owner_size>0),
            owner_time INTEGER NOT NULL CHECK(owner_time>=0),
            owner_hash TEXT NOT NULL CHECK(length(owner_hash)=64 AND
                owner_hash NOT GLOB '*[^0-9a-f]*'),
            library_root TEXT NOT NULL CHECK(length(library_root) BETWEEN 1 AND 32767),
            backup_root TEXT NOT NULL CHECK(length(backup_root) BETWEEN 1 AND 32767),
            stage_path TEXT NOT NULL CHECK(length(stage_path) BETWEEN 1 AND 32767 AND
                stage_path!=target_path AND stage_path!=owner_path),
            target_path TEXT NOT NULL CHECK(length(target_path) BETWEEN 5 AND 32767 AND
                substr(target_path,-4) IN ('.txt','.lrc') AND target_path!=owner_path),
            byte_count INTEGER NOT NULL CHECK(byte_count BETWEEN 1 AND 80000),
            digest TEXT NOT NULL CHECK(length(digest)=64 AND digest NOT GLOB '*[^0-9a-f]*'),
            device TEXT CHECK(length(device) BETWEEN 1 AND 40 AND device NOT GLOB '*[^0-9]*'),
            inode TEXT CHECK(length(inode) BETWEEN 1 AND 40 AND inode NOT GLOB '*[^0-9]*'
                AND substr(inode,1,1)!='0'),
            modified_ns INTEGER CHECK(modified_ns>=0),
            rename_id TEXT CHECK(length(rename_id)=32 AND rename_id NOT GLOB '*[^0-9a-f]*'
                AND rename_id!=operation_id),
            UNIQUE(operation_id, event_index),
            CHECK((phase='MOVED')=(rename_id IS NOT NULL)),
            CHECK((device IS NULL)=(inode IS NULL) AND (device IS NULL)=(modified_ns IS NULL)),
            CHECK(phase IN ('ABORTED','RECOVERY_REQUIRED','KEPT') OR
                (phase='INTENT_RECORDED')=(device IS NULL))
        ) STRICT
    """)
    op.execute("CREATE INDEX ix_lyric_export_target ON lyric_export_events(target_path,sequence)")
    op.execute(
        "CREATE INDEX ix_lyric_export_phase ON lyric_export_events(phase,operation_id,event_index)"
    )
    # Reject REPLACE even on connections with recursive triggers disabled. Every later row
    # repeats the reviewed evidence. Only an active Rename can transfer file ownership.
    op.execute("""
        CREATE TRIGGER lyric_export_events_insert_guard BEFORE INSERT ON lyric_export_events
        WHEN NEW.sequence != -1 OR
            NEW.event_index != coalesce((SELECT max(event_index)+1 FROM lyric_export_events
                WHERE operation_id=NEW.operation_id),1) OR NOT (
            (NEW.event_index=1 AND NEW.phase='INTENT_RECORDED') OR EXISTS (
                SELECT 1 FROM lyric_export_events AS prior
                WHERE prior.operation_id=NEW.operation_id AND prior.event_index=NEW.event_index-1
                  AND NEW.owner_path=prior.owner_path AND NEW.owner_size=prior.owner_size
                  AND NEW.owner_hash=prior.owner_hash AND NEW.owner_time=prior.owner_time
                  AND NEW.library_root=prior.library_root AND NEW.backup_root=prior.backup_root
                  AND NEW.byte_count=prior.byte_count AND NEW.digest=prior.digest
                  AND NEW.stage_path=prior.stage_path
                  AND (
                    (prior.phase='INTENT_RECORDED' AND NEW.phase IN ('STAGING','ABORTED')) OR
                    (prior.phase='STAGING' AND NEW.phase IN ('PREPARED','ABORTED')) OR
                    (prior.phase IN ('INTENT_RECORDED','STAGING','PREPARED',
                        'UNDO_INTENT','UNDO_PREPARED') AND NEW.phase='RECOVERY_REQUIRED') OR
                    (prior.phase='RECOVERY_REQUIRED' AND NEW.phase='KEPT') OR
                    (prior.phase='PREPARED' AND NEW.phase IN ('COMMITTED','ABORTED')) OR
                    (prior.phase IN ('COMMITTED','MOVED','UNDO_ABORTED')
                        AND NEW.phase IN ('MOVED','UNDO_INTENT')) OR
                    (prior.phase='UNDO_INTENT' AND NEW.phase IN ('UNDO_PREPARED','UNDO_ABORTED')) OR
                    (prior.phase='UNDO_PREPARED' AND NEW.phase IN ('UNDONE','UNDO_ABORTED'))
                  )
                  AND (
                    (NEW.phase='MOVED' AND prior.target_path!=NEW.target_path
                        AND NEW.device=prior.device AND NEW.inode=prior.inode
                        AND NEW.modified_ns=prior.modified_ns
                        AND substr(NEW.target_path,-4)=substr(prior.target_path,-4)
                        AND (SELECT event_type FROM filename_rename_events
                            WHERE operation_id=NEW.rename_id ORDER BY event_index DESC LIMIT 1)
                            IN ('INTENT_RECORDED','MEMBER_COMMITTED','MEMBER_RESTORED'))
                    OR (NEW.phase!='MOVED' AND prior.target_path=NEW.target_path AND
                        (NEW.phase='STAGING' OR (NEW.device IS prior.device
                            AND NEW.inode IS prior.inode AND (NEW.phase='PREPARED'
                                OR NEW.modified_ns IS prior.modified_ns))))
                  )
            )
        )
        BEGIN SELECT RAISE(ABORT,'Invalid lyrics export event'); END
    """)
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER lyric_export_events_{action.lower()}_guard "
            f"BEFORE {action} ON lyric_export_events "
            "BEGIN SELECT RAISE(ABORT,'Lyrics export history is append-only'); END"
        )


def refuse_downgrade(bind: Connection) -> None:
    if (
        inspect(bind).has_table("lyric_export_events")
        and bind.exec_driver_sql("SELECT 1 FROM lyric_export_events LIMIT 1").first() is not None
    ):
        raise RuntimeError("Downgrade would discard the history of exported lyrics and their Undo.")


def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.drop_table("lyric_export_events")
