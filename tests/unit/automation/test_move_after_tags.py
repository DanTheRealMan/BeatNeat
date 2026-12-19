"""With Navidrome on, new tags go first, Navidrome reads them, and only then the files move.

The stand-in server keeps plays the way Navidrome does: by a song's place, or by its tags when the
file turned up somewhere else. A song whose tags and place both changed since its last scan starts
again at zero plays."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from sqlalchemy import update
from tests.unit.automation.test_v0717_single_rewrite import _run_full_auto, _service
from tests.unit.automation.test_v0861_repair_on_apply import (
    _apply,
    _candidate,
    _second_track,
    _seeded,
)

from beatneat.application.filename_rename import FilenameRenameError
from beatneat.application.navidrome_scans import NavidromeScanWorker
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.automation import navidrome_operations
from beatneat.automation.service import AutomationService
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.providers.media_server_http import MediaServerRequestError
from beatneat.providers.media_server_navidrome import NavidromeScanResult


class _Navidrome:
    def __init__(self, music: Path) -> None:
        self.music = music
        self.away = False
        self.scans = 0
        self.kind = "quick"
        self.now = 1000.0
        self.songs: dict[Path, tuple[tuple[Any, ...], int]] = {}

    def _tags(self) -> dict[Path, tuple[Any, ...]]:
        found = {}
        for path in sorted(self.music.rglob("*.mp3")):
            tags = inspect_media(path).metadata
            found[path] = (
                tags.album_artist or tags.artist,
                tags.album,
                tags.disc_number,
                tags.track_number,
                tags.title,
            )
        return found

    def play(self, times: int) -> None:
        self.songs = {path: (tags, times) for path, tags in self._tags().items()}

    def plays(self, path: Path | str) -> int:
        return self.songs[Path(path)][1]

    def read_status(self, **_kwargs: Any) -> NavidromeScanResult:
        if self.away:
            raise MediaServerRequestError("away", reason="unreachable")
        return NavidromeScanResult(
            "idle", False, self.kind, f"2026-12-13T02:{self.scans:02d}:00.234567891Z"
        )

    def request_scan(self, *, restored: tuple[Any, ...] = (), **_kwargs: Any) -> None:
        if self.away:
            raise MediaServerRequestError("away", reason="unreachable")
        self.scans += 1
        self.kind = "full-selective" if restored else "quick"
        found = self._tags()
        gone = {tags: plays for path, (tags, plays) in self.songs.items() if path not in found}
        self.songs = {
            path: (tags, self.songs[path][1] if path in self.songs else gone.get(tags, 0))
            for path, tags in found.items()
        }

    def pause(self, seconds: float) -> None:
        self.now += seconds


def _with_navidrome(service: AutomationService, music: Path) -> _Navidrome:
    service.update_settings(
        {
            "path_update_mode": "standardized",
            "media_server_navidrome": {
                "enabled": True,
                "username": "listener",
                "url": "https://one.example.test",
                "mappings": [{"local_root": str(music), "library_id": 3}],
            },
        }
    )
    server = _Navidrome(music)
    server.play(5)
    navidrome = service.media_server_operations.navidrome
    assert navidrome is not None
    owner = object()
    navidrome.worker = NavidromeScanWorker(
        service.session_factory,
        lambda: service._settings().media_server_navidrome,
        lambda _connection: server,  # type: ignore[arg-type,return-value]
        owner=lambda: owner,  # type: ignore[arg-type,return-value]
        clock=lambda: int(server.now),
        monotonic=lambda: server.now,
        pause=server.pause,
    )
    return server


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[Any, AutomationService, _Navidrome]]:
    seeded, service = _seeded(tmp_path, "navidrome-moves")
    with closing(service):
        with service.session_factory() as session:
            (root,) = RootRepository(session).list_roots()
        yield seeded, service, _with_navidrome(service, Path(root.path))


def test_apply_lets_navidrome_read_the_tags_before_the_file_moves(library: Any) -> None:
    seeded, service, server = library
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    ((source, place),) = preview["moves_after_navidrome"].items()
    assert source == str(seeded.source_path) and place != source
    assert preview["path_change_kind"] == "none"
    assert preview["navidrome_warning"] is None
    assert preview["navidrome_note"] == ("The file moves after Navidrome has read its new tags.")

    result = _apply(service, seeded.source_path, seeded.candidate_id)
    assert result["navidrome_moves"]["status"] == "moved"
    assert result["navidrome_moves"]["message"] == (
        "1 file moved after Navidrome read the new tags."
    )
    assert result["current_path"] == place and Path(place).is_file()
    assert not seeded.source_path.exists()
    assert server.scans == 1
    server.request_scan()
    assert server.plays(place) == 5


def test_a_file_stays_when_navidrome_is_away_and_rename_files_moves_it_later(library: Any) -> None:
    seeded, service, server = library
    server.away = True
    result = _apply(service, seeded.source_path, seeded.candidate_id)
    moves = result["navidrome_moves"]
    assert (moves["status"], moves["left_count"], moves["moves"]) == ("left", 1, [])
    assert moves["message"].startswith(
        "New tags written to 1 song. Its file wasn't moved. "
    ) and moves["message"].endswith("Use Review > More > Rename only… to try again.")
    assert "current_path" not in result and seeded.source_path.is_file()

    rename = service.preview_filename_rename([seeded.source_path])
    with pytest.raises(FilenameRenameError, match="Nothing was renamed"):
        service.execute_filename_rename(
            [seeded.source_path], confirmation_id=rename["confirmation_id"]
        )
    assert seeded.source_path.is_file()
    server.away = False
    renamed = service.execute_filename_rename(
        [seeded.source_path], confirmation_id=rename["confirmation_id"]
    )
    place = renamed["changes"][0]["target"]
    server.request_scan()
    assert server.plays(place) == 5


def test_move_anyway_moves_the_file_and_says_what_that_costs(library: Any) -> None:
    seeded, service, server = library
    server.away = True
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    result = service.execute_review_apply(
        seeded.source_path,
        seeded.candidate_id,
        confirmation_id=preview["confirmation_id"],
        navidrome_unread="move",
    )
    moves = result["navidrome_moves"]
    assert moves["status"] == "moved" and moves["message"].endswith("Its plays can be lost.")
    assert Path(result["current_path"]).is_file()


def test_undo_puts_the_file_back_before_its_old_tags(library: Any) -> None:
    seeded, service, server = library
    before = seeded.source_path.read_bytes()
    result = _apply(service, seeded.source_path, seeded.candidate_id)
    place = Path(result["current_path"])
    undone = service.undo_review_apply(result["operation_id"])
    assert undone.get("navidrome_note") is None
    assert seeded.source_path.read_bytes() == before and not place.exists()
    server.request_scan()
    assert server.plays(seeded.source_path) == 5


@pytest.mark.parametrize("move_already_read", [False, True])
def test_undo_asks_before_moving_even_if_the_move_was_read(
    library: Any, move_already_read: bool
) -> None:
    seeded, service, server = library
    before = seeded.source_path.read_bytes()
    result = _apply(service, seeded.source_path, seeded.candidate_id)
    place = Path(result["current_path"])
    written = place.read_bytes()
    if move_already_read:
        assert service.media_server_operations.navidrome.scan_now()["status"] == "proven"
    server.away = True
    arguments = {"operation_id": result["operation_id"]}
    with pytest.raises(ValueError, match="Navidrome"):
        service.invoke("review.undo", arguments)
    assert not seeded.source_path.exists() and place.read_bytes() == written
    for unsafe in (1, "true", "false"):
        with pytest.raises(ValueError):
            service.invoke("review.undo", {**arguments, "navidrome_write_now": unsafe})
        assert not seeded.source_path.exists() and place.read_bytes() == written
    undone = service.invoke("review.undo", {**arguments, "navidrome_write_now": True})
    assert "plays" in undone["navidrome_note"]
    assert seeded.source_path.read_bytes() == before


def test_a_batch_moves_together_after_one_scan_and_undoes_together(library: Any) -> None:
    seeded, service, server = library
    second, second_candidate = _second_track(service, seeded, "Second.mp3", "Second Title")
    server.play(7)
    before = {path: path.read_bytes() for path in (seeded.source_path, second)}
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": second_candidate},
    ]
    preview = service.preview_bulk_review_apply(selections)
    assert set(preview["moves_after_navidrome"]) == {str(path) for path in before}
    steps: list[str] = []
    result = service.execute_bulk_review_apply(
        selections,
        confirmation_id=preview["confirmation_id"],
        progress=lambda _done, _total, words: steps.append(words),
    )
    moves = result["navidrome_moves"]
    assert (moves["status"], moves["moved_count"]) == ("moved", 2)
    assert "Waiting for Navidrome to read the new tags" in steps
    assert server.scans == 1
    server.request_scan()
    assert {server.plays(change["target"]) for change in moves["moves"]} == {7}

    service.undo_bulk_review_apply(result["operation_id"])
    assert {path: path.read_bytes() for path in before} == before
    server.request_scan()
    assert {server.plays(path) for path in before} == {7}


def test_files_outside_the_mapped_folder_move_at_once(library: Any, tmp_path: Path) -> None:
    seeded, service, server = library
    service.update_settings(
        {
            "media_server_navidrome": {
                "enabled": True,
                "username": "listener",
                "url": "https://one.example.test",
                "mappings": [{"local_root": str(tmp_path / "Elsewhere"), "library_id": 3}],
            }
        }
    )
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    assert preview["moves_after_navidrome"] == {} and preview["navidrome_note"] is None
    assert preview["path_change_kind"] != "none"
    result = _apply(service, seeded.source_path, seeded.candidate_id)
    assert "navidrome_moves" not in result
    assert Path(result["target_path"]).is_file() and not seeded.source_path.exists()
    assert server.scans == 0


def test_the_confirmation_names_the_new_place(library: Any) -> None:
    seeded, service, _server = library
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    with pytest.raises(ValueError):
        service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=preview["manifest"]["manifest_id"],
        )
    assert seeded.source_path.is_file()


def _music(service: AutomationService) -> Path:
    with service.session_factory() as session:
        (root,) = RootRepository(session).list_roots()
    return Path(root.path)


def test_full_auto_moves_its_files_once_after_the_last_tag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-navidrome-full-auto")
    original = seeded.source_path.read_bytes()
    lyrics = seeded.source_path.with_suffix(".lrc")
    lyrics.write_bytes(b"[00:00.00]Synthetic lyrics")
    with closing(_service(seeded, monkeypatch)) as service:
        server = _with_navidrome(service, _music(service))
        events: list[dict[str, Any]] = []
        result = _run_full_auto(service, seeded, events, monkeypatch)
        (item,) = result["items"]
        assert item["outcome"] == "applied" and not item.get("requires_attention")
        place = Path(item["target_path"])
        assert place != seeded.source_path and place.is_file()
        assert place.with_suffix(".lrc").is_file() and not lyrics.exists()
        assert server.scans == 1
        server.request_scan()
        assert server.plays(place) == 5
        (moved,) = [event for event in events if event["event"] == "filename_applied"]
        assert moved["target_path"] == str(place)

        undo = service.preview_full_auto_item_undo(
            metadata_operation_id=item["metadata_operation_id"],
            filename_operation_id=item["filename_operation_id"],
            artwork_operation_ids=item["artwork_operation_ids"],
        )
        service.execute_full_auto_item_undo(
            metadata_operation_id=item["metadata_operation_id"],
            filename_operation_id=item["filename_operation_id"],
            artwork_operation_ids=item["artwork_operation_ids"],
            confirmation_id=str(undo["confirmation_id"]),
        )
        assert seeded.source_path.read_bytes() == original and lyrics.is_file()
        server.request_scan()
        assert server.plays(seeded.source_path) == 5


@pytest.mark.parametrize("suffix", [".cue", ".lrc"])
def test_full_auto_rechecks_companions_after_navidrome_reads_the_tags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-navidrome-late")
    first = seeded.source_path
    sidecar = first.with_suffix(suffix)
    raw = f'FILE "{first.name}" MP3'.encode() if suffix == ".cue" else b"Synthetic lyrics"
    with closing(AutomationService.open(seeded.app_paths)) as service:
        second, candidate = _second_track(service, seeded, "Second.mp3", "Second Title")
        server = _with_navidrome(service, _music(service))
        scan = server.request_scan

        def add_during_scan(**options: Any) -> None:
            scan(**options)
            sidecar.write_bytes(raw)

        monkeypatch.setattr(server, "request_scan", add_during_scan)
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "naming_template": "{artist}/{title}.mp3",
            }
        )
        reviews = {}
        for source, choice in [(first, seeded.candidate_id), (second, candidate)]:
            service.approve(source, choice, lock_album=True, lock_artist=True)
            row = service._review_queue_item(source)
            assert row is not None
            reviews[source] = replace(row, current_artwork_count=1)
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 2})
        monkeypatch.setattr(service, "discover_artwork", lambda *_a, **_k: {})
        monkeypatch.setattr(
            service, "_full_auto_review_selection", lambda path: (reviews[path], True)
        )
        preview = service.preview_full_auto([first, second])
        result = service.execute_full_auto(
            [first, second], confirmation_id=preview["confirmation_id"]
        )
        assert result["failed_count"] == 0
        assert first.exists() and sidecar.read_bytes() == raw and not second.exists()
        held = next(row for row in result["items"] if row["path"] == str(first))
        assert held["requires_attention"] and held["metadata_operation_id"]
        assert held["target_path"] == str(first)
        if suffix == ".cue":
            assert sidecar.name in held["cue_sheet_hold"]
        else:
            pending = held["companion_review"]
            assert pending["companions"][0]["source"]["path"] == str(sidecar)
            assert Path(pending["target_path"]) != first


def test_full_auto_leaves_the_files_when_navidrome_is_away(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-navidrome-away")
    with closing(_service(seeded, monkeypatch)) as service:
        server = _with_navidrome(service, _music(service))
        server.away = True
        result = _run_full_auto(service, seeded, [], monkeypatch)
        (item,) = result["items"]
        assert item["outcome"] == "applied" and not item.get("requires_attention")
        assert item["target_path"] == str(seeded.source_path) and seeded.source_path.is_file()
        assert inspect_media(seeded.source_path).metadata.title == "Synthetic Verified Title"
        assert "Use Review > More > Rename only… to try again." in item["path_change_hold"]


def test_full_auto_moves_an_album_with_its_pictures_as_one_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-navidrome-album")
    first = seeded.source_path
    picture = first.with_name("Folder.jpg")
    picture.write_bytes(b"Synthetic folder cover")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        second, second_candidate = _second_track(service, seeded, "Second.mp3", "Second Title")
        service.approve(first, seeded.candidate_id, lock_album=True, lock_artist=True)
        service.approve(second, second_candidate, lock_album=True, lock_artist=True)
        before = {path: path.read_bytes() for path in (first, second)}
        server = _with_navidrome(service, _music(service))
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "full_auto_album_move_undo": True,
                "naming_template": "{artist}/{title}.mp3",
            }
        )
        reviews = {}
        for path in before:
            review = service._review_queue_item(path)
            assert review is not None
            reviews[path] = replace(review, current_artwork_count=1)
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 2})
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        monkeypatch.setattr(service, "discover_artwork", lambda *_a, **_k: {})
        monkeypatch.setattr(
            service, "_full_auto_review_selection", lambda path: (reviews[path], True)
        )
        preview = service.preview_full_auto(list(before))
        assert not preview["preview"].get("album_undo_groups")
        result = service.execute_full_auto(
            list(before), confirmation_id=str(preview["confirmation_id"])
        )
        places = [Path(item["target_path"]) for item in result["items"]]
        assert result["applied_count"] == 2, result["items"]
        assert all(place.is_file() for place in places), result["items"]
        assert not first.exists() and not second.exists() and not picture.exists()
        assert (places[0].parent / "Folder.jpg").is_file()
        assert server.scans == 1
        server.request_scan()
        assert {server.plays(place) for place in places} == {5}

        # One rename moved both, so one song's Undo says what to undo first.
        (rename,) = {item["moved_by_operation_id"] for item in result["items"]}
        operation = result["items"][0]["metadata_operation_id"]
        with pytest.raises(ValueError, match="1 other file moved together with this one"):
            service.undo_review_apply(operation)
        service.undo_filename_rename(rename)
        for item in result["items"]:
            service.undo_review_apply(item["metadata_operation_id"])
        assert {path: path.read_bytes() for path in before} == before and picture.is_file()
        server.request_scan()
        assert {server.plays(path) for path in before} == {5}


def test_a_renamed_file_is_read_before_its_next_tags(library: Any) -> None:
    seeded, service, server = library
    server.away = True
    _apply(service, seeded.source_path, seeded.candidate_id)
    server.away = False
    rename = service.preview_filename_rename([seeded.source_path])
    renamed = service.execute_filename_rename(
        [seeded.source_path], confirmation_id=rename["confirmation_id"]
    )
    place = Path(renamed["changes"][0]["target"])
    # The rename let the tags be read. Nothing has read the new place yet.
    assert server.scans == 1
    candidate = _candidate(service, place, "Another Title")
    result = _apply(service, place, candidate)
    server.request_scan()
    assert server.plays(result.get("current_path") or place) == 5


def test_artist_names_stay_in_place_until_navidrome_has_read_them(library: Any) -> None:
    from beatneat.automation.artist_name_operations import FilePlan, _navidrome_note

    seeded, _service, _server = library
    root = seeded.source_path.parent
    plan = FilePlan(
        record_id=1,
        path=seeded.source_path,
        size_bytes=1,
        modified_time_ns=1,
        library_root=root,
        values=ManagedID3Values("Title", "Artist", None, None, None, None, None, None, None, None),
        current_artist=None,
        current_album_artist=None,
        plans={},
        target_relative=PureWindowsPath(seeded.source_path.name),
    )
    assert _navidrome_note([plan]) is None and not plan.renamed
    held = replace(plan, place_after_navidrome=root / "Artist" / "Title.mp3")
    assert held.document()["place_after_navidrome"] == str(root / "Artist" / "Title.mp3")
    assert (_navidrome_note([held, plan]) or "").startswith("1 file keeps its place for now")


def _remove(service: AutomationService, path: Path) -> None:
    path.unlink()
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.normalized_path == normalize_path(path))
            .values(status="unavailable")
        )


def test_a_song_with_a_removed_twin_stays_unless_the_person_says_otherwise(library: Any) -> None:
    seeded, service, _server = library
    # The twin's tags equal the ones Apply is going to write.
    twin, twin_candidate = _second_track(service, seeded, "Twin.mp3", "Synthetic Verified Title")
    service.approve(twin, twin_candidate)
    written = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    values = written["manifest"]["managed_values"]
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.normalized_path == normalize_path(twin))
            .values(
                {
                    name: values[name]
                    for name in (
                        "title",
                        "artist",
                        "album_artist",
                        "album",
                        "disc_number",
                        "track_number",
                    )
                }
            )
        )
    assert "same tags as a file" not in written["navidrome_note"]
    _remove(service, twin)

    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    assert "1 song has the same tags as a file that was removed." in preview["navidrome_note"]
    result = _apply(service, seeded.source_path, seeded.candidate_id)
    moves = result["navidrome_moves"]
    assert (moves["status"], moves["removed_copy_count"]) == ("left", 1)
    assert "Missing files in Navidrome" in moves["message"] and seeded.source_path.is_file()

    rename = service.preview_filename_rename([seeded.source_path])
    with pytest.raises(FilenameRenameError, match="same tags as a file that was removed"):
        service.execute_filename_rename(
            [seeded.source_path], confirmation_id=rename["confirmation_id"]
        )
    renamed = service.execute_filename_rename(
        [seeded.source_path], confirmation_id=rename["confirmation_id"], navidrome_unread="move"
    )
    assert Path(renamed["changes"][0]["target"]).is_file()


def test_without_navidrome_apply_moves_the_file_in_one_step_and_asks_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "no-navidrome", path_update_mode="standardized")

    def never(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Navidrome is off.")

    for name in ("read_scan_snapshot", "waiting_changes", "removed_copies"):
        monkeypatch.setattr(navidrome_operations, name, never)
    with closing(service):
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        assert preview["moves_after_navidrome"] == {}
        assert preview["confirmation_id"] == preview["manifest"]["manifest_id"]
        result = _apply(service, seeded.source_path, seeded.candidate_id)
        assert "navidrome_moves" not in result
        assert Path(result["target_path"]).is_file() and not seeded.source_path.exists()
        service.undo_review_apply(result["operation_id"])
        assert seeded.source_path.is_file()


def test_full_auto_defers_new_identity_before_the_cover_or_tags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-auto-unread")
    with closing(_service(seeded, monkeypatch)) as service:
        server = _with_navidrome(service, _music(service))
        server.away = True
        before = seeded.source_path.read_bytes()
        monkeypatch.setattr(
            navidrome_operations.NavidromeOperations,
            "unread_moves",
            lambda _self, paths: frozenset(paths),
        )
        result = _run_full_auto(service, seeded, [], monkeypatch)
        (item,) = result["items"]
        assert item["outcome"] == "navidrome_move_pending"
        assert "Navidrome hasn't read the move yet" in str(item)
        assert seeded.source_path.read_bytes() == before and server.scans == 0
