"""What Undo takes back of the songs that BeatNeat added to a playlist. Invented servers only."""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_playlist_additions import Program, Stop, confirm, run, songs
from tests.unit.automation.test_playlist_additions import programs as programs
from tests.unit.automation.test_playlist_additions_late import Rebuilt
from tests.unit.automation.test_playlist_export_operations import service as service

from beatneat.application import playlist_additions
from beatneat.application.playlist_additions import moved
from beatneat.automation.service import AutomationService
from beatneat.db.playlist_additions import Additions
from beatneat.ui import messages_playlist_additions as words


@pytest.mark.parametrize(
    ("now", "found"),
    [
        ("abcXYZ", ""),
        ("aXZ", ""),  # some went away
        ("a1bX2YcZ".replace("c", ""), ""),  # new ones between the others
        ("XabcYZ", "X"),
        ("bcXYZa", "a"),  # somebody moved an old song to the end, and no added one
        ("abcYXZ", "XY"),  # nobody can say which of the two was moved
        ("ZYXcba", "abcXYZ"),
        ("", ""),
    ],
)
def test_which_entries_somebody_moved(now: str, found: str) -> None:
    assert moved(list("abcXYZ"), list(now)) == set(found)


def test_many_entries_are_compared_quickly() -> None:
    saved = [str(n) for n in range(100_000)]
    now = [*saved[1:50_000], "new", *saved[60_000:], saved[0]]
    assert moved(saved, now) == {"0"}


def added(service: AutomationService, tmp_path: Path, *names: int, **more: Any) -> dict[str, Any]:
    args = {**songs(tmp_path), "paths": [str(tmp_path / f"{n}.flac") for n in names], **more}
    result = confirm(service, run(service, "preview", **args))
    assert result["status"] == "added"
    return result


def test_undo_leaves_what_somebody_moved_or_took_out(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    server = programs["plex"]
    server.entries = [(f"old{n}", str(90 + n)) for n in range(3)]
    result = added(service, tmp_path, 3, 4, 5, 6)
    entry = {item: (key, item) for key, item in server.entries}
    # 4 is the first song now, 5 is gone, and somebody added 7 between the others.
    server.entries = [entry["4"], *server.entries[:3], entry["3"], ("theirs", "7"), entry["6"]]
    preview = run(service, "undo.preview", addition_id=result["addition_id"])
    assert preview["remove"] == 2
    assert preview["moved_paths"] == [str(tmp_path / "4.flac")]
    assert preview["gone_paths"] == [str(tmp_path / "5.flac")]
    answer = confirm(service, preview, True)
    assert (answer["status"], answer["taken_back"]) == ("undone", 2)
    assert answer["moved_paths"] == [str(tmp_path / "4.flac")]
    assert answer["gone_paths"] == [str(tmp_path / "5.flac")]
    assert [item for _, item in server.entries] == ["4", "90", "91", "92", "7"]


def test_nothing_is_written_when_none_of_the_songs_can_go_back(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    server = programs["plex"]
    result = added(service, tmp_path, 3)
    server.entries = server.entries[:1]
    preview = run(service, "undo.preview", addition_id=result["addition_id"])
    assert preview["status"] == "unchanged" and "confirmation_id" not in preview
    assert preview["message"] == words.ADD_NONE_LEFT()
    assert preview["gone_paths"] == [str(tmp_path / "3.flac")]


def test_a_second_undo_says_that_the_songs_are_back(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    result = added(service, tmp_path, 3, 4)
    undo = dict(addition_id=result["addition_id"])
    assert confirm(service, run(service, "undo.preview", **undo), True)["status"] == "undone"
    again = run(service, "undo.preview", **undo)
    assert again == {"status": "undone", "message": words.ADD_UNDONE()}


def test_an_undo_that_stopped_is_finished_by_the_next_one(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    server = programs["plex"]
    result = added(service, tmp_path, 3, 4)
    undo = dict(addition_id=result["addition_id"])
    preview = run(service, "undo.preview", **undo)
    server.stop = "undo"
    with pytest.raises(Stop):
        confirm(service, preview, True)
    server.stop = ""
    # Plex takes one entry at a time, so the stop left the second song. Nobody else took the first.
    assert [item for _entry, item in server.entries] == ["2", "4"]
    again = run(service, "undo.preview", **undo)
    assert (again["status"], again["remove"], again["gone_paths"]) == ("ready", 1, [])
    answer = confirm(service, again, True)
    assert (answer["status"], answer["taken_back"]) == ("undone", 2)
    assert server.entries == [("old", "2")]


def test_an_undo_that_only_lost_its_answer_is_only_looked_at(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    server = programs["plex"]
    result = added(service, tmp_path, 3)
    undo = dict(addition_id=result["addition_id"])
    preview = run(service, "undo.preview", **undo)
    server.stop = "undo"
    with pytest.raises(Stop):
        confirm(service, preview, True)
    server.stop = ""
    again = run(service, "undo.preview", **undo)
    assert (again["status"], again["remove"]) == ("ready", 0)
    assert confirm(service, again, True) == {"status": "undone", "message": words.ADD_UNDONE()}
    assert run(service, "undo.preview", **undo)["status"] == "undone"


@pytest.mark.parametrize("left", [0, 1])
def test_jriver_gets_its_songs_back_without_a_restart(
    service: AutomationService,
    tmp_path: Path,
    programs: dict[str, Program],
    monkeypatch: pytest.MonkeyPatch,
    left: int,
) -> None:
    server = programs["jriver"] = Rebuilt("jriver")
    server.entries = [("", "90"), ("", "91")]
    result = added(service, tmp_path, 3, 4, program="jriver")
    undo = dict(addition_id=result["addition_id"])
    preview = run(service, "undo.preview", **undo)
    remove = server.remove

    def cut(_key: str, _entries: list[tuple[str, str]]) -> None:
        server.entries = server.entries[:left]
        raise TimeoutError

    monkeypatch.setattr(server, "remove", cut)
    stopped = confirm(service, preview, True)
    assert (stopped["status"], stopped["message"]) == ("pending", words.ADD_UNDO_LATE())
    monkeypatch.setattr(server, "remove", remove)
    # JRiver can still fill the playlist. Songs sent now could be there twice.
    waits = run(service, "undo.preview", **undo)
    assert waits == {"status": "pending", "message": words.ADD_UNDO_LATE()}
    monkeypatch.setattr(playlist_additions, "LATE", 0)
    more = run(service, "preview", program="jriver", playlist_id="1", paths=["C:/7.flac"])
    assert more == {"status": "blocked", "message": words.ADD_UNDO_SHORT()}
    again = run(service, "undo.preview", **undo)
    assert (again["status"], again["restore"]) == ("ready", 2 - left)
    answer = confirm(service, again, True)
    assert (answer["status"], answer["taken_back"]) == ("undone", 2)
    assert [item for _entry, item in server.entries] == ["90", "91"]


def test_a_preview_leaves_the_unfinished_undo_of_another_program_alone(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    server = programs["plex"]
    result = added(service, tmp_path, 3, 4)
    undo = dict(addition_id=result["addition_id"])
    preview = run(service, "undo.preview", **undo)
    server.stop = "undo"
    with pytest.raises(Stop):
        confirm(service, preview, True)
    server.stop = ""
    run(service, "undo.preview", **undo)
    assert Additions(service.session_factory).undos(result["addition_id"])[0][2] is None


def test_a_playlist_that_went_away_or_has_another_name_is_named(
    service: AutomationService,
    tmp_path: Path,
    programs: dict[str, Program],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.application.playlist_additions import Target

    result = added(service, tmp_path, 3)
    for rows in ([], [Target("1", "Other", 2)]):
        monkeypatch.setattr(programs["plex"], "playlists", lambda rows=rows: rows)
        answer = run(service, "undo.preview", addition_id=result["addition_id"])
        assert answer == {"status": "changed", "message": words.ADD_UNDO_GONE()}
    assert len(programs["plex"].entries) == 2


def test_a_server_that_is_off_loses_no_undo(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    server = programs["plex"]
    result = added(service, tmp_path, 3)
    undo = dict(addition_id=result["addition_id"])
    server.stop = "offline"
    assert run(service, "undo.preview", **undo)["status"] == "unavailable"
    server.stop = ""
    ready = run(service, "undo.preview", **undo)
    server.stop = "offline"
    assert confirm(service, ready, True)["status"] == "unavailable"
    server.stop = ""
    assert confirm(service, run(service, "undo.preview", **undo), True)["status"] == "undone"


def test_a_file_that_somebody_changed_stays(service: AutomationService, tmp_path: Path) -> None:
    folder = tmp_path / "Music"
    folder.mkdir(exist_ok=True)
    for name in ("1", "2"):
        (folder / f"{name}.flac").write_bytes(b"song")
    args = dict(program="file", folder=str(folder), name="Set")
    paths = [str(folder / f"{name}.flac") for name in ("1", "2")]
    result = confirm(service, run(service, "preview", **args, paths=paths))
    undo = dict(addition_id=result["addition_id"])
    target = folder / "Set.m3u8"
    written = target.read_bytes()
    target.write_bytes(b"#EXTM3U\n2.flac\n")
    answer = run(service, "undo.preview", **undo)
    assert answer["status"] == "blocked" and answer["message"] == words.ADD_OTHER()
    assert target.read_bytes() == b"#EXTM3U\n2.flac\n"
    target.write_bytes(written)
    # The Playlists page can undo this change of the file, too.
    service.invoke("plex.playlists.recipes.undo", {"change_id": result["addition_id"]})
    assert not target.exists()
    again = run(service, "undo.preview", **undo)
    assert again == {"status": "undone", "message": words.ADD_UNDONE()}


def test_a_song_that_the_program_leaves_out_does_not_cost_the_undo_of_the_others(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    """The song left the program's library after the preview. The others arrived, in their order."""

    server = programs["plex"]
    append = server.append
    server.append = lambda key, items: append(key, [i for i in items if i != "4"])  # type: ignore[method-assign]
    paths = [str(tmp_path / f"{n}.flac") for n in ("3", "4", "5", "6")]
    added = confirm(service, run(service, "preview", program="plex", playlist_id="1", paths=paths))
    assert (added["status"], added["added"]) == ("partial", 3)
    assert added["message"] == "1 song didn't arrive"
    # Somebody else's song after ours is not ours.
    server.entries.append(("later", "9"))
    [row] = service.invoke("history.activity", {})["entries"]
    lines = service.invoke("history.activity.detail", {"key": row["key"]})["tracks"]
    assert [line["detail"] for line in lines] == ["Added", "Didn't arrive", "Added", "Added"]
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    assert undo["remove"] == 3
    assert confirm(service, undo, True)["status"] == "undone"
    assert [item for _entry, item in server.entries] == ["2", "9"]
