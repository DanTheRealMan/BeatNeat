"""0.8.35 (part QD): the content-class audit classifies in worker processes with exactly the
results of the 0.8.34 loop (``application/content_classes``).

The names' verdicts of every file are worked in worker processes, then the files are finished in
order: the same files measured (the first ``signal_limit`` the names leave open, their audio read
in worker processes), the same classes, sources, titles, transcripts and counts. The reference
below is the 0.8.34 loop, kept here verbatim.
"""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update

from beatneat.application import parallel_work
from beatneat.application.content_classes import (
    MAX_TRANSCRIPTS,
    SPEECH_CLASSES,
    ContentClassAuditor,
    ContentItem,
    ContentRecord,
    content_policy,
    is_untitled,
    load_records,
)
from beatneat.application.content_speech import SpeechAvailability, Transcript
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain import content_class as cc

FOLDERS = ("Comedy", "_Comedy", "Unfiled", "TestTones", "Rock", "Voice Memos", "Radio", "TV")
NAMES = (
    "The Simpsons - Genitals",
    "UNTITLED1",
    "Track 03",
    "Test Tones - 100 Hz",
    "Journey - Escape",
    "30",
    "Grandma birthday",
    "WKRP station ID",
    "Cheers theme",
    "Budweiser commercial",
)
ARTISTS = (None, "The Simpsons", "Journey", "Unknown Artist", "Mom")
GENRES = (None, "Comedy", "Rock", "Soundtrack", "Spoken Word", "Other")
DURATIONS = (None, 1.5, 3.5, 12.0, 40.0, 95.0, 240.0, 900.0)


def _measured(path: Path) -> cc.SignalFacts | None:
    """A picklable stand-in for the ffmpeg signal reader: a fixed answer per file name."""

    key = sum(path.name.encode("utf-8")) % 4
    if key == 0:
        return None
    return cc.SignalFacts(speech_share=0.25 * key, test_signal=None, dominant_hz=100.0 * key)


class _Speech:
    def __init__(self) -> None:
        self.paths: list[Path] = []

    def availability(self) -> SpeechAvailability:
        return SpeechAvailability(True, "fake", "ready", "fake-model")

    def transcribe(self, path: Path, *, max_seconds: float = 40.0) -> Transcript:
        self.paths.append(path)
        if path.name.startswith("UNTITLED1") and len(self.paths) % 3 == 0:
            raise OSError("decoder busy")
        return Transcript("Have you ever seen a grown man naked?", "en", "fake")


def _library(tmp_path: Path, count: int) -> SessionFactory:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    combos = itertools.islice(
        itertools.cycle(itertools.product(FOLDERS, NAMES, ARTISTS, GENRES, DURATIONS)),
        0,
        count * 7,
        7,
    )
    with session_factory.begin() as session:
        repository = InventoryRepository(session)
        for index, (folder, name, artist, genre, duration) in enumerate(combos):
            path = tmp_path / folder / f"{name} {index:04d}.mp3"
            record = repository.upsert_discovered_file(
                path=path, size_bytes=100, modified_time_ns=1, status="ok"
            )
            title = None if index % 5 == 0 else name.split(" - ")[-1]
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.id == record.id)
                .values(
                    title=title,
                    artist=artist,
                    genre=genre,
                    duration_seconds=duration,
                    album=folder if index % 3 else None,
                    recording_confidence_band="certain" if index % 11 == 0 else "unmatched",
                )
            )
    return session_factory


def _settings() -> UserSettings:
    return UserSettings().model_copy(
        update={
            "content_class_detection": "names_and_signal",
            "content_personal_recordings": "hold",
        }
    )


def _serial_0834(
    auditor: ContentClassAuditor,
    policy: Any,
    records: list[ContentRecord],
    *,
    signal_limit: int,
    reader: Any,
    transcriber: Any,
) -> tuple[list[ContentItem], dict[str, Any]]:
    """The 0.8.34 loop of ``ContentClassAuditor.classify`` (detection names_and_signal)."""

    items: list[ContentItem] = []
    measured = 0
    signal_skipped = 0
    transcripts = 0
    transcript_problem: str | None = None
    speech_available = transcriber is not None
    for record in records:
        facts = record.facts()
        classification = cc.classify(
            facts,
            personal_detection=policy.personal_detection,
            personal_name_words=policy.personal_name_words,
        )
        signal = None
        if not classification.personal and auditor._wants_signal(record, classification):
            if measured < signal_limit:
                signal = reader(Path(record.path))
                measured += 1
                if signal is not None:
                    facts = record.facts(signal)
                    classification = cc.classify(
                        facts,
                        personal_detection=policy.personal_detection,
                        personal_name_words=policy.personal_name_words,
                    )
            else:
                signal_skipped += 1
        untitled = is_untitled(record)
        transcript = None
        if (
            speech_available
            and untitled
            and cc.name_parts(record.path, record.title)[0] is None
            and not classification.personal
            and classification.content_class in SPEECH_CLASSES
            and classification.speech is not False
            and transcripts < MAX_TRANSCRIPTS
        ):
            try:
                transcript = transcriber.transcribe(Path(record.path))
                transcripts += 1
            except Exception as error:
                transcript_problem = f"{type(error).__name__}: {error}"[:300]
        source = cc.source_of(facts, clip_credit=policy.grouping.clip_credit)
        items.append(
            ContentItem(
                record=record,
                classification=classification,
                source=None if classification.personal else source,
                title=None if classification.personal else cc.clip_title(facts),
                signal=signal,
                transcript=transcript,
                untitled=untitled,
            )
        )
    return items, {
        "signal_measured": measured,
        "signal_skipped_over_limit": signal_skipped,
        "signal_reader": "ffmpeg",
        "transcripts": transcripts,
        "speech_recognition": (
            "ready" if speech_available else (transcript_problem or "not requested")
        ),
    }


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Any:
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    yield
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)


@pytest.mark.parametrize("signal_limit", [0, 7, 2_000])
def test_parallel_classification_equals_the_0834_loop(tmp_path: Path, signal_limit: int) -> None:
    session_factory = _library(tmp_path, 400)
    policy = content_policy(_settings())
    records = load_records(session_factory)
    reference_auditor = ContentClassAuditor(session_factory, policy, signal_reader=_measured)
    reference = _serial_0834(
        reference_auditor,
        policy,
        records,
        signal_limit=signal_limit,
        reader=_measured,
        transcriber=_Speech(),
    )

    results = []
    for processes in (1, 2):
        auditor = ContentClassAuditor(
            session_factory,
            policy,
            signal_reader=_measured,
            transcriber=_Speech(),
            processes=processes,
        )
        results.append(auditor.classify(records, signal_limit=signal_limit, transcribe=True))
        if processes == 2:
            assert auditor.parallel_stats.items_in_workers == len(records)

    assert results[0] == reference
    assert results[1] == reference
    classes = {item.classification.content_class for item in reference[0]}
    assert "personal" in classes and len(classes) >= 4
    if signal_limit:
        assert reference[1]["signal_measured"] > 0


def test_the_audit_document_is_the_same_with_worker_processes(tmp_path: Path) -> None:
    session_factory = _library(tmp_path, 300)
    policy = content_policy(_settings())
    documents = [
        ContentClassAuditor(
            session_factory, policy, signal_reader=_measured, processes=processes
        ).audit(limit=2_000, include_music=True, signal_limit=25)
        for processes in (1, 2)
    ]
    assert documents[0] == documents[1]
    assert documents[0]["files_read"] == 300


def test_a_reader_that_cannot_cross_is_read_here(tmp_path: Path) -> None:
    session_factory = _library(tmp_path, 120)
    policy = content_policy(_settings())
    calls: list[str] = []

    def closure(path: Path) -> cc.SignalFacts | None:
        calls.append(path.name)
        return _measured(path)

    expected = ContentClassAuditor(session_factory, policy, signal_reader=_measured).classify(
        load_records(session_factory), signal_limit=40
    )
    found = ContentClassAuditor(
        session_factory, policy, signal_reader=closure, processes=2
    ).classify(load_records(session_factory), signal_limit=40)

    assert found == expected
    assert len(calls) == expected[1]["signal_measured"]


def test_a_cancel_stops_the_classification(tmp_path: Path) -> None:
    session_factory = _library(tmp_path, 60)
    policy = content_policy(_settings())
    items, measured = ContentClassAuditor(
        session_factory, policy, signal_reader=_measured, is_cancelled=lambda: True, processes=2
    ).classify(load_records(session_factory))
    assert items == []
    assert measured["signal_measured"] == 0


def test_the_measured_files_are_read_within_the_read_lanes(tmp_path: Path) -> None:
    session_factory = _library(tmp_path, 120)
    policy = content_policy(_settings())
    bounded = ContentClassAuditor(
        session_factory, policy, signal_reader=_measured, processes=2, read_processes=1
    )
    assert bounded._read_processes == 1
    assert ContentClassAuditor(session_factory, policy, processes=2)._read_processes == 2
    expected = ContentClassAuditor(session_factory, policy, signal_reader=_measured).classify(
        load_records(session_factory), signal_limit=40
    )
    assert bounded.classify(load_records(session_factory), signal_limit=40) == expected
