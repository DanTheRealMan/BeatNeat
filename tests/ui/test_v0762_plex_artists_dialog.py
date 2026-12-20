"""Desktop: Tools > Plex > Plex artist items, the audit and confirmed repair of Plex artist items
(0.7.62), driven against a fake automation service; and Settings > Integrations > Plex artist
repair.

0.8.37 (part RD2): the Plex Artists window retired onto the five-step
tool page, with every option it had (the class filter, the title filter, the item in full, the
merge of duplicate items); these tests drive the page."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton
from tests.ui.tool_pages import audit, cell, headers, idle, log, open_page, preview

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_details import item_details_text, plan_text
from beatneat.ui.tool_adapters_plex import PlexArtistsTool

BATCH = "b" * 32
JAY_STYLED = "JA" + chr(0x178) + "-Z"
JAY = "Jay" + chr(0x2010) + "Z"


def _items() -> list[dict[str, Any]]:
    return [
        {
            "rating_key": "185471",
            "title": JAY_STYLED,
            "guid": "plex://artist/5d07",
            "agent_matched": True,
            "class": "title_differs",
            "class_message": "Every track belongs to one artist.",
            "relation": "diacritics",
            "track_count": 54,
            "unknown_track_count": 0,
            "identities": [
                {
                    "key": "jayz",
                    "canonical": JAY,
                    "relation": "diacritics",
                    "track_count": 54,
                    "tag_spellings": [{"value": JAY, "tracks": 54}],
                }
            ],
            "other_items": [],
            "plan": {
                "repairable": True,
                "remedy": "retitle",
                "steps": [{"kind": "retitle", "title": JAY, "title_sort": None, "lock": True}],
                "blockers": [],
                "notes": [],
                "skipped_tracks": [],
            },
            "repairable": True,
            "next_action": "plex.artists.repair.preview",
        },
        {
            "rating_key": "500",
            "title": "Peter Yarrow",
            "guid": "plex://artist/yarrow",
            "agent_matched": True,
            "class": "mixed",
            "relation": None,
            "track_count": 3,
            "unknown_track_count": 1,
            "identities": [],
            "plan": {
                "repairable": True,
                "remedy": "refile",
                "steps": [
                    {
                        "kind": "refile",
                        "track_count": 1,
                        "tracks": [
                            {"path": "M:/Stray.mp3", "album_artist": "The Strays", "album": "S"}
                        ],
                    }
                ],
                "blockers": [],
                "notes": ["Tracks credited to an alias stay."],
                "skipped_tracks": [],
            },
            "repairable": True,
        },
        {
            "rating_key": "21",
            "title": "Various Artists",
            "guid": "local://21",
            "agent_matched": False,
            "class": "unrelated",
            "relation": "none",
            "track_count": 1,
            "unknown_track_count": 0,
            "identities": [],
            "plan": {
                "repairable": False,
                "remedy": "none",
                "steps": [],
                "blockers": [{"code": "various_artists_container", "message": "Never."}],
                "notes": [],
                "skipped_tracks": [],
            },
            "repairable": False,
            "next_action": "plex.misfiled.list",
        },
    ]


class FakePlexArtistsService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.threads: set[int] = set()

    def _record(self, name: str, **arguments: Any) -> None:
        self.threads.add(threading.get_ident())
        self.calls.append((name, arguments))

    def audit_plex_artists(
        self,
        *,
        classes: Sequence[str] | None = None,
        repairable_only: bool = False,
        limit: int = 100,
        offset: int = 0,
        progress: Callable[[int, int | None, str], None] | None = None,
        **_unused: Any,
    ) -> dict[str, Any]:
        self._record(
            "audit", classes=classes, repairable_only=repairable_only, limit=limit, offset=offset
        )
        if progress is not None:
            progress(7, None, "track_membership_page")
        items = [item for item in _items() if not repairable_only or item["repairable"]]
        return {
            "items": items,
            "count": len(items),
            "total": len(items),
            "offset": 0,
            "next_offset": None,
            "summary": {
                "items": 7265,
                "class_counts": {"title_differs": 1, "mixed": 1, "unrelated": 1, "ok": 5870},
                "repairable_items": 2,
            },
        }

    def preview_plex_artist_repair(self, rating_keys: Sequence[str]) -> dict[str, Any]:
        self._record("preview", rating_keys=list(rating_keys))
        return {
            "confirmation_id": "c" * 64,
            "items": [_items()[0]],
            "item_count": 1,
            "step_counts": {"retitle": 1},
            "refile_track_count": 0,
            "refused": [
                {
                    "rating_key": "500",
                    "title": "Peter Yarrow",
                    "reason": "not_repairable",
                    "blockers": [{"code": "unknown_tracks_present"}],
                }
            ],
            "undo": {"available": True, "note": "Undo puts titles back."},
        }

    def execute_plex_artist_repair(
        self,
        rating_keys: Sequence[str],
        *,
        confirmation_id: str,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        self._record("execute", rating_keys=list(rating_keys), confirmation_id=confirmation_id)
        if progress is not None:
            progress(1, 1, JAY_STYLED)
        return {
            "batch_id": BATCH,
            "status": "completed",
            "items": [
                {
                    "rating_key": "185471",
                    "title_before": JAY_STYLED,
                    "outcome": "verified",
                    "remedy": "retitle",
                }
            ],
            "verified_count": 1,
            "unverified_count": 0,
            "failed_count": 0,
            "refiled_paths": [],
            "undo": {"available": True, "batch_id": BATCH, "note": ""},
        }

    def undo_plex_artist_repair(self, operation_id: str) -> dict[str, Any]:
        self._record("undo", operation_id=operation_id)
        return {
            "items": [{"rating_key": "185471", "outcome": "undone"}],
            "item_count": 1,
            "undone_count": 1,
        }


def test_page_audits_previews_repairs_and_undoes(qtbot: Any) -> None:
    service = FakePlexArtistsService()
    page, specs = open_page(qtbot, service, PlexArtistsTool())
    assert page.title_label.text() == "Plex artist items"
    classes = page.findChild(QComboBox, "toolRunFilter_classes")
    assert isinstance(classes, QComboBox) and classes.currentData() is None
    title = page.findChild(QLineEdit, "toolRunFilter_title")
    assert isinstance(title, QLineEdit) and "title contains" in title.placeholderText()
    assert page.full_tool_button.isHidden()

    audit(qtbot, page, 3)
    assert threading.get_ident() not in service.threads
    assert service.calls[0][1]["classes"] is None
    assert headers(page) == [
        "",
        "Plex artist",
        "Class",
        "Title is",
        "Tracks",
        "Match",
        "Repair / why not",
    ]
    assert cell(page, 0, 1) == JAY_STYLED
    assert cell(page, 0, 2) == "Title differs"
    assert cell(page, 0, 3) == "diacritics"
    assert cell(page, 0, 5) == "agent"
    assert cell(page, 0, 6) == f"title -> {JAY} (locked)"
    assert cell(page, 1, 4) == "3 (1 unknown)"
    assert cell(page, 2, 6) == "not repaired: various artists container"
    assert "2 repairable" in log(page)
    # The item that cannot be repaired is listed but cannot be checked.
    assert [row.selectable for row in page.rows] == [True, True, False]

    title.setText("yarrow")
    assert page.table.rowCount() == 1
    title.setText("")

    assert page.select_key("185471")
    details = page.details.toPlainText()
    assert "online agent" in details and f"set the title to {JAY!r}, locked" in details

    preview(qtbot, page, ["185471", "500"])
    assert service.calls[1] == ("preview", {"rating_keys": ["185471", "500"]})
    page.apply_button.click()
    idle(qtbot, page, lambda: page.undo_button.isVisible())
    [spec] = specs
    assert spec.title == "Repair 1 Plex artist item" and spec.eyebrow == "Changes Plex"
    assert spec.rows[0].after == f"title -> {JAY} (locked)"
    assert any("unknown tracks present" in problem for problem in spec.problems)
    assert "media files" in spec.unchanged
    execute = next(arguments for name, arguments in service.calls if name == "execute")
    assert execute == {"rating_keys": ["185471", "500"], "confirmation_id": "c" * 64}
    assert "Repaired 1 artist item in Plex" in page.message_label.text()
    assert f"{JAY_STYLED} (185471): verified" in log(page)

    page.undo_button.click()
    idle(qtbot, page, lambda: "1 of 1 artist item" in page.message_label.text())
    assert any(
        name == "undo" and arguments["operation_id"] == BATCH for name, arguments in service.calls
    )

    classes.setCurrentIndex(1)
    audit(qtbot, page, 2)
    assert service.calls[-1][1]["repairable_only"] is True
    assert service.calls[-1][1]["classes"] is None


def test_text_helpers_name_the_repair_and_the_reasons() -> None:
    various = _items()[2]
    assert plan_text(various) == "not repaired: various artists container"
    assert "Next: plex.misfiled.list" in item_details_text(various)
    mixed = item_details_text(_items()[1])
    assert "re-file 1 track by their tags" in mixed and "Note: Tracks credited" in mixed


def test_main_window_opens_plex_artists_from_library(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    button = window.findChild(QPushButton, "plexArtistsButton")
    assert button is not None and button.accessibleName() and button.toolTip()
    button.click()
    # 0.8.37 (part RD2): the five-step page, no window.
    assert window.navigation.currentRow() == Workspace.TOOLS
    run_page = window.tools_workspace.run_page
    assert run_page.adapter is not None and run_page.adapter.key == "plex_artists"


def test_the_plex_artist_repair_settings_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    group = window.settings_controls.plex_artist_repair_settings
    assert group.lock_titles.isChecked() and group.unmatch.isChecked() and group.refile.isChecked()
    assert group.joint.currentData() == "leave"
    for control in (group.lock_titles, group.unmatch, group.refile, group.joint):
        assert control.accessibleName() and control.toolTip()
    group.lock_titles.setChecked(False)
    group.unmatch.setChecked(False)
    group.refile.setChecked(False)
    group.joint.setCurrentIndex(group.joint.findData("refile"))
    window.save_settings()
    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.plex_artist_repair_lock_titles is False
    assert settings.plex_artist_repair_unmatch_contradicting is False
    assert settings.plex_artist_repair_refile_tracks is False
    assert settings.plex_artist_repair_joint_credits == "refile"
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.plex_artist_repair_settings.joint.currentData() == "refile"
    assert not reloaded.settings_controls.plex_artist_repair_settings.lock_titles.isChecked()
