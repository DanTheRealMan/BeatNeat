"""Home's Library quality lines, Needs you then All good (0.8.59).

The checks under Changes per week are grouped: the ones that need you first, as rows with an
icon, a label, a count and their action; then the healthy ones folded into green chips that
unfold into rows. Every line keeps its words, numbers and action; amber stays on Shorten names
alone (it previews a rename of files).
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QPushButton
from sqlalchemy import text

from beatneat.application.decode_damage import HealthDecode, health_decode
from beatneat.application.unreadable_files import HealthFingerprints
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.home_health import WRAP_BELOW, HomeHealthPanel
from beatneat.ui.home_quality import (
    GOOD_ORDER,
    NEEDS_ORDER,
    SPECS,
    QualityItem,
    albums_item,
    checkup_item,
    decode_item,
    leading_count,
    paths_item,
    recovery_item,
    retry_item,
    splits_item,
    unreadable_item,
)
from beatneat.ui.shell_wiring import ShellWiring
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

RECOVERY = "Recovery folder: 31,204 files · 182.4 GiB · 41% of its disk free · measured 12 min ago"


# -- the facts ---------------------------------------------------------------------------------


def test_each_line_becomes_a_label_a_count_and_a_detail() -> None:
    assert leading_count("1,204 findings") == 1204
    assert leading_count("Every album has a cover") is None
    assert checkup_item("38 findings · 2 days ago · Genres, 14") == QualityItem(
        "needs",
        "38 findings · 2 days ago · Genres, 14",
        "Check-up findings",
        38,
        "Checked 2 days ago · most in Genres (14)",
    )
    assert checkup_item("0 findings · Just now").state == "ok"
    assert checkup_item("0 findings · Just now").detail == "No findings · checked just now"
    assert checkup_item(None).state == "hidden"
    no_cover = albums_item("794 albums have no cover", (794, 112, 2_431))
    assert (no_cover.state, no_cover.title, no_cover.count) == (
        "needs",
        "Albums with no cover",
        794,
    )
    assert no_cover.detail == "112 more have tracks without a cover · 2,431 albums"
    some = albums_item("12 albums have tracks without a cover", (0, 12, 2_431))
    assert (some.title, some.count, some.detail) == (
        "Albums with tracks without a cover",
        12,
        "2,431 albums",
    )
    assert albums_item("Every album has a cover (2,431 albums)", (0, 0, 2_431)).state == "ok"
    assert albums_item("No albums yet", (0, 0, 0)).state == "unknown"
    assert albums_item("Reading albums…").state == "unknown"
    assert albums_item("794 albums have no cover").count == 794  # without the counts
    unreadable = unreadable_item("61 files BeatNeat can't read (24 copy-protected)", checked=True)
    assert (unreadable.state, unreadable.count, unreadable.detail) == (
        "damaged",
        61,
        "24 copy-protected",
    )
    decode = decode_item(HealthDecode(damaged=9, undecodable=3).line, checked=True)
    assert (decode.state, decode.count) == ("damaged", 12)
    assert decode.detail == "3 can't be decoded · 9 have damage inside the audio"
    assert decode_item(HealthDecode(damaged=1).line).detail == "1 has damage inside the audio"
    paths = paths_item("2 files have paths too long to write")
    assert (paths.title, paths.count) == ("Paths too long to write", 2)
    assert retry_item("210 files failed to fingerprint on an older version of BeatNeat").count
    assert splits_item("3 albums are split in Plex after BeatNeat's writes").count == 3
    assert recovery_item(RECOVERY).state == "ok"
    assert recovery_item(RECOVERY).detail.startswith("31,204 files · 182.4 GiB")
    assert recovery_item("Recovery folder: not measured yet").state == "unknown"
    assert recovery_item("Recovery folder: being measured in the background").state == "unknown"
    assert recovery_item(None).state == "hidden"


def test_a_check_that_found_nothing_is_all_good_only_when_it_ran() -> None:
    for function in (paths_item, retry_item, unreadable_item, decode_item, splits_item):
        assert function(None, checked=True).state == "ok"  # type: ignore[operator]
        assert function(None).state == "hidden"  # type: ignore[operator]


def test_the_unreadable_detail_counts_each_kind_largest_first() -> None:
    facts = HealthFingerprints(
        unreadable=61, by_kind={"not_audio": 16, "drm_protected": 24, "audio_all_zero": 21}
    )
    assert facts.unreadable_detail == "24 copy-protected (DRM) · 21 all zeros · 16 not audio"
    assert HealthFingerprints().unreadable_detail == ""


def test_the_full_decode_check_counts_as_run_once_it_has_a_result(
    qtbot: Any, tmp_path: Path
) -> None:
    """0.8.64: a result about a current Library file's bytes, not any stored row."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    assert health_decode(factory).checked is False
    with factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO decode_verifications (normalized_path, path, size_bytes, "
                "modified_time_ns, verify_version, status, rules, header_wrong, "
                "measurement_document, findings_document, verified_at, verify_seconds) VALUES "
                "('m:/music/a.mp3', 'M:\\Music\\a.mp3', 1, 1, 'decode-verify-v1', 'verified', "
                "'standard', 0, '{}', '[]', '2026-11-26T00:00:00+00:00', 0.5)"
            )
        )
    assert health_decode(factory).checked is False
    with factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
                "modified_time_ns, status, discovered_at, artwork_count, audio_integrity_state, "
                "metadata_state, fingerprint_state) VALUES ('M:\\Music\\a.mp3', "
                "'m:/music/a.mp3', 'a.mp3', 1, 1, 'available', '2026-11-26T00:00:00+00:00', 0, "
                "'not_checked', 'read', 'not_started')"
            )
        )
    facts = health_decode(factory)
    assert facts.checked is True and facts.line is None
    assert (facts.verified, facts.in_scope) == (1, 1)
    # Home's read carries the numbers to the chip under All good.
    read = ShellWiring._read_home_quality(factory, UserSettings(), lambda *_progress: None)
    assert read.decode_checked is True and read.decode_verified == (1, 1)
    panel = HomeHealthPanel(show_meters=False)
    qtbot.addWidget(panel)
    panel.set_decode_line(None, checked=True, verified=1, in_scope=1)
    assert "1 of 1 files verified" in panel.decode_chip.toolTip()


# -- the card ----------------------------------------------------------------------------------


def _panel(qtbot: Any) -> HomeHealthPanel:
    panel = HomeHealthPanel(show_meters=False)
    qtbot.addWidget(panel)
    panel.setStyleSheet(stylesheet_for_theme("light"))
    panel.resize(552, 900)
    panel.show()
    return panel


def _board(panel: HomeHealthPanel) -> None:
    """The board's library: four checks need you, four are all good."""

    panel.set_checkup_line("38 findings · 2 days ago · Genres, 14")
    panel.set_albums_line("794 albums have no cover", counts=(794, 112, 2_431))
    panel.set_paths_line("2 files have paths too long to write", checked=True)
    panel.set_fingerprint_facts(
        HealthFingerprints(
            unreadable=61, by_kind={"drm_protected": 24, "audio_all_zero": 21, "not_audio": 16}
        )
    )
    panel.set_decode_line(None, checked=True)
    panel.set_splits_line(None, checked=True)
    panel.set_recovery_line(RECOVERY)


def test_what_needs_you_comes_first_then_the_healthy_checks_as_chips(qtbot: Any) -> None:
    panel = _panel(qtbot)
    _board(panel)
    quality = panel.quality
    assert quality.needs() == ("unreadable", "checkup", "albums", "paths")
    assert quality.good() == ("retry", "decode", "splits", "recovery")
    assert quality.needs_count.text() == "4" and quality.good_count.text() == "4"
    # The rows, in their order, each with its label, count, detail and action.
    rows = [panel.row(key) for key in quality.needs()]
    assert all(row.isVisible() for row in rows)
    tops = [row.geometry().top() for row in rows]
    assert tops == sorted(tops)
    unreadable = panel.unreadable_line
    assert unreadable.title.text() == "Files BeatNeat can't read"
    assert unreadable.count.text() == "61"
    assert unreadable.detail.text() == "24 copy-protected (DRM) · 21 all zeros · 16 not audio"
    assert unreadable.text() == "61 files BeatNeat can't read (24 copy-protected)"
    assert unreadable.accessibleName() == (
        "61 files BeatNeat can't read (24 copy-protected). Show files"
    )
    assert panel.albums_line.detail.text() == "112 more have tracks without a cover · 2,431 albums"
    # The healthy checks: folded green chips, their rows hidden.
    for key in quality.good():
        assert panel.chip(key).isVisible() and not panel.row(key).isVisible()
        assert panel.chip(key).property("state") == "ok"
    assert [panel.chip(key).text() for key in quality.good()] == [
        "Fingerprints",
        "Full decode check",
        "Plex albums",
        "Recovery folder",
    ]
    assert "31,204 files" in panel.recovery_chip.toolTip()
    assert panel.chip("checkup").isHidden()  # it needs you: a row, not a chip
    assert quality.toggle.text() == "Show 4"
    assert panel.snapshot_label.isHidden()  # no snapshot handed in yet


def test_damaged_files_are_red_and_the_rest_a_red_outline(qtbot: Any) -> None:
    panel = _panel(qtbot)
    _board(panel)
    tokens = THEME_TOKENS["light"]
    unreadable, checkup = panel.unreadable_line, panel.checkup_line
    assert unreadable.count.property("tone") == "damaged"
    assert checkup.count.property("tone") == "needs"
    danger = QColor(tokens["danger"])
    assert unreadable.icon.palette().color(QPalette.ColorRole.WindowText) == danger
    assert unreadable.count.palette().color(QPalette.ColorRole.WindowText) == danger
    assert checkup.count.palette().color(QPalette.ColorRole.WindowText) == danger
    assert checkup.icon.palette().color(QPalette.ColorRole.WindowText) == QColor(tokens["text2"])
    ok = QColor(tokens["ok"])
    assert panel.fingerprints_chip.palette().color(QPalette.ColorRole.WindowText) == ok


def test_amber_stays_on_shorten_names_alone(qtbot: Any) -> None:
    panel = _panel(qtbot)
    _board(panel)
    tokens = THEME_TOKENS["light"]
    buttons = panel.findChildren(QPushButton)
    assert not [button for button in buttons if button.property("kind") == "write"]
    writes = [button for button in buttons if button.property("writes")]
    assert writes == [panel.shorten_button]
    amber = QColor(tokens["write_text"])
    assert panel.shorten_button.palette().color(QPalette.ColorRole.ButtonText) == amber
    assert not panel.shorten_button.icon().isNull()  # the pencil
    for button in (panel.albums_button, panel.unreadable_button, panel.checkup_button):
        assert button.palette().color(QPalette.ColorRole.ButtonText) == QColor(tokens["accent"])


def test_tab_walks_the_card_in_the_order_it_reads(qtbot: Any) -> None:
    panel = _panel(qtbot)
    _board(panel)
    chain = [
        panel.unreadable_button,
        panel.checkup_button,
        panel.albums_button,
        panel.shorten_button,
        panel.quality.toggle,
        panel.fingerprints_chip,
        panel.decode_chip,
        panel.splits_chip,
        panel.recovery_chip,
    ]
    for before, after in pairwise(chain):
        assert before.nextInFocusChain() is after


def test_every_action_still_opens_its_place_from_a_row_or_a_chip(qtbot: Any) -> None:
    panel = _panel(qtbot)
    _board(panel)
    with qtbot.waitSignal(panel.shorten_requested, timeout=2_000):
        qtbot.mouseClick(panel.shorten_button, Qt.MouseButton.LeftButton)
    with qtbot.waitSignal(panel.unreadable_requested, timeout=2_000):
        qtbot.mouseClick(panel.unreadable_button, Qt.MouseButton.LeftButton)
    with qtbot.waitSignal(panel.recovery_settings_requested, timeout=2_000):
        qtbot.mouseClick(panel.recovery_chip, Qt.MouseButton.LeftButton)
    with qtbot.waitSignal(panel.decode_verify_requested, timeout=2_000):
        panel.decode_chip.setFocus()
        qtbot.keyClick(panel.decode_chip, Qt.Key.Key_Return)
    with qtbot.waitSignal(panel.split_albums_requested, timeout=2_000):
        panel.splits_chip.click()
    with qtbot.waitSignal(panel.retry_fingerprints_requested, timeout=2_000):
        panel.fingerprints_chip.click()


def test_show_unfolds_the_healthy_checks_into_rows_and_stays_unfolded(qtbot: Any) -> None:
    panel = _panel(qtbot)
    _board(panel)
    quality = panel.quality
    qtbot.mouseClick(quality.toggle, Qt.MouseButton.LeftButton)
    assert quality.details_open and quality.toggle.text() == "Hide details"
    for key in quality.good():
        row = panel.row(key)
        assert row.isVisible() and not panel.chip(key).isVisible()
        assert row.title.text() == SPECS[key].healthy and row.icon.key == "check"
        assert row.icon.property("tone") == "ok" and row.count.isHidden()
    assert panel.recovery_line.detail.text().startswith("31,204 files · 182.4 GiB")
    assert panel.decode_line.detail.text() == "No files failed the full decode check"
    # A new read keeps the choice; a fixed check moves from Needs you to All good.
    panel.set_paths_line(None, checked=True)
    assert quality.details_open
    assert "paths" in quality.good() and panel.paths_line.title.text() == "Paths"
    assert panel.paths_line.isVisible() and panel.paths_line.count.isHidden()
    qtbot.mouseClick(quality.toggle, Qt.MouseButton.LeftButton)
    assert not quality.details_open and quality.toggle.text() == "Show 5"
    assert panel.paths_chip.isVisible() and not panel.paths_line.isVisible()


def test_unfolding_refits_recent_activity_beside_the_card(qtbot: Any) -> None:
    from beatneat.ui.home_workspace import HomeWorkspace

    home = HomeWorkspace()
    qtbot.addWidget(home)
    panel = home.health_panel
    _board(panel)
    home._activity_fit.stop()
    panel.quality.toggle.click()
    assert panel.quality.details_open and home._activity_fit.isActive()


def test_with_nothing_to_do_one_quiet_line_says_so(qtbot: Any) -> None:
    panel = _panel(qtbot)
    panel.quality.set_snapshot("Statistics from today 9:10 AM")
    panel.set_checkup_line("0 findings · 3 h ago")
    panel.set_albums_line("Every album has a cover (2,431 albums)", counts=(0, 0, 2_431))
    panel.set_paths_line(None, checked=True)
    panel.set_fingerprint_facts(HealthFingerprints())
    panel.set_decode_line(None, checked=True)
    panel.set_splits_line(None, checked=True)
    panel.set_recovery_line(RECOVERY)
    quality = panel.quality
    assert quality.needs() == ()
    assert quality.good() == GOOD_ORDER
    assert quality.empty.isVisible() and quality.empty_title.text() == "Nothing below needs you"
    assert quality.empty_caption.text() == "Statistics from today 9:10 AM · check-up 3 h ago"
    assert quality.needs_count.text() == "0" and quality.needs_count.property("tone") == "none"
    assert quality.toggle.text() == "Show 8"
    assert not quality.snapshot_label.isVisible()  # the time is in the quiet line instead


def test_a_check_that_could_not_run_shows_nothing_as_before(qtbot: Any) -> None:
    panel = _panel(qtbot)
    panel.set_paths_line(None)
    panel.set_fingerprint_lines(None, None)
    panel.set_decode_line(None)
    panel.set_splits_line(None)
    panel.set_recovery_line(None)
    panel.set_checkup_line(None)
    for key in ("paths", "retry", "unreadable", "decode", "splits", "recovery", "checkup"):
        assert panel.row(key).isHidden() and panel.chip(key).isHidden()
    # Retries turned off: older failures are neither listed nor called all good.
    panel.set_fingerprint_facts(HealthFingerprints(outdated=3, retry_offered=False))
    assert panel.retry_line.isHidden() and panel.fingerprints_chip.isHidden()
    assert panel.readable_chip.isVisible()  # no unreadable files: that check is all good


def test_every_number_of_a_busy_library_is_on_the_card(qtbot: Any) -> None:
    panel = _panel(qtbot)
    panel.set_checkup_line("1,204 findings · 5 days ago · Genres, 1,018")
    panel.set_albums_line("794 albums have no cover", counts=(794, 112, 2_431))
    panel.set_paths_line("17 files have paths too long to write", checked=True)
    panel.set_fingerprint_facts(
        HealthFingerprints(outdated=210, unreadable=61, by_kind={"drm_protected": 24})
    )
    panel.set_decode_line(HealthDecode(damaged=9, undecodable=3).line, checked=True)
    panel.set_splits_line("3 albums are split in Plex after BeatNeat's writes", checked=True)
    panel.set_recovery_line("Recovery folder: not measured yet")
    quality = panel.quality
    assert quality.needs() == NEEDS_ORDER
    counts = {key: panel.row(key).count.text() for key in NEEDS_ORDER}
    assert counts == {
        "decode": "12",
        "unreadable": "61",
        "checkup": "1,204",
        "albums": "794",
        "paths": "17",
        "retry": "210",
        "splits": "3",
    }
    assert panel.checkup_line.detail.text() == "Checked 5 days ago · most in Genres (1,018)"
    assert panel.recovery_chip.isVisible() and panel.recovery_chip.property("state") == "unknown"
    assert panel.recovery_chip.glyph_shape == "circle"
    for key in NEEDS_ORDER:
        row = panel.row(key)
        assert row.accessibleName() == f"{row.text()}. {SPECS[key].action}"
        assert row.button.text() == SPECS[key].action


@pytest.mark.parametrize("width", [WRAP_BELOW - 100, WRAP_BELOW + 100])
def test_a_narrow_card_drops_each_action_under_its_detail(qtbot: Any, width: int) -> None:
    panel = _panel(qtbot)
    panel.setFixedWidth(width)
    _board(panel)
    qtbot.waitUntil(lambda: panel.width() == width)
    row = panel.albums_line
    below = width < WRAP_BELOW
    qtbot.waitUntil(
        lambda: (
            row.button.geometry().height() > 0
            and (row.button.geometry().top() >= row.detail.geometry().bottom()) is below
        )
    )
    if below:
        # Its words in line with the label's.
        offset = row.button.geometry().left() + 13 - row.title.geometry().left()
        assert abs(offset) <= 2


def test_the_snapshot_time_sits_on_the_needs_you_heading(qtbot: Any) -> None:
    from datetime import UTC, datetime

    from beatneat.application.library_analytics import HealthShare, HomeHealth

    panel = _panel(qtbot)
    _board(panel)
    taken = datetime(2026, 11, 25, 21, 40, tzinfo=UTC)
    share = HealthShare("identified", "Identified", 64, 100, None)
    panel.set_health(HomeHealth(taken, 100, (share,), (("mp3", 100),), ()), taken="yesterday")
    assert panel.snapshot_label.isVisible()
    assert panel.snapshot_label.text() == "Statistics from yesterday"
    assert "statistics saved yesterday" in panel.snapshot_label.toolTip()
    assert not panel.note.isVisible()
    panel.set_health(None)
    assert panel.note.isVisible() and "could not be read" in panel.note.text()
    assert not panel.snapshot_label.isVisible()
