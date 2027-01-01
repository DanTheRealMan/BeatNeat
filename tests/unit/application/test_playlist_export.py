"""0.9.11: a playlist as a file for another program. Each file is read back the way a player
reads it, and a song the file can't name is listed, never written wrongly."""

from __future__ import annotations

import csv
import os
from configparser import RawConfigParser
from dataclasses import replace
from io import StringIO
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import fromstring

import pytest

from beatneat.application.kodi_playlists import KodiPlaylistForm
from beatneat.application.media_server_settings import NetworkPathMapping
from beatneat.application.playlist_export import (
    CSV_COLUMNS,
    LEFT_OUT_REASONS,
    PLAYLIST_FORMATS,
    ExportSong,
    LeftOutSong,
    PlaylistExportError,
    beside_the_playlist,
    mapped_paths,
    playlist_export,
    reads_in_order,
)
from beatneat.domain import playlist_files
from beatneat.domain.playlist_files import local_playlist_entries

_XSPF = "{http://xspf.org/ns/0/}"


def _song(path: str | None, title: str = "Night Ferry", **more: object) -> ExportSong:
    return ExportSong(path, title, "The Lanterns", "Harbour", **more)  # type: ignore[arg-type]


def test_m3u8_names_every_song_in_order_with_its_repeats(tmp_path: Path) -> None:
    paths = [tmp_path / name for name in ("Über.flac", "夜.mp3", "Über.flac")]
    songs = [
        ExportSong(str(paths[0]), "Über\nuns", "The Lanterns", seconds=187.6),
        ExportSong(str(paths[1])),
        ExportSong(str(paths[2]), "Again", seconds=0),
    ]
    export = playlist_export(songs, "m3u8", name="Long drive")
    assert (export.written, export.left_out) == (3, ())
    assert export.data.decode("utf-8").splitlines()[:5] == [
        "#EXTM3U",
        "#PLAYLIST:Long drive",
        "#EXTINF:188,The Lanterns - Über uns",
        str(paths[0]),
        "#EXTINF:-1,夜.mp3",
    ]
    _encoding, entries = local_playlist_entries(tmp_path / "out.m3u8", export.data)
    assert [entry.path for entry in entries] == paths


def test_old_m3u_lists_the_songs_its_letters_can_not_name() -> None:
    songs = [_song(r"C:\Music\Café.mp3", "夜 Café"), _song(r"C:\Music\夜.mp3"), _song(None)]
    export = playlist_export(songs, "m3u")
    assert export.data.decode("cp1252").split("\r\n") == [
        "#EXTM3U",
        "#EXTENC:WINDOWS-1252",
        "#EXTINF:-1,The Lanterns - ? Café",
        r"C:\Music\Café.mp3",
        "",
    ]
    assert export.left_out == (LeftOutSong(1, "encoding"), LeftOutSong(2, "no_file"))


def test_pls_is_read_as_a_list_of_numbered_files() -> None:
    songs = [
        _song("/music/a = b.mp3", seconds=61),
        _song("/music/line\nbreak.mp3"),
        _song("/c.ogg"),
    ]
    export = playlist_export(songs, "pls")
    assert export.left_out == (LeftOutSong(1, "characters"),)
    reader = RawConfigParser(delimiters=("=",))
    reader.read_string(export.data.decode("utf-8"))
    values = reader["playlist"]
    assert (values["file1"], values["file2"]) == ("/music/a = b.mp3", "/c.ogg")
    assert (values["length1"], values["length2"], values["numberofentries"]) == ("61", "-1", "2")
    assert values["title1"] == "The Lanterns - Night Ferry" and values["version"] == "2"


def test_xspf_writes_addresses_and_only_text_xml_can_hold() -> None:
    record = "00000000-0000-4000-8000-000000000001"
    songs = [
        _song(r"C:\Music\100% & <more>.flac", "Bell\x07 & \ud800Co", recording_id=record),
        _song(r"\\nas\Music\é.mp3", seconds=1.5),
        _song("/music/new\nline.mp3"),
        _song("smb://nas/Music/a b.mp3"),
        _song("../Other/c#1.mp3"),
        _song("/music/\udcff.mp3"),
    ]
    export = playlist_export(songs, "xspf", name="Mix & match")
    assert export.left_out == (LeftOutSong(5, "characters"),)
    root = fromstring(export.data)
    assert root.findtext(f"{_XSPF}title") == "Mix & match"
    tracks = root.findall(f"{_XSPF}trackList/{_XSPF}track")
    assert [track.findtext(f"{_XSPF}location") for track in tracks] == [
        "file:///C:/Music/100%25%20%26%20%3Cmore%3E.flac",
        "file://nas/Music/%C3%A9.mp3",
        "file:///music/new%0Aline.mp3",
        "smb://nas/Music/a%20b.mp3",
        "../Other/c%231.mp3",
    ]
    assert tracks[0].findtext(f"{_XSPF}title") == "Bell & Co"
    assert tracks[0].findtext(f"{_XSPF}identifier") == f"https://musicbrainz.org/recording/{record}"
    assert tracks[0].find(f"{_XSPF}duration") is None
    assert tracks[1].findtext(f"{_XSPF}duration") == "1500"


def test_csv_quotes_every_cell_even_with_semicolons() -> None:
    export = playlist_export([_song("song.mp3", "a;=1+1;b"), _song(None, "=2+2")], "csv")
    rows = export.data.decode("utf-8-sig").splitlines()
    assert rows[1].startswith('"1","a;=1+1;b",')
    assert rows[2].startswith('"2","\'=2+2",')


def test_csv_keeps_a_song_without_a_file_and_no_cell_is_a_formula() -> None:
    songs = [_song("/music/a.mp3", "=1+1", seconds=200), _song(None, "+"), _song("/x\ny.mp3")]
    export = playlist_export(songs, "csv")
    assert (export.written, export.left_out) == (3, ())
    rows = [*csv.reader(StringIO(export.data.decode("utf-8-sig"), newline=""))]
    assert tuple(rows[0]) == CSV_COLUMNS
    assert rows[1] == ["1", "'=1+1", "The Lanterns", "Harbour", "200", "/music/a.mp3", ""]
    assert rows[2][:2] == ["2", "'+"] and rows[2][4:] == ["", "", ""]
    assert rows[3][5] == "/x\ny.mp3"


@pytest.mark.parametrize(
    ("server", "line"),
    [
        ("smb://nas/media", "smb://nas/media/Jazz/01 Tide.flac"),
        ("nfs://nas/export/media", "nfs://nas/export/media/Jazz/01 Tide.flac"),
        ("/storage/music", "/storage/music/Jazz/01 Tide.flac"),
        ("M:\\", "M:\\Jazz\\01 Tide.flac"),
    ],
)
def test_kodi_gets_its_own_paths_and_the_songs_it_can_not_reach_are_listed(
    server: str, line: str
) -> None:
    mappings = (NetworkPathMapping(local_root="C:\\Music", server_root=server),)
    songs = [_song("C:\\Music\\Jazz\\01 Tide.flac"), _song("D:\\New\\02 Ebb.flac")]
    export = playlist_export(songs, "m3u8", spelling=mapped_paths(mappings))
    assert export.data.decode("utf-8").splitlines()[-1] == line
    assert export.left_out == (LeftOutSong(1, "outside"),)
    # Kodi's playlist check reads the entry as the same file.
    assert KodiPlaylistForm("Den", mappings).local_path(line) == Path(songs[0].path or "")


def test_a_playlist_in_the_music_folder_names_songs_from_where_it_stands() -> None:
    spell = beside_the_playlist(r"C:\Music\Lists\Mine\Drive.m3u", r"C:\Music")
    assert spell(r"C:\Music\Lists\Mine\a.mp3") == "a.mp3"
    assert spell(r"C:\music\LISTS\b.mp3") == "../b.mp3"
    assert spell(r"C:\Music\Jazz\c.mp3") == "../../Jazz/c.mp3"
    assert spell(r"D:\Music\c.mp3") is None and spell(r"C:\Music") is None
    exact = beside_the_playlist("/music/Lists/a.m3u", "/music")
    assert exact("/music/lists/b.mp3") == "../lists/b.mp3" and exact("/other/b.mp3") is None
    top = beside_the_playlist("/music/a.m3u", "/music")
    export = playlist_export([_song("/music/#1.mp3"), _song("/music/ 2.mp3")], "m3u8", spelling=top)
    assert export.data.decode().splitlines()[2::2] == ["./#1.mp3", "./ 2.mp3"]
    with pytest.raises(ValueError, match="inside the music folder"):
        beside_the_playlist("/lists/a.m3u", "/music")


def test_every_format_can_be_empty_and_every_reason_has_words() -> None:
    for file_format in PLAYLIST_FORMATS:
        export = playlist_export([], file_format)
        assert export.written == 0 and export.data
    in_files = {"no_file", "outside", "characters", "encoding", "too_long"}
    assert set(LEFT_OUT_REASONS) == in_files | {"not_listed", "listed_twice"}  # by JRiver
    with pytest.raises(ValueError, match="Choose M3U8"):
        playlist_export([], "wpl")  # type: ignore[arg-type]


@pytest.mark.parametrize("file_format", PLAYLIST_FORMATS)
def test_a_song_without_a_path_is_left_out_by_every_kind_of_file(file_format: Any) -> None:
    export = playlist_export([_song(""), _song(None), _song("/a.mp3")], file_format)
    table = file_format == "csv"  # keeps a row for them
    left = () if table else (LeftOutSong(0, "no_file"), LeftOutSong(1, "no_file"))
    assert export.left_out == left and export.paths[-1] == "/a.mp3"
    assert export.written == (3 if table else 1)


@pytest.mark.parametrize("kind", ["m3u", "m3u8"])
def test_preview_limits_the_line_as_the_reader_sees_it(kind: Any) -> None:
    limit = "C:/Music/" + "folder/" * 580 + "x" * 23 + ".mp3"
    assert len(limit) == 4096
    export = playlist_export([_song(limit), _song(limit + "x"), _song("#" * 4095)], kind)
    assert export.paths == (limit,)
    assert export.left_out == (LeftOutSong(1, "too_long"), LeftOutSong(2, "too_long"))
    assert not reads_in_order((limit + "x\n").encode(), kind, [limit + "x"])


def test_xspf_verifies_a_share_name_with_non_ascii_letters() -> None:
    names = [r"C:\Music\ok.mp3", r"\\東京\音楽\a.mp3"]
    export = playlist_export(map(_song, names), "xspf")
    assert reads_in_order(export.data, "xspf", names)
    assert not reads_in_order(export.data, "xspf", [names[0], r"\\nas\音楽\a.mp3"])


def test_xspf_keeps_the_server_separate_from_the_share() -> None:
    path = r"\\nas\music\song.mp3"
    data = playlist_export([_song(path)], "xspf").data
    wrong = data.replace(b"nas/music/", b"nas%2Fmusic/")
    assert not reads_in_order(wrong, "xspf", [path])


@pytest.mark.parametrize("name", ["👨\u200d🎤.mp3", "100\u00a0m.mp3", "thin\u202fspace.mp3"])
def test_both_devices_keep_joiners_and_special_spaces(name: str) -> None:
    root = r"C:\Music"
    kodi = mapped_paths([NetworkPathMapping(local_root=root, server_root="smb://nas/music")])
    nav = beside_the_playlist(r"C:\Music\list.m3u8", root)
    assert kodi(root + "\\" + name) == "smb://nas/music/" + name
    assert nav(root + "\\" + name) == name
    for unsafe in ("\r", "\x00", "\u2028", "\u202e", "\ud800"):
        assert kodi(root + "\\" + unsafe + name) is None
        assert nav(root + "\\" + unsafe + name) is None


@pytest.mark.parametrize("reader", ["cp1251", "utf-8"])
def test_old_m3u_declares_one_encoding_for_titles_and_paths(
    monkeypatch: pytest.MonkeyPatch, reader: str
) -> None:
    monkeypatch.setattr(playlist_files.locale, "getencoding", lambda: reader)
    export = playlist_export([_song("C:/Café.mp3", "Café"), _song("C:/x.mp3", "花")], "m3u")
    encoding, entries = local_playlist_entries(Path("mix.m3u"), export.data)
    assert encoding == "cp1252" and entries[0].text == "C:/Café.mp3"
    assert export.titles_changed == 1 and export.changed_places == (1,)
    assert reads_in_order(export.data, "m3u", export.paths)


def test_old_m3u_never_names_a_file_that_reads_as_another(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(playlist_files.locale, "getencoding", lambda: "cp1252")
    songs = [_song("/m/a.mp3"), _song("/m/Ã©.mp3"), _song(None), _song("/m/b.mp3")]
    export = playlist_export(songs, "m3u")
    # The declaration distinguishes these bytes from "é.mp3" in UTF-8.
    assert export.left_out == (LeftOutSong(2, "no_file"),)
    _encoding, entries = local_playlist_entries(Path("/m/x.m3u"), export.data)
    assert (
        [entry.text for entry in entries]
        == list(export.paths)
        == ["/m/a.mp3", "/m/Ã©.mp3", "/m/b.mp3"]
    )
    both = playlist_export([*songs, _song("/m/ö.mp3")], "m3u")
    assert both.left_out == (LeftOutSong(2, "no_file"),) and "/m/Ã©.mp3" in both.paths
    assert not reads_in_order("/m/Ã©.mp3".encode("cp1252"), "m3u", ["/m/Ã©.mp3"])


@pytest.mark.skipif(os.name != "nt", reason="Only Windows has a code page for old files.")
def test_old_m3u_reads_declared_names_independently_of_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(playlist_files.locale, "getencoding", lambda: "cp1251")
    export = playlist_export([_song("/m/ö.mp3"), _song("/m/a.mp3")], "m3u")
    assert not export.left_out and export.paths == ("/m/ö.mp3", "/m/a.mp3")
    assert reads_in_order(export.data, "m3u", export.paths)


@pytest.mark.parametrize(
    ("titles", "name", "changed"),
    [
        (["曲🙂", "Night", "夜"], "", 2),
        (["Café", "Night"], "夜", 1),
        (["Café", "Night"], "Drive", 0),
        (["Ã©", "Night"], "", 0),  # Windows-1252 is declared even for valid UTF-8 bytes.
    ],
)
def test_the_titles_that_m3u_can_not_write_are_counted(
    monkeypatch: pytest.MonkeyPatch, titles: list[str], name: str, changed: int
) -> None:
    monkeypatch.setattr(playlist_files.locale, "getencoding", lambda: "cp1252")
    songs = [_song("/m/a.mp3", title) for title in titles]
    export = playlist_export(songs, "m3u", name=name)
    assert (export.titles_changed, export.left_out) == (changed, ())
    assert playlist_export(songs, "m3u8", name=name).titles_changed == 0


def test_pls_leaves_out_a_name_whose_last_space_would_be_lost() -> None:
    songs = [_song("/m/trail "), _song("/m/ends."), _song("/m/\u3000#x.mp3"), _song("\u3000#x")]
    export = playlist_export(songs, "pls")
    assert export.left_out == (LeftOutSong(0, "characters"),)
    parser = RawConfigParser()
    parser.read_string(export.data.decode("utf-8"))
    found = [parser["playlist"][f"File{number}"] for number in (1, 2, 3)]
    assert found == ["/m/ends.", "/m/\u3000#x.mp3", "./\u3000#x"]
    assert not reads_in_order(b"File1=/m/trail \r\nNumberOfEntries=1\r\n", "pls", ["/m/trail "])


@pytest.mark.parametrize(
    ("path", "location"),
    [
        ("https://radio.example/a%20b?fmt=ogg&v=2#start", None),
        ("http://radio.example:8000/live/;stream.mp3?a=1/2?3", None),
        ("https://radio.example/?q=100%&x=é y", "https://radio.example/?q=100%25&x=%C3%A9%20y"),
        ("https://radio.example", None),
        # Kodi and the network name a file as it is.
        ("smb://nas/Music/a%20b #1?.mp3", "smb://nas/Music/a%2520b%20%231%3F.mp3"),
        (r"..\Music\100%.mp3", "../Music/100%25.mp3"),
        ("../Music/100%.mp3", "../Music/100%25.mp3"),
        (r"\\nas\Music\#1?.mp3", "file://nas/Music/%231%3F.mp3"),
        (r"C:\M\a%20b.mp3", "file:///C:/M/a%2520b.mp3"),
        ("/m/a:b#1.mp3", "file:///m/a%3Ab%231.mp3"),
        ("a:b.mp3", "a%3Ab.mp3"),
    ],
)
def test_xspf_keeps_an_address_and_names_a_file(path: str, location: str | None) -> None:
    export = playlist_export([_song(path)], "xspf")
    [found] = fromstring(export.data).iter(f"{_XSPF}location")
    assert found.text == (path if location is None else location)
    assert export.left_out == () and reads_in_order(export.data, "xspf", [path])
    for other in (path + "x", path.replace("Music", "music").replace("radio", "Radio") + "#"):
        assert not reads_in_order(export.data, "xspf", [other])


def test_windows_folders_are_compared_as_windows_does() -> None:
    spell = beside_the_playlist("C:\\Music\\Straße\\Drive.m3u8", "C:\\Music")
    assert spell("C:\\Music\\Strasse\\x.mp3") == "../Strasse/x.mp3"
    assert spell("C:\\Music\\STRAßE\\x.mp3") == "x.mp3"


def test_kodi_keeps_the_names_of_files_as_they_are() -> None:
    """Kodi reads what follows ``smb://`` as the file's own name, and escapes it when it opens the
    file. An escape written here would name another file."""

    mappings = (NetworkPathMapping(local_root="C:\\Straße", server_root="smb://nas/Straße"),)
    names = ["#one.mp3", "a%20b.mp3", "a b.mp3", "100%.mp3", "Jazz/x.mp3"]
    songs = [_song("C:\\Straße\\" + name.replace("/", "\\")) for name in names]
    export = playlist_export(songs, "m3u8", spelling=mapped_paths(mappings))
    assert export.lines == [f"smb://nas/Straße/{name}" for name in names]
    form = KodiPlaylistForm("Den", mappings)
    assert [form.local_path(line) for line in export.lines] == [Path(s.path or "") for s in songs]
    assert form.local_path("smb://nas/Strasse/x.mp3") is None


@pytest.mark.parametrize("field", ["title", "artist", "album", "path"])
def test_a_cell_that_programs_stop_reading_is_named(field: str) -> None:
    longest = csv.field_size_limit()
    songs = [ExportSong("/a.mp3"), ExportSong(**{"path": "/b.mp3", field: "x" * longest})]
    assert reads_in_order(
        playlist_export(songs, "csv").data, "csv", [song.path or "" for song in songs]
    )
    songs[1] = replace(songs[1], **{field: "x" * (longest + 1)})
    with pytest.raises(PlaylistExportError, match=f"The {field} of song 2 is too long"):
        playlist_export(songs, "csv")
    assert playlist_export(songs, "m3u8").written == (1 if field == "path" else 2)
