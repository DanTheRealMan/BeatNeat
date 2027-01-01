"""The M4A clock can end before the last decoded packet."""

from unittest.mock import Mock

import pytest

from beatneat.audio.lossless_codec import AudioStreamFacts, CompletedRun
from beatneat.audio.sound_engine import FfmpegSoundEngine
from beatneat.domain.sound_plan import SoundEngineError, SoundMeasure, SoundProof


def test_aac_length_and_recheck_stop_at_the_container_end(tmp_path):
    import hashlib

    source = tmp_path / "short.m4a"
    source.touch()
    codec = Mock()
    codec.probe.return_value = AudioStreamFacts("aac", "fltp", 8000, 1, None, 4.1, "mov,mp4,m4a")
    raw = bytes(32800 * 4) + b"x" * (992 * 4)

    reads = []

    def runner(command, *, on_stdout, **kwargs):
        reads.append(True)
        graph = command[command.index("-filter_complex") + 1]
        on_stdout(raw[: 32800 * 4] if "end_sample=32800" in graph else raw)
        return CompletedRun(0, "")

    engine = FfmpegSoundEngine(codec=codec, fingerprints=Mock(), runner=runner)
    engine._ffmpeg = lambda: "meter"
    assert engine.look(source).samples == 32800
    assert len(reads) == 1
    proof = SoundProof(
        "duration_and_fingerprint",
        32800,
        hashlib.sha256(raw[: 32800 * 4]).hexdigest(),
        SoundMeasure((), 0),
    )
    engine.recheck(source, proof)
    raw = raw + bytes(2000 * 4)
    with pytest.raises(SoundEngineError):
        engine.recheck(source, proof)


def test_whole_lossless_input_never_hides_extra_frames(tmp_path):
    from beatneat.audio.sound_filters import whole_file

    graph = whole_file(tmp_path / "untrimmed.flac", 500, 48000)
    assert "atrim" not in graph.text
