"""Each confirmed write keeps an ID3v2.4 source for its list, and for any song with the option."""

from contextlib import closing
from functools import partial
from io import BytesIO

import pytest
from mutagen.id3 import ID3, TCON, TXXX
from tests.unit.automation import test_review_lyrics as lyrics
from tests.unit.automation import test_tempo_key_write as tempo
from tests.unit.automation import test_v0753_credits_repair as credits
from tests.unit.automation import test_v0757_comment_frames as comments
from tests.unit.automation import test_v0865_saved_cover_server_writes as covers
from tests.unit.automation.test_mood_operations import library as library
from tests.unit.automation.test_v0752_reviewer_artwork import _image, _NoDiscovery

from beatneat.application import uat_seed
from beatneat.audio import id3_writer, quality_analysis, tempo_signal
from beatneat.audio.loudness import LoudnessMeasurement
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation import service as automation

NAMES = ["Lark & Lantern", "Guest Act"]
OPERATIONS = ("editor", "cover", "lyrics", "genre", "mood", "tempo", "loudness", "spelling")


@pytest.fixture(autouse=True)
def existing_list(monkeypatch, request):
    original = uat_seed._SYNTHETIC_WRITERS["mp3"]
    with_list = getattr(request, "param", True)

    def write(path):
        original(path)
        tags = ID3(path)
        path.write_bytes(mpeg_frames(layer=3))
        tags.add(TCON(encoding=3, text=["Rock Music"]))
        if with_list:
            tags.add(TXXX(encoding=3, desc="Artists", text=NAMES))
        tags.save(path, v2_version=4)

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)
    return with_list


def _preview(library, operation, monkeypatch):
    app, seed = library
    path = seed.source_path
    undo = app.undo_review_apply
    if operation == "editor":
        app.update_settings({"tag_editor_enabled": True})
        track = {
            "inventory_id": app.get_inventory(path)["id"],
            "path": str(path),
            "actions": [{"action": "set", "field": "genre", "value": "Folk"}],
        }
        preview = app.invoke("library.tags.preview", {"tracks": [track]})
        execute = partial(
            app.invoke, "library.tags.apply", {"confirmation_id": preview["confirmation_id"]}
        )
    elif operation == "cover":
        monkeypatch.setattr(
            automation, "create_artwork_discovery_service", lambda *_a, **_k: _NoDiscovery()
        )
        photo = seed.media_directory / "cover.png"
        photo.write_bytes(_image())
        options = {"image_path": str(photo), "scope": "exact"}
        preview = app.preview_artwork_embed(path, seed.candidate_id, **options)
        execute = partial(
            app.execute_artwork_embed,
            path,
            seed.candidate_id,
            confirmation_id=preview["confirmation_id"],
            **options,
        )
        undo = app.undo_artwork
    elif operation == "lyrics":
        lyrics._enable(app, monkeypatch)
        preview = lyrics._preview(app, path)
        execute = partial(lyrics._execute, app, path, preview["confirmation_id"])
    elif operation == "genre":
        plan = app.plan_genre_repair()
        preview = app.preview_genre_repair(plan_id=plan["plan_id"], paths=[path])
        execute = partial(
            app.execute_genre_repair,
            confirmation_id=preview["confirmation_id"],
            synchronize_plex=False,
        )
        undo = app.undo_genre_repair
    elif operation == "spelling":
        app.set_artist_name_override("MP3 CLEANER UAT")
        arguments = {
            "identity_ids": ["k:mp3cleaneruat"],
            "synchronize_plex": False,
            "merge_plex_artists": False,
            "merge_album_splits": False,
        }
        preview = app.preview_artist_name_unify(**arguments)
        assert preview["confirmation_id"], preview
        execute = partial(
            app.execute_artist_name_unify, confirmation_id=preview["confirmation_id"], **arguments
        )
        undo = app.undo_artist_name_unify
    elif operation == "tempo":
        estimate = tempo_signal.TempoKeyMeasurement("measured", 123.7, "F# minor", 45.0)
        monkeypatch.setattr(quality_analysis, "resolve_ffmpeg", lambda _path: "fixture-ffmpeg")
        monkeypatch.setattr(tempo_signal, "analyse_file", lambda _path, **_options: estimate)
        preview = tempo._preview(app, path)
        execute = partial(tempo._execute, app, path, preview["confirmation_id"])
    elif operation == "loudness":
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.measure_loudness",
            lambda *_args, **_kwargs: LoudnessMeasurement(((-20000, 8),), 0.5),
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.resolve_ffmpeg", lambda _: "fixture-ffmpeg"
        )
        app.update_settings({"loudness_tags_enabled": True, "loudness_tags_album": False})
        paths = {"paths": [str(path)]}
        preview = app.invoke("library.loudness_tags.preview", paths)
        execute = partial(
            app.invoke,
            "library.loudness_tags.execute",
            {**paths, "confirmation_id": preview["confirmation_id"]},
        )
    else:
        assert operation == "mood"
        preview = app.preview_mood(path)
        execute = partial(app.execute_mood, path, preview["confirmation_id"])
    return execute, undo


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("existing_list", [True, False], ids=["list", "solo"], indirect=True)
def test_other_writes_bind_list_version_and_undo_every_byte(
    library, monkeypatch, operation, enabled, existing_list
):
    app, seed = library
    path = seed.source_path
    before = path.read_bytes()
    app.update_settings({"fill_missing_song_artists": enabled})
    execute, undo = _preview(library, operation, monkeypatch)
    assert path.read_bytes() == before
    result = execute()
    assert path.read_bytes() != before
    tags = ID3(path, translate=False)
    # The legacy mood writer already chooses v2.4 for a v2.4 source. A song with the list was
    # saved as v2.3 with the option off, and some servers then combine its names. It keeps v2.4.
    version = 4 if enabled or existing_list or operation == "mood" else 3
    assert tags.version[1] == version
    if operation == "editor" and not enabled:
        # Plain editor output, including the original padding and MPEG payload.
        reference = BytesIO(before)
        legacy = ID3(reference, translate=False, load_v1=False)
        legacy.delall("TCON")
        legacy.add(TCON(encoding=1, text=["Folk"]))
        reference.seek(0)
        legacy.save(reference, v1=0, v2_version=version, v23_sep=None)
        assert path.read_bytes() == reference.getvalue()
    if existing_list:
        assert tags["TXXX:Artists"].text == NAMES
    else:
        assert "TXXX:Artists" not in tags and "TXXX:ARTISTS" not in tags
    _undo(operation, undo, result)
    assert path.read_bytes() == before


def _undo(operation, undo, result):
    if operation == "genre":
        undo(result["batches"][0]["undo_operation_id"])
    elif operation == "loudness":
        undo(result["units"][0]["file_operation_ids"][0])
    else:
        undo(result["operation_id"])


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("existing_list", [True, False], ids=["list", "solo"], indirect=True)
def test_the_tag_version_option_alone_changes_no_other_write(
    library, monkeypatch, operation, existing_list
):
    """It belongs to an added list. Without that option, a song without a list goes on as before."""
    app, seed = library
    path = seed.source_path
    before = path.read_bytes()
    app.update_settings({"fill_missing_song_artists": False, "song_artists_id3v24": True})
    execute, undo = _preview(library, operation, monkeypatch)
    # It takes no part in this write, so turning it off needs no new preview.
    app.update_settings({"song_artists_id3v24": False})
    result = execute()
    tags = ID3(path, translate=False)
    assert tags.version[1] == (4 if existing_list or operation == "mood" else 3)
    assert [frame.text for frame in tags.getall("TXXX:Artists")] == [NAMES] * existing_list
    _undo(operation, undo, result)
    assert path.read_bytes() == before


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("enabled", [False, True])
def test_setting_change_after_preview_requires_fresh_confirmation(
    library, monkeypatch, operation, enabled
):
    app, seed = library
    before = seed.source_path.read_bytes()
    app.update_settings({"fill_missing_song_artists": enabled})
    execute, _ = _preview(library, operation, monkeypatch)
    app.update_settings({"fill_missing_song_artists": not enabled})
    with pytest.raises(ValueError) as refused:
        execute()
    if operation in {"genre", "spelling"}:
        assert "Save each song artist separately" in str(refused.value)
    assert seed.source_path.read_bytes() == before


def test_genre_plan_names_the_artist_option_when_it_changes_before_preview(library):
    app, seed = library
    plan = app.plan_genre_repair()
    app.update_settings({"fill_missing_song_artists": True})
    with pytest.raises(ValueError, match="Save each song artist separately"):
        app.preview_genre_repair(plan_id=plan["plan_id"], paths=[seed.source_path])


def test_saved_cover_rechecks_the_option_before_writing_and_keeps_the_list(library):
    app, seed = library
    app.update_settings({"fill_missing_song_artists": True})
    _, path = covers._apply_without_embedding(app, seed)
    before = path.read_bytes()
    assert ID3(path, translate=False).version[1] == 4
    preview = app.preview_saved_covers()
    app.update_settings({"fill_missing_song_artists": False})
    with pytest.raises(ValueError):
        app.execute_saved_covers(preview["confirmation_id"])
    assert path.read_bytes() == before
    app.update_settings({"fill_missing_song_artists": True})
    result = app.execute_saved_covers(app.preview_saved_covers()["confirmation_id"])
    tags = ID3(path, translate=False)
    assert tags.version[1] == 4 and tags["TXXX:Artists"].text == NAMES
    app.undo_artwork(result["embedded"][0]["operation_id"])
    assert path.read_bytes() == before


@pytest.mark.parametrize("existing_list", [True, False], ids=["list", "solo"], indirect=True)
def test_saved_cover_keeps_the_version_for_the_list_with_both_options_off(library, existing_list):
    app, seed = library
    app.update_settings({"fill_missing_song_artists": True})
    _, path = covers._apply_without_embedding(app, seed)
    before = path.read_bytes()
    assert ID3(path, translate=False).version[1] == 4
    app.update_settings({"fill_missing_song_artists": False})
    result = app.execute_saved_covers(app.preview_saved_covers()["confirmation_id"])
    tags = ID3(path, translate=False)
    assert tags.version[1] == (4 if existing_list else 3)
    assert [frame.text for frame in tags.getall("TXXX:Artists")] == [NAMES] * existing_list
    app.undo_artwork(result["embedded"][0]["operation_id"])
    assert path.read_bytes() == before


@pytest.mark.parametrize("enabled", [False, True])
def test_credit_repair_preserves_the_artist_list_and_undo(tmp_path, monkeypatch, enabled):
    # Simulate a historic write which dropped roles in an ID3v2.4 tag.
    with monkeypatch.context() as setup:
        original = uat_seed._SYNTHETIC_WRITERS["mp3"]

        def with_credits(path):
            original(path)
            credits._credits(path)
            tags = ID3(path)
            del tags["TXXX:ARTISTS"]
            tags.save(path, v2_version=4)

        setup.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", with_credits)
        setup.setattr(id3_writer, "_safe_output_version", lambda tags: 4)
        app, seed, _ = credits._written(tmp_path, setup, journal=True, copy=False)
    with closing(app):
        path = credits._current_target(app, seed)
        before = path.read_bytes()
        assert ID3(path, translate=False).version[1] == 4
        app.update_settings({"fill_missing_song_artists": enabled})
        preview = app.preview_credits_repair(paths=[path])
        app.update_settings({"fill_missing_song_artists": not enabled})
        with pytest.raises(ValueError):
            app.execute_credits_repair(confirmation_id=preview["confirmation_id"], paths=[path])
        assert path.read_bytes() == before
        app.update_settings({"fill_missing_song_artists": enabled})
        preview = app.preview_credits_repair(paths=[path])
        result = app.execute_credits_repair(
            confirmation_id=preview["confirmation_id"], paths=[path]
        )
        tags = ID3(path, translate=False)
        # The song has musician credits (TMCL), and those keep ID3v2.4 either way.
        assert tags.version[1] == 4
        assert tags["TXXX:Artists"].text == NAMES
        assert credits._people(path) == credits.ROLES
        app.undo_credits_repair(result["undo"]["operation_id"])
        assert path.read_bytes() == before


def test_comment_repair_cannot_reuse_a_confirmation_for_another_artist_option(
    tmp_path, monkeypatch
):
    with monkeypatch.context() as setup:
        setup.setattr(id3_writer, "_safe_output_version", lambda tags: 4)
        app, _, path = comments._written(tmp_path, setup)
    with closing(app):
        before = path.read_bytes()
        assert ID3(path, translate=False).version[1] == 4
        preview = app.preview_comment_frames_repair(paths=[path])
        app.update_settings({"fill_missing_song_artists": True})
        with pytest.raises(ValueError):
            app.execute_comment_frames_repair(
                confirmation_id=preview["confirmation_id"], paths=[path]
            )
        assert path.read_bytes() == before
        preview = app.preview_comment_frames_repair(paths=[path])
        result = app.execute_comment_frames_repair(
            confirmation_id=preview["confirmation_id"], paths=[path]
        )
        assert comments._frame(path) is None
        tags = ID3(path, translate=False)
        assert tags.version[1] == 4 and tags["TXXX:Artists"].text == NAMES
        app.undo_comment_frames_repair(result["undo"]["operation_id"])
        assert path.read_bytes() == before
