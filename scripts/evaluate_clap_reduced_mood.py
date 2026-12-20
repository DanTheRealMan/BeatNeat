"""Evaluate local CLAP mood classification against the human DEAM annotations."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import socket
import statistics
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass
from importlib.metadata import version
from itertools import pairwise
from pathlib import Path
from zipfile import ZipFile

from beatneat.audio.mood_signal import (
    MODEL_REVISION,
    classify_mood,
    decode_window,
    load_mood_detector,
)
from beatneat.domain.musical_tag_values import MOODS, Mood

START_SECONDS = 17.5
NEUTRAL = 0.10
PER_LABEL = 64
_MIN_PRECISION = 0.80
_PINNED = {
    "DEAM_audio.zip": "e2814325f573ade8caebc697f0efcfdf7207142b737d72558a416117ca591353",
    "DEAM_Annotations.zip": "809b0feb4ba6196c1eda9b2b7b33b892b11fa71457cfceb0d47e832ed1a5f15f",
    "metadata.zip": "3d1d5ab42e852803a770f2cfbd685c6b464e1ebe76f26b0e10954597902b90f8",
}


@dataclass(frozen=True)
class Example:
    song_id: int
    artist: str
    expected: Mood
    member: str


def _zip_csv(archive: ZipFile, name: str) -> csv.DictReader[str]:
    return csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig", errors="replace")))


def _artist_key(value: str) -> str:
    return re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()


def _members(archive: ZipFile) -> dict[int, str]:
    tracks: dict[int, str] = {}
    crc: set[tuple[int, int]] = set()
    for item in sorted(archive.infolist(), key=lambda value: value.filename):
        name = Path(item.filename)
        if not name.stem.isdecimal() or name.suffix != ".mp3" or item.file_size > 10_000_000:
            continue
        signature = (item.file_size, item.CRC)
        if signature not in crc:
            tracks[int(name.stem)] = item.filename
        crc.add(signature)
    return tracks


def _dynamic(archive: ZipFile, axis: str) -> dict[int, float]:
    root = "annotations/annotations averaged per song/dynamic (per second annotations)"
    columns = [f"sample_{ms}ms" for ms in range(17_500, 27_500, 500)]
    ratings: dict[int, float] = {}
    for row in _zip_csv(archive, f"{root}/{axis}.csv"):
        if not row["song_id"].isdigit():
            continue
        try:
            values = [float(row[name]) for name in columns]
        except (TypeError, ValueError):
            continue
        if all(math.isfinite(value) for value in values):
            ratings[int(row["song_id"])] = statistics.fmean(values)
    return ratings


def _stable_key(value: str) -> bytes:
    return hashlib.sha256(("clap-mood-v1/" + value).encode()).digest()


def _split(dataset: Path) -> dict[str, list[Example]]:
    with (
        ZipFile(dataset / "metadata.zip") as metadata,
        ZipFile(dataset / "DEAM_Annotations.zip") as labels,
        ZipFile(dataset / "DEAM_audio.zip") as audio,
    ):
        artists: dict[int, str] = {}
        for year, id_field in ((2013, "song_id"), (2014, "Id")):
            for row in _zip_csv(metadata, f"metadata/metadata_{year}.csv"):
                if not (value := row[id_field]) or not value.strip().isdigit():
                    continue
                artist = _artist_key(row["Artist"] or "")
                if artist not in {"", "unknown", "various artists", "n a"}:
                    artists[int(value)] = artist
        members = _members(audio)
        energy = _dynamic(labels, "arousal")
        valence = _dynamic(labels, "valence")
    examples: dict[str, list[Example]] = {"calibration": [], "held_out": []}
    for song_id, artist in artists.items():
        if song_id not in members or song_id not in energy or song_id not in valence:
            continue
        label = classify_mood(energy[song_id], valence[song_id], cutoff=NEUTRAL).mood
        if label is not None:
            split = "calibration" if _stable_key(artist)[0] < 102 else "held_out"
            examples[split].append(Example(song_id, artist, label, members[song_id]))
    for split, rows in examples.items():
        selected = []
        for label in MOODS:
            count: Counter[str] = Counter()
            ordered = sorted(rows, key=lambda example: _stable_key(str(example.song_id)))
            for row in ordered:
                if row.expected == label and count[row.artist] < 2:
                    selected.append(row)
                    count[row.artist] += 1
                    if count.total() >= PER_LABEL:
                        break
        examples[split] = selected
    if {row.artist for row in examples["calibration"]} & {
        row.artist for row in examples["held_out"]
    }:
        raise RuntimeError("An artist occurs in both evaluation partitions.")
    return examples


@dataclass(frozen=True)
class Score:
    expected: Mood
    energy: float
    valence: float


def _offset(points: list[tuple[float, bool]]) -> float:
    positives = sum(label for _, label in points)
    negatives = len(points) - positives
    if min(positives, negatives) == 0:
        raise ValueError("The calibration partition needs both poles.")

    def balanced_correct(cut: float) -> float:
        positive = sum(label and value > cut for value, label in points)
        negative = sum(not label and value <= cut for value, label in points)
        return positive / positives + negative / negatives

    scores = sorted({value for value, _ in points})
    cuts = [0.0, *(statistics.mean(pair) for pair in pairwise(scores))]
    return max(cuts, key=lambda cut: (balanced_correct(cut), -abs(cut), -cut))


def _summary(scores: list[Score], offsets: tuple[float, float], cutoff: float) -> dict[str, object]:
    counts = {expected: dict.fromkeys((*MOODS, "Abstained"), 0) for expected in MOODS}
    for row in scores:
        prediction = classify_mood(row.energy - offsets[0], row.valence - offsets[1], cutoff=cutoff)
        counts[row.expected][prediction.mood or "Abstained"] += 1
    accepted = len(scores) - sum(row["Abstained"] for row in counts.values())
    correct = sum(counts[label][label] for label in MOODS)
    return {
        "scores": len(scores),
        "accepted": accepted,
        "correct": correct,
        "accuracy": correct / accepted if accepted else None,
        "coverage": accepted / len(scores),
        "counts": counts,
    }


def _cutoff(scores: list[Score], offsets: tuple[float, float]) -> float:
    candidates = sorted(
        {min(abs(row.energy - offsets[0]), abs(row.valence - offsets[1])) for row in scores}
    )
    evaluated = []
    for candidate in candidates:
        summary = _summary(scores, offsets, candidate)
        count, accuracy = summary["accepted"], summary["accuracy"]
        assert isinstance(count, int)
        if isinstance(accuracy, float) and count >= max(20, math.ceil(len(scores) / 10)):
            evaluated.append((accuracy >= _MIN_PRECISION, accuracy, count, candidate))
    if not evaluated:
        raise ValueError("Too few calibration predictions to select a cutoff.")
    # Prefer coverage among thresholds meeting 80%. Otherwise maximize conditional
    # accuracy at the minimum sample size and report the lower result.
    return max(evaluated, key=lambda item: (item[0], item[2] if item[0] else item[1], item[2]))[3]


def _pinned(dataset: Path, *, plan_only: bool) -> None:
    for name, expected in _PINNED.items():
        if plan_only and name == "DEAM_audio.zip":
            continue
        with (dataset / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"DEAM checksum differs for {name}.")


def _refuse_network(*_args: object, **_kwargs: object) -> None:
    raise RuntimeError("Network access is disabled during local mood evaluation.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    _pinned(args.corpus, plan_only=args.plan_only)
    examples = _split(args.corpus)
    print(
        json.dumps(
            {split: Counter(row.expected for row in rows) for split, rows in examples.items()}
        )
    )
    if args.plan_only:
        return 0
    scratch = args.scratch.resolve()
    if scratch.exists() or not scratch.name.startswith("clap-reduced-"):
        parser.error("Choose a new clap-reduced-* temporary folder.")
    scratch.mkdir()
    os.environ.update(
        HF_HOME=str(scratch / "hub"),
        HF_TOKEN_PATH=str(scratch / "hub" / "token"),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
    )
    socket.create_connection = _refuse_network
    socket.socket.connect = _refuse_network
    socket.socket.connect_ex = _refuse_network
    socket.getaddrinfo = _refuse_network
    detector = load_mood_detector(args.model)
    executable = shutil.which("ffmpeg")
    if executable is None:
        parser.error("FFmpeg is required.")
    scores: dict[str, list[Score]] = {}
    elapsed: list[float] = []
    cpu: list[float] = []
    with ZipFile(args.corpus / "DEAM_audio.zip") as archive:
        for split, rows in examples.items():
            batch = []
            for row in rows:
                path = scratch / "example.mp3"
                path.write_bytes(archive.read(row.member))
                started = time.perf_counter()
                pcm = decode_window(path, ffmpeg=executable, start=START_SECONDS)
                cpu_start = time.process_time()
                result = None if pcm is None else detector.scores(pcm)
                cpu.append(time.process_time() - cpu_start)
                elapsed.append(time.perf_counter() - started)
                if result is not None:
                    batch.append(Score(row.expected, *result))
            scores[split] = batch
            print(f"{split}: {len(batch)} of {len(rows)} decoded and scored.", flush=True)
    calibration = scores["calibration"]
    offsets = (
        _offset([(row.energy, row.expected in {"Upbeat", "Tense"}) for row in calibration]),
        _offset([(row.valence, row.expected in {"Upbeat", "Calm"}) for row in calibration]),
    )
    cutoff = _cutoff(calibration, offsets)
    result = {
        "model": MODEL_REVISION,
        "runtime": {name: version(name) for name in ("torch", "transformers", "numpy")},
        "offsets": offsets,
        "cutoff": cutoff,
        "selected_counts": {split: len(rows) for split, rows in examples.items()},
        "calibration": _summary(calibration, offsets, cutoff),
        "held_out": _summary(scores["held_out"], offsets, cutoff),
        "held_out_forced": _summary(scores["held_out"], offsets, 0.0),
        "mean_audio_and_analysis_wall_s": statistics.fmean(elapsed),
        "mean_analysis_cpu_s": statistics.fmean(cpu),
    }
    (scratch / "results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
