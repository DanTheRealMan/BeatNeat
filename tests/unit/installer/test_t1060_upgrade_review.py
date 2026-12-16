"""A previously saved installer answer must leave the upgrade's permission intact."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from tests.migration_head import migration_scripts
from tests.unit.db.test_ai_app_access_migration import _AFTER, _ASKED, _BEFORE, _USED, _Apps

from beatneat.ai_app_choice import library_choice
from beatneat.db.engine import create_session_factory
from beatneat.installer import bridge, system
from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.layout import InstallLayout
from beatneat.installer.options import options_from_answers
from beatneat.installer.planner import Detected, ai_app_steps

pytestmark = [pytest.mark.real_migrations, pytest.mark.ai_apps_default]


@pytest.mark.parametrize("prior_job", [True, False])
def test_legacy_registration_does_not_override_the_migration(
    make_env: Callable[[], InstallerEnvironment], monkeypatch: pytest.MonkeyPatch, prior_job: bool
) -> None:
    # Case A has a real MCP history but no remaining local entry. Case B is an untouched library
    # on a computer with a local entry. The migration distinguishes the two.
    monkeypatch.setattr(system, "apps_on_this_computer", lambda: _Apps(not prior_job))
    env = make_env()
    path = env.locations.database_path
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{path.as_posix()}"
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, _BEFORE)
    if prior_job:
        engine = create_engine(url)
        try:
            with engine.begin() as connection:
                connection.execute(text(_USED["settings"]))
                connection.execute(text(_ASKED))
        finally:
            engine.dispose()
    detected = Detected(platform=env.platform, machine="AMD64")
    detected.ai_apps = {"claude_code": "found", "codex": "found" if prior_job else "connected"}
    detected.ai_app_access = library_choice(path)
    options = options_from_answers({"register_mcp": True})
    assert options.ai_apps_may_apply is None
    plan = ai_app_steps(
        env, InstallLayout(env.locations.default_install_root), options, detected, "test"
    )
    command.upgrade(config, _AFTER)
    assert library_choice(path).may_apply == prior_job

    # Setup runs the planned choice after the migration. Use the bridge in this process.
    engine = create_engine(url)
    try:
        fake = SimpleNamespace(session_factory=create_session_factory(engine), close=lambda: None)
        monkeypatch.setattr(bridge, "_service", lambda: fake)
        for step in plan:
            if step.kind == "ai_apps.may_apply":
                bridge._ai_apps(step.params)
    finally:
        engine.dispose()
    assert library_choice(path).may_apply == prior_job
