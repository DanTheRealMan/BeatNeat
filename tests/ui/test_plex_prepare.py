"""The Plex comparison waits on Home. Choosing it goes through the ordinary sync page."""

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v08xo_plex_after_writes import (
    _accept,
    _apply_review,
    _record_plex,
    _seed,
    _window,
)
from tests.ui.test_v099d_plex_sync import _update, opened

from beatneat.ui.content_preferences import _saved_value
from beatneat.ui.settings_overviews.splits import rows

__all__ = ["opened"]


def test_prepare_uses_the_same_setting_and_explains_the_choice(qtbot: Any) -> None:
    from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QWidget

    from beatneat.config import UserSettings
    from beatneat.ui.plex_policy_settings import PlexPolicySettingsGroup

    parent = QWidget()
    qtbot.addWidget(parent)
    group = PlexPolicySettingsGroup(UserSettings(), ("plex_sync_mode",))
    group.add_rows(QFormLayout(parent))
    mode = parent.findChild(QComboBox, "plexSyncModeComboBox")
    note = parent.findChild(QLabel, "plexPrepareNote")
    assert mode.currentData() == "manual" and note.isHidden()
    mode.setCurrentIndex(mode.findData("prepare"))
    assert mode.currentText() == "Prepare and show me"
    assert group.values() == {"plex_sync_mode": "prepare"}
    assert mode.accessibleDescription() == note.text() and not note.isHidden()


def test_prepared_comparison_is_rechecked_before_the_single_question(opened: Any) -> None:
    opened.plex.scope = {"merge_album_splits": False}
    opened.page.prepared = True
    opened.page.compare_button.click()
    opened.ended()
    assert opened.page.review.sent and not opened.page.table.rows.chosen
    assert not opened.page.apply_button.isEnabled()
    for row in opened.page.review.sent:
        if row.kind != "split":
            opened.page.table.rows.tick(row, True)
    opened.answers.accept = False
    _update(opened)
    assert len(opened.plex.previews) == 3
    assert len(opened.specs) == 1 and opened.plex.sent == []
    opened.plex.old.update(dict.fromkeys(opened.plex.previews[0], "Changed"))
    _update(opened)
    assert len(opened.specs) == 1 and opened.plex.sent == []


def test_home_waits_for_approval_and_never_uses_library_selection(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, factory = _seed(tmp_path, "prepare", plex_sync_mode="prepare")
    calls = _record_plex(monkeypatch)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, factory)
    settings = window._user_settings
    assert _saved_value(settings, "plex_sync_mode") == "Prepare and show me"
    assert "Prepare and show me" in {row.text for row in rows(settings)}
    _apply_review(qtbot, window)
    qtbot.waitUntil(lambda: bool(calls.calls), timeout=20000)
    assert calls.phases() == ["preview"]
    assert calls.calls[0][1] == (seeded.source_path,)
    qtbot.waitUntil(lambda: window.banners.banner("plex_prepared") is not None)
    window.close()

    again = _window(qtbot, seeded, factory)
    again._plex_verified_configuration = again._plex_configuration_signature(again._user_settings)
    qtbot.waitUntil(lambda: again.banners.banner("plex_prepared") is not None, timeout=20000)
    banner = again.banners.banner("plex_prepared")
    assert banner is not None
    banner.spec.actions[0].callback()
    assert again.plex_sync_controller.chosen_tracks == (seeded.source_path,)
    qtbot.waitUntil(lambda: len(calls.calls) > 1 and again._plex_sync_thread is None, timeout=20000)
    assert "execute" not in calls.phases()
    again.close()


def test_read_only_home_shows_saved_waiting_work_without_comparing_or_writing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db.plex_preparation import preparation_stamp

    seeded, factory = _seed(tmp_path, "prepare-reader", plex_sync_mode="prepare")
    calls = _record_plex(monkeypatch)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, factory)
    _apply_review(qtbot, window)
    qtbot.waitUntil(lambda: window.banners.banner("plex_prepared") is not None, timeout=20000)
    stamp = preparation_stamp(factory)
    window.close()

    reader = _window(qtbot, seeded, factory)
    monkeypatch.setattr(type(reader), "database_writer_state", property(lambda _self: "read_only"))
    reader.plex_sync_controller.preparation.check()
    qtbot.waitUntil(lambda: reader.banners.banner("plex_prepared") is not None, timeout=6000)
    assert calls.phases() == ["preview"] and preparation_stamp(factory) == stamp
    reader.close()
