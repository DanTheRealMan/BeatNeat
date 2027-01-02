"""0.9.12: copies of playlists in other programs that are renewed every night. Made-up songs,
temporary folders and no server. JRiver's own are in ``test_playlist_jriver_copies``."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import delete, select, text
from tests.unit.automation import test_playlist_export_operations as exports

from beatneat.application import playlist_nightly_copies as nightly
from beatneat.application import plex_nfo_transactions, volume_reachability
from beatneat.application.ai_app_access import save_ai_app_access
from beatneat.application.playlist_contract import (
    PlaylistControls,
    PlaylistEntry,
    PlaylistReading,
    PlaylistRef,
)
from beatneat.application.playlist_copies import CopyTarget
from beatneat.application.playlist_file_writer import playlist_file_owner
from beatneat.application.playlist_nightly_copies import (
    CopiesState,
    CopyResult,
    Night,
    NightlyCopies,
    Tick,
)
from beatneat.application.playlist_recipe_files import PlaylistFilePlan
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.media_server_operations import MediaServerOperations
from beatneat.automation.playlist_export_operations import playlist_copies
from beatneat.automation.playlist_nightly_operations import (
    PLAYLIST_NIGHTLY_CALLS,
    PLAYLIST_NIGHTLY_CATALOG,
    RENEW,
    SCHEDULE_NAME,
    nightly_copies,
    tick,
)
from beatneat.automation.runs import SCHEDULED_BY
from beatneat.automation.service import AutomationService
from beatneat.db.models import AppSettingModel
from beatneat.db.plex_nfo_repository import playlist_target_key

pytestmark = pytest.mark.allow_loopback
service, music = exports.service, exports.music

COPIES, ARRANGE = "library.playlists.copies.", "library.playlists.arrange."
NIGHTLY_COPIES = "beatneat.automation.service.nightly_copies"
FOUR = list(exports.NAMES)


@pytest.fixture
def road(service: AutomationService, music: Path) -> Path:
    """The playlist's copy for Navidrome."""

    exports._navidrome(service, music)
    return _copy(service, music, "Road")


def _copy(service: AutomationService, music: Path, name: str, **more: Any) -> Path:
    asked = exports._ask(music, program="navidrome", name=name, **more)
    done = exports._write(service, exports._preview(service, asked))
    assert done["status"] == "applied"
    return Path(done["path"])


def _list(service: AutomationService) -> dict[str, Any]:
    result: dict[str, Any] = service.invoke(COPIES + "list", {})
    return result


def _tick_box(service: AutomationService, name: str = "Road", on: bool = True) -> str:
    (copy,) = [row for row in _list(service)["copies"] if row["name"] == name]
    asked = {"copy_id": copy["copy_id"], "every_night": on}
    assert service.invoke(COPIES + "set", asked)["every_night"] is on
    return str(copy["copy_id"])


def test_folder_move_keeps_the_choice_but_cannot_redirect_renewal(
    service: AutomationService, music: Path, road: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.moved_folder_world import remember, take_over_folder

    monkeypatch.setattr("os.listdrives", lambda: [], raising=False)
    service.update_settings({"backup_directory": str(music.parent / "Recovery")})
    service.invoke("library.scan", {"roots": [str(music)]})
    remember(service, *(music / name for name in set(FOUR)))
    copy_id = _tick_box(service)
    before = road.read_bytes()
    moved = music.with_name("Moved")
    music.rename(moved)
    take_over_folder(service, music, moved)
    (row,) = _list(service)["copies"]
    assert row["copy_id"] == copy_id and row["every_night"] is True
    assert row["blocked"]["code"] == "copy_moved"
    assert _renew(service)["code"] == "copy_moved"
    assert (moved / road.name).read_bytes() == before
    assert not music.exists()


def _renew(service: AutomationService, **more: Any) -> dict[str, Any]:
    """Renew the only ticked copy, and how that ended."""

    result = service.invoke(RENEW, more)
    (row,) = result["copies"]
    assert result["counts"][row["last"]["status"]] == 1 and result["total"] == 1
    return dict(row["last"])


def _source(music: Path, *names: str) -> None:
    (music / "Drive.m3u8").write_text("".join(f"{name}\n" for name in names), "utf-8")


def _told(service: AutomationService) -> list[dict[str, Any]]:
    rows = service.invoke("history.activity", {})["entries"]
    return [row for row in rows if row["title"] == nightly.ACTIVITY_TITLE]


def test_a_copy_is_listed_and_not_renewed_until_the_person_says_so(
    service: AutomationService, music: Path
) -> None:
    exports._navidrome(service, music)
    assert _list(service) == {
        "copies": [],
        "unreadable": False,
        "schedule": {"start": "02:00", "end": "06:30"},
        "next_at": None,
        "last_run": None,
    }
    road = _copy(service, music, "Road")
    found = _list(service)
    (row,) = found["copies"]
    assert (row["program"], row["name"], row["path"]) == ("navidrome", "Road", str(road))
    assert row["playlist_name"] == "Drive" and row["playlist"].endswith("Drive.m3u8")
    assert row["every_night"] is False and row["last"] is None and found["next_at"] is None
    _source(music, FOUR[1])
    assert service.invoke(RENEW, {})["copies"] == [] and exports._songs_in(road) == FOUR
    with pytest.raises(ValueError, match="Tick it first"):
        service.invoke(RENEW, {"copies": [row["copy_id"]]})
    with pytest.raises(ValueError, match="no such copy"):
        service.invoke(COPIES + "set", {"copy_id": "0" * 32, "every_night": True})
    with pytest.raises(ValueError, match="true or false"):
        service.invoke(COPIES + "set", {"copy_id": row["copy_id"]})


def test_a_renewal_follows_the_playlist_and_can_be_undone(
    service: AutomationService, music: Path, road: Path
) -> None:
    _tick_box(service)
    assert _renew(service)["status"] == "current" and _told(service) == []
    _source(music, FOUR[1], FOUR[2])
    done = _renew(service)
    assert (done["status"], done["written"], done["left_out"]) == ("renewed", 2, 0)
    assert exports._songs_in(road) == [FOUR[1], FOUR[2]] and done["change_id"]
    found = _list(service)
    assert found["copies"][0]["last"] == done and found["last_run"]["renewed"] == 1
    assert found["next_at"] is not None
    rows = service.invoke("history.activity", {})["entries"]
    assert any(row["undo_operation_id"] == done["change_id"] for row in rows)

    undone = service.invoke(ARRANGE + "undo", {"change_id": done["change_id"]})
    assert undone["status"] == "undone" and exports._songs_in(road) == FOUR
    # The person wanted the old copy, so it waits until the playlist changes again.
    again = _renew(service)
    assert (again["status"], again["code"]) == ("current", "copy_undone")
    assert exports._songs_in(road) == FOUR and _told(service) == []
    _source(music, FOUR[2])
    assert _renew(service)["status"] == "renewed" and exports._songs_in(road) == [FOUR[2]]
    _tick_box(service, on=False)
    assert _list(service)["next_at"] is None and service.invoke(RENEW, {})["total"] == 0


def test_a_copy_somebody_changed_or_took_away_is_left_alone(
    service: AutomationService, music: Path, road: Path
) -> None:
    _tick_box(service)
    _source(music, FOUR[0])
    theirs = road.read_bytes() + b"Jazz/More.flac\n"
    road.write_bytes(theirs)
    left = _renew(service)
    assert (left["status"], left["code"]) == ("left", "copy_changed")
    assert "Somebody changed" in left["message"] and left["help"] and left["change_id"] is None
    assert road.read_bytes() == theirs
    (told,) = _told(service)
    assert "1 copy was not renewed" in told["detail"] and told["undo_operation"] is None
    assert any("Somebody changed" in track["detail"] for track in told["tracks"])
    _renew(service)
    assert len(_told(service)) == 1  # the same reason is not said every night

    road.unlink()
    gone = _renew(service)
    assert (gone["status"], gone["code"]) == ("left", "copy_gone") and not road.exists()
    assert len(_told(service)) == 2
    # It stays listed as long as it is ticked, so the page can say why nothing happens.
    assert _list(service)["copies"][0]["last"]["code"] == "copy_gone"
    _tick_box(service, on=False)
    assert _list(service)["copies"] == []


def test_a_playlist_that_is_empty_gone_or_unreadable_leaves_the_copy(
    service: AutomationService, music: Path, road: Path
) -> None:
    _tick_box(service)
    before, source = road.read_bytes(), music / "Drive.m3u8"
    for data, code in ((b"#EXTM3U\n", "source_empty"), (b"\xff\xfe\x00#", "unreadable")):
        source.write_bytes(data)
        kept = _renew(service)
        assert (kept["status"], kept["code"]) == ("kept", code) and kept["message"]
        assert road.read_bytes() == before
    source.unlink()
    assert _renew(service)["code"] == "gone" and road.read_bytes() == before
    assert len(_told(service)) == 3


def test_a_drive_that_is_off_does_not_empty_the_copy(
    service: AutomationService, music: Path, road: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tick_box(service)
    before = road.read_bytes()
    _source(music, FOUR[1], "Jazz/Gone.flac")
    with monkeypatch.context() as patched:
        # It went off a moment ago: an answer from before that counts for nothing.
        patched.setattr(nightly, "volume_answers_cached", lambda _root: True)
        patched.setattr(nightly, "volume_answers", lambda _root: False)
        away = _renew(service)
    assert (away["status"], away["code"]) == ("kept", "songs_away") and "there: 1." in away[
        "message"
    ]
    assert road.read_bytes() == before and away["songs"] == ["Gone"]
    # The drive answers and the song isn't there: it may have another name now, so the copy stays.
    kept = _renew(service)
    assert (kept["status"], kept["code"]) == ("kept", "songs_missing")
    assert "now: 1." in kept["message"] and (kept["left_out"], kept["songs"]) == (1, ["Gone"])
    assert road.read_bytes() == before
    told = _told(service)[0]
    assert any("Gone" in track["detail"] for track in told["tracks"])
    # The way out: the person copies it without that song. Then it holds nothing up any more.
    asked = exports._ask(music, program="navidrome", name="Road")
    exports._write(service, exports._preview(service, asked), replace=True)
    assert exports._songs_in(road) == [FOUR[1]]
    again = _renew(service)
    assert (again["status"], again["left_out"], again["songs"]) == ("current", 1, ["Gone"])
    _source(music, FOUR[2], "Jazz/Gone.flac")
    done = _renew(service)
    assert (done["status"], done["written"], done["left_out"]) == ("renewed", 1, 1)
    assert "could not go along" in done["message"] and done["songs"] == ["Gone"]


def test_the_choice_for_missing_songs_stays(
    service: AutomationService, music: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exports._navidrome(service, music)
    _source(music, FOUR[1], "Jazz/Gone.flac")
    whole = _copy(service, music, "Whole", keep_missing=True)
    _tick_box(service, "Whole")
    _source(music, "Jazz/Gone.flac", FOUR[1])
    monkeypatch.setattr(nightly, "volume_answers", lambda _root: False)
    assert _renew(service)["status"] == "renewed"
    assert exports._songs_in(whole) == ["Jazz/Gone.flac", FOUR[1]]


def test_what_beatneat_renamed_in_the_copy_is_no_other_hand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        MediaServerOperations, "refresh_receipts", lambda *_a, **_k: {"status": "no_changes"}
    )
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-nightly-copies")
    song = seeded.source_path
    (tmp_path / "Recovery").mkdir()
    service = AutomationService.open(seeded.app_paths)
    try:
        naming = {"path_update_mode": "standardized", "naming_template": "{artist}/{title}.mp3"}
        service.update_settings({**naming, "backup_directory": str(tmp_path / "Recovery")})
        exports._navidrome(service, song.parent)
        (song.parent / "Drive.m3u8").write_text(f"{song.name}\n{song.name}\n", "utf-8")
        road = _copy(service, song.parent, "Road")
        _tick_box(service)
        asked = {"paths": [str(song)]}
        renamed = service.invoke("library.rename.preview", asked)
        confirmed = {**asked, "confirmation_id": renamed["confirmation_id"]}
        service.invoke("library.rename.execute", confirmed)
        target = Path(renamed["changes"][0]["target"])

        def paths() -> list[Path]:
            return [song.parent / PureWindowsPath(name) for name in exports._songs_in(road)]

        assert paths() == [target, target]
        # Windows: the Rename wrote the folder with a backslash. The renewal writes a slash.
        first = "renewed" if os.sep == "\\" else "current"
        assert _renew(service)["status"] == first and paths() == [target, target]
        assert _renew(service)["status"] == "current"
        _source(song.parent, target.relative_to(song.parent).as_posix())
        assert _renew(service)["status"] == "renewed" and paths() == [target]
    finally:
        service.close()


def test_another_folder_in_settings_leaves_the_old_copy(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    old, other = tmp_path / "Kodi", tmp_path / "Other"
    for folder in (old, other):
        folder.mkdir()
    exports._kodi(service, music, old)
    done = exports._write(service, exports._preview(service, exports._ask(music, program="kodi")))
    before = Path(done["path"]).read_bytes()
    _tick_box(service, "Drive")
    assert _list(service)["copies"][0]["device"] == "Den"
    _source(music, FOUR[0])
    exports._kodi(service, music, other)
    moved = _renew(service)
    assert (moved["status"], moved["code"]) == ("kept", "copy_moved")
    assert "Kodi (Den)" in moved["message"] and list(other.iterdir()) == []
    row = _list(service)["copies"][0]
    assert row["blocked"]["code"] == "copy_moved" and _list(service)["next_at"] is None
    service.update_settings({"media_server_kodi": []})
    assert _renew(service)["code"] == "copy_off"
    row = _list(service)["copies"][0]
    assert row["every_night"] is True and "Kodi (Den) is switched off" in row["blocked"]["reason"]
    assert Path(done["path"]).read_bytes() == before
    exports._kodi(service, music, old)
    assert _list(service)["copies"][0]["blocked"] is None
    assert _renew(service)["status"] == "renewed"


def test_the_choice_ends_with_the_only_copy(
    service: AutomationService, music: Path, road: Path
) -> None:
    _tick_box(service)
    (copy,) = _list(service)["copies"]
    service.invoke(ARRANGE + "undo", {"change_id": copy["change_id"]})
    assert not road.exists()
    found = _list(service)
    assert found["copies"] == [] and found["next_at"] is None
    assert _copy(service, music, "Road") == road
    assert _list(service)["copies"][0]["every_night"] is False
    assert tick(service, now=_open_night(service))["status"] == "off"


def test_undo_of_an_older_night_says_that_beatneat_wrote_it_again(
    service: AutomationService, music: Path, road: Path
) -> None:
    _tick_box(service)
    changes = []
    for name in (FOUR[1], FOUR[2], FOUR[1]):  # the third is the first file again
        _source(music, name)
        changes.append(_renew(service)["change_id"])
    for old in changes[:2]:
        late = service.invoke(ARRANGE + "undo", {"change_id": old})
        assert late["status"] == "refused" and "wrote this file again" in late["message"]
        assert exports._songs_in(road) == [FOUR[1]]
    for change, songs in zip(reversed(changes), ([FOUR[2]], [FOUR[1]], FOUR), strict=True):
        done = service.invoke(ARRANGE + "undo", {"change_id": change})
        assert done["status"] == "undone", done
        assert exports._songs_in(road) == songs


def test_what_an_ai_app_ticked_ends_with_its_right(
    service: AutomationService, music: Path, road: Path
) -> None:
    def allow(may_apply: bool) -> None:
        with service.session_factory.begin() as session:
            save_ai_app_access(session, may_apply)

    async def ticked(copy_id: str) -> None:
        async with Client(create_mcp_server(service)) as mcp:
            asked = {"copy_id": copy_id, "every_night": True}
            answer = await mcp.call_tool("library_playlists_copies_set", asked)
            assert not answer.is_error

    _copy(service, music, "Alley")
    allow(True)
    _tick_box(service, "Road")
    alley, mine = _list(service)["copies"]
    for copy in (alley, mine):
        asyncio.run(ticked(copy["copy_id"]))
    alley, mine = _list(service)["copies"]
    assert (alley["every_night"], alley["by_app"]) == (True, True)
    assert (mine["every_night"], mine["by_app"]) == (True, False)  # the person's stays theirs
    allow(True)
    assert _list(service)["copies"][0]["every_night"] is True
    allow(False)
    alley, mine = _list(service)["copies"]
    assert (alley["every_night"], alley["by_app"]) == (False, False)
    assert mine["every_night"] is True
    # The right alone brings nothing back.
    allow(True)
    assert _list(service)["copies"][0]["every_night"] is False


def test_a_file_cut_off_while_it_was_written_says_so_in_the_list(
    service: AutomationService, music: Path, road: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tick_box(service)
    assert _list(service)["copies"][0]["open"] is None
    _source(music, FOUR[2])

    def killed(*_values: Any, **_more: Any) -> None:
        raise SystemExit

    with monkeypatch.context() as patched, pytest.raises(SystemExit):
        patched.setattr(plex_nfo_transactions, "_publish_without_replace", killed)
        service.invoke(RENEW, {})
    _tick_box(service, on=False)
    (row,) = _list(service)["copies"]  # also while the file itself is away
    assert row["open"]["state"] == "open" and row["open"]["choices"] == ["continue"]
    assert "stopped while it was writing" in row["open"]["message"]
    asked = {"change_id": row["open"]["change_id"], "choice": "continue"}
    service.invoke(ARRANGE + "resolve", asked)
    (row,) = _list(service)["copies"]
    assert row["open"] is None and exports._songs_in(road) == FOUR


# ---- the same number on another Plex server ------------------------------------------------------
class _Plex:
    """The playlist 10 of a Plex server, as the source reads it."""

    def __init__(self, music: Path) -> None:
        self.music, self.guid, self.machine, self.title = music, "", "one", "Mix"
        self.songs = FOUR

    def read(self, ref: PlaylistRef, _controls: PlaylistControls) -> PlaylistReading:
        entries = tuple(
            PlaylistEntry(str(number), name, name, "Song", path=str(self.music / name))
            for number, name in enumerate(self.songs, 1)
        )
        digest = "|".join(self.songs)
        return PlaylistReading(ref, self.title, entries, digest, len(entries), origin=self.guid)


@pytest.mark.parametrize("lasting", [True, False], ids=["guid", "only a server"])
def test_another_plex_playlist_under_the_same_number_is_noticed(
    service: AutomationService, music: Path, monkeypatch: pytest.MonkeyPatch, lasting: bool
) -> None:
    exports._navidrome(service, music)
    plex = _Plex(music)
    plex.guid = "com.example://one" if lasting else ""

    def copies(_service: AutomationService, _operation: str) -> NightlyCopies:
        made = playlist_copies(service, RENEW)
        made._source, made._plex_server = plex.read, lambda: plex.machine
        return NightlyCopies(made)

    monkeypatch.setattr(NIGHTLY_COPIES, copies)
    first, ref = copies(service, RENEW).copies, PlaylistRef.parse("plex:10")
    row = first.preview(ref, CopyTarget("navidrome", name="Road"))
    done = first.execute(row["confirmation_id"])
    road, before = Path(done["path"]), Path(done["path"]).read_bytes()
    _tick_box(service)
    assert _renew(service)["status"] == "current"
    # Another server: the number is the same, and here even the name.
    plex.songs, plex.machine = FOUR[:1], "two"
    plex.guid = "com.example://two" if lasting else ""
    other = _renew(service)
    assert (other["status"], other["code"]) == ("kept", "other_playlist")
    assert road.read_bytes() == before
    # Back on the old one. A playlist with a lasting name may get another title.
    plex.machine, plex.guid = "one", "com.example://one" if lasting else ""
    if lasting:
        plex.title = "Renamed"
    assert _renew(service)["status"] == "renewed" and exports._songs_in(road) == FOUR[:1]


@pytest.mark.parametrize("lasting", [True, False], ids=["guid", "only a server"])
def test_the_same_songs_on_another_plex_server_hold_nothing_up(
    service: AutomationService, music: Path, monkeypatch: pytest.MonkeyPatch, lasting: bool
) -> None:
    """Copying it again writes nothing then, so nothing the person does could free the copy."""

    exports._navidrome(service, music)
    plex = _Plex(music)
    plex.guid = "com.example://one" if lasting else ""

    def copies(_service: AutomationService, _operation: str) -> NightlyCopies:
        made = playlist_copies(service, RENEW)
        made._source, made._plex_server = plex.read, lambda: plex.machine
        return NightlyCopies(made)

    monkeypatch.setattr(NIGHTLY_COPIES, copies)
    first = copies(service, RENEW).copies
    row = first.preview(PlaylistRef.parse("plex:10"), CopyTarget("navidrome", name="Road"))
    road = Path(first.execute(row["confirmation_id"])["path"])
    _tick_box(service)
    plex.machine, plex.guid = "two", "com.example://two" if lasting else ""
    assert _renew(service)["status"] == "current"
    # From here on it is the playlist of the new server, and only that one.
    plex.songs = FOUR[:1]
    assert _renew(service)["status"] == "renewed" and exports._songs_in(road) == FOUR[:1]
    plex.machine, plex.guid = "one", "com.example://one" if lasting else ""
    plex.songs = FOUR[:2]
    assert _renew(service)["code"] == "other_playlist" and exports._songs_in(road) == FOUR[:1]


def test_without_a_word_from_plex_the_name_decides(
    service: AutomationService, music: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exports._navidrome(service, music)
    plex = _Plex(music)

    def copies(_service: AutomationService, _operation: str) -> NightlyCopies:
        made = playlist_copies(service, RENEW)
        made._source, made._plex_server = plex.read, lambda: ""
        return NightlyCopies(made)

    monkeypatch.setattr(NIGHTLY_COPIES, copies)
    first = copies(service, RENEW).copies
    row = first.preview(PlaylistRef.parse("plex:10"), CopyTarget("navidrome", name="Road"))
    first.execute(row["confirmation_id"])
    _tick_box(service)
    plex.songs = FOUR[:2]
    assert _renew(service)["status"] == "renewed"
    plex.songs, plex.title = FOUR[:1], "Another"
    assert _renew(service)["code"] == "other_playlist"


def test_one_bad_copy_does_not_stop_the_others_and_cancel_does(
    service: AutomationService, music: Path, road: Path
) -> None:
    alley = _copy(service, music, "Alley")
    for name in ("Alley", "Road"):
        _tick_box(service, name)
    _source(music, FOUR[2])
    alley.write_bytes(b"Jazz/Other.flac\n")
    result = service.invoke(RENEW, {})
    assert [row["last"]["status"] for row in result["copies"]] == ["left", "renewed"]
    assert result["counts"]["left"] == result["counts"]["renewed"] == 1

    _source(music, FOUR[1])
    controls = PlaylistControls(is_cancelled=lambda: True)
    stopped = nightly_copies(service, RENEW).renew(None, controls)
    assert stopped["stopped"] is True and stopped["copies"] == []
    assert exports._songs_in(road) == [FOUR[2]]


# ---- the night -----------------------------------------------------------------------------------
def _open_night(service: AutomationService) -> datetime:
    """The overnight hours of Settings contain this moment."""

    now = datetime.now().astimezone()
    start, end = now.replace(minute=0), now + timedelta(hours=4)
    service.update_settings(
        {
            "overnight_measure_start": f"{start.hour:02}:00",
            "overnight_measure_end": f"{end.hour:02}:00",
        }
    )
    service.derived_writes_gate = lambda: True
    return now


def _runs(service: AutomationService) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = service.list_operation_runs(operation=RENEW, limit=50)["runs"]
    return runs


def _finish(service: AutomationService) -> dict[str, Any]:
    run_id = _runs(service)[0]["run_id"]
    document: dict[str, Any] = service.get_operation_run(run_id, wait_seconds=30)
    while document["status"] in {"queued", "running"}:
        document = service.get_operation_run(run_id, wait_seconds=30)
    return document


def test_the_night_renews_what_is_ticked_once(
    service: AutomationService, music: Path, road: Path
) -> None:
    now = datetime.now().astimezone()
    assert tick(service, now=now) == {"status": "not_writer"}
    now = _open_night(service)
    assert tick(service, now=now) == {"status": "off"}
    _tick_box(service)
    day = now + timedelta(hours=8)
    assert tick(service, now=day) == {"status": "outside"} and _runs(service) == []
    _source(music, FOUR[3])
    assert tick(service, now=now, transport="desktop") == {"status": "renews"}
    run = _finish(service)
    assert run["status"] == "completed" and run["arguments"][SCHEDULED_BY] == SCHEDULE_NAME
    assert exports._songs_in(road) == [FOUR[3]]
    assert tick(service, now=now)["status"] == "done" and len(_runs(service)) == 1
    assert tick(service, now=now + timedelta(hours=1))["status"] == "done"
    found = _list(service)
    assert datetime.fromisoformat(found["next_at"]) > now
    assert found["last_run"]["renewed"] == 1


def test_a_copy_that_stayed_is_tried_three_times_in_one_night(
    service: AutomationService, music: Path, road: Path
) -> None:
    now = _open_night(service)
    _tick_box(service)
    (music / "Drive.m3u8").unlink()
    for number in range(1, 4):
        assert tick(service, now=now)["status"] == "renews"
        assert _finish(service)["result"]["counts"]["kept"] == 1
        assert tick(service, now=now)["status"] == ("waits" if number < 3 else "done")
        now += timedelta(minutes=31)
    assert len(_runs(service)) == 3 and len(_told(service)) == 1
    assert tick(service, now=now)["status"] == "done" and road.exists()


def test_a_run_the_person_stopped_is_over_for_tonight(
    service: AutomationService, music: Path, road: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = _open_night(service)
    _tick_box(service)
    monkeypatch.setattr(service, "submit_operation_run", lambda *_a, **_k: {"run_id": "1" * 32})
    found = {"status": "running"}
    monkeypatch.setattr(service, "get_operation_run", lambda _id, **_k: found)
    assert tick(service, now=now)["status"] == "renews"
    assert tick(service, now=now)["status"] == "busy"
    found["status"] = "cancelled"
    assert tick(service, now=now)["status"] == "cancelled"
    assert tick(service, now=now + timedelta(hours=1))["status"] == "done"


def test_the_next_renewal_is_the_next_night_or_the_next_try() -> None:
    window = nightly.OvernightSettings(start="02:00", end="06:30")
    day = datetime.fromisoformat("2026-03-10T15:00:00+00:00")
    night = datetime.fromisoformat("2026-03-11T02:00:00+00:00")
    late = night + timedelta(minutes=10)
    assert nightly.next_renewal(CopiesState(), window, day) is None
    ticked = CopiesState({"a": Tick(day.isoformat(), {})})
    assert nightly.next_renewal(ticked, window, day) == night
    assert nightly.next_renewal(ticked, window, late) == late
    again = late + nightly.TRY_AGAIN
    kept = CopiesState(
        ticked.ticked,
        {"a": CopyResult("kept", late.isoformat())},
        night=Night(night.isoformat(), 1, next_at=again.isoformat()),
    )
    assert nightly.next_renewal(kept, window, late) == again
    done = CopiesState(
        ticked.ticked,
        {"a": CopyResult("renewed", late.isoformat())},
        night=Night(night.isoformat(), 1, done=True),
    )
    assert nightly.next_renewal(done, window, late) == night + timedelta(days=1)


def test_the_desktop_looks_only_while_it_writes_and_is_open() -> None:
    from beatneat.ui.app import start_playlist_copies

    window = SimpleNamespace(_create_ui_automation_service=lambda: SimpleNamespace())
    writer = SimpleNamespace(state="waiting")
    assert start_playlist_copies(window, writer, safe_mode=True) is None
    monitor = start_playlist_copies(window, writer, safe_mode=False)
    assert monitor is not None and window._playlist_copies_monitor is monitor
    try:
        monitor.step()
        writer.state, window._playlist_copies_stopped = "ready", True
        monitor.step()
        assert monitor.ticks == 0
    finally:
        assert monitor.stop(timeout=5)


# ---- what is kept, and the other ways in ---------------------------------------------------------
def test_an_unreadable_state_ticks_nothing_and_an_old_plan_reads_the_same(
    service: AutomationService, music: Path, road: Path
) -> None:
    _tick_box(service)
    with service.session_factory.begin() as session:
        row = session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == "playlist-copies")
        )
        assert row is not None and json.loads(row.value)["ticked"]
        row.value = "{"
    listed = _list(service)
    assert listed["copies"][0]["every_night"] is False and listed["unreadable"] is True
    (event,) = nightly.written_playlist_copies(service.session_factory)
    assert "keep_missing" not in event.plan_document  # the text of a copy made before 0.9.12
    plan = PlaylistFilePlan.deserialize(event.plan_document)
    assert plan.keep_missing is False and plan.target == road
    kept = PlaylistFilePlan(**{**_fields(plan), "keep_missing": True})
    assert PlaylistFilePlan.deserialize(kept.serialize()) == kept


def _damage(service: AutomationService, change: Callable[[dict[str, Any]], object]) -> None:
    with service.session_factory.begin() as session:
        row = session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == "playlist-copies")
        )
        assert row is not None
        found = json.loads(row.value)
        change(found)
        row.value = json.dumps(found)


@pytest.mark.parametrize("what", ["choice", "newer", "moment", "copy", "result"])
def test_a_choice_that_cannot_be_read_is_told_and_takes_no_other_with_it(
    service: AutomationService, music: Path, road: Path, what: str
) -> None:
    other = _copy(service, music, "Second")
    kept, lost = _tick_box(service), _tick_box(service, "Second")
    service.invoke(RENEW, {})
    before = other.read_bytes()

    def damage(state: dict[str, Any]) -> None:
        tick = state["ticked"][lost]
        yesterday = datetime.now().astimezone() - timedelta(days=1)
        state["last"][kept]["at"] = yesterday.isoformat()
        if what == "choice":
            state["ticked"][lost] = True
        elif what == "newer":
            tick["only_on"] = "sunday"  # from a newer BeatNeat
        elif what == "moment":
            tick["since"] = "yesterday"
        elif what == "copy":
            tick["copy"] = None
        else:
            state["last"][lost]["at"] = None

    _damage(service, damage)
    listed = _list(service)
    ticked = {row["copy_id"]: row["every_night"] for row in listed["copies"]}
    assert ticked == {kept: True, lost: False} and listed["unreadable"] is True
    _source(music, FOUR[0])
    now = _open_night(service)
    assert tick(service, now=now)["status"] == "renews" and _finish(service)["result"]["total"] == 1
    assert other.read_bytes() == before and road.read_bytes() != before
    # Activity has it once, and the page until the person chooses again.
    assert tick(service, now=now)["status"] == "done"
    (told,) = _told(service)
    assert "Some copies are no longer renewed" in told["detail"]
    assert "could not read" in told["tracks"][0]["detail"]
    assert _list(service)["unreadable"] is True
    _tick_box(service, "Second")
    assert _list(service)["unreadable"] is False and len(_told(service)) == 1


def test_only_the_person_settles_a_choice_that_was_lost(
    service: AutomationService, music: Path, road: Path
) -> None:
    copy = _tick_box(service)
    _damage(service, lambda state: state.update(ticked={copy: 1}))
    copies = nightly_copies(service, RENEW)
    assert copies.tick(copy, True, by_app=True)["every_night"] is True
    assert _list(service)["unreadable"] is True
    _tick_box(service)
    assert _list(service)["unreadable"] is False
    # Nothing was there: nothing is lost.
    with service.session_factory.begin() as session:
        session.execute(delete(AppSettingModel).where(AppSettingModel.key == "playlist-copies"))
    assert _list(service)["unreadable"] is False


def _fields(plan: PlaylistFilePlan) -> dict[str, Any]:
    return {name: getattr(plan, name) for name in PlaylistFilePlan.__dataclass_fields__}


def test_the_list_asks_once_where_the_drives_are(
    service: AutomationService, music: Path, road: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linux reads and sorts all its drives for this. It did so for each copy."""

    for name in ("Den", "Garden", "Car"):
        _copy(service, music, name)
    asked, real = [], volume_reachability._linux_mount_table
    monkeypatch.setattr(
        volume_reachability, "_linux_mount_table", lambda: asked.append(1) or real()
    )
    assert len(_list(service)["copies"]) == 4 and len(asked) == 1
    road.unlink()
    assert [row["name"] for row in _list(service)["copies"]] == ["Car", "Den", "Garden"]


def test_the_list_of_files_is_quick_after_a_month_of_nights(
    service: AutomationService, road: Path
) -> None:
    """200 copies after 30 nights, one change of each file a night."""

    with service.session_factory.begin() as session:
        found = session.execute(text("SELECT * FROM playlist_file_events ORDER BY sequence"))
        rows = [{name: row[name] for name in row if name != "sequence"} for row in found.mappings()]
        # The guard wants a preview of this minute for each night.
        session.execute(text("DROP TRIGGER playlist_file_events_insert_guard"))
        plan, copies = PlaylistFilePlan.deserialize(rows[0]["plan_document"]), []
        for number in range(200):
            playlist, target = (
                f"file:C:\\Made\\List {number}.m3u8",
                road.with_stem(f"List {number}"),
            )
            target.write_text("made up", "utf-8")
            owner = playlist_file_owner("copy", "navidrome", plan.place, playlist)
            changed = {"recipe_id": owner, "playlist": playlist, "target": target}
            copies.append(PlaylistFilePlan(**{**_fields(plan), **changed}))
        documents = [(playlist_target_key(copy.target), copy.serialize()) for copy in copies]
        names = list(rows[0])
        session.execute(
            text(
                f"INSERT INTO playlist_file_events ({', '.join(names)}) "
                f"VALUES ({', '.join(':' + name for name in names)})"
            ),
            [
                {**row, "operation_id": change, "target_key": key, "plan_document": document}
                for _night in range(30)
                for key, document in documents
                for change in (uuid4().hex,)
                for row in rows
            ],
        )
    took = []
    for _try in range(3):
        began = time.perf_counter()
        listed = _list(service)
        took.append(time.perf_counter() - began)
    assert len(listed["copies"]) == 201 and min(took) < 0.25, took


def test_http_mcp_and_the_generic_call_agree(
    service: AutomationService, music: Path, road: Path
) -> None:
    names = {name for name, _summary, _flags in PLAYLIST_NIGHTLY_CATALOG}
    assert names == set(PLAYLIST_NIGHTLY_CALLS)
    found = _list(service)
    copy_id = found["copies"][0]["copy_id"]
    headers = {"Authorization": "Bearer made-up-token"}
    client = TestClient(create_api_app(service, api_token="made-up-token"), headers=headers)
    base = "/v1/library/playlists/copies"
    assert client.get(f"{base}/list").json() == found
    asked = {"copy_id": copy_id, "every_night": True}
    assert client.post(f"{base}/set", json=asked).json()["every_night"] is True
    assert client.post(f"{base}/set", json={"copy_id": copy_id}).status_code == 422
    renewed = client.post(f"{base}/renew", json={"copies": [copy_id]})
    assert renewed.status_code == 200 and renewed.json()["counts"]["current"] == 1
    assert client.post(f"{base}/renew", json={"copies": ["none"]}).status_code == 400

    async def tools() -> dict[str, Any]:
        async with Client(create_mcp_server(service)) as mcp:
            answer = await mcp.call_tool("library_playlists_copies_list", {})
            await mcp.call_tool(
                "library_playlists_copies_set", {"copy_id": copy_id, "every_night": False}
            )
            content: Any = answer.content[0]
            return dict(json.loads(content.text))

    seen = asyncio.run(tools())
    assert seen["copies"][0]["every_night"] is True and seen["last_run"]["current"] == 1
    assert _list(service)["copies"][0]["every_night"] is False
