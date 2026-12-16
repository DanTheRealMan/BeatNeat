"""Custom text uses the same exact preview, field policies and Undo as managed tags."""

from __future__ import annotations

import asyncio
import csv
import json
from base64 import b64encode
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TIT2, TXXX
from sqlalchemy import delete, update

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation import custom_tag_index
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.custom_tag_values import CUSTOM_TAG_VALUES, read_custom_tag_snapshots
from beatneat.db.models import InventoryRecordModel

_INSPECT = "library.tags.inspect"
_PREVIEW = "library.tags.preview"
_APPLY = "library.tags.apply"
_IMPORT = "library.tags.import.preview"
_CUSTOM_FIELDS_SETTING = "tag_editor_custom_fields"
_NAME = "ShelfCode"
_FIELD = f"custom:{_NAME}"
_BEFORE = "Cabinet A"
_AFTER = "Étage supérieur"


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, tuple[Path, ...]]]:
    app = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    paths = (music / "One.mp3", music / "Two.mp3")
    for path in paths:
        path.write_bytes(mpeg_frames(layer=3))
        tag = ID3()
        tag.add(TIT2(encoding=3, text=["Before"]))
        tag.add(TXXX(encoding=3, desc=_NAME, text=[_BEFORE]))
        tag.add(TXXX(encoding=3, desc="ShelfNote", text=["Keep this note"]))
        tag.save(path)
    app.add_root(music)
    app.scan(roots=[music])
    app.update_settings(
        {"backup_directory": str(tmp_path / "recovery"), "tag_editor_enabled": True}
    )
    try:
        yield app, paths
    finally:
        app.close()


def _reference(app: AutomationService, path: Path) -> dict[str, object]:
    return {"inventory_id": app.get_inventory(path)["id"], "path": str(path)}


def _edit_request(
    app: AutomationService, paths: tuple[Path, ...], *, include_title: bool = False
) -> dict[str, object]:
    actions = [{"action": "set", "field": _FIELD, "value": _AFTER}]
    if include_title:
        actions.append({"action": "set", "field": "title", "value": "After"})
    return {"tracks": [{**_reference(app, path), "actions": actions} for path in paths]}


@pytest.mark.allow_loopback
def test_unlisted_custom_values_are_read_only_and_visible_on_all_surfaces(
    library: tuple[AutomationService, tuple[Path, ...]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    app, paths = library
    original = paths[0].read_bytes()
    request = {"tracks": [_reference(app, paths[0])]}
    source = app.invoke(_INSPECT, request)

    synthetic_token = "synthetic-tag-inspection"
    with TestClient(create_api_app(app, api_token=synthetic_token)) as client:
        response = client.post(
            "/v1/library/tags/inspect",
            json=request,
            headers={"Authorization": f"Bearer {synthetic_token}"},
        )
        assert response.status_code == 200, response.text

    async def read_with_mcp() -> dict[str, Any]:
        async with Client(create_mcp_server(app)) as client:
            reply = await client.call_tool("library_tags_inspect", request)
            assert not reply.is_error
            return json.loads(getattr(reply.content[0], "text", ""))

    mcp_result = asyncio.run(read_with_mcp())
    input_file = tmp_path / "tracks.json"
    input_file.write_text(json.dumps(request), encoding="utf-8")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: app.paths))
    capsys.readouterr()
    assert main(["automation", "call", _INSPECT, "--input-file", str(input_file)]) == 0
    cli_result = json.loads(capsys.readouterr().out)

    for result in (source, response.json(), mcp_result, cli_result):
        assert result["items"][0]["custom_fields"] == {
            _NAME: [_BEFORE],
            "ShelfNote": ["Keep this note"],
        }
    assert paths[0].read_bytes() == original


def test_unlisted_custom_names_are_refused_for_each_submitted_track(
    library: tuple[AutomationService, tuple[Path, ...]],
) -> None:
    app, paths = library
    original = tuple(path.read_bytes() for path in paths)
    preview = app.invoke(_PREVIEW, _edit_request(app, paths))

    assert preview["status"] == "refused"
    assert "confirmation_id" not in preview
    assert [item["path"] for item in preview["refusals"]] == [str(path) for path in paths]
    assert all(_NAME.casefold() in item["reason"].casefold() for item in preview["refusals"])
    assert tuple(path.read_bytes() for path in paths) == original


def test_custom_tag_batch_keeps_builtin_policies_and_undoes_the_exact_bytes(
    library: tuple[AutomationService, tuple[Path, ...]],
) -> None:
    app, paths = library
    app.update_settings(
        {_CUSTOM_FIELDS_SETTING: [_NAME.lower()], "field_policy_title": "never_change"}
    )
    original = tuple(path.read_bytes() for path in paths)
    ids = [app.get_inventory(path)["id"] for path in paths]
    with app.session_factory() as session:
        snapshots = read_custom_tag_snapshots(session, ids)
    assert [snapshots[track].values[_NAME] for track in ids] == [(_BEFORE,), (_BEFORE,)]
    refused = app.invoke(_PREVIEW, _edit_request(app, paths, include_title=True))
    assert refused["status"] == "refused"
    assert all("field policy" in item["reason"] for item in refused["refusals"])
    assert "confirmation_id" not in refused

    preview = app.invoke(_PREVIEW, _edit_request(app, paths))
    assert preview["status"] == "ready"
    assert preview["write_count"] == 2
    for row in preview["items"]:
        assert len(row["changes"]) == 1
        change = row["changes"][0]
        assert change["field"].casefold() == _FIELD.casefold()
        assert change["before"] == [_BEFORE]
        assert change["after"] == [_AFTER]
    assert tuple(path.read_bytes() for path in paths) == original

    confirmation = {"confirmation_id": preview["confirmation_id"]}
    receipt = app.invoke(_APPLY, confirmation)
    assert receipt["written"] == 2
    assert tuple(Path(path).read_bytes() for path in receipt["backup_paths"]) == original
    with app.session_factory() as session:
        snapshots = read_custom_tag_snapshots(session, ids)
    assert [snapshots[track].values[_NAME] for track in ids] == [(_AFTER,), (_AFTER,)]
    for path in paths:
        tags = ID3(path)
        assert tags["TIT2"].text == ["Before"]
        assert tags["TXXX:ShelfNote"].text == ["Keep this note"]
        assert [
            frame.text for frame in tags.getall("TXXX") if frame.desc.casefold() == _NAME.casefold()
        ] == [[_AFTER]]
    with pytest.raises(ValueError, match=r"already confirmed|new tag preview"):
        app.invoke(_APPLY, confirmation)
    app.invoke(receipt["undo_operation"], {"operation_id": receipt["operation_id"]})
    assert tuple(path.read_bytes() for path in paths) == original
    with app.session_factory() as session:
        snapshots = read_custom_tag_snapshots(session, ids)
    assert [snapshots[track].values[_NAME] for track in ids] == [(_BEFORE,), (_BEFORE,)]


def test_removing_custom_write_authority_invalidates_an_existing_preview(
    library: tuple[AutomationService, tuple[Path, ...]],
) -> None:
    app, paths = library
    original = tuple(path.read_bytes() for path in paths)
    app.update_settings({_CUSTOM_FIELDS_SETTING: [_NAME]})
    preview = app.invoke(_PREVIEW, _edit_request(app, paths))
    assert preview["status"] == "ready"
    app.update_settings({_CUSTOM_FIELDS_SETTING: []})

    with pytest.raises(ValueError, match=r"(?i)shelfcode|custom field|new tag preview"):
        app.invoke(_APPLY, {"confirmation_id": preview["confirmation_id"]})
    assert tuple(path.read_bytes() for path in paths) == original


def test_spreadsheet_rows_share_the_custom_write_allowlist(
    library: tuple[AutomationService, tuple[Path, ...]],
) -> None:
    app, paths = library
    original = tuple(path.read_bytes() for path in paths)
    content = StringIO(newline="")
    csv.writer(content).writerows(
        (("Path", "Shelf code"), *((str(path), _AFTER) for path in paths))
    )
    request = {
        "csv_base64": b64encode(content.getvalue().encode("utf-8-sig")).decode("ascii"),
        "encoding": "utf-8-sig",
        "identity_column": "Path",
        "identity_kind": "path",
        "field_columns": {"Shelf code": _FIELD},
    }
    refused = app.invoke(_IMPORT, request)
    assert refused["status"] == "refused"
    assert "confirmation_id" not in refused
    rows = (*refused.get("refusals", ()), *refused.get("csv_refusals", ()))
    assert sorted(row["line"] for row in rows) == [2, 3]
    assert all(_NAME.casefold() in row["reason"].casefold() for row in rows)

    app.update_settings({_CUSTOM_FIELDS_SETTING: [_NAME]})
    preview = app.invoke(_IMPORT, request)
    assert preview["status"] == "ready"
    assert [row["line"] for row in preview["items"]] == [2, 3]
    assert tuple(path.read_bytes() for path in paths) == original
    receipt = app.invoke(_APPLY, {"confirmation_id": preview["confirmation_id"]})
    assert receipt["written"] == 2
    app.invoke(receipt["undo_operation"], {"operation_id": receipt["operation_id"]})
    assert tuple(path.read_bytes() for path in paths) == original


@pytest.mark.parametrize("remove_snapshot", [False, True])
def test_scan_leaves_historical_tag_projection_for_the_explicit_index_run(
    library: tuple[AutomationService, tuple[Path, ...]], remove_snapshot: bool
) -> None:
    app, paths = library
    track = app.get_inventory(paths[0])["id"]
    columns = CUSTOM_TAG_VALUES.c
    with app.session_factory.begin() as session:
        if remove_snapshot:
            session.execute(delete(CUSTOM_TAG_VALUES).where(columns.inventory_record_id == track))
        else:
            session.execute(
                update(CUSTOM_TAG_VALUES)
                .where(columns.inventory_record_id == track)
                .values(modified_time_ns=0)
            )
        assert read_custom_tag_snapshots(session, (track,)) == {}
    app.scan(roots=[paths[0].parent])
    with app.session_factory() as session:
        assert read_custom_tag_snapshots(session, (track,)) == {}

    run = app.submit_operation_run("library.tags.custom.index", {}, transport="test")
    finished = app.get_operation_run(run["run_id"], wait_seconds=30)
    assert finished["status"] == "completed", finished
    assert finished["result"]["indexed"] == 1
    assert finished["result"]["unavailable"] == 0
    with app.session_factory() as session:
        snapshots = read_custom_tag_snapshots(session, (track,))
    assert snapshots[track].values[_NAME] == (_BEFORE,)


@pytest.mark.parametrize("stop", [False, True])
def test_continue_keeps_the_same_run_and_skips_committed_custom_projections(
    library: tuple[AutomationService, tuple[Path, ...]],
    monkeypatch: pytest.MonkeyPatch,
    stop: bool,
) -> None:
    app, paths = library
    originals = [path.read_bytes() for path in paths]
    track_ids = tuple(app.get_inventory(path)["id"] for path in paths)
    with app.session_factory.begin() as session:
        session.execute(delete(CUSTOM_TAG_VALUES))
    entered, released = Event(), Event()
    read_tracks: list[int] = []
    read_one = custom_tag_index._read_one

    def read_target(target: custom_tag_index._Target) -> Any:
        read_tracks.append(target[0])
        if len(read_tracks) == 1:
            entered.set()
            assert released.wait(20)
        return read_one(target)

    monkeypatch.setattr(custom_tag_index, "_CHUNK", 1)
    monkeypatch.setattr(custom_tag_index, "_read_one", read_target)
    app.operation_runs.background = True
    run = app.submit_operation_run("library.tags.custom.index", {}, transport="test")
    run_id = run["run_id"]
    try:
        assert entered.wait(10)
        if stop:
            app.stop_operation_run(run_id)
        else:
            app.pause_operation_run(run_id)
    finally:
        released.set()
    paused = app.get_operation_run(run_id, wait_seconds=30)
    assert paused["status"] == "paused" and paused["controls"]["resume"]
    assert paused["stop_reason"] == "paused"
    with app.session_factory() as session:
        assert set(read_custom_tag_snapshots(session, track_ids)) == {read_tracks[0]}

    resumed = app.resume_operation_run(run_id)
    assert resumed["run_id"] == run_id and resumed["segment"] == 2
    done = app.get_operation_run(run_id, wait_seconds=30)
    assert done["status"] == "completed" and done["result"]["indexed"] == 1
    assert sorted(read_tracks) == sorted(track_ids)
    assert [path.read_bytes() for path in paths] == originals


def test_custom_index_rechecks_the_inventory_identity_before_storing(
    library: tuple[AutomationService, tuple[Path, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, paths = library
    track = app.get_inventory(paths[0])["id"]
    with app.session_factory.begin() as session:
        session.execute(
            delete(CUSTOM_TAG_VALUES).where(CUSTOM_TAG_VALUES.c.inventory_record_id == track)
        )
    read_one = custom_tag_index._read_one

    def change_after_read(target: custom_tag_index._Target) -> Any:
        result = read_one(target)
        with app.session_factory.begin() as session:
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.id == track)
                .values(modified_time_ns=InventoryRecordModel.modified_time_ns + 1)
            )
        return result

    monkeypatch.setattr(custom_tag_index, "_read_one", change_after_read)
    result = custom_tag_index.index_missing_custom_tags(app)
    assert result == {"indexed": 0, "unavailable": 1, "total": 2, "stopped": False}
    with app.session_factory() as session:
        assert read_custom_tag_snapshots(session, (track,)) == {}


def test_custom_index_finds_pending_tracks_beyond_a_completed_page_and_times_new_work(
    library: tuple[AutomationService, tuple[Path, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, paths = library
    last = max(app.get_inventory(path)["id"] for path in paths)
    with app.session_factory.begin() as session:
        session.execute(
            delete(CUSTOM_TAG_VALUES).where(CUSTOM_TAG_VALUES.c.inventory_record_id == last)
        )
    monkeypatch.setattr(custom_tag_index, "_CHUNK", 1)
    marks: list[tuple[int, int]] = []
    result = custom_tag_index.index_missing_custom_tags(
        app, progress=lambda done, total, _: marks.append((done, total))
    )
    assert marks == [(0, 1), (1, 1)]
    assert result == {"indexed": 1, "unavailable": 0, "total": 2, "stopped": False}


def test_custom_index_commits_consecutive_reads_together(
    library: tuple[AutomationService, tuple[Path, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, paths = library
    with app.session_factory.begin() as session:
        session.execute(delete(CUSTOM_TAG_VALUES))
    commits = []
    store_pending = custom_tag_index._store_pending

    def record_commit(session, candidates, scope):
        commits.append(tuple(candidate.inventory_id for candidate in candidates))
        return store_pending(session, candidates, scope)

    monkeypatch.setattr(custom_tag_index, "_CHUNK", 1)
    monkeypatch.setattr(custom_tag_index, "monotonic", lambda: 0.0, raising=False)
    monkeypatch.setattr(custom_tag_index, "_store_pending", record_commit)
    result = custom_tag_index.index_missing_custom_tags(app)

    ids = tuple(app.get_inventory(path)["id"] for path in paths)
    assert commits == [tuple(sorted(ids))]
    assert result == {"indexed": 2, "unavailable": 0, "total": 2, "stopped": False}


@pytest.mark.allow_loopback
def test_custom_index_uses_the_same_operation_run_on_every_surface(
    library: tuple[AutomationService, tuple[Path, ...]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    app, _paths = library
    token = "synthetic-custom-index"
    with TestClient(create_api_app(app, api_token=token)) as client:
        response = client.post(
            "/v1/library/tags/custom/index", headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 200, response.text

    async def via_mcp() -> dict[str, Any]:
        async with Client(create_mcp_server(app)) as client:
            reply = await client.call_tool("library_tags_custom_index", {})
            assert not reply.is_error
            return json.loads(getattr(reply.content[0], "text", ""))

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: app.paths))
    capsys.readouterr()
    assert main(["automation", "call", "library.tags.custom.index"]) == 0
    cli = json.loads(capsys.readouterr().out)
    for response_document in (response.json(), asyncio.run(via_mcp()), cli):
        run = app.get_operation_run(response_document["run_id"], wait_seconds=30)
        assert run["status"] == "completed"
        assert run["result"] == {"indexed": 0, "unavailable": 0, "total": 2, "stopped": False}
