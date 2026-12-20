"""0.8.65: a folder's own test fixtures are found whatever order its files are named in.

``tests/conftest.py`` keeps each folder's files together: pytest 9.1 otherwise loses a folder's
``conftest.py`` when a file of the folder above is named between two of its files.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from scripts import ci_test_plan
from tests.conftest import keep_folders_together

_ROOT = Path(__file__).resolve().parents[2]
_BROWSER = "tests/unit/automation/browser_review"


def test_a_folders_files_are_kept_together_in_the_order_they_were_named() -> None:
    named = ["a/sub/two.py::test_x", "a/one.py", "b/three.py", "a/sub/one.py", "a/sub/two.py"]

    assert keep_folders_together(named, _ROOT) == [
        "a/sub/two.py::test_x",
        "a/sub/two.py",
        "a/sub/one.py",
        "a/one.py",
        "b/three.py",
    ]


def test_the_test_lanes_keep_their_order() -> None:
    lanes = ci_test_plan.plan(_ROOT)
    for lane, paths in {**lanes, **ci_test_plan.files_by_shard(lanes)}.items():
        assert keep_folders_together(paths, _ROOT) == paths, lane


@pytest.mark.parametrize("workers", [[], ["-n", "2"]], ids=["one process", "two workers"])
def test_a_file_of_the_folder_above_does_not_hide_the_folders_fixtures(
    workers: list[str], tmp_path: Path
) -> None:
    """The clash: the browser date tests gave "fixture 'review' not found" in this order."""

    environment = {
        name: value for name, value in os.environ.items() if not name.startswith("PYTEST_XDIST_")
    }
    run = subprocess.run(
        [
            sys.executable,
            *("-m", "pytest", "-q", "-p", "no:cacheprovider", *workers),
            f"--basetemp={tmp_path / 'inner'}",
            f"{_BROWSER}/test_v0862_assets.py",
            "tests/unit/automation/test_rv1_probe_server_dates.py",
            f"{_BROWSER}/test_rv1_probe_browser_dates.py",
            *("-k", "writes_no_date_it_showed_as_unchanged"),
        ],
        cwd=_ROOT,
        env=environment,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=170,
        check=False,
    )

    assert run.returncode == 0, run.stdout[-3000:]
    assert "not found" not in run.stdout
