"""0.9.10: a playlist changes while a song that it names is removed. The answer is true at once,
no hidden file stays, and nothing holds the next change of that playlist back."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from tests.unit.automation.repair_bench import Stopped
from tests.unit.automation.test_v0798a_duplicate_user_data import _mp3

from beatneat.application import playlist_file_transactions as transactions
from beatneat.application import playlist_turns, removal_playlists
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.playlist_file_updates import plan_playlist_contents
from beatneat.application.plex_nfo_planning import read_sidecar_file
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.api import create_api_app
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

SAVED = "# saved by another program\n"


class Library:
    def __init__(self, tmp_path: Path, songs: int) -> None:
        self.music = tmp_path / "Music"
        self.songs = [
            _mp3(self.music / "Low Tide" / f"{number:02}.mp3") for number in range(1, songs + 1)
        ]
        self.lists = [self.music / "Evening.m3u8", self.music / "Night.m3u8"]
        for each in self.lists:
            lines = "".join(f"Low Tide/{song.name}\n" for song in self.songs)
            each.write_text("#EXTM3U\n" + lines, encoding="utf-8", newline="\n")
        self.service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
        self.service.update_settings({"backup_directory": str(tmp_path / "backups")})
        self.service.add_root(self.music)
        self.service.scan(roots=[self.music])

    def confirmed(self, *songs: Path) -> dict[str, Any]:
        paths = [str(song) for song in songs]
        preview = self.service.invoke("library.delete.preview", {"paths": paths})
        return {"paths": paths, "confirmation_id": preview["confirmation_id"]}

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        result = self.service.invoke("library.delete.execute", arguments)
        assert isinstance(result, dict)
        return result

    def remove(self, *songs: Path) -> dict[str, Any]:
        return self.execute(self.confirmed(*songs))

    def restore(self, result: dict[str, Any]) -> dict[str, Any]:
        given = {"run_ids": [result["run_id"]]}
        preview = self.service.invoke("library.recovery.restore.preview", given)
        restored = self.service.invoke(
            "library.recovery.restore.execute",
            {**given, "confirmation_id": preview["confirmation_id"]},
        )
        assert isinstance(restored, dict)
        return restored

    def files(self) -> dict[str, bytes]:
        return {
            path.relative_to(self.music).as_posix(): path.read_bytes()
            for path in self.music.rglob("*")
            if path.is_file()
        }

    def named(self, playlist: Path) -> list[str]:
        lines = playlist.read_text(encoding="utf-8").splitlines()
        return [line.removeprefix("Low Tide/") for line in lines if not line.startswith("#")]

    def require_settled(self) -> None:
        """No song and no playlist waits, no hidden file stays, and every line has its song."""

        assert (
            DuplicateRecoveryEventStore(self.service.session_factory).pending_playlist_changes()
            == ()
        )
        assert [name for name in self.files() if name.rpartition("/")[2].startswith(".")] == []
        there = [song.name for song in self.songs if song.exists()]
        assert [self.named(each) for each in self.lists] == [there, there]


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Library]:
    made = Library(tmp_path, 4)
    try:
        yield made
    finally:
        made.service.close()


def at_once(*calls: Callable[[], Any]) -> list[Any]:
    gate = threading.Barrier(len(calls))
    answers: list[Any] = [None] * len(calls)

    def run(place: int, call: Callable[[], Any]) -> None:
        gate.wait()
        try:
            answers[place] = call()
        except Exception as error:
            answers[place] = error

    threads = [threading.Thread(target=run, args=each) for each in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return answers


def saved_meanwhile(
    monkeypatch: pytest.MonkeyPatch, change: Callable[[], object], *, times: int = 1
) -> None:
    """Another program saves a playlist after the song left its folder."""

    publish, left = removal_playlists.publish_removal_playlists, [times]

    def late(*given: Any) -> None:
        if left[0]:
            left[0] -= 1
            change()
        publish(*given)

    monkeypatch.setattr(removal_playlists, "publish_removal_playlists", late)


def append_to(playlist: Path) -> None:
    playlist.write_bytes(playlist.read_bytes() + SAVED.encode())


# -- two changes of BeatNeat at once --------------------------------------------------------------


@pytest.mark.allow_loopback  # the server's own app in this process, no network
@pytest.mark.parametrize("through", ["service", "server"])
def test_two_removals_at_once_both_change_the_playlist(library: Library, through: str) -> None:
    before = library.files()
    given = [library.confirmed(song) for song in library.songs[:2]]
    if through == "service":
        answers = at_once(*(lambda each=each: library.execute(each) for each in given))
    else:
        app = create_api_app(library.service, api_token="x" * 64)
        with TestClient(app, base_url="http://127.0.0.1:8765") as client:

            def ask(arguments: dict[str, Any]) -> Any:
                return client.post(
                    "/v1/operations/library.delete.execute",
                    headers={"Authorization": "Bearer " + "x" * 64},
                    json={"arguments": arguments},
                )

            replies = at_once(*(lambda each=each: ask(each) for each in given))
        assert [reply.status_code for reply in replies] == [200, 200]
        answers = [reply.json().get("result") or reply.json() for reply in replies]
    assert [(answer["completed_count"], answer["failed"]) for answer in answers] == [(1, [])] * 2
    assert not any("playlists_left" in answer["completed"][0] for answer in answers)
    assert not any(song.exists() for song in library.songs[:2])
    library.require_settled()
    for answer in answers:
        assert library.restore(answer)["failed"] == []
    assert library.files() == before


def test_a_removal_confirmed_before_another_one_still_runs(library: Library) -> None:
    before = library.files()
    first, second = (library.confirmed(song) for song in library.songs[:2])
    results = [library.execute(first), library.execute(second)]
    assert [result["completed_count"] for result in results] == [1, 1]
    library.require_settled()
    # The Undo of one is BeatNeat's own step, too.
    third = library.confirmed(library.songs[2])
    assert library.restore(results[1])["failed"] == []
    results.append(library.execute(third))
    library.require_settled()
    for result in (results[2], results[0]):
        assert library.restore(result)["failed"] == []
    assert library.files() == before


def test_a_confirmation_ends_when_another_program_saves_the_playlist(library: Library) -> None:
    first, second = (library.confirmed(song) for song in library.songs[:2])
    library.execute(first)
    append_to(library.lists[1])
    before = library.files()
    with pytest.raises(ValueError, match="does not match the current exact preview"):
        library.execute(second)
    assert library.files() == before


@pytest.mark.parametrize("first", ["removal", "rename"])
def test_a_removal_and_a_rename_at_once_leave_no_dead_line(library: Library, first: str) -> None:
    library.service.update_settings({"naming_template": "{artist}/{title}.mp3"})
    paths = [library.songs[1]]
    plan = library.service.preview_filename_rename(paths)
    assert plan["confirmation_id"]
    given = library.confirmed(library.songs[0])

    def rename() -> Any:
        return library.service.execute_filename_rename(
            paths, confirmation_id=plan["confirmation_id"]
        )

    calls = [lambda: library.execute(given), rename]
    answers = at_once(*(calls if first == "removal" else reversed(calls)))
    removed, renamed = answers if first == "removal" else reversed(answers)
    gone = isinstance(removed, dict) and removed["completed_count"] == 1
    assert library.songs[0].exists() is not gone
    assert library.songs[1].exists() is isinstance(renamed, Exception)
    for playlist in library.lists:
        lines = playlist.read_text(encoding="utf-8").splitlines()[1:]
        assert all((library.music / line).is_file() for line in lines)
        assert len(lines) == 4 - gone
    assert [name for name in library.files() if name.rpartition("/")[2].startswith(".")] == []


# -- another program saves the playlist in that moment --------------------------------------------


@pytest.mark.parametrize("how", ["longer", "shorter", "same size"])
def test_a_playlist_that_another_program_saves_meanwhile_stays_and_is_named(
    library: Library, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    song, next_song = library.songs[:2]
    evening, night = library.lists
    old = evening.read_bytes()
    theirs = {
        "longer": old + SAVED.encode(),
        "shorter": old.replace(b"Low Tide/04.mp3\n", b""),
        "same size": old.replace(b"#EXTM3U", b"#extm3u"),
    }[how]
    given = library.confirmed(song)
    with monkeypatch.context() as patch:
        saved_meanwhile(patch, lambda: evening.write_bytes(theirs))
        result = library.execute(given)
    assert result["failed"] == [] and result["completed_count"] == 1
    [left] = result["completed"][0]["playlists_left"]
    assert (left["path"], left["code"]) == (str(evening), "playlist_changed")
    assert "take that line out in the program that saved the playlist" in left["message"]
    assert not song.exists() and evening.read_bytes() == theirs
    assert song.name not in library.named(night)
    store = DuplicateRecoveryEventStore(library.service.session_factory)
    assert store.pending_playlist_changes() == ()
    assert [name for name in library.files() if name.rpartition("/")[2].startswith(".")] == []
    entries = library.service.invoke("history.activity", {"limit": 9})["entries"]
    [row] = [entry for entry in entries if entry["journal"] != "scan"]
    assert row["operation_ids"] == [result["completed"][0]["operation_id"]]
    attention = library.service.invoke("history.recovery_attention", {"limit": 9})
    assert attention["count"] == 0
    # The next change of that playlist is not held back, and the Undo leaves it too.
    assert library.remove(next_song)["completed_count"] == 1
    assert next_song.name not in library.named(evening)
    before = evening.read_bytes()
    restored = library.restore(result)
    assert restored["failed"] == [] and song.exists() and evening.read_bytes() == before
    assert song.name in library.named(night)


def test_the_next_song_of_that_run_stays_and_the_rest_goes_on(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    evening = library.lists[0]
    given = library.confirmed(*library.songs[:2])
    with monkeypatch.context() as patch:
        saved_meanwhile(patch, lambda: append_to(evening))
        result = library.execute(given)
    assert result["completed_count"] == 1 and "remaining" not in result
    [failed] = result["failed"]
    assert failed["path"] == str(library.songs[1]) and "changed after preview" in failed["message"]
    assert library.songs[1].exists()
    assert library.remove(library.songs[1])["completed_count"] == 1


def test_a_playlist_in_use_is_finished_before_its_next_change(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = library.files()
    given = library.confirmed(*library.songs[:2])
    monkeypatch.setattr(removal_playlists, "_FINISH_PAUSES", (0.0, 0.0))

    def in_use(*_given: Any, **_options: Any) -> None:
        raise PermissionError(13, "in use")

    with monkeypatch.context() as patch:
        patch.setattr(transactions, "_retire", in_use)
        result = library.execute(given)
    [failed] = result["failed"]
    assert "is in the recovery folder now" in failed["message"]
    assert "Evening.m3u8" in failed["message"] and "because it was in use" in failed["message"]
    assert result["remaining"] == [str(library.songs[1])]
    assert not library.songs[0].exists() and library.songs[1].exists()
    # No new start in between.
    later = library.remove(library.songs[1])
    assert later["completed_count"] == 1
    library.require_settled()
    assert library.restore(later)["failed"] == []
    assert library.restore(result)["failed"] == []
    assert library.files() == before


def test_a_single_duplicate_says_the_same(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.unit.automation.test_v0798a_duplicate_user_data import make_library

    for made in make_library(tmp_path, monkeypatch):
        playlist = made.music / "Mix.m3u8"
        playlist.write_bytes(b"#EXTM3U\nDevice Copies/iPod-1/High Hopes.mp3\n")
        with monkeypatch.context() as patch:
            saved_meanwhile(patch, lambda playlist=playlist: append_to(playlist))
            result = made.remove()
        [removed] = [copy for group in result["groups"] for copy in group["removed"]]
        assert not made.removed.exists()
        assert [left["path"] for left in removed["playlists_left"]] == [str(playlist)]
        assert not list(made.music.rglob("*.part"))


# -- the turn -------------------------------------------------------------------------------------


def test_a_change_waits_for_its_turn_only_so_long(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(playlist_turns, "TURN_SECONDS", 0.05)
    loose = _mp3(library.music / "Loose.mp3")
    library.service.scan(selected_files=[loose])
    given, free = library.confirmed(library.songs[0]), library.confirmed(loose)
    before = library.files()
    held, done = threading.Event(), threading.Event()

    def other() -> None:
        with playlist_turns.playlist_turn():
            held.set()
            done.wait(60)

    thread = threading.Thread(target=other)
    thread.start()
    try:
        assert held.wait(10)
        with pytest.raises(ValueError, match="Another change of your playlists is still running"):
            library.execute(given)
        assert library.files() == before
        # No playlist names this song, so it needs no turn.
        assert library.execute(free)["completed_count"] == 1
    finally:
        done.set()
        thread.join()
    assert library.execute(given)["completed_count"] == 1


@pytest.mark.parametrize("theirs", [b"one.mp3\ntwo.mp3\nmore.mp3\n", b"ONE.mp3\ntwo.mp3\n", b"x\n"])
def test_a_playlist_saved_before_its_change_is_said_to_have_changed(
    tmp_path: Path, theirs: bytes
) -> None:
    playlist = tmp_path / "Mix.m3u8"
    playlist.write_bytes(b"one.mp3\ntwo.mp3\n")
    snapshot, data = read_sidecar_file(playlist, maximum_bytes=100)
    changes: dict[Path, Path | None] = {tmp_path / "one.mp3": None}
    edit = plan_playlist_contents(tmp_path, snapshot, data, changes, form=None)
    assert edit is not None
    [swap] = transactions.prepare_playlist_swaps(
        (edit,), changes, tmp_path / "backup", "a" * 32, undo=False
    )
    playlist.write_bytes(theirs)
    with pytest.raises(CompanionFileError, match="playlist changed before publication"):
        transactions.publish_playlist_swap(swap, "a" * 32)
    assert playlist.read_bytes() == theirs


# -- stopped at every step ------------------------------------------------------------------------

_STEPS: Sequence[tuple[Any, str]] = (
    (DuplicateRecoveryEventStore, "append"),
    (DuplicateRecoveryEventStore, "prepare_playlists"),
    (transactions, "_write_new"),
    (transactions, "_retire"),
    (transactions, "_publish_and_verify"),
    (transactions, "_discard_exact_stage"),
)


def _stop_at(patch: pytest.MonkeyPatch, step: int) -> list[int]:
    """Stop before the first half of the numbers' calls, or after one."""

    seen = [0]
    for owner, name in _STEPS:
        real = getattr(owner, name)

        def stops(*given: Any, _real: Any = real, **options: Any) -> Any:
            seen[0] += 1
            if seen[0] * 2 - 1 == step:
                raise Stopped
            answer = _real(*given, **options)
            if seen[0] * 2 == step:
                raise Stopped
            return answer

        patch.setattr(owner, name, stops)
    return seen


@pytest.mark.parametrize("saved", [False, True], ids=["alone", "saved by another program"])
def test_a_removal_stopped_at_any_step_is_settled_by_the_next_start(
    tmp_path: Path, saved: bool
) -> None:
    library = Library(tmp_path, 40)
    evening, night = library.lists
    stops = 0
    try:
        for step, song in enumerate(library.songs, 1):
            with pytest.MonkeyPatch.context() as patch:
                given = library.confirmed(song)
                if saved:
                    saved_meanwhile(patch, lambda: append_to(evening))
                _stop_at(patch, step)
                try:
                    library.execute(given)
                except Stopped:
                    stops += 1
                else:
                    break
            recover_media_transactions(library.service.session_factory)
            there = [each.name for each in library.songs if each.exists()]
            assert library.named(night) == there, step
            if saved and song.name in library.named(evening) and not song.exists():
                # Their version stays. Take the line out, as the answer says.
                line = f"Low Tide/{song.name}\n".encode()
                evening.write_bytes(evening.read_bytes().replace(line, b""))
            library.require_settled()
        assert stops >= (15 if saved else 20)
    finally:
        library.service.close()
