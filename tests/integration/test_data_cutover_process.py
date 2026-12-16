from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest
from tests.migration_head import migration_scripts

from beatneat.application.data_cutover import DataFolderCutover
from beatneat.application.data_cutover_state import (
    CutoverBlocked,
    CutoverLayout,
    CutoverPhase,
    CutoverStore,
)
from beatneat.application.upgrade_reservation import UpgradeReservationStore
from beatneat.db import sqlite_library
from beatneat.platform_paths import AppPaths

_CHILD = r"""
import os
import sys
from pathlib import Path

from beatneat import platform_paths
from beatneat.application import data_cutover, update_bootstrap
from beatneat.application.data_cutover_state import CutoverLayout, CutoverStore
from beatneat.application.upgrade_reservation import UpdatePendingError
from beatneat.platform_paths import AppPaths

base, mode = Path(sys.argv[1]), sys.argv[2]
old = AppPaths.from_base(base / "old")
new = AppPaths.from_base(base / "new")
store = CutoverStore(CutoverLayout(old, new))

if mode == "legacy-helper":
    # The old helper only sees the original library, even after the copy is published.
    platform_paths.platform_data_families = lambda: (old, AppPaths.from_base(base / "unseen"))
    try:
        update_bootstrap.prepare_launch(["automation", "mcp"])
    except UpdatePendingError:
        sys.exit(27)
    sys.exit(12)

if mode == "promote-crash":
    publish = data_cutover.publish_directory

    def crash_after_publishing(stage, target):
        publish(stage, target)
        os._exit(28)

    data_cutover.publish_directory = crash_after_publishing

def observe(phase, done, total):
    if phase == "copying":
        if mode == "copy-crash":
            os._exit(29)
        if mode == "hold" and not (base / "copy-started").exists():
            (base / "copy-started").touch()
            if sys.stdin.readline() != "continue\n":
                os._exit(30)

data_cutover.DataFolderCutover(store).prepare(progress=observe, admit_writes=False)
"""


def _seed(base: Path) -> DataFolderCutover:
    old, new = AppPaths.from_base(base / "old"), AppPaths.from_base(base / "new")
    old.data_dir.mkdir(parents=True)
    connection = sqlite_library.connect(old.database_path)
    try:
        with connection:
            connection.execute("CREATE TABLE alembic_version (version_num)")
            connection.execute(
                "INSERT INTO alembic_version VALUES (?)", (migration_scripts().get_current_head(),)
            )
            connection.execute("CREATE TABLE mutation_journal (id INTEGER PRIMARY KEY)")
            connection.execute("INSERT INTO mutation_journal VALUES (41)")
    finally:
        connection.close()
    return DataFolderCutover(CutoverStore(CutoverLayout(old, new)))


def _run(base: Path, mode: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", _CHILD, str(base), mode],
        capture_output=True,
        text=True,
        check=False,
        timeout=40,
    )


@pytest.mark.parametrize(
    ("mode", "failure", "phase"),
    [
        ("copy-crash", 29, CutoverPhase.COPYING),
        ("promote-crash", 28, CutoverPhase.PROMOTING),
    ],
)
def test_another_process_resumes_a_crash_without_replacing_the_original(
    tmp_path: Path, mode: str, failure: int, phase: CutoverPhase
) -> None:
    moving = _seed(tmp_path)
    old = moving.layout.legacy
    original = old.database_path.read_bytes()
    first = _run(tmp_path, mode)
    assert first.returncode == failure, first.stderr
    receipt = moving.store.read()
    assert receipt is not None and receipt.phase == phase
    assert UpgradeReservationStore(old.data_dir).pending()
    resumed = _run(tmp_path, "resume")
    assert resumed.returncode == 0, resumed.stderr
    assert moving.store.select() == moving.layout.beatneat
    assert old.database_path.read_bytes() == original


def test_concurrent_launch_and_legacy_helper_cannot_enter_while_copy_is_fenced(
    tmp_path: Path,
) -> None:
    moving = _seed(tmp_path)
    with subprocess.Popen(
        [sys.executable, "-c", _CHILD, str(tmp_path), "hold"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as leader:
        try:
            deadline = time.monotonic() + 20
            while not (tmp_path / "copy-started").is_file() and leader.poll() is None:
                if time.monotonic() >= deadline:
                    pytest.fail("The mover did not reach the copy barrier.")
                time.sleep(0.025)
            assert leader.poll() is None
            with pytest.raises(CutoverBlocked, match="Another launch"):
                moving.prepare()
            old = _run(tmp_path, "legacy-helper")
            assert old.returncode == 27, old.stderr
            _, stderr = leader.communicate("continue\n", timeout=20)
            assert leader.returncode == 0, stderr
        finally:
            if leader.poll() is None:
                leader.kill()
                leader.communicate(timeout=10)
    assert moving.store.select() == moving.layout.beatneat
    assert _run(tmp_path, "legacy-helper").returncode == 27
