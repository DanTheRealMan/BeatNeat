"""v0.7.63: the folder-fit tie-break of duplicate copies (pure rules).

Example: a kept copy can sit in an iPod's scrambled folder or in another album's folder while a
removed copy sits in its album's folder: every copy has equal audio and the same location, so
without the folder fit the standard file name or the shorter path decides. The duplicate-copies
rule keeps the best audio, then the location priority (for example Main Library, other folders,
Device Copies); within one location the copy whose folder fits its own tags comes first.
"""

from __future__ import annotations

from beatneat.domain.duplicate_copies import (
    DEFAULT_LOCATION_PRIORITY,
    CopyFacts,
    FolderNeighbours,
    criteria,
    describe,
    folder_fit,
    kept_because,
    neighbour_keys,
    rank_copies,
)

BACKUPS = "M:\\Music\\Device Copies"
PERSONAL = BACKUPS + "\\Alex's Music\\Alex's Music"
# A library's own location priority (the default names no folder).
PRIORITY = ("M:\\Music\\Main Library", "*", BACKUPS)
APOSTROPHE = chr(0x2019)
MORNING_GLORY = f"(What{APOSTROPHE}s the Story) Morning Glory?"


def test_the_pilot_folders_fit_or_not() -> None:
    reo = {"album": "Hi Infidelity", "artist": "REO Speedwagon", "album_artist": None}
    scrambled = folder_fit(f"{BACKUPS}\\iPod-1\\F05\\REO Speedwagon - Tough Guys.mp3", **reo)
    assert (scrambled.code, scrambled.rank, scrambled.label) == (
        "scrambled_ipod_folder",
        0,
        "a scrambled iPod folder (F05)",
    )
    album = folder_fit(f"{PERSONAL}\\REO Speedwagon\\Hi Infidelity\\06 Tough Guys.mp3", **reo)
    assert (album.code, album.rank) == ("artist_album", 4)
    assert album.label == (
        "its album's folder below its artist's folder (REO Speedwagon\\Hi Infidelity)"
    )
    heads = folder_fit(
        f"{PERSONAL}\\Talking Heads\\Talking Heads Stop Making Sense\\"
        "Talking Heads - Crosseyed and Painless.mp3",
        album="Stop Making Sense",
        artist="Talking Heads",
        album_artist=None,
    )
    assert heads.code == "artist_album"  # "<artist> <album>" names the album too
    van_halen = folder_fit(
        f"{PERSONAL}\\Van Halen\\5150\\08 5150.mp3",
        album="5150",
        artist="Van Halen",
        album_artist=None,
    )
    assert van_halen.code == "artist_album"
    assert (
        folder_fit(
            f"{BACKUPS}\\iPod-1\\F01\\Van Halen - _5150_.mp3",
            album="5150",
            artist="Van Halen",
            album_artist=None,
        ).code
        == "scrambled_ipod_folder"
    )
    oasis = {"album": MORNING_GLORY, "artist": "Oasis", "album_artist": None}
    glory = folder_fit(
        f"{PERSONAL}\\(What's The Story) Morning Glory_\\12 Champagne Supernova.m4a", **oasis
    )
    assert glory.code == "album"
    stunt_path = f"{PERSONAL}\\Barenaked Ladies\\Stunt\\12 Champagne Supernova.m4a"
    assert folder_fit(stunt_path, **oasis).code == "neutral"  # nothing known of the folder
    stunt = FolderNeighbours(
        files=14,
        albums={"stunt": 13, neighbour_keys(MORNING_GLORY, "Oasis", None)[0]: 1},
        artists={"barenakedladies": 13, "oasis": 1},
    )
    other = folder_fit(stunt_path, **oasis, neighbours=stunt)
    assert (other.code, other.rank) == ("other_album", 0)
    assert other.label == "the folder of another album or artist (Barenaked Ladies\\Stunt)"


def test_disc_year_artist_and_neutral_folders() -> None:
    wall = {"album": "The Wall", "artist": "Pink Floyd", "album_artist": "Pink Floyd"}
    assert folder_fit("M:\\M\\Pink Floyd\\The Wall\\CD1\\01 In the Flesh.mp3", **wall).code == (
        "artist_album"
    )
    reo = {"album": "Hi Infidelity", "artist": "REO Speedwagon", "album_artist": None}
    assert folder_fit("M:\\M\\REO Speedwagon\\1980 - Hi Infidelity\\x.mp3", **reo).code == (
        "artist_album"
    )
    assert folder_fit("M:\\M\\Rock\\Hi Infidelity (1980)\\x.mp3", **reo).code == "album"
    assert folder_fit("M:\\M\\REO Speedwagon\\x.mp3", **reo).code == "artist"
    assert folder_fit("M:\\M\\Misc\\x.mp3", **reo).code == "neutral"
    # A folder name a path limit cut short (production: "Romantics\What I Like About You (And
    # Other Romanti"); a short prefix ("Hi") is not the album.
    romantics = {
        "album": "What I Like About You (And Other Romantic Hits)",
        "artist": "The Romantics",
        "album_artist": None,
    }
    assert folder_fit(
        "M:\\M\\Romantics\\What I Like About You (And Other Romanti\\05 x.mp3", **romantics
    ).code == ("artist_album")
    assert folder_fit("M:\\M\\Hi\\x.mp3", **reo).code == "neutral"
    acdc = {"album": "Back in Black", "artist": "AC/DC", "album_artist": None}
    assert folder_fit("M:\\M\\AC_DC\\Back in Black\\x.mp3", **acdc).code == "artist_album"
    various = {"album": "Now 12", "artist": "Duran Duran", "album_artist": "Various Artists"}
    assert folder_fit("M:\\M\\Various Artists\\Now 12\\x.mp3", **various).code == ("artist_album")
    # An album folder whose own files are mostly this album is not another album's folder.
    own = FolderNeighbours(files=3, albums={"hiinfidelity": 3}, artists={"reospeedwagon": 3})
    assert folder_fit("M:\\M\\Misc\\x.mp3", **reo, neighbours=own).code == "neutral"
    # Too few other files to call the folder another album's.
    few = FolderNeighbours(files=2, albums={"misc": 1, "hiinfidelity": 1})
    assert folder_fit("M:\\M\\Misc\\x.mp3", **reo, neighbours=few).code == "neutral"
    # An artist folder of another act.
    act = FolderNeighbours(files=5, albums={"": 5}, artists={"barenakedladies": 4, "oasis": 1})
    assert (
        folder_fit(
            "M:\\M\\Barenaked Ladies\\x.mp3",
            album=None,
            artist="Oasis",
            album_artist=None,
            neighbours=act,
        ).code
        == "other_album"
    )


def _copy(path: str, **values: object) -> CopyFacts:
    fields: dict[str, object] = {
        "lossless": False,
        "bitrate": 128_000,
        "integrity": "pass",
        "tag_status": "none",
    }
    fields.update(values)
    return CopyFacts(path=path, **fields)  # type: ignore[arg-type]


def test_a_fitting_folder_decides_before_tags_names_and_paths_within_one_location() -> None:
    reo = {"album": "Hi Infidelity", "artist": "REO Speedwagon", "album_artist": None}
    scrambled_path = f"{BACKUPS}\\iPod-1\\F05\\REO Speedwagon - Tough Guys.mp3"
    album_path = f"{PERSONAL}\\REO Speedwagon\\Hi Infidelity\\06 Tough Guys.mp3"
    scrambled = _copy(
        scrambled_path,
        rendered_name="REO Speedwagon - Tough Guys.mp3",
        tag_status="written",
        folder_fit=folder_fit(scrambled_path, **reo),
    )
    album = _copy(album_path, folder_fit=folder_fit(album_path, **reo))
    ranked = rank_copies([scrambled, album])
    assert ranked[0].facts.path == album_path and ranked[0].decided_by == "folder_fit"
    assert ranked[1].decided_by == "folder_fit"
    assert kept_because(ranked) == (
        "The copies' audio and location rank equal; this copy is in its album's folder below "
        "its artist's folder (REO Speedwagon\\Hi Infidelity), the next copy in a scrambled iPod "
        "folder (F05)."
    )
    assert "in a scrambled iPod folder (F05)" in describe(scrambled, DEFAULT_LOCATION_PRIORITY)
    # Off: the reviewed tags (then the standard name) decide as in 0.7.61.
    before = rank_copies([scrambled, album], prefer_fitting_folders=False)
    assert before[0].facts.path == scrambled_path and before[0].decided_by == "tags"
    assert criteria("lossless_bitrate_integrity") == (
        "lossless",
        "bitrate",
        "integrity",
        "location",
        "folder_fit",
        "tags",
        "standard_name",
        "path",
    )
    assert "folder_fit" not in criteria("lossless_integrity_bitrate", prefer_fitting_folders=False)


def test_the_location_and_the_audio_still_decide_first() -> None:
    reo = {"album": "Hi Infidelity", "artist": "REO Speedwagon", "album_artist": None}
    organized_path = "M:\\Music\\Main Library\\Misc\\Tough Guys.mp3"
    backup_path = f"{PERSONAL}\\REO Speedwagon\\Hi Infidelity\\06 Tough Guys.mp3"
    filed = _copy(organized_path, folder_fit=folder_fit(organized_path, **reo))
    backup = _copy(backup_path, folder_fit=folder_fit(backup_path, **reo))
    ranked = rank_copies([backup, filed], priority=PRIORITY)
    assert ranked[0].facts.path == organized_path and ranked[0].decided_by == "location"
    # Under the default priority (no folder preferred) the folder fit decides instead.
    ranked = rank_copies([filed, backup])
    assert ranked[0].facts.path == backup_path and ranked[0].decided_by == "folder_fit"
    louder = _copy(f"{BACKUPS}\\iPod-1\\F05\\x.mp3", bitrate=320_000)
    ranked = rank_copies([backup, louder], priority=PRIORITY)
    assert ranked[0].facts is louder and ranked[0].decided_by == "bitrate"
    # Copies judged alike (no folder fit) fall through to the next criteria.
    plain = rank_copies([_copy("M:\\A\\b.mp3"), _copy("M:\\A\\bb.mp3")])
    assert plain[0].decided_by == "path"
