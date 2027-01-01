"""0.8.21: junk genres are never carried or written (ruling dm), and
``library.genres.repair`` restores the real genres: plan, preview, execute in batches that stop
and continue, Undo (rulings dm, dn, do-dr). Synthetic seed only."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TCON

from beatneat.application import genre_repair, uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.application.write_history_progress import watching_history
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.automation.service import AutomationService
from beatneat.db.review_repository import IdentificationReviewRepository


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _tagged(path: Path, genre: str | None) -> None:
    tags = ID3(path)
    tags.delall("TCON")
    if genre is not None:
        tags.add(cast(Any, TCON)(encoding=1, text=[genre]))
    tags.save(path, v2_version=3)


def _genre(path: Path) -> str | None:
    frame = ID3(path).get("TCON")
    return None if frame is None else "/".join(str(value) for value in frame.text)


def _copy(
    service: AutomationService,
    seeded: UatSeedResult,
    folder: str,
    genre: str | None,
    *,
    identify: bool = False,
) -> Path:
    copy = seeded.media_directory / folder / "Synthetic Source.mp3"
    copy.parent.mkdir(parents=True)
    shutil.copyfile(seeded.source_path, copy)
    _tagged(copy, genre)
    service.scan(selected_files=[copy])
    if identify:
        FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(copy)
        IdentificationService(
            session_factory=service.session_factory,
            acoustid=uat_seed._SyntheticAcoustId(),
            musicbrainz=uat_seed._SyntheticMusicBrainz(),
            now=lambda: datetime.now(UTC),
        ).identify(copy)
    return copy


def _mirror(seeded: UatSeedResult, tmp_path: Path, copy: Path, genre: str) -> Path:
    mirror_root = tmp_path / "mirror"
    target = mirror_root / copy.relative_to(seeded.media_directory)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(copy, target)
    _tagged(target, genre)
    return mirror_root


def _row(plan: dict[str, Any], path: Path) -> dict[str, Any]:
    (row,) = [item for item in plan["rows"] if Path(item["path"]) == path]
    return row


@pytest.fixture
def library(tmp_path: Path) -> Any:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-genres")
    service = AutomationService.open(seeded.app_paths)
    try:
        yield seeded, service
    finally:
        service.close()


@pytest.mark.parametrize(
    ("strategy", "frames", "kept"),
    [
        ("full_file", "retain", True),
        ("full_file", "backup_strategy", True),
        ("database_history", "retain", True),
        ("database_history", "backup_strategy", False),
    ],
)
def test_genre_repair_agrees_about_undo_from_preview_to_write(
    library: Any, strategy: str, frames: str, kept: bool
) -> None:
    seeded, service = library
    song = _copy(service, seeded, "Merged", "Rock Music")
    service.update_settings({"backup_strategy": strategy, "frames_only_backup": frames})

    plan = service.plan_genre_repair()
    preview = service.preview_genre_repair(plan_id=plan["plan_id"], paths=[song])
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )

    assert result["written"] == 1 and _genre(song) == "Rock"
    assert plan["recovery"]["backups_kept"] is kept
    assert preview["recovery"]["backups_kept"] is kept
    assert result["backup_retained"] is kept
    assert result["undo"]["available"] and preview["undo"]["available"]
    assert service.undo_genre_repair(result["undo"]["operation_ids"][0])["restored"]
    assert _genre(song) == "Rock Music"


def test_genres_report_the_scan_and_can_stop_before_planning_sources(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import genre_repair

    seeded, service = library
    _copy(service, seeded, "Ready", "Rock")
    _copy(service, seeded, "Other", "Rock Music")
    monkeypatch.setattr(genre_repair, "_BATCH", 1)
    seen = []
    plan = service.plan_genre_repair(
        progress=lambda done, total, phase: seen.append((done, total, phase)),
        is_cancelled=lambda: len(seen) > 1,
    )
    assert seen and seen[0][0] == 0 and seen[0][1] > 0
    assert seen[0][2] == "checking genres"
    assert seen[1] == (1, seen[0][1], "checking genres")
    assert plan["status"] == "stopped" and not plan["rows"]


def test_reading_the_earlier_writes_is_reported_row_by_row() -> None:
    """A history of a million writes takes many seconds, and nothing else moves meanwhile."""

    rows = [
        (str(at), "PREPARED", json.dumps({"source": f"C:/M/{at}.mp3"}), "") for at in range(300)
    ]
    session: Any = SimpleNamespace(execute=lambda _statement: rows)
    seen: list[int] = []
    with watching_history(seen.append):
        index = genre_repair.JournalIndex.load(session)
    assert index.events == len(index.earliest) == 300
    assert seen == [1, 128, 256]


def test_plex_wait_reports_the_genres_already_written(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import genre_repair_operations as operations

    seeded, service = library
    song = _copy(service, seeded, "Merged", "Rock Music")
    seen = []
    waits = []

    def wait(*args: Any, **kwargs: Any) -> dict[str, Any]:
        waits.append(seen[-1])
        return {}

    monkeypatch.setattr(operations.GenreRepairOperations, "_plex_step", wait)
    monkeypatch.setattr(operations, "merge_split_albums_after_writes", wait)
    service.update_settings({"plex_enabled": True})
    plan = service.plan_genre_repair()
    preview = service.preview_genre_repair(plan_id=plan["plan_id"], paths=[song])
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"],
        synchronize_plex=True,
        progress=lambda done, total, phase: seen.append((done, total, phase)),
    )
    assert result["written"] == 1 and _genre(song) == "Rock"
    assert waits == [(1, 1, "updating Plex")] * 2


def test_plan_preview_execute_and_undo_restore_the_real_genre(library: Any, tmp_path: Path) -> None:
    seeded, service = library
    junk = _copy(service, seeded, "Junk", "BadMusic")
    merged = _copy(service, seeded, "Merged", "Rock Music")
    lonely = _copy(service, seeded, "Lonely", "BadMusic")
    labelled = _copy(service, seeded, "Effects", "Sound Effects")
    mirror_root = _mirror(seeded, tmp_path, junk, "Rock")
    original = hashlib.sha256(junk.read_bytes()).hexdigest()
    service.update_settings(
        {
            "backup_strategy": "database_history",
            "genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror_root}"],
        }
    )

    plan = service.plan_genre_repair(limit=1000)
    restored, merge, empty = _row(plan, junk), _row(plan, merged), _row(plan, lonely)
    assert (restored["reason"], restored["proposed"], restored["source"]) == (
        "junk",
        "Rock",
        "mirrors",
    )
    assert Path(restored["evidence"]["path"]).name == junk.name
    assert (merge["reason"], merge["proposed"], merge["source"]) == ("merge", "Rock", "merge")
    assert (empty["proposed"], empty["source"]) == (None, "none")
    assert not [row for row in plan["rows"] if Path(row["path"]) == labelled]
    assert plan["counts"]["no_source"] >= 1
    assert plan["recovery"]["backup_bytes_needed"] > 0
    paged = service.plan_genre_repair(plan_id=plan["plan_id"], reasons=["merge"])
    assert [row["path"] for row in paged["rows"]] == [str(merged)]

    preview = service.preview_genre_repair(plan_id=plan["plan_id"], paths=[junk, merged])
    assert preview["file_count"] == 2
    assert preview["by_source"] == {"merge": 1, "mirrors": 1}
    assert preview["samples"]["mirrors"][0]["proposed"] == "Rock"
    assert preview["recovery"]["backups_kept"] is True
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], batch_size=1, synchronize_plex=False
    )
    assert result["status"] == "completed" and result["written"] == 2
    assert _genre(junk) == "Rock" and _genre(merged) == "Rock"
    assert result["backup_retained"] is True and result["undo"]["available"] is True
    assert len(result["batches"]) == 2
    for batch in result["batches"]:
        assert batch["songs"] in ([junk.name], [merged.name])
        assert batch["written_at"] and list(batch["written_genres"].values()) == [["Rock"]]

    again = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert again["written"] == 0 and again["outcomes"] == {"already_repaired": 2}

    junk_batch = next(
        batch
        for batch in result["batches"]
        if batch["undo_operation_id"]
        and service.undo_genre_repair(batch["undo_operation_id"])["restored"]
        and _genre(junk) == "BadMusic"
    )
    assert junk_batch["files"] == 1
    assert hashlib.sha256(junk.read_bytes()).hexdigest() == original
    with pytest.raises(ValueError, match="genre repair"):
        service.undo_genre_repair("0" * 32)


def test_execute_stops_between_batches_and_continues_with_the_same_confirmation(
    library: Any, tmp_path: Path
) -> None:
    seeded, service = library
    first = _copy(service, seeded, "One", "BadMusic")
    second = _copy(service, seeded, "Two", "BadMusic")
    mirror_root = _mirror(seeded, tmp_path, first, "Country")
    _mirror(seeded, tmp_path, second, "Country")
    service.update_settings(
        {"genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror_root}"]}
    )
    preview = service.preview_genre_repair(paths=[first, second])
    assert preview["file_count"] == 2
    calls = {"batches": 0}

    def stop_after_one() -> bool:
        calls["batches"] += 1
        return calls["batches"] > 1

    stopped = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"],
        batch_size=1,
        synchronize_plex=False,
        is_cancelled=stop_after_one,
    )
    assert stopped["status"] == "stopped" and stopped["stop_reason"] == "stopped"
    assert stopped["written"] == 1 and stopped["remaining"] == 1
    assert stopped["resume"]["confirmation_id"] == preview["confirmation_id"]
    resumed = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], batch_size=1, synchronize_plex=False
    )
    assert resumed["written"] == 1 and resumed["outcomes"]["already_repaired"] == 1
    assert _genre(first) == _genre(second) == "Country"


def test_a_file_changed_since_the_preview_and_changed_settings_are_refused(
    library: Any, tmp_path: Path
) -> None:
    seeded, service = library
    junk = _copy(service, seeded, "Changed", "BadMusic")
    mirror_root = _mirror(seeded, tmp_path, junk, "Jazz")
    service.update_settings(
        {"genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror_root}"]}
    )
    preview = service.preview_genre_repair(paths=[junk])
    _tagged(junk, "Blues")
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] == 0
    assert result["outcomes"] == {"changed_since_preview": 1}
    assert _genre(junk) == "Blues"
    service.update_settings({"genre_spelling": "leave"})
    with pytest.raises(ValueError, match="settings changed"):
        service.execute_genre_repair(confirmation_id=preview["confirmation_id"])
    with pytest.raises(ValueError, match="batch_size"):
        service.execute_genre_repair(confirmation_id=preview["confirmation_id"], batch_size=0)


def test_rows_needing_several_genres_are_bound_with_every_genre(library: Any) -> None:
    """0.8.21 held these rows (needs_several); since 0.8.36 (part LM) they are written as
    several genres."""

    seeded, service = library
    listed = _copy(service, seeded, "Listed", "Hard Rock/Rock Music")
    plan = service.plan_genre_repair(paths=[listed])
    row = _row(plan, listed)
    assert row["reason"] == "list" and row["held"] is None
    assert row["values"] == ["Hard Rock", "Rock"] or row["values"] == ["Rock", "Hard Rock"]
    assert plan["counts"]["needs_several"] == 0 and plan["counts"]["several"] == 1
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    assert preview["file_count"] == 1 and preview["several_genres"] == 1
    service.update_settings({"genre_values": "single"})
    single = service.plan_genre_repair(paths=[listed])
    row = _row(single, listed)
    assert row["held"] is None and row["proposed"] in {"Hard Rock", "Rock"}
    assert row["evidence"]["kind"] == "most_applicable"


def test_review_shows_a_junk_genre_as_no_genre_and_never_proposes_it(library: Any) -> None:
    seeded, service = library
    copy = _copy(service, seeded, "Reviewed", "BadMusic", identify=True)
    with service.session_factory() as session:
        repository = IdentificationReviewRepository(session)
        item = repository.get_queue_item(copy)
        assert item is not None
        assert item.current_genre is None
        assert item.proposed_genre is None
        candidate = str(item.top_candidate_id)
        repository.approve_candidate(copy, candidate)
        session.commit()
        decision = repository.get_latest_decision(copy)
    assert decision is not None and decision.proposed_genre is None
    preview = service.preview_review_apply(
        copy, candidate, lock_filename=True, path_update_mode="keep_current"
    )
    assert preview["manifest"]["managed_values"]["genre"] is None


def test_reviewers_values_never_write_or_keep_a_junk_genre(library: Any) -> None:
    seeded, service = library
    copy = _copy(service, seeded, "Values", "BadMusic")
    with pytest.raises(ValueError, match="junk genre"):
        service.approve_values(copy, evidence_note="checked", genre="badmusic")
    approval = service.approve_values(copy, evidence_note="checked", title="Synthetic Title")
    candidate = str(approval["candidate_id"])
    preview = service.preview_review_apply(
        copy, candidate, lock_filename=True, path_update_mode="keep_current"
    )
    assert preview["manifest"]["managed_values"]["genre"] is None
    real = _copy(service, seeded, "Real", "Rock")
    kept = service.approve_values(real, evidence_note="checked", title="Synthetic Title")
    preview = service.preview_review_apply(
        real, str(kept["candidate_id"]), lock_filename=True, path_update_mode="keep_current"
    )
    assert preview["manifest"]["managed_values"]["genre"] == "Rock"


def test_classify_exposes_the_rules_and_the_canonical_spellings(library: Any) -> None:
    seeded, service = library
    for index, genre in enumerate(("Rock", "Rock", "ROCK")):
        _copy(service, seeded, f"Spelled {index}", genre)
    result = service.invoke("library.genres.classify", {"values": ["ROCK", "BadMusic", "Rap"]})
    by_value = {item["value"]: item for item in result["items"]}
    assert by_value["ROCK"]["category"] == "spelling" and by_value["ROCK"]["target"] == "Rock"
    assert by_value["BadMusic"]["category"] == "junk"
    assert by_value["Rap"]["target"] == "Hip-Hop/Rap"
    assert result["canonical"]["rock"] == "Rock"
    everything = service.invoke("library.genres.classify", {})
    assert everything["by_category"].get("spelling") == 1


_TOOL_WRITERS = (
    "artist_name_operations.py",
    "comment_frame_operations.py",
    "credits_operations.py",
    "duplicate_user_data_operations.py",
    "plex_agent_file_ids.py",
    "release_id_operations.py",
)


@pytest.mark.parametrize("name", _TOOL_WRITERS)
def test_no_tool_write_carries_the_files_raw_genre(name: str) -> None:
    """Every tool that writes a file's own values writes its genre through the genre rules
    (artist names, comment frames, credits, removed copies' user data, Plex file ids, release
    ids): ``genre=metadata.genre`` would carry a junk genre."""

    from beatneat import automation

    source = (Path(automation.__file__).parent / name).read_text(encoding="utf-8")
    assert not re.search(r"\bgenre=metadata\.genre\b", source), name
    # 0.8.36 part LM: genre_write_fields writes every genre through the rules.
    assert "written(metadata.genre)" in source or "genre_write_fields(" in source, name


# -- 0.8.23: decade genres -----------------------------------------------------------


def test_decades_keep_their_digits_and_get_their_style(library: Any, tmp_path: Path) -> None:
    seeded, service = library
    decade = _copy(service, seeded, "Decade", "80's")
    for index in range(2):
        _copy(service, seeded, f"Decade {index}", "80's")
    plain = _copy(service, seeded, "Plain", "80s")
    mirror_root = _mirror(seeded, tmp_path, decade, "Rock")
    service.update_settings(
        {"genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror_root}"]}
    )
    plan = service.plan_genre_repair(paths=[decade, plain])
    styled, respelled = _row(plan, decade), _row(plan, plain)
    # 0.8.36 part LM: written as two genres (rule dq), no longer held.
    assert styled["reason"] == "descriptor" and styled["held"] is None
    assert styled["values"] == ["80's", "Rock"]
    assert (respelled["proposed"], respelled["source"]) == ("80's", "spelling")
    assert "'s" not in {row["proposed"] for row in plan["rows"]}
    classified = service.invoke("library.genres.classify", {"values": ["80's", "1970's"]})
    assert [item["category"] for item in classified["items"]] == ["descriptor", "descriptor"]
    service.update_settings({"genre_values": "single"})
    single = _row(service.plan_genre_repair(paths=[decade]), decade)
    assert (single["proposed"], single["held"], single["source"]) == ("Rock", None, "mirrors")


def test_a_value_the_rules_would_mangle_is_reported_never_bound(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.domain.genre_policy import GenrePolicy

    seeded, service = library
    odd = _copy(service, seeded, "Odd", "Rockabilly")
    real_parts = GenrePolicy.parts

    def mangling(self: GenrePolicy, value: str | None) -> tuple[str, ...]:
        return ("abilly",) if value == "Rockabilly" else real_parts(self, value)

    monkeypatch.setattr(GenrePolicy, "parts", mangling)
    plan = service.plan_genre_repair(paths=[odd])
    row = _row(plan, odd)
    assert row["reason"] == "refused" and row["held"] == "refused"
    assert row["proposed"] is None and plan["counts"]["refused"] == 1
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    assert preview["confirmation_id"] is None
    assert _genre(odd) == "Rockabilly"


def test_named_genre_preview_reads_stored_evidence_and_repair_stays_in_scope(
    library: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = library
    named = _copy(service, seeded, "Named", "Rock Music")
    mirror_only = _copy(service, seeded, "Mirror only", "BadMusic")
    other = _copy(service, seeded, "Other", "Rock Music")
    mirror_root = _mirror(seeded, tmp_path, mirror_only, "Jazz")
    service.update_settings(
        {"genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror_root}"]}
    )
    before = (named.read_bytes(), mirror_only.read_bytes(), other.read_bytes())

    def refuse_mirror(*_args: Any) -> None:
        pytest.fail("an Assistant preview tried to read a mirror file")

    monkeypatch.setattr("beatneat.application.genre_repair.mirror_paths", refuse_mirror)
    preview = service.preview_genre_repair(paths=[named, mirror_only], records_only=True)
    assert preview["file_count"] == 1
    assert [row["path"] for row in preview["samples"]["merge"]] == [str(named)]
    assert (named.read_bytes(), mirror_only.read_bytes(), other.read_bytes()) == before
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] == 1 and _genre(named) == "Rock"
    assert mirror_only.read_bytes() == before[1] and other.read_bytes() == before[2]
    service.undo_genre_repair(result["batches"][0]["undo_operation_id"])
    assert named.read_bytes() == before[0]
