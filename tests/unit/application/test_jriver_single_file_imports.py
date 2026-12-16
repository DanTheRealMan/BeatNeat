"""JRiver reads one rewritten file again and keeps every value the write didn't set (0.8.64, C).

Bus 0117 to 0123. On MC 34.0.71 ``Library/Import`` of one file reads only that file again: its
Rating always (empty when the file has none), and each field JRiver saves in tags where the file
has that tag (a Comment the file lacks stays); plays stay, and the folder's other entries are
untouched. BeatNeat's write is the only reason a JRiver value may change, so every value the
write didn't set (its receipt says which, recorded at commit time) is put back after the import,
journaled and undoable. Every test runs against the fake MCWS server and a synthetic database.
"""

from __future__ import annotations

import http.client
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from tests.fake_mcws import TAGGED, FakeMCWS
from tests.unit.application.test_jriver_removed_copies import World, _two_copies, _world

from beatneat.providers import media_server_jriver
from beatneat.providers.http import MAXIMUM_PROVIDER_URL_LENGTH
from beatneat.providers.media_server_http import MediaServerRequester
from beatneat.providers.media_server_jriver import (
    GET_INFO,
    PUT_BACK_URL_LIMIT,
    QUERY_NAMES,
    SET_INFO,
    VERIFIED_TAG_FIELD_BUILDS,
    JRiverClient,
    support_for,
)
from beatneat.ui.jriver_settings import IMPORT_LINE, line_text

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
RECEIPT = "c" * 32
SONG = ("A", "01 - Song.mp3")
NEIGHBOUR = ("A", "02 - Other.mp3")
CORE = frozenset({"title", "artist", "album_artist", "album", "track", "disc", "date", "genre"})


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def make_world(tmp_path: Path, fake: FakeMCWS) -> Iterator[Callable[..., World]]:
    databases: list[Any] = []

    def build(**settings: Any) -> World:
        world, database = _world(tmp_path, fake, **settings)
        databases.append(database)
        return world

    yield build
    for database in databases:
        database.dispose()


@pytest.fixture
def world(make_world: Callable[..., World]) -> World:
    return make_world()


@pytest.fixture
def deletes_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", frozenset({(34, 0, 31)}))


def _song(world: World) -> int:
    """A song JRiver rated 4 and filed under Jazz itself (its file says Rock, and has no rating)."""

    key = world.fake.add(world.server_path(*SONG), rating=4, plays=7)
    world.fake.entries[key].tags["Genre"] = "Jazz"
    world.fake.tag_file(world.server_path(*SONG), {"Genre": "Rock"})
    return key


def _rewrite(world: World, fields: frozenset[str], *, receipt: str = RECEIPT) -> Any:
    """Apply rewrote the song's tags: its receipt records the fields the write set."""

    path = world.local_path(*SONG)
    world.fields[receipt] = {path: fields}
    return world.engine.queue({receipt: ([(path, "modified")], [])})


def _sent(world: World) -> tuple[dict[str, Any], dict[str, Any]]:
    preview = world.engine.preview()
    return preview, world.engine.send(preview["confirmation_id"])


def _tag_calls(world: World, key: int) -> list[tuple[str, str]]:
    return [
        (params["Field"], params["Value"])
        for path, params in world.fake.requests
        if path == SET_INFO and params.get("File") == str(key)
    ]


def test_the_rating_is_put_back_when_the_rewrite_did_not_touch_it(world: World) -> None:
    key = _song(world)
    _rewrite(world, CORE)
    preview, sent = _sent(world)
    [line] = preview["lines"]
    assert (line["action"], line["key"], line["fields_set"]) == ("import", key, sorted(CORE))
    assert sent["status"] == "completed"
    entry = world.fake.entries[key]
    # JRiver read Rating from the file (none); the write didn't set it, so it is put back.
    assert (entry.rating, entry.plays) == (4, 7)
    assert ("Rating", "4") in _tag_calls(world, key)
    assert world.fake.violations == []


def test_the_rating_is_not_put_back_when_the_rewrite_wrote_a_rating_tag(world: World) -> None:
    key = _song(world)
    world.fake.tag_file(world.server_path(*SONG), {"Genre": "Rock", "Rating": "5"})
    _rewrite(world, CORE | {"rating"})
    _preview, sent = _sent(world)
    assert sent["status"] == "completed"
    assert world.fake.entries[key].rating == 5  # the file's, as written
    assert _tag_calls(world, key) == []
    # Read as one file, and JRiver's own Genre (the write set it too) takes the file's.
    assert world.fake.imports == [world.server_path(*SONG)]
    assert world.fake.entries[key].tags["Genre"] == "Rock"
    assert world.fake.violations == []


def test_a_jriver_only_genre_is_kept_when_the_rewrite_did_not_set_genre(world: World) -> None:
    key = _song(world)
    _rewrite(world, frozenset({"lyrics"}))
    _preview, sent = _sent(world)
    assert sent["status"] == "completed"
    entry = world.fake.entries[key]
    # JRiver read Rock from the file; the write set only the lyrics, so Jazz goes back.
    assert (entry.tags["Genre"], entry.rating) == ("Jazz", 4)
    assert ("Genre", "Jazz") in _tag_calls(world, key)
    calls = [params for path, params in world.fake.requests if path == SET_INFO]
    assert all(params["Dirty"] == "0" and "," not in params["Field"] for params in calls)
    assert world.fake.violations == []


def test_genre_is_left_as_written_when_the_rewrite_set_it(world: World) -> None:
    key = _song(world)
    _rewrite(world, CORE)
    _sent(world)
    assert world.fake.entries[key].tags["Genre"] == "Rock"
    assert all(field != "Genre" for field, _value in _tag_calls(world, key))
    # The one file, journaled with what JRiver held before it was read.
    assert world.fake.imports == [world.server_path(*SONG)]
    backups = [
        event.details
        for entry in world.engine.journal.recent(limit=5)
        for event in world.engine.journal.events(entry.entry_id)
        if event.event_type == "ENTRY_BACKUP"
    ]
    assert backups[-1]["values"]["Genre"] == "Jazz"


def test_the_other_tracks_in_the_folder_are_untouched(world: World) -> None:
    key = _song(world)
    neighbour = world.fake.add(world.server_path(*NEIGHBOUR), rating=4, plays=2)
    world.fake.entries[neighbour].tags["Genre"] = "Jazz"
    world.fake.tag_file(world.server_path(*NEIGHBOUR), {"Genre": "Pop"})
    _rewrite(world, CORE)
    _sent(world)
    # One file read again, never its folder: the neighbour keeps what JRiver holds.
    assert world.fake.imports == [world.server_path(*SONG)]
    other = world.fake.entries[neighbour]
    assert (other.rating, other.plays, other.tags["Genre"]) == (4, 2, "Jazz")
    assert _tag_calls(world, neighbour) == []
    assert world.fake.entries[key].rating == 4


def test_undo_writes_back_exactly_the_values_before_the_import(world: World) -> None:
    key = _song(world)
    world.identities[world.local_path(*SONG)] = (100, 1)
    _rewrite(world, CORE)
    _preview, sent = _sent(world)
    assert world.fake.entries[key].tags["Genre"] == "Rock"  # as the write set it
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    undone = world.engine.undo(follow_up)
    assert undone["status"] == "undone" and undone["undone_count"] == 1
    entry = world.fake.entries[key]
    # Exactly what the entry held just before the import: its Genre, rating and plays.
    assert (entry.rating, entry.tags["Genre"], entry.plays) == (4, "Jazz", 7)
    assert ("Genre", "Jazz") in _tag_calls(world, key)
    assert world.fake.violations == []


@pytest.mark.parametrize("newer", ["jriver", "file"])
def test_undo_refuses_when_anything_newer_changed_the_entry_or_the_file(
    world: World, newer: str
) -> None:
    # Bus 0120: exact, and refused when something newer changed the entry or the file since.
    key = _song(world)
    world.identities[world.local_path(*SONG)] = (100, 1)
    _rewrite(world, CORE)
    _preview, sent = _sent(world)
    if newer == "jriver":
        world.fake.entries[key].rating = 2  # rated in JRiver since
    else:
        world.identities[world.local_path(*SONG)] = (120, 2)  # a newer write of the file
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "partial"
    reason = undone["left_alone"][0]["reason"]
    assert ("changed in JRiver since" if newer == "jriver" else "file changed since") in reason
    assert world.fake.entries[key].tags["Genre"] == "Rock"  # left as it was
    assert world.fake.entries[key].rating == (2 if newer == "jriver" else 4)


def test_the_preview_line_names_the_single_file(world: World) -> None:
    key = _song(world)
    _rewrite(world, CORE)
    [line] = world.engine.preview()["lines"]
    assert line["key"] == key
    assert line_text(line) == (
        world.local_path(*SONG),
        "Read again",
        "Rating 4, Genre Jazz",
        IMPORT_LINE,
    )
    assert "read 1 file again" in world.engine.preview()["headline"]


def test_an_unverified_build_puts_back_no_tag_field_and_reads_nothing_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = _song(world)
    _rewrite(world, frozenset({"lyrics"}))
    preview = world.engine.preview()
    monkeypatch.setattr(media_server_jriver, "VERIFIED_TAG_FIELD_BUILDS", frozenset())
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "partial" and sent["follow_ups"][0]["refused"] == 1
    refused = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])[-2]
    assert refused.details["reason"] == "tag_fields_not_verified"
    assert "isn't verified for putting back its own tag values" in refused.message
    assert world.fake.imports == []
    entry = world.fake.entries[key]
    assert (entry.rating, entry.tags["Genre"]) == (4, "Jazz")


def test_only_mc_34_0_71_is_verified_for_tag_field_put_backs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The module's own set, as imported before the test fixture widened it.
    assert frozenset({(34, 0, 71)}) == VERIFIED_TAG_FIELD_BUILDS
    monkeypatch.setattr(
        media_server_jriver, "VERIFIED_FIELD_WRITE_BUILDS", frozenset({(34, 0, 71), (34, 0, 72)})
    )
    monkeypatch.setattr(media_server_jriver, "VERIFIED_TAG_FIELD_BUILDS", VERIFIED_TAG_FIELD_BUILDS)
    assert support_for((34, 0, 71)).tag_field_put_backs is True
    assert support_for((34, 0, 72)).tag_field_put_backs is False
    assert support_for((34, 0, 72)).document()["tag_field_put_backs"] is False


def test_no_folder_is_ever_imported() -> None:
    assert not hasattr(JRiverClient, "import_folder")
    client = JRiverClient.__new__(JRiverClient)
    for folder in (r"M:\Music\A", "M:\\Music\\A\\", "/music/a/"):
        with pytest.raises(ValueError, match="never a folder"):
            client.import_file(folder)


@pytest.mark.parametrize(
    ("writer", "reason"), [(None, "fields_unknown"), ("conversion", "converted")]
)
def test_an_unknown_write_is_reported_and_nothing_is_read_again(
    world: World, writer: str | None, reason: str
) -> None:
    key = _song(world)
    world.fields.unknown.add(RECEIPT)
    if writer is not None:
        world.writers[RECEIPT] = writer
    world.engine.queue({RECEIPT: ([(world.local_path(*SONG), "modified")], [])})
    preview, sent = _sent(world)
    assert [(line["action"], line.get("reason")) for line in preview["lines"]] == [
        ("report", reason)
    ]
    text = line_text(preview["lines"][0])[3]
    assert ("converted this file" in text) is (writer == "conversion")
    assert sent["status"] == "completed"
    assert world.fake.imports == [] and _tag_calls(world, key) == []


def test_a_rename_is_pointed_with_no_unknown_line(world: World) -> None:
    key = world.fake.add(world.server_path(*SONG), rating=4)
    old, new = world.local_path(*SONG), world.local_path("B", "01 - Song.mp3")
    # A rename records that it set no tag field (no entry in world.fields: nothing set).
    world.engine.queue({RECEIPT: ([(old, "deleted"), (new, "created")], [(old, new)])})
    preview, sent = _sent(world)
    assert [line["action"] for line in preview["lines"]] == ["point"]
    assert sent["status"] == "completed"
    assert world.fake.entries[key].filename == world.server_path("B", "01 - Song.mp3")
    assert world.fake.imports == []


@pytest.mark.usefixtures("deletes_verified")
def test_a_restored_copys_give_back_goes_at_once_under_remove(
    make_world: Callable[..., World],
) -> None:
    world = make_world(jriver_old_entries="remove")
    old, kept = _two_copies(world)
    world.remove(SONG, ("A", "01 - Song.flac"))
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed" and old not in world.fake.entries
    world.restore(SONG)  # a managed restore: no tag field set
    preview, restored = _sent(world)
    assert [line["action"] for line in preview["lines"]] == ["import", "give_back"]
    assert restored["status"] == "completed"
    assert world.fake.imports == [world.server_path(*SONG)]
    back = world.fake.by_name(world.server_path(*SONG))
    assert back is not None and (back.rating, back.plays) == (4, 10)
    assert (world.fake.entries[kept].rating, world.fake.entries[kept].plays) == (0, 2)
    assert world.fake.violations == []


def test_a_carry_waits_until_jriver_lists_the_file_across_a_restart(
    tmp_path: Path, fake: FakeMCWS, make_world: Callable[..., World]
) -> None:
    # Bus 0122: under Import the new file and carry its history, a carry JRiver can't make yet
    # (its file isn't listed, and the write's fields are unknown so nothing imports it) waits on
    # the waiting list instead of closing for good, and goes once JRiver lists the file.
    world = make_world(jriver_moved_files="import_and_carry")
    old = fake.add(world.server_path(*SONG), rating=5, plays=3)
    world.fields.unknown.add(RECEIPT)
    source, target = world.local_path(*SONG), world.local_path("B", "01 - Song.mp3")
    world.engine.queue({RECEIPT: ([(source, "deleted"), (target, "created")], [(source, target)])})
    preview, sent = _sent(world)
    assert [line["action"] for line in preview["lines"]] == ["report", "carry"]
    assert sent["follow_ups"][0]["waiting"] == [target]
    refused = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])[-2]
    assert refused.details["reason"] == "waiting"
    assert "waits and goes once JRiver lists it" in refused.message
    assert world.engine.waiting()["change_count"] == 1

    # BeatNeat restarts; JRiver's own Auto-Import lists the file meanwhile.
    restarted, database = _world(tmp_path, fake, jriver_moved_files="import_and_carry")
    try:
        restarted.fields.unknown.add(RECEIPT)
        new = fake.auto_import(world.server_path("B", "01 - Song.mp3"))
        assert restarted.engine.waiting()["change_count"] == 1
        again = restarted.engine.preview()
        carry = next(line for line in again["lines"] if line["action"] == "carry")
        assert carry["key"] == new
        assert restarted.engine.send(again["confirmation_id"])["status"] == "completed"
        entry = fake.entries[new]
        assert (entry.rating, entry.plays) == (5, 3)
        assert (fake.entries[old].rating, fake.entries[old].plays) == (5, 3)  # the old stays
        assert restarted.engine.waiting()["items"] == []
    finally:
        database.dispose()


def test_the_fake_reads_a_file_again_as_the_probe_showed(fake: FakeMCWS) -> None:
    song = fake.add(r"M:\Music\A\01.mp3", rating=4, plays=7)
    fake.entries[song].tags.update({"Genre": "Jazz", "Album": "Own", "Comment": "mine"})
    fake.tag_file(r"M:\Music\A\01.mp3", {"Genre": "Rock"})
    other = fake.add(r"M:\Music\A\02.mp3", rating=3)
    fake.tag_file(r"M:\Music\A\03.mp3", {"Genre": "Pop", "Rating": "2"})
    fake._import({"Path": r"M:\Music\A\01.mp3"})
    entry = fake.entries[song]
    # Rating always; Genre where the file has it; Album and Comment the file lacks stay; plays.
    assert (entry.rating, entry.plays) == (0, 7)
    assert entry.tags == {"Genre": "Rock", "Album": "Own", "Comment": "mine"}
    assert fake.entries[other].rating == 3  # only that file
    fake._import({"Path": r"M:\Music\A\03.mp3"})
    added = fake.by_name(r"M:\Music\A\03.mp3")
    assert added is not None and (added.rating, added.tags["Genre"]) == (2, "Pop")


# Bus 0124: a value BeatNeat can't put back (a control character other than a line break,
# or one too long for a put-back's URL) keeps the file from being read again; nothing is
# imported, and no put-back or Undo write raises out of a send. Line breaks and values past the
# provider-wide 2,048 go back as MC 34.0.71 showed (PUT_BACK_URL_LIMIT).
LONG = "x" * 5_000  # past the provider-wide URL limit, within PUT_BACK_URL_LIMIT
OVER = "x" * (PUT_BACK_URL_LIMIT + 1)  # past the limit in force


def _jriver_only(world: World, field: str, value: str, *, file_value: str = "the file's") -> int:
    world.fake.fields[field] = TAGGED
    key = world.fake.add(world.server_path(*SONG), rating=4)
    world.fake.entries[key].tags[field] = value
    world.fake.tag_file(world.server_path(*SONG), {field: file_value, "Genre": "Rock"})
    return key


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("Lyrics", "a bell\x07in the lyrics"),
        ("Comment", "a\ttab"),
        ("Comment", OVER),
    ],
    ids=["control_character", "tab", "comment_over_the_limit"],
)
def test_a_jriver_only_value_that_cant_be_put_back_keeps_the_file_from_being_read_again(
    world: World, field: str, value: str
) -> None:
    key = _jriver_only(world, field, value)
    _rewrite(world, frozenset({"genre"}))
    preview, sent = _sent(world)
    [line] = preview["lines"]
    assert (line["action"], line["reason"], line["fields"]) == (
        "report",
        "put_back_unsafe",
        [field],
    )
    assert f"JRiver's own {field} can't be put back by BeatNeat" in line_text(line)[3]
    assert sent["status"] == "completed"
    assert world.fake.imports == []
    assert world.fake.entries[key].tags[field] == value
    assert world.fake.violations == []


@pytest.mark.parametrize("newline", ["\r\n", "\n"], ids=["crlf", "lf"])
def test_multi_line_lyrics_are_put_back_exactly_after_the_import(
    world: World, newline: str
) -> None:
    lyrics = newline.join(["Première ligne", "zweite Zeile ✓", "", "last"])
    key = _jriver_only(world, "Lyrics", lyrics)
    _rewrite(world, frozenset({"genre"}))
    preview, sent = _sent(world)
    [line] = preview["lines"]
    assert line["action"] == "import" and line["now"]["Lyrics"] == lyrics
    assert sent["status"] == "completed"
    assert world.fake.imports == [world.server_path(*SONG)]
    entry = world.fake.entries[key]
    assert (entry.tags["Lyrics"], entry.tags["Genre"], entry.rating) == (lyrics, "Rock", 4)
    assert ("Lyrics", lyrics) in _tag_calls(world, key)
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "undone"
    assert world.fake.entries[key].tags["Lyrics"] == lyrics
    assert world.fake.violations == []


def test_a_value_past_2048_but_within_the_put_back_limit_is_put_back(world: World) -> None:
    key = _jriver_only(world, "Comment", LONG)
    _rewrite(world, frozenset({"genre"}))
    _preview, sent = _sent(world)
    assert sent["status"] == "completed"
    assert world.fake.entries[key].tags["Comment"] == LONG
    assert ("Comment", LONG) in _tag_calls(world, key)
    # Only the put-back's SetInfo went past the provider-wide limit.
    long_calls = [
        path
        for path, params in world.fake.requests
        if any(len(value) > MAXIMUM_PROVIDER_URL_LENGTH for value in params.values())
    ]
    assert long_calls and set(long_calls) == {SET_INFO}
    assert world.fake.violations == []


def test_dropping_the_put_back_limit_back_to_2048_refuses_that_value_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_server_jriver, "PUT_BACK_URL_LIMIT", MAXIMUM_PROVIDER_URL_LENGTH)
    key = _jriver_only(world, "Comment", LONG)
    _rewrite(world, frozenset({"genre"}))
    preview, _sent_result = _sent(world)
    assert [line.get("reason") for line in preview["lines"]] == ["put_back_unsafe"]
    assert world.fake.imports == []
    assert world.fake.entries[key].tags["Comment"] == LONG


def test_a_long_value_the_import_would_not_change_is_refused_too(world: World) -> None:
    # BeatNeat can't confirm the file holds exactly that value, so it doesn't risk it.
    key = _jriver_only(world, "Comment", OVER, file_value=OVER)
    _rewrite(world, frozenset({"genre"}))
    preview, _sent_result = _sent(world)
    assert [line.get("reason") for line in preview["lines"]] == ["put_back_unsafe"]
    assert world.fake.imports == []
    assert world.fake.entries[key].tags["Comment"] == OVER


def test_a_value_that_turns_unsafe_after_the_preview_is_refused_before_the_import(
    world: World,
) -> None:
    key = _jriver_only(world, "Lyrics", "one line")
    _rewrite(world, frozenset({"genre"}))
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["import"]
    world.fake.entries[key].tags["Lyrics"] = "one line\x07and a bell"  # edited in JRiver since
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "partial" and sent["follow_ups"][0]["refused"] == 1
    refused = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])[-2]
    assert refused.details["reason"] == "put_back_unsafe"
    assert world.fake.imports == []


def test_a_put_back_that_raises_is_a_failed_line_and_undo_still_restores_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = _song(world)
    _rewrite(world, frozenset({"lyrics"}))  # Genre (JRiver's Jazz) must be put back
    preview = world.engine.preview()
    real = JRiverClient.put_back_tag_fields

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise ValueError("refused before sending")

    monkeypatch.setattr(JRiverClient, "put_back_tag_fields", refuse)
    sent = world.engine.send(preview["confirmation_id"])  # never raises
    outcome = sent["follow_ups"][0]
    assert outcome["failed"] == 1
    failed = world.engine.journal.events(outcome["follow_up_id"])[-2]
    assert failed.event_type == "ENTRY_FAILED"
    assert "couldn't put back" in failed.message
    assert world.fake.entries[key].tags["Genre"] == "Rock"  # the import read the file
    monkeypatch.setattr(JRiverClient, "put_back_tag_fields", real)
    undone = world.engine.undo(outcome["follow_up_id"])
    assert undone["status"] == "undone" and undone["undone_count"] == 1
    entry = world.fake.entries[key]
    assert (entry.rating, entry.tags["Genre"]) == (4, "Jazz")


def test_undo_of_a_line_whose_values_fit_is_exact(world: World) -> None:
    key = _jriver_only(world, "Comment", "short and on one line")
    _rewrite(world, frozenset({"genre", "comment"}))
    _preview, sent = _sent(world)
    assert world.fake.entries[key].tags["Comment"] == "the file's"  # the write set it
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "undone"
    assert world.fake.entries[key].tags["Comment"] == "short and on one line"


def _client(fake: FakeMCWS) -> JRiverClient:
    client = JRiverClient(
        MediaServerRequester(fake.url, query_names=QUERY_NAMES),
        username="mp3cleaner",
        password="test-password",
    )
    client.login()
    return client


def test_the_client_says_which_values_a_set_info_can_carry(fake: FakeMCWS) -> None:
    client = _client(fake)
    # Before this session read JRiver's tag fields, a value goes back as set_fields sends one.
    assert not client.can_put_back(12, "Comment", "two\nlines")
    client.tag_fields()
    assert client.can_put_back(12, "Comment", "one line")
    assert client.can_put_back(12, "Comment", "two\r\nlines")
    assert client.can_put_back(12, "Comment", "two\nlines ✓")
    assert client.can_put_back(12, "Comment", LONG)
    assert not client.can_put_back(12, "Comment", OVER)
    assert not client.can_put_back(12, "Comment", "a\ttab")
    assert not client.can_put_back(12, "Comment", "a\x00nul")
    assert not client.can_put_back(12, "Comment", "a\x1bescape")
    assert not client.can_put_back(12, "Comment", 5)
    # Rating goes as set_fields sends it: one line, a number, the provider-wide limit.
    assert client.can_put_back(12, "Rating", "4")
    assert not client.can_put_back(12, "Rating", "4,5")
    assert not client.can_put_back(12, "Rating", "4\n5")


def test_a_put_back_is_the_only_call_sent_with_line_breaks_or_a_longer_url(
    fake: FakeMCWS,
) -> None:
    key = fake.add(r"M:\Music\A\01.mp3")
    client = _client(fake)
    client.tag_fields()
    support = support_for(client.alive().version)
    with pytest.raises(ValueError, match="one line of printable text"):
        client.set_fields(key, {"Rating": "4\n5"}, support)
    with pytest.raises(ValueError, match="put-back"):
        client._send(GET_INFO, [("File", str(key))], put_back=True)
    with pytest.raises(ValueError, match="put-back"):
        client._send(
            SET_INFO,
            [("File", str(key)), ("FileType", "Key"), ("Field", "Rating"), ("Value", "4")],
            put_back=True,
        )
    with pytest.raises(ValueError, match="fits one request"):
        client.put_back_tag_fields(key, {"Comment": OVER}, support)
    client.put_back_tag_fields(key, {"Comment": "one\r\ntwo"}, support)
    assert fake.entries[key].tags["Comment"] == "one\r\ntwo"
    assert client.tag_values(key, ("Comment",)) == ({"Comment": "one\r\ntwo"}, ())
    assert fake.violations == []


def test_the_fake_refuses_what_mp3_cleaner_never_sends(fake: FakeMCWS) -> None:
    key = fake.add(r"M:\Music\A\01.mp3")
    base = {"File": str(key), "FileType": "Key", "Field": "Comment", "Dirty": "0"}
    # Line breaks in a value are as MC 34.0.71 takes them (the missing token is refused).
    status, _kind, _body = fake.answer("/MCWS/v1/File/SetInfo", {**base, "Value": "a\r\nb"}, None)
    assert status == 401 and fake.violations == []
    status, _kind, _body = fake.answer("/MCWS/v1/File/SetInfo", {**base, "Value": "a\x07b"}, None)
    assert status >= 400 and fake.violations[-1]["kind"] == "unsafe_value"
    parsed = urlsplit(fake.url)
    for path, limit in (
        ("/MCWS/v1/File/SetInfo?Value=", PUT_BACK_URL_LIMIT),
        ("/MCWS/v1/File/GetInfo?Fields=", MAXIMUM_PROVIDER_URL_LENGTH),
    ):
        connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
        try:
            connection.request("GET", path + "x" * (limit + 1 - len(path)))
            assert connection.getresponse().status == 414
        finally:
            connection.close()
        assert fake.violations[-1] == {"kind": "url_too_long", "length": limit + 1}
