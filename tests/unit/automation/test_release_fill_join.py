"""The two approved-release options work together at Apply and on finished songs."""

import json
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_disc_titles import DISC, approve, cache_release, release
from tests.unit.application.test_sort_name_plan import SORT, seed_sorts
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.automation.test_sort_names_apply import _confirm, _preview

from beatneat.audio.disc_titles import read_disc_title
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel


@pytest.mark.parametrize("disc,sorts", [(True, False), (False, True), (True, True)])
def test_fill_after_real_apply_uses_the_saved_approval_and_one_undo(
    tmp_path, monkeypatch, disc, sorts
):
    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        approve(service, seeded)
        cache_release(service, release())
        result = _confirm(service, seeded, _preview(service, seeded))
        path = Path(result["target_path"])
        before = path.read_bytes()
        assert not read_disc_title(ID3(path, translate=False), kind="id3")
        assert not ID3(path).getall("TSOP") and not ID3(path).getall("TSO2")
        service.update_settings(
            {"fill_missing_disc_titles": disc, "fill_missing_sort_names": sorts}
        )
        proposed = preview(service, whole_library=True)
        expected = {"disc_title": 1} if disc else {}
        if sorts:
            expected.update(artist_sort=1, album_artist_sort=1)
        assert proposed["fields_changed"] == expected, proposed["left_out"]
        assert path.read_bytes() == before
        confirmed = apply(service, proposed)
        assert confirmed["written"] == 1
        tags = ID3(path)
        if sorts:
            assert tags["TSOP"].text == tags["TSO2"].text == [SORT]
        else:
            assert not tags.getall("TSOP") and not tags.getall("TSO2")
        assert read_disc_title(ID3(path, translate=False), kind="id3") == (DISC if disc else None)
        again = preview(service, whole_library=True)
        assert again["write_count"] == 0, again["items"]
        undone = service.invoke("library.tags.undo", {"operation_id": confirmed["operation_id"]})
        assert undone["restored_count"] == 1 and path.read_bytes() == before


@pytest.mark.parametrize("disc,sorts", [(True, False), (False, True), (True, True)])
def test_combined_full_auto_preview_keeps_one_backup_note_for_eligible_songs(
    tmp_path, monkeypatch, disc, sorts
):
    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {
                "fill_missing_disc_titles": disc,
                "fill_missing_sort_names": sorts,
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            candidate.release_disc_number, candidate.release_disc_total = 2, 2
            candidate.release_track_number, candidate.release_track_total = 1, 1
        cache_release(service, release())
        selected = replace(
            service._review_queue_item(seeded.source_path), reason="Synthetic supported release."
        )
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _: (selected, False))
        monkeypatch.setattr(service_module, "_full_auto_integrity_audit_is_current", lambda _: True)
        monkeypatch.setattr(
            service, "discover_artwork", lambda *_a, **_k: {"recommended_candidate": None}
        )
        for strategy in ("full_file", "database_history"):
            service.update_settings({"backup_strategy": strategy})
            document = service.preview_full_auto([seeded.source_path])
            note = document["backup_note"]
            # Either setting has an Undo since 0.9.10, and the note says which.
            assert (
                "Undo is possible" if strategy == "full_file" else "uses history for the other"
            ) in note
            assert document["warning"].count(note) == 1
            assert bool(document.get("disc_titles_note")) == disc
            assert bool(document.get("sort_names_note")) == sorts


@pytest.mark.parametrize("disc,sorts", [(False, False), (True, False), (False, True), (True, True)])
def test_review_binds_both_preview_surfaces_and_one_copy_of_the_song(
    tmp_path, monkeypatch, disc, sorts
):
    from beatneat.application.backup_policy import tag_backup_note
    from beatneat.application.mutation_plan import deserialize_mutation_manifest
    from beatneat.audio.media import inspect_media
    from beatneat.automation.browser_review.apply_preview import _changes
    from beatneat.ui.review_items import managed_field_pairs

    seeded = seed_sorts(tmp_path, monkeypatch)
    original = seeded.source_path.read_bytes()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        approve(service, seeded)
        cache_release(service, release())
        service.update_settings(
            {"fill_missing_disc_titles": disc, "fill_missing_sort_names": sorts}
        )
        plan = _preview(service, seeded)
        manifest = deserialize_mutation_manifest(
            json.dumps(
                plan["confirmation_manifests"][0],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        pairs = managed_field_pairs(inspect_media(seeded.source_path).metadata, manifest)
        browser = _changes(manifest)
        for show, label, value in (
            (disc, "Disc 2 title", DISC),
            (sorts, "Artist sort", SORT),
            (sorts, "Album artist sort", SORT),
        ):
            assert ((label, None, value) in pairs) is show
            assert ({"field": label, "before": None, "after": value} in browser) is show
        if disc or sorts:
            assert plan["backup_note"] == tag_backup_note(
                manifest.backup_bytes, seeded.backup_directory, retained=True
            )
        else:
            assert not plan.get("backup_note")
            with pytest.raises(ValueError, match="Turn on"):
                service.invoke("library.tags.release.preview", {"whole_library": True})
        assert seeded.source_path.read_bytes() == original
        result = _confirm(service, seeded, plan)
        tags = ID3(Path(result["target_path"]), translate=False)
        assert read_disc_title(tags, kind="id3") == (DISC if disc else None)
        assert bool(tags.getall("TSOP")) is sorts
        assert bool(tags.getall("TSO2")) is sorts
        assert manifest.backup_path.read_bytes() == original
        service.undo_review_apply(result["operation_id"])
        assert seeded.source_path.read_bytes() == original


@pytest.mark.parametrize("strategy", ["full_file", "database_history"])
def test_selection_can_add_only_missing_credit_from_newer_research(tmp_path, monkeypatch, strategy):
    from tests.unit.application.test_finished_sort_names import _save_run

    from beatneat.application import identification_service, uat_seed
    from beatneat.application.fingerprint_service import FingerprintService
    from beatneat.db.repositories import InventoryRepository

    saved = {}
    encode = identification_service._recording_payload

    def earlier(recording):
        saved.update(encode(recording))
        legacy = encode(recording)
        del legacy["releases"][0]["artist_identities"]
        return legacy

    monkeypatch.setattr(identification_service, "_recording_payload", earlier)
    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        approve(service, seeded)
        cache_release(service, release())
        result = _confirm(service, seeded, _preview(service, seeded))
        path = Path(result["target_path"])
        original = path.read_bytes()
        service.update_settings(
            {
                "fill_missing_disc_titles": True,
                "fill_missing_sort_names": True,
                "backup_strategy": strategy,
            }
        )
        selection = [{"inventory_id": service.get_inventory(path)["id"], "path": str(path)}]
        initial = preview(service, tracks=selection)
        assert "album_artist_sort" not in initial["fields_changed"]
        FingerprintService(
            service.session_factory, uat_seed._SyntheticFingerprintAdapter(path)
        ).fingerprint_file(path)
        with service.session_factory.begin() as session:
            record = InventoryRepository(session).get_by_path(path)
            _save_run(session, record, saved)
        current = preview(service, tracks=selection)
        assert current["fields_changed"] == {
            "artist_sort": 1,
            "album_artist_sort": 1,
            "disc_title": 1,
        }, current["left_out"]
        assert path.read_bytes() == original
        # A fresh proof cannot expand the earlier confirmation.
        old = apply(service, initial)
        assert old["written"] == 0 and path.read_bytes() == original
        retained = strategy == "full_file"
        assert current["backup_retained"] is retained
        assert ("Undo is possible" if retained else "cannot be undone") in current["backup_note"]
        result = apply(service, current)
        assert result["written"] == 1
        backup = Path(current["items"][0]["backup_path"])
        assert backup.exists() is retained
        tags = ID3(path)
        assert tags["TSOP"].text == tags["TSO2"].text == [SORT]
        assert read_disc_title(tags, kind="id3") == DISC
        if retained:
            assert backup.read_bytes() == original
            service.invoke("library.tags.undo", {"operation_id": result["operation_id"]})
            assert path.read_bytes() == original
        else:
            assert result["undo_operation"] is None


@pytest.mark.parametrize(
    ("frame", "changed", "field"),
    [("TALB", "Personal album", "album"), ("TRCK", "7", "track"), ("TPOS", "3", "disc")],
)
def test_personal_album_track_or_disc_gets_its_own_reason(
    tmp_path, monkeypatch, frame, changed, field
):
    from mutagen.id3 import Frames

    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        approve(service, seeded)
        cache_release(service, release())
        result = _confirm(service, seeded, _preview(service, seeded))
        path = Path(result["target_path"])
        tags = ID3(path)
        tags.setall(frame, [Frames[frame](encoding=3, text=[changed])])
        tags.save(path)
        before = path.read_bytes()
        service.scan(roots=[path.parent])
        service.update_settings({"fill_missing_disc_titles": True})
        plan = preview(service, whole_library=True)
        assert plan["needs_research_count"] == 0 and plan["write_count"] == 0
        page = service.invoke(
            "library.tags.batch.items", {"confirmation_id": plan["preview_id"], "kind": "left_out"}
        )
        assert (
            field in page["items"][0]["reason"].lower()
            and "changed" in page["items"][0]["reason"].lower()
        )
        assert path.read_bytes() == before
