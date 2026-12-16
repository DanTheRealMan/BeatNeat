"""0.7.92 (finding 7): deploying while a tranche job runs.

A group's ``library.tranche.execute`` "rest" ran for 10+ hours and deploys waited for it. These
tests run the real job (the synthetic UAT seed, the real Full Auto with offline fakes for
artwork, research and Plex, the real writer lease and startup recovery) as an operation run in
one server, drain that server with ``stop_runs`` between two tracks of a Full Auto batch, close
it, open a second server on the same database and let it resume the run on its own; and they
check that what was written before the drain is never written again (the job's item states, the
file bytes, the transaction journal), that the rest is written, that the Plex check, the pilot
verification and the unwritten check run over every item, and that the resumed run shares the
lanes with research exactly as a submitted one does. A server killed without a drain leaves an
interrupted run that is resumed by hand as a new run (``resumed_from``) without a second write,
and a record step stops between decisions.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0737_reviewed_artwork_evidence import _second_track
from tests.unit.automation.test_v0782_full_auto_plan import enable
from tests.unit.automation.test_v0782_tranche_jobs import Library

import beatneat.automation.tranche_operations as tranche_module
from beatneat import cli
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.automation.tranche_operations import TrancheOperations

RELEASE = "87654321-4321-4321-8321-cba987654321"  # the synthetic research's release


def _sha(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _until(condition: Callable[[], bool], timeout: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


class Deploy:
    """One library, a server that drains with ``stop_runs`` and the server that starts next."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        self.monkeypatch = monkeypatch
        self.seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
        self.service = AutomationService.open(self.seeded.app_paths)
        enable(self.service, self.seeded, monkeypatch)
        self.paths = [
            self.seeded.source_path,
            _second_track(self.service, self.seeded, "B"),
            _second_track(self.service, self.seeded, "C"),
        ]
        # A researched track outside the tranche (research may run on it beside the job).
        self.outside = _second_track(self.service, self.seeded, "D")
        self.lease: Any = None
        self.exited = threading.Event()
        self.plex_checked: list[list[str]] = []
        self._install_plex()

    def items(self, *, pilot: tuple[int, ...] = ()) -> list[dict[str, Any]]:
        return [
            {
                "path": str(path),
                "decision": "candidate",
                "release_id": RELEASE,
                "note": f"The first release ({index}).",
                **({"pilot": True} if index in pilot else {}),
            }
            for index, path in enumerate(self.paths)
        ]

    def _install_plex(self) -> None:
        """The tranche's Plex step against a Plex that finds every written file synchronized
        (Full Auto's own Plex passes stay off, as everywhere in the tranche tests)."""

        original = TrancheOperations._step_plex
        checked = self.plex_checked

        def plex_step(operations: TrancheOperations, context: Any) -> dict[str, Any]:
            service = operations._service
            settings = service._settings().model_copy(
                update={"plex_enabled": True, "plex_sync_mode": "automatic"}
            )

            def plex_check(paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
                checked.append([str(path) for path in paths])
                return {
                    "items": [
                        {"requested_path": str(path), "path": str(path), "status": "synchronized"}
                        for path in paths
                    ],
                    "not_in_plex_folders": [],
                }

            with self.monkeypatch.context() as patched:
                patched.setattr(service, "_settings", lambda: settings)
                patched.setattr(service, "plex_check", plex_check)
                return original(operations, context)

        self.monkeypatch.setattr(TrancheOperations, "_step_plex", plex_step)

    def start(self) -> None:
        """Start the server as ``automation api`` does: the writer lease, startup recovery,
        background runs that resume what a drain paused."""

        self.lease = cli._start_writer_lease(self.service, "automation API server", "test api")
        assert self.service.writer_readiness is not None
        assert self.service.writer_readiness.wait_for_recovery(30)
        self.service.writer_readiness.exit_hook = self.exited.set
        self.service.operation_runs.serve(resume_after_restart=True)

    def exit(self) -> None:
        """The drained server's process ends: the lease is released, the database closed."""

        if self.lease is not None:
            self.lease.stop()
            self.lease = None
        self.service.close()

    def restart(self) -> AutomationService:
        self.exit()
        self.exited = threading.Event()
        self.service = AutomationService.open(self.seeded.app_paths)
        enable(self.service, self.seeded, self.monkeypatch)
        return self.service

    def submit(self, items: list[dict[str, Any]]) -> str:
        preview = self.service.preview_tranche(items, name="deploy")
        assert preview["problems"] == [], preview["problems"]
        run = self.service.invoke(
            "operations.runs.submit",
            {
                "operation": "library.tranche.execute",
                "arguments": {
                    "items": items,
                    "confirmation_id": preview["confirmation_id"],
                    "name": "deploy",
                },
            },
        )
        assert run["status"] == "running", run
        return str(run["run_id"])

    def gate_full_auto(
        self, *, at_track: int, die: bool = False
    ) -> tuple[threading.Event, threading.Event, list[list[str]]]:
        """Hold Full Auto when it starts the track numbered ``at_track`` (0-based) of a batch:
        ``reached`` is set there and the track waits for ``release`` (``die``: then the thread
        ends there, as a killed process's would). Records every batch."""

        reached, release = threading.Event(), threading.Event()
        batches: list[list[str]] = []
        original = self.service.execute_full_auto

        def gated(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
            batches.append([str(path) for path in paths])
            progress = kwargs.get("progress")

            def hooked(index: int, total: int, path: Path) -> None:
                if index >= at_track and not reached.is_set():
                    reached.set()
                    assert release.wait(120)
                    if die:
                        raise RuntimeError("the process was killed here")
                if progress is not None:
                    progress(index, total, path)

            return original(paths, **{**kwargs, "progress": hooked})

        self.monkeypatch.setattr(self.service, "execute_full_auto", gated)
        return reached, release, batches

    def submit_and_drain(self, items: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
        """Submit the job, then drain with stop_runs while Full Auto is between the first two
        tracks of its batch (held there until the drain was requested)."""

        reached, release, _batches = self.gate_full_auto(at_track=1)
        run_id = self.submit(items)
        assert reached.wait(60)
        drain = self.service.invoke("system.drain", {"stop_runs": True})
        assert drain["stopped_runs"] == [run_id]
        assert drain["writer"]["state"] in {"draining", "drained"}
        # New writes are refused while the server drains, also as a run.
        with pytest.raises(Exception, match="writer_draining"):
            self.service.invoke(
                "operations.runs.submit",
                {"operation": "library.process", "arguments": {"paths": [str(self.outside)]}},
            )
        release.set()
        assert _until(lambda: self.service.get_operation_run(run_id)["status"] == "paused")
        assert self.exited.wait(30), "the drain did not reach its exit"
        return run_id, self.service.get_operation_run(run_id)


@pytest.fixture
def deploy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Deploy]:
    opened = Deploy(tmp_path, monkeypatch, "deploy")
    try:
        yield opened
    finally:
        opened.exit()


def _items(service: AutomationService, tranche_id: str) -> dict[int, dict[str, Any]]:
    return {int(item["index"]): item for item in service.get_tranche(tranche_id)["items"]}


def _committed_file_applies(service: AutomationService) -> list[str]:
    with service.session_factory() as session:
        rows = session.execute(
            text(
                "SELECT operation_id FROM file_transaction_events WHERE event_type = 'COMMITTED' "
                "AND transaction_kind = 'file_apply' ORDER BY sequence"
            )
        ).all()
    return [str(row[0]) for row in rows]


def test_a_drained_rest_resumes_after_the_restart_without_writing_a_track_twice(
    deploy: Deploy,
) -> None:
    deploy.service.update_settings({"tranche_pilot_size": 0})  # every item is the rest
    deploy.start()
    run_id, paused = deploy.submit_and_drain(deploy.items())

    assert paused["status"] == "paused" and paused["stop_reason"] == "drain"
    assert paused["finished_at"] is None and paused["controls"]["resume"] is True
    tranche_id = str(paused["result"]["tranche_id"])
    assert paused["result"]["status"] == "paused" and paused["result"]["step"] == "write"
    before = _items(deploy.service, tranche_id)
    written_before = {index for index, item in before.items() if item["state"] == "written"}
    left = {index for index, item in before.items() if item["state"] == "recorded"}
    # The drain stopped Full Auto between two tracks of the one batch: some written, the rest
    # recorded for the resume, nothing in between.
    assert written_before and left
    assert written_before | left == {0, 1, 2}
    receipts = {
        index: before[index]["detail"]["full_auto"]["metadata_operation_id"]
        for index in written_before
    }
    bytes_before = {index: _sha(before[index]["current_path"]) for index in written_before}
    assert sorted(_committed_file_applies(deploy.service)) == sorted(receipts.values())
    assert deploy.plex_checked == []  # the job's Plex step had not started

    restarted = deploy.restart()
    reached, release, batches = deploy.gate_full_auto(at_track=0)
    held: list[threading.Event] = []
    full_auto_preparation = restarted.process_library  # enable's offline stand-in

    def research(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        run = getattr(kwargs.get("progress"), "__self__", None)
        if getattr(run, "operation", None) != "library.process":
            return full_auto_preparation(paths, **kwargs)  # Full Auto's own preparation
        # A library.process run beside the resumed job: holds while the test looks at lanes.
        done = threading.Event()
        held.append(done)
        assert done.wait(60)
        return {"processed": len(paths)}

    deploy.monkeypatch.setattr(restarted, "process_library", research)
    assert restarted.get_operation_run(run_id)["status"] == "paused"

    deploy.start()  # startup recovery, then the run resumes on its own

    assert reached.wait(60), restarted.system_activity()["runs"]
    resumed = restarted.get_operation_run(run_id)
    assert resumed["status"] == "running" and resumed["segment"] == 2
    assert resumed["segments"][0]["stop_reason"] == "drain"
    assert resumed["segments"][0]["resumed_after_restart"] is True
    report = restarted.system_activity()["runs"]["restart_resume"]
    assert report["policy"] == "automatic"
    assert report["resumed"] == [
        {"run_id": run_id, "operation": "library.tranche.execute", "status": "running"}
    ]
    # The resumed job's batch is only the tracks the drain left.
    assert len(batches) == 1
    assert sorted(batches[0]) == sorted(str(before[index]["current_path"]) for index in left)
    # Lanes: the resumed write occupies the write lane once; research of a file outside the
    # tranche runs beside it, research of a file the job still has to write waits for it.
    beside = restarted.submit_operation_run(
        "library.process", {"paths": [str(deploy.outside)]}, transport="http"
    )
    pending_path = str(before[min(left)]["current_path"])
    waits = restarted.submit_operation_run(
        "library.process", {"paths": [pending_path]}, transport="http"
    )
    assert beside["status"] == "running" and beside["lane"] == "research"
    assert waits["status"] == "queued"
    assert waits["progress"]["waiting_for"]["error"] == "lane_conflict"
    assert waits["progress"]["waiting_for"]["conflicts"][0]["run_id"] == run_id
    lanes = restarted.system_activity()["lanes"]
    assert lanes["write"]["runs"] == [run_id]
    assert lanes["research"]["runs"] == [beside["run_id"]]
    assert lanes["concurrent_now"] is True
    assert restarted.get_operation_run(waits["run_id"])["status"] == "queued"

    release.set()
    held[0].set()
    assert _until(lambda: restarted.get_operation_run(run_id)["status"] == "completed")
    assert _until(lambda: len(held) == 2)
    held[1].set()
    for research_run in (beside, waits):
        assert _until(
            lambda run=research_run: (
                restarted.get_operation_run(run["run_id"])["status"] == "completed"
            )
        )

    done = restarted.get_operation_run(run_id)
    assert done["segment"] == 2 and [segment["status"] for segment in done["segments"]] == [
        "paused",
        "completed",
    ]
    job = done["result"]
    assert job["status"] == "completed" and job["receipt"] is not None
    after = _items(restarted, tranche_id)
    # Not repeated: the tracks written before the drain keep their receipt, one write attempt
    # and their bytes; one committed file transaction per written track in the journal.
    for index in written_before:
        assert after[index]["state"] == "written"
        assert after[index]["detail"]["full_auto"]["metadata_operation_id"] == receipts[index]
        assert after[index]["detail"]["write_attempts"] == 1
        assert _sha(after[index]["current_path"]) == bytes_before[index]
        assert str(after[index]["current_path"]) not in batches[0]
    for index in left:
        assert after[index]["outcome"] is not None and after[index]["state"] != "recorded"
    written = {index for index, item in after.items() if item["state"] == "written"}
    assert written == {0, 1, 2}  # the drain's remainder was written after the restart
    operations = [after[index]["detail"]["full_auto"]["metadata_operation_id"] for index in written]
    committed = _committed_file_applies(restarted)
    assert sorted(committed) == sorted(operations) and len(set(committed)) == len(committed)
    # The Plex check ran once, after the resume, over every written track: those written
    # before the drain and after it.
    assert len(deploy.plex_checked) == 1
    assert sorted(deploy.plex_checked[0]) == sorted(
        str(after[index]["current_path"]) for index in written
    )
    for index in written:
        assert after[index]["detail"]["plex"]["status"] == "synchronized"
    for index, item in after.items():
        if index not in written:
            assert item["unwritten_check"] in {"unchanged", "changed"}
    receipt = job["receipt"]
    assert receipt["written_count"] == len(written)
    assert receipt["plex"]["status"] == "checked"
    assert receipt["plex"]["synchronized"] == len(written)


def test_a_drained_pilot_is_verified_whole_after_the_restart(deploy: Deploy) -> None:
    """A drain during the pilot's writes: after the restart the pilot verification and the gate
    see every pilot track, the one written before the drain and the one after."""

    deploy.start()
    run_id, paused = deploy.submit_and_drain(deploy.items(pilot=(0, 1)))

    tranche_id = str(paused["result"]["tranche_id"])
    assert paused["result"]["step"] == "pilot_write"
    before = _items(deploy.service, tranche_id)
    assert {before[index]["state"] for index in (0, 1)} == {"written", "recorded"}
    assert before[2]["state"] == "pending"  # the rest is recorded only after the gate
    first_written = next(index for index in (0, 1) if before[index]["state"] == "written")
    receipt = before[first_written]["detail"]["full_auto"]["metadata_operation_id"]

    restarted = deploy.restart()
    deploy.start()

    assert _until(lambda: restarted.get_operation_run(run_id)["status"] == "completed")
    after = _items(restarted, tranche_id)
    for index in (0, 1):
        assert after[index]["state"] == "written", after[index]
        assert after[index]["verification"] == "passed", after[index]["detail"]
    assert after[first_written]["detail"]["full_auto"]["metadata_operation_id"] == receipt
    assert after[first_written]["detail"]["write_attempts"] == 1
    job = restarted.get_operation_run(run_id)["result"]
    assert job["status"] == "completed"
    assert job["receipt"]["pilot"]["gate"]["result"] == "passed"
    assert job["receipt"]["pilot"]["verification"] == {"passed": 2}
    assert after[2]["state"] == "written"


def test_a_record_step_stops_between_decisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Until 0.7.92 a record step (up to 2,000 reviewer decisions) ran to its end before a stop
    or a drain was looked at; now each item is recorded or not started."""

    library = Library(tmp_path, monkeypatch, "record-stop")
    try:
        library.service.update_settings({"tranche_pilot_size": 0})
        recorded: list[str] = []
        original = library.service.record_reviewer_decision

        def counted(path: Path, **kwargs: Any) -> dict[str, Any]:
            recorded.append(str(path))
            return original(path, **kwargs)

        monkeypatch.setattr(library.service, "record_reviewer_decision", counted)

        paused = library.run(library.items(), is_cancelled=lambda: len(recorded) >= 1)

        assert paused["status"] == "paused" and paused["stop_reason"] == "stopped"
        assert paused["step"] == "record" and paused["steps"]["record"]["status"] == "stopped"
        states = [item["state"] for item in sorted(paused["items"], key=lambda i: i["index"])]
        assert states == ["recorded", "pending", "pending"]
        assert library.executes == []  # nothing was written

        finished = library.service.execute_tranche(tranche_id=paused["tranche_id"])

        assert finished["status"] == "completed"
        # The candidate's decision was recorded once, before the stop; the keep after it (an
        # automatic decision records nothing).
        assert recorded == [str(library.paths[0]), str(library.paths[2])]
        kinds = sorted(item["kind"] for item in library.service.list_reviewer_decisions()["items"])
        assert kinds == ["candidate", "keep"]
    finally:
        library.close()


def test_a_server_killed_mid_rest_resumes_as_a_new_run_without_a_second_write(
    deploy: Deploy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No drain (a crash, a kill): the next start reports the run interrupted and does not
    resume it on its own; operations.runs.resume starts it as a new run (resumed_from) and the
    job continues. A track the killed process wrote before the job could record it is told apart
    by its frozen hash and not written again."""

    deploy.service.update_settings({"tranche_pilot_size": 0})
    deploy.start()
    reached, release, _batches = deploy.gate_full_auto(at_track=1, die=True)
    run_id = deploy.submit(deploy.items())
    assert reached.wait(60)  # one track written, the process "dies" before the next
    killed = deploy.service
    killed_lease = deploy.lease
    tranche_id = str(killed.list_tranches()["items"][0]["tranche_id"])
    with killed.session_factory() as session:
        frozen = {
            int(row[0]): str(row[1])
            for row in session.execute(
                text(
                    "SELECT item_index, frozen_sha256 FROM tranche_job_items WHERE tranche_id = :id"
                ),
                {"id": tranche_id},
            )
        }
    written_by_the_killed = [
        index for index, path in enumerate(deploy.paths) if _sha(path) != frozen[index]
    ]
    assert len(written_by_the_killed) == 1
    committed_before = _committed_file_applies(killed)
    assert len(committed_before) == 1
    # The process ends without a drain: its lease goes (as when its heartbeat stops), nothing
    # else is told. Its thread stays where it was; another process does not share its memory.
    killed_lease.stop()
    deploy.lease = None
    monkeypatch.setattr(tranche_module, "_RUNNING", set())

    restarted = AutomationService.open(deploy.seeded.app_paths)
    enable(restarted, deploy.seeded, monkeypatch)
    deploy.service = restarted
    deploy.start()
    try:
        assert restarted.get_operation_run(run_id)["status"] == "interrupted"
        assert _until(lambda: restarted.system_activity()["runs"]["restart_resume"] is not None)
        report = restarted.system_activity()["runs"]["restart_resume"]
        assert report["resumed"] == [] and report["left_paused"] == []  # never on its own
        assert restarted.get_operation_run(run_id)["status"] == "interrupted"

        resumed = restarted.resume_operation_run(run_id)

        new_run = str(resumed["run_id"])
        assert new_run != run_id and resumed["progress"]["resumed_from"] == run_id
        assert _until(lambda: restarted.get_operation_run(new_run)["status"] == "completed")
        job = restarted.get_operation_run(new_run)["result"]
        assert job["status"] == "completed" and job["tranche_id"] == tranche_id
        after = _items(restarted, tranche_id)
        assert {item["state"] for item in after.values()} == {"written"}
        (earlier,) = written_by_the_killed
        assert after[earlier]["detail"]["written_by_an_earlier_attempt"] is True
        assert after[earlier]["detail"]["write_attempts"] == 2
        committed = _committed_file_applies(restarted)
        # One committed file transaction per track: the killed process's for the first, the
        # new run's for the two others; the first was not written again.
        assert len(committed) == 3 and len(set(committed)) == 3
        assert committed[0] == committed_before[0]
        assert restarted.get_operation_run(run_id)["status"] == "interrupted"
    finally:
        release.set()  # the old thread ends where it was; its late writes are refused
        _until(lambda: not killed.operation_runs.activity_document()["runs"], timeout=30)
        killed.close()
