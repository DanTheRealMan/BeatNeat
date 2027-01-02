"""The real directory and its single, shared check-up."""

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QFrame, QLabel
from tests.ui.test_v099c_tools_page import NEVER, NOW, _audit
from tests.ui.test_v099c_tools_page import hub as hub

from beatneat.application.library_checkup import CheckupRunOverview


def test_directory_and_home_share_lines_and_folds(hub, qtbot):
    hub.show(integrity=_audit(3), artist_names=_audit(8))
    page = hub.page
    card = page.checkup_panel
    assert len(page.findChildren(QFrame, "toolsCheckupHeader")) == 1
    assert card.check_button.menu()
    hub.tools.show_duplicate_checkup_counts(6, 1)
    page.show_approvals(4)
    card.toggle.click()
    assert hub.tools.pages.currentWidget() is page
    assert len(card.page.findings.lines) == 4
    assert page.chips.count("attention") == 3
    for line in card.page.findings.lines:
        badge = page._row_facts(line.row).badge
        assert badge == card.badges[line.row].badge
        assert str(line.lead.count) in card.rows[line.row].title.text()
    assert page.rows["artist_names"].status.text() == "8 names differ"
    assert page.rows["integrity"].status.text() == "3 damaged files"
    assert page.duplicates_row.status.text() == card.rows["duplicates"].title.text()
    hub.tools.show_duplicate_checkup_counts(0, 1)
    assert len(card.rows) == page.chips.count("attention") == 3
    page.groups["audio"].header.click()
    assert card.view.folded == ("audio",)
    page.chips.buttons["attention"].click()
    assert set(hub.shown()) == {"integrity", "artist_names", "rolled_back_approvals"}
    card.toggle.click()
    assert card.body.isHidden()
    qtbot.waitUntil(lambda: not card.saving)


def test_saved_run_size_does_not_follow_later_inventory(hub):
    from dataclasses import replace

    hub.tools._apply_states(
        {"cover_facts": replace(NEVER, scope_tracks=31)}, CheckupRunOverview(300_000, 3, NOW, 5, 0)
    )
    assert "300,000 songs read" in hub.page.checkup_panel.status.text()
    hub.show(artist_names=_audit(8))
    assert "songs read" not in hub.page.checkup_panel.status.text()


def test_row_state_and_arrows_line_up(hub, qtbot):
    hub.show(integrity=_audit(3), genres=_audit(0))
    hub.tools.resize(824, 780)
    rows = hub.page.rows
    qtbot.waitUntil(lambda: rows["integrity"].isVisible())
    for key in ("integrity", "artist_names", "genres", "mood"):
        row = rows[key]
        assert abs(row._arrow.geometry().center().y() - row.rect().center().y()) <= 1
        assert (
            row.fields[2].mapTo(hub.page, QPoint()).x()
            == rows["integrity"].fields[2].mapTo(hub.page, QPoint()).x()
        )
    assert rows["genres"].status.property("mark") == "clear"
    assert rows["mood"].status.property("mark") == "never"


def test_directory_signs_and_filter_frame(hub, qtbot):
    from beatneat.ui.theme import stylesheet_for_theme

    hub.tools.setStyleSheet(stylesheet_for_theme("light"))
    hub.tools.resize(1220, 970)
    hub.show()
    page = hub.page
    frame = page.findChild(QFrame, "toolsFilterFrame")
    assert frame and all(frame.isAncestorOf(page.chips.buttons[k]) for k in ("all", "attention"))
    assert page.chips.buttons["all"].isChecked()
    assert not page.show_menu.isChecked()
    for key, shape in (
        ("artist_names", "artists"),
        ("backup_compare", "archive"),
        ("missing_albums", "record"),
        ("playlists", "playlist"),
    ):
        assert page.rows[key].tile.shape == shape
    assert page._blocks["plex_artists_albums"].tile.shape == "layers"
    for group, shape in (("review", "song_search"), ("plex", "sync_arrows")):
        panel = page.groups[group]
        assert panel.findChild(QLabel, "toolsGroupIcon").shape == shape
        assert panel._arrow.shape == "chevron_down"
    qtbot.waitUntil(lambda: page._where_note.width() > 300)
    note = page._where_note
    assert note.fontMetrics().horizontalAdvance(note.text()) <= note.width()
    assert page._where.findChild(QLabel, "toolsInfo").shape == "info_ring"
