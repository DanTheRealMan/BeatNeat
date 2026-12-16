"""The compression operations and setting on every interface (0.8.x, unreleased; part Z).

``maintenance.database.compress.preview`` / ``.execute`` through the shared service (the dispatch
every transport delegates to), as an operation run that stops and resumes, the HTTP generic route,
and ``database_compression`` through ``settings.get`` / ``settings.update``. Synthetic rows only.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from beatneat.automation.api import create_api_app
from beatneat.automation.interface_map import GENERIC_ONLY_OPERATIONS
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import AutomationService, _capability_effects
from beatneat.config import AppPaths
from beatneat.db import compressed_text
from beatneat.db.models import ProviderCacheEntryModel

_AT = datetime(2026, 11, 19, 12, tzinfo=UTC)
_TOKEN = "compression-test-token"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "application"))
    compressed_text.set_compression_enabled(False)
    with opened.session_factory.begin() as session:
        for index in range(240):
            session.add(
                ProviderCacheEntryModel(
                    provider="musicbrainz",
                    cache_key=f"key-{index}",
                    payload=json.dumps({"index": index, "pad": "é" * 900}),
                    retrieved_at=_AT,
                )
            )
    compressed_text.set_compression_enabled(True)
    try:
        yield opened
    finally:
        opened.close()


def _plain(service: AutomationService) -> int:
    with service.session_factory() as session:
        return int(
            session.execute(
                text("SELECT count(*) FROM provider_cache_entries WHERE typeof(payload) = 'text'")
            ).scalar_one()
        )


def test_the_operations_are_catalogued_runnable_and_generic(service: AutomationService) -> None:
    names = {
        capability["name"] for capability in service.invoke("system.capabilities")["operations"]
    }
    assert {
        "maintenance.database.compress.preview",
        "maintenance.database.compress.execute",
    } <= names
    assert RUN_SPECS["maintenance.database.compress.execute"].stop == "between_items"
    assert RUN_SPECS["maintenance.database.compress.execute"].resume == "all"
    assert "maintenance.database.compress.execute" in GENERIC_ONLY_OPERATIONS
    effects = _capability_effects()
    assert effects["maintenance.database.compress.execute"] == "writes database"
    assert effects["maintenance.database.compress.preview"] == "read-only"


def test_preview_then_execute_converts_and_every_value_reads_the_same(
    service: AutomationService,
) -> None:
    before = service.invoke(
        "maintenance.database.compress.preview", {"tables": ["provider_cache_entries"]}
    )
    assert before["preview_id"] == before["confirmation_id"]
    table = before["preview"]["tables"][0]
    assert table["name"] == "provider_cache_entries" and table["rows"] == 240
    assert before["preview"]["expected_saving_bytes"] > 0
    with pytest.raises(ValueError, match="does not match"):
        service.invoke(
            "maintenance.database.compress.execute",
            {"tables": ["provider_cache_entries"], "confirmation_id": "stale"},
        )
    with service.session_factory() as session:
        texts = sorted(
            row[0]
            for row in session.execute(
                text("SELECT mp3_cleaner_document(payload) FROM provider_cache_entries")
            )
        )

    result = service.invoke(
        "maintenance.database.compress.execute",
        {"tables": ["provider_cache_entries"], "confirmation_id": before["confirmation_id"]},
    )

    assert result["status"] == "completed" and result["rows_converted"] == 240
    assert result["bytes_saved"] > 0 and _plain(service) == 0
    with service.session_factory() as session:
        after = sorted(
            row[0]
            for row in session.execute(
                text("SELECT mp3_cleaner_document(payload) FROM provider_cache_entries")
            )
        )
    assert after == texts
    with pytest.raises(ValueError, match="Unknown table"):
        service.invoke("maintenance.database.compress.preview", {"tables": ["inventory"]})


def test_the_setting_reaches_settings_get_and_update_and_off_refuses_the_run(
    service: AutomationService,
) -> None:
    assert service.invoke("settings.get")["database_compression"] == "on"
    service.invoke("settings.update", {"changes": {"database_compression": "off"}})
    assert service.invoke("settings.get")["database_compression"] == "off"
    assert not compressed_text.compression_enabled()
    preview = service.invoke("maintenance.database.compress.preview", {})
    assert preview["preview"]["database_compression"] == "off"
    with pytest.raises(ValueError, match="off in Settings"):
        service.invoke(
            "maintenance.database.compress.execute",
            {"confirmation_id": preview["confirmation_id"]},
        )
    assert _plain(service) == 240
    service.invoke("settings.update", {"changes": {"database_compression": "on"}})
    assert compressed_text.compression_enabled()


@pytest.mark.allow_loopback
def test_the_generic_http_route_runs_the_preview(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=_TOKEN)) as client:
        response = client.post(
            "/v1/operations/maintenance.database.compress.preview",
            json={"arguments": {"tables": ["provider_cache_entries"]}},
            headers={"Authorization": f"Bearer {_TOKEN}"},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    document = body.get("result", body)
    assert document["preview"]["tables"][0]["name"] == "provider_cache_entries"
