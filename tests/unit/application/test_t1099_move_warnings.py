"""Count affected songs in the configured scope when the change risks server data."""

import pytest

from beatneat.application.media_server_settings import MediaServerConnection, MediaServerPathMapping
from beatneat.config import UserSettings


def connected(root):
    return MediaServerConnection(
        enabled=True,
        url="https://server.example.test",
        mappings=(MediaServerPathMapping(local_root=str(root), server_root="/audio"),),
    )


def test_none_connected_never_reads_changes():
    from beatneat.application.move_warnings import preview_moves

    def never():
        raise AssertionError("read an unused move list")
        yield

    assert preview_moves(UserSettings(), never()) == {}


def test_sources_count_once_per_server_including_case_changes(tmp_path):
    from beatneat.application.move_warnings import preview_moves

    music = tmp_path / "Music"
    both = music / "Live" / "First.mp3"
    one = music / "second.flac"
    other = tmp_path / "Music2" / "unmapped.mp3"
    settings = UserSettings(
        media_server_jellyfin=connected(music), media_server_emby=connected(both.parent)
    )
    moves = [
        (both, both.with_name("FIRST.mp3")),
        (both, other),
        (one, other),
        (other, one),
        (music / "kept.mp3", music / "kept.mp3"),
    ]
    result = preview_moves(settings, moves)
    assert result["media_server_risks"] == [
        {"server": "Jellyfin", "playlists": 2, "play_history": 0},
        {"server": "Emby", "playlists": 1, "play_history": 0},
    ]
    assert "2" in result["media_server_warning"] and "1" in result["media_server_warning"]
    assert "playlists" in result["media_server_warning"]
    assert "favourites" not in result["media_server_warning"]
    assert str(tmp_path) not in str(result) and "example.test" not in str(result)
    assert preview_moves(settings, [(other, one), (one, one)]) == {}


def test_mapping_is_read_once_and_conversion_names_only_the_affected_server(tmp_path):
    from beatneat.application.move_warnings import preview_moves

    class Settings:
        reads = 0
        media_server_emby = MediaServerConnection(enabled=True)

        @property
        def media_server_jellyfin(self):
            self.reads += 1
            return connected(tmp_path)

    settings = Settings()
    result = preview_moves(
        settings,
        ((tmp_path / f"{n}.wav", tmp_path / f"{n}.flac") for n in range(12)),
    )
    assert settings.reads == 1 and "Emby" not in str(result)
    assert result["media_server_risks"] == [
        {"server": "Jellyfin", "playlists": 12, "play_history": 0}
    ]


def test_unattended_default_is_review_and_unknown_choice_refused():
    assert UserSettings().full_auto_media_server_history == "review"
    assert (
        UserSettings(full_auto_media_server_history="change_anyway").full_auto_media_server_history
        == "change_anyway"
    )
    with pytest.raises(ValueError):
        UserSettings(full_auto_media_server_history="true")


def test_full_auto_permission_does_not_travel_in_a_settings_profile():
    from beatneat.application.settings_profile import SettingsProfileError, SettingsProfileService

    profile = SettingsProfileService()
    saved = UserSettings(full_auto_media_server_history="change_anyway")
    document = profile.portable_document(saved)
    assert "full_auto_media_server_history" not in document["settings"]
    assert (
        profile.preview_document(document, UserSettings()).settings.full_auto_media_server_history
        == "review"
    )
    assert (
        profile.preview_document(document, saved).settings.full_auto_media_server_history
        == "change_anyway"
    )
    document["settings"]["full_auto_media_server_history"] = "change_anyway"
    with pytest.raises(SettingsProfileError):
        profile.preview_document(document, UserSettings())


def test_setting_offers_only_review_or_explicit_change():
    from beatneat.ui.full_auto_quality_settings import FullAutoExecutionSettingsGroup

    row = next(
        r
        for r in FullAutoExecutionSettingsGroup.rows
        if r.field == "full_auto_media_server_history"
    )
    assert row.choices == (("Ask me in Review", "review"), ("Change anyway", "change_anyway"))


@pytest.mark.parametrize("field", ["title", "album", "album_artist", "track_number", "disc_number"])
def test_five_fields_alone_can_cost_history_in_emby_and_with_move_in_both(field, tmp_path):
    from types import SimpleNamespace

    from beatneat.application.move_warnings import preview_changes, song_tags_changed

    values = dict(
        title="Song",
        artist="Singer",
        album="Album",
        album_artist="Band",
        track_number=2,
        disc_number=1,
        genre="Jazz",
        track_total=12,
    )
    before = SimpleNamespace(**values)
    assert song_tags_changed(before, SimpleNamespace(**{**values, field: None}))
    assert not song_tags_changed(
        before, SimpleNamespace(**{**values, "genre": "Pop", "artist": "Other", "track_total": 15})
    )
    settings = UserSettings(
        media_server_jellyfin=connected(tmp_path), media_server_emby=connected(tmp_path)
    )
    song = tmp_path / "Example.mp3"
    other = tmp_path / "Other.mp3"
    alone = preview_changes(settings, [(song, song, True)])
    assert alone["media_server_risks"] == [{"server": "Emby", "playlists": 0, "play_history": 1}]
    assert (
        alone["media_server_warning"] == "Play counts and favourites of 1 song can be lost in Emby."
    )
    assert preview_changes(settings, [(song, song, False)]) == {}
    together = preview_changes(settings, [(song, other, True), (other, other, True)])
    assert together["media_server_risks"] == [
        {"server": "Jellyfin", "playlists": 1, "play_history": 1},
        {"server": "Emby", "playlists": 1, "play_history": 2},
    ]
    warning = together["media_server_warning"]
    assert warning.count("playlists") == 1 and "Jellyfin and Emby" in warning
    assert "1 song can be lost in Jellyfin" in warning and "2 songs can be lost in Emby" in warning


def test_equal_counts_for_different_songs_do_not_merge_the_servers(tmp_path):
    from beatneat.application.move_warnings import preview_moves

    first, second = tmp_path / "First", tmp_path / "Second"
    settings = UserSettings(
        media_server_jellyfin=connected(first), media_server_emby=connected(second)
    )
    result = preview_moves(
        settings, [(first / "A.mp3", first / "a.mp3"), (second / "B.mp3", second / "b.mp3")]
    )
    assert result["media_server_warning"].count("playlists") == 2


def test_enabled_server_without_mappings_covers_all_paths_but_does_not_widen_the_other(tmp_path):
    from beatneat.application.move_warnings import preview_changes, selection_preview

    one = tmp_path / "First" / "one.mp3"
    two = tmp_path / "Second" / "two.mp3"
    settings = UserSettings(
        media_server_jellyfin=connected(one.parent),
        media_server_emby=MediaServerConnection(enabled=True, url="https://server.example.test"),
    )
    moves = [(p, p.with_suffix(".flac"), True) for p in (one, two)]
    assert preview_changes(settings, moves)["media_server_risks"] == [
        {"server": "Jellyfin", "playlists": 1, "play_history": 1},
        {"server": "Emby", "playlists": 2, "play_history": 2},
    ]
    assert (
        selection_preview(settings, [one, two])["media_server_risks"]
        == preview_changes(settings, moves)["media_server_risks"]
    )
    assert "Emby" in preview_changes(settings, [(two, two, True)])["media_server_warning"]
    assert not preview_changes(settings, [(two, two, False)])
