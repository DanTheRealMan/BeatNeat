"""A saved copy of the former Home defaults adopts the new placement."""

import json
from datetime import UTC, datetime
from pathlib import Path

from beatneat.config import HomeSection, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository

# The former default order as it reads since 0.8.59: the Waiting for you strip ("queues") is
# gone and a saved order that names it reads without it.
_OLD_ORDER: list[HomeSection] = [
    "figures",
    "quality",
    "configuration",
    "decisions",
    "jobs",
    "activity",
]


def test_only_the_preexisting_default_home_order_adopts_the_new_default(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    old = UserSettings(home_sections=_OLD_ORDER)
    # A document saved before 0.8.59 still lists the strip.
    document = old.model_dump(mode="json")
    document["home_sections"] = [_OLD_ORDER[0], "queues", *_OLD_ORDER[1:]]
    with factory.begin() as session:
        session.add(
            AppSettingModel(
                key=USER_SETTINGS_KEY,
                value=json.dumps(document),
                updated_at=datetime.now(UTC),
            )
        )
    with factory() as session:
        loaded = UserSettingsRepository(session).load()
        assert loaded.home_sections[-3:] == ["decisions", "activity", "jobs"]
    # Settings can still save the former order as an explicit preference.
    with factory.begin() as session:
        UserSettingsRepository(session).save(old)
    with factory() as session:
        assert UserSettingsRepository(session).load().home_sections == _OLD_ORDER


def test_a_custom_home_order_stays_explicit(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    custom = UserSettings(home_sections=["activity", "figures", "decisions"])
    with factory.begin() as session:
        UserSettingsRepository(session).save(custom)
    with factory() as session:
        assert UserSettingsRepository(session).load().home_sections == custom.home_sections
