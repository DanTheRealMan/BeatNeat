"""0.8.5: Review's "Undo the decision" (``review.unapprove``) and the evidence drawer setting
(``review_evidence_drawer``) through the service, HTTP, MCP, the generic call and the terminal,
and the v67 settings profile. The UAT sandbox only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application import settings_profile as _settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V08XAC_PROFILE_FIELDS,
    V08XAF_PROFILE_FIELDS,
    V08XAV_PROFILE_FIELDS,
    V08XC_PROFILE_FIELDS,
    V08XD_PROFILE_FIELDS,
    V08XF_PROFILE_FIELDS,
    V08XH_PROFILE_FIELDS,
    V08XI_PROFILE_FIELDS,
    V08XK_PROFILE_FIELDS,
    V08XL_PROFILE_FIELDS,
    V08XP2_PROFILE_FIELDS,
    V08XP_PROFILE_FIELDS,
    V08XR_PROFILE_FIELDS,
    V08XRC_PROFILE_FIELDS,
    V08XS_PROFILE_FIELDS,
    V08XT_PROFILE_FIELDS,
    V08XY_PROFILE_FIELDS,
    V08XZ_PROFILE_FIELDS,
    V0836DQ_PROFILE_FIELDS,
    V0836LM_PROFILE_FIELDS,
    V0837_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.db.review_repository import IdentificationReviewRepository

pytestmark = pytest.mark.allow_loopback

TOKEN = "review-0805-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0805-review")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def _text(result: Any) -> str:
    return "".join(getattr(item, "text", "") for item in result.content)


def _approve(service: AutomationService, path: Path) -> None:
    candidates = service.invoke("review.candidates.list", {"path": str(path)})
    items = candidates.get("candidates", candidates.get("items", []))
    assert items, candidates
    service.invoke("review.approve", {"path": str(path), "candidate_id": items[0]["id"]})


def _review_state(service: AutomationService, path: Path) -> str:
    queue = service.invoke("review.queue.list", {"limit": 50})
    rows = queue.get("items", queue.get("queue", []))
    return next(str(row["review_state"]) for row in rows if Path(row["path"]) == path)


def test_unapprove_withdraws_an_approval_through_every_interface(
    service: AutomationService, seeded: Any
) -> None:
    path = seeded.source_path
    capability = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }["review.unapprove"]
    assert capability["mutates_database"] and not capability["mutates_media"]

    # Nothing approved: nothing to withdraw.
    assert service.invoke("review.unapprove", {"path": str(path)})["withdrawn"] is False
    _approve(service, path)
    assert _review_state(service, path) == "approved"
    assert service.invoke("review.unapprove", {"path": str(path)})["withdrawn"] is True
    assert _review_state(service, path) == "required"

    _approve(service, path)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post("/v1/review/unapprove", json={"path": str(path)}, headers=HEADERS)
        assert response.status_code == 200, response.text
        assert response.json()["withdrawn"] is True
        refused = client.post(
            "/v1/review/unapprove", json={"path": str(path), "extra": 1}, headers=HEADERS
        )
        assert refused.status_code in {400, 422}
    assert _review_state(service, path) == "required"

    _approve(service, path)
    result = _mcp(create_mcp_server(service), "review_unapprove", {"path": str(path)})
    assert not result.is_error, result
    assert '"withdrawn": true' in _text(result)
    assert _review_state(service, path) == "required"


def test_exact_unapprove_refuses_a_renewed_approval_of_the_same_candidate(
    service: AutomationService, seeded: Any
) -> None:
    path = seeded.source_path

    def approval_id() -> str:
        with service.session_factory() as session:
            repository = IdentificationReviewRepository(session)
            item = repository.get_queue_item(path)
            assert item is not None
            record = repository.get_approved_decision(path, item.top_candidate_id)
            assert record is not None
            return record.id

    _approve(service, path)
    previous = approval_id()
    _approve(service, path)
    current = approval_id()
    assert current != previous
    stale = {"path": str(path), "approval_id": previous}
    assert service.invoke("review.unapprove", stale)["withdrawn"] is False
    with pytest.raises(ValueError):
        service.invoke("review.unapprove", {"path": str(path), "approval_id": True})
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post("/v1/review/unapprove", json=stale, headers=HEADERS)
        assert response.status_code == 200 and response.json()["withdrawn"] is False
    assert approval_id() == current
    result = _mcp(
        create_mcp_server(service), "review_unapprove", {"path": str(path), "approval_id": current}
    )
    assert not result.is_error and '"withdrawn": true' in _text(result)
    assert _review_state(service, path) == "required"


def test_every_interface_reads_and_writes_the_evidence_drawer_setting(
    service: AutomationService,
) -> None:
    assert UserSettings().review_evidence_drawer == "on_demand"
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.json()["review_evidence_drawer"] == "on_demand"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"review_evidence_drawer": "always"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["review_evidence_drawer"] == "always"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"review_evidence_drawer": "sometimes"}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400
    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"review_evidence_drawer": "on_demand"}})
    assert not updated.is_error, updated
    assert '"review_evidence_drawer": "on_demand"' in _text(_mcp(server, "settings_get", {}))
    generic = service.invoke("settings.update", {"changes": {"review_evidence_drawer": "always"}})
    assert generic["review_evidence_drawer"] == "always"
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    assert "`review_evidence_drawer`" in capabilities["settings.get"]["summary"]


def test_the_terminal_reads_and_writes_the_evidence_drawer_setting(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"review_evidence_drawer": "always"}}), encoding="utf-8"
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["review_evidence_drawer"] == "always"
    assert main(["automation", "call", "settings.get"]) == 0
    assert json.loads(capsys.readouterr().out)["review_evidence_drawer"] == "always"


def test_the_v67_profile_carries_the_setting_and_v66_profiles_still_import(
    tmp_path: Path,
) -> None:
    # v70 (the Albums view and the cover facts) is the current schema; v67 introduced this setting.
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert set(V08XR_PROFILE_FIELDS) == {"review_evidence_drawer"}
    service = SettingsProfileService()
    exported = tmp_path / "profile.json"
    service.export(UserSettings(review_evidence_drawer="always"), exported)
    document = json.loads(exported.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["review_evidence_drawer"] == "always"
    imported = service.preview_import(exported, UserSettings())
    assert imported.settings.review_evidence_drawer == "always"

    # A v69 profile (0.8.11 to 0.8.13) carries it but not the Albums view's or the cover
    # facts' settings (v70).
    document["schema"] = "mp3-cleaner-settings-profile-v69"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        _settings_profile.V0838_PROFILE_FIELDS
        | _settings_profile.V0839_PROFILE_FIELDS
        | _settings_profile.V0840_PROFILE_FIELDS
        | _settings_profile.V0841CXQ_PROFILE_FIELDS
        | _settings_profile.V0842CXY_PROFILE_FIELDS
        | _settings_profile.V0843_PROFILE_FIELDS
        | _settings_profile.V0844_PROFILE_FIELDS
        | _settings_profile.V0845LV_PROFILE_FIELDS
        | _settings_profile.V0846TP_PROFILE_FIELDS
        | _settings_profile.V0846DW_PROFILE_FIELDS
        | _settings_profile.V0847GT_PROFILE_FIELDS
        | _settings_profile.V0849TK_PROFILE_FIELDS
        | _settings_profile.V0850PN_PROFILE_FIELDS
        | _settings_profile.V0851SS_PROFILE_FIELDS
        | _settings_profile.V0852_HOME_PROFILE_FIELDS
        | _settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | _settings_profile.V0853_PROFILE_FIELDS
        | _settings_profile.V0854_PROFILE_FIELDS
        | _settings_profile.V0856_PROFILE_FIELDS
        | _settings_profile.V0858_PROFILE_FIELDS
        | _settings_profile.V0859_PROFILE_FIELDS
        | _settings_profile.V0860_PROFILE_FIELDS
        | _settings_profile.V0861_PROFILE_FIELDS
        | _settings_profile.V0862_PROFILE_FIELDS
        | _settings_profile.V0863_PROFILE_FIELDS
        | _settings_profile.V0864_PROFILE_FIELDS
        | _settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | _settings_profile.V0910_PROFILE_FIELDS
        | _settings_profile.V0920_PROFILE_FIELDS
        | _settings_profile.V0940_PROFILE_FIELDS
        | _settings_profile.V0950_PROFILE_FIELDS
        | _settings_profile.V0960_PROFILE_FIELDS
        | _settings_profile.V0980_PROFILE_FIELDS
        | _settings_profile.V0990_PROFILE_FIELDS
        | _settings_profile.V09100_PROFILE_FIELDS
        | _settings_profile.V0911_PROFILE_FIELDS
        | _settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["settings"]["duplicate_copies_analysis_workers"] = 3
    for field in (
        *V08XAV_PROFILE_FIELDS,
        *V08XAF_PROFILE_FIELDS,
        *V08XP_PROFILE_FIELDS,
        *V08XK_PROFILE_FIELDS,
        *V08XL_PROFILE_FIELDS,
        *V08XP2_PROFILE_FIELDS,
        *V08XT_PROFILE_FIELDS,
        *V08XF_PROFILE_FIELDS,
        *V08XRC_PROFILE_FIELDS,
        *V08XC_PROFILE_FIELDS,
        *V08XD_PROFILE_FIELDS,
        *V08XY_PROFILE_FIELDS,
        *V08XH_PROFILE_FIELDS,
        *V08XZ_PROFILE_FIELDS,
        *V08XAC_PROFILE_FIELDS,
        *V0836LM_PROFILE_FIELDS,
        *V0836DQ_PROFILE_FIELDS,
        *V0837_PROFILE_FIELDS,
    ):
        del document["settings"][field]
    v69 = tmp_path / "v69.json"
    v69.write_text(json.dumps(document), encoding="utf-8")
    assert service.preview_import(v69, UserSettings()).settings.review_evidence_drawer == "always"

    # A v68 profile (0.8.7 to 0.8.10) carries it but not the Settings refresh's settings (v69).
    document["schema"] = "mp3-cleaner-settings-profile-v68"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in V08XS_PROFILE_FIELDS:
        del document["settings"][field]
    v68 = tmp_path / "v68.json"
    v68.write_text(json.dumps(document), encoding="utf-8")
    assert service.preview_import(v68, UserSettings()).settings.review_evidence_drawer == "always"

    # A 0.8.5 (v67) profile carries it but not the Assistant's settings (v68).
    document["schema"] = "mp3-cleaner-settings-profile-v67"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in V08XI_PROFILE_FIELDS:
        del document["settings"][field]
    v67 = tmp_path / "v67.json"
    v67.write_text(json.dumps(document), encoding="utf-8")
    assert service.preview_import(v67, UserSettings()).settings.review_evidence_drawer == "always"

    # A 0.8.4 (v66) profile has no such field; importing it keeps the current choice.
    document["schema"] = "mp3-cleaner-settings-profile-v66"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    del document["settings"]["review_evidence_drawer"]
    older = tmp_path / "v66.json"
    older.write_text(json.dumps(document), encoding="utf-8")
    kept = service.preview_import(older, UserSettings(review_evidence_drawer="always"))
    assert kept.settings.review_evidence_drawer == "always"
