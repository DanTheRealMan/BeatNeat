"""0.8.59: a user's own folder names are never product rules or defaults.

The folders that name no artist, album or source are generic defaults plus the user's own
settings: Library container folders (``library_container_folders``) and the intake folders
(``intake_folders``). Content classes and the embedded-identity check read them from settings.
"""

from __future__ import annotations

import os

from beatneat.application.content_classes import content_policy
from beatneat.config import UserSettings
from beatneat.domain import content_class as cc
from beatneat.domain.embedded_identity import identity_conflict, specific_folders
from beatneat.domain.placeholder_tags import (
    DEFAULT_LIBRARY_CONTAINER_FOLDERS,
    generic_folder_names,
)

OWNER_NAMES = ("unfiled", "filed", "player copies")


def test_the_defaults_name_none_of_a_users_own_folders() -> None:
    folded = {name.casefold() for name in DEFAULT_LIBRARY_CONTAINER_FOLDERS}
    assert not folded & set(OWNER_NAMES)
    assert "music" in folded and "my music" in folded
    assert not set(UserSettings().library_container_folders.casefold().split(", ")) & set(
        OWNER_NAMES
    )


def test_generic_folder_names_join_the_containers_and_the_intake_folders() -> None:
    names = generic_folder_names("Music, Bucket", ["D:\\Media\\Incoming", "E:/New/", "F:\\"])
    assert names == ("Music", "Bucket", "Incoming", "New")
    assert generic_folder_names(None) == DEFAULT_LIBRARY_CONTAINER_FOLDERS


def _facts(path: str) -> cc.ContentFacts:
    return cc.ContentFacts(path=path, title=None, artist=None, album=None, album_artist=None)


def test_a_folder_names_a_clip_source_unless_the_settings_list_it() -> None:
    facts = _facts("D:\\Media\\Bucket\\clip 01.mp3")
    assert cc.source_of(facts) == "Bucket"
    policy = content_policy(UserSettings(library_container_folders="Music, Bucket"))
    assert cc.fold("Bucket") in policy.generic_names
    assert cc.source_of(facts, generic_names=policy.generic_names) is None
    # An intake folder must be absolute on the platform the settings are saved on.
    bucket = "D:\\Media\\Bucket" if os.name == "nt" else "/media/Bucket"
    intake = content_policy(UserSettings(intake_folders=[bucket]))
    assert cc.source_of(facts, generic_names=intake.generic_names) is None


def test_the_embedded_identity_check_skips_the_users_own_folders() -> None:
    assert specific_folders(["Bucket", "Spoon"]) == ("Bucket", "Spoon")
    assert specific_folders(["Bucket", "Spoon"], ("bucket",)) == ("Spoon",)
    common = {
        "tag_title": "Everlong",
        "tag_artist": "Foo Fighters",
        "tag_album": "The Colour and the Shape",
        "filename": "07 Another Song.mp3",
        "ids": ("AcoustID id",),
    }
    # A specific folder that names neither the artist nor the album is a conflict...
    assert identity_conflict(folders=("Bucket",), **common) is not None  # type: ignore[arg-type]
    # ...unless it is one of the user's own container or intake folders.
    assert (
        identity_conflict(folders=("Bucket",), generic_folders=("Bucket",), **common)  # type: ignore[arg-type]
        is None
    )
