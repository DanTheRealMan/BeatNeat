"""Undo of a repair puts the original where the song is now, or says why not and where the backup
is. One confirmation is one execution, and one Undo of several at once wins."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation import repair_bench
from tests.unit.automation.repair_bench import Bench, Stopped, beatneat_moves

from beatneat.application import duplicate_recycle
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation import media_repairs

fingerprints = support.fingerprints


@pytest.fixture(params=repair_bench.KINDS)
def bench(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Bench]:
    with repair_bench.opened(str(request.param), tmp_path, monkeypatch) as made:
        yield made


def _done(bench: Bench) -> Path:
    """Repair the song; returns where its original is kept."""

    outcome = bench.repair()
    assert outcome["state"] in {"REPAIRED", "CONVERTED"}, outcome
    assert bench.song.read_bytes() != bench.original
    return Path(str(outcome["recovery_path"]))


# -- the song has moved ----------------------------------------------------------------------------


def test_undo_follows_a_song_that_beatneat_renamed(bench: Bench) -> None:
    _done(bench)
    track = support.record(bench.service, bench.song).id
    moved = beatneat_moves(bench, "Renamed.mp3")
    result = bench.undo()
    assert result["state"] == "UNDONE", result
    assert str(moved) in result["message"] and result["restored_path"] == str(moved)
    assert bench.files() == ["Renamed.mp3"] and moved.read_bytes() == bench.original
    record = support.record(bench.service, moved)
    assert (record.id, record.size_bytes) == (track, len(bench.original))


def test_undo_follows_a_song_moved_twice_whose_old_name_another_song_has(bench: Bench) -> None:
    _done(bench)
    first = bench.song
    bench.song = beatneat_moves(bench, "Second.mp3")
    moved = beatneat_moves(bench, "Third.mp3")
    first.write_bytes(b"another song")
    assert bench.undo()["state"] == "UNDONE"
    assert bench.files() == ["Song.mp3", "Third.mp3"]
    assert moved.read_bytes() == bench.original and first.read_bytes() == b"another song"


def test_undo_keeps_the_spelling_beatneat_gave_the_name(bench: Bench) -> None:
    _done(bench)
    beatneat_moves(bench, "SONG.mp3")
    assert bench.undo()["state"] == "UNDONE"
    assert bench.files() == ["SONG.mp3"] and bench.song.parent.joinpath("SONG.mp3").is_file()


def test_undo_refuses_when_beatneat_does_not_know_where_the_song_went(bench: Bench) -> None:
    recovery = _done(bench)
    repaired = bench.song.read_bytes()
    elsewhere = bench.song.with_name("Renamed outside.mp3")
    bench.song.rename(elsewhere)
    for _ in range(2):  # also the second time
        result = bench.undo()
        assert result["state"] == "UNDO_FAILED"
        assert "no longer at" in result["error"] and str(recovery) in result["error"]
        assert bench.files() == [elsewhere.name] and elsewhere.read_bytes() == repaired
    # A start does not finish what was refused, and the way back stays open.
    recover_media_transactions(bench.service.session_factory)
    assert bench.files() == [elsewhere.name]
    elsewhere.rename(bench.song)
    assert bench.undo()["state"] == "UNDONE"
    assert bench.song.read_bytes() == bench.original


def _emptied(bench: Bench, monkeypatch: pytest.MonkeyPatch, step: str) -> None:
    """A repair that ended or stopped, then a folder without the song and its hidden files."""

    if step == "done":
        _done(bench)
    else:
        bench.stop_after(monkeypatch, step)
    for path in bench.song.parent.iterdir():
        path.unlink()


@pytest.mark.parametrize("step", ["take_off", "put_in_place", "done"])
def test_undo_brings_back_a_song_that_is_nowhere(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """Deleted, or taken by a cleanup. A start leaves the empty place alone; a person who presses
    Undo wants the original, and 0.9.0 gave it back."""

    _emptied(bench, monkeypatch, step)
    recover_media_transactions(bench.service.session_factory)
    assert bench.files() == []
    result = bench.undo()
    assert result["state"] in {"UNDONE", "FAILED"}, result
    assert bench.files() == [bench.song.name] and bench.song.read_bytes() == bench.original


def _removed(service: Any, song: Path) -> list[str]:
    preview = service.invoke("library.delete.preview", {"paths": [str(song)]})
    confirmed = {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]}
    done = service.invoke("library.delete.execute", confirmed)["completed"]
    return [str(item["operation_id"]) for item in done]


def _restore(service: Any, removed: list[str]) -> None:
    plan = service.invoke("library.recovery.restore.preview", {"operation_ids": removed})
    confirmed = {"operation_ids": removed, "confirmation_id": plan["confirmation_id"]}
    service.invoke("library.recovery.restore.execute", confirmed)


@pytest.mark.parametrize("renamed", [False, True], ids=["in place", "renamed first"])
def test_a_removal_since_is_undone_first(bench: Bench, renamed: bool) -> None:
    """The person removed the song with BeatNeat: it waits in recovery and isn't lost."""

    recovery = _done(bench)
    song = beatneat_moves(bench, "Renamed.mp3") if renamed else bench.song
    removed = _removed(bench.service, song)
    recover_media_transactions(bench.service.session_factory)
    for _ in range(2):  # also the second time
        result = bench.undo()
        assert result["state"] == "UNDO_FAILED", result
        assert "Undo the newer change first" in result["error"]
        assert f'removed "{song.name}"' in result["error"] and str(recovery) in result["error"]
        assert bench.files() == []
    _restore(bench.service, removed)
    assert bench.undo()["state"] == "UNDONE"
    assert bench.files() == [song.name] and song.read_bytes() == bench.original


def test_a_removal_that_nothing_can_take_back_holds_no_undo(bench: Bench) -> None:
    recovery = _done(bench)
    _removed(bench.service, bench.song)
    (folder,) = recovery.parents[2].glob("library-delete-recovery")
    (copy,) = folder.rglob(bench.song.name)
    copy.unlink()
    assert bench.undo()["state"] == "UNDONE"
    assert bench.files() == [bench.song.name] and bench.song.read_bytes() == bench.original


@pytest.mark.parametrize("bench", ["flac"], indirect=True)
def test_a_conversion_since_is_undone_first(bench: Bench) -> None:
    """Before, the song was there twice, and the conversion could not be undone any more."""

    _done(bench)
    service = bench.service
    request = {"scope": {"paths": [str(bench.song)]}, "location": "replace", "target": "alac"}
    preview = service.invoke("library.convert_formats.preview", {"request": request})
    run = service.invoke(
        "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
    )
    if run["status"] != "completed":
        run = service.get_operation_run(run["run_id"], wait_seconds=30)
    (item,) = run["result"]["items"]
    (converted,) = bench.files()
    assert converted == bench.song.with_suffix(".m4a").name
    result = bench.undo()
    assert result["state"] == "UNDO_FAILED"
    assert f'converted "{bench.song.name}" to "{converted}"' in result["error"]
    assert bench.files() == [converted]
    service.invoke("library.convert_formats.undo", {"operation_id": item["id"]})
    assert bench.undo()["state"] == "UNDONE"
    assert bench.files() == [bench.song.name] and bench.song.read_bytes() == bench.original


@pytest.mark.parametrize("stop", ["stage_copy", "put_in_place"])
def test_undo_of_a_missing_song_that_stops_can_be_pressed_again(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    _emptied(bench, monkeypatch, "done")
    with monkeypatch.context() as patch:
        real = getattr(bench.module, stop)

        def stopping(*args: Any, **kwargs: Any) -> Any:
            real(*args, **kwargs)
            raise Stopped

        patch.setattr(bench.module, stop, stopping)
        with pytest.raises(Stopped):
            bench.undo()
    recover_media_transactions(bench.service.session_factory)
    assert bench.undo()["state"] == "UNDONE"
    assert bench.song.read_bytes() == bench.original and bench.files() == [bench.song.name]


def test_undo_refuses_when_beatneat_changed_the_song_where_it_moved_it(bench: Bench) -> None:
    recovery = _done(bench)
    moved = beatneat_moves(bench, "Renamed.mp3")
    changed = moved.read_bytes() + b"later"
    moved.write_bytes(changed)
    result = bench.undo()
    assert result["state"] == "UNDO_FAILED"
    assert str(moved) in result["error"] and str(recovery) in result["error"]
    assert bench.files() == ["Renamed.mp3"] and moved.read_bytes() == changed


@pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is missing")
def test_undo_of_a_trim_after_the_rename_tool_and_after_apply(tmp_path: Path) -> None:
    song = support.write_song(tmp_path / "Music" / "Album")
    original = song.read_bytes()
    with closing(support.open_library(tmp_path)) as service:
        service.invoke("library.fingerprint", {"paths": [str(song)]})
        service.update_settings(
            {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
        )
        trimmed = support.execute(service, support.request(song))
        preview = service.invoke("library.rename.preview", {"paths": [str(song)]})
        service.invoke(
            "library.rename.execute",
            {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]},
        )
        (moved,) = song.parent.iterdir()
        assert moved != song
        undo = {"run_id": trimmed["run_id"]}
        (result,) = service.invoke("audio.trim.undo", undo)["results"]
        assert result["state"] == "UNDONE" and moved.read_bytes() == original
        assert list(song.parent.iterdir()) == [moved]

        undo = {"run_id": support.execute(service, support.request(moved))["run_id"]}
        service.update_settings({"approve_values_without_research": True})
        values = {"title": "Own title", "artist": "Own artist", "album": "Own album"}
        approval = {"path": str(moved), "evidence_note": "own values", **values}
        candidate = service.invoke("review.approve_values", approval)["candidate_id"]
        work = {"path": str(moved), "candidate_id": candidate}
        plan = service.invoke("review.apply.preview", work)
        names = ("confirmation_id", "source_removal_confirmation_id")
        service.invoke("review.apply.execute", {**work, **{name: plan[name] for name in names}})
        (applied,) = (tmp_path / "Music").rglob("*.mp3")
        assert applied != moved
        kept = applied.read_bytes()
        (refused,) = service.invoke("audio.trim.undo", undo)["results"]
        assert refused["state"] == "UNDO_FAILED" and str(applied) in refused["error"]
        assert list((tmp_path / "Music").rglob("*.mp3")) == [applied]
        assert applied.read_bytes() == kept


def test_an_undo_that_stopped_after_the_song_left_its_name_goes_on(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The empty place is Undo's own here, so the original does go back."""

    _done(bench)
    real = media_repairs.take_off

    def stopping(*args: Any, **kwargs: Any) -> Any:
        real(*args, **kwargs)
        raise Stopped

    with monkeypatch.context() as patch, pytest.raises(Stopped):
        patch.setattr(media_repairs, "take_off", stopping)
        bench.undo()
    assert not bench.song.exists()
    assert bench.undo()["state"] == "UNDONE"
    assert bench.song.read_bytes() == bench.original
    assert bench.files() == ["Song.mp3"]  # and no hidden copy beside it


# -- several at once, and an attempt that changed nothing ------------------------------------------


def test_of_several_undos_at_once_one_wins_and_the_others_say_so(bench: Bench) -> None:
    _done(bench)
    answers: list[dict[str, Any]] = []
    failed: list[BaseException] = []
    together = threading.Barrier(4)

    def undoing() -> None:
        together.wait(30)
        try:
            answers.append(bench.undo_all())
        except BaseException as error:
            failed.append(error)

    threads = [threading.Thread(target=undoing) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    assert failed == []
    results = [answer["results"][0] for answer in answers]
    assert [result["state"] for result in results] == ["UNDONE"] * 4
    late = [result for result in results if result.get("already_undone")]
    assert len(late) == 3 and all("already undone" in result["message"] for result in late)
    assert sum(bool(answer["media_changed"]) for answer in answers) == 1
    assert bench.song.read_bytes() == bench.original and bench.files() == ["Song.mp3"]


def test_an_undo_that_another_program_finished_meanwhile_says_so(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    _done(bench)
    real = media_repairs.stage_copy

    def late(*args: Any, **kwargs: Any) -> Any:
        real(*args, **kwargs).unlink()
        bench.another_program_journals("UNDONE")
        raise OSError("the song at the name is another one now")

    monkeypatch.setattr(media_repairs, "stage_copy", late)
    result = bench.undo()
    assert result["state"] == "UNDONE" and result["already_undone"] is True


def test_an_attempt_that_changed_nothing_gives_its_confirmation_back(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    execute, arguments = bench.confirmed()

    def full(_source: Path, target: Path) -> None:
        target.write_bytes(b"partial")
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(duplicate_recycle, "_copy_from_stable_handle", full)
        (outcome,) = execute(**arguments)["results"]
        assert outcome["state"] == "FAILED"
    assert bench.song.read_bytes() == bench.original
    (outcome,) = execute(**arguments)["results"]
    assert outcome["state"] in {"REPAIRED", "CONVERTED"}, outcome
