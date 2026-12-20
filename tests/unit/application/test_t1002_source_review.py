"""0.8.63: Codex's T1002 review probes of the integration (synthetic fixtures only).

Each failed on b991858be before its fix: history bound to the current mapping (server root
included), no plays sources from unreadable settings, a JRiver or Kodi failure after Apply
announced, a refused downgrade that keeps 0160, and a paused copy of ratings and plays that
refuses a downgrade.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import update
from tests.migration_head import HEAD_REVISION, migration_scripts
from tests.unit.application.test_genre_history_media_server_plays import (
    JRIVER_URL,
    _copy,
    _path,
    _settings,
    library,  # noqa: F401 # a fixture
)
from tests.unit.application.test_jriver_follow_up import (  # noqa: F401 # fixtures
    World,
    fake,
    world,
)

from beatneat.application.genre_history.plays import plays_sources, source_version
from beatneat.application.genre_history.reads import default_plays_sources
from beatneat.application.media_server_settings import JRiverConnection, NetworkPathMapping
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.media_server_follow_up import (
    HistoryCopyStore,
    HistoryRow,
    MediaServerFollowUpJournal,
    server_scope,
)
from beatneat.db.models import AppSettingModel
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository
from beatneat.ui.media_server_follow_up import report_media_server_follow_up


def test_unreadable_settings_do_not_enable_history_sources(library: Any) -> None:  # noqa: F811
    factory, _, music, _ = library
    _copy(factory, "jriver", JRIVER_URL, [(_path(music, 0), 37)])
    with factory.begin() as session:
        UserSettingsRepository(session).save(UserSettings())
        session.execute(
            update(AppSettingModel)
            .where(AppSettingModel.key == USER_SETTINGS_KEY)
            .values(value="{invalid JSON")
        )

    assert default_plays_sources(factory, None) == ()


def test_same_local_root_with_a_new_server_root_rejects_old_plays(
    library: Any,  # noqa: F811
) -> None:
    factory, ids, music, _ = library
    old = _settings(music, kodi=False)
    saved = _copy(factory, "jriver", JRIVER_URL, [(_path(music, 0), 37)])
    (before,) = plays_sources(old, None)
    assert saved and before.read(factory, ids).plays == {ids[0]: 37}
    replacement = JRiverConnection(
        enabled=True,
        url=JRIVER_URL,
        mappings=(NetworkPathMapping(local_root=str(music), server_root=r"R:\Other music"),),
    )
    new = old.model_copy(update={"media_server_jriver": replacement})
    (after,) = plays_sources(new, None)

    assert after.read(factory, ids).plays == {}
    assert source_version(before, factory) != source_version(after, factory)


@pytest.mark.allow_loopback
@pytest.mark.usefixtures("jriver_verified_fake_build")
def test_jriver_preview_rejects_copy_from_a_previous_server_root(
    world: World,  # noqa: F811
) -> None:
    store = world.engine.history
    copy = store.begin("jriver", world.engine.view().scope)
    store.add(
        copy,
        [
            HistoryRow(
                world.local_path("A", "01.mp3"),
                world.server_path("A", "01.mp3"),
                "1",
                6.0,
                21,
                1_650_000_000,
            )
        ],
    )
    store.finish(copy, "completed")
    world.settings["media_server_jriver"]["mappings"][0]["server_root"] = r"R:\Other music"
    world.fake.auto_import(r"R:\Other music\B\01.mp3")
    world.move(("A", "01.mp3"), ("B", "01.mp3"))

    preview = world.engine.preview()
    assert not any(line["action"] == "carry" for line in preview["lines"])
    assert any(line.get("reason") == "no_history" for line in preview["lines"])


@pytest.mark.parametrize("server", ["jriver", "kodi"])
def test_unavailable_provider_is_announced_after_a_verified_apply(server: str) -> None:
    announcements: list[tuple[str, str]] = []

    def announce(title: str, detail: str) -> None:
        announcements.append((title, detail))

    report_media_server_follow_up(
        {"status": "reported", "servers": {server: {"status": "unavailable"}}},
        announce,
    )

    assert any(server in f"{title} {detail}".casefold() for title, detail in announcements)


@pytest.mark.migration_round_trip
def test_refused_history_downgrade_keeps_the_genre_schema(tmp_path: Path) -> None:
    database = tmp_path / "history.sqlite3"
    engine = create_database(database)
    scripts = migration_scripts()
    media = scripts.get_revision("0150_media_server_follow_up")
    assert media is not None and isinstance(media.down_revision, str)
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    factory = create_session_factory(engine)
    journal = MediaServerFollowUpJournal(factory)
    try:
        journal.start(
            server_scope("jriver", JRIVER_URL),
            "Waiting",
            {"server": "jriver", "receipts": ["a" * 32]},
        )
        engine.dispose()
        with pytest.raises(RuntimeError, match="Undo needs"):
            command.downgrade(config, media.down_revision)
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
                == HEAD_REVISION
            )
            for name in ("ix_inventory_genre_history", "ix_candidates_applied_original"):
                assert (
                    connection.exec_driver_sql(
                        "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
                    ).scalar_one()
                    == 1
                )
            assert (
                connection.exec_driver_sql(
                    "SELECT 1 FROM app_settings WHERE key = 'database-identity-v1'"
                ).scalar_one()
                == 1
            )
    finally:
        engine.dispose()


@pytest.mark.migration_round_trip
def test_a_paused_history_copy_is_protected_during_downgrade(tmp_path: Path) -> None:
    """Proposed preflight behavior for a copy whose run still offers Continue."""

    database = tmp_path / "paused-copy.sqlite3"
    engine = create_database(database)
    scripts = migration_scripts()
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    scope = server_scope("jriver", JRIVER_URL)
    store = HistoryCopyStore(create_session_factory(engine))
    try:
        copy = store.begin("jriver", scope)
        store.finish(copy, "stopped", scope=scope)
        assert store.resumable(copy, "jriver", scope)
        with engine.begin() as connection:
            runs = OperationRunRepository(connection)
            run_id = "b" * 32
            runs.insert(
                run_id=run_id,
                operation="media_servers.history_copy",
                lane=None,
                status="running",
                transport="cli",
                arguments={},
                items=[],
                owner=None,
                owner_process_id=None,
            )
            runs.update(
                run_id,
                status="paused",
                stop_reason="stopped",
                result={"checkpoint": {"jriver": {"copy_id": copy, "next": 0}}},
            )
        engine.dispose()

        with pytest.raises(RuntimeError):
            command.downgrade(config, "0140_plugins")

        assert store.resumable(copy, "jriver", scope)
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
                == HEAD_REVISION
            )
    finally:
        engine.dispose()


# ---- 0.8.63 integration: the rest of finding 3 -------------------------------------------------
class _Raising:
    """A JRiver or Kodi whose follow-up raises after the write; it records its health."""

    def __init__(self) -> None:
        self.saved: list[str] = []

    def enabled(self) -> bool:
        return True

    def follow_receipts(self, *_args: Any, **_keywords: Any) -> dict[str, Any]:
        raise RuntimeError("the program dropped the connection")

    def save_health(self, state: str, *, detail: str = "") -> None:
        self.saved.append(state)


class _NoRefresh:
    def any_integration_enabled(self) -> bool:
        return True

    def refresh_changes(self, _changes: Any) -> dict[str, Any]:
        return {}

    def check_lidarr(self, _roots: Any) -> dict[str, Any]:
        return {"status": "disabled"}


def test_a_failing_follow_up_saves_the_programs_health() -> None:
    from beatneat.automation.media_server_operations import MediaServerOperations

    jriver, kodi = _Raising(), _Raising()
    operations = MediaServerOperations(
        _NoRefresh(),  # type: ignore[arg-type]
        lambda _operation_id: ((r"M:\Music\A\01.mp3", "modified"),),
        jriver=jriver,  # type: ignore[arg-type]
        kodi=kodi,  # type: ignore[arg-type]
    )
    report = operations.refresh_receipts(["c" * 32], automatic=True)
    assert report["servers"]["jriver"] == {"status": "unavailable"}
    assert report["servers"]["kodi"] == {"status": "unavailable"}
    assert jriver.saved == ["not_answering"] and kodi.saved == ["not_answering"]


@pytest.mark.parametrize(("label", "destination"), [("JRiver", "jriver"), ("Kodi", "kodi")])
def test_a_waiting_programs_send_opens_its_waiting_changes(label: str, destination: str) -> None:
    from datetime import UTC, datetime

    from beatneat.application.home_status import HomeProviderHealth, ProviderHealth
    from beatneat.application.media_server_health import MediaServerHealth
    from beatneat.ui.home_configuration import _media_rows
    from beatneat.ui.shell_wiring import _WAITING_PREVIEWS

    providers = HomeProviderHealth(
        musicbrainz=ProviderHealth("off"),
        plex=ProviderHealth("off"),
        other_servers=(MediaServerHealth(label, "waiting", datetime.now(UTC), 2),),
    )
    rows: list[Any] = []
    _media_rows(rows, providers, 0, datetime.now(UTC))
    (row,) = [row for row in rows if row.label == label]
    assert row.action == "Send…" and row.destination == f"{destination}_waiting"
    assert _WAITING_PREVIEWS[row.destination].startswith(destination)
    assert "SendWaiting" in _WAITING_PREVIEWS[row.destination]
