"""0.9.11: preview, apply and undo of arranged playlists, on a made-up program."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from tests.fake_playlists import FakePlaylists, FakePlaylistServer, sample_server, songs

from beatneat.application.playlist_contract import (
    BLOCKS,
    ArrangeOrder,
    PlaylistControls,
    PlaylistEntry,
    PlaylistRef,
    WritePlan,
    blocked,
    picture_document,
    picture_from_document,
    songs_from_entries,
)
from beatneat.application.playlist_song_facts import album_facts, artist_facts, value_facts
from beatneat.domain.playlist_arrange import ArrangeOptions, arrange_playlist, playlist_picture

READ = "library.playlists.read"
PREVIEW = "library.playlists.arrange.preview"
EXECUTE = "library.playlists.arrange.execute"
UNDO = "library.playlists.arrange.undo"
RESOLVE = "library.playlists.arrange.resolve"
CHANGES = "library.playlists.arrange.changes"


def _preview(server: FakePlaylistServer, *playlists: Any, **switches: Any) -> list[dict[str, Any]]:
    named = [str(item) if isinstance(item, PlaylistRef) else item for item in playlists]
    switches = switches or {"spread": True, "strength": 100, "seed": 5}
    return server.invoke(PREVIEW, {"playlists": named, "include_order": True, **switches})[
        "playlists"
    ]


def _apply(server: FakePlaylistServer, *rows: dict[str, Any], **more: Any) -> dict[str, Any]:
    confirmed = [row["confirmation_id"] for row in rows]
    return server.invoke(EXECUTE, {"confirmation_ids": confirmed}, **more)


def _titles(server: FakePlaylistServer, ref: PlaylistRef) -> list[str | None]:
    return server.programs[ref.program].order(ref)


# ---- entries, not songs --------------------------------------------------------------------------
def test_a_song_twice_is_two_entries_in_every_answer_and_undo_brings_both_back() -> None:
    plex = FakePlaylists()
    ref = plex.add("Long drive", "aAbabA")
    server = FakePlaylistServer(plex)
    before = _titles(server, ref)
    read = server.invoke(READ, {"playlist": str(ref)})
    entries = [row["entry"] for row in read["entries"]]
    assert len(set(entries)) == 6 and len({row["song"] for row in read["entries"]}) == 4

    # The second entry of the first song is pinned: it stays, and the first place leaves nothing.
    pinned = {"playlist": str(ref), "digest": read["digest"], "pinned": [entries[1]]}
    (row,) = _preview(server, pinned, remove_repeats=True)
    assert row["repeats"] == [[entries[5], entries[3]]]
    assert row["order"] == entries[:5] and row["leaves"] == 1
    marks = picture_from_document(row["picture"]).now
    assert [mark.leaves for mark in marks] == [False] * 5 + [True]
    assert [mark.pinned for mark in marks] == [False, True, False, False, False, False]

    (done,) = _apply(server, row)["playlists"]
    assert done["status"] == "applied" and _titles(server, ref) == before[:5]
    # The new entry IDs stand where the order had the old ones.
    assert done["entries"] == [
        entry["entry"] for entry in server.invoke(READ, {"playlist": str(ref)})["entries"]
    ]
    assert not set(done["entries"]) & set(entries)
    undone = server.invoke(UNDO, {"change_id": done["change_id"]})
    assert undone["status"] == "undone" and _titles(server, ref) == before
    with pytest.raises(ValueError, match="can't be done"):
        server.invoke(UNDO, {"change_id": done["change_id"]})


def test_pins_belong_to_the_reading_they_come_from() -> None:
    files = FakePlaylists("file", "file")
    ref = files.add("Kitchen", "aabbc")
    server = FakePlaylistServer(files)
    read = server.invoke(READ, {"playlist": str(ref)})
    pin = read["entries"][0]["entry"]
    with pytest.raises(ValueError, match="digest"):
        _preview(server, {"playlist": str(ref), "pinned": [pin]})
    with pytest.raises(ValueError, match="not in the playlist"):
        _preview(server, {"playlist": str(ref), "digest": read["digest"], "pinned": ["99"]})
    # A file's entry IDs are line numbers. After another change they name other songs.
    files.lists[ref.key].entries = files._numbered(files.lists[ref.key].entries[1:])
    (row,) = _preview(server, {"playlist": str(ref), "digest": read["digest"], "pinned": [pin]})
    assert (row["status"], row["blocked"]["code"]) == ("blocked", "changed")
    assert row["confirmation_id"] is None


def test_the_page_draws_the_same_order_as_the_server() -> None:
    plex = FakePlaylists()
    ref = plex.add("Long drive", "aaaabbbbccAdeffgahijkaBlmnao")
    server = FakePlaylistServer(plex)
    read = server.invoke(READ, {"playlist": str(ref), "limit": 10_000})
    drawn = songs_from_entries(read["entries"])
    options = ArrangeOptions(remove_repeats=True, shuffle=True, spread=True, seed=77)
    arranged = arrange_playlist(drawn, options, (3,))
    asked = {
        "playlist": str(ref),
        "digest": read["digest"],
        "pinned": [read["entries"][3]["entry"]],
    }
    (row,) = _preview(server, asked, remove_repeats=True, shuffle=True, spread=True, seed=77)
    assert row["order"] == [read["entries"][place]["entry"] for place in arranged.order]
    picture = playlist_picture(drawn, arranged, (3,))
    assert row["picture"] == picture_document(picture)
    assert picture_from_document(row["picture"]) == picture
    assert row["after"]["between"] == arranged.after.between
    assert picture.largest[0] == "Artist A"


# ---- one answer per playlist ---------------------------------------------------------------------
def test_one_playlist_that_fails_leaves_the_others_their_own_result() -> None:
    plex, files = FakePlaylists(), FakePlaylists("file", "file")
    refs = [plex.add("One", "aabb"), plex.add("Two", "aabbcc"), files.add("Three", "aacc")]
    server = FakePlaylistServer(plex, files)
    rows = _preview(server, *refs)
    assert [row["status"] for row in rows] == ["ready"] * 3
    assert len({row["confirmation_id"] for row in rows}) == 3
    before = _titles(server, refs[1])

    def first_done(step: str, change: str) -> None:
        if step == "check" and change != rows[0]["confirmation_id"][:32]:
            plex.break_at = "lost"

    plex.before_step = first_done
    answer = _apply(server, *rows)
    assert answer["all_applied"] is False and set(answer) == {"all_applied", "playlists"}
    assert [(row["name"], row["status"]) for row in answer["playlists"]] == [
        ("One", "applied"),
        ("Two", "interrupted"),
        ("Three", "applied"),
    ]
    stopped = answer["playlists"][1]
    assert stopped["choices"] == ["continue", "put_back", "keep"]
    assert "3 songs" in stopped["message"] and len(_titles(server, refs[1])) == 3

    # The open change blocks its playlist, in the list, a reading and a preview.
    listed = server.invoke("library.playlists.list")["playlists"]
    blocks = {row["name"]: row["blocked"] for row in listed}
    assert blocks["One"] is None and blocks["Two"]["change_id"] == stopped["change_id"]
    (row,) = _preview(server, refs[1])
    assert row["blocked"] == blocks["Two"] and "Two" in row["blocked"]["reason"]
    back = server.invoke(RESOLVE, {"change_id": stopped["change_id"], "choice": "put_back"})
    assert back["status"] == "undone" and _titles(server, refs[1]) == before
    assert _preview(server, refs[1])[0]["status"] == "ready"


def test_continue_and_keep_end_a_stopped_change() -> None:
    plex = FakePlaylists()
    first, second = plex.add("One", "aabbcc"), plex.add("Two", "aabbcc")
    server = FakePlaylistServer(plex)
    rows = _preview(server, first, second)
    for row in rows:
        plex.break_at = "empty"
        assert _apply(server, row)["playlists"][0]["status"] == "interrupted"
    opened = server.invoke(CHANGES, {"limit": 1})["changes"]
    assert [row["state"] for row in opened] == ["open", "open"]  # however few were asked for
    done = server.invoke(
        RESOLVE, {"change_id": rows[0]["confirmation_id"][:32], "choice": "continue"}
    )
    assert done["status"] == "applied" and len(_titles(server, first)) == 6
    kept = server.invoke(RESOLVE, {"change_id": rows[1]["confirmation_id"][:32], "choice": "keep"})
    assert kept["status"] == "kept" and _titles(server, second) == []
    assert {row["state"] for row in server.invoke(CHANGES)["changes"]} == {"done", "closed"}


def test_stop_between_two_playlists_changes_nothing_in_the_rest() -> None:
    plex = FakePlaylists()
    refs = [plex.add("One", "aabb"), plex.add("Two", "aabb"), plex.add("Three", "aabb")]
    server = FakePlaylistServer(plex)
    rows = _preview(server, *refs)
    said: list[str] = []
    controls = PlaylistControls(progress=said.append, is_cancelled=lambda: bool(plex.steps))
    answer = _apply(server, *rows, controls=controls)["playlists"]
    assert [row["status"] for row in answer] == ["applied", "stopped", "stopped"]
    assert said[0].startswith("One (1 of 3): ")
    assert [row["change_id"] for row in answer[1:]] == [None, None]
    # The last moment: the writer is about to start.
    refused = PlaylistControls(begin_write=lambda _message: False)
    assert _apply(server, rows[1], controls=refused)["playlists"][0]["status"] == "stopped"
    assert _apply(server, rows[1])["playlists"][0]["status"] == "applied"


# ---- confirmations -------------------------------------------------------------------------------
def test_a_confirmation_holds_the_exact_playlist_and_plan_and_works_once() -> None:
    plex = FakePlaylists()
    ref = plex.add("One", "aabbcc")
    server = FakePlaylistServer(plex)
    (row,) = _preview(server, ref)
    plex.evidence = "server 2"
    (refused,) = _apply(server, row)["playlists"]
    assert refused["status"] == "refused" and "changed after the preview" in refused["message"]
    plex.evidence = "server 1"
    entries = plex.lists[ref.key].entries
    entries[0], entries[5] = entries[5], entries[0]
    assert _apply(server, row)["playlists"][0]["status"] == "refused"
    entries[0], entries[5] = entries[5], entries[0]
    plex.break_at = "start"
    (failed,) = _apply(server, row)["playlists"]
    assert (failed["status"], failed["message"]) == ("refused", "The program did not answer.")
    assert _apply(server, row)["playlists"][0]["status"] == "applied"
    with pytest.raises(ValueError, match="used"):
        _apply(server, row)

    # One that no longer holds stops the call before any playlist is touched.
    (fresh,) = _preview(server, ref, shuffle=True, seed=3)
    plex.steps.clear()
    with pytest.raises(ValueError, match="used"):
        server.invoke(
            EXECUTE, {"confirmation_ids": [fresh["confirmation_id"], row["confirmation_id"]]}
        )
    assert plex.steps == []


def test_an_unexpected_error_is_told_in_plain_words(caplog: pytest.LogCaptureFixture) -> None:
    plex = FakePlaylists()
    ref = plex.add("One", "aabbcc")
    server = FakePlaylistServer(plex)
    (row,) = _preview(server, ref)

    def broken(_step: str, _change: str) -> None:
        raise KeyError("entry")

    plex.before_step = broken
    (failed,) = _apply(server, row)["playlists"]
    assert failed["status"] == "refused"
    assert failed["message"] == "BeatNeat could not change this playlist. Nothing was written."
    assert "KeyError" in caplog.text


# ---- blocks and copies ---------------------------------------------------------------------------
def test_every_block_says_why_and_what_helps() -> None:
    server = sample_server()
    listed = server.invoke("library.playlists.list")
    blocks = {row["name"]: row["blocked"] for row in listed["playlists"] if row["blocked"]}
    assert {name: block["code"] for name, block in blocks.items()} == {
        "Everything": "too_long",
        "Nineties by rule": "saved_rule",
        "Old list": "unreadable",
        "Recently added": "smart",
        "Stopped yesterday": "open_change",
    }
    assert all(block["reason"].endswith(".") and block["help"] for block in blocks.values())
    big = next(row for row in listed["playlists"] if row["name"] == "Everything")
    assert big["songs"] == 12_345
    read = server.invoke(READ, {"playlist": big["playlist"]})
    assert read["blocked"]["code"] == "too_long" and "12,345" in read["blocked"]["reason"]
    assert read["entries"] == []
    for reason, help_text, _copy in BLOCKS.values():
        assert reason[0] in "ABCDEFGHIJKLMNOPQRSTUVWXYZ{" and help_text.endswith(".")


def test_a_smart_playlist_is_never_changed_but_can_be_the_model_of_a_copy() -> None:
    server = sample_server()
    smart = next(
        row
        for row in server.invoke("library.playlists.list")["playlists"]
        if row["name"] == "Recently added"
    )
    (row,) = _preview(server, smart["playlist"])
    assert row["status"] == "blocked" and row["blocked"]["copy"] and "order" not in row
    copy = {"playlist": smart["playlist"], "copy_name": "Quiet morning"}
    assert _preview(server, copy)[0]["blocked"]["code"] == "name_taken"
    (row,) = _preview(server, {**copy, "copy_name": " Recently added, mixed "})
    assert (row["status"], row["method"]) == ("ready", "new")
    ref = PlaylistRef.parse(smart["playlist"])
    before = _titles(server, ref)
    (done,) = _apply(server, row)["playlists"]
    assert done["copy_name"] == "Recently added, mixed" and _titles(server, ref) == before
    names = [row["name"] for row in server.invoke("library.playlists.list")["playlists"]]
    assert "Recently added, mixed" in names
    server.invoke(UNDO, {"change_id": done["change_id"]})
    names = [row["name"] for row in server.invoke("library.playlists.list")["playlists"]]
    assert "Recently added, mixed" not in names and "Recently added" in names


def test_nothing_to_change_gives_no_confirmation() -> None:
    plex = FakePlaylists()
    ref = plex.add("One", "abcabc")
    server = FakePlaylistServer(plex)
    (row,) = _preview(server, ref, spread=True, strength=100, seed=5)
    assert (row["status"], row["confirmation_id"], row["moved"]) == ("unchanged", None, 0)
    (row,) = _preview(server, PlaylistRef("plex", "7"))
    assert row["blocked"]["code"] == "gone"


def test_a_program_that_does_not_answer_is_named() -> None:
    plex, files = FakePlaylists(), FakePlaylists("file", "file")
    plex.problem = blocked("unreachable", program="Plex")
    files.add("Kitchen")
    listed = FakePlaylistServer(plex, files).invoke("library.playlists.list")
    assert [row["name"] for row in listed["playlists"]] == ["Kitchen"]
    (problem,) = listed["problems"]
    assert problem["program"] == "plex" and "could not reach Plex" in problem["reason"]


@pytest.mark.parametrize(
    ("operation", "arguments", "words"),
    [
        (PREVIEW, {"playlists": ["plex:41"]}, "Turn on"),
        (PREVIEW, {"playlists": [], "spread": True}, "1 to 100"),
        (PREVIEW, {"playlists": ["plex:41", "plex:41"], "spread": True}, "once"),
        (PREVIEW, {"playlists": ["41"], "spread": True}, "plex:NUMBER"),
        (PREVIEW, {"playlists": [{"playlist": "plex:41", "pin": []}], "spread": True}, "Each of"),
        (PREVIEW, {"playlists": ["plex:41"], "spread": 1}, "true or false"),
        (PREVIEW, {"playlists": ["plex:41"], "spread": True, "strength": 101}, "0 to 100"),
        (PREVIEW, {"playlists": ["plex:41"], "spread": True, "spread_by": "year"}, "Spread by"),
        (
            PREVIEW,
            {"playlists": [{"playlist": "plex:41", "copy_name": "a\nb"}], "spread": True},
            "one line",
        ),
        (READ, {"playlist": "plex:41", "limit": 0}, "1 to 10,000"),
        (EXECUTE, {}, "1 to 100"),
        (EXECUTE, {"confirmation_ids": ["x"]}, "used"),
        (UNDO, {"change_id": "0" * 32}, "no such change"),
        (RESOLVE, {"change_id": "0" * 32, "choice": "undo"}, "continue, put_back or keep"),
    ],
)
def test_arguments_that_make_no_sense_are_refused(
    operation: str, arguments: dict[str, Any], words: str
) -> None:
    plex = FakePlaylists()
    plex.add("One", "aabb")
    with pytest.raises(ValueError, match=words):
        FakePlaylistServer(plex).invoke(operation, arguments)


def test_an_order_holds_every_entry_once() -> None:
    order = ArrangeOrder(
        "0" * 32,
        PlaylistRef("plex", "41"),
        "One",
        "d",
        (("1", "9"), ("2", "8"), ("3", "9")),
        ("2", "1"),
        (("3", "1"),),
    )
    assert ArrangeOrder.from_document(order.document()) == order
    for wrong in (
        {"after": ("2",)},
        {"after": ("2", "1", "3")},
        {"after": ("2", "1", "1")},
        {"leaves": (("3", "3"),)},
        {"before": (("1", "9"), ("2", "8"), ("2", "9"))},
    ):
        with pytest.raises(ValueError, match="every entry"):
            replace(order, **wrong)
    assert WritePlan("moves", 1, "One move.").document()["evidence"] == ""


# ---- what songs are spread by --------------------------------------------------------------------
def test_artists_are_one_group_in_every_spelling_with_their_guests_beside() -> None:
    rows = [
        PlaylistEntry("1", 1, "1", artist="The Lanterns", album="Harbour"),
        PlaylistEntry("2", 2, "2", artist="Lanterns feat. Ada Moss", album="Harbour"),
        PlaylistEntry("3", 3, "3", artist="the lanterns", album="Ferry"),
        PlaylistEntry("4", "plex:4", "4", artist="Ada Moss & The Lanterns"),
        PlaylistEntry("5", 5, "5", artist="The Lanterns", album="Ferry"),
        PlaylistEntry("6", 6, "6", artist="  "),
    ]
    facts = artist_facts(rows)
    assert facts.unknown == 1
    assert [song.group for song in facts.songs] == [
        "The Lanterns",
        "The Lanterns",
        "The Lanterns",
        "Ada Moss & The Lanterns",
        "The Lanterns",
        None,
    ]
    assert facts.songs[1].also == ("Ada Moss & The Lanterns",)
    assert facts.songs[3].also == ("The Lanterns",) and facts.songs[3].song == "plex:4"
    assert facts.songs[0].within == facts.songs[1].within != facts.songs[2].within


def test_two_albums_of_one_title_are_two_groups_and_unknown_values_are_counted() -> None:
    rows = [
        PlaylistEntry("1", 1, "1", artist="Ada Moss", album="Best Of"),
        PlaylistEntry("2", 2, "2", artist="The Lanterns", album="Best Of"),
        PlaylistEntry("3", 3, "3", artist="Someone", album="Best of", album_artist="Ada Moss"),
        PlaylistEntry("4", "plex:4", "4", artist="Ada Moss"),
    ]
    albums = album_facts(rows)
    assert [song.group for song in albums.songs] == ["Best Of", "Best Of (2)", "Best Of", None]
    assert albums.unknown == 1
    genres = value_facts(rows, {1: ("Folk", "Rock"), 2: ("rock",), 3: (" ",)})
    assert [song.group for song in genres.songs] == ["Folk", "rock", None, None]
    assert genres.songs[0].also == ("rock",) and genres.songs[0].within == "Ada Moss"
    assert genres.unknown == 2


def test_the_sample_songs_are_what_they_say() -> None:
    first, again, other = songs("aAb")
    assert first == again and other.artist == "Artist B" and first.in_library
