"""0.8.37 part AC: the accuracy evaluation harness (scripts/accuracy_eval.py).

Synthetic fixtures only: a hand-built ground truth and predictions, and a tiny SQLite database
with the tables the ground-truth builder reads (no production data).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from scripts import accuracy_eval as ae


def _row(track: str, score: float, verdict: str, baseline: dict, truth: dict | None, causes=()):
    return {
        "track": track,
        "score": score,
        "verdict": verdict,
        "baseline": baseline,
        "truth": truth,
        "causes": list(causes),
    }


SONG = {"title": "Plush", "artist": "Stone Temple Pilots", "album": "Core", "date": "1992-09-29"}
REISSUE = dict(SONG, date="2017-09-29")


def test_matching_levels_ignore_style_and_credit_forms() -> None:
    proposal = {
        "title": "Plush (Remastered)",
        "artist": "The Stone Temple Pilots feat. Nobody",
        "album": "Core (Deluxe Edition)",
        "date": "1992",
    }
    assert ae.matches(proposal, SONG, "identity")
    assert ae.matches(proposal, SONG, "release")
    assert ae.matches(proposal, SONG, "full")
    assert not ae.matches(REISSUE, SONG, "full")
    assert ae.matches(REISSUE, SONG, "release")
    assert ae.same_artist("Kevin Rowland & Dexys Midnight Runners", "Dexys Midnight Runners")
    assert not ae.same_artist("Booker T. & the MG's", "Lee Dorsey")
    with pytest.raises(ValueError):
        ae.matches(SONG, SONG, "album")


def test_bands_cover_the_unit_interval() -> None:
    assert ae.band_of(0.0) == "<50"
    assert ae.band_of(0.5) == "50-70"
    assert ae.band_of(0.8499) == "70-85"
    assert ae.band_of(0.85) == "85-95"
    assert ae.band_of(0.99) == "95+"
    assert ae.band_of(1.0) == "95+"
    assert ae.band_of(None) == "none"


def test_score_counts_precision_recall_and_share_resolved_per_band_and_cause() -> None:
    rows = [
        _row("a", 0.40, "wrong", REISSUE, SONG, ["wrong_year"]),
        _row("b", 0.60, "right", SONG, SONG),
        _row("c", 0.75, "uncertain", SONG, None, ["no_answer_found"]),
        _row("d", 0.90, "wrong", {**SONG, "album": "Thank You"}, SONG, ["wrong_album_other"]),
    ]
    baseline = ae.baseline_predictions(rows)
    result = ae.score(rows, baseline)
    assert result["overall"]["tracks"] == 4
    assert result["overall"]["resolved"] == 4
    assert result["overall"]["correct"] == 1
    assert result["overall"]["incorrect"] == 2
    assert result["overall"]["unknown"] == 1
    assert result["overall"]["precision"] == pytest.approx(1 / 3, abs=1e-4)
    # Answerable: a, b and d have an answer; c has none.
    assert result["overall"]["recall"] == pytest.approx(1 / 3, abs=1e-4)
    assert result["bands"]["<50"]["incorrect"] == 1
    assert result["causes"]["wrong_year"]["incorrect"] == 1

    improved = {
        "a": {"track": "a", "proposal": SONG, "score": 0.97, "sources": ["catalog"]},
        "b": {"track": "b", "proposal": SONG, "score": 0.9, "sources": ["catalog"]},
        "d": {"track": "d", "proposal": None, "score": None, "sources": []},
    }
    better = ae.score(rows, improved)
    assert better["overall"]["correct"] == 2
    assert better["overall"]["incorrect"] == 0
    assert better["overall"]["share_resolved"] == 0.5
    assert better["overall"]["precision"] == 1.0
    assert ae.gain(rows, baseline, improved) == {
        "fixed": 1,
        "kept_correct": 1,
        "still_not_correct": 2,
    }
    gated = ae.score(rows, improved, accept_threshold=0.95)
    assert gated["overall"]["resolved"] == 1


def test_outcome_without_a_known_answer_uses_the_verdict_of_the_same_proposal() -> None:
    row = _row("x", 0.7, "wrong", REISSUE, None)
    assert ae.outcome_of(row, REISSUE) == "incorrect"
    assert ae.outcome_of(row, SONG) == "unknown"
    assert ae.outcome_of(row, None) == "unresolved"


def test_isotonic_fit_is_monotone_and_pools_ties() -> None:
    pairs = [(0.1, 0), (0.2, 1), (0.3, 0), (0.9, 1), (0.9, 0), (0.95, 1)]
    blocks = ae.isotonic_fit(pairs)
    values = [value for _low, _high, value in blocks]
    assert values == sorted(values)
    assert ae.calibrated(0.9, blocks) == pytest.approx(0.5)
    assert ae.calibrated(0.0, blocks) == blocks[0][2]
    assert ae.calibrated(2.0, blocks) == blocks[-1][2]
    assert ae.isotonic_fit([]) == []
    assert ae.expected_calibration_error([(0.9, 1), (0.9, 0)]) == pytest.approx(0.4)
    evaluation = ae.cross_validated_calibration([(i / 40, int(i > 20)) for i in range(40)])
    assert evaluation["isotonic_ece_cv"] <= evaluation["raw_ece"] + 0.2


def test_classify_names_the_cause_of_a_wrong_row() -> None:
    def cause(baseline, truth, **extra):
        item = ae.CauseInput(verdict="wrong", baseline=baseline, truth=truth, **extra)
        return ae.classify(item)[0]

    assert cause(REISSUE, SONG) == "wrong_year"
    assert cause({**SONG, "album": "The Best of Stone Temple Pilots"}, SONG) == (
        "wrong_album_compilation"
    )
    assert cause({**SONG, "artist": "Some Tribute Band"}, SONG) == "cover_or_soundalike"
    assert cause({**SONG, "title": "Plush (Acoustic)"}, SONG) == "wrong_version"
    assert cause({**SONG, "title": "Sex Type Thing"}, SONG, fingerprint_score=0.97) == (
        "fingerprint_collision"
    )
    assert cause({**SONG, "title": "Sex Type Thing"}, SONG) == "wrong_song_metadata_only"
    assert cause(SONG, None, names="gd1977-05-08 d1t03.flac") == "bootleg_live"
    assert cause(SONG, SONG | {"title": "Track 3"}, cue_title="Track 03") == "untitled_numbered"
    assert cause(SONG, None) == "no_answer_found"
    right = ae.classify(ae.CauseInput(verdict="right", baseline=SONG, truth=SONG))
    assert right[0] is None
    tags = ae.classify(
        ae.CauseInput(
            verdict="wrong",
            baseline={**SONG, "title": "Creep"},
            truth=SONG,
            cue_title="Creep",
            cue_artist="Stone Temple Pilots",
        )
    )
    assert "bad_source_tags" in tags[1]


def test_resolvability_separates_found_evidence_from_unidentifiable() -> None:
    assert ae.resolvability("right", SONG, "") == "resolved"
    assert ae.resolvability("wrong", SONG, "") == "evidence_found"
    assert ae.resolvability("uncertain", None, "0-byte file, damaged") == "unidentifiable"
    assert ae.resolvability("uncertain", None, "held for a cover") == "unknown"


def _database(path: Path) -> Path:
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE inventory_records (id INTEGER PRIMARY KEY, path TEXT, title TEXT,
            artist TEXT, album TEXT, genre TEXT, duration_seconds REAL, fingerprint_state TEXT,
            track_number INTEGER);
        CREATE TABLE identification_runs (id TEXT PRIMARY KEY, inventory_record_id INTEGER,
            created_at TEXT);
        CREATE TABLE identification_candidates (id TEXT PRIMARY KEY,
            inventory_record_id INTEGER, identification_run_id TEXT, provider TEXT, title TEXT,
            artist TEXT, album TEXT, release_date TEXT, original_release_date TEXT,
            confidence_score REAL, rank INTEGER,
            provider_release_id TEXT, album_artist TEXT);
        CREATE TABLE candidate_evidence (id INTEGER PRIMARY KEY, candidate_id TEXT, kind TEXT,
            supports INTEGER, summary TEXT);
        CREATE TABLE review_decisions (sequence INTEGER PRIMARY KEY, inventory_record_id INTEGER,
            candidate_id TEXT, decision TEXT, reason TEXT, provider TEXT, proposed_title TEXT,
            proposed_artist TEXT, proposed_album TEXT, proposed_date TEXT,
            confidence_score REAL, decided_at TEXT, origin TEXT);
        CREATE TABLE reviewer_decisions (sequence INTEGER PRIMARY KEY, id TEXT,
            inventory_record_id INTEGER, kind TEXT, document TEXT, note TEXT, decided_at TEXT);
        CREATE TABLE reviewer_decision_events (sequence INTEGER PRIMARY KEY, decision_id TEXT,
            event TEXT);
        """
    )
    for record in (1, 2, 3, 4):
        connection.execute(
            "INSERT INTO inventory_records VALUES (?, ?, 'Plush', 'Stone Temple Pilots', 'Core',"
            " 'Rock', 313.0, 'ready', 1)",
            (record, f"X:/Music/Album {record}/01 Plush.mp3"),
        )
        connection.execute(
            "INSERT INTO identification_runs VALUES (?, ?, '2026-11-01 00:00:00')",
            (f"run{record}", record),
        )
    candidates = [
        ("c1", 1, "run1", 0.60, "Core", "1992-09-29", 1),
        ("c2", 2, "run2", 0.70, "Core", "2017-09-29", 1),
        ("c2b", 2, "run2", 0.50, "Core", "1992-09-29", 2),
        ("c3", 3, "run3", 0.90, "Thank You", "2003", 1),
        ("c4", 4, "run4", 0.40, "Core", "1992", 1),
    ]
    for cid, record, run, score, album, date, rank in candidates:
        connection.execute(
            "INSERT INTO identification_candidates VALUES (?, ?, ?, 'musicbrainz-deep-research',"
            " 'Plush', 'Stone Temple Pilots', ?, ?, NULL, ?, ?, NULL, NULL)",
            (cid, record, run, album, date, score, rank),
        )
        connection.execute(
            "INSERT INTO candidate_evidence (candidate_id, kind, supports, summary) VALUES (?,"
            " 'deep_research_cue', 1, 'Parsed current tags as artist \"Stone Temple Pilots\" and"
            ' title "Plush".\')',
            (cid,),
        )
    decisions = [
        (1, "c1", "approved", None, "musicbrainz-deep-research", "Core", "1992-09-29"),
        (2, "x2", "approved", None, "manual-values", "Core", "1992-09-29"),
        (3, "x3", "approved", None, "manual-values", "Core", "1992-09-29"),
    ]
    for record, cid, decision, reason, provider, album, date in decisions:
        connection.execute(
            "INSERT INTO review_decisions (inventory_record_id, candidate_id, decision, reason,"
            " provider, proposed_title, proposed_artist, proposed_album, proposed_date,"
            " confidence_score, decided_at, origin) VALUES (?, ?, ?, ?, ?, 'Plush',"
            " 'Stone Temple Pilots', ?, ?, 0.5, '2026-11-02 00:00:00', 'manual')",
            (record, cid, decision, reason, provider, album, date),
        )
    connection.execute(
        "INSERT INTO reviewer_decisions (id, inventory_record_id, kind, document, note, decided_at)"
        " VALUES ('dddddddd-0000-0000-0000-000000000000', 4, 'hold', '{}',"
        " 'no speech recognised; identify by listening', '2026-11-02 00:00:00')"
    )
    connection.commit()
    connection.close()
    return path


def test_truth_builder_reads_decisions_read_only(tmp_path: Path) -> None:
    database = _database(tmp_path / "inventory.sqlite3")
    before = database.read_bytes()
    out = tmp_path / "truth"
    summary = ae.build_truth(database, out)
    assert database.read_bytes() == before
    rows = {row["record_id"]: row for row in ae.read_jsonl(out / "truth.jsonl")}
    assert rows[1]["verdict"] == "right" and rows[1]["decision"] == "approved"
    assert rows[2]["verdict"] == "wrong" and rows[2]["causes"] == ["wrong_year"]
    assert rows[2]["answer_in_candidates"] == "other_candidate"
    assert rows[3]["verdict"] == "wrong" and rows[3]["causes"] == ["wrong_album_other"]
    assert rows[4]["verdict"] == "uncertain"
    assert rows[4]["resolvability"] == "unidentifiable"
    assert all("path" not in row for row in rows.values())
    assert all(str(row["track"]).startswith("t") for row in rows.values())
    assert summary["hard_rows"] == 3
    assert summary["bands"]["50-70"]["right"] == 1
    assert json.loads((out / "truth-summary.json").read_text(encoding="utf-8"))["rows"] == 4


def test_truth_builder_refuses_an_output_inside_a_repository(tmp_path: Path) -> None:
    database = _database(tmp_path / "inventory.sqlite3")
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(SystemExit):
        ae.build_truth(database, tmp_path / "repo" / "truth")


def test_cli_scores_and_calibrates(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    truth = tmp_path / "truth.jsonl"
    rows = [
        _row("a", 0.40, "wrong", REISSUE, SONG, ["wrong_year"]),
        _row("b", 0.60, "right", SONG, SONG),
        _row("c", 0.90, "right", SONG, SONG),
    ]
    truth.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    predictions = tmp_path / "p.jsonl"
    predictions.write_text(
        json.dumps({"track": "a", "proposal": SONG, "score": 0.9, "sources": ["x"]}) + "\n",
        encoding="utf-8",
    )
    report = tmp_path / "report.json"
    assert (
        ae.main(
            [
                "score",
                "--truth",
                str(truth),
                "--predictions",
                f"proto={predictions}",
                "--hard",
                "--out",
                str(report),
            ]
        )
        == 0
    )
    document = json.loads(report.read_text(encoding="utf-8"))
    assert document["tracks"] == 2
    assert document["configurations"]["proto"]["gain_vs_baseline"]["fixed"] == 1
    calibration = tmp_path / "calibration.json"
    assert ae.main(["calibrate", "--truth", str(truth), "--out", str(calibration)]) == 0
    assert "blocks" in json.loads(calibration.read_text(encoding="utf-8"))
    capsys.readouterr()
    with pytest.raises(SystemExit):
        ae.main(["score", "--truth", str(truth), "--predictions", "nopath"])


def test_truth_builder_compares_the_date_review_proposes(tmp_path: Path) -> None:
    """The proposal's date is the candidate's original release date when research found one
    (what Review proposes and a write takes), else the release's own date."""

    database = _database(tmp_path / "inventory.sqlite3")
    connection = sqlite3.connect(database)
    connection.execute(
        "UPDATE identification_candidates SET original_release_date = '1992-09-29' WHERE id = 'c2'"
    )
    connection.commit()
    connection.close()
    ae.build_truth(database, tmp_path / "truth")
    rows = {row["record_id"]: row for row in ae.read_jsonl(tmp_path / "truth" / "truth.jsonl")}
    assert rows[2]["baseline"]["date"] == "1992-09-29"
    assert rows[2]["verdict"] == "right"


# -- 0.8.37 part AC2: fit-evidence ---------------------------------------------------------------


def _evidence_examples(count: int = 400) -> list:
    import random

    from beatneat.application.evidence_confidence import EvidenceFact, ProposalFacts

    rng = random.Random(3)
    examples = []
    for index in range(count):
        strong = index % 2 == 0
        evidence = (EvidenceFact("original_album_web_search", True, "Wikidata"),) if strong else ()
        if index % 4 < 2:
            evidence += (EvidenceFact("exact_source_edition", True, "MusicBrainz exact edition"),)
        if index % 8 < 4:
            evidence += (EvidenceFact("lyrics_match", strong, "LRCLIB"),)
        if index % 16 < 8:
            evidence += (
                EvidenceFact.from_candidate_evidence(
                    "ai_research_report",
                    strong,
                    "AI research report",
                    "https://example.org/edition",
                ),
            )
        right = int(rng.random() < (0.97 if strong else 0.4))
        facts = ProposalFacts(
            provider="acoustid+musicbrainz" if strong else "musicbrainz-deep-research",
            score=0.9 if strong else 0.7,
            title="Sample track",
            artist="Fixture artist",
            album="Fixture album",
            date="2000",
            evidence=evidence,
        )
        examples.append(
            ae.EvidenceExample(
                facts, {"song": max(right, int(strong)), "album": right, "date": right}, facts.score
            )
        )
    return examples


def test_fit_evidence_evaluates_and_names_its_model(tmp_path: Path) -> None:
    from beatneat.application.evidence_confidence import default_model, evidence_confidence

    examples = _evidence_examples()
    report, model = ae.fit_evidence(examples, folds=4)
    evaluation = report["evaluation"]["all"]
    assert evaluation["examples"] == 400
    assert evaluation["date"]["auc"] > 0.7
    assert set(evaluation["date_thresholds"]) == {"0.80", "0.85", "0.90", "0.95", "0.98"}
    assert model.name.startswith("evidence-v1-400-") and model.fitted_on == 400
    assert set(model.weights) == {"song", "album", "date"}
    assert {
        "item:ai_research_report:other:+",
        "item:exact_source_edition:musicbrainz:+",
        "item:lyrics_match:lyrics:+",
    } <= model.weights["date"].keys()
    assert report["baseline"]["model"] == default_model().name
    confident = [
        example.labels["date"]
        for example in examples
        if evidence_confidence(example.facts).confident["date"]
    ]
    assert report["baseline"]["all"]["date"] == {
        "share": round(len(confident) / len(examples), 4),
        "count": len(confident),
        "precision": round(sum(confident) / len(confident), 4) if confident else None,
    }
    assert report["baseline"]["hard"]["examples"] == 200

    module = tmp_path / "evidence_confidence_model.py"
    ae.write_model_module(module, model)
    namespace: dict = {}
    exec(compile(module.read_text(encoding="utf-8"), str(module), "exec"), namespace)
    assert namespace["MODEL"]["name"] == model.name

    cache = tmp_path / "examples.jsonl"
    ae.write_examples(cache, examples[:3])
    again = ae.read_examples(cache)
    assert [item.facts for item in again] == [item.facts for item in examples[:3]]
    assert [item.labels for item in again] == [item.labels for item in examples[:3]]


def test_evidence_examples_read_the_candidates_and_their_evidence(tmp_path: Path) -> None:
    from beatneat.application.evidence_confidence import features

    database = tmp_path / "inventory.sqlite3"
    connection = sqlite3.connect(database)
    connection.executescript(
        """
        CREATE TABLE identification_candidates (id TEXT PRIMARY KEY, identification_run_id TEXT,
            provider TEXT, title TEXT, artist TEXT, album TEXT, album_artist TEXT,
            release_date TEXT, original_release_date TEXT, confidence_score REAL,
            recording_confidence_score REAL, release_confidence_score REAL, rank INTEGER,
            why_json TEXT);
        CREATE TABLE candidate_evidence (id INTEGER PRIMARY KEY, candidate_id TEXT, kind TEXT,
            supports INTEGER, source TEXT, source_url TEXT);
        INSERT INTO identification_candidates VALUES ('c1', 'run1', 'acoustid+musicbrainz',
            'Plush', 'Stone Temple Pilots', 'Core', NULL, '1992-09-29', NULL, 0.8, 0.8, 0.48, 1,
            NULL);
        INSERT INTO identification_candidates VALUES ('c2', 'run1', 'musicbrainz-deep-research',
            'Plush', 'Stone Temple Pilots', 'Thank You', NULL, '2003', NULL, 0.7, 0.7, 0.3, 2,
            NULL);
        INSERT INTO candidate_evidence (candidate_id, kind, supports, source, source_url) VALUES
            ('c1', 'duration_integrity', 1, 'MusicBrainz', NULL),
            ('c1', 'exact_source_edition', 1, 'MusicBrainz exact edition', NULL),
            ('c1', 'lyrics_match', 1, 'LRCLIB', NULL),
            ('c1', 'ai_research_report', 1, 'AI research report', 'https://example.org/edition'),
            ('c1', 'ai_research_report', 0, 'AI research report', 'https://deezer.com/album/123'),
            ('c1', 'ai_research_report', 0, 'AI research report', NULL);
        """
    )
    connection.commit()
    connection.close()
    rows = [
        {
            "track": "t1",
            "candidate_id": "c1",
            "verdict": "wrong",
            "score": 0.8,
            "baseline": dict(SONG, album="Core", date="1992-09-29"),
            "truth": dict(SONG, date="1992-09-29", album="Thank You"),
        },
        {"track": "t2", "candidate_id": "c2", "verdict": "uncertain", "baseline": SONG},
    ]
    read = ae.connect_read_only(database)
    try:
        examples = ae.evidence_examples(read, rows)
    finally:
        read.close()
    assert len(examples) == 1
    (example,) = examples
    assert example.labels == {"song": 1, "album": 0, "date": 0}
    assert example.facts.candidates == 2 and example.facts.alternatives == 1
    assert example.facts.evidence[0].kind == "duration_integrity"
    assert example.hard
    inputs = features(example.facts)
    assert inputs["item:exact_source_edition:musicbrainz:+"] == 1
    assert inputs["item:lyrics_match:lyrics:+"] == 1
    assert inputs["item:ai_research_report:other:+"] == 1
    assert "item:ai_research_report:other:-" not in inputs
