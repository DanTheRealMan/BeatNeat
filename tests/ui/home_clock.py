"""One instant for Home's day words in tests (0.8.61).

Home's cards read the time with ``datetime.now`` to say Today, Tonight, Tomorrow, Yesterday or a
weekday. A test that built its times from the real clock failed when its run crossed midnight
(Yesterday instead of Today) or fell on a Sunday (next week's Sunday is a date, not "Sunday").
:func:`freeze_home_clock` makes the Home modules read ``now`` instead: no sleeps, no waiting
for a time of day.
"""

from __future__ import annotations

from datetime import datetime, tzinfo
from types import ModuleType

import pytest

from beatneat.ui import (
    home_activity,
    home_configuration,
    home_configuration_panel,
    home_dashboard,
    home_running,
    home_workspace,
)

HOME_CLOCK_MODULES: tuple[ModuleType, ...] = (
    home_activity,
    home_configuration,
    home_configuration_panel,
    home_dashboard,
    home_running,
    home_workspace,
)


def local_moment(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    """A wall-clock time on this computer, as an aware datetime."""

    return datetime(year, month, day, hour, minute).astimezone()


def freeze_home_clock(monkeypatch: pytest.MonkeyPatch, now: datetime) -> None:
    """Every ``datetime.now`` in the Home modules returns ``now`` (aware) from here on."""

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> FrozenDatetime:
            return cls.fromtimestamp(now.timestamp(), tz)

    for module in HOME_CLOCK_MODULES:
        monkeypatch.setattr(module, "datetime", FrozenDatetime)
