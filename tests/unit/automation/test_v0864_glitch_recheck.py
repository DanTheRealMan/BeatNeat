"""0.8.64: the Full decode check's targeted re-check and where Plays with glitches shows.

An earlier result (``decode-verify-v1``) stays current: only an MP3 whose earlier decode logged
warnings is due again, for the stream check, so the whole Library is not decoded again. A file
that plays with glitches is information: Home counts it, the Library's filter and Review's reason
show it, the Tools window lists it; it is neither held nor counted as damaged. A fake decoder and
a temporary library only.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track

from beatneat.automation import decode_verify_runs
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.decode_verify_repository import (
    DecodeVerifyStore,
    VerificationEntry,
    glitch_phrases_in,
    verification_key,
)
from beatneat.domain.decode_verify import (
    EARLIER_VERSION,
    VERIFY_VERSION,
    DecodeMeasurement,
    verdict,
)


class _Decoder:
    """A fake verify_detached: clean audio, stream-checked; 'glitch' in the name breaks often."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.lock = threading.Lock()

    def __call__(
        self, path: str, ffmpeg: str | None, timeout_seconds: float | None = None
    ) -> tuple[str, dict[str, Any] | None, tuple[int, int] | None, str | None]:
        with self.lock:
            self.calls.append(path)
        glitchy = "glitch" in Path(path).name.casefold()
        measurement = DecodeMeasurement(
            status="decoded",
            codec="mp3",
            header_seconds=120.0,
            decoded_seconds=120.0,
            decode_warnings=1_400,
            warning_kinds={"overread": 1_400},
            stream_state="checked",
            stream_frames=4_600,
            stream_breaks=40 if glitchy else 0,
            stream_break_seconds=(2.6, 4.0, 4.7) if glitchy else (),
        )
        info = os.stat(path)
        return path, measurement.document(), (int(info.st_size), int(info.st_mtime_ns)), None


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = [
        _track(music / "Sorted" / "Genesis" / "01 Warned.mp3", title="Warned", number=1),
        _track(music / "Sorted" / "Genesis" / "02 Quiet.mp3", title="Quiet", number=2),
        _track(music / "Other" / "03 Newer.mp3", title="Newer", number=3, frames=500),
    ]
    service.add_root(music)
    service.scan(roots=[music])
    service.update_settings({"decode_verify_workers": 1})
    decoder = _Decoder()
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decoder)
    monkeypatch.setattr(decode_verify_runs, "resolve_ffmpeg", lambda _name: "ffmpeg")
    try:
        yield service, music, files, decoder
    finally:
        service.close()


def _stored(path: Path, *, version: str, warnings: int) -> VerificationEntry:
    measurement = DecodeMeasurement(
        status="decoded",
        codec="mp3",
        header_seconds=120.0,
        decoded_seconds=120.0,
        decode_warnings=warnings,
        version=version,
    )
    info = path.stat()
    return VerificationEntry(
        str(path),
        int(info.st_size),
        int(info.st_mtime_ns),
        measurement,
        verdict(measurement),
        "standard",
    )


def test_only_earlier_mp3_results_with_warnings_are_due_again(library: Any) -> None:
    service, _music, files, decoder = library
    store = DecodeVerifyStore(service.session_factory)
    store.put_many(
        [
            _stored(files[0], version=EARLIER_VERSION, warnings=4_726),  # due: the old encoder
            _stored(files[1], version=EARLIER_VERSION, warnings=0),  # current
            _stored(files[2], version=VERIFY_VERSION, warnings=4_726),  # stream-checked already
        ]
    )
    assert store.glitch_recheck_keys() == frozenset({verification_key(files[0])})
    # Every earlier result stays current; an MP3 one without a whole stream check is not checked
    # for glitches (T1008d; this fixture's results carry no stream check at all).
    summary = store.summary()
    assert summary["current_results"] == 3 and summary["verified_current"] == 0
    assert summary["not_fully_checked"] == 3
    counted = service.audit_decodes(count_only=True)
    assert counted["selected"] == 1 and counted["glitch_recheck"] == 1
    assert counted["already_current"] == 2 and counted["sample"] == [str(files[0])]
    # Every file again takes them all; a check by date also takes the due file.
    assert service.audit_decodes(mode="all", count_only=True)["selected"] == 3
    dated = service.audit_decodes(mode="not_verified_since", since="2000-01-01", count_only=True)
    assert dated["selected"] == 1 and dated["glitch_recheck"] == 1
    result = service.audit_decodes()
    assert result["processed"] == 1 and decoder.calls == [str(files[0])]
    assert result["glitch_recheck"] == 1 and result["glitches"] == 0
    assert store.get_many([verification_key(files[0])])[verification_key(files[0])].version == (
        VERIFY_VERSION
    )
    assert store.glitch_recheck_keys() == frozenset()
    assert service.audit_decodes(count_only=True)["selected"] == 0
    # A named check reuses a current result, but measures a due one again.
    store.put_many([_stored(files[1], version=EARLIER_VERSION, warnings=10)])
    checked = service.invoke(
        "library.decode_verify.check", {"paths": [str(files[0]), str(files[1])]}
    )
    sources = {item["path"]: item["source"] for item in checked["results"]}
    assert sources == {str(files[0]): "stored", str(files[1]): "decoded"}


def test_glitches_show_on_home_in_the_library_and_review_but_hold_nothing(library: Any) -> None:
    from beatneat.application.decode_damage import current_damage, health_decode, held_keys

    service, music, _files, _decoder = library
    glitchy = _track(music / "Other" / "04 Glitch.mp3", title="Glitch", number=4, frames=320)
    service.scan(selected_files=[glitchy])
    result = service.audit_decodes()
    assert result["processed"] == 4 and result["glitches"] == 1
    assert result["by_status"] == {"attention": 1, "verified": 3}
    store = DecodeVerifyStore(service.session_factory)
    assert store.summary()["glitches"] == 1 and store.glitch_count() == 1
    # Home: a line of its own, never a failure of the check.
    health = health_decode(service.session_factory)
    assert health.glitches == 1 and health.line is None
    assert health.glitch_line == "1 file plays with glitches"
    # The Library's filter.
    listed = service.invoke("library.inventory.list", {"pipeline": "decode_glitches"})
    assert [item["path"] for item in listed["items"]] == [str(glitchy)]
    # Review's reason ends with where the music jumps.
    with service.session_factory() as session:
        phrases = glitch_phrases_in(session)
    assert phrases == {
        verification_key(glitchy): (
            "The audio plays with glitches (the music jumps at 40 places where MPEG frames are "
            "missing or damaged: 0:02, 0:04, 0:04 and 37 more)."
        )
    }
    # The Tools window lists it (worth a look) with the finding in plain words.
    found = service.invoke("library.decode_verify.findings", {"statuses": ["attention"]})
    assert [item["path"] for item in found["items"]] == [str(glitchy)]
    assert found["items"][0]["findings"][0]["code"] == "glitches"
    # Information: not held, not damage for Full Auto.
    assert held_keys(service.session_factory, service._settings()) == frozenset()
    info = glitchy.stat()
    assert current_damage(service.session_factory, glitchy, info.st_size, info.st_mtime_ns) is None
    # A changed file is no longer counted.
    with glitchy.open("ab") as stream:
        stream.write(b"\x00" * 10)
    service.scan(selected_files=[glitchy])
    assert store.glitch_count() == 0
    assert not service.invoke("library.inventory.list", {"pipeline": "decode_glitches"})["items"]


def test_reviews_reason_ends_with_only_the_requested_files_glitch_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0719_quality_guards import _seed

    from beatneat.db import decode_verify_repository

    seeded, service = _seed(tmp_path, "glitches")
    try:
        before = service.invoke("review.queue.list", {"limit": 10})["items"][0]["reason"]
        assert "glitches" not in before
        measurement = DecodeMeasurement(
            status="decoded",
            codec="mp3",
            header_seconds=120.0,
            decoded_seconds=120.0,
            stream_frames=4_600,
            stream_breaks=12,
            stream_break_seconds=(61.0, 75.5),
        )
        unrelated = [
            _track(seeded.source_path.parent / f"Other {index}.mp3", title="Other", number=index)
            for index in range(1, 13)
        ]
        service.scan(selected_files=unrelated)
        verifications = []
        judgement = verdict(measurement)
        for path in (seeded.source_path, *unrelated):
            info = path.stat()
            verifications.append(
                VerificationEntry(
                    str(path),
                    info.st_size,
                    info.st_mtime_ns,
                    measurement,
                    judgement,
                    "standard",
                )
            )
        DecodeVerifyStore(service.session_factory).put_many(verifications)
        parsed = []
        original = decode_verify_repository.glitch_phrase

        def record_verification(row: decode_verify_repository.StoredVerification) -> str | None:
            parsed.append(row.normalized_path)
            return original(row)

        monkeypatch.setattr(decode_verify_repository, "glitch_phrase", record_verification)
        item = service.invoke("review.queue.list", {"limit": 10})["items"][0]
        assert parsed == [verification_key(seeded.source_path)]
    finally:
        service.close()
    assert item["reason"].startswith(before)
    assert item["reason"].endswith(
        "The audio plays with glitches (the music jumps at 12 places where MPEG frames are "
        "missing or damaged: 1:01, 1:15 and 10 more)."
    )
    assert item["damaged_source"] is False


def test_a_review_page_reads_the_fewer_of_its_files_and_those_with_findings(library: Any) -> None:
    """0.8.65: a page sought each of its songs among the results of every checked file."""
    from sqlalchemy import event, text

    service, music, files, _decoder = library
    service.audit_decodes()
    engine = service.session_factory.kw["bind"]
    statements: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def note(_c: Any, _cursor: Any, sql: str, *_rest: Any) -> None:
        if "decode_verifications" in sql:
            statements.append(sql)

    def phrases(paths: list[Path]) -> tuple[set[str], list[str]]:
        with service.session_factory() as session:
            ids = [
                int(
                    session.execute(
                        text("SELECT id FROM inventory_records WHERE normalized_path = :key"),
                        {"key": verification_key(path)},
                    ).scalar_one()
                )
                for path in paths
            ]
            statements.clear()
            return set(glitch_phrases_in(session, inventory_ids=ids)), list(statements)

    # No file has a finding: one look in the verdict index, and no result is read.
    found, read = phrases(files)
    assert found == set()
    assert len(read) == 1 and "LIMIT" in read[0]

    glitchy = [
        _track(music / "Other" / f"1{n} Glitch.mp3", title=f"Glitch {n}", number=n, frames=320 + n)
        for n in range(2)
    ]
    service.scan(selected_files=glitchy)
    service.audit_decodes()
    every = {verification_key(path) for path in glitchy}

    # Fewer files with findings than asked for: those are read, and only the asked ones answer.
    found, read = phrases([*files, glitchy[0]])
    assert found == {verification_key(glitchy[0])}
    assert "ix_decode_verifications_status CROSS JOIN" in read[-1]
    found, _read = phrases([*files, *glitchy])
    assert found == every
    assert phrases(files)[0] == set()

    # More of them than asked for: the asked ones are sought.
    found, read = phrases([glitchy[1]])
    assert found == {verification_key(glitchy[1])}
    assert "sqlite_autoindex_decode_verifications_1" in read[-1]
    assert phrases([files[0]])[0] == set()
    assert phrases([]) == (set(), [])


def test_results_with_crc_errors_never_studied_are_checked_again(library: Any) -> None:
    service, _music, files, decoder = library
    store = DecodeVerifyStore(service.session_factory)
    measurement = DecodeMeasurement(
        status="decoded",
        codec="mp3",
        header_seconds=120.0,
        decoded_seconds=120.0,
        decode_errors=4_600,
        error_messages=("mp3float: CRC mismatch 3776!",),
        version=EARLIER_VERSION,
        crc_studied=False,  # as 0.8.63 stored it: no checksum study
    )
    info = files[1].stat()
    store.put_many(
        [
            _stored(files[0], version=EARLIER_VERSION, warnings=0),
            VerificationEntry(
                str(files[1]),
                int(info.st_size),
                int(info.st_mtime_ns),
                measurement,
                verdict(measurement),
                "standard",
            ),
            _stored(files[2], version=VERIFY_VERSION, warnings=0),
        ]
    )
    assert store.crc_recheck_keys() == frozenset({verification_key(files[1])})
    assert store.recheck_reasons() == {verification_key(files[1]): "checksum"}
    counted = service.audit_decodes(count_only=True)
    assert counted["selected"] == 1 and counted["checksum_recheck"] == 1
    assert counted["glitch_recheck"] == 0
    result = service.audit_decodes()
    assert decoder.calls == [str(files[1])] and result["checksum_recheck"] == 1
    # Measured again with the study (the fake decoder's document has crc_frames): current now.
    assert store.crc_recheck_keys() == frozenset()
    assert service.audit_decodes(count_only=True)["selected"] == 0
