"""``scripts/ui_sweep.py``'s own logic (0.8.35, part QC), without starting the desktop.

The sweep's per-step stalls come from ``stalls.jsonl`` (a stall recorded after the step's line is
still the step's), each function's GUI-thread time and CPU use reach ``functions.csv`` and the
summary (with the serial bottlenecks), a step waits for a running stall before writing its line,
and a write run refuses a sandbox that is outside the allowed folder or stores a path outside
itself.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts import seed_scale_sandbox as scale
from scripts import ui_sweep as sweep

from beatneat.config import AppPaths


def _step(identifier: int, **fields: object) -> dict[str, object]:
    record: dict[str, object] = {
        "event": "step",
        "id": identifier,
        "page": "Review",
        "function": f"function {identifier}",
        "ok": True,
        "detail": "",
        "sync_ms": 5,
        "total_ms": 500,
        "stalls": 0,
        "max_stall_ms": 0,
        "stall_ms_total": 0,
    }
    record.update(fields)
    return record


def test_a_stall_recorded_after_the_steps_line_is_still_the_steps() -> None:
    steps = [_step(1), _step(2, stalls=1, max_stall_ms=150, stall_ms_total=150)]
    stalls = [
        {"event": "stall", "step": 1, "duration_ms": 730},
        {"event": "stall", "step": 1, "duration_ms": 120},
        {"event": "stall_in_progress", "step": 2, "duration_ms": 9_999},
        {"event": "stall", "step": 2, "duration_ms": 150},
    ]

    first, second = sweep.reconcile_step_stalls(steps, stalls)

    assert (first["max_stall_ms"], first["stalls"], first["stall_ms_total"]) == (730, 2, 850)
    assert (second["max_stall_ms"], second["stalls"]) == (150, 1)


def test_gui_time_is_the_longer_of_the_synchronous_time_and_the_longest_stall() -> None:
    assert sweep.gui_ms(_step(1, sync_ms=320, max_stall_ms=90)) == 320
    assert sweep.gui_ms(_step(1, sync_ms=40, max_stall_ms=410)) == 410
    # A menu or dialog step's synchronous time is the time it stayed open.
    assert sweep.gui_ms(_step(1, sync_ms=5_000, max_stall_ms=60, menu_or_dialog=True)) == 60


def test_serial_bottlenecks_are_long_steps_that_kept_about_one_core_busy() -> None:
    steps = [
        _step(1, total_ms=9_000, cpu_ms=8_400, cores=0.93),  # one core throughout
        _step(2, total_ms=9_000, cpu_ms=300, cores=0.03),  # waiting, not computing
        _step(3, total_ms=9_000, cpu_ms=36_000, cores=4.0),  # already parallel
        _step(4, total_ms=900, cpu_ms=880, cores=0.98),  # too short to matter
        _step(5, total_ms=20_000, cpu_ms=21_000, cores=1.05),
    ]

    found = sweep.serial_bottlenecks(steps)

    assert [step["id"] for step in found] == [5, 1]


def test_functions_csv_and_the_summary_carry_every_functions_gui_time_and_cpu(
    tmp_path: Path,
) -> None:
    run = tmp_path / "run"
    run.mkdir()
    lines = [
        {"event": "started", "at": "now", "env": "uat", "database": "x"},
        _step(1, sync_ms=12, total_ms=12_000, cpu_ms=11_500, cores=0.96),
        _step(2, sync_ms=3, total_ms=400, cpu_ms=100, cores=0.25, file_write=True),
        {"event": "exited", "at": "later"},
    ]
    (run / "steps.jsonl").write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8"
    )
    (run / "stalls.jsonl").write_text(
        json.dumps(
            {"event": "stall", "step": 2, "page": "Review", "label": "x", "duration_ms": 640}
        )
        + "\n",
        encoding="utf-8",
    )

    sweep.write_summary(run)

    with (run / "functions.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["id"] for row in rows] == ["1", "2"]
    assert rows[1]["longest_stall_ms"] == "640" and rows[1]["gui_ms"] == "640"
    assert rows[1]["writes"] == "file" and rows[0]["cores"] == "0.96"
    summary = (run / "summary.md").read_text(encoding="utf-8")
    assert "GUI-thread time over 100 ms: 1 of 2 functions" in summary
    assert "## Serial bottlenecks" in summary and "| 1 | Review | function 1 |" in summary


def test_a_step_waits_for_a_running_stall_before_writing_its_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1.0

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds
        recorder.watchdog_tick += 1
        if recorder.watchdog_tick == 10:
            recorder.in_stall = False

    monkeypatch.setattr(sweep, "time", SimpleNamespace(perf_counter=lambda: now, sleep=sleep))
    recorder = sweep.Recorder(sweep.Output(tmp_path), 100.0)
    recorder.in_stall = True
    recorder.stall_started = now
    assert recorder.wait_quiet(limit=5) == 0.0
    assert recorder.watchdog_tick == 12
    # A stall that outlasts the wait is reported as it stood.
    recorder.in_stall = True
    recorder.stall_started = now - 0.5
    assert recorder.wait_quiet(limit=0.05) == pytest.approx(560.0)


@pytest.fixture(scope="module")
def scale_sandbox(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("parent") / "mp3-cleaner-uat-sweep-test"
    scale.build(root, tracks=30, seed=3, workers=1, guarded=3)
    return root


def _sandbox(root: Path) -> sweep.Sandbox:
    return sweep.Sandbox(env="uat", root=root, database=AppPaths.from_base(root).database_path)


def test_a_write_run_accepts_a_clean_synthetic_sandbox(scale_sandbox: Path) -> None:
    checked = sweep.check_write_sandbox(_sandbox(scale_sandbox), parent=scale_sandbox.parent)

    assert checked["recovery_folder"] == str(scale_sandbox / "backups")
    assert checked["paths_checked"] > 30


def test_a_write_run_refuses_a_sandbox_outside_the_allowed_folder(
    scale_sandbox: Path, tmp_path: Path
) -> None:
    with pytest.raises(SystemExit, match="must be inside"):
        sweep.check_write_sandbox(_sandbox(scale_sandbox), parent=tmp_path / "elsewhere")


def test_a_write_run_refuses_a_sandbox_whose_database_stores_an_outside_path(
    scale_sandbox: Path, tmp_path: Path
) -> None:
    copy_root = tmp_path / "mp3-cleaner-uat-copy"
    database = AppPaths.from_base(copy_root).database_path
    database.parent.mkdir(parents=True)
    source = sqlite3.connect(AppPaths.from_base(scale_sandbox).database_path)
    target = sqlite3.connect(database)
    source.backup(target)
    source.close()
    # The recovery folder must be the copy's own; one inventory row points at a real library.
    settings = target.execute("SELECT key, value FROM app_settings").fetchall()
    escaped = (json.dumps(str(scale_sandbox))[1:-1], json.dumps(str(copy_root))[1:-1])
    for key, value in settings:
        target.execute(
            "UPDATE app_settings SET value = ? WHERE key = ?",
            (str(value).replace(*escaped), key),
        )
    for (name,) in target.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'inventory_records'"
    ).fetchall():
        target.execute(f'DROP TRIGGER "{name}"')
    target.execute(
        "UPDATE inventory_records SET path = ? WHERE id = (SELECT MAX(id) FROM inventory_records)",
        (r"M:\Library\Artist\Song.mp3",),
    )
    target.commit()
    target.close()

    with pytest.raises(SystemExit, match="stores paths outside the sandbox"):
        sweep.check_write_sandbox(_sandbox(copy_root), parent=tmp_path)


def test_writes_run_only_in_the_synthetic_sandbox_and_include_the_database_steps(
    tmp_path: Path,
) -> None:
    args = sweep._parse_args(["--env", "uat", "--root", str(tmp_path), "--out", "x", "--writes"])
    assert args.writes and args.db_writes
    with pytest.raises(SystemExit):
        sweep._parse_args(
            ["--env", "prod-copy", "--sandbox", str(tmp_path), "--out", "x", "--writes"]
        )


def test_a_border_drag_goes_out_and_back_in_equal_steps() -> None:
    """0.8.36 (part RB): the drags scenario's border steps end where they started."""

    class _Window:
        def __init__(self) -> None:
            self.w, self.h = 1366, 768

        def width(self) -> int:
            return self.w

        def height(self) -> int:
            return self.h

        def resize(self, width: int, height: int) -> None:
            self.w, self.h = width, height

    for edge, moves in (
        ("right", (True, False)),
        ("bottom", (False, True)),
        ("corner", (True, True)),
    ):
        window = _Window()
        steps = sweep.border_steps(window, edge)
        assert len(steps) == 2 * sweep.DRAG_STEPS
        sizes = []
        for step in steps:
            step()
            sizes.append((window.w, window.h))
        narrowest = sizes[sweep.DRAG_STEPS - 1]
        assert (narrowest[0] < 1366) is moves[0] and (narrowest[1] < 768) is moves[1]
        assert sizes[-1] == (1366, 768)


def test_a_splitter_drag_keeps_its_panes_and_skips_a_closed_one() -> None:
    class _Splitter:
        def __init__(self, sizes: list[int]) -> None:
            self.current = list(sizes)

        def sizes(self) -> list[int]:
            return list(self.current)

        def setSizes(self, sizes: list[int]) -> None:
            self.current = list(sizes)

    splitter = _Splitter([600, 900])
    steps = sweep.splitter_steps(splitter)
    assert steps is not None and len(steps) == 2 * sweep.SPLITTER_DRAG_STEPS
    for step in steps:
        step()
        assert sum(splitter.current) == 1500 and min(splitter.current) > 0
    assert splitter.current == [600, 900]
    assert sweep.splitter_steps(_Splitter([0, 900])) is None
    assert sweep.splitter_steps(_Splitter([40, 900])) is None


def test_the_summary_lists_the_drags(tmp_path: Path) -> None:
    (tmp_path / "drags.jsonl").write_text(
        json.dumps(
            {
                "size": "1920x1080",
                "page": "help",
                "kind": "border",
                "name": "right",
                "p50": 21.0,
                "p95": 30.5,
                "max": 41.2,
                "over_33": 3,
                "over_100": 0,
                "after_longest_turn": 60.0,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    lines = sweep.drag_summary(tmp_path)
    assert lines[0].startswith("## Window and splitter drags")
    assert "| 1920x1080 | help | border right | 21.0 | 30.5 | 41.2 | 3 | 0 | 60.0 |" in lines
    assert sweep.drag_summary(tmp_path / "missing") == []
