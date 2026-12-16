"""Bounded Home facts come from synthetic inventory and saved state only."""

from __future__ import annotations

import json
import os
import socket
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from beatneat.application.home_status import (
    read_home_configuration,
    read_home_provider_health,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.operation_run_repository import OperationRunRepository


def test_home_reports_a_live_servers_location_notice_without_trusting_text_from_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat import platform_paths
    from beatneat.application import home_status
    from beatneat.db.writer_lease import LeaseHolder

    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        holder = LeaseHolder("automation API server", os.getpid(), f"{socket.gethostname()}:1:test")
        monkeypatch.setattr(home_status, "live_holder_record", lambda *a, **kw: holder)
        with monkeypatch.context() as server:
            server.setattr(platform_paths, "_BLOCKED_OLD_NAME", True)
            expected = platform_paths.library_location_notice()
            home_status.record_home_api_server(service.paths.data_dir)

        def notice() -> str:
            return service.system_status()["home"]["runtime"]["library_location_notice"]

        assert expected and notice() == expected
        document = service.paths.data_dir / "home-api-server.json"
        record = json.loads(document.read_bytes())
        record["blocked_old_name"] = "untrusted path"
        document.write_text(json.dumps(record), encoding="utf-8")
        assert notice() == ""
        record.update(blocked_old_name=True, pid=0)
        document.write_text(json.dumps(record), encoding="utf-8")
        assert notice() == ""
    finally:
        service.close()


def test_system_status_exposes_paused_server_runs_without_arguments(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    run_id = uuid4().hex
    try:
        with service.session_factory.begin() as session:
            repo = OperationRunRepository(session.connection())
            repo.insert(
                run_id=run_id,
                operation="library.manifest.check",
                lane=None,
                status="running",
                transport="http",
                arguments={"roots": [str(tmp_path / "private-fixture-root")]},
                items=(),
                owner=None,
                owner_process_id=None,
                progress={"done": 3, "total": 12, "eta_seconds": 98},
            )
            repo.update(run_id, status="paused")
        overview = service.system_status()["home"]
        payload = json.dumps(overview)
        run = overview["runtime"]["runs"][0]
        assert (run["run_id"], run["status"], run["done"], run["total"]) == (
            run_id,
            "paused",
            3,
            12,
        )
        assert run["estimated_seconds"] is None
        assert "private-fixture-root" not in payload
        assert "arguments" not in run
        assert overview["configuration"]["database_bytes"] > 0
        assert overview["providers"]["plex"]["state"] == "off"
    finally:
        service.close()


def test_system_status_reports_both_approval_paces_unless_hidden(tmp_path: Path) -> None:
    """0.8.58: ``approval_pace`` keeps the one-at-a-time figure and ``approval_paces`` adds the
    bulk figure beside it; ``home_show_approval_pace`` hides both."""

    from datetime import timedelta

    from beatneat.db.models import ReviewDecisionModel
    from beatneat.db.settings_repository import UserSettingsRepository

    service = AutomationService.open(AppPaths.from_base(tmp_path))
    start = datetime.now(UTC) - timedelta(hours=1)

    def decision(when: datetime, batch: str) -> ReviewDecisionModel:
        identifier = str(uuid4())
        return ReviewDecisionModel(
            id=identifier,
            batch_id=batch,
            inventory_record_id=1,
            candidate_id=identifier,
            path="E:/synthetic/song.mp3",
            decision="approved",
            provider="manual",
            proposed_title="Synthetic song",
            proposed_artist="Synthetic artist",
            confidence_score=0.99,
            decided_at=when,
            origin="manual",
        )

    try:
        home = service.system_status()["home"]
        assert home["approval_pace"] is None
        assert home["approval_paces"] == {"single": None, "bulk": None}
        with service.session_factory.begin() as session:
            for index in range(50):
                session.add(decision(start + timedelta(seconds=4 * index), str(uuid4())))
            # Eleven bulk actions 30 s apart after a break: the ten after the first are measured.
            for index in range(11):
                batch = str(uuid4())
                when = start + timedelta(minutes=10, seconds=30 * index)
                session.add_all(decision(when, batch) for _ in range(20))
        home = service.system_status()["home"]
        single = {"seconds_per_decision": 4.0, "qualifying_decisions": 50}
        assert home["approval_pace"] == single
        assert home["approval_paces"] == {
            "single": single,
            "bulk": {
                "seconds_per_batch": 30.0,
                "decisions_per_batch": 20,
                "qualifying_batches": 10,
            },
        }
        with service.session_factory.begin() as session:
            UserSettingsRepository(session).save(UserSettings(home_show_approval_pace=False))
        home = service.system_status()["home"]
        assert home["approval_pace"] is None
        assert home["approval_paces"] == {"single": None, "bulk": None}
    finally:
        service.close()


def test_home_warning_points_do_not_measure_or_contact_providers(tmp_path: Path) -> None:
    now = datetime(2026, 12, 15, tzinfo=UTC)
    settings = UserSettings(
        musicbrainz_mirror_url="https://mirror.example.invalid",
        musicbrainz_mirror_fallback="public_rate_limited",
        online_lookup_enabled=True,
        acoustid_enabled=True,
        home_acoustid_warning_days=30,
        home_fpcalc_minimum_version="1.6.2",
    )
    (tmp_path / "musicbrainz-mirror-health.json").write_text(
        json.dumps({"unavailable_since": now.isoformat()}), encoding="utf-8"
    )
    provider = read_home_provider_health(settings, tmp_path)
    assert provider.musicbrainz.state == "unavailable"
    assert provider.musicbrainz.using_public_fallback
    assert provider.musicbrainz.checked_at == now
    assert provider.plex.state == "off"

    configuration = read_home_configuration(
        settings,
        tmp_path / "inventory.sqlite3",
        acoustid_key_configured=False,
        fpcalc={"available": True, "version": "1.5.1"},
        now=now,
    )
    assert configuration.acoustid_warning
    assert configuration.fpcalc_outdated
    assert configuration.last_backup is None
    assert configuration.recovery_bytes is None
    assert configuration.data_free_percent is not None


def test_acoustid_deadline_only_applies_to_enabled_online_lookups(tmp_path: Path) -> None:
    for now in (
        datetime(2026, 12, 15, 12, tzinfo=UTC),
        datetime(2027, 1, 1, 12, tzinfo=UTC),
        datetime(2027, 1, 2, 12, tzinfo=UTC),
    ):
        for online in (False, True):
            for provider in (False, True):
                configuration = read_home_configuration(
                    UserSettings(
                        online_lookup_enabled=online,
                        acoustid_enabled=provider,
                        home_acoustid_warning_days=30,
                    ),
                    tmp_path / "inventory.sqlite3",
                    acoustid_key_configured=False,
                    now=now,
                )
                assert configuration.acoustid_warning is (online and provider)
                assert (configuration.acoustid_days_left is not None) is (online and provider)


def test_home_uses_latest_media_server_status_for_the_configured_url(tmp_path: Path) -> None:
    from beatneat.application.media_server_health import save_media_server_health

    url = "https://audio.example.invalid"
    settings = UserSettings(media_server_jellyfin={"enabled": True, "url": url})
    now = datetime(2026, 11, 25, tzinfo=UTC)
    save_media_server_health(
        tmp_path, settings, {"jellyfin": {"status": "partial", "requested": 4}}, now=now
    )
    snapshot = read_home_provider_health(settings, tmp_path)
    assert [
        (server.label, server.state, server.checked_at) for server in snapshot.other_servers
    ] == [("Jellyfin", "partial", now)]
    changed = UserSettings(
        media_server_jellyfin={"enabled": True, "url": "https://new.example.invalid"}
    )
    servers = read_home_provider_health(changed, tmp_path).other_servers
    assert [(server.state, server.checked_at) for server in servers] == [("unknown", None)]
    files = tuple((tmp_path / "media-server-health").glob("*.json"))
    assert len(files) == 1
    assert url not in files[0].read_text(encoding="utf-8")


def test_home_running_shows_the_tracked_failed_night_with_its_reason(tmp_path: Path) -> None:
    from contextlib import closing

    from beatneat.automation.overnight_measure_operations import state_store

    tracked = uuid4().hex
    manual = uuid4().hex
    reason = "The synthetic decoder could not start."
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        service.update_settings({"overnight_measure": "nightly"})
        with service.session_factory.begin() as session:
            repository = OperationRunRepository(session.connection())
            for run in (tracked, manual):
                repository.insert(
                    run_id=run,
                    operation="library.tempo_key.batch.measure",
                    lane=None,
                    status="running",
                    transport="schedule" if run == tracked else "http",
                    arguments={},
                    items=(),
                    owner=None,
                    owner_process_id=None,
                    progress={},
                )
                repository.update(
                    run, status="failed", error={"message": reason}, finished_at=datetime.now(UTC)
                )
        state_store(service).save({"runs": {"tempo_key": tracked}})
        cards = service.system_status()["home"]["runtime"]["runs"]
        assert [(card["run_id"], card["status"], card["note"]) for card in cards] == [
            (tracked, "failed", reason)
        ]
        assert not cards[0]["can_cancel"] and not cards[0]["can_pause"]
        assert cards[0]["can_continue"]
        service.update_settings({"overnight_measure": "off"})
        assert service.system_status()["home"]["runtime"]["runs"] == []
