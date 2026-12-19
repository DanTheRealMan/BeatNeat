"""The established header-only repairs still work through each caller.

This table also runs unchanged on the previous version. All five paths must agree on
which files can be fixed. Only manual repair can additionally remove a zero gap.
"""

from contextlib import closing
from functools import cache
from pathlib import Path

import pytest
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_v08xd_audio_repairs import HEADER_FINDING, _service, _store_audit
from tests.unit.automation.test_v0861_repair_on_apply import _candidate

from beatneat.audio import mpeg_header_repair as mhr
from beatneat.audio.media import inspect_media
from beatneat.automation import duplicate_copy_operations, duplicate_reaudit

_LYRICS = b"LYRICSBEGININD0000210LYR00012hello world!"
_LYRICS += f"{len(_LYRICS):06}".encode() + b"LYRICS200"
_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00"
_TAILS = {
    "lyrics": _LYRICS + fx.id3v1(),
    "zeros": bytes(64) + fx.id3v1(),
    "padding": bytes(512) + fx.id3v1(),
    "crlf": b"\r\n",
    "twice": fx.id3v1() * 2,
    "extended": b"TAG+" + bytes(223) + fx.id3v1(),
    "tag_at_end": fx.tag_bytes(),
}
_CUTS = [(40, 9), (89, 23), (184, 41)]
_INSERTIONS = [56, 203]
_JUNK = ["junk24", "junk40", "junk300", "short_xing", "healthy_xing", "healthy_lame"]


@cache
def _examples() -> dict[str, bytes]:
    audio = fx.vbr_frames(8)
    layout = mhr.read_layout(audio)
    assert layout is not None
    offsets = layout.frame_offsets
    cut = audio[offsets[40] :]
    tag = fx.tag_bytes()
    at = offsets[100]
    xing = fx.xing_frame(audio, frame_count=None, byte_count=None)
    examples = {
        **{name: tag + audio + tail for name, tail in _TAILS.items()},
        "borrow": tag + cut + fx.id3v1(),
        "untagged": cut,
        "leftover": tag + fx.lame_leftover_frame(audio) + cut + fx.id3v1(),
        "picture": tag + _JPEG + bytes(range(1, 250)) * 2 + audio + fx.id3v1(),
        "large_picture": tag + _JPEG + bytes(range(1, 250)) * 180 + audio + fx.id3v1(),
        "junk": tag + audio[:at] + b"junk!" + audio[at:] + fx.id3v1(),
        "gap": tag + audio[:at] + bytes(100) + audio[at:] + fx.id3v1(),
        "healthy_lyrics": tag + xing + audio + _LYRICS + fx.id3v1(),
        "healthy_borrow": tag + fx.xing_frame(cut, frame_count=None, byte_count=None) + cut,
    }
    for frame, skip in _CUTS:
        examples[f"live{frame}"] = tag + audio[offsets[frame] + skip :] + fx.id3v1()
    # A Xing header followed by LAME delay and padding fields. Include a byte
    # count written before the stray bytes, and another Xing header written after.
    lame = bytearray(417)
    lame[:4] = bytes((0xFF, 0xFB, 0x90, audio[3]))
    lame[36:44] = b"Xing" + (3).to_bytes(4)
    lame[44:52] = len(offsets).to_bytes(4) + (len(audio) + len(lame)).to_bytes(4)
    lame[52:61] = b"LAME3.100"
    lame[80:84] = lame[48:52]
    headers = {
        "short_xing": fx.xing_frame(audio, frame_count=0, byte_count=None),
        "healthy_xing": fx.xing_frame(
            audio, frame_count=None, byte_count=len(xing) + len(audio) + 5
        ),
        "healthy_lame": bytes(lame),
    }
    for frame in _INSERTIONS:
        at = offsets[frame]
        for kind in _JUNK:
            size = int(kind[4:]) if kind.startswith("junk") else 5
            junk = (bytes(range(1, 250)) * 2)[:size]
            body = audio[:at] + junk + audio[at:]
            examples[f"{kind}_{frame}"] = tag + headers.get(kind, b"") + body + fx.id3v1()
    return examples


@pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")
@pytest.mark.parametrize("flow", ["manual", "full_auto", "apply", "removal", "swap"])
@pytest.mark.parametrize(
    "case",
    [
        *_TAILS,
        "borrow",
        "untagged",
        "leftover",
        "picture",
        "large_picture",
        "junk",
        "gap",
        "healthy_lyrics",
        "healthy_borrow",
        *(f"live{frame}" for frame, _ in _CUTS),
        *(f"{kind}_{frame}" for frame in _INSERTIONS for kind in _JUNK),
    ],
)
def test_duration_header_compatibility(tmp_path: Path, flow: str, case: str) -> None:
    original = _examples()[case]
    song = fx.write(tmp_path / "Music" / "sample.mp3", original)
    needed = not case.startswith("healthy_")
    with closing(_service(tmp_path, duration_header_handling="repair")) as service:
        if flow == "apply":
            candidate = _candidate(service, song, "Synthetic title")
            if needed:
                _store_audit(service, song, HEADER_FINDING)
            plan = service.preview_review_apply(song, candidate)
            assert plan["writable"], plan.get("write_refusal")
            if needed:
                assert plan["repairs"]["steps"][0]["kind"] == "duration_header"
            assert song.read_bytes() == original
            applied = service.execute_review_apply(
                song,
                candidate,
                confirmation_id=plan["confirmation_id"],
                source_removal_confirmation_id=plan["source_removal_confirmation_id"],
            )
            assert len(applied.get("repairs", [])) == int(needed)
            assert inspect_media(Path(applied["target_path"])).metadata.title == "Synthetic title"
            return
        if flow == "full_auto":
            _store_audit(service, song, HEADER_FINDING)
            assert bool(service._full_auto_repair_duration_header_before_write(song)) == needed
        elif flow in {"removal", "swap"}:
            caller = duplicate_copy_operations if flow == "removal" else duplicate_reaudit
            (item,) = caller.repair_kept_copies(service, [str(song)])
            assert item["duration_header"] == ("repaired" if needed else "not_needed")
        else:
            args = {"paths": [str(song)]}
            preview = service.invoke("audio.repair_duration_header.preview", args)
            (item,) = preview["items"]
            if case == "gap" and item["status"] == "needs_choice":
                assert not preview["executable"]
                args["accept_uncertain_gaps"] = [str(song)]
                preview = service.invoke("audio.repair_duration_header.preview", args)
                (item,) = preview["items"]
            assert item["status"] == ("ready" if needed else "not_needed"), item.get("reason")
            if needed:
                result = service.invoke(
                    "audio.repair_duration_header.execute",
                    {**args, "confirmation_id": preview["confirmation_id"]},
                )
                assert result["repaired_count"] == 1, result["results"][0].get("message")
        current = song.read_bytes()
        assert (current != original) == needed
        if case in _TAILS:
            assert current.endswith(_TAILS[case])
        if case.startswith("junk") or (case == "gap" and flow != "manual"):
            assert current.endswith(original[mhr.id3v2_end(original) :])
