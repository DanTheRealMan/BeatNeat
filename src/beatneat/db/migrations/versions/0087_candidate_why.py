"""The structured "why" of a research candidate (0.8.25, part W).

Revision ID: 0087_candidate_why
Revises: 0086_tool_run_workflow_history

Review explained a proposal with one sentence, ``identification_candidates.query_summary``: the
engine's fragments ("... v1" rule phrases, capability stamps, "Human review remains required.")
run together. An account that is easy to read is grouped, in order of precedence, without
codes. The engine now records a structured document beside the sentence when
it proposes a candidate (``domain/why.py``: the verdict facts, per decided value the deciding
rule, the sources it overruled and the checks it passed, each source's verdict, the rules that
ran but changed nothing, why Review is required, and the versions).

**``identification_candidates.why_json``** is a nullable TEXT column holding the engine's record
of it (``why_builder.why_record``: registry ids, facts and the file as it was, no display text;
about 1 KB), rendered with the registry when read. Existing rows keep NULL: Review maps their
sentence to the same structure when it reads them (``application/why_builder.py``), so nothing is
rewritten and no history changes. The sentence stays as it is (compatibility, "Copy as text").

Additive and reversible: the downgrade drops the column (``ALTER TABLE ... DROP COLUMN``, SQLite
3.35+; the portability floor is 3.37.2). No index, trigger or view names the column, and the
history guards of migration 0069 (``protect_identification_candidate_history``) only watch
deletes, so neither direction touches them. Plain SQL only.

Built on 0085 while part T's 0086 was in flight; re-chained onto 0086 at the merge.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0087_candidate_why"
down_revision = "0086_tool_run_workflow_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE identification_candidates ADD COLUMN why_json TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE identification_candidates DROP COLUMN why_json")
