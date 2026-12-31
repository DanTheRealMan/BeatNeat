"""An older MP3 tag moves to ID3v2.4 for its list only by an own choice, with an exact Undo."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_song_artist_plan import DUET, IDS, NAMES, duet_seed
from tests.unit.audio.test_v0760_unparsed_frames import _with_frames
from tests.unit.automation.test_release_fill_batches import apply
from tests.unit.automation.test_release_fill_batches import preview as fill_preview
from tests.unit.automation.test_sort_names_apply import _confirm, _preview
from tests.unit.automation.test_v0861_repair_on_apply import _second_track

from beatneat.application import uat_seed
from beatneat.audio.song_artists import read_song_artists
from beatneat.automation import service as service_module
from beatneat.automation import tag_editor_batches as batches
from beatneat.automation.service import AutomationService

VERSION = {"current": ["ID3v2.3"], "planned": ["ID3v2.4"]}
NOTE = "Some old car stereos and older Windows versions show such files without title or artist."
LISTS = {"featured_artist_policy": "include_featured", "fill_missing_song_artists": True}
SWITCH = {**LISTS, "song_artists_id3v24": True}
FULL_AUTO = {
    "full_auto_processing_enabled": True,
    "online_lookup_enabled": True,
    "embed_artwork": True,
}


def _version(path):
    return ID3(path, translate=False).version[1]


@pytest.fixture
def older(tmp_path, monkeypatch):
    """An approved duet whose MP3 has an ID3v2.3 tag."""
    seed = duet_seed(tmp_path, monkeypatch, id3_version=3)
    assert _version(seed.source_path) == 3
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(LISTS)
        service.approve(seed.source_path, seed.candidate_id)
        yield service, seed


def _finished(service, seed):
    """The credit is applied without a list, as before the choice was made."""
    receipt = _confirm(service, seed, _preview(service, seed))
    path = Path(receipt["target_path"])
    assert _version(path) == 3 and not read_song_artists(path).names
    return path


def test_the_choice_is_off_at_first_and_does_nothing_without_the_list_option(older):
    service, seed = older
    off = _preview(service, seed)
    assert "tag_version_count" not in off and "tag_version" not in off["song_artists"][0]
    assert "switch_from" not in off["manifest"]["managed_values"]["song_artists"]
    service.update_settings({"fill_missing_song_artists": False, "song_artists_id3v24": True})
    alone = _preview(service, seed)
    assert "song_artists" not in alone and "tag_version_count" not in alone
    path = Path(_confirm(service, seed, alone)["target_path"])
    assert _version(path) == 3


@pytest.mark.parametrize("strategy", ["full_file", "database_history"])
def test_review_changes_the_tag_with_its_own_line_and_an_exact_undo(older, strategy):
    service, seed = older
    path = seed.source_path
    original = path.read_bytes()
    before = _preview(service, seed)
    service.update_settings({**SWITCH, "backup_strategy": strategy})
    plan = _preview(service, seed)
    assert plan["writable"], plan["write_refusal"]
    (row,) = plan["song_artists"]
    assert row["tag_version"] == VERSION and row["after"] == list(NAMES)
    assert row["reason"].endswith("The tag becomes ID3v2.4.")
    assert plan["tag_version_count"] == 1
    assert plan["tag_version_note"].startswith("1 file changes to ID3v2.4")
    assert NOTE in plan["tag_version_note"]
    # The original is kept for this file even when the other writes only keep their history.
    assert plan["backup_retained"] is True and "Undo" in plan["backup_note"]
    with pytest.raises(ValueError, match="changed since the preview"):
        _confirm(service, seed, before)
    assert path.read_bytes() == original

    receipt = _confirm(service, seed, plan)
    saved = Path(receipt["target_path"])
    assert _version(saved) == 4 and receipt["backup_retained"]
    stored = read_song_artists(saved)
    assert (stored.names, stored.display, stored.artist_ids) == (NAMES, DUET, IDS)
    assert receipt["tag_version_count"] == 1
    assert receipt["song_artists"] == plan["song_artists"]
    service.undo_review_apply(receipt["operation_id"])
    assert path.read_bytes() == original


def test_turning_the_choice_off_after_the_preview_needs_a_new_preview(older):
    service, seed = older
    original = seed.source_path.read_bytes()
    service.update_settings(SWITCH)
    plan = _preview(service, seed)
    service.update_settings({"song_artists_id3v24": False})
    with pytest.raises(ValueError, match="changed since the preview"):
        _confirm(service, seed, plan)
    assert seed.source_path.read_bytes() == original


def test_a_song_without_a_list_keeps_its_older_tag(tmp_path, monkeypatch):
    from tests.unit.automation.test_sort_guest_changes import MAIN, SORT, _seed

    seed = _seed(tmp_path, monkeypatch, "mp3", old=MAIN, order=SORT)
    assert _version(seed.source_path) == 3
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(SWITCH)
        service.approve(seed.source_path, seed.candidate_id)
        plan = _preview(service, seed)
        assert plan["song_artists"][0]["reason"] == "Only collaborations need a separate list."
        assert "tag_version_count" not in plan
        path = Path(_confirm(service, seed, plan)["target_path"])
        assert _version(path) == 3


def test_a_selection_counts_only_the_files_that_change(older):
    service, seed = older
    path = seed.source_path
    other, candidate = _second_track(service, seed, "Second.mp3", "Second")
    service.approve(other, candidate)
    service.update_settings(SWITCH)
    before = path.read_bytes(), other.read_bytes()
    selection = [
        {"path": str(path), "candidate_id": seed.candidate_id},
        {"path": str(other), "candidate_id": candidate},
    ]
    plan = service.preview_bulk_review_apply(selection)
    assert len(plan["song_artists"]) == 2 and plan["tag_version_count"] == 1
    result = service.execute_bulk_review_apply(
        selection,
        confirmation_id=plan["confirmation_id"],
        source_removal_confirmation_id=plan["source_removal_confirmation_id"],
    )
    assert result["tag_version_count"] == 1
    assert (_version(path), _version(other)) == (4, before[1][3])
    service.undo_bulk_review_apply(result["operation_id"])
    assert before == (path.read_bytes(), other.read_bytes())


def test_fill_has_an_own_total_a_note_and_an_exact_undo(older):
    service, seed = older
    path = _finished(service, seed)
    before = path.read_bytes()
    left = fill_preview(service, whole_library=True)
    assert left["write_count"] == 0 and "tag_version_count" not in left
    service.update_settings(SWITCH)
    plan = fill_preview(service, whole_library=True)
    assert plan["write_count"] == plan["tag_version_count"] == 1
    assert plan["fields_changed"] == {"song_artists": 1, "tag_version": 1}
    assert NOTE in plan["tag_version_note"]
    (item,) = plan["items"]
    assert item["changes"] == [
        {"field": "song_artists", "before": [], "after": list(NAMES)},
        {"field": "tag_version", "before": ["ID3v2.3"], "after": ["ID3v2.4"]},
    ]
    assert item["song_artists"]["tag_version"] == VERSION
    result = apply(service, plan)
    assert result["written"] == 1, result
    assert _version(path) == 4 and read_song_artists(path).names == NAMES
    entries = service.invoke("history.activity", {"filter": "tools"})["entries"]
    (edit,) = [row for row in entries if row["source"] == "tag-editor"]
    undone = service.invoke(batches.TAG_UNDO, {"operation_id": edit["undo_operation_id"]})
    assert undone["restored_count"] == 1
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "field",
    [
        b"COMM\x00\x00\x00\x05\x00\x00\x00eng\x00",
        b"TENC\x00\x00\x00\x01\x00\x00\x00",
        b"WXXX\x00\x00\x00\x02\x00\x00\x00\x00",
    ],
)
def test_an_empty_field_does_not_keep_the_file_out(older, field):
    service, seed = older
    path = _with_frames(_finished(service, seed), field)
    service.scan(selected_files=[path])
    before = path.read_bytes()
    service.update_settings(SWITCH)
    plan = fill_preview(service, whole_library=True)
    assert plan["write_count"] == plan["tag_version_count"] == 1, plan["left_out"]
    assert apply(service, plan)["written"] == 1
    assert _version(path) == 4 and read_song_artists(path).names == NAMES
    assert field in path.read_bytes()
    entries = service.invoke("history.activity", {"filter": "tools"})["entries"]
    (edit,) = [row for row in entries if row["source"] == "tag-editor"]
    service.invoke(batches.TAG_UNDO, {"operation_id": edit["undo_operation_id"]})
    assert path.read_bytes() == before


def test_an_unknown_field_keeps_the_file_out_with_its_reason(older):
    service, seed = older
    field = b"EQUA\x00\x00\x00\x05\x00\x00\x10\x01\x02\x03\x04"
    path = _with_frames(_finished(service, seed), field)
    service.scan(selected_files=[path])
    before = path.read_bytes()
    service.update_settings(SWITCH)
    plan = fill_preview(service, whole_library=True)
    assert plan["write_count"] == 0
    assert plan["left_out"][0]["reason"] == (
        "This tag holds older data without an exact place in ID3v2.4. "
        "Its version stays and nothing was added."
    )
    assert path.read_bytes() == before


def test_fill_leaves_the_list_out_when_undo_could_not_bring_the_older_tag_back(older):
    service, seed = older
    path = _finished(service, seed)
    before = path.read_bytes()
    service.update_settings({**SWITCH, "backup_strategy": "database_history"})
    plan = fill_preview(service, whole_library=True)
    assert plan["write_count"] == 0 and "confirmation_id" not in plan
    assert plan["left_out"][0]["reason"] == (
        "Changing the tag to ID3v2.4 needs full backups, and yours are off. Nothing was added."
    )
    assert path.read_bytes() == before


def test_a_fill_confirmed_with_the_choice_does_not_run_without_it(older):
    service, seed = older
    path = _finished(service, seed)
    before = path.read_bytes()
    service.update_settings(SWITCH)
    plan = fill_preview(service, whole_library=True)
    service.update_settings({"song_artists_id3v24": False})
    with pytest.raises(ValueError):
        apply(service, plan)
    assert path.read_bytes() == before


def _genre_edit(service, path):
    track = {"inventory_id": service.get_inventory(path)["id"], "path": str(path)}
    return {
        "tracks": [{**track, "actions": [{"action": "set", "field": "genre", "value": "Folk"}]}]
    }


def full_auto_duet(tmp_path, monkeypatch, **options):
    """Research the fixture's song so a title warning doesn't block the artist choice."""
    recording = uat_seed._SyntheticMusicBrainz.recording

    def matching(self, *args, **kwargs):
        return replace(recording(self, *args, **kwargs), title="Fresh Ink")

    monkeypatch.setattr(uat_seed._SyntheticMusicBrainz, "recording", matching)
    return duet_seed(tmp_path, monkeypatch, **options)


def _full_auto(service, seed, monkeypatch):
    row = replace(
        service._review_queue_item(seed.source_path), reason="Synthetic supported release."
    )
    monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
    monkeypatch.setattr(service, "_full_auto_review_selection", lambda _: (row, False))
    monkeypatch.setattr(service_module, "_full_auto_integrity_audit_is_current", lambda _: True)
    monkeypatch.setattr(
        service, "discover_artwork", lambda *_a, **_k: {"recommended_candidate": None}
    )


@pytest.mark.parametrize("strategy", ["full_file", "database_history"])
def test_full_auto_plans_and_makes_the_change_and_always_keeps_the_original(
    tmp_path, monkeypatch, strategy
):
    seed = full_auto_duet(tmp_path, monkeypatch, id3_version=3)
    path = seed.source_path
    original = path.read_bytes()
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                **LISTS,
                **FULL_AUTO,
                "backup_directory": str(seed.backup_directory),
                "backup_strategy": strategy,
            }
        )
        _full_auto(service, seed, monkeypatch)
        off = service.plan_full_auto([path])
        assert "tag_version_count" not in off
        assert "fields" in off["items"][0], off["items"][0].get("hold")
        assert "song_artists" not in off["items"][0]["fields"]["write"]
        assert "tag_version_note" not in service.preview_full_auto([path])
        service.update_settings({"song_artists_id3v24": True})
        plan = service.plan_full_auto([path])
        assert plan["tag_version_count"] == 1 and NOTE in plan["tag_version_note"]
        assert plan["items"][0]["fields"]["write"]["tag_version"] == VERSION
        preview = service.preview_full_auto([path])
        assert NOTE in preview["tag_version_note"]
        assert preview["preview"]["settings"]["song_artists_id3v24"] is True
        (item,) = service.execute_full_auto([path], confirmation_id=preview["confirmation_id"])[
            "items"
        ]
        assert item["outcome"] == "applied", item
        assert item["song_artists"][0]["tag_version"] == VERSION
        saved = Path(item["target_path"])
        assert _version(saved) == 4 and read_song_artists(saved).names == NAMES
        service.undo_review_apply(item["metadata_operation_id"])
        assert path.read_bytes() == original


OPTIONS = [
    {"fill_missing_song_artists": True, "song_artists_id3v24": False},
    {"fill_missing_song_artists": False, "song_artists_id3v24": True},
    # The list itself keeps the version. Turning both off only stops new lists and changes.
    {"fill_missing_song_artists": False, "song_artists_id3v24": False},
]


@pytest.mark.parametrize("options", OPTIONS)
def test_a_later_edit_keeps_the_list_and_its_version_whatever_the_options_say(older, options):
    service, seed = older
    service.update_settings(SWITCH)
    path = Path(_confirm(service, seed, _preview(service, seed))["target_path"])
    assert _version(path) == 4
    service.update_settings({**options, "tag_editor_enabled": True})
    before = path.read_bytes()
    edit = service.invoke("library.tags.preview", _genre_edit(service, path))
    receipt = service.invoke("library.tags.apply", {"confirmation_id": edit["confirmation_id"]})
    assert _version(path) == 4 and read_song_artists(path).names == NAMES
    service.undo_review_apply(receipt["operation_id"])
    assert path.read_bytes() == before


@pytest.mark.parametrize("options", OPTIONS[1:])
def test_a_later_review_apply_without_the_list_option_leaves_the_list_as_it_is(
    older, monkeypatch, options
):
    from tests.unit.automation.test_release_apply_changes import _second_proposal

    service, seed = older
    service.update_settings(SWITCH)
    path = Path(_confirm(service, seed, _preview(service, seed))["target_path"])
    listed = ID3(path, translate=False)["TXXX:ARTISTS"].text
    service.update_settings(options)
    before = path.read_bytes()
    proposal = _second_proposal(service, path, monkeypatch)
    service.approve(path, proposal.candidate_id)
    plan = _preview(service, proposal)
    assert "song_artists" not in plan and "tag_version_count" not in plan
    receipt = _confirm(service, proposal, plan)
    saved = Path(receipt["target_path"])
    assert saved.read_bytes() != before
    tags = ID3(saved, translate=False)
    assert tags.version[1] == 4 and tags["TXXX:ARTISTS"].text == listed == list(NAMES)
    service.undo_review_apply(receipt["operation_id"])
    assert path.read_bytes() == before


def test_with_both_options_off_an_older_tag_gets_no_list_and_no_new_version(older):
    service, seed = older
    path = _finished(service, seed)
    service.update_settings({"fill_missing_song_artists": False, "tag_editor_enabled": True})
    edit = service.invoke("library.tags.preview", _genre_edit(service, path))
    service.invoke("library.tags.apply", {"confirmation_id": edit["confirmation_id"]})
    assert _version(path) == 3 and not read_song_artists(path).names
