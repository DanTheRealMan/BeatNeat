"""0.8.1 (unreleased): review.damaged_sources.list offers the RIFF-wrapped MP3 remux.

A damaged source whose bytes are an MPEG stream in a RIFF/WAVE container under an .mp3 name
(for example "Scorpians - Rock You Like A Hurricane.mp3") gets ``repair`` naming
``library.riff_wrapped_mp3.preview`` under ``riff_wrapped_mp3_repair`` = ``offer``; a real PCM
WAV under .mp3 ("A Whiter Shade of Pale") does not.
"""

from __future__ import annotations

from pathlib import Path

from tests.unit.audio import riff_fixtures as rf
from tests.unit.automation.test_v0801_riff_wrapped_mp3 import SONG, _production_file, _service


def _damaged(tmp_path: Path, **settings: str) -> dict[str, object]:
    music = tmp_path / "Music"
    song = _production_file(music / "Scorpions", rf.synthetic_frames(40))
    pcm = music / "Zappa" / "03 A Whiter Shade of Pale.mp3"
    pcm.parent.mkdir(parents=True)
    # A readable PCM WAV is only a name mismatch. Damage the format chunk so
    # the non-MP3 control still reaches the damaged-source repair decision.
    pcm.write_bytes(rf.pcm_wav().replace(b"fmt ", b"JUNK", 1))
    service = _service(tmp_path, [song], **settings)
    try:
        service.integrity_audit([pcm])
        return service.invoke("review.damaged_sources.list", {})
    finally:
        service.close()


def test_the_riff_wrapped_mp3_is_offered_the_remux(tmp_path: Path) -> None:
    listed = _damaged(tmp_path)
    items = {Path(str(item["path"])).name: item for item in listed["items"]}  # type: ignore[union-attr]

    assert items[SONG]["repair"]["operation"] == "library.riff_wrapped_mp3.preview"
    assert items[SONG]["riff_wrapped_mp3"] is True
    assert "repair" not in items["03 A Whiter Shade of Pale.mp3"]
    summary = listed["riff_wrapped_mp3"]
    assert summary["count"] == 1  # type: ignore[index]
    assert listed["settings"]["riff_wrapped_mp3_repair"] == "offer"  # type: ignore[index]


def test_off_offers_nothing(tmp_path: Path) -> None:
    listed = _damaged(tmp_path, riff_wrapped_mp3_repair="off")

    assert all("repair" not in item for item in listed["items"])  # type: ignore[union-attr]
    assert listed["riff_wrapped_mp3"]["count"] == 0  # type: ignore[index]
