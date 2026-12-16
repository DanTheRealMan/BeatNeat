"""Third independent check of 0.8.65's "one unreadable file" part: outages, Pause and nights.

Uses the overnight suite's synthetic library (three tracks) and its clock.
"""

from __future__ import annotations

from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import overnight_measure_operations, tempo_key_batch
from beatneat.automation.overnight_measure_operations import state_store, tick
from beatneat.automation.service import AutomationService

from .test_overnight_measure import ZONE, _nightly, library

__all__ = ["library"]

TEMPO = "library.tempo_key.batch.measure"
NIGHT = datetime(2026, 12, 5, 2, 1, tzinfo=ZONE)
DAY = timedelta(days=1)
# A completed measurement carries the current vote. A result without counts
# represents an earlier rule, which a nightly pass deliberately measures again.
GOOD = TempoKeyMeasurement(
    "measured",
    123.4,
    "F# minor",
    45.0,
    pcm_sha256=("a" * 64, "b" * 64, "c" * 64),
    windows_read=3,
    bpm_agreements=2,
    key_agreements=2,
    bpm_confidence="supported",
)


class Reads:
    """Counts the decodes and can act before one of them (an outage, a Pause, a failure)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.seen: Counter[str] = Counter()
        self.kept: Counter[str] = Counter()
        self.before: dict[int, object] = {}
        self.total = 0
        monkeypatch.setattr(tempo_key_batch, "analyse_file", self._analyse)
        monkeypatch.setattr(tempo_key_batch, "_CHECKPOINT_TRACKS", 1)

    def _analyse(self, path: Path, **_options: object) -> TempoKeyMeasurement:
        self.total += 1
        self.seen[path.name] += 1
        act = self.before.pop(self.total, None)
        answer = act(path) if callable(act) else None
        if answer is None:
            self.kept[path.name] += 1
            return GOOD
        return answer


def _writer(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> None:
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    _nightly(service)


def _latest(service: AutomationService) -> str:
    (run,) = service.list_operation_runs(operation=TEMPO, limit=1)["runs"]
    return str(run["run_id"])


def _measured(service: AutomationService, run_id: str) -> dict[str, str]:
    page = service.invoke("library.tempo_key.batch.results", {"run_id": run_id})
    return {Path(item["path"]).name: item["status"] for item in page["items"]}


def test_an_outage_between_two_segments_skips_nothing(library, monkeypatch) -> None:
    """Pause; the folder goes; Continue while it is away (twice); it returns; Continue."""

    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    reads.before[1] = lambda _path: service.pause_operation_run(_latest(service)) and None
    run = service.invoke(TEMPO, {"scope": {"library": True}})
    assert run["status"] == "paused"
    root = seeded.source_path.parent
    away = root.with_name("Away")
    root.rename(away)
    service.scan(roots=[root])
    for _ in range(2):
        before = reads.total
        run = service.resume_operation_run(run["run_id"])
        assert run["status"] == "failed" and run["controls"]["continue"], run
        assert "reachable" in run["error"]["message"]
        assert reads.total == before
    away.rename(root)
    run = service.resume_operation_run(run["run_id"])
    assert run["status"] == "completed", run["error"]
    assert set(_measured(service, run["run_id"]).values()) == {"measured"}
    assert len(reads.kept) == 3 and set(reads.kept.values()) == {1}, reads.kept


def test_a_folder_that_is_away_ends_the_run_after_one_track(library, monkeypatch) -> None:
    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    asked: list[Path] = []
    real = tempo_key_batch.require_reachable_root

    def counting(path: Path, roots: object) -> None:
        asked.append(path)
        real(path, roots)  # type: ignore[arg-type]

    monkeypatch.setattr(tempo_key_batch, "require_reachable_root", counting)
    root = seeded.source_path.parent
    root.rename(root.with_name("Away"))
    run = service.invoke(TEMPO, {"scope": {"library": True}})
    assert run["status"] == "failed" and reads.total == 0
    assert len(asked) == 2 and len(set(asked)) == 1, asked


def test_a_pause_between_a_failed_read_and_its_retry_is_kept(library, monkeypatch) -> None:
    service, _seeded, _calls = library
    reads = Reads(monkeypatch)

    def fail_and_pause(_path: Path) -> TempoKeyMeasurement:
        service.pause_operation_run(_latest(service))
        return TempoKeyMeasurement("decode_failed")

    reads.before[1] = fail_and_pause
    run = service.invoke(TEMPO, {"scope": {"library": True}})
    assert run["status"] == "paused" and reads.total == 1, (run["status"], reads.seen)
    run = service.resume_operation_run(run["run_id"])
    assert run["status"] == "completed" and run["result"]["measured"] == 3


def test_a_file_that_always_fails_is_read_twice_and_no_more(library, monkeypatch) -> None:
    service, _seeded, _calls = library
    reads = Reads(monkeypatch)
    failed = TempoKeyMeasurement("decode_failed")
    reads.before = {1: lambda _p: failed, 2: lambda _p: failed}
    run = service.invoke(TEMPO, {"scope": {"library": True}})
    assert run["status"] == "completed" and run["result"]["measured"] == 2
    assert sorted(reads.seen.values()) == [1, 1, 2]
    # The next unmeasured pass takes it again, and only it.
    again = service.invoke(TEMPO, {"scope": {"library": True, "unmeasured_only": True}})
    assert again["result"]["total"] == again["result"]["measured"] == 1


def test_a_decoder_that_fails_to_start_once_does_not_cost_the_night(library, monkeypatch) -> None:
    """Windows can refuse to start one process (memory, a virus scan) and start the next."""

    service, _seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    reads.before[2] = lambda _path: TempoKeyMeasurement("unavailable")
    tick(service, now=NIGHT)
    tick(service, now=NIGHT + timedelta(minutes=5))
    assert len(reads.kept) == 3, reads.kept


def test_a_decoder_that_cannot_start_twice_leaves_the_track_as_pending(
    library, monkeypatch
) -> None:
    service, _seeded, _calls = library
    reads = Reads(monkeypatch)
    failed = TempoKeyMeasurement("unavailable")
    reads.before = {1: lambda _path: failed, 2: lambda _path: failed}
    run = service.invoke(TEMPO, {"scope": {"library": True}})
    assert run["status"] == "failed" and run["controls"]["continue"], run
    assert reads.total == 2 and set(reads.seen.values()) == {2}
    assert _measured(service, run["run_id"]) == {}
    resumed = service.resume_operation_run(run["run_id"])
    assert resumed["status"] == "completed" and resumed["result"]["measured"] == 3


@pytest.mark.parametrize(("action", "status"), [("pause", "paused"), ("cancel", "cancelled")])
def test_a_decoder_start_retry_wait_honors_the_run_controls(
    library, monkeypatch, action, status
) -> None:
    service, _seeded, _calls = library
    reads = Reads(monkeypatch)
    reads.before[1] = lambda _path: TempoKeyMeasurement("unavailable")
    waits: list[float] = []
    control = getattr(service, f"{action}_operation_run")
    original = tempo_key_batch.time

    def wait_then_stop(seconds: float) -> None:
        waits.append(seconds)
        control(_latest(service))

    monkeypatch.setattr(
        tempo_key_batch, "time", SimpleNamespace(**(vars(original) | {"sleep": wait_then_stop}))
    )
    run = service.invoke(TEMPO, {"scope": {"library": True}})
    assert run["status"] == status and reads.total == 1, (run, reads.seen)
    assert len(waits) == 1 and 0 < waits[0] <= 0.1
    if action == "pause":
        resumed = service.resume_operation_run(run["run_id"])
        assert resumed["status"] == "completed" and resumed["result"]["measured"] == 3


def _failed_night(service: AutomationService, seeded, reads: Reads) -> str:
    root = seeded.source_path.parent
    away = root.with_name("Away")
    reads.before[reads.total + 2] = lambda _path: (
        root.rename(away) and TempoKeyMeasurement("decode_failed")
    )
    tick(service, now=NIGHT)
    run_id = str(state_store(service).load()["runs"]["tempo_key"])
    away.rename(root)
    assert service.get_operation_run(run_id)["status"] == "failed"
    return run_id


def test_the_owners_pause_holds_every_night_and_after_a_restart(library, monkeypatch) -> None:
    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    failed = _failed_night(service, seeded, reads)
    reads.before[reads.total + 1] = lambda _p: (
        service.pause_operation_run(_latest(service)) and None
    )
    paused = service.resume_operation_run(failed)
    assert paused["status"] == "paused"
    before = reads.total
    for night in range(1, 4):
        assert tick(service, now=NIGHT + night * DAY)["status"] == "held"
    with closing(AutomationService.open(seeded.app_paths)) as restarted:
        _writer(restarted, monkeypatch)
        monkeypatch.setattr(restarted.operation_runs, "_writes_accepted", lambda: True)
        passed = restarted.operation_runs.resume_drained_runs()
        assert not passed["resumed"], passed
        for night in range(4, 6):
            assert tick(restarted, now=NIGHT + night * DAY)["status"] == "held"
        assert reads.total == before
        assert restarted.get_operation_run(paused["run_id"])["status"] == "paused"
        done = restarted.resume_operation_run(paused["run_id"])
        assert done["status"] == "completed", done["error"]
        assert len(reads.kept) == 3 and set(reads.kept.values()) == {1}, reads.kept
        night = tick(restarted, now=NIGHT + 7 * DAY)
        assert night["steps"] == [
            {"action": "start", "kind": "tempo_key", "outcome": "nothing_to_measure"}
        ]


@pytest.mark.parametrize("first", ["failed", "paused"])
def test_starting_over_never_blocks_the_next_night(library, monkeypatch, first) -> None:
    """Start over: a paused run is cancelled first, a failed one is left as it is."""

    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    run_id = _failed_night(service, seeded, reads)
    if first == "paused":
        reads.before[reads.total + 1] = lambda _p: (
            service.pause_operation_run(_latest(service)) and None
        )
        run_id = service.resume_operation_run(run_id)["run_id"]
        service.cancel_operation_run(run_id)
    scope = {"scope": {"library": True, "unmeasured_only": True}}
    fresh = service.submit_operation_run(TEMPO, scope, transport="desktop")
    assert fresh["status"] == "completed"
    newcomer = seeded.source_path.with_name("09 New.mp3")
    newcomer.write_bytes(seeded.source_path.read_bytes())
    service.scan(selected_files=[newcomer])
    night = tick(service, now=NIGHT + DAY)
    assert night["steps"] == [{"action": "start", "kind": "tempo_key", "outcome": "done"}], night
    assert reads.kept["09 New.mp3"] == 1


def test_a_measurement_refused_before_any_work_stays_refused(library, monkeypatch) -> None:
    """The join's change for playlist jobs must not reach a measurement."""

    from beatneat.automation import mood_batch

    service, _seeded, _calls = library

    def refuse() -> None:
        raise ValueError("Install the mood add-on first.")

    monkeypatch.setattr(mood_batch, "require_mood_enabled", lambda: None)
    real = mood_batch.MoodBatchOperations.measure

    def measure(self, scope, controls):
        monkeypatch.setattr(mood_batch, "require_mood_enabled", refuse)
        return real(self, scope, controls)

    monkeypatch.setattr(mood_batch.MoodBatchOperations, "measure", measure)
    run = service.submit_operation_run("library.mood.batch.measure", {"scope": {"library": True}})
    assert run["status"] == "refused", run
    assert run["error"]["message"] == "Install the mood add-on first."
    assert not run["controls"]["continue"]


@pytest.mark.parametrize(
    ("scan", "new_name"),
    [
        ("new", "A new place"),
        ("new", "z new place"),
        ("both", "A new place"),
        ("both", "z new place"),
    ],
    ids=["new-before", "new-after", "both-before", "both-after"],
)
def test_a_library_that_moved_is_measured_in_its_new_place(
    library, monkeypatch, new_name, scan
) -> None:
    """The folder comes back under another letter (here: another name) and is scanned there.
    The night after, its tracks are measured, whatever is left of the old place."""

    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    root = seeded.source_path.parent
    moved = root.with_name(new_name)
    # Linux reads capitals before small letters: the names are in the same order everywhere.
    assert (new_name < root.name) == new_name.startswith("A")
    root.rename(moved)
    service.scan(roots=[moved] if scan == "new" else [root, moved])
    for night in range(3):
        tick(service, now=NIGHT + night * DAY)
    run = service.get_operation_run(state_store(service).load()["runs"]["tempo_key"])
    assert len(reads.kept) == 3, (run["status"], run["error"])


@pytest.mark.parametrize(
    "gone",
    [
        "first",
        "last",
    ],
)
def test_a_second_folder_gone_for_good_does_not_stop_the_other(library, monkeypatch, gone) -> None:
    """Two Library folders; one (a removed disk) never comes back. Three nights."""

    service, seeded, _calls = library
    reads = Reads(monkeypatch)
    _writer(service, monkeypatch)
    root = seeded.source_path.parent
    other = root.with_name("A disk" if gone == "first" else "z disk")
    assert (other.name < root.name) == (gone == "first")  # on Linux too (capitals come first)
    other.mkdir()
    for name in ("90 Other.mp3", "91 Other.mp3"):
        (other / name).write_bytes(seeded.source_path.read_bytes())
    service.scan(roots=[root, other])
    other.rename(root.with_name("Removed"))
    for night in range(3):
        tick(service, now=NIGHT + night * DAY)
    run = service.get_operation_run(state_store(service).load()["runs"]["tempo_key"])
    assert len(reads.kept) == 3, (run["status"], run["error"], reads.kept)
    assert run["status"] == "completed"
    assert run["result"]["missing_folders"] == [str(other)]
    assert run["result"]["left_out_note"].count(str(other)) == 1
