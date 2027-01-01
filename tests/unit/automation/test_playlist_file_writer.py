"""0.9.11: playlist files in a new order, through the page's operations and real files."""

from __future__ import annotations

import errno
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from time import perf_counter, time
from typing import Any

import pytest

from beatneat.application import playlist_file_writer, plex_nfo_transactions
from beatneat.application.activity_feed import read_activity
from beatneat.application.playlist_index import forget_playlist_indexes, playlist_index_for
from beatneat.application.playlist_recipe_files import PlaylistFilePlan, PlaylistFileTransactions
from beatneat.application.playlist_sources import _files_since
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.plex_nfo_repository import PlexNfoEventStore
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui.activity_labels import entry_words

ARRANGE = "library.playlists.arrange."
OLD = (
    b"#EXTM3U\r\n#EXTINF:10,One\r\nA/one.mp3\r\n#EXTINF:20,Two\r\nB/two.mp3\r\n"
    b"#EXTINF:10,One\r\nA/one.mp3\r\n#EXTINF:30,Three\r\nC/three.mp3\r\n"
)
# Without the second "one", which is all that Remove repeats does.
NEW = (
    b"#EXTM3U\r\n#EXTINF:10,One\r\nA/one.mp3\r\n#EXTINF:20,Two\r\nB/two.mp3\r\n"
    b"#EXTINF:30,Three\r\nC/three.mp3\r\n"
)


class Crash(BaseException):
    """The program ends here: nothing after it runs."""


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    forget_playlist_indexes()
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        opened.update_settings({"backup_directory": str(tmp_path / "Recovery")})
        with opened.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(tmp_path / "Music"), available=True)
        yield opened
    finally:
        opened.close()


@pytest.fixture
def drive(tmp_path: Path) -> Path:
    path = tmp_path / "Music" / "Drive.m3u8"
    path.parent.mkdir()
    path.write_bytes(OLD)
    return path


def _preview(service: AutomationService, path: Path, **about: Any) -> dict[str, Any]:
    playlist = {"playlist": f"file:{path}", **about}
    asked = {"playlists": [playlist], "remove_repeats": True, "include_order": True}
    row: dict[str, Any] = service.invoke(ARRANGE + "preview", asked)["playlists"][0]
    return row


def _apply(service: AutomationService, row: dict[str, Any]) -> dict[str, Any]:
    asked = {"confirmation_ids": [row["confirmation_id"]]}
    result: dict[str, Any] = service.invoke(ARRANGE + "execute", asked)["playlists"][0]
    return result


def _undo(service: AutomationService, change_id: str) -> dict[str, Any]:
    result: dict[str, Any] = service.invoke(ARRANGE + "undo", {"change_id": change_id})
    return result


def _changes(service: AutomationService) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = service.invoke(ARRANGE + "changes", {})["changes"]
    return rows


def _left_behind(path: Path) -> list[str]:
    return sorted(item.name for item in path.parent.iterdir() if item != path)


def test_playback_options_travel_together_and_undo_restores_every_line(
    service: AutomationService, drive: Path
) -> None:
    head = b"#EXTM3U\r\n"
    first = b"#EXTINF:1,Intro\r\n#EXTVLCOPT:start-time=0\r\nset.mp3\r\n"
    next_part = b"#EXTINF:1,Outro\r\n#EXTVLCOPT:start-time=10.5\r\nset.mp3\r\n"
    extra = b"#EXTVLCOPT:audio-track=2\r\n" + first
    original = head + first + next_part + extra + first
    drive.write_bytes(original)
    row = _preview(service, drive)
    assert row["leaves"] == 1 and drive.read_bytes() == original
    done = _apply(service, row)
    assert done["status"] == "applied"
    assert drive.read_bytes() == head + first + next_part + extra
    assert _undo(service, done["change_id"])["status"] == "undone"
    assert drive.read_bytes() == original


def test_import_arranges_a_new_m3u8_and_undo_only_takes_that_copy(
    service: AutomationService, drive: Path
) -> None:
    playlist = drive.with_suffix(".pls")
    original = b"[playlist]\nFile1=North.mp3\nFile2=South.mp3\nFile3=North.mp3\n"
    playlist.write_bytes(original)
    assert _preview(service, playlist)["status"] == "blocked"
    row = _preview(service, playlist, copy_name="Day")
    assert row["status"] == "ready"
    done = _apply(service, row)
    copy = drive.with_name("Day.m3u8")
    assert copy.read_text(encoding="utf-8").splitlines()[1:] == ["North.mp3", "South.mp3"]
    assert _undo(service, done["change_id"])["status"] == "undone"
    assert not copy.exists() and playlist.read_bytes() == original


def test_long_file_is_written_verified_and_undone(service: AutomationService, drive: Path) -> None:
    prefix = b"#EXTM3U\n" + (b"#" + b"x" * 900 + b"\n") * 2400
    original = prefix + b"North.mp3\nSouth.mp3\nNorth.mp3\n"
    drive.write_bytes(original)
    preview = _preview(service, drive)
    assert preview["status"] == "ready"
    done = _apply(service, preview)
    assert done["status"] == "applied" and drive.read_bytes() == prefix + b"North.mp3\nSouth.mp3\n"
    assert _undo(service, done["change_id"])["status"] == "undone"
    assert drive.read_bytes() == original


def test_every_page_survives_a_large_write_and_undo(
    service: AutomationService, drive: Path
) -> None:
    wanted = b"".join(f"Song {i}.mp3\n".encode() for i in range(99_999))
    original = wanted + b"Song 0.mp3\n"
    drive.write_bytes(original)
    preview = _preview(service, drive)
    assert preview["status"] == "ready" and preview["leaves"] == 1
    done = _apply(service, preview)
    assert done["status"] == "applied" and drive.read_bytes() == wanted
    assert _undo(service, done["change_id"])["status"] == "undone"
    assert drive.read_bytes() == original


def test_a_new_order_is_written_read_back_and_undone(
    service: AutomationService, drive: Path, tmp_path: Path
) -> None:
    row = _preview(service, drive)
    assert row["status"] == "ready" and row["method"] == "file" and row["leaves"] == 1
    assert "undo the new order first" in row["message"]
    assert drive.read_bytes() == OLD and _changes(service) == []

    done = _apply(service, row)
    assert done["status"] == "applied" and "compared every song" in done["message"]
    assert drive.read_bytes() == NEW and _left_behind(drive) == []
    assert done["entries"] == ["3", "5", "7"] and done["choices"] == ["undo"]
    assert done["change_id"] == row["confirmation_id"][:32]
    kept = tmp_path / "Recovery" / "playlist-files" / done["change_id"] / "original.m3u8"
    assert kept.read_bytes() == OLD
    [change] = _changes(service)
    assert (change["state"], change["playlist"]) == ("done", f"file:{drive}")
    # The saved rules' own list knows nothing about it.
    assert PlexPlaylistRecipes(service).file_recipes.changes(50) == []

    undone = _undo(service, done["change_id"])
    assert undone["status"] == "undone" and undone["entries"] == ["3", "5", "7", "9"]
    assert drive.read_bytes() == OLD and _left_behind(drive) == []
    assert _changes(service)[0]["state"] == "undone"
    # And it works again: the same preview gives the same file.
    assert _apply(service, _preview(service, drive))["status"] == "applied"
    assert drive.read_bytes() == NEW


def test_a_playlist_outside_the_known_folders_is_not_read_or_changed(
    service: AutomationService, drive: Path, tmp_path: Path
) -> None:
    other = tmp_path / "Other" / "Drive.m3u8"
    other.parent.mkdir()
    other.write_bytes(OLD)
    read = service.invoke("library.playlists.read", {"playlist": f"file:{other}"})
    assert read["blocked"]["code"] == "outside" and read["entries"] == []
    row = _preview(service, other)
    assert (row["status"], row["blocked"]["code"]) == ("blocked", "outside")
    assert row["confirmation_id"] is None and other.read_bytes() == OLD

    ready = _preview(service, drive)
    with service.session_factory.begin() as session:
        RootRepository(session).delete_root(drive.parent)
    late = _apply(service, ready)
    assert late["status"] == "refused" and "music folders" in late["message"]
    assert drive.read_bytes() == OLD and _changes(service) == []


def test_a_file_that_changed_is_left_alone(service: AutomationService, drive: Path) -> None:
    row = _preview(service, drive)
    drive.write_bytes(OLD + b"D/four.mp3\r\n")
    refused = _apply(service, row)
    assert refused["status"] == "refused" and "changed after" in refused["message"]
    assert drive.read_bytes() == OLD + b"D/four.mp3\r\n" and _changes(service) == []

    done = _apply(service, _preview(service, drive))
    drive.write_bytes(b"D/four.mp3\r\n")
    late = _undo(service, done["change_id"])
    assert late["status"] == "refused" and "Undo left it alone" in late["message"]
    assert drive.read_bytes() == b"D/four.mp3\r\n"


@pytest.mark.parametrize("undo", [False, True])
def test_a_full_disk_changes_nothing(
    service: AutomationService, drive: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    row = _preview(service, drive)
    change = _apply(service, row)["change_id"] if undo else ""

    def full(path: Path, _data: bytes, **_more: Any) -> Any:
        raise OSError(errno.ENOSPC, "No space left on device", str(path))

    monkeypatch.setattr(plex_nfo_transactions, "_write_new", full)
    result = _undo(service, change) if undo else _apply(service, row)
    monkeypatch.undo()
    # A write names the drive. An Undo has no size to tell, so it only says why it stopped.
    full_drive = (
        r"The disk is full\."
        if undo
        else r"(Drive [A-Z]:|The drive for the \w+ folder) is full\. .*Nothing changed\."
    )
    assert result["status"] == "refused" and re.match(full_drive, result["message"]), result
    assert drive.read_bytes() == (NEW if undo else OLD) and _left_behind(drive) == []
    if undo:
        assert result["choices"] == ["undo"]
        assert _undo(service, change)["status"] == "undone"
    else:
        assert _changes(service)[0]["state"] == "closed"
        assert _apply(service, _preview(service, drive))["status"] == "applied"


def _ends_at(monkeypatch: pytest.MonkeyPatch, place: int) -> Callable[[], int]:
    """The program ends just before the ``place``-th step that writes: a journal record, a copy,
    or a change of the playlist itself. Gives how many steps there were."""

    seen = {"steps": 0}

    def step(real: Callable[..., Any]) -> Callable[..., Any]:
        def run(*args: Any, **kwargs: Any) -> Any:
            if seen["steps"] == place:
                raise Crash
            seen["steps"] += 1
            return real(*args, **kwargs)

        return run

    monkeypatch.setattr(PlexNfoEventStore, "_insert", step(PlexNfoEventStore._insert))
    for name in ("_write_new", "_remove_verified_source", "_publish_without_replace"):
        monkeypatch.setattr(plex_nfo_transactions, name, step(getattr(plex_nfo_transactions, name)))
    return lambda: seen["steps"]


def _unrecorded_work_file(service: AutomationService, change: str) -> dict[Path, bytes]:
    """Only the gap between creating a file and recording its ID leaves an unproved copy."""
    events = PlaylistFileTransactions(service.session_factory).store.transaction(change)
    if not events or events[-1].phase not in {"INTENT_RECORDED", "UNDO_INTENT"}:
        return {}
    intent = events[-1]
    plan = PlaylistFilePlan.deserialize(intent.plan_document)
    if intent.phase == "UNDO_INTENT":
        path, expected = plex_nfo_transactions._undo_stage_path(plan, intent), OLD
    else:
        path, expected = plex_nfo_transactions._stage_path(plan, change, "stage"), NEW
    if not path.exists():
        return {}
    assert path.read_bytes() == expected
    return {path: expected}


def _check_work_files(drive: Path, unrecorded: dict[Path, bytes]) -> None:
    spare = [drive.with_name(name) for name in _left_behind(drive)]
    assert {item: item.read_bytes() for item in spare} == unrecorded
    for item in spare:
        item.unlink()


@pytest.mark.parametrize("undo", [False, True])
def test_wherever_the_program_ends_the_file_is_the_old_or_the_new_one(
    service: AutomationService, drive: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    sides = set()
    for place in range(30):
        drive.write_bytes(OLD)
        row = _preview(service, drive)
        change = row["confirmation_id"][:32]
        if undo:
            _apply(service, row)
        with monkeypatch.context() as patch:
            steps = _ends_at(patch, place)
            try:
                _undo(service, change) if undo else _apply(service, row)
                break
            except Crash:
                pass
        assert steps() == place
        # Until the next start, no other change can begin.
        known = {item["change_id"]: item for item in _changes(service)}
        if known.get(change, {"state": "done"})["state"] == "open":
            if drive.exists():
                block = _preview(service, drive)["blocked"]
                assert (block["code"], block["change_id"]) == ("open_change", change)
            assert known[change]["choices"] == ["continue"]
        unrecorded = _unrecorded_work_file(service, change)
        recover_media_transactions(service.session_factory)
        assert drive.read_bytes() in {OLD, NEW}
        _check_work_files(drive, unrecorded)
        after = {item["change_id"]: item for item in _changes(service)}.get(change)
        side = {None: OLD, "closed": OLD, "done": NEW, "undone": OLD}
        state = None if after is None else after["state"]
        assert drive.read_bytes() == side[state]
        sides.add(state)
    else:
        pytest.fail("The change never came to its end.")
    assert place >= 6 and sides == ({"done", "undone"} if undo else {None, "closed", "done"})


def test_continue_ends_a_change_that_stopped_without_a_new_start(
    service: AutomationService, drive: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _preview(service, drive)

    def crash(*_args: Any) -> None:
        raise Crash

    with monkeypatch.context() as patch, pytest.raises(Crash):
        patch.setattr(plex_nfo_transactions, "_publish_without_replace", crash)
        _apply(service, row)
    assert not drive.exists()  # the moment between the old file and the new one
    choice = {"change_id": row["confirmation_id"][:32], "choice": "continue"}
    settled = service.invoke(ARRANGE + "resolve", choice)
    assert settled["status"] == "kept" and drive.read_bytes() == OLD
    assert settled["entries"] == ["3", "5", "7", "9"] and settled["choices"] == []


THEIRS = b"mine.mp3\r\nB/two.mp3\r\nmine.mp3\r\n"


def _kept_copy(service: AutomationService, change: str) -> Path | None:
    """What Activity says about a change that ended because another program saved the file."""

    row = next(
        row
        for row in read_activity(service.session_factory).entries
        if row.key == f"playlist_file:{change}"
    )
    assert row.title == "Playlists · Drive.m3u8" and row.outcome == "done"
    assert "Saved by another program, so that version stays: Drive.m3u8" in row.detail
    assert "Playlist file written" not in row.detail and row.undo_operation is None
    (kept,) = row.description.kept
    assert kept.path.name == "Drive.m3u8"
    assert kept.backup is None or f"Old version: {kept.backup}" in row.detail
    assert entry_words(row) == (row.title, row.detail)  # the window says the same
    return kept.backup


def _can_be_arranged(service: AutomationService, drive: Path) -> None:
    assert drive.read_bytes() == THEIRS
    done = _apply(service, _preview(service, drive))
    assert done["status"] == "applied" and drive.read_bytes() == b"mine.mp3\r\nB/two.mp3\r\n"
    assert _undo(service, done["change_id"])["status"] == "undone"
    assert drive.read_bytes() == THEIRS


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("moment", ["_retire", "_publish"])
def test_a_version_that_another_program_saves_meanwhile_stays(
    service: AutomationService,
    drive: Path,
    monkeypatch: pytest.MonkeyPatch,
    moment: str,
    undo: bool,
) -> None:
    row = _preview(service, drive)
    change = row["confirmation_id"][:32]
    if undo:
        _apply(service, row)
    real = getattr(plex_nfo_transactions, moment)

    def meanwhile(*args: Any) -> None:
        if moment == "_publish" or args[0].identity.path == drive:
            drive.write_bytes(THEIRS)
        real(*args)

    with monkeypatch.context() as patch:
        patch.setattr(plex_nfo_transactions, moment, meanwhile)
        result = _undo(service, change) if undo else _apply(service, row)
    assert result["status"] == "refused" and result["choices"] == []
    assert "Another program saved Drive.m3u8 while BeatNeat was changing it" in result["message"]
    known = next(item for item in _changes(service) if item["change_id"] == change)
    assert known["state"] == "closed" and known["message"] == result["message"]
    kept = _kept_copy(service, change)
    assert kept is not None and kept.read_bytes() == OLD and str(kept) in result["message"]
    assert _left_behind(drive) == []
    _can_be_arranged(service, drive)


@pytest.mark.parametrize("earlier", [False, True], ids=["now", "left open by 0.9.10"])
@pytest.mark.parametrize("undo", [False, True])
def test_a_version_saved_after_the_program_ended_stays(
    service: AutomationService,
    drive: Path,
    monkeypatch: pytest.MonkeyPatch,
    undo: bool,
    earlier: bool,
) -> None:
    ended = 0
    for place in range(30):
        drive.write_bytes(OLD)
        row = _preview(service, drive)
        change = row["confirmation_id"][:32]
        if undo:
            _apply(service, row)
        with monkeypatch.context() as patch:
            _ends_at(patch, place)
            try:
                _undo(service, change) if undo else _apply(service, row)
                break
            except Crash:
                pass
        unrecorded = _unrecorded_work_file(service, change)
        drive.write_bytes(THEIRS)
        if earlier:
            with monkeypatch.context() as patch:
                patch.setattr(PlaylistFileTransactions, "_other_version", lambda *_args: None)
                recover_media_transactions(service.session_factory)
            known = {item["change_id"]: item for item in _changes(service)}
            if known.get(change, {"state": "done"})["state"] == "open":
                assert known[change]["choices"] == []
                assert _preview(service, drive)["blocked"]["code"] == "open_change"
        recover_media_transactions(service.session_factory)
        head = PlaylistFileTransactions(service.session_factory).store.transaction(change)[-1:]
        if head and head[0].phase not in {"PREVIEWED", "COMMITTED"}:
            ended += 1
            kept = _kept_copy(service, change)
            assert kept is None or kept.read_bytes() == OLD
        _check_work_files(drive, unrecorded)
        _can_be_arranged(service, drive)
    else:
        pytest.fail("The change never came to its end.")
    assert ended >= 5


@pytest.mark.parametrize("why", ["gone", "backup"])
def test_a_change_that_stopped_for_another_reason_stays_open(
    service: AutomationService, drive: Path, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    row = _preview(service, drive)
    change = row["confirmation_id"][:32]
    if why == "gone":
        _apply(service, row)
    with monkeypatch.context() as patch, pytest.raises(Crash):
        name = "_remove_verified_source" if why == "gone" else "_publish_without_replace"
        real = getattr(plex_nfo_transactions, name)

        def crash(*args: Any, **kwargs: Any) -> None:
            if why == "gone":
                real(*args, **kwargs)
            raise Crash

        patch.setattr(plex_nfo_transactions, name, crash)
        _undo(service, change) if why == "gone" else _apply(service, row)
    if why == "backup":
        plan = PlaylistFileTransactions(service.session_factory).store.transaction(change)[0]
        copy = PlaylistFilePlan.deserialize(plan.plan_document).backup_path(change, "original")
        copy.write_bytes(b"damaged")
        drive.write_bytes(THEIRS)
    else:
        for spare in _left_behind(drive):
            drive.with_name(spare).unlink()
    for _start in range(2):
        recover_media_transactions(service.session_factory)
        known = next(item for item in _changes(service) if item["change_id"] == change)
        assert known["state"] == "open" and known["choices"] == []
        assert "can't prove which version" in known["message"]
    if why == "backup":
        block = _preview(service, drive)["blocked"]
        assert block["code"] == "open_change" and block["copy"]
        done = _apply(service, _preview(service, drive, copy_name="Drive 2"))
        assert done["status"] == "applied" and drive.read_bytes() == THEIRS


def test_an_ordinary_copy_leaves_the_file_and_undo_removes_it(
    service: AutomationService, drive: Path
) -> None:
    row = _preview(service, drive, copy_name="Drive, no repeats")
    assert row["status"] == "ready" and row["method"] == "new"
    copy = drive.with_name("Drive, no repeats.m3u8")
    done = _apply(service, row)
    assert done["status"] == "applied" and done["copy_name"] == "Drive, no repeats"
    assert copy.read_bytes() == NEW and drive.read_bytes() == OLD
    taken = _preview(service, drive, copy_name="Drive, no repeats")["blocked"]
    assert taken["code"] == "name_taken"
    for name in ("a/b", "a\\b", "what?", "CON", ".hidden"):
        assert _preview(service, drive, copy_name=name)["blocked"]["code"] == "bad_name"
    assert _undo(service, done["change_id"])["status"] == "undone" and not copy.exists()
    assert drive.read_bytes() == OLD


def test_a_new_playlist_is_in_the_list_before_the_next_check_finds_it(
    service: AutomationService, drive: Path
) -> None:
    index = playlist_index_for(service.session_factory)
    index.refresh([ScanRoot(drive.parent)])

    def listed() -> list[str]:
        rows = service.invoke("library.playlists.list", {})["playlists"]
        return [row["name"] for row in rows if row["program"] == "file"]

    made = _apply(service, _preview(service, drive, copy_name="Party"))
    assert made["status"] == "applied" and listed() == ["Drive", "Party"]
    index.refresh([ScanRoot(drive.parent)])
    assert listed() == ["Drive", "Party"]  # once, also when the check knows it
    assert _undo(service, made["change_id"])["status"] == "undone"
    assert listed() == ["Drive"]
    # A later check knows better: someone may have deleted the file by then.
    assert _apply(service, _preview(service, drive, copy_name="Dance"))["status"] == "applied"
    assert "Dance" in listed()
    assert _files_since(service.session_factory, int(time() + 5) * 1_000_000_000) == ({}, set())


def test_what_cannot_be_written_says_so_in_the_preview(
    service: AutomationService, drive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def code() -> str:
        return str(_preview(service, drive)["blocked"]["code"])

    drive.write_bytes(b"smb://me:secret@nas/a.mp3\na.mp3\na.mp3\n")
    row = _preview(service, drive)
    assert row["blocked"]["code"] == "password" and "secret" not in str(row)
    drive.write_bytes(OLD)
    monkeypatch.setattr(playlist_file_writer, "MAX_PLAYLIST_FILE_BYTES", 40)
    assert code() == "too_big"
    monkeypatch.undo()
    service.update_settings({"backup_directory": str(drive.parent / "Recovery")})
    assert code() == "recovery_inside"
    service.update_settings({"backup_directory": None})
    assert code() == "no_recovery_folder"
    assert drive.read_bytes() == OLD and _left_behind(drive) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"x.mp3\nx.mp3\n", b"x.mp3\n\n\n"),
        (b"x\r\nx", b"x" + b"\r\n" * 4),
        (b"xy.mp3\nxy.mp3", None),
    ],
)
def test_one_song_with_a_short_name_can_stay(
    service: AutomationService, drive: Path, old: bytes, new: bytes | None
) -> None:
    drive.write_bytes(old)
    row = _preview(service, drive)
    assert (row["status"], row["blocked"]) == ("ready", None)
    done = _apply(service, row)
    assert done["status"] == "applied" and len(done["entries"]) == 1
    kept = drive.read_bytes()
    assert kept == (new or b"xy.mp3\n\n")
    assert _undo(service, done["change_id"])["status"] == "undone" and drive.read_bytes() == old
    # A file that is shorter than the journal's own limit has a preview too.
    drive.write_bytes(b"x\nx\ny\n")
    short = _apply(service, _preview(service, drive))
    assert short["status"] == "applied" and drive.read_bytes() == b"x\ny\n" + b"\n" * 4
    assert _undo(service, short["change_id"])["status"] == "undone"


def test_bytes_that_lose_a_song_are_not_written(
    service: AutomationService, drive: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def loses(*_asked: Any) -> bytes:
        return NEW.replace(b"C/three.mp3\r\n", b"")

    monkeypatch.setattr(playlist_file_writer, "reorder_playlist", loses)
    row = _preview(service, drive)
    assert row["status"] == "blocked" and "other files" in row["blocked"]["reason"]
    assert drive.read_bytes() == OLD and _changes(service) == []


def test_ten_thousand_songs_take_seconds(service: AutomationService, drive: Path) -> None:
    lines = [f"#EXTINF:200,Song {n}\nArtist {n % 90}/Album/{n:05}.mp3\n" for n in range(10_000)]
    drive.write_bytes(("#EXTM3U\n" + "".join(lines)).encode())
    asked = {"playlists": [f"file:{drive}"], "shuffle": True, "seed": 3}
    begun = perf_counter()
    row = service.invoke(ARRANGE + "preview", asked)["playlists"][0]
    done = _apply(service, row)
    assert done["status"] == "applied" and len(done["entries"]) == 10_000
    wrote = perf_counter() - begun
    before = ("#EXTM3U\n" + "".join(lines)).encode().splitlines()
    assert sorted(drive.read_bytes().splitlines()) == sorted(before)
    print(f"10,000 songs: {wrote:.1f} s")
    assert wrote < 60
