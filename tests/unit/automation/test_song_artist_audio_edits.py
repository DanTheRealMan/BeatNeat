"""Trimming and leveling may write ID3 even without changing the artist."""

from contextlib import closing

import pytest
from mutagen.id3 import ID3, TXXX
from tests.unit.audio.duration_header_fixtures import has_lame
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation.test_audio_leveling_aac import _refused

pytestmark = pytest.mark.skipif(not has_lame(), reason="ffmpeg with libmp3lame is missing")
fingerprints = support.fingerprints
NAMES = ["Guest Act", "The Old Band"]


@pytest.fixture(params=[True, False], ids=["list", "solo"])
def song(tmp_path, request):
    path = support.write_song(tmp_path / "Music")
    tags = ID3(path)
    if request.param:
        tags.add(TXXX(encoding=3, desc="ARTISTS", text=NAMES))
    tags.save(path, v2_version=4)
    with closing(support.open_library(tmp_path)) as app:
        yield app, path, request.param


@pytest.mark.parametrize("enabled", [True, False])
def test_trim_confirms_the_version_for_a_changed_duration(song, enabled):
    app, path, with_list = song
    before = path.read_bytes()
    request = support.request(path)
    app.update_settings({"fill_missing_song_artists": not enabled})
    prior = support.preview(app, request)
    app.update_settings({"fill_missing_song_artists": enabled})
    with pytest.raises(ValueError, match="confirmation"):
        app.invoke(
            "audio.trim.execute",
            {"requests": [request], "confirmation_id": prior["confirmation_id"]},
        )
    assert path.read_bytes() == before
    result = support.execute(app, request)
    assert result["results"][0]["state"] == "REPAIRED"
    tags = ID3(path, translate=False)
    # With the list the option no longer matters: ID3v2.3 would join its names.
    assert tags.version[1] == (4 if enabled or with_list else 3)
    assert [frame.text for frame in tags.getall("TXXX:ARTISTS")] == ([NAMES] if with_list else [])
    app.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    assert path.read_bytes() == before


@pytest.mark.parametrize("enabled", [True, False])
def test_leveling_preserves_the_existing_artist_list_and_exact_undo(song, enabled):
    app, path, with_list = song
    before = path.read_bytes()
    app.update_settings({"fill_missing_song_artists": enabled})
    measured = app.invoke(
        "library.leveling.measure",
        {"request": {"scope": {"paths": [str(path)]}, "missing_only": False}},
    )
    preview = app.invoke("library.leveling.preview", {"measurement_run_id": measured["run_id"]})
    assert preview["ready_count"] == 1, preview
    app.update_settings({"fill_missing_song_artists": not enabled})
    _refused(
        app,
        "library.leveling.execute",
        {"confirmation_id": preview["confirmation_id"]},
        "artist setting changed",
    )
    assert path.read_bytes() == before
    app.update_settings({"fill_missing_song_artists": enabled})
    preview = app.invoke("library.leveling.preview", {"measurement_run_id": measured["run_id"]})
    result = app.invoke("library.leveling.execute", {"confirmation_id": preview["confirmation_id"]})
    (item,) = result["result"]["items"]
    assert item["state"] == "COMMITTED", item
    tags = ID3(path, translate=False)
    # With the list the option no longer matters: ID3v2.3 would join its names.
    assert tags.version[1] == (4 if enabled or with_list else 3)
    assert [frame.text for frame in tags.getall("TXXX:ARTISTS")] == ([NAMES] if with_list else [])
    app.invoke("library.leveling.undo", {"operation_id": item["operation_id"]})
    assert path.read_bytes() == before
