"""The desktop planner checks the recording before presenting an Apply confirmation."""

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat.application.write_readiness import WriteRefusedError
from beatneat.ui.main_window import MainWindow


def test_desktop_blocks_a_replacement_before_confirmation(tmp_path: Path, qtbot: object) -> None:
    seeded, service = _seeded(tmp_path, "desktop-recording")
    with closing(service):
        song, candidate = _second_track(service, seeded, "Other.mp3", "Other")
        window = MainWindow(service.session_factory, user_settings=service._settings())
        qtbot.addWidget(window)
        song.write_bytes(song.read_bytes() + b"changed")
        with pytest.raises(WriteRefusedError, match="Scan it, then check it again"):
            window.review_apply_controller._build_file_manifest(
                path=song,
                candidate_id=candidate,
                lock_filename=False,
                lock_title=False,
                lock_artist=False,
                lock_album=False,
            )


def test_desktop_execution_rechecks_before_recovery_space_or_repairs(
    tmp_path: Path, qtbot: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import review_apply_controller
    from beatneat.ui.recovery_recheck import RecoveryRecheckRefused

    seeded, service = _seeded(tmp_path, "desktop-execution")
    with closing(service):
        song, candidate = _second_track(service, seeded, "Other.mp3", "Other")
        window = MainWindow(service.session_factory, user_settings=service._settings())
        qtbot.addWidget(window)
        controller = window.review_apply_controller
        manifest, *_ = controller._build_file_manifest(
            path=song,
            candidate_id=candidate,
            lock_filename=False,
            lock_title=False,
            lock_artist=False,
            lock_album=False,
        )
        monkeypatch.setattr(review_apply_controller, "recheck_before_write", lambda *_a, **_k: None)
        recheck = controller._recovery_recheck(
            manifest.backup_path.parent.parent,
            planned_file_count=manifest.backup_count,
            planned_bytes=manifest.backup_bytes,
            confirmed=None,
            reservation=None,
            paths=(song,),
            manifests=(manifest,),
        )
        recheck()
        song.write_bytes(song.read_bytes() + b"changed")
        with pytest.raises(RecoveryRecheckRefused, match="Scan it, then check it again"):
            recheck()
        window._user_settings = window._user_settings.model_copy(
            update={"external_edit_response": "rescan"}
        )
        again = controller._recovery_recheck(
            manifest.backup_path.parent.parent,
            planned_file_count=manifest.backup_count,
            planned_bytes=manifest.backup_bytes,
            confirmed=None,
            reservation=None,
            paths=(song,),
            manifests=(manifest,),
        )
        with pytest.raises(review_apply_controller._RecordingRefused) as failure:
            again()
        (change,) = failure.value.blocked.external_edits
        assert change.report["differences"]["size_bytes"]["now"] == song.stat().st_size


def test_a_transient_replacement_during_fpcalc_cannot_validate_another_file(
    tmp_path: Path, qtbot: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even matching before and after hashes cannot identify a file opened in between."""

    from beatneat.audio.fingerprint import ChromaprintAdapter, FingerprintResult
    from beatneat.db.models import InventoryRecordModel
    from beatneat.db.repositories import InventoryRepository
    from beatneat.domain.chromaprint import compress_fingerprint

    seeded, service = _seeded(tmp_path, "transient-recording")
    with closing(service):
        song = seeded.source_path
        payload = compress_fingerprint(list(range(300)))
        with service.session_factory.begin() as session:
            old = InventoryRepository(session).get_by_path(song)
            assert old is not None
            row = session.get(InventoryRecordModel, old.id)
            assert row is not None
            row.fingerprint = payload
            row.fingerprint_duration_seconds = 40
        window = MainWindow(service.session_factory, user_settings=service._settings())
        qtbot.addWidget(window)
        original = song.with_name("Approved.mp3")
        parked = song.with_name("Parked.mp3")
        original.write_bytes(song.read_bytes())
        changed = original.read_bytes() + b"other recording"
        song.write_bytes(changed)
        attempts = []

        def swap(_adapter: ChromaprintAdapter, path: Path) -> FingerprintResult:
            attempts.append(path)
            path.rename(parked)
            original.rename(path)
            try:
                return FingerprintResult(payload, 40)
            finally:
                path.rename(original)
                parked.rename(path)

        monkeypatch.setattr(ChromaprintAdapter, "fingerprint", swap)
        with pytest.raises(WriteRefusedError, match="Scan it, then check it again"):
            window.review_apply_controller._build_file_manifest(
                path=song,
                candidate_id=seeded.candidate_id,
                lock_filename=False,
                lock_title=False,
                lock_artist=False,
                lock_album=False,
            )
        assert attempts == [song]
        assert song.read_bytes() == changed
        with service.session_factory() as session:
            current = InventoryRepository(session).get_by_path(song)
            assert current is not None and current.size_bytes == old.size_bytes
