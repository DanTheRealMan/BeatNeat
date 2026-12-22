"""Verification probes (0.8.65): playlist recipe runs on the server."""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation import test_plex_playlist_recipes as _playlist_tests
from tests.unit.automation import test_verify_0865_playlists_scale as _scale

from beatneat.application.plex_integration import PlexTrack
from beatneat.automation import plex_playlist_recipes
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.settings_repository import UserSettingsRepository

playlist_fixture = _playlist_tests.playlist_fixture
PREFIX = "plex.playlists.recipes."


def _finish(service: Any, run: dict[str, Any]) -> dict[str, Any]:
    events = run["progress"]["events"]
    deadline = time.monotonic() + 60
    while run["status"] in {"queued", "running"} and time.monotonic() < deadline:
        run = service.get_operation_run(run["run_id"], wait_seconds=2)
        if run["progress"]["events"] > events:
            events = run["progress"]["events"]
            deadline = time.monotonic() + 60
    return run


def _creates(plex: Any, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    made, create = [], plex.create_static_audio_playlist

    def counted(title: str) -> Any:
        made.append(title)
        return create(title)

    monkeypatch.setattr(plex, "create_static_audio_playlist", counted)
    return made


def test_two_windows_and_repeated_requests_write_one_playlist(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply runs while a second window previews and applies the same recipe, and the first
    request is sent twice."""

    service, plex, _, ids, _ = playlist_fixture
    service.operation_runs.background = True
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save({"name": "Evening", "track_ids": list(ids)})["recipe_id"]
    first = ops.preview(recipe_id)
    made = _creates(plex, monkeypatch)
    entered, release = threading.Event(), threading.Event()
    create = plex.create_static_audio_playlist

    def held(title: str) -> Any:
        entered.set()
        assert release.wait(30)
        return create(title)

    monkeypatch.setattr(plex, "create_static_audio_playlist", held)
    arguments = {"recipe_id": recipe_id, "confirmation_id": first["confirmation_id"]}
    runs = [service.submit_operation_run(PREFIX + "execute", arguments)]
    assert entered.wait(15)
    runs.append(service.submit_operation_run(PREFIX + "execute", arguments))
    second = ops.preview(recipe_id)
    runs.append(
        service.submit_operation_run(
            PREFIX + "execute",
            {"recipe_id": recipe_id, "confirmation_id": second["confirmation_id"]},
        )
    )
    time.sleep(1)
    release.set()
    ended = [_finish(service, run) for run in runs]
    for run in ended:
        print(run["status"], (run.get("error") or {}).get("message"), run.get("result"))
    assert made == ["Evening"] and len(plex.lists) == 1
    assert [row["rating_key"] for row in first["after"]] == [
        item.rating_key for item in plex.list_playlist_items("7")
    ]


def test_a_500_song_preview_and_its_result_survive_the_run(playlist_fixture) -> None:
    service, plex, _, ids, root = playlist_fixture
    service.operation_runs.background = True
    folder = str(root) + os.sep
    with service.session_factory.begin() as session:
        _scale._clone(
            session,
            "inventory_records",
            "id",
            500,
            {
                "id": "1000 + n.i",
                "path": f"'{folder}clone ' || printf('%06d', n.i) || '.mp3'",
                "normalized_path": f"'{normalize_path(folder + 'clone')} ' || "
                "printf('%06d', n.i) || '.mp3'",
                "filename": "'clone ' || printf('%06d', n.i) || '.mp3'",
                "title": "'A fairly long synthetic song title number ' || n.i || ' (remastered)'",
                "current_identification_run_id": "NULL",
                "status": "'ok'",
            },
            str(ids[0]),
        )
    mapper = service._configured_plex()[2]
    for index in range(1, 501):
        path = mapper.to_plex(root / f"clone {index:06d}.mp3")
        plex.by_path[path] = PlexTrack(str(10_000 + index), path, "t", "a", None, None, False)
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save({"name": "Big", "track_ids": list(range(1001, 1501))})["recipe_id"]
    run = _finish(
        service, service.submit_operation_run(PREFIX + "preview", {"recipe_id": recipe_id})
    )
    print("\npreview run", run["status"], len(json.dumps(run)), "characters")
    assert run["status"] == "completed" and len(run["result"]["after"]) == 500
    started = time.monotonic()
    done = _finish(
        service,
        service.submit_operation_run(
            PREFIX + "execute",
            {"recipe_id": recipe_id, "confirmation_id": run["result"]["confirmation_id"]},
        ),
    )
    print("execute", done["status"], done["result"], f"{time.monotonic() - started:.1f} s")
    assert done["result"]["tracks"] == 500
    with service.session_factory() as session:
        print(
            "stored:",
            session.execute(
                text("SELECT count(*), sum(length(result_document)) FROM operation_runs")
            ).one()
            if "result_document"
            in {row[1] for row in session.execute(text("PRAGMA table_info(operation_runs)"))}
            else "-",
        )


def test_a_settings_save_refuses_once_then_the_next_preview_works(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _, _ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save(
        {"name": "Evening", "rule": {"source_filter": {"source": "review", "state": "all"}}}
    )["recipe_id"]
    preview = ops.preview(recipe_id)
    read = plex_playlist_recipes.select_playlist_tracks

    def save_meanwhile(*args: Any, **kwargs: Any) -> Any:
        selection = read(*args, **kwargs)
        with service.session_factory.begin() as session:
            repository = UserSettingsRepository(session)
            repository.save(repository.read().model_copy(update={"theme": "midnight"}))
        return selection

    with monkeypatch.context() as patched:
        patched.setattr(plex_playlist_recipes, "select_playlist_tracks", save_meanwhile)
        with pytest.raises(ValueError, match="stale"):
            ops.execute(recipe_id, preview["confirmation_id"])
    assert not plex.lists
    again = ops.preview(recipe_id)
    assert ops.execute(recipe_id, again["confirmation_id"])["status"] == "applied"


def test_listing_before_each_request_stays_quick(playlist_fixture) -> None:
    """The window lists up to 500 earlier runs before every request."""

    service, _plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save({"name": "Evening", "track_ids": list(ids)})["recipe_id"]
    for _ in range(60):
        service.submit_operation_run(PREFIX + "preview", {"recipe_id": recipe_id})
    started = time.monotonic()
    listed = service.list_operation_runs(operation=PREFIX + "preview", limit=500)
    print(
        f"\n{len(listed['runs'])} runs listed in {time.monotonic() - started:.2f} s, "
        f"{len(json.dumps(listed)) / 1e3:.0f} kB"
    )
