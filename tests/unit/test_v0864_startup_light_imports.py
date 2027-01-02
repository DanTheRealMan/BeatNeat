"""0.8.64: the start-up window is drawn before the program loads, so its modules stay light.

A fresh interpreter imports the start-up launch (the start-up window, the theme tokens and the
progress types): it must not load the database layer, the settings model, the main window or any
heavy library. A new import there fails here; add a module to the allowed list only when it is
as light as these (no database, no settings model, no page).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from beatneat.config import AppPaths
from beatneat.platform_paths import (
    platform_cache_dir,
    platform_data_dir,
    platform_database_path,
)

_PROBE = """
import json, sys
import {module}
print(json.dumps(sorted(sys.modules)))
"""

# Everything of the program the start-up window may load before it is drawn.
ALLOWED = frozenset(
    {
        "beatneat",
        "beatneat.application",
        "beatneat.application.interpreter_lock",
        "beatneat.application.startup_admission",
        "beatneat.application.startup_forecast",
        "beatneat.application.startup_progress",
        "beatneat.application.startup_timings",
        # The update reservation, checked on the start-up window's thread (standard library only).
        "beatneat.application.upgrade_reservation",
        # The words of a step that has said nothing for a while (plain strings, about 10 ms).
        "beatneat.application.job_progress",
        "beatneat.messages",
        "beatneat.ui.messages_tools_shared",
        "beatneat.work_wait",
        "beatneat.platform_paths",
        "beatneat.data_folders",
        "beatneat.file_locations",
        "beatneat.process_role",
        "beatneat.ui",
        "beatneat.ui.brand",
        "beatneat.ui.fonts",
        "beatneat.ui.startup_launch",
        "beatneat.ui.startup_screen",
        "beatneat.ui.widget_paint",
        # The theme tokens and the style sheet text modules they come with (plain strings).
        "beatneat.ui.theme",
        "beatneat.ui.activity_tools_styles",
        "beatneat.ui.albums_styles",
        "beatneat.ui.analytics_styles",
        "beatneat.ui.genres_time_style",
        "beatneat.ui.guidance_theme",
        "beatneat.ui.home_cards_styles",
        "beatneat.ui.home_configuration_styles",
        "beatneat.ui.library_theme",
        "beatneat.ui.review_theme",
        "beatneat.ui.settings_styles",
        "beatneat.ui.shell_styles",
        "beatneat.ui.tool_page_styles",
    }
)
HEAVY_LIBRARIES = (
    "sqlalchemy",
    "alembic",
    "pydantic",
    "pydantic_settings",
    "structlog",
    "mutagen",
    "PIL",
    "httpx",
    "fastapi",
    "uvicorn",
    "mcp",
    "keyring",
    "send2trash",
    "numpy",
    "cryptography",
    # 0.8.64 (T1015c): no SQLite library before the restore and the compaction.
    "sqlite3",
    "_sqlite3",
    "pysqlite3",
)


# The coverage measurement's own start-up hooks (pytest-cov's and coverage's): a child that
# inherits them starts coverage before the probe, and coverage loads SQLite for its data file.
_COVERAGE_HOOKS = ("COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG")


def child_environment() -> dict[str, str]:
    """The probe child's environment: offscreen Qt, and none of the coverage hooks, so the
    modules it reports are the program's own (a release matrix measures coverage)."""

    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("COV_CORE_") and name not in _COVERAGE_HOOKS
    }
    environment["QT_QPA_PLATFORM"] = "offscreen"
    return environment


def _loaded(module: str) -> set[str]:
    output = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", _PROBE.format(module=module)],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
        env=child_environment(),
    ).stdout
    return set(json.loads(output))


@pytest.mark.parametrize(
    "module",
    [
        "beatneat.ui.startup_launch",
        "beatneat.ui.startup_screen",
        # Read on the start-up window's thread before the program loads.
        "beatneat.application.startup_forecast",
        "beatneat.application.startup_timings",
        "beatneat.application.upgrade_reservation",
    ],
)
def test_the_start_up_window_loads_no_heavy_module(module: str) -> None:
    loaded = _loaded(module)
    program = {name for name in loaded if name == "beatneat" or name.startswith("beatneat.")}
    assert program <= ALLOWED, sorted(program - ALLOWED)
    heavy = sorted(
        name
        for name in loaded
        for library in HEAVY_LIBRARIES
        if name == library or name.startswith(library + ".")
    )
    assert not heavy, heavy


def test_status_icon_stays_light_until_a_window_opens() -> None:
    loaded = _loaded("beatneat.tray_runtime, beatneat.application.local_mirror, beatneat.ui.tray")
    forbidden = (
        *HEAVY_LIBRARIES,
        "beatneat.application.activity_feed",
        "beatneat.db",
        "beatneat.ui.tray_panel",
        "beatneat.ui.tray_health",
        "beatneat.ui.main_window",
    )
    assert not sorted(
        name
        for name in loaded
        if any(name == mod or name.startswith(mod + ".") for mod in forbidden)
    )


def test_the_start_up_window_finds_the_folders_the_program_uses() -> None:
    paths = AppPaths.from_platform()
    assert platform_data_dir() == paths.data_dir
    assert platform_cache_dir() == paths.cache_dir
    assert platform_database_path() == paths.database_path


def test_the_saved_settings_reader_needs_neither_the_model_nor_the_orm() -> None:
    loaded = _loaded("beatneat.db.saved_settings")
    assert "beatneat.config" not in loaded
    assert not any(name == "sqlalchemy" or name.startswith("sqlalchemy.") for name in loaded)


def test_the_saved_settings_document_is_read_without_the_settings_model(tmp_path: Path) -> None:
    from beatneat.config import UserSettings
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.saved_settings import read_saved_settings_document
    from beatneat.db.settings_repository import UserSettingsRepository

    database = tmp_path / "library.sqlite3"
    engine = create_database(database)
    try:
        with create_session_factory(engine)() as session:
            UserSettingsRepository(session).save(
                UserSettings(startup_screen="always", theme="light", font_size="large")
            )
            session.commit()
    finally:
        engine.dispose()
    document = read_saved_settings_document(database)
    assert document is not None
    assert (document["startup_screen"], document["theme"], document["font_size"]) == (
        "always",
        "light",
        "large",
    )
    assert read_saved_settings_document(tmp_path / "missing.sqlite3") is None
