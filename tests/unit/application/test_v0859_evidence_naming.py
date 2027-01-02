"""0.8.59 (part evidence-naming): Deezer is never identification evidence, and the library
container folders are a setting.

Deezer is not used for identification (its terms). Store songs as
evidence (``research_catalog_identity_evidence``) offered Apple and Deezer (``apple_deezer``);
0.8.59 retires that choice:

- a saved settings document or a settings profile that holds it reads as Apple (``apple``), the
  nearest choice that still asks a store; the writer's startup saves the converted document once
  and notes it in Activity; a profile preview lists the conversion;
- ``settings.update`` refuses it and names the replacement;
- the desktop, the settings reference and the informational offer Off and Apple only, and no Deezer
  song search exists any more.

The library container folders (folders that hold part of a library, never an artist or an album)
are configured in the setting Library container folders
(``library_container_folders``) with generic defaults, read by the misidentified-album check and
the live-show evidence.
"""

from __future__ import annotations

import json
import typing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import settings_profile
from beatneat.application.activity_feed import read_activity
from beatneat.application.hard_track_evidence import show_artist_from_path
from beatneat.application.settings_conversions import (
    TITLE,
    conversion_line,
    convert_retired_settings,
)
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.automation.service import AutomationService
from beatneat.config import RETIRED_SETTING_VALUES, AppPaths, UserSettings
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository
from beatneat.domain.placeholder_tags import (
    DEFAULT_LIBRARY_CONTAINER_FOLDERS,
    FileTags,
    folder_artist,
    library_containers,
    misidentified_reasons,
)
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.hard_track_settings import ROWS as HARD_TRACK_ROWS
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import details_markdown

FIELD = "research_catalog_identity_evidence"


@pytest.fixture
def service(tmp_path: Path) -> Any:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        yield opened
    finally:
        opened.close()


def _store_raw(service: Any, document: dict[str, object]) -> None:
    with service.session_factory.begin() as session:
        model = session.get(AppSettingModel, USER_SETTINGS_KEY)
        if model is None:
            model = AppSettingModel(key=USER_SETTINGS_KEY)
            session.add(model)
        model.value = json.dumps(document)
        model.updated_at = datetime.now(UTC)


def _stored(service: Any) -> dict[str, Any]:
    with service.session_factory() as session:
        model = session.get(AppSettingModel, USER_SETTINGS_KEY)
        assert model is not None
        return dict(json.loads(model.value))


# ---- Deezer as identification evidence ----------------------------------------------------


def test_apple_and_deezer_is_no_longer_a_choice_and_reads_as_apple() -> None:
    assert typing.get_args(UserSettings.model_fields[FIELD].annotation) == ("off", "apple")
    assert UserSettings().research_catalog_identity_evidence == "off"
    for loaded in (
        UserSettings.model_validate({FIELD: "apple_deezer"}),
        UserSettings.model_validate_json(json.dumps({FIELD: "apple_deezer"})),
    ):
        assert loaded.research_catalog_identity_evidence == "apple"
    # Other choices and other settings are untouched.
    assert UserSettings.model_validate({FIELD: "off"}).research_catalog_identity_evidence == "off"
    with pytest.raises(ValueError):
        UserSettings.model_validate({FIELD: "deezer"})
    (retired,) = RETIRED_SETTING_VALUES
    assert (retired.field, retired.retired, retired.replacement) == (FIELD, "apple_deezer", "apple")
    assert "Deezer" in retired.reason and "(a6)" not in retired.reason.casefold()


def test_the_desktop_and_the_informational_offer_off_and_apple_only() -> None:
    (row,) = [row for row in HARD_TRACK_ROWS if row.field == FIELD]
    assert [value for _label, value in row.choices] == ["off", "apple"]
    assert "Deezer" not in row.accessible
    details = SETTING_DETAILS[FIELD]
    assert details.option_values() == {"off", "apple"}
    rendered = details_markdown(SETTINGS_BY_FIELD[FIELD], details)
    assert "apple_deezer" not in rendered
    assert "Deezer is never asked to identify a song" in rendered


def test_a_saved_document_is_converted_once_with_an_activity_note(service: Any) -> None:
    document = UserSettings().model_dump(mode="json")
    document[FIELD] = "apple_deezer"
    _store_raw(service, document)
    # Every reader sees the replacement before the conversion runs.
    with service.session_factory() as session:
        assert UserSettingsRepository(session).load().research_catalog_identity_evidence == "apple"

    converted = convert_retired_settings(service.session_factory)
    assert [(value.field, value.replacement) for value in converted] == [(FIELD, "apple")]
    assert _stored(service)[FIELD] == "apple"
    rows = [
        entry for entry in read_activity(service.session_factory).entries if entry.title == TITLE
    ]
    assert len(rows) == 1
    (row,) = rows
    assert "tools" in row.filters
    assert [(track.title, track.detail) for track in row.tracks] == [
        ("Store songs as evidence", conversion_line(converted[0]))
    ]
    assert row.tracks[0].detail.startswith("Apple and Deezer is now Apple.")
    assert "apple_deezer" not in row.title + row.detail

    # Once: a converted document is not written or noted again.
    assert convert_retired_settings(service.session_factory) == ()
    again = [
        entry for entry in read_activity(service.session_factory).entries if entry.title == TITLE
    ]
    assert len(again) == 1


def test_no_conversion_without_a_retired_choice(service: Any) -> None:
    assert convert_retired_settings(service.session_factory) == ()  # no document at all
    service.update_settings({FIELD: "apple"})
    before = _stored(service)
    assert convert_retired_settings(service.session_factory) == ()
    assert _stored(service) == before
    assert not [e for e in read_activity(service.session_factory).entries if e.title == TITLE]


def test_the_servers_startup_recovery_converts_and_reports_it(service: Any) -> None:
    from beatneat import cli

    document = UserSettings().model_dump(mode="json")
    document[FIELD] = "apple_deezer"
    _store_raw(service, document)
    report = cli._run_startup_recovery(service, "test")
    assert report["settings_converted"] == [FIELD]
    assert _stored(service)[FIELD] == "apple"
    assert "settings_converted" not in cli._run_startup_recovery(service, "test")


def test_the_desktops_startup_recovery_converts_it(service: Any) -> None:
    from beatneat.ui.app import run_startup_recovery

    document = UserSettings().model_dump(mode="json")
    document[FIELD] = "apple_deezer"
    _store_raw(service, document)
    run_startup_recovery(service.session_factory, service.paths)
    assert _stored(service)[FIELD] == "apple"


def test_settings_update_refuses_the_retired_choice_and_names_its_replacement(
    service: Any,
) -> None:
    with pytest.raises(ValueError, match=r"no longer offers apple_deezer \(use apple\)"):
        service.update_settings({FIELD: "apple_deezer"})
    assert service.update_settings({FIELD: "apple"})[FIELD] == "apple"


def test_a_profile_holding_the_retired_choice_imports_as_apple_and_says_so() -> None:
    service = SettingsProfileService()
    document = service.portable_document(UserSettings())
    document["settings"][FIELD] = "apple_deezer"
    preview = service.preview_document(document, UserSettings())
    assert preview.settings.research_catalog_identity_evidence == "apple"
    assert [(value.field, value.retired) for value in preview.conversions] == [
        (FIELD, "apple_deezer")
    ]
    assert [change.field for change in preview.changes] == [FIELD]
    # A profile without it lists no conversion.
    assert service.preview_document(service.portable_document(UserSettings()), UserSettings())
    assert not service.preview_document(
        service.portable_document(UserSettings()), UserSettings()
    ).conversions


def test_an_older_profile_still_imports_and_converts() -> None:
    """A v100 profile (0.8.57) predates v101's fields and this part's set: both are stripped."""

    service = SettingsProfileService()
    document = service.portable_document(UserSettings())
    document["schema"] = "mp3-cleaner-settings-profile-v100"
    for field in (
        settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"]) - settings_profile.MOOD_REVIEW_MACHINE_LOCAL_FIELDS
    )
    document["settings"][FIELD] = "apple_deezer"
    current = UserSettings(library_container_folders="Music, Inbox")
    preview = service.preview_document(document, current)
    assert preview.settings.research_catalog_identity_evidence == "apple"
    assert preview.conversions
    # The older profile names no container folders: the current ones stay.
    assert preview.settings.library_container_folders == "Music, Inbox"


# ---- Library container folders ------------------------------------------------------------


def test_the_container_folders_are_a_validated_setting_with_generic_defaults() -> None:
    assert library_containers(UserSettings().library_container_folders) == (
        DEFAULT_LIBRARY_CONTAINER_FOLDERS
    )
    assert UserSettings(library_container_folders=" Inbox ;Music").library_container_folders == (
        "Inbox, Music"
    )
    assert UserSettings(library_container_folders="").library_container_folders == ""
    for refused in (
        "Inbox, inbox",
        "X:\\Audio\\Inbox",
        "a/b",
        ", ".join(f"F{n}" for n in range(33)),
    ):
        with pytest.raises(ValueError):
            UserSettings(library_container_folders=refused)
    assert library_containers(None) == DEFAULT_LIBRARY_CONTAINER_FOLDERS
    assert library_containers("") == ()
    assert "library_container_folders" in settings_profile.V0859_EVIDENCE_NAMING_PROFILE_FIELDS
    assert (
        settings_profile.V0859_EVIDENCE_NAMING_PROFILE_FIELDS
        <= settings_profile.V0859_PROFILE_FIELDS
    )
    assert "library_container_folders" in settings_profile._PORTABLE_FIELDS
    assert "library_container_folders" not in settings_profile._V100_PORTABLE_FIELDS


def test_the_misidentified_check_stops_at_the_configured_containers() -> None:
    album = FileTags(
        "X:\\Audio\\Inbox\\Glasshouse\\01 Paper Lanterns.mp3",
        "Paper Lanterns",
        "Juniper Vale",
        "Glasshouse",
    )
    default = misidentified_reasons([album], root="X:\\Audio")
    assert [reason["reason"] for reason in default] == ["folder_artist_disagrees"]
    assert default[0]["folder_artist"] == "Inbox"
    configured = misidentified_reasons(
        [album], root="X:\\Audio", containers=library_containers("Music, Inbox")
    )
    assert configured == ()
    # Folded comparison; a personal collection always counts; an "Artist - Album" folder still
    # names its artist inside a container.
    assert folder_artist("X:\\Audio\\INBOX\\Glasshouse\\01.mp3", containers=("inbox",)) is None
    assert folder_artist("X:\\Audio\\Alex's Music\\Glasshouse\\01.mp3", containers=()) is None
    prefixed = folder_artist(
        "X:\\Audio\\Inbox\\Juniper Vale - Glasshouse\\01.mp3", containers=("Inbox",)
    )
    assert prefixed is not None and prefixed.name == "Juniper Vale"


def test_the_live_show_act_is_never_a_container_folder() -> None:
    path = r"X:\Audio\Inbox\jv1996-05-08\d1t08.flac"
    assert show_artist_from_path(path) == "Inbox"
    assert show_artist_from_path(path, ("Inbox",)) is None
    assert show_artist_from_path(r"X:\Audio\Unsorted\jv1996-05-08\d1t08.flac") is None
    assert show_artist_from_path(r"X:\Audio\Juniper Vale\jv1996-05-08\d1t08.flac") == (
        "Juniper Vale"
    )


def test_the_poster_audit_reads_the_setting(service: Any) -> None:
    from beatneat.automation.plex_poster_operations import PlexPosterOperations

    service.update_settings({"library_container_folders": "Music, Inbox"})
    document = PlexPosterOperations(service)._settings_document(service._settings())
    assert document["library_container_folders"] == "Music, Inbox"


def test_the_setting_has_a_settings_row_and_a_full_informational() -> None:
    from beatneat.ui.settings_layout import PLACEMENTS
    from beatneat.ui.v0801_settings import CONTAINER_ROW, V0801SettingsGroup

    field = "library_container_folders"
    assert CONTAINER_ROW in V0801SettingsGroup.rows and CONTAINER_ROW.kind == "names"
    assert PLACEMENTS[field].section == "scanning"
    reference = SETTINGS_BY_FIELD[field]
    details = SETTING_DETAILS[field]
    for text in (
        details.decides,
        details.default,
        details.example,
        details.interactions,
        details.when_to_change,
        details.safety,
    ):
        assert text.strip()
    assert len(details.example) >= 80 and details.options
    assert reference.label == "Library container folders"
