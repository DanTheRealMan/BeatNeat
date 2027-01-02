"""Settings files that older versions really wrote (0.9.13).

The other tests make an old file out of today's settings. A setting that is missing in the lists
of the older versions stays in such a file, so they can't see that the real one is refused.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application.named_settings_profiles import NamedSettingsProfiles, _key
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel

# Each file is what the export of that version wrote with its default settings.
FILES = Path(__file__).with_name("settings_files")
VERSIONS = ("0.8.15", "0.8.50", "0.9.0", "0.9.5", "0.9.10", "0.9.11", "0.9.12")


def test_the_version_before_this_one_has_its_file() -> None:
    """A new version starts with the file of the one before it: export its default settings as
    that version writes them, save the file beside the others and name it above."""

    changes = (Path(__file__).parents[3] / "CHANGELOG.md").read_text(encoding="utf-8")
    _this, before = re.findall(r"^## (\d+\.\d+\.\d+) \(", changes, re.MULTILINE)[:2]
    assert before in VERSIONS


@pytest.mark.parametrize("version", VERSIONS)
def test_a_settings_file_of_an_older_version_is_read(version: str) -> None:
    here = UserSettings(tool_check_hidden_songs=True, intake_playlist="New songs")

    read = SettingsProfileService().preview_import(FILES / f"{version}.json", here)

    # 0.9.12 is the first whose file carries this setting. Without it, the choice here stays.
    assert read.settings.tool_check_hidden_songs is (version != "0.9.12")
    assert read.settings.intake_playlist == "New songs"


@pytest.mark.parametrize("version", VERSIONS)
def test_a_profile_that_an_older_version_saved_can_be_loaded(version: str, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "profiles.sqlite3"))
    saved = json.loads((FILES / f"{version}.json").read_text(encoding="utf-8"))
    with factory.begin() as session:
        session.add(
            AppSettingModel(
                key=_key("Evening"),
                value=json.dumps({"name": "Evening", "profile": saved}),
                updated_at=datetime.now(UTC),
            )
        )
    profiles = NamedSettingsProfiles(factory)

    profiles.load("Evening", profiles.preview_load("Evening").confirmation_id)

    active = profiles.report().active
    assert active is not None and active.name == "Evening"
