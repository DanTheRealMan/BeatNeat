"""The shared chooser proposes one checked picture. Only Apply may write it."""

from __future__ import annotations

import hashlib
import threading
from typing import Any

import pytest
from tests.ui.test_v099j_write_cover import (
    _embed,
    _png,
    album,
    card,
    cards_of,
    make,
    seeded,
    settle,
    sources,
    ticked,
    track,
)
from tests.ui.tool_pages import apply, idle
from tests.unit.application.test_v0743_folder_art import cover_image
from tests.unit.automation.cover_facts_support import set_cover

from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.ui.cover_chooser import CoverChooser

__all__ = ["album", "make", "seeded"]


def _keep(album: Any, index: int) -> None:
    album.service.record_reviewer_decision(
        album.paths[index], kind="cover", note="Keep.", cover={"keep_current": True}
    )


def _check(album: Any, qtbot: Any) -> Any:
    album.service.scan(selected_files=album.paths)
    previous = album.page.rows
    album.page.audit()
    idle(qtbot, album.page, lambda: album.page.rows is not previous and len(album.page.rows) == 3)
    qtbot.waitUntil(lambda: card(cards_of(album.page), "Paper Moons").rows == album.page.rows)
    return sources(cards_of(album.page), "Paper Moons")


def test_album_choice_verifies_original_keeps_one_and_undoes(album: Any, qtbot: Any) -> None:
    original = cover_image(4, size=1000)
    set_cover(album.paths[0], original)
    set_cover(album.paths[1], cover_image(8, size=500))
    set_cover(album.paths[2], None)
    album.service.scan(selected_files=album.paths)
    _keep(album, 1)
    found = _check(album, qtbot)
    assert not [r.payload.problem for r in album.page.rows if r.payload.problem]
    before = [path.read_bytes() for path in album.paths]
    chooser = found.findChild(CoverChooser)
    assert chooser is not None
    chooser.show_source("album")
    digest = hashlib.sha256(original).hexdigest()
    index = next(i for i, c in enumerate(chooser.choices) if c.sha256 == digest)
    chooser.grid.setCurrentRow(index)
    chooser.grid.itemClicked.emit(chooser.grid.item(index))
    settle(qtbot, found)
    assert chooser.choice.sha256 == digest
    assert len(chooser.kept_checks) == 1, [
        (r.payload.title, r.payload.kept) for r in album.page.rows
    ]
    assert not chooser.kept_checks[str(album.paths[1])].isChecked()
    assert ticked(album.page) == [album.paths[2].name]
    assert [p.read_bytes() for p in album.paths] == before and not album.specs
    apply(qtbot, album.page)
    assert len(album.specs) == 1 and album.tool._pending_undo
    assert album.paths[1].read_bytes() == before[1]
    assert read_media_embedded_front_cover(album.paths[2]).data == original
    album.page.undo_button.click()
    idle(qtbot, album.page)
    assert [path.read_bytes() for path in album.paths] == before


def test_kept_requires_per_song_opt_in_even_for_file(album: Any, qtbot: Any) -> None:
    set_cover(album.paths[2], cover_image(5, size=400))
    album.service.scan(selected_files=album.paths)
    _keep(album, 2)
    found = _check(album, qtbot)
    album.choose()
    assert found.chooser.choice is not None, (found.source, found.status.text())
    assert not [r.payload.problem for r in album.page.rows if r.payload.problem]
    assert album.paths[2].name not in ticked(album.page)
    assert len(found.chooser.kept_checks) == 1, [
        (r.payload.title, r.payload.kept) for r in album.page.rows
    ]
    check = found.chooser.kept_checks[str(album.paths[2])]
    first = album.page.checked_rows()[0]
    album.page.set_checked(tuple(r.key for r in album.page.checked_rows() if r != first))
    check.click()
    assert album.paths[2].name in ticked(album.page)
    assert first.key not in {r.key for r in album.page.checked_rows()}
    check.click()
    assert album.paths[2].name not in ticked(album.page)


def test_kept_album_still_offers_individual_exceptions(make: Any, qtbot: Any) -> None:
    from tests.ui.test_v099j_write_cover import pick

    page, panel, _ = make([track("Song.mp3", kept=True)])
    found = sources(panel, "Paper Moons")
    pick(qtbot, found)
    assert not page.checked_rows()
    (check,) = found.chooser.kept_checks.values()
    check.click()
    assert ticked(page) == ["Song.mp3"]


def test_whole_selection_shows_one_verified_picture_in_each_open_card(
    make: Any, qtbot: Any
) -> None:
    from tests.ui.test_v099j_write_cover import pick

    page, panel, _ = make()
    panel.boxes["all_albums"].click()
    first = sources(panel, "Paper Moons")
    pick(qtbot, first)
    card(panel, "Glass Orchard").choose.click()
    second = sources(panel, "Glass Orchard")
    assert second.chooser.choice.sha256 == first.chooser.choice.sha256
    assert {r.new_digest for r in page.checked_rows()} == {second.chooser.choice.sha256}


def test_keep_after_audit_blocks_the_row_in_preview(album: Any) -> None:
    _keep(album, 0)
    before = album.paths[0].read_bytes()
    preview = album.tool.preview(album.service, album.page.checked_rows())
    assert preview.count == 2
    assert preview.context.left_out
    assert album.paths[0].read_bytes() == before


def test_keep_after_preview_stops_submission(album: Any) -> None:
    preview = album.tool.preview(album.service, album.page.checked_rows())
    before = [p.read_bytes() for p in album.paths]
    _keep(album, 0)
    with pytest.raises(ValueError):
        album.tool.apply(album.service, preview, lambda *_: None)
    assert [p.read_bytes() for p in album.paths] == before


def test_changed_donor_does_not_assign_the_replacement(album: Any, qtbot: Any) -> None:
    _embed(album.paths[0], _png("red", size=720))
    found = _check(album, qtbot)
    chooser = found.chooser
    chooser.show_source("album")
    _embed(album.paths[0], _png("blue", size=720))
    chooser.grid.setCurrentRow(0)
    chooser.grid.itemClicked.emit(chooser.grid.item(0))
    settle(qtbot, found)
    assert found.status.text()
    assert not ticked(album.page)


@pytest.mark.parametrize("count", [0, 1, 3, 40])
def test_album_grid_stays_inside_its_card(make: Any, count: int) -> None:
    tracks = [track(f"{n}.mp3", look=n) for n in range(count)]
    tracks.append(track("Blank.mp3", side=None))
    _, panel, _ = make(tracks)
    chooser = sources(panel, "Paper Moons").findChild(CoverChooser)
    assert chooser is not None
    chooser.show_source("album")
    assert chooser.grid.count() == count
    assert {chooser.tabs.tabData(i) for i in range(5)} == {
        "album",
        "discovered",
        "store",
        "file",
        "url",
    }


def test_late_search_cannot_change_another_card(make: Any, qtbot: Any) -> None:
    page, panel, service = make()
    found = sources(panel, "Paper Moons")
    found.show_source("discovered")
    service.hold = threading.Event()
    found.picker.search_button.click()
    assert service.entered.wait(10)
    card(panel, "Glass Orchard").choose.click()
    other = sources(panel, "Glass Orchard")
    service.hold.set()
    settle(qtbot, found)
    assert other.chooser.choice is None and not other.chooser.choices
    assert not found.chooser.choices and not ticked(page)


def test_saved_cover_keeps_its_pin_when_the_tab_reopens(make: Any, qtbot: Any) -> None:
    _, panel, service = make()
    found = sources(panel, "Paper Moons")
    found.show_source("store")
    settle(qtbot, found)
    found.show_source("album")
    found.show_source("store")
    grid = found.chooser.grid
    grid.setCurrentRow(0)
    grid.itemClicked.emit(grid.item(0))
    settle(qtbot, found)
    assert service.reviewed[-1][1]["sha256"] == "b" * 64


def test_card_settings_follow_the_person_to_the_next_album(make: Any) -> None:
    _, panel, _ = make()
    first = sources(panel, "Paper Moons")
    other = card(panel, "Glass Orchard")
    other.choose.click()
    second = sources(panel, "Glass Orchard")
    second.chooser._settings_changed({"albums_small_cover_min_pixels": 500})
    card(panel, "Paper Moons").choose.click()
    assert first.chooser.settings.albums_small_cover_min_pixels == 500


def test_settings_cannot_leave_invisible_online_cover_ticked(make: Any, qtbot: Any) -> None:
    from tests.ui.test_v099j_write_cover import pick

    page, panel, _ = make()
    found = sources(panel, "Paper Moons")
    pick(qtbot, found)
    assert ticked(page)
    found.chooser._settings_changed({"artwork_selection": "manual"})
    assert not ticked(page)
    assert not found.chooser.choices


def test_compare_uses_the_visible_picture_and_requests_no_write(make: Any, qtbot: Any) -> None:
    from PySide6.QtWidgets import QPushButton
    from tests.ui.test_v099j_write_cover import search

    page, panel, service = make()
    found = sources(panel, "Paper Moons")
    search(qtbot, found)
    view = found.chooser
    view.grid.setCurrentRow(1)
    view.compare.click()
    view.comparison.findChild(QPushButton, "coverAccept").click()
    settle(qtbot, found)
    assert service.reviewed[-1][1]["image_id"] == 8
    assert ticked(page)


def test_new_audit_refreshes_donor_with_the_same_album_name(make: Any, qtbot: Any) -> None:
    page, panel, _ = make([track("One.mp3", look=1)])
    first = sources(panel, "Paper Moons")
    page.adapter.tracks = (track("Two.mp3", look=2),)
    page.audit()
    idle(qtbot, page, lambda: page.rows[0].payload.title == "Two")
    current = sources(panel, "Paper Moons")
    assert current is not first
    assert current.chooser.choices[0].path == str(page.rows[0].payload.path)


def test_browsing_a_different_new_picture_withdraws_old_ticks(album: Any, qtbot: Any) -> None:
    found = sources(cards_of(album.page), "Paper Moons")
    assert ticked(album.page)
    found.show_source("url")
    found.picker.url_edit.setText("https://invalid.example/image.jpg")
    assert not ticked(album.page)
    assert not album.page.apply_button.isEnabled()


def test_online_failure_and_manual_sources_use_the_shared_view(
    make: Any, qtbot: Any, monkeypatch: Any
) -> None:
    page, panel, service = make()
    found = sources(panel, "Paper Moons")

    def failed(*args: Any, **kwargs: Any) -> None:
        raise ValueError("Unavailable")

    monkeypatch.setattr(service, "discover_artwork", failed)
    found.show_source("discovered")
    found.picker.search_button.click()
    settle(qtbot, found)
    assert found.status.text() and not found.chooser.choices
    assert not ticked(page)
    for key in ("store", "file", "url"):
        found.chooser.show_source(key)
        settle(qtbot, found)
        assert found.source == key
        if key == "store":
            assert found.chooser.grid.count() == 1
        else:
            assert getattr(found.picker, key + "_edit").isVisible()
