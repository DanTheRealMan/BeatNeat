"""A new file beside an ignored picture must be clear before saving."""

from tests.ui.test_kodi_album_cover_tool import DEVICE, Service, _item, _progress, _tool


def test_confirmation_names_the_picture_that_stays_in_the_folder() -> None:
    tool = _tool()
    item = _item(1)
    item["ignored_names"] = ["COVER.JPG"]
    item["reason"] = "Kodi doesn't show COVER.JPG. Save folder.jpg beside it."
    service = Service(item)
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    assert "COVER.JPG" in rows[0].why
    preview = tool.preview(service, rows, query=DEVICE)
    assert preview.spec is not None
    words = preview.spec.plain_text()
    assert "COVER.JPG" in words and "folder.jpg" in words
    assert "Kodi artist picture" in tool.description and "artist.jpg" in tool.description
    service.changes = {"ignored_names": []}
    assert tool.preview(service, rows, query=DEVICE).spec is None
