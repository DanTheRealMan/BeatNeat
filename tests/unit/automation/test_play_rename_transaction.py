"""A real Rename and its Undo keep playback on the same synthetic song."""

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v0747_playback_operations import RecordingEngine
from tests.unit.automation.test_v092_rename_recording import _rename
from tests.unit.automation.test_v092_review_recording import _row

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.playback import PlaybackError
from beatneat.automation.service import AutomationService
from beatneat.db.inventory_path_history import former_paths


def test_play_after_rename_and_undo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed = seed_synthetic_uat(tmp_path / "beatneat-uat-play-rename")
    source = seed.source_path
    audio = source.read_bytes()
    engine = RecordingEngine()
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.add_root(seed.media_directory)
        monkeypatch.setattr(service, "_playback_engine", lambda: engine)
        track_id = _row(service, source).id

        target, operation = _rename(service, source)
        assert not source.exists() and target.read_bytes() == audio
        moved = _row(service, target)
        assert moved.id == track_id
        with pytest.raises(PlaybackError) as refused:
            service.play_library_track(path=source)
        assert str(target) in str(refused.value)
        assert not engine.requests

        service.play_library_track(track_id=track_id)
        followed = service.play_library_track(path=source, follow_renames=True)
        assert followed["played_path"] == str(target)
        assert followed["renamed"] is True
        assert followed["track_id"] == track_id
        assert [request.path for request in engine.requests] == [target, target]
        assert _row(service, target) == moved
        assert not source.exists() and target.read_bytes() == audio
        with service.session_factory() as session:
            assert former_paths(session, track_id) == [str(source)]

        service.undo_filename_rename(operation)
        restored = _row(service, source)
        assert restored.id == track_id
        service.play_library_track(path=source, follow_renames=True)
        service.play_library_track(track_id=track_id)
        assert [request.path for request in engine.requests] == [target, target, source, source]
        assert _row(service, source) == restored
        assert source.read_bytes() == audio and not target.exists()
        with service.session_factory() as session:
            assert former_paths(session, track_id) == [str(target), str(source)]
