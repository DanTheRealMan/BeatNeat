"""What the quality card can say before a scan and before all files are checked."""

from datetime import UTC, datetime
from typing import Any

from PySide6.QtWidgets import QLabel
from tests.ui.test_v0859_home_quality import _panel

from beatneat.application.home_overview import HomeOverview
from beatneat.application.unreadable_files import HealthFingerprints
from beatneat.db.home_overview_repository import LibraryStatusCounts
from beatneat.ui.home_quality import decode_item
from beatneat.ui.home_workspace import HomeWorkspace


def test_no_green_checks_in_an_empty_library(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.show()
    now = datetime.now(UTC)
    home.set_overview(HomeOverview(LibraryStatusCounts(0, 0, 0, None), (), now))
    panel = home.health_panel
    panel.set_paths_line(None, checked=True)
    panel.set_fingerprint_facts(HealthFingerprints())
    assert panel.quality.isHidden()
    home.set_overview(HomeOverview(LibraryStatusCounts(4, 1, 1, now), (), now))
    assert not panel.quality.isHidden()


def test_partial_checks_keep_the_count_without_an_all_clear(qtbot: Any) -> None:
    panel = _panel(qtbot)
    quality = panel.quality
    panel.set_fingerprint_facts(HealthFingerprints(never=90))
    caption = quality.good_heading.findChild(QLabel, "homeQualityGroupLabel")
    assert caption.text() == "OTHER CHECKS"
    assert "All good" not in quality.good_heading.accessibleName()
    assert "healthy" not in quality.toggle.accessibleName()
    assert not quality.empty.isVisible()
    assert "90 never checked" in panel.readable_chip.text()
    assert not panel.fingerprints_chip.isVisible()
    panel.set_fingerprint_facts(HealthFingerprints())
    assert caption.text() == "OTHER CHECKS"  # Albums are still being read.
    panel.set_albums_line("Every album has a cover", counts=(0, 0, 1))
    assert caption.text() == "ALL GOOD"
    assert quality.empty.isVisible()


def test_partial_decode_is_unfinished_even_with_no_known_failures() -> None:
    item = decode_item(None, checked=True, verified=23, in_scope=90)
    assert item.state == "unknown"
    assert "23 of 90" in item.note
    assert decode_item(None, checked=True, verified=90, in_scope=90).state == "ok"
