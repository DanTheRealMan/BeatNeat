"""What a listener actually sees when comparing covers in Review."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QLabel, QWidget
from tests.ui.test_v0752_reviewer_artwork_ui import _image
from tests.ui.test_v0858_review_workbench import _library, _window
from tests.ui.test_v0913_cover_chooser import album

from beatneat.application.artwork_service import ArtworkCandidate
from beatneat.audio.id3_reader import EmbeddedArtworkPreview
from beatneat.config import UserSettings
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.review_album_controller import ReviewAlbumController
from beatneat.ui.review_album_covers import AlbumCoverView
from beatneat.ui.review_records import CurrentCoverRead
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.window_widgets import InteractiveArtworkLabel


def test_a_disabled_cover_keeps_its_pixels_and_cannot_be_activated(qtbot):
    from PySide6.QtGui import QPixmap

    preview = InteractiveArtworkLabel("")
    qtbot.addWidget(preview)
    preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
    preview.resize(100, 100)
    picture = QPixmap(80, 80)
    picture.fill(QColor("tomato"))
    preview.setPixmap(picture)
    preview.setEnabled(False)
    preview.show()
    assert preview.grab().toImage().pixelColor(50, 50) == QColor("tomato")
    with qtbot.assertNotEmitted(preview.activated):
        qtbot.keyClick(preview, Qt.Key.Key_Return)


def test_cover_sources_and_pixels_follow_the_displayed_evidence(qtbot, tmp_path):
    factory, paths = _library(tmp_path)
    window = _window(qtbot, factory)
    page = window.review_page
    lookup = window.artwork_lookup_controller
    data = _image("PNG", "tomato", (300, 300))
    image = QImage.fromData(data)
    current = CurrentCoverRead(EmbeddedArtworkPreview(data, "image/png", ""), image, image)
    lookup.render_current_cover_art(paths[0], current)
    assert "in the file" in page.current_cover_art_status.text()
    url = "https://example.invalid/front.png"
    source = CoverArtImage(1, url, (), ("Front",), True, False, True, None)
    candidate = ArtworkCandidate(image=source, thumbnail=None)
    body = ArtworkImageBytes(
        url=url,
        final_url=url,
        content_type="image/png",
        data=_image("PNG", "teal", (500, 500)),
        width=500,
        height=500,
    )
    for kept, approved in ((False, False), (False, True), (True, False)):
        with QSignalBlocker(page.keep_current_artwork_checkbox):
            page.keep_current_artwork_checkbox.setChecked(kept)
        lookup.render_proposed_cover_art(candidate, approved=approved, payload=body)
        assert "Cover Art Archive" in page.proposed_cover_art_status.text()
        for label, color in (
            (page.current_cover_art_preview, "tomato"),
            (page.proposed_cover_art_preview, "teal"),
        ):
            pixels = label.grab().toImage()
            assert pixels.pixelColor(pixels.rect().center()) == QColor(color)
    unknown = replace(candidate, image=replace(source, provider_name="  "))
    lookup.render_proposed_cover_art(unknown, approved=False, payload=body)
    assert "Cover Art Archive" not in page.proposed_cover_art_status.text()
    assert "·  " not in page.proposed_cover_art_status.text()


def test_toolbar_uses_the_room_before_wrapping(qtbot, tmp_path):
    register_bundled_fonts()  # As the program does. The fonts of a Linux PC are wider.
    factory, _ = _library(tmp_path)
    window = _window(qtbot, factory, review_start_state="decide")
    window.setStyleSheet(stylesheet_for_theme("light", "medium"))
    window.resize(1440, 900)
    page = window.review_page
    qtbot.waitUntil(lambda: page.review_table.model().rowCount() > 0)
    controls = [
        page.review_search_box,
        page.review_filter_count,
        page.clear_review_filter_button,
        page.review_mood_button,
        page.review_columns_button,
    ]
    for width in (1440, 1080, 1440):
        window.resize(width, 800)
        qtbot.wait(50)
        rects = [control.geometry() for control in controls if control.isVisible()]
        assert all(not a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1 :])
        if width == 1440:
            assert all(abs(r.center().y() - rects[0].center().y()) <= 1 for r in rects), rects


def test_cover_save_failure_after_switching_songs_stays_in_the_strip(qtbot):
    from beatneat.ui import messages_review as words
    from beatneat.ui.activity_strip import StripStatusLabel

    window = QWidget()
    qtbot.addWidget(window)
    window.status_label = StripStatusLabel(window)
    window.status_label.setText("Ready")
    controller = ReviewAlbumController(window)
    qtbot.addWidget(controller.strip)
    controller.view = QWidget(window)
    controller.view.note = QLabel(controller.view)
    controller.view.setEnabled(False)
    controller._activity(words.ALBUM_SAVING())
    controller._failed("save", "write failed")
    controller.select(None)
    controller._activity("Checking the next song")
    controller._activity("")
    assert window.status_label.text() == words.ALBUM_RETRY()
    assert controller.view.isEnabled()


def test_a_short_read_of_the_covers_leaves_the_last_result_in_the_strip(qtbot):
    """0.9.13: after an Apply the next song is selected. Its read took a few milliseconds, and its
    words took away "Finished · Wrote 1 track" with Undo."""

    from beatneat.ui import review_messages as shared
    from beatneat.ui.activity_strip import StripStatusLabel

    window = QWidget()
    qtbot.addWidget(window)
    window.status_label = StripStatusLabel(window)
    window.status_label.setText("Ready")
    controller = ReviewAlbumController(window)
    qtbot.addWidget(controller.strip)
    said = window.status_label.revision
    controller._reading.start()
    controller._loaded("song", None)
    qtbot.wait(controller._reading.interval() + 100)
    assert window.status_label.revision == said

    controller._reading.start()
    qtbot.waitUntil(lambda: window.status_label.text() == shared.CHOOSER_CHECKING(), timeout=5000)
    controller._loaded("song", None)
    assert window.status_label.text() == "Ready"


def test_strip_counts_stay_with_their_own_pictures(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.review_selection = SimpleNamespace(review_path=Path("song"))
    controller = ReviewAlbumController(window)
    qtbot.addWidget(controller.strip)
    controller.item = SimpleNamespace(path="song")
    doc = album() | {"tracks": 8}
    for group, n in zip(doc["covers"], (5, 2, 1), strict=True):
        group["songs"] = [{} for _ in range(n)]
    picture = QImage.fromData(_image("PNG", "tomato"))
    controller._loaded("song", (doc, ("a",), [picture, None, picture]))
    assert controller.count.text() == "This album has 3 different covers"
    labels = controller.strip.findChildren(QLabel)
    assert [label.text() for label in labels if "song" in label.text()] == ["5 songs", "1 song"]
    controller._loaded("song", (doc, ("a",), [picture, picture, picture]))
    assert [label.text() for label in labels if "song" in label.text()] == [
        "5 songs",
        "2 songs",
        "1 song",
    ]


def test_groups_have_a_divider_and_use_the_cover_quality_setting(qtbot):
    view = AlbumCoverView(
        None, service=lambda: None, settings=UserSettings(albums_small_cover_min_pixels=500)
    )
    qtbot.addWidget(view)
    doc = album() | {"album": "Sky", "tracks": 4}
    pictures = {}
    for i, (group, side) in enumerate(zip(doc["covers"], (600, 300, 500), strict=True)):
        group.update(width=side, height=side, source_path=str(i))
        for song in group["songs"]:
            song.update(reviewed=False, record_id=i)
        pictures[str(i)] = _image("PNG", "teal", (side, side))
    view.resize(1200, 680)
    view.display(doc, pictures)
    view.show()
    assert "Small" in view.chooser.grid.item(1).text()
    assert "Small" not in view.chooser.grid.item(2).text()
    pixels = view.songs.viewport().grab().toImage()
    for i in (1, 2):
        rect = view.songs.visualItemRect(view.songs.topLevelItem(i))
        point = rect.topLeft()
        point.setX(rect.center().x())
        assert pixels.pixelColor(point * pixels.devicePixelRatio()) == QColor(
            theme_tokens(view)["line"]
        )
