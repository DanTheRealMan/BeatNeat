"""0.8.58: fixes to Review's proposal panel.

* Keep sits on the left of the field comparison, just before Now (it was after Proposed).
* The cover's Keep box sits under the current cover, below its size line (it was under the
  proposed cover).
* The proposed cover's caption said "Choose an artwork candidate below" whether or not a cover
  had been found, and nothing was below: the found covers have been in the evidence drawer,
  closed by default, since 0.8.5, and most proposals (same album, a cover already embedded)
  start no search. The found covers show again under the proposal's covers (a second view of the
  drawer's gallery) and the caption says what is there.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QWidget
from tests.ui.test_main_window import _ONE_PIXEL_PNG, _seed_review_candidate

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_fields_controller import (
    KEEP_COLUMN,
    NOW_COLUMN,
    PROPOSED_COLUMN,
)
from beatneat.ui.review_items import NO_COVER_PROPOSED_TEXT, proposed_cover_status_text

STALE = "artwork candidate below"


def _window(qtbot: Any, tmp_path: Path, **settings: Any) -> tuple[MainWindow, str]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _path, candidate_id = _seed_review_candidate(
        factory,
        tmp_path / "library" / "Artist - Old title.mp3",
        title="New title",
        artist="Artist",
        album="New album",
        current_album="Old album",
    )
    window = MainWindow(factory, user_settings=UserSettings(**settings))
    qtbot.addWidget(window)
    window.resize(1500, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    qtbot.waitUntil(
        lambda: window.review_page.proposed_title_value.text() == "New title", timeout=10_000
    )
    qtbot.wait(50)
    return window, candidate_id


def _x(widget: QWidget, window: QWidget) -> int:
    return widget.mapTo(window, QPoint(0, 0)).x()


def _candidates(count: int) -> tuple[ArtworkCandidate, ...]:
    found = []
    for number in range(count):
        image = CoverArtImage(
            image_id=100 + number,
            image_url=f"https://coverartarchive.org/release/test/{number}",
            thumbnail_urls=(),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
        )
        found.append(
            ArtworkCandidate(
                image=image,
                thumbnail=ArtworkImageBytes(
                    image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1, final_url=image.image_url
                ),
            )
        )
    return tuple(found)


# -- 1. Keep on the left, just before Now ---------------------------------------------------------


def test_keep_is_the_first_column_just_before_now(qtbot: Any, tmp_path: Path) -> None:
    window, _candidate = _window(qtbot, tmp_path)
    page = window.review_page
    keep = page.lock_title_field_checkbox
    assert keep.isVisible(), "the changed title offers Keep"
    row = keep.parentWidget()
    assert row is not None
    layout = row.layout()
    assert isinstance(layout, QGridLayout)
    assert layout.getItemPosition(layout.indexOf(keep))[1] == KEEP_COLUMN
    assert layout.getItemPosition(layout.indexOf(page.current_title_value))[1] == NOW_COLUMN
    assert layout.getItemPosition(layout.indexOf(page.proposed_title_value))[1] == PROPOSED_COLUMN
    assert KEEP_COLUMN + 1 == NOW_COLUMN < PROPOSED_COLUMN
    # On screen: Keep, then Now, then Proposed, in the header and in the row.
    assert _x(keep, window) < _x(page.current_title_value, window)
    assert _x(page.current_title_value, window) < _x(page.proposed_title_value, window)
    headings = sorted(
        (
            label
            for label in window.findChildren(QLabel)
            if label.property("proposalColumnHeading") is True and label.isVisible()
        ),
        key=lambda label: _x(label, window),
    )
    assert [label.text() for label in headings] == ["Keep", "Now", "Proposed"]
    keep_heading = headings[0]
    assert (
        abs(
            (_x(keep_heading, window) + keep_heading.width() // 2)
            - (_x(keep, window) + keep.width() // 2)
        )
        <= keep.width()
    )


def test_keep_keeps_its_names_tooltip_and_keyboard(qtbot: Any, tmp_path: Path) -> None:
    window, _candidate = _window(qtbot, tmp_path)
    page = window.review_page
    keep = page.lock_title_field_checkbox
    assert keep.accessibleName() == "Keep current title"
    assert "Keep the current title" in keep.toolTip()
    assert keep.focusPolicy() != Qt.FocusPolicy.NoFocus
    keep.setFocus()
    qtbot.keyClick(keep, Qt.Key.Key_Space)
    assert keep.isChecked()
    assert page.proposed_title_value.property("proposalKept") is True
    qtbot.keyClick(keep, Qt.Key.Key_Space)
    assert not keep.isChecked()


def test_the_inline_editor_and_the_genre_chips_follow_their_columns(
    qtbot: Any, tmp_path: Path
) -> None:
    window, _candidate = _window(qtbot, tmp_path)
    page = window.review_page
    for name, (label, _keep) in page.review_inline_values._fields.items():
        entry = page.review_inline_values._entries[name]
        layout = label.parentWidget().layout()  # type: ignore[union-attr]
        assert isinstance(layout, QGridLayout)
        assert layout.getItemPosition(layout.indexOf(entry))[:2] == (0, PROPOSED_COLUMN)
    genre = page.current_genre_chips.parentWidget().layout()  # type: ignore[union-attr]
    assert isinstance(genre, QGridLayout)
    assert genre.getItemPosition(genre.indexOf(page.current_genre_chips))[1] == NOW_COLUMN
    assert genre.getItemPosition(genre.indexOf(page.proposed_genre_chips))[1] == PROPOSED_COLUMN


# -- 2. The cover's Keep box under the current cover ----------------------------------------------


def test_the_covers_keep_box_sits_under_the_current_cover_below_its_size(
    qtbot: Any, tmp_path: Path
) -> None:
    window, candidate_id = _window(qtbot, tmp_path)
    page = window.review_page
    window._artwork_discovery = ArtworkDiscovery(
        release=None, candidates=_candidates(1), context_id=candidate_id
    )
    window.artwork_lookup_controller.on_artwork_candidate_selected(0)
    first, second = page.current_cover_art_preview, page.proposed_cover_art_preview
    qtbot.waitUntil(lambda: _x(first, window) + first.width() <= _x(second, window))
    keep = window.findChild(QCheckBox, "keepCurrentArtworkCheckBox")
    assert keep is page.keep_current_artwork_checkbox
    assert keep.isEnabled() and keep.isVisible()
    assert keep.text() == "Keep this cover"
    assert keep.accessibleName() == "Keep the currently embedded cover art"
    current = page.current_cover_art_preview
    status = page.current_cover_art_status
    proposed = page.proposed_cover_art_preview

    def top(widget: QWidget) -> int:
        return widget.mapTo(window, QPoint(0, 0)).y()

    assert top(keep) >= top(status) + status.height() - 1, "below the size line"
    assert top(status) > top(current)
    centre = _x(current, window) + current.width() // 2
    assert abs(_x(keep, window) + keep.width() // 2 - centre) <= current.width() // 2
    assert _x(keep, window) + keep.width() <= _x(proposed, window), "left of the proposed cover"
    keep.click()
    assert proposed.property("approvalState") == "kept"
    assert "excluded" in page.proposed_cover_art_status.text().lower()


# -- 3. The covers found, and a caption that says what is there ------------------------------------


def test_no_search_says_no_other_cover_was_proposed_and_how_to_look(
    qtbot: Any, tmp_path: Path
) -> None:
    window, _candidate = _window(qtbot, tmp_path, online_lookup_enabled=True)
    page = window.review_page
    caption = page.proposed_cover_art_status.text()
    assert STALE not in caption.lower()
    assert caption == NO_COVER_PROPOSED_TEXT
    assert page.cover_candidate_strip.isHidden()
    assert page.artwork_thumbnail_list.count() == 0


def test_found_covers_show_under_the_proposal_and_choose_with_the_gallery(
    qtbot: Any, tmp_path: Path
) -> None:
    window, candidate_id = _window(qtbot, tmp_path, online_lookup_enabled=True)
    page = window.review_page
    controller = window.artwork_lookup_controller
    found = _candidates(3)
    window._artwork_discovery = ArtworkDiscovery(
        release=None, candidates=found, context_id=candidate_id
    )
    controller._render_artwork_candidate_gallery(found)
    qtbot.wait(20)
    strip = page.cover_candidate_strip
    assert strip.isVisible(), "the found covers show in the Proposal card"
    assert strip.model() is page.artwork_thumbnail_list.model()
    assert strip.selectionModel() is page.artwork_thumbnail_list.selectionModel()
    assert strip.count() == 3
    # Under the current and proposed covers.
    assert (
        strip.mapTo(window, QPoint(0, 0)).y()
        > page.proposed_cover_art_preview.mapTo(window, QPoint(0, 0)).y()
    )
    # Following the best, the first cover is proposed; the caption gives its size.
    assert window.review_selection.artwork_candidate == found[0]
    assert "1 x 1 px" in page.proposed_cover_art_status.text()
    assert strip.property("proposalState") == "pending"
    # Choosing another cover in the strip proposes it (and the drawer's gallery follows).
    strip.setCurrentIndex(strip.model().index(2, 0))
    assert page.artwork_thumbnail_list.currentRow() == 2
    assert window.review_selection.artwork_candidate == found[2]
    pixmap = page.proposed_cover_art_preview.pixmap()
    assert isinstance(pixmap, QPixmap) and not pixmap.isNull()
    # A new selection clears them: the strip hides and the caption says no search ran yet.
    controller.invalidate_artwork_selection()
    assert strip.isHidden()
    assert page.proposed_cover_art_status.text() == NO_COVER_PROPOSED_TEXT


def test_covers_found_but_none_chosen_point_below(qtbot: Any, tmp_path: Path) -> None:
    window, candidate_id = _window(qtbot, tmp_path)
    page = window.review_page
    controller = window.artwork_lookup_controller
    found = _candidates(2)
    controller._set_artwork_follow_best(False)
    window._artwork_discovery = ArtworkDiscovery(
        release=None, candidates=found, context_id=candidate_id
    )
    controller._render_artwork_candidate_gallery(found)
    controller.on_artwork_candidate_selected(-1)
    assert window.review_selection.artwork_candidate is None
    assert page.proposed_cover_art_status.text() == "Choose one of the 2 covers found below."
    assert page.cover_candidate_strip.isVisible()


def test_a_search_that_found_nothing_says_so(qtbot: Any, tmp_path: Path) -> None:
    window, _candidate = _window(qtbot, tmp_path)
    page = window.review_page
    controller = window.artwork_lookup_controller
    controller._cover_search_state = "searched"
    controller._render_artwork_candidate_gallery(())
    caption = page.proposed_cover_art_status.text()
    assert caption.startswith("No other covers were found.")
    assert STALE not in caption.lower()
    assert page.cover_candidate_strip.isHidden()


def test_the_caption_texts_are_plain_and_never_point_at_nothing() -> None:
    assert proposed_cover_status_text("none", 0) == NO_COVER_PROPOSED_TEXT
    assert proposed_cover_status_text("searching", 0) == "Looking for other covers…"
    assert proposed_cover_status_text("searched", 0).startswith("No other covers were found.")
    assert proposed_cover_status_text("stopped", 0).startswith("The cover search did not finish.")
    assert "Online lookups are off" in proposed_cover_status_text("none", 0, online_lookups=False)
    assert proposed_cover_status_text("searched", 1) == (
        "Choose the cover found below to propose it."
    )
    assert proposed_cover_status_text("searching", 4) == "Choose one of the 4 covers found below."
    for state in ("none", "searching", "searched", "stopped"):
        for found in (0, 1, 3):
            text = proposed_cover_status_text(state, found)  # type: ignore[arg-type]
            assert STALE not in text.lower()
            assert "below" not in text or found > 0
