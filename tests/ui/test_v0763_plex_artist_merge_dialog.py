"""Desktop: Plex artist items merges an artist's duplicate Plex items (0.7.63), driven against a
fake automation service; and Settings > Integrations > Plex artist merge.

0.8.37 (part RD2): the window retired onto the five-step page; the
merge is its More menu's write action (Merge duplicate items…), with the one structured
confirmation."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from tests.ui.tool_pages import audit, cell, idle, log, open_page, run_menu_action

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.action_icons import WRITE_ACTION_PROPERTY
from beatneat.ui.main_window import MainWindow
from beatneat.ui.plex_details import item_details_text, merge_text, plan_text
from beatneat.ui.tool_adapters_plex import PlexArtistsTool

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


class FakeMergeService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.threads: set[int] = set()

    def _record(self, name: str, **arguments: Any) -> None:
        self.threads.add(threading.get_ident())
        self.calls.append((name, arguments))

    def audit_plex_artists(self, **arguments: Any) -> dict[str, Any]:
        self._record("audit", classes=arguments.get("classes"))
        items = _items()
        return {
            "items": items,
            "count": len(items),
            "total": len(items),
            "offset": 0,
            "next_offset": None,
            "summary": {"items": 7260, "class_counts": {"duplicate_items": 3}},
        }

    def preview_plex_artist_merge(self, rating_keys: Sequence[str]) -> dict[str, Any]:
        self._record("merge_preview", rating_keys=list(rating_keys))
        return {
            "confirmation_id": "m" * 64,
            "groups": [
                {
                    "identity_id": "k:alanoday",
                    "canonical": ALAN,
                    "primary": {"rating_key": "249728", "title": ALAN, "track_count": 4},
                    "duplicates": [{"rating_key": "310614", "title": ALAN, "track_count": 1}],
                    "retitle": None,
                    "track_count": 5,
                }
            ],
            "group_count": 1,
            "duplicate_count": 1,
            "retitle_count": 0,
            "track_count": 5,
            "refused": [],
            "undo": {"available": False, "note": "A Plex artist merge is not undone by the tool."},
        }

    def execute_plex_artist_merge(
        self,
        rating_keys: Sequence[str],
        *,
        confirmation_id: str,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        self._record(
            "merge_execute", rating_keys=list(rating_keys), confirmation_id=confirmation_id
        )
        if progress is not None:
            progress(1, 1, ALAN)
        return {
            "batch_id": "b" * 32,
            "status": "completed",
            "groups": [
                {
                    "canonical": ALAN,
                    "primary_rating_key": "249728",
                    "merged_rating_keys": ["310614"],
                    "outcome": "verified",
                }
            ],
            "group_count": 1,
            "merged_count": 1,
            "verified_count": 1,
            "unverified_count": 0,
            "failed_count": 0,
        }


def test_the_page_previews_and_confirms_merging_duplicate_items(qtbot: Any) -> None:
    service = FakeMergeService()
    page, specs = open_page(qtbot, service, PlexArtistsTool())
    merge = next(a for a in page.more_menu.actions() if a.objectName() == "toolRunAction_merge")
    assert merge.toolTip() and merge.property(WRITE_ACTION_PROPERTY) is None
    page._refresh_more_menu()
    assert not merge.isEnabled()  # nothing listed yet
    audit(qtbot, page, 3)
    assert cell(page, 0, 6) == "keep; merge 1 duplicate into it"
    assert cell(page, 1, 6) == "merge into 249728"
    assert cell(page, 2, 6) == "not merged: tags still differ"
    assert [row.selectable for row in page.rows] == [True, True, False]
    assert page.select_key("310614")
    details = page.details.toPlainText()
    assert "Merge of the artist" in details and "merged into it: 310614" in details

    run_menu_action(qtbot, page, "merge")
    idle(qtbot, page, lambda: "Merged the duplicate Plex items" in page.message_label.text())
    assert threading.get_ident() not in service.threads
    assert service.calls[1] == ("merge_preview", {"rating_keys": ["249728", "310614"]})
    execute = next(arguments for name, arguments in service.calls if name == "merge_execute")
    assert execute == {"rating_keys": ["249728", "310614"], "confirmation_id": "m" * 64}
    [spec] = specs
    assert spec.title == "Merge the duplicate items of 1 artist"
    assert spec.eyebrow == "Changes Plex" and spec.kind == "change"
    assert spec.rows[0].before == f"{ALAN} (310614)" and spec.rows[0].after == f"{ALAN} (249728)"
    assert "not undone by the tool" in spec.reversibility
    assert "not undone by the tool" in log(page) or "no automatic Undo" in log(page)
    # The page audits again after the write (the merge took the items away in Plex).
    idle(qtbot, page, lambda: [name for name, _ in service.calls].count("audit") == 2)


def test_a_cancelled_merge_changes_nothing(qtbot: Any) -> None:
    service = FakeMergeService()
    page, specs = open_page(qtbot, service, PlexArtistsTool(), confirm=lambda _spec: False)
    audit(qtbot, page, 3)
    run_menu_action(qtbot, page, "merge")
    idle(qtbot, page, lambda: "Cancelled" in page.message_label.text())
    assert [call[0] for call in service.calls] == ["audit", "merge_preview"]
    assert len(specs) == 1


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
