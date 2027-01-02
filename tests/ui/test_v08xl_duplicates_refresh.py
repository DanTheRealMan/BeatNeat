"""0.8.10: the refreshed Duplicates workspace.

The groups of the duplicate-copies audit on the left, the selected group's copies side by side on
the right (stacked when narrow), why the copy is kept, Keep a different copy, Check the bytes
match and Remove N copies… through the one structured confirmation (kind ``remove``), with the
completion message's Undo restoring the run. A chosen copy replaces the kept copy of its own
format class only, and the rail counts the groups the workspace lists. Driven against a fake
automation service that records every call; the removal path itself is tested in
``tests/unit/automation/test_v08xl_duplicates_keep_choice.py``.
"""

from __future__ import annotations

import dataclasses
import sys
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import QApplication, QBoxLayout, QMessageBox, QWidget
from tests.ui.lazy_pages import build_page
from tests.ui.look_alikes_pages import check_look_alikes

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import normalize_path
from beatneat.domain.duplicate_copies import group_id as plan_group_id
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.duplicates_controller import removal_confirmation
from beatneat.ui.duplicates_presenter import (
    KEEP_ALSO,
    KEEP_CHOSEN,
    KEEP_RANKED,
    REMOVE,
    byte_check_text,
    group_view,
    plex_words,
    summary_text,
    tags_text,
)
from beatneat.ui.duplicates_workspace import CopyCard, _Waveform
from beatneat.ui.job_choices import answer_with
from beatneat.ui.look_alikes_controller import LookAlikesController
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme
from beatneat.ui.track_context_menu import TrackMenuInstaller, menu_action

KEPT = "C:/Music/Neon Atlas/Afterglow/01 - Afterglow.mp3"
COMPILATION = "C:/Music/Various Artists/Summer Drive Hits Vol. 3/01 - Neon Atlas - Afterglow.mp3"
DOWNLOAD = "C:/Music/Downloads/neon atlas - afterglow (128k).mp3"
RUN_ID = "a" * 32
TRASH = "Recycle Bin" if sys.platform == "win32" else "Trash"


def test_read_only_desktop_uses_the_verified_server_for_plex_facts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    database = tmp_path / "synthetic-inventory.sqlite3"
    holder = object()
    connect = Mock()
    server = connect.return_value
    # The verified transport reports a paused server run with its durable resume ID.
    server.run_operation.return_value = {"cancelled": True, "desktop_paused_run_id": "pause-id"}
    monkeypatch.setattr("beatneat.db.engine.database_path_of", lambda _: database)
    monkeypatch.setattr(
        "beatneat.ui.look_alikes_controller.import_module",
        lambda name: (
            SimpleNamespace(DesktopServer=SimpleNamespace(connect=connect))
            if name == "beatneat.automation.desktop_server"
            else None
        ),
    )
    settings = UserSettings()
    window = SimpleNamespace(
        _safe_mode=False,
        database_writer_state="read_only",
        writer_lease_controller=SimpleNamespace(tool_server_holder=lambda: holder),
        _session_factory=object(),
        _user_settings=settings,
        _create_ui_automation_service=Mock(side_effect=AssertionError("Unexpected local read")),
    )
    controller = SimpleNamespace(_window=window)
    token = ScanCancellationToken()
    token.request_pause()

    def progress(_done: int, _total: int, _message: str) -> None:
        return None

    reading = LookAlikesController._read_duplicate_plex_facts
    result = reading(controller, "comparison-synthetic", progress, token, None)
    connect.assert_called_once_with(database, holder, settings)
    arguments, options = server.run_operation.call_args
    assert arguments == (
        "library.duplicates.plex_facts.refresh",
        {"comparison_id": "comparison-synthetic"},
    )
    assert options["control"]() == "pause"
    assert result == {"run_id": "pause-id", "paused": True, "stopped": True}

    token.request_resume()
    server.run_operation.return_value = {"read": 3, "stopped": False}
    assert reading(controller, "comparison-synthetic", progress, token, "pause-id")["read"] == 3
    assert server.run_operation.call_args.kwargs["resume_id"] == "pause-id"
    window.writer_lease_controller.tool_server_holder = lambda: None
    with pytest.raises(ValueError, match="verified local background server"):
        reading(controller, "comparison-synthetic", progress, token, None)
    window._create_ui_automation_service.assert_not_called()


def _member(path: str, *, kept: bool, **extra: Any) -> dict[str, Any]:
    return {
        "path": path,
        "format": "mp3",
        "lossless": False,
        "bitrate_kbps": 192,
        "sample_rate": 44100,
        "duration_seconds": 271.0,
        "tag_status": "none",
        "size_bytes": 7_100_000,
        "title": "Afterglow",
        "artist": "Neon Atlas",
        "album": "Afterglow",
        "album_artist": "Neon Atlas",
        "kept": kept,
        **extra,
    }


def _group() -> dict[str, Any]:
    return {
        "group_id": "dup-aaaaaaaaaaaaaaaaaaaa",
        "status": "copies",
        "proof_kind": "identical_audio",
        "members": [
            _member(KEPT, kept=True, folder_fit="artist_album", decided_by="folder_fit"),
            _member(
                COMPILATION,
                kept=False,
                album="Summer Drive Hits Vol. 3",
                album_artist="Various Artists",
                deciding_stage="folder_fit",
                successor_path=KEPT,
            ),
            _member(
                DOWNLOAD,
                kept=False,
                bitrate_kbps=64,
                album=None,
                album_artist=None,
                deciding_stage="folder_fit",
                successor_path=KEPT,
            ),
        ],
        "kept_path": KEPT,
        "kept_by": "ranking",
        "kept_because": (
            "The copies' audio ranks equal; this copy has a folder that fits its tags "
            "(duplicate_copies_prefer_fitting_folders)."
        ),
        "remove_paths": [COMPILATION, DOWNLOAD],
        "bytes_freed": 9_400_000,
        "removable": True,
        "not_removable": [],
        "album_rule": None,
        "album_cluster_id": None,
    }


def _whole_album_group() -> dict[str, Any]:
    group = _group()
    return {
        **group,
        "group_id": "dup-bbbbbbbbbbbbbbbbbbbb",
        "album_rule": "whole_album",
        "members": [
            {
                **member,
                "title": "Back Roads",
                "path": member["path"].replace("Afterglow", "Back Roads"),
            }
            for member in group["members"]
        ],
    }


class FakeService:
    """The automation calls the Duplicates controller makes, recorded."""

    def __init__(self, groups: list[dict[str, Any]]) -> None:
        self.groups = groups
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.capacity: dict[str, Any] | None = {
            "allowed": True,
            "message": "Recovery usage after this action: 1 file, 4.5 MiB.",
        }

    def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("audit", options))
        return {
            "items": [dict(group) for group in self.groups],
            "offset": options.get("offset", 0),
            "scanned": len(self.groups),
            "clusters_total": len(self.groups),
            "next_offset": None,
        }

    def _preview(self, paths: Sequence[Path], keep: Any) -> dict[str, Any]:
        named = {str(path).replace("\\", "/") for path in paths}
        group = next(
            group
            for group in self.groups
            if named <= {member["path"] for member in group["members"]}
        )
        chosen = None if not keep else str(next(iter(keep.values()))).replace("\\", "/")
        kept = chosen or group["kept_path"]
        # As the service: the ranking may keep one copy per format class, and the choice
        # replaces the kept copy of its own class only.
        lossless = {member["path"]: member["lossless"] for member in group["members"]}
        others = {
            member["path"]
            for member in group["members"]
            if member["kept"]
            and member["path"] != kept
            and (not chosen or member["lossless"] != lossless[chosen])
        }
        members = [
            {**member, "kept": member["path"] == kept or member["path"] in others}
            for member in group["members"]
            if member["path"] in named
        ]
        removed = [member["path"] for member in members if not member["kept"]]
        planned = {
            **group,
            "members": members,
            "kept_path": kept,
            "kept_by": "you" if chosen else "ranking",
            "kept_because": (
                group["kept_because"]
                if not chosen
                else f"You chose this copy; {Path(min(others)).name} is kept as the best "
                f"{Path(min(others)).suffix[1:].upper()} copy."
                if others
                else "You chose this copy."
            ),
            "remove_paths": removed,
            "bytes_freed": 4_700_000 * len(removed),
            "user_data": [
                {
                    "target_path": kept,
                    "removed_paths": removed,
                    "carries": True,
                    "plex_target": {"user_rating": 8.0, "view_count": 18},
                    "plex": {
                        "rating": None,
                        "plays_to_add": 3,
                        "tags_to_add": {"collection": ["Road Trip"]},
                        "sources": [
                            {"path": path, "rating_key": "7", "user_rating": None, "view_count": 3}
                            for path in removed[:1]
                        ],
                    },
                }
            ],
        }
        # The real removal plan has its own members and reasons but no ranking.
        planned.pop("ranking", None)
        return planned

    def preview_duplicate_copies_removal(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("preview", options))
        requested = [path for path in options["paths"] if path not in options.get("kept_paths", ())]
        group = self._preview(requested, options.get("keep"))
        if group.get("album_rule") == "whole_album" and options.get("keep"):
            return {
                "confirmation_id": None,
                "groups": [],
                "refused": [{**group, "refused": [{"code": "keep_choice_whole_album"}]}],
            }
        return {
            "confirmation_id": "c" * 64,
            "groups": [group],
            "files_removed": len(group["remove_paths"]),
            "bytes_freed": group["bytes_freed"],
            "user_data": {"status": "planned", "plex": {"status": "read"}},
            "user_data_carries": group["user_data"],
            "carries": [],
            "refused": [],
            "removal_destinations": {
                path: "managed_recovery" if path == DOWNLOAD else "windows_recycle_bin"
                for path in group["remove_paths"]
            },
            "recovery_need": {"files": 1, "bytes": 4_700_000}
            if DOWNLOAD in group["remove_paths"]
            else None,
            "recovery_capacity": self.capacity
            if options.get("recovery_capacity", True) and DOWNLOAD in group["remove_paths"]
            else None,
        }

    def execute_duplicate_copies_removal(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("execute", options))
        requested = [path for path in options["paths"] if path not in options.get("kept_paths", ())]
        group = self._preview(requested, options.get("keep"))
        return {
            "status": "completed",
            "run_id": RUN_ID,
            "files_removed": len(group["remove_paths"]),
            "files_failed": 0,
            "bytes_freed": group["bytes_freed"],
            "groups": [
                {
                    "group_id": group["group_id"],
                    "status": "removed",
                    "kept_by": group["kept_by"],
                    "removed": [{"path": path} for path in group["remove_paths"]],
                }
            ],
            "undo": {"available": True, "run_id": RUN_ID},
        }

    def restore_duplicate_copies(self, run_id: str, **_options: Any) -> dict[str, Any]:
        self.calls.append(("restore", {"run_id": run_id}))
        return {"restored_count": 2, "recycle_bin": []}

    def verify_duplicates(self, fingerprint_digest: str | None = None, **options: Any) -> dict:
        self.calls.append(("verify", options))
        paths = [Path(path) for path in options["paths"]]
        return {
            "cancelled": False,
            "exact_groups": [{"members": [str(path) for path in paths[:2]]}],
            "stale_paths": [],
            "unavailable_paths": [],
        }


def _settle(qtbot: Any, until: Any, timeout: int = 5_000) -> None:
    qtbot.waitUntil(until, timeout=timeout)


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    window.resize(1440, 900)
    # 0.8.x: Duplicates is built when it is first opened; these tests drive its controller.
    build_page(window, Workspace.DUPLICATES)
    yield window
    window.close()


def _drive(window: MainWindow, qtbot: Any, groups: list[dict[str, Any]]) -> FakeService:
    service = FakeService(groups)
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(controller._hooks, service_factory=lambda: service)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    workspace = window.duplicates_workspace
    # Opening Duplicates compares nothing; Compare copies does.
    assert not any(call[0] == "audit" for call in service.calls)
    workspace.compare_button.click()
    _settle(qtbot, lambda: workspace.group_model.rowCount() == len(groups))
    _settle(qtbot, lambda: any(call[0] == "preview" for call in service.calls))
    _settle(qtbot, lambda: not controller.busy())
    return service


# -- the presentation --------------------------------------------------------------------------


def test_the_comparison_names_each_copy_in_plain_words() -> None:
    view = group_view(
        _group(), format_duration=lambda seconds: f"{int(seconds) // 60}:{int(seconds) % 60:02d}"
    )

    assert [copy.tag for copy in view.copies] == [KEEP_RANKED, REMOVE, REMOVE]
    kept, compilation, download = view.copies
    assert kept.heading == "Neon Atlas / Afterglow" and kept.file == "01 - Afterglow.mp3"
    assert kept.quality == "MP3 · 192 kbps · 44.1 kHz" and kept.length == "4:31"
    assert kept.tags == "complete · on its album"
    assert compilation.tags == "complete · compilation album"
    assert download.tags == "complete" or download.tags == "title and artist only"
    assert compilation.removable and not kept.removable
    assert view.why.title == "Why this copy is kept"
    assert view.why.reason(KEPT) == "It's in the folder of its own album."
    assert kept.reason == view.why.reason(KEPT)
    assert summary_text([_group()]) == ("1 group · 9.40 MB could be freed")
    assert tags_text({"title": "x", "artist": "y", "tag_status": "written"}) == (
        "title and artist only · reviewed"
    )


def test_plex_words_show_the_copy_data_separately_from_the_carry_plan() -> None:
    user_data = [
        {
            "target_path": KEPT,
            "carries": True,
            "plex_target": {"user_rating": 8.0, "view_count": 18},
            "plex": {
                "sources": [
                    {"path": COMPILATION, "rating_key": "7", "user_rating": None, "view_count": 3},
                    {"path": DOWNLOAD, "rating_key": None},
                ]
            },
        }
    ]
    assert plex_words(KEPT, kept=True, user_data=user_data, plex_status="read") == (
        "4 stars · 18 plays"
    )
    assert plex_words(COMPILATION, kept=False, user_data=user_data, plex_status="read") == (
        "no rating · 3 plays"
    )
    assert plex_words(DOWNLOAD, kept=False, user_data=user_data, plex_status="read") == (
        "not in Plex"
    )
    assert plex_words(KEPT, kept=True, user_data=[], plex_status="plex_off") == "Plex not set up"
    assert byte_check_text({"exact_groups": [{"members": [1, 2, 3]}]}, 3) == (
        "All 3 copies are byte-identical."
    )


def test_the_confirmation_lists_every_copy_and_carry_and_is_a_removal() -> None:
    service = FakeService([_group()])
    preview = service.preview_duplicate_copies_removal(
        paths=[Path(KEPT), Path(COMPILATION), Path(DOWNLOAD)]
    )

    spec = removal_confirmation(preview)

    assert spec.kind == "remove" and spec.title == "Remove 2 copies"
    assert spec.button_label == "Remove 2 copies"
    text = spec.plain_text()
    assert f"1 copy to the {TRASH}" in text and "1 copy to the recovery folder" in text
    assert "Nothing is deleted permanently" in text
    assert "Recovery space checked" in text and "Recovery usage after this action" in text
    assert "Plex plays 18 → 21" in text
    assert "Road Trip" in text
    assert [row.after for row in spec.rows if row.field == "Location"] == [
        TRASH,
        "Recovery folder",
    ]


def test_the_recovery_only_confirmation_does_not_mention_the_recycle_bin() -> None:
    preview = FakeService([_group()]).preview_duplicate_copies_removal(
        paths=[Path(KEPT), Path(DOWNLOAD)]
    )
    spec = removal_confirmation(preview)

    assert "recovery folder" in spec.eyebrow
    assert TRASH not in spec.eyebrow + spec.plain_text()
    assert "Undo restores" in spec.reversibility


# -- the workspace ------------------------------------------------------------------------------


def test_duplicates_lists_groups_and_compares_the_selected_copies(
    window: MainWindow, qtbot: Any
) -> None:
    service = _drive(window, qtbot, [_group()])
    workspace = window.duplicates_workspace
    comparison = workspace.comparison

    assert workspace.summary_label.text().startswith("1 group · 9.40 MB could be freed")
    assert (
        f"1 copy to the {TRASH} · 1 copy to the recovery folder" in workspace.summary_label.text()
    )
    assert workspace.group_list.currentIndex().row() == 0
    cards = comparison.cards
    assert [card.copy.tag for card in cards] == [KEEP_RANKED, REMOVE, REMOVE]
    _settle(qtbot, lambda: comparison.cards[0].copy.plex == "4 stars · 18 plays")
    assert comparison.cards[1].copy.plex == "no rating · 3 plays"
    assert comparison.cards[1].copy.plex_difference == "3 plays carry to the kept copy"
    assert comparison.remove_button.text() == "Remove 2 copies…"
    assert comparison.remove_button.property("kind") == "remove"
    assert comparison.why.kept_rows[0].reason.words() == "It's in the folder of its own album."
    audit = next(options for name, options in service.calls if name == "audit")
    assert audit["statuses"] == ["copies"]


def test_sorting_a_duplicate_page_preserves_the_current_group(window: MainWindow) -> None:
    build_page(window, Workspace.DUPLICATES)
    workspace = window.duplicates_workspace
    large = {**_group(), "bytes_freed": 12_400_000}
    small = {**large, "group_id": "dup-small", "bytes_freed": 9_400_000}
    workspace.set_groups([large, small], more=True, keep_selection=large["group_id"])

    assert workspace.group_list.model().index(0, 6).data() == "12.4 MB"
    workspace.group_list.sortByColumn(6, Qt.SortOrder.AscendingOrder)
    assert workspace.group_list.model().index(0, 6).data() == "9.40 MB"
    assert workspace.selected_group_id() == large["group_id"]

    workspace.set_groups([large, small], more=True, keep_selection=large["group_id"])
    assert workspace.group_list.model().index(0, 6).data() == "9.40 MB"
    assert workspace.selected_group_id() == large["group_id"]

    workspace.group_list.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
    assert workspace.group_list.model().index(0, 6).data() == "12.4 MB"
    assert workspace.selected_group_id() == large["group_id"]


def test_toast_uses_same_checked_recovery_preview_as_activity(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _drive(window, qtbot, [_group()])
    started = []
    monkeypatch.setattr(
        window.library_delete_controller,
        "undo_library_removal",
        lambda ids, *, duplicate_copies: started.append((ids, duplicate_copies)),
    )
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    operation = "b" * 32
    window.duplicates_controller._removed(
        "one",
        {
            "run_id": RUN_ID,
            "files_removed": 1,
            "groups": [
                {
                    "removed": [
                        {
                            "path": DOWNLOAD,
                            "operation_id": operation,
                            "destination": "managed_recovery",
                        }
                    ]
                }
            ],
        },
    )
    toast = window.shell.toast_host.toasts[-1]
    assert toast.message.undo
    toast.message.undo()
    assert started == [((operation,), True)]
    assert not any(call[0] == "restore" for call in service.calls)


def test_remove_asks_once_then_removes_and_undo_restores(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _drive(window, qtbot, [_group()])
    asked: list[tuple[str, str]] = []

    def question(_parent: object, title: str, text: str, *_args: object) -> object:
        asked.append((title, text))
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    window.duplicates_workspace.comparison.remove_button.click()
    _settle(qtbot, lambda: any(call[0] == "execute" for call in service.calls))
    _settle(qtbot, lambda: not window.duplicates_controller.busy())

    assert [title for title, _text in asked] == ["Remove 2 copies"]
    execute = next(options for name, options in service.calls if name == "execute")
    assert execute["confirmation_id"] == "c" * 64 and execute["keep"] is None
    assert window.duplicates_workspace.group_model.rowCount() == 0
    toast = window.shell.toast_host.toasts[-1]
    assert "Removed 2 duplicate copies" in toast.message.title
    assert Path(DOWNLOAD).name in toast.message.detail
    assert toast.message.undo is not None

    toast.message.undo()
    _settle(qtbot, lambda: any(call[0] == "restore" for call in service.calls))
    assert [title for title, _text in asked] == ["Remove 2 copies", "Restore 2 copies"]


@pytest.mark.parametrize(
    ("capacity", "reason"),
    [
        ({"allowed": False, "message": "The recovery folder limit is 1 file."}, "limit is 1 file"),
        (None, "could not check space in the recovery folder"),
    ],
)
def test_remove_checks_recovery_space_again_before_asking(
    window: MainWindow, qtbot: Any, capacity: dict[str, Any] | None, reason: str
) -> None:
    service = _drive(window, qtbot, [_group()])
    asked: list[object] = []
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(
        controller._hooks, confirm=lambda spec: asked.append(spec) or False
    )
    service.capacity = capacity

    window.duplicates_workspace.comparison.remove_button.click()
    _settle(qtbot, lambda: not controller.busy())

    assert not asked
    assert [name for name, _options in service.calls].count("preview") == 2
    assert not any(name == "execute" for name, _options in service.calls)
    assert reason in window.duplicates_workspace.error_banner.text()


def test_keep_this_copy_uses_the_card_path_despite_misleading_tooltips(
    window: MainWindow, qtbot: Any
) -> None:
    _drive(window, qtbot, [_group()])
    comparison = window.duplicates_workspace.comparison
    card = next(card for card in comparison.cards if card.copy.path == COMPILATION)
    for action in comparison.keep_menu.actions():
        action.setText("Glimble")
        action.setToolTip(COMPILATION if action.toolTip() == DOWNLOAD else "Glimble")
    installer = card.findChild(TrackMenuInstaller)
    assert installer is not None
    menu = installer.build()
    assert menu is not None
    keep = menu_action(menu, "keep_this")
    assert keep is not None and keep.isEnabled()
    keep.trigger()
    assert comparison.cards[0].copy.path == COMPILATION
    assert comparison.cards[0].copy.tag == KEEP_CHOSEN


def test_keep_a_different_copy_previews_and_removes_with_the_choice(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _drive(window, qtbot, [_group()])
    comparison = window.duplicates_workspace.comparison
    actions = [
        a for a in comparison.keep_menu.actions() if a.objectName() == "duplicatesKeepCopyAction"
    ]
    assert len(actions) == 2
    next(action for action in actions if action.toolTip() == COMPILATION).trigger()

    assert comparison.cards[0].copy.path == COMPILATION
    assert comparison.cards[0].copy.tag == KEEP_CHOSEN
    _settle(
        qtbot, lambda: any(call[0] == "preview" and call[1].get("keep") for call in service.calls)
    )
    _settle(qtbot, lambda: not window.duplicates_controller.busy())
    chosen = comparison.why.kept_rows[0]
    assert (chosen.badge.words(), chosen.reason.words()) == ("Your choice", "You chose this copy.")
    preview = [
        options for name, options in service.calls if name == "preview" and options.get("keep")
    ][-1]
    expected = plan_group_id(normalize_path(Path(path)) for path in (KEPT, COMPILATION, DOWNLOAD))
    assert {key: str(value).replace("\\", "/") for key, value in preview["keep"].items()} == {
        expected: COMPILATION
    }
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)

    comparison.remove_button.click()
    _settle(qtbot, lambda: any(call[0] == "execute" for call in service.calls))

    execute = next(options for name, options in service.calls if name == "execute")
    assert execute["keep"] == preview["keep"]


def test_clearing_remove_this_copy_keeps_it_out_of_the_removal(
    window: MainWindow, qtbot: Any
) -> None:
    service = _drive(window, qtbot, [_group()])
    comparison = window.duplicates_workspace.comparison
    card = next(card for card in comparison.cards if card.copy.path == DOWNLOAD)
    assert card.remove_check is not None
    card.remove_check.setChecked(False)

    def previewed_two() -> bool:
        previews = [options for name, options in service.calls if name == "preview"]
        return previews[-1].get("kept_paths") == [Path(DOWNLOAD)]

    _settle(qtbot, previewed_two)
    _settle(qtbot, lambda: not window.duplicates_controller.busy())

    paths = [options for name, options in service.calls if name == "preview"][-1]["paths"]
    assert set(paths) - {Path(DOWNLOAD)} == {Path(KEPT), Path(COMPILATION)}
    assert comparison.remove_button.text() == "Remove 1 copy…"


def test_a_whole_album_group_cannot_keep_another_copy(window: MainWindow, qtbot: Any) -> None:
    _drive(window, qtbot, [_whole_album_group()])
    comparison = window.duplicates_workspace.comparison

    assert not comparison.keep_other_button.isEnabled()
    assert "whole albums" in comparison.keep_other_button.toolTip()


def test_a_whole_album_removal_names_every_file_on_the_button_and_in_the_question(
    window: MainWindow, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    groups = []
    for track in range(1, 5):
        kept = (tmp_path / "Original" / f"{track}.mp3").as_posix()
        other = (tmp_path / "Copy" / f"{track}.mp3").as_posix()
        groups.append(
            {
                **_group(),
                "group_id": plan_group_id(normalize_path(Path(p)) for p in (kept, other)),
                "kept_path": kept,
                "members": [_member(kept, kept=True), _member(other, kept=False)],
                "remove_paths": [other],
                "album_rule": "album_vs_album",
                "album_cluster_id": "two-albums",
            }
        )

    def preview(service: FakeService, **options: Any) -> dict[str, Any]:
        service.calls.append(("preview", options))
        return {
            "confirmation_id": "c" * 64,
            "files_removed": 4,
            "groups": [
                {**group, "album_extended": group["group_id"] not in options["group_ids"]}
                for group in groups
            ],
            "removal_destinations": {
                group["remove_paths"][0]: "windows_recycle_bin" for group in groups
            },
        }

    comparison = window.duplicates_workspace.comparison
    comparison.show_group(group_view(groups[0], format_duration=str))
    assert comparison.remove_button.text() == "Remove copies…"
    monkeypatch.setattr(FakeService, "preview_duplicate_copies_removal", preview)
    service = _drive(window, qtbot, groups)
    first = next(options for name, options in service.calls if name == "preview")
    assert len(first["paths"]) == 8 and len(first["group_ids"]) == 1
    assert sum(not card.copy.keep for card in comparison.cards) == 1
    assert comparison.remove_button.text() == "Remove 4 copies…"
    asked = []

    def question(_parent: object, title: str, *_args: object) -> object:
        asked.append((title, comparison.remove_button.text()))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", question)
    comparison.remove_button.click()
    _settle(qtbot, lambda: bool(asked))
    assert asked == [("Remove 4 copies", "Remove 4 copies…")]
    assert not any(name == "execute" for name, _ in service.calls)


def _groups_with_local_files(tmp_path: Path, groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give byte-check fakes real file identities inside the test directory."""
    for group_index, group in enumerate(groups):
        local_paths: dict[str, str] = {}
        for copy_index, member in enumerate(group["members"]):
            path = tmp_path / f"byte-test-{group_index}-{copy_index}.mp3"
            path.write_bytes(b"synthetic duplicate bytes")
            local_paths[member["path"]] = path.as_posix()
            member["path"] = path.as_posix()
            member["size_bytes"] = path.stat().st_size
            member["modified_time_ns"] = path.stat().st_mtime_ns
        group["kept_path"] = local_paths[group["kept_path"]]
        group["remove_paths"] = [local_paths[path] for path in group["remove_paths"]]
        for member in group["members"]:
            if member.get("successor_path") in local_paths:
                member["successor_path"] = local_paths[member["successor_path"]]
    return groups


def test_check_the_bytes_match_reads_the_group_copies(
    window: MainWindow, qtbot: Any, tmp_path: Path
) -> None:
    service = _drive(window, qtbot, _groups_with_local_files(tmp_path, [_group()]))
    comparison = window.duplicates_workspace.comparison

    comparison.byte_check_button.click()
    _settle(qtbot, lambda: "byte-identical" in comparison.byte_result_label.text())

    verify = next(options for name, options in service.calls if name == "verify")
    assert len(verify["paths"]) == 3
    assert comparison.byte_result_label.text().startswith("2 of 3 copies are byte-identical")


def test_the_page_pins_a_keeper_when_there_is_room(window: MainWindow, qtbot: Any) -> None:
    window.show()
    qtbot.waitExposed(window)
    _drive(window, qtbot, [_group()])
    comparison = window.duplicates_workspace.comparison
    for width in (1366, 1920):
        window.resize(width, 900)
        QApplication.processEvents()
        assert comparison.copy_table.isVisible()
        assert comparison.cards_layout.direction() == QBoxLayout.Direction.TopToBottom
        _settle(qtbot, lambda: comparison._wide_pair == (comparison.width() >= 398))
        assert all(isinstance(card, CopyCard) for card in comparison.cards)
        assert comparison.grid.right.path == COMPILATION
        assert comparison.cards[1].isVisible()
        assert comparison.cards[0].isVisible() == (comparison.width() >= 398)
        assert not comparison.cards[2].isVisible()


def test_replacing_a_page_selects_and_renders_its_choice_once(window: MainWindow) -> None:
    workspace = window.duplicates_workspace
    first, second = _group(), _whole_album_group()
    selected: list[str] = []
    workspace.group_selected.connect(selected.append)

    workspace.set_groups([first, second], more=True, keep_selection=second["group_id"])
    assert workspace.selected_group_id() == second["group_id"]
    assert selected == [second["group_id"]]

    selected.clear()
    workspace.set_groups([first], more=False, keep_selection=second["group_id"])
    assert workspace.selected_group_id() == first["group_id"]
    assert selected == [first["group_id"]]


def test_saved_copies_open_without_sorting_hidden_fingerprint_results(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.duplicate_service import DuplicateAnalysisService

    def read(*_args: Any, **_kwargs: Any) -> tuple[Any, ...]:
        pytest.fail("The hidden fingerprint tool must not read its results.")

    monkeypatch.setattr(DuplicateAnalysisService, "list_look_alikes", read)
    monkeypatch.setattr(DuplicateAnalysisService, "read_look_alikes", read)
    window.look_alikes_controller.library_changed()
    window.look_alikes_controller.refresh_page()
    assert window.look_alikes_controller.page is None


def test_the_look_alikes_view_and_its_tools_stay_reachable(window: MainWindow, qtbot: Any) -> None:
    workspace = window.duplicates_workspace
    action = workspace.more_menu.findChild(QAction, "duplicatesLookAlikesAction")
    assert action is not None
    # Back returns to the page the tool was opened from.
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    action.trigger()
    assert window.workspace_stack.currentIndex() == Workspace.TOOLS
    page = window.look_alikes_controller.page
    assert page is not None and window.tools_workspace.pages.currentWidget() is page
    for button in (
        page.summary.check_button,
        page.bar.all_button,
        page.bar.apply_button,
        page.bar.undo_button,
        page.group.bytes_button,
    ):
        assert button.window() is window
    page.header.back_button.click()
    assert window.workspace_stack.currentWidget() is workspace
    tool = next(
        a for a in workspace.more_menu.actions() if a.objectName() == "duplicatesBrokenAlbumsAction"
    )
    opened: list[str] = []
    window.duplicates_controller._hooks = dataclasses.replace(
        window.duplicates_controller._hooks, open_tool=opened.append
    )
    workspace.tool_requested.disconnect()
    workspace.tool_requested.connect(window.duplicates_controller._hooks.open_tool)
    tool.trigger()
    assert opened == ["broken_albums"]


def test_closing_the_window_stops_the_controller(window: MainWindow, qtbot: Any) -> None:
    _drive(window, qtbot, [_group()])
    controller = window.duplicates_controller
    window.close()

    assert controller._closed
    assert not controller._detail_timer.isActive()


def test_remove_plans_first_when_the_plan_is_stale(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _drive(window, qtbot, [_group()])
    comparison = window.duplicates_workspace.comparison
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    card = next(card for card in comparison.cards if card.copy.path == DOWNLOAD)
    assert card.remove_check is not None
    card.remove_check.setChecked(False)

    comparison.remove_button.click()
    _settle(qtbot, lambda: any(call[0] == "execute" for call in service.calls))

    execute = next(options for name, options in service.calls if name == "execute")
    assert execute["kept_paths"] == [Path(DOWNLOAD)]
    assert set(execute["paths"]) - set(execute["kept_paths"]) == {Path(KEPT), Path(COMPILATION)}


# -- one copy per format class; the rail's count -----------------------------------------------

FLAC_KEPT = "C:/Music/Neon Atlas/Afterglow/01 - Afterglow.flac"
FLAC_OTHER = "C:/Music/Device Copies/Neon Atlas/01 - Afterglow.flac"
MP3_KEPT = "C:/Music/Neon Atlas/Afterglow/01 - Afterglow.mp3"
MP3_OTHER = "C:/Music/Downloads/neon atlas - afterglow (128k).mp3"


def _two_class_group() -> dict[str, Any]:
    """The ranking keeps the best FLAC and the best MP3 copy (one per format class)."""

    flac = {"format": "flac", "lossless": True, "bitrate_kbps": 900}
    return {
        **_group(),
        "group_id": "dup-cccccccccccccccccccc",
        "members": [
            _member(FLAC_KEPT, kept=True, **flac),
            _member(MP3_KEPT, kept=True, bitrate_kbps=320),
            _member(FLAC_OTHER, kept=False, **flac),
            _member(MP3_OTHER, kept=False, bitrate_kbps=128),
        ],
        "kept_path": FLAC_KEPT,
        "kept_because": "The best copy of each format class is kept.",
        "remove_paths": [FLAC_OTHER, MP3_OTHER],
    }


def test_a_chosen_copy_keeps_the_other_format_classs_kept_copy(
    window: MainWindow, qtbot: Any
) -> None:
    service = _drive(window, qtbot, [_two_class_group()])
    comparison = window.duplicates_workspace.comparison
    assert [card.copy.tag for card in comparison.cards] == [
        "Check by ear",
        "Check by ear",
        REMOVE,
        REMOVE,
    ]
    actions = [
        a for a in comparison.keep_menu.actions() if a.objectName() == "duplicatesKeepCopyAction"
    ]
    # The kept MP3 copy is already kept, so it is not offered.
    assert sorted(action.toolTip() for action in actions) == sorted([FLAC_OTHER, MP3_OTHER])

    next(action for action in actions if action.toolTip() == FLAC_OTHER).trigger()

    # At once (before the preview): the other FLAC replaces the kept FLAC; the MP3 stays kept.
    tags = {card.copy.path: card.copy.tag for card in comparison.cards}
    assert tags == {
        FLAC_OTHER: KEEP_CHOSEN,
        MP3_KEPT: KEEP_ALSO,
        FLAC_KEPT: REMOVE,
        MP3_OTHER: REMOVE,
    }
    mp3_card = next(card for card in comparison.cards if card.copy.path == MP3_KEPT)
    assert mp3_card.remove_check is None or not mp3_card.remove_check.isVisible()
    _settle(
        qtbot, lambda: any(call[0] == "preview" and call[1].get("keep") for call in service.calls)
    )
    _settle(qtbot, lambda: not window.duplicates_controller.busy())
    tags = {card.copy.path: card.copy.tag for card in comparison.cards}
    assert tags[MP3_KEPT] == KEEP_ALSO and tags[FLAC_KEPT] == REMOVE
    shown = {row.copy.path: row.badge.words() for row in comparison.why.kept_rows}
    assert shown == {FLAC_OTHER: "Your choice", MP3_KEPT: "Check by ear"}
    assert comparison.remove_button.text() == "Remove 2 copies…"


def test_the_rail_counts_the_groups_duplicates_lists(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    overlay = window.navigation_rail.overlays[Workspace.DUPLICATES]
    # No number before Duplicates has compared the copies once.
    assert overlay.count == 0
    second = {**_two_class_group()}
    service = _drive(window, qtbot, [_group(), second])
    workspace = window.duplicates_workspace

    assert overlay.count == 2
    assert workspace.summary_label.text().startswith("2 groups")
    # The fingerprint look-alikes no longer set the rail's number.
    check_look_alikes(window)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    assert overlay.count == 2

    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    workspace.comparison.remove_button.click()
    _settle(qtbot, lambda: any(call[0] == "execute" for call in service.calls))
    _settle(qtbot, lambda: workspace.group_model.rowCount() == 1)

    assert overlay.count == 1
    assert workspace.summary_label.text().startswith("1 group")


@pytest.mark.parametrize("size", ["small", "large"])
def test_every_rail_label_and_its_count_show_whole(qtbot: Any, tmp_path: Path, size: str) -> None:
    from PySide6.QtCore import QPoint

    from beatneat.ui.appearance import appearance_stylesheet
    from beatneat.ui.navigation_map import CHIP_GAP, NAV_ENTRIES, RAIL_MIN_WIDTH

    application = QApplication.instance()
    assert isinstance(application, QApplication)
    previous = application.styleSheet()
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    try:
        window.resize(1440, 900)
        window.show()
        application.setStyleSheet(appearance_stylesheet("light", size))
        rail = window.navigation_rail
        rail.set_count(Workspace.DUPLICATES, 4)
        rail.set_count(Workspace.REVIEW, 1_234)
        navigation = window.navigation
        viewport = navigation.viewport()

        def problems() -> list[str]:
            found = []
            metrics = navigation.fontMetrics()
            for entry in NAV_ENTRIES:
                if entry.hidden:
                    continue
                overlay = rail.overlays[entry.workspace]
                # The overlay covers the row's text rectangle: the label starts at its left.
                label_end = overlay.mapTo(viewport, QPoint(0, 0)).x() + metrics.horizontalAdvance(
                    entry.label
                )
                if overlay.chip.isVisible():
                    chip_left = overlay.chip.mapTo(viewport, QPoint(0, 0)).x()
                    if label_end + CHIP_GAP > chip_left:
                        found.append(f"{entry.label}: the count covers the label")
                    if chip_left + overlay.chip.width() > viewport.width():
                        found.append(f"{entry.label}: the count is cut off")
                elif label_end > viewport.width():
                    found.append(f"{entry.label}: the label is cut off")
            return found

        # The width follows the Text size once the deferred measurement has run.
        qtbot.waitUntil(
            lambda: not problems() and window.navigation_panel.width() == rail.needed_width(),
            timeout=5_000,
        )
        assert problems() == []
        assert window.navigation_panel.width() >= RAIL_MIN_WIDTH
        assert rail.overlays[Workspace.DUPLICATES].chip.text() == "4"
        assert rail.overlays[Workspace.REVIEW].chip.text() == "1,234"
    finally:
        application.setStyleSheet(previous)
        window.close()


def test_the_comparison_shows_its_progress_while_it_reads(window: MainWindow, qtbot: Any) -> None:
    service = _drive(window, qtbot, [_group()])
    workspace = window.duplicates_workspace
    bar = workspace.progress_bar
    audit = next(options for name, options in service.calls if name == "audit")

    # The audit reports its progress; the bar is gone once the groups are shown.
    assert callable(audit["progress"])
    assert not bar.isVisibleTo(workspace)
    workspace.set_progress(0)
    assert bar.isVisibleTo(workspace) and bar.maximum() == 0  # busy while the library is read
    workspace.set_progress(25, 200)
    assert (bar.value(), bar.maximum()) == (25, 200)
    workspace.set_progress(None)
    assert not bar.isVisibleTo(workspace)
    # A late report after the audit finished changes nothing.
    window.duplicates_controller._show_audit_progress(50, 200)
    assert not bar.isVisibleTo(workspace)
    # While the selected group's removal is planned, the comparison says so.
    from beatneat.ui.duplicates_controller import PLANNING_NOTE

    controller = window.duplicates_controller
    controller._plans.clear()
    controller._show(str(_group()["group_id"]))
    assert workspace.comparison.note_label.text() == PLANNING_NOTE


# -- compare only when asked ---------------------------------------------------------------------


class _SlowAudit(FakeService):
    """An audit that reports progress until the comparison is cancelled."""

    def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
        import time

        self.calls.append(("audit", options))
        progress = options["progress"]
        for done in range(0, 10_000, 25):
            progress(done, 10_000, "Look-alike groups compared.")
            time.sleep(0.01)
        return super().audit_duplicate_copies(**options)


def test_opening_duplicates_compares_nothing_until_asked(window: MainWindow, qtbot: Any) -> None:
    service = FakeService([_group()])
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(controller._hooks, service_factory=lambda: service)
    workspace = window.duplicates_workspace
    rail = window.navigation_rail.overlays[Workspace.DUPLICATES]

    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    window.shell.open_workspace(Workspace.HOME)
    window.shell.open_workspace(Workspace.DUPLICATES)  # as Home's links open it
    qtbot.wait(50)

    assert service.calls == []
    assert workspace.copies_pages.currentWidget() is workspace.empty_state
    # 0.8.12: true for the first comparison (it checks the files) and for the next ones.
    assert "first comparison can take several minutes" in workspace.empty_text.text()
    assert "comparing again is faster" in workspace.empty_text.text().lower()
    assert workspace.compare_button.text() == "Compare copies"
    assert workspace.compare_again_button.text() == "Compare copies"
    assert "this session" not in workspace.status_label.text()
    assert rail.count == 0
    assert controller.compared_at is None

    workspace.compare_again_button.click()
    _settle(qtbot, lambda: workspace.group_model.rowCount() == 1)
    _settle(qtbot, lambda: not controller.busy())

    assert [name for name, _options in service.calls].count("audit") == 1
    assert workspace.copies_pages.currentWidget() is workspace.compared_view
    at = controller.compared_at
    assert at is not None
    assert workspace.status_label.text().startswith(f"Compared at {at:%H:%M} · 1 group · ")
    assert workspace.compare_again_button.text() == "Compare again"
    assert rail.count == 1

    # Opening Duplicates again shows the same comparison; nothing is read again.
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    qtbot.wait(50)
    assert [name for name, _options in service.calls].count("audit") == 1
    assert workspace.group_model.rowCount() == 1


def test_cancel_stops_the_comparison_and_keeps_nothing_of_it(
    window: MainWindow, qtbot: Any
) -> None:
    service = _SlowAudit([_group()])
    controller = window.duplicates_controller
    # 0.8.61: Cancel asks first (it discards the comparison's progress).
    asked: list[object] = []
    controller._hooks = dataclasses.replace(
        controller._hooks,
        service_factory=lambda: service,
        confirm_cancel=lambda status: asked.append(status) or True,
    )
    workspace = window.duplicates_workspace
    window.navigation.setCurrentRow(Workspace.DUPLICATES)

    workspace.compare_button.click()
    _settle(qtbot, lambda: workspace.progress_bar.maximum() == 10_000)
    assert not workspace.compare_again_button.isEnabled()
    # 0.8.61 (job controls): the shared bar's Cancel asks first (job_choices), then cancels.
    bar = controller.compare_job.bar
    bar.refresh()
    assert bar.cancel_button.isEnabled()
    with answer_with(cancel=True) as questions:
        bar.cancel_button.click()
    assert len(questions) == 1 and asked == []
    assert controller.compare_job.state == "cancelling"
    _settle(qtbot, lambda: not controller.busy())

    assert workspace.status_label.text() == (
        "The comparison was cancelled and its progress discarded; nothing was changed."
    )
    assert not workspace.error_banner.isVisibleTo(workspace)
    assert workspace.group_model.rowCount() == 0
    assert workspace.copies_pages.currentWidget() is workspace.empty_state
    assert not workspace.progress_bar.isVisibleTo(workspace)
    assert not controller.compare_job.can_cancel()
    assert controller.compared_at is None
    assert window.navigation_rail.overlays[Workspace.DUPLICATES].count == 0


def test_a_removal_drops_its_groups_without_comparing_again(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _drive(window, qtbot, [_group(), _two_class_group()])
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)

    window.duplicates_workspace.comparison.remove_button.click()
    _settle(qtbot, lambda: any(call[0] == "execute" for call in service.calls))
    _settle(qtbot, lambda: window.duplicates_workspace.group_model.rowCount() == 1)
    _settle(qtbot, lambda: not window.duplicates_controller.busy())

    assert [name for name, _options in service.calls].count("audit") == 1


def test_comparing_also_reads_what_the_first_plan_needs(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import duplicates_controller

    warmed: list[object] = []
    monkeypatch.setattr(duplicates_controller, "warm_plan_reads", warmed.append)
    service = FakeService([_group()])
    service.session_factory = "factory"  # type: ignore[attr-defined]
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(controller._hooks, service_factory=lambda: service)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    assert warmed == []  # opening reads nothing

    window.duplicates_workspace.compare_button.click()
    _settle(qtbot, lambda: warmed == ["factory"])
    _settle(qtbot, lambda: not controller.busy())


def test_pattern_rail_filters_a_saved_comparison(window: MainWindow, qtbot: Any) -> None:
    group = {**_group(), "pattern": "folder_fit"}

    class PatternService(FakeService):
        def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
            page = super().audit_duplicate_copies(**options)
            pattern = options.get("pattern")
            items = page["items"] if pattern in {None, "folder_fit"} else []
            if options.get("search") == "Missing song":
                items = []
            if "skipped" in options.get("subsets", ()):
                items = [item for item in items if item["group_id"] in options["skipped_groups"]]
            return {
                **page,
                "compared": True,
                "compared_at": "2026-11-25T10:00:00+00:00",
                "comparison_id": "synthetic-comparison",
                "matching": len(items),
                "summary": {
                    "patterns": [
                        {
                            "id": "folder_fit",
                            "label": "Folder fits its album",
                            "rule": "The kept copy's folder fits its tags better.",
                            "groups": 1,
                            "removable_groups": 1,
                            "bytes_freed": 9_400_000,
                        }
                    ]
                },
                "items": items,
            }

    service = PatternService([group])
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(
        controller._hooks, service_factory=lambda: service, persistent_compare=True
    )
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    workspace = window.duplicates_workspace
    _settle(qtbot, lambda: workspace.group_model.rowCount() == 1)

    assert workspace.group_model.columnCount() == 7
    assert workspace.group_model.horizontalHeaderItem(2).text() == "Keeps"
    rail = workspace.patterns.rail
    assert rail.item(0).text() == "All waiting   1"
    assert rail.item(1).text() == "Folder fits its album   1"
    rail.setCurrentRow(1)
    _settle(
        qtbot,
        lambda: any(
            options.get("patterns") == "saved" and options.get("pattern") == "folder_fit"
            for call, options in service.calls
            if call == "audit"
        ),
    )
    assert workspace.patterns.rule.text() == "The kept copy's folder fits its tags better."

    filters = workspace.patterns
    _settle(qtbot, lambda: not controller.busy())
    filters.search.setText("Missing song")
    assert not filters.remove.isEnabled()
    _settle(qtbot, lambda: filters.result_count.text() == "0 groups")
    assert workspace.group_model.rowCount() == 0
    assert service.calls[-1][1]["search"] == "Missing song"
    filters.clear_all.click()
    _settle(qtbot, lambda: filters.result_count.text() == "1 group" and not controller.busy())
    assert filters.remove.isEnabled()

    controller.start_step()
    workspace.step_skip.click()
    workspace.step_back.click()
    filters.subset_buttons["skipped"].click()
    _settle(
        qtbot,
        lambda: any(
            call == "audit"
            and options.get("subsets") == ("skipped", "removable")
            and options.get("skipped_groups") == (group["group_id"],)
            for call, options in service.calls
        ),
    )
    assert not filters.remove.isEnabled()


def test_step_through_collects_a_choice_until_exact_preview(window: MainWindow, qtbot: Any) -> None:
    service = _drive(window, qtbot, [_group()])
    controller = window.duplicates_controller
    confirmations = []
    controller._hooks = dataclasses.replace(
        controller._hooks, confirm=lambda spec: confirmations.append(spec) or False
    )
    workspace = window.duplicates_workspace
    controller.start_step()
    assert workspace.step_status.text().startswith("1 of 1")
    bar = workspace.step_bar
    layout = bar.layout()
    width = layout.sizeHint().width() - 1
    assert layout.hasHeightForWidth()
    bar.resize(width, layout.heightForWidth(width))
    layout.setGeometry(bar.rect())
    assert workspace.step_back.geometry().bottom() < workspace.step_keep.y()
    assert workspace.step_status.geometry().bottom() < workspace.step_apply.y()
    controller.step_action("1")
    assert "1 decision" in workspace.step_apply.text()
    assert not confirmations
    assert not any(action == "execute" for action, _ in service.calls)

    workspace.step_apply.click()
    _settle(qtbot, lambda: bool(confirmations))
    assert confirmations[0].scope == (
        f"1 decision · 2 files · {Path(COMPILATION).name}, {Path(DOWNLOAD).name}"
    )
    assert not any(action == "execute" for action, _ in service.calls)

    controller.step_action("undo")
    assert "0 decisions" in workspace.step_apply.text()


def test_step_through_uses_the_height_available_for_evidence(
    window: MainWindow, qtbot: Any
) -> None:
    window.resize(1366, 768)
    window.show()
    qtbot.waitExposed(window)
    _drive(window, qtbot, [_group()])
    window.duplicates_controller.start_step()
    workspace = window.duplicates_workspace
    comparison = workspace.comparison
    qtbot.waitUntil(comparison.cards_scroll.isVisible)
    QApplication.processEvents()
    # The focused comparison should give the spare height to its scrollable evidence.
    # Its controls and labels take only a small part of the space at this viewport.
    used_height = comparison.cards_scroll.height()
    assert used_height > comparison.height() * 0.65


def test_step_through_advances_and_undoes_in_sorted_order(window: MainWindow, qtbot: Any) -> None:
    large = {**_group(), "bytes_freed": 12_400_000}
    small = {**large, "group_id": "dup-small", "bytes_freed": 9_400_000}
    middle = {**large, "group_id": "dup-middle", "bytes_freed": 11_400_000}
    service = _drive(window, qtbot, [large, small, middle])
    workspace = window.duplicates_workspace
    workspace.group_list.sortByColumn(6, Qt.SortOrder.AscendingOrder)
    workspace.group_list.setCurrentIndex(workspace.group_sort.index(0, 0))
    window.duplicates_controller.start_step()
    assert workspace.selected_group_id() == "dup-small"
    assert workspace.step_status.text().startswith("1 of 3")

    workspace.step_keep.click()
    assert workspace.selected_group_id() == "dup-middle"
    assert workspace.step_status.text().startswith("2 of 3")
    assert "1 decision" in workspace.step_apply.text()

    window.duplicates_controller.step_action("undo")
    assert workspace.selected_group_id() == "dup-small"
    assert workspace.step_status.text().startswith("1 of 3")
    assert "0 decisions" in workspace.step_apply.text()
    assert not any(action == "execute" for action, _ in service.calls)


def test_step_through_browses_the_sorted_groups_without_collecting_a_choice(
    window: MainWindow, qtbot: Any
) -> None:
    window.show()
    qtbot.waitExposed(window)
    small = {**_group(), "group_id": "dup-small", "bytes_freed": 1_400_000}
    large = {**small, "group_id": "dup-large", "bytes_freed": 2_400_000}
    _drive(window, qtbot, [large, small])
    workspace, controller = window.duplicates_workspace, window.duplicates_controller
    workspace.group_list.sortByColumn(6, Qt.SortOrder.AscendingOrder)
    workspace.group_list.setCurrentIndex(workspace.group_sort.index(0, 0))
    window.activateWindow()
    controller.start_step()

    # 0.8.59: the keys follow Review: J is the next group and P the previous one.
    qtbot.keyClick(workspace.comparison, Qt.Key.Key_J)
    qtbot.waitUntil(lambda: workspace.selected_group_id() == "dup-large")
    assert workspace.step_status.text().startswith("2 of 2")
    assert "0 decisions" in workspace.step_apply.text()
    qtbot.keyClick(workspace.comparison, Qt.Key.Key_P)
    qtbot.waitUntil(lambda: workspace.selected_group_id() == "dup-small")
    assert not controller._step_history and not controller._skipped_groups
    # K keeps as is in Review; Step through has no keep as is, so K does nothing here ...
    qtbot.keyClick(workspace.comparison, Qt.Key.Key_J)
    qtbot.waitUntil(lambda: workspace.selected_group_id() == "dup-large")
    qtbot.keyClick(workspace.comparison, Qt.Key.Key_K)
    QApplication.processEvents()
    assert workspace.selected_group_id() == "dup-large"
    # ... unless Review's K key setting makes K the previous proposal: then the previous group.
    window._user_settings = window._user_settings.model_copy(update={"review_k_key": "previous"})
    qtbot.keyClick(workspace.comparison, Qt.Key.Key_K)
    qtbot.waitUntil(lambda: workspace.selected_group_id() == "dup-small")
    assert not controller._step_history and not controller._skipped_groups


def test_step_through_approves_skips_and_undoes_with_reviews_keys(
    window: MainWindow, qtbot: Any
) -> None:
    """0.8.59: A keeps the suggested copy (Review's Approve), S skips, U undoes the latest
    choice, as in Review; Enter and Ctrl+Z still do the same."""

    window.show()
    qtbot.waitExposed(window)
    first = {**_group(), "group_id": "dup-first", "bytes_freed": 1_400_000}
    second = {**first, "group_id": "dup-second", "bytes_freed": 2_400_000}
    third = {**first, "group_id": "dup-third", "bytes_freed": 3_400_000}
    service = _drive(window, qtbot, [third, second, first])
    workspace, controller = window.duplicates_workspace, window.duplicates_controller
    workspace.group_list.sortByColumn(6, Qt.SortOrder.AscendingOrder)
    workspace.group_list.setCurrentIndex(workspace.group_sort.index(0, 0))
    window.activateWindow()
    controller.start_step()
    assert workspace.selected_group_id() == "dup-first"
    assert "A or Enter" in workspace.step_keep.toolTip()
    assert "J opens the next group and P the previous one" in workspace.step_status.toolTip()

    qtbot.keyClick(workspace.comparison, Qt.Key.Key_A)
    qtbot.waitUntil(lambda: workspace.selected_group_id() == "dup-second")
    assert "1 decision" in workspace.step_apply.text()
    qtbot.keyClick(workspace.comparison, Qt.Key.Key_S)
    qtbot.waitUntil(lambda: workspace.selected_group_id() == "dup-third")
    assert "dup-second" in controller._skipped_groups
    qtbot.keyClick(workspace.comparison, Qt.Key.Key_U)
    qtbot.waitUntil(lambda: workspace.selected_group_id() == "dup-second")
    assert "dup-second" not in controller._skipped_groups
    qtbot.keyClick(workspace.comparison, Qt.Key.Key_U)
    qtbot.waitUntil(lambda: workspace.selected_group_id() == "dup-first")
    assert "0 decisions" in workspace.step_apply.text()
    assert not any(action == "execute" for action, _ in service.calls)


def test_large_comparison_opens_the_selected_copys_full_evidence(
    window: MainWindow, qtbot: Any
) -> None:
    window.resize(1920, 1080)
    window.show()
    qtbot.waitExposed(window)
    group = _group()
    for index in range(3):
        path = f"C:/Music/Synthetic copy {index + 4}.mp3"
        group["members"].append(_member(path, kept=False))
        group["remove_paths"].append(path)
    service = _drive(window, qtbot, [group])
    comparison = window.duplicates_workspace.comparison
    assert comparison.copy_table.rowCount() == 6
    assert comparison.copy_table.isVisibleTo(comparison)
    assert comparison.cards_layout.direction() == QBoxLayout.Direction.TopToBottom
    assert [card for card in comparison.cards if not card.isHidden()] == [comparison.cards[0]]
    comparison.copy_table.selectRow(4)
    assert [card for card in comparison.cards if not card.isHidden()] == [comparison.cards[4]]
    assert comparison.cards[4].play_button.isEnabled()
    comparison.copy_table.sortItems(0, Qt.SortOrder.DescendingOrder)
    comparison.copy_table.selectRow(0)
    assert [card for card in comparison.cards if not card.isHidden()] == [comparison.cards[5]]
    comparison.show_group(comparison.view)
    assert [card for card in comparison.cards if not card.isHidden()] == [comparison.cards[5]]
    assert not any(action == "execute" for action, _ in service.calls)
    comparison.set_compact_threshold(7)
    assert comparison.copy_table.isVisible()
    assert comparison.grid.shown == [comparison.cards[0], comparison.cards[5]]
    assert comparison.grid.left.path == KEPT


def test_step_through_can_remember_and_undo_a_not_duplicates_decision(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = _group()
    group["members"] = group["members"][:2]
    group["remove_paths"] = [COMPILATION]
    service = _drive(window, qtbot, [group])
    chosen: list[tuple[Path, ...]] = []
    forgotten: list[str] = []

    def remember(*, paths: list[Path]) -> dict[str, Any]:
        chosen.append(tuple(paths))
        return {"created": True, "id": "a" * 64}

    def forget(*, exclusion_id: str) -> dict[str, bool]:
        forgotten.append(exclusion_id)
        return {"forgotten": True}

    monkeypatch.setattr(service, "remember_duplicate_exclusion", remember, raising=False)
    monkeypatch.setattr(service, "forget_duplicate_exclusion", forget, raising=False)
    controller = window.duplicates_controller
    workspace = window.duplicates_workspace
    controller.start_step()
    workspace.step_exclude.click()
    _settle(qtbot, lambda: bool(chosen) and controller._slots["write"].thread is None)
    assert {str(path) for path in chosen[0]} == {str(Path(KEPT)), str(Path(COMPILATION))}
    assert "Page reviewed" in workspace.step_status.text()
    assert "0 decisions" in workspace.step_apply.text()
    assert not any(action == "execute" for action, _ in service.calls)

    controller.step_action("undo")
    _settle(qtbot, lambda: bool(forgotten) and controller._slots["write"].thread is None)
    assert forgotten == ["a" * 64]
    assert workspace.step_status.text().startswith("1 of 1")


def test_comparison_draws_requested_waveforms_off_the_gui_thread(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import current_thread, main_thread

    service = _drive(window, qtbot, [_group()])
    comparison = window.duplicates_workspace.comparison
    requests: list[list[Path]] = []

    def read(**arguments: Any) -> dict[str, object]:
        assert current_thread() is not main_thread()
        paths = arguments["paths"]
        requests.append(paths)
        return {"copies": [{"path": str(path), "peaks": [0.25, 0.5]} for path in paths]}

    monkeypatch.setattr(service, "duplicate_waveforms", read, raising=False)
    assert not requests
    comparison.waveforms_button.click()
    _settle(qtbot, lambda: bool(comparison.cards and comparison.cards[0].copy.waveform))
    assert requests == [[Path(path) for path in comparison.view.paths]]
    assert comparison.cards[0].copy.waveform == (0.25, 0.5)
    assert comparison.waveforms_button.isHidden()


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_waveform_is_painted_in_the_visible_theme_accent(qtbot: Any, theme: str) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    host.setStyleSheet(stylesheet_for_theme(theme))
    host.resize(120, 36)
    waveform = _Waveform((0.9,) * 60, name="Synthetic copy", parent=host)
    waveform.resize(120, 36)
    host.show()

    painted = waveform.grab().toImage()
    accent = QColor(THEME_TOKENS[theme]["accent"])
    assert any(painted.pixelColor(x, 8) == accent for x in range(painted.width()))


def test_saved_compare_book_pages_by_the_matching_count(window: MainWindow, qtbot: Any) -> None:
    from PySide6.QtWidgets import QComboBox, QLabel, QToolButton

    from beatneat.ui.page_controls import PageControls
    from beatneat.ui.table_widgets import table_column_ids

    groups = [{**_group(), "group_id": f"group-{index}"} for index in range(51)]

    class SavedComparison(FakeService):
        def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
            self.calls.append(("audit", options))
            offset, limit = options["offset"], options["limit"]
            return {
                "compared": True,
                "compared_at": "2026-11-25T10:00:00+00:00",
                "comparison_id": "synthetic-comparison",
                "items": self.groups[offset : offset + limit],
                "matching": len(self.groups),
                "offset": offset,
                "next_offset": offset + limit if offset + limit < len(self.groups) else None,
            }

    service = SavedComparison(groups)
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(
        controller._hooks, service_factory=lambda: service, persistent_compare=True
    )
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    workspace = window.duplicates_workspace
    _settle(qtbot, lambda: workspace.group_model.rowCount() == 51 and not controller.busy())
    pager = workspace.groups_panel.findChild(PageControls)
    picker = pager.findChild(QComboBox)
    picker.setCurrentIndex(picker.findData(25))
    _settle(qtbot, lambda: workspace.group_model.rowCount() == 25 and not controller.busy())
    assert pager.findChild(QLabel, "pageControlsStatus").text() == "Page 1 of 3"
    pager.findChild(QToolButton, "pageControlsLast").click()
    _settle(qtbot, lambda: workspace.group_model.rowCount() == 1 and not controller.busy())
    assert workspace.selected_group_id() == "group-50"
    assert service.calls[-1][1]["patterns"] == "saved"
    assert service.calls[-1][1]["offset"] == 50
    from beatneat.db.engine import database_path_of
    from beatneat.ui.list_layout_store import LocalLayoutStore

    workspace.flush_layout_preferences()
    path = database_path_of(window._session_factory)
    assert path is not None

    def page_size_saved() -> bool:
        store = LocalLayoutStore(path.parent / "list-layouts.json")
        stored = store.list_layout(
            window._session_factory,
            "duplicate-compare-book",
            table_column_ids(workspace.group_model),
        )
        return stored is not None and stored.page_size == 25

    qtbot.waitUntil(page_size_saved)
