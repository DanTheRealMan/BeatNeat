"""0.8.12: the Duplicates comparison at full library size gives exactly the earlier outcomes.

One Compare copies (``library.duplicates.audit`` of a 200-group page) took about 244 s on a copy
of a large library database. It now compares only the whole-album context clusters the page's album
clusters are decided with (``duplicate_albums.needed_context``), reads a cluster's stored
fingerprints in one query, keeps each print packed and decodes it in linear time, finds fpcalc
once per audit and reads the write journal only for the files compared (the narrowed journal).

Each optimization replaces a straightforward step that is still here, and this test runs both on
one synthetic library: every page of small page sizes and a removal plan with a user's ``keep``
give identical documents (every group, copy, kept copy, ``kept_by``, removal, refusal, reason and
word), with the per-format-class rule and with ``single_best``. The library holds three copies of
a whole album (two of them damaged in a track the album rules keep or remove whole), a better
loose copy, a lossless copy, copies proven by stored fingerprints, by fingerprints compared bit by
bit (stored and measured), identical files, another version kept separate and an unproven
look-alike. Synthetic MPEG Layer III and FLAC files, a temporary database; fpcalc is faked.
"""

from __future__ import annotations

import hashlib
import os
import random
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _fingerprint,
    _integrity,
    _mp3,
    _scan,
    library,
)
from tests.unit.automation.test_v0766_duplicate_whole_albums import TITLES, _album, _track
from tests.unit.domain.test_v08xd_chromaprint_speed import (
    _reference_decompress,
    _reference_rate,
)

from beatneat.application import duplicate_copies as dc
from beatneat.application.file_checks import FileCheckMemory
from beatneat.audio.synthetic_media import write_flac
from beatneat.automation import duplicate_copy_operations as dco
from beatneat.automation.duplicate_audit_memory import AuditMemory, forget_audit_pages
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.chromaprint import PackedFingerprint, compress_fingerprint

_RANDOM = random.Random(808)
# One print per song, and each copy's rip of it (a few percent of the bits differ).
_PRINTS = {title: [_RANDOM.getrandbits(32) for _ in range(600)] for title in TITLES}


def _rip(title: str, seed: int, flip: float = 0.03) -> str:
    noise = random.Random(seed)
    changed = []
    for item in _PRINTS[title]:
        mask = 0
        for bit in range(32):
            if noise.random() < flip:
                mask |= 1 << bit
        changed.append(item ^ mask)
    return compress_fingerprint(changed)


def _stored_print(service: AutomationService, path: Path, payload: str) -> None:
    """A stored fingerprint of its own (no other file shares its digest)."""

    with service.session_factory.begin() as session:
        fingerprint = FingerprintModel(
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=10_000,
            fingerprint_payload=payload,
            fingerprint_digest=hashlib.sha256(payload.encode("utf-8")).hexdigest(),
            generated_at=datetime.now(UTC),
        )
        session.add(fingerprint)
        session.flush()
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        assert model is not None
        model.current_fingerprint_id = fingerprint.id
        model.fingerprint_state = "ready"
        model.fingerprint = payload


def _other_album(
    folder: Path, album: str, titles: tuple[str, ...], kbps: int, base: int, mark: bytes
) -> list[Path]:
    """A whole album of distinct songs (lengths and audio of their own)."""

    return [
        _track(
            folder / f"{number:02d} {title}.mp3",
            title=title,
            number=number,
            total=len(titles),
            kbps=kbps,
            album=album,
            frames=base + 20 * number,
            marker=mark + bytes([48 + number]),
        )
        for number, title in enumerate(titles, start=1)
    ]


MOVING = ("Tom Sawyer", "Red Barchetta", "YYZ", "Limelight")
WAVES = ("The Spirit of Radio", "Freewill", "Jacobs Ladder", "Entre Nous")


def _build(
    service: AutomationService, music: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    rush = music / "Main Library" / "Rush"
    # Three copies of one whole album: the best is kept whole, the others removed whole.
    filed = _album(rush / "A Farewell To Kings", 256)
    shared = _album(music / "Shared" / "Rush" / "A Farewell To Kings", 128)
    ipod = _album(music / "Device Copies" / "iPod-1" / "Kings", [192, 192, 192, 160, 160, 128])
    # A lossless copy of track 3 (one copy per format class keeps it too).
    lossless = write_flac(
        music / "Lossless" / "Rush" / "Closer to the Heart.flac",
        comments={"TITLE": "Closer to the Heart", "ARTIST": "Rush", "ALBUM": "Rush Hits"},
        seconds=360 * 1152 / 44_100,
        sample_rate=44_100,
        channels=2,
    )
    # One whole album and a better loose copy of its first track (both kept).
    moving = _other_album(rush / "Moving Pictures", "Moving Pictures", MOVING, 128, 291, b"M")
    loose = _track(
        music / "Misc" / "Tom Sawyer.mp3",
        title="Tom Sawyer",
        number=None,
        kbps=320,
        album="Rush Hits",
        album_artist=None,
        frames=311,
        marker=b"M1",
    )
    # Two copies of an album whose better copy has a damaged track: kept whole, both. The
    # better copy's bonus track, a live "Tom Sawyer", is a look-alike of Moving Pictures' (kept
    # separate): a page of Tom Sawyer selects these albums' clusters as context, but no proven
    # group joins them to its albums, so they are not compared.
    waves = _other_album(rush / "Permanent Waves", "Permanent Waves", WAVES, 256, 293, b"W")
    waves.append(
        _track(
            rush / "Permanent Waves" / "05 Tom Sawyer (Live).mp3",
            title="Tom Sawyer (Live)",
            number=5,
            total=5,
            kbps=256,
            album="Permanent Waves",
            frames=330,
            marker=b"W5",
        )
    )
    waves_too = _other_album(
        music / "Shared" / "Rush" / "Permanent Waves", "Permanent Waves", WAVES, 128, 293, b"W"
    )
    # Identical files with a copy marker, another version and an unproven look-alike.
    love = _mp3(music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack")
    (music / "Main Library" / "B-52s" / "Love Shack-Copy(1).mp3").write_bytes(love.read_bytes())
    _mp3(
        music / "Live" / "B-52s" / "Love Shack (Live).mp3",
        title="Love Shack (Live)",
        album="Live",
        marker=b"LIVE",
    )
    _mp3(music / "Other" / "Roam.mp3", title="Roam", kbps=192, marker=b"ROAM")
    _mp3(music / "Elsewhere" / "Roam.mp3", title="Roam", kbps=128, marker=b"RO2M")
    _scan(service, music)
    # Tracks 1 and 3 (and the lossless copy): one stored fingerprint per position.
    _fingerprint(service, [filed[0], shared[0], ipod[0]], "a1" * 32)
    _fingerprint(service, [filed[2], shared[2], ipod[2], lossless], "a3" * 32)
    for number, (first, second) in enumerate(zip(waves, waves_too, strict=False)):
        _fingerprint(service, [first, second], f"b{number}" * 32)
    # Tracks 2, 4, 5 and 6: rips compared bit by bit (matching_fingerprint), stored ...
    measured: dict[str, str] = {}
    for position in (1, 3, 4, 5):
        title = TITLES[position]
        _stored_print(service, filed[position], _rip(title, 10 + position))
        _stored_print(service, shared[position], _rip(title, 20 + position))
        # ... or measured by fpcalc in memory (faked).
        measured[str(ipod[position])] = _rip(title, 30 + position)
    _stored_print(service, moving[0], _rip("A Farewell to Kings", 50))
    measured[str(loose)] = _rip("A Farewell to Kings", 51)
    monkeypatch.setattr(
        dc.FileReader, "measured_fingerprint", lambda _self, path: measured.get(path)
    )
    _integrity(service, waves[1], "fail", "mpeg_frame_sync_lost")
    return {
        "filed": filed,
        "shared": shared,
        "ipod": ipod,
        "waves": [*waves, *waves_too],
        "loose": loose,
    }


@contextmanager
def _straightforward(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The 0.8.10 steps: the whole context, one stored-fingerprint query per file, the 0.7.85
    decompression and comparison of every print (nothing remembered), every integrity check read,
    the whole write journal with its tag snapshots."""

    def decompress(text: str) -> PackedFingerprint | None:
        found = _reference_decompress(text)
        return None if found is None else PackedFingerprint.of(found)

    def compare(first: PackedFingerprint, second: PackedFingerprint) -> Any:
        return _reference_rate(first.unpacked().items, second.unpacked().items)

    class WholeHistory(dc.TagHistory):
        """The whole journal, read anew by every audit and plan."""

        def __init__(self, factory: Any, *, narrow: bool = False) -> None:
            super().__init__(factory)

        @classmethod
        def shared(cls, factory: Any) -> dc.TagHistory:
            return cls(factory)

    class Forgetful(AuditMemory):
        """0.8.15: nothing remembered between comparisons."""

        def generations(self, factory: Any, names: Any) -> None:
            return None

    class NoChecks(FileCheckMemory):
        """0.8.15: every file measured again, nothing stored."""

        def recall(self, path: str, kind: Any) -> tuple[None, None]:
            return None, None

        def remember(self, *args: Any, **kwargs: Any) -> bool:
            return False

    with monkeypatch.context() as patch:
        patch.setattr(dco, "AUDIT_MEMORY", Forgetful())
        patch.setattr(dco, "FileCheckMemory", NoChecks)
        patch.setattr(dco, "COMPARE_WHOLE_CONTEXT", True)
        patch.setattr(dc.DuplicateCopiesAuditor, "_prefetch_stored", lambda _self, _m: None)
        patch.setattr(dc, "decompress_packed", decompress)
        patch.setattr(dc, "packed_bit_error_rate", compare)
        patch.setattr(dco, "TagHistory", WholeHistory)
        patch.setattr(dco, "AUDIT_INTEGRITY_MEMORY", None)
        patch.setattr(dc, "ACOUSTIC_MEMORY", None)
        yield


# The parts of an audit document that count work, not outcomes (the quality profiles' counts:
# how many were cached, read in this process or read now).
_WORK = (
    "performance",
    # 0.8.15: the checks reused from and stored for other comparisons.
    "file_checks",
    "acoustic",
    "hashing",
    "integrity_checks_in_memory",
    "integrity_checks_reused",
    "quality_profiles",
)


def _fresh(value: Any, *, how: bool) -> Any:
    """``value`` without when each integrity verdict was read (``integrity_checked``: kept as
    its ``how`` with ``how``, else left out)."""

    if isinstance(value, dict):
        found = {}
        for key, item in value.items():
            if key == "integrity_checked":
                if how:
                    found[key] = item["how"]
                continue
            found[key] = _fresh(item, how=how)
        return found
    if isinstance(value, list):
        return [_fresh(item, how=how) for item in value]
    return value


def _outcome(document: dict[str, Any]) -> dict[str, Any]:
    document = _fresh(document, how=False)
    found = {key: value for key, value in document.items() if key not in _WORK}
    found["album_rules"] = {
        key: value
        for key, value in document["album_rules"].items()
        if key != "context_clusters_compared"
    }
    profiles = document.get("quality_profiles")
    found["quality_mode"] = None if profiles is None else profiles.get("mode")
    return found


def _pages(service: AutomationService, limit: int) -> list[dict[str, Any]]:
    pages = []
    offset: int | None = 0
    while offset is not None:
        document = service.audit_duplicate_copies(
            statuses=["copies", "kept_by_album_scope", "keep_separate", "unproven"],
            limit=limit,
            offset=offset,
        )
        pages.append(_outcome(document))
        offset = document["next_offset"]
    return pages


@pytest.mark.parametrize("format_rule", ["per_format_class", "single_best"])
def test_every_page_and_plan_equals_the_straightforward_path(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    format_rule: str,
) -> None:
    service, music = library
    dc.ACOUSTIC_MEMORY.clear()
    files = _build(service, music, monkeypatch)
    service.update_settings({"duplicate_copies_keep_per_format_class": format_rule})

    fast = {limit: _pages(service, limit) for limit in (1, 2, 5)}
    whole = service.audit_duplicate_copies(statuses=["copies"], limit=200)
    with _straightforward(monkeypatch):
        slow = {limit: _pages(service, limit) for limit in (1, 2, 5)}
        whole_slow = service.audit_duplicate_copies(statuses=["copies"], limit=200)

    for limit in fast:
        assert fast[limit] == slow[limit], limit
    assert _outcome(whole) == _outcome(whole_slow)
    # The library exercises what the test claims: whole albums decided, both proofs by
    # fingerprint comparison, a damaged kept copy, the classes and every status.
    groups = whole["items"]
    assert {item["album_rule"] for item in groups} >= {"album_vs_album", "whole_album"}
    proofs = {proof["kind"] for item in groups for proof in item["proofs"]}
    assert {"same_fingerprint", "matching_fingerprint", "identical_file"} <= proofs
    assert any(item["removable"] and item["album_rule"] == "album_vs_album" for item in groups)
    assert any("album_removal_blocked" in item["not_removable"] for item in groups)
    # The lossless copy is kept (by its class, or as a better copy beside the whole album).
    assert [m["kept"] for item in groups for m in item["members"] if m["format"] == "flac"] == [
        True
    ]
    statuses = {item["status"] for page in fast[1] for item in page["items"]}
    assert statuses >= {"copies", "keep_separate", "unproven"}
    assert (
        whole["album_rules"]["context_clusters_compared"]
        <= whole["album_rules"]["context_clusters"]
    )
    # Tom Sawyer's page compares none of the context clusters it selects (Permanent Waves').
    skipped = [
        page["album_rules"]
        for page in (
            service.audit_duplicate_copies(statuses=["copies"], limit=1, offset=offset)
            for offset in range(whole["clusters_total"])
        )
        if page["album_rules"]["context_clusters_compared"]
        < page["album_rules"]["context_clusters"]
    ]
    assert skipped and skipped[0]["context_clusters_compared"] == 0

    # A removal plan of whole albums' files, with a user's kept copy in a per-track group.
    paths = [*files["filed"], *files["shared"], *files["ipod"], *files["waves"]]
    first = service.preview_duplicate_copies_removal(paths=paths)
    keep = {
        str(group["group_id"]): Path(group["members"][-1]["path"])
        for group in first["groups"]
        if group.get("album_rule") in {None, "per_track"}
    }
    plan = service.preview_duplicate_copies_removal(paths=paths, keep=keep or None)
    with _straightforward(monkeypatch):
        first_slow = service.preview_duplicate_copies_removal(paths=paths)
        plan_slow = service.preview_duplicate_copies_removal(paths=paths, keep=keep or None)
    assert _fresh(first, how=True) == _fresh(first_slow, how=True)
    assert _fresh(plan, how=True) == _fresh(plan_slow, how=True)
    # A plan checks what it relies on now: it never reuses an earlier audit's verdict.
    assert "reused_unchanged" not in str(_fresh(plan, how=True))


def test_progress_reaches_the_whole_context_and_a_cancel_stops_the_comparison(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    _build(service, music, monkeypatch)
    reports: list[tuple[int, int | None]] = []
    document = service.audit_duplicate_copies(
        statuses=["copies"],
        limit=1,
        progress=lambda done, total, _message: reports.append((done, total)),
    )
    context = document["album_rules"]["context_clusters"]
    assert reports and reports[-1] == (1 + context, 1 + context)
    assert [done for done, _total in reports] == sorted(done for done, _total in reports)
    # While the library is read the bar is busy (no total), and a cancel is heard there too.
    assert reports[0] == (0, None)

    class Cancelled(Exception):
        pass

    compared: list[int] = []
    audit_cluster = dc.DuplicateCopiesAuditor.audit_cluster

    def counted(self: dc.DuplicateCopiesAuditor, cluster: Any) -> Any:
        compared.append(len(cluster))
        return audit_cluster(self, cluster)

    monkeypatch.setattr(dc.DuplicateCopiesAuditor, "audit_cluster", counted)

    def cancel(done: int, _total: int | None, _message: str) -> None:
        raise Cancelled

    forget_audit_pages()  # 0.8.15: compared again, not remembered
    with pytest.raises(Cancelled):
        service.audit_duplicate_copies(statuses=["copies"], limit=1, progress=cancel)
    assert compared == []


def _kept_checks(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Each kept copy's integrity, and how fresh it is, by path."""

    return {
        member["path"]: {"integrity": member["integrity"], **member["integrity_checked"]}
        for item in document["items"]
        for member in item["members"]
        if member["kept"]
    }


def test_an_integrity_verdict_is_reused_only_for_a_provably_unchanged_file(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    dc.AUDIT_INTEGRITY_MEMORY.clear()
    files = _build(service, music, monkeypatch)
    reads: list[str] = []
    inspect = dc.FileReader.integrity_check

    def counted(self: dc.FileReader, path: str, memory: Any = None) -> Any:
        found = inspect(self, path, memory)
        if found is not None and not found.reused:
            reads.append(path)
        return found

    monkeypatch.setattr(dc.FileReader, "integrity_check", counted)

    first = service.audit_duplicate_copies(statuses=["copies"], limit=200)
    checked = {
        path: check for path, check in _kept_checks(first).items() if check["how"] == "checked_now"
    }
    # Read now: no time of an earlier read (a document is the same whenever it is made).
    assert checked and {check["at"] for check in checked.values()} == {None}
    assert first["integrity_checks_reused"] == 0 and len(reads) == len(set(reads))
    # A stored verdict says when the Library's audit stored it ... and a copy never checked
    # says so.
    stored = [
        member["integrity_checked"]
        for item in first["items"]
        for member in item["members"]
        if member["integrity_source"] == "stored" and member["integrity"] != "not_checked"
    ]
    assert stored and {check["how"] for check in stored} == {"stored_audit"}

    # The next comparison reads none of them again: the same files, the same verdicts.
    reads.clear()
    forget_audit_pages()  # 0.8.15: compared again, not remembered
    second = service.audit_duplicate_copies(statuses=["copies"], limit=200)
    again = _kept_checks(second)
    assert reads == [] and second["integrity_checks_reused"] == first["integrity_checks_in_memory"]
    for path, check in checked.items():
        assert again[path]["how"] == "reused_unchanged"
        assert again[path]["integrity"] == check["integrity"] and again[path]["at"]
    assert _outcome(first) == _outcome(second)

    # A file whose modification time changed is read again (and found changed since the scan).
    changed = next(Path(path) for path in checked if Path(path) in files["filed"])
    stamp = changed.stat()
    os.utime(changed, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 2_000_000_000))
    reads.clear()
    third = _kept_checks(service.audit_duplicate_copies(statuses=["copies"], limit=200))
    assert str(changed) in reads
    assert all(
        third[path]["how"] == "reused_unchanged"
        for path in checked
        if path != str(changed) and path in third
    )

    # A removal plan reads every verdict it relies on now and never asks the memory.
    def refuse(*_arguments: Any) -> None:
        raise AssertionError("a removal plan asked the remembered verdicts")

    monkeypatch.setattr(dc.IntegrityMemory, "recall", refuse)
    reads.clear()
    plan = service.preview_duplicate_copies_removal(paths=files["shared"] + files["ipod"])
    assert reads and "reused_unchanged" not in str(plan)


def test_the_remembered_verdicts_are_bounded_and_bound_to_the_file_identity() -> None:
    memory = dc.IntegrityMemory(limit=2)
    check = dc.IntegrityCheck("pass", "[]", "2026-11-09T12:00:00+00:00")
    identity = (100, 5, 7, 9, True)
    memory.remember(("a",), identity, dc.IntegrityCheck("pass", "[]", "t", reused=True))
    assert memory.recall(("a",), identity) == dc.IntegrityCheck("pass", "[]", "t")
    # Another size, modification time, file id or volume is another file.
    for other in ((101, 5, 7, 9, True), (100, 6, 7, 9, True), (100, 5, 8, 9, True)):
        assert memory.recall(("a",), other) is None
    assert memory.recall(("a",), (100, 5, 7, 10, True)) is None
    memory.remember(("b",), identity, check)
    memory.recall(("a",), identity)
    memory.remember(("c",), identity, check)
    # The least recently used one ("b") left first.
    assert len(memory) == 2 and memory.recall(("b",), identity) is None
    assert memory.recall(("a",), identity) is not None
    memory.clear()
    assert len(memory) == 0


def test_a_second_comparison_neither_decompresses_nor_compares_a_print_again(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    dc.ACOUSTIC_MEMORY.clear()
    _build(service, music, monkeypatch)
    calls: dict[str, int] = {"decompress": 0, "compare": 0}
    decompress, compare = dc.decompress_packed, dc.packed_bit_error_rate

    def counted_decompress(text: str) -> Any:
        calls["decompress"] += 1
        return decompress(text)

    def counted_compare(first: Any, second: Any) -> Any:
        calls["compare"] += 1
        return compare(first, second)

    monkeypatch.setattr(dc, "decompress_packed", counted_decompress)
    monkeypatch.setattr(dc, "packed_bit_error_rate", counted_compare)
    first = service.audit_duplicate_copies(statuses=["copies", "keep_separate", "unproven"])
    assert calls["decompress"] and calls["compare"]
    assert first["acoustic"]["fingerprints_compared"] == calls["compare"]
    calls.update(decompress=0, compare=0)
    second = service.audit_duplicate_copies(statuses=["copies", "keep_separate", "unproven"])
    assert calls == {"decompress": 0, "compare": 0}
    assert second["acoustic"]["fingerprints_compared"] == first["acoustic"]["fingerprints_compared"]
    assert _outcome(second) == _outcome(first)


def test_a_stored_verdict_says_when_the_librarys_audit_stored_it(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    kept = _mp3(music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack", kbps=320)
    _mp3(music / "Other" / "Love Shack.mp3", title="Love Shack", kbps=128)
    _scan(service, music)
    _fingerprint(service, [kept, music / "Other" / "Love Shack.mp3"], "c5" * 32)
    _integrity(service, kept, "pass", "none")
    with service.session_factory.begin() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(kept)
            )
        )
        assert model is not None
        model.audio_integrity_checked_at = datetime(2026, 11, 1, 12, 30, tzinfo=UTC)

    (group,) = service.audit_duplicate_copies(statuses=["copies"])["items"]

    member = next(member for member in group["members"] if member["path"] == str(kept))
    assert member["integrity"] == "pass" and member["integrity_source"] == "stored"
    assert member["integrity_checked"] == {
        "how": "stored_audit",
        "at": "2026-11-01T12:30:00+00:00",
    }


def test_later_audits_go_on_from_the_journal_read_while_it_does_not_change(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    _build(service, music, monkeypatch)
    first = service.audit_duplicate_copies(statuses=["copies"])
    states = list(dc._SHARED_HISTORIES.values())
    state = next(item for item in states if item.factory() is service.session_factory)
    loaded = set(state.loaded_keys)
    assert loaded
    second = service.audit_duplicate_copies(statuses=["copies"])
    again = next(
        item for item in dc._SHARED_HISTORIES.values() if item.factory() is service.session_factory
    )
    assert again is state and state.loaded_keys == loaded
    assert _outcome(second) == _outcome(first)
    # A journaled event (any, appended or pruned) changes the generation: the next audit reads
    # afresh.
    generation = dc.journal_generation
    monkeypatch.setattr(dc, "journal_generation", lambda session: (*generation(session)[:3], 10**9))
    forget_audit_pages()  # 0.8.15: the page memo keys by the real journal
    third = service.audit_duplicate_copies(statuses=["copies"])
    fresh = next(
        item for item in dc._SHARED_HISTORIES.values() if item.factory() is service.session_factory
    )
    assert fresh is not state
    assert _outcome(third) == _outcome(first)


def test_nothing_remembered_outlives_a_switch_to_another_database(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service, music = library
    # 0.8.15: the checks a comparison stores live in that database (they outlive a
    # switch by design); this test is about the process's memory, so none are stored.
    service.derived_writes_gate = lambda: False
    _build(service, music, monkeypatch)
    service.audit_duplicate_copies(statuses=["copies"])
    first_factory = service.session_factory
    assert len(dc.AUDIT_INTEGRITY_MEMORY) and len(dc.ACOUSTIC_MEMORY)
    first_state = next(
        state for state in dc._SHARED_HISTORIES.values() if state.factory() is first_factory
    )

    # Another inventory database in the same process: two identical files, nothing fingerprinted.
    other = AutomationService.open(AppPaths.from_base(tmp_path / "other-app"))
    other_music = tmp_path / "Other music"
    try:
        other_music.mkdir()
        other.add_root(other_music)
        song = _mp3(other_music / "A" / "Roam.mp3", title="Roam", marker=b"ROAM")
        (other_music / "A" / "Roam-Copy(1).mp3").write_bytes(song.read_bytes())
        other.scan(roots=[other_music])
        (group,) = other.audit_duplicate_copies(statuses=["copies"])["items"]
        assert group["proof_kind"] == "identical_file"
        # The first database's verdicts and fingerprint results are gone; what is remembered
        # now is the other database's own.
        assert len(dc.ACOUSTIC_MEMORY) == 0
        remembered = [key[0] for key in dc.AUDIT_INTEGRITY_MEMORY._entries]
        assert remembered and all(
            str(path).casefold().startswith(str(other_music).casefold()) for path in remembered
        )
        other_state = next(
            state
            for state in dc._SHARED_HISTORIES.values()
            if state.factory() is other.session_factory
        )
        assert other_state is not first_state
        assert other_state.loaded_keys.isdisjoint(first_state.loaded_keys)
    finally:
        other.close()
    # Back on the first database: it reads afresh what it needs (the same outcome).
    again = service.audit_duplicate_copies(statuses=["copies"])
    assert all(
        not str(key[0]).casefold().startswith(str(other_music).casefold())
        for key in dc.AUDIT_INTEGRITY_MEMORY._entries
    )
    assert again["integrity_checks_reused"] == 0
