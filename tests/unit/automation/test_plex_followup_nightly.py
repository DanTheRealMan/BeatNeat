"""The overnight Plex check only looks for new items in a bounded scope."""

from contextlib import nullcontext
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.plex_followup import (
    AutomaticTargets,
    NightlyAttempts,
    PlexNightlyProbe,
    plan_nightly_scope,
    settle_nightly_retries,
)
from beatneat.application.plex_integration import PlexPathMapper, PlexTrack
from beatneat.application.settings_profile import (
    V0910_PROFILE_FIELDS,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0920_PROFILE_FIELDS,
    V0940_PROFILE_FIELDS,
    V0950_PROFILE_FIELDS,
    V0960_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.automation import plex_followup_nightly as nightly
from beatneat.automation.plex_followup_nightly import nightly_window, probe_nightly_plex
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_followup_repository import (
    PlexFollowUpCheckpoint,
    PlexFollowUpRepository,
    PlexFollowUpScope,
)


def test_overnight_check_is_once_per_saved_window_and_can_be_turned_off() -> None:
    settings = UserSettings(overnight_measure_start="22:30", overnight_measure_end="03:00")
    evening = datetime(2026, 7, 8, 22, 30, tzinfo=UTC)
    morning = datetime(2026, 7, 9, 1, tzinfo=UTC)
    checked = date(2026, 7, 8)

    assert nightly_window(settings, evening, None) == checked
    assert nightly_window(settings, morning, checked) is None
    assert nightly_window(settings, morning.replace(hour=12), None) is None
    assert (
        nightly_window(settings.model_copy(update={"plex_nightly_followup": False}), evening, None)
        is None
    )


def test_the_nightly_probe_reads_changed_paths_even_on_its_first_night(tmp_path: Path) -> None:
    requests: list[object] = []

    class Plex:
        def with_read_retry(self, _policy: object) -> Any:
            return self

        def latest_track_rating_key(self, library: str) -> str:
            requests.append(("latest", library))
            return "20"

        def list_tracks_added_after(self, library: str, **kwargs: object) -> Any:
            requests.append(("added", library, kwargs))
            return SimpleNamespace(
                tracks=(PlexTrack("20", "/music/one/a.mp3", None, None, None, None, False),),
                complete=True,
            )

    settings = UserSettings(
        plex_library_key="1", plex_playlist_carry=False, plex_rename_user_data_carry="off"
    )
    mapper = PlexPathMapper(str(tmp_path), "/music")
    service = SimpleNamespace(_configured_plex=lambda: (settings, Plex(), mapper))
    for previous in (None, "19"):
        requests.clear()
        result = probe_nightly_plex(service, previous)
        assert result.added == 1
        assert result.indexed_paths == (tmp_path / "one" / "a.mp3",)
        assert requests == [
            ("latest", "1"),
            ("added", "1", {"after_rating_key": previous or "0", "max_tracks": 500}),
        ]
    requests.clear()
    assert probe_nightly_plex(service, "20").added == 0
    assert requests == [("latest", "1")]


def test_nightly_retry_uses_changed_paths_to_skip_scans_and_stops_after_three_nights(
    tmp_path: Path,
) -> None:
    indexed = tmp_path / "One" / "Indexed.mp3"
    waiting = tmp_path / "Two" / "Waiting.mp3"
    unrelated = tmp_path / "Three" / "Unrelated.mp3"
    scope = PlexFollowUpScope(
        paths=(indexed, waiting), discovery=(indexed, waiting), scan_required=True
    )
    probe = PlexNightlyProbe("20", 2, (), (indexed, unrelated))
    planned = plan_nightly_scope((scope,), (), probe)
    assert planned is not None
    assert planned.paths == (indexed, waiting)
    assert planned.discovery == (waiting,)

    failure = {waiting: "Plex did not index the file."}
    entries = ()
    for day in (8, 8, 9, 10):
        entries = settle_nightly_retries(entries, date(2026, 7, day), scope.paths, failure)
    assert len(entries) == 1
    assert entries[0].attempts == 3
    assert entries[0].reason == failure[waiting]
    assert plan_nightly_scope((scope,), entries, probe).paths == (indexed,)


def test_nightly_unavailable_check_has_a_spaced_attempt_limit() -> None:
    attempts = NightlyAttempts()
    night = date(2026, 7, 8)
    assert attempts.start("profile", night, now=0)
    assert not attempts.start("profile", night, now=299)
    assert attempts.start("profile", night, now=300)
    assert attempts.start("profile", night, now=600)
    assert not attempts.start("profile", night, now=1200)
    assert attempts.start("profile", date(2026, 7, 9), now=1201)


def test_the_server_retries_only_as_writer_and_escalates_only_the_failed_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = UserSettings(
        plex_enabled=True,
        plex_sync_mode="automatic",
        plex_library_key="1",
        plex_server_url="http://plex.invalid",
        plex_credential_ref="keyring:beatneat/test",
        plex_windows_root=str(tmp_path),
        plex_server_root="/music",
        overnight_measure_start="22:00",
        overnight_measure_end="03:00",
    )
    profile = nightly.automatic_plex_profile(settings)
    assert profile is not None
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    repository = PlexFollowUpRepository(factory)
    ready = tmp_path / "Ready" / "Found.mp3"
    missing = tmp_path / "Missing" / "Unfound.mp3"
    scope = PlexFollowUpScope(
        paths=(ready, missing),
        discovery=(ready, missing),
        scan_required=True,
    )
    repository.save(profile, PlexFollowUpCheckpoint(failed=scope, paused=scope))
    changed: list[str | None] = []
    scopes: list[tuple[Path, ...]] = []
    scans: list[tuple[Path, ...]] = []
    lease = SimpleNamespace(held=False)
    night = datetime(2026, 7, 8, 23, tzinfo=UTC)

    def probe(_service: object, previous: str | None) -> PlexNightlyProbe:
        changed.append(previous)
        if len(changed) == 1:
            raise OSError("Plex did not answer")
        return PlexNightlyProbe("50", 1, (), (ready,))

    def preview(paths: list[Path], **options: Any) -> dict[str, str]:
        scopes.append(tuple(paths))
        scans.append(tuple(options["scan_roots"] or ()))
        assert options["check_catalog"] is True
        return {"confirmation_id": "previewed"}

    def execute(_paths: list[Path], **options: Any) -> dict[str, Any]:
        assert options["confirmation_id"] == "previewed"
        return {"attention_items": [{"path": str(missing), "message": "Plex did not index it."}]}

    clock = 0.0
    service = SimpleNamespace(
        _settings=lambda: settings,
        session_factory=factory,
        writer_lease=lease,
        _update_checks_paused=lambda: False,
        activity=SimpleNamespace(
            # 0.9.7: asked without the background tag read (include_background=False).
            activities_in_flight=lambda **_options: 0,
            track=lambda *_a, **_k: nullcontext(),
        ),
        preview_plex_sync=preview,
        execute_plex_sync=execute,
    )
    monkeypatch.setattr(nightly, "probe_nightly_plex", probe)
    monkeypatch.setattr(
        nightly,
        "automatic_targets",
        lambda _sf, _settings, paths, pending, _projections: AutomaticTargets(paths, pending, 0, 0),
    )
    monitor = nightly.ServerPlexNightlyCheck(service, now=lambda: night, monotonic=lambda: clock)

    assert monitor.step() is None
    lease.held = True
    assert monitor.step() is None
    assert changed == []
    repository.save(profile, PlexFollowUpCheckpoint(failed=scope))
    assert monitor.step() == {"status": "Plex did not answer"}
    assert monitor.step() is None
    assert scopes == []
    clock += 300
    assert monitor.step() == {"status": "Overnight Plex check complete"}
    assert scans == [(missing.parent,)]
    assert monitor.step() is None

    for day in (9, 10, 11):
        night = night.replace(day=day)
        assert monitor.step() == {"status": "Overnight Plex check complete"}
    assert changed == [None, None, "50", "50", "50"]
    assert scopes == [(ready, missing), (missing,), (missing,)]
    saved = repository.load(profile)
    assert saved is not None and saved.failed is not None
    assert saved.failed.paths == (missing,)
    assert saved.nightly_retries[0].attempts == 3
    assert saved.nightly_retries[0].reason == "Plex did not index it."


def test_older_profile_preserves_the_receiving_overnight_plex_choice() -> None:
    local = UserSettings(plex_nightly_followup=False)
    profiles = SettingsProfileService()
    current = profiles.portable_document(UserSettings())
    assert current["settings"]["plex_nightly_followup"] is True
    assert profiles.preview_document(current, local).settings.plex_nightly_followup is True
    current["schema"] = "mp3-cleaner-settings-profile-v107"
    for field in {
        "plex_nightly_followup",
        *V0910_PROFILE_FIELDS,
        *V0920_PROFILE_FIELDS,
        *V0940_PROFILE_FIELDS,
        *V0950_PROFILE_FIELDS,
        *V0960_PROFILE_FIELDS,
        *V0980_PROFILE_FIELDS,
        *V0990_PROFILE_FIELDS,
        *V09100_PROFILE_FIELDS,
        *V0911_PROFILE_FIELDS,
        *V0913_PROFILE_FIELDS,
    }:  # a setting can stand in the lists of two versions
        current["settings"].pop(field)
    assert profiles.preview_document(current, local).settings.plex_nightly_followup is False
