"""Home uses plain operation names and keeps the status separate from the action."""

from dataclasses import replace

import pytest

from beatneat.application.home_status import _named
from beatneat.db.operation_run_repository import RunCard
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.home_running import _unit, server_view


@pytest.mark.parametrize(
    "operation,name,done,fill",
    [
        ("library.tags.undo", "Undoing a tag edit", "Tag edit undone", False),
        ("review.letters.execute", "Repairing garbled letters", "Garbled letters repaired", False),
        (
            "library.tags.release.preview",
            "Checking disc titles, sort names, artist lists and conductors",
            "Disc titles, sort names, artist lists and conductors preview",
            False,
        ),
        (
            "library.tags.batch.apply",
            "Filling disc titles, sort names, artist lists and conductors",
            "Disc titles, sort names, artist lists and conductors filled",
            True,
        ),
    ],
)
def test_card_names_and_units_in_each_state_and_draft(operation, name, done, fill):
    card = RunCard("r", operation, "running", 1, 2, None, "", transport="http")
    for status in ("running", "paused", "failed", "completed"):
        row = _named(replace(card, status=status), release_fill=fill)
        expected = done if status == "completed" else name
        view = server_view(row)
        assert (view.state, view.name, view.unit) == (status, expected, "songs")
        assert view.writes == (operation != "library.tags.release.preview")
        for language in ("de", "fr", "es"):
            with using_catalog(load_catalog(language)):
                translated = server_view(row)
                assert translated.name and translated.name != expected
                assert _unit(row.unit) != "songs"
