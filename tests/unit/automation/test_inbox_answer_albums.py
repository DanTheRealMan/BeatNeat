"""A single answer must leave every complete album complete."""

import json

import pytest
from tests.unit.automation import test_v0913_inbox_answer as cases
from tests.unit.automation import test_v0913_inbox_library_copies as lib

from beatneat.application.duplicate_albums import read_folder_tracks
from beatneat.automation import inbox_run as run
from beatneat.domain.duplicate_albums import whole_album_units

shelf, world = cases.shelf, cases.world
SHORT = (
    'Then "Coastlines" in your library would be one song short. '
    'Choose "The old ones" for the tags, or keep both.'
)
NEW_SHORT = (
    "Then the new album would be one song short. Keep both, or decide about the album first."
)


def pair(shelf, *, track=2, album="Coastlines", disc=None, folder=lib.NEW):
    shelf.allow(copies="ask", copy_tags="new")
    old = shelf.album(folder, "Coastlines")
    song = shelf.arrives("Incoming/Meadow.mp3", "Meadow", track, album=album, disc=disc)
    shelf.same(old[1], song)
    playlist = shelf.world.music / "Lists/Evening.m3u8"
    playlist.parent.mkdir()
    playlist.write_text(f"#EXTM3U\n../{folder}/02 - Meadow.mp3\n", "utf-8")
    shelf.check()
    assert shelf.world.row(song).reason == "copy"
    return old, song


def whole(shelf, path):
    tracks = read_folder_tracks(shelf.service.session_factory, str(path))
    (unit,) = whole_album_units([track for track, _ in tracks], min_tracks=5)
    return unit.discs, unit.positions


@pytest.mark.parametrize(
    "tags,album,track",
    [
        ("old", "Singles", 1),
        ("old", "Coastlines", 3),
        ("old", "Coastlines", 2),
        ("new", "Coastlines", 2),
        ("new_fill_gaps", "Coastlines", 2),
    ],
)
def test_keep_new_preserves_album_and_undo(shelf, tags, album, track):
    old, song = pair(shelf, track=track, album=album)
    before = lib.everything(shelf)
    positions = whole(shelf, old[0])
    previous = old[1].read_bytes()
    shown = cases.preview(shelf, song, "new", tags)
    assert shown["status"] == "ready", shown
    assert shown["target"] == str(old[1])
    assert lib.everything(shelf) == before
    assert cases.execute(shelf, shown)["status"] == "filed"
    assert not song.exists() and old[1].read_bytes() != previous
    assert whole(shelf, old[0]) == positions
    assert lib.lines(shelf) == [old[1].name]
    undo = run.undo_preview(shelf.service, run_id=shelf.world.row(song).run_id, song=song)
    assert (
        run.undo_execute(shelf.service, confirmation_id=undo["confirmation_id"])["status"]
        == "undone"
    )
    assert lib.everything(shelf) == before


@pytest.mark.parametrize("changes", [{"album": "Singles"}, {"track": 3}, {"disc": "2"}])
def test_explain_which_album_would_lose_a_song(shelf, changes):
    _, song = pair(shelf, **changes)
    before = lib.everything(shelf)
    for tags in ("new", "new_fill_gaps"):
        answer = cases.preview(shelf, song, "new", tags)
        assert answer["status"] == "blocked" and "confirmation_id" not in answer
        assert answer["effects"] == SHORT
    assert cases.preview(shelf, song, "both")["status"] == "ready"
    assert run.arrivals_list(shelf.service)["items"][0]["message"] == SHORT
    assert lib.everything(shelf) == before


def delivery(shelf, *, complete):
    shelf.allow(copies="ask")
    old = (
        shelf.album(lib.NEW, "Coastlines")
        if complete
        else [
            shelf.have(f"Loose/{title}.mp3", title, n, album="Coastlines" if n == 2 else "Mix")
            for n, title in enumerate(lib.SONGS, 1)
        ]
    )
    songs = [
        shelf.arrives(f"Incoming/{title}.mp3", title, n) for n, title in enumerate(lib.SONGS, 1)
    ]
    for source, song in zip(old, songs, strict=True):
        shelf.same(source, song)
    shelf.check()
    return old, songs[1]


@pytest.mark.parametrize("complete", [True, False])
def test_keep_old_needs_the_whole_delivery_in_the_library(shelf, complete):
    old, song = delivery(shelf, complete=complete)
    before = lib.everything(shelf)
    shown = cases.preview(shelf, song, "old")
    if not complete:
        assert shown["status"] == "blocked" and shown["effects"] == NEW_SHORT
        assert cases.preview(shelf, song, "both")["status"] == "ready"
        assert lib.everything(shelf) == before
        return
    assert shown["status"] == "ready", shown
    assert cases.preview(shelf, song, "new", "new")["status"] == "ready"
    positions = whole(shelf, old[0])
    assert cases.execute(shelf, shown)["status"] == "removed_as_copy"
    assert whole(shelf, old[0]) == positions
    undo = run.undo_preview(shelf.service, run_id=shelf.world.row(song).run_id, song=song)
    assert (
        run.undo_execute(shelf.service, confirmation_id=undo["confirmation_id"])["status"]
        == "undone"
    )
    assert lib.everything(shelf) == before


def test_recheck_the_other_tracks_before_taking_out_a_copy(shelf):
    album, song = pair(shelf)
    shown = cases.preview(shelf, song)
    assert shown["status"] == "ready"
    album[0].write_bytes(b"cannot read this song now")
    before = lib.everything(shelf)
    assert cases.execute(shelf, shown)["status"] == "stale"
    assert cases.preview(shelf, song)["status"] == "blocked"
    assert lib.everything(shelf) == before


def test_folder_and_uncertain_album_are_explained(shelf):
    album, song = pair(shelf, folder="Original")
    shown = cases.preview(shelf, song)
    assert "another folder" in shown["effects"] and "confirmation_id" not in shown
    album[2].unlink()
    shown = cases.preview(shelf, song)
    assert "cannot check" in shown["effects"] and "confirmation_id" not in shown
    assert cases.preview(shelf, song, "both")["status"] == "ready"


def test_one_file_in_two_album_folders_is_ambiguous(shelf):
    album, song = pair(shelf)
    other = shelf.world.music / "Elsewhere" / album[1].name
    other.parent.mkdir()
    other.hardlink_to(album[1])
    before = lib.everything(shelf)
    for keep in ("new", "old"):
        shown = cases.preview(shelf, song, keep)
        assert "confirmation_id" not in shown and "cannot check" in shown["effects"]
    assert lib.everything(shelf) == before


def test_old_tags_preserve_the_implied_first_disc(shelf):
    _, song = pair(shelf, disc="2")
    shown = cases.preview(shelf, song, "new", "old")
    assert shown["status"] == "ready", shown


def test_gap_filling_cannot_overwrite_an_existing_album(shelf):
    shelf.allow(copies="ask", copy_tags="new_fill_gaps")
    old = shelf.album(lib.NEW, "Coastlines")
    song = shelf.arrives("Incoming/Meadow.mp3", "Meadow", 2, album="Singles")
    shelf.same(old[1], song)
    shelf.check()
    assert run.arrivals_list(shelf.service)["items"][0]["message"] == SHORT


def test_same_words_through_each_interface(shelf, tmp_path, capsys, monkeypatch):
    from tests.unit.automation import test_v0913_inbox_operations as ops

    from beatneat import cli
    from beatneat.automation.inbox_operations import InboxAnswerRequest

    _, song = pair(shelf, album="Singles")
    request = {"song": str(song), "keep": "new", "tags": "new"}
    service = shelf.service
    app = ops.create_api_app(service, api_token="made-up-token")
    path = "/v1/library/intake/answer/preview"
    route = next(r for r in app.routes if getattr(r, "path", "") == path)
    http = route.endpoint(InboxAnswerRequest(**request))
    operation = ops.create_mcp_server(service)._tool_manager.get_tool(
        "library_intake_answer_preview"
    )
    assert operation is not None
    tool = operation.fn(**request)
    args = tmp_path / "request.json"
    args.write_text(json.dumps(request), encoding="utf-8")
    monkeypatch.setattr(type(service), "open", lambda **_: service)
    monkeypatch.setattr(service, "close", lambda: None)
    capsys.readouterr()
    assert cli.main(["automation", "call", cases.OP + "preview", "--input-file", str(args)]) == 0
    assert (
        http["effects"]
        == tool["effects"]
        == json.loads(capsys.readouterr().out)["effects"]
        == SHORT
    )
