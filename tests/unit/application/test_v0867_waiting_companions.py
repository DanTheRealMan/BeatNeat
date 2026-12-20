"""0.8.67: a companion file that a waiting Rename names is not written by anything else."""

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.application.test_review_0867t_rename import library

from beatneat.application import filename_rename as rename
from beatneat.application import volume_reachability
from beatneat.application.companion_creation import (
    CompanionCreationService,
    lyrics_creation_plan,
)
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.companion_removal import CompanionRemoval, recycle_orphan
from beatneat.application.filename_playlist_recovery import (
    recover_interrupted_filename_playlists,
)
from beatneat.application.metadata_mutation import (
    capture_file_identity,
    capture_source_identity,
)
from beatneat.application.pending_file_recovery import waiting_entries
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.filename_rename_repository import FilenameRenameEventStore

__all__ = ["library"]

_LYRICS = "[00:01.12]Synthetic lyrics"


def _waiting_rename(library, monkeypatch, *, name, stop="MEMBER_COMMITTED"):
    """A Rename of one song with its lyrics stopped, and its drive does not answer."""
    append = FilenameRenameEventStore.append

    def killed(store, **kwargs):
        event = append(store, **kwargs)
        if event.event_type == stop:
            raise SystemExit("killed")
        return event

    factory, root, backups = library
    song = _seed_track(factory, root, name=name, title="First")
    song.with_suffix(".lrc").write_text(_LYRICS, encoding="utf-8")
    service = rename.FilenameRenameService(factory)
    plan = service.preview(
        (song,), naming_template="{title}.mp3", include_disc_when_single=False, backup_root=backups
    ).plan
    (lyrics,) = plan.members[0].companions
    with monkeypatch.context() as patch:
        patch.setattr(FilenameRenameEventStore, "append", killed)
        with pytest.raises(SystemExit):
            service.execute(plan, confirmation_id=plan.plan_id)
    monkeypatch.setattr(volume_reachability, "volume_answers", lambda *_args, **_kw: False)
    recover_interrupted_filename_playlists(factory)
    assert waiting_entries(factory)
    return lyrics


def test_the_lyrics_of_a_waiting_rename_are_not_recycled(library, monkeypatch):
    factory, _root, backups = library
    lyrics = _waiting_rename(library, monkeypatch, name="in/a song.mp3")
    (there,) = (path for path in (lyrics.source.path, lyrics.target_path) if path.exists())
    result = recycle_orphan(
        CompanionRemoval(
            capture_file_identity(there), (there.with_name("gone.mp3"),), managed_recovery=True
        ),
        backup_root=backups,
        journal=DuplicateRecoveryEventStore(factory),
        run_id="f" * 32,
    )
    assert "interrupted Rename" in str(result["message"])
    assert there.read_text(encoding="utf-8") == _LYRICS


def test_no_lyrics_are_created_at_a_name_a_waiting_rename_uses(library, monkeypatch):
    factory, root, backups = library
    lyrics = _waiting_rename(library, monkeypatch, name="in/a song.mp3")
    names = (lyrics.source.path, lyrics.target_path)
    before = {path: path.read_bytes() for path in names if path.exists()}
    (vacant,) = (path for path in names if not path.exists())
    other = _seed_track(
        factory, root, name=vacant.with_suffix(".mp3").relative_to(root).as_posix(), title="Other"
    )
    plan = lyrics_creation_plan(
        owner=other, library_root=root, backup_root=backups, authority="a" * 64, text=_LYRICS
    )
    with pytest.raises(CompanionFileError, match="interrupted Rename"):
        CompanionCreationService(factory).publish(
            plan,
            data=_LYRICS.encode(),
            owner=capture_source_identity(other),
            parent_operation_id="b" * 32,
        )
    assert {path: path.read_bytes() for path in names if path.exists()} == before


def test_removed_lyrics_are_not_restored_to_a_name_a_waiting_rename_uses(
    tmp_path: Path, monkeypatch
):
    root, recovery = tmp_path / "music", tmp_path / "recovery"
    recovery.mkdir()
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        factory = service.session_factory
        song = _seed_track(factory, root, name="in/First.mp3", title="First")
        lyrics = song.with_suffix(".lrc")
        lyrics.write_bytes(b"[00:02.00]The removed lyrics")
        service.update_settings(
            {"backup_directory": str(recovery), "local_removal_destination": "managed_recovery"}
        )
        preview = service.preview_library_delete([song])
        removed = service.execute_library_delete([song], confirmation_id=preview["confirmation_id"])
        (companion,) = removed["companion_completed"]
        assert not lyrics.exists()

        library = (factory, root, recovery)
        move = _waiting_rename(library, monkeypatch, name="in/Other.mp3", stop="INTENT_RECORDED")
        assert move.target_path == lyrics and not lyrics.exists()
        with pytest.raises(ValueError, match="interrupted Rename"):
            service.restore_duplicate(companion["operation_id"])
        assert not lyrics.exists()
        assert Path(companion["backup_path"]).read_bytes() == b"[00:02.00]The removed lyrics"
