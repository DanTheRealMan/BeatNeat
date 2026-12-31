"""0.9.10: Ask Deezer in Settings, and the line that says since when Deezer hasn't answered."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QLabel

from beatneat.application import provider_runtime as runtime
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.http import ProviderHttpError
from beatneat.providers.presence import AWAY_TRIES
from beatneat.ui import review_messages as words
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.provider_rate_settings import ProviderRateSettingsGroup


def _factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _silence(factory: SessionFactory) -> datetime:
    """Deezer has refused every request on three different days."""

    presence = runtime._deezer_presence(factory)
    since = datetime.now().astimezone() - timedelta(days=3)

    def refused() -> dict[str, object]:
        raise ProviderHttpError("Provider returned HTTP 410.", status=410, retryable=False)

    for index in range(AWAY_TRIES):
        moment = since + timedelta(days=min(index, 2))
        with pytest.raises(ProviderHttpError):
            presence.ask(refused, now=lambda moment=moment: moment)
    return since


def test_the_switch_saves_and_is_above_the_deezer_rate(qtbot: Any, tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    switch = window.findChild(QCheckBox, "askDeezerCheckBox")
    assert switch is not None and switch.isChecked()
    assert SETTINGS_BY_FIELD["deezer_enabled"].control == switch.objectName()
    assert SETTINGS_BY_FIELD["deezer_enabled"].label == "Ask Deezer"
    status = window.findChild(QLabel, "deezerSilentStatus")
    assert status is not None and status.isHidden()

    switch.setChecked(False)
    window.save_settings()
    with factory() as session:
        assert UserSettingsRepository(session).load().deezer_enabled is False
    again = MainWindow(factory)
    qtbot.addWidget(again)
    reloaded = again.findChild(QCheckBox, "askDeezerCheckBox")
    assert reloaded is not None and not reloaded.isChecked()


def test_settings_say_since_when_deezer_has_not_answered(qtbot: Any, tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    since = _silence(factory)
    window.banners.follow_provider_credentials()
    status = window.findChild(QLabel, "deezerSilentStatus")
    assert status is not None and not status.isHidden()
    assert status.text() == (
        f"Deezer hasn't answered since {words.HOME_DATE(date=since.date())}. "
        "BeatNeat tries it once a day, and searches don't wait for it. You can turn it off here."
    )
    # Nothing to say while it isn't asked, nor once it answers.
    switch = window.findChild(QCheckBox, "askDeezerCheckBox")
    assert switch is not None
    switch.setChecked(False)
    assert status.isHidden()
    switch.setChecked(True)
    assert not status.isHidden()
    runtime._deezer_presence(factory).ask(
        lambda: {"data": []}, now=lambda: datetime.now().astimezone()
    )
    window.banners.check_provider_credentials()
    assert status.isHidden()


def test_a_page_built_later_knows_the_silence(qtbot: Any) -> None:
    since = datetime(2027, 1, 4, 12, 0).astimezone()
    group = ProviderRateSettingsGroup(UserSettings(), since)
    qtbot.addWidget(group.deezer_row)
    assert not group.deezer_silent.isHidden()
    group.set_values(UserSettings(deezer_enabled=False))
    assert group.deezer_silent.isHidden() and group.values()["deezer_enabled"] is False
