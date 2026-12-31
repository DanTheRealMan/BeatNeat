"""Approved sort names travel with manual, batch and Full Auto tag writes."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_sort_name_plan import ACT, SORT, seed_sorts
from tests.unit.automation.test_v0861_repair_on_apply import _second_track

from beatneat.audio.media import inspect_media
from beatneat.automation import service as service_module
from beatneat.automation.browser_review.apply_preview import _changes
from beatneat.automation.service import AutomationService
from beatneat.ui.review_apply_controller import ReviewApplyController
from beatneat.ui.review_items import managed_field_pairs


def _preview(service, seeded):
    return service.preview_review_apply(seeded.source_path, seeded.candidate_id)


def _confirm(service, seeded, preview):
    return service.execute_review_apply(
        seeded.source_path,
        seeded.candidate_id,
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )


def _assert_sorts(song):
    written = ID3(song)
    assert written["TSOP"].text == [SORT]
    assert written["TSO2"].text == [SORT]


def test_approved_sorts_use_their_own_ids_and_bind_the_confirmation_and_undo(tmp_path, monkeypatch):
    seeded = seed_sorts(tmp_path, monkeypatch)
    source = seeded.source_path
    before = source.read_bytes()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.approve(source, seeded.candidate_id)
        off = _preview(service, seeded)
        assert off["manifest"]["managed_values"].get("sort_names") is None
        service.update_settings({"fill_missing_sort_names": True})
        preview = _preview(service, seeded)
        plan = preview["manifest"]["managed_values"]["sort_names"]
        assert plan["values"] == {"artist_sort": SORT, "album_artist_sort": SORT}
        assert plan["artist_id"] == plan["album_artist_id"] == ACT
        assert preview["confirmation_id"] != off["confirmation_id"]
        assert "Undo" in preview["backup_note"]
        assert [entry["after"] for entry in preview["sort_names"]] == [SORT, SORT]
        locked = service.preview_review_apply(source, seeded.candidate_id, lock_album=True)
        assert locked["manifest"]["managed_values"]["sort_names"]["status"] == "mismatch"
        with pytest.raises(ValueError, match="changed since the preview"):
            _confirm(service, seeded, off)
        assert source.read_bytes() == before
        result = _confirm(service, seeded, preview)
        assert result["backup_retained"] is True
        _assert_sorts(Path(result["target_path"]))
        service.undo_review_apply(result["operation_id"])
        assert source.read_bytes() == before


def test_database_history_only_is_explicit_and_still_has_an_undo(tmp_path, monkeypatch):
    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {"fill_missing_sort_names": True, "backup_strategy": "database_history"}
        )
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = _preview(service, seeded)
        assert preview["backup_retained"] is False
        assert preview["backup_note"] == "Undo is possible. BeatNeat keeps the old tags."
        original = seeded.source_path.read_bytes()
        result = _confirm(service, seeded, preview)
        assert result["backup_retained"] is False
        _assert_sorts(Path(result["target_path"]))
        service.undo_review_apply(result["operation_id"])
        assert seeded.source_path.read_bytes() == original


def test_existing_sorts_are_left_alone(tmp_path, monkeypatch):
    seeded = seed_sorts(tmp_path, monkeypatch, present=True)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"fill_missing_sort_names": True})
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = _preview(service, seeded)
        assert preview["manifest"]["managed_values"]["sort_names"]["values"] is None
        result = _confirm(service, seeded, preview)
        tags = ID3(Path(result["target_path"]))
        assert tags["TSOP"].text == ["My chosen spelling"]
        assert tags["TXXX:album_artist_sort"].text == ["My album order"]
        assert "TSO2" not in tags


def test_desktop_browser_and_bulk_share_the_same_two_fields_and_confirmation(tmp_path, monkeypatch):
    seeded = seed_sorts(tmp_path, monkeypatch)
    path = seeded.source_path
    before = path.read_bytes()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"fill_missing_sort_names": True})
        service.approve(path, seeded.candidate_id)
        other, second = _second_track(service, seeded, "Second.mp3", "Second")
        service.approve(other, second)
        selections = [
            {"path": str(path), "candidate_id": seeded.candidate_id},
            {"path": str(other), "candidate_id": second},
        ]
        preview = service.preview_bulk_review_apply(selections)
        bulk = preview["plan"]["members"][0]["manifest"]["managed_values"]["sort_names"]
        assert "Undo" in preview["backup_note"]
        assert preview["sort_names"][-1]["status"] == "needs_research"
        assert bulk == _preview(service, seeded)["manifest"]["managed_values"]["sort_names"]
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

        desktop, _, _, _ = DesktopManifest()._build_file_manifest(
            path=path,
            candidate_id=seeded.candidate_id,
            lock_title=False,
            lock_artist=False,
            lock_album=False,
        )
        assert desktop.managed_values.sort_names.document() == bulk
        pairs = managed_field_pairs(inspect_media(path).metadata, desktop)
        browser = _changes(desktop)
        for label in ("Artist sort", "Album artist sort"):
            assert (label, None, SORT) in pairs
            assert {"field": label, "before": None, "after": SORT} in browser
        receipt = service.execute_bulk_review_apply(
            selections,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        _assert_sorts(path)
        assert "TSO2" not in ID3(other) and "TSOP" not in ID3(other)
        service.undo_bulk_review_apply(receipt["operation_id"])
        assert path.read_bytes() == before


@pytest.mark.parametrize("complete", [False, True])
def test_full_auto_only_adds_sort_names_alongside_an_existing_tag_write(
    tmp_path, monkeypatch, complete
):
    seeded = seed_sorts(tmp_path, monkeypatch, complete=complete)
    before = seeded.source_path.read_bytes()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {
                "fill_missing_sort_names": True,
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        row = service._review_queue_item(seeded.source_path)
        eligible = replace(row, reason="Synthetic supported release.")
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _: (eligible, False))
        monkeypatch.setattr(service_module, "_full_auto_integrity_audit_is_current", lambda _: True)
        monkeypatch.setattr(
            service, "discover_artwork", lambda *_a, **_k: {"recommended_candidate": None}
        )
        plan = service.plan_full_auto([seeded.source_path])["items"][0]
        preview = service.preview_full_auto([seeded.source_path])
        assert "sort" in preview["sort_names_note"].lower()
        assert "Undo" in preview["backup_note"]
        actual = service.execute_full_auto(
            [seeded.source_path], confirmation_id=preview["confirmation_id"]
        )
        item = actual["items"][0]
        if complete:
            assert seeded.source_path.read_bytes() == before
            assert item["outcome"] == "no_changes"
            assert item["metadata_operation_id"] is None
            assert item["filename_operation_id"] is None
            assert "sort_names" not in item
            assert not {"artist_sort", "album_artist_sort"}.intersection(plan["fields"]["write"])
            assert plan["expected_outcome"] == "no_changes"
            return
        for field in ("artist_sort", "album_artist_sort"):
            assert plan["fields"]["write"][field] == {"current": None, "planned": SORT}
        assert item["outcome"] == "applied"
        assert [entry["after"] for entry in item["sort_names"]] == [SORT, SORT]
        written = Path(item["target_path"])
        _assert_sorts(written)
        assert "MVIN" not in ID3(written)


def test_full_auto_notes_count_only_the_eligible_song(tmp_path, monkeypatch):
    from beatneat.application.recovery_limit import format_bytes
    from beatneat.application.write_readiness import WriteRefusal

    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "fill_missing_sort_names": True,
                "rehearse_tag_writes": True,
                "online_lookup_enabled": True,
            }
        )
        other, _ = _second_track(service, seeded, "Second.mp3", "Second")
        monkeypatch.setattr(
            service_module,
            "_rehearsed_write_refusal",
            lambda source, **kw: (
                WriteRefusal("not_writable_staging", "Held") if source.path == other else None
            ),
        )
        preview = service.preview_full_auto([seeded.source_path, other])
        assert preview["write_refused_count"] == 1
        assert format_bytes(seeded.source_path.stat().st_size) in preview["backup_note"]
        assert preview["warning"].count(preview["backup_note"]) == 1


def test_activity_shows_only_added_sort_names_and_the_exact_replaced_value():
    from tests.unit.application.test_v0837le_activity_changes import _id3, _payload

    from beatneat.application.activity_feed import FieldChange, field_changes

    values = {"artist_sort": SORT, "album_artist_sort": SORT}
    managed = {"sort_names": {"status": "ready", "values": values}}
    items = [["ID3:TSO2", _id3("Various Artists"), "album_frames:album_artist_sort"]]
    assert field_changes(_payload(managed, items)) == (
        FieldChange("artist_sort", "Artist sort", None, SORT),
        FieldChange("album_artist_sort", "Album artist sort", "Various Artists", SORT),
    )
    values["album_artist_sort"] = None
    assert field_changes(_payload(managed, items)) == (
        FieldChange("artist_sort", "Artist sort", None, SORT),
    )


@pytest.mark.parametrize("alias", [True, False])
@pytest.mark.parametrize("variant", ["single", "both", "two", "padded"])
def test_existing_album_cleanup_and_sort_name_share_one_before_and_after(
    tmp_path, monkeypatch, alias, variant
):
    seeded = seed_sorts(tmp_path, monkeypatch, stale=True, alias=alias, stale_variant=variant)
    path = seeded.source_path
    before = path.read_bytes()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"fill_missing_sort_names": True})
        service.approve(path, seeded.candidate_id)
        preview = _preview(service, seeded)
        target = None if alias else SORT
        change = preview["sort_names"][1]
        assert change["before"] == "Various Artists"
        assert change["after"] == target
        if alias:
            assert change["status"] == "cleared" and "cleared" in change["reason"]
        from beatneat.ui.review_items import apply_change_rows, removal_label

        manifest = service._build_file_manifest(
            path=path,
            candidate_id=seeded.candidate_id,
            lock_title=False,
            lock_artist=False,
            lock_album=False,
        ).manifest
        rows = apply_change_rows(path.name, inspect_media(path).metadata, manifest)
        assert any(
            row.before == "Various Artists" and row.after == (target or removal_label())
            for row in rows
        )
        browser = _changes(manifest)
        assert [
            row
            for row in browser
            if row["field"] in {"Album artist sort", "Various Artists sort name"}
        ] == [{"field": "Album artist sort", "before": "Various Artists", "after": target}]
        plan, artists = service._planned_artist_tags(path, seeded.candidate_id, service._settings())
        assert artists is None
        assert plan["album_artist_sort"] == {"current": "Various Artists", "planned": target}
        result = _confirm(service, seeded, preview)
        saved = ID3(Path(result["target_path"]))
        assert "TXXX:ALBUMARTISTSORT" not in saved
        assert (saved["TSO2"].text if "TSO2" in saved else []) == ([target] if target else [])
        service.undo_review_apply(result["operation_id"])
        assert path.read_bytes() == before


def test_manual_approval_names_the_absent_release(tmp_path, monkeypatch):
    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"fill_missing_sort_names": True})
        approved = service.approve_values(
            seeded.source_path, album="River", evidence_note="The sleeve says River."
        )
        preview = service.preview_review_apply(seeded.source_path, approved["candidate_id"])
        assert {item["reason"] for item in preview["sort_names"]} == {"No release was approved."}
        assert {item["status"] for item in preview["sort_names"]} == {"no_release"}


def test_browser_keeps_album_cleanup_visible_beside_a_personal_sort(tmp_path, monkeypatch):
    seeded = seed_sorts(tmp_path, monkeypatch, stale=True, present=True)
    path = seeded.source_path
    before = path.read_bytes()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"fill_missing_sort_names": True})
        service.approve(path, seeded.candidate_id)
        manifest = service._build_file_manifest(
            path=path,
            candidate_id=seeded.candidate_id,
            lock_title=False,
            lock_artist=False,
            lock_album=False,
        ).manifest
        assert manifest.managed_values.sort_names.values is None
        assert {"field": "Various Artists sort name", "after": None} in _changes(manifest)
        result = _confirm(service, seeded, _preview(service, seeded))
        saved = ID3(Path(result["target_path"]))
        assert "TSO2" not in saved
        assert saved["TXXX:album_artist_sort"].text == ["My album order"]
        service.undo_review_apply(result["operation_id"])
        assert path.read_bytes() == before
