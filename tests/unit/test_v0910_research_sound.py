"""The two research examples cannot get a recording from the mock fingerprint index."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts.trial import answers, demo_database, demo_library, servers, workshop

from beatneat.audio.fingerprint import ChromaprintAdapter


def test_research_tunes_are_distinct_from_the_seeded_songs() -> None:
    tunes = {
        demo_library.tune(song.sound)
        for song in workshop.ALL_FILES
        if song.known and song.note != "research"
    }
    for song in workshop.ALL_FILES:
        if song.note == "research":
            assert demo_library.tune(song.sound) not in tunes


def test_a_fingerprint_collision_stops_the_seed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ChromaprintAdapter, "fingerprint", lambda *_: SimpleNamespace(fingerprint="collision")
    )
    folder = servers.folder_of(tmp_path)
    folder.mkdir()
    fake = SimpleNamespace(data=tmp_path, path=lambda song: tmp_path / song.name, progress=print)
    with pytest.raises(ValueError, match="research"):
        demo_database.Seeder.fingerprint(fake, index=False)
    assert not (folder / answers.FINGERPRINTS).exists()
