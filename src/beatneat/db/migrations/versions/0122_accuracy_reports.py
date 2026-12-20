"""Keep the monthly accuracy reports and the evidence confidence models a refit made.

Revision ID: 0122_accuracy_reports
Revises: 0121_mood_axes

``accuracy_reports`` holds one compact row per report (``application/accuracy_report``): when it
was made, its decision window, the model it measured, the confident band's count and right
answers (for the history line without reading the documents), whether the band fell behind and
whether a refit was suggested, and the report as one JSON document. A report reads decisions; it
never authorizes a write.

``evidence_confidence_models`` holds the models a refit preview fitted
(``application/evidence_confidence_refit``): ``previewed`` (waiting for a confirmed apply),
``active`` (the model research uses; at most one), ``retired`` (replaced by a later apply) and
``undone`` (its apply was undone). No active row means the model shipped with the app. Each row
names the model it was compared with and the row active before it, which Undo restores.
Downgrade drops both tables: the shipped model applies again.
"""

from __future__ import annotations

from alembic import op

revision = "0122_accuracy_reports"
down_revision = "0121_mood_axes"
branch_labels = None
depends_on = None
# Upgrade adds empty tables. It changes no foreign keys on existing rows.
FOREIGN_KEY_CHECK_AFTER = False

_HEX = "length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*'"

_CREATE_REPORTS = f"""
CREATE TABLE accuracy_reports (
    id TEXT PRIMARY KEY CHECK ({_HEX.format(column="id")}),
    created_at TEXT NOT NULL CHECK (length(created_at) BETWEEN 19 AND 40),
    window_days INTEGER NOT NULL CHECK (window_days BETWEEN 1 AND 3650),
    model TEXT NOT NULL CHECK (length(model) BETWEEN 1 AND 200),
    confident_count INTEGER NOT NULL CHECK (confident_count >= 0),
    confident_right INTEGER NOT NULL CHECK (confident_right BETWEEN 0 AND confident_count),
    falls_behind INTEGER NOT NULL CHECK (falls_behind IN (0, 1)),
    refit_suggested INTEGER NOT NULL CHECK (refit_suggested IN (0, 1)),
    document TEXT NOT NULL CHECK (
        length(document) BETWEEN 2 AND 262144 AND json_valid(document)
        AND json_type(document) = 'object'
    )
)
"""

_CREATE_MODELS = f"""
CREATE TABLE evidence_confidence_models (
    id TEXT PRIMARY KEY CHECK ({_HEX.format(column="id")}),
    name TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    status TEXT NOT NULL CHECK (status IN ('previewed', 'active', 'retired', 'undone')),
    based_on TEXT NOT NULL CHECK (length(based_on) BETWEEN 1 AND 200),
    previous_id TEXT CHECK (previous_id IS NULL OR ({_HEX.format(column="previous_id")})),
    examples INTEGER NOT NULL CHECK (examples >= 0),
    document TEXT NOT NULL CHECK (
        length(document) BETWEEN 2 AND 4194304 AND json_valid(document)
        AND json_type(document) = 'object'
    ),
    metrics TEXT NOT NULL CHECK (
        length(metrics) BETWEEN 2 AND 262144 AND json_valid(metrics)
        AND json_type(metrics) = 'object'
    ),
    created_at TEXT NOT NULL CHECK (length(created_at) BETWEEN 19 AND 40),
    applied_at TEXT,
    operation_id TEXT UNIQUE CHECK (
        operation_id IS NULL OR ({_HEX.format(column="operation_id")})
    ),
    undone_at TEXT,
    CHECK ((status = 'previewed') = (applied_at IS NULL)),
    CHECK ((status = 'previewed') = (operation_id IS NULL)),
    CHECK ((status = 'undone') = (undone_at IS NOT NULL))
)
"""


def upgrade() -> None:
    op.execute(_CREATE_REPORTS)
    op.execute("CREATE INDEX ix_accuracy_reports_created ON accuracy_reports (created_at, id)")
    op.execute(_CREATE_MODELS)
    op.execute(
        "CREATE UNIQUE INDEX ux_evidence_confidence_models_active "
        "ON evidence_confidence_models (status) WHERE status = 'active'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ux_evidence_confidence_models_active")
    op.execute("DROP TABLE evidence_confidence_models")
    op.execute("DROP INDEX ix_accuracy_reports_created")
    op.execute("DROP TABLE accuracy_reports")
