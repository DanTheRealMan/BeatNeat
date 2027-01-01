"""The Sound workshop through the operations: count, check, list, choose. No song is written."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.sound_fixtures import OldAbilities, write_tone
from tests.sound_workshop import Workshop, open_workshop

from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation import sound_operations
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.db.sound_check_repository import SongWrite, SoundCheckStore
from beatneat.domain.sound_plan import NO_NAMES

LOUD = {"step": "loudness", "target_lufs": -18}
FLAC = {"step": "save"}
_REAL_ENGINE, _REAL_SILENCE = sound_operations.sound_engine, sound_operations.read_silence


@pytest.fixture
def workshop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Workshop]:
    with open_workshop(tmp_path, monkeypatch) as found:
        yield found


def test_a_plan_counts_and_estimates_without_reading_a_song(workshop: Workshop) -> None:
    for number in range(3):
        workshop.song(f"{number}.wav")
    plan = workshop.plan(LOUD, FLAC)
    assert (plan["total"], plan["potential_count"], plan["blocked"]) == (3, 3, None)
    assert (plan["writer"], plan["mark"]) == ("library.sound", "changes")
    assert plan["out_of_reach_count"] == plan["gone_count"] == 0 and plan["pass_on"] is None
    assert plan["estimate"]["free_bytes"] > 0 and plan["estimate"]["measured"] is False
    assert workshop.engine.calls == []


def test_a_plan_says_what_is_still_missing(workshop: Workshop, tmp_path: Path) -> None:
    workshop.song("one.wav")
    assert workshop.plan()["blocked"] == "Choose at least one step."
    assert "same names" in workshop.plan(LOUD)["blocked"]
    assert (
        workshop.plan(FLAC, place="mirror_tree")["blocked"]
        == "Choose the folder for the new files."
    )
    inside = workshop.plan(FLAC, place="export_only", folder=str(workshop.folder / "out"))
    assert "outside the Library" in inside["blocked"]
    with pytest.raises(ValueError, match="same names"):
        workshop.service.invoke("library.sound.check", workshop.request(LOUD))


def test_a_song_with_more_channels_than_this_ffmpeg_can_do_is_said_before_the_work(
    workshop: Workshop,
) -> None:
    """An older ffmpeg follows the level of more than two channels only when it knows them."""

    for name, channels in (("mono", 1), ("stereo", 2), ("surround", 6), ("named", 6)):
        workshop.song(f"{name}.wav", -0.5, channels=channels)
    workshop.scan()
    closer, down = {"step": "range"}, {"step": "channels", "channels": 2}
    assert workshop.plan(closer, FLAC)["too_many_channels_count"] == 0
    workshop.engine.can = OldAbilities()
    workshop.engine.speakers["named.wav"] = ("FL", "FR", "FC", "LFE", "BL", "BR")
    found = workshop.plan(closer, FLAC)
    assert (found["too_many_channels_count"], found["potential_count"]) == (2, 4)
    assert found["blocked"] is None
    for chain in ((LOUD, FLAC), (closer, down, FLAC)):
        assert workshop.plan(*chain)["too_many_channels_count"] == 0

    run = workshop.check(closer, FLAC)
    rows = {Path(row["path"]).name: row for row in workshop.rows(run["run_id"])["items"]}
    for name in ("mono", "stereo", "named"):
        assert rows[f"{name}.wav"]["status"] == "ready"
    assert rows["surround.wav"]["status"] == "refused"
    reason = rows["surround.wav"]["reason"]
    assert reason == NO_NAMES
    assert ("measure", "surround.wav") not in workshop.engine.calls
    run = workshop.check(closer, down, FLAC)
    assert run["result"]["ready_count"] == 4
    run = workshop.check({"step": "limiter", "ceiling_dbtp": -2}, FLAC)
    rows = {Path(row["path"]).name: row for row in workshop.rows(run["run_id"])["items"]}
    assert (rows["surround.wav"]["status"], rows["surround.wav"]["reason"]) == ("refused", NO_NAMES)
    assert rows["named.wav"]["status"] == "ready"


def test_another_tool_does_what_it_does_better(workshop: Workshop) -> None:
    song = workshop.song("one.wav")
    loudness = workshop.plan(LOUD, place="replace")["pass_on"]
    assert loudness["operation"] == "library.leveling.measure"
    assert loudness["arguments"]["request"]["target_lufs"] == -18
    cut = workshop.plan({"step": "cut"}, place="replace")["pass_on"]
    assert cut == {"operation": "audio.trim.find", "arguments": {"paths": [str(song)]}}


def test_a_check_lists_every_song_with_all_five_counts(workshop: Workshop) -> None:
    for number in range(4):
        workshop.song(f"{number}.wav")
    workshop.song("broken.wav")
    workshop.engine.fail = {"look": ("broken.wav",)}
    run = workshop.check(LOUD, FLAC)
    result = run["result"]
    assert (result["total"], result["checked_count"], result["stopped"]) == (5, 5, False)
    assert (result["ready_count"], result["refused_count"], result["unreadable_count"]) == (4, 1, 1)
    listed = workshop.rows(run["run_id"], limit=2, offset=1)
    assert listed["total"] == 5 and not listed["running"]
    assert [Path(row["path"]).name for row in listed["items"]] == ["1.wav", "2.wav"]
    assert listed["counts"] == {"ready": 4, "copy": 0, "unneeded": 0, "held": 0, "refused": 1}
    refused = workshop.rows(run["run_id"], status="refused")
    assert refused["total"] == 1 and "broken.wav" in refused["items"][0]["reason"]


def test_the_next_check_reads_nothing_again(workshop: Workshop) -> None:
    workshop.song("one.wav")
    first = workshop.check(LOUD, FLAC)
    workshop.engine.calls.clear()
    second = workshop.check({**LOUD, "target_lufs": -14}, FLAC, readings_from=first["run_id"])
    assert workshop.engine.calls == [] and second["result"]["ready_count"] == 1


def test_the_next_page_skips_no_song_when_one_leaves_its_status(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(3):
        workshop.song(f"{number}.wav")
    run_id = workshop.check(LOUD, FLAC)["run_id"]
    first = workshop.rows(run_id, status="ready", limit=1)
    (row,) = first["items"]
    step = SongWrite(1, row["path"], "COMMITTED", "a" * 32)
    monkeypatch.setattr(
        SoundCheckStore, "writes", lambda _self, _run, *, after=0: [step] if after < 1 else []
    )
    after = first["next_after"]
    names = []
    for _page in range(2):
        page = workshop.rows(run_id, status="ready", limit=1, after=after)
        names += [Path(one["path"]).name for one in page["items"]]
        after = page["next_after"]
    assert Path(row["path"]).name == "0.wav" and names == ["1.wav", "2.wav"]
    end = workshop.rows(run_id, status="ready", limit=1, after=after)
    assert end["items"] == [] and end["next_after"] == after


def test_a_check_refuses_a_recipe_or_an_earlier_check_that_is_not_there(
    workshop: Workshop,
) -> None:
    workshop.song("one.wav")
    asked = workshop.request(LOUD, FLAC)
    asked["request"]["recipe_id"] = "missing"
    loudness = {**workshop.request(LOUD, place="replace"), "readings_from": "0" * 32}
    for arguments, reason in ((asked, "recipe is not there"), (loudness, "Unknown operation run")):
        with pytest.raises(ValueError, match=reason):
            workshop.service.invoke("library.sound.check", arguments)
        with pytest.raises(ValueError, match=r"recipe is not there|loudness"):
            workshop.service.submit_operation_run("library.sound.check", arguments)
    assert workshop.engine.calls == []
    assert workshop.service.list_operation_runs()["total"] == 0


def test_a_preview_keeps_exactly_the_chosen_songs(workshop: Workshop) -> None:
    songs = [workshop.song(f"{number}.wav") for number in range(4)]
    run_id = workshop.check(LOUD, FLAC)["run_id"]
    rows = {row["path"]: row for row in workshop.rows(run_id)["items"]}
    chosen = {str(song): rows[str(song)]["change"] for song in songs[:3]}
    chosen[str(songs[1])] = "another plan"
    chosen[str(workshop.folder / "never.wav")] = "x"
    songs[2].write_bytes(songs[2].read_bytes() + b"\0\0")
    answer = workshop.preview(run_id, chosen)
    assert answer["ready_count"] == 1 and len(answer["confirmation_id"]) == 64
    assert {
        Path(path).name: reason.split(".")[0] for path, reason in answer["left_out"].items()
    } == {
        "1.wav": "The plan of this song is another one now",
        "2.wav": "The song changed after the check",
        "never.wav": "This song is not in the check",
    }
    assert (answer["undo"], answer["can_undo"]) == ("all", True)
    assert answer["recovery_capacity"]["planned_file_count"] == 0  # the originals stay
    everything = workshop.preview(run_id)
    assert everything["ready_count"] == 3 and everything["estimate"]["new_bytes"] > 0
    assert sorted(path.suffix for path in workshop.folder.iterdir()) == [".wav"] * 4


def test_nothing_chosen_has_no_confirmation_and_no_undo(workshop: Workshop) -> None:
    song = workshop.song("one.wav")
    run_id = workshop.check(LOUD, FLAC)["run_id"]
    song.with_suffix(".flac").write_bytes(b"in the way")
    answer = workshop.preview(run_id)
    assert (answer["confirmation_id"], answer["ready_count"], answer["undo"]) == (None, 0, "none")
    assert list(answer["left_out"].values()) == [
        "Another file is at the place of the new file now. Check the songs again."
    ]


def test_new_files_that_don_t_fit_are_refused_with_the_reason(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    workshop.song("one.wav")
    run_id = workshop.check(LOUD, FLAC)["run_id"]
    monkeypatch.setattr(sound_operations, "free_bytes", lambda _folder: 10)
    with pytest.raises(ValueError, match="MB free, and the new files need about"):
        workshop.preview(run_id)
    assert "free, and the new files need" in workshop.plan(LOUD, FLAC)["notice"]


def test_originals_that_don_t_fit_in_the_backup_are_refused_with_the_reason(
    workshop: Workshop,
) -> None:
    workshop.song("one.wav")
    workshop.song("two.wav")
    run_id = workshop.check(LOUD, FLAC, place="replace")["run_id"]
    workshop.settings(recovery_limit_mode="file_count", recovery_max_file_count=1)
    with pytest.raises(ValueError, match="limit"):
        workshop.preview(run_id)


def test_the_real_ffmpeg_measures_what_the_tone_has(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    monkeypatch.setattr(sound_operations, "sound_engine", _REAL_ENGINE)
    monkeypatch.setattr(sound_operations, "read_silence", _REAL_SILENCE)
    write_tone(workshop.folder / "one.wav", 7, level_db=-30)
    write_tone(workshop.folder / "two.wav", 7, level_db=-12)
    run = workshop.check(LOUD, FLAC)
    rows = {Path(row["path"]).name: row for row in workshop.rows(run["run_id"])["items"]}
    assert [row["status"] for row in rows.values()] == ["ready", "ready"]
    louder = rows["one.wav"]
    assert louder["after"]["loudness_lufs"] == pytest.approx(-18, abs=0.2)
    assert louder["gain_db"] == pytest.approx(-18 - louder["before"]["loudness_lufs"], abs=0.2)
    apart = rows["one.wav"]["gain_db"] - rows["two.wav"]["gain_db"]
    assert apart == pytest.approx(18, abs=0.2)
    assert Path(louder["target"]).suffix == ".flac" and louder["before"]["format"]
    assert workshop.preview(run["run_id"])["ready_count"] == 2


def test_recipes_are_saved_changed_and_deleted(workshop: Workshop) -> None:
    chain = {"steps": [LOUD, FLAC]}
    saved = workshop.service.invoke(
        "library.sound.recipes.save", {"recipe": {"name": "Same loudness", "chain": chain}}
    )["recipe"]
    changed = workshop.service.invoke(
        "library.sound.recipes.save",
        {"recipe": {"id": saved["id"], "name": "Same loudness", "chain": {"steps": [FLAC]}}},
    )["recipe"]
    assert (changed["id"], changed["version"]) == (saved["id"], 2)
    listed = workshop.service.invoke("library.sound.recipes", {})["recipes"]
    assert [one["name"] for one in listed] == ["Same loudness"]
    assert [step["step"] for step in listed[0]["chain"]["steps"]] == ["save"]
    workshop.service.invoke("library.sound.recipes.delete", {"recipe_id": saved["id"]})
    assert workshop.service.invoke("library.sound.recipes", {})["recipes"] == []


@pytest.mark.allow_loopback
def test_the_api_and_the_mcp_tools_give_the_same_answers(workshop: Workshop) -> None:
    workshop.song("one.wav")
    asked = workshop.request(LOUD, FLAC)
    run_id = workshop.check(LOUD, FLAC)["run_id"]
    straight = _steady(workshop.service.invoke("library.sound.plan", asked))
    rows = workshop.rows(run_id, status="ready")
    recipe = {"name": "Same loudness", "chain": asked["request"]["chain"]}
    app = create_api_app(workshop.service, api_token="synthetic")
    with TestClient(app, headers={"Authorization": "Bearer synthetic"}) as http:

        def post(path: str, body: dict[str, Any]) -> dict[str, Any]:
            answer = http.post(f"/v1/library/sound/{path}", json=body)
            assert answer.status_code == 200, answer.text
            return answer.json()

        assert _steady(post("plan", asked)) == straight
        assert post("rows", {"check_run_id": run_id, "status": "ready"}) == rows
        assert post("preview", {"check_run_id": run_id})["ready_count"] == 1
        saved = post("recipes/save", {"recipe": recipe})["recipe"]
        assert http.get("/v1/library/sound/recipes").json()["recipes"] == [saved]
        refused = http.post("/v1/library/sound/check", json=workshop.request(LOUD))
        assert refused.status_code == 400 and "same names" in refused.text

    async def by_mcp() -> list[dict[str, Any]]:
        calls: list[tuple[str, dict[str, Any]]] = [
            ("library_sound_plan", asked),
            ("library_sound_rows", {"check_run_id": run_id, "status": "ready"}),
            ("library_sound_recipes_save", {"recipe": {**recipe, "id": saved["id"], "name": "X"}}),
            ("library_sound_recipes_delete", {"recipe_id": saved["id"]}),
        ]
        async with Client(create_mcp_server(workshop.service)) as client:
            answers = [await client.call_tool(name, values) for name, values in calls]
        return [answer.structured_content or {} for answer in answers]

    workshop.service.update_ai_app_access(True)
    plan, listed, again, deleted = asyncio.run(by_mcp())
    assert _steady(plan) == straight and listed == rows
    assert (again["recipe"]["id"], again["recipe"]["name"]) == (saved["id"], "X")
    assert deleted["deleted"]["chain"] == saved["chain"]


def _steady(plan: dict[str, Any]) -> dict[str, Any]:
    """The plan without the free room, which other programs change at any time."""

    return {**plan, "estimate": {**plan["estimate"], "free_bytes": None}}
