"""The totals and notices on Home keep separate meanings."""

from datetime import UTC, date, datetime

from PySide6.QtWidgets import QLabel, QPushButton

from beatneat.application.library_analytics import HealthShare, HomeHealth
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.home_configuration_panel import ConfigurationPanel
from beatneat.ui.home_dashboard import LibraryFigures, StatusRow, ordered_needs
from beatneat.ui.home_decisions import DecisionsPanel
from beatneat.ui.home_health import HomeHealthPanel
from beatneat.ui.theme import SPACE, stylesheet_for_theme


def test_decision_verbs_have_room_on_both_sides_between_the_cards(qtbot):
    panel = DecisionsPanel()
    qtbot.addWidget(panel)
    panel.setStyleSheet(stylesheet_for_theme("light"))
    panel.resize(1200, 640)
    panel.show()
    qtbot.waitUntil(lambda: panel.review_stage.isVisible() and not panel.compact)
    cards = panel.review_stage, panel.approved_stage, panel.written_stage
    words = panel.findChildren(QLabel, "homeDecisionLinkWord")
    assert len(words) == 2
    for word, left, right in zip(words, cards[:2], cards[1:], strict=True):
        start = left.mapTo(panel, left.rect().topRight()).x() + 1
        end = right.mapTo(panel, right.rect().topLeft()).x()
        x = word.mapTo(panel, word.rect().topLeft()).x()
        assert word.width() >= word.fontMetrics().horizontalAdvance(word.text())
        assert min(x - start, end - x - word.width()) >= SPACE[1]
        assert abs((x - start) - (end - x - word.width())) <= 1


def test_four_totals_and_their_two_contexts(qtbot):
    figures = LibraryFigures()
    qtbot.addWidget(figures)
    figures.show()
    health = HomeHealth(
        datetime.now(UTC),
        300000,
        (HealthShare("with_cover", "Cover", 300000, 300000),),
        (("mp3", 300000),),
        ((date.today(), 4),),
        lossless_share=HealthShare("lossless", "Lossless", 1234, 300000),
        recent_changes=15,
        trend_days=30,
    )
    figures.set_pipeline(300000, 299998, 289000)
    figures.set_health(health)
    cards = figures._cards
    assert tuple(cards) == ("library", "identified", "with_cover", "fingerprinted")
    assert cards["identified"].figure.text() == "289,000"
    assert "11,000 left to identify" in cards["identified"].detail.text()
    assert "no cover missing" in cards["with_cover"].detail.text()
    assert "2 left to fingerprint" in cards["fingerprinted"].detail.text()
    panel = HomeHealthPanel()
    qtbot.addWidget(panel)
    panel.set_health(health)
    assert panel.lossless.text() == "Lossless: 1,234 of 300,000 tracks"
    assert panel.written.text() == "15 written in the last 30 days"
    panel.set_health(None)
    assert panel.written.isHidden() and panel.lossless.isHidden()
    figures.set_pipeline(300000, None, None)
    assert "289,000" not in cards["identified"].accessibleName()


def test_waiting_is_not_a_failure_and_unchecked_is_not_clear(qtbot):
    panel = ConfigurationPanel()
    qtbot.addWidget(panel)
    queue = StatusRow(
        "Kodi",
        "Waiting",
        "Waiting",
        "attention",
        destination="kodi_waiting",
        action="Send…",
        need="Kodi",
        icon="server",
    )
    backup = StatusRow("Backup", "Missing", "Missing", "attention", destination="backups")
    disk = StatusRow("Drive", "Low", "Low", "attention", destination="disk_space")
    rows = (queue, backup, disk)
    assert ordered_needs(rows) == (disk, backup)
    panel.set_rows(rows)
    assert len(panel.need_rows()) == 2
    assert panel._ready.accessibleName() == "1 ready to send"
    opened = []
    panel.activated.connect(opened.append)
    panel._ready.rows()[0].fix_button.click()
    assert opened == ["kodi_waiting"]
    panel.set_rows((StatusRow("Data", "", "", "ok"), StatusRow("Drive", "", "", off=True)))
    assert panel._ready.isHidden() and panel._all_working.isHidden()


def test_german_decisions_fit_even_on_the_first_narrow_paint(qtbot):
    with using_catalog(load_catalog("de")):
        panel = DecisionsPanel()
        qtbot.addWidget(panel)
        panel.setStyleSheet(appearance_stylesheet("light", "medium"))
        panel.set_pipeline(21, 4)
        panel.set_written(7, 7)
        panel.resize(880, 900)
        panel.show()
        qtbot.waitUntil(lambda: panel.review_button.isVisible() and not panel.compact)
        panel.resize(430, 900)
        panel.grab()
        for button in panel.findChildren(QPushButton):
            if button.isVisible() and button.text():
                assert button.width() >= button.sizeHint().width(), button.objectName()
                assert button.geometry().right() < button.parentWidget().width()
