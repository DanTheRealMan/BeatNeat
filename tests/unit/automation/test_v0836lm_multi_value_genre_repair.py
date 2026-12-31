"""0.8.36 part LM: the inventory keeps every genre, the genre repair writes several genres
(rulings dp, dq, dr), the pre-review picks among them, Undo restores the exact original, and
``library.genres.read`` reads the genres of rows read before 0.8.36. Synthetic seed only."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TCON
from sqlalchemy import select, text

from beatneat.application.exact_edition import DISCOGS_SOURCE_NAME, EXACT_SOURCE_EDITION
from beatneat.application.genre_reading import read_file_genres
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.domain.genre_policy import GenrePolicy, genre_write_fields
from beatneat.providers.discogs_release import DiscogsReleaseFacts, DiscogsTrack


def _tagged(path: Path, genres: list[str], *, version: int = 3) -> None:
    tags = ID3(path)
    tags.delall("TCON")
    if genres:
        tags.add(cast(Any, TCON)(encoding=1, text=genres))
    tags.save(path, v2_version=version, v23_sep=None)


def _frame(path: Path) -> list[str]:
    frame = ID3(path).get("TCON")
    return [] if frame is None else [str(value) for value in frame.text]


def _copy(
    service: AutomationService,
    seeded: UatSeedResult,
    folder: str,
    genres: list[str],
    *,
    version: int = 3,
) -> Path:
    copy = seeded.media_directory / folder / "Synthetic Source.mp3"
    copy.parent.mkdir(parents=True)
    shutil.copyfile(seeded.source_path, copy)
    _tagged(copy, genres, version=version)
    service.scan(selected_files=[copy])
    return copy


def _mirror(seeded: UatSeedResult, tmp_path: Path, copy: Path, genres: list[str]) -> Path:
    mirror_root = tmp_path / "mirror"
    target = mirror_root / copy.relative_to(seeded.media_directory)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(copy, target)
    _tagged(target, genres)
    return mirror_root


def _row(plan: dict[str, Any], path: Path) -> dict[str, Any]:
    (row,) = [item for item in plan["rows"] if Path(item["path"]) == path]
    return row


def _stored(service: AutomationService, path: Path) -> tuple[str | None, str | None]:
    with service.session_factory() as session:
        row = session.execute(
            text("SELECT genre, genres FROM inventory_records WHERE path = :path"),
            {"path": str(path)},
        ).one()
    return row[0], row[1]


@pytest.fixture
def library(tmp_path: Path) -> Any:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-lm-genres")
    service = AutomationService.open(seeded.app_paths)
    try:
        yield seeded, service
    finally:
        service.close()


def test_a_scan_stores_every_genre_and_keeps_the_first(library: Any) -> None:
    seeded, service = library
    separate = _copy(service, seeded, "Separate", ["Soft Rock", "Folk Rock"], version=4)
    joined = _copy(service, seeded, "Joined", ["Soft Rock;Folk Rock"])
    none = _copy(service, seeded, "None", [])
    assert _stored(service, separate) == ("Soft Rock", '["Soft Rock","Folk Rock"]')
    # The first stored value stays exactly what earlier versions stored.
    assert _stored(service, joined) == ("Soft Rock;Folk Rock", '["Soft Rock","Folk Rock"]')
    assert _stored(service, none) == (None, "[]")


def test_rows_read_before_0836_are_read_by_library_genres_read(library: Any) -> None:
    seeded, service = library
    copy = _copy(service, seeded, "Old", ["Soft Rock", "Folk Rock"], version=4)
    with service.session_factory.begin() as session:
        session.execute(text("UPDATE inventory_records SET genres = NULL"))
    assert service.invoke("library.genres.read", {"count_only": True})["remaining"] >= 1
    result = service.invoke("library.genres.read", {"workers": 2})
    assert result["stored"] >= 1 and result["remaining"] == 0
    assert result["several_genres"] >= 1
    assert _stored(service, copy)[1] == '["Soft Rock","Folk Rock"]'
    again = service.invoke("library.genres.read", {})
    assert again["selected"] == 0


def test_a_second_junk_genre_is_found_and_the_real_genres_are_kept(
    library: Any, tmp_path: Path
) -> None:
    seeded, service = library
    copy = _copy(service, seeded, "Second", ["Rock", "BadMusic", "Pop"], version=4)
    plan = service.plan_genre_repair(paths=[copy])
    row = _row(plan, copy)
    assert row["reason"] == "junk" and row["current_genres"] == ["Rock", "BadMusic", "Pop"]
    assert row["values"] == ["Rock", "Pop"] and row["held"] is None
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    assert preview["file_count"] == 1 and preview["several_genres"] == 1
    original = hashlib.sha256(copy.read_bytes()).hexdigest()
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] == 1
    # The default form: ID3v2.3 stores one value joined with ";" (Plex splits it).
    assert _frame(copy) == ["Rock;Pop"]
    assert json.loads(_stored(service, copy)[1] or "[]") == ["Rock", "Pop"]
    (batch,) = result["batches"]
    assert service.undo_genre_repair(batch["undo_operation_id"])["restored"]
    assert hashlib.sha256(copy.read_bytes()).hexdigest() == original
    assert _frame(copy) == ["Rock", "BadMusic", "Pop"]


def test_a_descriptor_gets_its_style_beside_it(library: Any, tmp_path: Path) -> None:
    seeded, service = library
    live = _copy(service, seeded, "Live", ["Live Performance"])
    mirror_root = _mirror(seeded, tmp_path, live, ["Blues"])
    service.update_settings(
        {
            "genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror_root}"],
            "genre_multi_value_format": "separate",
        }
    )
    preview = service.preview_genre_repair(paths=[live])
    (bound,) = preview["samples"]["mirrors"]
    assert bound["values"] == ["Live Performance", "Blues"]
    service.execute_genre_repair(confirmation_id=preview["confirmation_id"], synchronize_plex=False)
    # "Each format's own list" in ID3v2.3: joined with "/".
    assert _frame(live) == ["Live Performance/Blues"]


def test_the_pre_review_picks_among_a_rows_genres(library: Any, tmp_path: Path) -> None:
    seeded, service = library
    listed = _copy(service, seeded, "Listed", ["Hard Rock/Rock Music"])
    plan = service.plan_genre_repair(paths=[listed])
    row = _row(plan, listed)
    assert sorted(row["values"]) == ["Hard Rock", "Rock"]
    record = str(row["record_id"])
    preview = service.preview_genre_repair(
        plan_id=plan["plan_id"], genre_choices={record: ["Rock"]}
    )
    assert preview["several_genres"] == 0
    service.execute_genre_repair(confirmation_id=preview["confirmation_id"], synchronize_plex=False)
    assert _frame(listed) == ["Rock"]
    with pytest.raises(ValueError, match="not one of the row's genres"):
        service.preview_genre_repair(plan_id=plan["plan_id"], genre_choices={record: ["Jazz"]})
    with pytest.raises(ValueError, match="does not cover"):
        service.preview_genre_repair(plan_id=plan["plan_id"], genre_choices={"999999": ["Rock"]})


def test_one_genre_per_track_writes_the_most_applicable(library: Any) -> None:
    seeded, service = library
    copy = _copy(service, seeded, "Single", ["Soft Rock", "Folk Rock"], version=4)
    service.update_settings({"genre_values": "single"})
    plan = service.plan_genre_repair(paths=[copy])
    row = _row(plan, copy)
    assert row["reason"] == "list" and len(row["values"]) == 1
    with pytest.raises(ValueError, match="One genre"):
        service.preview_genre_repair(
            plan_id=plan["plan_id"],
            genre_choices={str(row["record_id"]): ["Soft Rock", "Folk Rock"]},
        )


def test_genres_the_rules_keep_are_not_planned(library: Any) -> None:
    seeded, service = library
    kept = _copy(service, seeded, "Kept", ["Soft Rock", "Folk Rock"], version=4)
    plan = service.plan_genre_repair(paths=[kept])
    assert not [row for row in plan["rows"] if Path(row["path"]) == kept]


class _Metadata:
    def __init__(self, genre: str | None, genres: tuple[str, ...]) -> None:
        self.genre = genre
        self.genres = genres


def test_tool_writes_keep_every_genre() -> None:
    policy = GenrePolicy()
    # Unchanged: the writer keeps the frame as it is.
    assert genre_write_fields(policy, _Metadata("Rock;Pop", ("Rock", "Pop"))) == {
        "genre": "Rock;Pop"
    }
    # A junk genre among them: dropped, the others written as several values.
    assert genre_write_fields(
        policy, _Metadata("BadMusic", ("BadMusic", "Rock", "Pop")), several_format="semicolon"
    ) == {"genre": "Rock", "genres": ("Rock", "Pop"), "genre_format": "semicolon"}
    assert genre_write_fields(policy, _Metadata("BadMusic", ("BadMusic",))) == {"genre": None}
    # A reader that found no list: the first genre written, as before.
    assert genre_write_fields(policy, _Metadata("Rock", ())) == {"genre": "Rock"}


def test_classify_genres_combines_a_files_genres() -> None:
    policy = GenrePolicy()
    assert policy.classify_genres(("Soft Rock", "Folk Rock")).category == "keep"
    junk = policy.classify_genres(("Rock", "BadMusic"))
    assert (junk.category, junk.values) == ("junk", ("Rock",))
    merged = policy.classify_genres(("Rock Music", "Pop"))
    assert (merged.category, merged.values, merged.needs_several) == (
        "list",
        ("Rock", "Pop"),
        True,
    )
    assert policy.classify_genres(("Live Performance", "Rock")).category == "keep"
    assert policy.classify_genres(("Live Performance", "Ballad")).category == "descriptor"
    single = GenrePolicy(values="single").classify_genres(("Soft Rock", "Folk Rock"))
    assert (single.category, single.target) == ("list", None)


def test_genre_order_audit_requires_opt_in_and_uses_only_inventory(library: Any) -> None:
    seeded, service = library
    track = _copy(service, seeded, "Genre Order", ["Rock", "Jazz", "Alternative Rock"], version=4)
    before = hashlib.sha256(track.read_bytes()).hexdigest()
    request = {"paths": [str(track)], "compare_hierarchy": True}

    with pytest.raises(ValueError, match="Enable the genre order setting"):
        service.invoke("library.genres.repair.plan", request)
    service.update_settings({"genre_hierarchy": "prefer_specific"})
    plan = service.invoke("library.genres.repair.plan", request)
    row = _row(plan, track)

    assert plan["kind"] == "hierarchy"
    assert plan["stats"]["examined"] == 1
    assert plan["stats"]["read_required"] == 0
    assert plan["stats"]["taxonomy_snapshot"] == "20261124-040049"
    assert row["current_genres"] == ["Rock", "Jazz", "Alternative Rock"]
    assert row["values"] == ["Alternative Rock", "Jazz", "Rock"]
    assert row["source"] == "musicbrainz_hierarchy"
    assert row["held"] is None
    paged = service.invoke("library.genres.repair.plan", {"plan_id": plan["plan_id"]})
    assert paged["kind"] == "hierarchy" and paged["rows"] == plan["rows"]
    assert hashlib.sha256(track.read_bytes()).hexdigest() == before
    assert _stored(service, track)[1] == '["Rock","Jazz","Alternative Rock"]'


@pytest.mark.parametrize("changed_source", [False, True])
def test_genre_order_preview_binds_bytes_and_undo_restores_the_original(
    library: Any, changed_source: bool
) -> None:
    seeded, service = library
    track = _copy(service, seeded, "Genre Order", ["Rock", "Jazz", "Alternative Rock"], version=4)
    original = track.read_bytes()
    service.update_settings({"genre_hierarchy": "prefer_specific"})
    plan = service.plan_genre_repair(paths=[track], compare_hierarchy=True)
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    assert preview["file_count"] == 1 and preview["confirmation_id"]
    assert track.read_bytes() == original

    if changed_source:
        stat = track.stat()
        modified = original[:-1] + bytes((original[-1] ^ 1,))
        track.write_bytes(modified)
        os.utime(track, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert track.stat().st_size == stat.st_size
        assert track.stat().st_mtime_ns == stat.st_mtime_ns
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )

    if changed_source:
        assert result["written"] == 0
        assert result["failed_files"][0]["reason"] == "changed_since_preview"
        assert track.read_bytes() == modified
        assert read_file_genres(track) == ("Rock", "Jazz", "Alternative Rock")
    else:
        assert result["written"] == 1
        assert read_file_genres(track) == ("Alternative Rock", "Jazz", "Rock")
        (batch,) = result["batches"]
        assert service.undo_genre_repair(batch["undo_operation_id"])["restored"]
        assert track.read_bytes() == original


def test_genre_order_refuses_a_changed_plan_and_requires_retained_backups(library: Any) -> None:
    seeded, service = library
    track = _copy(service, seeded, "Genre Order", ["Rock", "Alternative Rock"], version=4)
    original = track.read_bytes()
    service.update_settings(
        {"genre_hierarchy": "prefer_specific", "frames_only_backup": "backup_strategy"}
    )
    plan = service.plan_genre_repair(paths=[track], compare_hierarchy=True)
    with pytest.raises(ValueError, match="retain backups"):
        service.preview_genre_repair(plan_id=plan["plan_id"])
    service.update_settings({"frames_only_backup": "retain"})

    stored = service._genre_repair()._folder() / f"plan-{plan['plan_id']}.json.gz"
    with gzip.open(stored, "rt", encoding="ascii") as stream:
        tampered = json.load(stream)
    tampered["rows"][0]["values"] = ["Jazz", "Rock"]
    with gzip.open(stored, "wt", encoding="ascii") as stream:
        json.dump(tampered, stream)
    with pytest.raises(ValueError, match="saved genre order audit changed"):
        service.preview_genre_repair(plan_id=plan["plan_id"])
    assert track.read_bytes() == original


@pytest.mark.parametrize("proof_changed", [False, True])
def test_discogs_style_offer_is_explicit_and_only_writes_the_canonical_genre(
    library: Any, monkeypatch: pytest.MonkeyPatch, proof_changed: bool
) -> None:
    seeded, service = library
    track = _copy(service, seeded, "Style Review", ["Rock"], version=4)
    original = track.read_bytes()
    now = datetime.now(UTC)
    source_url = "https://www.discogs.com/release/12345"
    with service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(track))
        )
        assert record is not None and record.title and record.artist
        record.duration_seconds = 120.0
        facts = DiscogsReleaseFacts(
            release_id=12345,
            master_id=None,
            title="Synthetic Release",
            artists=(record.artist,),
            year=None,
            released=None,
            country=None,
            formats=(),
            labels=(),
            tracklist=(DiscogsTrack("1", record.title, round(record.duration_seconds * 1000)),),
            image_url=None,
            thumbnail_url=None,
            retrieved_at=now,
            from_cache=False,
            source_edition_tracklist_verified=True,
            styles=("SHOEGAZE", "Unmapped Example Style"),
        )
        candidate = IdentificationCandidateModel(
            id="reviewed-discogs-style",
            inventory_record_id=record.id,
            provider="MusicBrainz",
            title=record.title,
            artist=record.artist,
            confidence_score=0.95,
            rank=1,
            status="applied",
            query_summary="Synthetic exact edition evidence",
            retrieved_at=now,
        )
        session.add(candidate)
        session.flush()
        session.add(
            CandidateEvidenceModel(
                candidate_id=candidate.id,
                source=DISCOGS_SOURCE_NAME,
                kind=EXACT_SOURCE_EDITION,
                supports=True,
                weight=0.0,
                summary="Synthetic exact edition",
                source_url=source_url,
                retrieved_at=now,
            )
        )
    calls: list[int] = []

    class Gateway:
        def release_with_styles(self, release_id: int, **_kwargs: Any) -> DiscogsReleaseFacts:
            calls.append(release_id)
            return facts

    monkeypatch.setattr(
        "beatneat.automation.genre_repair_operations.create_discogs_release_gateway",
        lambda *_args, **_options: Gateway(),
        raising=False,
    )
    service.update_settings(
        {
            "online_lookup_enabled": True,
            "discogs_search_enabled": True,
            "genre_discogs_styles": False,
        }
    )
    with pytest.raises(ValueError, match="Offer genres from Discogs styles"):
        service.invoke("library.genres.styles.review", {"path": str(track)})
    assert calls == []
    service.update_settings({"genre_discogs_styles": True})
    review = service.invoke("library.genres.styles.review", {"path": str(track)})
    assert (
        review["release_url"] == source_url and review["attribution"] == "Data provided by Discogs"
    )
    assert [(style["style"], style["genre"]) for style in review["styles"]] == [
        ("SHOEGAZE", "shoegaze"),
        ("Unmapped Example Style", None),
    ]
    assert calls == [12345] and track.read_bytes() == original
    with pytest.raises(ValueError, match="available to add"):
        service.invoke(
            "library.genres.repair.preview",
            {"paths": [str(track)], "discogs_style": "Unmapped Example Style"},
        )
    preview = service.invoke(
        "library.genres.repair.preview", {"paths": [str(track)], "discogs_style": "shoegaze"}
    )
    assert preview["file_count"] == 1 and track.read_bytes() == original
    kept = service._genre_repair()._folder() / f"preview-{preview['confirmation_id']}.json.gz"
    with gzip.open(kept, "rt", encoding="ascii") as stream:
        saved_preview = stream.read()
        assert "Unmapped Example Style" not in saved_preview
        assert "SHOEGAZE" not in saved_preview
    assert calls == [12345, 12345, 12345]
    if proof_changed:
        with service.session_factory.begin() as session:
            session.add(
                CandidateEvidenceModel(
                    candidate_id=candidate.id,
                    source=DISCOGS_SOURCE_NAME,
                    kind=EXACT_SOURCE_EDITION,
                    supports=True,
                    weight=0.0,
                    summary="Competing synthetic exact edition",
                    source_url="https://www.discogs.com/release/54321",
                    retrieved_at=now,
                )
            )
        with pytest.raises(ValueError, match="exact Discogs evidence changed"):
            service.execute_genre_repair(
                confirmation_id=preview["confirmation_id"], synchronize_plex=False
            )
        conflicting = service.invoke("library.genres.styles.review", {"path": str(track)})
        assert conflicting["styles"] == [] and "disagree" in conflicting["message"]
        assert calls == [12345, 12345, 12345] and track.read_bytes() == original
        return
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] == 1
    assert read_file_genres(track) == ("Rock", "shoegaze")
    (batch,) = result["batches"]
    assert service.undo_genre_repair(batch["undo_operation_id"])["restored"]
    assert track.read_bytes() == original
