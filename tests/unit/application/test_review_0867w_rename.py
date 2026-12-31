"""Second review of T1059 (0.8.67): interrupted Renames. Synthetic files only.

The tests were red on f5a2c4a53, except two that say what must stay as it is: a Rename with a song
that nothing took over, and one that finished before the stop.
"""

import os
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from tests.migration_head import migration_scripts
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.application.test_review_0867t_rename import (
    _head,
    _plan,
    _stop_after_member,
    library,
)

from beatneat.application import (
    filename_recovery,
    pending_file_recovery,
    recovery_attention,
    volume_reachability,
)
from beatneat.application import filename_rename as rename
from beatneat.application.activity_feed import read_activity, read_home_activity
from beatneat.application.filename_playlist_recovery import (
    recover_interrupted_filename_playlists,
)
from beatneat.application.pending_file_recovery import retry_file_recovery, waiting_entries
from beatneat.application.recovery_check import RecoveryCheckService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.repositories import InventoryRepository

__all__ = ["library"]

windows = pytest.mark.skipif(os.name != "nt", reason="Windows share modes")


def _recover_without_the_drive(factory, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(volume_reachability, "volume_answers", lambda *_a, **_k: False)
        recover_interrupted_filename_playlists(factory)


def _stop_before_the_old_name_goes(library, monkeypatch, service, plan):
    def killed(*_args, **_kwargs):
        raise SystemExit("killed")

    with monkeypatch.context() as patch:
        patch.setattr(rename, "_remove_verified_source", killed)
        with pytest.raises(SystemExit):
            service.execute(plan, confirmation_id=plan.plan_id)
    (event,) = FilenameRenameEventStore(library[0]).list_incomplete()
    return event


@windows
def test_a_rename_of_a_song_that_a_player_has_open_ends_by_itself(library):
    """Python's open() shares reading and writing but not deleting, as many players do.

    The copy under the new name is there, the old name can't go. ``remove_verified_file_by_handle``
    answers False for that, not an ``OSError``, so the Rename is given up instead of waiting.
    """
    factory, _, _ = library
    service, plan = _plan(library, ("First",))
    (member,) = plan.members
    with member.source.path.open("rb"), pytest.raises(rename.FilenameRenameError):
        service.execute(plan, confirmation_id=plan.plan_id)
    recover_interrupted_filename_playlists(factory)  # the player is closed, the program starts
    head = FilenameRenameEventStore(factory).list_recent(limit=1)[0]
    assert head.event_type != "RECOVERY_REQUIRED", "two copies of the song, left for the person"


@windows
def test_a_recovery_to_another_drive_waits_for_a_song_in_use(library, monkeypatch):
    factory, root, _ = library
    service, plan = _plan(library, ("First",))
    (member,) = plan.members
    event = _stop_before_the_old_name_goes(library, monkeypatch, service, plan)
    publish = rename._publish_without_replace

    def across_drives(old, new, **proof):
        if old.is_relative_to(root) != new.is_relative_to(root):
            raise OSError(18, "Not the same device", str(old), 17, str(new))
        publish(old, new, **proof)

    monkeypatch.setattr(filename_recovery, "_publish_without_replace", across_drives)
    with member.target_path.open("rb"):
        recover_interrupted_filename_playlists(factory)
    assert _head(factory, event) != "RECOVERY_REQUIRED"


@pytest.mark.parametrize("group", [True, False])
def test_undoing_the_mark_of_a_waiting_rename_lets_it_be_tried_again(library, monkeypatch, group):
    """A mark by mistake. Undo says the entry is back, and the next start should finish it.

    ``group=False``: only the letters' case changes. Between its two steps the song exists under
    a hidden staging name alone, and after the mark nothing ever gives it its name again.
    """
    factory, root, backups = library
    if group:
        service, plan = _plan(library, ("First", "Second"))
        event = _stop_after_member(library, monkeypatch, service, plan, 0)
    else:
        source = _seed_track(factory, root, name="song.mp3", title="SONG")
        member = rename.FilenameRenameMember(
            rename.capture_source_identity(source), root / "SONG.mp3", root
        )
        args = {
            "naming_template": "{title}.mp3",
            "include_disc_when_single": False,
            "backup_root": backups,
            "members": (member,),
        }
        plan = rename.FilenameRenamePlan(plan_id=rename._calculate_plan_id(**args), **args)
        monkeypatch.setattr(rename, "_path_key", lambda path: str(path.absolute()).casefold())
        monkeypatch.setattr(
            filename_recovery, "_path_key", lambda path: str(path.absolute()).casefold()
        )
        publish = rename._publish_without_replace

        def stop(old, new, **proof):
            publish(old, new, **proof)
            raise SystemExit("killed")

        with monkeypatch.context() as patch:
            patch.setattr(rename, "_publish_without_replace", stop)
            with pytest.raises(SystemExit):
                rename.FilenameRenameService(factory).execute(plan, confirmation_id=plan.plan_id)
        (event,) = FilenameRenameEventStore(factory).list_incomplete()
    _recover_without_the_drive(factory, monkeypatch)
    checks = RecoveryCheckService(factory)
    checks.mark_resolved(event.operation_id, checks.check(event.operation_id).facts_token)
    assert "Try again now" in checks.undo(event.operation_id).detail
    assert [operation for operation, _, _ in waiting_entries(factory)] == [event.operation_id]
    recover_interrupted_filename_playlists(factory)  # the drive is there again
    names = [path.name for path in root.rglob("*.mp3")]
    old = [member.source.path.name for member in plan.members]
    assert all(member.source.path.exists() for member in plan.members), (names, old)


@pytest.mark.parametrize("both", [True, False])
def test_a_rename_an_older_version_left_open_ends_when_its_songs_were_renamed_since(
    library, monkeypatch, both
):
    """0.8.65 never looked at it again, and nothing kept the person from going on.

    The supersession rule counts only changes after the RECOVERY_REQUIRED event, and the first
    start of 0.8.67 writes that event now.
    """
    factory, root, backups = library
    service, plan = _plan(library, ("First", "Second"))
    _stop_after_member(library, monkeypatch, service, plan, 0)
    first, second = plan.members
    with factory.begin() as session:
        InventoryRepository(session).mark_source_unavailable(path=first.source.path, reason="scan")
    _seed_track(factory, root, name=first.target_path.relative_to(root).as_posix(), title="First")
    again = rename.FilenameRenameService(factory)
    with monkeypatch.context() as patch:  # 0.8.65 had no guard
        patch.setattr(pending_file_recovery, "guard_file_paths", lambda *_a, **_k: None)
        later = again.preview(
            (first.target_path, second.source.path) if both else (first.target_path,),
            naming_template="done/{title}.mp3",
            include_disc_when_single=False,
            backup_root=backups,
        ).plan
        again.execute(later, confirmation_id=later.plan_id)
    recover_interrupted_filename_playlists(factory)
    items = RecoveryCheckService(factory)._attention.inspect().items
    # A song that nothing took over is the person's to look at.
    assert bool(items) is not both, items[:1]


def test_a_rename_that_finished_before_the_stop_ends_nothing(library, monkeypatch):
    """The same song went there and back before. Only a change after the last step counts."""
    factory, _, backups = library
    service, plan = _plan(library, ("First",))
    service.undo(service.execute(plan, confirmation_id=plan.plan_id).operation_id)
    (member,) = plan.members
    plan = service.preview(
        (member.source.path,),
        naming_template="{album}/{title}.mp3",
        include_disc_when_single=False,
        backup_root=backups,
    ).plan
    event = _stop_after_member(library, monkeypatch, service, plan, 0)
    member.source.path.write_bytes(b"another song took the old name")
    recover_interrupted_filename_playlists(factory)
    member.source.path.unlink()
    recover_interrupted_filename_playlists(factory)
    items = RecoveryCheckService(factory)._attention.inspect().items
    assert [item.operation_id for item in items] == [event.operation_id]


def test_the_answer_after_an_interrupted_undo_is_true(library, monkeypatch):
    """The Undo was taken back. The songs keep the new names, and the original ones are gone."""
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second"))
    done = service.execute(plan, confirmation_id=plan.plan_id)
    append = FilenameRenameEventStore.append

    def stop(store, **kwargs):
        event = append(store, **kwargs)
        if event.event_type == "MEMBER_RESTORED":
            raise SystemExit("killed")
        return event

    with monkeypatch.context() as patch:
        patch.setattr(FilenameRenameEventStore, "append", stop)
        with pytest.raises(SystemExit):
            service.undo(done.operation_id)
    _recover_without_the_drive(factory, monkeypatch)
    ((operation, label, _at),) = waiting_entries(factory)
    answer = retry_file_recovery(factory, operation)
    assert all(m.target_path.exists() and not m.source.path.exists() for m in plan.members)
    assert "Undo" in label
    assert "The original is in place" not in answer["detail"]
    assert "The new names are in place" in answer["detail"]
    service.undo(done.operation_id)  # what the answer proposes
    assert all(m.source.path.exists() and not m.target_path.exists() for m in plan.members)


def test_the_waiting_row_says_which_song_and_which_drive(library, monkeypatch):
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second"))
    _stop_after_member(library, monkeypatch, service, plan, 0)
    _recover_without_the_drive(factory, monkeypatch)
    (row,) = [e for e in read_home_activity(factory).entries if e.journal == "file_waiting"]
    text = f"{row.title} {row.detail}"
    # A Linux runner can keep these files on a separate mount below /.
    volume = str(volume_reachability.volume_root(plan.members[0].source.path))
    drive = volume.rstrip("\\/") or volume
    assert f"First.mp3 and 1 more song need {drive}. " in text, text


@pytest.mark.parametrize("changed", [(3,), range(8)])
def test_the_notice_of_a_stopped_rename_stays_readable(library, monkeypatch, changed):
    """One or eight changed songs in a Rename of 60. The notice listed every path of every song."""
    factory, _, _ = library
    service, plan = _plan(library, tuple(f"Song {index}" for index in range(60)))
    _stop_after_member(library, monkeypatch, service, plan, 30)
    for index in changed:
        plan.members[index].target_path.write_bytes(b"changed")
    recover_interrupted_filename_playlists(factory)
    (item,) = RecoveryCheckService(factory)._attention.inspect().items
    assert len(item.detail) < 2_000, f"{len(item.detail):,} characters"
    songs = [str(plan.members[index].target_path) for index in changed]
    assert item.detail.count(" now has different contents.") == min(len(songs), 5)
    assert f"{songs[0]} now has different contents." in item.detail
    assert ("3 more need a look" in item.detail) is (len(songs) == 8)
    moved = 31 - len(songs)
    whole = f"{moved + 29} other files are whole: {moved} under the new name and 29 under the old"
    assert whole in item.detail
    for word in ("stage", "unverified", "file object", "differ from"):
        assert word not in item.detail.casefold()
    # Check and resolve still has every path. The ones to look at come first.
    assert len(item.affected_paths) == 180
    assert [path for path in item.affected_paths if path in songs] == [
        item.affected_paths[position * 3 + 1] for position in range(len(songs))
    ]


@pytest.mark.parametrize(
    ("found", "text"),
    [
        (("absent", "same bytes"), None),
        (("same bytes", "absent"), None),
        (("absent", "absent"), "old.mp3 is missing, also under its new name. Its backup is "),
        (("same bytes", "same bytes"), "old.mp3 is there a second time as "),
        (("could not be checked", "absent"), "old.mp3 could not be checked."),
        (("absent", "different bytes"), "new.mp3 now has different contents."),
        ((None, None), "old.mp3 could not be checked."),  # an older version kept no facts
    ],
)
def test_each_file_of_a_stopped_rename_says_in_plain_words_what_to_look_at(found, text):
    move = SimpleNamespace(
        old="old.mp3", new="new.mp3", stage="half.mp3", backup="backup.mp3", copy=False
    )
    row = dict(zip(("old", "new"), found, strict=True)) | {"backup": "same bytes"}
    said = recovery_attention._rename_problem(move, row)
    assert said is None if text is None else text in said
    if text is None:
        left = recovery_attention._rename_problem(move, row | {"stage": "same bytes"})
        assert left is not None and "An unfinished copy is left at half.mp3." in left
        gone = recovery_attention._rename_problem(move, row | {"backup": "absent"})
        assert gone is not None and gone.startswith("The backup of ")


def test_a_downgrade_refuses_while_activity_lists_kept_copies(tmp_path, monkeypatch):
    """Activity is the only place that says where a recovery put the extra copies."""
    database = tmp_path / "library.sqlite3"

    def opened():
        return create_session_factory(create_database(database))

    factory = opened()
    place = factory, tmp_path / "music", tmp_path / "backups"
    service, plan = _plan(place, ("First",))
    _stop_before_the_old_name_goes(place, monkeypatch, service, plan)
    recover_interrupted_filename_playlists(factory)

    def kept(current):
        return [e.detail for e in read_activity(current).entries if e.journal == "rename_recovery"]

    before = kept(factory)
    assert before
    factory.kw["bind"].dispose()
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    with pytest.raises(
        RuntimeError, match=r"copies of 1 interrupted Rename are.*restore the library"
    ):
        command.downgrade(config, "0176_review_release_projection")
    factory = opened()
    try:
        assert kept(factory) == before
    finally:
        factory.kw["bind"].dispose()
