"""Index file Apply events by the Review decision they consume (0.7.57).

Revision ID: 0064_file_apply_decision_index
Revises: 0063_artist_name_authority

Every metadata Apply asks twice whether its Review decision already has a live or committed
Apply: ``FileTransactionEventStore.latest_blocking_apply_for_decision`` before the intent, and the
``trg_file_apply_single_live_decision`` trigger when the intent is inserted. Both compared
``json_extract(json_extract(payload_document, '$.manifest_document'), '$.decision_id')`` of
every file Apply event, so each read and parsed the whole journal twice per file: on a journal of
about 216,000 events (710 MB of payloads) 1.37 s and 1.30 s of every file of a 256-file release-id
repair (about 4.1 s a file), and it grew with every write. The index holds exactly that
expression for file Apply events; the trigger and the query (written with the same literal
paths) find the decision's events through it. Derived data only: no event or payload changes,
and the trigger's rule is unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0064_file_apply_decision_index"
down_revision = "0063_artist_name_authority"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_file_event_apply_decision"
# The expression and the partial condition must stay exactly the ones the trigger
# ``trg_file_apply_single_live_decision`` and ``db/file_transaction_repository`` compare with
# (literal paths and kind): SQLite uses an expression index only for an identical expression.
DECISION_EXPRESSION = (
    "json_extract(json_extract(payload_document, '$.manifest_document'), '$.decision_id')"
)
CREATE_INDEX = (
    f"CREATE INDEX {INDEX_NAME} ON file_transaction_events ({DECISION_EXPRESSION}) "
    "WHERE transaction_kind = 'file_apply'"
)


def upgrade() -> None:
    op.execute(CREATE_INDEX)


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="file_transaction_events")
