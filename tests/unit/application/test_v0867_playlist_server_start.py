"""Startup must settle each family under the live writer, including before publication."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.application.test_v0867_kodi_playlist_startup import _BEFORE, _cut

from beatneat import cli
from beatneat.application import transaction_recovery as recovery
from beatneat.application.playlist_catch_up import CatchUpWriterBusy, _holding_writer
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLeaseUnavailableError


@contextmanager
def _server(tmp_path: Path):
    engine = create_database(tmp_path / "test.sqlite3")
    service = SimpleNamespace(
        engine=engine,
        session_factory=create_session_factory(engine),
        paths=None,
        activity=None,
        writer_lease=None,
    )
    try:
        lease = cli._start_writer_lease(service, "automation API server", "test")
        assert lease.held
        yield service
    finally:
        if service.writer_lease is not None:
            service.writer_lease.stop()
        engine.dispose()


def test_interrupted_jobs_check_research_even_when_scans_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def research(*args: Any, **kwargs: Any) -> int:
        calls.append("research")
        return 0

    monkeypatch.setattr(recovery.ScanJobRepository, "recover_stale_running", _fail)
    monkeypatch.setattr(recovery.IdentificationWorkRepository, "recover_interrupted", research)
    with _server(tmp_path) as service:
        report = service.writer_readiness.document()["recovery"]["summary"]
        assert calls == ["research"]
        assert report["interrupted_jobs_steps"] == ("interrupted scans",)
        assert report["interrupted_jobs_error"] == "OSError"


def test_failed_open_index_prevents_changes_in_each_indexed_family(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import pending_file_recovery

    monkeypatch.setattr(pending_file_recovery, "pending_recoveries", _fail)
    with _server(tmp_path) as service:
        writer = service.writer_readiness
        for operation in (
            "library.tags.apply",
            "artwork.embed.execute",
            "history.sidecar_settlement.execute",
        ):
            with pytest.raises(WriterLeaseUnavailableError, match="unsettled file changes"):
                writer.admit_operation(operation)
        writer.admit_operation("library.playlists.catch_up.apply")
        writer.admit_operation("settings.update")


def test_restart_request_error_preserves_the_finished_checks(tmp_path: Path) -> None:
    with _server(tmp_path) as service:
        service.operation_runs = SimpleNamespace(
            recover_interrupted=lambda: [], request_restart_resume=_fail
        )
        report = cli._run_startup_recovery(service, "test")
        assert "transactions" in report and report["operation_runs_interrupted"] == 0
        assert report["restart_resume_error"] == "OSError"
        assert "private location" not in json.dumps(report)


def test_late_recovery_replaces_the_previous_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _server(tmp_path) as service:
        writer = service.writer_readiness
        with monkeypatch.context() as patch:
            patch.setattr(recovery, "recover_file_transactions", _fail)
            writer._lease_acquired(False)
            assert writer.wait_for_recovery(20)
            with pytest.raises(WriterLeaseUnavailableError, match="Restart the server"):
                writer.admit_operation("library.full_auto.execute")
            writer.admit_operation("library.tags.preview")
        writer._lease_acquired(False)
        assert writer.wait_for_recovery(20)
        writer.admit_operation("library.full_auto.execute")


@pytest.mark.parametrize("undo", [False, True])
def test_real_start_recovers_the_vacant_playlist_before_admitting_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    playlist = _cut(tmp_path, monkeypatch, undo=undo)
    with _server(tmp_path) as service:
        assert playlist.read_bytes() == _BEFORE
        assert service.writer_readiness.writes_accepted
        assert (
            "transactions_error" not in service.writer_readiness.document()["recovery"]["summary"]
        )


def test_only_the_recovery_thread_can_hold_the_unpublished_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    admitted = []

    def attempt(factory: Any) -> bool:
        try:
            with _holding_writer(factory, "Kodi playlist recovery") as holds:
                return holds()
        except CatchUpWriterBusy:
            return False

    def during_recovery(factory: Any) -> None:
        with ThreadPoolExecutor(max_workers=1) as pool:
            admitted.append(pool.submit(attempt, factory).result(timeout=5))
        admitted.append(attempt(factory))

    monkeypatch.setattr(recovery.kodi_playlist_recovery, "recover", during_recovery)
    with _server(tmp_path):
        assert admitted == [False, True]


def _fail(*_args: Any, **_kwargs: Any) -> None:
    raise OSError("private location in a provider error")


@pytest.mark.parametrize(
    ("owner", "method", "kind", "blocked", "allowed"),
    [
        (
            recovery,
            "recover_file_transactions",
            "song",
            "library.tags.apply",
            "media_servers.kodi.playlists.repair.execute",
        ),
        (
            recovery,
            "recover_artwork_transactions",
            "picture",
            "artwork.embed.execute",
            "library.playlists.catch_up.apply",
        ),
        (
            recovery.kodi_playlist_recovery,
            "recover",
            "playlist",
            "media_servers.kodi.playlists.repair.execute",
            "artwork.embed.execute",
        ),
        (
            recovery.SidecarSettlements,
            "recover_pending",
            "folder file",
            "history.sidecar_settlement.execute",
            "library.tags.apply",
        ),
    ],
)
def test_failed_listing_holds_its_own_writes_and_names_the_step(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    owner: Any,
    method: str,
    kind: str,
    blocked: str,
    allowed: str,
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(owner, method, _fail)
        with _server(tmp_path) as service:
            writer = service.writer_readiness
            with pytest.raises(WriterLeaseUnavailableError, match="Restart the server"):
                writer.admit_operation(blocked)
            writer.admit_operation(allowed)
            writer.admit_operation("settings.update")
            summary = writer.document()["recovery"]["summary"]
            assert "private location" not in json.dumps(summary)
            assert "transactions_error" in summary
            (failure,) = summary["transactions"]["step_failures"]
            assert failure["kind"] == kind and failure["error"] == "OSError"
            assert failure["step"] in summary["transactions_error"]
    with _server(tmp_path) as service:
        service.writer_readiness.admit_operation(blocked)
        assert not service.writer_readiness.document()["recovery"]["summary"]["transactions"][
            "step_failures"
        ]


def test_every_part_runs_after_earlier_failures_and_startup_cancel_still_escapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database(tmp_path / "test.sqlite3")
    factory = create_session_factory(engine)
    visits = []

    class Stop(Exception):
        pass

    def visit(name: str) -> None:
        visits.append(name)
        if len(visits) == 3:
            raise Stop

    try:
        monkeypatch.setattr(recovery, "recover_artwork_transactions", _fail)
        monkeypatch.setattr(recovery.PlaylistFileTransactions, "recover_pending", _fail)
        monkeypatch.setattr(recovery.kodi_playlist_recovery, "recover", _fail)
        monkeypatch.setattr(recovery.SidecarSettlements, "recover_pending", _fail)
        monkeypatch.setattr(recovery, "recover_pending_frame_trims", _fail)
        with pytest.raises(Stop):
            recovery.recover_media_transactions(factory, before_part=visit)
        assert len(visits) == 3
        visits.clear()
        with pytest.raises(OSError) as raised:
            recovery.recover_media_transactions(factory, before_part=visits.append)
        # The start of BeatNeat counts its steps with this list.
        assert visits == list(recovery.MEDIA_RECOVERY_STEPS)
        assert len(visits) == recovery.MEDIA_RECOVERY_PARTS
        assert "while checking interrupted cover writes" in raised.value.__notes__
        with _server(tmp_path) as service:
            problems = service.writer_readiness.document()["recovery"]["summary"]["transactions"][
                "step_failures"
            ]
            assert [p["kind"] for p in problems] == [
                "picture",
                "playlist",
                "playlist",
                "folder file",
                "song",
            ]
            assert problems[-1]["step"] == "interrupted frame repairs"
    finally:
        engine.dispose()
