"""Browser Apply presents an exact, private projection of shared Review manifests."""

import json
import locale
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from mutagen.id3 import ID3, TDRC
from PIL import Image
from sqlalchemy import select

from beatneat.application.song_artists import tag_version_preview
from beatneat.automation.browser_review.apply_authority import ApplyRefused
from beatneat.automation.browser_review.apply_preview import BrowserApplyPreview, PreviewPaths
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal

from .conftest import Review

pytestmark = pytest.mark.allow_loopback


def test_single_preview_matches_shared_apply_and_activity_can_undo(review: Review) -> None:
    seed = review.seeded
    service = review.service
    review.settings(path_update_mode="keep_current", backup_strategy="full_file")
    old = seed.source_path.read_bytes()
    service.approve(seed.source_path, seed.candidate_id)
    with service.session_factory() as db:
        item = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
    assert item is not None
    ref = review.runtime.refs.row(item.inventory_record_id)
    planner = BrowserApplyPreview(service, review.runtime.model)
    plan, projection = planner.prepare([ref], service._settings())
    shared = service.preview_review_apply(seed.source_path, seed.candidate_id)

    assert plan.arguments()["confirmation_id"] == shared["confirmation_id"]
    assert plan.manifests[0].manifest_id == shared["confirmation_manifests"][0]["manifest_id"]
    assert projection["count"] == 1
    assert projection["rows"][0]["source"].endswith(seed.source_path.name)
    payload = json.dumps(projection)
    for private in (str(seed.source_path), plan.manifests[0].source.sha256_hex, plan.confirmation):
        assert private not in payload
    assert seed.source_path.read_bytes() == old

    result = service.invoke(plan.operation, plan.arguments())
    assert seed.source_path.read_bytes() != old
    service.undo_review_apply(result["operation_id"])
    assert seed.source_path.read_bytes() == old


def test_the_browser_says_which_year_a_new_album_folder_gets(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.2: the line of the shared preview, which ``test_v0920_pattern_changes`` checks."""

    service, seed = review.service, review.seeded
    review.settings(path_update_mode="keep_current")
    service.approve(seed.source_path, seed.candidate_id)
    with service.session_factory() as db:
        item = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
    assert item is not None
    ref = review.runtime.refs.row(item.inventory_record_id)
    planner = BrowserApplyPreview(service, review.runtime.model)
    assert planner.prepare([ref], service._settings())[1]["album_years"] == []

    says = '"Coastlines" gets the year 1973: 11 of 12 songs say 1973.'
    invoke = service.invoke
    monkeypatch.setattr(
        service,
        "invoke",
        lambda operation, arguments: {
            **invoke(operation, arguments),
            "album_years": [{"album": "Coastlines", "message": says}],
        },
    )
    assert planner.prepare([ref], service._settings())[1]["album_years"] == [says]
    script = review.runtime.assets["review.js"].data.decode("utf-8")
    assert "plan.album_years" in script


def test_the_browser_counts_the_files_that_move_to_a_newer_tag_version(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.9: the shared preview's own line. Only a chosen change has one."""

    service, seed = review.service, review.seeded
    review.settings(path_update_mode="keep_current")
    service.approve(seed.source_path, seed.candidate_id)
    with service.session_factory() as db:
        item = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
    assert item is not None
    ref = review.runtime.refs.row(item.inventory_record_id)
    planner = BrowserApplyPreview(service, review.runtime.model)
    assert "tag_version_note" not in planner.prepare([ref], service._settings())[1]

    counted = tag_version_preview(1)
    invoke = service.invoke
    monkeypatch.setattr(
        service, "invoke", lambda operation, arguments: {**invoke(operation, arguments), **counted}
    )
    shown = planner.prepare([ref], service._settings())[1]["tag_version_note"]
    assert shown.startswith("1 file changes to ID3v2.4") and "car stereos" in shown
    script = review.runtime.assets["review.js"].data.decode("utf-8")
    assert "plan.tag_version_note" in script


def test_changed_review_and_ambiguous_selections_are_refused(review: Review) -> None:
    seed = review.seeded
    service = review.service
    with service.session_factory() as db:
        item = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
    assert item is not None
    ref = review.runtime.refs.row(item.inventory_record_id)
    planner = BrowserApplyPreview(service, review.runtime.model)
    settings = service._settings()
    for refs in ([], [ref, ref], [str(index) for index in range(257)]):
        with pytest.raises(ApplyRefused, match="Select"):
            planner.prepare(refs, settings)
    with pytest.raises(ApplyRefused, match="selected tracks"):
        planner.prepare([ref], settings)


def test_browser_can_see_and_renew_a_legacy_year_approval(review: Review) -> None:
    seed, service = review.seeded, review.service
    path, candidate_id = seed.source_path, seed.candidate_id
    file_date = "2026-01-02"
    message = (
        "Approved before 0.8.65 with the year only; approve again to keep the file's fuller date."
    )
    tags = ID3(path)
    tags.setall("TDRC", [TDRC(encoding=3, text=[file_date])])
    tags.save(path)
    stat = path.stat()
    with service.session_factory.begin() as db:
        inventory = db.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        candidate = db.get(IdentificationCandidateModel, candidate_id)
        assert inventory is not None and candidate is not None
        inventory.size_bytes = stat.st_size
        inventory.modified_time_ns = stat.st_mtime_ns
        inventory.date = file_date
        candidate.release_date = candidate.original_release_date = "2026"
    service.approve(path, candidate_id, lock_filename=True)
    with service.session_factory.begin() as db:
        table = ReviewDecisionModel.__table__
        values = dict(db.execute(select(table)).mappings().one())
        values.pop("sequence")
        values.update(id=str(uuid4()), proposed_date="2026", review_choices_json=None)
        db.execute(table.insert().values(**values))
        ref = review.runtime.refs.row(values["inventory_record_id"])
    before = path.read_bytes()
    cookie, proof = review.sign_in()
    detail = review.get(f"/review/api/rows/{ref}", cookie, proof).json()
    assert detail["needs_date_reapproval"] is True
    assert message in detail["warnings"]
    planner = BrowserApplyPreview(service, review.runtime.model)
    with pytest.raises(ApplyRefused, match="approve again to keep the file"):
        planner.prepare([ref], service._settings())
    renewed = review.post(
        "/review/api/decide",
        {
            "ref": ref,
            "action": "approve",
            "precondition": detail["precondition"],
            "keep": ["filename"],
        },
        cookie,
        proof,
    )
    assert renewed.status_code == 200, renewed.text
    assert path.read_bytes() == before
    refreshed = review.get(f"/review/api/rows/{ref}", cookie, proof).json()
    assert refreshed["needs_date_reapproval"] is False
    assert message not in refreshed["warnings"]
    assert (
        service.preview_review_apply(path, candidate_id)["manifest"]["managed_values"]["date"]
        == file_date
    )


def test_private_paths_require_a_unique_library_label(tmp_path: Path) -> None:
    first = tmp_path / "Store A" / "Music"
    second = tmp_path / "Store B" / "Music"
    file = first / "Artist" / "Album" / "Track.mp3"
    assert PreviewPaths((first,), full_paths=False).name(file) == (
        "Music / Artist / Album / Track.mp3"
    )
    with pytest.raises(ApplyRefused, match="locations"):
        PreviewPaths((first, second), full_paths=False).name(file)
    with pytest.raises(ApplyRefused, match="locations"):
        PreviewPaths((second,), full_paths=False).name(file)
    assert PreviewPaths((first, second), full_paths=True).name(file) == str(file)


def test_bulk_browser_preview_keeps_the_order_and_exact_companions_and_playlist(
    review: Review,
) -> None:
    service = review.service
    seed = review.seeded
    first = seed.source_path
    second = first.with_name("Synthetic duet.mp3")
    second.write_bytes(first.read_bytes())
    companions = {
        path.with_suffix(".lrc"): b"[00:01.00]Synthetic lyric" for path in (first, second)
    }
    for path, content in companions.items():
        path.write_bytes(content)
    image = first.with_suffix(".jpg")
    Image.new("RGB", (24, 24), (200, 30, 60)).save(image)
    companions[image] = image.read_bytes()
    playlist = first.with_name("Synthetic favorites.m3u8")
    playlist_before = f"#EXTM3U\r\n./{second.name}\r\n./{first.name}\r\n".encode()
    playlist.write_bytes(playlist_before)
    service.scan(selected_files=[second])
    with service.session_factory.begin() as db:
        candidate = IdentificationReviewRepository(db).replace_candidates(
            second,
            (
                CandidateProposal(
                    provider="synthetic",
                    provider_recording_id="synthetic-duet",
                    provider_release_id="synthetic-release",
                    title="Verified duet",
                    artist="Fixture artist",
                    album="Fixture album",
                    release_group_id="synthetic-release-group",
                    release_date="2026-01-01",
                    original_release_date="2026-01-01",
                    edition="Synthetic edition",
                    source_url=None,
                    confidence_score=0.98,
                    rank=1,
                    query_summary="Synthetic browser bulk Apply",
                    retrieved_at=datetime.now(UTC),
                ),
            ),
        )[0]
    review.settings(
        path_update_mode="standardized",
        naming_template="{artist} - {title}.mp3",
        backup_strategy="full_file",
    )
    ordered = [(second, candidate.id), (first, seed.candidate_id)]
    for path, candidate_id in ordered:
        service.approve(path, candidate_id)
    with service.session_factory() as db:
        repository = IdentificationReviewRepository(db)
        selected = [repository.get_queue_item(path) for path, _ in ordered]
    assert all(selected)
    refs = [review.runtime.refs.row(row.inventory_record_id) for row in selected if row is not None]
    planner = BrowserApplyPreview(service, review.runtime.model)
    plan, projection = planner.prepare(refs, service._settings())
    assert [row["ref"] for row in projection["rows"]] == refs
    assert projection["retire_originals"]
    assert [len(row["companions"]) for row in projection["rows"]] == [1, 2]
    assert all(
        change["action"] == "Move" for row in projection["rows"] for change in row["companions"]
    )
    (playlist_preview,) = [edit for row in projection["rows"] for edit in row["playlists"]]
    assert playlist_preview["name"].endswith(playlist.name)
    assert [entry["line"] for entry in playlist_preview["entries"]] == [2, 3]
    assert tuple(manifest.source.path for manifest in plan.manifests) == (second, first)
    normal = service.preview_bulk_review_apply(
        [{"path": str(path), "candidate_id": candidate_id} for path, candidate_id in ordered]
    )
    assert plan.confirmation == normal["confirmation_id"]
    result = service.invoke(plan.operation, plan.arguments())
    assert all(not path.exists() for path in companions)
    for manifest in plan.manifests:
        for move in manifest.companions:
            assert move.target_path.read_bytes() == companions[move.source.path]
    assert playlist.read_bytes() == playlist_before.replace(
        second.name.encode(), plan.manifests[0].target_path.name.encode()
    ).replace(first.name.encode(), plan.manifests[1].target_path.name.encode())
    service.undo_bulk_review_apply(result["operation_id"])
    assert all(path.read_bytes() == content for path, content in companions.items())
    assert playlist.read_bytes() == playlist_before


def test_playlist_encoding_exception_stays_in_desktop(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
    service = review.service
    seed = review.seeded
    source = seed.source_path
    playlist = source.with_name("Legacy.m3u")
    contents = b"# Caf\xe9\r\n" + f"{source.name}\r\n".encode()
    playlist.write_bytes(contents)
    review.settings(
        path_update_mode="standardized",
        naming_template="音楽 - {title}.mp3",
        backup_strategy="full_file",
    )
    service.approve(source, seed.candidate_id)
    with service.session_factory() as db:
        item = IdentificationReviewRepository(db).get_queue_item(source)
    assert item is not None
    ref = review.runtime.refs.row(item.inventory_record_id)
    planner = BrowserApplyPreview(service, review.runtime.model)
    with pytest.raises(ApplyRefused, match="desktop"):
        planner.prepare([ref], service._settings())
    assert playlist.read_bytes() == contents


def test_a_withdrawn_approval_stales_the_exact_browser_plan(review: Review) -> None:
    service = review.service
    seed = review.seeded
    service.approve(seed.source_path, seed.candidate_id)
    review.settings(path_update_mode="keep_current", backup_strategy="full_file")
    with service.session_factory() as db:
        item = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
    assert item is not None
    planner = BrowserApplyPreview(service, review.runtime.model)
    plan, _ = planner.prepare(
        [review.runtime.refs.row(item.inventory_record_id)], service._settings()
    )
    assert service.unapprove(seed.source_path)["withdrawn"]
    with pytest.raises(ApplyRefused, match="selected tracks"):
        planner.recheck(plan)


@pytest.mark.parametrize("log", (True, False))
def test_the_browser_shows_what_moves_along_with_the_last_song(review: Review, log: bool) -> None:
    """0.9.2: the browser's confirmation covers these files, so its preview lists them."""

    service = review.service
    own = "Fixture artist - Fixture album [FLAC]"
    song = review.seeded.source_path.parent / own / "only.mp3"
    song.parent.mkdir()
    song.write_bytes(review.seeded.source_path.read_bytes())
    if log:
        (song.parent / "rip.log").write_bytes(b"log")
        (song.parent / "letter.docx").write_bytes(b"private")
    service.scan(selected_files=[song])
    review.settings(
        path_update_mode="standardized",
        naming_template="{album_artist}/{album}/{title}.mp3",
        backup_strategy="full_file",
    )
    approved = service.approve_values(
        song, album="Fixture album", artist="Fixture artist", evidence_note="Synthetic."
    )
    assert approved["candidate_id"]
    with service.session_factory() as db:
        item = IdentificationReviewRepository(db).get_queue_item(song)
    assert item is not None
    ref = review.runtime.refs.row(item.inventory_record_id)
    plan, projection = BrowserApplyPreview(service, review.runtime.model).prepare(
        [ref], service._settings()
    )
    (row,) = projection["rows"]
    (line,) = row["companions"]
    assert line["source"].endswith(own)
    lists = projection["other_files"]
    assert [entry["names"] for entry in lists] == ([["rip.log"], ["letter.docx"]] if log else [])
    if log:
        assert lists[0]["what"].startswith("Move to ") and lists[0]["folder"].endswith(own)
        assert lists[1]["what"] == "Stay. Only files that come with an album move along."
    assert line["action"] == ("Move 1 other file from" if log else "Remove the old folder")
    service.invoke(plan.operation, plan.arguments())
    assert song.parent.exists() == log
    if log:
        assert line["target"].endswith("Fixture album")
