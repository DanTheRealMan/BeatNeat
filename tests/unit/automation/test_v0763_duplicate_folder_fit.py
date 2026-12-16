"""0.7.63: duplicate copies keep the copy whose folder fits its tags within one location.

A pilot run kept "iPod-1\\F05\\REO Speedwagon - Tough Guys.mp3" (the
standard name) over "...\\REO Speedwagon\\Hi Infidelity\\06 Tough Guys.mp3", and Oasis'
"Champagne Supernova" in Barenaked Ladies' "Stunt" folder (the shorter path) over the copy in its
album's folder. Synthetic MP3s of real Layer III frames; the audit (every row: the folder index
built from them) and the removal preview (the named files: the folder index read from the
database) keep the same copy.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _audit,
    _copies,
    _mp3,
    _scan,
    library,
)

from beatneat.application.duplicate_copies import FolderIndex, load_rows
from beatneat.automation.service import AutomationService


def test_the_album_folder_copy_is_kept_over_a_scrambled_ipod_folder(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    service.update_settings({"naming_template": "{artist} - {title}.mp3"})
    backups = music / "Device Copies"
    scrambled = _mp3(
        backups / "iPod-1" / "F05" / "REO Speedwagon - Tough Guys.mp3",
        title="Tough Guys",
        artist="REO Speedwagon",
        album="Hi Infidelity",
    )
    album = backups / "Alex's Music" / "REO Speedwagon" / "Hi Infidelity" / "06 Tough Guys.mp3"
    album.parent.mkdir(parents=True)
    shutil.copy2(scrambled, album)
    _scan(service, music)

    (group,) = _copies(_audit(service))

    assert group["kept_path"] == str(album)
    kept, removed = group["members"]
    assert kept["decided_by"] == "folder_fit" and kept["folder_fit"] == "artist_album"
    assert removed["folder_fit"] == "scrambled_ipod_folder"
    assert removed["standard_name"] == 4 and kept["standard_name"] == 2
    assert "a scrambled iPod folder (F05)" in group["kept_because"]
    assert "in a scrambled iPod folder (F05)" in removed["reasons"]

    plan = service.preview_duplicate_copies_removal(paths=[scrambled, album])
    (planned,) = plan["groups"]
    assert planned["kept_path"] == str(album) and planned["remove_paths"] == [str(scrambled)]
    assert plan["settings"]["prefer_fitting_folders"] is True

    # Off: the standard file name decides again, and the confirmation binds the setting.
    service.update_settings({"duplicate_copies_prefer_fitting_folders": False})
    (before,) = _copies(_audit(service))
    assert before["kept_path"] == str(scrambled)
    assert before["members"][0]["decided_by"] == "standard_name"
    assert before["members"][0]["folder_fit"] is None
    again = service.preview_duplicate_copies_removal(paths=[scrambled, album])
    assert again["confirmation_id"] != plan["confirmation_id"]


def test_a_copy_in_another_albums_folder_is_removed_and_the_index_agrees_with_the_database(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    personal = music / "Device Copies" / "Alex's Music"
    stunt = personal / "Barenaked Ladies" / "Stunt"
    glory = "(What" + chr(0x2019) + "s the Story) Morning Glory?"
    stray = _mp3(
        stunt / "12 Champagne Supernova.mp3",
        title="Champagne Supernova",
        artist="Oasis",
        album=glory,
        marker=b"OASI",
    )
    for number, (title, marker) in enumerate(
        (("One Week", b"BNL1"), ("It's All Been Done", b"BNL2"), ("Alcohol", b"BNL3")), start=1
    ):
        _mp3(
            stunt / f"0{number} {title}.mp3",
            title=title,
            artist="Barenaked Ladies",
            album="Stunt",
            marker=marker,
            frames=300 + number * 20,
        )
    album = personal / "(What's The Story) Morning Glory_" / "12 Champagne Supernova.mp3"
    album.parent.mkdir(parents=True)
    shutil.copy2(stray, album)
    _scan(service, music)

    (group,) = _copies(_audit(service))
    assert group["kept_path"] == str(album)
    kept, removed = group["members"]
    assert (kept["folder_fit"], removed["folder_fit"]) == ("album", "other_album")
    assert (
        "the folder of another album or artist (Barenaked Ladies\\Stunt)" in (group["kept_because"])
    )
    plan = service.preview_duplicate_copies_removal(paths=[stray, album])
    assert plan["groups"][0]["kept_path"] == str(album)

    # The folder index of every row and the one read from the database agree.
    rows = load_rows(service.session_factory)
    from_rows = FolderIndex.from_rows(rows)
    from_database = FolderIndex(service.session_factory)
    for row in rows:
        assert from_database.neighbours(row.path) == from_rows.neighbours(row.path)
        assert from_database.fit(row) == from_rows.fit(row)
    assert from_rows.neighbours(str(music / "Nowhere" / "x.mp3")) is None
    assert FolderIndex().neighbours(str(stray)) is None
