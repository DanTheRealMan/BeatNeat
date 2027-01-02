"""The existing-playlist permission stays on the receiving machine."""

from __future__ import annotations

from copy import deepcopy
from typing import cast

import pytest

from beatneat.application.settings_profile import (
    V0858_PROFILE_FIELDS,
    V0859_PROFILE_FIELDS,
    V0860_PROFILE_FIELDS,
    V0861_PROFILE_FIELDS,
    V0862_PROFILE_FIELDS,
    V0863_PROFILE_FIELDS,
    V0864_PROFILE_FIELDS,
    V0865_PLEX_FOLLOWUP_PROFILE_FIELDS,
    V0910_PROFILE_FIELDS,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0920_PROFILE_FIELDS,
    V0940_PROFILE_FIELDS,
    V0950_PROFILE_FIELDS,
    V0960_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings


def test_previous_profile_import_preserves_v99_choices_on_the_receiving_machine() -> None:
    service = SettingsProfileService()
    source = UserSettings(
        review_album_mode="on",
        plex_playlist_refresh_existing=True,
        artwork_allow_artist_images_without_licence=True,
        mood_review_low_confidence=True,
    )
    document = service.portable_document(source)
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    machine_local = {
        "plex_playlist_refresh_existing",
        "artwork_allow_artist_images_without_licence",
        "mood_review_low_confidence",
    }
    exported = cast("dict[str, object]", document["settings"])
    assert exported["review_album_mode"] == "on"
    assert machine_local.isdisjoint(exported)
    assert machine_local <= set(cast("list[str]", document["preserved_on_import"]))

    old = deepcopy(document)
    old["schema"] = "mp3-cleaner-settings-profile-v98"
    cast("dict[str, object]", old["settings"]).pop("review_album_mode")
    cast("dict[str, object]", old["settings"]).pop("library_checkup_deep_schedule")
    for field in (
        V0858_PROFILE_FIELDS
        | V0859_PROFILE_FIELDS
        | V0860_PROFILE_FIELDS
        | V0861_PROFILE_FIELDS
        | V0862_PROFILE_FIELDS
        | V0863_PROFILE_FIELDS
        | V0864_PROFILE_FIELDS
        | V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | V0910_PROFILE_FIELDS
        | V0920_PROFILE_FIELDS
        | V0940_PROFILE_FIELDS
        | V0950_PROFILE_FIELDS
        | V0960_PROFILE_FIELDS
        | V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        cast("dict[str, object]", old["settings"]).pop(field)
    for field in machine_local:
        cast("list[str]", old["preserved_on_import"]).remove(field)
    current = UserSettings(plex_playlist_refresh_existing=False)
    assert service.preview_document(old, current).settings.plex_playlist_refresh_existing is False
    preserved = service.preview_document(old, source).settings
    assert preserved.plex_playlist_refresh_existing is True
    assert preserved.artwork_allow_artist_images_without_licence is True
    assert preserved.mood_review_low_confidence is True
    assert preserved.review_album_mode == "on"

    cast("dict[str, object]", old["settings"])["plex_playlist_refresh_existing"] = True
    with pytest.raises(SettingsProfileError, match="portable settings field set"):
        service.preview_document(old, current)
