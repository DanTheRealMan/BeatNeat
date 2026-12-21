"""Complete recording lists travel with a reviewed write and keep the credit intact."""

from contextlib import closing
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_song_artist_plan import DUET, IDS, NAMES, duet_seed
from tests.unit.automation.test_sort_names_apply import _confirm, _preview
from tests.unit.automation.test_v0861_repair_on_apply import _second_track

from beatneat.audio.song_artists import read_song_artists
from beatneat.automation.service import AutomationService


@pytest.mark.parametrize("fmt", ["mp3", "flac", "m4a"])
def test_opt_in_requires_a_new_confirmation_and_keeps_the_display(fmt, tmp_path, monkeypatch):
    seed = duet_seed(tmp_path, monkeypatch, fmt)
    path = seed.source_path
    original = path.read_bytes()
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"featured_artist_policy": "include_featured"})
        service.approve(path, seed.candidate_id)
        off = _preview(service, seed)
        assert "song_artists" not in off["manifest"]["managed_values"]
        service.update_settings({"fill_missing_song_artists": True})
        on = _preview(service, seed)
        assert on["writable"], on["write_refusal"]
        (row,) = on["song_artists"]
        assert row["status"] == "ready" and row["display"] == DUET
        assert row["after"] == list(NAMES) and row["artist_ids"] == list(IDS)
        assert "Undo" in on["backup_note"]
        assert on["confirmation_id"] != off["confirmation_id"]
        with pytest.raises(ValueError, match="changed since the preview"):
            _confirm(service, seed, off)
        assert path.read_bytes() == original
        locked = service.preview_review_apply(path, seed.candidate_id, lock_artist=True)
        assert not locked["manifest"]["managed_values"]["song_artists"]["values"]
        receipt = _confirm(service, seed, on)
        actual = read_song_artists(Path(receipt["target_path"]))
        assert (actual.names, actual.display, actual.artist_ids) == (NAMES, DUET, IDS)
        if fmt == "mp3":
            tags = ID3(receipt["target_path"], translate=False)
            assert tags.version[1] == 4 and tags["TXXX:ARTISTS"].text == list(NAMES)
            assert "TXXX:Artists" not in tags
        assert receipt["song_artists"] == on["song_artists"]
        service.undo_review_apply(receipt["operation_id"])
        assert path.read_bytes() == original


def test_v23_solo_needs_no_artist_list_in_review_or_fill(tmp_path, monkeypatch):
    from tests.unit.automation.test_release_fill_batches import preview
    from tests.unit.automation.test_sort_guest_changes import MAIN, SORT, _seed

    seed = _seed(tmp_path, monkeypatch, "mp3", old=MAIN, order=SORT)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"fill_missing_song_artists": True})
        service.approve(seed.source_path, seed.candidate_id)
        plan = _preview(service, seed)
        (row,) = plan["song_artists"]
        assert row["native"] == "id3v23"
        assert row["reason"] == "Only collaborations need a separate list."
        result = _confirm(service, seed, plan)
        stored = read_song_artists(Path(result["target_path"]))
        assert stored.native == "id3v23" and not stored.names
        fill = preview(service, whole_library=True)
        assert fill["needs_research_count"] == fill["write_count"] == 0
        assert not fill["left_out"] and "confirmation_id" not in fill


def test_review_and_fill_skip_the_list_for_id3v23_without_changing_version(tmp_path, monkeypatch):
    from tests.unit.automation.test_release_fill_batches import preview

    reason = "This file's tag version can't hold a list that servers read. Nothing was added."
    seed = duet_seed(tmp_path, monkeypatch, id3_version=3)
    path = seed.source_path
    original = path.read_bytes()
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"featured_artist_policy": "include_featured", "fill_missing_song_artists": True}
        )
        service.approve(path, seed.candidate_id)
        plan = _preview(service, seed)
        (row,) = plan["song_artists"]
        assert row["reason"] == reason and row["before"] == row["after"] == []
        receipt = _confirm(service, seed, plan)
        saved = Path(receipt["target_path"])
        after = saved.read_bytes()
        artists = read_song_artists(saved)
        assert artists.native == "id3v23" and not artists.names
        assert artists.display == DUET and artists.artist_ids == IDS
        fill = preview(service, whole_library=True)
        assert fill["needs_research_count"] == fill["write_count"] == 0
        assert "confirmation_id" not in fill
        assert fill["left_out"][0]["reason"] == reason
        assert saved.read_bytes() == after
        service.undo_review_apply(receipt["operation_id"])
        assert path.read_bytes() == original


def test_bulk_preview_has_a_skip_and_a_duet_and_undo_recovers_both(tmp_path, monkeypatch):
    seed = duet_seed(tmp_path, monkeypatch)
    path = seed.source_path
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"featured_artist_policy": "include_featured", "fill_missing_song_artists": True}
        )
        service.approve(path, seed.candidate_id)
        other, candidate = _second_track(service, seed, "Second.mp3", "Second")
        service.approve(other, candidate)
        before = path.read_bytes(), other.read_bytes()
        selection = [
            {"path": str(path), "candidate_id": seed.candidate_id},
            {"path": str(other), "candidate_id": candidate},
        ]
        preview = service.preview_bulk_review_apply(selection)
        assert [row["status"] for row in preview["song_artists"]] == ["ready", "needs_research"]
        result = service.execute_bulk_review_apply(
            selection,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        assert read_song_artists(path).names == NAMES
        assert not read_song_artists(other).names
        assert result["song_artists"] == preview["song_artists"]
        service.undo_bulk_review_apply(result["operation_id"])
        assert before == (path.read_bytes(), other.read_bytes())
