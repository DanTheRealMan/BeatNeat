"""An approved solo song can still take a separate list when a guest is credited later."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_sort_name_plan import ACT, ARTIST, GUEST, SORT
from tests.unit.automation.test_song_artists_history import research_duet
from tests.unit.automation.test_sort_names_apply import _confirm, _preview

from beatneat.application import uat_seed
from beatneat.audio.song_artists import read_song_artists
from beatneat.automation.service import AutomationService
from beatneat.providers.musicbrainz import MusicBrainzArtistIdentity


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("fmt", ["mp3", "mp2"])
def test_solo_apply_then_a_new_guest(tmp_path, monkeypatch, enabled, fmt):
    writer = uat_seed._SYNTHETIC_WRITERS[fmt]

    def write(path):
        writer(path)
        tags = ID3(path, translate=False)
        tags["TPE1"].text = tags["TPE2"].text = [ARTIST]
        tags.save(path, v2_version=4)

    previous = uat_seed._SyntheticMusicBrainz.recording
    act = MusicBrainzArtistIdentity(ACT, ARTIST, ARTIST, SORT)
    guest = MusicBrainzArtistIdentity(GUEST, "Guest Act", "Guest Act", "Act, Guest")
    duet_credit = False

    def recording(self, *args, **kwargs):
        song = previous(self, *args, **kwargs)
        album = replace(song.releases[0], artist_credit=ARTIST, artist_identities=(act,))
        return replace(
            song,
            releases=(album,),
            artist_credit=f"{ARTIST} feat. Guest Act" if duet_credit else ARTIST,
            artist_identities=(act, guest) if duet_credit else (act,),
        )

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, fmt, write)
    monkeypatch.setattr(uat_seed._SyntheticMusicBrainz, "recording", recording)
    seed = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-solo", media_format=fmt)
    path = seed.source_path
    original = path.read_bytes()
    tags = ID3(path, translate=False)
    assert tags.version[1] == 4 and "TMOO" not in tags and "TXXX:ARTISTS" not in tags
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"featured_artist_policy": "include_featured", "fill_missing_song_artists": enabled}
        )
        service.approve(path, seed.candidate_id)
        preview = _preview(service, seed)
        assert preview["writable"] and path.read_bytes() == original
        result = _confirm(service, seed, preview)
        solo = Path(result["target_path"])
        before_guest = solo.read_bytes()
        tags = ID3(solo, translate=False)
        assert tags.version[1] == (4 if enabled else 3)
        assert tags["TPE1"].text == [ARTIST] and "TXXX:ARTISTS" not in tags
        if not enabled:
            service.undo_review_apply(result["operation_id"])
            assert path.read_bytes() == original
            return

        duet_credit = True
        proposal = research_duet(service, solo, monkeypatch, reverse=False)
        service.approve(solo, proposal.candidate_id)
        duet = _confirm(service, proposal, _preview(service, proposal))
        after = Path(duet["target_path"])
        artists = read_song_artists(after)
        assert artists.names == (ARTIST, "Guest Act")
        assert artists.artist_ids == (ACT, GUEST)
        assert ID3(after, translate=False).version[1] == 4
        service.undo_review_apply(duet["operation_id"])
        assert solo.read_bytes() == before_guest
