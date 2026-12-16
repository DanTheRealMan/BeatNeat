"""A candidate's evidence confidence (0.8.37, part AC2).

Revision ID: 0098_candidate_evidence_confidence
Revises: 0097_evidence_reopen_index

Research's ``confidence_score`` measures how well a recording matches the cues; the album and
the year never enter it, and reviewers kept proposals scored 0.95 or more as proposed only about
89 % of the time. The owner's target (decision A1) is 95 % precision on everything shown as
confident. ``application/evidence_confidence`` computes a confidence per field (song, album,
date) from the independent kinds of evidence behind a candidate, calibrated on reviewers'
decisions; research stores it beside the candidate:

* ``identification_candidates.evidence_confidence``: the whole proposal's value (0-1; the date
  field's, which needs every field right); NULL for a candidate stored before 0.8.37 or by a
  route that has no evidence (a reviewer's own values).
* ``identification_candidates.evidence_confidence_json``: the per-field values, the kinds that
  support and contradict each field, which fields are confident and the model's name, as a small
  JSON document.

Both columns are added with SQLite's ``ALTER TABLE ... ADD COLUMN``: no row is read or
rewritten, so the step takes milliseconds on the largest table. They carry no CHECK constraint,
like ``why_json`` (0087): SQLite tests an added column's CHECK against every existing row, a scan
of the whole candidate table at the first start, and the values only ever come from the evidence
model (a number between 0 and 1 and ``json.dumps`` of its document).
``library.evidence_confidence.refresh`` fills them for candidates stored before. Downgrade drops
them (SQLite rewrites the table once).

The revision's number is :data:`NUMBER`; its tests find it by its name
(``_candidate_evidence_confidence``).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence

from alembic import op

_LOG = logging.getLogger("mp3_cleaner.db.migrations")

NUMBER = "0098"
NAME = "candidate_evidence_confidence"
revision = f"{NUMBER}_{NAME}"
down_revision = "0097_evidence_reopen_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Two added columns, no row or foreign key changed: the start skips its whole-database
# foreign-key check after this revision (db/engine.py).
FOREIGN_KEY_CHECK_AFTER = False

TABLE = "identification_candidates"
COLUMNS: tuple[tuple[str, str], ...] = (
    ("evidence_confidence", "evidence_confidence FLOAT"),
    ("evidence_confidence_json", "evidence_confidence_json TEXT"),
)


def _columns() -> set[str]:
    bind = op.get_bind()
    return {str(row[1]) for row in bind.exec_driver_sql(f"PRAGMA table_xinfo({TABLE})")}


def upgrade() -> None:
    started = time.perf_counter()
    present = _columns()
    for name, definition in COLUMNS:
        if name not in present:
            op.get_bind().exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN {definition}")
    _LOG.info(
        "Migration %s: identification_candidates.evidence_confidence added (%.3f s)",
        revision,
        time.perf_counter() - started,
    )


def downgrade() -> None:
    started = time.perf_counter()
    present = _columns()
    for name, _definition in reversed(COLUMNS):
        if name in present:
            op.get_bind().exec_driver_sql(f"ALTER TABLE {TABLE} DROP COLUMN {name}")
    _LOG.info(
        "Migration %s downgrade: identification_candidates.evidence_confidence dropped (%.3f s)",
        revision,
        time.perf_counter() - started,
    )
