"""Accuracy evaluation harness for identification and research (0.8.37 part AC).

Scores any resolver configuration against a ground-truth file built from reviewers' own
decisions, per confidence band and per error cause, and calibrates the confidence score.

Subcommands:

* ``truth --database <inventory.sqlite3> --out <dir>``: builds the ground truth from a database
  opened read-only (SQLite ``mode=ro`` and ``PRAGMA query_only``; nothing is written to it). Every
  research proposal a person decided becomes one row (:func:`truth_rows`): approved as proposed
  (right), approved with another candidate or other values (wrong, with the right answer), or kept
  unresolved, held, kept as it is or rejected (wrong or uncertain). Writes ``truth.jsonl`` (an
  opaque track id, never a path) and ``truth-summary.json`` (calibration by band and the error
  causes). The ground truth of a real library is private: write it outside the repository.
* ``score --truth truth.jsonl [--predictions name=preds.jsonl ...]``: precision and recall per
  confidence band, per error cause, and the share resolved, for the baseline (the decided
  proposals themselves) and each predictions file (:func:`score`). ``--hard`` keeps only the hard
  set (baseline score under ``--hard-threshold``, default 0.85).
* ``calibrate --truth truth.jsonl --out calibration.json``: an isotonic (pool-adjacent-violators)
  map from the score to the observed accuracy, with its cross-validated expected calibration error
  before and after (:func:`isotonic_fit`, :func:`expected_calibration_error`).
* ``fit-evidence --truth truth.jsonl --database <copy.sqlite3> --out evidence.json
  [--write-model <module.py>]`` (0.8.37 part AC2): the evidence confidence
  (``beatneat.application.evidence_confidence``) fitted on the decided proposals: per field
  (song, album, date) a logistic model over the evidence kinds, cross-validated, with the share
  of proposals it certifies as confident and their precision, on everything and on the hard set,
  beside the current model and the original score. ``--write-model`` writes the fitted numbers as
  the module the app reads (aggregate numbers only: no track, path or name).

A predictions file is JSON Lines, one object per track: ``{"track": <id>, "proposal": {"title",
"artist", "album", "date"} | null, "score": <0..1> | null, "sources": [...]}``. A track missing
from it, or with a null proposal, is unresolved by that configuration.

Pure functions; the only I/O is in :func:`main`'s subcommands.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from beatneat.application.accuracy_truth import (
    BANDS,
    HARD_THRESHOLD,
    LEVELS,
    EvidenceExample,
    Proposal,
    band_of,
    decided_proposals,
    evidence_examples,
    fit_evidence,
    fold,
    judged,
    kept_values,
    matches,
    same_album,
    same_artist,
    same_title,
    title_similarity,
    year_of,
)
from beatneat.application.accuracy_truth import EDITION_WORDS as _EDITION
from beatneat.application.accuracy_truth import excluded_provider as _excluded_provider

VERDICTS: Final[frozenset[str]] = frozenset({"right", "wrong", "uncertain"})
# Matching, the decided proposals and the evidence fit are shared with the app's accuracy
# report (``beatneat.application.accuracy_truth``); the names stay importable from here.
_kept_values = kept_values


# ---------------------------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Tally:
    tracks: int = 0
    resolved: int = 0
    correct: int = 0
    incorrect: int = 0
    unknown: int = 0
    answerable: int = 0

    def add(self, outcome: str, *, answerable: bool) -> None:
        self.tracks += 1
        self.answerable += int(answerable)
        if outcome == "unresolved":
            return
        self.resolved += 1
        if outcome == "correct":
            self.correct += 1
        elif outcome == "incorrect":
            self.incorrect += 1
        else:
            self.unknown += 1

    def document(self) -> dict[str, Any]:
        judged = self.correct + self.incorrect
        return {
            "tracks": self.tracks,
            "resolved": self.resolved,
            "share_resolved": _ratio(self.resolved, self.tracks),
            "correct": self.correct,
            "incorrect": self.incorrect,
            "unknown": self.unknown,
            "precision": _ratio(self.correct, judged),
            "recall": _ratio(self.correct, self.answerable),
        }


def _ratio(part: int, whole: int) -> float | None:
    return None if whole == 0 else round(part / whole, 4)


def outcome_of(
    truth_row: Mapping[str, Any],
    proposal: Mapping[str, Any] | None,
    *,
    level: str = "full",
) -> str:
    """``unresolved``, ``correct``, ``incorrect`` or ``unknown`` (no way to judge).

    A truth row with a known answer (``truth``) judges any proposal by :func:`matches`. Without
    one, a proposal equal to the decided baseline takes the row's verdict (right: correct,
    wrong: incorrect); any other proposal is unknown.
    """

    if proposal is None:
        return "unresolved"
    truth = truth_row.get("truth")
    if isinstance(truth, Mapping) and truth.get("title"):
        return "correct" if matches(proposal, truth, level) else "incorrect"
    baseline = truth_row.get("baseline")
    verdict = truth_row.get("verdict")
    if isinstance(baseline, Mapping) and matches(proposal, baseline, "full"):
        if verdict == "right":
            return "correct"
        if verdict == "wrong":
            return "incorrect"
    return "unknown"


def answerable(truth_row: Mapping[str, Any]) -> bool:
    truth = truth_row.get("truth")
    return bool(isinstance(truth, Mapping) and truth.get("title"))


def baseline_predictions(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """The decided proposals themselves as a configuration (what the pipeline proposed)."""

    return {
        str(row["track"]): {
            "track": row["track"],
            "proposal": row.get("baseline"),
            "score": row.get("score"),
            "sources": ["baseline"],
        }
        for row in rows
    }


def score(
    rows: Sequence[Mapping[str, Any]],
    predictions: Mapping[str, Mapping[str, Any]],
    *,
    level: str = "full",
    band_by: str = "baseline",
    accept_threshold: float | None = None,
) -> dict[str, Any]:
    """Precision, recall and share resolved overall, per band and per error cause.

    ``band_by``: ``baseline`` bands every track by the decided proposal's score (so
    configurations compare on the same tracks); ``prediction`` by the configuration's own score.
    ``accept_threshold``: a proposal scored below it counts as unresolved.
    """

    overall = Tally()
    by_band: dict[str, Tally] = defaultdict(Tally)
    by_cause: dict[str, Tally] = defaultdict(Tally)
    by_source: dict[str, Tally] = defaultdict(Tally)
    for row in rows:
        prediction = predictions.get(str(row["track"]))
        proposal = None if prediction is None else prediction.get("proposal")
        prediction_score = None if prediction is None else prediction.get("score")
        if (
            proposal is not None
            and accept_threshold is not None
            and (prediction_score is None or float(prediction_score) < accept_threshold)
        ):
            proposal = None
        outcome = outcome_of(row, proposal, level=level)
        can_answer = answerable(row) or row.get("verdict") == "right"
        overall.add(outcome, answerable=can_answer)
        band_score = row.get("score") if band_by == "baseline" else prediction_score
        by_band[band_of(None if band_score is None else float(band_score))].add(
            outcome, answerable=can_answer
        )
        for cause in row.get("causes") or ["(none)"]:
            by_cause[str(cause)].add(outcome, answerable=can_answer)
        for source in (prediction or {}).get("sources") or ["(none)"]:
            by_source[str(source)].add(outcome, answerable=can_answer)
    band_names = [name for name, _low, _high in BANDS] + ["none"]
    return {
        "level": level,
        "band_by": band_by,
        "overall": overall.document(),
        "bands": {name: by_band[name].document() for name in band_names if name in by_band},
        "causes": {name: tally.document() for name, tally in sorted(by_cause.items())},
        "sources": {name: tally.document() for name, tally in sorted(by_source.items())},
    }


def gain(
    rows: Sequence[Mapping[str, Any]],
    base: Mapping[str, Mapping[str, Any]],
    other: Mapping[str, Mapping[str, Any]],
    *,
    level: str = "full",
) -> dict[str, int]:
    """Tracks a configuration fixes (baseline not correct, it correct) and breaks."""

    counts: Counter[str] = Counter()
    for row in rows:
        track = str(row["track"])
        before = outcome_of(row, (base.get(track) or {}).get("proposal"), level=level)
        after = outcome_of(row, (other.get(track) or {}).get("proposal"), level=level)
        if before != "correct" and after == "correct":
            counts["fixed"] += 1
        elif before == "correct" and after != "correct":
            counts["broken"] += 1
        elif before == after == "correct":
            counts["kept_correct"] += 1
        else:
            counts["still_not_correct"] += 1
    return dict(counts)


# ---------------------------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------------------------


def isotonic_fit(pairs: Sequence[tuple[float, int]]) -> list[tuple[float, float, float]]:
    """Pool adjacent violators: a non-decreasing step map from score to the observed rate.

    Returns ``(low score, high score, calibrated value)`` blocks in score order.
    """

    if not pairs:
        return []
    grouped: dict[float, list[float]] = {}
    for value, label in pairs:
        entry = grouped.setdefault(float(value), [0.0, 0.0])
        entry[0] += float(label)
        entry[1] += 1.0
    blocks: list[list[float]] = []  # [low, high, sum, weight]
    for value in sorted(grouped):
        total, weight = grouped[value]
        blocks.append([value, value, total, weight])
        while len(blocks) > 1 and blocks[-2][2] / blocks[-2][3] >= blocks[-1][2] / blocks[-1][3]:
            last = blocks.pop()
            blocks[-1][1] = last[1]
            blocks[-1][2] += last[2]
            blocks[-1][3] += last[3]
    return [(low, high, round(total / weight, 4)) for low, high, total, weight in blocks]


def calibrated(score_value: float, blocks: Sequence[tuple[float, float, float]]) -> float:
    """The calibrated value of a score from :func:`isotonic_fit`'s blocks (step, clamped)."""

    if not blocks:
        return score_value
    if score_value <= blocks[0][1]:
        return blocks[0][2]
    for low, high, value in blocks:
        if low <= score_value <= high:
            return value
    previous = blocks[0][2]
    for low, _high, value in blocks:
        if score_value < low:
            return previous
        previous = value
    return blocks[-1][2]


def expected_calibration_error(
    pairs: Sequence[tuple[float, int]], *, bins: int = 10
) -> float | None:
    """Weighted mean |accuracy - mean confidence| over equal-width score bins."""

    if not pairs:
        return None
    totals: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for value, label in pairs:
        index = min(bins - 1, max(0, int(value * bins)))
        totals[index][0] += value
        totals[index][1] += label
        totals[index][2] += 1
    error = sum(abs(hits / count - conf / count) * count for conf, hits, count in totals.values())
    return round(error / len(pairs), 4)


def cross_validated_calibration(
    pairs: Sequence[tuple[float, int]], *, folds: int = 5, seed: int = 37
) -> dict[str, Any]:
    """ECE and Brier score of the raw score and of the isotonic map, k-fold cross-validated."""

    if len(pairs) < folds * 2:
        return {"pairs": len(pairs), "raw_ece": expected_calibration_error(pairs)}
    shuffled = list(pairs)
    random.Random(seed).shuffle(shuffled)
    predicted: list[tuple[float, int]] = []
    for fold_index in range(folds):
        test = shuffled[fold_index::folds]
        train = [pair for index, pair in enumerate(shuffled) if index % folds != fold_index]
        blocks = isotonic_fit(train)
        predicted.extend((calibrated(value, blocks), label) for value, label in test)
    return {
        "pairs": len(pairs),
        "raw_ece": expected_calibration_error(pairs),
        "isotonic_ece_cv": expected_calibration_error(predicted),
        "raw_brier": round(sum((v - y) ** 2 for v, y in pairs) / len(pairs), 4),
        "isotonic_brier_cv": round(sum((v - y) ** 2 for v, y in predicted) / len(predicted), 4),
    }


def calibration_pairs(rows: Iterable[Mapping[str, Any]]) -> list[tuple[float, int]]:
    """(baseline score, 1 if right) of every decided row with a right/wrong verdict."""

    pairs: list[tuple[float, int]] = []
    for row in rows:
        if row.get("score") is None or row.get("verdict") not in {"right", "wrong"}:
            continue
        pairs.append((float(row["score"]), int(row["verdict"] == "right")))
    return pairs


def band_calibration(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per band: decided rows, right, wrong, uncertain, mean score and observed accuracy."""

    out: dict[str, dict[str, Any]] = {}
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[band_of(row.get("score"))].append(row)
    for name, _low, _high in BANDS:
        members = grouped.get(name, [])
        verdicts = Counter(str(row.get("verdict")) for row in members)
        scores = [float(row["score"]) for row in members if row.get("score") is not None]
        judged = verdicts["right"] + verdicts["wrong"]
        out[name] = {
            "decided": len(members),
            "right": verdicts["right"],
            "wrong": verdicts["wrong"],
            "uncertain": verdicts["uncertain"],
            "mean_score": None if not scores else round(sum(scores) / len(scores), 4),
            # Strict: uncertain rows count as not right; lenient: only judged rows count.
            "accuracy_strict": _ratio(verdicts["right"], len(members)),
            "accuracy_judged": _ratio(verdicts["right"], judged),
        }
    return out


# ---------------------------------------------------------------------------------------------
# Ground truth from a database (read-only)
# ---------------------------------------------------------------------------------------------


@dataclass(slots=True)
class TrackFacts:
    """What the classifier may read about a track (no path leaves this structure)."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    duration: float | None = None
    fingerprinted: bool = False
    folder: str = ""
    filename: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def connect_read_only(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(
        f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=60, check_same_thread=False
    )
    connection.execute("PRAGMA query_only=ON")
    connection.row_factory = sqlite3.Row
    return connection


# ---------------------------------------------------------------------------------------------
# Error causes
# ---------------------------------------------------------------------------------------------

CAUSES: Final[tuple[str, ...]] = (
    "untitled_numbered",
    "spoken_non_music",
    "bootleg_live",
    "classical",
    "fingerprint_collision",
    "wrong_song_metadata_only",
    "cover_or_soundalike",
    "wrong_version",
    "wrong_album_compilation",
    "wrong_album_soundtrack",
    "wrong_album_edition",
    "wrong_album_single",
    "wrong_album_other",
    "wrong_year",
    "spelling_or_style",
    "no_answer_found",
)
# Attributes counted beside the primary cause (a row can carry several).
ATTRIBUTES: Final[tuple[str, ...]] = (
    "bad_source_tags",
    "no_fingerprint_match",
    "fingerprint_disagreed",
    "duration_conflict",
)

_UNTITLED: Final = re.compile(
    r"^\s*(?:(?:audio\s*)?track|piste|titel|title|untitled|unknown(?:\s+title)?|no\s+title|"
    r"pista|faixa)?\s*[#_\-]?\s*\d{0,3}\s*$",
    re.IGNORECASE,
)
_SPOKEN: Final = re.compile(
    r"\b(interview|commercial|radio\s*(?:promo|spot|bit|ad|id)|promo|skit|sound\s*bite|"
    r"soundbite|clip|speech|sermon|lecture|chapter\s*\d|audiobook|comedy|stand[- ]?up|"
    r"monologue|answering\s*machine|voicemail|jingle|test\s*tone|sound\s*effects?|"
    r"dialogue|narration|poem|reading)\b",
    re.IGNORECASE,
)
_SPOKEN_GENRES: Final = re.compile(
    r"comedy|spoken|audiobook|speech|podcast|sound\s*effects|audio\s*test|radio\s*promos",
    re.IGNORECASE,
)
_LIVE: Final = re.compile(
    r"\b(live|bootleg|concert|unplugged|soundboard|sbd|taper|setlist|in\s+concert|"
    r"d\d+t\d+|aud|matrix|fm\s+broadcast|broadcast)\b",
    re.IGNORECASE,
)
_SHOW_DATE: Final = re.compile(
    r"\b(?:19|20)\d{2}[-._](?:0[1-9]|1[0-2])[-._](?:0[1-9]|[12]\d|3[01])\b|"
    r"\b(?:0?[1-9]|1[0-2])[-._](?:0?[1-9]|[12]\d|3[01])[-._](?:\d{2}|(?:19|20)\d{2})\b"
)
_CLASSICAL: Final = re.compile(
    r"\b(bach|mozart|beethoven|chopin|vivaldi|handel|haendel|haydn|schubert|brahms|"
    r"tchaikovsky|tschaikowsky|debussy|ravel|rachmaninoff|rachmaninov|liszt|verdi|puccini|"
    r"wagner|mahler|dvorak|grieg|elgar|pachelbel|satie|prokofiev|stravinsky|"
    r"mendelssohn|schumann|rossini|bizet|saint[- ]saens|faure|orff|albinoni|corelli|telemann|"
    r"purcell|sibelius|shostakovich|mussorgsky|rimsky|offenbach|borodin|smetana|bruckner|"
    r"symphon\w*|sinfonie|concerto|konzert|sonata|sonate|bwv|nocturne|etude|fugue|requiem|"
    r"philharmoni\w*|op\.\s*\d+|k\.\s*\d+|cantata|oratorio|libretto)\b",
    re.IGNORECASE,
)
_VERSION_WORDS: Final = re.compile(
    r"\b(live|remaster\w*|edit|remix\w*|mix|version|acoustic|demo|re-?record\w*|extended|"
    r"single|mono|stereo|instrumental|unplugged|radio|club|dub|take|session|alternate|"
    r"rehearsal|reprise|long)\b",
    re.IGNORECASE,
)
_COMPILATION_ALBUM: Final = re.compile(
    r"\b(hits?|best of|greatest|collection|anthology|essential|gold|platinum|now that'?s|"
    r"billboard|top \d+|hot 100|singles|classics?|ultimate|definitive|very best|number ones|"
    r"#1'?s|retrospective|compilation|the \d{4}s|jukebox|oldies|memories|love songs|ballads|"
    r"party|legends|masters|treasury|time ?life|ronco|k-tel|vol\.?|volume)\b",
    re.IGNORECASE,
)
_SOUNDTRACK: Final = re.compile(
    r"soundtrack|original (?:motion picture|cast|score)|music from|from the (?:motion picture|"
    r"film|movie)|\bost\b|songs from",
    re.IGNORECASE,
)
_NO_ANSWER_NOTE: Final = re.compile(
    r"no reliable match|no match|not found|unidentif|identify by listening|no source|"
    r"no speech|could not|cannot identify|unresolved|unknown",
    re.IGNORECASE,
)


@dataclass(slots=True)
class CauseInput:
    """What :func:`classify` reads: values only (no path)."""

    verdict: str
    baseline: Mapping[str, Any]
    truth: Mapping[str, Any] | None
    cue_title: str | None = None
    cue_artist: str | None = None
    names: str = ""  # the file's and its folder's names, for patterns only (never reported)
    genre: str | None = None
    fingerprint_score: float | None = None
    duration_conflict: bool = False
    note: str = ""


def _is_various(value: object) -> bool:
    return fold(value) in {"variousartists", "various", "va"}


def classify(item: CauseInput) -> tuple[str | None, list[str]]:
    """The primary error cause of a wrong or uncertain row and its attributes.

    A right row has no cause. Content causes (untitled, spoken, live, classical) come first,
    then what differs between the proposal and the right answer: another song (a fingerprint
    collision when a fingerprint matched it, otherwise a text-only match), another act for the
    same song (a cover or sound-alike), another version, another album (by kind), the year,
    and spelling or style alone.
    """

    attributes: list[str] = []
    if item.duration_conflict:
        attributes.append("duration_conflict")
    if item.fingerprint_score is None:
        attributes.append("no_fingerprint_match")
    if item.verdict == "right":
        return None, attributes
    base = item.baseline
    truth = item.truth
    cue_title = str(item.cue_title or "")
    texts = " ".join(
        str(part or "")
        for part in (
            item.names,
            cue_title,
            base.get("title"),
            base.get("album"),
            (truth or {}).get("title"),
            (truth or {}).get("album"),
        )
    )
    if truth and item.cue_title and item.cue_artist:
        cue = {"title": item.cue_title, "artist": item.cue_artist}
        if not matches(cue, truth, "identity") and matches(base, cue, "identity"):
            attributes.append("bad_source_tags")
    primary: str | None = None
    if cue_title.strip() and _UNTITLED.match(cue_title):
        primary = "untitled_numbered"
    elif _SPOKEN_GENRES.search(item.genre or "") or _SPOKEN.search(texts):
        primary = "spoken_non_music"
    elif _SHOW_DATE.search(item.names) or _LIVE.search(texts) or "live" in fold(item.genre):
        primary = "bootleg_live"
    elif _CLASSICAL.search(
        " ".join(
            str(part or "")
            for part in (item.names, cue_title, base.get("title"), (truth or {}).get("title"))
        )
    ) or "classical" in fold(item.genre):
        primary = "classical"
    if truth is None or not truth.get("title"):
        return primary or "no_answer_found", attributes
    if primary is not None:
        return primary, attributes
    same_song = same_title(base.get("title"), truth.get("title"))
    same_act = same_artist(base.get("artist"), truth.get("artist"))
    if not same_song:
        if fold(base.get("title")) and (
            fold(base.get("title")) in fold(truth.get("title"))
            or fold(truth.get("title")) in fold(base.get("title"))
        ):
            return "wrong_version", attributes
        if same_act and title_similarity(base.get("title"), truth.get("title")) >= 0.75:
            return "spelling_or_style", attributes
        if item.fingerprint_score is not None and item.fingerprint_score >= 0.80:
            return "fingerprint_collision", attributes
        return "wrong_song_metadata_only", attributes
    if not same_act:
        return "cover_or_soundalike", attributes
    title_versions = set(_VERSION_WORDS.findall(str(base.get("title") or "").lower())) ^ set(
        _VERSION_WORDS.findall(str(truth.get("title") or "").lower())
    )
    if title_versions:
        return "wrong_version", attributes
    if truth.get("album") and not same_album(base.get("album"), truth.get("album")):
        base_album = str(base.get("album") or "")
        truth_album = str(truth.get("album") or "")
        if "live" in fold(base_album) and "live" not in fold(truth_album):
            return "wrong_version", attributes
        if _SOUNDTRACK.search(base_album) or _SOUNDTRACK.search(truth_album):
            return "wrong_album_soundtrack", attributes
        if (
            _COMPILATION_ALBUM.search(base_album) and not _COMPILATION_ALBUM.search(truth_album)
        ) or (_is_various(base.get("album_artist")) and not _is_various(truth.get("artist"))):
            return "wrong_album_compilation", attributes
        if fold(_EDITION.sub("", base_album)) == fold(_EDITION.sub("", truth_album)) or (
            fold(base_album)
            and fold(truth_album)
            and (fold(base_album) in fold(truth_album) or fold(truth_album) in fold(base_album))
        ):
            return "wrong_album_edition", attributes
        if (
            "single" in base_album.lower()
            or "single" in truth_album.lower()
            or (
                same_title(base_album, truth.get("title"))
                or same_title(truth_album, truth.get("title"))
            )
        ):
            return "wrong_album_single", attributes
        return "wrong_album_other", attributes
    if year_of(truth.get("date")) and year_of(base.get("date")) != year_of(truth.get("date")):
        return "wrong_year", attributes
    return "spelling_or_style", attributes


# ---------------------------------------------------------------------------------------------
# Ground truth from a database (read-only)
# ---------------------------------------------------------------------------------------------

_NON_RESEARCH_RUNS: Final = ("manual-values-v1", "written-twin-v1")
_CUE_SUMMARY: Final = re.compile(r'artist "(?P<artist>.*?)" and title "(?P<title>.*?)"')
_FINGERPRINT_SUMMARY: Final = re.compile(r"recording score (?P<score>[0-9.]+)")


def _opaque(record_id: int) -> str:
    import hashlib

    return "t" + hashlib.sha256(f"ac-{record_id}".encode()).hexdigest()[:12]


def truth_rows(connection: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Every decided research proposal of a database as ground-truth rows, plus population counts.

    A *proposal* is the lead candidate (lowest rank) of a research run. Decisions are people's
    (``origin`` manual) Review decisions and reviewer decisions; Full Auto's own approvals are not
    ground truth. Each (track, proposal) keeps its latest decision.
    """

    decided = decided_proposals(connection)
    leads, runs_by_record, events = decided.leads, decided.runs_by_record, decided.events

    rows: list[dict[str, Any]] = []
    inventory = {
        int(row["id"]): row
        for row in connection.execute(
            "SELECT id, path, title, artist, album, genre, duration_seconds, fingerprint_state, "
            "track_number FROM inventory_records"
        )
    }
    for (record_id, _candidate_id), event in events.items():
        run_id = event.get("run_id")
        lead = None if run_id is None else leads.get(run_id)
        facts = inventory.get(record_id)
        if lead is None:
            rows.append(
                {
                    "track": _opaque(record_id),
                    "record_id": record_id,
                    "score": None,
                    "band": "none",
                    "decision": event["decision"],
                    "verdict": "no_proposal",
                    "baseline": None,
                    "truth": event.get("truth"),
                    "causes": [],
                }
            )
            continue
        decision = event["decision"]
        verdict, truth = judged(lead, event)
        cue_title, cue_artist, fingerprint, conflict = _lead_evidence(connection, lead.candidate_id)
        acoustid = _acoustid_matches(connection, record_id) if lead.score < 0.95 else []
        if fingerprint is None and acoustid:
            same = [score for title, _artist, score in acoustid if same_title(title, lead.title)]
            fingerprint = max(same) if same else None
        names = ""
        if facts is not None:
            path = str(facts["path"]).replace("\\", "/")
            parts = path.rsplit("/", 2)
            names = " ".join(parts[-2:])
        answer = "lead" if verdict == "right" else None
        if verdict == "wrong" and truth and run_id is not None:
            answer = _answer_among_candidates(connection, run_id, lead.candidate_id, truth)
        cause, attributes = classify(
            CauseInput(
                verdict=verdict,
                baseline=lead.values(),
                truth=truth,
                cue_title=cue_title or (None if facts is None else facts["title"]),
                cue_artist=cue_artist or (None if facts is None else facts["artist"]),
                names=names,
                genre=None if facts is None else facts["genre"],
                fingerprint_score=fingerprint,
                duration_conflict=conflict,
                note=str(event.get("note") or ""),
            )
        )
        rows.append(
            {
                "track": _opaque(record_id),
                "record_id": record_id,
                "score": round(lead.score, 4),
                "band": band_of(lead.score),
                "provider": lead.provider,
                "candidate_id": lead.candidate_id,
                "run_id": run_id,
                "decision": decision,
                "verdict": verdict,
                "baseline": lead.values(),
                "truth": truth,
                "cue": {"title": cue_title, "artist": cue_artist},
                "fingerprint_score": fingerprint,
                "duration": None if facts is None else facts["duration_seconds"],
                "causes": [] if cause is None else [cause],
                "attributes": attributes
                + (["fingerprint_disagreed"] if acoustid and fingerprint is None else []),
                "acoustid": {
                    "matches": len(acoustid),
                    "best": max((score for *_rest, score in acoustid), default=None),
                    "truth_among": bool(
                        truth
                        and any(
                            matches({"title": title, "artist": artist}, truth, "identity")
                            for title, artist, _score in acoustid
                        )
                    ),
                },
                "answer_in_candidates": answer,
                "resolvability": resolvability(verdict, truth, str(event.get("note") or "")),
                "decided_at": event["decided_at"],
            }
        )
    population = _population(connection, leads, runs_by_record, events)
    return rows, population


_UNIDENTIFIABLE_NOTE: Final = re.compile(
    r"0-byte|zero[- ]byte|empty file|damaged|truncated|unreadable|no audio|silence|"
    r"no speech|identify by listening|personal|home recording|answering machine|"
    r"not music|noise|corrupt",
    re.IGNORECASE,
)


def resolvability(verdict: str, truth: Mapping[str, Any] | None, note: str) -> str:
    """Whether a track had evidence somewhere (the coordinator's (a)) or none found ((b)).

    ``resolved``: the proposal was right. ``evidence_found``: a person found the right answer
    (so evidence existed in some source). ``unidentifiable``: kept or held for a reason that
    names no identifiable content (damaged, silent, unintelligible, personal). ``unknown``:
    held without an answer, for any other reason.
    """

    if verdict == "right":
        return "resolved"
    if truth and truth.get("title"):
        return "evidence_found"
    if _UNIDENTIFIABLE_NOTE.search(note):
        return "unidentifiable"
    return "unknown"


def _answer_among_candidates(
    connection: sqlite3.Connection,
    run_id: str,
    lead_id: str,
    truth: Mapping[str, Any],
) -> str:
    """Where the right answer was in research's candidate list: ``other_candidate`` (all four
    values), ``same_recording`` (title and artist only) or ``absent``."""

    best = "absent"
    for row in connection.execute(
        "SELECT id, title, artist, album, release_date, original_release_date, provider "
        "FROM identification_candidates "
        "WHERE identification_run_id = ? AND id != ?",
        (run_id, lead_id),
    ):
        if _excluded_provider(str(row["provider"])):
            continue
        values = {
            "title": row["title"],
            "artist": row["artist"],
            "album": row["album"],
            "date": row["original_release_date"] or row["release_date"],
        }
        if matches(values, truth, "full"):
            return "other_candidate"
        if matches(values, truth, "identity"):
            best = "same_recording"
    return best


def _lead_evidence(
    connection: sqlite3.Connection, candidate_id: str
) -> tuple[str | None, str | None, float | None, bool]:
    cue_title = cue_artist = None
    fingerprint: float | None = None
    conflict = False
    for row in connection.execute(
        "SELECT kind, supports, summary FROM candidate_evidence WHERE candidate_id = ?",
        (candidate_id,),
    ):
        kind, summary = row["kind"], str(row["summary"] or "")
        if kind == "deep_research_cue" and cue_title is None:
            match = _CUE_SUMMARY.search(summary)
            if match:
                cue_title, cue_artist = match.group("title"), match.group("artist")
        elif kind == "fingerprint":
            match = _FINGERPRINT_SUMMARY.search(summary)
            if match:
                fingerprint = max(fingerprint or 0.0, float(match.group("score").rstrip(".")))
        elif kind == "duration_integrity" and not row["supports"]:
            conflict = True
    return cue_title, cue_artist, fingerprint, conflict


def _acoustid_matches(
    connection: sqlite3.Connection, record_id: int
) -> list[tuple[str, str, float]]:
    """(title, artist, AcoustID score) of every fingerprint match the track's research stored."""

    found: list[tuple[str, str, float]] = []
    for row in connection.execute(
        """
        SELECT c.title, c.artist, e.summary FROM identification_candidates AS c
        JOIN candidate_evidence AS e ON e.candidate_id = c.id AND e.kind = 'fingerprint'
        WHERE c.inventory_record_id = ? AND c.provider = 'acoustid+musicbrainz'
        """,
        (record_id,),
    ):
        match = _FINGERPRINT_SUMMARY.search(str(row["summary"] or ""))
        if match:
            found.append((row["title"], row["artist"], float(match.group("score").rstrip("."))))
    return found


def _population(
    connection: sqlite3.Connection,
    leads: Mapping[str, Proposal],
    runs_by_record: Mapping[int, Sequence[tuple[str, str]]],
    events: Mapping[tuple[int, str | None], Mapping[str, Any]],
) -> dict[str, Any]:
    """Each track's latest research proposal by band, and how many people decided."""

    decided_records = {record for record, _candidate in events}
    auto_records = {
        int(row[0])
        for row in connection.execute(
            "SELECT DISTINCT inventory_record_id FROM review_decisions WHERE origin = 'full_auto'"
        )
    }
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for record_id, runs in runs_by_record.items():
        lead = leads.get(runs[-1][1])
        if lead is None:
            continue
        band = band_of(lead.score)
        counts[band]["proposals"] += 1
        if record_id in decided_records:
            counts[band]["decided_by_people"] += 1
        elif record_id in auto_records:
            counts[band]["full_auto_only"] += 1
    return {
        name: {
            **dict(counts[name]),
            "decided_share": _ratio(counts[name]["decided_by_people"], counts[name]["proposals"]),
        }
        for name, _low, _high in BANDS
    }


def build_truth(database: Path, out: Path) -> dict[str, Any]:
    """Write ``truth.jsonl`` and ``truth-summary.json`` to ``out`` (refused inside a repo)."""

    out.mkdir(parents=True, exist_ok=True)
    if (out / ".git").exists() or any((parent / ".git").exists() for parent in out.parents):
        raise SystemExit(
            "refused: the ground truth of a library is private; write it outside a repo"
        )
    connection = connect_read_only(database)
    try:
        rows, population = truth_rows(connection)
    finally:
        connection.close()
    with (out / "truth.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary = summarize_truth(rows)
    summary["population"] = population
    (out / "truth-summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return summary


def summarize_truth(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Calibration by band, the decisions, and the causes of the hard set's wrong rows."""

    scored = [row for row in rows if row.get("score") is not None]
    hard = [row for row in scored if float(row["score"]) < HARD_THRESHOLD]
    causes: Counter[str] = Counter()
    attributes: Counter[str] = Counter()
    examples: dict[str, list[str]] = defaultdict(list)
    for row in hard:
        if row.get("verdict") == "right":
            continue
        for cause in row.get("causes") or []:
            causes[cause] += 1
            if len(examples[cause]) < 6:
                base = row.get("baseline") or {}
                truth = row.get("truth") or {}
                examples[cause].append(
                    f"{base.get('artist')} - {base.get('title')} [{base.get('album')}, "
                    f"{year_of(base.get('date'))}] -> "
                    + (
                        f"{truth.get('artist')} - {truth.get('title')} [{truth.get('album')}, "
                        f"{year_of(truth.get('date'))}]"
                        if truth
                        else f"({row.get('decision')})"
                    )
                )
        for attribute in row.get("attributes") or []:
            attributes[attribute] += 1
    return {
        "rows": len(rows),
        "scored_rows": len(scored),
        "no_proposal_rows": len(rows) - len(scored),
        "decisions": dict(Counter(str(row.get("decision")) for row in rows)),
        "bands": band_calibration(scored),
        "calibration": cross_validated_calibration(calibration_pairs(scored)),
        "hard_rows": len(hard),
        "hard_verdicts": dict(Counter(str(row.get("verdict")) for row in hard)),
        "hard_causes": dict(causes.most_common()),
        "hard_attributes": dict(attributes.most_common()),
        "hard_resolvability": dict(Counter(str(row.get("resolvability")) for row in hard)),
        "hard_answer_in_candidates": dict(
            Counter(
                str(row.get("answer_in_candidates"))
                for row in hard
                if row.get("verdict") == "wrong"
            )
        ),
        "hard_wrong_lead_identity_right": sum(
            1
            for row in hard
            if row.get("verdict") == "wrong"
            and row.get("truth")
            and matches(row.get("baseline") or {}, row["truth"], "identity")
        ),
        "levels": {
            level: {
                name: _level_accuracy([row for row in scored if row.get("band") == name], level)
                for name, _low, _high in BANDS
            }
            for level in LEVELS
        },
        "examples": dict(examples),
    }


def _level_accuracy(rows: Sequence[Mapping[str, Any]], level: str) -> float | None:
    """Share of rows with a known answer whose proposal matches it at ``level``."""

    judged = [row for row in rows if row.get("truth") and row.get("baseline")]
    if not judged:
        return None
    right = sum(1 for row in judged if matches(row["baseline"], row["truth"], level))
    return round(right / len(judged), 4)


# ---------------------------------------------------------------------------------------------
# The evidence confidence (0.8.37 part AC2)
# ---------------------------------------------------------------------------------------------


def write_examples(path: Path, examples: Sequence[EvidenceExample]) -> None:
    """Cache the examples (private: the facts name songs; refused inside a repository)."""

    from dataclasses import asdict

    if any((parent / ".git").exists() for parent in path.absolute().parents):
        raise SystemExit("refused: the examples name a library's songs; write them outside a repo")
    with path.open("w", encoding="utf-8") as stream:
        for example in examples:
            stream.write(
                json.dumps(
                    {
                        "facts": asdict(example.facts),
                        "labels": example.labels,
                        "score": example.score,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )


def read_examples(path: Path) -> list[EvidenceExample]:
    from beatneat.application.evidence_confidence import EvidenceFact, FileFacts, ProposalFacts

    examples: list[EvidenceExample] = []
    for row in read_jsonl(path):
        facts = dict(row["facts"])
        facts["evidence"] = tuple(EvidenceFact(**item) for item in facts.get("evidence") or ())
        facts["file"] = None if facts.get("file") is None else FileFacts(**facts["file"])
        examples.append(
            EvidenceExample(ProposalFacts(**facts), dict(row["labels"]), float(row["score"]))
        )
    return examples


def _digest(weights: Mapping[str, Any], calibration: Mapping[str, Any]) -> str:
    from beatneat.application.accuracy_truth import model_digest

    return model_digest(weights, calibration)


def write_model_module(path: Path, model: Any) -> None:
    """Write the fitted model as the module the app reads (aggregate numbers only)."""

    body = json.dumps(model.document(), indent=1, sort_keys=True)
    text = (
        '"""The fitted evidence confidence (generated by ``scripts/accuracy_eval.py\n'
        "fit-evidence``, then ``ruff format``; do not edit).\n\n"
        f"Fitted on {model.fitted_on:,} decided proposals. It holds "
        "aggregate numbers only:\nlogistic weights per field and the isotonic map of their "
        'output.\n"""\n\n'
        "from typing import Any, Final\n\n"
        f"MODEL: Final[dict[str, Any]] = {body}\n"
    )
    path.write_text(text, encoding="utf-8", newline="\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    truth_cmd = sub.add_parser("truth", help="build the ground truth from a database (read-only)")
    truth_cmd.add_argument("--database", type=Path, required=True)
    truth_cmd.add_argument("--out", type=Path, required=True)
    score_cmd = sub.add_parser("score", help="score configurations against a ground truth")
    score_cmd.add_argument("--truth", type=Path, required=True)
    score_cmd.add_argument("--predictions", action="append", default=[], metavar="NAME=PATH")
    score_cmd.add_argument("--level", choices=LEVELS, default="full")
    score_cmd.add_argument("--band-by", choices=("baseline", "prediction"), default="baseline")
    score_cmd.add_argument("--hard", action="store_true")
    score_cmd.add_argument("--hard-threshold", type=float, default=HARD_THRESHOLD)
    score_cmd.add_argument("--accept-threshold", type=float)
    score_cmd.add_argument("--out", type=Path)
    calibrate_cmd = sub.add_parser("calibrate", help="isotonic calibration of the score")
    calibrate_cmd.add_argument("--truth", type=Path, required=True)
    calibrate_cmd.add_argument("--out", type=Path, required=True)
    evidence_cmd = sub.add_parser("fit-evidence", help="fit the evidence confidence (read-only)")
    evidence_cmd.add_argument("--truth", type=Path, required=True)
    evidence_cmd.add_argument("--database", type=Path, required=True)
    evidence_cmd.add_argument("--out", type=Path, required=True)
    evidence_cmd.add_argument("--write-model", type=Path)
    evidence_cmd.add_argument("--folds", type=int, default=5)
    evidence_cmd.add_argument(
        "--examples",
        type=Path,
        help="a private cache of the decided proposals' facts: read when it exists, else "
        "written after reading the database (keep it outside the repository)",
    )
    args = parser.parse_args(argv)

    if args.command == "fit-evidence":
        if args.examples is not None and args.examples.is_file():
            examples = read_examples(args.examples)
        else:
            connection = connect_read_only(args.database)
            try:
                examples = evidence_examples(connection, read_jsonl(args.truth))
            finally:
                connection.close()
            if args.examples is not None:
                write_examples(args.examples, examples)
        try:
            report, model = fit_evidence(examples, folds=args.folds)
        except ValueError as exc:
            evidence_cmd.error(str(exc))
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        if args.write_model:
            write_model_module(args.write_model, model)
        print(json.dumps(report["evaluation"], indent=2))
        return 0

    if args.command == "truth":
        summary = build_truth(args.database, args.out)
        print(json.dumps(summary["bands"], indent=2))
        return 0
    if args.command == "score":
        rows = read_jsonl(args.truth)
        if args.hard:
            rows = hard_set(rows, args.hard_threshold)
        configurations: dict[str, dict[str, dict[str, Any]]] = {
            "baseline": baseline_predictions(rows)
        }
        for item in args.predictions:
            name, _sep, path = item.partition("=")
            if not path:
                parser.error(f"--predictions takes NAME=PATH, not {item!r}")
            configurations[name] = {
                str(row["track"]): row for row in read_jsonl(Path(path)) if "track" in row
            }
        report: dict[str, Any] = {"tracks": len(rows), "configurations": {}}
        base = configurations["baseline"]
        for name, predictions in configurations.items():
            result = score(
                rows,
                predictions,
                level=args.level,
                band_by=args.band_by,
                accept_threshold=args.accept_threshold,
            )
            result["gain_vs_baseline"] = gain(rows, base, predictions, level=args.level)
            report["configurations"][name] = result
        text = json.dumps(report, indent=2)
        if args.out:
            args.out.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0
    rows = read_jsonl(args.truth)
    pairs = calibration_pairs(rows)
    blocks = isotonic_fit(pairs)
    document = {
        "blocks": [{"low": low, "high": high, "value": value} for low, high, value in blocks],
        "evaluation": cross_validated_calibration(pairs),
        "bands": band_calibration(rows),
    }
    args.out.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(document["evaluation"], indent=2))
    return 0


def hard_set(
    rows: Iterable[Mapping[str, Any]], threshold: float = HARD_THRESHOLD
) -> list[Mapping[str, Any]]:
    return [row for row in rows if row.get("score") is not None and float(row["score"]) < threshold]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


if __name__ == "__main__":
    sys.exit(main())
