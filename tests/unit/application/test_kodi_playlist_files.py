"""Kodi's playlist files follow changes (0.8.64, phase 2).

Kodi's remote control edits only play queues, so its saved music playlists are edited as files:
the ``.m3u`` and ``.m3u8`` files in the device's **Kodi: Playlist folder**, with entries in
Kodi's path form, translated through the device's folder mappings. Every fixture here is a
synthetic playlist in a pytest tmp folder, written as Kodi writes it.
"""

from __future__ import annotations

import os
from codecs import BOM_UTF8
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from beatneat.application.media_server_settings import KodiConnection, NetworkPathMapping
from beatneat.config import UserSettings
from beatneat.domain.scope import ScanRoot

WINDOWS = os.name == "nt"


# ---- the setting ---------------------------------------------------------------------------------
def test_a_kodi_device_starts_with_a_blank_playlist_folder() -> None:
    device = KodiConnection()
    assert device.playlist_folder == ""
    settings = UserSettings.model_validate({"media_server_kodi": [{"enabled": True}]})
    assert settings.media_server_kodi[0].playlist_folder == ""


@pytest.mark.skipif(not WINDOWS, reason="Windows folder forms")
@pytest.mark.parametrize(
    ("value", "kept"),
    [
        ("", ""),
        ("   ", ""),
        (
            r"C:\Users\you\AppData\Roaming\Kodi\userdata\playlists\music",
            r"C:\Users\you\AppData\Roaming\Kodi\userdata\playlists\music",
        ),
        (r"  D:\Kodi\playlists\music\  ", r"D:\Kodi\playlists\music"),
        (r"\\libreelec\Userdata\playlists\music", r"\\libreelec\Userdata\playlists\music"),
        ("C:/Kodi/userdata/playlists/music", r"C:\Kodi\userdata\playlists\music"),
    ],
)
def test_the_playlist_folder_is_a_full_folder_on_this_computer(value: str, kept: str) -> None:
    assert KodiConnection(playlist_folder=value).playlist_folder == kept


@pytest.mark.parametrize(
    "value",
    [
        r"%APPDATA%\Kodi\userdata\playlists\music",
        r"playlists\music",
        "special://profile/playlists/music",
        "smb://libreelec/Userdata/playlists/music",
        r"C:\Kodi\..\playlists",
        "C:\\Kodi\\play\nlists",
        r"C:\Kodi\con\music",
        "C:\\" + "x" * 1100,
    ],
)
def test_a_playlist_folder_that_is_no_full_local_folder_is_refused(value: str) -> None:
    with pytest.raises(ValidationError, match="Kodi: Playlist folder"):
        KodiConnection(playlist_folder=value)


# ---- entries in Kodi's path form -----------------------------------------------------------------
HEADER = "#EXTCPlayListM3U::M3U\n"


def _form(local: Path, *pairs: tuple[Path, str], device: str = "Kodi (Living room)") -> Any:
    from beatneat.application.kodi_playlists import KodiPlaylistForm

    mappings = pairs or ((local, "smb://nas/Music"),)
    return KodiPlaylistForm(
        device,
        tuple(
            NetworkPathMapping(local_root=str(root), server_root=server)
            for root, server in mappings
        ),
    )


def _kodi(*entries: tuple[int, str, str]) -> str:
    """A playlist as Kodi saves it: its header, then ``#EXTINF:<seconds>,<label>`` and the path."""

    return HEADER + "".join(
        f"#EXTINF:{seconds},{label}\n{path}\n" for seconds, label, path in entries
    )


def test_a_moved_file_s_smb_entry_keeps_kodi_s_prefix_and_every_other_byte(tmp_path: Path) -> None:
    from beatneat.domain.playlist_files import rewrite_playlist

    local = tmp_path / "Music"
    source = local / "Artist" / "Album" / "01 - Song One.mp3"
    target = local / "Artist" / "Album (Deluxe)" / "01 - Song One.mp3"
    before = _kodi(
        (215, "Artist - Song One", "smb://NAS/Music/Artist/Album/01 - Song One.mp3"),
        (187, "Artist - Song Two", "smb://NAS/Music/Artist/Album/02 - Song Two.mp3"),
    )
    playlist = tmp_path / "Kodi" / "Evening.m3u"
    result = rewrite_playlist(playlist, before.encode(), {source: target}, form=_form(local))

    assert result is not None
    assert (
        result.data
        == before.replace(
            "smb://NAS/Music/Artist/Album/01", "smb://NAS/Music/Artist/Album (Deluxe)/01"
        ).encode()
    )
    assert [(entry.line, entry.before, entry.after) for entry in result.entries] == [
        (
            3,
            "smb://NAS/Music/Artist/Album/01 - Song One.mp3",
            "smb://NAS/Music/Artist/Album (Deluxe)/01 - Song One.mp3",
        )
    ]


@pytest.mark.skipif(not WINDOWS, reason="Windows matches paths without regard to case")
def test_a_mixed_case_entry_keeps_its_case_where_the_change_leaves_a_folder(
    tmp_path: Path,
) -> None:
    from beatneat.domain.playlist_files import rewrite_playlist

    local = tmp_path / "Music"
    source = local / "Artist" / "Album" / "02 - Song Two.mp3"
    target = local / "Artist" / "Album (Deluxe)" / "02 - Song Two.mp3"
    line = "smb://nas/music/ARTIST/album/02 - song two.mp3"
    result = rewrite_playlist(
        tmp_path / "Mix.m3u",
        _kodi((187, "Song Two", line)).encode(),
        {source: target},
        form=_form(local),
    )

    assert result is not None
    (entry,) = result.entries
    assert entry.after == "smb://nas/music/ARTIST/Album (Deluxe)/02 - Song Two.mp3"


@pytest.mark.skipif(not WINDOWS, reason="Windows drive paths")
@pytest.mark.parametrize(
    ("server_root", "line", "after"),
    [
        (
            r"D:\Media\Music",
            r"D:\Media\Music\Artist\Album\01 - Song One.mp3",
            r"D:\Media\Music\Artist\Album (Deluxe)\01 - Song One.mp3",
        ),
        (
            r"D:\Media\Music",
            r"d:\media\music\Artist\Album\01 - Song One.mp3",
            r"d:\media\music\Artist\Album (Deluxe)\01 - Song One.mp3",
        ),
        (
            r"D:\Media\Music",
            "D:/Media/Music/Artist/Album/01 - Song One.mp3",
            "D:/Media/Music/Artist/Album (Deluxe)/01 - Song One.mp3",
        ),
        (
            r"\\NAS\Music",
            r"\\nas\Music\Artist\Album\01 - Song One.mp3",
            r"\\nas\Music\Artist\Album (Deluxe)\01 - Song One.mp3",
        ),
    ],
    ids=["drive", "drive-case", "forward-slashes", "unc"],
)
def test_a_windows_kodi_s_local_entries_keep_their_form(
    tmp_path: Path, server_root: str, line: str, after: str
) -> None:
    from beatneat.domain.playlist_files import rewrite_playlist

    local = tmp_path / "Music"
    source = local / "Artist" / "Album" / "01 - Song One.mp3"
    target = local / "Artist" / "Album (Deluxe)" / "01 - Song One.mp3"
    data = _kodi((215, "Song One", line)).replace("\n", "\r\n").encode("cp1252")
    result = rewrite_playlist(
        tmp_path / "Mix.m3u", data, {source: target}, form=_form(local, (local, server_root))
    )

    assert result is not None
    assert result.data == data.replace(line.encode("cp1252"), after.encode("cp1252"))


@pytest.mark.skipif(not WINDOWS, reason="Windows drive paths")
def test_a_windows_kodi_whose_source_is_this_computer_s_own_folder(tmp_path: Path) -> None:
    """Kodi on this computer names the files by BeatNeat's own path."""

    from beatneat.domain.playlist_files import rewrite_playlist

    local = tmp_path / "Music"
    source = local / "Artist" / "Album" / "01 - Song One.mp3"
    target = local / "Artist" / "Album (Deluxe)" / "01 - Song One.mp3"
    result = rewrite_playlist(
        tmp_path / "Mix.m3u",
        _kodi((215, "Song One", str(source))).encode(),
        {source: target},
        form=_form(local, (local, str(local))),
    )

    assert result is not None
    (entry,) = result.entries
    assert entry.after == str(target)


def test_an_m3u8_with_a_bom_and_crlf_keeps_its_bytes(tmp_path: Path) -> None:
    from beatneat.domain.playlist_files import rewrite_playlist

    local = tmp_path / "Music"
    source = local / "Björk" / "Début" / "01 - Human Behaviour.flac"
    target = local / "Björk" / "Début (Remaster)" / "01 - Human Behaviour.flac"
    text = _kodi(
        (252, "Björk - Human Behaviour", "smb://nas/Music/Björk/Début/01 - Human Behaviour.flac"),
        (241, "Other", "smb://nas/Music/Other/02.flac"),
    ).replace("\n", "\r\n")
    data = BOM_UTF8 + text.encode()
    result = rewrite_playlist(tmp_path / "Mix.m3u8", data, {source: target}, form=_form(local))

    assert result is not None
    assert result.data == BOM_UTF8 + text.replace("Début/", "Début (Remaster)/").encode()


def test_a_removed_file_s_entry_goes_with_its_extinf_line(tmp_path: Path) -> None:
    from beatneat.domain.playlist_files import rewrite_playlist

    local = tmp_path / "Music"
    source = local / "A" / "01.mp3"
    before = _kodi((10, "One", "smb://nas/Music/A/01.mp3"), (20, "Two", "smb://nas/Music/A/02.mp3"))
    result = rewrite_playlist(
        tmp_path / "Mix.m3u", before.encode(), {source: None}, form=_form(local)
    )

    assert result is not None
    assert result.data == _kodi((20, "Two", "smb://nas/Music/A/02.mp3")).encode()


def test_a_move_into_another_mapped_folder_takes_that_folder_s_kodi_path(tmp_path: Path) -> None:
    from beatneat.domain.playlist_files import rewrite_playlist

    music, books = tmp_path / "Music", tmp_path / "Books"
    form = _form(music, (music, "smb://nas/Music"), (books, "nfs://nas/books"))
    result = rewrite_playlist(
        tmp_path / "Mix.m3u",
        _kodi((10, "One", "smb://nas/Music/A/01.mp3")).encode(),
        {music / "A" / "01.mp3": books / "Read" / "01.mp3"},
        form=form,
    )

    assert result is not None
    assert result.entries[0].after == "nfs://nas/books/Read/01.mp3"


def test_a_move_out_of_every_mapped_folder_is_reported_and_left_alone(tmp_path: Path) -> None:
    from beatneat.domain.playlist_files import PlaylistFormatError, rewrite_playlist

    local = tmp_path / "Music"
    data = _kodi((10, "One", "smb://nas/Music/A/01.mp3")).encode()
    with pytest.raises(PlaylistFormatError, match="outside Living room's folders"):
        rewrite_playlist(
            tmp_path / "Mix.m3u",
            data,
            {local / "A" / "01.mp3": tmp_path / "Elsewhere" / "01.mp3"},
            report_unsupported=True,
            form=_form(local),
        )


def test_an_entry_with_a_user_name_and_password_is_reported_without_them(tmp_path: Path) -> None:
    from beatneat.domain.playlist_files import PlaylistFormatError, rewrite_playlist

    local = tmp_path / "Music"
    source = local / "A" / "01.mp3"
    changes = {source: local / "B" / "01.mp3"}
    data = _kodi((10, "One", "smb://kodi:s3cret-word@nas/Music/A/01.mp3")).encode()
    form = _form(local)
    # The exact re-read before a write never matches it.
    assert rewrite_playlist(tmp_path / "Mix.m3u", data, changes, form=form) is None
    with pytest.raises(PlaylistFormatError) as raised:
        rewrite_playlist(tmp_path / "Mix.m3u", data, changes, report_unsupported=True, form=form)
    reason = str(raised.value)
    assert "user name or password" in reason and "change it in Kodi" in reason
    assert "s3cret" not in reason and "kodi:" not in reason and "nas/Music" not in reason


def test_a_playlist_that_holds_a_password_is_never_edited(tmp_path: Path) -> None:
    """Its backup would copy the password into BeatNeat's recovery folder."""

    from beatneat.domain.playlist_files import PlaylistFormatError, rewrite_playlist

    local = tmp_path / "Music"
    source = local / "A" / "01.mp3"
    changes = {source: local / "B" / "01.mp3"}
    data = _kodi(
        (10, "One", "smb://nas/Music/A/01.mp3"),
        (20, "Other", "smb://kodi:s3cret-word@nas/Music/Other/02.mp3"),
    ).encode()
    form = _form(local)
    assert rewrite_playlist(tmp_path / "Mix.m3u", data, changes, form=form) is None
    with pytest.raises(PlaylistFormatError) as raised:
        rewrite_playlist(tmp_path / "Mix.m3u", data, changes, report_unsupported=True, form=form)
    reason = str(raised.value)
    assert "user name or password" in reason and "s3cret" not in reason
    # Without a change to make, such a playlist is left alone and not reported.
    unrelated = {local / "C" / "09.mp3": local / "D" / "09.mp3"}
    assert (
        rewrite_playlist(tmp_path / "Mix.m3u", data, unrelated, report_unsupported=True, form=form)
        is None
    )


def test_an_unmapped_entry_is_reported_only_when_it_may_name_the_changed_file(
    tmp_path: Path,
) -> None:
    from beatneat.domain.playlist_files import PlaylistFormatError, rewrite_playlist

    local = tmp_path / "Music"
    source = local / "A" / "01 - Song One.mp3"
    changes = {source: local / "B" / "01 - Song One.mp3"}
    unrelated = _kodi((10, "Other", "smb://othernas/Share/A/02 - Other.mp3")).encode()
    assert (
        rewrite_playlist(
            tmp_path / "Mix.m3u", unrelated, changes, report_unsupported=True, form=_form(local)
        )
        is None
    )
    namesake = _kodi((10, "One", "smb://othernas/Share/A/01 - Song One.mp3")).encode()
    with pytest.raises(PlaylistFormatError, match="outside Living room's folders"):
        rewrite_playlist(
            tmp_path / "Mix.m3u", namesake, changes, report_unsupported=True, form=_form(local)
        )


def test_a_kodi_entry_s_owner_is_found_through_the_form(tmp_path: Path) -> None:
    from beatneat.domain.playlist_files import (
        PlaylistEntryChange,
        playlist_entry_matches_change,
        playlist_entry_source_key,
    )

    local = tmp_path / "Music"
    source, target = local / "A" / "01.mp3", local / "B" / "01.mp3"
    entry = PlaylistEntryChange(3, "smb://nas/Music/A/01.mp3", "smb://nas/Music/B/01.mp3")
    playlist = tmp_path / "Kodi" / "Mix.m3u"
    form = _form(local)
    assert playlist_entry_source_key(playlist, entry, form) == os.path.normcase(str(source))
    assert playlist_entry_source_key(playlist, entry) is None
    assert playlist_entry_matches_change(playlist, entry, source, target, form)
    assert not playlist_entry_matches_change(playlist, entry, source, local / "C" / "01.mp3", form)


def test_the_kodi_form_round_trips_its_document(tmp_path: Path) -> None:
    from beatneat.application.kodi_playlists import KodiPlaylistForm

    form = _form(tmp_path / "Music")
    assert KodiPlaylistForm.from_document(form.document()) == form
    with pytest.raises(ValueError):
        KodiPlaylistForm.from_document({**form.document(), "mappings": []})
    with pytest.raises(ValueError):
        KodiPlaylistForm.from_document({**form.document(), "extra": 1})


# ---- the playlist review -------------------------------------------------------------------------
def _settings(local: Path, folder: Path | None, **device: Any) -> UserSettings:
    return UserSettings.model_validate(
        {
            "media_server_kodi": [
                {
                    "enabled": True,
                    "name": "Living room",
                    "url": "http://192.168.1.30:8080",
                    "mappings": [{"local_root": str(local), "server_root": "smb://nas/Music"}],
                    "playlist_folder": "" if folder is None else str(folder),
                    **device,
                }
            ]
        }
    )


def _search(settings: UserSettings) -> Any:
    from beatneat.application.kodi_playlists import kodi_playlist_sources
    from beatneat.application.playlist_index import PlaylistIndex, PlaylistSearch

    return PlaylistSearch(PlaylistIndex(), kodi=kodi_playlist_sources(settings))


@dataclass
class _Library:
    root: Path
    local: Path
    kodi: Path
    source: Path
    target: Path


@pytest.fixture
def library(tmp_path: Path) -> _Library:
    root = tmp_path / "Library"
    local = root / "Music"
    source = local / "Artist" / "Album" / "01 - Song One.mp3"
    target = local / "Artist" / "Album (Deluxe)" / "01 - Song One.mp3"
    source.parent.mkdir(parents=True)
    kodi = tmp_path / "Kodi" / "userdata" / "playlists" / "music"
    kodi.mkdir(parents=True)
    return _Library(root, local, kodi, source, target)


def _review(library: _Library, settings: UserSettings, changes: Any = None) -> Any:
    from beatneat.application.playlist_file_updates import plan_playlist_review

    return plan_playlist_review(
        (ScanRoot(library.root),),
        changes if changes is not None else {library.source: library.target},
        search=_search(settings),
    )


def test_kodi_s_playlists_join_the_review_with_the_library_s_own(library: _Library) -> None:
    evening = library.kodi / "Evening.m3u"
    kodi_bytes = _kodi(
        (215, "Artist - Song One", "smb://nas/Music/Artist/Album/01 - Song One.mp3")
    ).encode()
    evening.write_bytes(kodi_bytes)
    (library.kodi / "Unrelated.m3u").write_bytes(_kodi((1, "x", "smb://nas/Music/x.mp3")).encode())
    own = library.root / "Own.m3u8"
    own.write_bytes(f"{library.source}\n".encode())

    review = _review(library, _settings(library.local, library.kodi))

    assert review.problems == () and review.notes == ()
    by_path = {edit.path: edit for edit in review.edits}
    assert set(by_path) == {evening, own}
    kodi_edit = by_path[evening]
    assert kodi_edit.library_root == library.kodi
    assert kodi_edit.kodi is not None and kodi_edit.kodi.device == "Living room"
    assert [entry.after for entry in kodi_edit.entries] == [
        "smb://nas/Music/Artist/Album (Deluxe)/01 - Song One.mp3"
    ]
    assert kodi_edit.source_key(kodi_edit.entries[0]) == os.path.normcase(str(library.source))
    assert kodi_edit.matches_change(kodi_edit.entries[0], library.source, library.target)
    assert by_path[own].kodi is None
    # Previewing writes nothing.
    assert evening.read_bytes() == kodi_bytes


def test_a_kodi_edit_journals_its_form_and_reads_older_documents(library: _Library) -> None:
    from beatneat.application.playlist_file_updates import PlaylistEdit

    (library.kodi / "Evening.m3u").write_bytes(
        _kodi((215, "One", "smb://nas/Music/Artist/Album/01 - Song One.mp3")).encode()
    )
    (library.root / "Own.m3u8").write_bytes(f"{library.source}\n".encode())
    review = _review(library, _settings(library.local, library.kodi))
    kodi_edit, own = sorted(review.edits, key=lambda edit: edit.kodi is None)

    document = kodi_edit.document()
    assert document["kodi"] == kodi_edit.kodi.document()
    assert PlaylistEdit.from_document(document) == kodi_edit
    # A local edit's document is the same as before 0.8.64.
    assert "kodi" not in own.document()
    assert PlaylistEdit.from_document(own.document()) == own
    # A Kodi edit never journals an entry with credentials, and stays in its folder.
    tampered = {
        **document,
        "entries": [{**document["entries"][0], "before": "smb://u:p@nas/Music/A/01.mp3"}],
    }
    with pytest.raises(ValueError):
        PlaylistEdit.from_document(tampered)


def test_a_blank_playlist_folder_reads_nothing_and_says_so(library: _Library) -> None:
    (library.kodi / "Evening.m3u").write_bytes(
        _kodi((215, "One", "smb://nas/Music/Artist/Album/01 - Song One.mp3")).encode()
    )
    review = _review(library, _settings(library.local, None))

    assert review.edits == () and review.problems == ()
    (note,) = review.notes
    assert note.path is None
    assert note.reason == (
        "Living room's playlist files weren't checked: Kodi: Playlist folder is blank."
    )


def test_an_unreachable_playlist_folder_reads_nothing_and_says_why(library: _Library) -> None:
    missing = library.kodi.parent / "gone"
    review = _review(library, _settings(library.local, missing))

    assert review.edits == () and review.problems == ()
    (note,) = review.notes
    assert note.path == missing
    assert "weren't checked" in note.reason and "can't be reached" in note.reason


def test_a_change_outside_the_device_s_folders_says_nothing_about_kodi(library: _Library) -> None:
    elsewhere = library.root / "Other" / "01.mp3"
    review = _review(
        library, _settings(library.local, None), {elsewhere: library.root / "Other" / "02.mp3"}
    )
    assert review.notes == () and review.edits == ()


def test_a_disabled_device_s_playlists_are_left_alone(library: _Library) -> None:
    (library.kodi / "Evening.m3u").write_bytes(
        _kodi((215, "One", "smb://nas/Music/Artist/Album/01 - Song One.mp3")).encode()
    )
    review = _review(library, _settings(library.local, library.kodi, enabled=False))
    assert review.edits == () and review.notes == () and review.problems == ()


def test_a_credential_entry_leaves_its_playlist_unchanged_and_is_reported(
    library: _Library,
) -> None:
    secret = library.kodi / "Secret.m3u"
    secret.write_bytes(
        _kodi(
            (215, "One", "smb://kodi:s3cret-word@nas/Music/Artist/Album/01 - Song One.mp3")
        ).encode()
    )
    review = _review(library, _settings(library.local, library.kodi))

    assert review.edits == ()
    (problem,) = review.problems
    assert problem.path == secret
    assert "s3cret" not in problem.reason and "user name or password" in problem.reason


def test_the_exact_bytes_are_bound_again_before_a_write(library: _Library) -> None:
    from beatneat.application.playlist_file_updates import playlist_replacement_data

    evening = library.kodi / "Evening.m3u"
    before = _kodi((215, "One", "smb://nas/Music/Artist/Album/01 - Song One.mp3"))
    evening.write_bytes(before.encode())
    (edit,) = _review(library, _settings(library.local, library.kodi)).edits

    data = playlist_replacement_data(edit, {library.source: library.target})
    assert data == before.replace("Album/", "Album (Deluxe)/").encode()


# ---- smart playlists -----------------------------------------------------------------------------
def _xsp(*rules: tuple[str, str, str], legacy: bool = False) -> bytes:
    """A smart playlist as Kodi saves it (``legacy``: the value is the rule's text)."""

    body = "".join(
        f'    <rule field="{field}" operator="{operator}">{value}</rule>\n'
        if legacy
        else f'    <rule field="{field}" operator="{operator}">\n'
        f"        <value>{value}</value>\n    </rule>\n"
        for field, operator, value in rules
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n'
        '<smartplaylist type="songs">\n    <name>Rules</name>\n    <match>all</match>\n'
        f"{body}</smartplaylist>\n"
    ).encode()


@pytest.mark.parametrize(
    ("rule", "legacy"),
    [
        (("path", "startswith", "smb://nas/Music/Artist/Album/"), False),
        (("path", "is", "smb://NAS/Music/Artist/Album"), False),
        (("path", "contains", "Album/"), True),
        (("path", "doesnotcontain", "/Album/"), False),
        (("filename", "is", "01 - Song One.mp3"), False),
    ],
    ids=["startswith", "is", "legacy-contains", "doesnotcontain", "filename"],
)
def test_a_smart_playlist_whose_rule_names_a_moved_file_is_reported_and_never_edited(
    library: _Library, rule: tuple[str, str, str], legacy: bool
) -> None:
    smart = library.kodi / "Album.xsp"
    data = _xsp(rule, legacy=legacy)
    smart.write_bytes(data)
    target = (
        library.source.with_name("01 - Song One (Remastered).mp3")
        if rule[0] == "filename"
        else library.target
    )
    review = _review(library, _settings(library.local, library.kodi), {library.source: target})

    assert review.edits == () and review.problems == ()
    (note,) = review.notes
    assert note.path == smart
    assert note.reason.startswith("Living room: the smart playlist Album.xsp has a ")
    assert f"{rule[0]} rule" in note.reason and "01 - Song One.mp3" in note.reason
    assert "never edits smart playlists" in note.reason and "in Kodi" in note.reason
    assert smart.read_bytes() == data


def test_a_smart_playlist_the_change_leaves_alone_is_not_reported(library: _Library) -> None:
    (library.kodi / "Everything.xsp").write_bytes(
        _xsp(("path", "startswith", "smb://nas/Music/"), ("genre", "is", "Rock"))
    )
    (library.kodi / "Elsewhere.xsp").write_bytes(_xsp(("path", "is", "smb://nas/Other/")))
    assert _review(library, _settings(library.local, library.kodi)).notes == ()
    # A removed file without a kept copy simply drops out of a smart playlist.
    (library.kodi / "Album.xsp").write_bytes(_xsp(("path", "is", "smb://nas/Music/Artist/Album/")))
    review = _review(library, _settings(library.local, library.kodi), {library.source: None})
    assert review.notes == ()


def test_a_smart_playlist_that_can_t_be_read_safely_is_reported(library: _Library) -> None:
    smart = library.kodi / "Entities.xsp"
    smart.write_bytes(
        b'<?xml version="1.0"?>\n<!DOCTYPE smartplaylist [<!ENTITY a "smb://nas/Music/">]>\n'
        b'<smartplaylist type="songs"><rule field="path" operator="is">&a;</rule>'
        b"</smartplaylist>\n"
    )
    (note,) = _review(library, _settings(library.local, library.kodi)).notes
    assert note.path == smart and "couldn't be read" in note.reason


# ---- Kodi's Check --------------------------------------------------------------------------------
def _device(folder: Path | str) -> KodiConnection:
    return KodiConnection(enabled=True, name="Living room", playlist_folder=str(folder))


def test_the_check_says_whether_the_folder_is_set_reachable_and_has_playlists(
    tmp_path: Path,
) -> None:
    from beatneat.application.kodi_playlists import playlist_folder_check

    blank = playlist_folder_check(KodiConnection(name="Living room"))
    assert blank["state"] == "not_set" and blank["playlists"] is None
    assert blank["message"] == (
        "Living room: Playlist folder is blank, so its playlist files are only reported."
    )
    folder = tmp_path / "playlists" / "music"
    folder.mkdir(parents=True)
    assert playlist_folder_check(_device(folder)) == {
        "state": "reachable",
        "folder": str(folder),
        "playlists": 0,
        "smart_playlists": 0,
        "message": "Living room's playlist folder is reachable and has no playlists.",
    }
    for name in ("Evening.m3u", "Morning.M3U8", "Album.xsp", "notes.txt"):
        (folder / name).write_bytes(b"#EXTCPlayListM3U::M3U\n")
    (folder / "Old").mkdir()
    full = playlist_folder_check(_device(folder))
    assert (full["playlists"], full["smart_playlists"]) == (2, 1)
    assert full["message"] == (
        "Living room's playlist folder is reachable and has 2 playlists and 1 smart playlist."
    )
    gone = playlist_folder_check(_device(tmp_path / "gone"))
    assert gone["state"] == "unreachable" and gone["playlists"] is None
    assert gone["message"] == ("Living room's playlist folder can't be reached from this computer.")


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (PermissionError(13, "Synthetic refusal"), "refused"),
        (OSError(5, "Synthetic input/output error"), "unknown"),
    ],
    ids=["refused", "other"],
)
def test_the_check_never_says_unreachable_for_what_it_can_t_tell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: OSError, state: str
) -> None:
    from beatneat.application import kodi_playlists

    folder = tmp_path / "music"
    folder.mkdir()

    def refuse(_path: object) -> object:
        raise error

    monkeypatch.setattr(kodi_playlists.os, "scandir", refuse)
    result = kodi_playlists.playlist_folder_check(_device(folder))
    assert result["state"] == state and result["playlists"] is None
    assert "reached from this computer" not in result["message"]
    assert "unreachable" not in result["message"]
    assert "Living room's playlist folder" in result["message"]
    assert "Kodi (Living room)" not in result["message"]


def test_a_settings_profile_never_carries_a_kodi_playlist_folder(tmp_path: Path) -> None:
    from beatneat.application.settings_profile import SettingsProfileService

    folder = tmp_path / "Kodi profile" / "playlists" / "music"
    current = _settings(tmp_path / "Music", folder)
    path = tmp_path / "portable.json"
    profiles = SettingsProfileService()
    profiles.export(current, path)

    raw = path.read_bytes().decode()
    assert "Kodi profile" not in raw and "playlist_folder" not in raw
    preview = profiles.preview_import(path, current)
    assert preview.settings.media_server_kodi[0].playlist_folder == str(folder)


def test_a_device_is_named_by_its_own_name_also_in_a_form_0_8_63_journaled(tmp_path: Path) -> None:
    """0.8.64: "Living room: ...", never "Kodi (Living room): ..."; an unnamed device stays
    "Kodi"."""

    from beatneat.application.kodi_playlists import playlist_folder_check

    assert _form(tmp_path, device="Kodi (Living room)").name == "Living room"
    assert _form(tmp_path, device="Living room").name == "Living room"
    assert _form(tmp_path, device="Living room").possessive == "Living room's"
    assert _form(tmp_path, device="Kodi").name == "Kodi"
    assert KodiConnection(name="Living room").label == "Living room"
    assert KodiConnection().label == "Kodi"
    assert playlist_folder_check(KodiConnection())["message"] == (
        "Kodi: Playlist folder is blank, so its playlist files are only reported."
    )
