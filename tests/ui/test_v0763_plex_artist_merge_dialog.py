"""Desktop: the full account of an artist's duplicate Plex items (0.7.63), and Settings >
Integrations > Plex artist merge. The merge itself is driven in ``test_v099e_plex_artists.py``
(0.9.9: the chip Merge duplicates)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow
from beatneat.ui.plex_details import item_details_text, merge_text, plan_text

ALAN = "Alan O" + chr(0x2019) + "Day"
MERGE = {
    "identity_id": "k:alanoday",
    "canonical": ALAN,
    "member_rating_keys": ["249728", "310614"],
    "mergeable": True,
    "primary_rating_key": "249728",
    "primary_reason": "agent_canonical",
    "primary_reason_text": "the online agent's match, titled the canonical spelling",
    "duplicate_rating_keys": ["310614"],
    "refused": [],
    "blockers": [],
    "retitle": None,
    "notes": [],
}


def _duplicate(key: str, guid: str, tracks: int, *, merge: dict[str, Any]) -> dict[str, Any]:
    return {
        "rating_key": key,
        "title": ALAN,
        "guid": guid,
        "agent_matched": guid.startswith("plex://"),
        "class": "duplicate_items",
        "relation": "exact",
        "track_count": tracks,
        "unknown_track_count": 0,
        "identities": [],
        "other_items": [],
        "plan": {
            "repairable": False,
            "remedy": "none",
            "steps": [],
            "blockers": [{"code": "duplicate_items", "message": "Merge them."}],
            "notes": [],
            "skipped_tracks": [],
        },
        "repairable": False,
        "merge": merge,
        "mergeable": bool(merge.get("mergeable")),
        "next_action": "plex.artists.merge.preview",
    }


def _items() -> list[dict[str, Any]]:
    refused = {
        **MERGE,
        "identity_id": "k:bbking",
        "canonical": "B.B. King",
        "mergeable": False,
        "primary_rating_key": "27119",
        "duplicate_rating_keys": [],
        "refused": [{"rating_key": "260000", "title": "B.B. King", "code": "tags_still_differ"}],
        "blockers": [{"code": "nothing_to_merge", "message": "No other item can be merged."}],
    }
    return [
        _duplicate("249728", "plex://artist/5d07bc27", 4, merge=MERGE),
        _duplicate("310614", "tv.plex.agents.none://310614", 1, merge=MERGE),
        {**_duplicate("260000", "local://260000", 1, merge=refused), "title": "B.B. King"},
    ]


def test_merge_texts_name_the_primary_the_duplicates_and_the_reasons() -> None:
    primary, duplicate, refused = _items()
    assert merge_text(primary) == "keep; merge 1 duplicate into it"
    assert plan_text(duplicate) == "merge into 249728"
    assert plan_text(refused) == "not merged: tags still differ"
    assert merge_text({"rating_key": "1"}) is None
    retitled = {**primary, "merge": {**MERGE, "retitle": {"title": ALAN, "lock": True}}}
    assert merge_text(retitled) == f"keep; merge 1 duplicate into it, title -> {ALAN}"
    lines = item_details_text(retitled)
    assert f"then the title is set to {ALAN!r}, locked" in lines
    blocked = item_details_text(refused)
    assert "Not merged (nothing to merge)" in blocked and "stays: tags still differ" in blocked


def test_the_plex_artist_merge_setting_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    control = window.settings_controls.plex_artist_repair_settings.merge_tags
    assert control.isChecked() and control.accessibleName() and control.toolTip()
    control.setChecked(False)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.plex_artist_merge_require_canonical_tags is False
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert not reloaded.settings_controls.plex_artist_repair_settings.merge_tags.isChecked()
