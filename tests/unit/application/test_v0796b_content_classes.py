"""0.7.96 part B: the content-class audit and groupings over a library database, and
personal recordings kept out of research (application/content_classes.py, ruling ct)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import update
from tests.unit.application.test_library_processing import Cancellation

from beatneat.application.content_classes import (
    ContentClassAuditor,
    content_policy,
    personal_recording_reasons,
)
from beatneat.application.content_speech import SpeechAvailability, Transcript
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.content_class import SignalFacts

DASH = chr(0x2013)


def _library(tmp_path: Path, rows: list[dict[str, object]]) -> SessionFactory:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        repository = InventoryRepository(session)
        for row in rows:
            path = Path(str(row["path"]))
            record = repository.upsert_discovered_file(
                path=path, size_bytes=100, modified_time_ns=1, status="ok"
            )
            values = {key: value for key, value in row.items() if key != "path"}
            if values:
                session.execute(
                    update(InventoryRecordModel)
                    .where(InventoryRecordModel.id == record.id)
                    .values(**values)
                )
    return session_factory


def _p(tmp_path: Path, *parts: str) -> str:
    return str(tmp_path.joinpath(*parts))


class _Speech:
    def __init__(self) -> None:
        self.paths: list[Path] = []

    def availability(self) -> SpeechAvailability:
        return SpeechAvailability(True, "fake", "ready", "fake-model")

    def transcribe(self, path: Path, *, max_seconds: float = 40.0) -> Transcript:
        self.paths.append(path)
        return Transcript("Have you ever seen a grown man naked?", "en", "fake")


def test_the_audit_classifies_and_hides_personal_names(tmp_path: Path) -> None:
    simpsons = _p(tmp_path, "Comedy", "The Simpsons - Genitals.mp3")
    bite = _p(tmp_path, "_Comedy", "naked.flac")
    report = _p(tmp_path, "Unfiled", "UNTITLED1.mp3")
    tone = _p(tmp_path, "TestTones", "Test Tones - 100 Hz.mp3")
    song = _p(tmp_path, "Rock", "Journey - Escape.mp3")
    chirp = _p(tmp_path, "DJkidMusic", "30.mp3")
    session_factory = _library(
        tmp_path,
        [
            {
                "path": simpsons,
                "artist": "The Simpsons",
                "album": "Comedy",
                "duration_seconds": 40.0,
            },
            {"path": bite, "duration_seconds": 3.5},
            {"path": report, "title": "UNTITLED1", "artist": "????", "album": "????????2"},
            {"path": tone, "duration_seconds": 30.0},
            {
                "path": song,
                "artist": "Journey",
                "title": "Escape",
                "genre": "Rock",
                "duration_seconds": 300.0,
            },
            {"path": chirp, "duration_seconds": 0.5},
        ],
    )
    read: list[Path] = []

    def reader(path: Path) -> SignalFacts:
        read.append(path)
        if path.name == "30.mp3":
            return SignalFacts(test_signal="sweep")
        return SignalFacts(speech_share=0.9)

    speech = _Speech()
    auditor = ContentClassAuditor(
        session_factory, content_policy(UserSettings()), signal_reader=reader, transcriber=speech
    )
    result = auditor.audit(transcribe=True)
    by_path = {item["path"]: item for item in result["items"]}
    assert by_path[simpsons]["content_class"] == "clip"
    assert by_path[simpsons]["source"] == "The Simpsons"
    assert by_path[bite]["content_class"] == "sound_bite"
    assert by_path[tone]["content_class"] == "test_signal"
    assert by_path[chirp]["content_class"] == "test_signal"
    assert by_path[chirp]["too_short_to_fingerprint"] is True
    assert song not in by_path and result["counts"]["music"] == 1
    personal = by_path[report]
    assert personal["content_class"] == "personal" and personal["personal"] is True
    assert personal["tags"] is None and personal["title"] is None and personal["source"] is None
    assert "????" not in str(personal)
    # The audio was read only for files the names left open; never the personal recording.
    assert Path(report) not in read and Path(song) not in read
    assert Path(chirp) in read
    # Speech recognition ran on the untitled bite only.
    assert speech.paths == [Path(bite)]
    assert by_path[bite]["transcript"]["text"].startswith("Have you ever")
    assert result["measured"]["speech_recognition"] == "ready"
    assert result["personal_recordings"] == 1
    assert result["next_step"]["operation"] == "library.content_classes.groupings"
    only = auditor.audit(classes=["test_signal"], limit=1)
    assert only["count"] == 2 and len(only["items"]) == 1 and only["next_offset"] == 1
    with pytest.raises(ValueError, match="Unknown content classes"):
        auditor.audit(classes=["podcast"])


def test_detection_off_and_names_only(tmp_path: Path) -> None:
    bite = _p(tmp_path, "_Comedy", "naked.flac")
    report = _p(tmp_path, "Home Recordings", "tape.mp3")
    session_factory = _library(
        tmp_path, [{"path": bite, "duration_seconds": 3.5}, {"path": report}]
    )
    off = ContentClassAuditor(
        session_factory, content_policy(UserSettings(content_class_detection="off"))
    ).audit(include_music=True)
    classes = {item["path"]: item["content_class"] for item in off["items"]}
    assert classes == {bite: "music", report: "personal"}
    no_personal = ContentClassAuditor(
        session_factory,
        content_policy(UserSettings(content_personal_recordings="off")),
    ).audit(include_music=True)
    assert {item["content_class"] for item in no_personal["items"]} >= {"music"}
    assert all(not item["personal"] for item in no_personal["items"])


def test_groupings_from_paths_and_rows(tmp_path: Path) -> None:
    caddy = [_p(tmp_path, "Comedy", f"Caddyshack - Clip {index}.mp3") for index in range(3)]
    austin = _p(tmp_path, "Comedy", "Austin Powers - Get in My Belly.mp3")
    session_factory = _library(
        tmp_path,
        [
            *({"path": path, "date": "1998", "album": "Comedy"} for path in caddy),
            {"path": austin, "date": "2012", "album": "Comedy"},
        ],
    )
    looked: list[str] = []

    def lookup(name: str) -> int | None:
        looked.append(name)
        return 1980 if name == "Caddyshack" else None

    auditor = ContentClassAuditor(
        session_factory, content_policy(UserSettings()), year_lookup=lookup
    )
    plan = auditor.groupings(
        paths=[Path(path) for path in (*caddy, austin)], lookup_source_years=True
    )
    rows = {row["path"]: row for row in plan["rows"]}
    assert rows[caddy[0]]["values"]["album"] == f"Caddyshack {DASH} Clips"
    assert rows[caddy[0]]["values"]["date"] == "1980"
    assert rows[austin]["values"]["album"] == "Comedy"
    assert rows[austin]["clear"] == ["date"]
    assert looked == ["Caddyshack"]  # Austin Powers shares an album: no year asked
    assert plan["albums"] == {f"Caddyshack {DASH} Clips": 3, "Comedy": 1}

    explicit = auditor.groupings(
        rows=[
            {
                "path": austin,
                "content_class": "clip",
                "source": "Austin Powers",
                "title": "Get in My Belly",
            }
        ],
        source_years={"Austin Powers": 1997},
    )
    (row,) = explicit["rows"]
    assert row["values"]["album"] == "Comedy" and row["clear"] == ["date"]
    with pytest.raises(ValueError, match="Unknown grouping row keys"):
        auditor.groupings(rows=[{"path": austin, "content_class": "clip", "album": "x"}])
    with pytest.raises(ValueError, match="1850-2100"):
        auditor.groupings(rows=[{"path": austin, "content_class": "clip", "source_year": 12}])
    with pytest.raises(ValueError, match="Name paths or rows"):
        auditor.groupings()


def test_personal_recordings_are_kept_out_of_research(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.application.test_library_processing import AuditService

    import beatneat.application.library_processing as processing_module
    from beatneat.domain.pipeline import FingerprintState, IdentificationState, ReviewState

    track = (tmp_path / "Journey - Escape.mp3").absolute()
    personal = (tmp_path / "Home Recordings" / "Birthday.mp3").absolute()

    def record(path: Path) -> SimpleNamespace:
        return SimpleNamespace(
            path=path,
            title=None,
            artist=None,
            album=None,
            album_artist=None,
            genre=None,
            current_fingerprint_id=7,
            fingerprint_state=FingerprintState.READY,
            identification_state=IdentificationState.NOT_STARTED,
            review_state=ReviewState.NOT_READY,
            candidate_count=0,
            artwork_count=0,
        )

    class Deep:
        def __init__(self) -> None:
            self.paths: list[Path] = []

        def identify(self, path: Path, *, is_cancelled: object = None) -> SimpleNamespace:
            self.paths.append(path)
            return SimpleNamespace()

    deep = Deep()
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: pytest.fail("no identification is needed"),
        deep_research_factory=lambda: deep,
        personal_recordings=personal_recording_reasons(UserSettings()),
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_records", lambda paths: tuple(record(path) for path in paths))
    monkeypatch.setattr(service, "_record", record)
    monkeypatch.setattr(service, "_needs_identification", lambda _record: False)
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: True)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    monkeypatch.setattr(service, "_reconcile_stale_review_states", lambda _paths: 0)
    messages: list[str] = []

    result = service.process(
        (personal, track), Cancellation(), progress=lambda update: messages.append(update.message)
    )

    assert deep.paths == [track]
    assert result.skipped_personal_recordings == 1
    assert any("personal recording" in message for message in messages)
    assert personal_recording_reasons(UserSettings(content_personal_recordings="off")) is None
