"""Looking for songs to trim through the operations (0.9.1).

The trim itself is another part's work: here it is only checked that each finding carries the
request it takes.
"""

from __future__ import annotations

import json
import wave
from array import array
from collections.abc import Iterator
from math import pi, sin
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from beatneat.audio.quality_analysis import resolve_ffmpeg
from beatneat.automation import audio_trim_find_operations as operations
from beatneat.automation.lanes import CACHE_ONLY_OPERATIONS, RESEARCH_OPERATIONS
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.audio_trim_repository import AudioTrimRepository, FileKey, NewFinding
from beatneat.db.inventory_scope import (
    MISSING_FROM_SCAN_REASON,
    UNREACHABLE_AT_SCAN_REASON,
    normalize_path,
)
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.audio_trim import TrimRequest
from beatneat.domain.scope import ScanRoot

_RATE = 8_000


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AutomationService]:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    settings = UserSettings(decode_verify_workers=1)
    monkeypatch.setattr(opened, "_settings", lambda: settings)
    yield opened
    opened.close()


def _tone(path: Path, *, before: float, sound: float = 20.0) -> Path:
    """A plain tone after some silence: no add-on is needed to make or to measure it."""

    path.parent.mkdir(parents=True, exist_ok=True)
    values = array("h", bytes(2 * round(before * _RATE)))
    values.extend(round(8_000 * sin(2 * pi * 400 * k / _RATE)) for k in range(round(sound * _RATE)))
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(_RATE)
        stream.writeframes(values.tobytes())
    return path


def _register(service: AutomationService, path: Path) -> None:
    facts = path.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=facts.st_size, modified_time_ns=facts.st_mtime_ns, status="ok"
        )


def _finding(service: AutomationService, number: int, **changed: Any) -> None:
    """One stored finding whose file the Library knows; the file itself is not needed."""

    path = Path(f"C:/Music/Song {number}.mp3")
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=1_000, modified_time_ns=5, status="ok"
        )
        key = FileKey(normalize_path(path), 1_000, 5)
        values: dict[str, Any] = {
            "sample_rate": 44_100,
            "total_samples": 44_100 * 200,
            "keep_from": 44_100 * 4,
            "keep_to": 44_100 * 200,
            "start_reason": "silence",
            "end_reason": None,
            "confidence": "sure",
            "offer": "trim",
            "identity": f"audio {number}",
            "evidence": {"reasons": ["4.5 s of digital silence before the first sound."]},
            **changed,
        }
        AudioTrimRepository(session).save_findings([key], [NewFinding(key, str(path), **values)])


def _other_copy(service: AutomationService) -> dict[str, str]:
    """Another copy the Library has, to compare with."""

    path = Path("C:/Music/Other.flac")
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=9_000, modified_time_ns=5, status="ok"
        )
    return {
        "offer": "compare",
        "confidence": "check",
        "copy_path": path.as_posix(),
        "copy_key": normalize_path(path),
    }


def test_the_songs_out_of_reach_are_counted_before_a_look_and_in_its_result(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.10: no look opens them, so nothing else names them. A song that is gone is counted
    apart, and one that the scan could not read is looked at."""

    here, away, gone, failed = songs = [tmp_path / f"{n}.wav" for n in range(4)]
    for song in songs:
        _register(service, _tone(song, before=0, sound=1))
    with service.session_factory.begin() as session:
        inventory = InventoryRepository(session)
        inventory.mark_source_unavailable(path=away, reason=UNREACHABLE_AT_SCAN_REASON)
        inventory.mark_source_unavailable(path=gone, reason=MISSING_FROM_SCAN_REASON)
        session.execute(
            text("UPDATE inventory_records SET status='error' WHERE path=:path"),
            {"path": str(failed)},
        )
    looked: list[int] = []

    class Finder:
        def __init__(self, *_args: Any, **_options: Any) -> None:
            pass

        def run(self, scope: list[int], **_options: Any) -> dict[str, Any]:
            looked.append(len(scope))
            return {"scope_count": len(scope)}

    monkeypatch.setattr(operations, "TrimFinder", Finder)
    monkeypatch.setattr(operations, "resolve_ffmpeg", lambda _choice: Path("ffmpeg"))

    def numbers(**scope: Any) -> tuple[int, int]:
        options = {"paths": None, "again": False, "only_unreadable": False, **scope}
        found = operations.find_trims(service, is_cancelled=None, progress=None, **options)
        return found["out_of_reach_count"], found["gone_count"]

    page = service.invoke("audio.trim.findings")
    assert (page["out_of_reach_count"], page["gone_count"]) == (1, 1)
    assert numbers() == (1, 1)
    assert numbers(paths=[here, away]) == (1, 0)
    assert numbers(only_unreadable=True) == (0, 0)
    assert looked == [2, 1, 0]


def test_a_run_finds_silence_and_never_writes_a_song(
    service: AutomationService, tmp_path: Path
) -> None:
    if resolve_ffmpeg(None) is None:
        pytest.skip("ffmpeg is unavailable")
    root = tmp_path / "Music"
    with service.session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
    late = _tone(root / "Late.wav", before=4)
    for path in (
        late,
        _tone(root / "Plain.wav", before=0),
        _tone(tmp_path / "Other.wav", before=9),
    ):
        _register(service, path)
    original = late.read_bytes()
    service.operation_runs.background = True
    run = service.submit_operation_run("audio.trim.find")
    finished = service.get_operation_run(run["run_id"], wait_seconds=60)
    assert finished["status"] == "completed", finished
    result = finished["result"]
    assert (result["scope_count"], result["read"], result["found"]) == (2, 2, 1)
    assert late.read_bytes() == original

    page = service.invoke("audio.trim.findings")
    (item,) = page["items"]
    assert (page["total"], page["measured_files"]) == (1, 2)
    assert page["counts"] == {"reasons": {"silence": 1}, "confidences": {"sure": 1}}
    assert (item["path"], item["confidence_label"]) == (str(late), "Sure")
    assert item["removed_start_seconds"] == pytest.approx(3.5, abs=0.02)
    assert item["removed_end_seconds"] == 0
    request = TrimRequest.from_document(item["request"])
    assert (request.size_bytes, request.modified_time_ns) == (
        late.stat().st_size,
        late.stat().st_mtime_ns,
    )
    assert request.start_reason == "silence"

    only = service.invoke("audio.trim.find", {"paths": [str(root / "Plain.wav")]})
    assert (only["scope_count"], only["reused"], only["found"]) == (1, 1, 0)
    assert service.invoke("audio.trim.findings")["total"] == 1


def test_findings_are_filtered_paged_and_put_aside(service: AutomationService) -> None:
    _finding(service, 1)
    _finding(
        service,
        2,
        start_reason="previous_song",
        **_other_copy(service),
        evidence={"reasons": ["Another song."], "overlap_start_seconds": 1.5},
    )
    _finding(service, 3, confidence="likely")

    def ids(**arguments: Any) -> list[int]:
        return [item["id"] for item in service.invoke("audio.trim.findings", arguments)["items"]]

    assert ids() == [1, 2, 3]
    assert ids(limit=1, offset=1) == [2]
    assert ids(reasons=["previous_song"]) == [2]
    assert ids(reasons=["compare", "silence"]) == [1, 2, 3]
    assert ids(confidences=["sure", "likely"]) == [1, 3]
    assert ids(ids=[3]) == [3]
    radio = service.invoke("audio.trim.findings", {"ids": [2]})["items"][0]
    assert (radio["overlap_start_seconds"], radio["confidence_label"]) == (1.5, "Check it yourself")
    assert (radio["offer"], radio["other_copy"]) == ("compare", "C:/Music/Other.flac")
    # Trimming it is possible, for somebody who asks for it.
    assert radio["request"]["start_reason"] == "previous_song"

    assert service.invoke("audio.trim.dismiss", {"ids": [1, 2]}) == {
        "changed": 2,
        "state": "dismissed",
    }
    assert ids() == [3]
    assert ids(state="dismissed") == [1, 2]
    assert service.invoke("audio.trim.dismiss", {"ids": [1], "restore": True})["changed"] == 1
    assert ids() == [1, 3]


def test_a_finding_whose_file_changed_is_not_offered(service: AutomationService) -> None:
    _finding(service, 1)
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=Path("C:/Music/Song 1.mp3"), size_bytes=900, modified_time_ns=6, status="ok"
        )
    assert service.invoke("audio.trim.findings")["total"] == 0
    assert service.invoke("audio.trim.findings", {"state": "dismissed"})["total"] == 0


def test_two_copies_to_compare_have_no_request_without_a_cut(service: AutomationService) -> None:
    for number, cut in ((1, False), (2, True)):
        _finding(
            service,
            number,
            keep_from=44_100 * 4 if cut else 0,
            start_reason="previous_song" if cut else None,
            **_other_copy(service),
        )
    page = service.invoke("audio.trim.findings", {"reasons": ["compare"]})
    assert [item["request"] is None for item in page["items"]] == [True, False]
    assert page["counts"]["reasons"] == {"compare": 2, "previous_song": 1}
    assert page["items"][0]["kept_seconds"] == page["items"][0]["length_seconds"]


def test_files_that_could_not_be_read_are_counted_and_looked_at_again(
    service: AutomationService, tmp_path: Path
) -> None:
    if resolve_ffmpeg(None) is None:
        pytest.skip("ffmpeg is unavailable")
    root = tmp_path / "Music"
    with service.session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
    good, broken = _tone(root / "Good.wav", before=4), root / "Broken.wav"
    broken.write_bytes(b"not audio" * 4_000)
    for path in (good, broken):
        _register(service, path)
    result = service.invoke("audio.trim.find")
    assert (result["read"], result["unreadable"], result["found"]) == (2, 1, 1)
    page = service.invoke("audio.trim.findings")
    assert (page["measured_files"], page["unreadable_files"]) == (1, 1)

    again = service.invoke("audio.trim.find", {"paths": [str(good)], "again": True})
    assert (again["scope_count"], again["read"], again["reused"]) == (1, 1, 0)
    only = service.invoke("audio.trim.find", {"only_unreadable": True})
    assert (only["scope_count"], only["read"], only["unreadable"]) == (1, 1, 1)
    only = service.invoke("audio.trim.find", {"paths": [str(good)], "only_unreadable": True})
    assert only["scope_count"] == 0
    # Once the Library knows better bytes it is no longer one of them.
    _register(service, _tone(broken, before=0))
    assert service.invoke("audio.trim.findings")["unreadable_files"] == 0


@pytest.mark.parametrize(
    "odd",
    [
        {"evidence": {"reasons": 5}},
        {"evidence": {"reasons": ["Right.", 7, None, "\udc81"]}},
        {"evidence": {"overlap_start_seconds": "soon", "overlap_end_seconds": [1]}},
        {"evidence_document": '{"recording_seconds":1e999,"overlap_end_seconds":-1e999}'},
        {"path": "   "},
    ],
)
def test_an_odd_record_is_its_own_result_and_never_stops_the_page(
    service: AutomationService, odd: dict[str, Any]
) -> None:
    for number in (1, 2, 3):
        _finding(service, number)
    path = odd.get("path")
    if "evidence" in odd:
        _finding(service, 2, **odd)
    with service.session_factory.begin() as session:
        for column in {"path", "evidence_document"} & odd.keys():
            session.execute(
                text(f"UPDATE audio_trim_findings SET {column} = :odd WHERE id = 2"),
                {"odd": odd[column]},
            )
        session.execute(
            text("UPDATE inventory_records SET title = :odd, artist = :other WHERE id = 2"),
            {"odd": b"\x00\xff", "other": "<b>" + "\U0001f3b5" * 3_000},
        )
    answer = service.invoke("audio.trim.findings")
    assert [item["id"] for item in answer["items"]] == [1, 2, 3]
    one, two, three = answer["items"]
    assert one["request"] and three["request"]
    assert {*one} == {*two}
    assert two["title"] is None
    assert (two["problem"] is None) == (path is None)
    if path is not None:
        assert two["request"] is None
        assert "Look for songs to trim again" in two["reasons"][0]
    for name in ("overlap_start_seconds", "overlap_end_seconds"):
        assert two[name] == 0.0
    # The answer goes through the API as it is.
    json.dumps(answer, ensure_ascii=False, allow_nan=False).encode("utf-8")


@pytest.mark.parametrize(
    ("operation", "arguments", "message"),
    [
        ("audio.trim.findings", {"limit": 501}, "1-500"),
        ("audio.trim.findings", {"offset": -1}, "0 or later"),
        ("audio.trim.findings", {"state": "done"}, "`state`"),
        ("audio.trim.findings", {"reasons": ["noise"]}, "`reasons`"),
        ("audio.trim.findings", {"confidences": ["certain"]}, "`confidences`"),
        ("audio.trim.dismiss", {"ids": []}, "1-1000"),
    ],
)
def test_wrong_arguments_are_refused(
    service: AutomationService, operation: str, arguments: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        service.invoke(operation, arguments)


def test_nothing_runs_without_ffmpeg_or_the_writing_role(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(operations, "resolve_ffmpeg", lambda _configured: None)
    with pytest.raises(ValueError, match="ffmpeg executable in Settings"):
        service.invoke("audio.trim.find")
    monkeypatch.setattr(service, "derived_writes_allowed", lambda: False)
    with pytest.raises(ValueError, match="needs it to keep what it finds"):
        service.invoke("audio.trim.find")
    with pytest.raises(ValueError, match="Nothing was changed"):
        service.invoke("audio.trim.dismiss", {"ids": [1]})


def test_the_search_runs_beside_other_work_and_full_auto_never_starts_it() -> None:
    assert "audio.trim.find" in RESEARCH_OPERATIONS & CACHE_ONLY_OPERATIONS
    source = Path(operations.__file__).parents[1]
    for path in source.rglob("full_auto*.py"):
        assert "audio.trim" not in path.read_text(encoding="utf-8")
