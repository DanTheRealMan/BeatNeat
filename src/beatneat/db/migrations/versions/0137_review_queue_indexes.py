"""Cover the candidate and evidence lookups used by a Review queue read.

Revision ID: 0137_review_queue_indexes
Revises: 0136_browser_apply_consent

The candidate lookup needs its run, state, scores and release ID to choose a row.
The evidence lookup uses its candidate and kind. Neither index changes stored values.

0.8.62 composed it after 0136_browser_apply_consent (it was built on 0135_video_track_checks;
its number stayed 0137, only ``down_revision`` changed). The tests find it by :data:`NAME`.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

NUMBER = "0137"
NAME = "review_queue_indexes"
revision = f"{NUMBER}_{NAME}"
down_revision = "0136_browser_apply_consent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False

CANDIDATE_INDEX = "ix_review_candidate_scope"
EVIDENCE_INDEX = "ix_review_evidence_kind"


def upgrade() -> None:
    op.create_index(
        CANDIDATE_INDEX,
        "identification_candidates",
        [
            "inventory_record_id",
            "status",
            "identification_run_id",
            "release_confidence_score",
            "confidence_score",
            "rank",
            "id",
            "provider_release_id",
        ],
    )
    op.create_index(EVIDENCE_INDEX, "candidate_evidence", ["candidate_id", "kind"])


def downgrade() -> None:
    op.drop_index(EVIDENCE_INDEX, table_name="candidate_evidence")
    op.drop_index(CANDIDATE_INDEX, table_name="identification_candidates")
