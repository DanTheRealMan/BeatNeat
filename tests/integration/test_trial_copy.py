"""The whole trial kit in a folder of its own: set up, proven, opened without a screen, reset.

The proof and the window run in processes behind the trial's walls, as the owner's trial does, over
a throwaway demo library. The kit is for Windows: that is where its walls and its proof hold.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest
from scripts.trial import isolation, lock, reset, start, workshop

ROOT = Path(__file__).resolve().parents[2]
PROGRAMS = ("ffmpeg", "ffprobe", "fpcalc")

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="the trial is a Windows program"),
    pytest.mark.skipif(
        any(shutil.which(name) is None for name in PROGRAMS),
        reason="the demo library's sounds need ffmpeg and fpcalc",
    ),
    pytest.mark.timeout(480),
]


@pytest.fixture(scope="module")
def trial(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    folder = tmp_path_factory.mktemp("trial") / "BeatNeat trial"
    done = subprocess.run(
        [sys.executable, str(isolation.KIT / "setup.py"), "--to", str(folder)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=os.environ | {"PYTHONUTF8": "1"},
        timeout=420,
    )
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-4000:]
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def title(name: str) -> str:
    """The title in a workshop song's file name: ``01 Whisper.mp3`` is Whisper."""

    return name[3:].partition(".")[0]


def proof_of(folder: Path) -> list[str]:
    text = (folder / start.DATA / "logs" / "proof.txt").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.startswith("[")]


def test_the_trial_proves_that_it_is_alone(trial: Path) -> None:
    lines = proof_of(trial)
    assert len(lines) >= 19
    assert all(line.startswith("[OK]") for line in lines)
    text = "\n".join(lines)
    for part in (
        str(trial / start.DATA / "local"),
        "127.0.0.1:8765 is refused",
        "the network drive Y:",
        "access denied outside, worked inside",
        "Start menu",
        "Worker processes: the same folders and the same refusals",
    ):
        assert part in text


def test_a_wall_that_is_down_stops_the_start(trial: Path, capsys: pytest.CaptureFixture) -> None:
    """The settings name a server of the home network: the check says no and nothing opens."""

    program = [*start.program("window.py", console=True), "--check"]
    code = (
        "import runpy, sys; from scripts.trial import servers; real = servers.settings; "
        "servers.settings = lambda *a: real(*a) | {'plex_server_url': 'http://192.0.2.7:32400'}; "
        f"sys.argv = {program[1:]!r}; runpy.run_path({program[1]!r}, run_name='__main__')"
    )
    done = start.run_inside(trial, [program[0], "-c", code], worktree=ROOT, low=True, seconds=120)
    assert done == start.NOT_PROVEN
    assert any(line.startswith("[NO] Settings") for line in proof_of(trial))
    assert "[NO] Settings" in start.reason(trial, done)


def open_once(trial: Path) -> dict[str, object]:
    """Open the window without a screen, and close it after the first look."""

    assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
    program = [sys.executable, str(ROOT / "tests" / "trial_rehearsal.py")]
    assert start.run_inside(trial, program, worktree=ROOT, low=True, seconds=180) == 0
    seen = json.loads((trial / start.DATA / "logs" / "rehearsal.json").read_text())
    assert isinstance(seen, dict)
    return seen


# Home, with neither "Set up BeatNeat" nor the tour over it: the demo library is set up.
FIRST_LOOK = {
    "title": "BeatNeat - Trial copy: made-up music and a made-up Plex, not your own",
    "visible": True,
    "page": "Home",
    "over_it": [],
    "artist_hint": "For example Juniper Vale; Orla Penhallow",
    "code": 0,
}


def test_the_window_opens_marked_as_the_trial(trial: Path) -> None:
    assert open_once(trial) == FIRST_LOOK
    logs = trial / start.DATA / "logs"
    refused = (logs / "refused.txt").read_text(encoding="utf-8")
    after_the_proof = refused.rpartition(f"network: 127.0.0.1:{isolation.REAL_SERVER_PORT}")[2]
    assert all(line.startswith("look: ") for line in after_the_proof.split("\n") if line)


def test_reset_and_start_again(trial: Path) -> None:
    data = trial / start.DATA
    music = data / "home" / "Music"
    songs = {path.relative_to(music) for path in music.rglob("*") if path.is_file()}
    shutil.rmtree(music / "Juniper Vale")
    (music / "new.txt").touch()
    with lock.held(data):
        assert reset.main([str(trial)]) == 1  # not while it is open
    assert reset.main([str(trial)]) == 0
    assert {path.relative_to(music) for path in music.rglob("*") if path.is_file()} == songs
    assert open_once(trial) == FIRST_LOOK
    assert all(line.startswith("[OK]") for line in proof_of(trial))


def test_every_tool_finds_something_in_the_demo(trial: Path) -> None:
    """In the first state: what the checklist promises for each tool."""

    program = [sys.executable, str(ROOT / "tests" / "trial_findings.py")]
    code = start.run_inside(trial, program, worktree=ROOT, low=True, seconds=180)
    logs = trial / start.DATA / "logs"
    assert code == 0, (logs / "findings.txt").read_text(encoding="utf-8")[-4000:]
    found = json.loads((logs / "findings.json").read_text(encoding="utf-8"))
    assert found["songs"] == 147
    # Plex
    assert len(found["plex_sync"]) == 8
    assert "04 Thaw.mp3" in found["plex_sync"]
    # Plex has one cover for an album: this song's other cover is named and never sent.
    assert found["plex_other_covers"] == ["03 - Saucer Waltz.mp3"]
    artists = found["plex_artists"]["summary"]
    assert artists["repairable_items"] == 2
    assert artists["class_counts"]["duplicate_items"] == 4
    albums = {group["title"] for group in found["album_duplicates"]["items"]}
    assert albums == {"Paper Lanterns", "Northern Shore"}
    repeats = {row["title"] for row in found["plex_playlist_repeats"]["playlists"]}
    assert {"Evening mix", "Kitchen songs"} <= repeats
    assert found["plex_playlists"]["playlist_count"] == 4
    assert found["plex_sidecars"]["action"] == "create"
    # Kodi and JRiver
    clean = found["kodi_library"]
    assert clean["status"] == "refused" and "confirmation_id" not in clean
    assert clean["gone_count"] == 5 and clean["renamed_count"] == 3
    assert len(clean["renamed"]) == 3
    assert all(row["action"] == "scan" and row["candidates"] for row in clean["renamed"])
    assert len(found["kodi_playlists"]["playlists"]) == 1
    assert found["kodi_album_covers"]["count"] == 1
    assert found["jriver_playlists"]["counts"]["replace"] == 1
    # Tags and names
    assert found["artist_names"] == [
        ["Søren Halvik", ["review"]],
        ["The Velvet Anchors", ["auto"]],
    ]
    assert len(found["release_ids"]) == 4
    assert len(found["credits"]) == 2
    assert len(found["comment_frames"]) == 2
    assert found["rolled_back_approvals"]["counts"]["items"] == 2
    genres = found["genres"]
    assert genres["counts"]["files"] == len(genres["rows"]) == 7
    writable = [row for row in genres["rows"] if row["proposed"] and not row["held"]]
    assert genres["counts"]["fillable"] == len(writable) == 4
    assert all(row["source"] for row in writable)
    missing = {album["title"] for album in found["missing_albums"]["albums"]}
    assert missing == {"Tin Weather", "Harbor Notes"}
    assert found["folder_art"]["summary"]["mixed_album_folders"] == 1
    assert found["cover_facts"]["coverage"]["tracks_without_facts"] == 34
    # Audio files
    assert found["content_mismatch"] == [
        "Another wrong name (FLAC inside).mp3",
        "Wrong name (AAC inside).mp3",
    ]
    # Two FLAC files of the workshop have junk around a sound that is whole.
    assert len(found["decode_verify"]) == 8
    # The check-up and Review
    checkup = {row["tool"] for row in found["checkup"]["items"] if row["found"]}
    assert {"genres", "cover_facts", "cover_only", "research"} <= checkup
    assert found["review"] > 10


def test_the_audio_tools_find_change_and_undo(trial: Path) -> None:
    """Over the workshop songs: each audio tool's check, one change of its files, and its Undo."""

    assert reset.main([str(trial)]) == 0
    program = [sys.executable, str(ROOT / "tests" / "trial_audio_tools.py")]
    code = start.run_inside(trial, program, worktree=ROOT, low=True, seconds=400)
    logs = trial / start.DATA / "logs"
    assert code == 0, (logs / "audio-tools.txt").read_text(encoding="utf-8")[-4000:]
    found = json.loads((logs / "audio-tools.json").read_text(encoding="utf-8"))
    broken = {name: result["error"] for name, result in found.items() if "error" in result}
    assert not broken

    changes = [
        *found["repairs"].values(),
        *found["leveling"].values(),
        *(result for result in found.values() if "after_undo" in result),
    ]
    assert len(changes) >= 9
    for change in changes:
        assert change["changed"], change
        assert change["after_undo"] == [], change

    repaired = {name[:2] for part in found["repairs"].values() for name in part["changed"]}
    assert repaired == {"01", "02", "03", "04", "05", "06", "07"}
    states = found["integrity"]["states"]
    assert [states[name] for name in sorted(states) if "Healthy" in name] == ["pass"] * 3
    assert found["integrity"]["to_check_again"] == [3, 0]

    gains = {title(name): gain for name, gain in found["leveling"]["tags"]["gains"].items()}
    assert sorted(gains, key=gains.__getitem__) == [
        "Brick Wall",
        "Shout",
        "Just Right",
        "Low Voice",
        "Quiet Room",
        "Whisper",
    ]
    assert found["trim"]["found"] == {
        "01 Long start.mp3": "sure",
        "02 Long end.mp3": "sure",
        "03 Long start and end.flac": "sure",
        "04 Hissing end.mp3": "likely",
        "05 Two clicks at the end.flac": "check",
        "06 Humming end.flac": "check",
        "07 Long start in a wave file.wav": "sure",
        "Taped - Evening Programme.mp3": "check",
    }
    measured = {title(name): values for name, values in found["tempo_key"]["measured"].items()}
    for name, bpm, key in workshop.MOODS:
        pitch, _space, mode = key.partition(" ")
        spelled = pitch + ("m" if mode == "minor" else "")
        assert measured[name.partition(".")[0]] == [bpm or None, spelled]
    moods = Counter(found["mood"]["clockwork"].values())
    assert moods == {"Upbeat": 2, "Tense": 2, "Calm": 2, "Melancholy": 2, None: 2}

    # Every pair of the demo: a song whose tags were written keeps its fingerprint.
    assert found["look_alikes"]["groups"] == 9
    assert [len(copies) for copies in found["look_alikes"]["copies"]] == [4, 4]
    assert len(found["look_alikes"]["best"]) == 2
    assert all(best.endswith(".flac") for best in found["look_alikes"]["best"])
    assert found["convert"]["planned"] == 7
    itself = [
        name for name, why in found["changed_files"]["needs_look"].items() if "by itself" in why
    ]
    assert sorted(itself) == ["01 Other bytes, same date.mp3", "06 Scratched in the library.flac"]
    assert list(found["changed_files"]["saved_since"]) == ["04 Title changed elsewhere.mp3"]
    assert found["changed_files"]["accepted"] == ["01 Other bytes, same date.mp3"]
    lost = found["backup_compare"]["by_size"]["unexpected"]
    assert len(lost) == 7
    assert sum(row.endswith(": missing") for row in lost) == 4
    assert len(found["backup_compare"]["brought_back"]) == 5
    # The Undo of these two came with 0.9.10; an older BeatNeat in the trial has none.
    looks = sorted(found["changed_files"]["needs_look"])
    assert found["changed_files"].get("listed_after_undo", looks) == looks
    assert found["backup_compare"].get("changed_after_undo", []) == []
