"""0.9.10: every saved mood reading in large pages, and mood tags written from saved readings."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TMOO
from sqlalchemy import text
from tests.unit.automation.mood_songs import mood_library, reading, track_id

from beatneat.audio.musical_tags import read_musical_tags
from beatneat.automation import mood_operations
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON

_READINGS = "library.mood.readings"
_PREVIEW = "library.mood.batch.preview"
_EXECUTE = "library.mood.batch.execute"
_UNDO = "library.mood.batch.undo"

_CALM = reading(("Low", 0.88), ("Positive", 0.82), "Calm")
_BANDS = reading(("High", 0.86), (None, 0.61))
_UNSURE = reading((None, 0.5), (None, 0.6))


@pytest.fixture(autouse=True)
def _no_addon(monkeypatch: pytest.MonkeyPatch) -> None:
    """Saved readings need no add-on: nothing is measured here."""

    monkeypatch.setattr(mood_operations, "mood_addon_available", lambda: False)


def _groups(document: dict[str, Any]) -> dict[str, str]:
    return {Path(item["path"]).stem: item["group"] for item in document["items"]}


def _tag(service: AutomationService, path: Path, mood: str) -> None:
    tags = ID3(path)
    tags.add(TMOO(encoding=3, text=[mood]))
    tags.save(path)
    service.scan(selected_files=[path])


def test_every_saved_reading_is_in_exactly_one_group(tmp_path: Path) -> None:
    saved = {"calm": _CALM, "bands": _BANDS, "unsure": _UNSURE, "confirmed": _BANDS}
    with mood_library(tmp_path, saved) as (service, paths):
        song = track_id(service, paths["confirmed"])
        review = service.invoke("review.mood.get", {"track_id": song})["review_id"]
        service.invoke(
            "review.mood.confirm", {"track_id": song, "review_id": review, "energy": "High"}
        )
        found = service.invoke(_READINGS, {})
        assert _groups(found) == {
            "calm": "suggested",
            "bands": "to_confirm",
            "unsure": "unknown",
            "confirmed": "confirmed",
        }
        assert found["counts"] == {
            "suggested": 1,
            "to_confirm": 1,
            "confirmed": 1,
            "unknown": 1,
            "tagged": 0,
        }
        calm = next(item for item in found["items"] if item["group"] == "suggested")
        assert calm["track_id"] == track_id(service, paths["calm"])
        assert (calm["energy_band"], calm["energy_confidence"]) == ("Low", 0.88)
        assert (calm["valence_band"], calm["valence_confidence"]) == ("Positive", 0.82)
        assert calm["mood"] == "Calm" and calm["confirmed_energy"] is None
        assert len(calm["review_id"]) == 32
        # With the low-confidence queue on, an unsure band waits for the person too.
        service.update_settings({"mood_review_low_confidence": True})
        assert _groups(service.invoke(_READINGS, {}))["unsure"] == "to_confirm"


def test_pages_follow_each_other_and_a_group_can_be_read_alone(tmp_path: Path) -> None:
    saved = {f"song {number}": _CALM if number % 2 else _BANDS for number in range(7)}
    with mood_library(tmp_path, saved) as (service, _paths):
        first = service.invoke(_READINGS, {"limit": 5})
        assert len(first["items"]) == 5 and first["next_after"]
        second = service.invoke(
            _READINGS, {"limit": 5, "after": first["next_after"], "include_counts": False}
        )
        assert second["next_after"] is None and second["counts"] is None
        assert set(_groups(first)) | set(_groups(second)) == set(saved)
        only = service.invoke(_READINGS, {"group": "suggested", "limit": 2})
        assert [item["group"] for item in only["items"]] == ["suggested"] * 2
        assert only["next_after"] and only["counts"]["suggested"] == 3
        with pytest.raises(ValueError, match="group"):
            service.invoke(_READINGS, {"group": "calm"})
        with pytest.raises(ValueError):
            service.invoke(_READINGS, {"limit": 5_001})


def test_a_song_that_has_a_mood_tag_is_in_no_other_group(tmp_path: Path) -> None:
    with mood_library(tmp_path, {"calm": _CALM, "kept": _CALM}) as (service, paths):
        _tag(service, paths["kept"], "My own mood")
        from tests.unit.automation.mood_songs import save_reading

        save_reading(service, paths["kept"], _CALM)
        found = service.invoke(_READINGS, {})
        assert _groups(found) == {"calm": "suggested", "kept": "tagged"}
        kept = next(item for item in found["items"] if item["group"] == "tagged")
        assert kept["mood_tag"] == "my own mood"


def test_saved_readings_are_written_with_one_confirmation_and_one_undo(tmp_path: Path) -> None:
    saved = {"calm": _CALM, "bands": _BANDS, "kept": _CALM}
    with mood_library(tmp_path, saved) as (service, paths):
        _tag(service, paths["kept"], "My own mood")
        from tests.unit.automation.mood_songs import save_reading

        save_reading(service, paths["kept"], _CALM)
        original = paths["calm"].read_bytes()
        unmeasured = paths["calm"].with_name("nobody.mp3")
        unmeasured.write_bytes(original)
        chosen = [*paths.values(), unmeasured]
        preview = service.invoke(_PREVIEW, {"paths": [str(path) for path in chosen]})
        assert [item["status"] for item in preview["items"]] == ["ready", *["blocked"] * 3]
        assert preview["items"][0]["proposed"] == {"mood": "Calm"}
        assert [item["message"] for item in preview["items"][1:]] == [
            "The measurement was not sure enough to suggest a mood.",
            "This song already has a mood tag.",
            "This song has no saved mood reading.",
        ]
        run = service.invoke(_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert run["status"] == "completed", run
        assert read_musical_tags(paths["calm"], include_mood=True)["mood"] == ("Calm",)
        assert _groups(service.invoke(_READINGS, {}))["calm"] == "tagged"
        # The reading follows the verified write, so its bands can still be confirmed.
        undone = service.invoke(_UNDO, {"run_id": run["run_id"]})
        assert undone["result"]["restored"] == [str(paths["calm"])]
        assert paths["calm"].read_bytes() == original
        assert _groups(service.invoke(_READINGS, {}))["calm"] == "suggested"


def test_a_reading_of_another_model_is_never_written(tmp_path: Path) -> None:
    with mood_library(tmp_path, {"calm": _CALM}, profile="an-older-model") as (service, paths):
        preview = service.invoke(_PREVIEW, {"paths": [str(paths["calm"])]})
        assert preview["confirmation_id"] is None
        assert "mood model changed" in preview["items"][0]["message"]


def test_a_preview_as_a_run_reports_its_progress(tmp_path: Path) -> None:
    with mood_library(tmp_path, {"one": _CALM, "two": _CALM}) as (service, paths):
        run = service.submit_operation_run(
            _PREVIEW, {"paths": [str(path) for path in paths.values()]}
        )
        ended = service.get_operation_run(run["run_id"], wait_seconds=20)
        assert ended["status"] == "completed", ended
        assert ended["result"]["ready_count"] == 2
        assert (ended["progress"]["done"], ended["progress"]["total"]) == (2, 2)


@pytest.mark.allow_loopback
def test_the_readings_cross_http_mcp_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from beatneat.cli import main
    from beatneat.config import AppPaths

    with mood_library(tmp_path, {"calm": _CALM, "bands": _BANDS}) as (service, paths):
        direct = service.invoke(_READINGS, {"group": "suggested"})
        auth = {"Authorization": "Bearer fixture-mood-readings"}
        with TestClient(create_api_app(service, api_token="fixture-mood-readings")) as client:
            reply = client.post(
                "/v1/library/mood/readings", json={"group": "suggested"}, headers=auth
            )
            assert reply.status_code == 200, reply.text
            assert reply.json() == direct
            chosen = {"paths": [str(paths["calm"])]}
            planned = client.post("/v1/library/mood/batch/preview", json=chosen, headers=auth)
            assert planned.status_code == 200 and planned.json()["ready_count"] == 1

        async def read() -> dict[str, Any]:
            async with Client(create_mcp_server(service)) as mcp:
                answer = await mcp.call_tool("library_mood_readings", {"group": "suggested"})
                assert answer.is_error is False
                return json.loads(getattr(answer.content[0], "text", ""))

        assert asyncio.run(read()) == direct
        monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: service.paths))
        capsys.readouterr()
        arguments = ["automation", "call", _READINGS, "--input", json.dumps({"limit": 1})]
        assert main(arguments) == 0
        assert len(json.loads(capsys.readouterr().out)["items"]) == 1


def test_a_song_that_moved_is_not_called_unmeasured(tmp_path: Path) -> None:
    with mood_library(tmp_path, {"Moved": _CALM, "Gone": _CALM, "Kept": _CALM}) as (service, paths):
        there = paths["Moved"].with_name("Another Name.mp3")
        paths["Moved"].rename(there)
        service.scan(selected_files=[paths["Moved"], there])
        paths["Gone"].unlink()
        plan = service.invoke(_PREVIEW, {"paths": [str(path) for path in paths.values()]})
        messages = [item.get("message") for item in plan["items"]]
        gone = "This song is no longer at this place. It was moved, renamed or deleted."
        assert messages == [gone, gone, None]


def test_a_selection_names_the_files_that_are_not_measured(tmp_path: Path) -> None:
    with mood_library(tmp_path, {"Here": _CALM, "Gone": _CALM}) as (service, paths):
        paths["Gone"].unlink()
        service.scan(roots=[paths["Here"].parent])
        never = paths["Here"].with_name("Never Scanned.mp3")
        picture = paths["Here"].with_name("cover.txt")
        scope = {"paths": [str(path) for path in (paths["Here"], paths["Gone"], never, picture)]}
        plan = service.invoke("library.mood.batch.plan", {"scope": scope})
        assert (plan["total"], plan["potential_count"]) == (1, 1)
        assert plan["not_measured"] == [
            {"path": str(paths["Gone"]), "status": "gone"},
            {"path": str(never), "status": "not_in_library"},
            {"path": str(picture), "status": "not_in_library"},
        ]
        scope = {"paths": [str(paths["Here"])], "unmeasured_only": True}
        plan = service.invoke("library.mood.batch.plan", {"scope": scope})
        assert plan["not_measured"] == [{"path": str(paths["Here"]), "status": "measured_already"}]


def test_the_songs_without_a_reading_are_counted_by_reason(tmp_path: Path) -> None:
    saved = {"calm": _CALM, "bands": _BANDS, "unsure": _UNSURE, "offline": _CALM}
    with mood_library(tmp_path, saved) as (service, paths):
        first = service.invoke(_READINGS, {})["left_open"]
        # The seeded song of the Library was never measured.
        assert first == {"read": 4, "unread": {"not_measured": 1}, "without_mood": 2}
        failed = track_id(service, paths["calm"])
        with service.session_factory.begin() as session:
            session.execute(
                text("DELETE FROM track_mood_observations WHERE track_id = :song"), {"song": failed}
            )
            session.execute(
                text(
                    "INSERT INTO track_measurements (track_id, kind, size_bytes, modified_time_ns, "
                    "outcome, has_suggestion, measured_at) SELECT id, 'mood', size_bytes, "
                    "modified_time_ns, 'decode_failed', 0, '2026-12-24T00:00:00' "
                    "FROM inventory_records WHERE id = :song"
                ),
                {"song": failed},
            )
            session.execute(
                text(
                    "UPDATE inventory_records SET status = 'unavailable', error_message = :why "
                    "WHERE id = :song"
                ),
                {"song": track_id(service, paths["offline"]), "why": MISSING_FROM_SCAN_REASON},
            )
        # A file that is gone from a folder that is there is no longer a track of the Library.
        gone = service.invoke(_READINGS, {})["left_open"]
        unread = {"decode_failed": 1, "not_measured": 1}
        assert gone == {"read": 2, "unread": unread, "without_mood": 2}
        with service.session_factory.begin() as session:
            session.execute(text("UPDATE scan_roots SET available = 0"))
        offline = service.invoke(_READINGS, {})["left_open"]
        assert offline["unread"] == unread | {"unavailable": 1}
        # A file of another kind can't be measured at all.
        with service.session_factory.begin() as session:
            session.execute(
                text("UPDATE inventory_records SET filename = 'Other.wav' WHERE id = :song"),
                {"song": track_id(service, paths["offline"])},
            )
            session.execute(text("UPDATE inventory_records SET status = 'ok'"))
            session.execute(text("DELETE FROM track_mood_observations"))
        other = service.invoke(_READINGS, {})["left_open"]
        assert other["read"] == 0 and other["unread"]["unsupported_format"] == 1
        assert service.invoke(_READINGS, {"include_counts": False})["left_open"] is None
