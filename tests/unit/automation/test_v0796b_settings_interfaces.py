"""0.7.96 part B: the settings of rules (cn)-(cu), the content classes,
clearing fields in values rows, short clips' fingerprints, representative-cover keywords and Plex
regrouping are read and written through HTTP, MCP, the generic call and the terminal, named by
``system.capabilities``, exported in settings profiles (v60; the speech-recognition pair is
machine-local) and registered in the rule-conflict detector. The UAT sandbox only; no network.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application import rule_conflicts, settings_profile
from beatneat.application import settings_profile as _settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0795_PROFILE_FIELDS,
    V0796A_PROFILE_FIELDS,
    V0796B_MACHINE_LOCAL_FIELDS,
    V0796B_PROFILE_FIELDS,
    V0796C_PROFILE_FIELDS,
    V0797A_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "settings-0796b-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "content_class_detection": "names_only",
    "content_grouping_shape": "shared_albums",
    "content_grouping_min_clips": 4,
    "content_grouping_date": "no_date",
    "content_comedy_genre": "comedy_performance",
    "content_unidentified_artist": "hold",
    "content_no_artist_credit": "no_artist",
    "content_personal_recordings": "hold",
    "content_clip_credit": "performer",
    "reviewer_values_clear": "refuse",
    "fingerprint_short_clip_containment": "off",
    "fingerprint_too_short": "failed",
    "representative_cover_keyword_overrides": "Budweiser = Budweiser neon sign; Caddyshack = golf",
    "representative_cover_same_name_acts": "first_match",
    "plex_regroup_after_write": "report",
    "plex_regroup_missing_album": "report",
    "plex_regroup_scope": "tags_agree",
    "plex_regroup_ignored_tags": "report",
    "plex_post_scan_sweep": "report",
    "stale_frames_rewrite_consolidate": "confirm",
}
_LOCAL: dict[str, object] = {
    "content_speech_recognition": "local_whisper",
    "content_speech_model": "medium.en",
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0796b-settings")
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


def test_the_field_sets_and_the_defaults() -> None:
    assert set(_CHANGED) == set(V0796B_PROFILE_FIELDS)
    assert set(_LOCAL) == set(V0796B_MACHINE_LOCAL_FIELDS)
    assert not V0796B_PROFILE_FIELDS & V0795_PROFILE_FIELDS
    defaults = UserSettings()
    assert defaults.content_grouping_shape == "by_source_size"
    assert defaults.content_grouping_min_clips == 3
    assert defaults.content_grouping_date == "source_first_year"
    assert defaults.content_comedy_genre == "comedy"
    assert defaults.content_unidentified_artist == "unknown"
    assert defaults.content_no_artist_credit == "label_or_series"
    assert defaults.content_personal_recordings == "private_grouping"
    assert defaults.content_clip_credit == "show_or_film"
    assert defaults.content_speech_recognition == "off"
    assert defaults.reviewer_values_clear == "allow"
    assert defaults.plex_regroup_scope == "same_folder"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("content_grouping_shape", "per_show"),
        ("content_grouping_min_clips", 1),
        ("content_grouping_min_clips", 51),
        ("content_grouping_date", "first_file"),
        ("content_unidentified_artist", "anonymous"),
        ("content_personal_recordings", "publish"),
        ("content_speech_model", "https://huggingface.co/large-v3"),
        ("representative_cover_keyword_overrides", "Budweiser"),
        ("representative_cover_keyword_overrides", "Bud = a; bud = b"),
        ("plex_regroup_missing_album", "folder_round_trip"),
        ("fingerprint_too_short", "skip"),
    ],
)
def test_unknown_values_are_refused(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})  # type: ignore[arg-type]


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["content_grouping_shape"] == "by_source_size"
        assert current.json()["plex_regroup_after_write"] == "regroup"
        patched = client.patch(
            "/v1/settings", json={"changes": {"content_comedy_genre": "comedy"}}, headers=HEADERS
        )
        assert patched.status_code == 200, patched.text
        refused = client.patch(
            "/v1/settings", json={"changes": {"content_grouping_min_clips": 0}}, headers=HEADERS
        )
        assert refused.status_code == 400
    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"plex_regroup_scope": "tags_agree"}})
    assert not updated.is_error, updated
    assert '"plex_regroup_scope": "tags_agree"' in _text(_mcp(server, "settings_get", {}))

    generic = service.invoke("settings.update", {"changes": {**_CHANGED, **_LOCAL}})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    settings = service.invoke("settings.get", {})
    assert {field: settings[field] for field in (*_CHANGED, *_LOCAL)} == {**_CHANGED, **_LOCAL}
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in (*_CHANGED, *_LOCAL):
        assert field in summary, field


def test_the_terminal_reads_and_writes_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"content_unidentified_artist": "various_artists"}}),
        encoding="utf-8",
    )
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["content_unidentified_artist"] == "various_artists"
    assert main(["automation", "call", "settings.conflicts"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert "content_album" in report["precedence"]
    assert "unidentified_clip_on_shared_album" in {item["id"] for item in report["conflicts"]}


def test_cover_write_settings_use_all_automation_interfaces(
    service: AutomationService,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fields = ("cover_write_skip_identical", "cover_write_keep_larger_existing")
    off = dict.fromkeys(fields, False)
    on = dict.fromkeys(fields, True)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        before = client.get("/v1/settings", headers=HEADERS)
        assert {field: before.json()[field] for field in fields} == on
        changed = client.patch("/v1/settings", json={"changes": off}, headers=HEADERS)
        assert {field: changed.json()[field] for field in fields} == off
    server = create_mcp_server(service)
    assert not _mcp(server, "settings_update", {"changes": on}).is_error
    mcp_settings = json.loads(_text(_mcp(server, "settings_get", {})))
    assert {field: mcp_settings[field] for field in fields} == on

    paths = AppPaths.from_base(tmp_path / "terminal")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "cover-settings.json"
    request.write_text(json.dumps({"changes": off}), encoding="utf-8")
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    cli_settings = json.loads(capsys.readouterr().out)
    assert {field: cli_settings[field] for field in fields} == off


def test_conductor_setting_is_shared_across_interfaces(
    service: AutomationService,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    field = "fill_missing_conductor"
    assert service.invoke("settings.get", {})[field] is False
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        refused = client.patch("/v1/settings", json={"changes": {field: "yes"}}, headers=HEADERS)
        assert refused.status_code == 400
        changed = client.patch("/v1/settings", json={"changes": {field: True}}, headers=HEADERS)
        assert changed.json()[field] is True
        assert changed.json()["classical_work_tags"] is False
    server = create_mcp_server(service)
    assert json.loads(_text(_mcp(server, "settings_get", {})))[field] is True
    assert not _mcp(server, "settings_update", {"changes": {field: False}}).is_error
    assert service.invoke("settings.get", {})[field] is False

    paths = AppPaths.from_base(tmp_path / "terminal")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "conductor-settings.json"
    request.write_text(json.dumps({"changes": {field: True}}), encoding="utf-8")
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)[field] is True


def test_profiles_carry_the_portable_fields_and_keep_the_local_ones(tmp_path: Path) -> None:
    target = tmp_path / "profile.json"
    SettingsProfileService().export(
        UserSettings(**_CHANGED, **_LOCAL),  # type: ignore[arg-type]
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _CHANGED} == _CHANGED
    assert not set(_LOCAL) & set(document["settings"])
    assert set(_LOCAL) <= set(document["preserved_on_import"])
    current = UserSettings(content_speech_recognition="off")
    imported = SettingsProfileService().preview_import(target, current)
    assert imported.settings.content_speech_recognition == "off"
    assert imported.settings.content_grouping_shape == "shared_albums"

    # A v59 profile (0.7.95) lacks them all (and parts A's and C's v60 settings): importing it
    # keeps the current values.
    document["schema"] = "mp3-cleaner-settings-profile-v59"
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
        V0796A_PROFILE_FIELDS
        | V0796B_PROFILE_FIELDS
        | V0796C_PROFILE_FIELDS
        | V0797A_PROFILE_FIELDS
        | settings_profile.V0797B_PROFILE_FIELDS
        | settings_profile.V0798A_PROFILE_FIELDS
        | settings_profile.V0798B_PROFILE_FIELDS
        | settings_profile.V0799_PROFILE_FIELDS
        | settings_profile.V0800_PROFILE_FIELDS
        | settings_profile.V0801_PROFILE_FIELDS
        | settings_profile.V0804_PROFILE_FIELDS
        | settings_profile.V08XR_PROFILE_FIELDS
        | settings_profile.V08XI_PROFILE_FIELDS
        | settings_profile.V08XS_PROFILE_FIELDS
        | settings_profile.V08XAV_PROFILE_FIELDS
        | settings_profile.V08XAF_PROFILE_FIELDS
        | settings_profile.V08XP_PROFILE_FIELDS
        | settings_profile.V08XK_PROFILE_FIELDS
        | settings_profile.V08XL_PROFILE_FIELDS
        | settings_profile.V08XP2_PROFILE_FIELDS
        | settings_profile.V08XT_PROFILE_FIELDS
        | settings_profile.V08XF_PROFILE_FIELDS
        | settings_profile.V08XRC_PROFILE_FIELDS
        | settings_profile.V08XC_PROFILE_FIELDS
        | settings_profile.V08XD_PROFILE_FIELDS
        | settings_profile.V08XY_PROFILE_FIELDS
        | settings_profile.V08XH_PROFILE_FIELDS
        | settings_profile.V08XZ_PROFILE_FIELDS
        | settings_profile.V08XAC_PROFILE_FIELDS
        | settings_profile.V0836LM_PROFILE_FIELDS
        | settings_profile.V0836DQ_PROFILE_FIELDS
        | settings_profile.V0837_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["preserved_on_import"] = [
        field
        for field in document["preserved_on_import"]
        if field not in _LOCAL
        and field not in settings_profile.V0797B_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V0798B_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V08XI_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V08XK_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V08XO_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V08XP2_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V0833B_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V0835D_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V0837_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V0838CXA_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V0839_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V0848MS_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.MOOD_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
        and field not in settings_profile.V0854_MACHINE_LOCAL_FIELDS
    ]
    target.write_text(json.dumps(document), encoding="utf-8")
    kept_from = UserSettings(**_CHANGED)  # type: ignore[arg-type]
    kept = SettingsProfileService().preview_import(target, kept_from)
    assert {field: getattr(kept.settings, field) for field in _CHANGED} == _CHANGED


def test_the_rulings_are_registered_with_their_pairs() -> None:
    defaults = {conflict.id: conflict for conflict in rule_conflicts.detect(UserSettings())}
    assert defaults["personal_recording_over_grouping"].winner == "(ct)"
    assert defaults["unidentified_clip_on_shared_album"].winner == "(cr)"
    assert defaults["no_artist_release_takes_label"].winner == "(cs)"
    assert defaults["show_credit_over_credited_name"].winner == "(cu)"
    assert defaults["grouping_date_over_original_frames"].winner == "(cp)"
    for conflict_id in (
        "personal_recording_over_grouping",
        "unidentified_clip_on_shared_album",
        "no_artist_release_takes_label",
        "show_credit_over_credited_name",
        "grouping_date_over_original_frames",
    ):
        conflict = defaults[conflict_id]
        assert conflict.kind == "precedence" and conflict.example and conflict.resolution
    shared = {
        conflict.id: conflict
        for conflict in rule_conflicts.detect(
            UserSettings(content_grouping_shape="shared_albums", content_class_detection="off")
        )
    }
    assert shared["shared_shape_has_no_source_year"].kind == "inert"
    assert shared["content_rules_without_detection"].kind == "inert"
    assert "unidentified_clip_on_shared_album" not in shared
    off = {
        conflict.id
        for conflict in rule_conflicts.detect(
            UserSettings(
                content_personal_recordings="off",
                content_no_artist_credit="no_artist",
                content_clip_credit="performer",
                content_grouping_date="keep_file_dates",
            )
        )
    }
    assert not off & {
        "personal_recording_over_grouping",
        "no_artist_release_takes_label",
        "show_credit_over_credited_name",
        "grouping_date_over_original_frames",
    }
