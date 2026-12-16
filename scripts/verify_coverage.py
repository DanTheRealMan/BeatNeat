"""Verify explicit statement, branch, and combined coverage thresholds."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

DEFAULT_STATEMENT_MINIMUM = 85.0
DEFAULT_BRANCH_MINIMUM = 67.0
DEFAULT_COMBINED_MINIMUM = 81.5


def verify_coverage(
    report: Path,
    *,
    minimum_statements: float = DEFAULT_STATEMENT_MINIMUM,
    minimum_branches: float = DEFAULT_BRANCH_MINIMUM,
    minimum_combined: float = DEFAULT_COMBINED_MINIMUM,
) -> tuple[bool, str]:
    """Return a fail-closed verdict for one Coverage.py JSON report."""

    try:
        document = json.loads(report.read_text(encoding="utf-8"))
        totals = document["totals"]
        if not isinstance(totals, dict):
            raise TypeError("totals must be an object")
        statements = _percentage(totals, "percent_statements_covered")
        branches = _percentage(totals, "percent_branches_covered")
        combined = _percentage(totals, "percent_covered")
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        return False, f"Coverage report is invalid: {exc}"

    observed = (
        f"statements {statements:.2f}% / {minimum_statements:.2f}%, "
        f"branches {branches:.2f}% / {minimum_branches:.2f}%, "
        f"combined {combined:.2f}% / {minimum_combined:.2f}%"
    )
    failures = tuple(
        label
        for label, actual, minimum in (
            ("statements", statements, minimum_statements),
            ("branches", branches, minimum_branches),
            ("combined", combined, minimum_combined),
        )
        if actual < minimum
    )
    if failures:
        return False, f"Coverage gate failed ({', '.join(failures)}): {observed}"
    return True, f"Coverage gate passed: {observed}"


def _percentage(totals: dict[str, Any], key: str) -> float:
    value = totals[key]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{key} must be numeric")
    percentage = float(value)
    if not math.isfinite(percentage) or not 0.0 <= percentage <= 100.0:
        raise ValueError(f"{key} must be between 0 and 100")
    return percentage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--minimum-statements", type=float, default=DEFAULT_STATEMENT_MINIMUM)
    parser.add_argument("--minimum-branches", type=float, default=DEFAULT_BRANCH_MINIMUM)
    parser.add_argument("--minimum-combined", type=float, default=DEFAULT_COMBINED_MINIMUM)
    arguments = parser.parse_args(argv)
    passed, message = verify_coverage(
        arguments.report,
        minimum_statements=arguments.minimum_statements,
        minimum_branches=arguments.minimum_branches,
        minimum_combined=arguments.minimum_combined,
    )
    print(message, file=sys.stdout if passed else sys.stderr)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
