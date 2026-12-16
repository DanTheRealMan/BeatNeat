"""JRiver phase 2 client calls against the fake MCWS server (0.8.64).

The removal of an old library entry (``File/Delete``), the owner's own fields and the static
playlists. The fake (``tests/fake_mcws.py``) fails, and records, a delete with a ``Mode`` that
deletes or recycles the file, a delete of an entry whose file is still on disk, and any
``Playlist/...`` call on a Smartlist, so each test ends by checking it recorded none.
"""

from __future__ import annotations

import urllib.request
from collections.abc import Iterator
from urllib.parse import urlencode

import pytest
from tests.fake_mcws import FakeMCWS

from beatneat.providers import media_server_jriver
from beatneat.providers.media_server_http import MediaServerRequester, MediaServerRequestError
from beatneat.providers.media_server_jriver import (
    DELETE,
    PLAYLIST_ADD_FILES,
    PLAYLIST_CLEAR,
    PLAYLIST_FILES,
    QUERY_NAMES,
    VERIFIED_DELETE_BUILDS,
    VERIFIED_PLAYLIST_EDIT_BUILDS,
    JRiverClient,
    JRiverError,
    _refuse_unsafe_delete,
    serialized_keys,
    support_for,
)

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]

USER, PASSWORD = "mp3cleaner", "test-password"
SONG = r"M:\Music\A\01 - Song.mp3"


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def verified(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake's build as if a real-install check had verified deletes and playlist edits."""

    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", frozenset({(34, 0, 31)}))
    monkeypatch.setattr(
        media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", frozenset({(34, 0, 31)})
    )


def _client(fake: FakeMCWS) -> JRiverClient:
    return JRiverClient(
        MediaServerRequester(fake.url, query_names=QUERY_NAMES),
        username=USER,
        password=PASSWORD,
    )


def _support(client: JRiverClient):  # type: ignore[no-untyped-def]
    alive = client.alive()
    return support_for(alive.version, alive.version_text)


def _calls(fake: FakeMCWS, path: str) -> list[dict[str, str]]:
    return [params for called, params in fake.requests if called == path]


def test_deletes_and_playlist_edits_wait_for_a_verified_build() -> None:
    # Each set holds only the builds a real-install check on test data verified.
    assert (34, 0, 71) in VERIFIED_DELETE_BUILDS and len(VERIFIED_DELETE_BUILDS) == 1
    assert (34, 0, 71) in VERIFIED_PLAYLIST_EDIT_BUILDS and len(VERIFIED_PLAYLIST_EDIT_BUILDS) == 1
    support = support_for((34, 0, 31), "34.0.31")  # field writes verified (the fixture)
    assert support.field_changes and not support.entry_deletes and not support.playlist_edits
    assert support.document()["entry_deletes"] is False
    assert support.document()["playlist_edits"] is False


def test_an_unverified_build_gets_no_delete_and_no_playlist_edit(fake: FakeMCWS) -> None:
    key = fake.add(SONG)
    fake.disk.discard(SONG)
    playlist = fake.add_playlist("Mix", [key])
    client = _client(fake)
    support = _support(client)
    with pytest.raises(JRiverError, match="waits until this JRiver build is verified"):
        client.delete_entry(key, SONG, support, file_gone=lambda _name: True)
    client.playlists()
    with pytest.raises(JRiverError, match="wait until this JRiver build is verified"):
        client.rebuild_playlist(playlist, [key], support)
    assert key in fake.entries and fake.playlists[playlist].keys == [key]
    assert _calls(fake, DELETE) == _calls(fake, PLAYLIST_CLEAR) == []
    assert fake.violations == []


@pytest.mark.usefixtures("verified")
def test_an_old_entry_is_removed_by_its_key_without_a_mode(fake: FakeMCWS) -> None:
    key = fake.add(SONG, rating=4, plays=3)
    fake.disk.discard(SONG)  # the copy is in managed recovery now
    client = _client(fake)
    client.delete_entry(key, SONG, _support(client), file_gone=lambda _name: True)
    assert key not in fake.entries and fake.deleted == [key]
    assert _calls(fake, DELETE) == [{"File": str(key), "FileType": "Key"}]
    assert fake.violations == []


@pytest.mark.usefixtures("verified")
def test_an_entry_whose_file_is_still_there_is_never_removed(fake: FakeMCWS) -> None:
    key = fake.add(SONG)
    client = _client(fake)
    support = _support(client)
    with pytest.raises(JRiverError, match="still on disk"):
        client.delete_entry(key, SONG, support, file_gone=lambda _name: False)
    with pytest.raises(JRiverError, match="names another file"):
        client.delete_entry(key, r"M:\Music\B\other.mp3", support, file_gone=lambda _name: True)
    assert key in fake.entries and _calls(fake, DELETE) == []
    assert fake.violations == []


@pytest.mark.parametrize("mode", ["Disk", "Recycle", "disk", " Recycle "])
def test_a_delete_mode_is_refused_before_anything_is_sent(mode: str) -> None:
    with pytest.raises(ValueError, match="never asks JRiver to delete or recycle a file"):
        _refuse_unsafe_delete([("File", "1"), ("FileType", "Key"), ("Mode", mode)])
    with pytest.raises(ValueError, match="never asks JRiver to delete or recycle a file"):
        _refuse_unsafe_delete([("File", "1"), ("FileType", "Key"), ("DeleteMode", mode)])
    # Mode is not even a parameter the requester lets through.
    assert "Mode" not in QUERY_NAMES and "DeleteMode" not in QUERY_NAMES


@pytest.mark.parametrize(
    "params",
    [
        [("File", "1")],
        [("File", "1"), ("FileType", "Filename")],
        [("File", r"M:\Music\a.mp3"), ("FileType", "Key")],
        [("File", "1"), ("FileType", "Key"), ("Mode", "")],
        [("File", "1"), ("FileType", "Key"), ("File", "2")],
    ],
)
def test_any_other_delete_shape_is_refused(params: list[tuple[str, str]]) -> None:
    with pytest.raises(ValueError):
        _refuse_unsafe_delete(params)


def test_the_client_refuses_a_delete_mode_even_when_asked_directly(fake: FakeMCWS) -> None:
    key = fake.add(SONG)
    client = _client(fake)
    client.login()
    for mode in ("Disk", "Recycle"):
        with pytest.raises((ValueError, MediaServerRequestError)):
            client._authorized(
                DELETE, [("File", str(key)), ("FileType", "Key"), ("Mode", mode)], change=True
            )
    assert key in fake.entries and _calls(fake, DELETE) == []


def _raw(fake: FakeMCWS, call: str, **params: str) -> bytes:
    """A request straight to the fake, past BeatNeat's client (to test the fake's records)."""

    token = next(iter(fake.tokens))
    query = urlencode({**params, "Token": token})
    request = urllib.request.Request(f"{fake.url}/MCWS/v1/{call}?{query}")
    try:
        with urllib.request.urlopen(request, timeout=5) as answer:  # nosec B310 - loopback fake
            return bytes(answer.read())
    except urllib.error.HTTPError as error:
        return bytes(error.read())


@pytest.mark.parametrize("mode", ["Disk", "Recycle"])
def test_the_fake_fails_and_records_a_delete_with_a_disk_mode(fake: FakeMCWS, mode: str) -> None:
    key = fake.add(SONG)
    _client(fake).login()
    answer = _raw(fake, "File/Delete", File=str(key), FileType="Key", Mode=mode)
    assert b"Failure" in answer and key in fake.entries
    assert [violation["kind"] for violation in fake.violations] == ["would_delete_file"]


def test_the_fake_allows_an_empty_mode_and_records_a_delete_of_a_present_file(
    fake: FakeMCWS,
) -> None:
    key = fake.add(SONG)  # its file is still on the fake's disk
    _client(fake).login()
    answer = _raw(fake, "File/Delete", File=str(key), FileType="Key", Mode="")
    assert b'Status="OK"' in answer and key not in fake.entries
    assert [violation["kind"] for violation in fake.violations] == ["deleted_entry_of_present_file"]


def test_playlists_are_listed_with_their_type_and_only_static_ones_are_read(
    fake: FakeMCWS,
) -> None:
    first, second = fake.add(SONG), fake.add(r"M:\Music\A\02.mp3")
    static = fake.add_playlist("Road trip", [second, first, second])
    smart = fake.add_playlist("Top rated", [first], kind="Smartlist")
    client = _client(fake)
    listed = {playlist.playlist_id: playlist for playlist in client.playlists()}
    assert listed[static].static and listed[static].name == "Road trip"
    assert not listed[smart].static and listed[smart].kind == "Smartlist"
    assert client.playlist_keys(static) == (second, first, second)
    with pytest.raises(ValueError, match="a Smartlist is never edited"):
        client.playlist_keys(smart)
    assert [params["Playlist"] for params in _calls(fake, PLAYLIST_FILES)] == [str(static)]
    assert fake.violations == []


def test_a_playlist_not_listed_this_session_is_never_read(fake: FakeMCWS) -> None:
    playlist = fake.add_playlist("Mix", [fake.add(SONG)])
    with pytest.raises(ValueError, match="static JRiver playlists it has just listed"):
        _client(fake).playlist_keys(playlist)
    assert _calls(fake, PLAYLIST_FILES) == []


def test_the_fake_fails_and_records_a_playlist_call_on_a_smartlist(fake: FakeMCWS) -> None:
    smart = fake.add_playlist("Top rated", [fake.add(SONG)], kind="Smartlist")
    _client(fake).login()
    for call in ("Files", "Clear", "AddFiles", "MoveFile"):
        answer = _raw(fake, f"Playlist/{call}", Playlist=str(smart), Action="Serialize")
        assert b"Failure" in answer
    assert [violation["kind"] for violation in fake.violations] == ["smartlist_touched"] * 4
    assert fake.playlists[smart].keys != []


@pytest.mark.parametrize(
    ("body", "keys"),
    [
        (b"2;3;-1;10;11;10", (10, 11, 10)),
        (b"2;0;-1", ()),
        (b"1;2;5;6", (5, 6)),
    ],
)
def test_serialized_playlists_are_read_in_order(body: bytes, keys: tuple[int, ...]) -> None:
    assert serialized_keys(body) == keys


@pytest.mark.parametrize(
    "body",
    [b"", b"2;3;-1;10;11", b"3;1;-1;10", b"2;1;-1;x", b"2;1;-1;-5", b"<Response/>", b"\xff"],
)
def test_any_other_serialized_form_is_refused(body: bytes) -> None:
    with pytest.raises(JRiverError, match="cannot read"):
        serialized_keys(body)


def test_the_version_1_form_is_read_too(fake: FakeMCWS) -> None:
    fake.serialize_version = 1
    key = fake.add(SONG)
    playlist = fake.add_playlist("Mix", [key, key])
    client = _client(fake)
    client.playlists()
    assert client.playlist_keys(playlist) == (key, key)


@pytest.mark.usefixtures("verified")
def test_a_static_playlist_is_rebuilt_in_order_in_chunks(fake: FakeMCWS) -> None:
    keys = [fake.add(rf"M:\Music\A\{number:04}.mp3") for number in range(450)]
    playlist = fake.add_playlist("Long", keys)
    client = _client(fake)
    client.playlists()
    wanted = list(reversed(keys))
    client.rebuild_playlist(playlist, wanted, _support(client))
    assert client.playlist_keys(playlist) == tuple(wanted)
    assert len(_calls(fake, PLAYLIST_CLEAR)) == 1
    added = _calls(fake, PLAYLIST_ADD_FILES)
    # In order, in chunks that keep each URL well inside its 2,048-character limit.
    assert len(added) > 1
    assert [int(key) for params in added for key in params["Keys"].split(",")] == wanted
    assert all(len(params["Keys"].replace(",", "%2C")) <= 1_200 for params in added)
    assert fake.violations == []


@pytest.mark.usefixtures("verified")
def test_clearing_an_empty_playlist_that_answers_no_changes_goes_on(fake: FakeMCWS) -> None:
    keys = [fake.add(rf"M:\Music\A\{number:02}.mp3") for number in range(3)]
    playlist = fake.add_playlist("Empty", [])
    fake.no_changes_playlist_calls = {"Clear"}
    client = _client(fake)
    client.playlists()
    client.rebuild_playlist(playlist, keys, _support(client))
    assert client.playlist_keys(playlist) == tuple(keys)
    assert fake.failures == ["No changes."] and fake.violations == []


@pytest.mark.usefixtures("verified")
@pytest.mark.parametrize(("call", "message"), [("Clear", "clear"), ("AddFiles", "add")])
def test_no_changes_to_a_playlist_that_should_change_is_a_refusal(
    fake: FakeMCWS, call: str, message: str
) -> None:
    # A Clear of a playlist that holds keys, or an append, always changes it.
    keys = [fake.add(rf"M:\Music\A\{number:02}.mp3") for number in range(3)]
    playlist = fake.add_playlist("Road trip", keys[:1])
    fake.no_changes_playlist_calls = {call}
    client = _client(fake)
    client.playlists()
    with pytest.raises(JRiverError, match=f"refused to {message}"):
        client.rebuild_playlist(playlist, keys, _support(client))
    assert fake.violations == []


def test_own_fields_are_allowed_only_from_the_library_list_and_never_tag_fields(
    fake: FakeMCWS,
) -> None:
    fake.user_field("Mood Notes")
    fake.user_field("Tagged Note", saved_in_tags=True)  # a new user field's default
    fake.fields["Unsure"] = None  # JRiver does not say
    fake.fields["Not Mine"] = ""  # not saved in tags, but not a user field either
    client = _client(fake)
    own = client.own_fields(
        [
            "Mood Notes",
            "Tagged Note",
            "Unsure",
            "Not Mine",
            "Not There",
            "Genre",
            "Number Plays",
            "bpm",
        ]
    )
    assert own.allowed == ("Mood Notes",)
    assert dict(own.refused) == {
        "Tagged Note": "saved_in_tags",
        "Unsure": "tag_setting_unknown",
        "Not Mine": "not_a_user_field",
        "Not There": "not_in_library",
        "Genre": "jriver_or_managed_field",
        "Number Plays": "jriver_or_managed_field",
        "bpm": "jriver_or_managed_field",
    }


def test_an_own_field_is_written_one_per_call_only_once_allowed(fake: FakeMCWS) -> None:
    fake.user_field("Mood Notes")
    fake.user_field("Tagged Note", saved_in_tags=True)
    key = fake.add(SONG)
    client = _client(fake)
    support = _support(client)
    with pytest.raises(ValueError, match="never sends tag fields"):
        client.set_fields(key, {"Mood Notes": "calm, late"}, support)
    client.own_fields(["Mood Notes"])
    client.set_fields(key, {"Number Plays": "2", "Mood Notes": "calm, late"}, support)
    with pytest.raises(ValueError, match="never sends tag fields"):
        client.set_fields(key, {"Tagged Note": "x"}, support)
    sent = _calls(fake, media_server_jriver.SET_INFO)
    assert [params["Field"] for params in sent] == ["Number Plays", "Mood Notes"]
    assert all(params["Dirty"] == "0" and "List" not in params for params in sent)
    assert fake.entries[key].tags["Mood Notes"] == "calm, late"
    entry = client.entry(key, ("Mood Notes",))
    assert entry is not None and entry.values()["Mood Notes"] == "calm, late"
    assert fake.violations == []


@pytest.mark.usefixtures("verified")
def test_get_info_still_answers_for_a_removed_entry_so_only_a_search_decides(
    fake: FakeMCWS,
) -> None:
    key = fake.add(SONG)
    fake.disk.discard(SONG)
    client = _client(fake)
    support = _support(client)
    client.delete_entry(key, SONG, support, file_gone=lambda _name: True)
    # As on MC 34.0.71: File/GetInfo still answers for the removed key; Files/Search does not.
    assert client.entry(key) is not None
    assert client.entry_by_path(SONG, "\\") is None
    # A second removal is refused: the library no longer lists the entry.
    with pytest.raises(JRiverError, match="no longer lists the entry"):
        client.delete_entry(key, SONG, support, file_gone=lambda _name: True)
    assert len(_calls(fake, DELETE)) == 1
    assert fake.violations == []


@pytest.mark.usefixtures("verified")
def test_a_deleted_entry_comes_back_on_re_import_with_its_key_and_history(
    fake: FakeMCWS,
) -> None:
    # MC 34.0.71 (2026-11-29): after File/Delete of key 50, the file taken away and the same
    # path imported again, JRiver listed key 50 again with its plays, last played and own field
    # as they were before the delete. Its rating, a field JRiver saves in file tags, came from
    # the file again: the copy's file has none, so it read back empty (the give-back's
    # journal: the revived entry held Rating "" right after the import).
    fake.user_field("MP3C Note")
    key = fake.add(SONG, rating=4, plays=7, last_played=1_600_000_000)
    fake.set_field(key, "MP3C Note", "from the removed copy")
    client = _client(fake)
    support = _support(client)
    fake.disk.discard(SONG)
    client.delete_entry(key, SONG, support, file_gone=lambda _name: True)
    assert client.entry_by_path(SONG, "\\") is None
    fake.disk.add(SONG)
    client.import_file(SONG)  # 0.8.64 (bus 0120): one file, never a folder
    back = client.entry_by_path(SONG, "\\", ("MP3C Note",))
    assert back is not None and back.key == key
    assert back.values() == {
        "Filename": SONG,
        "Rating": "",
        "Number Plays": "7",
        "Last Played": "1600000000",
        "MP3C Note": "from the removed copy",
    }
    assert fake.violations == []


def test_the_field_list_reads_jrivers_type_flags(fake: FakeMCWS) -> None:
    # MC 34.0.71 marks fields with ";"-separated flags in Type, not a SaveInTags attribute.
    fake.user_field("Where Bought")
    fake.user_field("New Field", saved_in_tags=True)
    fake.fields["Unsure"] = None
    fake.fields["Comment"] = "SavedInTag;DefaultSearchField"
    fields = {field.name: field for field in _client(fake).fields()}
    assert (fields["Rating"].saved_in_tags, fields["Rating"].user) == (True, False)
    assert (fields["Comment"].saved_in_tags, fields["Comment"].user) == (True, False)
    assert (fields["Number Plays"].saved_in_tags, fields["Number Plays"].user) == (False, False)
    assert (fields["Where Bought"].saved_in_tags, fields["Where Bought"].user) == (False, True)
    assert (fields["New Field"].saved_in_tags, fields["New Field"].user) == (True, True)
    assert (fields["Unsure"].saved_in_tags, fields["Unsure"].user) == (None, None)
    assert _client(fake).own_fields(["Where Bought"]).allowed == ("Where Bought",)


@pytest.mark.usefixtures("verified")
def test_a_removed_entry_loses_every_playlist_place_as_on_mc_34_0_71(fake: FakeMCWS) -> None:
    # Seen on the real install: 2;5;-1;13;7;12;7;10 became 2;3;-1;13;12;10 after File/Delete of
    # key 7. That is why the places move to the kept copy before an old entry may go.
    keys = {number: fake.add(rf"M:\Music\A\{number:02}.mp3") for number in (7, 10, 12, 13)}
    playlist = fake.add_playlist("Mix", [keys[13], keys[7], keys[12], keys[7], keys[10]])
    fake.disk.discard(r"M:\Music\A\07.mp3")
    client = _client(fake)
    client.playlists()
    assert client.playlist_keys(playlist) == (keys[13], keys[7], keys[12], keys[7], keys[10])
    client.delete_entry(
        keys[7], r"M:\Music\A\07.mp3", _support(client), file_gone=lambda _name: True
    )
    assert client.playlist_keys(playlist) == (keys[13], keys[12], keys[10])
    assert fake.violations == []


def test_only_a_playlist_of_type_playlist_is_read_never_a_group_or_smartlist(
    fake: FakeMCWS,
) -> None:
    # MC 34.0.71's Playlists/List types are Playlist, Smartlist and Group.
    key = fake.add(SONG)
    static = fake.add_playlist("Road trip", [key, key])
    group = fake.add_playlist("Seasons", kind="Group")
    smart = fake.add_playlist("Top rated", [key], kind="Smartlist")
    client = _client(fake)
    kinds = {
        playlist.playlist_id: (playlist.kind, playlist.static) for playlist in client.playlists()
    }
    assert kinds == {
        static: ("Playlist", True),
        group: ("Group", False),
        smart: ("Smartlist", False),
    }
    assert client.playlist_keys(static) == (key, key)  # a repeated key is kept
    for other in (group, smart):
        with pytest.raises(ValueError, match="never edited"):
            client.playlist_keys(other)
    assert fake.violations == []


MAIN_PATH = "C:\\Users\\Fixture\\AppData\\Roaming\\J River\\Media Center 34\\Library\\"


def test_the_loaded_library_is_its_name_and_the_path_its_description_names(
    fake: FakeMCWS,
) -> None:
    # MC 34.0.71's Library/List has no Library{n}Path: the path is only in the description,
    # "'Main Library' is a local library located at C:\...\Library\".
    fake.library_path = MAIN_PATH
    fake.other_libraries = [("Living room", "dlna", "")]
    library = _client(fake).library()
    assert library.identity == f"Main Library\n{MAIN_PATH}" and library.ambiguous is None
    assert _client(fake).library_identity() == library.identity


def test_a_dlna_library_or_another_description_is_its_name_alone(fake: FakeMCWS) -> None:
    fake.library_kind = "dlna"  # "'Main Library' is a DLNA library from a device on the network"
    assert _client(fake).library().identity == "Main Library"
    fake.library_kind = "local"
    fake.library_description = "'Other name' is a local library located at C:\\Elsewhere\\"
    assert _client(fake).library().identity == "Main Library"  # the names differ


@pytest.mark.parametrize(
    ("other", "ambiguous"),
    [
        (("Main Library", "local", "C:\\Users\\Fixture\\Music\\Second\\"), False),
        (("Main Library", "local", MAIN_PATH), True),
        (("Main Library", "dlna", ""), True),
    ],
)
def test_two_libraries_with_one_name_are_told_apart_only_by_their_paths(
    fake: FakeMCWS, other: tuple[str, str, str], ambiguous: bool
) -> None:
    fake.library_path = MAIN_PATH
    fake.other_libraries = [other]
    library = _client(fake).library()
    assert (library.ambiguous == "Main Library") is ambiguous
    assert library.identity == f"Main Library\n{MAIN_PATH}"
