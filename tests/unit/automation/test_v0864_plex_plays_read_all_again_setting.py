"""0.8.64: the setting for how often Read all plays again
runs on its own (``plex_plays_read_all_again``), on every interface.

Only when I choose (``manual``), Every week (``weekly``) or Every month (``monthly``, the
default). It has its informational, its settings-reference row and its place in Settings, reads
and saves through the generic call, HTTP and MCP, travels in settings profiles (v107) and is
named in ``plex.plays.status``. Only the program that holds the writer lease runs it.

A fake Plex server (no network) and a fresh sandbox; account names are generic.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.test_v0864_plex_plays_operations import (  # noqa: F401
    HEADERS,
    TOKEN,
    service,
)

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0864_PLEX_PLAYS_PROFILE_FIELDS,
    V0864_PROFILE_FIELDS,
    V0865_PLEX_FOLLOWUP_PROFILE_FIELDS,
    V0910_PROFILE_FIELDS,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0920_PROFILE_FIELDS,
    V0940_PROFILE_FIELDS,
    V0950_PROFILE_FIELDS,
    V0960_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.automation import plex_plays_operations
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

FIELD = "plex_plays_read_all_again"


def _mcp(server: Any, name: str, arguments: dict[str, Any] | None = None) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments or {})

    result = asyncio.run(call())
    return json.loads("".join(getattr(item, "text", "") for item in result.content))


def test_the_setting_its_choices_and_its_default() -> None:
    assert UserSettings().plex_plays_read_all_again == "monthly"
    for value in ("manual", "weekly", "monthly"):
        assert UserSettings.model_validate({FIELD: value}).plex_plays_read_all_again == value
    for value in ("daily", "", "never", 7):
        with pytest.raises(ValueError):
            UserSettings.model_validate({FIELD: value})


def test_it_sits_in_settings_with_its_informational_and_reference_row() -> None:
    from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
    from beatneat.ui.library_scan_defaults_settings import LibraryScanDefaultsSettingsGroup
    from beatneat.ui.setting_details import SETTING_DETAILS
    from beatneat.ui.settings_layout import placement

    row = next(row for row in LibraryScanDefaultsSettingsGroup.rows if row.field == FIELD)
    assert row.label == "Read all Plex plays again"
    assert [value for _label, value in row.choices] == ["manual", "weekly", "monthly"]
    assert [label for label, _value in row.choices] == [
        "Only when I choose",
        "Every week",
        "Every month · Recommended",
    ]
    details = SETTING_DETAILS[FIELD]
    text = " ".join(
        (details.decides, details.default, details.interactions, details.safety)
    ).casefold()
    assert "night" in text and "deleted" in text and "both" in text
    reference = next(item for item in SETTINGS_REFERENCE if item.field == FIELD)
    assert reference.default == "Every month"
    where, beside = placement(FIELD), placement("genres_over_time_plays_account")
    assert (where.group, where.section, where.tier) == (beside.group, beside.section, "advanced")


def test_every_interface_reads_and_saves_it(service: AutomationService) -> None:  # noqa: F811
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200 and current.json()[FIELD] == "monthly"
        patched = client.patch("/v1/settings", json={"changes": {FIELD: "weekly"}}, headers=HEADERS)
        assert patched.status_code == 200, patched.text
        refused = client.patch("/v1/settings", json={"changes": {FIELD: "daily"}}, headers=HEADERS)
        assert refused.status_code == 400
    assert service.invoke("settings.get", {})[FIELD] == "weekly"
    server = create_mcp_server(service)

    async def update() -> Any:
        async with Client(server) as client:
            return await client.call_tool("settings_update", {"changes": {FIELD: "manual"}})

    assert not asyncio.run(update()).is_error
    assert _mcp(server, "settings_get")[FIELD] == "manual"
    generic = service.invoke("settings.update", {"changes": {FIELD: "monthly"}})
    assert generic[FIELD] == "monthly"
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    assert f"`{FIELD}`" in capabilities["settings.get"]["summary"]
    assert f"`{FIELD}`" in capabilities["plex.plays.status"]["summary"]
    assert "read_all_again" in capabilities["plex.plays.status"]["summary"]


def test_profiles_carry_it_and_an_older_profile_keeps_this_computers(tmp_path: Path) -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {FIELD} == V0864_PLEX_PLAYS_PROFILE_FIELDS and FIELD in V0864_PROFILE_FIELDS
    assert FIELD not in settings_profile._MACHINE_LOCAL_FIELDS
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(plex_plays_read_all_again="weekly"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA and document["settings"][FIELD] == "weekly"
    here = UserSettings(plex_plays_read_all_again="manual")
    assert SettingsProfileService().preview_import(
        target, here
    ).settings.plex_plays_read_all_again == ("weekly")
    # A v106 profile (0.8.63) predates it: importing one keeps this computer's choice.
    document["schema"] = "mp3-cleaner-settings-profile-v106"
    for field in (
        V0864_PROFILE_FIELDS
        | V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | V0910_PROFILE_FIELDS
        | V0920_PROFILE_FIELDS
        | V0940_PROFILE_FIELDS
        | V0950_PROFILE_FIELDS
        | V0960_PROFILE_FIELDS
        | V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    older = tmp_path / "v106.json"
    older.write_text(json.dumps(document), encoding="utf-8")
    preview = SettingsProfileService().preview_import(older, here)
    assert preview.settings.plex_plays_read_all_again == "manual"
    assert not any(change.field == FIELD for change in preview.changes)
    # A v106 profile naming it is refused (it can't hold a 0.8.64 field).
    document["settings"][FIELD] = "weekly"
    older.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(settings_profile.SettingsProfileError):
        SettingsProfileService().preview_import(older, here)


def test_the_status_names_the_schedule_on_every_interface(
    service: AutomationService,  # noqa: F811
) -> None:
    service.update_settings({FIELD: "weekly"})
    document = service.invoke("plex.plays.status", {})
    again = document["read_all_again"]
    assert again["schedule"] == "weekly" and again["last"] is None
    assert again["replaced_at"] is None and again["next_night"]
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        by_http = client.get("/v1/plex/plays/status", headers=HEADERS).json()
    assert by_http["read_all_again"]["schedule"] == "weekly"
    assert _mcp(create_mcp_server(service), "plex_plays_status")["read_all_again"]["schedule"] == (
        "weekly"
    )
    # A chosen Read all plays again is recorded and reported.
    service.invoke("plex.plays.read", {"again": True})
    assert plex_plays_operations.keeper(service).wait(60)
    last = service.invoke("plex.plays.status", {})["read_all_again"]["last"]
    assert last["result"] == "replaced" and not last["automatic"] and last["ago"] == "just now"


def test_only_the_writer_lease_holder_runs_it(tmp_path: Path) -> None:
    holds = plex_plays_operations.holds_writer
    # The desktop: its gate (its writer lease, outside Safe Mode).
    assert holds(SimpleNamespace(derived_writes_gate=lambda: True, writer_readiness=None))
    assert not holds(SimpleNamespace(derived_writes_gate=lambda: False, writer_readiness=None))

    def broken() -> bool:
        raise RuntimeError("closing")

    assert not holds(SimpleNamespace(derived_writes_gate=broken, writer_readiness=None))
    # A server: while its writes are accepted (lease held, recovered, not draining).
    accepted = SimpleNamespace(writes_accepted=True)
    assert holds(SimpleNamespace(derived_writes_gate=None, writer_readiness=accepted))
    refused = SimpleNamespace(writes_accepted=False)
    assert not holds(SimpleNamespace(derived_writes_gate=None, writer_readiness=refused))
    # A process without a lease (a one-shot call): never.
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        assert not holds(opened)
    finally:
        opened.close()


def test_the_schedule_asks_the_setting_and_the_writer_each_time(
    service: AutomationService,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: dict[str, Any] = {}

    def start_schedule(*_arguments: Any, **keywords: Any) -> bool:
        asked.update(keywords)
        return True

    keeper = plex_plays_operations.keeper(service)
    monkeypatch.setattr(keeper, "start_schedule", start_schedule)
    assert plex_plays_operations.start_schedule(service, first_delay=0.0)
    service.update_settings({FIELD: "weekly"})
    assert asked["read_all_again"]() == "weekly"
    service.update_settings({FIELD: "manual"})
    assert asked["read_all_again"]() == "manual"
    assert asked["writer"]() is False  # a process without a lease
    service.derived_writes_gate = lambda: True
    assert asked["writer"]() is True
