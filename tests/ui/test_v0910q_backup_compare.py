"""0.9.10: Compare with backup copies answers first, by album. A fake service; no files."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QFrame, QLabel, QPushButton
from tests.ui.tool_pages import (
    apply,
    audit,
    idle,
    log,
    open_page,
    run_menu_action,
    tab_stops,
)

from beatneat.application.backup_comparison import FINDING_CLASSES
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import ToolAuditRepository
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import backup_compare_answer as answer_module
from beatneat.ui import tools_workspace as tools_module
from beatneat.ui.backup_compare_answer import BackupAnswer, album_folder, album_title
from beatneat.ui.backup_compare_tool import BackupCompareTool, plain_reason
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_STEP_NAMES
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace

RUN = "a" * 32
HARBOR = r"D:\Music\Marla Voss\Glass Harbor"
FERRIES = r"D:\Music\Coral Static\Night Ferries"
SALT = r"D:\Music\Otto Brandt Trio\Salt Road"


def finding(
    index: int,
    path: str,
    *,
    klass: str = "unexpected",
    kind: str = "missing",
    back: bool = False,
    note: str = "The app saw this file, and no removal or move is recorded",
    mirror_size: int | None = 900,
) -> dict[str, Any]:
    removed = back or klass in {"removed_by_app", "poorer_duplicate"}
    return {
        "index": index,
        "kind": kind,
        "class": klass,
        "library_path": path,
        "mirror_path": path.replace("D:\\Music", "E:\\Mirror\\Music"),
        "mirror_size": mirror_size,
        "library_size": None if kind == "missing" else 0,
        "note": note,
        "current_path": None,
        "kept_path": None,
        "removal": (
            {"operation_id": f"op{index}", "path": path, "occurred_at": "2026-12-01T10:00:00+00:00"}
            if removed
            else None
        ),
        "recovery": "present" if removed else None,
        "restore_operation_id": f"op{index}" if back else None,
        "source": "comparison",
    }


def library_loss() -> list[dict[str, Any]]:
    """Nine songs of one album that can come back, three damaged ones, two only in the backup,
    and five that BeatNeat removed on purpose or replaced by a better copy."""

    found = [finding(i, rf"{HARBOR}\{i + 1:02} Song {i + 1}.mp3", back=True) for i in range(9)]
    found += [
        finding(9, rf"{SALT}\01 Brine.flac", kind="zero_length"),
        finding(10, rf"{SALT}\02 Causeway.flac", kind="zero_length"),
        finding(11, rf"{SALT}\03 Marsh.flac", kind="changed"),
        finding(12, rf"{FERRIES}\01 Slipway.mp3"),
        finding(13, rf"{FERRIES}\02 Lantern.mp3"),
    ]
    found += [
        finding(
            20 + i,
            rf"D:\Music\Old Copies\Twice\{i + 1:02} Copy.mp3",
            klass=("removed_by_app", "poorer_duplicate")[i % 2],
            back=True,
        )
        for i in range(5)
    ]
    return found


class Service:
    """A comparison, one restore and its Undo."""

    def __init__(self, findings: Sequence[dict[str, Any]] = (), *, listed: int = 147_907) -> None:
        self.findings = list(findings)
        self.listed = listed
        self.mirrors = [
            {"library_root": "D:\\Music", "mirror_root": root, "files": 70_000, "skipped": None}
            for root in ("E:\\Mirror\\Music", "F:\\Copy\\Music")
        ]
        self.stop_at: int | None = None
        self.asked: list[dict[str, Any]] = []
        self.back: set[str] = set()
        self.refused: list[dict[str, Any]] = []
        # Restores that broke off after the file was in its place.
        self.in_doubt: set[str] = set()
        # What the plan of a restore leaves out, by path, and where a failure stops it.
        self.stays: dict[str, str] = {}
        self.stop_after: int | None = None
        self.restores: list[dict[str, Any]] = []
        self.plan_extra: dict[str, dict[str, Any]] = {}
        self.undo_result: dict[str, Any] = {}
        self.execute_recovery_restore_undo = Mock(side_effect=self._undo)

    def check_library_manifest(self, *, status_only: bool) -> dict[str, Any]:
        assert status_only
        return {
            "schedule": {"next_check_at": "2026-12-27T03:00:00+00:00"},
            "latest": {"created_at": "2026-12-20T03:00:00+00:00"},
        }

    def standing(self) -> list[dict[str, Any]]:
        return [item for item in self.findings if item["library_path"] not in self.back]

    def backup_compare_audit(self, *, offset: int = 0, **options: Any) -> dict[str, Any]:
        self.asked.append(options)
        found = self.standing()
        if self.stop_at is not None:
            stop, self.stop_at = self.stop_at, None
            rows = [item for item in found if item["index"] < stop]
            return {
                "stopped": True,
                "next_offset": stop,
                "listed": self.listed,
                "rows": rows[: int(options.get("limit") or 1_000)],
                "rows_total": len(rows),
                "by_class": {
                    name: sum(i["class"] == name for i in rows) for name in FINDING_CLASSES
                },
                "mirrors": self.mirrors,
            }
        limit = int(options.get("limit") or 1_000)
        return {
            "report_id": "f" * 32,
            "listed": self.listed,
            "rows": found[offset : offset + limit],
            "rows_total": len(found),
            "mirrors": self.mirrors,
            "by_class": {name: sum(i["class"] == name for i in found) for name in FINDING_CLASSES},
            "counts": {"unchanged": 100},
        }

    def _chosen(self, operation_ids: Sequence[str]) -> list[dict[str, Any]]:
        return [
            item
            for item in self.findings
            if item["restore_operation_id"] in operation_ids
            and item["library_path"] not in self.stays
        ]

    def preview_recovery_restore(
        self, *, operation_ids: Sequence[str], retry_refused: bool = False
    ) -> dict[str, Any]:
        assert retry_refused  # the person asks for them again
        chosen = self._chosen(operation_ids)
        return {
            "restorable": [
                {
                    "operation_id": item["restore_operation_id"],
                    "path": item["library_path"],
                    **self.plan_extra.get(item["library_path"], {}),
                }
                for item in chosen
            ],
            "refused": [
                {"operation_id": item["restore_operation_id"], "message": self.stays[path]}
                for item in self.findings
                if (path := item["library_path"]) in self.stays
                and item["restore_operation_id"] in operation_ids
            ],
            "confirmation_id": "r" * 64 if chosen else None,
        }

    def execute_recovery_restore(
        self,
        *,
        operation_ids: Sequence[str],
        is_cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[int, int, str], None] = lambda *_step: None,
        **options: Any,
    ) -> dict[str, Any]:
        self.restores.append({"operation_ids": list(operation_ids), **options})
        chosen = self._chosen(operation_ids)
        fails = {item["path"]: item.get("message") for item in self.refused}
        done: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        reason = None
        for number, item in enumerate(chosen):
            if is_cancelled():
                reason = "cancelled"
                break
            entry = {"operation_id": item["restore_operation_id"], "path": item["library_path"]}
            if entry["path"] in fails:
                broke_off = {"recovery_required": True} if entry["path"] in self.in_doubt else {}
                message = fails[entry["path"]] or "The disk is full."
                failed.append({**entry, "message": message, **broke_off})
            else:
                done.append(entry)
            progress(number + 1, len(chosen), str(entry["path"]))
            if failed and self.stop_after is not None and number + 1 >= self.stop_after:
                reason = "batch_failed"
                break
        self.back.update(entry["path"] for entry in done)
        return {
            "restored": done,
            "restored_count": len(done),
            "failed": failed,
            "stop_reason": reason,
            "undo": {"available": bool(done), "restore_run_id": RUN},
        }

    def preview_recovery_restore_undo(self, **_options: Any) -> dict[str, Any]:
        stays = {item["path"] for item in self.refused}
        return {
            "restore_run_id": RUN,
            "confirmation_id": "c" * 64,
            "undoable": [{"path": path} for path in sorted(self.back) if path not in stays],
            "refused": self.refused,
        }

    def _undo(self, **_options: Any) -> dict[str, Any]:
        stays = {item["path"] for item in (*self.refused, *self.undo_result.get("unfinished", ()))}
        moved = sorted(self.back - stays)
        self.back &= stays
        return {
            "status": "completed",
            "moved_to_recovery": [{"path": path} for path in moved],
            "refused": self.refused,
            **self.undo_result,
        }


def compare_again(
    service: Service,
    files: Sequence[Mapping[str, Any]],
    _progress: object,
    _cancelled: Callable[[], bool],
) -> list[Mapping[str, Any]]:
    return [item for item in files if item["library_path"] not in service.back]


def opened(qtbot: Any, service: Service, **options: Any) -> tuple[Any, BackupAnswer, list[Any]]:
    page, specs = open_page(qtbot, service, BackupCompareTool(compare_again), **options)
    page.resize(1040, 900)
    answer = page.findChild(BackupAnswer)
    assert answer is not None
    return page, answer, specs


def shown_texts(widget: Any) -> list[str]:
    return [
        label.text()
        for label in widget.findChildren(QLabel)
        if label.text() and label.isVisibleTo(widget)
    ]


def titles(answer: BackupAnswer) -> list[str]:
    return [card.findChild(QLabel, "backupAlbumTitle").text() for card in answer.album_cards]


def test_the_answer_comes_first_by_album(qtbot: Any) -> None:
    page, answer, _specs = opened(qtbot, Service(library_loss()))
    assert tuple(page.steps.names) == tuple(PAGE_STEP_NAMES)
    assert not answer._top.isVisible() and page.table.isVisible()

    audit(qtbot, page, 19)

    assert page.headline_label.text() == (
        "14 files are missing, empty or changed · 3 songs of the backup were removed in BeatNeat"
    )
    assert "Compared 147,907 files of 2 backup copies" in page.note_label.text()
    assert answer.found_label.text() == (
        "In 3 albums · 9 can come back from the recovery folder · 4 are only in the backup · "
        "1 differs from the backup"
    )
    assert titles(answer) == [
        "Glass Harbor · Marla Voss",
        "Salt Road · Otto Brandt Trio",
        "Night Ferries · Coral Static",
    ]
    harbor, salt, ferries = (shown_texts(card) for card in answer.album_cards)
    assert harbor[1:] == ["All can come back", "9 missing"]
    assert salt[2] == "2 empty (0 bytes) · 1 changed"
    assert salt[1].startswith("2 only in the backup: copy them from E:\\Mirror\\Music\\Otto")
    assert salt[1].endswith("1 differs from the backup")
    assert ferries[1].startswith("2 only in the backup: copy them from E:\\Mirror\\Music\\Coral")
    # The files are one click deeper, and the answer says that nothing explains them.
    assert not page.table.isVisible() and not page._view.chips["class"].isVisible()
    assert answer.explained_label.text() == (
        "Explained: 3 removed by BeatNeat · 2 replaced by a better copy"
    )
    assert "Compared by size only" in answer.depth_label.text() and answer.depth_label.isVisible()
    assert page.apply_button.text() == "Restore 9 files…"
    assert not answer.clear_label.isVisible()
    assert page._view.shell.summary.property("outcome") == "danger"


def test_all_files_missing_says_that_the_backup_still_has_them(qtbot: Any) -> None:
    page, _answer, _specs = opened(qtbot, Service(library_loss()[:9]))
    audit(qtbot, page, 9)
    assert page.headline_label.text() == "9 files are missing that your backup still has"


def test_one_tick_names_the_whole_restore_before_confirming(qtbot: Any) -> None:
    songs = library_loss()[:6]
    service = Service(songs)
    service.plan_extra = {
        song["library_path"]: {
            "whole_album_unit_id": "set",
            "run_id": "first" if i < 5 else "second",
        }
        for i, song in enumerate(songs)
    }
    page, answer, specs = opened(qtbot, service)
    audit(qtbot, page, 6)
    answer.files_button.click()
    page.set_checked([page.rows[0].key])
    assert page.apply_button.text() == "Restore 5 files of this album…"
    page.set_checked([page.rows[0].key, page.rows[1].key, page.rows[5].key])
    assert page.apply_button.text() == "Restore 6 files…"
    assert not specs and not service.restores


def test_earlier_differences_are_in_the_album_totals(qtbot: Any) -> None:
    items = [
        finding(1, rf"{HARBOR}\One.mp3", kind="changed"),
        finding(2, rf"{HARBOR}\Two.mp3", klass="before_first_scan"),
    ]
    page, answer, _ = opened(qtbot, Service(items))
    audit(qtbot, page, 2)
    assert "includes 1 earlier difference" in answer.found_label.text()
    answer.files_button.click()
    assert "Missing, empty or changed" in page._view.chips["class"].buttons["unexpected"].text()


def test_one_album_is_restored_and_the_other_ticks_come_back(qtbot: Any) -> None:
    findings = [
        finding(0, rf"{HARBOR}\01 Song.mp3", back=True),
        finding(1, rf"{HARBOR}\02 Song.mp3", back=True),
        finding(2, rf"{FERRIES}\01 Slipway.mp3", back=True),
    ]
    service = Service(findings)
    page, answer, specs = opened(qtbot, service)
    audit(qtbot, page, 3)
    assert [button.text() for button in answer.restore_buttons] == ["Restore 2…", "Restore 1…"]

    answer.restore_buttons[0].click()
    idle(qtbot, page, lambda: len(page.rows) == 1 and answer._ticks is None)

    assert [row.track for row in specs[0].rows] == ["01 Song.mp3", "02 Song.mp3"]
    assert "02 Song.mp3" in page._view.shell.outcome.accessibleName()
    assert len(service.back) == 2
    assert titles(answer) == ["Night Ferries · Coral Static"]
    assert page.headline_label.text() == "1 file is missing that your backup still has"
    assert page.apply_button.text() == "Restore 1 file…" and page.apply_button.isEnabled()
    assert page.undo_button.isEnabled()


def test_a_declined_album_changes_nothing_and_gives_the_ticks_back(qtbot: Any) -> None:
    findings = [
        finding(0, rf"{HARBOR}\01 Song.mp3", back=True),
        finding(1, rf"{FERRIES}\01 Slipway.mp3", back=True),
    ]
    service = Service(findings)
    page, answer, specs = opened(qtbot, service, confirm=lambda _spec: False)
    audit(qtbot, page, 2)
    answer.restore_buttons[0].click()
    idle(qtbot, page, lambda: len(specs) == 1 and answer._ticks is None)
    assert not service.back
    assert page.apply_button.text() == "Restore 2 files…"


def test_nothing_missing_is_an_all_clear(qtbot: Any) -> None:
    kept = [item for item in library_loss() if item["class"] == "poorer_duplicate"]
    page, answer, _specs = opened(qtbot, Service(kept))
    audit(qtbot, page, 2)
    assert page.headline_label.text() == "Nothing is missing"
    qtbot.waitUntil(lambda: page._view.shell.summary.property("outcome") == "ok")
    assert answer.clear_label.text().startswith("Every song of 2 backup copies is in the Library.")
    assert [answer.tile_numbers[key].text() for key in answer_module.EXPLAINED] == ["0", "2"]
    assert "next" in answer.manifest_label.text() and "last ran" in answer.manifest_label.text()


def test_songs_that_beatneat_removed_are_counted_apart_and_listed(qtbot: Any) -> None:
    explained = [item for item in library_loss() if item["class"] != "unexpected"]
    page, answer, _specs = opened(qtbot, Service(explained))
    audit(qtbot, page, 5)
    assert page.headline_label.text() == "Nothing else is missing"
    qtbot.waitUntil(lambda: page._view.shell.summary.property("outcome") == "neutral")
    assert answer.clear_label.text().startswith("Every other song of 2 backup copies")
    assert answer.explained_label.text() == "3 songs of the backup were removed in BeatNeat"
    assert answer.explained_button.text() == "Show the 3"
    # What BeatNeat removed on purpose never starts ticked.
    answer.explained_button.click()
    assert page.table.isVisible() and page.table.rowCount() == 3
    assert not answer._tiles.isVisible() and not answer.clear_label.isVisible()
    assert not page.checked_rows() and not page.apply_button.isEnabled()
    answer.files_button.click()
    assert answer.clear_label.isVisible() and not page.table.isVisible()


@pytest.mark.parametrize(
    "mirror, words",
    [
        (
            {"skipped": "mirror_unreachable", "files": 0},
            ("1 folder doesn't answer", "F:\\Copy\\Music doesn't answer."),
        ),
        (
            {"skipped": "library_unreachable", "files": 0},
            ("1 folder doesn't answer", "D:\\Music doesn't answer."),
        ),
        (
            {"skipped": None, "files": 0},
            ("1 backup folder has no audio files", "F:\\Copy\\Music has no audio files."),
        ),
    ],
)
def test_a_folder_that_was_not_read_is_never_an_all_clear(
    qtbot: Any, mirror: dict[str, Any], words: tuple[str, str]
) -> None:
    service = Service([])
    service.mirrors[1].update(mirror)
    page, answer, _specs = opened(qtbot, service)
    told: list[tuple[int, int]] = []
    page.audited.connect(lambda _key, found, _headline: told.append((found, page.left_open.unread)))
    audit(qtbot, page, 1)
    assert page.headline_label.text() == words[0]
    assert told == [(0, 1)]  # Home and the Tools page never call it OK
    assert words[1] in answer.left_out_label.text() and answer.left_out.isVisible()
    assert not answer.clear_label.isVisible() and not answer._tiles.isVisible()
    assert page._view.shell.summary.property("outcome") == "neutral"


@pytest.mark.parametrize("skipped", [None, "mirror_unreachable", "library_unreachable"])
def test_without_one_compared_file_there_is_no_answer(qtbot: Any, skipped: str | None) -> None:
    service = Service([], listed=0)
    for mirror in service.mirrors:
        mirror.update(files=0, skipped=skipped)
    page, answer, _specs = opened(qtbot, service)
    audit(qtbot, page, 2)
    assert page.headline_label.text() == "No music was compared"
    assert not answer.clear_label.isVisible() and answer.left_out.isVisible()
    assert page._view.shell.summary.property("outcome") == "neutral"


def test_a_stopped_check_gives_no_all_clear_and_goes_on(qtbot: Any) -> None:
    service = Service(library_loss()[9:])
    service.stop_at = 5
    page, answer, _specs = opened(qtbot, service)
    page.audit_button.click()
    idle(qtbot, page, lambda: page.audit_run.can_continue or page.audit_run.state == "stopped")
    assert not answer.clear_label.isVisible()
    assert "Nothing is missing" not in " ".join(shown_texts(page))
    page.audit_run.state = "paused"
    page._update()
    page.continue_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 10)
    # A Continue goes on where the check stopped, and lists what was found before it too.
    assert service.asked[-1]["fresh"] is False or service.asked[-2]["fresh"] is False
    assert answer.found_label.text().startswith("In 2 albums")


def test_a_failed_restore_says_why_and_writes_no_result(qtbot: Any) -> None:
    service = Service([finding(0, rf"{HARBOR}\01 Song.mp3", back=True)])
    service.refused = [{"path": rf"{HARBOR}\01 Song.mp3"}]
    page, answer, _specs = opened(qtbot, service)
    audit(qtbot, page, 1)
    apply(qtbot, page)
    idle(qtbot, page)
    text = page.message_label.text()
    assert text.startswith("No file came back. Nothing was written.") and "disk is full" in text
    assert len(page.rows) == 1 and not page.undo_button.isEnabled()
    assert titles(answer) == ["Glass Harbor · Marla Voss"]


def test_a_restore_that_broke_off_never_says_that_nothing_was_written(qtbot: Any) -> None:
    names = [rf"{HARBOR}\{i + 1:02} Song.mp3" for i in range(3)]
    service = Service([finding(i, name, back=True) for i, name in enumerate(names)])
    service.refused = [{"path": names[1]}]
    service.in_doubt = {names[1]}
    page, _answer, _specs = opened(qtbot, service)
    audit(qtbot, page, 3)
    first, broken, _last = (row.key for row in page.rows)
    apply(qtbot, page, [broken])
    text = page.message_label.text()
    assert text.startswith("1 file may be back, but its restore did not end. Look in Activity.")
    assert "Nothing was written" not in text and "No file came back" not in text
    reason = page._unticked[broken]
    assert "disk is full" in reason and "may be back" in reason
    assert broken not in {row.key for row in page.checked_rows()}

    apply(qtbot, page, [first, broken])
    text = page.message_label.text()
    assert text.startswith("Restored 1 file") and "1 file may be back" in text
    assert "not restored" not in text  # one is back and one is in doubt: none was refused


def test_only_a_whole_comparison_is_saved_for_the_list_of_tools(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Service(library_loss())
    tool = BackupCompareTool(compare_again)
    monkeypatch.setitem(tools_module.ADAPTERS, tool.key, tool)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    workspace = ToolsWorkspace(
        factory,
        lambda: service,  # type: ignore[arg-type,return-value]
        ToolsCallbacks(lambda _key: None, lambda _topic: None, lambda: None, lambda _key: None),
        plex_enabled=lambda: False,
        defer_reads=lambda: True,
        confirm=lambda _parent, _spec: True,
    )
    qtbot.addWidget(workspace)
    workspace.show()

    def saved() -> tuple[int, int] | None:
        with factory() as session:
            record = ToolAuditRepository(session).load_all().get(tool.key)
        return None if record is None else (record.found, record.unread)

    def compare() -> None:
        before = page._audited_at
        page.audit_button.click()
        idle(qtbot, page, lambda: page._audited_at not in (None, before))

    try:
        workspace.open_tool(tool.key)
        page = workspace.run_page
        service.stop_at = 3
        compare()
        assert not page.checked_whole and saved() is None
        page._cancel_now()  # not the rest of it, but a new comparison
        idle(qtbot, page)
        compare()
        assert page.checked_whole and saved() == (14, 0)
        service.findings = service.findings[:2]
        service.stop_at = 1
        compare()
        assert not page.checked_whole and saved() == (14, 0)
    finally:
        workspace.shutdown()


@pytest.mark.parametrize("width", [760, 1040, 1900])
def test_the_answer_works_with_the_keyboard_alone(qtbot: Any, width: int) -> None:
    page, answer, _specs = opened(qtbot, Service(library_loss()))
    audit(qtbot, page, 19)
    page.resize(width, 900)
    qtbot.wait(50)

    def buttons() -> list[QPushButton]:
        return [
            button
            for button in answer.findChildren(QPushButton)
            if button.isVisible() and button.isEnabled()
        ]

    stops = tab_stops(qtbot, page.back_button, page.apply_button)
    assert len(buttons()) >= 4 and set(buttons()) <= set(stops)
    assert tab_stops(qtbot, page.apply_button, page.back_button, back=True) == stops[::-1]
    answer.show_files("")
    qtbot.wait(50)
    stops = tab_stops(qtbot, page.back_button, page.apply_button)
    assert page.table in stops and set(buttons()) <= set(stops)


def test_a_restore_that_failed_for_many_files_counts_none_of_them(qtbot: Any) -> None:
    service = Service([finding(i, rf"{HARBOR}\{i:02} Song.mp3", back=True) for i in range(12)])
    service.refused = [{"path": item["library_path"]} for item in service.findings]
    page, _answer, _specs = opened(qtbot, service)
    audit(qtbot, page, 12)
    apply(qtbot, page)
    idle(qtbot, page)
    text = page.message_label.text()
    assert text.startswith("No file came back. Nothing was written.") and "and 4 more." in text
    assert "11 Song.mp3: The disk is full." in log(page)


def test_files_that_were_not_undone_stay_listed_with_the_reason(qtbot: Any) -> None:
    findings = [finding(i, rf"{HARBOR}\{i + 1:02} Song.mp3", back=True) for i in range(3)]
    service = Service(findings)
    page, answer, specs = opened(qtbot, service)
    audit(qtbot, page, 3)
    apply(qtbot, page)
    idle(qtbot, page, lambda: not page.rows)
    assert page.headline_label.text() == "Nothing is missing"
    qtbot.waitUntil(answer.clear_label.isVisible)
    service.refused = [
        {"path": findings[0]["library_path"], "message": "It changed since the restore."}
    ]
    service.undo_result = {
        "unfinished": [
            {"path": findings[1]["library_path"], "message": "It ends at the next start."}
        ]
    }
    page.undo_button.click()
    idle(qtbot, page, lambda: len(specs) == 2 and len(page.rows) == 1)
    qtbot.waitUntil(answer.not_undone.isVisible)
    text = answer.not_undone_label.text()
    assert text.startswith("1 file was not undone:\n01 Song.mp3")
    assert "1 file left the Library, but its Undo is not finished yet:\n02 Song.mp3" in text
    assert "01 Song.mp3: It changed since the restore." in text
    assert "02 Song.mp3: It ends at the next start." in text
    assert "You can start Undo again" in text and page.undo_button.isEnabled()
    # Only the song that went back to the recovery folder is missing again.
    assert [row.cells[0] for row in page.rows] == ["03 Song.mp3"]
    answer.hide_button.click()
    assert not answer.not_undone.isVisible()


def test_an_undo_that_is_refused_names_every_song(qtbot: Any) -> None:
    service = Service([])
    service.refused = [
        {"path": rf"{HARBOR}\{i:02} Song.mp3", "message": "It was removed again later."}
        for i in range(12)
    ]
    page, answer, specs = opened(qtbot, service)
    run_menu_action(qtbot, page, "undo_latest")
    idle(qtbot, page, lambda: "can't be undone now" in page.message_label.text())
    qtbot.waitUntil(answer.not_undone.isVisible)
    assert not specs
    text = answer.not_undone_label.text()
    assert text.startswith("12 files were not undone:") and "and 4 more." in text
    assert "11 Song.mp3" in log(page)


def test_the_manifest_can_be_checked_from_the_answer(qtbot: Any) -> None:
    service = Service([])
    page, answer, _specs = opened(qtbot, service)
    audit(qtbot, page, 0)
    assert service.asked[-1]["manifest_check"] is False
    answer.manifest_button.click()
    idle(qtbot, page, lambda: len(service.asked) == 2)
    assert service.asked[-1]["manifest_check"] is True
    assert not page.out_of_date()


def test_the_files_show_what_is_known_of_each(qtbot: Any) -> None:
    page, answer, _specs = opened(qtbot, Service(library_loss()))
    audit(qtbot, page, 19)
    answer.files_button.click()
    assert page.table.rowCount() == 14 and answer.folder_button.isVisible()
    page.select_key(page.rows[12].key)
    why = page._view.why
    assert why.title.text() == "01 Slipway.mp3" and why.path.isVisible()
    assert "cannot restore this file from the backup" in why.note.text().casefold()
    assert answer.folder_button.isEnabled()
    page._view.chips["class"].buttons["poorer_duplicate"].click()
    page.table.selectRow(0)
    assert "on purpose" in why.note.text()
    # Back at the answer only what it counts is ticked.
    answer.files_button.click()
    assert page._view.chips["class"].value() == "unexpected"
    assert page.apply_button.text() == "Restore 9 files…"


def test_every_text_of_the_page_follows_the_language(qtbot: Any) -> None:
    with using_catalog(load_catalog("pseudo")):
        page, answer, _specs = opened(qtbot, Service(library_loss()))
        audit(qtbot, page, 19)
        english = re.compile(
            r"\b(missing|backup|albums?|folder|removed|restore|only|check)\b", re.I
        )
        own = [text for text in shown_texts(answer) if "Mirror" not in text]
        own += [button.text() for button in answer.findChildren(QPushButton)]
        own += [button.text() for button in page._view.chips["class"].buttons.values()]
        assert not [text for text in own if english.search(text)]
        assert not english.search(page.headline_label.text())
        # The rows and the saved headline keep their English words for the record.
        assert page.rows[0].cells[2] == "Missing"
        answer.files_button.click()
        page.table.selectRow(0)
        facts = [label.text() for label in page._view.why.findChildren(QLabel)]
        assert "Missing" not in facts and "In the Library" not in facts


def test_another_tool_gets_the_usual_page_back(qtbot: Any) -> None:
    page, _answer, _specs = opened(qtbot, Service(library_loss()))
    audit(qtbot, page, 19)
    page.open_tool(ReleaseIdsTool(), last_audit=None)
    assert page._view.shell.splitter.isVisibleTo(page)
    assert page.headline_label.objectName() == "toolPageHeadline"
    assert page._view.shell.summary.objectName() == "toolPageSummary"
    page.open_tool(BackupCompareTool(compare_again), last_audit=None)
    qtbot.waitUntil(lambda: page.findChild(BackupAnswer) is not None)


def test_many_albums_come_in_parts(qtbot: Any) -> None:
    findings = [
        finding(i, rf"D:\Music\Artist {i:03}\Album\01 Song.mp3", back=True) for i in range(70)
    ]
    page, answer, _specs = opened(qtbot, Service(findings))
    audit(qtbot, page, 70)
    assert len(answer.album_cards) == 30
    assert answer.more_albums.text() == "Show 30 more albums"
    answer.more_albums.click()
    assert len(answer.album_cards) == 60
    answer.more_albums.click()
    assert len(answer.album_cards) == 70 and not answer.more_albums.isVisible()


def test_album_folders_and_names() -> None:
    assert str(album_folder(rf"{HARBOR}\CD 2\01 Song.mp3")) == HARBOR
    assert album_title(album_folder(rf"{HARBOR}\01.mp3")) == "Glass Harbor · Marla Voss"
    assert album_title(album_folder(r"D:\Music\Loose\01.mp3"), ["D:\\Music"]) == "Loose"
    assert album_title(album_folder(r"D:\Music\01.mp3"), ["D:\\Music"]) == "Music"
    assert album_title(album_folder("/music/Ana/Tide/01.mp3")) == "Tide · Ana"


def test_every_button_of_the_answer_has_a_spoken_name(qtbot: Any) -> None:
    page, answer, _specs = opened(qtbot, Service(library_loss()))
    audit(qtbot, page, 19)
    for card in answer.findChildren(QFrame, "toolPageWhy"):
        for button in card.findChildren(QPushButton):
            assert button.accessibleName()
    names = [button.accessibleName() for button in answer.restore_buttons]
    assert names == ["Restore 9 files of Glass Harbor · Marla Voss"]


# Green only when everything was compared ----------------------------------------------------------


def test_songs_from_before_beatneat_are_named_and_never_green(qtbot: Any) -> None:
    findings = [
        finding(i, rf"{FERRIES}\{i:02} Song.mp3", klass="before_first_scan") for i in (1, 2)
    ]
    page, answer, _specs = opened(qtbot, Service(findings))
    audit(qtbot, page, 2)
    assert page.headline_label.text() == (
        "2 files were gone or different before BeatNeat first saw them"
    )
    assert page._view.shell.summary.property("outcome") == "neutral"
    assert titles(answer) == ["Night Ferries · Coral Static"]
    (card,) = answer.album_cards
    assert "2 from before BeatNeat" in shown_texts(card)
    assert answer.found_label.text() == "In 1 album · 2 are only in the backup"
    answer.files_button.click()
    assert page._view.chips["class"].value() == "before_first_scan" and page.table.rowCount() == 2


@pytest.mark.parametrize("matched, asks", [(6_999, True), (7_000, False)])
def test_a_folder_with_almost_no_match_is_asked_about(qtbot: Any, matched: int, asks: bool) -> None:
    service = Service([])
    service.mirrors[0]["matched"] = 69_000
    service.mirrors[1]["matched"] = matched
    page, answer, _specs = opened(qtbot, service)
    audit(qtbot, page, 0)
    if asks:
        assert page.headline_label.text() == "Is this the right backup folder?"
        assert answer.left_out_label.text().startswith(
            "Only 6,999 of 70,000 files in F:\\Copy\\Music have a place in D:\\Music."
        )
    assert answer.left_out.isVisible() == asks and answer.clear_label.isVisible() != asks


def test_a_wrong_folder_beside_missing_files_stays_open(qtbot: Any) -> None:
    service = Service([finding(1, rf"{SALT}\01 Song.mp3")])
    service.mirrors[0]["matched"] = 69_000
    service.mirrors[1]["matched"] = 0
    page, answer, _specs = opened(qtbot, service)
    audit(qtbot, page, 1)
    said = page.headline_label.text()
    assert said.startswith("1 file is missing") and said.endswith("1 folder may be the wrong one")
    assert page.left_open.unread == 1 and answer.left_out.isVisible()
    assert page._view.shell.steps.partial == {PAGE_CHECK, PAGE_REVIEW}


def test_every_folder_and_file_that_was_not_compared_is_named(qtbot: Any) -> None:
    places = [
        finding(i, rf"{SALT}\{i:02} Song.mp3", klass="not_compared", kind="unreadable")
        | {"unread_path": rf"E:\Mirror\Music\Album {i}", "problem": problem}
        for i, problem in enumerate(
            ("Access is denied", "link", "unreadable", *["The device is not ready"] * 8)
        )
    ]
    # Two songs of one folder that does not answer are one place.
    places.append(places[0] | {"index": 90, "library_path": rf"{SALT}\90 Song.mp3"})
    page, answer, _specs = opened(qtbot, Service(places))
    audit(qtbot, page, 12)
    assert page.headline_label.text() == "11 could not be read · 1 link was not followed"
    lines = answer.left_out_label.text().split("\n")
    assert lines[:3] == [
        r"E:\Mirror\Music\Album 0 could not be read (Access is denied).",
        r"E:\Mirror\Music\Album 1 is a link. BeatNeat doesn't follow links.",
        r"E:\Mirror\Music\Album 2 could not be read.",
    ]
    assert len(lines) == 9 and lines[-1].startswith("and 3 more.")
    answer.files_button.click()
    assert page._view.chips["class"].value() == "not_compared" and page.table.rowCount() == 12
    page.table.selectRow(1)
    assert "doesn't follow links" in page._view.why.text.text()


def test_a_stopped_check_counts_all_it_found(qtbot: Any) -> None:
    service = Service(
        [finding(i, rf"D:\Music\A {i // 10}\B\{i:04} Song.mp3") for i in range(1_390)]
    )
    service.stop_at = 1_390
    page, _answer, _specs = opened(qtbot, service)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert page.headline_label.text() == "1,390 found so far"
    assert len(page.rows) == 1_000


def test_a_song_in_two_backups_is_one_song_with_a_choice(qtbot: Any, monkeypatch: Any) -> None:
    song = finding(0, rf"{FERRIES}\01 Slipway.mp3")
    folders = [rf"{root}\Music\Coral Static\Night Ferries" for root in ("E:\\Mirror", "F:\\Copy")]
    song["copies"] = [{"mirror_path": rf"{f}\01 Slipway.mp3", "mirror_size": 900} for f in folders]
    page, answer, _specs = opened(qtbot, Service([song]))
    audit(qtbot, page, 1)
    assert page.headline_label.text() == "1 file is missing that your backup still has"
    (card,) = answer.album_cards
    assert shown_texts(card)[1] == (
        "1 only in the backup: copy it yourself from one of your backup copies"
    )
    went: list[str] = []
    monkeypatch.setattr(answer, "_open_folder", went.append)
    card.findChild(QPushButton, "backupAlbumFolder").click()
    assert not went and [action.text() for action in answer.folder_menu.actions()] == folders
    answer.folder_menu.actions()[1].trigger()
    assert went == [folders[1]]
    answer.folder_menu.hide()
    answer.files_button.click()
    page.table.selectRow(0)
    facts = [label.text() for label in page._view.why.findChildren(QLabel)]
    assert facts.count("Backup copy") == 2
    assert all(rf"{folder}\01 Slipway.mp3" in facts for folder in folders)


# A restore tells the whole truth ------------------------------------------------------------------


def _songs(count: int) -> list[dict[str, Any]]:
    return [finding(i, rf"{HARBOR}\{i:02} Song.mp3", back=True) for i in range(count)]


def test_ticked_files_that_stay_out_are_named_before_and_after(qtbot: Any) -> None:
    service = Service(_songs(3))
    service.stays = {rf"{HARBOR}\01 Song.mp3": "The managed-recovery copy is missing."}
    page, _answer, specs = opened(qtbot, service)
    audit(qtbot, page, 3)
    apply(qtbot, page)
    idle(qtbot, page, lambda: len(page.rows) == 1)
    assert specs[0].problems == (
        "01 Song.mp3 is not restored. The managed-recovery copy is missing.",
    )
    assert service.restores[0]["retry_refused"] is True
    (row,) = page.rows
    assert not page.checked_rows() and "recovery copy is missing" in page._unticked[row.key]


def test_a_restore_that_stops_says_what_it_never_tried(qtbot: Any) -> None:
    service = Service(_songs(6))
    service.refused = [
        {
            "path": rf"{HARBOR}\01 Song.mp3",
            "message": "[Errno 28] No space left on device: 'D:\\\\Music\\\\x'",
        }
    ]
    service.stop_after = 2
    page, _answer, _specs = opened(qtbot, service)
    audit(qtbot, page, 6)
    apply(qtbot, page)
    idle(qtbot, page, lambda: len(page.rows) == 5)
    text = page.message_label.text()
    assert "01 Song.mp3: The drive is full." in text and "Errno" not in text
    assert "4 files were not tried" in text and "choose Restore to go on" in text
    assert "changed since" not in text
    # The failed file has its reason and no tick; the others only need one more click.
    assert [row.key.rpartition("\\")[2] for row in page.checked_rows()] == [
        f"0{number} Song.mp3" for number in range(2, 6)
    ]
    assert page.apply_button.text() == "Restore 4 files…" and page.apply_button.isEnabled()
    service.stop_after, service.refused = None, []
    apply(qtbot, page)
    idle(qtbot, page, lambda: len(page.rows) == 1)
    assert len(service.back) == 5


def test_a_restore_can_be_stopped_from_the_page(qtbot: Any) -> None:
    service = Service(_songs(4))
    page, _answer, _specs = opened(qtbot, service)
    audit(qtbot, page, 4)
    real = service.execute_recovery_restore
    asked = iter([False, False])
    service.execute_recovery_restore = lambda **options: real(  # type: ignore[method-assign]
        **{**options, "is_cancelled": lambda: next(asked, True)}
    )
    assert callable(page.adapter.apply_with_stop)
    apply(qtbot, page)
    idle(qtbot, page, lambda: len(page.rows) == 2)
    assert "2 files were not restored yet and are still ticked." in page.message_label.text()
    assert len(page.checked_rows()) == 2 and page.undo_button.isEnabled()


@pytest.mark.parametrize(
    "message, said",
    [
        ("[Errno 28] No space left on device", "The drive is full."),
        ("[WinError 112] There is not enough space on the disk: 'D:\\x'", "The drive is full."),
        (
            "[WinError 32] The process cannot access the file",
            "BeatNeat may not write there, or another program uses the file.",
        ),
        ("[Errno 5] Input/output error: 'D:\\x'", "Input/output error."),
        (
            "Undo refused because the original file path is now occupied.",
            "The original file path is now occupied.",
        ),
        ("", "BeatNeat doesn't know why."),
    ],
)
def test_a_reason_has_no_codes(message: str, said: str) -> None:
    assert plain_reason(message).startswith(said)


def test_the_question_names_everything_a_restore_changes(qtbot: Any) -> None:
    service = Service(_songs(1))
    service.plan_extra = {
        rf"{HARBOR}\00 Song.mp3": {
            "kept_path": r"D:\Music\Main\Song.mp3",
            "gives_back_tags": True,
            "gives_back_ratings": True,
            "playlist_edits": [
                {
                    "original": {"identity": {"path": r"D:\Music\Evening.m3u8"}},
                    "entries": [{"line": 4, "before": "Glass/00.mp3", "after": "Main/Song.mp3"}],
                }
            ],
        }
    }
    page, _answer, specs = opened(qtbot, service, confirm=lambda _spec: False)
    audit(qtbot, page, 1)
    page.apply_button.click()
    idle(qtbot, page, lambda: bool(specs))
    rows = [(row.track, row.field, row.before, row.after) for row in specs[0].rows]
    assert "00 Song.mp3" in specs[0].scope and specs[0].can_undo
    for path in (rf"{HARBOR}\00 Song.mp3", r"D:\Music\Evening.m3u8", r"D:\Music\Main\Song.mp3"):
        assert path in specs[0].extra_details
    assert ("Evening.m3u8", "Playlist line 4", "Main/Song.mp3", "Glass/00.mp3") in rows
    kept = [row[3] for row in rows if row[0] == "Song.mp3"]
    assert kept == ["Gives back the rating, plays and Plex tags", "Gives back the tags"]
    assert "Tags" not in specs[0].unchanged


def test_selected_comparison_clears_its_answer_on_switching_scope(qtbot, monkeypatch):
    from beatneat.ui.selection_tools import for_tracks

    service = Service(listed=1)
    original = service.backup_compare_audit

    def audit(**options):
        return {**original(**options), "selected_count": 1}

    monkeypatch.setattr(service, "backup_compare_audit", audit)
    paths = (Path("Album/Song.mp3"),)
    adapter = for_tracks(BackupCompareTool(), paths)
    page, _ = open_page(qtbot, service, adapter)
    page.set_filter_values({"target": "selected"})
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audited_at is not None)
    assert not page.checked_whole and service.asked[0]["paths"] == paths
    assert "No differences found for the selected files." in shown_texts(page)
    page.set_filter_values({"target": "all"})
    assert page._audit_summary is None
    assert "No differences found for the selected files." not in shown_texts(page)


def test_missing_selected_copy_names_the_unchecked_file():
    from beatneat.ui.backup_compare_answer import unread_words

    finding = {"problem": "no_copy", "unread_path": "song.flac"}
    assert unread_words(finding) == "No backup copy found for song.flac."
