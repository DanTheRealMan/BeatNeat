"""One explicit answer in an Inbox set to Ask, with the normal journals and Undo."""

import hashlib
import json
import os

import pytest
from tests.unit.automation import test_v0913_inbox_library_copies as lib

from beatneat.automation import inbox_run as run

shelf, world = lib.shelf, lib.world
OP = "library.intake.answer."


def waiting(shelf, *, several=False):
    shelf.allow(copies="ask")
    old, song = lib.pair(shelf)
    if several:
        extra = shelf.have("Other/Harbor.mp3", "Harbor")
        shelf.alike["a"] = (old, extra, song)
    shelf.check()
    assert shelf.world.row(song).reason == "copy"
    return old, song


def preview(shelf, song, keep="new", tags="old"):
    return shelf.service.invoke(OP + "preview", {"song": str(song), "keep": keep, "tags": tags})


def execute(shelf, shown):
    return shelf.service.invoke(OP + "execute", {"confirmation_id": shown["confirmation_id"]})


def test_preview_compares_only_the_displayed_pair(shelf):
    old, song = waiting(shelf, several=True)
    shown = preview(shelf, song, "both")
    comparison = shown["comparison"]
    for key, path in [("incoming", song), ("library", old)]:
        side = comparison[key]
        assert side["format"] == "MP3"
        assert side["bitrate_kbps"] > 0
        assert side["size_bytes"] == path.stat().st_size
        assert side["duration_seconds"] > 0
    assert comparison["better"] is None
    assert "comparison" not in run.arrivals_list(shelf.service)["items"][0]


@pytest.mark.parametrize("keep", ["new", "old", "both"])
@pytest.mark.parametrize("tags", ["old", "new", "new_fill_gaps"])
def test_answer_and_undo(shelf, keep, tags):
    old, song = waiting(shelf)
    before = lib.everything(shelf)
    shown = preview(shelf, song, keep, tags)
    assert shown["status"] == "ready", shown
    assert "Undo" in shown["effects"]
    for path, key in [(song, "incoming"), (old, "library")]:
        assert shown[key]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert shown[key]["size"] == path.stat().st_size
    assert lib.everything(shelf) == before
    assert execute(shelf, shown)["status"] == ("removed_as_copy" if keep == "old" else "filed")
    assert not song.exists() and old.exists() == (keep != "new")
    assert lib.lines(shelf) == ["01 - Harbor.mp3" if keep == "new" else "harbor.mp3"]
    assert execute(shelf, shown)["status"] == "stale"
    row = shelf.world.row(song)
    with shelf.service.session_factory() as session:
        answer = run._load(session, run._key("song", song, row.run_id))["copy_answer"]
        assert (answer["keep"], answer["tags"]) == (keep, tags)
        assert answer["when"] and answer["by"]
    undo = run.undo_preview(shelf.service, run_id=row.run_id, song=song if keep == "both" else None)
    assert (
        run.undo_execute(shelf.service, confirmation_id=undo["confirmation_id"])["status"]
        == "undone"
    )
    assert lib.everything(shelf) == before


@pytest.mark.parametrize("which", ["new", "old"])
def test_changed_even_at_same_size_and_time(shelf, which):
    old, song = waiting(shelf)
    shown = preview(shelf, song)
    path = song if which == "new" else old
    info = path.stat()
    path.write_bytes(path.read_bytes()[:-1] + b"!")
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    before = lib.everything(shelf)
    assert execute(shelf, shown)["status"] == "stale"
    assert lib.everything(shelf) == before
    assert shelf.world.row(song).reason == "copy"


def test_several_can_only_keep_all(shelf):
    old, song = waiting(shelf, several=True)
    item = run.arrivals_list(shelf.service)["items"][0]
    assert len(item["copies"]) == 2
    assert "confirmation_id" not in preview(shelf, song)
    assert execute(shelf, preview(shelf, song, "both"))["status"] == "filed"
    assert old.exists() and len(shelf.below()) == 3


def test_answer_does_not_run_the_folder(shelf):
    _, song = waiting(shelf)
    other = shelf.arrives("Later/01 - Hill.mp3", "Hill")
    shown = preview(shelf, song, "old")
    assert execute(shelf, shown)["status"] == "removed_as_copy"
    assert other.exists() and len(shelf.world.rows()) == 1


def test_protected_album_and_name(shelf):
    shelf.allow(copies="ask")
    album = shelf.album("Old Folder", "Coastlines")
    song = shelf.arrives("Coastlines/02 - Meadow.mp3", "Meadow", 2)
    shelf.same(album[1], song)
    shelf.check()
    assert "confirmation_id" not in preview(shelf, song)
    assert "confirmation_id" in preview(shelf, song, "both")


def test_different_song(shelf):
    shelf.allow(copies="ask")
    old = shelf.have(f"{lib.NEW}/02 - Pause.mp3", "Pause", 2)
    song = shelf.arrives("Coastlines/05 - Pause.mp3", "Pause", 5)
    shelf.same(old, song)
    shelf.check()
    for keep in ("new", "old"):
        assert "confirmation_id" not in preview(shelf, song, keep)


@pytest.mark.parametrize(
    "phase", ["compare", "repair", "measure", "write", "file", "tell", "playlist"]
)
def test_resume_one_answer(shelf, phase):
    from beatneat.automation import inbox_answer

    old, song = waiting(shelf)
    before = lib.everything(shelf)
    shown = preview(shelf, song)

    def stop(_done, _total, step):
        if step == phase:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        inbox_answer.execute(shelf.service, shown["confirmation_id"], "desktop", checkpoint=stop)
    assert execute(shelf, shown)["status"] == "stale"
    shelf.check()
    assert shelf.world.row(song).state == "filed"
    assert not old.exists() and lib.lines(shelf) == ["01 - Harbor.mp3"]
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


@pytest.mark.parametrize("new_flac", [True, False])
def test_two_formats(shelf, new_flac):
    from beatneat.audio.synthetic_media import write_flac

    shelf.allow(copies="ask")
    if new_flac:
        old = shelf.have(f"{lib.NEW}/01 - Harbor.mp3", "Harbor")
        song = shelf.world.inbox / "Coastlines/01 - Harbor.flac"
        song.parent.mkdir()
        write_flac(song, comments=lib.FLAC_TAGS, channels=2)
        shelf.rate[song] = 900_000
    else:
        old = shelf.world.music / lib.NEW / "01 - Harbor.flac"
        old.parent.mkdir(parents=True)
        write_flac(old, comments=lib.FLAC_TAGS, channels=2)
        shelf.service.scan(selected_files=[old])
        shelf.rate[old] = 900_000
        shelf.passed(old)
        song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
    shelf.same(old, song)
    before = lib.everything(shelf)
    shelf.check()
    blocked = preview(shelf, song, "old" if new_flac else "new")
    assert "confirmation_id" not in blocked
    shown = preview(shelf, song, "new" if new_flac else "both")
    assert execute(shelf, shown)["status"] == "filed"
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


def same_pair(shelf, extension="mp3"):
    old, song = lib.same_name(shelf, extension)
    shelf.allow(copies="ask")
    shelf.check()
    assert shelf.world.row(song).reason == "copy"
    return old, song


@pytest.mark.parametrize("extension", ["mp3", "flac"])
def test_same_name_answer_and_undo(shelf, extension):
    from sqlalchemy import select

    from beatneat.db.models import DuplicateRecoveryEventModel as Event

    old, song = same_pair(shelf, extension)
    before = lib.everything(shelf)
    previous = old.read_bytes()
    assert all(preview(shelf, song, k)["status"] == "ready" for k in ("old", "both"))
    shown = preview(shelf, song)
    assert shown["status"] == "ready" and shown["target"] == str(old)
    assert lib.everything(shelf) == before
    assert execute(shelf, shown)["status"] == "filed"
    assert not song.exists() and old.read_bytes() != previous
    assert execute(shelf, shown)["status"] == "stale"
    with shelf.service.session_factory() as session:
        record = session.scalars(
            select(Event.payload_document).where(
                Event.transaction_kind == "library_delete", Event.event_type == "STARTED"
            )
        ).one()
        details = json.loads(record)["details"]
        assert details["inbox_answer"] == shown["confirmation_id"].split(".")[-1]
        assert details["inbox_intent"].startswith("same:")
    row = shelf.world.row(song)
    undo = run.undo_preview(
        shelf.service, run_id=row.run_id, song=song if extension == "mp3" else None
    )
    assert (
        run.undo_execute(shelf.service, confirmation_id=undo["confirmation_id"])["status"]
        == "undone"
    )
    assert lib.everything(shelf) == before


@pytest.mark.parametrize(
    "phase", ["compare", "repair", "measure", "write", "file", "tell", "playlist"]
)
def test_same_name_answer_resumes_each_step(shelf, phase):
    from beatneat.automation import inbox_answer

    old, song = same_pair(shelf)
    before = lib.everything(shelf)
    shown = preview(shelf, song)

    def stop(_done, _total, step):
        if step == phase:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        inbox_answer.execute(shelf.service, shown["confirmation_id"], "desktop", checkpoint=stop)
    assert execute(shelf, shown)["status"] == "stale"
    lib.restart(shelf)
    shelf.check()
    assert shelf.world.row(song).state == "filed" and old.exists() and not song.exists()
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


@pytest.mark.parametrize(
    ("owner", "method", "after"),
    [
        (lib.InboxCopies, "_same_name", False),
        (lib.InboxCopies, "_take_name", False),
        (lib.InboxMove, "execute", True),
        (lib.InboxCopies, "replace", True),
    ],
)
def test_same_name_answer_survives_a_stop_during_filing(shelf, monkeypatch, owner, method, after):
    old, song = same_pair(shelf)
    before = lib.everything(shelf)
    shown = preview(shelf, song)
    lib.ends_once(monkeypatch, owner, method, after=after)
    with pytest.raises(lib.Ends):
        execute(shelf, shown)
    assert old.exists() or song.exists()
    lib.restart(shelf)
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")}
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


def test_taken_name_keeps_the_arrival_and_the_recovery_copy(shelf, monkeypatch):
    old, song = same_pair(shelf)
    take = lib.InboxCopies._take_name

    def taken(self, *args):
        assert not old.exists()
        old.write_bytes(b"another song")
        return take(self, *args)

    monkeypatch.setattr(lib.InboxCopies, "_take_name", taken)
    assert execute(shelf, preview(shelf, song))["status"] == "waits"
    assert old.read_bytes() == b"another song" and song.exists()
    (item,) = run.arrivals_list(shelf.service)["items"]
    assert item["reason"] == "copy_recovery"
    assert str(old) in item["message"] and str(song) in item["message"]
    lib.restart(shelf)
    shelf.check()
    assert old.read_bytes() == b"another song" and song.exists()


def test_answer_for_a_free_name_cannot_take_the_library_name(shelf):
    old, song = lib.same_name(shelf)
    shelf.service.update_settings({"naming_template": "{album_artist}/{album}/{title}.mp3"})
    shelf.allow(copies="ask")
    shelf.check()
    shown = preview(shelf, song)
    assert shown["target"] != str(old)
    before = lib.everything(shelf)
    shelf.service.update_settings({"naming_template": lib.PLAIN})
    shelf.allow(copies="ask")
    assert execute(shelf, shown)["status"] == "stale"
    assert lib.everything(shelf) == before


def test_answer_describes_the_move_and_recovery_in_order(shelf):
    old, song = waiting(shelf)
    shown = preview(shelf, song)
    assert shown["effects"].splitlines()[:2] == [
        f"{song.name} goes to Coastlines as 01 - Harbor.mp3.",
        f"{old.name} goes to the recovery folder.",
    ]


def test_interrupted_answer_cannot_take_a_name_after_the_pattern_changes(shelf, monkeypatch):
    old, song = lib.same_name(shelf)
    shelf.service.update_settings({"naming_template": "{album_artist}/{album}/{title}.mp3"})
    shelf.allow(copies="ask")
    shelf.check()
    shown = preview(shelf, song)
    assert shown["target"] != str(old)
    previous = old.read_bytes()
    lib.ends_once(monkeypatch, run, "_file_apply", after=False)
    with pytest.raises(lib.Ends):
        execute(shelf, shown)
    shelf.service.update_settings({"naming_template": lib.PLAIN})
    shelf.allow(copies="ask")
    lib.restart(shelf)
    shelf.check()
    assert old.read_bytes() == previous and song.exists()
    assert shelf.world.row(song).state == "waits"


@pytest.mark.ai_apps_default
@pytest.mark.allow_loopback
def test_transports(shelf):
    from tests.unit.automation import test_v0913_inbox_operations as ops

    _, song = waiting(shelf)
    args = {"song": str(song), "keep": "new", "tags": "new"}
    client = ops.TestClient(
        ops.create_api_app(shelf.service, api_token="made-up-token"),
        headers={"Authorization": "Bearer made-up-token"},
    )
    base = "/v1/library/intake/answer/"
    shown = client.post(base + "preview", json=args).json()
    assert shown["status"] == "ready"
    token = {"confirmation_id": shown["confirmation_id"]}
    refused, _ = ops._tool(shelf.service, "library_intake_answer_execute", token)
    assert refused and song.exists()
    refused, detail = ops._tool(shelf.service, "library_intake_answer_preview", args)
    assert not refused and detail["status"] == "ready"
    assert client.post(base + "execute", json=token).json()["status"] == "filed"


def test_no_grant_keeps_it_for_apply(shelf):
    old, song = waiting(shelf)
    shown = preview(shelf, song)
    shelf.world.rules.withdraw_permission(shelf.world.inbox)
    assert execute(shelf, shown)["status"] == "stale"
    assert "Apply" in preview(shelf, song)["effects"]
    assert song.exists() and old.exists()


def test_copy_after_move_no_longer_matches(shelf, monkeypatch):
    from beatneat.application.inbox_copies import InboxCopies

    old, song = waiting(shelf)
    shown = preview(shelf, song)
    original = InboxCopies._by_duplicates
    changed = old.read_bytes()[:-1] + b"!"

    def swap(self, *args):
        info = old.stat()
        old.write_bytes(changed)
        os.utime(old, ns=(info.st_atime_ns, info.st_mtime_ns))
        return original(self, *args)

    monkeypatch.setattr(InboxCopies, "_by_duplicates", swap)
    assert execute(shelf, shown)["status"] == "waits"
    assert old.read_bytes() == changed and song.exists()


def test_tags_and_cover_follow_the_preview(shelf):
    from mutagen.id3 import APIC, ID3
    from tests.unit.application.test_inbox_write import _PNG

    from beatneat.audio.media import read_media_embedded_front_cover

    shelf.allow(copies="ask")
    old = shelf.have("First/Harbor.mp3", "Harbor", genre="Jazz")
    tags = ID3(old)
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=_PNG))
    tags.save(old)
    shelf.service.scan(selected_files=[old])
    shelf.passed(old)
    song = shelf.arrives("Later/Harbour.mp3", "Harbour", genre="Swing")
    shelf.same(old, song)
    before = lib.everything(shelf)
    shelf.check()
    shown = preview(shelf, song)
    assert shown["status"] == "ready", shown
    assert shown["target"].endswith("01 - Harbor.mp3")
    result = execute(shelf, shown)
    assert result["status"] == "filed", (result, shelf.world.row(song).step)
    moved = shelf.world.row(song).library_path
    assert str(ID3(moved)["TCON"]) == "Jazz"
    assert read_media_embedded_front_cover(moved).data == _PNG
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


def test_resume_detects_a_new_library_copy(shelf):
    from beatneat.automation import inbox_answer

    old, song = waiting(shelf)
    shown = preview(shelf, song)

    def stop(_done, _total, step):
        if step == "compare":
            raise InterruptedError

    with pytest.raises(InterruptedError):
        inbox_answer.execute(shelf.service, shown["confirmation_id"], "desktop", checkpoint=stop)
    second = shelf.have("Another/Harbor.mp3", "Harbor")
    shelf.alike["a"] = (old, second, song)
    shelf.sounds()
    before = lib.everything(shelf)
    shelf.check()
    assert shelf.world.row(song).reason == "copy"
    assert lib.everything(shelf) == before


def test_another_delivery_can_be_compared_after_filing_the_first(shelf):
    shelf.allow(copies="ask")
    first = shelf.arrives("First/01 - Harbor.mp3", "Harbor")
    other = shelf.arrives("Second/01 - Harbor.mp3", "Harbor")
    shelf.same(first, other)
    shelf.check()
    assert shelf.world.row(first).state == "filed"
    assert shelf.world.row(other).reason == "copy"
    shelf.check(transport="manual")
    assert preview(shelf, other, "both")["status"] == "ready"


def test_bulk_better_reconsiders_just_this_folder(shelf):
    shelf.allow(copies="ask")
    for track, title in enumerate(("Harbor", "Jetty"), 1):
        old = shelf.have(f"First/{title}.mp3", title, track)
        song = shelf.arrives(f"Later/{title}.mp3", title, track)
        shelf.same(old, song)
    shelf.check()
    assert run.status(shelf.service)["folders"][0]["copies_waiting"] == 2
    shelf.allow(copies="better")
    shelf.check(transport="manual", folder=shelf.world.inbox)
    assert run.status(shelf.service)["folders"][0]["copies_waiting"] == 0
    assert all(row.state == "filed" for row in shelf.world.rows())


def rated(shelf, old, song, which):
    from mutagen.id3 import ID3, POPM

    path = old if which == "old" else song
    tags = ID3(path)
    tags.add(POPM(email="Windows Media Player 9 Series", rating=255, count=7))
    tags.save(path)
    shelf.service.scan(selected_files=[old])
    shelf.passed(old)
    shelf.same(old, song)


@pytest.mark.parametrize("copies", ["ask", "better"])
@pytest.mark.parametrize("same", [True, False])
def test_the_new_song_cannot_promise_the_stars_of_a_player(shelf, same, copies):
    """No answer may say that the rating follows when it can't. Keeping both stays possible."""

    from beatneat.ui import messages_inbox_run as m

    shelf.allow(copies=copies)
    old, song = lib.same_name(shelf) if same else lib.pair(shelf)
    shelf.allow(copies=copies)
    rated(shelf, old, song, "old")
    before, previous = lib.everything(shelf), old.read_bytes()
    shelf.check()
    (item,) = run.arrivals_list(shelf.service)["items"]
    assert item["question"] == ("better" if copies == "ask" else "old_stars")
    assert copies == "ask" or item["message"] == m.ANSWER_OLD_STARS()
    refused = preview(shelf, song)
    assert (refused["status"], refused["effects"]) == ("blocked", m.ANSWER_OLD_STARS())
    assert m.ANSWER_CARRY() in preview(shelf, song, "old")["effects"]
    assert lib.everything(shelf) == before
    assert execute(shelf, preview(shelf, song, "both"))["status"] == "filed"
    assert old.read_bytes() == previous
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


def test_the_stars_of_a_new_song_are_named_before_it_goes(shelf):
    from beatneat.ui import messages_inbox_run as m

    shelf.allow(copies="ask")
    old, song = lib.pair(shelf)
    rated(shelf, old, song, "new")
    before = lib.everything(shelf)
    shelf.check()
    assert m.ANSWER_CARRY() in preview(shelf, song)["effects"]
    shown = preview(shelf, song, "old")
    assert m.ANSWER_STARS_GO() in shown["effects"] and m.ANSWER_CARRY() not in shown["effects"]
    assert execute(shelf, shown)["status"] == "removed_as_copy"
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


def test_a_new_song_with_stars_waits_when_the_library_copy_is_better(shelf):
    from beatneat.ui import messages_inbox_run as m

    shelf.allow(copies="better")
    old, song = lib.pair(shelf)
    shelf.rate[old], shelf.rate[song] = 320_000, 96_000
    rated(shelf, old, song, "new")
    before = lib.everything(shelf)
    shelf.check()
    (item,) = run.arrivals_list(shelf.service)["items"]
    assert (item["question"], item["message"]) == ("new_stars", m.ANSWER_NEW_STARS())
    assert lib.everything(shelf) == before
    assert execute(shelf, preview(shelf, song, "old"))["status"] == "removed_as_copy"
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


def test_stars_that_the_settings_leave_behind_are_named_too(shelf):
    from beatneat.ui import messages_inbox_run as m

    shelf.service.update_settings({"duplicate_copies_user_data_file_frames": "off"})
    shelf.allow(copies="ask")
    old, song = lib.pair(shelf)
    rated(shelf, old, song, "old")
    shelf.check()
    shown = preview(shelf, song)
    assert shown["status"] == "ready"
    assert m.ANSWER_STARS_GO() in shown["effects"] and m.ANSWER_CARRY() not in shown["effects"]


def test_an_answer_keeps_the_letters_of_the_name(shelf):
    old = shelf.have(f"{lib.NEW}/01 - harbor.mp3", "Harbor")
    song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
    shelf.same(old, song)
    shelf.allow(copies="ask")
    shelf.check()
    before = lib.everything(shelf)
    shown = preview(shelf, song)
    kept = lib.kept_letters(shelf, old, song)
    assert shown["target"] == str(old.with_name(kept))
    assert execute(shelf, shown)["status"] == "filed"
    assert set(shelf.below()) == {f"{lib.NEW}/{kept}"}
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


@pytest.mark.parametrize("start", [True, False])
def test_a_drive_that_goes_away_during_an_answer(shelf, monkeypatch, start):
    """The library copy comes back with the drive, and the person is asked again."""

    _old, song = same_pair(shelf)
    before = lib.everything(shelf)
    shown = preview(shelf, song)
    away = shelf.world.base / "Away"
    take = lib.InboxCopies._take_name

    def between(self, *args):
        shelf.world.music.rename(away)
        return take(self, *args)

    with monkeypatch.context() as patch:
        patch.setattr(lib.InboxCopies, "_take_name", between)
        assert execute(shelf, shown)["status"] == "waits"
    shelf.check()
    (item,) = run.arrivals_list(shelf.service)["items"]
    assert item["reason"] == "copy_recovery" and str(song) in item["message"]
    away.rename(shelf.world.music)
    if start:
        lib.restart(shelf)
    shelf.check()
    assert shelf.said() == {song.name: ("waits", "copy")}
    assert execute(shelf, shown)["status"] == "stale"
    assert execute(shelf, preview(shelf, song))["status"] == "filed"
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


def test_a_permission_that_is_given_again_leaves_no_question_open_for_ever(shelf):
    _old, song = waiting(shelf)
    before = lib.everything(shelf)
    shelf.world.rules.withdraw_permission(shelf.world.inbox)
    shelf.allow(copies="ask")
    assert preview(shelf, song)["status"] == "blocked"  # planned under the other permission
    shelf.check()
    assert shelf.said() == {song.name: ("waits", "copy")}
    assert lib.everything(shelf) == before
    assert execute(shelf, preview(shelf, song))["status"] == "filed"
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


def test_an_answer_that_was_cut_between_its_two_files_can_be_undone(shelf, monkeypatch):
    """The folder asks, so the start takes the song back and the check files it a second time."""

    old, song = waiting(shelf)
    before = lib.everything(shelf)
    shown = preview(shelf, song)
    lib.ends_once(monkeypatch, lib.InboxCopies, "_after_move", after=False)
    with pytest.raises(lib.Ends):
        execute(shelf, shown)
    lib.restart(shelf)
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")} and not old.exists()
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


def removal_is_cut(shelf, patch, how, *, altered=None):
    """The removal of the library copy ends before that file leaves its place. Without a proven
    copy in the recovery folder its first journal entry knows nothing but the pair."""

    from beatneat.application import duplicate_recycle
    from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore as Journal

    away, append = shelf.world.base / "Away", Journal.append

    def fails(source, *_args, **_options):
        if how == "drive away":
            shelf.world.music.rename(away)
        raise PermissionError(13, "The file is in use", str(source), 32)

    def written(self, **event):
        ours = event["event_type"] == "STARTED" and event["transaction_kind"] == "library_delete"
        if ours and altered:
            event["details"] = altered(event["details"])
        row = append(self, **event)
        if ours and how == "drive away after the entry":
            shelf.world.music.rename(away)
        if ours and how.startswith("stop"):
            raise lib.Ends
        return row

    if not how.endswith("after the entry"):
        patch.setattr(duplicate_recycle, "_copy_verified", fails)
    patch.setattr(Journal, "append", written)
    return away


@pytest.mark.parametrize("who", ["person", "folder"])
@pytest.mark.parametrize("first", ["check", "undo"])
@pytest.mark.parametrize(
    "how",
    [
        "the file is in use",
        "drive away",
        "stop",
        "drive away after the entry",
        "stop after the entry",
    ],
)
def test_a_removal_that_moved_nothing_holds_nothing_up(shelf, monkeypatch, who, first, how):
    """Both files lie where they were, so the next check files the song, or Undo takes the tags
    back. Nobody reads "Check what was saved" for good."""

    if who == "person":
        old, song = same_pair(shelf)
    else:
        old, song = lib.same_name(shelf)
    before = lib.everything(shelf)
    shown = preview(shelf, song) if who == "person" else None
    with monkeypatch.context() as patch:
        away = removal_is_cut(shelf, patch, how)
        try:
            execute(shelf, shown) if shown else shelf.check()
        except lib.Ends:
            assert how.startswith("stop")
    if away.exists():
        assert shelf.said() == {song.name: ("waits", "interrupted")}
        away.rename(shelf.world.music)
    if how.startswith("stop"):
        lib.restart(shelf)
    library = old.relative_to(shelf.world.base).as_posix()
    assert lib.everything(shelf)[library] == before[library]  # only the song has new tags

    if first == "undo":
        if how != "the file is in use":
            shelf.world.rules.withdraw_permission(shelf.world.inbox)
            shelf.check()  # it settles the cut step and files nothing
        assert old.exists() and song.exists()
    else:
        shelf.check()
        if how == "the file is in use":  # nothing was cut, and the person decides again
            assert shelf.said() == {song.name: ("waits", "copy")}
            assert execute(shelf, preview(shelf, song))["status"] == "filed"
        assert shelf.said() == {song.name: ("filed", "")}
        assert not song.exists()
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before


@pytest.mark.parametrize(
    "wrong",
    ["library copy", "song", "other song", "other digest", "other answer", "half an entry"],
)
def test_a_cut_removal_that_does_not_fit_stays_open(shelf, monkeypatch, wrong):
    """Only both files with their own bytes prove that nothing was done."""

    old, song = same_pair(shelf)
    shown = preview(shelf, song)

    def altered(details):
        pair = dict(details["inbox_copy"])
        if wrong == "other song":
            pair["song"] = str(song.with_name("Other.mp3"))
        elif wrong == "other digest":
            pair["library_digest"] = "0" * 64
        elif wrong == "other answer":
            return {**details, "inbox_answer": "0" * 64}
        elif wrong == "half an entry":
            return {**details, "recovery_path": str(shelf.world.base / "Recovery" / old.name)}
        return {**details, "inbox_copy": pair}

    with monkeypatch.context() as patch:
        away = removal_is_cut(shelf, patch, "drive away", altered=altered)
        execute(shelf, shown)
    away.rename(shelf.world.music)
    changed = {"library copy": old, "song": song}.get(wrong)
    if changed:
        kept, facts = changed.read_bytes(), changed.stat()
        changed.write_bytes(kept[:-1] + bytes([kept[-1] ^ 1]))
        os.utime(changed, ns=(facts.st_atime_ns, facts.st_mtime_ns))
    for _ in range(2):
        shelf.check()
        assert shelf.said() == {song.name: ("waits", "interrupted")}
        assert old.exists() and song.exists()
        lib.restart(shelf)
    if changed:
        changed.write_bytes(kept)
        os.utime(changed, ns=(facts.st_atime_ns, facts.st_mtime_ns))
        shelf.check()
        assert shelf.said() == {song.name: ("filed", "")}


@pytest.mark.parametrize("after", [False, True])
def test_a_better_song_with_another_name_is_filed_after_its_drive_was_away(
    shelf, monkeypatch, after
):
    """The song lay in the library already, and its way back was refused because the drive was
    away. That refused Undo doesn't make the finished replacement unclear."""

    old, song = lib.pair(shelf)
    shelf.allow(copies="better")
    before = lib.everything(shelf)
    with monkeypatch.context() as patch:
        how = "drive away after the entry" if after else "drive away"
        away = removal_is_cut(shelf, patch, how)
        shelf.check()
    assert shelf.said() == {song.name: ("waits", "copy_recovery")}
    away.rename(shelf.world.music)
    lib.restart(shelf)
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")}
    assert not old.exists() and not song.exists()
    assert lib.take_back(shelf.world, song)["status"] == "undone"
    assert lib.everything(shelf) == before
