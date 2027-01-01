"""0.8.64: Owned and played shows the last full re-read.

Beside Read plays from Plex now and Read all plays again, a line says when Plex's whole play
history was last read again and what came of it (the plays replaced, or kept and why, or that
it could not finish), and when the next one runs (none while only the owner chooses it). The
synthetic source with a fake control (no Plex, no network).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

import pytest
from tests.ui.test_v0864_owned_played_plex import FakeControl, _section, _view

from beatneat.ui import genres_extras
from beatneat.ui.genres_extras import read_all_again_text


class December(date):
    """The day of these examples. On the night itself the line says "today"."""

    @classmethod
    def today(cls) -> date:
        return date(2026, 12, 5)


class ScheduledControl(FakeControl):
    def __init__(self, document: Mapping[str, Any] | None) -> None:
        super().__init__()
        self.document = document

    def status(self) -> Mapping[str, Any]:
        found = dict(super().status())
        if self.document is not None:
            found["read_all_again"] = self.document
        return found


def _last(result: str, **more: Any) -> dict[str, Any]:
    return {
        "result": result,
        "message": "",
        "dropped": 0,
        "automatic": True,
        "finished_at": "2026-12-01T09:00:00+00:00",
        "ago": "4 days ago",
        **more,
    }


def test_the_line_sits_under_the_buttons_and_says_what_came_of_it(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(genres_extras, "date", December)
    control = ScheduledControl(
        {
            "schedule": "monthly",
            "last": _last("replaced", dropped=2),
            "replaced_at": "2026-12-01T09:00:00+00:00",
            "next_night": "2027-01-01",
        }
    )
    view = _view(_section(qtbot, control))
    line = view.again_status
    assert line.objectName() == "genresPlexReadAllStatus"
    assert line.accessibleName() == "Last full re-read of Plex's plays"
    # 0.8.65: on a row of its own, so a long line never pushes Pause and Cancel out of sight.
    assert view.lines.layout().indexOf(line) >= 0
    assert view.controls.layout().indexOf(line) == -1
    assert view.controls.layout().indexOf(view.cancel_button) >= 0
    assert view.layout().indexOf(view.lines) == view.layout().indexOf(view.bar) + 1
    assert all(
        not button.isVisibleTo(view)
        for button in (view.pause_button, view.continue_button, view.cancel_button)
    )
    assert line.isVisibleTo(view)
    assert line.text() == (
        "Full re-read 4 days ago: plays replaced, 2 deleted in Plex dropped. Next: early on Jan 1."
    )
    assert "every month" in view.again_button.toolTip().casefold()
    assert "stays counted until you do this" in view.again_button.toolTip()


def test_a_kept_full_reread_says_why() -> None:
    reason = "Plex listed different plays on two reads in a row."
    document = {
        "schedule": "weekly",
        "last": _last(
            "kept", message=f"Read all plays again kept the plays already read: {reason}"
        ),
        "replaced_at": None,
        "next_night": "2026-12-06",
    }
    assert read_all_again_text(document, today=date(2026, 12, 5)) == (
        f"Full re-read 4 days ago kept the plays already read: {reason} Next: early on Dec 6."
    )


def test_the_other_results_and_the_schedules() -> None:
    today = date(2026, 12, 5)
    failed = {"schedule": "monthly", "last": _last("failed", message="Plex did not answer.")}
    assert read_all_again_text({**failed, "next_night": "2026-12-06"}, today=today) == (
        "Full re-read 4 days ago could not finish: Plex did not answer. Next: early on Dec 6."
    )
    stopped = {"schedule": "monthly", "last": _last("stopped"), "next_night": "2026-12-05"}
    assert read_all_again_text(stopped, today=today) == (
        "Full re-read 4 days ago was interrupted. Next: early today."
    )
    none_yet = {"schedule": "weekly", "last": None, "next_night": "2026-12-06"}
    assert read_all_again_text(none_yet, today=today) == (
        "No full re-read yet. Next: early on Dec 6."
    )
    replaced = {"schedule": "manual", "last": _last("replaced"), "next_night": None}
    assert read_all_again_text(replaced, today=today) == (
        "Full re-read 4 days ago: plays replaced, none to drop. Only when you choose it."
    )
    assert read_all_again_text({"schedule": "manual", "last": None}, today=today) == (
        "No full re-read yet. Only when you choose it."
    )
    # A status without it (an older server): no line.
    assert read_all_again_text({}, today=today) == ""


def test_without_the_status_the_line_stays_empty(qtbot: Any) -> None:
    view = _view(_section(qtbot, ScheduledControl(None)))
    assert view.again_status.text() == ""
