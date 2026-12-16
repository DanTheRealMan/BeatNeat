"""Anchor prepared playlist swaps to filename, removal and conversion journals."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0131_playlist_file_checkpoints"
down_revision = "0130_library_outside_changes"
branch_labels = None
depends_on = None
# The added foreign keys belong to empty checkpoint tables.
FOREIGN_KEY_CHECK_AFTER = False

_TABLE = "filename_playlist_checkpoints"
_REMOVALS = "removal_playlist_checkpoints"
_CONVERSIONS = "format_conversion_playlist_checkpoints"
_LOSSLESS = "lossless_conversion_playlist_checkpoints"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("operation_id", sa.String(32), primary_key=True),
        sa.Column("phase", sa.String(16), primary_key=True),
        sa.Column(
            "filename_event_sequence",
            sa.Integer(),
            sa.ForeignKey("filename_rename_events.sequence"),
            nullable=False,
        ),
        sa.Column("evidence_document", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND phase IN ('PREPARED','READY') AND length(evidence_document) BETWEEN 2 AND 262144 "
            "AND json_valid(evidence_document) AND json_type(evidence_document) = 'object'",
            name="ck_filename_playlist_checkpoint_shape",
        ),
        sa.Index("ix_filename_playlist_filename_event", "filename_event_sequence"),
    )
    op.execute("""
        CREATE TRIGGER filename_playlist_checkpoint_insert_guard
        BEFORE INSERT ON filename_playlist_checkpoints FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM filename_rename_events AS event
                WHERE event.sequence = NEW.filename_event_sequence
                  AND event.operation_id = NEW.operation_id
                  AND json_type(json_extract(event.payload_document, '$.plan_document'),
                                '$.playlist_edits') = 'array'
                  AND event.event_index = (
                      SELECT MAX(last.event_index) FROM filename_rename_events AS last
                      WHERE last.operation_id = NEW.operation_id
                  )
            ) THEN RAISE(ABORT, 'filename playlist intent is missing') END;
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM filename_rename_events AS event
                WHERE event.sequence = NEW.filename_event_sequence
                  AND ((NEW.phase = 'PREPARED' AND event.event_type = 'INTENT_RECORDED')
                       OR (NEW.phase = 'READY'
                           AND event.event_type IN ('MEMBER_COMMITTED','MEMBER_RESTORED')
                           AND event.event_index = json_extract(event.payload_document,
                                                               '$.member_count') + 1
                           AND EXISTS (
                               SELECT 1 FROM filename_playlist_checkpoints AS previous
                               WHERE previous.operation_id = NEW.operation_id
                                 AND previous.phase = 'PREPARED'
                           )))
                  AND mp3_cleaner_filename_playlist_evidence_valid(
                      NEW.operation_id, event.transaction_kind, NEW.phase,
                      json_extract(event.payload_document, '$.plan_document'),
                      NEW.evidence_document
                  ) = 1
            ) THEN RAISE(ABORT, 'filename playlist checkpoint evidence is invalid') END;
        END
    """)
    op.execute("""
        CREATE TRIGGER filename_playlist_rename_event_insert_guard
        BEFORE INSERT ON filename_rename_events FOR EACH ROW
        WHEN (CASE WHEN json_valid(json_extract(NEW.payload_document, '$.plan_document')) THEN
                  json_type(json_extract(NEW.payload_document, '$.plan_document'),
                            '$.playlist_edits')
              END) IS NOT NULL
          OR EXISTS (
              SELECT 1 FROM filename_rename_events AS prior
              WHERE prior.operation_id = NEW.operation_id
                AND (CASE WHEN json_valid(json_extract(prior.payload_document, '$.plan_document'))
                     THEN json_type(json_extract(prior.payload_document, '$.plan_document'),
                                    '$.playlist_edits') END) IS NOT NULL
          )
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE((
                SELECT MAX(previous.event_index) + 1 FROM filename_rename_events AS previous
                WHERE previous.operation_id = NEW.operation_id
            ), 1) OR (NEW.event_index = 1) != (NEW.event_type = 'INTENT_RECORDED')
            THEN RAISE(ABORT, 'filename playlist events require ordered intent') END;
            SELECT CASE WHEN NOT COALESCE(
                json_type(NEW.payload_document, '$.member_count') = 'integer'
                AND json_extract(NEW.payload_document, '$.member_count') BETWEEN 1 AND 256
                AND json_extract(NEW.payload_document, '$.member_count') = json_array_length(
                    json_extract(NEW.payload_document, '$.plan_document'), '$.members'
                ) AND json_array_length(json_extract(NEW.payload_document, '$.plan_document'),
                                        '$.playlist_edits') > 0, 0
            ) THEN RAISE(ABORT, 'filename playlist plan is invalid') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS (
                SELECT 1 FROM filename_rename_events AS previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.event_type NOT IN ('COMMITTED','ROLLED_BACK','RECOVERY_REQUIRED')
                  AND previous.transaction_kind = NEW.transaction_kind
                  AND previous.parent_operation_id IS NEW.parent_operation_id
                  AND json_remove(previous.payload_document, '$.member_index') =
                      json_remove(NEW.payload_document, '$.member_index')
            ) THEN RAISE(ABORT, 'filename playlist plan is immutable') END;
            SELECT CASE WHEN NEW.event_index = 1 AND (
                (NEW.transaction_kind = 'filename_apply' AND NEW.parent_operation_id IS NOT NULL)
                OR (NEW.transaction_kind = 'filename_undo' AND (
                    NOT EXISTS (
                        SELECT 1 FROM filename_rename_events AS parent
                        WHERE parent.operation_id = NEW.parent_operation_id
                          AND parent.transaction_kind = 'filename_apply'
                          AND parent.event_type = 'COMMITTED'
                          AND parent.payload_document = NEW.payload_document
                    ) OR EXISTS (
                        SELECT 1 FROM filename_rename_events AS prior_undo
                        WHERE prior_undo.parent_operation_id = NEW.parent_operation_id
                          AND prior_undo.transaction_kind = 'filename_undo'
                          AND prior_undo.event_type != 'ROLLED_BACK'
                          AND prior_undo.event_index = (
                              SELECT MAX(last.event_index) FROM filename_rename_events AS last
                              WHERE last.operation_id = prior_undo.operation_id
                          )
                    )
                ))
            ) THEN RAISE(ABORT, 'filename playlist Undo lacks its exact committed parent') END;
            SELECT CASE WHEN NEW.event_type IN ('MEMBER_COMMITTED','MEMBER_RESTORED') AND NOT (
                COALESCE(json_extract(NEW.payload_document, '$.member_index'), -1) = CASE
                   WHEN NEW.transaction_kind = 'filename_apply' THEN NEW.event_index - 2
                   ELSE json_extract(NEW.payload_document, '$.member_count') - NEW.event_index + 1
                END
                AND NEW.event_type = CASE WHEN NEW.transaction_kind = 'filename_apply'
                                          THEN 'MEMBER_COMMITTED' ELSE 'MEMBER_RESTORED' END
                AND NEW.event_index <= json_extract(NEW.payload_document, '$.member_count') + 1
                AND EXISTS (SELECT 1 FROM filename_playlist_checkpoints AS prepared
                            WHERE prepared.operation_id = NEW.operation_id
                              AND prepared.phase = 'PREPARED')
            ) THEN RAISE(ABORT, 'filename playlist member lacks its prepared evidence') END;
            SELECT CASE WHEN NEW.event_type = 'COMMITTED' AND NOT EXISTS (
                SELECT 1 FROM filename_playlist_checkpoints AS checkpoint
                WHERE checkpoint.operation_id = NEW.operation_id AND checkpoint.phase = 'READY'
            ) THEN RAISE(ABORT, 'filename playlist publication lacks exact ready evidence') END;
        END
    """)
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER filename_playlist_checkpoint_{action.lower()}_guard "
            f"BEFORE {action} ON {_TABLE} "
            "BEGIN SELECT RAISE(ABORT, 'filename playlist checkpoints are append-only'); END"
        )

    _add_removal_checkpoints()
    _add_conversion_checkpoints()
    _add_lossless_conversion_checkpoints()


def _add_removal_checkpoints() -> None:
    op.create_table(
        _REMOVALS,
        sa.Column("operation_id", sa.String(32), primary_key=True),
        sa.Column(
            "removal_event_sequence",
            sa.Integer(),
            sa.ForeignKey("duplicate_recovery_events.sequence"),
            nullable=False,
            unique=True,
        ),
        sa.Column("evidence_document", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(evidence_document) BETWEEN 2 AND 262144 "
            "AND json_valid(evidence_document) AND json_type(evidence_document) = 'object'",
            name="ck_removal_playlist_checkpoint_shape",
        ),
    )
    op.execute("""
        CREATE TRIGGER removal_playlist_checkpoint_insert_guard
        BEFORE INSERT ON removal_playlist_checkpoints FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM duplicate_recovery_events AS event
                WHERE event.sequence = NEW.removal_event_sequence
                  AND event.operation_id = NEW.operation_id
                  AND event.event_type = 'STARTED'
                  AND json_type(event.payload_document, '$.details.playlist_edits') = 'array'
                  AND NOT EXISTS (
                      SELECT 1 FROM duplicate_recovery_events AS later
                      WHERE later.operation_id = event.operation_id AND later.event_index > 1
                  )
                  AND mp3_cleaner_removal_playlist_evidence_valid(
                      NEW.operation_id, event.transaction_kind,
                      json_extract(event.payload_document, '$.source_path'),
                      json_extract(event.payload_document, '$.details.playlist_edits'),
                      json_extract(event.payload_document, '$.details.playlist_successor'),
                      NEW.evidence_document
                  ) = 1
            ) THEN RAISE(ABORT, 'removal playlist intent or staged evidence is invalid') END;
        END
    """)
    op.execute("""
        CREATE TRIGGER removal_playlist_event_insert_guard
        BEFORE INSERT ON duplicate_recovery_events FOR EACH ROW
        WHEN json_type(NEW.payload_document, '$.details.playlist_edits') IS NOT NULL
          OR EXISTS (
              SELECT 1 FROM duplicate_recovery_events AS prior
              WHERE prior.operation_id = NEW.operation_id AND prior.event_index = 1
                AND json_type(prior.payload_document, '$.details.playlist_edits') IS NOT NULL
          )
        BEGIN
            SELECT CASE WHEN NEW.event_type = 'STARTED' AND NOT COALESCE(
                json_array_length(NEW.payload_document, '$.details.playlist_edits') BETWEEN 1 AND 64
                AND ((NEW.transaction_kind IN ('duplicate_remove','library_delete')
                      AND json_extract(NEW.payload_document,
                                       '$.details.managed_removal_intent') = 1)
                     OR (NEW.transaction_kind = 'duplicate_restore' AND EXISTS (
                        SELECT 1 FROM duplicate_recovery_events AS parent
                        WHERE parent.operation_id = json_extract(NEW.payload_document,
                                                                   '$.details.parent_operation_id')
                          AND parent.event_type = 'COMPLETED'
                          AND parent.transaction_kind IN ('duplicate_remove','library_delete')
                          AND json_extract(parent.payload_document, '$.source_path') =
                              json_extract(NEW.payload_document, '$.source_path')
                          AND json_extract(parent.payload_document, '$.details.playlist_edits') =
                              json_extract(NEW.payload_document, '$.details.playlist_edits')
                          AND json_extract(parent.payload_document, '$.details.playlist_successor')
                              IS json_extract(NEW.payload_document, '$.details.playlist_successor')
                     ) AND NOT EXISTS (
                        SELECT 1 FROM duplicate_recovery_events AS prior_restore
                        WHERE prior_restore.transaction_kind = 'duplicate_restore'
                          AND prior_restore.operation_id != NEW.operation_id
                          AND json_extract(prior_restore.payload_document,
                                              '$.details.parent_operation_id') =
                              json_extract(NEW.payload_document, '$.details.parent_operation_id')
                          AND prior_restore.event_type != 'FAILED'
                          AND prior_restore.event_index = (
                              SELECT MAX(last.event_index) FROM duplicate_recovery_events AS last
                              WHERE last.operation_id = prior_restore.operation_id
                          )
                     ))), 0
            ) THEN RAISE(ABORT, 'removal playlist plan lacks its exact authority') END;
            SELECT CASE WHEN NEW.event_type = 'COMPLETED' AND (
                NOT EXISTS (SELECT 1 FROM removal_playlist_checkpoints AS prepared
                            WHERE prepared.operation_id = NEW.operation_id)
                OR NOT EXISTS (
                    SELECT 1 FROM duplicate_recovery_events AS prior
                    WHERE prior.operation_id = NEW.operation_id AND prior.event_index = 1
                      AND json_extract(prior.payload_document, '$.details.playlist_edits') =
                          json_extract(NEW.payload_document, '$.details.playlist_edits')
                      AND json_extract(prior.payload_document, '$.details.playlist_successor') IS
                          json_extract(NEW.payload_document, '$.details.playlist_successor')
                )
            ) THEN RAISE(ABORT, 'removal playlist completion requires its prepared plan') END;
        END
    """)
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER removal_playlist_checkpoint_{action.lower()}_guard "
            f"BEFORE {action} ON {_REMOVALS} "
            "BEGIN SELECT RAISE(ABORT, 'removal playlist checkpoints are append-only'); END"
        )


def _add_conversion_checkpoints() -> None:
    op.create_table(
        _CONVERSIONS,
        sa.Column(
            "conversion_event_sequence",
            sa.Integer(),
            sa.ForeignKey("format_conversion_events.sequence"),
            primary_key=True,
        ),
        sa.Column("conversion_id", sa.String(32), nullable=False),
        sa.Column("phase", sa.String(16), nullable=False),
        sa.Column("evidence_document", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "length(conversion_id) = 32 AND conversion_id NOT GLOB '*[^0-9a-f]*' "
            "AND phase IN ('STAGED','UNDO_STARTED') "
            "AND length(CAST(evidence_document AS BLOB)) BETWEEN 2 AND 262144 "
            "AND json_valid(evidence_document) AND json_type(evidence_document) = 'object'",
            name="ck_format_conversion_playlist_checkpoint_shape",
        ),
        sa.Index("ix_conversion_playlist_conversion", "conversion_id", "phase"),
    )
    op.execute("""
        CREATE TRIGGER format_conversion_playlist_checkpoint_insert_guard
        BEFORE INSERT ON format_conversion_playlist_checkpoints FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM format_conversion_events AS event
                JOIN format_conversion_events AS initial
                  ON initial.conversion_id = event.conversion_id AND initial.event_index = 1
                WHERE event.sequence = NEW.conversion_event_sequence
                  AND event.conversion_id = NEW.conversion_id
                  AND event.event_type = NEW.phase
                  AND event.event_index = (
                      SELECT MAX(last.event_index) FROM format_conversion_events AS last
                      WHERE last.conversion_id = event.conversion_id
                  )
                  AND json_type(initial.payload_document, '$.details.playlist_bound') = 'true'
                  AND json_type(initial.payload_document, '$.details.retire_source') = 'true'
                  AND json_type(initial.payload_document, '$.details.write_kind') IS NULL
                  AND mp3_cleaner_conversion_playlist_evidence_valid(
                      NEW.conversion_id, NEW.phase, initial.source_path,
                      json_extract(initial.payload_document, '$.details.target'),
                      json_extract(initial.payload_document, '$.details.recovery_root'),
                      NEW.evidence_document
                  ) = 1
                  AND (NEW.phase = 'STAGED' OR EXISTS (
                      SELECT 1 FROM format_conversion_playlist_checkpoints AS forward
                      WHERE forward.conversion_id = NEW.conversion_id
                        AND forward.phase = 'STAGED'
                        AND json_extract(forward.evidence_document, '$.edits') =
                            json_extract(NEW.evidence_document, '$.edits')
                  ))
            ) THEN RAISE(ABORT, 'conversion playlist intent or exact evidence is missing') END;
        END
    """)
    op.execute("""
        CREATE TRIGGER format_conversion_playlist_event_insert_guard
        BEFORE INSERT ON format_conversion_events FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_type = 'STARTED'
                AND json_type(NEW.payload_document, '$.details.playlist_bound') IS NOT NULL
                AND NOT COALESCE(
                    json_type(NEW.payload_document, '$.details.playlist_bound') = 'true'
                    AND json_type(NEW.payload_document, '$.details.retire_source') = 'true'
                    AND json_type(NEW.payload_document, '$.details.write_kind') IS NULL
                    AND json_extract(NEW.payload_document, '$.details.target') != NEW.source_path,
                    0
                ) THEN RAISE(ABORT, 'invalid conversion playlist intent') END;
            SELECT CASE WHEN NEW.event_type IN ('COMMITTED', 'UNDONE') AND EXISTS (
                SELECT 1 FROM format_conversion_events AS initial
                WHERE initial.conversion_id = NEW.conversion_id AND initial.event_index = 1
                  AND json_type(initial.payload_document, '$.details.playlist_bound') = 'true'
            ) AND NOT EXISTS (
                SELECT 1 FROM format_conversion_playlist_checkpoints AS checkpoint
                JOIN format_conversion_events AS previous
                  ON previous.sequence = checkpoint.conversion_event_sequence
                WHERE previous.conversion_id = NEW.conversion_id
                  AND previous.event_index = NEW.event_index - 1
                  AND checkpoint.phase = CASE
                      WHEN NEW.event_type = 'COMMITTED' THEN 'STAGED' ELSE 'UNDO_STARTED' END
            ) THEN RAISE(ABORT, 'conversion playlist publication requires prepared evidence') END;
        END
    """)
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER format_conversion_playlist_checkpoint_{action.lower()}_guard "
            f"BEFORE {action} ON {_CONVERSIONS} "
            "BEGIN SELECT RAISE(ABORT, 'conversion playlist checkpoints are append-only'); END"
        )


def _add_lossless_conversion_checkpoints() -> None:
    op.create_table(
        _LOSSLESS,
        sa.Column(
            "lossless_event_sequence",
            sa.Integer(),
            sa.ForeignKey("lossless_conversion_events.sequence"),
            primary_key=True,
        ),
        sa.Column("operation_id", sa.String(32), nullable=False),
        sa.Column("phase", sa.String(32), nullable=False),
        sa.Column("evidence_document", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND phase IN ('ORIGINAL_RECOVERY_INTENT','UNDO_STARTED') "
            "AND length(CAST(evidence_document AS BLOB)) BETWEEN 2 AND 262144 "
            "AND json_valid(evidence_document) AND json_type(evidence_document) = 'object'",
            name="ck_lossless_conversion_playlist_checkpoint_shape",
        ),
        sa.Index("ix_lossless_playlist_operation", "operation_id", "phase"),
    )
    op.execute("""
        CREATE TRIGGER lossless_conversion_playlist_checkpoint_insert_guard
        BEFORE INSERT ON lossless_conversion_playlist_checkpoints FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM lossless_conversion_events AS event
                JOIN lossless_conversion_events AS initial
                  ON initial.operation_id = event.operation_id AND initial.event_index = 1
                WHERE event.sequence = NEW.lossless_event_sequence
                  AND event.operation_id = NEW.operation_id
                  AND event.event_type = NEW.phase
                  AND event.event_index = (
                      SELECT MAX(last.event_index) FROM lossless_conversion_events AS last
                      WHERE last.operation_id = event.operation_id
                  )
                  AND json_type(initial.payload_document, '$.details.playlist_source_sha256')
                      = 'text'
                  AND json_type(initial.payload_document, '$.details.replace_originals') = 'true'
                  AND mp3_cleaner_conversion_playlist_evidence_valid(
                      NEW.operation_id, NEW.phase, initial.source_path,
                      json_extract(initial.payload_document, '$.details.target_path'),
                      json_extract(initial.payload_document, '$.details.recovery_directory'),
                      NEW.evidence_document
                  ) = 1
                  AND (NEW.phase = 'ORIGINAL_RECOVERY_INTENT' OR EXISTS (
                      SELECT 1 FROM lossless_conversion_playlist_checkpoints AS forward
                      WHERE forward.operation_id = NEW.operation_id
                        AND forward.phase = 'ORIGINAL_RECOVERY_INTENT'
                        AND json_extract(forward.evidence_document, '$.edits') =
                            json_extract(NEW.evidence_document, '$.edits')
                  ))
            ) THEN RAISE(ABORT, 'lossless conversion playlist evidence is invalid') END;
        END
    """)
    op.execute("""
        CREATE TRIGGER lossless_conversion_playlist_event_insert_guard
        BEFORE INSERT ON lossless_conversion_events FOR EACH ROW
        WHEN EXISTS (
            SELECT 1 FROM lossless_conversion_events AS initial
            WHERE initial.operation_id = NEW.operation_id AND initial.event_index = 1
              AND json_type(initial.payload_document, '$.details.playlist_source_sha256') = 'text'
        )
        BEGIN
            SELECT CASE WHEN NEW.event_type = 'ORIGINAL_RECOVERED' AND NOT EXISTS (
                SELECT 1 FROM lossless_conversion_playlist_checkpoints AS checkpoint
                JOIN lossless_conversion_events AS previous
                  ON previous.sequence = checkpoint.lossless_event_sequence
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND checkpoint.phase = 'ORIGINAL_RECOVERY_INTENT'
                  AND json_extract(previous.payload_document, '$.details.recovery_path') =
                      json_extract(NEW.payload_document, '$.details.recovery_path')
                  AND json_extract(previous.payload_document, '$.details.recovery_sha256') =
                      json_extract(NEW.payload_document, '$.details.recovery_sha256')
            ) THEN RAISE(ABORT, 'lossless original retirement requires its playlist evidence') END;
            SELECT CASE WHEN NEW.event_type = 'FLAC_RECOVERED' AND EXISTS (
                SELECT 1 FROM lossless_conversion_events AS original
                WHERE original.operation_id = NEW.operation_id
                  AND original.event_type = 'ORIGINAL_RECOVERED'
            ) AND NOT EXISTS (
                SELECT 1 FROM lossless_conversion_playlist_checkpoints AS checkpoint
                JOIN lossless_conversion_events AS undo_start
                  ON undo_start.sequence = checkpoint.lossless_event_sequence
                WHERE undo_start.operation_id = NEW.operation_id
                  AND checkpoint.phase = 'UNDO_STARTED'
                  AND undo_start.event_index = (
                      SELECT MAX(recent.event_index) FROM lossless_conversion_events AS recent
                      WHERE recent.operation_id = NEW.operation_id
                        AND recent.event_type = 'UNDO_STARTED'
                  )
            ) THEN RAISE(ABORT, 'lossless conversion Undo requires its playlist evidence') END;
        END
    """)
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER lossless_conversion_playlist_checkpoint_{action.lower()}_guard "
            f"BEFORE {action} ON {_LOSSLESS} "
            "BEGIN SELECT RAISE(ABORT, "
            "'lossless conversion playlist checkpoints are append-only'); END"
        )


def downgrade() -> None:
    remaining = op.get_bind().execute(
        sa.text(
            "SELECT 1 FROM filename_playlist_checkpoints UNION ALL "
            "SELECT 1 FROM removal_playlist_checkpoints UNION ALL "
            "SELECT 1 FROM format_conversion_playlist_checkpoints UNION ALL "
            "SELECT 1 FROM lossless_conversion_playlist_checkpoints LIMIT 1"
        )
    )
    if remaining.first() is not None:
        raise RuntimeError("Downgrade would discard playlist recovery evidence.")
    op.execute("DROP TRIGGER lossless_conversion_playlist_event_insert_guard")
    op.drop_table(_LOSSLESS)
    op.execute("DROP TRIGGER format_conversion_playlist_event_insert_guard")
    op.drop_table(_CONVERSIONS)
    op.execute("DROP TRIGGER removal_playlist_event_insert_guard")
    op.drop_table(_REMOVALS)
    op.execute("DROP TRIGGER filename_playlist_rename_event_insert_guard")
    op.drop_table(_TABLE)
