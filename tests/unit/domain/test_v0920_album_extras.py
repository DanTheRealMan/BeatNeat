"""Which folder is one album's own, and which files come with an album (0.9.2).

Every title, artist and folder here is invented."""

from __future__ import annotations

from dataclasses import replace

import pytest

from beatneat.domain.album_extras import (
    GENERIC_FOLDERS,
    USUAL_TITLES,
    AlbumNames,
    comes_with_an_album,
    excludes_album_title,
    is_an_albums_folder,
    names_a_file_outside,
)


def names(title: str, artist: str = "Alma", *singers: str, year: str = "1969") -> AlbumNames:
    return AlbumNames(
        frozenset({title}), frozenset({artist}), frozenset(singers or {artist}), frozenset({year})
    )


def is_its_own(place: str, album: AlbumNames, **more: tuple[str, ...]) -> bool:
    above, _, name = f"Rips/{place}".rpartition("/")
    return is_an_albums_folder(name, above.rpartition("/")[2], album, **more)


HITS = names("Harbour Hits", "Various Artists", "Alma", "Bert", year="1998")


@pytest.mark.parametrize(
    ("place", "album"),
    (
        ("Alma - Pier (1969) [FLAC]", names("Pier")),
        ("Alma/1969 - Pier", names("Pier")),
        ("Alma/Pier (Deluxe Edition)", names("Pier")),
        ("Alma/Pier", names("Pier")),
        ("Alma/Pier", names("Pier (Deluxe Edition)")),
        ("Alma/Pier (Deluxe Edition)", names("Pier (Deluxe Edition)")),
        ("Alma/Alma (1969)", names("Alma")),
        ("Alma/Alma", names("Alma")),
        ("Alma - Alma [FLAC]", names("Alma")),
        ("Alma (1969)", names("Alma")),
        ("Alma (1969) [FLAC 24-96]", names("Alma")),
        ("Various Artists/Harbour Hits (1998)", HITS),
        ("VA - Harbour Hits (1998)", HITS),
        ("Compilations/Harbour Hits", HITS),
        ("Soundtracks/Harbour Hits", HITS),
        ("Alma - 1969 - Pier", names("Pier")),
        ("Alma - [1969] Pier [24-96]", names("Pier")),
        ("Alma_-_Pier_(1969)", names("Pier")),
        ("Alma - Pier (2009 Remaster) [MP3 320]", names("Pier")),
        ("Alma - Pier (25th Anniversary Edition) [2CD]", names("Pier")),
        ("Alma - Pier (Limited Edition)", names("Pier")),
        ("Alma \u2013 Pier", names("Pier")),
        ("Alma - Pier CD1", names("Pier")),
        ("Alma - Pier [Disc 2]", names("Pier")),
        ("The Alders/Don_t Ask", names("Don_t Ask", "Alders, The")),
        ("The Alders/Don\u2019t Ask", names("Don't Ask", "The Alders")),
        ("Alma/What_Why_", names("What/Why?")),
        ("Alma/1999", names("1999")),
        ("Alma/( )", names("( )")),
        ("Alma/Harbour (2)", names("Harbour (2)")),
        ("Alma feat. Bert/Pier", names("Pier", "Alma feat. Bert")),
        ("Downloads/Alma - Pier", names("Pier")),
        ("\u0410\u043b\u044c\u043c\u0430/\u041f\u0438\u0440\u0441",
         names("\u041f\u0438\u0440\u0441", "\u0410\u043b\u044c\u043c\u0430")),
        ("\u591c/\u6d77", names("\u6d77", "\u591c")),
        ("Alma/1969 Pier", names("Pier")),
        ("Alma/1969. Pier", names("Pier")),
        ("Alma/1969 Pier [FLAC]", names("Pier")),
        ("Alma - 1969 Pier", names("Pier")),
        ("Alma/Pier (EP)", names("Pier")),
        ("Alma - Pier [Single] (1969)", names("Pier")),
        ("Alma/Pier", names("Pier (EP)")),
        # Usual titles need the artist's own name.
        ("Alma/Greatest Hits", names("Greatest Hits")),
        ("Alma - Greatest Hits", names("Greatest Hits")),
        ("Alma/The Best Of", names("The Best Of")),
        ("Alma/Live (1969)", names("Live")),
        ("Alma/Les plus grands succ\u00e8s", names("Les plus grands succ\u00e8s")),
        ("Alma - Lo mejor de", names("Lo mejor de")),
        ("Alma/Die gr\u00f6\u00dften Hits", names("Die gr\u00f6\u00dften Hits")),
        ("Various Artists/Hits", names("Hits", "Various Artists", "Alma", "Bert")),
    ),
)  # fmt: skip
def test_the_usual_names_of_an_albums_own_folder(place: str, album: AlbumNames) -> None:
    assert is_its_own(place, album)
    assert any(not excludes_album_title(place.split("/")[-1], title) for title in album.titles)


def test_only_plain_unrelated_names_can_skip_empty_folder_planning() -> None:
    assert excludes_album_title("Arrivals", "Coastlines")
    assert not excludes_album_title("The Coastlines", "Coastlines")
    assert not excludes_album_title("1969 Coastlines", "Coastlines")
    assert not excludes_album_title("Coastlines", "Coastlines CD1")


@pytest.mark.parametrize(
    ("place", "album"),
    (
        # The folder has the very title. Without its date, it has an artist's name.
        ("Alma (2019)", names("Alma (2019)")),
        ("Alma (1969-07)", names("Alma (1969-07)")),
        ("Alma (1969-2003)", names("Alma (1969-2003)")),
        # The name holds the title, and is another one.
        ("Anna's birthday 2019", names("Anna")),
        ("Alma/Pier photos", names("Pier")),
        ("Alma/Pier + Quay", names("Pier")),
        ("Wedding 2018", names("Pier")),
        ("Phone backup", names("Pier")),
        # Nothing but the year, the number or the format is there.
        ("1999", names("Pier")),
        ("Alma/1999", names("Pier")),
        ("Alma/(1969) [FLAC]", names("Pier")),
        ("Alma/( )", names("Pier")),
        # A number belongs to the title. So does what no one knows in brackets.
        ("Alma/Harbour 2", names("Harbour")),
        ("Alma/Harbour (2)", names("Harbour")),
        ("Alma/Harbour [320]", names("Harbour")),
        ("Alma/Harbour (Live)", names("Harbour")),
        ("Alma/Harbour (special for mum)", names("Harbour")),
        ("Alma/Harbour (special 2019)", names("Harbour")),
        # A year by itself, and only the songs' own.
        ("Alma/Harbour 1969", names("Harbour")),
        ("Alma/Harbour (2019)", names("Harbour")),
        ("Alma/2019 - Harbour", names("Harbour")),
        ("Alma/2019 Harbour", names("Harbour")),
        ("Alma/2019. Harbour", names("Harbour")),
        ("Alma/69 Harbour", names("Harbour")),
        ("Alma/1969 05 Harbour", names("Harbour")),
        ("1969 Harbour", names("Harbour")),
        ("Alma/Harbour (EP 2)", names("Harbour")),
        ("Alma/Harbour (Singles)", names("Harbour")),
        ("Alma/Harbour (1969-05-02)", names("Harbour")),
        ("Alma/Harbour (1969-2003)", names("Harbour")),
        ("Alma (2019)", names("Alma")),
        ("Alma [2019]", names("Alma")),
        ("2019-07 - Alma", names("Alma")),
        ("1969-07 - Alma", names("Alma")),
        ("Alma (1969-2003)", names("Alma")),
        ("Alma 1969-2003", names("Alma")),
        ("Alma 1969", names("Alma")),
        # The artist's folder, also with an album of that name.
        ("Alma", names("Alma")),
        ("Alma [FLAC]", names("Alma")),
        ("Alma [FLAC 16-44]", names("Alma")),
        ("Alma (complete)", names("Alma")),
        ("Alma CD1", names("Alma")),
        ("A/Alma", names("Alma")),
        ("The Alders", names("Alders", "Alders, The")),
        ("Bert", names("Bert", "Various Artists", "Alma", "Bert")),
        ("Various Artists", names("Various Artists", "Various Artists", "Alma")),
        # The title alone is too little without the artist.
        ("Pier", names("Pier")),
        ("Bert/Pier", names("Pier")),
        ("Alma/Harbour Hits", HITS),
        ("Harbour Hits", HITS),
        # Usual titles without the artist's own name.
        ("Greatest Hits", names("Greatest Hits")),
        ("Live", names("Live")),
        ("Alma [FLAC]/Live", names("Live")),
        ("Compilations/Hits", names("Hits", "Various Artists", "Alma", "Bert")),
    ),
)
def test_every_doubt_counts_against_a_folder(place: str, album: AlbumNames) -> None:
    assert not is_its_own(place, album)


@pytest.mark.parametrize(
    "title",
    (
        "Christmas", "Wedding", "Photos", "Documents", "School", "Summer", "Recordings", "Demos",
        "Unknown", "Untitled", "(Untitled)", "Phone backup", "Summer 1969", "Neuer Ordner",
        "\u00c9t\u00e9", "Im\u00e1genes", "Concert",
    ),
)  # fmt: skip
@pytest.mark.parametrize(
    "place", ("{}", "Alma/{}", "Alma - {}", "Alma/{} (1969)", "Alma/{} [FLAC]")
)
def test_an_everyday_name_never_counts_also_below_the_artist(title: str, place: str) -> None:
    assert not is_its_own(place.format(title), names(title))


@pytest.mark.parametrize(
    "title",
    (
        "Kindergarten", "Graduation", "Graduations", "Funeral", "Funerals", "Baby", "Babies",
        "Lesson", "Lessons", "Piano Lesson", "Piano Lessons", "Therapy", "Tax", "Taxes", "Meeting",
        "Meetings", "Voice Memo", "Voice Memos", "Konfirmation", "Konfirmationen", "Beerdigung",
        "Beerdigungen", "Steuer", "Steuern",
    ),
)  # fmt: skip
def test_folders_of_private_life_keep_their_files_below_an_artist_too(title: str) -> None:
    for place in (f"Alma/{title}", f"Alma - {title}", f"Alma/{title} (1969)"):
        assert not is_its_own(place, names(title))


def test_what_the_tags_had_before_only_speaks_against_a_folder() -> None:
    album = replace(names("Pier", "Alma"), before=frozenset({"Bert"}))
    assert is_its_own("Alma/Pier", album)
    assert not is_its_own("Bert/Pier", album)
    renamed = replace(names("Bert", "Alma"), before=frozenset({"Bert"}))
    assert not is_its_own("Bert", renamed) and is_its_own("Alma/Bert", renamed)
    duo = replace(names("Alma & Bert", "Alma"), before=frozenset({"Alma & Bert"}))
    assert not is_its_own("Alma & Bert", duo) and is_its_own("Alma/Alma & Bert", duo)
    both = replace(names("Bert", "Alma"), titles=frozenset({"Bert - Alma"}), before=frozenset())
    assert is_its_own("Alma/Bert - Alma", both)


def test_a_persons_own_folders_for_anything_count_too() -> None:
    album = names("Tape Box")
    assert is_its_own("Alma/Tape Box", album)
    assert not is_its_own("Alma/Tape Box", album, generic=("Tape box",))


def test_the_names_for_anything_are_written_as_they_are_compared() -> None:
    assert {
        "documents", "photos", "pictures", "downloads", "music", "christmas", "summer", "backup",
        "new folder", "neuer ordner", "nouveau dossier", "nueva carpeta", "weihnachten", "noel",
        "navidad",
    } <= GENERIC_FOLDERS  # fmt: skip
    assert not GENERIC_FOLDERS & USUAL_TITLES
    assert all(
        name.isascii() and name == name.casefold() for name in GENERIC_FOLDERS | USUAL_TITLES
    )


@pytest.mark.parametrize(
    ("name", "comes"),
    (
        ("rip.log", True),
        ("Pier.CUE", True),
        ("booklet.pdf", True),
        ("Scans/front.TIFF", True),
        ("Scans/Booklet/1.webp", True),
        ("CD1/rip.log", True),
        ("CD 2/Artwork/cd.png", True),
        ("guest list.xlsx", False),
        ("clip.mp4", False),
        ("image.bin", False),
        ("setup.exe", False),
        ("no ending", False),
        ("Photos/beach.jpg", False),
        ("Scans/Family/mum.jpg", False),
        ("Scans/CD1/front.jpg", False),
        ("CD1/Letters/mum.pdf", False),
        ("Harbour 2/Scans/1.png", False),
    ),
)
def test_only_files_that_come_with_an_album_go_along(name: str, comes: bool) -> None:
    assert comes_with_an_album(name) is comes


@pytest.mark.parametrize(
    ("suffix", "line", "outside"),
    (
        (".m3u", "1.mp3", False),
        (".m3u8", "Scans/../1.mp3", False),
        (".m3u8", "../Quay/9.mp3", True),
        (".m3u8", "..\\Quay\\9.mp3", True),
        (".m3u8", "Scans/../../Quay/9.mp3", True),
        (".m3u8", "C:\\Music\\Alma\\Pier\\1.mp3", False),
        (".m3u8", "C:/Music/Alma/Pier/../Quay/9.mp3", True),
        (".m3u8", "C:\\Music\\Alma\\Pier 2\\1.mp3", True),
        (".m3u8", "\\\\box\\Music\\9.mp3", True),
        (".m3u8", "/music/9.mp3", True),
        (".m3u8", "file:///C:/Music/Alma/Quay/9.mp3", True),
        (".m3u8", "http://radio.example/stream", False),
        (".m3u8", "#EXTINF:1,A/../../B", False),
        (".m3u8", "Wait... what/1.mp3", False),
        (".pls", "File1=../Quay/9.mp3", True),
        (".pls", "Title1=../Quay", False),
        (".cue", 'FILE "../Quay/9.mp3" MP3', True),
        (".cue", '  FILE "Pier.flac" WAVE', False),
        (".cue", 'TITLE "../B/C"', False),
        (".md5", "0123456789abcdef0123456789abcdef *../Quay/9.mp3", True),
        (".md5", "0123456789abcdef0123456789abcdef  1.mp3", False),
        (".sfv", "; made with ../a/tool", False),
        (".sfv", "../Quay/9.mp3 1234ABCD", True),
        (".ffp", "../Quay/9.flac:0123456789abcdef0123456789abcdef", True),
        (".st5", "0123456789abcdef0123456789abcdef [shntool]  ../Quay/9.flac", True),
    ),
)
def test_a_list_can_lead_to_a_file_outside_the_folder(
    suffix: str, line: str, outside: bool
) -> None:
    text = f"first line\r\n{line}\r\n"
    folder = "C:\\Music\\Alma\\Pier"
    assert names_a_file_outside(text, suffix, depth=0, folder=folder) is outside


def test_a_list_in_a_subfolder_leads_to_the_songs_above_it() -> None:
    text = "../CD1/1.mp3\n"
    assert not names_a_file_outside(text, ".m3u", depth=1, folder="C:/Music/Alma/Pier")
    assert names_a_file_outside(f"../{text}", ".m3u", depth=1, folder="C:/Music/Alma/Pier")
