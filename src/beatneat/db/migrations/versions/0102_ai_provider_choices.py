"""Allow the new provider IDs in AI evidence and spend.

Revision ID: 0102_ai_provider_choices
Revises: 0101_decode_verifications

SQLite recreates the three evidence tables to replace their CHECK constraints. Existing evidence,
indexes, unique keys and the report's inventory foreign key are copied by Alembic. A downgrade
with newer provider rows is refused before any table changes because those rows cannot be
represented on the older schema.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0102_ai_provider_choices"
down_revision = "0101_decode_verifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The recreated report table's inventory foreign key is checked here. No database-wide scan.
FOREIGN_KEY_CHECK_AFTER = False

_LEGACY_PROVIDERS = ("claude", "ollama")
_REPORT_PROVIDERS = (*_LEGACY_PROVIDERS, "openai", "lm_studio", "xai", "openai_compatible")
_COVER_PROVIDERS = (*_REPORT_PROVIDERS, "gemini")
_TABLES = (
    ("ai_research_reports", _REPORT_PROVIDERS),
    ("ai_cover_readings", _COVER_PROVIDERS),
    ("ai_evidence_spend", _COVER_PROVIDERS),
)


def _predicate(providers: tuple[str, ...]) -> str:
    return "provider IN (" + ", ".join(f"'{provider}'" for provider in providers) + ")"


def _replace(table: str, previous: tuple[str, ...], current: tuple[str, ...]) -> None:
    constraint = f"ck_{table}_shape"
    checks = sa.inspect(op.get_bind()).get_check_constraints(table)
    sql = next(check["sqltext"] for check in checks if check["name"] == constraint)
    old = _predicate(previous)
    if sql.count(old) != 1:
        raise RuntimeError("The AI evidence provider check did not have the expected shape.")
    with op.batch_alter_table(table, recreate="always") as batch:
        batch.drop_constraint(constraint, type_="check")
        batch.create_check_constraint(constraint, sql.replace(old, _predicate(current)))


def upgrade() -> None:
    connection = op.get_bind()
    # Keep the rebuild and validation together even with SQLite's legacy DDL transactions.
    with connection.begin_nested():
        for table, providers in _TABLES:
            _replace(table, _LEGACY_PROVIDERS, providers)
        if connection.exec_driver_sql("PRAGMA foreign_key_check('ai_research_reports')").first():
            raise RuntimeError("SQLite foreign-key validation failed for ai_research_reports.")


def downgrade() -> None:
    connection = op.get_bind()
    for table, _ in _TABLES:
        evidence = sa.table(table, sa.column("provider"))
        newer = (
            sa.select(evidence.c.provider)
            .where(evidence.c.provider.not_in(_LEGACY_PROVIDERS))
            .limit(1)
        )
        if connection.scalar(newer) is not None:
            raise RuntimeError(
                "This database has AI evidence from newer providers and cannot be downgraded."
            )
    for table, providers in _TABLES:
        _replace(table, providers, _LEGACY_PROVIDERS)
