"""Whether the wall clock stepped back while a test ran (0.8.64).

Many tests compare times the application stamped at different moments: an Undo after its Apply, a
decision after an approval, a rename after a removal. A wall clock set back between two of them
makes the later one look earlier, and such a test fails for the computer, not the code. The
laptop runners' virtual machine did this on 2026-12-04: its clock was set back by up to 5 s
several times in every job, and the give-back guards, the re-audit's kept chain, the artwork
Undo, Activity and Home tests failed for it, a different few each run.

Each test's time is measured on both clocks. When the wall clock lost half a second or more
against the monotonic one, a failed test's report says so and the summary counts the tests.
"""

from __future__ import annotations

import time
from collections.abc import Generator
from typing import Final

import pytest

STEP_SECONDS: Final = 0.5
PROPERTY: Final = "wall_clock_lost_seconds"
_START = pytest.StashKey[tuple[float, float]]()
# The clocks themselves, never a test's patch of the time module.
_wall = time.time
_monotonic = time.monotonic


class WallClockWatch:
    def __init__(self) -> None:
        self.stepped: list[tuple[str, float, bool]] = []

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(self, item: pytest.Item) -> None:
        item.stash[_START] = (_wall(), _monotonic())

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(
        self, item: pytest.Item
    ) -> Generator[None, pytest.TestReport, pytest.TestReport]:
        report = yield
        start = item.stash.get(_START, None)
        if start is None or (report.when != "call" and not report.failed):
            return report
        lost = (_monotonic() - start[1]) - (_wall() - start[0])
        if lost >= STEP_SECONDS:
            report.user_properties.append((PROPERTY, round(lost, 3)))
            if report.failed:
                report.sections.append(
                    (
                        "wall clock",
                        f"The wall clock was set back {lost:.1f} s while this test ran: times "
                        "it compares can be out of order. Check this computer's clock.",
                    )
                )
        return report

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        for name, value in report.user_properties:
            if name == PROPERTY and isinstance(value, int | float):
                self.stepped.append((report.nodeid, float(value), report.failed))

    def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None:
        if not self.stepped:
            return
        tests = {nodeid for nodeid, _lost, _failed in self.stepped}
        failed = sorted({nodeid for nodeid, _lost, was_failed in self.stepped if was_failed})
        worst = max(lost for _nodeid, lost, _failed in self.stepped)
        terminalreporter.write_sep("-", "wall clock")
        terminalreporter.write_line(
            f"The wall clock was set back while {len(tests)} test(s) ran (up to {worst:.1f} s); "
            f"{len(failed)} of them failed. Times they compare can be out of order: check the "
            "computer's clock (a virtual machine's time sync) before reading these as defects."
        )
        for nodeid in failed:
            terminalreporter.write_line(f"  {nodeid}")
