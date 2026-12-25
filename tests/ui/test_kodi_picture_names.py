"""A new file beside an ignored picture must be clear before saving."""

from tests.ui.test_kodi_album_cover_tool import DEVICE, Service, _item, _progress, _tool


def test_confirmation_names_the_picture_that_stays_in_the_folder() -> None:
    tool = _tool()
    item = _item(1)
    item["ignored_names"] = ["COVER.JPG"]
    item["reason"] = "Kodi doesn't show COVER.JPG. Save folder.jpg beside it."
    service = Service(item)
    rows = tool.audit(service, _progress, lambda: False, query=DEVICE).rows
    why = tool.why(rows[0])
    assert "no cover file that Kodi shows" in why.text
    assert ("Stays as it is", "COVER.JPG") in why.facts
    preview = tool.preview(service, rows, query=DEVICE)
    assert preview.spec is not None
    words = preview.spec.plain_text()
    assert "COVER.JPG" in words and "folder.jpg" in words
    # It stays, so it isn't under Now, where the old value is struck through.
    (row,) = preview.spec.rows
    assert "COVER.JPG" not in (row.before or "") and "COVER.JPG" in (row.after or "")
    assert "Kodi artist picture" in tool.description and "artist.jpg" in tool.description
    service.changes = {"ignored_names": []}
    assert tool.preview(service, rows, query=DEVICE).spec is None
