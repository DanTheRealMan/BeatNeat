"""One folder and one song, from settings through the comparison."""

import os
from pathlib import Path

import pytest
from tests.ui import test_inbox_look as look
from tests.unit.automation import test_inbox_answer_albums as albums

from beatneat.automation import inbox_answer
from beatneat.ui.inbox_answers import Compare

pages = look.pages
shelf, world = albums.shelf, albums.world


@pytest.mark.parametrize(
    "pages",
    [("light", "en", "medium"), ("dark", "en", "medium")],
    ids=["daylight", "midnight"],
    indirect=True,
)
def test_a_different_choice_can_go_ahead(pages, request, shelf, monkeypatch):
    # The surrounding demo window substitutes its own list of folders.
    monkeypatch.setattr(inbox_answer, "InboxRules", type(shelf.world.rules))
    old, song = albums.pair(shelf, album="Singles")
    window = pages.window
    window.resize(1440, 900)
    inbox = pages.inbox()
    item = dict(
        albums.run.arrivals_list(shelf.service)["items"][0],
        library_path=str(old[1]),
        new={"Format": "MP3, 320 kbit/s", "Tags": "Singles", "Folder": song.parent.name},
        old={"Format": "MP3, 128 kbit/s", "Tags": "Coastlines", "Folder": old[1].parent.name},
    )
    page = Compare(item, inbox._folder.choices, inbox.ctx, service=lambda: shelf.service)
    inbox.show_page(page)
    page.tags.setCurrentIndex(page.tags.findData("new"))
    page.picks.cards["new"].button.click()
    for state in ("refused", "allowed"):
        allowed = state == "allowed"
        if allowed:
            page.tags.setCurrentIndex(page.tags.findData("old"))
        pages.qtbot.waitUntil(
            lambda: not page._reader.busy and not page._preview.busy, timeout=15000
        )
        assert page.confirm.isEnabled() == allowed, page.promise.words.said
        card = page.picks.cards["new"]
        assert (card.note.said == albums.SHORT) == (not allowed)
        assert (albums.SHORT in card.button.accessibleDescription()) == (not allowed)
        assert all(c.button.isEnabled() for c in page.picks.cards.values())
        look.settle()
        scroll = page.view.verticalScrollBar()
        scroll.setValue(scroll.maximum())
        look.settle()
        if folder := os.environ.get("BEATNEAT_ALBUM_PICTURES"):
            name = f"{request.node.callspec.id}-{state}.png"
            assert window.grab().save(str(Path(folder) / name))
    page.reject()
