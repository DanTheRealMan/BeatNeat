"""JRiver's operations across the service, HTTP, MCP and the CLI; health and Home (0.8.63)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.fake_mcws import FakeMCWS

from beatneat.application.home_status import HomeProviderHealth, ProviderHealth
from beatneat.application.jriver_follow_up import JRiverFollowUp
from beatneat.application.media_server_health import (
    MediaServerHealth,
    read_media_server_health,
    save_media_server_health,
)
from beatneat.automation import interface_map
from beatneat.automation.api import create_api_app
from beatneat.automation.jriver_operations import (
    JRiverOperations,
    history_copy_schedule,
    retry_schedule,
)
from beatneat.automation.media_server_operations import MediaServerOperations
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository
from beatneat.ui.home_configuration import _media_rows

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
OPERATIONS = {
    "media_servers.jriver.test": ("GET", "/v1/media-servers/jriver/test"),
    "media_servers.jriver.check": ("GET", "/v1/media-servers/jriver/check"),
    "media_servers.waiting": ("GET", "/v1/media-servers/waiting"),
    "media_servers.waiting.preview": ("POST", "/v1/media-servers/waiting/preview"),
    "media_servers.waiting.send": ("POST", "/v1/media-servers/waiting/send"),
    "media_servers.follow_up.undo": ("POST", "/v1/media-servers/follow-up/undo"),
    "media_servers.history_copy": ("POST", "/v1/media-servers/history-copy"),
}


class Password:
    def resolve(self, _reference: str) -> str:
        return '["mp3cleaner", "test-password"]'


def test_every_jriver_operation_has_a_route_a_tool_and_its_flags() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    tools = interface_map.mcp_tools_by_operation()
    routes = interface_map.http_routes_by_operation()
    for name, route in OPERATIONS.items():
        assert name in catalog and name in tools, name
        assert " ".join(route) in routes[name], name
        assert catalog[name].group == "media servers"
    assert catalog["media_servers.waiting"].uses_network is False
    assert catalog["media_servers.waiting.send"].confirmation == "preview_id"
    assert catalog["media_servers.follow_up.undo"].confirmation == "operation_id"
    for name in ("media_servers.jriver.test", "media_servers.jriver.check"):
        assert not (catalog[name].mutates_database or catalog[name].mutates_media), name
    assert not any(catalog[name].mutates_media for name in OPERATIONS)
    for name in ("media_servers.jriver.check", "media_servers.waiting.send"):
        assert RUN_SPECS[name].stop == "between_items"
    assert RUN_SPECS["media_servers.history_copy"].hooks == "checkpoint"
    assert RUN_SPECS["media_servers.waiting.send"].resume_after_stop


def test_no_setting_key_or_operation_id_reaches_the_user_text() -> None:
    from beatneat.ui.setting_details import SETTING_DETAILS

    keys = (
        "media_server_jriver",
        "jriver_update_mode",
        "jriver_moved_files",
        "media_server_history_copy",
        "media_server_request_pace",
        "media_server_trusted_certificates",
    )
    for key in keys:
        for sentence in SETTING_DETAILS[key].texts():
            assert "_" not in sentence.replace("\\\\", ""), (key, sentence)
            assert "media_servers." not in sentence, (key, sentence)
    for item in _CAPABILITIES:
        if item.name in OPERATIONS:
            assert not any(key in item.summary for key in keys)


@pytest.fixture
def jriver(tmp_path: Path) -> Iterator[tuple[FakeMCWS, JRiverOperations, dict[str, Any], Path]]:
    fake = FakeMCWS().start()
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    local = tmp_path / "Music"
    values: dict[str, Any] = {
        "media_server_jriver": {
            "enabled": True,
            "url": fake.url,
            "mappings": [{"local_root": str(local), "server_root": r"M:\Music"}],
        }
    }

    def settings() -> UserSettings:
        return UserSettings.model_validate(values)

    follow_up = JRiverFollowUp(
        factory, settings, credentials=Password(), pace=lambda _per_second: None
    )
    operations = JRiverOperations(
        factory, settings, health_data_directory=tmp_path, follow_up=follow_up
    )
    try:
        yield fake, operations, values, local
    finally:
        engine.dispose()
        fake.close()


def _receipts(local: Path, *names: str) -> dict[str, Any]:
    before = [str(local / "A" / name) for name in names]
    after = [str(local / "B" / name) for name in names]
    return {
        "a" * 32: (
            [
                change
                for pair in zip(before, after, strict=True)
                for change in ((pair[0], "deleted"), (pair[1], "created"))
            ],
            list(zip(before, after, strict=True)),
        )
    }


def test_on_request_queues_the_change_and_home_says_it_waits(
    jriver: tuple[FakeMCWS, JRiverOperations, dict[str, Any], Path], tmp_path: Path
) -> None:
    fake, operations, values, local = jriver
    fake.add(r"M:\Music\A\01.mp3")
    result = operations.follow_receipts(_receipts(local, "01.mp3"), automatic=True)
    assert result["status"] == "waiting" and "wait" in result["message"]
    assert fake.requests == []  # On request sends nothing on its own
    (health,) = read_media_server_health(UserSettings.model_validate(values), tmp_path)
    assert (health.label, health.state, health.waiting) == ("JRiver", "waiting", 1)
    rows = _home_rows(health)
    assert rows[0].need == "JRiver: 1 change waiting" and rows[0].action == "Send…"


def test_with_each_apply_the_receipt_flow_sends_it(
    jriver: tuple[FakeMCWS, JRiverOperations, dict[str, Any], Path],
) -> None:
    fake, operations, values, local = jriver
    values["jriver_update_mode"] = "with_apply"
    key = fake.add(r"M:\Music\A\01.mp3", rating=3)
    receipts = _receipts(local, "01.mp3")

    class Refresh:
        def any_integration_enabled(self) -> bool:
            return True

        def refresh_changes(self, _changes: Any) -> dict[str, Any]:
            return {}

        def check_lidarr(self, _roots: Any) -> dict[str, Any]:
            return {"status": "disabled"}

        def preview_changes(self, _changes: Any) -> Any:
            raise AssertionError

    flow = MediaServerOperations(
        Refresh(),  # type: ignore[arg-type]
        lambda operation: receipts[operation][0],
        read_moves=lambda operation: receipts[operation],
        jriver=operations,
    )
    report = flow.refresh_receipts(["a" * 32], automatic=True)
    sent = report["servers"]["jriver"]["sent"]
    assert sent["status"] == "completed"
    assert fake.entries[key].filename == r"M:\Music\B\01.mp3"
    assert fake.violations == []


def test_a_closed_jriver_never_interferes_with_the_write(
    jriver: tuple[FakeMCWS, JRiverOperations, dict[str, Any], Path], tmp_path: Path
) -> None:
    fake, operations, values, local = jriver
    values["jriver_update_mode"] = "with_apply"
    fake.close()
    result = operations.follow_receipts(_receipts(local, "01.mp3"), automatic=True)
    assert result["status"] == "waiting" and result["sent"]["status"] == "waiting"
    (health,) = read_media_server_health(UserSettings.model_validate(values), tmp_path)
    assert health.state == "not_answering"
    row = _home_rows(health)[0]
    assert row.need == "JRiver is not answering" and row.failing
    assert operations.retry_tick()["status"] in {"waiting", "not_answering"}


def test_the_check_test_and_history_copy_save_the_home_state(
    jriver: tuple[FakeMCWS, JRiverOperations, dict[str, Any], Path], tmp_path: Path
) -> None:
    fake, operations, values, _local = jriver
    assert operations.test()["status"] == "ok"
    check = operations.check()
    assert check["status"] == "warning"  # JRiver saves Genre and more in tags by default
    (health,) = read_media_server_health(UserSettings.model_validate(values), tmp_path)
    assert health.state == "tag_settings"
    assert _home_rows(health)[0].need == "Check JRiver's tag settings"
    assert operations.test()["status"] == "ok"  # the connection works: that says nothing of them
    (health,) = read_media_server_health(UserSettings.model_validate(values), tmp_path)
    assert health.state == "tag_settings"
    assert operations.copy_history()["status"] == "completed"
    assert operations.waiting()["servers"]["jriver"]["status"] == "clear"
    assert fake.violations == []


@pytest.mark.parametrize(
    ("state", "detail", "need"),
    [
        ("version_not_tested", "37.0.2", "JRiver 37.0.2 has not been tested with BeatNeat yet"),
        ("too_old", "34.0.10", "Update JRiver to its newest build"),
        ("certificate_changed", "", "JRiver's certificate changed"),
        ("credential_rejected", "", "Finish setting up JRiver"),
    ],
)
def test_home_names_every_jriver_state_plainly(state: str, detail: str, need: str) -> None:
    rows = _home_rows(MediaServerHealth("JRiver", state, datetime.now(UTC), 0, detail))
    assert rows[0].need == need and rows[0].action


def test_a_clear_jriver_row_needs_nothing() -> None:
    row = _home_rows(MediaServerHealth("JRiver", "clear", datetime.now(UTC)))[0]
    assert (row.need, row.tone) == ("", "ok") and row.detail == "Nothing waiting"


def _home_rows(health: MediaServerHealth) -> list[Any]:
    providers = HomeProviderHealth(
        musicbrainz=ProviderHealth("off"), plex=ProviderHealth("off"), other_servers=(health,)
    )
    rows: list[Any] = []
    _media_rows(rows, providers, 0, datetime.now(UTC))
    return [row for row in rows if row.label == "JRiver"]


def test_the_health_record_keeps_a_waiting_count_and_detail(tmp_path: Path) -> None:
    settings = UserSettings.model_validate(
        {"media_server_jriver": {"enabled": True, "url": "http://127.0.0.1:52199"}}
    )
    save_media_server_health(
        tmp_path, settings, {"jriver": {"status": "waiting", "waiting": 12, "detail": "34.0.31"}}
    )
    (health,) = read_media_server_health(settings, tmp_path)
    assert (health.state, health.waiting, health.detail) == ("waiting", 12, "34.0.31")
    record = json.loads((tmp_path / "media-server-health" / "jriver.json").read_text())
    assert "127.0.0.1" not in json.dumps(record)


def test_the_schedules_follow_the_settings() -> None:
    off = UserSettings()
    assert history_copy_schedule(off).schedule == "off"
    assert retry_schedule(off).schedule == "off"
    on = UserSettings.model_validate({"media_server_jriver": {"enabled": True}})
    daily = history_copy_schedule(on)
    assert (daily.schedule, daily.time) == ("daily", "03:00")
    weekly = history_copy_schedule(
        UserSettings.model_validate(
            {"media_server_jriver": {"enabled": True}, "media_server_history_copy": "weekly"}
        )
    )
    assert (weekly.schedule, weekly.day) == ("weekly", "sunday")
    assert retry_schedule(on).schedule == "hourly"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-jriver")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def test_calling_clients_can_remove_but_never_add_a_trusted_certificate(
    service: AutomationService,
) -> None:
    now = datetime.now(UTC)
    certificate = {
        "server": "jriver",
        "url": "https://192.168.1.20:52200",
        "sha256": "ab" * 32,
        "not_before": (now - timedelta(days=1)).isoformat(),
        "not_after": (now + timedelta(days=90)).isoformat(),
        "approved_at": now.isoformat(),
    }
    with pytest.raises(ValueError, match="desktop Settings"):
        service.update_settings({"media_server_trusted_certificates": [certificate]})
    assert service.update_settings({"media_server_trusted_certificates": []})


def test_jriver_user_is_private_in_saved_and_automation_settings(
    service: AutomationService,
) -> None:
    legacy = {"media_server_jriver": {"username": "fixture-user"}}
    with service.session_factory.begin() as session:
        row = session.get(AppSettingModel, USER_SETTINGS_KEY)
        assert row is not None
        row.value = json.dumps(legacy)
    assert "username" not in service.get_settings()["media_server_jriver"]
    with service.session_factory.begin() as session:
        UserSettingsRepository(session).convert_retired_values()
        row = session.get(AppSettingModel, USER_SETTINGS_KEY)
        assert row is not None and "fixture-user" not in row.value
    with pytest.raises(ValueError, match="desktop Settings"):
        service.update_settings(legacy)
    changed = service.update_settings({"media_server_jriver": {"enabled": True}})
    assert "username" not in changed["media_server_jriver"]


def test_the_routes_reach_the_service(service: AutomationService) -> None:
    client = TestClient(create_api_app(service, api_token="jriver-token"))
    headers = {"Authorization": "Bearer jriver-token"}
    waiting = client.get("/v1/media-servers/waiting", headers=headers)
    assert waiting.status_code == 200
    assert waiting.json()["servers"]["jriver"]["status"] == "not_configured"
    test = client.get("/v1/media-servers/jriver/test", headers=headers)
    assert test.status_code == 200 and test.json()["status"] == "not_configured"
    refused = client.post(
        "/v1/media-servers/waiting/send", headers=headers, json={"confirmation_id": "f" * 32}
    )
    assert refused.status_code == 400
    assert client.post(
        "/v1/media-servers/follow-up/undo", headers=headers, json={"operation_id": "nope"}
    ).status_code in {400, 422}
