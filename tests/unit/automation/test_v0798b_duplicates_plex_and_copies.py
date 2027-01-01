"""0.7.98 part B: the duplicates pass and Plex outages, numbered titles (ruling dh)
apart from copy markers, and replacement copies in managed recovery and the recycle bins.

Example: Plex answered 503 for 6+ hours and
library.duplicates.remove.batches.preview refused every group ``playlists_unreadable`` without
saying "Plex unavailable" (and remembered each refusal as a standing one); ruling (dh) names
distinct performances "Saint Stephen (2)", which the duplicates logic read as a copy marker; and
a clean copy of a damaged "Disco Lady" sat in ``M:\\@Recycle\\MP3 Cleaner Recovery``, which
needs_good_copy never searched. Synthetic MP3 files, temporary databases and fakes only.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _audit,
    _fingerprint,
    _mp3,
    _network,
    _scan,
    library,
)
from tests.unit.automation.test_v0782_batched_operations import _loose_pair

from beatneat.application import recovery_copy_search
from beatneat.application.batch_planning import RefusalMemory
from beatneat.application.replacement_copies import replacement_candidates
from beatneat.automation.runs import self_paused
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.domain.duplicate_copies import name_standardness, title_number


def _plex_on(service: AutomationService, music: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    from tests.unit.automation.test_v0745_plex_playlist_carry import FakePlex, Mapper

    from beatneat.application.plex_integration import PlexClient

    plex = FakePlex()
    client = PlexClient("http://127.0.0.1:32400", transport=plex)

    def configured(**_kwargs: object) -> tuple[UserSettings, PlexClient, Any]:
        return service._settings(), client, Mapper(music)

    monkeypatch.setattr(service, "_configured_plex", configured)
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(music),
            "plex_server_root": "/music",
        }
    )
    return plex


def test_plex_unavailable_pauses_the_preview_and_the_server_resumes_it(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    loose = _loose_pair(music)
    _scan(service, music)
    _network(monkeypatch)
    plex = _plex_on(service, music, monkeypatch)
    plex.unavailable = True
    answers = {"now": False}
    monkeypatch.setattr(service, "plex_answers", lambda: answers["now"])
    arguments = {"paths": [str(path) for path in loose]}

    paused = service.invoke("library.duplicates.remove.batches.preview", arguments)
    run = service.invoke(
        "operations.runs.submit",
        {"operation": "library.duplicates.remove.batches.preview", "arguments": arguments},
    )
    runs = service.operation_runs
    monkeypatch.setattr(runs, "_writes_accepted", lambda: True)
    monkeypatch.setattr(runs, "_plex_probe", lambda: answers["now"])
    waiting = runs.resume_unreachable_runs()
    answers["now"] = True
    plex.unavailable = False
    resumed = runs.resume_unreachable_runs()
    finished = service.invoke("operations.runs.get", {"run_id": run["run_id"]})

    assert next(iter(paused)) == "headline"
    assert paused["headline"].startswith("Plex unavailable")
    assert paused["paused"] is True and paused["stop_reason"] == "plex_unreachable"
    assert self_paused(paused) == "plex_unreachable"
    assert paused["batch_count"] == 0 and paused["confirmation_id"] is None
    assert RefusalMemory(service.session_factory).summary() == {}
    assert run["status"] == "paused" and run["stop_reason"] == "plex_unreachable", run
    assert waiting["waiting"][0]["reason"] == "plex_unreachable"
    assert [entry["run_id"] for entry in resumed["resumed"]] == [run["run_id"]]
    assert finished["status"] == "completed", finished
    assert finished["result"]["batch_count"] == 1


def test_refuse_names_plex_first_and_never_remembers_the_refusal(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    loose = _loose_pair(music)
    _scan(service, music)
    _network(monkeypatch)
    plex = _plex_on(service, music, monkeypatch)
    plex.add_track("100", "/music/Assorted/Rush - Tom Sawyer.mp3")
    plex.add_track("200", "/music/Assorted/Rush - Tom Sawyer-Copy(1).mp3")
    plex.add_playlist("9", "Rush", ["200"])
    plex.unavailable = True
    service.update_settings({"duplicates_plex_outage": "refuse"})
    arguments = {"paths": [str(path) for path in loose]}

    refused = service.invoke("library.duplicates.remove.batches.preview", arguments)
    plex.unavailable = False
    again = service.invoke("library.duplicates.remove.batches.preview", arguments)

    assert next(iter(refused)) == "headline"
    assert refused["headline"].startswith("Plex did not answer")
    assert refused["refused_by_reason"] == {"playlists_unreadable": 1}
    assert refused["plex_unavailable"]["groups_refused"] == 1
    assert RefusalMemory(service.session_factory).summary() == {}
    assert again["standing_refusal_count"] == 0 and again["batch_count"] == 1
    assert "headline" not in again


def test_numbered_titles_of_one_show_stay_apart_unless_their_audio_is_identical(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    show = music / "Bootlegs" / "1977-05-08 Barton Hall, Cornell University, Ithaca, NY"
    first = _mp3(
        show / "Grateful Dead - Saint Stephen.mp3",
        title="Saint Stephen",
        artist="Grateful Dead",
        album="1977-05-08 Barton Hall",
        marker=b"ONE!",
    )
    second = _mp3(
        show / "Grateful Dead - Saint Stephen (2).mp3",
        title="Saint Stephen (2)",
        artist="Grateful Dead",
        album="1977-05-08 Barton Hall",
        marker=b"TWO!",
    )
    # A real second copy of a file (identical audio) is still a copy.
    copy = show / "Grateful Dead - Jam (2).mp3"
    jam = _mp3(
        show / "Grateful Dead - Jam.mp3",
        title="Jam",
        artist="Grateful Dead",
        album="1977-05-08 Barton Hall",
        marker=b"JAM!",
    )
    shutil.copy2(jam, copy)
    from mutagen.id3 import ID3, TIT2

    tags = ID3(copy)
    tags.add(TIT2(encoding=3, text=["Jam (2)"]))
    tags.save(copy, v2_version=3)
    _scan(service, music)
    _fingerprint(service, [first, second], "same-performance-digest")
    groups = _audit(service)
    service.update_settings({"duplicate_copies_numbered_titles": "copy_marker"})
    before = _audit(service)

    apart = [group for group in groups if str(first) in [m["path"] for m in group["members"]]]
    assert apart and apart[0]["status"] == "keep_separate"
    assert apart[0]["reasons"][0]["code"] == "numbered_title"
    jams = [group for group in groups if str(jam) in [m["path"] for m in group["members"]]]
    assert jams and jams[0]["status"] == "copies"
    old = [group for group in before if str(first) in [m["path"] for m in group["members"]]]
    # Before 0.7.98 (copy_marker) the two performances' shared fingerprint made them copies.
    assert old and old[0]["status"] == "copies"


def test_the_numbered_title_helpers() -> None:
    assert title_number("Saint Stephen (2)") == ("Saint Stephen", 2)
    assert title_number("Saint Stephen") == ("Saint Stephen", None)
    assert title_number("Song (1)") == ("Song (1)", None)
    rendered = "Grateful Dead - Saint Stephen (2).flac"
    assert name_standardness(rendered, rendered) == 4
    assert name_standardness("Love Shack (2).mp3", "The B-52's - Love Shack.mp3") == 0
    assert UserSettings().duplicate_copies_numbered_titles == "distinct_performances"
    assert UserSettings().duplicates_plex_outage == "pause_and_resume"
    assert UserSettings().replacement_copy_search == "library_recovery_and_recycle"


def test_needs_good_copy_searches_managed_recovery_and_the_recycle_bin(
    library: tuple[AutomationService, Path],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    recovery_copy_search.clear_cache()
    # 0.8.37 (part LA): only this test's folders (a drive's own $RECYCLE.BIN is searched too).
    real_is_dir = recovery_copy_search._is_dir
    monkeypatch.setattr(
        recovery_copy_search,
        "_is_dir",
        lambda candidate: tmp_path in candidate.parents and real_is_dir(candidate),
    )
    damaged = _mp3(
        music / "Main Library" / "Johnnie Taylor - Disco Lady.mp3",
        title="Disco Lady",
        artist="Johnnie Taylor",
        album="Eargasm",
    )
    _scan(service, music)
    share = tmp_path / "share"
    recovery = share / "MP3 Cleaner Recovery" / "v0.7.98"
    recycled = share / "@Recycle" / "MP3 Cleaner Recovery" / "v0.6.24-production" / ("75ab81" * 5)
    clean = _mp3(
        recycled / "Johnnie Taylor - Disco Lady.mp3",
        title="Disco Lady",
        artist="Johnnie Taylor",
        kbps=320,
    )
    managed = _mp3(
        recovery / "duplicate-recovery" / ("ab" * 16) / "Johnnie Taylor - Disco Lady.mp3",
        title="Disco Lady",
        artist="Johnnie Taylor",
    )
    _mp3(recovery / "other" / "Johnnie Taylor - Disco Lady.mp3", title="x", frames=40)
    _mp3(recycled / "Someone Else - Disco Lady.mp3", title="Disco Lady", artist="Someone Else")
    service.update_settings({"backup_directory": str(recovery.parent)})
    folders = service._replacement_search_folders()
    entries = replacement_candidates(service.session_factory, [damaged], recovery_folders=folders)
    service.update_settings({"replacement_copy_search": "library_and_recovery"})
    recovery_only = service._replacement_search_folders()
    service.update_settings({"replacement_copy_search": "library_only"})
    nothing = service._replacement_search_folders()

    assert [location for _folder, location in folders] == ["managed_recovery", "recycle_bin"]
    (entry,) = entries
    found = {Path(item["path"]): item for item in entry["recovery_candidates"]}
    assert set(found) == {clean, managed}
    assert entry["recovery_candidates"][0]["path"] == str(clean)  # 320 kbps first
    assert found[clean]["location"] == "recycle_bin"
    assert found[managed]["location"] == "managed_recovery"
    assert "preview the replacement" in found[clean]["bring_back"]
    assert entry["follow_up"]["path"] == str(clean)
    assert [location for _folder, location in recovery_only] == ["managed_recovery"]
    assert nothing == []


def test_an_execute_pauses_at_the_batch_plex_stopped_answering_for(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    loose = _loose_pair(music)
    _scan(service, music)
    _network(monkeypatch)
    plex = _plex_on(service, music, monkeypatch)
    plex.add_track("100", "/music/Assorted/Rush - Tom Sawyer.mp3")
    plex.add_track("200", "/music/Assorted/Rush - Tom Sawyer-Copy(1).mp3")
    plex.add_playlist("9", "Rush", ["200"])
    answers = {"now": True}
    monkeypatch.setattr(service, "plex_answers", lambda: answers["now"])
    arguments = {"paths": [str(path) for path in loose], "synchronize_plex": False}
    plan = service.invoke("library.duplicates.remove.batches.preview", arguments)
    assert plan["batch_count"] == 1
    answers["now"] = False
    plex.unavailable = True

    result = service.invoke(
        "library.duplicates.remove.batches.execute",
        {
            "synchronize_plex": False,
            "batches": plan["batches"],
            "confirmation_id": plan["confirmation_id"],
        },
    )

    assert result["paused"] is True and result["stop_reason"] == "plex_unreachable"
    assert result["status"] == "paused"
    assert self_paused(result) == "plex_unreachable"
    assert result["headline"].startswith("Plex unavailable")
    assert [batch["status"] for batch in result["batches"]] == ["not_run"]
    assert result["files_removed"] == 0
    assert all(path.exists() for path in loose)
