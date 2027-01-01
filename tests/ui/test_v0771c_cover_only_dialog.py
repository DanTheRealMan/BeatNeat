"""Desktop cover review on the five-step page, with synthetic media and fake providers."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Iterator
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from mutagen.id3 import ID3, TIT2
from PIL import Image
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QWidget
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
    _DEEZER_URL,
    _Artwork,
    _image,
    _use_artwork,
)
from tests.unit.automation.test_v0765_reviewed_cover_repair import _ImageClient, _NoDiscovery
from tests.unit.automation.test_v0770_cover_only_writes import _add_track
from tests.unit.automation.test_v0837la_cover_write_frame_repair import _photo, _service

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.ui.cover_only_dialog import CoverOnlyTrack, candidate_caption, cover_write_spec
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec
from beatneat.ui.write_cover_cards import CoverCards, CoverSources
from beatneat.ui.write_cover_page import WriteCoverTool


# 0.7.83: a reviewed cover is at least reviewed_cover_min_pixels (300) a side.
def _png(color: str, size: int = 320) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (size, size), color).save(buffer, format="PNG")
    return buffer.getvalue()


_SERVED = _png("olive")


class _ThumbnailArtwork(_Artwork):
    """Offers images with preview thumbnails (as the real discovery does)."""

    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        self.searched = kwargs
        discovery = super().discover(release_id, **kwargs)
        return ArtworkDiscovery(
            release=None,
            candidates=tuple(
                ArtworkCandidate(
                    image=candidate.image,
                    thumbnail=ArtworkImageBytes(
                        url=candidate.image.image_url,
                        content_type="image/png",
                        data=_png("silver", 32),
                        width=32,
                        height=32,
                        final_url=candidate.image.image_url,
                    ),
                )
                for candidate in discovery.candidates
            ),
            context_id=discovery.context_id,
        )


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0771c-cover")
    values_track = _add_track(
        seed,
        "Values Artist - Values Song.mp3",
        album="Values Album",
        album_artist="Values Artist",
        title="Values Song",
    )
    return seed, values_track


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    seed, _track = seeded
    opened = AutomationService.open(seed.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _open_page(
    qtbot: Any,
    service: AutomationService,
    track: Path,
    *,
    confirmations: list[str] | None = None,
    answer: bool = True,
    **kwargs: Any,
) -> ToolRunPage:
    def confirm(_parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        if confirmations is not None:
            confirmations.append(f"{spec.title}\n{spec.plain_text()}")
        return answer

    page = ToolRunPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.resize(1366, 720)
    page.open_tool(
        WriteCoverTool(
            service._settings(),
            lambda: service,
            anchor=CoverOnlyTrack(
                track,
                title="Values Song",
                artist="Values Artist",
                album="Values Album",
                album_artist="Values Artist",
                **kwargs.pop("track_fields", {}),
            ),
            **kwargs,
        ),
        last_audit=None,
    )
    page.show()
    page.audit()
    _wait(qtbot, page)
    return page


def _wait(qtbot: Any, tool: ToolRunPage | CoverSources) -> None:
    qtbot.waitUntil(
        lambda: not tool.busy if isinstance(tool, ToolRunPage) else not tool._runner.busy,
        timeout=30_000,
    )


def _picker(page: ToolRunPage) -> CoverSources:
    """The sources in the album's card: open, as it is the only one."""

    panel = page.picture_panel
    assert isinstance(panel, CoverCards)
    (card,) = panel.cards.values()
    until = time.monotonic() + 10
    while card.sources is None or not card.sources.isVisibleTo(page):
        assert time.monotonic() < until
        QApplication.processEvents()  # Qt shows a new card in a later pass
    return card.sources


def _review(qtbot: Any, page: ToolRunPage, picker: CoverSources) -> None:
    """Use the chosen picture: Apply is ready then."""

    covers = picker.covers()
    if covers is None:
        picker.use.click()
    else:
        covers.itemClicked.emit(covers.currentItem())
    _wait(qtbot, picker)
    assert page.apply_button.isEnabled(), picker.status.text()


def _apply(
    qtbot: Any, page: ToolRunPage, *, confirmed: Callable[[], None] = lambda: None
) -> dict[str, Any]:
    """Apply plans, asks and writes. Returns the plan that was confirmed; ``confirmed`` runs
    while the confirmation is open."""

    plans: list[dict[str, Any]] = []
    answer = page._confirm

    def confirm(parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        assert page._preview is not None
        plans.append(page._preview.context.albums[0])
        confirmed()
        return answer(parent, spec)

    page._confirm = confirm
    page.apply_button.click()
    _wait(qtbot, page)
    page._confirm = answer
    assert plans, page.message_label.text()
    return plans[0]


def test_cover_page_fits_a_short_work_area_without_the_plex_option(
    qtbot: Any,
    seeded: Any,
    service: AutomationService,
) -> None:
    _, track = seeded
    page = _open_page(qtbot, service, track)
    assert page.height() == 720
    assert page.title_label.text() == "Write a cover"
    # The bar with Apply stays in view; the cards scroll above it.
    assert page.apply_button.isVisibleTo(page)
    top = page.apply_button.mapTo(page, QPoint()).y()
    assert 0 <= top <= page.height() - page.apply_button.height()
    folder = page.option_checkbox("folder_original")
    assert folder is not None and folder.isVisibleTo(page)
    assert page.option_checkbox("plex") is None


def test_cover_preview_shows_embedded_and_original_sizes_and_the_folder_image() -> None:
    preview = {
        "source": "M:/Music/Track.mp3",
        "cohort_paths": ["M:/Music/Track.mp3"],
        "selected_width": 1200,
        "selected_height": 1000,
        "embedded_width": 600,
        "embedded_height": 500,
        "content_type": "image/jpeg",
        "byte_count": 2048,
        "companion_images": [{"path": "M:/Music/Folder.jpg", "width": 1200, "height": 1000}],
    }
    text = cover_write_spec(preview).plain_text()
    assert "1200 \u00d7 1000" in text and "600 \u00d7 500" in text
    assert "Folder.jpg" in text and "SHA-256" not in text


@pytest.mark.parametrize("keep", [True, False])
def test_cover_confirmation_and_undo_follow_the_previews_backup_strategy(
    qtbot: Any, seeded: Any, service: AutomationService, tmp_path: Path, keep: bool
) -> None:
    _, track = seeded
    original = track.read_bytes()
    service.update_settings({"backup_strategy": "full_file" if keep else "database_history"})
    page = _open_page(qtbot, service, track)
    picker = _picker(page)
    picker.picker.set_file(str(_photo(tmp_path / "front.png")))
    picker.use.click()
    _wait(qtbot, page)
    qtbot.waitUntil(lambda: not picker._runner.busy, timeout=20_000)
    assert page.checked_rows()
    page.set_checked([row.key for row in page.rows])
    seen: list[str] = []

    def confirm(_parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        seen.append(spec.plain_text())
        service.update_settings({"backup_strategy": "database_history" if keep else "full_file"})
        return True

    page._confirm = confirm
    page.apply_button.click()
    _wait(qtbot, page)
    assert track.read_bytes() != original
    assert page.undo_button.isEnabled()
    assert "Undo" in seen[0]
    page.undo()
    _wait(qtbot, page)
    assert track.read_bytes() == original


def test_a_single_cover_undo_restores_the_trimmed_frame(qtbot: Any, tmp_path: Path) -> None:
    service, track = _service(tmp_path, "repair", "database_history")
    try:
        original = track.read_bytes()
        confirmations: list[str] = []
        page = _open_page(qtbot, service, track, confirmations=confirmations)
        assert page.rows[0].payload.trim
        picker = _picker(page)
        picker.picker.set_file(str(_photo(tmp_path / "front.png")))
        _review(qtbot, page, picker)
        assert _apply(qtbot, page)["source_trim_paths"] == [str(track)]
        assert read_media_embedded_front_cover(track) is not None
        page.undo()
        _wait(qtbot, page)
        assert track.read_bytes() == original
        assert "trim" in confirmations[0].casefold()
    finally:
        service.close()


def test_a_declined_confirmation_and_option_change_write_nothing(
    qtbot: Any, seeded: Any, service: AutomationService, tmp_path: Path
) -> None:
    _, track = seeded
    before = track.read_bytes()
    image = tmp_path / "front.png"
    image.write_bytes(_png("navy"))
    confirmations: list[str] = []
    page = _open_page(qtbot, service, track, confirmations=confirmations, answer=False)
    picker = _picker(page)
    picker.picker.set_file(str(image))
    _review(qtbot, page, picker)
    _apply(qtbot, page)
    assert confirmations and track.read_bytes() == before
    option = page.option_checkbox("folder_original")
    assert option is not None
    option.setChecked(not option.isChecked())
    # The next click plans anew, with the option as it is now.
    assert page._preview is None or not page._preview_current()
    assert track.read_bytes() == before


@pytest.mark.parametrize("changed", ["track", "image"])
def test_a_changed_file_is_refused_before_cover_writes(
    qtbot: Any, seeded: Any, service: AutomationService, tmp_path: Path, changed: str
) -> None:
    _, track = seeded
    image = tmp_path / "front.png"
    image.write_bytes(_png("navy"))
    page = _open_page(qtbot, service, track)
    picker = _picker(page)
    picker.picker.set_file(str(image))
    _review(qtbot, page, picker)

    def change() -> None:
        if changed == "track":
            tags = ID3(track)
            tags.setall("TIT2", [TIT2(encoding=3, text=["Changed since preview"])])
            tags.save(track, v2_version=3)
        else:
            image.write_bytes(_png("teal"))
        before.append(track.read_bytes())

    before: list[bytes] = []
    _apply(qtbot, page, confirmed=change)
    assert "changed" in page.message_label.text().casefold() or "exact" in page.message_label.text()
    assert track.read_bytes() == before[0]


def test_a_reviewed_url_is_bounded_by_the_displayed_picture(
    qtbot: Any, seeded: Any, service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, track = seeded
    client = _ImageClient({_DEEZER_URL: _SERVED})
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    before = track.read_bytes()
    page = _open_page(qtbot, service, track, answer=False)
    picker = _picker(page)
    picker.show_source("url")
    picker.picker.url_edit.setText(_DEEZER_URL)
    picker.picker.url_sha_edit.setText("ab" * 10)
    picker.use.click()
    assert "Check the picture code" in picker.status.text()
    picker.picker.url_sha_edit.setText("0" * 64)
    picker.use.click()
    _wait(qtbot, picker)
    assert picker.status.text() and not page.checked_rows()
    assert track.read_bytes() == before
    picker.picker.url_sha_edit.clear()
    _review(qtbot, page, picker)
    preview = _apply(qtbot, page)
    assert preview["payload_sha256"] == hashlib.sha256(_SERVED).hexdigest()
    assert preview["reviewer_image"]["kind"] == "image_url"
    assert track.read_bytes() == before


def test_images_discovered_by_album_values_can_be_reviewed_and_written(
    qtbot: Any, seeded: Any, service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, track = seeded
    artwork = _ThumbnailArtwork(
        (
            _image(7, "https://coverartarchive.org/release/x/7.jpg"),
            _image(8, "https://coverartarchive.org/release/x/8.jpg"),
        ),
        served=_SERVED,
    )
    _use_artwork(monkeypatch, artwork)
    service.update_settings({"online_lookup_enabled": True})
    page = _open_page(qtbot, service, track)
    picker = _picker(page)
    picker.show_source("discovered")
    assert picker.picker.search_mode_combo.currentData() == "values"
    assert picker.picker.album_edit.text() == "Values Album"
    picker.picker.date_edit.setText("1964")
    picker.picker.search_button.click()
    _wait(qtbot, picker)
    listed = picker.picker.discovered_list
    assert listed.count() == 2 and not listed.item(0).icon().isNull()
    assert listed.currentRow() == 0 and "recommended" in listed.item(0).text()
    assert artwork.searched["album"] == "Values Album" and artwork.searched["reviewer_album"]
    listed.setCurrentRow(1)
    _review(qtbot, page, picker)
    preview = _apply(qtbot, page)
    assert preview["cover_source"] == "values_discovery"
    assert preview["image_id"] == 8
    picture = read_media_embedded_front_cover(track)
    assert picture is not None and picture.data == _SERVED


def test_suggested_album_lists_the_other_track_but_leaves_it_unticked(
    qtbot: Any, seeded: Any, service: AutomationService, tmp_path: Path
) -> None:
    seed, track = seeded
    sibling = _add_track(
        seed, "Second.mp3", album="Values Album", album_artist="Values Artist", title="Second"
    )
    before = sibling.read_bytes()
    service.update_settings({"artwork_scope": "album"})
    page = _open_page(qtbot, service, track)
    assert len(page.rows) == 2
    image = tmp_path / "front.png"
    image.write_bytes(_png("navy"))
    picker = _picker(page)
    picker.picker.set_file(str(image))
    _review(qtbot, page, picker)
    panel = page.picture_panel
    assert isinstance(panel, CoverCards)
    (card,) = panel.cards.values()
    assert "1 not ticked" in card.counts.text()
    assert "no Undo" not in card.counts.text()
    document = _apply(qtbot, page)
    assert document["cohort_paths"] == [str(track)]
    assert sibling.read_bytes() == before


def test_include_album_audits_siblings_and_only_writes_after_confirmation(
    qtbot: Any, seeded: Any, service: AutomationService, tmp_path: Path
) -> None:
    seed, track = seeded
    sibling = _add_track(
        seed,
        "Second song.mp3",
        album="Values Album",
        album_artist="Values Artist",
        title="Second song",
    )
    before = {path: path.read_bytes() for path in (track, sibling)}
    page = _open_page(qtbot, service, track)
    assert len(page.rows) == 1
    assert page.option_checkbox("whole_album") is None and not page.out_of_date()
    page.set_filter_values({"whole_album": True})
    assert page.out_of_date(), "the list is of one track, and the scope now of its album"
    page.audit()
    _wait(qtbot, page)
    assert len(page.rows) == 2
    image = tmp_path / "front.png"
    image.write_bytes(_png("navy"))
    picker = _picker(page)
    picker.picker.set_file(str(image))
    _review(qtbot, page, picker)
    assert all(path.read_bytes() == data for path, data in before.items())
    document = _apply(qtbot, page)
    assert set(document["cohort_paths"]) == {str(track), str(sibling)}
    page.undo()
    _wait(qtbot, page)
    assert all(path.read_bytes() == data for path, data in before.items())


def test_cover_candidate_caption_names_the_source_and_edition_signal() -> None:
    candidate = ArtworkCandidate(
        image=_image(1, "https://coverartarchive.org/release/x/1.jpg"),
        thumbnail=None,
        another_act=True,
        non_original="store_graphic",
    )
    assert candidate_caption(candidate, recommended=True) == (
        "Cover Art Archive · Front · recommended · another act's album · store graphic"
    )


# --- the desktop entry points -------------------------------------------------------------------


@pytest.fixture
def window(qtbot: Any, seeded: Any) -> Iterator[MainWindow]:
    seed, _track = seeded
    engine = create_database(seed.app_paths.database_path)
    main = MainWindow(
        create_session_factory(engine),
        cache_dir=seed.app_paths.cache_dir,
        diagnostics_log_path=seed.app_paths.log_dir / "beatneat.jsonl",
    )
    qtbot.addWidget(main)
    yield main
    engine.dispose()


def test_library_cover_only_opens_with_the_tracks_cover_decision(
    qtbot: Any, window: MainWindow, seeded: Any, service: AutomationService, tmp_path: Path
) -> None:
    _seed, track = seeded
    image = tmp_path / "front.png"
    image.write_bytes(_png("navy"))
    service.record_reviewer_decision(
        track, kind="cover", note="The sleeve.", cover={"image_path": str(image)}
    )
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_page.inventory_table.clearSelection()
    assert not window.library_page.cover_only_button.isEnabled()
    row = next(
        row
        for row in range(window.inventory_model.rowCount())
        if window.inventory_model.record_at(row).path == track
    )
    window.library_page.inventory_table.selectRow(row)
    assert window.library_page.cover_only_button.isEnabled()
    window.library_page.cover_only_button.click()
    page = window.tools_workspace.run_page
    qtbot.waitUntil(lambda: not page.busy)
    assert page.title_label.text() == "Write a cover"
    assert page.origin == "Library"
    assert page.checked_rows()[0].payload.path == track
    assert page.apply_button.isEnabled()
    # A decision's image file that changed since is not used.
    image.write_bytes(_png("maroon"))
    page.back_button.click()
    window.library_page.cover_only_button.click()
    qtbot.waitUntil(lambda: not page.busy)
    assert page.rows[0].needs_choice
    assert not page.apply_button.isEnabled()


def test_review_write_cover_only_offers_the_candidate_and_the_safe_mode_blocker(
    qtbot: Any, window: MainWindow, seeded: Any
) -> None:
    seed, _track = seeded
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.reload_review_queue()  # type: ignore[attr-defined]
    window.review_page.review_table.selectRow(0)
    button = window.review_page.write_cover_only_button
    assert button.isEnabled()
    button.click()
    page = window.tools_workspace.run_page
    qtbot.waitUntil(lambda: not page.busy)
    assert page.origin == "Review"
    assert page.rows[0].payload.path == seed.source_path
    assert page.rows[0].payload.track.candidate_id
    page.back_button.click()
    window._safe_mode = True  # type: ignore[attr-defined]
    assert window.reviewer_decisions_controller.cover_only_write_blocker([seed.source_path]) == (
        "Safe Mode does not permit media-file changes."
    )
