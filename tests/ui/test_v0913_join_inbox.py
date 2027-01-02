"""An Inbox run can be opened from the Review list and followed in Activity."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from tests.ui.test_inbox_look import Pages, pages, settle  # noqa: F401

from beatneat.ui.inbox_page import Compare
from beatneat.ui.navigation_map import Workspace


@pytest.mark.parametrize(
    "pages",
    [(theme, language, "medium") for theme in ("light", "dark") for language in ("en", "de")],
    indirect=True,
    ids=["light-en", "light-de", "dark-en", "dark-de"],
)
def test_follow_an_inbox_song(pages: Pages, request: pytest.FixtureRequest):  # noqa: F811
    window = pages.window
    destination = os.environ.get("BEATNEAT_JOIN_PICTURES")
    case = request.node.callspec.id
    pages.service.songs = tuple(
        dict(row, message=row.get("reason", "")) for row in pages.service.songs
    )
    for width, height in ((1440, 900), (1080, 800)):
        window.resize(width, height)

        def picture(name: str, width: int = width) -> None:
            settle()
            if destination:
                target = Path(destination) / f"{case}-{width}-{name}.png"
                assert window.grab().save(str(target))

        pages.inbox()
        window.review_page.show_proposals_list()
        for slot in (Workspace.HOME, Workspace.LIBRARY, Workspace.REVIEW):
            window.navigation.setCurrentRow(int(slot))
            window.lazy_pages.ensure(slot)
            settle()
            picture(slot.name.lower())
        page = window.review_page
        page.review_filters_rail.list_buttons["inbox"].click()
        pages.qtbot.waitUntil(lambda page=page: not page.intake_inbox._reader.busy)
        assert page.intake_inbox.isVisible()
        assert page.intake_inbox.filed_list.number.text() == "19"
        assert window.navigation_rail.count(Workspace.REVIEW) == 5
        assert page.review_filters_rail.list_buttons["inbox"].count.text() == "5"
        picture("inbox")
        inbox = page.intake_inbox
        button = inbox.waiting._button(1, 2)
        assert button is not None and button.isEnabled()
        button.click()
        assert isinstance(inbox._page, Compare)
        pages.qtbot.waitUntil(lambda inbox=inbox: not inbox._page._reader.busy)
        picture("compare")
        pages.nothing_new()
        picture("empty")
        pages.activity()
        assert window.activity_workspace.filters.inbox.isChecked()
        picture("activity")
        pages.settings()
        picture("settings")
        page.show_proposals_list()
        window.navigation.setCurrentRow(int(Workspace.TOOLS))
        window.lazy_pages.ensure(Workspace.TOOLS)
        settle()
        assert window.tools_workspace.list_page._inbox_waits == 0
