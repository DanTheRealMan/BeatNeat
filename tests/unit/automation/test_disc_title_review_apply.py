"""The approved disc's title is part of the normal Apply preview and Undo."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_disc_titles import (
    DISC,
    RELEASE,
    cache_release,
    release,
)
from tests.unit.application.test_disc_titles import approved as approved

from beatneat.audio.disc_titles import read_disc_title
from beatneat.ui.messages_review import RUN_HISTORY_UNDO
from beatneat.ui.review_apply_controller import ReviewApplyController

EXPECTED = {"status": "ready", "title": DISC, "release_id": RELEASE}


def _preview(service, seeded):
    return service.preview_review_apply(seeded.source_path, seeded.candidate_id)


def _execute(service, seeded, preview):
    return service.execute_review_apply(
        seeded.source_path,
        seeded.candidate_id,
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )


def test_apply_binds_disc_title_preview_and_rejects_a_change(approved):
    service, seeded = approved
    original = seeded.source_path.read_bytes()
    cache_release(service, release())
    off = _preview(service, seeded)
    assert off["manifest"]["managed_values"].get("disc_title") is None

    service.update_settings({"fill_missing_disc_titles": True})
    preview = _preview(service, seeded)
    values = preview["manifest"]["managed_values"]
    assert values["disc_number"] == 2 and values["track_number"] == 1
    assert values["disc_title"] == EXPECTED
    assert preview["confirmation_id"] != off["confirmation_id"]
    changed = release()
    changed["media"][1]["title"] = "Evening takes"
    cache_release(service, changed)
    with pytest.raises(ValueError, match=r"what would be written for .* changed since the preview"):
        _execute(service, seeded, preview)
    assert seeded.source_path.read_bytes() == original

    cache_release(service, release())
    result = _execute(service, seeded, preview)
    observed = ID3(Path(result["target_path"]), translate=False)
    assert read_disc_title(observed, kind="id3") == DISC
    service.undo_review_apply(result["operation_id"])
    assert seeded.source_path.read_bytes() == original


def test_desktop_automatic_and_bulk_previews_agree_and_respect_the_album_lock(approved):
    service, seeded = approved
    service.update_settings({"fill_missing_disc_titles": True})
    assert (
        _preview(service, seeded)["manifest"]["managed_values"]["disc_title"]["status"]
        == "needs_research"
    )
    cache_release(service, release())
    window = SimpleNamespace(
        _session_factory=service.session_factory,
        _user_settings=service._settings(),
        _library_spelling_cache=lambda: service._library_spellings,
        _library_album_cache=lambda: service._library_albums,
    )

    class DesktopManifest:
        _window = window
        _build_safe_manifest = ReviewApplyController._build_safe_manifest
        _build_file_manifest = ReviewApplyController._build_file_manifest

    for locked in (False, True):
        kwargs = dict(
            path=seeded.source_path,
            candidate_id=seeded.candidate_id,
            lock_title=False,
            lock_artist=False,
            lock_album=locked,
        )
        desktop, *_ = DesktopManifest()._build_file_manifest(**kwargs)
        automatic = service._build_file_manifest(**kwargs).manifest
        assert desktop.managed_values.disc_title == automatic.managed_values.disc_title
        if locked:
            assert desktop.managed_values.disc_title.status == "mismatch"
        else:
            assert desktop.managed_values.disc_title.document() == EXPECTED
    original = seeded.source_path.read_bytes()
    second = seeded.source_path.with_name("Manual.mp3")
    second.write_bytes(original)
    service.scan(selected_files=[second])
    manual = service.approve_values(
        second,
        title="Second",
        artist="Another artist",
        album="Other album",
        evidence_note="Synthetic.",
    )
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": manual["candidate_id"]},
    ]
    preview = service.preview_bulk_review_apply(selections)
    plans = {
        row["manifest"]["source"]["path"]: row["manifest"]["managed_values"]["disc_title"]
        for row in preview["plan"]["members"]
    }
    assert plans[str(seeded.source_path)] == EXPECTED
    assert plans[str(second)] is None
    receipt = service.execute_bulk_review_apply(
        selections, confirmation_id=preview["confirmation_id"]
    )
    assert read_disc_title(ID3(seeded.source_path), kind="id3") == DISC
    assert read_disc_title(ID3(second), kind="id3") is None
    service.undo_bulk_review_apply(receipt["operation_id"])
    assert seeded.source_path.read_bytes() == second.read_bytes() == original


def test_a_missing_disc_title_alone_cannot_trigger_full_auto(tmp_path, monkeypatch):
    from contextlib import closing

    from mutagen.id3 import TPOS
    from sqlalchemy import select
    from tests.unit.application.test_disc_titles import ALBUM, approve
    from tests.unit.automation.test_v0782_full_auto_plan import enable, plan_then_execute, retag

    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService
    from beatneat.db.models import InventoryRecordModel

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-only-missing-disc")
    path = seeded.source_path
    with closing(AutomationService.open(seeded.app_paths)) as service:
        enable(service, seeded, monkeypatch)
        service.update_settings(
            {"fill_missing_disc_titles": True, "path_update_mode": "keep_current"}
        )
        tags = ID3(path)
        tags.setall("TPOS", [TPOS(encoding=3, text=["2/2"])])
        tags.save(path)
        retag(service, path, title="Synthetic Verified Title", album=ALBUM, date="2026-01-01")
        with service.session_factory.begin() as session:
            record = session.scalar(select(InventoryRecordModel))
            record.disc_number = record.disc_total = 2
        approve(service, seeded)
        cache_release(service, release())
        manual = _preview(service, seeded)
        assert manual["manifest"]["managed_values"]["disc_title"] == EXPECTED
        original = path.read_bytes()
        plan, result = plan_then_execute(service, [path])
        (item,) = result["items"]
        assert item["outcome"] == "no_changes", item
        assert not item.get("metadata_operation_id") and not item.get("applied")
        assert plan["items"][0]["fields"]["write"] == {}
        assert path.read_bytes() == original
        assert list(path.parent.iterdir()) == [path]


def test_full_auto_writes_disc_title_and_artwork_and_undo_restores_both(tmp_path, monkeypatch):
    from contextlib import closing

    from tests.unit.automation.test_v0738_roll_forward_full_auto import _run_full_auto, _service

    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.db.models import IdentificationCandidateModel

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-disc-cover")
    original = seeded.source_path.read_bytes()
    with closing(_service(seeded, monkeypatch)) as service:
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            candidate.release_disc_number, candidate.release_disc_total = 2, 2
            candidate.release_track_number, candidate.release_track_total = 1, 1
        cache_release(service, release())
        service.update_settings({"fill_missing_disc_titles": True})
        item = _run_full_auto(service, seeded, monkeypatch)["items"][0]
        assert item["applied"] is True, item
        assert item["disc_title"]["after"] == DISC
        tags = ID3(Path(item["target_path"]), translate=False)
        assert tags.getall("APIC")
        assert read_disc_title(tags, kind="id3") == DISC
        undo = {"metadata_operation_id": item["metadata_operation_id"], "artwork_operation_ids": []}
        preview = service.preview_full_auto_item_undo(**undo)
        service.execute_full_auto_item_undo(**undo, confirmation_id=preview["confirmation_id"])
        assert seeded.source_path.read_bytes() == original


def test_database_history_releases_the_original_after_a_verified_disc_title_write(approved):
    service, seeded = approved
    service.update_settings(
        {"fill_missing_disc_titles": True, "backup_strategy": "database_history"}
    )
    cache_release(service, release())
    preview = _preview(service, seeded)
    assert preview["backup_retained"] is False
    service.update_settings({"backup_strategy": "full_file"})
    assert _preview(service, seeded)["confirmation_id"] != preview["confirmation_id"]
    service.update_settings({"backup_strategy": "database_history"})
    receipt = _execute(service, seeded, preview)
    assert receipt["backup_retained"] is False
    assert read_disc_title(ID3(Path(receipt["target_path"])), kind="id3") == DISC
    assert not Path(preview["manifest"]["backup_path"]).exists()


def test_one_preview_shows_the_exact_addition_or_reason_and_backup_policy(approved):
    from beatneat.automation.browser_review.apply_preview import PreviewPaths, _project

    service, seeded = approved
    path = seeded.source_path
    off = _preview(service, seeded)
    assert "disc_titles" not in off
    service.update_settings({"fill_missing_disc_titles": True})
    skipped = _preview(service, seeded)
    unknown = "The title of disc 2 isn't known, so it stays empty."
    assert skipped["disc_titles"][0]["reason"] == unknown
    assert skipped["disc_titles"][0]["after"] is None
    assert "Undo is possible" in skipped["backup_note"]

    def project():
        manifest = service._build_file_manifest(
            path=path,
            candidate_id=seeded.candidate_id,
            lock_album=False,
            lock_artist=False,
            lock_title=False,
        ).manifest
        return _project(manifest, PreviewPaths((path.parent,), full_paths=False), "song")

    assert project()["disc_title_note"] == unknown
    untitled = release()
    untitled["media"][1].pop("title")
    cache_release(service, untitled)
    assert project()["disc_title_note"] == unknown
    incomplete = release()
    incomplete["media"][0]["tracks"] = []
    cache_release(service, incomplete)
    assert project()["disc_title_note"] == (
        "The saved track list is incomplete. Research the song again to get the disc title."
    )
    cache_release(service, release())
    service.update_settings({"backup_strategy": "database_history"})
    preview = _preview(service, seeded)
    assert preview["backup_note"] == "Undo is possible. BeatNeat keeps the old tags."
    (row,) = preview["disc_titles"]
    assert row["path"] == str(path)
    assert row["before"] is None and row["after"] == DISC
    assert row["disc_number"] == 2 and row["status"] == "ready"
    assert "MusicBrainz" in row["source"] and RELEASE in row["source"]
    browser = project()
    assert {"field": "Disc 2 title", "before": None, "after": DISC} in browser["tags"]
    assert "MusicBrainz" in browser["disc_title_note"]
    assert str(path.parent) not in browser["disc_title_note"]


def test_full_auto_confirmation_binds_the_opt_in_and_retention_setting(approved):
    service, seeded = approved
    service.update_settings({"full_auto_processing_enabled": True, "online_lookup_enabled": True})
    source = [seeded.source_path]
    off = service.preview_full_auto(source)
    service.update_settings({"fill_missing_disc_titles": True})
    enabled = service.preview_full_auto(source)
    assert enabled["preview"]["settings"]["fill_missing_disc_titles"] is True
    assert "disc title" in enabled["warning"]
    assert "Undo" in enabled["warning"]
    assert enabled["backup_note"] in enabled["warning"]
    service.update_settings({"backup_strategy": "database_history"})
    history = service.preview_full_auto(source)
    assert RUN_HISTORY_UNDO.text in history["warning"]
    assert len({p["confirmation_id"] for p in (off, enabled, history)}) == 3

    cache_release(service, release())
    original = seeded.source_path.read_bytes()
    plan = service.plan_full_auto(source)
    (song,) = plan["items"]
    assert song["fields"]["write"]["disc_title"] == {"current": None, "planned": DISC}
    assert song["disc_title"]["release_id"] == RELEASE
    assert seeded.source_path.read_bytes() == original


def test_ordinary_album_gets_no_prompt_about_disc_titles(tmp_path):
    from contextlib import closing

    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-ordinary-album")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.approve(seeded.source_path, seeded.candidate_id)
        off = _preview(service, seeded)
        service.update_settings({"fill_missing_disc_titles": True})
        ordinary = _preview(service, seeded)
        assert ordinary["manifest"]["managed_values"]["disc_title"] is None
        assert "disc_titles" not in ordinary
        assert ordinary["confirmation_id"] == off["confirmation_id"]


def test_finished_song_requires_exact_applied_album_position_and_identifiers(approved):
    from dataclasses import replace

    from mutagen.id3 import TXXX

    from beatneat.application.disc_titles import finished_disc_title
    from beatneat.db.models import ReviewDecisionModel
    from beatneat.db.repositories import InventoryRepository
    from beatneat.db.review_repository import IdentificationReviewRepository

    service, seeded = approved
    cache_release(service, release())
    with service.session_factory() as session:
        decision_id = (
            IdentificationReviewRepository(session)
            .get_approved_decision(seeded.source_path, seeded.candidate_id)
            .id
        )
    saved = _execute(service, seeded, _preview(service, seeded))
    file = Path(saved["target_path"])
    with service.session_factory() as session:
        from sqlalchemy import select

        decision = session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == decision_id)
        )
        record = InventoryRepository(session).get_by_path(file)
        settings = service._settings()
        assert finished_disc_title(session, settings, record, decision) == (DISC, "")
        for wrong in (replace(record, disc_number=1), replace(record, album="Other album")):
            assert finished_disc_title(session, settings, wrong, decision)[0] is None
        tags = ID3(file, translate=False)
        tags.add(
            TXXX(
                encoding=1,
                desc="MusicBrainz Album Id",
                text=["12345678-1234-4234-9234-123456789003"],
            )
        )
        tags.save(file, v2_version=tags.version[1])
        assert finished_disc_title(session, settings, record, decision)[0] is None


def test_full_auto_estimate_excludes_a_refused_song(approved, monkeypatch):
    from beatneat.application.recovery_limit import format_bytes
    from beatneat.automation import service as automation

    service, seeded = approved
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "fill_missing_disc_titles": True,
            "rehearse_tag_writes": True,
        }
    )
    source = seeded.source_path
    refused = source.with_name("Rejected.mp3")
    refused.write_bytes(source.read_bytes())
    service.scan(selected_files=[refused])
    refusal = SimpleNamespace(document=lambda path: {"path": str(path), "reason": "refused"})
    monkeypatch.setattr(
        automation,
        "_rehearsed_write_refusal",
        lambda song, **kwargs: refusal if song.path == refused else None,
    )
    preview = service.preview_full_auto([source, refused])
    assert preview["write_refused_count"] == 1
    assert format_bytes(source.stat().st_size) in preview["backup_note"]
    assert preview["warning"].count(preview["backup_note"]) == 1


@pytest.mark.parametrize("filled", [True, False])
def test_activity_names_a_written_disc_title_and_never_reports_a_skip_as_a_clear(approved, filled):
    from beatneat.application.activity_feed import FieldChange, field_changes
    from beatneat.db.activity_repository import ActivityRepository
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui.activity_labels import field_words

    service, seeded = approved
    service.update_settings({"fill_missing_disc_titles": True})
    if filled:
        cache_release(service, release())
    event = _execute(service, seeded, _preview(service, seeded))["operation_id"]
    with service.session_factory() as session:
        document = ActivityRepository(session).prepared_payloads([event])[event]
    changes = [change for change in field_changes(document) if change.field == "disc_title"]
    if not filled:
        assert not changes
        return
    assert changes == [FieldChange("disc_title", "Disc title", None, DISC)]
    for language, caption in (
        ("de", "CD-Titel"),
        ("fr", "Titre du disque"),
        ("es", "Título del disco"),
    ):
        with using_catalog(load_catalog(language)):
            assert caption in field_words(changes[0])


@pytest.mark.parametrize(
    "raw,approved_album,expected",
    [
        ("Synthetic Verified Album", "Own Compilation", None),
        ("June\u2019s Songs (Super Deluxe Edition)", "June's Songs", DISC),
        ("June\u2019s Songs (Live)", "June's Songs", None),
    ],
)
def test_disc_titles_follow_the_researched_album_even_after_approved_edits(
    approved, raw, approved_album, expected
):
    from sqlalchemy import select

    from beatneat.application.disc_titles import finished_disc_title
    from beatneat.db.models import ReviewDecisionModel
    from beatneat.db.repositories import InventoryRepository
    from beatneat.db.review_repository import IdentificationReviewRepository

    service, seeded = approved
    original = seeded.source_path.read_bytes()
    cache_release(service, {**release(), "title": raw})
    edited = service.approve_values(
        seeded.source_path,
        release_candidate_id=seeded.candidate_id,
        album=approved_album,
        track_number=1,
        track_total=1,
        disc_number=2,
        disc_total=2,
        evidence_note="Edited album on the same synthetic recording.",
    )
    manual = SimpleNamespace(source_path=seeded.source_path, candidate_id=edited["candidate_id"])
    with service.session_factory() as session:
        approval = IdentificationReviewRepository(session).get_approved_decision(
            manual.source_path, manual.candidate_id
        )
        assert approval.proposed_album == approved_album
        decision_id = approval.id

    service.update_settings({"fill_missing_disc_titles": True})
    preview = _preview(service, manual)["manifest"]["managed_values"]["disc_title"]
    assert preview["title"] == expected
    assert preview["status"] == ("ready" if expected else "mismatch")

    # Complete the approval with the option off so Fill must decide independently.
    service.update_settings({"fill_missing_disc_titles": False})
    saved = _execute(service, manual, _preview(service, manual))
    file = Path(saved["target_path"])
    service.update_settings({"fill_missing_disc_titles": True})
    with service.session_factory() as session:
        decision = session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == decision_id)
        )
        record = InventoryRepository(session).get_by_path(file)
        assert record.album == approved_album
        finished = finished_disc_title(session, service._settings(), record, decision)
    service.undo_review_apply(saved["operation_id"])
    assert seeded.source_path.read_bytes() == original
    assert finished == ((DISC, "") if expected else (None, "needs research first"))
