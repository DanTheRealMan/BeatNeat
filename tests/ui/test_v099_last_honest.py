"""0.9.9: the last places that said "all is well" of what nobody had looked at. Synthetic songs.

* An update of Sync to Plex is no check of the Library, so the check-up never lists it as clear.
* After an update the page still names what its comparison left open: a folder that needs a scan
  first, a track that nobody compared, and the changes without a tick.
* Home's "No unreadable files found" waits until every file was read."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args
from uuid import uuid4

import pytest
from tests.ui import test_v099d_plex_sync as sync
from tests.ui.test_v0859_home_quality import _panel
from tests.ui.test_v099_honest_d import (
    _READ,
    Library,
    _away,
    _folder_not_scanned,
    _gap,
    _gone,
    _nothing,
    _unreadable,
)
from tests.ui.test_v099c_library_checkup import _Page
from tests.unit.application.test_v0743_folder_art import write_track

from beatneat.application.library_checkup import (
    read_checkup_audits,
    read_checkup_summary,
    run_checkup,
)
from beatneat.application.library_checkup_sources import _last_plex_sync
from beatneat.application.tool_states import ToolAuditRecord, ToolState, read_tool_states
from beatneat.application.unreadable_files import HealthFingerprints, health_fingerprint_failures
from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.library_checkup_repository import CheckupRecord, CheckupRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore, WorkflowEventType
from beatneat.domain.unreadable_audio import UNREADABLE_KINDS
from beatneat.ui import review_messages as msg
from beatneat.ui.plex_sync_rows import left_of_comparison, sync_review
from beatneat.ui.tool_words import open_words

opened = sync.opened


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        yield service


# The check-up -------------------------------------------------------------------------------------


def _ended(service: AutomationService, kind: WorkflowEventType, *, minutes: int = 0) -> None:
    """An update of Sync to Plex that ended so many minutes ago."""

    said = {"COMPLETED": "Plex accepted 0 root scans. 1 request to Plex failed."}
    WorkflowActivityEventStore(service.session_factory).append(
        operation_kind="plex_sync",
        event_type=kind,
        source_path="2 Plex library tracks",
        message=said.get(kind, "Confirmed targeted Plex synchronization ended."),
        operation_id=uuid4().hex,
        occurred_at=datetime.now(UTC) - timedelta(minutes=minutes),
    )


def _checkup(service: AutomationService) -> tuple[ToolAuditRecord | None, ToolState]:
    """What a check-up keeps about Sync to Plex, and its row in Tools."""

    run_checkup(service.session_factory, settings=service._settings())
    with service.session_factory() as session:
        kept = read_checkup_audits(session).get("plex_sync")
    return kept, read_tool_states(service.session_factory)["plex_sync"]


@pytest.mark.parametrize("last", ["COMPLETED", "CANCELLED", "BLOCKED", "STARTED"])
def test_an_update_that_did_not_fail_is_no_check_of_the_library(
    qtbot: Any, service: AutomationService, last: WorkflowEventType
) -> None:
    assert last in get_args(WorkflowEventType)
    service.update_settings({"plex_enabled": True})
    _ended(service, "COMPLETED", minutes=5)
    if last != "COMPLETED":
        _ended(service, last)

    kept, row = _checkup(service)

    assert kept is None and row.audit is None, "the older update does not speak for it either"
    words = {"COMPLETED": "Last update", "STARTED": "Last run"}.get(last, "Stopped")
    assert row.text.startswith(words)
    view = _Page(qtbot)
    states = read_tool_states(service.session_factory)
    view.page.show_results(states, plex_enabled=True)
    assert "plex_sync" not in view.page._all_clear
    summary = read_checkup_summary(service.session_factory, service._settings())
    assert not summary.clear


def test_a_failed_update_is_a_finding_until_the_next_one(service: AutomationService) -> None:
    service.update_settings({"plex_enabled": True})
    _ended(service, "FAILED", minutes=5)
    kept, row = _checkup(service)
    assert kept is not None and kept.found == 1 and row.state == "failed"

    _ended(service, "COMPLETED")
    kept, row = _checkup(service)
    assert kept is None and row.text.startswith("Last update")


def test_what_an_older_version_saved_of_an_update_is_no_clean_check(
    service: AutomationService,
) -> None:
    clean = ToolAuditRecord(datetime.now(UTC), 0, "The last saved Plex sync completed.")
    with service.session_factory.begin() as session:
        CheckupRepository(session).save("plex_sync", CheckupRecord(1, clean))
    with service.session_factory() as session:
        assert "plex_sync" in CheckupRepository(session).load(("plex_sync",))
        assert "plex_sync" not in read_checkup_audits(session)
    assert _last_plex_sync(service.session_factory) is None


# After an update ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("way", "tone", "said", "heading"),
    [
        (_nothing, "ok", "", msg.PLEX_SYNC_DONE_CLEAR()),
        (_gone, "ok", msg.TAGS_GONE(n=1), msg.PLEX_SYNC_DONE_CLEAR()),
        (_away, "neutral", msg.PLEX_SYNC_AWAY_N(n=1), msg.PLEX_SYNC_AWAY_N(n=1)),
        (
            _folder_not_scanned,
            "neutral",
            msg.PLEX_SYNC_UNSCANNED_N(n=1),
            msg.PLEX_SYNC_UNSCANNED_N(n=1),
        ),
        (_unreadable, "neutral", msg.PLEX_SYNC_DONE_UNREAD(n=1), msg.PLEX_SYNC_DONE_LIST(n=1)),
    ],
)
def test_an_update_of_folders_names_what_they_left_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: Any,
    way: Callable[[Library], None],
    tone: str,
    said: str,
    heading: str,
) -> None:
    library = Library(tmp_path, monkeypatch)
    try:
        first = next(
            track for track in library.plex.tracks.values() if track is not library.plex_track()
        )
        first["title"] = "Old"
        way(library)
        preview = library.compare("folders")
        result = library.service.execute_plex_folder_sync(
            [library.root], confirmation_id=preview["confirmation_id"]
        )
    finally:
        library.service.close()
        invalidate_album_catalog_cache()

    assert result["not_compared"] == preview["not_compared"], "the update carries the same gaps"
    page, _controller = sync._page(qtbot)
    page.show_comparison(sync_review(preview))
    page.table.rows.tick_all(True)
    page.begin("execute")
    page.show_result("Finished", verified=True, ending="done", result=result)
    told = page.outcome.message_label.text()
    assert page.outcome.tone == tone and said in told
    assert page.summary.headline_label.text() == heading
    # A folder, or a file that is gone, is no track that could not be read back.
    assert (msg.PLEX_SYNC_DONE_UNREAD(n=1) in told) == (way is _unreadable)
    assert page.table.model().rowCount() == (2 if way is _unreadable else 1)
    # 0.9.10: the row names the change that was sent and checked, here the title.
    assert sum(row.kind == "sent" for row in page.review.rows) == 1


def test_the_status_line_names_a_folder_to_scan_first(
    opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    execute = opened.plex.execute_plex_sync

    def update(paths: list[Path], **options: Any) -> dict[str, Any]:
        gap = _gap("folder", "not_scanned", "Some folder")
        return execute(paths, **options) | {"not_compared": [gap]}

    monkeypatch.setattr(opened.plex, "execute_plex_sync", update)
    sync._update(opened)
    line = opened.window.status_label.text()
    assert line.endswith(f" · {msg.PLEX_SYNC_UNSCANNED_N(n=1)}")
    assert "could not be read back" not in line


def test_nothing_needs_you_waits_for_the_changes_without_a_tick(opened: Any) -> None:
    opened.plex.verify = True
    sync._untick(opened.page, 0)
    sync._update(opened)

    assert [paths for paths, _id in opened.plex.sent] == [["Cinder", "Pier"]]
    left = msg.PLEX_SYNC_UNSENT_N(n=1)
    assert left in opened.page.outcome.message_label.text()
    assert opened.page.outcome.tone == "neutral"
    assert opened.page.summary.headline_label.text() == msg.PLEX_SYNC_DONE_LIST(n=1)
    assert opened.page._empty_text() == left
    assert sum(row.kind != "sent" for row in opened.page.review.rows) == 1


def test_nothing_needs_you_waits_for_a_track_that_nobody_compared(opened: Any) -> None:
    before = sync_review(
        sync._result(sync._LANTERN, sync._item("Pier"))
        | {"not_compared": [_gap("tags", "unreadable", "Pier")]}
    )
    page = opened.page
    page.show_comparison(before)
    page.table.rows.tick_all(True)
    page.begin("execute")
    result = {"track_count": 1, "attention_count": 0, "failed_count": 0}
    # The song that was sent was read back; the one that nobody compared was not.
    sent = result | {"verification": {"items": _READ[:1]}}
    page.show_result("Finished", verified=True, ending="done", result=sent)

    left = msg.PLEX_SYNC_NOT_COMPARED_N(n=1)
    assert left in page.outcome.message_label.text() and page.outcome.tone == "neutral"
    assert page.summary.headline_label.text() == left
    # Read back now, it is no longer open.
    read = result | {"verification": {"items": _READ}}
    assert left_of_comparison(read, before, {0}) == ("", False)


# Home: Readable files -----------------------------------------------------------------------------


def _songs(service: AutomationService, folder: Path, count: int = 5) -> list[Path]:
    paths = [
        write_track(folder / f"0{n} Tide.mp3", album="Glass Orchard", artist="Mara Quill")
        for n in range(count)
    ]
    service.scan(roots=[folder])
    for path in paths:
        _set(service, path, fingerprint_state="ready")
    return paths


def _set(service: AutomationService, path: Path, **values: Any) -> None:
    with service.session_factory.begin() as session:
        rows = session.query(InventoryRecordModel).filter_by(normalized_path=normalize_path(path))
        assert rows.update(values) == 1


def _facts(service: AutomationService) -> HealthFingerprints:
    return health_fingerprint_failures(service.session_factory, service._settings())


_KIND = sorted(UNREADABLE_KINDS)[0]
_STATES: list[tuple[dict[str, Any], tuple[int, int, int]]] = [
    # what is known of the last song: files that can't be read, not read yet, never tried
    ({}, (0, 0, 0)),
    ({"fingerprint_state": "too_short"}, (0, 0, 0)),
    ({"fingerprint_state": "not_started"}, (0, 0, 1)),
    ({"fingerprint_state": "queued"}, (0, 0, 1)),
    ({"fingerprint_state": "blocked"}, (0, 1, 0)),
    ({"fingerprint_state": "failed"}, (0, 1, 0)),
    ({"fingerprint_state": "failed", "fingerprint_failure_kind": _KIND}, (1, 0, 0)),
    ({"status": "error", "error_message": "The file could not be read."}, (0, 1, 0)),
    ({"status": "missing"}, (0, 1, 0)),
    ({"fingerprint_state": "not_started", "status": "unavailable", "error_message": "x"}, (0,) * 3),
]


@pytest.mark.parametrize(("known", "expected"), _STATES)
def test_home_counts_the_files_whose_audio_nobody_read(
    service: AutomationService, tmp_path: Path, known: dict[str, Any], expected: tuple[int, ...]
) -> None:
    last = _songs(service, tmp_path / "Music")[-1]
    if known:
        _set(service, last, **known)
    facts = _facts(service)
    assert (facts.unreadable, facts.unread, facts.never) == expected
    assert sum(facts.by_kind.values()) == facts.unreadable


def test_home_says_none_only_when_every_file_was_read(qtbot: Any) -> None:
    panel = _panel(qtbot)
    quality = panel.quality
    chip = quality.chips["unreadable"]
    name = chip.spec.healthy
    panel.set_fingerprint_facts(HealthFingerprints(unread=2, never=3))
    left = open_words(2, 0, 3)
    assert "5" in left and quality._items["unreadable"].state == "unknown"
    assert (chip.text(), chip.glyph) == (f"{name} · {left}", "○")
    assert msg.HOME_NO_UNREADABLE() not in chip.toolTip()
    assert f"{msg.TOOLS_LIST_FOUND_SO_FAR()} · {left}" in chip.toolTip()

    # Beside files that can't be read, the rest is still named.
    panel.set_fingerprint_facts(HealthFingerprints(unreadable=1, by_kind={"not_audio": 1}, never=3))
    item = quality._items["unreadable"]
    assert (item.state, item.count) == ("damaged", 1)
    assert item.detail.endswith(f" · {open_words(0, 0, 3)}")

    panel.set_fingerprint_facts(HealthFingerprints())
    assert (chip.text(), chip.glyph) == (name, "✓")
    assert msg.HOME_NO_UNREADABLE() in chip.toolTip()
