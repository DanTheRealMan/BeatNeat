"""Tests for the explicit multi-metric coverage gate."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.verify_coverage import verify_coverage


def _report(path: Path, *, statements: object, branches: object, combined: object) -> Path:
    path.write_text(
        json.dumps(
            {
                "totals": {
                    "percent_statements_covered": statements,
                    "percent_branches_covered": branches,
                    "percent_covered": combined,
                }
            }
        ),
        encoding="utf-8",
    )
    return path


def test_coverage_gate_accepts_every_metric_at_its_threshold(tmp_path: Path) -> None:
    passed, message = verify_coverage(
        _report(tmp_path / "coverage.json", statements=85.0, branches=67.0, combined=81.5)
    )

    assert passed
    assert message.startswith("Coverage gate passed")


def test_coverage_gate_reports_each_metric_below_threshold(tmp_path: Path) -> None:
    passed, message = verify_coverage(
        _report(tmp_path / "coverage.json", statements=84.9, branches=66.9, combined=81.4)
    )

    assert not passed
    assert "statements, branches, combined" in message


def test_coverage_gate_rejects_invalid_or_non_finite_reports(tmp_path: Path) -> None:
    invalid = tmp_path / "invalid.json"
    invalid.write_text("not JSON", encoding="utf-8")
    assert verify_coverage(invalid)[0] is False
    assert (
        verify_coverage(
            _report(
                tmp_path / "non-finite.json",
                statements=float("nan"),
                branches=67.0,
                combined=81.5,
            )
        )[0]
        is False
    )
