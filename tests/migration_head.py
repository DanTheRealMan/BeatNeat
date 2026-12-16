"""The packaged migration head, read from the migrations (0.8.36, part LM).

Tests that pin "the database is at the head" compare with :data:`HEAD_REVISION` instead of a
revision literal, so adding or renumbering a revision changes no test. Two heads (a revision
added beside another before it is chained) fail at import, as they would at any start.
"""

from __future__ import annotations

from importlib import resources

from alembic.config import Config
from alembic.script import ScriptDirectory


def migration_scripts() -> ScriptDirectory:
    """The packaged migrations as Alembic reads them."""

    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    return ScriptDirectory.from_config(config)


def _head() -> str:
    head = migration_scripts().get_current_head()
    if head is None:
        raise RuntimeError("The packaged migrations have no head.")
    return head


HEAD_REVISION = _head()
