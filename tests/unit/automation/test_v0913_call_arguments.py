"""A script may call a new operation without first looking up its arguments."""

from collections.abc import Iterator
from contextlib import closing
from typing import Any

import pytest
from fastapi.testclient import TestClient

from beatneat.automation.api import create_api_app
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

# The additions to operation_arguments.json since 0.9.12, including the reads
# for which no arguments is a complete request.
NEW_OPERATIONS = {
    "artwork.album_covers": "key",
    "library.albums.why_split": "title",
    "library.intake.answer.execute": "confirmation_id",
    "library.intake.answer.preview": "song",
    "library.intake.arrivals.list": None,
    "library.intake.folders.list": None,
    "library.intake.folders.update": "folder",
    "library.intake.pause": "folder",
    "library.intake.permission.preview": "folder",
    "library.intake.permission.withdraw": "folder",
    "library.intake.resume": "folder",
    "library.intake.status": None,
    "library.intake.undo.execute": "confirmation_id",
    "library.intake.undo.preview": "run_id",
    "library.moved_folder.compare": "old_folder",
    "library.moved_folder.find": None,
    "library.moved_folder.forget": "move_id",
    "library.moved_folder.songs": "move_id",
    "library.moved_folder.status": None,
    "library.moved_folder.takeover.execute": "move_id",
    "library.moved_folder.takeover.preview": "move_id",
    "library.moved_folder.undo.execute": "move_id",
    "library.moved_folder.undo.preview": "move_id",
    "library.selection.summary": "filter",
    "library.split_album.execute": "confirmation_id",
    "library.split_album.find": None,
    "library.split_album.preview": "path",
    "library.split_album.undo": "run_id",
    "playlists.songs.add.execute": "confirmation_id",
    "playlists.songs.add.preview": "program",
    "playlists.songs.add.undo.execute": "confirmation_id",
    "playlists.songs.add.undo.preview": "addition_id",
}

Callers = tuple[AutomationService, TestClient]


@pytest.fixture(scope="module")
def callers(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Callers]:
    paths = AppPaths.from_base(tmp_path_factory.mktemp("empty"))
    with closing(AutomationService.open(paths)) as service:
        app = create_api_app(service, api_token="made-up-token")
        with TestClient(app, headers={"Authorization": "Bearer made-up-token"}) as client:
            yield service, client


def _refused(callers: Callers, operation: str, arguments: dict[str, Any], field: str) -> None:
    service, client = callers
    with pytest.raises(ValueError, match=field):
        service.invoke(operation, arguments)
    response = client.post(f"/v1/operations/{operation}", json={"arguments": arguments})
    assert response.status_code == 400, (operation, response.text)
    assert field in response.json()["detail"]


@pytest.mark.parametrize(("operation", "field"), NEW_OPERATIONS.items())
def test_each_new_operation_with_no_arguments(
    callers: Callers, operation: str, field: str | None
) -> None:
    if field:
        _refused(callers, operation, {}, field)
        return
    service, client = callers
    answer = service.invoke(operation, {})
    if operation == "library.split_album.find":
        assert service.get_operation_run(answer["run_id"], wait_seconds=10)["status"] == "completed"
    response = client.post(f"/v1/operations/{operation}", json={})
    assert response.status_code == 200, response.text
    if operation == "library.split_album.find":
        run = service.get_operation_run(response.json()["run_id"], wait_seconds=10)
        assert run["status"] == "completed"
    else:
        assert response.json() == answer


@pytest.mark.parametrize(
    ("operation", "other", "field"),
    [
        ("library.intake.answer.preview", {"song": "One", "tags": "new"}, "keep"),
        ("library.intake.answer.preview", {"song": "One", "keep": "new"}, "tags"),
        ("library.intake.folders.update", {"folder": "Incoming"}, "choices"),
        ("library.moved_folder.compare", {"old_folder": "Before"}, "new_folder"),
        ("library.moved_folder.takeover.execute", {"move_id": "a" * 32}, "confirmation_id"),
        ("library.moved_folder.undo.execute", {"move_id": "a" * 32}, "confirmation_id"),
        ("library.duplicates.exclusions.remember", {}, "paths"),
        ("library.duplicates.remove.preview", {}, "paths"),
        ("library.duplicates.remove.execute", {}, "paths"),
        ("library.duplicates.remove.execute", {"paths": ["One", "Two"]}, "confirmation_id"),
        ("library.duplicates.remove.batches.execute", {}, "batches"),
        *(
            (name, {}, field)
            for name, field in NEW_OPERATIONS.items()
            if field and field != "filter"
        ),
    ],
)
def test_required_values(
    callers: Callers, operation: str, other: dict[str, Any], field: str
) -> None:
    _refused(callers, operation, other, field)
    for value in (False, None, "", "   ", [], {}):
        _refused(callers, operation, {**other, field: value}, field)


@pytest.mark.parametrize(
    ("operation", "other", "field"),
    [
        ("library.full_auto.batches.execute", {"confirmation_id": "one"}, "batch"),
        ("plex.post_scan_sweep.execute", {}, "confirmation_id"),
    ],
)
def test_an_older_operation_names_the_missing_value_too(
    callers: Callers, operation: str, other: dict[str, Any], field: str
) -> None:
    service, _ = callers
    with pytest.raises(ValueError, match=field):
        service.invoke(operation, other)


@pytest.mark.parametrize(
    ("operation", "arguments", "field"),
    [
        ("library.intake.run", {"folder": " "}, "folder"),
        ("library.intake.arrivals.list", {"folder": ""}, "folder"),
        ("library.intake.undo.preview", {"run_id": "one", "song": ""}, "song"),
        ("library.moved_folder.status", {"move_id": " "}, "move_id"),
        (
            "library.duplicates.remove.preview",
            {"paths": ["One", "Two"], "kept_paths": [1]},
            "kept_paths",
        ),
        ("library.duplicates.remove.batches.preview", {"kept_paths": [" "]}, "kept_paths"),
    ],
)
def test_a_bad_filter_does_not_widen_the_request(
    callers: Callers, operation: str, arguments: dict[str, Any], field: str
) -> None:
    _refused(callers, operation, arguments, field)


@pytest.mark.parametrize(
    ("route", "field"),
    [
        ("library/intake/answer/execute", "confirmation_id"),
        ("library/intake/answer/preview", "song"),
        ("library/intake/pause", "folder"),
        ("library/intake/undo/preview", "run_id"),
        ("playlists/songs/add/execute", "confirmation_id"),
        ("library/moved-folder/undo/preview", "move_id"),
    ],
)
def test_dedicated_routes_name_the_missing_value(callers: Callers, route: str, field: str) -> None:
    _, client = callers
    for body in ({}, {field: 1}, {field: ""}):
        response = client.post(f"/v1/{route}", json=body)
        assert response.status_code == 400
        assert field in response.json()["detail"]
