"""0.8.67: what a person can decide about an interrupted change, and what ends by itself."""

import pytest
from tests.unit.application import test_pending_artwork_recovery as covers
from tests.unit.application import test_pending_bulk_recovery as bulk
from tests.unit.application import test_pending_file_recovery as tags
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.application.test_review_0867t_rename import (
    _head,
    _plan,
    _stop_after_member,
    library,
)

from beatneat.application import filename_recovery, volume_reachability
from beatneat.application import filename_rename as rename
from beatneat.application import recovery_availability as availability
from beatneat.application.artwork_recovery import recover_artwork_transactions
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.filename_playlist_recovery import (
    recover_interrupted_filename_playlists,
)
from beatneat.application.pending_file_recovery import (
    guard_file_paths,
    retry_file_recovery,
    waiting_entries,
)
from beatneat.application.recovery_check import RecoveryCheckError, RecoveryCheckService
from beatneat.db.filename_rename_repository import FilenameRenameEventStore

__all__ = ["library"]


@pytest.fixture
def away(monkeypatch):
    """The drive of the songs is unplugged."""
    monkeypatch.setattr(volume_reachability, "volume_answers", lambda *_args, **_kw: False)


def _mark(factory, operation_id):
    """Mark a waiting change, look at it and take the mark back. Then it waits as before."""
    waited = waiting_entries(factory)
    checks = RecoveryCheckService(factory)
    check = checks.check(operation_id)
    assert check.can_mark_resolved, check.refusal
    assert "won't finish the change" in check.summary
    assert all("does not answer" in " ".join(path.lines()) for path in check.paths)
    with pytest.raises(RecoveryCheckError):
        checks.mark_resolved(operation_id, "0" * 64)
    checks.mark_resolved(operation_id, check.facts_token)
    assert not waiting_entries(factory)
    report = checks._attention.inspect()
    assert not report.items
    assert [item.operation_id for item in report.marked_resolved] == [operation_id]
    marked = checks.check(operation_id)
    assert marked.can_undo and not marked.can_mark_resolved
    assert "Undo lets it wait again" in marked.summary
    assert "waits again" in checks.undo(operation_id).detail
    assert [item.operation_id for item in checks._attention.inspect().items] == [operation_id]
    assert waiting_entries(factory) == waited
    with pytest.raises(RecoveryCheckError, match="no mark to undo"):
        checks.undo(operation_id)
    # A second thought: marked for good this time.
    checks.mark_resolved(operation_id, checks.check(operation_id).facts_token)
    assert not waiting_entries(factory)


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("cut", ["INTENT_RECORDED", "PREPARED", "PROMOTION_INTENT"])
def test_a_waiting_tag_change_can_be_given_up(tmp_path, monkeypatch, away, undo, cut):
    store, event, path = tags._cut(tmp_path, monkeypatch, undo=undo, cut=cut)
    recover_file_transactions(store)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="waiting"):
        guard_file_paths(store.session_factory, (path,))
    _mark(store.session_factory, event.operation_id)
    guard_file_paths(store.session_factory, (path,))
    assert path.read_bytes() == before


@pytest.mark.parametrize("undo", [False, True])
def test_a_waiting_cover_change_can_be_given_up(tmp_path, monkeypatch, away, undo):
    store, head, _source = covers._cut(tmp_path, monkeypatch, undo, "INTENT_RECORDED")
    factory = store.session_factory
    assert recover_artwork_transactions(store).recovery_required == 0
    assert waiting_entries(factory)
    _mark(factory, head.operation_id)


def test_a_waiting_group_can_be_given_up(tmp_path, monkeypatch, away):
    groups, files, head, paths = bulk._interruption(tmp_path, 1, terminal=False)
    assert not bulk._recover(groups, files).recovery_required
    before = [path.read_bytes() for path in paths]
    _mark(groups.session_factory, head.operation_id)
    assert [path.read_bytes() for path in paths] == before


def test_a_waiting_rename_can_be_given_up(library, monkeypatch):
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second"))
    event = _stop_after_member(library, monkeypatch, service, plan, 0)
    with monkeypatch.context() as patch:
        patch.setattr(volume_reachability, "volume_answers", lambda *_args, **_kw: False)
        recover_interrupted_filename_playlists(factory)
        assert waiting_entries(factory)
        _mark(factory, event.operation_id)
    recover_interrupted_filename_playlists(factory)  # the drive is there: the mark counts
    assert _head(factory, event) == "MEMBER_COMMITTED"
    assert plan.members[0].target_path.is_file() and plan.members[1].source.path.is_file()


def _stopped(library, monkeypatch, *, copy):
    """A Rename of one song that ended as "recovery required"."""
    factory, _, _ = library
    service, plan = _plan(library, ("First",))
    event = _stop_after_member(library, monkeypatch, service, plan, 0)
    (member,) = plan.members
    kept = member.target_path.read_bytes()
    member.source.path.write_bytes(b"another song took the old name")
    recover_interrupted_filename_playlists(factory)
    assert _head(factory, event) == "RECOVERY_REQUIRED"
    member.source.path.unlink()
    # A scan finds the renamed song. Its bytes are the ones the Rename planned.
    name = member.target_path.relative_to(library[1]).as_posix()
    _seed_track(factory, library[1], name=name, title="First")
    assert member.target_path.read_bytes() == kept
    if copy:
        member.source.path.write_bytes(kept)
    return factory, event, member


@pytest.mark.parametrize("copy", [False, True])
def test_a_stopped_rename_ends_when_a_later_finished_rename_took_its_song(
    library, monkeypatch, copy
):
    factory, event, member = _stopped(library, monkeypatch, copy=copy)
    checks = RecoveryCheckService(factory)
    assert checks._attention.inspect().items
    again = rename.FilenameRenameService(factory)
    later = again.preview(
        (member.target_path,),
        naming_template="{title} once more.mp3",
        include_disc_when_single=False,
        backup_root=library[2],
    ).plan
    again.execute(later, confirmation_id=later.plan_id)
    recover_interrupted_filename_playlists(factory)
    items = [item.operation_id for item in checks._attention.inspect().items]
    # A second copy under the old name is the person's to look at.
    assert items == ([event.operation_id] if copy else [])
    assert not checks._attention.inspect().marked_resolved
    recover_interrupted_filename_playlists(factory)
    assert [item.operation_id for item in checks._attention.inspect().items] == items


def test_closing_the_window_stops_a_rename_recovery_between_two_songs(library, monkeypatch):
    """What is left waits. The next start puts the rest back."""
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second", "Third"))
    event = _stop_after_member(library, monkeypatch, service, plan, 1)
    put_back = filename_recovery._return_file

    def one(*args, **kwargs):
        availability.ask_to_stop()
        return put_back(*args, **kwargs)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(filename_recovery, "_return_file", one)
            recover_interrupted_filename_playlists(factory)
        assert _head(factory, event) == "MEMBER_COMMITTED"
        assert sum(not member.source.path.exists() for member in plan.members) == 1
        assert retry_file_recovery(factory, event.operation_id)["outcome"] == "waiting"
    finally:
        availability.allow_again()
    assert retry_file_recovery(factory, event.operation_id)["outcome"] == "rolled_back"
    assert all(member.source.path.is_file() for member in plan.members)


def test_home_reads_only_the_put_back_renames_that_kept_copies(library, monkeypatch):
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second"))
    event = _stop_after_member(library, monkeypatch, service, plan, 0)
    recover_interrupted_filename_playlists(factory)
    assert _head(factory, event) == "ROLLED_BACK"
    store = FilenameRenameEventStore(factory)
    assert store.put_back_with_copies(limit=200) == ()

    service, plan = _plan(library, ("Third", "Fourth"))
    event = _stop_after_member(library, monkeypatch, service, plan, 0)
    stage = rename.rename_stage(plan.members[1].target_path, event.operation_id)
    stage.write_bytes(plan.members[1].source.path.read_bytes()[:10])
    recover_interrupted_filename_playlists(factory)
    assert _head(factory, event) == "ROLLED_BACK" and not stage.exists()
    ((shown, report),) = store.put_back_with_copies(limit=200)
    assert shown.operation_id == event.operation_id and stage.name in report
