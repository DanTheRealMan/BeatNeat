"""0.8.64: a mark's facet by the year played is found by the mark, not by its spelling, and
Library openings keep their order.

* ``analytics.tracks`` takes a mark's compact JSON in any equal spelling (other spacing or key
  order): the tracks counted from the plays are looked up by the mark itself.
* A Library opening carries a sequence number; an older one never replaces a newer one.

A fake Plex server and synthetic tracks; no network.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.unit.automation.test_v0864_plex_plays_operations import service  # noqa: F401

from beatneat.automation import plex_plays_operations
from beatneat.domain.analytics import newer_drill
from beatneat.domain.genre_marks import GenreMark


@pytest.mark.parametrize("program", [True, False], ids=["program", "legacy"])
def test_an_equal_spelling_of_a_played_facet_lists_the_same_tracks(
    service: Any,  # noqa: F811 (the fixture)
    program: bool,
) -> None:
    service.invoke("plex.plays.read", {})
    assert plex_plays_operations.keeper(service).wait(60)
    options: dict[str, Any] = {"basis": "played", "measure": "plays"}
    if program:
        options["plays_source"] = "plex"
    cell = service.invoke("analytics.genres.series", options)["cells"][0]
    facet = cell["mark"]["facet"]
    canonical = service.invoke("analytics.tracks", {"facets": [facet]})
    assert canonical["total"] == cell["tracks"]
    spaced = json.dumps(json.loads(facet["value"]), indent=1)
    assert spaced != facet["value"]
    assert GenreMark.decoded(spaced) == GenreMark.decoded(facet["value"])
    again = service.invoke("analytics.tracks", {"facets": [{**facet, "value": spaced}]})
    assert again["total"] == canonical["total"]


def test_an_older_opening_never_replaces_a_newer_one() -> None:
    seen: dict[str, int] = {}
    assert newer_drill({"kind": "library", "chart": "Genres over time", "sequence": 3}, seen)
    assert not newer_drill({"kind": "library", "chart": "Genres over time", "sequence": 2}, seen)
    assert not newer_drill({"kind": "library", "chart": "Genres over time", "sequence": 3}, seen)
    assert newer_drill({"kind": "library", "chart": "Genres over time", "sequence": 4}, seen)
    # Another chart keeps its own order; an opening without a number always opens.
    assert newer_drill({"kind": "library", "chart": "Other chart", "sequence": 1}, seen)
    assert newer_drill({"kind": "library", "chart": "Genres over time"}, seen)
