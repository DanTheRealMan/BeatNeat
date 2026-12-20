"""Synthetic music only. All affected interfaces use the same local mappings."""

# ruff: noqa: F811 -- reuse the neighbouring synthetic fixtures by their pytest names
from contextlib import closing

import pytest
from sqlalchemy import event
from tests.unit.automation.test_conversion_playlist_files import (  # noqa: F401
    _preview,
    conversion_library,
)
from tests.unit.automation.test_v0738_roll_forward_full_auto import _service
from tests.unit.automation.test_v0742_lossless_conversion import (
    _enable_full_auto,
    _wav,
    codec,  # noqa: F401
    sandbox,  # noqa: F401
)
from tests.unit.automation.test_v0772b_store_graphic_hold import (
    _Discovery,
    _full_auto_approves_itself,
    _run,
    _state,
)
from tests.unit.automation.test_v08xc_content_mismatch_rename import (
    _aac_under_mp3,
    needs_ffmpeg,
)
from tests.unit.automation.test_v08xc_content_mismatch_rename import (
    _service as mismatched,
)
from tests.unit.automation.test_v0861_repair_on_apply import _second_track

from beatneat.application.media_server_settings import MediaServerConnection, MediaServerPathMapping
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


def connect(service, root, server="jellyfin"):
    service.update_settings(
        {
            f"media_server_{server}": MediaServerConnection(
                enabled=True,
                url="https://media.example.invalid",
                mappings=(MediaServerPathMapping(local_root=str(root), server_root="/music"),),
            )
        }
    )


def test_shared_apply_and_rename_use_the_disappearing_audio_sources(tmp_path):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-play-history")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "backup_directory": str(seed.backup_directory),
                "path_update_mode": "standardized",
                "naming_template": "{artist}/{title}.mp3",
            }
        )
        source, candidate = seed.source_path, seed.candidate_id
        service.approve(source, candidate)
        second, other = _second_track(service, seed, "another.mp3", "Another")
        selections = [
            {"path": str(p), "candidate_id": c} for p, c in ((source, candidate), (second, other))
        ]
        original = source.read_bytes()
        assert "media_server_warning" not in service.preview_review_apply(source, candidate)
        connect(service, seed.media_directory)
        connect(service, tmp_path / "Elsewhere", "emby")
        single = service.preview_review_apply(source, candidate)
        bulk = service.preview_bulk_review_apply(selections)
        assert single["media_server_risks"] == [
            {"server": "Jellyfin", "playlists": 1, "play_history": 1}
        ]
        assert (
            "Jellyfin" in bulk["media_server_warning"]
            and "Emby" not in bulk["media_server_warning"]
        )
        assert bulk["media_server_risks"][0]["playlists"] == 2
        assert "media_server_warning" not in service.preview_review_apply(
            source, candidate, path_update_mode="keep_current"
        )
        rename = service.preview_filename_rename([source])
        assert rename["media_server_risks"] == [
            {"server": "Jellyfin", "playlists": 1, "play_history": 0}
        ]
        service.update_settings({"path_update_mode": "keep_current"})
        assert "media_server_warning" not in service.preview_bulk_review_apply(selections)
        connect(service, seed.media_directory, "emby")
        assert service.preview_review_apply(source, candidate)["media_server_risks"] == [
            {"server": "Emby", "playlists": 0, "play_history": 1}
        ]
        assert "Emby" in service.preview_bulk_review_apply(selections)["media_server_warning"]
        assert source.read_bytes() == original


@needs_ffmpeg
def test_content_rename_ignores_refused_sources(tmp_path, monkeypatch):
    source = _aac_under_mp3(tmp_path / "Music" / "Test.mp3")
    service, _, _ = mismatched(tmp_path, monkeypatch)
    with closing(service):
        connect(service, source.parent, "emby")
        preview = service.preview_content_mismatch_rename([source])
        assert preview["media_server_risks"] == [
            {"server": "Emby", "playlists": 1, "play_history": 0}
        ]
        source.with_suffix(".m4a").write_bytes(b"occupied")
        assert "media_server_warning" not in service.preview_content_mismatch_rename([source])


def test_format_exports_never_warn_about_a_retained_song(conversion_library):
    source = _wav(conversion_library, "Sample.wav")
    with closing(AutomationService.open(conversion_library.app_paths)) as service:
        connect(service, source.parent)
        assert "media_server_warning" not in _preview(service, source, location="beside")
        assert _preview(service, source)["media_server_risks"] == [
            {"server": "Jellyfin", "playlists": 1, "play_history": 0}
        ]


def test_lossless_checks_the_replace_originals_choice(sandbox):
    seed, service = sandbox
    source = _wav(seed, "Test.wav")
    connect(service, source.parent)
    assert "Jellyfin" in service.preview_lossless_conversion([source])["media_server_warning"]
    service.update_settings({"lossless_conversion_replace_originals": False})
    assert "media_server_warning" not in service.preview_lossless_conversion([source])


def test_full_auto_stops_before_preparation_and_binds_the_choice(tmp_path, monkeypatch):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-wait-history")
    source = seed.source_path
    original = source.read_bytes()
    with closing(_service(seed, monkeypatch)) as service:
        _enable_full_auto(service)
        service.update_settings(
            {
                "path_update_mode": "standardized",
                "naming_template": "{artist} - {title}.mp3",
                "plex_enabled": False,
            }
        )
        service.approve(source, seed.candidate_id)
        monkeypatch.setattr(
            service, "process_library", lambda *a, **kw: pytest.fail("held song prepared")
        )
        first = service.preview_full_auto([source])
        connect(service, source.parent)
        held = service.preview_full_auto([source])
        assert "Jellyfin" in held["warning"]
        assert held["preview"]["media_server_review_holds"][0]["path"] == str(source)
        plan = service.plan_full_auto([source])
        assert plan["items"][0]["expected_outcome"] == "media_server_review_required"
        assert "Jellyfin" in plan["media_server_warning"]
        assert (
            "media_server_warning"
            not in service.preview_full_auto([source], path_update_mode="keep_current")["preview"]
        )
        with pytest.raises(ValueError, match="current exact batch"):
            service.execute_full_auto([source], confirmation_id=first["confirmation_id"])
        result = service.execute_full_auto([source], confirmation_id=held["confirmation_id"])
        assert result["items"][0]["outcome"] == "media_server_review_required"
        assert result["applied_count"] == 0 and source.read_bytes() == original
        assert (
            "1 song waits in Review" in result["media_server_summary"]
            and "Jellyfin" in result["media_server_summary"]
        )
        service.update_settings({"full_auto_media_server_history": "change_anyway"})
        allowed = service.preview_full_auto([source])
        assert "Jellyfin" in allowed["warning"]
        assert "media_server_review_holds" not in allowed["preview"]
        with pytest.raises(ValueError, match="current exact batch"):
            service.execute_full_auto([source], confirmation_id=held["confirmation_id"])


def test_full_auto_holds_wav_before_conversion(sandbox):
    seed, service = sandbox
    _enable_full_auto(service)
    source = _wav(seed, "Test.wav")
    connect(service, source.parent, "emby")
    preview = service.preview_full_auto([source])
    assert "Emby" in preview["warning"] and "Review" in preview["warning"]
    assert preview["preview"]["lossless_conversion"] is None
    plan = service.plan_full_auto([source])
    assert plan["items"][0]["expected_outcome"] == "media_server_review_required"
    assert "Emby" in plan["media_server_warning"]
    assert "favourites" not in plan["media_server_warning"]
    result = service.execute_full_auto([source], confirmation_id=preview["confirmation_id"])
    assert source.is_file() and not source.with_suffix(".flac").exists()
    assert "1 song waits in Review" in result["media_server_summary"]
    service.update_settings({"full_auto_media_server_history": "change_anyway"})
    assert service.preview_full_auto([source])["preview"]["lossless_conversion"]["paths"] == [
        str(source)
    ]


@pytest.mark.parametrize("route", ["selection", "loop", "existing"])
def test_emby_tag_hold_leaves_the_previous_approval_alone(tmp_path, monkeypatch, route):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-emby-tag-hold")
    source = seed.source_path
    before = source.read_bytes()
    with closing(_service(seed, monkeypatch)) as service:
        connect(service, source.parent, "emby")
        if route == "existing":
            service.approve(source, seed.candidate_id)
        _full_auto_approves_itself(service, monkeypatch, route)
        start = _state(service, source)
        run = _run(
            service,
            seed,
            monkeypatch,
            _Discovery(),
            path_update_mode="keep_current",
            plex_enabled=False,
        )
        assert "Emby" in run["preview"]["warning"]
        assert "playlists" not in run["preview"]["warning"]
        assert not run["preview"]["preview"].get("media_server_review_holds")
        assert run["item"]["outcome"] == "media_server_review_required", run["item"].get("error")
        assert _state(service, source) == start
        assert source.read_bytes() == before and not run["item"]["artwork_operation_ids"]
        assert "1 song waits in Review" in run["result"]["media_server_summary"]
        assert "Emby" in run["result"]["media_server_summary"]


@pytest.mark.parametrize("operation", ["apply", "full_auto"])
def test_warning_adds_no_sql_even_when_both_server_mappings_match(tmp_path, operation):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-server-reads")
    source = seed.source_path
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "backup_directory": str(seed.backup_directory),
                "path_update_mode": "standardized",
                # Only a song that doesn't wait for a server asks what moves along with it.
                "move_folder_rest": False,
            }
        )
        service.approve(source, seed.candidate_id)
        _enable_full_auto(service)

        def reads():
            requests = []

            def count(*args):
                requests.append(1)

            event.listen(service.engine, "before_cursor_execute", count)
            try:
                result = (
                    service.preview_review_apply(source, seed.candidate_id)
                    if operation == "apply"
                    else service.preview_full_auto([source])["preview"]
                )
            finally:
                event.remove(service.engine, "before_cursor_execute", count)
            return len(requests), result

        reads()
        count, plain = reads()
        assert count > 0 and "media_server_warning" not in plain
        connect(service, source.parent)
        connect(service, source.parent, "emby")
        reads()
        with_servers, warned = reads()
        assert "media_server_warning" in warned
        assert with_servers == count


def test_emby_genre_only_approval_is_free(tmp_path, monkeypatch):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-emby-genre")
    with closing(_service(seed, monkeypatch)) as service:
        connect(service, seed.source_path.parent, "emby")
        service.approve_values(
            seed.source_path,
            genre="Folk",
            evidence_note="Synthetic genre correction",
            lock_album_artist=True,
            lock_track=True,
            lock_disc=True,
        )
        _full_auto_approves_itself(service, monkeypatch, "existing")
        run = _run(
            service,
            seed,
            monkeypatch,
            _Discovery(),
            path_update_mode="keep_current",
            plex_enabled=False,
        )
        assert run["item"]["applied"], run["item"].get("error") or run["item"].get("outcome_reason")
        assert "media_server_summary" not in run["result"]


def test_planned_batches_carry_the_fact_and_one_summary(tmp_path, monkeypatch):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-emby-batches")
    with closing(_service(seed, monkeypatch)) as service:
        _enable_full_auto(service)
        service.update_settings({"path_update_mode": "standardized", "plex_enabled": False})
        connect(service, seed.source_path.parent)
        preview = service.preview_full_auto_batches([seed.source_path])
        assert "Jellyfin" in preview["warning"]
        assert "Jellyfin" in preview["batches"][0]["media_server_warning"]
        result = service.execute_full_auto_batches(
            preview["batches"], confirmation_id=preview["confirmation_id"]
        )
        assert result["media_server_review_count"] == 1
        assert "1 song waits in Review" in result["media_server_summary"]


def test_auto_excludes_refused_writes_and_warns_only_for_a_possible_rename(tmp_path):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-refusals")
    with closing(AutomationService.open(seed.app_paths)) as service:
        connect(service, seed.media_directory, "emby")
        source = seed.source_path
        settings = service._settings().model_copy(
            update={"playlist_files_follow_changes": False, "content_mismatch_files": "rename"}
        )
        _, history = service._full_auto_path_risks(
            [source],
            "standardized",
            settings.naming_template,
            settings,
            [{"path": str(source), "reason": "damaged_source"}],
        )
        assert history == {}
        _, history = service._full_auto_path_risks(
            [source],
            "keep_current",
            settings.naming_template,
            settings,
            [{"path": str(source), "reason": "not_writable_codec_mismatch"}],
        )
        assert history["media_server_risks"] == [
            {"server": "Emby", "playlists": 1, "play_history": 0}
        ]
        assert "favourites" not in history["media_server_warning"]
