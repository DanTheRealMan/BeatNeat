"""0.8.64: Library > More opens the MP4 container repair on its Tools page, and Review's rail
counts the files an older version of the audio check checked apart from damaged ones.

The MP4 container repair (0.8.63) was on Tools > Audio files only. Library > More now has a
"Repair MP4 containers…" entry that opens that same Tools page with the selection; there is no
second implementation. Synthetic files and names only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel, QListWidget, QPushButton
from sqlalchemy import update
from tests.ui.test_uat_workflow import _accept_confirmations, _select_and_approve
from tests.ui.test_v0861_repair_on_apply_ui import _idle, _sandbox, _window
from tests.unit.automation.test_v0864_outdated_findings import (
    CODES,
    OLDER,
    TRIM,
    _mp3,
    _service,
    _track,
)

from beatneat.application import audio_integrity
from beatneat.application.review_facets import FACETS
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.repair_files_tool import KINDS, SELECTED, RepairFilesTool
from beatneat.ui.review_rail import ReviewFiltersRail
from beatneat.ui.write_cover_page import ReviewedCover, _audited_track, cover_review_row


def _library_file(factory: Any, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00\x00\x00\x20ftypM4A " + bytes(64))
    stat_result = path.stat()
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=stat_result.st_size,
            modified_time_ns=stat_result.st_mtime_ns,
            status="ok",
        )
    return path


def test_library_more_opens_the_tools_mp4_container_repair(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = _library_file(factory, tmp_path / "Music" / "Synthetic Band - Stale Size.m4a")
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.LIBRARY)

    button = window.findChild(QPushButton, "repairMp4ContainersButton")
    assert button is not None
    assert button.text() == "Repair MP4 containers…"
    assert button.property("writeAction")  # it opens a repair that changes files
    groups = dict(window.library_workspace.selection_actions.groups)
    assert button in groups["Check and repair files"]
    # Enabled with the other lossless repairs (a selection of at most 256 files, no job).
    flac = window.library_page.repair_flac_button
    assert button.isEnabled() == flac.isEnabled()

    table = window.library_page.inventory_table
    row = next(
        index
        for index in range(window.inventory_model.rowCount())
        if window.inventory_model.record_at(index).path == song
    )
    table.selectRow(row)
    qtbot.waitUntil(button.isEnabled, timeout=10_000)
    assert flac.isEnabled()
    menu = window.library_workspace.selection_actions.more_menu
    menu.aboutToShow.emit()
    action = menu.findChild(QAction, "repairMp4ContainersButtonMenuAction")
    assert action is not None
    assert action.isEnabled()
    action.trigger()

    # 0.9.10: Repair files, for the selection and this one repair.
    assert window.navigation.currentRow() == Workspace.TOOLS
    page = window.tools_workspace.run_page
    assert isinstance(page.adapter, RepairFilesTool)
    assert page.adapter.key == "repair_files"
    query = page.query()
    assert query["scope"] == SELECTED
    assert [kind for kind in KINDS if query[kind] is True] == ["mp4_container"]
    assert song.read_bytes() == b"\x00\x00\x00\x20ftypM4A " + bytes(64)  # opening changes nothing
    # Back returns to Library.
    assert page.back_button.text() == "Back to Library"
    page.back_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY
    window.close()


def test_reviews_rail_has_the_outdated_entry_apart_from_damaged(qtbot: Any) -> None:
    rail = ReviewFiltersRail()
    qtbot.addWidget(rail)
    entry = rail.entries["issue:outdated"]
    assert entry.name.text() == FACETS["issue:outdated"].label == "Checked by an older version"
    assert "Integrity check" in entry.toolTip()
    # Shown only while a proposal has it, with its own count.
    rail.set_counts({"issue:outdated": 2, "issue:damaged": 1}, {"issue:outdated": 2})
    assert not entry.isHidden()
    assert entry.count.text() == "2"
    assert rail.entries["issue:damaged"].count.text() == "1"
    rail.set_counts({"issue:outdated": 0}, {"issue:outdated": 0})
    assert not entry.isHidden()  # 0.9.11: nothing moves while the person works
    rail.open_again()
    assert entry.isHidden()


def _cover_row(
    tmp_path: Path, *, version: str, findings: list[dict[str, str]], partial: int
) -> Any:
    """Write a cover's review row of one track (the audit's facts, then a chosen cover)."""

    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Page.mp3",
            _mp3(partial=partial),
            findings=findings,
            version=version,
            state="fail" if findings else "pass",
        )
        before = song.read_bytes()
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(song)
        facts = _audited_track(song, record, None, service._settings(), exact=True)
        assert song.read_bytes() == before
    finally:
        service.close()
    cover = ReviewedCover({}, (1200, 1200), "new", b"", "A selected cover")
    return cover_review_row(facts, cover, keep_larger=True, skip_identical=True)


@pytest.mark.parametrize(
    ("version", "findings", "partial", "trims"),
    [
        (AUDIT_VERSION, TRIM, 150, True),  # current
        (OLDER, TRIM, 150, True),  # outdated, still cut short today
        (OLDER, TRIM, 0, False),  # outdated, whole today
        (AUDIT_VERSION, [], 0, False),  # no finding
    ],
)
def test_write_a_cover_says_trimmed_first_only_on_todays_verdict(
    tmp_path: Path, version: str, findings: list[dict[str, str]], partial: int, trims: bool
) -> None:
    row = _cover_row(tmp_path, version=version, findings=findings, partial=partial)
    assert row.selectable
    assert ("Trimmed first" in row.cells[-1]) is trims
    assert ("is trimmed first" in row.why) is trims


def test_write_a_cover_leaves_out_a_track_it_cannot_check_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audio_integrity, "judge_in_memory", lambda _record, **_kwargs: None)
    row = _cover_row(tmp_path, version=OLDER, findings=TRIM, partial=150)
    # Left out on its own, with the reason; the album's other tracks keep their rows.
    assert not row.selectable and not row.needs_choice
    assert row.cells[-1] == "Check again first"
    assert "older version" in row.why and "Integrity check" in row.why
    assert not any(code in row.why for code in CODES)


# -- Review's Apply on the desktop (T1010) --------------------------------------------------------


def _outdate(factory: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every saved finding is an older audit's, and today's audit cannot check the files again."""

    with factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(audio_integrity_version=OLDER))
    monkeypatch.setattr(audio_integrity, "judge_in_memory", lambda _record, **_kwargs: None)


def test_the_single_apply_says_check_again_first_before_any_confirmation(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, original = _sandbox(tmp_path, "ui-unknown", "truncated_final_frame")
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        MainWindow,
        "_show_operation_warning",
        lambda _self, title, message: warnings.append((title, message)),
    )
    window = _window(qtbot, seeded)
    _select_and_approve(window)
    confirmations.clear()
    _outdate(window._session_factory, monkeypatch)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None
    apply_button.click()
    _idle(qtbot, window)
    status = window.findChild(QLabel, "reviewActionStatus")
    assert status is not None
    assert status.text() == "Apply skipped: check again first · nothing changed"
    assert warnings and warnings[0][0] == "Check again first"
    assert "older version" in warnings[0][1] and "Integrity check" in warnings[0][1]
    assert confirmations == []
    assert seeded.source_path.read_bytes() == original


def test_a_verdict_that_becomes_unknown_while_confirming_stops_the_repair(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The desktop runs the plan its confirmation showed."""

    seeded, original = _sandbox(tmp_path, "ui-held", "truncated_final_frame")

    class Confirmed(list[str]):
        def append(self, text: str) -> None:
            super().append(text)
            if "Repair first" in text:
                _outdate(window._session_factory, monkeypatch)

    confirmations = Confirmed()
    _accept_confirmations(monkeypatch, confirmations)
    window = _window(qtbot, seeded)
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None
    apply_button.click()
    _idle(qtbot, window)
    assert any("Repair first" in text for text in confirmations)
    assert seeded.source_path.read_bytes() == original
    status = window.findChild(QLabel, "reviewActionStatus")
    assert status is not None and "repaired" not in status.text()
    # Why, in words: never an internal reason or a finding code.
    banner = window.banners.banner("problem:Apply stopped")
    assert banner is not None and "check again first" in banner.text().casefold()
    assert not any(code in banner.text() for code in (*CODES, "damaged_source"))
