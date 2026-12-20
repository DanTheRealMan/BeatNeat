"""Trial formatting for labels that live outside a translated sentence."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from PySide6.QtCore import QDate, QLocale, QTime

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import charts, home_activity, home_workspace, review_messages, window_text


@pytest.mark.parametrize(
    ("language", "empty"),
    [
        ("de", "Hier ist nichts zu tun"),
        ("fr", "Rien à faire ici"),
        ("es", "Aquí no hay nada pendiente"),
    ],
)
def test_draft_formats_local_clocks_and_sizes_without_changing_the_process(
    language: str, empty: str
) -> None:
    local = datetime(2026, 12, 18, 20, 18, 7).astimezone()
    utc = local.astimezone(UTC)
    locale = QLocale(language)
    day = locale.toString(QDate(2026, 12, 18), QLocale.FormatType.ShortFormat)
    clock = locale.toString(QTime(20, 18, 7), QLocale.FormatType.ShortFormat)
    before = QLocale().name()
    with using_catalog(load_catalog(language)):
        assert charts.format_bytes(3760) == "3,76 KB"
        assert charts.format_percent(2.5) == "2,5%"
        assert charts.format_value(1234567, "tracks") == locale.toString(1234567)
        assert window_text.format_bytes(1536) == "1,5 KiB"
        assert window_text.format_duration(1.25, "seconds") == "1,2 s"
        assert home_activity.short_time(utc) == clock
        assert home_workspace.format_when(utc, utc + timedelta(days=3)) == f"{day} {clock}"
        assert window_text.local_stamp(utc.replace(tzinfo=None)) == f"{day} {clock}"
        assert window_text.local_stamp(utc, seconds=True) == f"{day} 20:18:07"
        assert review_messages.HOME_NONE_BELOW() == empty
        assert QLocale().name() == before
    assert QLocale().name() == before


def test_english_keeps_windows_time_and_each_original_precision() -> None:
    local = datetime(2026, 12, 18, 20, 18, 7).astimezone()
    clock = QLocale.system().toString(QTime(20, 18, 7), QLocale.FormatType.ShortFormat)
    assert home_activity.short_time(local) == clock
    assert charts.format_bytes(3760) == "3.76 KB"
    assert charts.format_bytes(512) == "512 bytes"
    assert charts.format_value(1234567, "tracks") == "1,234,567"
    assert charts.format_percent(2.5) == "2.5%"
    assert window_text.format_duration(1.25, "seconds") == "1.2 s"
    assert window_text.format_bytes(1536) == "1.5 KiB"
    assert window_text.local_stamp(local) == "2026-12-18 20:18"
    assert window_text.local_stamp(local, seconds=True) == "2026-12-18 20:18:07"
    assert review_messages.HOME_NONE_BELOW() == "Nothing below needs you"


@pytest.mark.parametrize(
    ("language", "heading", "new", "notice"),
    [
        ("en", "1 needs you", "2 new", "1 notice"),
        ("de", "1 offen", "2 neu", "1 Hinweis"),
        ("fr", "1 à traiter", "2 nouveautés", "1 avis"),
        ("es", "1 pendiente", "2 novedades", "1 aviso"),
    ],
)
def test_activity_and_library_alerts_have_local_counts(
    language: str, heading: str, new: str, notice: str
) -> None:
    from beatneat.ui.needs_you import NeedsSummary

    with using_catalog(load_catalog(language)):
        summary = NeedsSummary(needs=1, notices=1, failed=1, unseen=2, titles=("x",))
        assert summary.text == f"{heading} · {new}"
        assert notice in summary.accessible_name
        assert new in summary.accessible_name
        assert heading in summary.tooltip
        assert "• x" in summary.tooltip
        assert NeedsSummary(notices=1).heading == notice
        assert NeedsSummary(needs=1234).short_text == (
            "1,234" if language == "en" else QLocale(language).toString(1234)
        )
        if language == "en":
            assert summary.accessible_name == "Needs you: 1 item, 1 failed, 2 new, 1 notice"
            assert NeedsSummary(needs=2).heading == "2 need you"
        else:
            assert "Needs you" not in summary.accessible_name
            assert "Click to see" not in summary.tooltip
