"""JRiver phase 2 across the service, Home, Duplicates and MCP (0.8.64)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.fake_mcws import FakeMCWS

from beatneat.application.home_status import HomeProviderHealth, ProviderHealth
from beatneat.application.jriver_follow_up import JRiverFollowUp
from beatneat.application.media_server_health import read_media_server_health
from beatneat.automation import interface_map
from beatneat.automation.duplicate_copy_operations import (
    JRIVER_REMOVAL_NOTE,
    DuplicateCopyOperations,
)
from beatneat.automation.jriver_operations import JRiverOperations
from beatneat.automation.service import _CAPABILITIES
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.duplicates_controller import removal_confirmation
from beatneat.ui.home_configuration import _media_rows

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
SERVER_ROOT = r"M:\Music"


class Password:
    def resolve(self, _reference: str) -> str:
        return '["mp3cleaner", "test-password"]'


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


def _settings(url: str, local: Path, **values: Any) -> UserSettings:
    return UserSettings.model_validate(
        {
            "media_server_jriver": {
                "enabled": True,
                "url": url,
                "mappings": [{"local_root": str(local), "server_root": SERVER_ROOT}],
            },
            **values,
        }
    )


def test_a_copy_whose_history_was_not_carried_is_a_home_warning_naming_it(
    tmp_path: Path, fake: FakeMCWS
) -> None:
    database = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(database)
        local = tmp_path / "Music"
        settings = _settings(fake.url, local)
        removed = str(local / "A" / "01 - Song.mp3")
        removals = {
            ("a" * 32, removed): {
                "kept_path": str(local / "A" / "01 - Song.flac"),
                "playlist_target": str(local / "A" / "01 - Song.flac"),
                "destination": "managed_recovery",
            }
        }
        follow_up = JRiverFollowUp(
            factory,
            lambda: settings,
            credentials=Password(),
            pace=lambda _per_second: None,
            file_exists=lambda _path: False,
            removal=lambda receipt, path: removals.get((receipt, path)),
        )
        operations = JRiverOperations(
            factory, lambda: settings, health_data_directory=tmp_path, follow_up=follow_up
        )
        fake.add(SERVER_ROOT + r"\A\01 - Song.flac")
        follow_up.queue({"a" * 32: ([(removed, "deleted")], [])})
        preview = operations.preview_waiting()
        sent = operations.send_waiting(preview["confirmation_id"])
        assert sent["not_carried"] == [removed]
        assert "could not be carried" in sent["warnings"][0]
        (health,) = read_media_server_health(settings, tmp_path)
        assert health.state == "history_not_carried" and health.detail == "01 - Song.mp3"
        rows: list[Any] = []
        providers = HomeProviderHealth(
            musicbrainz=ProviderHealth("ok"),
            plex=ProviderHealth("off"),
            other_servers=(health,),
        )
        _media_rows(rows, providers, 0, datetime.now(UTC))
        row = next(row for row in rows if row.label == "JRiver")
        assert row.tone == "attention" and not row.failing  # a warning, not a failure
        assert "01 - Song.mp3" in row.need and row.state == "History not carried"
    finally:
        database.dispose()


def test_the_removal_preview_only_says_the_history_will_be_carried(tmp_path: Path) -> None:
    on = _settings("http://127.0.0.1:52199", tmp_path / "Music")
    planned = {"authority": {"user_data": {"duplicate_copies_carry_user_data": "carry_or_refuse"}}}
    service: Any = SimpleNamespace(_settings=lambda: on)
    operations = DuplicateCopyOperations(service)
    # Nothing is read from JRiver: the line comes from the settings alone.
    assert operations._media_server_notes(planned, [object()]) == [JRIVER_REMOVAL_NOTE]  # type: ignore[list-item]
    assert JRIVER_REMOVAL_NOTE == "JRiver history will be carried to the kept copy."
    assert operations._media_server_notes(planned, []) == []
    off = {"authority": {"user_data": {"duplicate_copies_carry_user_data": "off"}}}
    assert operations._media_server_notes(off, [object()]) == []  # type: ignore[list-item]
    disabled: Any = SimpleNamespace(_settings=UserSettings)
    assert DuplicateCopyOperations(disabled)._media_server_notes(planned, [object()]) == []  # type: ignore[list-item]
    spec = removal_confirmation(
        {"groups": [], "files_removed": 1, "media_server_notes": [JRIVER_REMOVAL_NOTE]}
    )
    assert JRIVER_REMOVAL_NOTE in spec.steps


def test_an_operation_that_can_remove_library_entries_is_destructive() -> None:
    tools = interface_map.mcp_tools()
    send = tools["media_servers_waiting_send"].annotations
    assert send is not None and send.destructive_hint is True
    catalog = {item.name: item for item in _CAPABILITIES}
    assert "destructive" in catalog["media_servers.waiting.send"].summary


REPAIR_OPERATIONS = {
    "media_servers.jriver.playlists.repair.preview": (
        "POST",
        "/v1/media-servers/jriver/playlists/repair/preview",
    ),
    "media_servers.jriver.playlists.repair.execute": (
        "POST",
        "/v1/media-servers/jriver/playlists/repair/execute",
    ),
    "media_servers.jriver.playlists.repair.undo": (
        "POST",
        "/v1/media-servers/jriver/playlists/repair/undo",
    ),
    "media_servers.jriver.playlists.journal": ("GET", "/v1/media-servers/jriver/playlists/journal"),
}


def test_every_repair_operation_has_a_route_a_tool_a_run_and_its_flags() -> None:
    from beatneat.application.run_names import RUN_KINDS
    from beatneat.automation.runs import RUN_SPECS

    catalog = {item.name: item for item in _CAPABILITIES}
    tools = interface_map.mcp_tools_by_operation()
    routes = interface_map.http_routes_by_operation()
    by_tool = interface_map.mcp_tools()
    for name, route in REPAIR_OPERATIONS.items():
        assert name in catalog and name in tools, name
        assert " ".join(route) in routes[name], name
        assert catalog[name].group == "media servers" and not catalog[name].mutates_media
    preview, execute, undo, journal = (catalog[name] for name in REPAIR_OPERATIONS)
    assert preview.confirmation == "preview_id" and not preview.mutates_database
    assert execute.confirmation == "preview_id" and execute.mutates_database
    assert undo.confirmation == "operation_id" and undo.mutates_database
    assert not journal.uses_network and not journal.mutates_database
    assert "destructive" in execute.summary and "Smartlists" in preview.summary
    for tool in (
        "media_servers_jriver_playlists_repair_execute",
        "media_servers_jriver_playlists_repair_undo",
    ):
        annotations = by_tool[tool].annotations
        assert annotations is not None and annotations.destructive_hint is True, tool
    spec = RUN_SPECS["media_servers.jriver.playlists.repair.execute"]
    assert spec.stop == "between_items" and spec.resume_after_stop
    assert spec.hooks == "media_server_send"
    assert RUN_KINDS["media_servers.jriver.playlists.repair.execute"].unit == "playlists"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Any]:
    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-jriver-playlists")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def test_the_repair_routes_reach_the_service(service: Any) -> None:
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app

    client = TestClient(create_api_app(service, api_token="jriver-token"))
    headers = {"Authorization": "Bearer jriver-token"}
    journal = client.get("/v1/media-servers/jriver/playlists/journal", headers=headers)
    assert journal.status_code == 200 and journal.json()["repairs"] == []
    # JRiver is off in the seeded library: refused plainly, nothing sent.
    preview = client.post(
        "/v1/media-servers/jriver/playlists/repair/preview", headers=headers, json={}
    )
    assert preview.status_code == 400
    execute = client.post(
        "/v1/media-servers/jriver/playlists/repair/execute",
        headers=headers,
        json={"confirmation_id": "f" * 32},
    )
    assert execute.status_code == 400
    undo = client.post(
        "/v1/media-servers/jriver/playlists/repair/undo",
        headers=headers,
        json={"operation_id": "e" * 32},
    )
    assert undo.status_code == 400 and "This repair is not listed here" in undo.text
    assert service.invoke("media_servers.jriver.playlists.journal", {})["count"] == 0


def test_no_setting_key_reaches_the_phase_2_user_text() -> None:
    from beatneat.ui.setting_details import SETTING_DETAILS

    for key in ("jriver_history_to_carry", "jriver_own_fields", "jriver_old_entries"):
        for sentence in SETTING_DETAILS[key].texts():
            assert "_" not in sentence and "media_servers." not in sentence, (key, sentence)
    assert UserSettings().jriver_old_entries == "keep"  # every new kind of write is opt-in
