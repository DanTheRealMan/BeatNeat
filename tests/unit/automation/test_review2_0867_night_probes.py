"""Probes of the second 0.8.67 review (T1064): measuring while a Library folder is away.

Invented songs only. The overnight suite's synthetic library (three tracks) and its clock.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import tempo_key_batch
from beatneat.automation.overnight_measure_operations import state_store, tick

from .test_overnight_measure import library
from .test_verify2_0865_one_bad_file_runs import DAY, NIGHT, TEMPO, Reads, _writer

__all__ = ["library"]


def _second_folder(service, seeded, songs: int) -> Path:
    root = seeded.source_path.parent
    other = root.with_name("z disk")
    other.mkdir()
    for index in range(songs):
        (other / f"Other {index}.mp3").write_bytes(seeded.source_path.read_bytes())
    service.scan(roots=[root, other])
    return other


def _run(service):
    return service.get_operation_run(state_store(service).load()["runs"]["tempo_key"])


def test_a_persons_run_waits_for_its_folder_instead_of_starting_again_and_again(
    library, monkeypatch
) -> None:
    """A person measures two folders, one is away: "paused, Reconnect or scan, then Continue".

    The server looks at such runs every 30 seconds (``resume_unreachable_runs``) and continues one
    once every folder its result names answers again. This result names none, so the run goes on
    at every look, while the folder is still away, for ever."""

    service, seeded, _calls = library
    other = _second_folder(service, seeded, 2)
    Reads(monkeypatch)
    _writer(service, monkeypatch)
    other.rename(other.with_name("Away"))
    run = service.invoke(TEMPO, {"scope": {"library": True}})
    assert run["status"] == "paused" and run["result"]["missing_folders"] == [str(other)]
    # A server that holds writing (the desktop never continues a run by itself).
    monkeypatch.setattr(service.operation_runs, "_writes_accepted", lambda: True)
    looks = [service.operation_runs.resume_unreachable_runs() for _ in range(3)]
    after = service.get_operation_run(run["run_id"])
    print("segments:", run["segment"], "->", after["segment"])
    assert [len(look["resumed"]) for look in looks] == [0, 0, 0]
    assert after["segment"] == run["segment"]


def test_a_share_lost_mid_run_stops_the_night_with_a_plex_folder_set(library, monkeypatch) -> None:
    """The Library is one folder on a share; the Plex folder in Settings is the folder above it.
    The share goes after the first song. Nothing of the run answers, so the night stops with its
    reason (Home's card, Continue). It says "completed": the Plex folder counts as a folder that
    still answers, because no song lies directly in it."""

    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    root = seeded.source_path.parent
    service.update_settings({"plex_enabled": True, "plex_windows_root": str(root.parent)})
    real, gone = tempo_key_batch._reachable_folder, []
    monkeypatch.setattr(
        tempo_key_batch, "_reachable_folder", lambda folder: not gone and real(folder)
    )
    reads.before[2] = lambda _path: (
        (gone.append(True) or (root.rename(root.with_name("Away")) and None))
        or TempoKeyMeasurement("decode_failed")
    )
    tick(service, now=NIGHT)
    run = _run(service)
    print(run["status"], run.get("result"), run.get("error"))
    assert run["status"] == "failed" and run["controls"]["continue"]


def test_a_night_whose_songs_are_all_on_the_missing_share_says_so_and_takes_them_next_time(
    library, monkeypatch
) -> None:
    """A small folder is measured already; every song still to measure is on the share, which is
    away at 02:01. Another Library folder answers, so the night ends as any night with a missing
    folder: it names the folder and how many songs wait, records nothing for them, and the next
    night measures them. A card every morning for a folder gone for good would help nobody."""

    service, seeded, _calls = library
    Reads(monkeypatch)
    _writer(service, monkeypatch)
    tick(service, now=NIGHT)
    tick(service, now=NIGHT + timedelta(minutes=2))
    other = _second_folder(service, seeded, 4)
    away = other.with_name("Away")
    other.rename(away)
    tick(service, now=NIGHT + DAY)
    run = _run(service)
    away.rename(other)
    assert run["status"] == "completed" and run["result"]["measured"] == 0
    assert run["result"]["waiting_count"] == 4
    assert str(other) in run["result"]["left_out_note"]
    tick(service, now=NIGHT + DAY + timedelta(minutes=2))
    tick(service, now=NIGHT + 2 * DAY)
    assert _run(service)["result"]["measured"] == 4


def test_a_persons_run_names_the_missing_folder_and_never_its_drive(library, monkeypatch) -> None:
    service, seeded, _calls = library
    other = _second_folder(service, seeded, 2)
    Reads(monkeypatch)
    _writer(service, monkeypatch)
    away = other.with_name("Away")
    other.rename(away)
    run = service.invoke(TEMPO, {"scope": {"library": True}})
    assert run["result"]["unreachable"] == {"roots": [str(other)]}
    monkeypatch.setattr(service.operation_runs, "_writes_accepted", lambda: True)
    assert not service.operation_runs.resume_unreachable_runs()["resumed"]
    away.rename(other)
    (resumed,) = service.operation_runs.resume_unreachable_runs()["resumed"]
    assert resumed["run_id"] == run["run_id"]

    service.operation_runs.wait(run["run_id"], 30)
    done = service.get_operation_run(run["run_id"])
    assert done["status"] == "completed" and "missing_folders" not in done["result"]
