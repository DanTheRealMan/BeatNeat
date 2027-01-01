"""0.9.11: a copy whose sound was changed never beats a real one, and what a file's note says."""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.unit.domain.test_v099_lossy_made_copies import MODE_IDS, MODES, _copy, _kept

from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules
from beatneat.domain.sound_note import SoundNote, WorkshopSound, read_note

CHANGED = WorkshopSound("changes", ("Tone",), changed=True)
ENHANCED = WorkshopSound("adds", ("Enhance",), changed=True)


def changed(kind: str, sound: WorkshopSound = CHANGED, **facts: object) -> rules.CopyFacts:
    """In the shorter folder, which would win a tie."""

    return replace(_copy(kind, analysed=True, name="A"), sound=sound, **facts)  # type: ignore[arg-type]


@pytest.mark.parametrize(("quality", "classes"), MODES, ids=MODE_IDS)
@pytest.mark.parametrize("sound", [CHANGED, ENHANCED], ids=["changed", "enhanced"])
def test_a_changed_copy_never_beats_a_real_one(
    quality: aq.QualitySettings, classes: bool, sound: WorkshopSound
) -> None:
    real = _copy("cd", analysed=True)
    better = changed("hires", sound)
    ranked = rules.rank_copies([better, real], quality=quality, per_format_class=classes)
    assert _kept(ranked) == {real.path}
    assert ranked[0].decided_by == "origin"
    assert rules.unproven_replacement(real, better, quality=quality) is None

    low = _copy("mp3_128", analysed=True)
    high = changed("mp3_320", sound)
    ranked = rules.rank_copies([high, low], quality=quality, per_format_class=classes)
    assert _kept(ranked) == {low.path}
    for kept, removed in ((low, high), (high, low), (better, low), (better, real)):
        assert rules.unproven_replacement(kept, removed, quality=quality) == "sound_changed_copy"


@pytest.mark.parametrize(("quality", "classes"), MODES, ids=MODE_IDS)
def test_an_enhanced_copy_never_beats_its_own_original(
    quality: aq.QualitySettings, classes: bool
) -> None:
    source = replace(_copy("mp3_128", analysed=True), integrity="attention")
    made = changed(
        "flac_from_mp3_128",
        replace(ENHANCED, sources=(source.path,)),
        origin=aq.LossyOrigin("mp3", 128.0, sources=(source.path,)),
    )
    ranked = rules.rank_copies([made, source], quality=quality, per_format_class=classes)
    assert _kept(ranked) == {source.path}
    assert rules.unproven_replacement(source, made, quality=quality) is None
    assert rules.unproven_replacement(made, source, quality=quality) is not None


@pytest.mark.parametrize(("quality", "classes"), MODES, ids=MODE_IDS)
def test_a_lossy_file_made_from_a_lossy_one_counts_as_the_smaller(
    quality: aq.QualitySettings, classes: bool
) -> None:
    real = _copy("mp3_192", analysed=True)
    for own, source, wins in ((320, 128, True), (128, 320, True), (320, 256, False)):
        made = replace(
            _copy(f"mp3_{own}", analysed=True, name="A"),
            origin=aq.LossyOrigin("mp3", float(source), lossy_file=True),
        )
        ranked = rules.rank_copies([made, real], quality=quality, per_format_class=classes)
        assert _kept(ranked) == {real.path if wins else made.path}, (own, source)


def test_a_note_alone_never_sends_a_lossless_file_away_for_a_lossy_one() -> None:
    noted = replace(
        _copy("cd", analysed=True, name="A"),
        origin=aq.LossyOrigin("mp3", 128.0, from_note=True),
    )
    lossy, real = _copy("mp3_320", analysed=True), _copy("cd", analysed=True)
    for quality, _classes in MODES:
        assert rules.unproven_replacement(lossy, noted, quality=quality) == "kept_copy_lossy"
        assert rules.unproven_replacement(real, noted, quality=quality) is None
        assert rules.unproven_replacement(noted, lossy, quality=quality) is not None


def test_a_changed_album_goes_for_the_real_one() -> None:
    def album(name: str, sound: WorkshopSound | None) -> albums.AlbumFacts:
        copies = tuple(
            replace(_copy("cd", analysed=True), path=f"C:/M/{name}/{n}.flac", sound=sound)
            for n in range(1, 5)
        )
        unit = albums.AlbumUnit(
            unit_id=name,
            folder=f"C:/M/{name}",
            album="Harbour Lights",
            album_artist="The Lanterns",
            discs=((1, 4),),
            paths=tuple(copy.path for copy in copies),
            positions={albums.path_key(copy.path): (1, n) for n, copy in enumerate(copies, 1)},
        )
        return albums.AlbumFacts(unit, copies)

    for quality, _classes in MODES:
        ranking = albums.rank_albums([album("a", CHANGED), album("real", None)], quality=quality)
        assert ranking.order[0] == "real"


@pytest.mark.parametrize(
    "note",
    [
        SoundNote("changes", ("tone", "loudness"), "mp3", 320),
        SoundNote("keeps", (), "flac"),
        SoundNote("adds", ("something-new",), "opus", 96),
    ],
)
def test_a_note_reads_back(note: SoundNote) -> None:
    assert read_note(note.text()) == note


def test_other_texts_are_no_note_and_a_longer_way_forgets_nothing() -> None:
    assert [read_note(text) for text in (None, "", "great song", "x" * 500)] == [None] * 4
    first = SoundNote("adds", ("enhance",), "mp3", 128)
    later = SoundNote("changes", ("tone",), "flac").after(first)
    assert later == SoundNote("adds", ("enhance", "tone"), "mp3", 128)
    assert SoundNote("keeps", (), "mp3", 320).after(first).kbps == 128
    assert SoundNote("keeps", (), "mp3", 96).after(first).kbps == 96
    assert first.text() == "adds; enhance; from mp3 128 kbps"
