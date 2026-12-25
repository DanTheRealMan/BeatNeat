"""0.9.9: what Full decode check and Missing albums need when the work is long or paused.

* The comparison with the backup copies and the Undo decode or copy every file whole, so both run as
  operation runs too: they count files, and stop between two of them.
* A discography that changed between two pages is read again from the start: pages kept before the
  change and pages read after it do not join up.

Generated audio only (ffmpeg); skipped where ffmpeg is not installed.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v0861_missing_albums as albums
from tests.unit.automation.test_v0837rp_backup_md5 import MD5_OFFSET, _flac, needs_ffmpeg

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

PREVIEW, EXECUTE, UNDO = (
    "audio.replace_from_backup.preview",
    "audio.replace_from_backup.execute",
    "audio.lossless_repairs.undo",
)
library = albums.library
_no_kept_pages = albums._no_kept_pages


@pytest.fixture
def damaged(tmp_path: Path) -> Iterator[tuple[AutomationService, list[Path], list[bytes]]]:
    """Two FLACs whose checksum is wrong, each with a clean copy in the mirror folder."""

    music, mirror = tmp_path / "Music", tmp_path / "Mirror"
    songs = [music / "Marla Voss" / f"0{n} Song.flac" for n in (1, 2)]
    _flac(songs[0])
    shutil.copyfile(songs[0], songs[1])
    shutil.copytree(music, mirror)
    for song in songs:
        data = bytearray(song.read_bytes())
        data[MD5_OFFSET : MD5_OFFSET + 16] = bytes(range(16))
        song.write_bytes(bytes(data))
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(music)
        service.scan(roots=[music])
        (tmp_path / "backups").mkdir()
        service.update_settings(
            {
                "backup_directory": str(tmp_path / "backups"),
                "genre_restore_mirror_roots": [f"{music}={mirror}"],
            }
        )
        yield service, songs, [song.read_bytes() for song in songs]
    finally:
        service.close()


def _run(service: AutomationService, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
    submitted = service.submit_operation_run(operation, arguments)
    run = service.get_operation_run(submitted["run_id"])
    assert run["status"] == "completed", run
    return run


@needs_ffmpeg
def test_the_comparison_the_replacement_and_the_undo_are_runs_that_count_files(
    damaged: tuple[AutomationService, list[Path], list[bytes]],
) -> None:
    service, songs, before = damaged
    paths = [str(song) for song in songs]
    compared = _run(service, PREVIEW, {"paths": paths})
    assert (compared["progress"]["done"], compared["progress"]["total"]) == (2, 2)
    plan = compared["result"]
    assert [item["status"] for item in plan["items"]] == ["ready", "ready"]
    # The run's confirmation is the direct call's: the replacement checks it against a fresh plan.
    assert plan["confirmation_id"] == service.preview_backup_replacement(songs)["confirmation_id"]
    done = _run(service, EXECUTE, {"paths": paths, "confirmation_id": plan["confirmation_id"]})
    receipts = [item["repair_id"] for item in done["result"]["results"]]
    assert [song.read_bytes() for song in songs] != before
    undone = _run(service, UNDO, {"repair_ids": receipts})
    assert (undone["progress"]["done"], undone["progress"]["total"]) == (2, 2)
    assert undone["result"]["undone_count"] == 2
    assert [song.read_bytes() for song in songs] == before


@needs_ffmpeg
def test_a_stop_comes_between_two_files_and_never_leaves_a_plan_to_confirm(
    damaged: tuple[AutomationService, list[Path], list[bytes]],
) -> None:
    service, songs, before = damaged
    seen: list[tuple[int, int, str]] = []

    def progress(done: int, total: int, text: str) -> None:
        seen.append((done, total, text))

    stopped = service.preview_backup_replacement(
        songs, is_cancelled=lambda: len(seen) > 1, progress=progress
    )
    assert stopped["cancelled"] is True and stopped["confirmation_id"] is None
    assert [item["path"] for item in stopped["items"]] == [str(songs[0])]
    assert seen == [(0, 2, songs[0].name), (1, 2, songs[1].name)]

    plan = service.preview_backup_replacement(songs)
    done = service.execute_backup_replacement(songs, confirmation_id=str(plan["confirmation_id"]))
    receipts = [item["repair_id"] for item in done["results"]]
    replaced = [song.read_bytes() for song in songs]
    seen.clear()
    part = service.undo_lossless_repairs(
        repair_ids=receipts, is_cancelled=lambda: len(seen) > 1, progress=progress
    )
    assert part["cancelled"] is True and part["undone_count"] == 1 and part["media_changed"]
    assert [item["repair_id"] for item in part["results"]] == receipts[:1]
    assert [song.read_bytes() for song in songs] == [before[0], replaced[1]]
    # The same receipts again: the one put back is left alone, the other follows.
    rest = service.undo_lossless_repairs(repair_ids=receipts)
    assert rest["results"][0]["already_undone"] is True and rest["undone_count"] == 1
    assert "cancelled" not in rest
    assert [song.read_bytes() for song in songs] == before


def _discography(count: int) -> list[dict[str, Any]]:
    return [albums._group(n, f"Song Book {n}", "Album", date="2001") for n in range(1, count + 1)]


def test_a_discography_that_changed_while_paused_is_read_again_from_the_start(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _files = library
    web = albums.FakeMusicBrainz(_discography(250))
    albums._sources(monkeypatch, web)
    ask = {"artist": albums.ARTIST, "artist_id": albums.ARTIST_ID, "include_owned": True}
    web.fail_at = 100
    paused = service.missing_albums_report(**ask)
    assert (paused["status"], paused["read"]) == ("stopped", 100)

    # One album is entered at the front meanwhile: every later one moves up a place.
    first = albums._group(900, "Found Later", "Album", date="1999")
    web.official.insert(0, first)
    web.fail_at = None
    web.requests.clear()
    whole = service.missing_albums_report(**ask)
    listed = [row["release_group_id"] for row in whole["albums"]]
    assert whole["status"] == "complete" and whole["total"] == 251
    assert len(listed) == len(set(listed)) == 251 and first["id"] in listed

    # The pages kept are the new ones: the next run asks for none of them again.
    web.requests.clear()
    assert len(service.missing_albums_report(**ask)["albums"]) == 251
    assert not web.requests


def test_a_discography_that_never_settles_is_read_again_once(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _files = library
    web = albums.FakeMusicBrainz(_discography(250))
    albums._sources(monkeypatch, web)
    answer = web.request_json

    def moving(request: Any) -> dict[str, object]:
        web.official.insert(0, albums._group(900 + len(web.requests), "New", "Album"))
        return answer(request)

    monkeypatch.setattr(web, "request_json", moving)
    report = service.missing_albums_report(
        artist=albums.ARTIST, artist_id=albums.ARTIST_ID, include_owned=True
    )
    listed = [row["release_group_id"] for row in report["albums"]]
    assert report["status"] == "complete" and len(web.requests) <= 6
    assert len(listed) == len(set(listed))
