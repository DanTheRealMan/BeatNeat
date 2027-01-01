"""Write, stop, continue and undo the songs of a sound check."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from dataclasses import replace
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import TXXX
from mutagen.wave import WAVE
from tests.sound_fixtures import read_sound
from tests.sound_workshop import Workshop, open_workshop
from tests.unit.audio.test_sound_engine import arrangement

from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.whole_tags import loudness_of
from beatneat.automation import sound_operations, sound_writes
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.measured_writes import SOUND_EXECUTE, is_undone, writing_run, written_files
from beatneat.automation.sound_operations import SoundWorkshop
from beatneat.automation.sound_writes import SoundWrites
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.domain.sound_plan import SoundEngineError
from beatneat.domain.sound_requests import SoundUndoRequest

LOUD = {"step": "loudness", "target_lufs": -18}
BY_ALBUM = {**LOUD, "mode": "album"}
LIMIT = {"step": "limiter"}
WAV = {"step": "save", "target": "wav"}
_REAL_ENGINE, _REAL_SILENCE = sound_operations.sound_engine, sound_operations.read_silence


@pytest.fixture
def workshop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Workshop]:
    monkeypatch.setattr(SoundWorkshop, "_whole_album", lambda _self, _settings: lambda *_: None)
    with open_workshop(tmp_path, monkeypatch) as found:
        yield found


def _states(items: list[dict[str, Any]]) -> dict[str, str]:
    return {Path(item["path"]).name: item["state"] for item in items}


def test_songs_are_written_listed_as_done_and_put_back(workshop: Workshop) -> None:
    songs = [workshop.song(f"{number}.wav") for number in range(3)]
    before = {song: song.read_bytes() for song in songs}
    check = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    run = workshop.write(check)
    result = run["result"]
    assert run["status"] == "completed", run
    assert result["counts"] == {"written": 3, "failed": 0, "left": 0} and not result["stopped"]
    assert all(item["can_undo"] and item["operation_id"] for item in result["items"])
    assert max(read_sound(songs[0])[0][0]) > 0.1 > max(read_sound_of(before[songs[0]], songs[0]))
    listed = workshop.rows(check)
    assert listed["counts"]["unneeded"] == 3 and listed["counts"]["ready"] == 0
    assert listed["items"][0]["reason"] == "It is written." and not listed["items"][0]["tick"]

    sessions = workshop.service.session_factory
    confirmation = run["arguments"]["confirmation_id"]
    assert writing_run(sessions, SOUND_EXECUTE, confirmation) == run["run_id"]
    assert [one.state for one in written_files(sessions, SOUND_EXECUTE, confirmation)] == [
        "written"
    ] * 3

    one = result["items"][0]["operation_id"]
    answer = workshop.service.invoke("library.sound.undo", {"operation_ids": [one]})
    assert (answer["undone_count"], answer["total"]) == (1, 1)
    assert is_undone(sessions, SOUND_EXECUTE, one) and songs[0].read_bytes() == before[songs[0]]
    undo = workshop.service.invoke("library.sound.undo", {"run_id": run["run_id"]})
    back = workshop.service.get_operation_run(undo["run_id"], wait_seconds=60)
    assert back["result"]["undone_count"] == back["result"]["total"] == 2
    assert {song: song.read_bytes() for song in songs} == before
    assert workshop.rows(check)["counts"]["held"] == 3


def read_sound_of(data: bytes, near: Path) -> list[float]:
    copy = near.with_suffix(".before")
    copy.write_bytes(data)
    return list(read_sound(copy)[0][0])


def test_sound_undo_leaves_the_edited_output_and_restores_its_neighbour(workshop: Workshop) -> None:
    from tests.unit.automation.test_v0911_changed_plans import _edit

    from beatneat.application.external_edits import collect_external_edits

    first, other = workshop.song("One.wav"), workshop.song("Two.wav")
    original = other.read_bytes()
    workshop.service.update_settings({"external_edit_response": "ask"})
    run = workshop.write(workshop.check(LOUD, LIMIT, place="replace")["run_id"])
    operations = [item["operation_id"] for item in run["result"]["items"]]
    edited = _edit(first)
    with collect_external_edits() as edits:
        result = workshop.service.invoke("library.sound.undo", {"operation_ids": operations})
    assert result["undone_count"] == 1
    assert first.read_bytes() == edited and other.read_bytes() == original
    assert [edit.path for edit in edits] == [first]
    left = next(item for item in result["items"] if item["path"] == str(first))
    assert left["external_edit"]["response"] == "ask"


def test_an_album_that_shares_a_gain_is_written_as_a_whole(workshop: Workshop) -> None:
    songs = workshop.album(-30, -28, -34)
    check = workshop.check(BY_ALBUM, LIMIT, place="replace")["run_id"]
    run = workshop.write(check)
    assert set(_states(run["result"]["items"]).values()) == {"COMMITTED"}
    tags = [loudness_of(song) for song in songs]
    assert len({one["REPLAYGAIN_ALBUM_GAIN"] for one in tags}) == 1
    assert len({one["REPLAYGAIN_TRACK_GAIN"] for one in tags}) == 3
    # Each song was made with what plays before and after it, all from the kept originals.
    around = [context for call, _path, context in workshop.engine.contexts if call == "render"]
    assert sum(one.before is not None for one in around) == 2


def test_one_song_that_can_t_be_written_keeps_its_album_as_it_was(workshop: Workshop) -> None:
    songs = workshop.album(-30, -28, -34)
    workshop.album(-30, -28, name="Other")
    workshop.settings(conversion_workers=1)  # the second song that is made is one of "Album"
    before = {song: song.read_bytes() for song in songs}
    check = workshop.check(BY_ALBUM, LIMIT, place="replace")["run_id"]
    renders: list[Path] = []

    def before_call(call: str, path: Path) -> None:
        if call == "render":
            renders.append(path)
        if call == "prove" and renders[1:2] == [path]:
            raise SoundEngineError("This song can't be proven.")

    workshop.engine.before = before_call
    run = workshop.write(check)
    items = {Path(item["path"]): item for item in run["result"]["items"]}
    assert {path.parent.name: item["state"] for path, item in items.items()} == {
        "Album": "FAILED",
        "Other": "COMMITTED",
    }
    assert sum("can't be proven" in item["message"] for item in items.values()) == 1
    assert sum("go together" in item["message"] for item in items.values()) == 2
    assert {song: song.read_bytes() for song in songs} == before
    assert run["result"]["counts"] == {"written": 2, "failed": 3, "left": 0}
    assert workshop.rows(check)["counts"]["ready"] == 3


def test_a_song_that_changed_is_left_and_the_others_are_written(workshop: Workshop) -> None:
    workshop.service.update_settings({"external_edit_response": "ask"})
    songs = [workshop.song(f"{number}.wav") for number in range(3)]
    check = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    answer = workshop.preview(check)
    songs[1].write_bytes(songs[1].read_bytes() + b"\0\0")
    changed = songs[1].read_bytes()
    run = workshop.service.invoke(
        "library.sound.execute", {"confirmation_id": answer["confirmation_id"]}
    )
    done = workshop.service.get_operation_run(run["run_id"], wait_seconds=60)
    assert _states(done["result"]["items"]) == {
        "0.wav": "COMMITTED",
        "1.wav": "FAILED",
        "2.wav": "COMMITTED",
    }
    refused = next(row for row in done["result"]["items"] if row["state"] == "FAILED")
    assert refused["external_edit"] == {"response": "ask", "requires_preview": True}
    assert refused["before"]["size"] == len(changed) - 2
    assert songs[1].read_bytes() == changed


def test_a_confirmation_is_used_once(workshop: Workshop) -> None:
    workshop.song("one.wav")
    check = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    answer = workshop.preview(check)
    arguments = {"confirmation_id": answer["confirmation_id"]}
    run = workshop.service.invoke("library.sound.execute", arguments)
    workshop.service.get_operation_run(run["run_id"], wait_seconds=60)
    with pytest.raises(ValueError, match="used already"):
        workshop.service.invoke("library.sound.execute", arguments)


@pytest.mark.parametrize("legacy", [False, True])
def test_an_active_sound_plan_keeps_another_write_out(
    workshop: Workshop, legacy: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    workshop.song("One.wav")
    run = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    writes = SoundWrites(workshop.service)
    if legacy:
        dump = sound_writes.BoundSound.model_dump_json
        monkeypatch.setattr(
            sound_writes.BoundSound,
            "model_dump_json",
            lambda plan: dump(plan, exclude={"preview_nonce"}),
        )
    confirmation = workshop.preview(run)["confirmation_id"]
    owner = Controls().run_id
    workshop.begin_run(owner)
    plan, _ = writes._claim(confirmation, owner, Controls())
    with writes.sessions() as session:
        writes._require_alone(session, plan.model_copy(update={"check_run_id": "b" * 32}))
        with pytest.raises(ValueError) as refusal:
            writes._require_alone(session, plan)
        assert str(refusal.value) == sound_writes.ANOTHER_WRITE
    workshop.end_run(owner)


@pytest.mark.parametrize("outside_edit", [False, True])
def test_a_paused_write_goes_on_where_it_stopped(workshop: Workshop, outside_edit: bool) -> None:
    from tests.unit.automation.test_v0911_changed_plans import _edit

    workshop.settings(conversion_workers=1, external_edit_response="rescan")
    songs = [workshop.song(f"{number}.wav") for number in range(4)]
    before = [song.read_bytes() for song in songs]
    check = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    answer = workshop.preview(check)
    names: list[Path] = []

    def pause_at_the_second(call: str, path: Path) -> None:
        if call == "render":
            names.append(path)
            if len(names) == 2:
                running = workshop.service.list_operation_runs(operation=SOUND_EXECUTE)
                workshop.service.pause_operation_run(running["runs"][0]["run_id"])

    workshop.engine.before = pause_at_the_second
    started = workshop.service.invoke(
        "library.sound.execute", {"confirmation_id": answer["confirmation_id"]}
    )
    run_id = started["run_id"]
    paused = _until(workshop, run_id, {"paused"})
    changed = [song.read_bytes() != old for song, old in zip(songs, before, strict=True)]
    assert changed == [True, False, False, False], paused
    if outside_edit:
        edited = _edit(songs[1])
    workshop.service.resume_operation_run(run_id)
    done = _until(workshop, run_id, {"completed"})
    if outside_edit:
        assert songs[1].read_bytes() == edited
        failed = next(item for item in done["result"]["items"] if item["state"] == "FAILED")
        assert failed["external_edit"]["differences"]["contents"] == "changed"
        assert done["result"]["counts"] == {"written": 3, "failed": 1, "left": 0}
    else:
        assert done["result"]["counts"] == {"written": 4, "failed": 0, "left": 0}
    assert len({item["operation_id"] for item in done["result"]["items"]}) == 4


def _until(workshop: Workshop, run_id: str, wanted: set[str]) -> dict[str, Any]:
    for _ in range(60):
        run = workshop.service.get_operation_run(run_id, wait_seconds=1)
        if run["status"] in wanted:
            return run
    raise AssertionError(run)


class Crash(BaseException):
    """The program ends here: nothing after this line is done."""


class Controls:
    """One run of the write, without the service around it."""

    resumed_from = None

    def __init__(self) -> None:
        self.run_id = "a" * 32

    def should_stop(self) -> bool:
        return False

    def position_progress(self, _done: int, _total: int, _path: str) -> None:
        return None


@pytest.mark.parametrize("album", [False, True])
@pytest.mark.parametrize("stage", ["render", "prove", "recheck", "publish", "committed"])
def test_a_write_goes_on_after_a_crash_at_any_moment(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch, stage: str, album: bool
) -> None:
    workshop.settings(conversion_workers=1)
    if album:
        songs = workshop.album(-30, -28, -34)
    else:
        songs = [workshop.song(f"{number}.wav") for number in range(3)]
    before = {song: song.read_bytes() for song in songs}
    check = workshop.check(BY_ALBUM if album else LOUD, LIMIT, place="replace")["run_id"]
    confirmation = workshop.preview(check)["confirmation_id"]
    count = 0

    def crash_at_the_second(call: str, *_: Any) -> None:
        nonlocal count
        count += call == stage
        if count == 2:
            count += 1
            raise Crash

    publish = FormatConversionTransactions.publish

    def publish_and_crash(self: Any, *arguments: Any, **more: Any) -> Any:
        crash_at_the_second("publish")
        entry = publish(self, *arguments, **more)
        crash_at_the_second("committed")
        return entry

    workshop.engine.before = crash_at_the_second
    monkeypatch.setattr(FormatConversionTransactions, "publish", publish_and_crash)
    workshop.begin_run(Controls().run_id)
    writes = SoundWrites(workshop.service)
    with pytest.raises(Crash):
        writes.execute(confirmation, Controls())
    result = SoundWrites(workshop.service).execute(confirmation, Controls())
    assert result["counts"] == {"written": 3, "failed": 0, "left": 0}, result["items"]
    assert all(loudness_of(song) for song in songs)
    if album:
        assert len({loudness_of(song)["REPLAYGAIN_ALBUM_GAIN"] for song in songs}) == 1
    hidden = [path for path in workshop.folder.rglob("*") if path.is_file() and path not in before]
    assert hidden == []
    workshop.end_run(Controls().run_id)
    named = [item["operation_id"] for item in result["items"]]
    back = writes.undo(SoundUndoRequest(operation_ids=tuple(named)))
    assert back["undone_count"] == 3 and {song: song.read_bytes() for song in songs} == before


def test_a_drive_that_fills_up_leaves_the_other_songs_with_the_reason(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    workshop.settings(conversion_workers=1)
    songs = [workshop.song(f"{number}.wav", -30) for number in range(3)]
    before = [song.read_bytes() for song in songs]
    run_id = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    answer, looks = workshop.preview(run_id), count()
    monkeypatch.setattr(
        sound_writes, "free_bytes", lambda _folder: 10**9 if next(looks) == 0 else 10
    )
    run = workshop.service.invoke(
        "library.sound.execute", {"confirmation_id": answer["confirmation_id"]}
    )
    done = workshop.service.get_operation_run(run["run_id"], wait_seconds=60)["result"]
    assert done["counts"] == {"written": 1, "failed": 2, "left": 0}
    for item in done["items"][1:]:
        assert item["state"] != "COMMITTED" and "free, and this needs about" in item["message"]
    assert sum(song.read_bytes() == old for song, old in zip(songs, before, strict=True)) == 2


def test_the_look_at_the_drive_knows_how_large_the_new_file_gets(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = workshop.song("one.wav", -30)
    media = WAVE(song)
    if media.tags is None:
        media.add_tags()
    media.tags.add(TXXX(encoding=0, desc="Notes", text=["la" * song.stat().st_size]))
    media.save()
    old = song.stat().st_size
    save = {"step": "save", "target": "wav", "raise_rate_to_hz": 192_000}
    answer = workshop.preview(workshop.check(save, place="replace")["run_id"])
    needed: list[tuple[Path, int]] = []
    monkeypatch.setattr(sound_writes, "no_room_now", lambda files, _free: needed.extend(files))
    run = workshop.service.invoke(
        "library.sound.execute", {"confirmation_id": answer["confirmation_id"]}
    )
    done = workshop.service.get_operation_run(run["run_id"], wait_seconds=60)["result"]
    assert done["counts"] == {"written": 1, "failed": 0, "left": 0}, done["items"]
    (_recovery, backup), (folder, new) = needed
    now = song.stat().st_size
    assert (backup, folder) == (old, song.parent) and now > 3 * old
    assert 0.9 * now < new < 1.2 * now


def test_the_backup_limit_is_looked_at_again_before_the_first_song(workshop: Workshop) -> None:
    songs = [workshop.song(name) for name in ("one.wav", "two.wav")]
    before = [song.read_bytes() for song in songs]
    run_id = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    answer = workshop.preview(run_id)
    workshop.settings(recovery_limit_mode="file_count", recovery_max_file_count=1)
    run = workshop.service.invoke(
        "library.sound.execute", {"confirmation_id": answer["confirmation_id"]}
    )
    done = workshop.service.get_operation_run(run["run_id"], wait_seconds=60)
    assert done["status"] == "refused" and "limit" in str(done["error"])
    assert [song.read_bytes() for song in songs] == before
    assert workshop.rows(run_id)["counts"]["ready"] == 2


@pytest.mark.allow_loopback
def test_every_way_in_writes_and_puts_back_the_same(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The API, the MCP tools and the command line: one check, two writes, three Undos."""

    songs = [workshop.song(f"{number}.wav") for number in range(3)]
    before = [song.read_bytes() for song in songs]
    check = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    keys = {row["path"]: row["change"] for row in workshop.rows(check)["items"]}
    first, second, third = (str(song) for song in songs)
    service, paths = workshop.service, workshop.service.paths
    service.update_ai_app_access(True)

    def ended(answer: dict[str, Any]) -> dict[str, Any]:
        run = service.get_operation_run(answer["run_id"], wait_seconds=60)
        assert run["status"] == "completed", run
        return run

    async def by_mcp(name: str, values: dict[str, Any]) -> dict[str, Any]:
        async with Client(create_mcp_server(service)) as client:
            answer = await client.call_tool(name, values)
        return answer.structured_content or {}

    app = create_api_app(service, api_token="synthetic")
    with TestClient(app, headers={"Authorization": "Bearer synthetic"}) as http:
        chosen = workshop.preview(check, {first: keys[first], second: keys[second]})
        body = {"confirmation_id": chosen["confirmation_id"]}
        answer = http.post("/v1/library/sound/execute", json=body)
        assert answer.status_code == 200, answer.text
        one = ended(answer.json())
        refused = http.post("/v1/library/sound/execute", json=body)
        assert refused.status_code == 400 and "used already" in refused.text
        body = {"confirmation_id": workshop.preview(check)["confirmation_id"]}
        two = ended(asyncio.run(by_mcp("library_sound_execute", body)))
        assert set(one["result"]) == set(two["result"])
        assert [one["result"]["counts"]["written"], two["result"]["counts"]["written"]] == [2, 1]

        ids = {item["path"]: item["operation_id"] for item in one["result"]["items"]}
        back = http.post("/v1/library/sound/undo", json={"operation_ids": [ids[first]]})
        assert back.status_code == 200, back.text
        whole = asyncio.run(by_mcp("library_sound_undo", {"run_id": two["run_id"]}))
        whole = ended(whole)["result"]
    service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))
    capsys.readouterr()
    asked = json.dumps({"operation_ids": [ids[second]]})
    assert main(["automation", "call", "library.sound.undo", "--input", asked]) == 0
    answers = [back.json(), whole, json.loads(capsys.readouterr().out)]
    for answer, song in zip(answers, (first, third, second), strict=True):
        assert set(answer) == set(answers[0])
        assert [(item["path"], item["state"]) for item in answer["items"]] == [(song, "UNDONE")]
        assert (answer["undone_count"], answer["failed_count"]) == (1, 0)
    assert [song.read_bytes() for song in songs] == before


def test_songs_with_nothing_to_change_are_copied_as_they_are(
    workshop: Workshop, tmp_path: Path
) -> None:
    songs = workshop.album(-30, -28)
    phone = tmp_path / "Phone"
    phone.mkdir()
    where = {"place": "export_only", "folder": str(phone), "by_album": True}
    check = workshop.check({"step": "cut"}, **where)
    assert (check["result"]["copy_count"], check["result"]["ready_count"]) == (2, 0)
    run = workshop.write(check["run_id"])
    assert run["result"]["counts"] == {"written": 2, "failed": 0, "left": 0}
    copies = [Path(item["target"]) for item in run["result"]["items"]]
    assert [copy.read_bytes() for copy in copies] == [song.read_bytes() for song in songs]
    assert workshop.rows(check["run_id"])["counts"]["unneeded"] == 2
    copies[1].write_bytes(b"changed by hand")
    undone = SoundWrites(workshop.service).undo(SoundUndoRequest(run_id=run["run_id"]))
    assert (undone["undone_count"], undone["failed_count"]) == (1, 1)
    assert [copy.exists() for copy in copies] == [False, True]


def test_an_album_is_made_again_as_a_whole_when_one_song_is_too_loud(workshop: Workshop) -> None:
    songs = workshop.album(-30, -28, -34)
    check = workshop.check(BY_ALBUM, LIMIT, place="replace")["run_id"]
    prove, proofs = workshop.engine.prove, []

    def prove_louder(*asked: Any, **more: Any) -> Any:
        proof = prove(*asked, **more)
        proofs.append(proof)
        if len(proofs) == 1:
            return replace(proof, measure=replace(proof.measure, true_peak=1.0))
        return proof

    workshop.engine.prove = prove_louder  # type: ignore[method-assign]
    run = workshop.write(check)
    assert run["result"]["counts"] == {"written": 3, "failed": 0, "left": 0}
    assert len(proofs) == 6
    first, second = (
        sorted(one.measure.true_peak_dbtp for one in proofs[at : at + 3]) for at in (0, 3)
    )
    assert [a - b for a, b in zip(first, second, strict=True)] == pytest.approx([1.1] * 3, abs=0.02)
    assert len({loudness_of(song)["REPLAYGAIN_ALBUM_GAIN"] for song in songs}) == 1


def test_by_song_only_the_song_that_is_too_loud_is_made_again(workshop: Workshop) -> None:
    # The second song is as loud as it should be already, and gets only the new sample rate.
    workshop.album(-30, -14.3)
    lower = {"step": "save", "target": "wav", "sample_rate_cap_hz": 6_000}
    check = workshop.check(LOUD, lower, place="replace")["run_id"]
    prove, proofs = workshop.engine.prove, []

    def prove_louder(*asked: Any, **more: Any) -> Any:
        proof = prove(*asked, **more)
        proofs.append(proof)
        if len(proofs) == 1:
            return replace(proof, measure=replace(proof.measure, true_peak=1.2))
        return proof

    workshop.engine.prove = prove_louder  # type: ignore[method-assign]
    run = workshop.write(check)
    assert run["result"]["counts"] == {"written": 2, "failed": 0, "left": 0}
    assert len(proofs) == 3


def test_the_real_ffmpeg_writes_another_format_with_its_playlist_and_takes_it_back(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    monkeypatch.setattr(sound_operations, "sound_engine", _REAL_ENGINE)
    monkeypatch.setattr(sound_operations, "read_silence", _REAL_SILENCE)
    songs = [arrangement(workshop.folder / f"{number}.wav") for number in (1, 2)]
    playlist = workshop.folder / "Order.m3u8"
    listed = b"#EXTM3U\r\n1.wav\r\n2.wav\r\n1.wav\r\n"
    playlist.write_bytes(listed)
    before = [song.read_bytes() for song in songs]
    saves: list[tuple[dict[str, str], str]] = [({"step": "save"}, ".flac")]
    if ChromaprintAdapter().availability().available:  # it compares a lossy file with its song
        saves.append(({"step": "save", "target": "mp3"}, ".mp3"))
    for save, suffix in saves:
        check = workshop.check(LOUD, LIMIT, save, place="replace")
        run = workshop.write(check["run_id"])
        assert run["result"]["counts"] == {"written": 2, "failed": 0, "left": 0}
        assert playlist.read_bytes() == listed.replace(b".wav", suffix.encode())
        made = [song.with_suffix(suffix) for song in songs]
        assert all(copy.exists() for copy in made) and not any(song.exists() for song in songs)
        for copy in made:
            gain = float(loudness_of(copy)["REPLAYGAIN_TRACK_GAIN"].split()[0])
            assert gain == pytest.approx(0, abs=0.3)  # as loud as the reference of the tags
        undone = SoundWrites(workshop.service).undo(SoundUndoRequest(run_id=run["run_id"]))
        assert (undone["undone_count"], undone["failed_count"]) == (2, 0)
        assert [song.read_bytes() for song in songs] == before
        assert playlist.read_bytes() == listed and not any(copy.exists() for copy in made)
