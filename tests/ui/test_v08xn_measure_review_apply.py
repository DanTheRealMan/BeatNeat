"""``scripts/measure_review_apply.py`` keeps working (0.8.20): a short run in a sandbox."""

from __future__ import annotations

import json
import os
import subprocess  # nosec B404 - the repository's own script, with fixed arguments
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "measure_review_apply.py"
# 0.8.64: the child seeds its sandbox first, and its own --timeout only starts at the click. The
# child prints every thread's stack at STACK_DUMP_SECONDS and is given up at CHILD_SECONDS, both
# before this test's own timeout (the lane's 180 s ended the qt-2 lane in matrices 0864c and
# 0864j instead).
STACK_DUMP_SECONDS = 270
CHILD_SECONDS = 300

# 0.8.65: the seed's new database is a copy of this worker's migrated empty database (the
# ``current_schema_template`` every ordinary test's database is cloned from), not the whole
# migration chain. The chain committed each migration to disk: 3.5 s of a 3.9 s seed on a quiet
# laptop, and 105 to 196 s of seeding under a full test matrix's disk load. The schema is the
# same; what the script measures starts at the click. The script itself is run unchanged: this
# shim swaps the engine's migration step for the copy, then runs it as ``__main__``, and writes
# what it did to the report file.
_SEED_FROM_TEMPLATE = """
import json, runpy, sys

template, report, script, *arguments = sys.argv[1:]
import beatneat.db.engine as engine_module
from beatneat.db import sqlite_library

migrate = engine_module.upgrade_database_to_head
done = {"copied": 0, "migrations_run": 0}


def copy_or_migrate(engine, url, **options):
    with engine.connect() as connection:
        tables = connection.exec_driver_sql(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table'"
        ).scalar_one()
    if tables or not url.startswith("sqlite:///") or url.endswith(":memory:"):
        ran = migrate(engine, url, **options)
        done["migrations_run"] += int(bool(ran))
        return ran
    source = sqlite_library.connect(template)
    target = engine.raw_connection()
    try:
        source.backup(target.driver_connection)
        target.commit()
    finally:
        target.close()
        source.close()
    done["copied"] += 1
    return True


engine_module.upgrade_database_to_head = copy_or_migrate
sys.argv = [script, *arguments]
try:
    runpy.run_path(script, run_name="__main__")
finally:
    with open(report, "w", encoding="utf-8") as file:
        json.dump(done, file)
"""


@pytest.mark.timeout(400)
def test_the_measurement_runs_approve_and_apply_and_reports_the_stalls(
    tmp_path: Path, current_schema_template: Path
) -> None:
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    seeded = tmp_path / "seeded-from-template.json"
    try:
        completed = subprocess.run(  # nosec B603 - fixed arguments, no shell
            [
                sys.executable,
                "-c",
                _SEED_FROM_TEMPLATE,
                str(current_schema_template),
                str(seeded),
                str(_SCRIPT),
                str(tmp_path / "sandbox"),
                "--walk-seconds",
                "0.2",
                "--cohort-seconds",
                "0.2",
                "--backup-seconds",
                "0.2",
                "--timeout",
                "120",
                "--stack-dump-seconds",
                str(STACK_DUMP_SECONDS),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=CHILD_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as timed_out:
        pytest.fail(
            f"the measurement took over {CHILD_SECONDS} s\n"
            f"stdout:\n{timed_out.stdout or ''}\nstderr (its stacks):\n{timed_out.stderr or ''}",
            pytrace=False,
        )
    output = completed.stdout
    start = output.find("{")
    assert completed.returncode == 0 and start >= 0, (completed.stdout, completed.stderr)
    result = json.loads(output[start:])

    committed = result["click_to_committed_seconds"]
    assert committed is not None and committed >= 0
    # The measured write reuses the warm recovery data and has no album artwork to resolve.
    assert result["walks_after_click"] == 0
    assert result["cohort_reads_after_click"] == 0
    assert result["verified_backups_after_click"] == 1
    assert result["slow_calls_on_gui_thread"] == []
    assert (
        0
        <= result["longest_event_loop_stall_seconds"]
        <= result["click_to_answering_again_seconds"]
    )
    # Everything it made is in the sandbox.
    assert any((tmp_path / "sandbox").iterdir())
    # The seed's database was the template's copy, and no migration ran (0.8.65).
    assert json.loads(seeded.read_text(encoding="utf-8")) == {"copied": 1, "migrations_run": 0}


@pytest.mark.timeout(400)
@pytest.mark.parametrize("real_time", [False, True], ids=["simulated", "real-time"])
def test_quick_plex_measurement_checks_catalog_requests(tmp_path: Path, real_time: bool) -> None:
    arguments = [sys.executable, str(_SCRIPT), str(tmp_path), "--plex-step-quick"]
    if real_time:
        arguments.append("--plex-step-real-time")
    completed = subprocess.run(  # nosec B603 - fixed script, no shell
        arguments,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=CHILD_SECONDS,
        check=False,
    )
    assert completed.returncode == 0, (completed.stdout, completed.stderr)
    result = json.loads(completed.stdout[completed.stdout.index("{") :])
    assert result["clock"] == ("real time with a fake Plex transport" if real_time else "simulated")
    assert result["before"]["catalog_pages"] >= 2
    assert result["after"]["catalog_pages"] == 0
    assert result["after"]["synchronized_tracks"] == 1
    assert result["correct_scope"]
