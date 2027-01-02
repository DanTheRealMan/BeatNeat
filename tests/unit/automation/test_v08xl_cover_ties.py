"""0.8.19: Cover ties. A Mixed covers album whose most common pictures are carried by
the same number of tracks has no clear main cover. By default (``mixed_covers_ties`` ``ask``)
the plan lists the tied pictures as candidates and the user picks the one
written in the pre-review; there is never an automatic tie-break. ``leave`` leaves the album out
as 0.8.17 did.

The plan, the preview with and without a choice, the binding of the choice, the execute and its
undo, three-way ties, stand-ins and several albums at once. Synthetic library in temporary
folders only.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.cover_facts_support import picture, track

from beatneat.application import album_index
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.cover_marker_repository import MarkedCoverCommit
from beatneat.db.repositories import InventoryRepository

pytestmark = pytest.mark.allow_loopback

RED = picture(600, seed=1)
BLUE = picture(500, seed=7)
GREEN = picture(700, seed=4)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _key(owner: str = "Juniper Vale", album: str = "Glasshouse") -> str:
    return f"{owner.casefold()}\x1f{album.casefold()}"


def _cover(path: Path) -> bytes | None:
    cover = read_media_embedded_front_cover(path)
    return None if cover is None else bytes(cover.data)


def _open(tmp_path: Path, music: Path, **settings: Any) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    backups = tmp_path / "backups"
    backups.mkdir(exist_ok=True)
    service.update_settings({"embed_artwork": True, "backup_directory": str(backups), **settings})
    service.add_root(music)
    service.scan(roots=[music])
    album_index.clear_album_caches()
    return service


def _album(
    music: Path, covers: list[bytes | None], *, album: str = "Glasshouse"
) -> dict[str, Path]:
    """One album folder whose numbered tracks carry ``covers`` in order."""

    return {
        f"0{number}": track(
            music / album / f"0{number}.mp3", title=f"Song {number}", album=album, cover=cover
        )
        for number, cover in enumerate(covers, start=1)
    }


def _record_id(service: AutomationService, path: Path) -> int:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return int(record.id)


@pytest.fixture
def tie(tmp_path: Path) -> Iterator[tuple[AutomationService, dict[str, Path]]]:
    """Glasshouse: 01 and 02 carry the red picture, 03 and 04 the blue one (a two-way tie)."""

    music = tmp_path / "Music"
    tracks = _album(music, [RED, RED, BLUE, BLUE])
    service = _open(tmp_path, music)
    try:
        yield service, tracks
    finally:
        service.close()
        album_index.clear_album_caches()


# -- the plan --------------------------------------------------------------------------------


def test_a_tie_needs_a_choice_and_lists_its_candidates(
    tie: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, tracks = tie
    plan = service.plan_mixed_covers()
    assert plan["totals"]["albums_needing_choice"] == 1
    assert plan["totals"]["albums_offered"] == 0 and plan["totals"]["albums_skipped"] == 0
    album = plan["albums"][0]
    assert album["status"] == "needs_choice" and album["needs_choice"] is True
    assert album["skipped"] is None and album["main_cover"] is None
    assert album["odd_tracks"] == [] and "Choose the album's main cover" in album["why"]
    by_choice = {candidate["choice"]: candidate for candidate in album["candidates"]}
    assert set(by_choice) == {_sha(RED), _sha(BLUE)}
    red = by_choice[_sha(RED)]
    # Each candidate: its largest rendition, size, file, tracks, folders and the odd tracks it
    # would be written to.
    assert (red["width"], red["height"], red["tracks"]) == (600, 600, 2)
    assert Path(red["source_path"]).name == "01.mp3"
    assert red["folders"] == [str(tracks["01"].parent)]
    assert sorted(Path(odd["path"]).name for odd in red["odd_tracks"]) == ["03.mp3", "04.mp3"]
    assert red["tracks_checked"] == 2 and red["skipped"] is None
    blue = by_choice[_sha(BLUE)]
    assert sorted(Path(odd["path"]).name for odd in blue["odd_tracks"]) == ["01.mp3", "02.mp3"]
    # The status filter names them.
    assert service.plan_mixed_covers(status="needs_choice")["total"] == 1
    assert service.plan_mixed_covers(status="skipped")["total"] == 0


def test_a_tie_under_leave_is_left_out_as_before(
    tie: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, _tracks = tie
    service.update_settings({"mixed_covers_ties": "leave"})
    album = service.plan_mixed_covers()["albums"][0]
    assert album["status"] == "skipped" and album["skipped"] == "tie"
    assert album["candidates"] == [] and "No clear main cover" in album["why"]
    # A choice changes nothing under leave: the album stays out and nothing is bound.
    preview = service.preview_mixed_covers(keys=[_key()], choices={_key(): _sha(RED)})
    assert preview["confirmation_id"] is None and preview["albums"][0]["skipped"] == "tie"


# -- the preview -----------------------------------------------------------------------------


def test_a_tie_previewed_without_a_choice_binds_nothing(
    tie: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, tracks = tie
    before = {name: path.read_bytes() for name, path in tracks.items()}
    preview = service.preview_mixed_covers(keys=[_key()])
    assert preview["confirmation_id"] is None and preview["albums_offered"] == 0
    assert preview["albums_needing_choice"] == 1 and preview["needs_choice_keys"] == [_key()]
    assert preview["choices"] == {} and preview["tracks_checked"] == 0
    album = preview["albums"][0]
    assert album["status"] == "needs_choice" and len(album["candidates"]) == 2
    assert {name: path.read_bytes() for name, path in tracks.items()} == before


def test_a_picked_tie_is_written_and_undone(
    tie: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, tracks = tie
    before = {name: path.read_bytes() for name, path in tracks.items()}
    preview = service.preview_mixed_covers(keys=[_key()], choices={_key(): _sha(BLUE)})
    assert preview["albums_offered"] == 1 and preview["albums_needing_choice"] == 0
    assert preview["choices"] == {_key(): _sha(BLUE)}
    album = preview["albums"][0]
    assert album["status"] == "offered" and album["choice"] == _sha(BLUE)
    assert album["main_cover"]["sha256"] == _sha(BLUE)
    assert album["main_cover"]["source_verified"] is True
    assert len(album["candidates"]) == 2  # the tie stays visible
    assert sorted(Path(odd["path"]).name for odd in album["odd_tracks"]) == ["01.mp3", "02.mp3"]
    result = service.execute_mixed_covers(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["tracks_written"] == 2 and result["failed_paths"] == []
    assert _cover(tracks["01"]) == BLUE and _cover(tracks["02"]) == BLUE
    assert tracks["03"].read_bytes() == before["03"]
    for operation in result["undo"]["operation_ids"]:
        service.undo_artwork(operation)
    assert {name: path.read_bytes() for name, path in tracks.items()} == before


def test_the_confirmation_binds_the_choice(
    tie: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, tracks = tie
    red = service.preview_mixed_covers(keys=[_key()], choices={_key(): _sha(RED)})
    blue = service.preview_mixed_covers(keys=[_key()], choices={_key(): _sha(BLUE)})
    assert red["confirmation_id"] != blue["confirmation_id"]
    before = {name: path.read_bytes() for name, path in tracks.items()}
    # A pick changed between the preview and the execute is refused, and nothing is written.
    with pytest.raises(ValueError, match="preview again with the new choice"):
        service.execute_mixed_covers(
            confirmation_id=red["confirmation_id"],
            choices={_key(): _sha(BLUE)},
            synchronize_plex=False,
        )
    assert {name: path.read_bytes() for name, path in tracks.items()} == before
    # The same picks are accepted.
    result = service.execute_mixed_covers(
        confirmation_id=blue["confirmation_id"],
        choices={_key(): _sha(BLUE).upper()},
        synchronize_plex=False,
    )
    assert result["tracks_written"] == 2 and _cover(tracks["01"]) == BLUE


def test_another_process_rebuilds_a_picked_tie_only_with_the_same_choice(
    tie: tuple[AutomationService, dict[str, Path]], tmp_path: Path
) -> None:
    service, tracks = tie
    preview = service.invoke(
        "library.albums.mixed_covers.preview",
        {"keys": [_key()], "choices": {_key(): _sha(RED)}},
    )
    other = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        for choices in (None, {_key(): _sha(BLUE)}):
            arguments: dict[str, Any] = {
                "confirmation_id": preview["confirmation_id"],
                "keys": [_key()],
                "synchronize_plex": False,
            }
            if choices is not None:
                arguments["choices"] = choices
            with pytest.raises(ValueError, match="Use a fresh preview"):
                other.invoke("library.albums.mixed_covers.execute", arguments)
        result = other.invoke(
            "library.albums.mixed_covers.execute",
            {
                "confirmation_id": preview["confirmation_id"],
                "keys": [_key()],
                "choices": {_key(): _sha(RED)},
                "synchronize_plex": False,
            },
        )
        assert result["tracks_written"] == 2
        assert _cover(tracks["03"]) == RED and _cover(tracks["04"]) == RED
    finally:
        other.close()


def test_a_three_way_tie(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    tracks = _album(music, [RED, RED, BLUE, BLUE, GREEN, GREEN])
    service = _open(tmp_path, music)
    try:
        album = service.plan_mixed_covers()["albums"][0]
        assert album["status"] == "needs_choice"
        candidates = {candidate["choice"]: candidate for candidate in album["candidates"]}
        assert set(candidates) == {_sha(RED), _sha(BLUE), _sha(GREEN)}
        assert all(candidate["tracks_offered"] == 4 for candidate in candidates.values())
        preview = service.preview_mixed_covers(keys=[_key()], choices={_key(): _sha(GREEN)})
        assert preview["tracks_checked"] == 4
        result = service.execute_mixed_covers(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        assert result["tracks_written"] == 4
        assert all(_cover(path) == GREEN for path in tracks.values())
    finally:
        service.close()
        album_index.clear_album_caches()


def test_a_stand_in_breaks_a_would_be_tie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """03 carries the blue picture as a stand-in: it never votes, so red (two tracks) beats blue
    (one) and the album is offered with red as its main cover, 03 offered unchecked."""

    music = tmp_path / "Music"
    tracks = _album(music, [RED, RED, BLUE, BLUE])
    service = _open(tmp_path, music)
    try:
        stand_in = _record_id(service, tracks["03"])
        now = datetime.now(UTC)

        def commits(_session: Any, **_kwargs: Any) -> tuple[MarkedCoverCommit, ...]:
            return (
                MarkedCoverCommit(
                    operation_id="stand-in",
                    source_path=str(tracks["03"]),
                    committed_at=now,
                    marker={"representative": True},
                    provider_key=None,
                    expected_url=None,
                    payload_sha256=None,
                    journal_path=str(tracks["03"]),
                    inventory_record_id=stand_in,
                    followed=False,
                ),
            )

        monkeypatch.setattr(album_index, "marked_cover_commits", commits)
        album_index.clear_album_caches()
        album = service.plan_mixed_covers()["albums"][0]
        assert album["status"] == "offered" and album["candidates"] == []
        assert album["main_cover"]["sha256"] == _sha(RED)
        offered = {Path(odd["path"]).name: odd for odd in album["odd_tracks"]}
        assert offered["03.mp3"]["protection"] == "stand_in"
        assert offered["03.mp3"]["checked"] is False and offered["04.mp3"]["checked"] is True
    finally:
        service.close()
        album_index.clear_album_caches()


def test_several_albums_with_one_left_unpicked(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    glasshouse = _album(music, [RED, RED, BLUE, BLUE])
    lantern = _album(music, [GREEN, GREEN, BLUE, BLUE], album="Lantern")
    service = _open(tmp_path, music)
    try:
        keys = [_key(), _key(album="Lantern")]
        preview = service.preview_mixed_covers(keys=keys, choices={_key(): _sha(RED)})
        assert preview["albums_offered"] == 1 and preview["albums_needing_choice"] == 1
        assert preview["needs_choice_keys"] == [_key(album="Lantern")]
        statuses = {album["key"]: album["status"] for album in preview["albums"]}
        assert statuses == {_key(): "offered", _key(album="Lantern"): "needs_choice"}
        before = {name: path.read_bytes() for name, path in lantern.items()}
        result = service.execute_mixed_covers(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        assert result["tracks_written"] == 2 and len(result["albums"]) == 1
        assert _cover(glasshouse["03"]) == RED
        assert {name: path.read_bytes() for name, path in lantern.items()} == before
    finally:
        service.close()
        album_index.clear_album_caches()


def test_a_tie_whose_pictures_are_all_small_is_left_out(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    _album(music, [picture(200, seed=2), picture(200, seed=2), BLUE, BLUE])
    service = _open(tmp_path, music, albums_small_cover_min_pixels=550)
    try:
        album = service.plan_mixed_covers()["albums"][0]
        # Blue (500 px) and the 200 px picture are both under 550: nothing can be written.
        assert album["status"] == "skipped" and album["skipped"] == "small"
        assert len(album["candidates"]) == 2
        service.update_settings({"albums_small_cover_min_pixels": 300})
        album = service.plan_mixed_covers()["albums"][0]
        # Blue can be written now; the small one stays a candidate marked small.
        assert album["status"] == "needs_choice"
        small = next(item for item in album["candidates"] if item["width"] == 200)
        assert small["skipped"] == "small" and "small-cover size" in small["why"]
        preview = service.preview_mixed_covers(keys=[_key()], choices={_key(): small["choice"]})
        assert preview["confirmation_id"] is None
        assert preview["albums"][0]["skipped"] == "small"
    finally:
        service.close()
        album_index.clear_album_caches()


def test_a_choice_that_names_no_candidate_is_refused_or_left_out(
    tie: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, _tracks = tie
    other = _sha(GREEN)
    preview = service.preview_mixed_covers(keys=[_key()], choices={_key(): other})
    assert preview["confirmation_id"] is None
    assert preview["albums"][0]["skipped"] == "choice_mismatch"
    assert len(preview["albums"][0]["candidates"]) == 2
    for bad in (
        {_key(): "not a digest"},
        {_key(): "g" * 64},
        {"another album": _sha(RED)},
        {_key(): 7},
        [_sha(RED)],
    ):
        with pytest.raises(ValueError):
            service.invoke(
                "library.albums.mixed_covers.preview", {"keys": [_key()], "choices": bad}
            )


def test_a_clear_main_cover_accepts_its_own_picture_as_the_choice(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    _album(music, [RED, RED, RED, BLUE])
    service = _open(tmp_path, music)
    try:
        own = service.preview_mixed_covers(keys=[_key()], choices={_key(): _sha(RED)})
        assert own["albums_offered"] == 1 and own["choices"] == {_key(): _sha(RED)}
        moved = service.preview_mixed_covers(keys=[_key()], choices={_key(): _sha(BLUE)})
        assert moved["confirmation_id"] is None
        assert moved["albums"][0]["skipped"] == "choice_mismatch"
    finally:
        service.close()
        album_index.clear_album_caches()


# -- the interfaces --------------------------------------------------------------------------


def test_http_mcp_and_the_cli_carry_the_choice(
    tie: tuple[AutomationService, dict[str, Path]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    service, tracks = tie
    choices = {_key(): _sha(BLUE)}
    # The CLI's generic call: a preview with a choice in a one-shot process.
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )
    arguments = json.dumps({"keys": [_key()], "choices": {_key(): _sha(RED)}})
    assert (
        main(
            [
                "automation",
                "call",
                "library.albums.mixed_covers.preview",
                "--input",
                arguments,
            ]
        )
        == 0
    )
    document = json.loads(capsys.readouterr().out)
    assert document["choices"] == {_key(): _sha(RED)}
    assert document["albums"][0]["main_cover"]["sha256"] == _sha(RED)

    # HTTP: the plan's status filter and the preview's choices.
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(app) as client:
        plan = client.post(
            "/v1/library/albums/mixed-covers/plan",
            json={"status": "needs_choice"},
            headers=headers,
        )
        assert plan.status_code == 200, plan.text
        assert plan.json()["total"] == 1
        preview = client.post(
            "/v1/library/albums/mixed-covers/preview",
            json={"keys": [_key()], "choices": choices},
            headers=headers,
        )
        assert preview.status_code == 200, preview.text
        assert preview.json()["choices"] == choices
        refused = client.post(
            "/v1/library/albums/mixed-covers/execute",
            json={
                "confirmation_id": preview.json()["confirmation_id"],
                "choices": {_key(): _sha(RED)},
                "synchronize_plex": False,
            },
            headers=headers,
        )
        assert refused.status_code == 400 and "new choice" in refused.text
        schema = client.get("/openapi.json").json()["components"]["schemas"]
    assert "choices" in schema["MixedCoversPreviewRequest"]["properties"]
    assert "choices" in schema["MixedCoversExecuteRequest"]["properties"]
    assert "needs_choice" in json.dumps(schema["MixedCoversPlanRequest"])

    # MCP: preview with the choice, execute with it.
    server = create_mcp_server(service)

    async def exercise() -> dict[str, Any]:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert "choices" in json.dumps(
                tools["library_albums_mixed_covers_preview"].input_schema
            )
            assert "choices" in json.dumps(
                tools["library_albums_mixed_covers_execute"].input_schema
            )
            previewed = await client.call_tool(
                "library_albums_mixed_covers_preview", {"keys": [_key()], "choices": choices}
            )
            assert previewed.is_error is False
            bound = json.loads(previewed.content[0].text)  # type: ignore[union-attr]
            assert bound["choices"] == choices
            executed = await client.call_tool(
                "library_albums_mixed_covers_execute",
                {
                    "confirmation_id": bound["confirmation_id"],
                    "choices": choices,
                    "synchronize_plex": False,
                },
            )
            assert executed.is_error is False
            return dict(json.loads(executed.content[0].text))  # type: ignore[union-attr]

    written = asyncio.run(exercise())
    assert written["tracks_written"] == 2 and _cover(tracks["01"]) == BLUE


def test_the_catalog_and_settings_get_describe_ties(
    tie: tuple[AutomationService, dict[str, Path]],
) -> None:
    service, _tracks = tie
    catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    assert "`needs_choice`" in catalog["library.albums.mixed_covers.plan"]["summary"]
    assert "`choices`" in catalog["library.albums.mixed_covers.preview"]["summary"]
    assert "`choices`" in catalog["library.albums.mixed_covers.execute"]["summary"]
    assert "`mixed_covers_ties`" in catalog["settings.get"]["summary"]
    assert service.invoke("settings.get")["mixed_covers_ties"] == "ask"


def test_the_setting_lives_everywhere_and_v72_profiles_predate_it(tmp_path: Path) -> None:
    from beatneat.application import settings_profile as _settings_profile
    from beatneat.application.settings_profile import (
        PROFILE_SCHEMA,
        V08XAC_PROFILE_FIELDS,
        V08XC_PROFILE_FIELDS,
        V08XD_PROFILE_FIELDS,
        V08XF_PROFILE_FIELDS,
        V08XH_PROFILE_FIELDS,
        V08XL_PROFILE_FIELDS,
        V08XP2_PROFILE_FIELDS,
        V08XRC_PROFILE_FIELDS,
        V08XT_PROFILE_FIELDS,
        V08XY_PROFILE_FIELDS,
        V08XZ_PROFILE_FIELDS,
        V0836DQ_PROFILE_FIELDS,
        V0836LM_PROFILE_FIELDS,
        V0837_PROFILE_FIELDS,
        SettingsProfileError,
        SettingsProfileService,
    )
    from beatneat.config import UserSettings
    from beatneat.ui.albums_settings import ROWS
    from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
    from beatneat.ui.setting_details import SETTING_DETAILS
    from beatneat.ui.settings_layout import placement

    assert UserSettings().mixed_covers_ties == "ask"
    with pytest.raises(ValueError):
        UserSettings.model_validate({"mixed_covers_ties": "pick"})
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert set(V08XL_PROFILE_FIELDS) == {"mixed_covers_ties"}
    assert "mixed_covers_ties" in SETTING_DETAILS
    (reference,) = [row for row in SETTINGS_REFERENCE if row.field == "mixed_covers_ties"]
    assert reference.control == "mixedCoversTiesComboBox"
    (row,) = [item for item in ROWS if item.field == "mixed_covers_ties"]
    assert row.object_name == "mixedCoversTiesComboBox"
    assert [value for _label, value in row.choices] == ["ask", "leave"]
    where = placement("mixed_covers_ties")
    assert (where.group, where.section, where.tier) == ("covers", "albums_view", "advanced")

    service = SettingsProfileService()
    target = tmp_path / "profile.json"
    service.export(UserSettings(mixed_covers_ties="leave"), target)
    document: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["mixed_covers_ties"] == "leave"
    assert service.preview_import(target, UserSettings()).settings.mixed_covers_ties == "leave"
    # A v72 profile (0.8.17) predates it: the current value stays, and it may not name it.
    document["schema"] = "mp3-cleaner-settings-profile-v72"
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
    del document["settings"]["mixed_covers_ties"]
    for field in (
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
    ):  # v74, v75 and v76 are newer still
        del document["settings"][field]
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = service.preview_import(target, UserSettings(mixed_covers_ties="leave"))
    assert kept.settings.mixed_covers_ties == "leave"
    assert not any(change.field == "mixed_covers_ties" for change in kept.changes)
    document["settings"]["mixed_covers_ties"] = "ask"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        service.preview_import(target, UserSettings())
