"""0.9.9: Write a cover as album cards with the sources inside the card.

The albums and pictures here are synthetic and the searches are held by the tests, so no file is
read and nothing is looked up. The last tests write real files through the real service.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QDialog, QPushButton
from tests.ui.tool_pages import apply, idle, open_page
from tests.unit.application.test_v0743_folder_art import cover_image
from tests.unit.automation.test_v0770_cover_only_writes import _add_track, _png, seeded

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.desktop_server import DesktopServerDisconnected, DesktopServerRefused
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.byte_sizes import size_text
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.ui import write_cover_cards, write_cover_page
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.cover_only_dialog import CoverOnlyTrack, CoverPrefill
from beatneat.ui.tool_catalog import ADAPTERS
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_recheck import same_proposal
from beatneat.ui.tool_run import AuditOutcome, ToolRunPage
from beatneat.ui.tool_steps import PAGE_DONE, PAGE_REVIEW
from beatneat.ui.write_cover_cards import CARDS_AT_ONCE, AlbumCard, CoverCards, CoverSources
from beatneat.ui.write_cover_page import AuditedCover, WriteCoverTool

__all__ = ["seeded"]

_LOOKS = tuple(cover_image(seed, size=96) for seed in range(12))
MUSIC = Path("M:/Music")


def px(side: int) -> str:
    return f"{side:,} \N{MULTIPLICATION SIGN} {side:,} px"


def track(
    name: str,
    album: str = "Paper Moons",
    artist: str = "Mara Quill",
    *,
    side: int | None = 300,
    look: int = 1,
    **changes: Any,
) -> AuditedCover:
    """A track with a front cover of ``side`` pixels; None: without one."""

    path = MUSIC / artist / album / name
    facts: dict[str, Any] = {
        "path": path,
        "title": path.stem,
        "album": album,
        "group": f"{album}\x1f{artist}".casefold(),
        "track": CoverOnlyTrack(path, path.stem, artist, album, artist, "2004"),
        "cover_size": None if side is None else (side, side),
        "cover_digest": None if side is None else f"look-{look}-{side}",
        "thumbnail": None if side is None else _LOOKS[look % len(_LOOKS)],
        "has_cover": side is not None,
    }
    return AuditedCover(**{**facts, **changes})


def two_albums() -> list[AuditedCover]:
    """The albums of the design: one with two different covers and a larger one, one without."""

    moons = [track(f"{index:02} Cinder.mp3", look=1 + (index == 3)) for index in range(1, 11)]
    moons.append(track("11 Lantern Song.mp3", side=1200, look=7))
    moons.append(track("12 Tidewater.mp3", side=1400, look=1))
    orchard = [track(f"{index:02} Bloom.mp3", "Glass Orchard", side=None) for index in (1, 2)]
    return [*moons, *orchard]


def _candidate(place: int) -> ArtworkCandidate:
    url = f"https://coverartarchive.org/release/x/{place}.jpg"
    return ArtworkCandidate(
        image=CoverArtImage(
            image_id=place,
            image_url=url,
            thumbnail_urls=(),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
        ),
        thumbnail=ArtworkImageBytes(url, "image/jpeg", _LOOKS[place], 96, 96),
    )


class Service:
    """Searches and reads pictures; it never writes. ``hold`` keeps a search running."""

    def __init__(self) -> None:
        self.found = tuple(_candidate(place) for place in (7, 8, 9))
        self.hold: threading.Event | None = None
        self.entered = threading.Event()
        self.searches: list[Mapping[str, Any]] = []
        self.reviewed: list[tuple[Path, dict[str, Any]]] = []
        self.threads: set[int] = set()

    def discover_artwork(
        self, path: Path, candidate: Any, *, reviewer_values: Mapping[str, Any] | None
    ) -> dict[str, Any]:
        self.threads.add(threading.get_ident())
        self.searches.append(dict(reviewer_values or {}))
        self.entered.set()
        if self.hold is not None:
            assert self.hold.wait(20)
        return {"context_id": "context"}

    def discover_representative_artwork(
        self, path: Path, *, reviewer_values: Mapping[str, Any]
    ) -> dict[str, Any]:
        self.searches.append({"representative": True, **reviewer_values})
        return {"context_id": "context", "representative": True}

    def remembered_artwork_discovery(self, _path: Path, context: str) -> ArtworkDiscovery:
        return ArtworkDiscovery(release=None, candidates=self.found, context_id=context)

    def preview_cover_only(self, path: Path, **arguments: Any) -> dict[str, Any]:
        self.reviewed.append((path, arguments))
        look = int(arguments.get("image_id") or 7)
        return {
            "payload_sha256": f"look-{look}-1200",
            "selected_width": 3000,
            "selected_height": 3000,
            "_review_image": cover_image(look, size=1200),
        }

    def _reviewed_cover_store(self) -> Any:
        saved = SimpleNamespace(
            sha256="b" * 64,
            image=SimpleNamespace(data=_LOOKS[5], width=1000, height=1000),
            stored_at="2026-12-01T10:00:00",
        )
        return SimpleNamespace(recent=lambda: (saved,), has_pin=lambda _sha: True)


class Cards(WriteCoverTool):
    """The tool over made-up tracks: its check lists ``tracks`` and reads no file."""

    def __init__(self, tracks: Sequence[AuditedCover], service: Any, **options: Any) -> None:
        settings = options.pop("settings", UserSettings(online_lookup_enabled=True))
        super().__init__(settings, lambda: service, paths=[item.path for item in tracks], **options)
        self.tracks = tuple(tracks)

    def audit(self, _service: Any, progress: Any, _stop: Any, **options: Any) -> AuditOutcome:
        self._facts = {normalize_path(item.path): item for item in self.tracks}
        rows = self._review_rows(
            self.tracks, shared=bool((options.get("query") or {}).get("all_albums"))
        )
        progress(len(rows), len(rows), "")
        return AuditOutcome(rows, "", "", self.found_in(rows), read=len(rows), total=len(rows))


type Make = Callable[..., tuple[ToolRunPage, CoverCards, Service]]


@pytest.fixture
def make(qtbot: Any) -> Iterator[Make]:
    pages: list[ToolRunPage] = []
    services: list[Service] = []

    def build(
        tracks: Sequence[AuditedCover] | None = None, *, check: bool = True, **options: Any
    ) -> tuple[ToolRunPage, CoverCards, Service]:
        service = Service()
        tool = Cards(two_albums() if tracks is None else tracks, service, **options)
        page, _specs = open_page(qtbot, service, tool)
        pages.append(page)
        services.append(service)
        if check:
            page.audit_button.click()
            idle(qtbot, page, lambda: len(page.rows) == len(tool.tracks))
            QApplication.processEvents()  # Qt shows a new card in its next pass
        return page, cards_of(page), service

    yield build
    for service in services:
        if service.hold is not None:
            service.hold.set()
    for page in pages:
        page.shutdown()


def cards_of(page: ToolRunPage) -> CoverCards:
    panel = page.picture_panel
    assert isinstance(panel, CoverCards)
    return panel


def card(panel: CoverCards, album: str) -> AlbumCard:
    return next(card for card in panel.cards.values() if card.title.text() == album)


def sources(panel: CoverCards, album: str) -> CoverSources:
    until = time.monotonic() + 10
    while (found := card(panel, album).sources) is None:
        assert time.monotonic() < until
        QApplication.processEvents()  # Qt builds an open card in a later pass
    return found


def settle(qtbot: Any, found: CoverSources) -> None:
    qtbot.waitUntil(lambda: not found._runner.busy, timeout=20_000)
    QApplication.processEvents()


def search(qtbot: Any, found: CoverSources) -> None:
    found.show_source("discovered")
    if not found.picker.search_button.isVisible():
        found.picker.change_search.click()
    found.picker.search_button.click()
    settle(qtbot, found)


def pick(qtbot: Any, found: CoverSources, place: int = 0) -> None:
    """Search and click a cover."""

    search(qtbot, found)
    item = found.picker.discovered_list.item(place)
    found.picker.discovered_list.setCurrentItem(item)
    found.picker.discovered_list.itemClicked.emit(item)
    settle(qtbot, found)


def ticked(page: ToolRunPage) -> list[str]:
    return [row.payload.path.name for row in page.checked_rows()]


def test_the_tool_is_on_the_redesigned_page(make: Make) -> None:
    page, panel, _ = make(check=False)
    assert on_new_page(page.adapter)
    assert not page.full_tool_button.isVisible()  # there is no older window behind it
    assert not page.table.isVisible()
    assert not panel.isVisible()  # the cards are the results; there is no pane beside them
    assert page._view is not None
    assert page._view.shell.steps.isVisible()
    assert "14 tracks you selected" in page.adapter.scope_text(page.query())
    assert "reads the front covers" in panel.empty.text() and panel.empty.isVisible()


def test_each_album_has_one_card_that_says_what_its_tracks_have(make: Make, qtbot: Any) -> None:
    page, panel, _ = make()
    assert [card.title.text() for card in panel.cards.values()] == ["Paper Moons", "Glass Orchard"]
    moons, orchard = card(panel, "Paper Moons"), card(panel, "Glass Orchard")
    assert moons.who.text() == "Mara Quill · 12 tracks"
    assert len(moons.now.covers) == 4
    assert px(1400) in moons.now_detail.text()
    assert "4 different covers" in moons.now_detail.text()
    assert not orchard.now.covers and orchard.now.caption == "No cover"
    # The first album without a new cover starts with its sources open; nothing was searched.
    assert moons.sources is not None and moons.sources.isVisible()
    assert orchard.sources is None and orchard.choose.isVisible()
    assert orchard.new.asks and orchard.new.caption == "Choose a cover"
    assert not page.checked_rows() and not page.apply_button.isEnabled()


def test_no_search_starts_by_itself_and_every_source_is_a_tab(make: Make, qtbot: Any) -> None:
    _page, panel, service = make()
    found = sources(panel, "Paper Moons")
    assert found.source == "album"
    assert found.tabs.tabText(0).startswith("In this album")
    assert [found.tabs.tabText(index) for index in range(1, 5)] == [
        "Found online",
        "Saved covers",
        "Image file",
        "Web address",
    ]
    found.show_source("discovered")
    assert found.source == "discovered"
    assert found.picker.search_words.text() == "Searches for Paper Moons, Mara Quill, 2004"
    assert not found.picker.album_edit.isVisible()
    found.picker.change_search.click()
    assert found.picker.album_edit.isVisible()
    assert service.searches == []


def test_a_click_on_a_found_cover_chooses_it_for_the_album(make: Make, qtbot: Any) -> None:
    page, panel, service = make()
    found = sources(panel, "Paper Moons")
    pick(qtbot, found)
    moons = card(panel, "Paper Moons")
    assert service.searches == [
        {"album": "Paper Moons", "album_artist": "Mara Quill", "date": "2004"}
    ]
    assert moons.new.covers and not moons.new.asks
    assert moons.new_detail.text() == f"{px(1200)}, scaled down from {px(3000)}"
    assert moons.counts.text() == (
        "10 tracks get it · 1 already has it · 1 has a larger cover and keeps it"
    )
    assert len(ticked(page)) == 10 and "12 Tidewater.mp3" not in ticked(page)
    assert page.apply_button.text() == "Write covers to 10 tracks…"
    assert page.current_step() == PAGE_REVIEW
    # The other album waits; its card does not change.
    assert card(panel, "Glass Orchard").new.asks


def test_a_larger_cover_is_replaced_only_when_its_track_is_ticked(make: Make, qtbot: Any) -> None:
    page, panel, _ = make()
    pick(qtbot, sources(panel, "Paper Moons"))
    moons = card(panel, "Paper Moons")
    assert moons.show_tracks.text() == "Show 12 tracks"
    moons.show_tracks.click()
    assert moons.show_tracks.text() == "Hide the tracks"
    listing = moons.tracks
    larger = listing.item(11)
    assert larger.text().splitlines() == [
        f"12 Tidewater.mp3 · {px(1400)}",
        f"Its cover is larger than the new {px(1200)} one, so it keeps its own. "
        "Tick it to replace it anyway.",
    ]
    assert larger.checkState() == Qt.CheckState.Unchecked
    same = listing.item(10)
    assert not same.flags() & Qt.ItemFlag.ItemIsUserCheckable
    larger.setCheckState(Qt.CheckState.Checked)
    assert "12 Tidewater.mp3" in ticked(page)
    assert moons.counts.text() == "11 tracks get it · 1 already has it"
    listing.item(0).setCheckState(Qt.CheckState.Unchecked)
    assert moons.counts.text() == "10 tracks get it · 1 already has it · 1 not ticked"
    assert page.apply_button.text() == "Write covers to 10 tracks…"


def test_stop_ends_a_search_at_once_and_drops_its_answer(make: Make, qtbot: Any) -> None:
    _page, panel, service = make()
    service.hold = threading.Event()
    found = sources(panel, "Paper Moons")
    found.show_source("discovered")
    found.picker.search_button.setFocus()
    found.picker.search_button.click()
    assert service.entered.wait(10)
    assert found.stop.isVisible() and found.stop.isEnabled()
    assert found.stop.hasFocus()  # the keyboard stands on Stop while the search runs
    assert not found.picker.isVisible()  # nothing to pick yet: the progress and Stop
    assert "Searching" in found.status.text()
    found.stop.click()
    assert not found._runner.busy and not found.stop.isVisible()
    assert found.status.text() == "Stopped. The cover stays as it was."
    service.hold.set()
    qtbot.wait(100)
    assert not found.picker.discovered_list.count()
    # A new search works at once.
    service.hold = None
    search(qtbot, found)
    assert found.picker.discovered_list.count() == 3
    assert found.status.text() == "3 covers found. Click one to use it."
    # A click uses a cover; a new search is behind Change the search.
    assert not found.use.isVisible() and not found.picker.search_button.isVisible()
    found.picker.change_search.click()
    assert found.picker.search_button.isVisible() and found.picker.album_edit.isVisible()


def test_what_a_search_found_stays_when_another_album_opens(make: Make, qtbot: Any) -> None:
    _page, panel, _service = make()
    search(qtbot, sources(panel, "Paper Moons"))
    card(panel, "Glass Orchard").new.click()  # the empty tile is the button
    moons, orchard = card(panel, "Paper Moons"), card(panel, "Glass Orchard")
    assert orchard.sources is not None and orchard.sources.isVisible()
    assert moons.sources is not None and not moons.sources.isVisible()
    assert moons.choose.isVisible()
    moons.choose.click()
    assert moons.sources.isVisible() and moons.sources.picker.discovered_list.count() == 3
    assert moons.sources.tabs.hasFocus()


def test_saved_covers_are_read_when_their_tab_opens(make: Make, qtbot: Any) -> None:
    page, panel, service = make()
    found = sources(panel, "Paper Moons")
    found.show_source("store")
    settle(qtbot, found)
    assert found.picker.saved_list.count() == 1
    assert not found.picker.saved_list.item(0).icon().isNull()
    found.picker.saved_list.itemClicked.emit(found.picker.saved_list.item(0))
    settle(qtbot, found)
    assert service.reviewed[-1][1]["sha256"] == "b" * 64
    assert len(ticked(page)) == 10


def test_a_file_or_an_address_that_is_missing_says_so(make: Make, qtbot: Any) -> None:
    _page, panel, service = make()
    found = sources(panel, "Paper Moons")
    found.show_source("file")
    found.use.click()
    assert found.status.text() == "Choose an image file."
    found.show_source("url")
    found.use.click()
    assert "HTTPS" in found.status.text()
    found.picker.url_edit.setText("https://coverartarchive.org/release/x/7.jpg")
    qtbot.keyClick(found.picker.url_edit, Qt.Key.Key_Return)
    settle(qtbot, found)
    assert service.reviewed[-1][1]["image_url"].endswith("7.jpg")


def test_one_cover_for_every_album(make: Make, qtbot: Any) -> None:
    page, panel, _ = make()
    panel.boxes["all_albums"].click()
    pick(qtbot, sources(panel, "Paper Moons"))
    assert all(card.new.covers for card in panel.cards.values())
    assert len(ticked(page)) == 12
    panel.boxes["all_albums"].click()
    assert card(panel, "Glass Orchard").new.asks and len(ticked(page)) == 10


def test_a_window_that_only_reads_keeps_the_tabs_and_says_why(make: Make, qtbot: Any) -> None:
    only_reads = [True]
    _page, panel, service = make(server_file_only=lambda: only_reads[0])
    found = sources(panel, "Paper Moons")
    assert found.source == "file" and found.picker.isVisible() and found.use.isVisible()
    for index in (0, 1, 2, 4):
        assert found.tabs.isTabEnabled(index)
        found.tabs.setCurrentIndex(index)
        assert found.off.isVisible() and found.off.text().startswith("This window only reads.")
        assert not found.picker.isVisible() and not found.use.isVisible()
    assert not service.searches and not found._runner.busy
    only_reads[0] = False  # the window writes now: the tab works at the next look
    found.show_source("file")
    found.show_source("discovered")
    assert not found.off.isVisible() and found.picker.isVisible()


def test_a_read_only_window_asks_at_apply_and_keeps_the_ticks(make: Make, qtbot: Any) -> None:
    page, panel, _ = make(blocked=lambda _paths: ReadOnlyReason("The server writes.", "write"))
    pick(qtbot, sources(panel, "Paper Moons"))
    before = ticked(page)
    page.apply_button.click()
    idle(qtbot, page)
    assert "The server writes." in page.message_label.text()
    assert ticked(page) == before


def test_tracks_that_cannot_get_a_cover_say_why(make: Make) -> None:
    problem = track(
        "01 Low Tide.mp3", "Low Tide Radio", problem="The track is unavailable.", side=None
    )
    page, panel, _ = make([problem, *two_albums()])
    radio = card(panel, "Low Tide Radio")
    assert radio.hint.text() == "The track is unavailable."
    assert not radio.choose.isVisible() and not radio.new.isVisible()
    assert card(panel, "Paper Moons").sources is not None
    assert not page.checked_rows()


def test_a_policy_that_keeps_covers_offers_nothing(make: Make) -> None:
    settings = UserSettings(field_policy_cover="never_change")
    _page, panel, _ = make(settings=settings)
    for shown in panel.cards.values():
        assert "Never change" in shown.hint.text()
        assert shown.sources is None and not shown.choose.isVisible()


def test_the_album_the_person_came_from_opens_first(make: Make) -> None:
    albums = two_albums()
    anchor = albums[-1].track
    prefill = CoverPrefill("url", image_url="https://coverartarchive.org/release/x/7.jpg")
    page, panel, _ = make(albums, anchor=anchor, check=False)
    tool = page.adapter
    assert isinstance(tool, Cards)
    tool._prefills[albums[-1].group] = prefill
    page.audit_button.click()
    while page.busy or not page.rows:
        QApplication.processEvents()
    orchard = sources(panel, "Glass Orchard")
    assert orchard.source == "url"
    assert orchard.picker.url_edit.text().endswith("7.jpg")
    assert orchard.current.path == anchor.path


def test_the_keyboard_reaches_a_cover_and_uses_it(make: Make, qtbot: Any) -> None:
    page, panel, _ = make()
    found = sources(panel, "Paper Moons")
    found.show_source("discovered")
    found.tabs.setFocus()
    for _ in range(12):
        if found.picker.search_button.hasFocus():
            break
        QApplication.focusWidget().focusNextChild()
    qtbot.keyClick(found.picker.search_button, Qt.Key.Key_Space)
    settle(qtbot, found)
    covers = found.picker.discovered_list
    assert covers.hasFocus()
    qtbot.keyClick(covers, Qt.Key.Key_Right)
    qtbot.keyClick(covers, Qt.Key.Key_Return)
    settle(qtbot, found)
    # Right went to the second cover, which no track has yet: only the larger one keeps its own.
    assert len(ticked(page)) == 11
    for button in panel.list.findChildren(QPushButton):
        assert button.text() or button.accessibleName() or not button.isVisibleTo(panel.list)


def test_both_covers_open_in_full_size(make: Make, qtbot: Any, monkeypatch: Any) -> None:
    _page, panel, _ = make()
    front = SimpleNamespace(data=cover_image(1, size=300))
    monkeypatch.setattr(write_cover_cards, "read_media_embedded_front_cover", lambda _path: front)
    pick(qtbot, sources(panel, "Paper Moons"))
    card(panel, "Paper Moons").new.click()
    qtbot.waitUntil(lambda: panel.list.findChild(QDialog, "writeCoverFullSize") is not None)
    dialog = panel.list.findChild(QDialog, "writeCoverFullSize")
    assert dialog.isVisible()
    dialog.close()


def test_five_hundred_albums_stay_quick(make: Make, qtbot: Any) -> None:
    tracks = [track("01 Cinder.mp3", f"Album {index:03}", look=index % 12) for index in range(500)]
    page, panel, _ = make(tracks, check=False)
    page.audit_button.click()
    began = time.perf_counter()
    idle(qtbot, page, lambda: len(page.rows) == 500)
    assert time.perf_counter() - began < 6
    assert len(panel.cards) == CARDS_AT_ONCE
    assert panel.more.text() == "Show 25 more albums"
    assert panel.more_words.text() == "475 albums are not shown yet."
    began = time.perf_counter()
    panel.more.click()
    assert time.perf_counter() - began < 3
    assert len(panel.cards) == 2 * CARDS_AT_ONCE
    began = time.perf_counter()
    pick(qtbot, sources(panel, "Album 000"))
    assert time.perf_counter() - began < 3
    assert len(ticked(page)) == 1


def test_an_album_that_is_gone_after_a_new_check_ends_its_search(make: Make, qtbot: Any) -> None:
    """Its card is deleted while the search runs: the program must live on."""

    page, panel, service = make()
    service.hold = threading.Event()
    found = sources(panel, "Paper Moons")
    found.show_source("discovered")
    found.picker.search_button.click()
    assert service.entered.wait(10)
    tool = page.adapter
    assert isinstance(tool, Cards)
    tool.tracks = tool.tracks[-2:]
    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 2)
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert [shown.title.text() for shown in panel.cards.values()] == ["Glass Orchard"]
    service.hold.set()
    qtbot.wait(100)


def test_the_table_comes_back_when_another_tool_opens(make: Make, qtbot: Any) -> None:
    page, panel, service = make()
    service.hold = threading.Event()
    found = sources(panel, "Paper Moons")
    found.show_source("discovered")
    found.picker.search_button.click()
    assert service.entered.wait(10)
    page.open_tool(ADAPTERS["comment_frames"], last_audit=None)
    assert page.table.isVisible() and page.picture_panel is None
    service.hold.set()
    qtbot.wait(100)


# What the person saw is what is written ----------------------------------------------------------


def test_without_backups_a_track_waits_for_its_tick(make: Make, qtbot: Any) -> None:
    settings = UserSettings(online_lookup_enabled=True, backup_strategy="database_history")
    page, panel, _ = make(settings=settings)
    assert page._view is not None
    assert page._view.shell.header.touches.touches[-1] == "can_undo"
    pick(qtbot, sources(panel, "Paper Moons"))
    moons = card(panel, "Paper Moons")
    assert len(ticked(page)) == 10
    assert "no Undo" not in moons.counts.text()
    moons.show_tracks.click()
    assert "can't be undone" not in moons.tracks.item(0).text()
    moons.tracks.item(0).setCheckState(Qt.CheckState.Unchecked)
    assert "01 Cinder.mp3" not in ticked(page)


def test_a_check_reads_the_backup_setting_again(album: Any, qtbot: Any) -> None:
    page = album.page
    assert page._view.shell.header.touches.touches[-1] == "can_undo"
    album.service.update_settings({"backup_strategy": "database_history"})
    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 3)
    assert page._view.shell.header.touches.touches[-1] == "can_undo"
    assert len(ticked(page)) == 3


def test_with_backups_the_header_promises_undo(make: Make) -> None:
    page, _panel, _ = make(check=False)
    assert page._view is not None
    assert page._view.shell.header.touches.touches[-1] == "can_undo"


# Real files ---------------------------------------------------------------------------------------


@pytest.fixture
def album(qtbot: Any, seeded: Any, tmp_path: Path) -> Iterator[Any]:
    """Three real tracks of one album, with a chosen picture for two of them."""

    paths = [
        _add_track(
            seeded,
            f"0{index} Song.mp3",
            album="Paper Moons",
            album_artist="Mara Quill",
            title=f"Song {index}",
        )
        for index in (1, 2, 3)
    ]
    image = tmp_path / "new.png"
    image.write_bytes(_png("navy", size=640))
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings()
    tool = WriteCoverTool(settings, lambda: service, paths=paths)
    page, specs = open_page(qtbot, service, tool)

    def choose() -> None:
        found = sources(cards_of(page), "Paper Moons")
        found.show_source("file")
        found.picker.set_file(str(image))
        found.use.click()
        settle(qtbot, found)

    try:
        page.audit_button.click()
        idle(qtbot, page, lambda: len(page.rows) == 3)
        choose()
        assert len(ticked(page)) == 3
        yield SimpleNamespace(
            page=page,
            specs=specs,
            service=service,
            tool=tool,
            paths=paths,
            image=image,
            choose=choose,
        )
    finally:
        page.shutdown()
        service.close()


def _embed(path: Path, data: bytes) -> None:
    tags = ID3(path)
    tags.delall("APIC")
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="Front", data=data))
    tags.save(path, v2_version=3)


def test_a_track_that_changed_since_the_check_is_left_out(album: Any, qtbot: Any) -> None:
    first, second, third = album.paths
    _embed(second, _png("red", size=300))
    apply(qtbot, album.page)
    # Each with the cover that it has now.
    assert [(row.track, row.before) for row in album.specs[0].rows] == [
        (first.name, "Unreadable picture · 34 bytes"),
        (third.name, "Unreadable picture · 34 bytes"),
    ]
    assert {
        "1 ticked track is left out:",
        "02 Song.mp3: it changed since the check.",
    } <= set(album.specs[0].problems)
    kept = read_media_embedded_front_cover(second)
    assert kept is not None and kept.data == _png("red", size=300)


@pytest.mark.parametrize("size", [300, 500])
@pytest.mark.parametrize("rescanned", [False, True])
def test_a_cover_nobody_saw_is_never_written_over(
    album: Any, qtbot: Any, size: int, rescanned: bool
) -> None:
    """Between the check and Apply a track gets another cover, also one of the same size: it
    comes back without its tick, and the next click does not take it."""

    page, second = album.page, album.paths[1]
    for path in album.paths:
        _embed(path, _png("green", size=300))
    album.service.scan(selected_files=album.paths)
    page.audit()
    idle(qtbot, page, lambda: all(row.payload.cover_size == (300, 300) for row in page.rows))
    assert len(ticked(page)) == 3
    unseen = _png("red", size=size)
    _embed(second, unseen)
    if rescanned:
        # Even when the Library knows the new bytes, the person has only seen green.
        album.service.scan(roots=[second.parent])
    apply(qtbot, page)
    assert len(album.specs) == 1 and not ticked(page) and not page.apply_button.isEnabled()
    moons = card(cards_of(page), "Paper Moons")
    assert moons.counts.text() == (
        "2 already have it · 1 not ticked\n02 Song.mp3: it changed since the check."
    )
    # Only this track came back without its tick: the two others are right now.
    told = [bool(page.why_unticked(row.key)) for row in page.rows]
    assert told == [False, True, False]
    moons.show_tracks.click()
    assert "02 Song.mp3: it changed since the check." in moons.tracks.item(1).text()
    kept = read_media_embedded_front_cover(second)
    assert kept is not None and kept.data == unseen
    # A new tick alone cannot authorize a write after an outside edit.
    moons.tracks.item(1).setCheckState(Qt.CheckState.Checked)
    assert ticked(page) == [second.name] and "changed" not in moons.counts.text()
    if not rescanned:
        before = second.read_bytes()
        apply(qtbot, page)
        assert len(album.specs) == 1 and second.read_bytes() == before
        # Scan the edited file before confirming the exact picture now on it.
        album.service.scan(selected_files=[second])
    assert ticked(page) == [second.name]
    apply(qtbot, page)
    assert len(album.specs) == 2, page.message_label.text()
    expected_size = size_text(len(unseen))
    assert [(row.track, row.before) for row in album.specs[1].rows] == [
        (second.name, f"{px(size)} · {expected_size}")
    ]


def test_a_tick_means_one_new_cover(make: Make, qtbot: Any) -> None:
    page, panel, _ = make()
    pick(qtbot, sources(panel, "Paper Moons"))
    row = page.rows[0]
    other = replace(row, new_digest="another cover")
    assert row.cells == other.cells
    assert same_proposal(row, replace(row), WriteCoverTool.proposal)
    assert not same_proposal(row, other, WriteCoverTool.proposal)


def test_a_track_that_already_has_the_picture_starts_without_a_tick(make: Make, qtbot: Any) -> None:
    settings = UserSettings(online_lookup_enabled=True, cover_write_skip_identical=False)
    tracks = [track("01 Cinder.mp3", side=1200, look=7), track("02 Lantern.mp3")]
    page, panel, _ = make(tracks, settings=settings)
    pick(qtbot, sources(panel, "Paper Moons"))
    assert ticked(page) == ["02 Lantern.mp3"]
    assert page.rows[0].selectable  # Settings let the person write it all the same


@pytest.mark.parametrize("mode", ["automatic", "manual"])
def test_the_poster_in_plex_waits_for_a_tick_and_is_named(
    album: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service = album.service
    settings = service._settings().model_copy(
        update={
            "plex_enabled": True,
            "plex_sync_mode": mode,
            "plex_library_key": "1",
            "plex_windows_root": "M:\\Music",
            "plex_server_root": "/music",
            "plex_credential_ref": "synthetic",
        }
    )
    asked: list[Any] = []

    def update(paths: Any, **more: Any) -> dict[str, Any]:
        asked.append((len(paths), more["requested"]))
        return {"verification": {"items": [{"status": "matched", "differences": {}}]}}

    monkeypatch.setattr(service, "_automatic_plex_after_apply", update)
    page, specs = open_page(
        qtbot, service, WriteCoverTool(settings, lambda: service, paths=album.paths)
    )
    try:
        page.audit_button.click()
        idle(qtbot, page, lambda: len(page.rows) == 3)
        found = sources(cards_of(page), "Paper Moons")
        found.show_source("file")
        found.picker.set_file(str(album.image))
        found.use.click()
        settle(qtbot, found)
        box = page.option_checkbox("plex")
        header = page._view.shell.header.touches
        assert not box.isChecked() and "plex" not in header.touches
        if mode == "manual":
            box.click()
        assert ("plex" in header.touches) == (mode == "manual")
        apply(qtbot, page)
        line = "Also updates 1 poster in Plex. Undo brings back the covers in your songs"
        named = any(problem.startswith(line) for problem in specs[0].problems)
        said = page.message_label.text()
        if mode == "manual":  # ticked by hand: named, asked for, told, and told after Undo
            assert named and asked == [(3, True)] and "Updated 1 poster in Plex." in said
        else:
            assert not named and not asked and "Plex" not in said
        page.undo_button.click()
        idle(qtbot, page)
        assert ("The posters in Plex stay" in page.message_label.text()) == (mode == "manual")
    finally:
        page.shutdown()


def test_a_write_cancelled_or_lost_says_what_is_known(
    album: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, service = album.page, album.service
    ended = {"cancelled": True, "desktop_cancelled": True}
    with monkeypatch.context() as patch:
        patch.setattr(service, "preview_cover_only", lambda *_args, **_more: dict(ended))
        apply(qtbot, page)
    assert page.message_label.text() == "Cancelled. Nothing was changed."
    assert not album.specs and len(ticked(page)) == 3
    run = {"run_id": "run-1", "status": "cancelled", "result": {"completed_count": 0}}
    monkeypatch.setattr(service, "execute_cover_only_batch", lambda *_args, **_more: run)
    apply(qtbot, page)
    # Cancelled in Activity while it waited: it never got to these tracks.
    assert page.message_label.text().startswith("Cancelled. Nothing was changed.")
    assert len(ticked(page)) == 3

    def gone(*_args: Any, **_more: Any) -> dict[str, Any]:
        raise DesktopServerDisconnected("The server did not answer.")

    run |= {"status": "running", "progress": {"done": 0, "total": 3}}
    monkeypatch.setattr(service, "get_operation_run", gone)
    page.apply_button.click()
    idle(qtbot, page)
    assert "The covers may still be written. Activity shows" in page.message_label.text()
    assert not ticked(page) and not page.apply_button.isEnabled()


@pytest.mark.parametrize("server", [False, True])
def test_covers_that_do_not_fit_into_one_apply_stay_ticked(
    qtbot: Any, seeded: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, server: bool
) -> None:
    """The service keeps the pictures of its plans in limited memory. Three albums and room for
    two pictures: the third waits for the next Apply, here and through a server."""

    paths, images = [], []
    for index, color in enumerate(("navy", "teal", "maroon"), start=1):
        paths.append(
            _add_track(
                seeded,
                f"{index} Song.mp3",
                album=f"Album {index}",
                album_artist="Mara Quill",
                title="Song",
            )
        )
        image = tmp_path / f"{color}.png"
        image.write_bytes(_png(color, size=640))
        images.append(image)
    room = sum(image.stat().st_size for image in images) - 1
    monkeypatch.setattr("beatneat.automation.service._ARTWORK_PLAN_CACHE_MAX_BYTES", room)
    service = AutomationService.open(seeded.app_paths)
    monkeypatch.setattr(service, "writes_via_server", server, raising=False)
    tool = WriteCoverTool(service._settings(), lambda: service, paths=paths)
    page, specs = open_page(qtbot, service, tool)
    try:
        page.audit_button.click()
        idle(qtbot, page, lambda: len(page.rows) == 3)
        for index, image in enumerate(images, start=1):
            card(cards_of(page), f"Album {index}").choose.click()
            found = sources(cards_of(page), f"Album {index}")
            found.show_source("file")
            found.picker.set_file(str(image))
            found.use.click()
            settle(qtbot, found)
        assert len(ticked(page)) == 3
        apply(qtbot, page)
        assert "1 more track does not fit into this Apply." in specs[0].problems[0]
        assert len(specs[0].rows) == 2 and ticked(page) == ["1 Song.mp3"]
        page.apply_button.click()
        idle(qtbot, page)
        assert len(specs) == 2 and not specs[1].problems and not ticked(page)
        for path, image in zip(paths, images, strict=True):
            cover = read_media_embedded_front_cover(path)
            assert cover is not None and cover.data == image.read_bytes()
    finally:
        page.shutdown()
        service.close()


def test_an_album_without_a_checked_cover_is_refused_with_its_reason(
    album: Any, qtbot: Any
) -> None:
    page, tool = album.page, album.tool
    before = [path.read_bytes() for path in album.paths]
    [group] = tool._choices
    tool._choices[group] = replace(tool._choices[group], anchor=None)
    apply(qtbot, page)
    said = page.message_label.text()
    assert "Paper Moons" in said and "The chosen cover changed." in said
    assert not album.specs and [path.read_bytes() for path in album.paths] == before
    with pytest.raises(ValueError, match="can't write to the library now"):
        tool.continue_apply(album.service, lambda *_args: None)


def test_when_nothing_is_left_the_page_says_why(album: Any, qtbot: Any) -> None:
    for path in album.paths:
        path.unlink()
    apply(qtbot, album.page)
    assert not album.specs
    said = album.page.message_label.text()
    assert "3 ticked tracks are left out:" in said and "can't be read now" in said


def test_an_album_the_plan_refuses_leaves_the_write_with_its_reason(
    album: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: Any, **_more: Any) -> dict[str, Any]:
        raise DesktopServerRefused("The folder is in use.", status=400)

    monkeypatch.setattr(album.service, "preview_cover_only", refuse)
    apply(qtbot, album.page)
    assert "Paper Moons: The folder is in use." in album.page.message_label.text()

    def silent(*_args: Any, **_more: Any) -> dict[str, Any]:
        raise DesktopServerDisconnected("The server did not answer.")

    monkeypatch.setattr(album.service, "preview_cover_only", silent)
    apply(qtbot, album.page)
    said = album.page.message_label.text()
    assert "did not answer" in said and "left out" not in said
    assert not album.specs and len(ticked(album.page)) == 3


def test_a_plan_without_undo_is_not_written_when_the_card_promised_it(
    album: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = album.service.preview_cover_only
    monkeypatch.setattr(
        album.service,
        "preview_cover_only",
        lambda *args, **more: {**real(*args, **more), "backup_retained": False},
    )
    album.tool.keeps_backup = True
    apply(qtbot, album.page)
    assert not album.specs
    assert "Settings no longer keep the old covers" in album.page.message_label.text()


def test_after_undo_the_album_waits_for_a_new_choice(album: Any, qtbot: Any) -> None:
    page = album.page
    page.set_checked([row.key for row in page.rows[:2]])
    apply(qtbot, page)
    assert "2" in page.message_label.text()
    assert not ticked(page)  # the third track had no tick before the write
    page.undo_button.click()
    idle(qtbot, page)
    assert not ticked(page) and not page.apply_button.isEnabled()
    assert card(cards_of(page), "Paper Moons").new.asks


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The tracks the page reads from now on. ``hold`` keeps a read waiting, ``fails`` ends it."""

    seen = SimpleNamespace(names=[], hold=None, fails=None)
    real = write_cover_page._audited_track

    def read(path: Path, *args: Any, **options: Any) -> AuditedCover:
        seen.names.append(path.name)
        if seen.hold is not None:
            assert seen.hold.wait(20)
        if seen.fails is not None:
            raise seen.fails
        return real(path, *args, **options)

    monkeypatch.setattr(write_cover_page, "_audited_track", read)
    return seen


def test_apply_and_undo_read_only_the_written_tracks_again(
    album: Any, qtbot: Any, reads: SimpleNamespace
) -> None:
    page = album.page
    written = [path.name for path in album.paths[:2]]
    page.set_checked([row.key for row in page.rows[:2]])
    apply(qtbot, page)
    assert reads.names == written and not page.out_of_date()
    moons = card(cards_of(page), "Paper Moons")
    assert "2 already have it" in moons.counts.text() and len(page.rows) == 3
    page.undo_button.click()
    idle(qtbot, page)
    assert reads.names == written * 2 and not page.out_of_date()
    assert len(page.rows) == 3 and moons.new.asks


def test_a_track_that_was_not_checked_after_the_write_can_not_be_ticked(
    album: Any, qtbot: Any, reads: SimpleNamespace
) -> None:
    page = album.page
    second = album.paths[1]
    _embed(second, _png("red", size=300))
    reads.hold = threading.Event()
    page.apply_button.click()
    qtbot.waitUntil(lambda: page._runner.phase == "recheck", timeout=20_000)
    page.cancel_button.click()
    reads.hold.set()
    idle(qtbot, page)
    # The written tracks are done. The one that was left out waits for the next check.
    assert [row.payload.path.name for row in page.rows] == [second.name]
    assert page.rows[0].left_out and not ticked(page)
    moons = card(cards_of(page), "Paper Moons")
    assert moons.hint.text() == "Not checked again after the last write. Check again to go on."
    assert not moons.choose.isVisibleTo(page)
    page.option_checkbox("folder_original").click()  # what else is written changes nothing here
    assert page.rows[0].left_out and not ticked(page) and not page.apply_button.isEnabled()
    page.audit()
    idle(qtbot, page, lambda: len(page.rows) == 3)
    assert not any(row.left_out for row in page.rows)
    assert moons.show_tracks.isVisibleTo(page) and moons.now_detail.text() == (
        f"{px(640)}\nMixed · 2 different covers"
    )


def test_an_undo_that_could_not_check_again_asks_for_a_new_cover(
    album: Any, qtbot: Any, reads: SimpleNamespace
) -> None:
    page = album.page
    apply(qtbot, page)
    reads.fails = OSError("The network path was not found.")
    page.undo_button.click()
    idle(qtbot, page)
    assert "The network path was not found." in page.log.toPlainText()
    qtbot.waitUntil(lambda: not ticked(page), timeout=5_000)
    assert len(page.rows) == 3 and not page.apply_button.isEnabled()
    assert card(cards_of(page), "Paper Moons").new.asks


def test_undo_goes_on_after_one_refused_track_and_can_be_repeated(
    album: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = album.page
    apply(qtbot, page)
    real = album.service.undo_artwork
    asked: list[str] = []

    def once_refused(operation: str) -> Any:
        asked.append(operation)
        if len(asked) == 1:
            raise ValueError("The file changed after the write.")
        return real(operation)

    monkeypatch.setattr(album.service, "undo_artwork", once_refused)
    page.undo_button.click()
    idle(qtbot, page)
    said = page.message_label.text()
    assert len(asked) == 3 and "changed after the write" in said and "2" in said
    assert page.undo_button.isEnabled()
    page.undo_button.click()
    idle(qtbot, page)
    assert len(asked) == 4 and not page.undo_button.isEnabled()

    asked.clear()

    def gone(operation: str) -> Any:
        asked.append(operation)
        raise DesktopServerDisconnected("The server did not answer.")

    album.choose()
    page.apply_button.click()  # the result card of the first write is still open
    idle(qtbot, page)
    monkeypatch.setattr(album.service, "undo_artwork", gone)
    page.undo_button.click()
    idle(qtbot, page)
    assert len(asked) == 1 and "No cover was put back." in page.message_label.text()
    assert page.undo_button.isEnabled()


def test_a_big_album_is_planned_as_a_run_when_a_server_writes(
    album: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[bool] = []
    real = album.service.preview_cover_only

    def plan(*args: Any, **more: Any) -> dict[str, Any]:
        seen.append("progress" in more)
        return real(*args, **more)

    monkeypatch.setattr(album.service, "preview_cover_only", plan)
    album.page._confirm = lambda *_args: False
    apply(qtbot, album.page)
    monkeypatch.setattr(album.service, "writes_via_server", True, raising=False)
    apply(qtbot, album.page)
    monkeypatch.setattr(write_cover_page, "ONE_REQUEST_TRACKS", 2)
    apply(qtbot, album.page)
    assert seen == [False, False, True]


def test_apply_writes_exactly_the_ticked_tracks_and_undo_restores_them(
    qtbot: Any, seeded: Any, tmp_path: Path
) -> None:
    first = seeded.values_track
    others = [
        _add_track(
            seeded, f"0{index} Song.mp3", album="Paper Moons", album_artist="Mara Quill", title="A"
        )
        for index in (1, 2)
    ]
    paths = (first, *others)
    before = {path: path.read_bytes() for path in paths}
    image = tmp_path / "new.png"
    image.write_bytes(_png("navy", size=640))
    service = AutomationService.open(seeded.app_paths)
    answers = [False, True, True]
    tool = WriteCoverTool(service._settings(), lambda: service, paths=paths)
    page, specs = open_page(qtbot, service, tool, confirm=lambda _spec: answers.pop(0))
    try:
        page.audit_button.click()
        idle(qtbot, page, lambda: len(page.rows) == 3)
        panel = cards_of(page)
        card(panel, "Paper Moons").choose.click()
        found = sources(panel, "Paper Moons")
        found.picker.set_file(str(image))
        assert found.source == "file"
        found.use.click()
        settle(qtbot, found)
        moons = card(panel, "Paper Moons")
        panel.boxes["folder_original"].setChecked(True)
        assert moons.counts.text() == "2 tracks get it"
        moons.show_tracks.click()
        moons.tracks.item(1).setCheckState(Qt.CheckState.Unchecked)
        assert ticked(page) == [others[0].name]
        apply(qtbot, page)
        assert len(specs) == 1 and [row.track for row in specs[0].rows] == [others[0].name]
        assert "Paper Moons" in specs[0].scope and "new.png" in specs[0].scope
        assert (
            specs[0].rows[0].after
            == f"{px(640).removesuffix(' px')} PNG · {size_text(image.stat().st_size)}"
        )
        assert "No separate picture" in specs[0].summary
        assert all(path.read_bytes() == data for path, data in before.items())
        assert ticked(page) == [others[0].name]  # a declined confirmation keeps the ticks
        apply(qtbot, page)
        assert "No separate picture" in page.message_label.text()
        written = read_media_embedded_front_cover(others[0])
        assert written is not None and written.data == image.read_bytes()
        assert first.read_bytes() == before[first]
        assert others[1].read_bytes() == before[others[1]]
        assert page.current_step() == PAGE_DONE
        idle(qtbot, page, lambda: "already has it" in moons.counts.text())
        page.undo_button.click()
        idle(qtbot, page)
        assert "Paper Moons" in specs[-1].scope
        assert all(path.read_bytes() == data for path, data in before.items())
    finally:
        page.shutdown()
        service.close()


def test_a_check_that_stopped_goes_on_with_the_next_track(
    qtbot: Any, seeded: Any, monkeypatch: Any
) -> None:
    others = [
        _add_track(
            seeded, f"0{index} Song.mp3", album="Paper Moons", album_artist="Mara Quill", title="A"
        )
        for index in (1, 2)
    ]
    paths = (seeded.values_track, *others)
    service = AutomationService.open(seeded.app_paths)
    tool = WriteCoverTool(service._settings(), lambda: service, paths=paths)
    page, _ = open_page(qtbot, service, tool)
    entered, release = threading.Event(), threading.Event()
    read: list[Path] = []
    real = write_cover_page._audited_track

    def hold(path: Path, *args: Any, **options: Any) -> AuditedCover:
        read.append(path)
        if len(read) == 2:
            entered.set()
            assert release.wait(20)
        return real(path, *args, **options)

    monkeypatch.setattr(write_cover_page, "_audited_track", hold)
    try:
        page.audit_button.click()
        assert entered.wait(20)
        page.pause_button.click()
        release.set()
        idle(qtbot, page)
        assert len(page.rows) == 2
        page.continue_button.click()
        idle(qtbot, page, lambda: len(page.rows) == 3)
        assert read == list(paths)
        assert len(cards_of(page).cards) == 2
    finally:
        release.set()
        page.shutdown()
        service.close()


def test_choose_songs_first_and_list_the_selection(make: Make, tmp_path: Path) -> None:
    page, panel, _ = make([], check=False)
    assert not page.audit_button.isEnabled()
    assert panel.browse.isVisible() and panel.choose_library.isVisible()
    assert panel.song_list.acceptDrops()
    assert panel.song_list.isVisible() and panel.song_list.window() == page.window()
    panel.choose_songs([tmp_path / "One.mp3", tmp_path / "Two.mp3"])
    assert page.audit_button.isEnabled()
    assert [panel.song_list.item(i).text() for i in range(2)] == ["One.mp3", "Two.mp3"]
    assert "2 tracks" in page.adapter.scope_text(page.query())
    assert not panel._field.isVisible()
    assert panel.browse.isVisible() and panel.song_list.isVisible()


def test_cover_address_refused_in_plain_words(make: Make, qtbot: Any) -> None:
    _page, panel, _service = make()
    found = sources(panel, "Paper Moons")
    found.show_source("url")
    assert not found.picker.url_sha_edit.isVisible()
    found.picker.url_edit.setText("https://invalid.example/pic.jpg")
    found.use.click()
    settle(qtbot, found)
    assert "This site isn't allowed" in found.status.text()
    assert found.status.property("tone") == "danger"
    assert found.status.property("typeStyle") == "body"


def test_substitute_cover_has_a_name_and_picture_size() -> None:
    from beatneat.ui.cover_only_dialog import candidate_caption

    candidate = _candidate(1)
    for kind, text in [
        ("artist_album", "Another picture of the artist"),
        ("generated_text_cover", "Title as text"),
    ]:
        image = replace(candidate.image, types=("Representative", kind))
        said = candidate_caption(replace(candidate, image=image))
        assert kind not in said and text in said and "96" in said


def test_saved_cover_shows_the_local_day() -> None:
    from datetime import datetime

    from PySide6.QtCore import QDate, QLocale

    from beatneat.messages import display_locale
    from beatneat.ui.write_cover_cards import saved_day

    moment = "2026-12-26T01:00:00+00:00"
    day = datetime.fromisoformat(moment).astimezone().date()
    assert saved_day(moment) == display_locale().toString(
        QDate(day), QLocale.FormatType.ShortFormat
    )


def test_cover_batches_keep_whole_plans_and_all_songs() -> None:
    from beatneat.ui.write_cover_page import cover_batches

    plans = tuple({"cohort_count": count} for count in [300, 200, 2, 500])
    assert [list(batch) for batch in cover_batches(plans)] == [
        list(plans[:2]),
        [plans[2]],
        [plans[3]],
    ]


def test_folder_choice_and_old_picture_size_are_explained() -> None:
    from beatneat.ui.write_cover_page import folder_note, picture_bytes

    old = picture_bytes("240 x 240 px", 1234)
    assert old == "240 x 240 px · 1.23 KB"
    new = {"companion_images": [{"path": "Folder.png", "kind": "cover_front"}]}
    assert "Folder.png" in folder_note([new], done=False)
    assert "Folder.png" in folder_note([new], done=True)
    assert "already" in folder_note([{"preserved_original": {"paths": ["Folder.jpg"]}}], done=False)


def test_one_question_and_one_undo_for_multiple_parts(
    album: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = [p.read_bytes() for p in album.paths]
    calls = []
    execute = album.service.execute_cover_only_batch

    def part(albums: Any, **kwargs: Any) -> Any:
        calls.append(albums)
        return execute(albums, **kwargs)

    monkeypatch.setattr(album.service, "execute_cover_only_batch", part)
    monkeypatch.setattr("beatneat.ui.write_cover_page._SCOPE_LIMIT", 2)
    apply(qtbot, album.page)
    assert len(album.specs) == 1 and len(calls) == 2
    from beatneat.application.home_overview import _heads_and_members
    from beatneat.db.home_overview_repository import HomeOverviewRepository

    with album.service.session_factory() as session:
        heads, _ = _heads_and_members(HomeOverviewRepository(session), 1)
        covers = [h for h in heads if h.journal == "artwork"]
        assert len(covers) == len(album.paths)
        assert covers[0].selection_id and len({h.selection_id for h in covers}) == 1
    assert all("Paper Moons" in row.track and "new.png" in row.track for row in album.specs[0].rows)
    assert "1 album" in album.specs[0].scope
    assert all(read_media_embedded_front_cover(p) is not None for p in album.paths)
    album.page.undo_button.click()
    idle(qtbot, album.page)
    assert "Paper Moons" in album.specs[-1].scope
    assert [p.read_bytes() for p in album.paths] == before


def test_mixed_album_shows_each_picture_and_the_most_common(make: Make, qtbot: Any) -> None:
    _page, panel, _service = make()
    moons = card(panel, "Paper Moons")
    moons.show_tracks.click()
    assert "Mixed" in moons.now_detail.text()
    qtbot.waitUntil(lambda: all(not moons.tracks.item(i).icon().isNull() for i in range(12)))
    assert "Most common" in moons.tracks.item(0).text()
    assert "Most common" not in moons.tracks.item(2).text()


def test_web_address_and_single_file_undo_are_plain() -> None:
    from beatneat.ui import review_messages as words

    assert words.COVERS_PICKER_URL() == "Web address"
    assert "is restored" in words.COVERS_PICKER_RESTORE(n=1)


def test_later_part_refused_keeps_undo_for_completed_files(
    album: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = [p.read_bytes() for p in album.paths]
    calls = []
    execute = album.service.execute_cover_only_batch

    def part(albums: Any, **kwargs: Any) -> Any:
        calls.append(albums)
        if len(calls) == 2:
            raise ValueError("The picture changed.")
        return execute(albums, **kwargs)

    monkeypatch.setattr(album.service, "execute_cover_only_batch", part)
    monkeypatch.setattr("beatneat.ui.write_cover_page._SCOPE_LIMIT", 1)
    apply(qtbot, album.page)
    assert len(calls) == 2
    assert sum(p.read_bytes() != old for p, old in zip(album.paths, before, strict=True)) == 1
    album.page.undo_button.click()
    idle(qtbot, album.page)
    assert [p.read_bytes() for p in album.paths] == before


def test_mixed_song_card_uses_the_verified_picture_only_after_confirmation(
    album: Any, qtbot: Any
) -> None:
    page = album.page
    common = _png("green", size=700)
    for i, path in enumerate(album.paths):
        _embed(path, common if i < 2 else _png("red", size=600))
    album.service.scan(selected_files=album.paths)
    before = [p.read_bytes() for p in album.paths]
    page.audit()
    idle(qtbot, page, lambda: page.rows[0].payload.cover_size == (700, 700))
    panel = cards_of(page)
    moons = card(panel, "Paper Moons")
    moons.show_tracks.click()
    assert moons.use_main.isVisible()
    moons.use_main.click()
    settle(qtbot, sources(panel, "Paper Moons"))
    assert ticked(page) == [album.paths[2].name]
    assert [p.read_bytes() for p in album.paths] == before
    apply(qtbot, page)
    assert len(album.specs) == 1
    assert read_media_embedded_front_cover(album.paths[2]).data == common
    page.undo_button.click()
    idle(qtbot, page)
    assert [p.read_bytes() for p in album.paths] == before
