"""Keep SQLite schema changes together with the Alembic version update."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps

from alembic import op


def atomic_step(step: Callable[[], None]) -> Callable[[], None]:
    """Start the outer transaction before the first DDL. Leave its commit to Alembic.

    ``env.py`` begins every revision's transaction since 0.9.10, so a new revision needs none."""

    @wraps(step)
    def run() -> None:
        connection = op.get_bind()
        driver = connection.connection.driver_connection
        if driver is not None and not driver.in_transaction:
            connection.exec_driver_sql("BEGIN")
        with connection.begin_nested():
            step()

    return run
