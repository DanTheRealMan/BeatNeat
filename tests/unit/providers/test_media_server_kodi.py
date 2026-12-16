"""Kodi's JSON-RPC client over the wire: the allowed calls, limits, versions, paging at 190,000
songs and a certificate changed mid-session (0.8.63)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.fake_kodi import FakeKodi

from beatneat.providers.http import HttpResponse
from beatneat.providers.media_server_http import MediaServerRequester, MediaServerRequestError
from beatneat.providers.media_server_kodi import (
    CHANGES,
    METHODS,
    KodiClient,
    KodiError,
    KodiSupport,
    KodiVersion,
    kodi_probe_request,
    last_played_seconds,
    last_played_text,
    read_kodi_probe,
    support_for,
)

pytestmark = pytest.mark.allow_loopback
TESTED = KodiSupport("tested", "21.3", "13.5.0")


@pytest.fixture
def fake() -> Iterator[FakeKodi]:
    server = FakeKodi().start()
    try:
        yield server
    finally:
        server.close()


def _client(fake: FakeKodi, password: str = "test-password") -> KodiClient:
    return KodiClient(MediaServerRequester(fake.url), username="kodi", password=password)


@pytest.mark.parametrize(
    ("program", "interface", "automatic"),
    (
        ("22.0 releasecandidate", (13, 2000, 0), True),
        ("22.0", (13, 2000, 0), False),
        ("22.0 releasecandidate", (13, 2000, 1), False),
    ),
)
def test_automatic_changes_match_the_exact_verified_build(
    program: str, interface: tuple[int, int, int], automatic: bool
) -> None:
    support = support_for(KodiVersion(interface, "Kodi", program))

    assert support.changes
    assert support.automatic_changes is automatic


def test_the_allowed_calls_are_kodis_documented_reads_and_four_library_changes() -> None:
    assert {"AudioLibrary.SetSongDetails", "AudioLibrary.Scan", "AudioLibrary.Clean"} <= CHANGES
    assert "Textures.RemoveTexture" in CHANGES
    # Nothing that writes or deletes a file, edits a playlist or touches the queue.
    assert not any(
        method.startswith(("Files.Set", "Files.Delete", "Playlist.", "Player.", "Addons."))
        for method in METHODS
    )
    assert "Files.GetDirectory" in METHODS and "Files.PrepareDownload" not in METHODS


def test_a_call_outside_the_set_or_a_tag_field_is_refused_before_a_byte(fake: FakeKodi) -> None:
    client = _client(fake)
    with pytest.raises(ValueError, match="not one BeatNeat sends"):
        client.call("Files.Delete", {"file": "smb://nas/Music/A/01.mp3"})
    with pytest.raises(ValueError, match="tag fields"):
        client.call("AudioLibrary.SetSongDetails", {"songid": 1, "title": "New"})
    with pytest.raises(ValueError, match="tag fields"):
        client.set_song(1, {"genre": "Rock"}, TESTED)
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        client.set_song(1, {"lastplayed": "2026-10-01T20:15:00"}, TESTED)
    with pytest.raises(ValueError, match="64 KiB"):
        client.call("AudioLibrary.Scan", {"directory": "x" * 70_000})
    assert fake.requests == []
    assert fake.violations == []


def test_kodi_checks_the_user_on_every_request(fake: FakeKodi) -> None:
    with pytest.raises(KodiError) as refused:
        _client(fake, "wrong").version()
    assert refused.value.status == 401
    assert "web-server user or password" in str(refused.value)


@pytest.mark.parametrize(
    ("interface", "state"),
    [
        ((13, 5, 0), "tested"),
        ((13, 0, 0), "tested"),
        ((12, 4, 0), "tested"),
        ((13, 2000, 0), "tested"),
        ((14, 0, 0), "untested"),
        ((11, 0, 0), "too_old"),
    ],
)
def test_versions_and_the_tested_range(interface: tuple[int, int, int], state: str) -> None:
    fake = FakeKodi(interface=interface).start()
    try:
        version = _client(fake).version()
        assert version.interface == interface and version.version_text == "21.3"
        support = support_for(version)
        assert support.state == state
        assert support.changes is (state == "tested")
    finally:
        fake.close()


def test_changes_need_a_tested_version(fake: FakeKodi) -> None:
    untested = support_for(KodiVersion((14, 0, 0), "Kodi", "23.0"))
    client = _client(fake)
    for change in (
        lambda: client.set_song(1, {"playcount": 3}, untested),
        lambda: client.scan("smb://nas/Music/A", untested),
        lambda: client.clean(untested),
        lambda: client.remove_texture(1, untested),
    ):
        with pytest.raises(KodiError, match="not tested"):
            change()
    assert fake.requests == []


def test_a_song_is_found_by_its_exact_path_only(fake: FakeKodi) -> None:
    song = fake.library.add("smb://nas/Music/A/Song_1.mp3", userrating=7, playcount=2)
    fake.library.add("smb://nas/Music/A/SongX1.mp3")  # LIKE's _ would match this one too
    client = _client(fake)
    found = client.song_by_path("smb://nas/Music/A/Song_1.mp3", "/")
    assert found is not None and found.songid == song and found.userrating == 7
    # Network paths keep their case: another case is another file.
    assert client.song_by_path("smb://nas/Music/a/song_1.mp3", "/") is None
    assert [item.file for item in client.folder_songs("smb://nas/Music/A", "/")] == [
        "smb://nas/Music/A/Song_1.mp3",
        "smb://nas/Music/A/SongX1.mp3",
    ]
    assert client.song(999) is None  # Kodi answers "invalid params" for a gone song


def test_190000_songs_are_read_in_pages(fake: FakeKodi) -> None:
    fake.library.add_many([f"smb://nas/Music/{n // 200:04d}/{n:06d}.flac" for n in range(190_000)])
    songs, total, stopped = _client(fake).all_songs()
    assert (len(songs), total, stopped) == (190_000, 190_000, False)
    pages = fake.calls("AudioLibrary.GetSongs")
    assert len(pages) == 76
    assert all(page["limits"]["end"] - page["limits"]["start"] <= 2_500 for page in pages)


def test_an_answer_past_the_size_limit_is_read_again_in_smaller_pages(fake: FakeKodi) -> None:
    long = "x" * 300
    fake.library.add_many([f"smb://nas/Music/{long}/{n:05d}.mp3" for n in range(3_000)])
    songs, total, _stopped = _client(fake).all_songs()
    assert len(songs) == total == 3_000
    sizes = [
        page["limits"]["end"] - page["limits"]["start"]
        for page in fake.calls("AudioLibrary.GetSongs")
    ]
    assert sizes[0] == 2_500 and min(sizes) < 2_500


def test_a_paused_read_stops_between_pages(fake: FakeKodi) -> None:
    fake.library.add_many([f"smb://nas/Music/A/{n:05d}.mp3" for n in range(6_000)])
    asked = iter([False, False, True])
    songs, total, stopped = _client(fake).all_songs(is_cancelled=lambda: next(asked, True))
    assert stopped and total == 6_000 and len(songs) == 5_000


def test_scanning_state_settings_sources_and_reachability(fake: FakeKodi) -> None:
    fake.library.sources = ["smb://nas/Music/", "nfs://nas/Other/"]
    fake.library.offline = {"nfs://nas/Other/"}
    client = _client(fake)
    assert client.is_scanning() is False
    assert client.setting("musiclibrary.updateonstartup") is False
    assert client.sources() == ["smb://nas/Music/", "nfs://nas/Other/"]
    assert client.can_list("smb://nas/Music/") is True
    assert client.can_list("nfs://nas/Other/") is False
    # 0.8.64 (finding 1): a refusal is "can't tell", never "unreachable".
    assert client.list_state("nfs://nas/Other/") == "cant_tell"
    assert [(item.sourceid, item.paths) for item in client.music_sources()] == [
        (1, ("smb://nas/Music/",)),
        (2, ("nfs://nas/Other/",)),
    ]


def test_kodi_22_refuses_every_folder_so_a_refusal_says_only_that_it_cant_tell() -> None:
    """Kodi 22.0 RC2, interface 13.2000.0 (the real install, 2026-11-29): Files.GetDirectory
    answers -32602 for every file-system path, its own source and special:// included; its
    library's own addresses answer."""

    fake = FakeKodi(interface=(13, 2000, 0), version=(22, 0))
    fake.refuse_file_paths = True
    fake.library.sources = ["smb://nas/Music/"]
    fake.start()
    try:
        client = _client(fake)
        assert support_for(client.version()).state == "tested"
        assert client.list_state("smb://nas/Music/") == "cant_tell"
        assert client.list_state("special://profile/") == "cant_tell"
        [source] = client.music_sources()
        assert source.library_address == "musicdb://sources/1/"
        assert client.list_state(source.library_address) == "listed"
        assert client.list_state("musicdb://sources/") == "listed"
        assert client.list_state("musicdb://sources/9/") == "cant_tell"
        with pytest.raises(KodiError) as refused:
            _client(fake, "wrong").list_state("musicdb://sources/")
        assert refused.value.status == 401  # a refused password is never "can't tell"
    finally:
        fake.close()


def test_last_played_text_round_trips_in_local_time() -> None:
    seconds = last_played_seconds("2026-10-01 20:15:00")
    assert seconds is not None and last_played_text(seconds) == "2026-10-01 20:15:00"
    assert last_played_seconds("") is None and last_played_seconds("yesterday") is None
    assert last_played_text(None) == ""


def test_the_stored_key_probe_asks_the_version_read_only() -> None:
    request = kodi_probe_request(
        "http://192.168.1.30:8080", "kodi", "secret", is_cancelled=lambda: False
    )
    assert request.method == "POST" and request.url.endswith("/jsonrpc")
    assert b"JSONRPC.Version" in (request.body or b"")
    assert request.headers["Authorization"].startswith("Basic ")
    ok = HttpResponse(200, {}, b'{"jsonrpc":"2.0","id":1,"result":{"version":{"major":13}}}')
    assert read_kodi_probe(ok) == "ok"
    assert read_kodi_probe(HttpResponse(401, {}, b"")) == "rejected"
    assert read_kodi_probe(HttpResponse(200, {}, b"<html>")) == "unexpected_response"


def test_a_certificate_changed_mid_session_is_refused_before_anything_is_sent(
    tmp_path: Path,
) -> None:
    from tests.unit.providers.test_tls_pin import _certificate

    from beatneat.providers.tls_pin import read_certificate_facts

    context, der = _certificate(tmp_path, "kodi-first", common_name="Kodi")
    fake = FakeKodi()
    fake.tls = context
    fake.start()
    try:
        fake.library.add("smb://nas/Music/A/01.mp3", playcount=3)
        requester = MediaServerRequester(fake.url, pinned_sha256=read_certificate_facts(der).sha256)
        client = KodiClient(requester, username="kodi", password="test-password")
        assert client.version().interface == (13, 5, 0)
        fake.tls, _new = _certificate(tmp_path, "kodi-second", common_name="Kodi")
        before = len(fake.requests)
        with pytest.raises(MediaServerRequestError) as refused:
            client.set_song(1, {"playcount": 4}, TESTED)
        assert refused.value.reason == "certificate_changed"
        assert len(fake.requests) == before  # nothing reached Kodi
        assert fake.library.songs[1].playcount == 3
    finally:
        fake.close()


def test_the_fake_fails_and_records_any_call_outside_the_allowed_set(fake: FakeKodi) -> None:
    import base64
    import json

    requester = MediaServerRequester(fake.url)
    authorization = "Basic " + base64.b64encode(b"kodi:test-password").decode()
    answer = requester.send(
        "POST",
        "/jsonrpc",
        headers={"Authorization": authorization},
        document={"jsonrpc": "2.0", "id": 1, "method": "Files.Delete", "params": {"file": "x"}},
    )
    assert json.loads(answer.body)["error"]["code"] == -32601
    assert fake.violations == [{"kind": "not_allowed", "method": "Files.Delete"}]
    assert fake.requests == [("Files.Delete", {"file": "x"})]
