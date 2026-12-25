"""0.9.9: the question of Plex artist items shows what Plex has now.

A repair plan keeps the item as Plex has it now under ``before``. The question looked for it beside
the plan, so an item with an online match said "No online match" where the page said "Matched
online". The plan here is the real one, made against the synthetic Plex server."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.ui.test_v099e_plex_artists import item, retitle
from tests.unit.automation.test_v0762_plex_artist_repair import _fresh, _library

from beatneat.ui.plex_artists_tool import repair_preview

__all__ = ["_fresh"]  # its fixture: no saved catalog of another test


def _rows(preview: dict[str, Any], key: str) -> list[tuple[str, str | None, str | None]]:
    spec = repair_preview(preview, [key]).spec
    assert spec is not None
    return [(row.field, row.before, row.after) for row in spec.rows]


def test_a_match_that_goes_is_shown_as_the_match_plex_has(tmp_path: Path) -> None:
    service, plex, _music = _library(tmp_path)
    preview = service.preview_plex_artist_repair(["310614"])
    (entry,) = preview["items"]
    assert entry["before"]["agent_matched"] is True
    title = plex.artists["310614"]["title"]
    assert _rows(preview, "310614") == [
        ("Online match", "Matched online", None),
        ("Title", title, entry["plan"]["steps"][1]["title"]),
    ]


def test_a_sort_title_that_changes_shows_the_one_plex_has() -> None:
    planned = item("11", "The Glass Pines", "ok", retitle("The Glass Pines", sort="Glass Pines"))
    preview = {"items": [planned], "refused": [], "confirmation_id": "c" * 32}
    planned["before"] = {"title": "The Glass Pines", "title_sort": "Pines", "agent_matched": True}
    assert _rows(preview, "11") == [("Sorts as", "Pines", "Glass Pines")]
    planned["before"]["title_sort"] = None
    assert _rows(preview, "11") == [("Sorts as", None, "Glass Pines")]
