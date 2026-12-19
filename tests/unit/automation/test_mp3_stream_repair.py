"""Manual repairs of complete synthetic streams, including real libmp3lame audio."""

import asyncio
import io
import json
import subprocess
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import APIC, ID3, TIT2, TXXX
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_v08xd_audio_repairs import HEADER_FINDING, _service, _store_audit
from tests.unit.automation.test_v0861_repair_on_apply import _candidate

from beatneat.application.activity_feed import read_activity
from beatneat.audio import decoded_audio
from beatneat.audio import mpeg_header_repair as mhr
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.api import create_api_app
from beatneat.automation.duplicate_repairs import repair_kept_copies
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _FullAutoExpectedOutcome
from beatneat.cli import main
from beatneat.config import AppPaths

needs_lame = pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")


def _tag() -> bytes:
    tag = ID3()
    tag.add(TIT2(encoding=3, text=["Nebula Puddles"]))
    tag.add(TXXX(encoding=3, desc="private annotation", text=["keep"]))
    tag.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=fx.cover()))
    file = io.BytesIO()
    tag.save(file, v2_version=3)
    return file.getvalue()


def _bad_vbri(frames: bytes) -> bytes:
    layout = mhr.read_layout(frames)
    assert layout is not None
    frame = bytearray(fx.vbri_stream(table_width=5)[:417])
    frame[46:50] = (len(frame) + len(frames)).to_bytes(4, "big")
    frame[50:54] = layout.frame_count.to_bytes(4, "big")
    return bytes(frame)


@needs_lame
@pytest.mark.parametrize("same_size", [False, True])
def test_missing_start_and_zeros_over_audio_never_enter_a_default_batch(
    tmp_path: Path, same_size: bool
) -> None:
    frames = fx._encoded_frames(60, ("-b:a", "128k", "-reservoir", "0"))
    layout = mhr.read_layout(frames)
    assert layout is not None
    offsets = layout.frame_offsets
    tag = fx.tag_bytes(tlen=str(round(layout.seconds * 1000)))
    start = tag + frames[offsets[1199] : offsets[1199] + 96] + frames[offsets[1200] :]
    gap = (
        tag
        + frames[: offsets[1000]]
        + bytes(offsets[1037] - offsets[1000] if same_size else 122)
        + frames[offsets[1037] :]
    )
    lead = fx.write(tmp_path / "Music" / "start.mp3", start)
    hole = fx.write(tmp_path / "Music" / "hole.mp3", gap)
    with closing(_service(tmp_path)) as service:
        args = {"paths": [str(lead), str(hole)]}
        preview = service.invoke("audio.repair_duration_header.preview", args)
        by_path = {item["path"]: item for item in preview["items"]}
        assert not preview["executable"]
        assert by_path[str(lead)]["reason"] == "audio_missing"
        assert "31.3 s" in " ".join(by_path[str(lead)]["messages"])
        assert by_path[str(hole)]["reason"] == "audio_missing"
        assert "0.97 s" in " ".join(by_path[str(hole)]["messages"])
        chosen = {**args, "accept_uncertain_gaps": [str(hole)]}
        with pytest.raises(ValueError, match="gaps have changed"):
            service.invoke("audio.repair_duration_header.preview", chosen)
        assert lead.read_bytes() == start
        assert hole.read_bytes() == gap


@needs_lame
@pytest.mark.allow_loopback
def test_uncertain_gap_choice_is_identical_across_transports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    frames = fx.cbr_frames()
    layout = mhr.read_layout(frames)
    assert layout is not None
    at = layout.frame_offsets[50]
    original = _tag() + frames[:at] + bytes(100) + frames[at:]
    song = fx.write(tmp_path / "Music" / "Echo.mp3", original)
    args = {"paths": [str(song)], "accept_uncertain_gaps": [str(song)]}
    with closing(_service(tmp_path)) as service:
        direct = service.invoke("audio.repair_duration_header.preview", args)
        assert direct["executable"]
        confirmed = {**args, "confirmation_id": direct["confirmation_id"]}
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            headers = {"Authorization": "Bearer test-token"}
            endpoint = "/v1/audio/repair-duration-header/"
            http = client.post(endpoint + "preview", json=args, headers=headers)
            assert http.status_code == 200, http.text
            done = client.post(endpoint + "execute", json=confirmed, headers=headers)
            assert done.status_code == 200 and done.json()["repaired_count"] == 1
        assert service.undo_lossless_repairs(run_id=done.json()["run_id"])["undone_count"] == 1

        async def typed() -> dict[str, Any]:
            async with Client(create_mcp_server(service)) as client:
                name = "audio_repair_duration_header_"
                result = await client.call_tool(name + "preview", args)
                assert result.is_error is False
                preview = dict(result.structured_content or {})
                executed = await client.call_tool(
                    name + "execute", {**args, "confirmation_id": preview["confirmation_id"]}
                )
                assert executed.is_error is False
                repaired = dict(executed.structured_content or {})
                assert repaired["repaired_count"] == 1
                service.undo_lossless_repairs(run_id=repaired["run_id"])
                return preview

        mcp = asyncio.run(typed())
    assert song.read_bytes() == original
    app = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: app))
    assert (
        main(
            [
                "automation",
                "call",
                "audio.repair_duration_header.preview",
                "--input",
                json.dumps(args),
            ]
        )
        == 0
    )
    cli = json.loads(capsys.readouterr().out)
    for transport in (http.json(), mcp, cli):
        assert transport["items"][0]["plan"] == direct["items"][0]["plan"]
        assert transport["ready_count"] == 1


@needs_lame
@pytest.mark.parametrize("kind", ["Xing", "Info"])
def test_unusable_vbri_requires_manual_confirmation_and_exact_undo(
    tmp_path: Path, kind: str
) -> None:
    frames = fx.vbr_frames() if kind == "Xing" else fx.cbr_frames()
    tag, trailer = _tag(), b"TAG" + bytes(125)
    original = tag + _bad_vbri(frames) + frames + trailer
    song = fx.write(tmp_path / "Music" / "test.mp3", original)
    before, errors = fx.decode(song)
    assert before and not errors
    service = _service(tmp_path)
    try:
        preview = service.invoke("audio.repair_duration_header.preview", {"paths": [str(song)]})
        (item,) = preview["items"]
        assert item["status"] == "ready", item
        assert item["plan"]["header"] == kind
        assert item["plan"]["action"] == "replaced"
        assert item["plan"]["manual_repair"] == "replace_vbri"
        assert not preview["media_changed"]
        assert service.preview_duration_header_repair([song])["items"][0]["reason"] == "vbri_layout"
        assert service._audio_repairs().repair_duration_header_before_write(song)["status"] == (
            "refused"
        )
        assert repair_kept_copies(service, [str(song)])[0]["duration_header"] == "refused"
        with pytest.raises(ValueError, match="confirmation"):
            service.execute_duration_header_repair(
                [song], confirmation_id=preview["confirmation_id"]
            )
        assert song.read_bytes() == original
        result = service.invoke(
            "audio.repair_duration_header.execute",
            {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]},
        )
        (outcome,) = result["results"]
        assert outcome["state"] == "REPAIRED", outcome
        assert outcome["details"]["pcm_identical"]
        assert Path(outcome["recovery_path"]).read_bytes() == original
        assert song.read_bytes().startswith(tag)
        assert song.read_bytes().endswith(frames + trailer)
        assert fx.decode(song) == (before, 0)
        assert service.preview_duration_header_repair([song])["items"][0]["status"] == "not_needed"
        undo = service.undo_lossless_repairs(run_id=result["run_id"])
        assert undo["results"][0]["state"] == "UNDONE"
        assert song.read_bytes() == original
    finally:
        service.close()


@needs_lame
@pytest.mark.parametrize("flow", ["apply", "full_auto"])
def test_automatic_writes_still_refuse_a_bad_vbri_and_suggest_manual_repair(
    tmp_path: Path, flow: str
) -> None:
    frames = fx.cbr_frames()
    original = _tag() + _bad_vbri(frames) + frames
    song = fx.write(tmp_path / "Music" / "test.mp3", original)
    with closing(_service(tmp_path)) as service:
        candidate = _candidate(service, song, "A Clockwork Cloud")
        _store_audit(service, song, HEADER_FINDING)
        if flow == "apply":
            preview = service.preview_review_apply(song, candidate)
            assert not preview["writable"]
            assert preview["write_refusal"]["reason"] == "damaged_source"
            message = preview["write_refusal"]["message"]
        else:
            with pytest.raises(_FullAutoExpectedOutcome) as refused:
                service._full_auto_repair_duration_header_before_write(song)
            assert refused.value.outcome == "source_recovery_required"
            message = refused.value.message
        assert "Repair duration header" in message
        assert "VBRI" in message
        assert "vbri_layout" not in message
        assert song.read_bytes() == original


@needs_lame
@pytest.mark.parametrize(
    ("kind", "prefix", "tagged"),
    [
        ("cut_short", b"", True),  # first part of a real audio frame
        ("invalid_header", b"\xff\xfb\xfc\x04" + bytes(413), False),
        ("other_rate", b"\xff\xfb\x94\x04" + bytes(380), True),
        ("other_layer", mpeg_frames(layer=2, frames=1), False),
    ],
    ids=["cut_short", "invalid", "rate", "layer"],
)
def test_proven_unplayed_leading_frame_is_listed_and_removed_only_on_confirmation(
    tmp_path: Path, kind: str, prefix: bytes, tagged: bool
) -> None:
    frames = fx.cbr_frames()
    prefix = prefix or frames[:96]
    tag = _tag() if tagged else b""
    trailer = b"TAG" + bytes(125)
    original = tag + prefix + frames + trailer
    song = fx.write(tmp_path / "Music" / "song.mp3", original)
    before, errors = fx.decode(song)
    assert before and not errors
    with closing(_service(tmp_path)) as service:
        legacy = service.preview_duration_header_repair([song])
        assert not legacy["executable"]
        preview = service.preview_duration_header_repair([song], manual=True)
        (item,) = preview["items"]
        assert item["status"] == "ready", item
        assert item["plan"]["manual_repair"] == "drop_leading_frame"
        assert item["plan"]["dropped_leading_bytes"] == len(prefix)
        hit = item["plan"]["damage"][0]
        assert (hit["kind"], hit["offset"], hit["bytes"]) == (kind, len(tag), len(prefix))
        assert hit["start_seconds"] == 0 and hit["duration_seconds"] > 0
        assert "0:00" in hit["message"] and "ms" in hit["message"]
        assert song.read_bytes() == original
        result = service.execute_duration_header_repair(
            [song], confirmation_id=preview["confirmation_id"], manual=True
        )
        (outcome,) = result["results"]
        assert outcome["state"] == "REPAIRED", outcome
        assert outcome["details"]["plan"]["damage"] == [hit]
        assert Path(outcome["recovery_path"]).read_bytes() == original
        assert song.read_bytes().startswith(tag)
        assert song.read_bytes().endswith(frames + trailer)
        assert fx.decode(song) == (before, 0)
        assert service.undo_lossless_repairs(run_id=result["run_id"])["undone_count"] == 1
        assert song.read_bytes() == original


@needs_lame
@pytest.mark.parametrize("issue", ["source_longer", "different_samples", "decoder_error"])
def test_leading_frame_preview_requires_proof_it_was_unplayed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, issue: str
) -> None:
    frames = fx.cbr_frames()
    original = _tag() + frames[:96] + frames
    song = fx.write(tmp_path / "Music" / "song.mp3", original)
    decode = decoded_audio.decode_audio

    def simulate(path: Path, **kwargs: Any) -> decoded_audio.DecodedAudio:
        result = decode(path, **kwargs)
        if kwargs.get("skip_initial_bytes"):
            return result
        if issue == "source_longer":
            return replace(result, byte_count=result.byte_count + 1_152 * 8)
        if issue == "different_samples":
            return replace(result, sha256="0" * 64)
        return replace(result, error_lines=1)

    with closing(_service(tmp_path)) as service:
        monkeypatch.setattr(decoded_audio, "decode_audio", simulate)
        preview = service.preview_duration_header_repair([song], manual=True)
        assert not preview["executable"] and preview["confirmation_id"] is None
        assert preview["items"][0]["reason"] == "leading_audio_unverified"
        assert song.read_bytes() == original


@needs_lame
@pytest.mark.parametrize("header", ["missing", "malformed_vbri", "earlier_xing"])
def test_gap_and_header_are_repaired_together_only_by_hand(tmp_path: Path, header: str) -> None:
    audio = fx.vbr_frames(8)
    layout = mhr.read_layout(audio)
    assert layout is not None
    at = layout.frame_offsets[100]
    body = audio[:at] + bytes(100) + audio[at:]
    frame = {
        "missing": b"",
        "malformed_vbri": _bad_vbri(audio),
        "earlier_xing": fx.xing_frame(body, frame_count=None, byte_count=None),
    }[header]
    tag, trailer = _tag(), fx.id3v1()
    original = tag + frame + body + trailer
    song = fx.write(tmp_path / "Music" / "test.mp3", original)
    before = fx.decode(song)
    with closing(_service(tmp_path)) as service:
        (legacy,) = service.preview_duration_header_repair([song])["items"]
        options = {}
        preview = service.preview_duration_header_repair([song], manual=True)
        if header != "malformed_vbri":
            assert legacy["status"] == ("ready" if header == "missing" else "not_needed")
            if header == "missing":
                assert not legacy["plan"].get("manual_repair")
            assert preview["items"][0]["status"] == "needs_choice"
            options["accept_uncertain_gaps"] = [song]
            preview = service.preview_duration_header_repair([song], manual=True, **options)
            with pytest.raises(ValueError, match="confirmation"):
                service.execute_duration_header_repair(
                    [song], confirmation_id=preview["confirmation_id"]
                )
        else:
            assert legacy["status"] == "refused"
        (item,) = preview["items"]
        assert item["status"] == "ready", item.get("reason")
        assert item["plan"]["manual_repair"] == "remove_zero_gaps"
        assert item["plan"]["header"] == "Xing"
        assert item["plan"]["action"] == ("inserted" if header == "missing" else "replaced")
        result = service.execute_duration_header_repair(
            [song], manual=True, confirmation_id=preview["confirmation_id"], **options
        )
        assert result["repaired_count"] == 1
        data = song.read_bytes()
        after = mhr.read_layout(data)
        assert after is not None and after.vbr and not after.damage
        assert after.vbr.byte_count == after.stream_bytes
        assert (
            data == tag + fx.xing_frame(audio, frame_count=None, byte_count=None) + audio + trailer
        )
        assert fx.decode(song) == before
        assert (
            service.preview_duration_header_repair([song], manual=True)["items"][0]["status"]
            == "not_needed"
        )
        assert service.undo_lossless_repairs(run_id=result["run_id"])["undone_count"] == 1
        assert song.read_bytes() == original


@needs_lame
@pytest.mark.parametrize("long_tag", [True, False])
def test_zeroed_start_is_never_dropped_by_an_automatic_repair(
    tmp_path: Path, long_tag: bool
) -> None:
    frames = fx._encoded_frames(60, ("-q:a", "2", "-reservoir", "0"))
    layout = mhr.read_layout(frames)
    assert layout is not None
    tag = fx.tag_bytes(tlen=str(round(layout.seconds * 1000))) if long_tag else _tag()
    size = layout.frame_offsets[200]
    original = tag + bytes(size) + frames[size:] + fx.id3v1()
    song = fx.write(tmp_path / "Music" / "start.mp3", original)
    with closing(_service(tmp_path, duration_header_handling="repair")) as service:
        (outcome,) = repair_kept_copies(service, [str(song)])
        assert outcome["duration_header"] == "refused"
        assert song.read_bytes() == original
        preview = service.preview_duration_header_repair([song], manual=True)
        (item,) = preview["items"]
        assert not preview["executable"]
        if long_tag:
            assert item["reason"] == "audio_missing"
            assert "5.2 s" in " ".join(item["messages"])
            return
        assert item["status"] == "needs_choice"
        options = {"manual": True, "accept_uncertain_gaps": [song]}
        checked = service.preview_duration_header_repair([song], **options)
        plan = checked["items"][0]["plan"]
        assert plan["dropped_leading_bytes"] == size and plan["damage"][0]["bytes"] == size
        result = service.execute_duration_header_repair(
            [song], **options, confirmation_id=checked["confirmation_id"]
        )
        assert result["repaired_count"] == 1
        assert song.read_bytes().startswith(tag) and song.read_bytes().endswith(
            frames[size:] + fx.id3v1()
        )
        (activity,) = [
            row
            for row in read_activity(service.session_factory).entries
            if row.source == "lossless_audio_repair"
        ]
        assert "between" not in activity.title and f"{size:,} bytes" in activity.detail
        assert service.undo_lossless_repairs(run_id=result["run_id"])["undone_count"] == 1
        assert song.read_bytes() == original


@needs_lame
@pytest.mark.parametrize("live", [False, True])
def test_a_gap_in_a_live_cut_or_before_a_trailing_tag_has_a_specific_reason(
    tmp_path: Path, live: bool
) -> None:
    audio = fx.vbr_frames(8)
    layout = mhr.read_layout(audio)
    assert layout is not None
    start, at = layout.frame_offsets[40] if live else 0, layout.frame_offsets[100]
    tail = b"" if live else b"LYRICSBEGININD0000210LYR00012hello world!000041LYRICS200"
    original = _tag() + audio[start:at] + bytes(100) + audio[at:] + tail + fx.id3v1()
    song = fx.write(tmp_path / "Music" / "gaps.mp3", original)
    with closing(_service(tmp_path)) as service:
        (item,) = service.preview_duration_header_repair([song], manual=True)["items"]
        assert item["status"] == "refused"
        assert item["reason"] == ("gap_borrowed_start" if live else "gap_trailing_data")
        detail = " ".join(item["messages"])
        assert ("before the start" if live else "after the last frame") in detail
        assert "Replace this file" not in detail
        (automatic,) = service.preview_duration_header_repair([song])["items"]
        assert automatic["status"] == "ready" and not automatic["plan"].get("manual_repair")


@needs_lame
@pytest.mark.parametrize("missing", [38, 400])
def test_automatic_header_does_not_authorize_removing_overwritten_audio(
    tmp_path: Path, missing: int
) -> None:
    frames = fx._encoded_frames(60, ("-q:a", "2", "-reservoir", "0"))
    layout = mhr.read_layout(frames)
    assert layout is not None
    start, end = layout.frame_offsets[900], layout.frame_offsets[900 + missing]
    body = frames[:start] + bytes(end - start) + frames[end:]
    song = fx.write(tmp_path / "Music" / "gap.mp3", _tag() + body + fx.id3v1())
    with closing(_service(tmp_path, duration_header_handling="repair")) as service:
        args = {"paths": [str(song)]}
        preview = "audio.repair_duration_header.preview"
        assert service.invoke(preview, args)["items"][0]["status"] == "needs_choice"
        (repair,) = repair_kept_copies(service, [str(song)])
        assert repair["duration_header"] == "repaired"
        assert song.read_bytes().endswith(body + fx.id3v1())
        previewed = service.invoke(preview, args)
        assert not previewed["executable"] and previewed["confirmation_id"] is None
        (item,) = previewed["items"]
        assert item["status"] == "needs_choice" and item["plan"]["length_evidence"] == "unknown"
        assert "May be missing audio" in " ".join(item["messages"])


@needs_lame
def test_no_length_needs_an_explicit_file_choice_and_fresh_confirmation(tmp_path: Path) -> None:
    frames = fx.cbr_frames()
    layout = mhr.read_layout(frames)
    assert layout is not None
    offset = layout.frame_offsets[30]
    original = _tag() + frames[:offset] + bytes(1_600) + frames[offset:]
    song, other = (fx.write(tmp_path / "Music" / name, original) for name in ("A.mp3", "B.mp3"))
    before = fx.decode(song)
    with closing(_service(tmp_path)) as service:
        preview_op = "audio.repair_duration_header.preview"
        execute_op = "audio.repair_duration_header.execute"
        args = {"paths": [str(song), str(other)]}
        preview = service.invoke(preview_op, args)
        assert not preview["executable"] and preview["confirmation_id"] is None
        first = preview["items"][0]
        assert first["status"] == "needs_choice"
        assert "May be missing audio" in " ".join(first["messages"])
        assert first["plan"]["damage"][0]["duration_seconds"] == pytest.approx(0.1, abs=0.001)
        with pytest.raises(ValueError, match="selected"):
            service.invoke(preview_op, {**args, "accept_uncertain_gaps": [str(tmp_path / "X.mp3")]})
        chosen = {**args, "accept_uncertain_gaps": [str(song)]}
        selected = service.invoke(preview_op, chosen)
        assert selected["ready_count"] == 1
        assert selected["items"][1]["status"] == "needs_choice"
        confirm = {"confirmation_id": selected["confirmation_id"]}
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke(execute_op, {**args, **confirm})
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke(execute_op, {**args, **confirm, "accept_uncertain_gaps": [str(other)]})
        assert song.read_bytes() == other.read_bytes() == original
        result = service.invoke(execute_op, {**chosen, **confirm})
        (outcome,) = result["results"]
        assert outcome["state"] == "REPAIRED", outcome
        assert song.read_bytes() == _tag() + frames and other.read_bytes() == original
        assert fx.decode(song) == before
        journal = service.lossless_repairs_journal(run_id=result["run_id"])
        (entry,) = journal["entries"]
        (gap,) = entry["started"]["plan"]["damage"]
        assert gap["offset"] == len(_tag()) + offset and gap["bytes"] == 1_600
        (activity,) = [
            row
            for row in read_activity(service.session_factory).entries
            if row.source == "lossless_audio_repair"
        ]
        assert "zero bytes" in activity.title
        assert ". May be missing audio." in activity.detail and gap["message"] in activity.detail
        assert gap["message"] in activity.tracks[0].detail
        assert service.undo_lossless_repairs(run_id=result["run_id"])["undone_count"] == 1
        assert song.read_bytes() == original


@needs_lame
@pytest.mark.parametrize("kind", ["manual", "automatic", "vbri", "vbri_without_frame_count"])
def test_header_repair_keeps_a_long_tag_and_warns_what_plays(tmp_path: Path, kind: str) -> None:
    audio = fx.vbr_frames(8)
    vbri = kind.startswith("vbri")
    tag = fx.tag_bytes(tlen="60029")
    header = _bad_vbri(audio) if vbri else b"stray"
    if kind == "vbri_without_frame_count":
        header = header[:50] + bytes(4) + header[54:]
    original = tag + header + audio + fx.id3v1()
    song = fx.write(tmp_path / "Music" / "sample.mp3", original)
    with closing(_service(tmp_path, duration_header_handling="repair")) as service:
        if kind == "automatic":
            (result,) = repair_kept_copies(service, [str(song)])
            assert result["duration_header"] == "repaired"
        else:
            args = {"paths": [str(song)]}
            preview = service.invoke("audio.repair_duration_header.preview", args)
            (item,) = preview["items"]
            warning = item["plan"]["tlen_warning"]
            assert "May be missing audio" in warning and "60,029 ms" in warning
            assert f"{round(len(fx.decode(song)[0]) / 8 / 44.1):,} ms" in warning
            if vbri:
                assert item["status"] == "needs_choice" and not preview["executable"]
                args["accept_uncertain_gaps"] = [str(song)]
                preview = service.invoke("audio.repair_duration_header.preview", args)
            assert preview["executable"]
            done = service.invoke(
                "audio.repair_duration_header.execute",
                {**args, "confirmation_id": preview["confirmation_id"]},
            )
            assert done["repaired_count"] == 1
        assert song.read_bytes().startswith(tag)
        assert song.read_bytes().endswith(audio + fx.id3v1())
        (again,) = service.preview_duration_header_repair([song], manual=True)["items"]
        assert again["status"] == "not_needed"
        assert "May be missing audio" in " ".join(again["messages"])
        assert again["reason"] == "long_length_tag_kept"


@needs_lame
@pytest.mark.parametrize("tlen", ["5", "60029"])
def test_stage_refuses_a_length_tag_change_not_shown_in_the_plan(tmp_path: Path, tlen: str) -> None:
    from beatneat.automation.audio_repair_operations import StageError

    song = fx.write(tmp_path / "Music" / "sample.mp3", fx.tag_bytes(tlen=tlen) + fx.vbr_frames())
    original = song.read_bytes()
    staged = tmp_path / "stage.mp3"
    with closing(_service(tmp_path)) as service:
        (item,) = service.preview_duration_header_repair([song], manual=True)["items"]
        assert item["status"] == "ready"
        item["plan"]["tlen_after_ms"] += 1
        with pytest.raises(StageError, match="preview"):
            service._audio_repairs()._stage_duration_header(song, staged, item)
        assert not staged.exists() and song.read_bytes() == original


@needs_lame
@pytest.mark.parametrize(
    ("damage", "code"),
    [
        ("stage_tampered", "stage_changed"),
        ("different_pcm", "pcm_changed"),
        ("decoder_error", "decode_failed"),
    ],
)
def test_manual_repair_rejects_changed_staged_file_or_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str, code: str
) -> None:
    frames = fx.cbr_frames()
    original = _tag() + _bad_vbri(frames) + frames
    song = fx.write(tmp_path / "Music" / "Cloud.mp3", original)
    decode = decoded_audio.decode_audio

    def simulate(path: Path, **kwargs: Any) -> decoded_audio.DecodedAudio:
        result = decode(path, **kwargs)
        if path == song:
            return result
        if damage == "stage_tampered":
            data = path.read_bytes()
            path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            return result
        if damage == "different_pcm":
            return replace(result, sha256="0" * 64)
        return replace(result, error_lines=1)

    with closing(_service(tmp_path)) as service:
        preview = service.preview_duration_header_repair([song], manual=True)
        monkeypatch.setattr(decoded_audio, "decode_audio", simulate)
        result = service.execute_duration_header_repair(
            [song], confirmation_id=preview["confirmation_id"], manual=True
        )
        (outcome,) = result["results"]
        assert outcome["state"] == "FAILED" and outcome["code"] == code
        assert song.read_bytes() == original
        assert list(song.parent.iterdir()) == [song]


@needs_lame
def test_matching_lame_length_proves_gap_removal_preserves_delay_and_padding(
    tmp_path: Path,
) -> None:
    assert fx.FFMPEG is not None
    encoded = tmp_path / "encoded.mp3"
    subprocess.run(
        [
            fx.FFMPEG,
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=f=512:d=4:r=44100",
            "-ac",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            "-id3v2_version",
            "0",
            "-write_id3v1",
            "0",
            "-write_xing",
            "1",
            str(encoded),
        ],
        check=True,
        timeout=60,
    )
    audio, tag = encoded.read_bytes(), _tag()
    layout = mhr.read_layout(audio)
    assert layout is not None and layout.vbr and layout.vbr.gapless
    at = layout.frame_offsets[30]
    original = tag + audio[:at] + bytes(128) + audio[at:]
    song = fx.write(tmp_path / "Music" / "Synthetic.mp3", original)
    before, errors = fx.decode(song)
    assert not errors and len(before) == 176_400 * 8
    with closing(_service(tmp_path)) as service:
        assert not service.preview_duration_header_repair([song])["executable"]
        preview = service.preview_duration_header_repair([song], manual=True)
        (item,) = preview["items"]
        assert item["status"] == "ready", item
        assert item["plan"]["manual_repair"] == "remove_zero_gaps"
        assert item["plan"]["length_evidence"] == "matches"
        result = service.execute_duration_header_repair(
            [song], confirmation_id=preview["confirmation_id"], manual=True
        )
        (outcome,) = result["results"]
        assert outcome["state"] == "REPAIRED", outcome
        assert outcome["details"]["decode_after"]["samples"] == 176_400
        assert song.read_bytes() == tag + audio
        assert fx.decode(song) == (before, 0)
        assert Path(outcome["recovery_path"]).read_bytes() == original
        assert service.undo_lossless_repairs(run_id=result["run_id"])["undone_count"] == 1
        assert song.read_bytes() == original
