"""The install controls use the same checkpoint and rollback in each presentation."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep

import pytest

from beatneat.installer.app import AppVersion
from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.layout import InstallLayout, Manifest
from beatneat.installer.logs import OperationLog
from beatneat.installer.mood_transfer import interrupted, report_progress
from beatneat.installer.progress import InstallControl
from beatneat.installer.steps import VenvCreate
from beatneat.installer.system import system_actions_for
from beatneat.installer.transaction import Context, Step, StepFailed, Transaction


def test_stop_before_commit_rolls_back_completed_steps(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    env = make_env()
    layout = InstallLayout(sandbox / "program")
    layout.journal_dir.mkdir(parents=True)
    control = InstallControl()
    context = Context(
        env=env,
        layout=layout,
        system=system_actions_for(env),
        log=OperationLog("synthetic"),
        manifest=Manifest(root=str(layout.root), python="synthetic"),
        control=control,
    )
    events: list[str] = []

    class Synthetic(Step):
        def apply(self, ctx: Context, record: dict) -> None:
            events.append(self.title)
            if self.title == "Second":
                control.stop()

        def undo(self, ctx: Context, record: dict) -> None:
            events.append("undo " + self.title)

    result = Transaction(
        context,
        "synthetic",
        [Synthetic("First"), Synthetic("Second")],
        journal_dir=layout.journal_dir,
    ).run()
    assert result.rolled_back and not result.committed
    assert events == ["First", "Second", "undo Second", "undo First"]
    assert control.snapshot().state == "rolled-back"


def test_progress_only_estimates_from_observed_completed_work() -> None:
    now = 0.0
    control = InstallControl(clock=lambda: now)
    control.prepare([("Copy", 2), ("Validate", 2)])
    control.begin(0)
    now = 5.0
    assert control.snapshot().fraction == 0.0
    assert control.snapshot().eta is None
    control.partial(0.5, "1 of 2 MiB")
    snapshot = control.snapshot()
    assert snapshot.fraction == 0.25
    assert snapshot.step_fraction == 0.5
    assert snapshot.eta == 15.0
    control.pause_or_continue()
    assert control.snapshot().state == "pause-requested"
    control.pause_or_continue()
    assert control.snapshot().state == "running"


def test_pause_holds_the_next_step_and_continue_releases_it() -> None:
    control = InstallControl()
    control.prepare([("Copy", 2), ("Validate", 2)])
    control.begin(0)
    control.pause_or_continue()
    control.complete_step()
    started = Event()
    proceeded = Event()

    def next_step() -> None:
        started.set()
        if control.begin(1):
            proceeded.set()

    thread = Thread(target=next_step)
    thread.start()
    try:
        assert started.wait(1)
        assert not proceeded.wait(0.02)
        assert control.snapshot().fraction == 0.5
    finally:
        control.pause_or_continue()
        thread.join(1)
    assert proceeded.is_set() and not thread.is_alive()


def test_an_active_download_parks_after_the_checkpoint_and_keeps_the_step() -> None:
    control = InstallControl()
    control.prepare([("Fetching model", 1), ("Switch", 1)])
    assert control.begin(0)
    control.partial(0.4, "Downloaded four bytes")
    parked = Event()
    released: list[bool] = []

    def complete_checkpoint() -> None:
        parked.set()
        released.append(control.wait_after_download_checkpoint())

    with control.download():
        control.pause_or_continue()
        assert control.download_interrupted()
        assert control.snapshot().downloading
        worker = Thread(target=complete_checkpoint)
        worker.start()
        try:
            assert parked.wait(1)
            _wait_for_pause(control)
            assert worker.is_alive()
            snapshot = control.snapshot()
            assert snapshot.state == "paused"
            assert snapshot.index == 0 and snapshot.step_fraction == 0.4
        finally:
            control.pause_or_continue()
            worker.join(1)
        assert released == [True]
        control.stop()
        assert control.download_interrupted()
        assert not control.wait_after_download_checkpoint()
    assert not control.snapshot().downloading


def _wait_for_pause(control: InstallControl) -> None:
    deadline = monotonic() + 5
    while control.snapshot().state != "paused" and monotonic() < deadline:
        sleep(0.01)
    assert control.snapshot().state == "paused"


@pytest.mark.parametrize("stop", [False, True])
def test_mood_setup_waits_for_the_bridge_checkpoint_before_continue_or_stop(
    sandbox: Path,
    make_env: Callable[[], InstallerEnvironment],
    monkeypatch: pytest.MonkeyPatch,
    stop: bool,
) -> None:
    env = make_env()
    layout = InstallLayout(sandbox / "program")
    version_id = "synthetic"
    layout.venv(version_id).mkdir(parents=True)
    control = InstallControl()
    context = Context(
        env=env,
        layout=layout,
        system=system_actions_for(env),
        log=OperationLog("synthetic"),
        manifest=Manifest(root=str(layout.root), python="synthetic"),
        control=control,
    )
    control.prepare([("Preparing", 1)])
    assert control.begin(0)
    bridge_calls: list[Path] = []
    exceptions: list[Exception] = []

    def bridge(_self, command, payload, *, timeout, log_output, keep_running):
        assert command == "mood-models"
        attempt = Path(payload["attempt"])
        bridge_calls.append(attempt)
        report_progress(attempt)(4, 8, 4, 2.0)
        if len(bridge_calls) > 1:
            assert not interrupted(attempt)
            return {"verified": True, "transfer": "continued"}
        control.pause_or_continue()
        assert keep_running()
        assert interrupted(attempt)
        assert control.snapshot().state == "pause-requested"
        return {"interrupted": True}

    def run() -> None:
        try:
            VenvCreate("Preparing")._prepare_mood_models(context, version_id, {})
        except Exception as error:
            exceptions.append(error)

    monkeypatch.setattr(AppVersion, "bridge", bridge)
    worker = Thread(target=run)
    worker.start()
    try:
        _wait_for_pause(control)
        assert "4 bytes of 8 bytes" in control.snapshot().detail
        assert not bridge_calls[0].exists()
    finally:
        if stop:
            control.stop()
        else:
            control.pause_or_continue()
        worker.join(5)
    assert not worker.is_alive()
    if stop:
        assert len(bridge_calls) == 1
        assert isinstance(exceptions[0], StepFailed)
        assert str(exceptions[0]) == "Setup was stopped by request."
    else:
        assert len(bridge_calls) == 2
        assert not exceptions
        assert "verified it" in control.snapshot().detail
    assert all(not path.exists() for path in bridge_calls)
