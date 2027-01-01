"""Narrow Review and keyboard searches keep the user's choice."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from beatneat.ui.playlist_builder_parts import (
    BY_FIELD,
    TO_EXISTING,
    PlaylistDestination,
    PlaylistOrder,
)


def test_tab_does_not_choose_a_playlist(qtbot):
    panel = PlaylistDestination()
    qtbot.addWidget(panel)
    panel.set_targets(
        [{"rating_key": key, "title": "Dance"} for key in ("91", "92")],
        file_available=False,
        default_folder="",
    )
    panel.buttons[TO_EXISTING].click()
    panel.show()
    qtbot.waitExposed(panel)
    edit = panel.playlist.lineEdit()
    for text in ("Dan", panel.playlist.itemText(0)):
        edit.setFocus()
        edit.selectAll()
        QTest.keyClicks(edit, text)
        QTest.keyClick(edit, Qt.Key.Key_Tab)
        qtbot.wait(10)
        assert panel.playlist_key is None
        panel.playlist.setCurrentIndex(1)
        assert panel.playlist_key == "92"


@pytest.mark.parametrize("which", ["field", "then_field"])
def test_only_matching_fields_are_offered(qtbot, which):
    panel = PlaylistOrder()
    qtbot.addWidget(panel)
    panel.order.setCurrentIndex(panel.order.findData(BY_FIELD))
    panel.field.setCurrentIndex(panel.field.findData("energy"))
    panel.show()
    qtbot.waitExposed(panel)
    combo = getattr(panel, which)
    edit = combo.lineEdit()
    edit.setFocus()
    edit.selectAll()
    QTest.keyClicks(edit, "key")
    assert edit.text() == "key"
    assert combo.completer().completionCount() == 1
    assert combo.completer().popup().isVisible()
    QTest.keyClick(edit, Qt.Key.Key_Down)
    QTest.keyClick(edit, Qt.Key.Key_Return)
    assert combo.currentData() == "musical_key"
    assert edit.text() == "Musical key"


def test_narrow_review_can_switch_between_queue_and_proposal(qtbot):
    from beatneat.ui.review_workspace import ReviewWorkspace

    page = ReviewWorkspace()
    qtbot.addWidget(page)
    page.resize(590, 660)
    page.show()
    page.proposal_content.setMinimumWidth(650)
    page.apply_split()
    assert page.queue_panel.isHidden() or page.workspace_splitter.sizes()[0] >= 200
    if page.queue_panel.isHidden():
        page.queue_toggle_button.click()
    assert page.workspace_splitter.sizes()[0] >= 200
    page.queue_toggle_button.click()
    assert page.queue_panel.isHidden() and page.inspector_panel.isVisible()
    page.queue_toggle_button.click()
    assert page.workspace_splitter.sizes()[0] >= 200


def test_search_body_names_topic_and_sentence_and_clears_it(qtbot):
    from beatneat.ui.documentation_contents import DocumentationContents
    from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS

    tree = DocumentationContents()
    qtbot.addWidget(tree)
    tree.populate(DOCUMENTATION_SECTIONS)
    for term, address in (("Backup strategy", "apply"), ("BeatNeat inventories", "overview")):
        topic = tree._items[address]
        tree.filter(term)
        assert not topic.isHidden()
        assert term in topic.text(0) and topic.text(0).startswith(tree._sections[address].title)
        assert "<b>" not in topic.text(0)
    tree.filter("no-such-word")
    assert topic.isHidden()
    tree.filter("")
    assert topic.text(0) == tree._sections["overview"].title


def test_playlist_page_opens_on_the_list_before_building_the_arranger(qtbot):
    from beatneat.ui.playlist_builder_parts import PlaylistDestination
    from beatneat.ui.playlists_page import PlaylistsPage

    page = PlaylistsPage(lambda: None)
    qtbot.addWidget(page)
    assert page.body is page.picker
    assert not page.findChildren(PlaylistDestination)
    assert "arrange_body" not in vars(page)
    assert page.arrange_body is page.arrange_body


def test_explicit_choice_identifies_the_row_even_if_a_title_looks_numbered(qtbot):
    panel = PlaylistDestination()
    qtbot.addWidget(panel)
    panel.set_targets(
        [
            {"rating_key": key, "title": title}
            for key, title in (("90", "Dance · #91"), ("91", "Dance"), ("92", "Dance"))
        ],
        file_available=False,
        default_folder="",
    )
    panel.buttons[TO_EXISTING].click()
    panel.show()
    qtbot.waitExposed(panel)
    combo = panel.playlist
    edit = combo.lineEdit()
    edit.setFocus()
    QTest.keyClicks(edit, "Dan")
    matches = combo.completer().popup()
    assert matches.isVisible()
    matches.setCurrentIndex(matches.model().index(1, 0))
    QTest.keyClick(edit, Qt.Key.Key_Return)
    assert panel.playlist_key == "91"
