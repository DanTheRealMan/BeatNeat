"""Hidden search suggestions and high-DPI pictures must not fill the window's memory."""

from threading import Event
from unittest.mock import Mock
from weakref import ref

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QLineEdit

from beatneat.ui import albums_controller, cover_pictures, local_suggestions
from beatneat.ui.local_choices import Names


def test_only_visible_picker_keeps_its_index(qtbot, monkeypatch):
    edit = QLineEdit("sample")
    qtbot.addWidget(edit)
    edit.show()
    picker = local_suggestions.inventory_picker(edit, "search", sessions=Mock())
    index = local_suggestions.Index(
        [Names([("sample", "Sample", 1)]), Names([]), Names([]), Names([])], [], {}
    )
    read = Mock(return_value=index)
    monkeypatch.setattr(local_suggestions, "_read_index", read)
    edit.setSelection(1, 3)
    choices = picker.source("sam")(Event())
    assert choices and picker.source("sample")(Event()) == choices
    assert read.call_count == 1
    edit.hide()
    edit.show()
    assert edit.text() == "sample" and edit.selectedText() == "amp"
    assert picker.source("sample")(Event()) == choices
    assert read.call_count == 2


def test_cover_cache_evicts_by_bytes_and_by_recency(qtbot, monkeypatch):
    owner = QLineEdit()
    qtbot.addWidget(owner)
    monkeypatch.setattr(cover_pictures, "PICTURE_BYTES", 2 * 64 * 64 * 4, raising=False)
    pictures = cover_pictures.CoverPictures(owner)
    image = QImage(64, 64, QImage.Format.Format_RGB32)
    image.fill(0)
    pictures._decoded("", [(("a", 64), image), (("b", 64), image)])
    assert pictures.pixmap("a", b"", 64) is not None
    pictures._decoded("", [(("c", 64), image)])
    assert list(pictures._kept) == [("a", 64), ("c", 64)]
    pictures.discard()
    assert not pictures._kept


def test_leaving_a_large_search_spreads_the_release_over_event_loop_turns(qtbot, monkeypatch):
    edit = QLineEdit()
    qtbot.addWidget(edit)
    edit.show()
    picker = local_suggestions.inventory_picker(edit, "search", sessions=Mock())
    held = []

    class Labels(list):
        pass

    def read(*_args):
        labels = Labels([("sample", "Sample", 1)] * 50_000)
        held.append(ref(labels))
        return local_suggestions.Index([Names(labels), Names([]), Names([]), Names([])], [], {})

    monkeypatch.setattr(local_suggestions, "_read_index", read)
    assert picker.source("sample")(Event())
    edit.hide()
    assert held[0]() is not None
    qtbot.waitUntil(lambda: held[0]() is None)


def test_album_thumbnails_drop_the_metadata_with_the_picture(qtbot, monkeypatch):
    owner = QLineEdit()
    qtbot.addWidget(owner)
    monkeypatch.setattr(albums_controller, "THUMBNAIL_BYTES", 64 * 64 * 4, raising=False)
    thumbnails = albums_controller.AlbumThumbnails(owner, Mock(), None)
    image = QImage(64, 64, QImage.Format.Format_RGB32)
    image.fill(0)
    try:
        for token in ("a", "a", "b"):
            thumbnails._on_done(0, [albums_controller.ThumbnailResult(token, token, image, Mock())])
            assert list(thumbnails._memory) == [token]
            assert list(thumbnails._meta) == [token]
        thumbnails.forget(["b"])
        assert not thumbnails._memory and not thumbnails._meta
    finally:
        thumbnails.shutdown()
