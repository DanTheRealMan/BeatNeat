"""Several separate Review writes folded into one Activity row use batch Undo."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from tests.unit.automation.test_v08x_activity_interfaces import HEADERS, TOKEN, _mcp, _text
from tests.unit.automation.test_v0863_rolled_back_approvals import _library

from beatneat.application import stopped_batch_undo as batch
from beatneat.application.activity_feed import read_activity
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService


def apply_one(service: AutomationService, item: dict[str, str]) -> str:
    song, candidate = Path(item["path"]), item["candidate_id"]
    preview = service.preview_review_apply(song, candidate, path_update_mode="keep_current")
    result = service.execute_review_apply(
        song,
        candidate,
        path_update_mode="keep_current",
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )
    return str(result["operation_id"])


def without_old_tags(service: AutomationService) -> None:
    """As an Apply of a version before 0.9.10 with database history only: nothing to go back to."""
    with service.session_factory.begin() as session:
        session.execute(text("DELETE FROM app_settings WHERE key LIKE 'review.tags.%'"))


def group_id(service: AutomationService, ids: list[str]) -> str:
    feed = read_activity(service.session_factory, offset=0)
    row = next(entry for entry in feed.entries if entry.operation_ids == tuple(reversed(ids)))
    assert row.source == "review" and row.kind == "write"
    group = getattr(row, "batch_undo_operation_id", None)
    assert group, "The grouped Review writes have no Undo"
    return str(group)


def test_undo_one_grouped_review_song_keeps_the_other_and_the_group_action(tmp_path: Path) -> None:
    service, items = _library(tmp_path, "per-song", 2)
    try:
        paths = [Path(item["path"]) for item in items]
        original = [p.read_bytes() for p in paths]
        ids = [apply_one(service, item) for item in items]
        written = [p.read_bytes() for p in paths]
        key = "file:" + ids[-1]
        group = group_id(service, ids)
        detail = service.invoke("history.activity.detail", {"key": key})
        buttons = detail["undo_items"]
        assert [item["operation_id"] for item in buttons] == ids[::-1]
        assert all(item["undo_operation"] == "review.undo" for item in buttons)
        assert all(not item["undone"] for item in buttons)
        assert paths[0].name in buttons[-1]["title"]
        service.invoke("review.undo", {"operation_id": buttons[-1]["operation_id"]})
        assert [p.read_bytes() for p in paths] == [original[0], written[1]]
        assert group_id(service, ids) == group
        current = service.invoke("history.activity.detail", {"key": key})
        assert [(i["operation_id"], i["undone"]) for i in current["undo_items"]] == [
            (ids[1], False),
            (ids[0], True),
        ]
        assert len(service.preview_stopped_batch_undo(group)["files"]) == 1
    finally:
        service.close()


def test_group_undo_is_newest_first_and_resumes_with_the_same_scope(tmp_path: Path) -> None:
    service, items = _library(tmp_path, "group", 3)
    try:
        paths = [Path(item["path"]) for item in items]
        originals = [path.read_bytes() for path in paths]
        ids = [apply_one(service, item) for item in items]
        group = group_id(service, ids)
        preview = service.invoke("review.stopped_batch_undo.preview", {"operation_id": group})
        assert [file["member_operation_id"] for file in preview["files"]] == ids[::-1]
        confirmed = preview["confirmation_id"]
        progress = []
        paused = service.execute_stopped_batch_undo(
            group,
            confirmed,
            is_cancelled=lambda: len(progress) > 1,
            progress=lambda done, _total, _path: progress.append(done),
        )
        assert progress == [0, 1]
        assert paused["cancelled"] and paused["not_attempted_count"] == 2
        assert paths[-1].read_bytes() == originals[-1]
        assert paths[0].read_bytes() != originals[0]
        assert group_id(service, ids) == group
        result = service.invoke(
            "review.stopped_batch_undo.execute",
            {"operation_id": group, "confirmation_id": confirmed},
        )
        assert [file["member_operation_id"] for file in result["undone"]] == ids[-2::-1]
        assert [path.read_bytes() for path in paths] == originals
        assert not service.preview_stopped_batch_undo(group)["offered"]
        again = service.execute_stopped_batch_undo(group, confirmed)
        assert not again["undone"] and again["already_put_back_count"] == len(ids)
        assert not any(
            getattr(entry, "batch_undo_operation_id", None)
            for entry in read_activity(service.session_factory).entries
        )
    finally:
        service.close()


def test_group_excludes_new_writes_and_never_adds_a_previously_refused_file(
    tmp_path: Path,
) -> None:
    service, items = _library(tmp_path, "scope", 3)
    try:
        ids = [apply_one(service, item) for item in items[:2]]
        group = group_id(service, ids)
        first = service.preview_stopped_batch_undo(group)
        ids.append(apply_one(service, items[2]))
        written = [Path(item["path"]).read_bytes() for item in items]
        expanded = group_id(service, ids)
        assert expanded != group
        with pytest.raises(ValueError):
            service.execute_stopped_batch_undo(expanded, first["confirmation_id"])
        assert not service.preview_stopped_batch_undo(group)["offered"]
        with pytest.raises(ValueError):
            service.execute_stopped_batch_undo(group, first["confirmation_id"])
        assert [Path(item["path"]).read_bytes() for item in items] == written
        old, middle, newest = (Path(item["path"]) for item in items)
        old.write_bytes(b"unrelated bytes")
        preview = service.preview_stopped_batch_undo(expanded)
        assert preview["changed_count"] == 1
        old.write_bytes(written[0])
        middle.write_bytes(b"changed after preview")
        result = service.execute_stopped_batch_undo(expanded, preview["confirmation_id"])
        assert result["undone_count"] == result["refused_count"] == result["not_offered_count"] == 1
        assert old.read_bytes() == written[0]
        assert middle.read_bytes() == b"changed after preview"
        assert newest.read_bytes() != written[2]
    finally:
        service.close()


def test_large_group_confirmation_binds_the_last_offered_file() -> None:
    members = [f"{index:032x}" for index in range(1000)]
    operation = "activity-" + "a" * 64
    offered = [0, 255, 256, 999]
    confirmation = batch._confirmation(operation, members, offered)
    assert len(confirmation) == 314
    assert batch._confirmed_indexes(confirmation, operation, members) == frozenset(offered)
    assert batch._confirmed_indexes(confirmation[:-1], operation, members) is None
    assert batch._confirmed_indexes(confirmation, operation, members[:-1]) is None
    members[-1] = "b" * 32
    assert batch._confirmed_indexes(confirmation, operation, members) is None


@pytest.mark.allow_loopback  # Windows asyncio uses a socket pair for the in-process clients.
def test_http_and_mcp_share_the_group_preview_and_exact_confirmation(tmp_path: Path) -> None:
    service, items = _library(tmp_path, "interfaces", 2)
    try:
        originals = [Path(item["path"]).read_bytes() for item in items]
        ids = [apply_one(service, item) for item in items]
        args = {"operation_id": group_id(service, ids)}
        run = _mcp(create_mcp_server(service), "review_stopped_batch_undo_preview", args)
        assert not run.is_error
        preview = json.loads(_text(run))
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            url = "/v1/review/stopped-batch-undo/"
            response = client.post(url + "preview", json=args, headers=HEADERS)
            assert response.status_code == 200
            assert response.json() == preview
            confirmation = preview["confirmation_id"]
            for invalid in ("0" * 128, confirmation + "0"):
                response = client.post(
                    url + "execute",
                    json={**args, "confirmation_id": invalid},
                    headers=HEADERS,
                )
                assert response.status_code == 400
            response = client.post(
                url + "execute",
                json={**args, "confirmation_id": confirmation},
                headers=HEADERS,
            )
            assert response.status_code == 200
            assert response.json()["undone_count"] == 2
        assert [Path(item["path"]).read_bytes() for item in items] == originals
    finally:
        service.close()
