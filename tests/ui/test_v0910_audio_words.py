"""Audio tools answer in words a listener can use."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from beatneat.ui import (
    audio_trim_words,
    backup_compare_tool,
    decode_verify_dialog,
    integrity_check_page,
    leveling_workbench,
    mood_page,
    repair_files_tool,
    tempo_key_workbench,
)


def test_real_decoder_reports_across_the_audio_pages(tmp_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("Collecting decoder reports needs installed FFmpeg")
    cmd = [ffmpeg, "-nostdin", "-v", "error"]
    messages = []
    for extension in ("mp3", "m4a", "wav"):
        song = tmp_path / f"Sample.{extension}"
        subprocess.run(
            [*cmd, "-f", "lavfi", "-i", "sine=frequency=420:duration=2", str(song)], check=True
        )
        data = song.read_bytes()
        for i in range(10):
            damaged = tmp_path / f"Piece {i}.{extension}"
            # Break both the header and the first packet. None has a complete sound.
            damaged.write_bytes(data[i + 1 : i + 45 + i * 3])
            result = subprocess.run(
                [
                    *cmd,
                    "-f",
                    "mov" if extension == "m4a" else extension,
                    "-i",
                    str(damaged),
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
            )
            assert result.returncode and result.stderr
            messages.append(result.stderr.decode(errors="replace"))
    assert len(set(messages)) >= 30
    for raw in messages:
        left: dict[str, str] = {}
        mood_page._compare(
            {"items": [{"status": "failed", "message": raw}]}, {"song": "Calm"}, left
        )
        outputs = [
            left["song"],
            tempo_key_workbench._said(raw),
            leveling_workbench._said(raw),
            audio_trim_words.notice(raw),
            backup_compare_tool.plain_reason(raw),
            *decode_verify_dialog._findings({"findings": [{"text": raw}]}),
            repair_files_tool._why_left({"state": "failed", "error": raw}),
            integrity_check_page.audio_problem(raw),
        ]
        assert len(set(outputs)) == 1
        assert "@" not in outputs[0] and "MPEG" not in outputs[0]
        assert "sound" in outputs[0].lower()


@pytest.mark.parametrize(
    "text",
    [
        "The MP4 container's media-data box declares 24 bytes",
        "audio.repair_mp4_container.preview",
        "The first FLAC audio frame header is missing or fails its CRC-8 check.",
        "Repair Frames trims it",
    ],
)
def test_repair_language_has_a_named_way_out(text: str) -> None:
    assert "Repair files" in tempo_key_workbench._said(text)


def test_repair_selection_comes_from_this_result_only() -> None:
    from beatneat.automation.integrity_check_results import CheckedFile, CheckedFiles, Verdict

    found = CheckedFiles(
        tuple(
            CheckedFile(i, name, "damaged", Verdict("failed"))
            for i, name in enumerate(("One.flac", "Two.flac"))
        ),
        {"damaged": 2},
    )
    results = integrity_check_page._results(
        found, [], {}, None, "all", 0, 0, repairs={"One.flac": ("flac_rebuild",)}
    )
    assert results.repairable == 1 and results.counts[integrity_check_page.DAMAGED] == 1
    assert results.repair_paths == (Path("One.flac"),)
    assert "FLAC" in integrity_check_page._why(results.rows[0]).note
    assert "good copy" not in integrity_check_page._why(results.rows[0]).note
    assert "Full decode check" in integrity_check_page._why(results.rows[1]).note
    assert integrity_check_page.words.INTEGRITY_CHECK_OPEN_REPAIR() == "Repair these files"


def test_cut_short_never_starts_ticked() -> None:
    look = repair_files_tool.seen(
        {
            "path": "Part.mp3",
            "status": "ready",
            "repairs": [{"kind": "final_frames", "status": "ready", "plan": {}}],
        }
    )
    row = repair_files_tool._row(look, {})
    assert row.needs_choice and "missing" in row.cells[2]


def test_unknown_audio_problem_is_logged(caplog: Any) -> None:
    raw = "Unknown decoder error 392"
    assert (
        tempo_key_workbench._said(raw)
        == "The sound of this file couldn't be read. Integrity check says more."
    )
    assert raw in caplog.text


def test_unreadable_measurements_point_to_the_same_next_check() -> None:
    from beatneat.ui import mood_songs

    for reasons in (mood_songs._REASONS, tempo_key_workbench._REASONS):
        assert "Integrity check" in reasons["decode_failed"]()
    assert "Listen" in tempo_key_workbench._said("The decoder skipped a faulty spot.")


def test_audio_repair_and_replacement_describe_the_sound() -> None:
    from beatneat.ui import messages_tools_audio as words

    for name, message in vars(words).items():
        if name.startswith(("REPAIR_FILES_", "DECODE_COPY_")):
            for term in ("frame", "header", "checksum", "md5", "mp4 container"):
                assert term not in (message.text + message.plural).lower(), name


def test_only_a_current_fit_opens_repair() -> None:
    from beatneat.automation.integrity_check_results import CheckedFile, CheckedFiles, Verdict

    found = CheckedFiles(
        (CheckedFile(1, "Song.mp3", "repairable", Verdict("failed")),), {"repairable": 1}
    )
    result = integrity_check_page._results(
        found, [], {}, None, "all", 0, 0, repairs={"Song.mp3": ("unavailable",)}
    )
    assert not result.repair_paths
    assert "good copy" not in integrity_check_page._why(result.rows[0]).note


@pytest.mark.parametrize(
    "raw",
    [
        "The audio parser could not read the file.",
        "Unexpected bytes follow the last complete audio frame.",
        "The FLAC stream is missing its STREAMINFO block.",
        "An older version reported an invalid Ogg page.",
        "The first MP3 frame declares a wrong bit rate.",
        "Audit finding new issue.",
    ],
)
def test_technical_check_findings_do_not_reach_the_listener(raw: str) -> None:
    assert raw != integrity_check_page.audio_problem(raw)
