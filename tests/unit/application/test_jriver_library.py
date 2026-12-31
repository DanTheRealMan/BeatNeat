"""JRiver's Test, read-only Check and history copy, folder by folder (0.8.63)."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.fake_mcws import FakeMCWS

from beatneat.application import jriver_library
from beatneat.application.jriver_follow_up import JRiverFollowUp
from beatneat.application.jriver_library import JRiverLibrary, inventory_folders, newest_backup
from beatneat.application.media_server_settings import NetworkPathMapping, map_network_path
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import normalize_path
from beatneat.providers.media_server_http import MediaServerRequestError

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
SERVER_ROOT = r"M:\Music"


class Password:
    def resolve(self, _reference: str) -> str:
        return '["mp3cleaner", "test-password"]'


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


def _library(tmp_path: Path, fake: FakeMCWS, **settings: Any) -> tuple[JRiverLibrary, Any, Path]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    local = tmp_path / "Music"
    values = {
        "media_server_jriver": {
            "enabled": True,
            "url": fake.url,
            "mappings": [{"local_root": str(local), "server_root": SERVER_ROOT}],
        },
        **settings,
    }
    follow_up = JRiverFollowUp(
        factory,
        lambda: UserSettings.model_validate(values),
        credentials=Password(),
        pace=lambda _per_second: None,
    )
    library = JRiverLibrary(follow_up, factory, backup_folder=tmp_path / "Library Backups")
    return library, engine, local


def _inventory(engine: Any, paths: list[Path]) -> None:
    with engine.begin() as connection:
        for path in paths:
            connection.execute(
                text(
                    "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
                    "modified_time_ns, status, discovered_at, artwork_count) VALUES (:path, "
                    ":key, :file, 10, 1, 'ok', :at, 0)"
                ),
                {
                    "path": str(path),
                    "key": normalize_path(path),
                    "file": path.name,
                    "at": datetime.now(UTC),
                },
            )


def test_the_check_compares_jriver_with_the_library_read_only(
    tmp_path: Path, fake: FakeMCWS
) -> None:
    library, engine, local = _library(tmp_path, fake)
    try:
        album = local / "Artist" / "Album"
        _inventory(engine, [album / "01.mp3", album / "02.mp3", album / "03.mp3"])
        fake.add(SERVER_ROOT + r"\Artist\Album\01.mp3")
        fake.add(SERVER_ROOT + r"\Artist\Album\02.mp3")
        fake.add(SERVER_ROOT + r"\Artist\Album\gone.mp3")
        (tmp_path / "Library Backups").mkdir()
        (tmp_path / "Library Backups" / "Library Backup.zip").write_bytes(b"x")
        fake.everyone_can_read = True
        result = library.check()
        assert result["counts"] == {
            "folders": 1,
            "folders_read": 1,
            "entries": 3,
            "matched": 2,
            "broken_links": 1,
            "not_in_library": 0,
            "missing_in_jriver": 1,
            "read_file_by_file": 0,
        }
        assert result["samples"]["missing_in_jriver"] == [str(album / "03.mp3")]
        assert result["tag_writing"]["fields_saved_in_tags"] == [
            "Album",
            "Album Artist",
            "Artist",
            "Comment",  # 0.8.64 (bus 0120): the fake lists Comment, saved in tags
            "Date",
            "Genre",
            "Name",
            "Track #",
        ]
        assert result["tag_writing"]["update_tags_when_info_changes"] == "not_readable"
        assert result["everyone_can_read"] is True
        assert result["backup"]["on_this_computer"] and result["backup"]["newest"]
        assert result["status"] == "warning"
        assert any("Everyone" in warning for warning in result["warnings"])
        assert any("Genre" in warning for warning in result["warnings"])
        # Read-only: nothing was changed or imported.
        assert not [path for path, _ in fake.requests if path.endswith(("SetInfo", "Import"))]
        assert "Setting" not in result["message"]
    finally:
        engine.dispose()


def test_the_check_probes_everyone_before_it_logs_in(tmp_path: Path, fake: FakeMCWS) -> None:
    # JRiver gives this computer one token, and the probe's log-in without credentials turns it
    # anonymous: done first, the Check's own log-in makes it a write user's again, so a write
    # session elsewhere on this computer keeps sending.
    library, engine, _local = _library(tmp_path, fake)
    try:
        fake.everyone_can_read = True
        key = fake.add(SERVER_ROOT + r"\A\01.mp3")
        writer = library._follow_up.client()
        writer.login()
        result = library.check()
        assert result["everyone_can_read"] is True
        assert fake.authentications == ["user", "anonymous", "user"]
        writer.set_fields(key, {"Rating": "3"}, library._follow_up.support(writer))
        assert fake.entries[key].rating == 3 and fake.violations == []
    finally:
        engine.dispose()


def test_the_checks_probe_waits_while_this_process_sends_changes(
    tmp_path: Path, fake: FakeMCWS
) -> None:
    library, engine, _local = _library(tmp_path, fake)
    try:
        fake.everyone_can_read = True
        results: dict[str, Any] = {}
        worker = threading.Thread(target=lambda: results.setdefault("check", library.check()))
        with library._follow_up.locked():  # a send, Undo or playlist repair under way
            worker.start()
            time.sleep(0.5)
            assert fake.authentications == []
        worker.join(30)
        assert results["check"]["everyone_can_read"] is True
        assert fake.authentications == ["anonymous", "user"]
    finally:
        engine.dispose()


def test_the_test_suggests_a_mapping_and_never_saves_it(tmp_path: Path, fake: FakeMCWS) -> None:
    library, engine, local = _library(tmp_path, fake)
    try:
        _inventory(engine, [local / "Artist" / f"{n:02d} - Song {n}.mp3" for n in range(1, 4)])
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO scan_roots (path, normalized_path, recursive, available) "
                    "VALUES (:path, :key, 1, 1)"
                ),
                {"path": str(local), "key": normalize_path(local)},
            )
        for n in range(1, 4):
            fake.add(rf"\\NAS\Share\Music\Artist\{n:02d} - Song {n}.mp3")
        result = library.test_connection()
        assert result["status"] == "ok" and result["version"]["state"] == "tested"
        assert result["suggested_mapping"] == {
            "local_root": str(local),
            "server_root": r"\\NAS\Share\Music",
            "samples": 3,
            "saved": False,
        }
        assert result["notes"] == []
    finally:
        engine.dispose()


def test_the_test_says_a_password_travels_unencrypted_to_another_device(
    tmp_path: Path, fake: FakeMCWS, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, engine, _local = _library(tmp_path, fake)
    try:
        follow_up = library._follow_up
        view = follow_up.view()
        client = follow_up.client(view)
        connection = view.connection.model_copy(update={"url": "http://music.example.test"})
        monkeypatch.setattr(follow_up, "view", lambda: replace(view, connection=connection))
        monkeypatch.setattr(follow_up, "client", lambda _view: client)
        result = library.test_connection()
        assert result["notes"] == ["The password travels unencrypted on your home network."]
    finally:
        engine.dispose()


def test_the_test_reports_a_closed_jriver(tmp_path: Path, fake: FakeMCWS) -> None:
    library, engine, _local = _library(tmp_path, fake)
    try:
        fake.close()
        assert library.test_connection()["status"] == "not_answering"
        assert library.check()["status"] == "not_answering"
    finally:
        engine.dispose()


def test_check_reports_read_only_and_missing_tag_flags(
    tmp_path: Path, fake: FakeMCWS, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, engine, _local = _library(tmp_path, fake)
    try:
        fake.everyone_can_read = True
        fake.fields.clear()
        anonymous = fake._authenticate
        monkeypatch.setattr(fake, "_authenticate", lambda _authorization: anonymous(None))
        result = library.check()
        assert result["connection_read_only"] is True
        assert result["tag_writing"]["field_flags_reported"] is False
        assert any("saves in file tags" in note for note in result["notes"])
        assert any("read-only" in warning for warning in result["warnings"])
    finally:
        engine.dispose()


def test_discovery_ignores_a_shared_filename_suffix(tmp_path: Path, fake: FakeMCWS) -> None:
    library, engine, local = _library(tmp_path, fake)
    try:
        names = ["01.mp3", "02.mp3", "03.mp3"]
        _inventory(engine, [local / "Artist" / name for name in names])
        # A Media Network search can return a superset of the quoted term.
        for name in names:
            fake.add(SERVER_ROOT + rf"\Artist\Extra {name}")
            fake.add(SERVER_ROOT + rf"\Artist\{name}")
        suggestion = library.test_connection()["suggested_mapping"]
        assert suggestion["samples"] == len(names)
        mapping = NetworkPathMapping(
            local_root=suggestion["local_root"], server_root=suggestion["server_root"]
        )
        assert map_network_path(str(local / "Artist" / names[0]), (mapping,)) == (
            SERVER_ROOT + rf"\Artist\{names[0]}"
        )
    finally:
        engine.dispose()


def test_the_history_copy_keeps_only_entries_with_history(tmp_path: Path, fake: FakeMCWS) -> None:
    library, engine, local = _library(tmp_path, fake)
    try:
        album = local / "A"
        _inventory(engine, [album / "01.mp3", album / "02.mp3"])
        fake.add(SERVER_ROOT + r"\A\01.mp3", rating=4, plays=9, last_played=1_700_000_000)
        fake.add(SERVER_ROOT + r"\A\02.mp3")
        saved: list[dict[str, Any]] = []
        result = library.copy_history(save_checkpoint=saved.append)
        assert result["status"] == "completed" and result["entry_count"] == 1
        row = library._follow_up.history.lookup(
            library._follow_up.view().scope,
            str(album / "01.mp3"),
        )
        assert row is not None and (row.rating, row.plays) == (8.0, 9)
        assert saved[-1]["next"] == 1
    finally:
        engine.dispose()


def test_a_paused_history_copy_refuses_changed_folder_scope(tmp_path: Path, fake: FakeMCWS) -> None:
    library, engine, local = _library(tmp_path, fake)
    try:
        _inventory(engine, [local / "B" / "01.mp3", local / "C" / "01.mp3"])
        fake.add(SERVER_ROOT + r"\B\01.mp3", plays=3)
        saved: list[dict[str, Any]] = []
        first = library.copy_history(
            is_cancelled=lambda: any(item["next"] == 1 for item in saved),
            save_checkpoint=saved.append,
        )
        assert first["status"] == "stopped"
        _inventory(engine, [local / "A" / "01.mp3"])
        resumed = library.copy_history(checkpoint=saved[-1])
        assert resumed["status"] == "scope_changed"
        assert library._follow_up.history.latest(library._follow_up.view().scope) is None
    finally:
        engine.dispose()


def test_finishing_a_copy_preserves_other_running_or_paused_copies(
    tmp_path: Path, fake: FakeMCWS
) -> None:
    library, engine, _local = _library(tmp_path, fake)
    try:
        store = library._follow_up.history
        scope = library._follow_up.view().scope
        running = store.begin("jriver", scope)
        paused = store.begin("jriver", scope)
        store.finish(paused, "stopped")
        store.finish(store.begin("jriver", scope), "completed")
        store.finish(running, "completed")
        store.finish(paused, "completed")
        assert store.latest(scope) is not None
    finally:
        engine.dispose()


def test_large_folder_pause_checks_each_file_and_copy_resumes_at_the_next_file(
    tmp_path: Path, fake: FakeMCWS, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, engine, local = _library(tmp_path, fake)
    try:
        _inventory(engine, [local / "A" / f"{n}.mp3" for n in range(4)])
        for n in range(4):
            fake.add(SERVER_ROOT + rf"\A\{n}.mp3", plays=n + 1)
        client = library._follow_up.client()
        lookup = client.entry_by_path
        files_read: list[str] = []

        def too_large(*_args: str) -> Any:
            raise MediaServerRequestError("Folder response is too large.", reason="too_large")

        def read_one(path: str, separator: str) -> Any:
            files_read.append(path)
            return lookup(path, separator)

        monkeypatch.setattr(client, "folder_entries", too_large)
        monkeypatch.setattr(client, "entry_by_path", read_one)
        monkeypatch.setattr(library._follow_up, "client", lambda _view: client)
        saved: list[dict[str, Any]] = []
        progress: list[tuple[int, int]] = []
        stopped = library.copy_history(
            is_cancelled=lambda: len(files_read) >= 2,
            save_checkpoint=saved.append,
            progress=lambda done, total, _label: progress.append((done, total)),
        )
        assert stopped["status"] == "stopped" and len(files_read) == 2
        assert progress[-1] == (2, 4)
        resumed = library.copy_history(checkpoint=saved[-1])
        assert resumed["status"] == "completed" and resumed["entry_count"] == 4
        assert resumed["coverage"] == "known_files_only"
        assert len(set(files_read)) == len(files_read) == 4
        checked = library.check()
        assert checked["coverage"] == "known_files_only"
        assert any("remote-only" in warning for warning in checked["warnings"])
    finally:
        engine.dispose()


def test_a_folder_past_the_answer_limit_is_read_file_by_file(
    tmp_path: Path, fake: FakeMCWS, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, engine, local = _library(tmp_path, fake)
    try:
        long = "x" * 150
        files = [local / "Big" / f"{n:05d} {long}.mp3" for n in range(4_200)]
        monkeypatch.setattr(
            jriver_library,
            "inventory_folders",
            lambda _factory, _mappings: {str(local / "Big"): {str(path) for path in files[:40]}},
        )
        fake.add_many(SERVER_ROOT + rf"\Big\{path.name}" for path in files)
        result = library.check()
        assert result["counts"]["read_file_by_file"] == 1
        assert result["counts"]["matched"] == 40
    finally:
        engine.dispose()


# GitHub's hosted runner (2 physical cores, branch coverage) took 126 s, near the 180 s limit.
@pytest.mark.timeout(600)
def test_a_190000_entry_library_is_read_folder_by_folder_and_can_stop(
    tmp_path: Path, fake: FakeMCWS, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, engine, local = _library(tmp_path, fake)
    try:
        folders: dict[str, set[str]] = {}
        names: list[str] = []
        for folder in range(950):
            local_folder = local / f"Artist {folder:03d}" / "Album"
            files = {str(local_folder / f"{track:03d} - Track.flac") for track in range(200)}
            folders[str(local_folder)] = files
            names.extend(
                SERVER_ROOT + rf"\Artist {folder:03d}\Album\{track:03d} - Track.flac"
                for track in range(200)
            )
        monkeypatch.setattr(jriver_library, "inventory_folders", lambda _f, _m: folders)
        fake.add_many(names)
        assert len(fake.entries) == 190_000
        progress: list[tuple[int, int]] = []
        started = time.monotonic()
        result = library.check(progress=lambda done, total, _text: progress.append((done, total)))
        elapsed = time.monotonic() - started
        assert result["counts"]["entries"] == 190_000
        assert result["counts"]["matched"] == 190_000
        assert result["counts"]["read_file_by_file"] == 0
        assert progress[-1] == (190_000, 190_000)
        searches = [path for path, _ in fake.requests if path.endswith("Files/Search")]
        assert len(searches) == 950  # no paging: one bounded answer per folder
        # Up to 125 s on GitHub's shared runners with coverage.
        assert elapsed < (300 if os.environ.get("GITHUB_ACTIONS") == "true" else 120)

        stops = {"count": 0}

        def stop_after_ten() -> bool:
            stops["count"] += 1
            return stops["count"] > 10

        stopped = library.check(is_cancelled=stop_after_ten)
        assert stopped["status"] == "stopped" and stopped["counts"]["folders_read"] == 10
    finally:
        engine.dispose()


def test_inventory_folders_group_the_mapped_files(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        local = tmp_path / "Music"
        _inventory(engine, [local / "A" / "1.mp3", local / "A" / "2.mp3", tmp_path / "x.mp3"])
        mappings = (NetworkPathMapping(local_root=str(local), server_root=SERVER_ROOT),)
        found = inventory_folders(create_session_factory(engine), mappings)
        assert found == {str(local / "A"): {str(local / "A" / "1.mp3"), str(local / "A" / "2.mp3")}}
    finally:
        engine.dispose()


def test_the_newest_backup_is_read_only_and_bounded(tmp_path: Path) -> None:
    assert newest_backup(34, tmp_path / "missing") == {"folder_found": False, "newest": None}
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "one.zip").write_bytes(b"1")
    found = newest_backup(34, tmp_path / "b")
    assert found["folder_found"] and found["newest"] is not None
