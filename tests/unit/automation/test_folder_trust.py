"""Trusted folders change choices only. No real files, credentials or server."""

import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from tests.unit.automation.test_service import _FakePlexClient, _PortablePlexPathMapper

import beatneat.automation.service as automation
from beatneat.application.plex_integration import PlexClient, PlexTrack
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.models import InventoryRecordModel


def test_nearest_folder_is_local_and_separate_from_intake(tmp_path):
    from beatneat.domain.folder_trust import trusted_folder

    main = tmp_path / "Albums"
    usual = main / "Unsorted"
    curated = usual / "Checked"
    incoming = tmp_path / "Incoming"
    values = [str(curated), str(main), f"!{usual}"]
    settings = UserSettings(trusted_tag_folders=values, intake_folders=[str(incoming)])
    rules = settings.trusted_tag_folders
    assert trusted_folder(main / "Disc" / "a.mp3", rules) == str(main)
    assert trusted_folder(usual / "b.mp3", rules) is None
    assert trusted_folder(curated / "c.mp3", rules) == str(curated)
    assert trusted_folder(tmp_path / "Albums II" / "a.mp3", rules) is None
    assert trusted_folder(incoming / "d.mp3", rules) is None
    assert trusted_folder(main / "a.mp3", UserSettings().trusted_tag_folders) is None
    assert trusted_folder(main / "a.mp3", [str(main)]) == str(main)
    assert trusted_folder(main / "a.mp3", []) is None
    profiles = SettingsProfileService()
    file = tmp_path / "profile.json"
    profiles.export(settings, file)
    profile = json.loads(file.read_text(encoding="utf-8"))
    assert profile["schema"].endswith("v118")
    assert "trusted_tag_folders" not in profile["settings"]
    assert str(main) not in json.dumps(profile, ensure_ascii=False).replace("\\\\", "\\")
    assert profiles.preview_import(file, settings).settings.trusted_tag_folders == rules


def test_research_uses_tags_first_without_hiding_the_name(tmp_path):
    from beatneat.application.deep_research_service import research_cues

    song = SimpleNamespace(
        path=tmp_path / "Another Act - Other Song.mp3", title="Our Song", artist="Our Band"
    )
    assert research_cues(song)[0].source == "filename"
    cues = research_cues(song, trusted_tag_folders=(str(tmp_path),))
    assert (cues[0].title, cues[0].artist) == (song.title, song.artist)
    assert any(cue.source == "filename" for cue in cues)


def test_invalid_and_ambiguous_rules_are_refused(tmp_path):
    for entries in (
        ["local"],
        ["!"],
        [str(tmp_path), f"!{tmp_path}"],
        [str(tmp_path / ".." / "Elsewhere")],
        [f"{tmp_path}\nmore"],
        [str(tmp_path / str(i)) for i in range(65)],
    ):
        with pytest.raises(ValidationError):
            UserSettings(trusted_tag_folders=entries)


def test_only_affected_songs_get_a_new_research_stamp(tmp_path):
    from beatneat.domain.folder_trust import research_version

    usual = "deep-v12-earliest_album-all-and"
    curated = tmp_path / "Albums"
    song = curated / "Song.mp3"
    assert research_version(usual, song, ()) == usual
    assert research_version(usual, song, [str(tmp_path / "Other")]) == usual
    assert research_version(usual, song, [str(curated)]) != usual
    assert research_version(usual, song, [str(tmp_path), f"!{curated}"]) == usual


def test_mixed_trusted_covers_do_not_let_a_sidecar_or_plex_decide(tmp_path, monkeypatch):
    from tests.unit.automation.plex_library import Song, opened_library

    from beatneat.ui.plex_sync_rows import sync_review

    songs = [Song("Album", "First", cover="kettle"), Song("Album", "Last", cover="saucer")]
    with opened_library(tmp_path, monkeypatch, songs, posters={"Second Pot": "old"}) as library:
        library.service.update_settings({"trusted_tag_folders": [str(library.root)]})
        preview = library.preview()
        review = sync_review(preview)
        assert not review.proven
        assert not review.sent
        assert all(row.left_out for row in review.rows)
        assert all(
            i["album_cover"]["chosen_by"] == "trusted_conflict"
            for i in preview["preview"]["comparisons"]
        )
        from beatneat.ui.plex_sync_rows import kept_in_plex

        assert kept_in_plex({"verification": {"items": preview["preview"]["comparisons"]}}) == {
            str(path) for path in library.paths
        }
        assert not library.plex.uploads


def test_only_trusted_embedded_cover_wins_against_ordinary_majority(tmp_path, monkeypatch):
    from tests.unit.automation.plex_library import Song, opened_library

    songs = [
        Song("Edited", "First", cover="saucer"),
        Song("Other", "Second", cover="kettle"),
        Song("Other", "Third", cover="kettle"),
    ]
    with opened_library(tmp_path, monkeypatch, songs, posters={"Second Pot": "kettle"}) as library:
        library.service.update_settings({"trusted_tag_folders": [str(library.root / "Edited")]})
        assert library.changes() == {"First": {"artwork"}}
        assert library.changes("Second") == {}


def test_sync_keeps_the_album_pair_when_one_credit_is_blank(tmp_path, monkeypatch):
    from tests.unit.automation.plex_library import Song, opened_library

    from beatneat.ui.plex_sync_rows import sync_review

    songs = [Song("Album", "One", plex={"album": "Earlier", "album_artist": "Other"})]
    with opened_library(tmp_path, monkeypatch, songs) as library:
        library.service.update_settings(
            {"trusted_tag_folders": [str(library.root)], "plex_empty_field_policy": "clear_plex"}
        )
        with library.service.session_factory.begin() as session:
            record = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.path == str(library.path("One"))
                )
            )
            record.album_artist = None
        preview = library.preview()
        assert not sync_review(preview).sent
        item = preview["preview"]["comparisons"][0]
        from beatneat.ui.plex_sync_rows import kept_in_plex

        assert kept_in_plex({"verification": {"items": [item]}}) == {str(library.path("One"))}
        assert item["trusted_album_held"]
        assert library.service._update_plex_comparison(library.plex, "1", item) == (0, 0)


def test_review_and_full_auto_wait_for_the_song_choice(tmp_path):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-trust")
    service = AutomationService.open(seeded.app_paths)
    source = seeded.source_path
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        preview = service.preview_full_auto([source])
        assert not service.list_review()["items"][0]["approval_warnings"]
        service.update_settings({"trusted_tag_folders": [str(source.parent)]})
        assert preview["preview_id"] != service.preview_full_auto([source])["preview_id"]
        item = service.list_review()["items"][0]
        assert item["trusted_tag_folder"] == str(source.parent)
        assert "folder" in item["approval_warnings"][0].lower()
        assert service.approve_all()["approved"] == 0
        with pytest.raises(automation._FullAutoExpectedOutcome) as result:
            service._full_auto_review_selection(source)
        assert result.value.outcome == "manual_release_review"
        service.approve(source, seeded.candidate_id)
        chosen, _ = service._full_auto_review_selection(source)
        assert chosen.approval_origin == "manual"
        assert not service.list_review()["items"][0]["approval_warnings"]
    finally:
        service.close()


def test_sync_prefers_file_and_never_clears_a_trusted_blank(tmp_path, monkeypatch):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-trust-sync")
    source = seeded.source_path
    service = AutomationService.open(seeded.app_paths)
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="45",
            file_path=f"/music/{source.name}",
            title="Another song",
            album="Server album",
            artist="Other singer",
            album_artist="Other band",
            date="1995",
            has_artwork=True,
        )
    )
    monkeypatch.setattr(automation, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda *_a, **_k: fake)
    monkeypatch.setattr(fake, "compare", lambda **kw: PlexClient.compare(fake, **kw))
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(source.parent),
                "plex_server_root": "/music",
                "plex_empty_field_policy": "clear_plex",
            }
        )
        with service.session_factory.begin() as session:
            record = session.scalar(select(InventoryRecordModel))
            record.album = record.date = record.year = record.album_artist = None
            record.artwork_count = 0
        before = service.preview_plex_sync([source])
        service.update_settings({"trusted_tag_folders": [str(source.parent)]})
        preview = service.preview_plex_sync([source])
        with pytest.raises(ValueError, match="current exact preview"):
            service.execute_plex_sync([source], confirmation_id=before["preview_id"])
        assert before["preview_id"] != preview["preview_id"]
        item = preview["preview"]["comparisons"][0]
        assert item["trusted_tag_folder"] == str(source.parent)
        assert item["empty_field_policy"] == "review_plex"
        assert item["expected"]["album_artist"] is None
        assert {"album", "album_artist", "date", "artwork"} <= item[
            "plex_import_suggestions"
        ].keys()
        assert item["expected"]["title"] != fake.track.title
        assert "title" in item["differences"]
        assert fake.updated == fake.artwork_updates == []
        with service.session_factory.begin() as session:
            record = session.scalar(select(InventoryRecordModel))
            record.title = record.artist = record.date = "   "
        blank = service.preview_plex_sync([source])["preview"]["comparisons"][0]
        assert {"title", "artist", "date"} <= blank["plex_import_suggestions"].keys()
        assert service._update_plex_comparison(fake, "1", blank) == (0, 0)
        assert fake.updated == fake.artwork_updates == []
    finally:
        service.close()
