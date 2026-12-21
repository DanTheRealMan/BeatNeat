"""Full Auto never changes its decision to write because of a separate list."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TXXX
from tests.unit.application.test_song_artist_plan import NAMES, duet_seed
from tests.unit.automation import test_sort_guest_changes as guests

from beatneat.audio.song_artists import read_song_artists
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService


@pytest.mark.parametrize("personal,include", [(False, True), (True, True), (False, False)])
def test_full_auto_only_adds_the_approved_guest_and_never_holds_a_personal_list(
    tmp_path, monkeypatch, personal, include
):
    song = guests._song

    def custom(path, *args, **kwargs):
        song(path, *args, **kwargs)
        if personal:
            tags = ID3(path)
            tags.add(TXXX(encoding=1, desc="ARTISTS", text=["One", "Two"]))
            tags.save(path, v2_version=4)

    monkeypatch.setattr(guests, "_song", custom)
    seed = duet_seed(tmp_path, monkeypatch, with_ids=personal)
    path = seed.source_path
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "fill_missing_song_artists": True,
                "featured_artist_policy": "include_featured" if include else "primary_only",
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seed.backup_directory),
            }
        )
        row = replace(service._review_queue_item(path), reason="Synthetic supported release.")
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _: (row, False))
        monkeypatch.setattr(service_module, "_full_auto_integrity_audit_is_current", lambda _: True)
        monkeypatch.setattr(
            service, "discover_artwork", lambda *_a, **_k: {"recommended_candidate": None}
        )
        plan = service.plan_full_auto([path])["items"][0]
        preview = service.preview_full_auto([path])
        assert "original" in preview["song_artists_note"].lower()
        changes = plan["fields"]["write"]
        if include and not personal:
            assert changes["song_artists"] == {"current": None, "planned": list(NAMES)}
        else:
            assert "song_artists" not in changes
        item = service.execute_full_auto([path], confirmation_id=preview["confirmation_id"])[
            "items"
        ][0]
        assert item["outcome"] == "applied", item
        if personal:
            assert "Separate artists stay as they are" in item["song_artists"][0]["reason"]
            assert item["song_artists"][0]["status"] == "protected"
        actual = read_song_artists(Path(item["target_path"]))
        assert actual.names == (("One", "Two") if personal else NAMES if include else ())
        assert item["song_artists"][0]["after"] == list(actual.names)


def test_an_approved_guest_removal_keeps_the_original_even_in_history_only(tmp_path, monkeypatch):
    from tests.unit.automation.test_release_apply_changes import _second_proposal
    from tests.unit.automation.test_sort_names_apply import _confirm, _preview

    seed = duet_seed(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"featured_artist_policy": "include_featured", "fill_missing_song_artists": True}
        )
        service.approve(seed.source_path, seed.candidate_id)
        path = Path(_confirm(service, seed, _preview(service, seed))["target_path"])
        before = path.read_bytes()
        proposal = _second_proposal(service, path, monkeypatch)
        service.approve(path, proposal.candidate_id)
        service.update_settings(
            {
                "backup_strategy": "database_history",
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
            }
        )
        row = replace(service._review_queue_item(path), reason="Synthetic supported release.")
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _: (row, False))
        monkeypatch.setattr(service_module, "_full_auto_integrity_audit_is_current", lambda _: True)
        monkeypatch.setattr(
            service, "discover_artwork", lambda *_a, **_k: {"recommended_candidate": None}
        )
        plan = service.plan_full_auto([path])["items"][0]
        assert plan["fields"]["write"]["song_artists"] == {"current": list(NAMES), "planned": None}
        preview = service.preview_full_auto([path])
        assert "original" in preview["backup_note"].lower()
        item = service.execute_full_auto([path], confirmation_id=preview["confirmation_id"])[
            "items"
        ][0]
        assert item["outcome"] == "applied" and item["backup_retained"]
        (separate,) = item["song_artists"]
        assert separate["before"] == list(NAMES) and separate["after"] == []
        assert not read_song_artists(Path(item["target_path"])).names
        service.undo_review_apply(item["metadata_operation_id"])
        assert path.read_bytes() == before


def test_a_missing_list_alone_cannot_make_full_auto_rewrite_a_finished_duet(tmp_path, monkeypatch):
    from tests.unit.automation.test_song_artists_fill import _finish
    from tests.unit.automation.test_song_artists_history import research_duet

    seed = duet_seed(tmp_path, monkeypatch)
    path = seed.source_path
    with closing(AutomationService.open(seed.app_paths)) as service:
        _finish(service, seed)
        before = path.read_bytes()
        research_duet(service, path, monkeypatch, reverse=False)
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
            }
        )
        row = replace(service._review_queue_item(path), reason="Synthetic supported release.")
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _: (row, False))
        monkeypatch.setattr(service_module, "_full_auto_integrity_audit_is_current", lambda _: True)
        monkeypatch.setattr(
            service, "discover_artwork", lambda *_a, **_k: {"recommended_candidate": None}
        )
        service.update_settings({"fill_missing_song_artists": False})
        off = service.plan_full_auto([path])["items"][0]
        service.update_settings({"fill_missing_song_artists": True})
        plan = service.plan_full_auto([path])["items"][0]
        assert plan["expected_outcome"] == off["expected_outcome"]
        assert plan["fields"]["write"] == off["fields"]["write"] == {}
        assert "song_artists" not in plan["fields"]["write"]
        preview = service.preview_full_auto([path])
        item = service.execute_full_auto([path], confirmation_id=preview["confirmation_id"])[
            "items"
        ][0]
        assert item["outcome"] == "no_changes" and item["metadata_operation_id"] is None
        assert path.read_bytes() == before
