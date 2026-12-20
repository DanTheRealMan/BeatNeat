"""A single existing Home countdown for people who use sound identification."""

from __future__ import annotations

from datetime import date, datetime, time

import pytest

from beatneat.application.home_status import read_home_configuration
from beatneat.config import UserSettings
from beatneat.ui.home_configuration import configuration_rows

_NOTICE = (
    "Finding songs by sound needs your own AcoustID key. Connect your account, it takes a minute."
)


def _rows(tmp_path, today, *, stored=False, online=True, enabled=True, days=60):
    now = datetime.combine(today, time(12)).astimezone()
    settings = UserSettings(
        online_lookup_enabled=online, acoustid_enabled=enabled, home_acoustid_warning_days=days
    )
    config = read_home_configuration(
        settings, tmp_path / "synthetic.sqlite3", acoustid_key_configured=stored, now=now
    )
    return configuration_rows(
        config, None, None, read_only=False, recovery_configured=True, now=now
    )


@pytest.mark.parametrize(
    ("today", "days_left"),
    [
        (date(2026, 12, 1), 31),
        (date(2026, 12, 31), 1),
        (date(2027, 1, 1), 0),
        (date(2027, 5, 3), -122),
    ],
)
def test_old_countdown_offers_one_connection_and_drops_only_the_date(tmp_path, today, days_left):
    rows = _rows(tmp_path, today)
    [key] = [row for row in rows if row.label == "AcoustID user API key"]
    assert key.why == _NOTICE
    assert key.action == "Connect account…" and key.destination == "acoustid_connect"
    assert sum(row.why == _NOTICE for row in rows) == 1
    if days_left > 0:
        assert key.due_at is not None and key.due_at.date() == date(2027, 1, 1)
        assert key.due.startswith(str(days_left))
    else:
        assert key.due_at is None and not key.due_note
        assert "2027" not in " ".join([key.detail, key.why, key.due])


@pytest.mark.parametrize("changes", [{"stored": True}, {"online": False}, {"enabled": False}])
def test_ready_or_disabled_identification_never_asks_for_a_key(tmp_path, changes):
    for today in (date(2026, 12, 20), date(2027, 1, 2)):
        rows = _rows(tmp_path, today, **changes)
        assert not any(row.why == _NOTICE or row.destination == "acoustid_connect" for row in rows)


def test_home_still_obeys_the_configured_countdown(tmp_path):
    before = _rows(tmp_path, date(2026, 12, 28), days=3)
    on_date = _rows(tmp_path, date(2026, 12, 29), days=3)
    assert not any(row.why == _NOTICE for row in before)
    assert any(row.why == _NOTICE for row in on_date)
