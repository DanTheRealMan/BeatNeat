"""Sidecar disc IDs need a complete TOC and a source track on the same disc."""

import wave
from pathlib import Path

import pytest

from beatneat.audio.cd_edition_toc import disc_id, verified_disc_toc
from beatneat.audio.synthetic_media import write_flac

_CUE = """PERFORMER "Sample Quartet"
TITLE "Winter Sessions"
FILE "01 Lantern.wav" WAVE
  TRACK 01 AUDIO
    INDEX 01 00:00:00
FILE "02 Snow.wav" WAVE
  TRACK 02 AUDIO
    INDEX 01 00:00:00
"""
_LOG = """Exact Audio Copy V1.8

TOC of the extracted CD

     Track |   Start  |  Length  | Start sector | End sector
    ---------------------------------------------------------
        1  |  0:00.00 |  0:04.00 |         0    |      299
        2  |  0:04.00 |  0:05.00 |       300    |      674

Track  1

     Filename 01 Lantern.wav
     Copy OK

Track  2

     Filename 02 Snow.wav
     Copy OK

No errors occurred
End of status report
"""


def _write_track(path: Path, seconds: int) -> None:
    with wave.open(str(path), "wb") as stream:
        stream.setparams((2, 2, 44_100, 0, "NONE", "not compressed"))
        stream.writeframes(b"\0" * seconds * 44_100 * 4)


@pytest.fixture
def disc(tmp_path: Path) -> Path:
    source = tmp_path / "01 Lantern.wav"
    _write_track(source, 4)
    _write_track(tmp_path / "02 Snow.wav", 5)
    return source


def test_musicbrainz_published_disc_id_vector() -> None:
    assert disc_id((0, 15_213, 32_164, 46_442, 63_264, 80_339), 95_312) == (
        "49HHV7Eb8UKF3aQiNmu1GR8vKTY-"
    )


@pytest.mark.parametrize(("suffix", "content"), [("cue", _CUE), ("log", _LOG)])
def test_complete_toc_is_bound_to_exact_track_and_physical_leadout(
    disc: Path, suffix: str, content: str
) -> None:
    sidecar = disc.with_name(f"Winter Sessions.{suffix}")
    sidecar.write_text(content, encoding="utf-8")

    proof = verified_disc_toc(disc)
    assert proof is not None
    assert (proof.disc_id, proof.position) == (disc_id((0, 300), 675), 1)
    assert proof.is_current()
    sidecar.write_text(content + "\n", encoding="utf-8")
    assert not proof.is_current()


@pytest.mark.parametrize(
    "cue",
    [
        _CUE.replace("02 Snow.wav", "../02 Snow.wav"),
        _CUE.replace("02 Snow.wav", "M:\\Examples\\02 Snow.wav"),
        _CUE.replace("02 Snow.wav", "02 Snow.wav:stream"),
        _CUE.replace("02 Snow.wav", "01 Lantern.wav"),
        _CUE.replace("TRACK 02 AUDIO", "TRACK 02 MODE1/2352"),
        _CUE.replace("TRACK 02 AUDIO", "TRACK 03 AUDIO"),
        _CUE.replace("  TRACK 02 AUDIO", "  TRACK 02 AUDIO\n    PREGAP 00:02:00"),
    ],
)
def test_cue_paths_and_ambiguous_boundaries_are_rejected(disc: Path, cue: str) -> None:
    disc.with_name("Disc.cue").write_text(cue, encoding="utf-8")
    assert verified_disc_toc(disc) is None


@pytest.mark.parametrize(
    "log",
    [
        _LOG.replace("|      674", "|      675"),
        _LOG.replace("0:05.00 |       300    |      674", "0:06.00 |       300    |      749"),
        _LOG.replace("Filename 01 Lantern.wav", "Filename M:\\Elsewhere\\01 Lantern.wav"),
        _LOG.replace("Filename 02 Snow.wav", "Filename missing.wav"),
        _LOG.replace("Copy OK", "Copy aborted"),
    ],
)
def test_log_needs_matching_rows_and_independent_track_lengths(disc: Path, log: str) -> None:
    disc.with_name("Disc.log").write_text(log, encoding="utf-8")
    assert verified_disc_toc(disc) is None


def test_a_truncated_last_track_cannot_establish_cue_leadout(disc: Path) -> None:
    disc.with_name("Disc.cue").write_text(_CUE, encoding="utf-8")
    last = disc.with_name("02 Snow.wav")
    last.write_bytes(last.read_bytes()[:-4])
    assert verified_disc_toc(disc) is None


def test_competing_valid_sidecars_with_different_tocs_are_withheld(disc: Path) -> None:
    disc.with_name("First.cue").write_text(_CUE, encoding="utf-8")
    _write_track(disc.with_name("03 Extra.wav"), 6)
    disc.with_name("Second.cue").write_text(
        _CUE.replace("02 Snow.wav", "03 Extra.wav"), encoding="utf-8"
    )
    assert verified_disc_toc(disc) is None


def test_two_names_for_one_audio_file_cannot_prove_two_track_boundaries(disc: Path) -> None:
    disc.with_name("Disc.cue").write_text(_CUE, encoding="utf-8")
    alias = disc.with_name("02 Snow.wav")
    alias.unlink()
    alias.hardlink_to(disc)
    assert verified_disc_toc(disc) is None


def test_flac_cd_track_must_end_at_the_declared_sector(tmp_path: Path) -> None:
    source = write_flac(tmp_path / "01 Lantern.flac", sample_rate=44_100, channels=2, seconds=4)
    other = write_flac(tmp_path / "02 Snow.flac", sample_rate=44_100, channels=2, seconds=5)
    source.with_name("Disc.cue").write_text(_CUE.replace(".wav", ".flac"), encoding="utf-8")
    proof = verified_disc_toc(source)
    assert proof is not None and proof.disc_id == disc_id((0, 300), 675)
    other.write_bytes(other.read_bytes()[:-4])
    assert not proof.is_current()
    assert verified_disc_toc(source) is None
