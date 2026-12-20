"""AI evidence: research reports, cover readings and their spend (0.8.37 part AI).

Revision ID: 0099_ai_evidence
Revises: 0098_candidate_evidence_confidence

Owner decisions A3 (an AI web research report for hard tracks, Claude or a local model through
Ollama) and A5 (cover image understanding, a local or a cloud model). Both are evidence only:
nothing here is a write authority, and no media, tag or Review decision depends on a row.

* ``ai_research_reports``: one answer per track identity (``track_key``: the tag values, the
  length and, when the user chose to send them, the file and folder names), provider, model and
  prompt version. ``dossier`` is exactly the text that was sent; ``document`` the parsed report
  (summary, candidates with their verified sources), JSON. ``status``: ``answered``,
  ``unreadable`` (the answer was not the asked shape), ``refused`` (the provider declined) or
  ``failed`` (no answer; a later run asks again). ``inventory_record_id`` names the track that
  asked (``SET NULL`` when its row goes).
* ``ai_cover_readings``: one reading per picture (``image_sha256``: the SHA-256 of the picture's
  bytes as embedded), provider, model and prompt version; identical covers of an album are read
  once.
* ``ai_evidence_spend``: one row per request sent, paid or local (tokens, web searches and the
  cost in micro-dollars), with its calendar month (UTC) for the monthly budget. Nothing deletes
  from it.

Plain SQL types and plain CHECK constraints only (SQLite 3.37.2, the portability floor; no
application function, so ``quick_check`` and ``VACUUM INTO`` work without the application). The
downgrade drops the three tables: they hold evidence that can be asked again, and their spend is
history only this feature reads.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# The revision's number, in this one place (a renumber at a merge changes this line, the file's
# name and ``down_revision``); the tests find the revision by its name.
NUMBER = "0099"
NAME = "ai_evidence"
revision = f"{NUMBER}_{NAME}"
down_revision = "0098_candidate_evidence_confidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# New empty tables: no existing row or foreign key changes (the start skips the check after it).
FOREIGN_KEY_CHECK_AFTER = False

REPORT_STATUSES = ("answered", "unreadable", "refused", "failed")
READING_STATUSES = ("answered", "unreadable", "refused", "failed")
PROVIDERS = ("claude", "ollama")
FEATURES = ("research_report", "cover_reading")


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.create_table(
        "ai_research_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("track_key", sa.String(100), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("prompt_version", sa.String(40), nullable=False),
        sa.Column(
            "inventory_record_id",
            sa.Integer(),
            sa.ForeignKey("inventory_records.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("dossier", sa.Text(), nullable=False),
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("web_searches", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_microusd", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("run_id", sa.String(32), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.UniqueConstraint(
            "track_key",
            "provider",
            "model",
            "prompt_version",
            name="uq_ai_research_reports_identity",
        ),
        sa.CheckConstraint(
            f"status IN ({_quoted(REPORT_STATUSES)}) AND provider IN ({_quoted(PROVIDERS)}) "
            "AND length(track_key) BETWEEN 8 AND 100 AND length(model) BETWEEN 1 AND 128 "
            "AND length(prompt_version) BETWEEN 1 AND 40 "
            "AND length(dossier) BETWEEN 1 AND 20000 "
            "AND length(document) BETWEEN 2 AND 200000 AND json_valid(document) "
            "AND (error IS NULL OR length(error) <= 2000) "
            "AND input_tokens >= 0 AND output_tokens >= 0 AND web_searches >= 0 "
            "AND cost_microusd >= 0",
            name="ck_ai_research_reports_shape",
        ),
    )
    op.create_index(
        "ix_ai_research_reports_inventory",
        "ai_research_reports",
        ["inventory_record_id", "created_at"],
    )
    op.create_table(
        "ai_cover_readings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("image_sha256", sa.String(64), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("prompt_version", sa.String(40), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_microusd", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("run_id", sa.String(32), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.UniqueConstraint(
            "image_sha256",
            "provider",
            "model",
            "prompt_version",
            name="uq_ai_cover_readings_identity",
        ),
        sa.CheckConstraint(
            f"status IN ({_quoted(READING_STATUSES)}) AND provider IN ({_quoted(PROVIDERS)}) "
            "AND length(image_sha256) = 64 AND length(model) BETWEEN 1 AND 128 "
            "AND length(prompt_version) BETWEEN 1 AND 40 "
            "AND length(document) BETWEEN 2 AND 100000 AND json_valid(document) "
            "AND (error IS NULL OR length(error) <= 2000) "
            "AND (width IS NULL OR width > 0) AND (height IS NULL OR height > 0) "
            "AND input_tokens >= 0 AND output_tokens >= 0 AND cost_microusd >= 0",
            name="ck_ai_cover_readings_shape",
        ),
    )
    op.create_table(
        "ai_evidence_spend",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("feature", sa.String(16), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("run_id", sa.String(32), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("web_searches", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_microusd", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("month", sa.String(7), nullable=False),
        sa.Column("recorded_at", sa.String(40), nullable=False),
        sa.CheckConstraint(
            f"feature IN ({_quoted(FEATURES)}) AND provider IN ({_quoted(PROVIDERS)}) "
            "AND length(model) BETWEEN 1 AND 128 AND length(month) = 7 "
            "AND input_tokens >= 0 AND output_tokens >= 0 AND web_searches >= 0 "
            "AND cost_microusd >= 0",
            name="ck_ai_evidence_spend_shape",
        ),
    )
    op.create_index(
        "ix_ai_evidence_spend_month", "ai_evidence_spend", ["feature", "month", "run_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_ai_evidence_spend_month", table_name="ai_evidence_spend")
    op.drop_table("ai_evidence_spend")
    op.drop_table("ai_cover_readings")
    op.drop_index("ix_ai_research_reports_inventory", table_name="ai_research_reports")
    op.drop_table("ai_research_reports")
