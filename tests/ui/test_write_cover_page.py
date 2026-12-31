"""Write a cover reviews tracked pictures before sending a confirmed write."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget
from tests.unit.automation.test_v0770_cover_only_writes import _DEEZER_URL, _add_track, _png, seeded

from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.providers.artwork import validate_artwork_bytes
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_catalog import ADAPTERS
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec
from beatneat.ui.write_cover_cards import CoverCards
from beatneat.ui.write_cover_page import (
    AuditedCover,
    ReviewedCover,
    WriteCoverTool,
    cover_review_row,
)

__all__ = ["seeded"]


def test_unreadable_cover_is_named_in_the_confirmation() -> None:
    from beatneat.ui.cover_only_dialog import cover_write_spec

    preview = {
        "cohort_paths": ["ready.mp3"],
        "skipped_covers": [
            {"path": "empty.mp3", "reason": "unreadable", "message": "The file is empty."}
        ],
    }
    assert any(
        "empty.mp3" in item and "is empty" in item for item in cover_write_spec(preview).problems
    )


@pytest.mark.parametrize("include_good", [False, True])
def test_preview_keeps_reasons_for_an_album_with_no_writable_songs(
    include_good: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    service = Mock()
    bad = AuditedCover(Path("empty.mp3"), "Empty", "Empty", "empty")
    good = AuditedCover(Path("ready.mp3"), "Ready", "Ready", "ready")
    tool = WriteCoverTool(UserSettings(), lambda: service)
    facts = (bad, good) if include_good else (bad,)
    for track in facts:
        tool._facts[normalize_path(track.path)] = track
        cover = ReviewedCover({}, (640, 640), "reviewed", b"", "Cover", anchor=track.path)
        tool.assign(track.group, cover, shared=False)
    service.preview_cover_only.side_effect = [
        {
            "confirmation_id": None,
            "cohort_paths": [],
            "payload_sha256": "reviewed",
            "skipped_covers": [
                {"path": str(bad.path), "reason": "unreadable", "message": "The file is empty."}
            ],
        },
        {
            "confirmation_id": "approved",
            "cohort_paths": [str(good.path)],
            "cohort_count": 1,
            "payload_sha256": "reviewed",
        },
    ]
    monkeypatch.setattr(tool, "_as_shown", lambda rows: (list(rows), {}))  # no file is read
    outcome = tool.preview(service, tool._review_rows(facts, shared=False))
    assert outcome.count == int(include_good)
    messages = outcome.spec.problems if include_good else outcome.lines
    assert any("empty.mp3" in item and "is empty" in item for item in messages)


def test_mixed_cover_selection_lists_bad_songs_and_offers_a_tagless_one(seeded, tmp_path):
    from contextlib import closing

    from tests.unit.audio.test_v0867_untagged_cover import FRAME

    empty = seeded.values_track
    untagged = seeded.source_path
    invalid = _add_track(seeded, "bad.mp3", album="Album", album_artist="Artist", title="Bad")
    untagged.write_bytes(FRAME * 200)
    empty.write_bytes(b"")
    invalid.write_bytes(b"ID3\x08\x00\x00" + bytes(30))
    missing = tmp_path / "unscanned.mp3"
    paths = (empty, invalid, missing, untagged)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        tool = WriteCoverTool(service._settings(), lambda: service, paths=paths)
        result = tool.audit(service, lambda *_: None, lambda: False)
        rows = {row.payload.path: row for row in result.rows}
        assert set(rows) == set(paths)
        assert "empty" in rows[empty].why
        assert "read" in rows[invalid].why and "scan" in rows[missing].why.lower()
        assert all(not rows[path].selectable and not rows[path].needs_choice for path in paths[:3])
        assert rows[untagged].needs_choice and not rows[untagged].payload.problem
        assert rows[untagged].cells[2] == "No cover"
        assert rows[missing].cells[2] == "Not checked"
        assert result.display_summary()[1] == "Checked 1 of 4 tracks for front covers"


def test_a_larger_cover_is_unchecked_and_a_policy_lock_cannot_be_ticked() -> None:
    track = AuditedCover(
        path=Path("Track.mp3"),
        title="Track",
        album="Example",
        group="Example",
        cover_size=(2000, 1500),
        cover_digest="current",
    )
    reviewed = ReviewedCover({}, (1200, 1200), "new", b"", "A selected cover")
    unticked = cover_review_row(track, reviewed, keep_larger=True, skip_identical=True)
    assert unticked.selectable and unticked.needs_choice
    # Its own size stands beside the track; the reason names the new one.
    assert "larger than the new 1,200" in unticked.why and "Tick it" in unticked.why

    protected = cover_review_row(
        track, reviewed, keep_larger=False, skip_identical=False, policy="never_change"
    )
    assert not protected.selectable
    assert "Never change" in protected.why


def test_an_exact_current_picture_is_up_to_date_and_a_trim_is_explained() -> None:
    track = AuditedCover(
        path=Path("Track.mp3"),
        title="Track",
        album="Example",
        group="Example",
        cover_size=(1000, 1000),
        cover_digest="current",
        trim=True,
    )
    same = ReviewedCover({}, (1000, 1000), "current", b"", "A selected cover")
    unchanged = cover_review_row(track, same, keep_larger=True, skip_identical=True)
    assert not unchanged.selectable and "Up to date" in unchanged.cells
    changed = cover_review_row(
        track,
        ReviewedCover({}, (1200, 1200), "new", b"", "A selected cover"),
        keep_larger=True,
        skip_identical=True,
    )
    assert changed.selectable and "Trimmed first" in changed.cells[-1]
    assert "Undo restores" in changed.why


def test_the_200_track_review_keeps_each_unreviewed_album_unticked() -> None:
    tool = WriteCoverTool(UserSettings(), lambda: pytest.fail("The review already has its facts."))
    facts = [
        AuditedCover(
            path=Path(f"Album {index % 15}/Track {index}.mp3"),
            title=f"Track {index}",
            album=f"Album {index % 15}",
            group=f"album-{index % 15}",
        )
        for index in range(200)
    ]
    cover = ReviewedCover({}, (850, 850), "reviewed", b"", "New cover")
    for index in range(13):
        tool.assign(f"album-{index}", cover, shared=False)
    rows = tool._review_rows(facts, shared=False)
    waiting = {row.payload.group for row in rows if row.needs_choice}
    assert waiting == {"album-13", "album-14"}
    assert not any(row.selectable for row in rows if row.payload.group in waiting)
    tool.assign("album-0", cover, shared=True)
    assert all(row.selectable for row in tool._review_rows(facts, shared=True))
    assert {
        row.payload.group for row in tool._review_rows(facts, shared=False) if row.needs_choice
    } == waiting


@pytest.mark.parametrize("width", [640, 1366, 1920])
def test_the_track_list_gives_each_reason_at_every_width(qtbot: Any, width: int) -> None:
    tool = WriteCoverTool(UserSettings(), lambda: pytest.fail("The review already has its facts."))
    cover = ReviewedCover({}, (1200, 1200), "reviewed", b"", "New cover")
    current = AuditedCover(
        Path("Album/First.mp3"), "First track", "Album", "album", (2000, 1500), "first"
    )
    protected = AuditedCover(Path("Album/Second.mp3"), "Second track", "Album", "album")
    larger = cover_review_row(current, cover, keep_larger=True, skip_identical=True)
    locked = cover_review_row(
        protected, cover, keep_larger=True, skip_identical=True, policy="never_change"
    )
    tool.assign("album", cover, shared=False)
    # A service that can do nothing: a page only asks it whether the backups allow an Undo.
    page = ToolRunPage(object)
    qtbot.addWidget(page)
    page.resize(width, 768)
    page.open_tool(tool, last_audit=None)
    page.show()
    page.update_review_rows((larger, locked))
    panel = page.picture_panel
    assert isinstance(panel, CoverCards)
    card = panel.cards["album"]
    card.show_tracks.click()
    qtbot.waitUntil(card.tracks.isVisible)
    for index, row in enumerate((larger, locked)):
        item = card.tracks.item(index)
        assert row.why in item.text() and row.why == item.toolTip()
        assert row.why in item.data(Qt.ItemDataRole.AccessibleTextRole)
    assert card.width() <= page.width()
    original = panel.boxes["folder_original"]
    assert original.width() <= page.width()
    assert original.height() >= original.heightForWidth(original.width())
    page.open_tool(ADAPTERS["credits"], last_audit=None)
    assert page.table.isVisible() and page.picture_panel is None


def test_one_reviewed_cover_per_album_writes_once_and_undoes(
    qtbot: Any, seeded: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_track = seeded.values_track
    new_track = _add_track(
        seeded,
        "New Album Song.mp3",
        album="New Album",
        album_artist="Another Artist",
        title="New Album Song",
    )
    before = {track: track.read_bytes() for track in (old_track, new_track)}
    images = (tmp_path / "first.png", tmp_path / "second.png")
    images[0].write_bytes(_png("navy", size=640))
    images[1].write_bytes(_png("tomato", size=640))
    service = AutomationService.open(seeded.app_paths)
    store = service._reviewed_cover_store()
    assert store is not None
    saved = store.put(
        validate_artwork_bytes(
            url=_DEEZER_URL, content_type="image/png", data=images[1].read_bytes()
        ),
        provider_key="deezer",
        source_url=_DEEZER_URL,
    )
    specs = []
    entered = Event()
    release = Event()
    stop_set = Event()
    execute = service._execute_confirmed_artwork_plan
    # 0.8.61: Pause keeps the run for Continue (it was Stop's job before).
    stop = service.pause_operation_run

    def hold_first(plan: Any, **options: Any) -> dict[str, Any]:
        if not entered.is_set():
            entered.set()
            assert release.wait(10)
        return execute(plan, **options)

    def notice_stop(run_id: str) -> dict[str, Any]:
        result = stop(run_id)
        stop_set.set()
        return result

    monkeypatch.setattr(service, "_execute_confirmed_artwork_plan", hold_first)
    monkeypatch.setattr(service, "pause_operation_run", notice_stop)

    def confirm(_parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        specs.append(spec)
        return True

    page = ToolRunPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.resize(1366, 768)
    page.show()
    try:
        tool = WriteCoverTool(service._settings(), lambda: service, paths=(old_track, new_track))
        page.open_tool(tool, last_audit=None)
        page.audit()
        qtbot.waitUntil(lambda: not page.busy)
        assert not page.checked_rows()
        assert {row.cells[0] for row in page.rows} == {"Former Album", "New Album"}
        page.setStyleSheet(stylesheet_for_theme("light"))
        panel = page.picture_panel
        assert isinstance(panel, CoverCards)
        assert len(panel.cards) == 2
        for track, image in zip((old_track, new_track), images, strict=True):
            row = next(row for row in page.rows if row.key == normalize_path(track))
            card = panel.cards[row.payload.group]
            QApplication.processEvents()  # Qt shows a new card in its next pass
            if card.sources is None or card.sources.isHidden():
                card.choose.setFocus()
                qtbot.keyClick(card.choose, Qt.Key.Key_Space)
            sources = card.sources
            assert sources is not None
            if track == old_track:
                sources.show_source("file")
                sources.picker.set_file(str(image))
                qtbot.keyClick(sources.use, Qt.Key.Key_Space)
            else:
                sources.show_source("store")
                gallery = sources.picker.saved_list
                qtbot.waitUntil(lambda gallery=gallery: gallery.count() > 0)
                index = next(
                    index
                    for index in range(gallery.count())
                    if gallery.item(index).data(Qt.ItemDataRole.UserRole) == saved.sha256
                )
                assert not gallery.item(index).icon().isNull()
                gallery.setCurrentRow(index)
                gallery.setFocus()
                qtbot.keyClick(gallery, Qt.Key.Key_Return)
            qtbot.waitUntil(lambda sources=sources: not sources._runner.busy)
            assert card.new.covers, sources.status.text()
        assert len(page.checked_rows()) == 2
        assert all(path.read_bytes() == data for path, data in before.items())
        page.apply_button.click()
        qtbot.waitUntil(entered.is_set)
        assert page.cancel_button.isVisible() and page.cancel_button.text() == "Cancel…"
        assert page.pause_button.isVisible()
        page.pause_button.click()
        qtbot.waitUntil(stop_set.is_set)
        release.set()
        qtbot.waitUntil(lambda: not page.busy)
        assert page.continue_button.isVisible()
        assert sum(path.read_bytes() != data for path, data in before.items()) == 1
        page.continue_button.click()
        qtbot.waitUntil(lambda: not page.busy)
        assert len(specs) == 1
        assert {row.track.split(" · ")[0] for row in specs[0].rows} == {"Former Album", "New Album"}
        assert page.undo_button.isEnabled(), page.message_label.text()
        for track, expected in zip((old_track, new_track), images, strict=True):
            actual = read_media_embedded_front_cover(track)
            assert actual is not None and actual.data == expected.read_bytes()
        page.undo()
        qtbot.waitUntil(lambda: not page.busy)
        assert len(specs) == 2
        assert all(path.read_bytes() == data for path, data in before.items())
    finally:
        release.set()
        page.shutdown()
        service.close()


def test_a_prepared_cover_is_ticked_and_apply_plans_it(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.9: the redesigned page plans when the person presses Apply, never by itself."""

    from beatneat.ui.tool_run import AuditOutcome

    tool = WriteCoverTool(UserSettings(), lambda: pytest.fail("No media I/O"))
    page = ToolRunPage(lambda: pytest.fail("No media I/O"))
    qtbot.addWidget(page)
    page.open_tool(tool, last_audit=None)
    page._refresh = True
    page._checking = (page._scope_now(), page.query())  # as the check of this scope began

    track = AuditedCover(Path("Example.mp3"), "Example", "Example", "album")
    row = cover_review_row(track, None, keep_larger=True, skip_identical=True)
    page._on_done("audit", AuditOutcome((row,), "Audit complete", "Read covers", 0))
    assert not page.checked_rows()
    assert "Choose changes to preview first" not in page.message_label.text()

    calls: list[list[str]] = []
    monkeypatch.setattr(
        page, "preview", lambda: calls.append([row.key for row in page.checked_rows()])
    )
    reviewed = ReviewedCover({}, (1200, 1200), "new", b"", "Prepared cover")
    ready = cover_review_row(track, reviewed, keep_larger=True, skip_identical=True)
    page._on_done("audit", AuditOutcome((ready,), "Audit complete", "Read covers", 1))
    assert [row.key for row in page.checked_rows()] == [ready.key]
    assert not calls and page.apply_button.isEnabled()
