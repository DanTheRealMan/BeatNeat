"""Paths too long to write (0.8.x, unreleased; part T): the write-target rule and the setting.

``write_target`` is the one rule every write that keeps a path follows (Review, Full Auto, the
genre repair, the carry tools): the current path when it is safe and fits, otherwise the
standard name shortened to fit (``over_long_paths`` ``shorten``) or a refusal of this file only.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import pytest

from beatneat.application import settings_profile
from beatneat.application.over_long_paths import (
    PLEX_NOTE,
    SKIPPED_MESSAGE,
    KeptPathRefused,
    RootIndex,
    WriteTarget,
    attention_line,
    classify_current_path,
    fit_summary,
    free_fitting_target,
    held_path_refusal,
    naming_metadata,
    over_long_policy,
    write_target,
)
from beatneat.config import UserSettings

ROOT = Path(Path.cwd().anchor) / "Music"
METADATA = naming_metadata(
    title="Does Your Chewing Gum Lose Its Flavour (On The Bedpost Overnight)",
    artist="Lonnie Donegan & His Skiffle Group",
    album_artist="Various Artists",
    album="Dr. Demento 20th Anniversary Collection",
    track_number=5,
    track_total=None,
)
STANDARD = (
    "Lonnie Donegan & His Skiffle Group - Does Your Chewing Gum Lose Its Flavour (On The Bedpost "
    "Overnight).mp3"
)
FOLDER = (
    "MainMusic\\Various Artists\\Dr. Demento 20th Anniversary Collection; The Greatest Novelty "
    "Records of All Time, Disc 1"
)
LONG_NAME = (
    "05 Lonnie Donegan & His Skiffle Group & Lonnie Donegan - Does Your Chewing Gum Lose Its "
    "Flavour (on the Bedpost Overnight).mp3"
)


def _source(relative: str) -> Path:
    return ROOT.joinpath(*PureWindowsPath(relative).parts)


def _target(relative: str, **kwargs: Any) -> WriteTarget:
    arguments: dict[str, Any] = {
        "source": _source(relative),
        "library_root": ROOT,
        "mode": "keep_current",
        "template": "{artist} - {title}.mp3",
        "metadata": METADATA,
        "include_disc_when_single": True,
    }
    arguments.update(kwargs)
    return write_target(**arguments)


def test_a_kept_path_that_fits_is_kept() -> None:
    target = _target(f"{FOLDER}\\05 Short.mp3")
    assert target.relative == PureWindowsPath(FOLDER, "05 Short.mp3")
    assert not target.renamed_to_fit and target.fit_document(ROOT) is None


@pytest.mark.parametrize(
    ("relative", "reason"),
    [(r"Incoming/Album\Track.mp3", "unsafe_name"), (r"Incoming\Mixes/Track.mp3", "unsafe_folder")],
)
def test_keep_current_refuses_literal_backslashes_but_allows_a_deliberate_new_path(
    relative: str, reason: str
) -> None:
    # Use POSIX components on every test host. The target planner performs no filesystem access.
    root = PurePosixPath("/Library")
    source = root / relative

    with pytest.raises(KeptPathRefused, match="literal backslash") as caught:
        _target("Track.mp3", source=source, library_root=root)
    assert caught.value.reason == reason

    change = _target(
        "Track.mp3",
        source=source,
        library_root=root,
        mode="standardized",
        template="{album_artist}/{album}/{disc_track} - {title}.mp3",
    )
    assert change.relative.parts[:2] == (METADATA.album_artist, METADATA.album)
    assert root.joinpath(*change.relative.parts) != source


def test_the_donegan_file_is_renamed_to_fit_in_its_folder() -> None:
    target = _target(f"{FOLDER}\\{LONG_NAME}")
    assert target.renamed_to_fit
    assert target.relative == PureWindowsPath(FOLDER, STANDARD)
    document = target.fit_document(ROOT)
    assert document is not None
    assert (document["from"], document["to"], document["length"]) == (LONG_NAME, STANDARD, 242)
    assert document["new_length"] <= 240 and not document["folders_changed"]


def test_skip_refuses_the_file_with_the_setting_reason() -> None:
    with pytest.raises(KeptPathRefused) as caught:
        _target(f"{FOLDER}\\{LONG_NAME}", over_long="skip")
    assert caught.value.reason == "path_too_long"
    assert str(caught.value) == SKIPPED_MESSAGE == "Skipped: the path is too long (setting)."
    document = caught.value.document("x.mp3")
    assert (document["length"], document["limit"]) == (242, 240)


def test_a_locked_file_name_in_an_over_long_path_takes_the_standard_name() -> None:
    target = _target(f"{FOLDER}\\{LONG_NAME}", mode="standardized", keep_filename=True)
    assert target.renamed_to_fit and target.relative.name == STANDARD
    with pytest.raises(KeptPathRefused):
        _target(f"{FOLDER}\\{LONG_NAME}", mode="standardized", keep_filename=True, over_long="skip")
    # A locked name that fits stays.
    kept = _target(f"{FOLDER}\\05 Short.mp3", mode="standardized", keep_filename=True)
    assert kept.relative.name == "05 Short.mp3" and not kept.renamed_to_fit


def test_a_folder_template_renames_into_its_folders() -> None:
    target = _target(
        f"{FOLDER}\\{LONG_NAME}", template="{album_artist}/{album}/{disc_track} - {title}.mp3"
    )
    assert target.renamed_to_fit
    assert target.relative.parts[0] == "Various Artists"
    assert target.fit_document(ROOT)["folders_changed"] is True  # type: ignore[index]


def test_a_standardized_write_of_an_over_long_path_is_an_ordinary_rename() -> None:
    target = _target(f"{FOLDER}\\{LONG_NAME}", mode="standardized", over_long="skip")
    assert target.relative.name == STANDARD and not target.renamed_to_fit


def test_an_unsafe_folder_is_refused_and_a_safe_odd_spelling_is_kept() -> None:
    with pytest.raises(KeptPathRefused) as caught:
        _target("Greatest Hits...\\05 Short.mp3")
    assert caught.value.reason == "unsafe_folder"
    kept = _target("MainMusic\\Kid Rock\\Any Given Sunday\\09 F__k That.mp3")
    assert kept.relative.name == "09 F__k That.mp3" and not kept.renamed_to_fit


def test_a_taken_shortened_name_gets_the_first_free_number() -> None:
    target = _target(f"{FOLDER}\\{LONG_NAME}")
    taken = {str(ROOT.joinpath(*target.relative.parts))}
    numbered = free_fitting_target(
        target,
        source=_source(f"{FOLDER}\\{LONG_NAME}"),
        library_root=ROOT,
        exists=lambda path: str(path) in taken,
    )
    assert numbered.relative.name == STANDARD.replace(".mp3", " (2).mp3")
    with pytest.raises(KeptPathRefused) as caught:
        free_fitting_target(
            target,
            source=_source(f"{FOLDER}\\{LONG_NAME}"),
            library_root=ROOT,
            exists=lambda _path: True,
        )
    assert caught.value.reason == "fit_name_taken"


def test_the_duplicates_removal_holds_a_kept_copy_whose_path_is_too_long() -> None:
    held = held_path_refusal(_source(f"{FOLDER}\\{LONG_NAME}"), ROOT, UserSettings())
    assert held is not None and held["reason"] == "path_too_long"
    assert "Shorten names" in held["message"] and held["length"] == 242
    assert held_path_refusal(_source(f"{FOLDER}\\05 Short.mp3"), ROOT, UserSettings()) is None


def test_classification_and_the_health_line() -> None:
    roots = RootIndex.of([ROOT])
    settings = UserSettings()
    long_path = str(_source(f"{FOLDER}\\{LONG_NAME}"))
    assert classify_current_path(long_path, roots, settings) == ("path_too_long", 242, 240)
    # The most specific root decides: below MainMusic the same file is 232 characters.
    assert classify_current_path(long_path, [ROOT, ROOT / "MainMusic"], settings) is None
    assert classify_current_path(str(_source("MainMusic\\a\\F__k.mp3")), roots, settings) is None
    assert classify_current_path(str(_source("MainMusic\\.hidden.mp3")), roots, settings) == (
        "hidden_name",
        len("MainMusic\\.hidden.mp3"),
        240,
    )
    assert classify_current_path(str(ROOT.parent / "Elsewhere" / "x.mp3"), roots, settings) is None
    assert attention_line(0) is None
    assert attention_line(1) == "1 file has a path too long to write"
    assert attention_line(2) == "2 files have paths too long to write"


def test_fit_summary_counts_renamed_and_skipped_files() -> None:
    summary = fit_summary(
        [
            {"path": "a\\x.mp3", "target_path": "a\\y.mp3"},
            {"path": "a\\z.mp3", "target_path": "a\\z.mp3"},
        ],
        [{"path": "b.mp3", "reason": "path_too_long"}, {"path": "c.mp3", "reason": "other"}],
    )
    assert summary["renamed_to_fit_count"] == 1
    assert summary["renamed_to_fit"][0]["to"] == "y.mp3"
    assert summary["skipped_path_too_long"] == 1 and summary["plex_note"] == PLEX_NOTE
    assert fit_summary([], [])["plex_note"] is None


def test_the_setting_lives_everywhere_and_v74_profiles_predate_it(tmp_path: Path) -> None:
    from beatneat.application.settings_profile import (
        PROFILE_SCHEMA,
        V08XP2_PROFILE_FIELDS,
        V08XT_PROFILE_FIELDS,
        SettingsProfileError,
        SettingsProfileService,
    )
    from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
    from beatneat.ui.setting_details import SETTING_DETAILS
    from beatneat.ui.settings_layout import placement

    assert UserSettings().over_long_paths == "shorten"
    assert over_long_policy(UserSettings(over_long_paths="skip")) == "skip"
    with pytest.raises(ValueError):
        UserSettings.model_validate({"over_long_paths": "truncate"})
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert set(V08XT_PROFILE_FIELDS) == {"over_long_paths"}
    details = SETTING_DETAILS["over_long_paths"]
    assert details.option_values() == {"shorten", "skip"}
    text = " ".join(details.texts())
    assert "240" in text and "Pip Mallory" in text and "duplicates removal" in text
    assert "(dt)" not in text
    (reference,) = [row for row in SETTINGS_REFERENCE if row.field == "over_long_paths"]
    assert reference.control == "overLongPathsComboBox"
    where = placement("over_long_paths")
    assert (where.group, where.section) == ("names", "files")

    service = SettingsProfileService()
    target = tmp_path / "profile.json"
    service.export(UserSettings(over_long_paths="skip"), target)
    document: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["over_long_paths"] == "skip"
    assert service.preview_import(target, UserSettings()).settings.over_long_paths == "skip"
    # A v74 profile (0.8.21 to 0.8.23) predates it: the current value stays.
    document["schema"] = "mp3-cleaner-settings-profile-v74"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        settings_profile.V0838_PROFILE_FIELDS
        | settings_profile.V0839_PROFILE_FIELDS
        | settings_profile.V0840_PROFILE_FIELDS
        | settings_profile.V0841CXQ_PROFILE_FIELDS
        | settings_profile.V0842CXY_PROFILE_FIELDS
        | settings_profile.V0843_PROFILE_FIELDS
        | settings_profile.V0844_PROFILE_FIELDS
        | settings_profile.V0845LV_PROFILE_FIELDS
        | settings_profile.V0846TP_PROFILE_FIELDS
        | settings_profile.V0846DW_PROFILE_FIELDS
        | settings_profile.V0847GT_PROFILE_FIELDS
        | settings_profile.V0849TK_PROFILE_FIELDS
        | settings_profile.V0850PN_PROFILE_FIELDS
        | settings_profile.V0851SS_PROFILE_FIELDS
        | settings_profile.V0852_HOME_PROFILE_FIELDS
        | settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | settings_profile.V0853_PROFILE_FIELDS
        | settings_profile.V0854_PROFILE_FIELDS
        | settings_profile.V0856_PROFILE_FIELDS
        | settings_profile.V0858_PROFILE_FIELDS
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
    document["settings"]["duplicate_copies_analysis_workers"] = 3
    del document["settings"]["over_long_paths"]
    # One v75 with part F (identification fixes): a v74 profile names neither set.
    for field in settings_profile.V08XF_PROFILE_FIELDS:
        del document["settings"][field]
    del document["settings"]["plex_rename_user_data_carry"]  # v76 is newer still
    # v77 is newer still
    for field in (
        settings_profile.V08XC_PROFILE_FIELDS
        | settings_profile.V08XD_PROFILE_FIELDS
        | settings_profile.V08XY_PROFILE_FIELDS
        | settings_profile.V08XH_PROFILE_FIELDS
        | settings_profile.V08XZ_PROFILE_FIELDS
        | settings_profile.V08XAC_PROFILE_FIELDS
        | settings_profile.V0836LM_PROFILE_FIELDS
        | settings_profile.V0836DQ_PROFILE_FIELDS
        | settings_profile.V0837_PROFILE_FIELDS
    ):
        del document["settings"][field]
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = service.preview_import(target, UserSettings(over_long_paths="skip"))
    assert kept.settings.over_long_paths == "skip"
    assert not any(change.field == "over_long_paths" for change in kept.changes)
    # ... and it may not name it.
    document["settings"]["over_long_paths"] = "shorten"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        service.preview_import(target, UserSettings())
    assert not set(V08XP2_PROFILE_FIELDS) & set(V08XT_PROFILE_FIELDS)


def test_files_renamed_to_fit_are_synchronized_with_plex() -> None:
    from beatneat.automation.isolated_writes import sync_renamed

    calls: list[tuple[list[Path], bool]] = []

    class Service:
        def _automatic_plex_after_apply(
            self, paths: list[Path], *, scan_required: bool
        ) -> dict[str, Any]:
            calls.append((paths, scan_required))
            return {"status": "accepted"}

    service: Any = Service()
    assert sync_renamed(service, {"renames": []}) is None
    assert sync_renamed(service, {"renames": [{"from": "a.mp3", "to": "b.mp3"}]}) == {
        "status": "accepted"
    }
    assert calls == [([Path("b.mp3")], True)]

    class Failing:
        def _automatic_plex_after_apply(self, paths: list[Path], **_kwargs: Any) -> None:
            raise RuntimeError("Plex refused")

    failed = sync_renamed(Failing(), {"renames": [{"from": "a.mp3", "to": "b.mp3"}]})  # type: ignore[arg-type]
    assert failed == {"status": "failed", "message": "Plex refused"}
