from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts.ci_test_timings import load_durations, merge_durations


def test_duration_baseline_validates_schema_and_values(tmp_path: Path) -> None:
    baseline = tmp_path / "durations.json"
    baseline.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "tests": {"tests/unit/test_example.py::test_one": 1.25},
            }
        ),
        encoding="utf-8",
    )

    assert load_durations(baseline) == {"tests/unit/test_example.py::test_one": 1.25}

    baseline.write_text('{"schema_version":1,"tests":{"bad":-1}}', encoding="utf-8")
    with pytest.raises(ValueError, match="between zero"):
        load_durations(baseline)


def test_duration_merge_smooths_existing_cases_and_keeps_new_cases() -> None:
    assert merge_durations({"old": 10.0}, {"old": 20.0, "new": 3.0}) == {
        "new": 3.0,
        "old": 13.5,
    }
