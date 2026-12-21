"""The confirmation includes the entire song credit and the exact list it replaces."""

import json
from dataclasses import replace

import pytest
from tests.unit.application.test_mutation_plan import _build_manifest
from tests.unit.application.test_song_artist_plan import DUET, IDS, NAMES

from beatneat.application.backup_policy import requires_review_backup
from beatneat.application.mutation_plan import (
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.application.uat_seed import _RECORDING_ID, _RELEASE_ID
from beatneat.domain.song_artists import SongArtistPlan


def test_old_manifests_do_not_grow_a_new_field(tmp_path):
    original = _build_manifest(tmp_path)
    serialized = serialize_mutation_manifest(original)
    assert "song_artists" not in json.loads(serialized)["managed_values"]
    assert "keep_artist_list_version" not in json.loads(serialized)["managed_values"]
    assert deserialize_mutation_manifest(serialized) == original


def test_list_version_is_bound_to_a_write_without_a_list_plan(tmp_path):
    from beatneat.automation.serialization import jsonable

    original = _build_manifest(tmp_path)
    assert "keep_artist_list_version" not in jsonable(original.managed_values)
    values = replace(original.managed_values, keep_artist_list_version=True)
    manifest = build_mutation_manifest(
        decision_id=original.decision_id,
        source=original.source,
        library_root=original.library_root,
        managed_values=values,
        target_relative_path=original.target_relative_path,
        backup_root=original.backup_path.parent.parent,
    )
    text = serialize_mutation_manifest(manifest)
    assert manifest.manifest_id != original.manifest_id
    assert deserialize_mutation_manifest(text) == manifest
    assert json.loads(text)["managed_values"]["keep_artist_list_version"] is True
    for bad in [False, None, 1, "true"]:
        forged = json.loads(text)
        forged["managed_values"]["keep_artist_list_version"] = bad
        with pytest.raises(ValueError):
            deserialize_mutation_manifest(json.dumps(forged))


def test_a_fill_can_only_bind_the_exact_addition_and_original_ids(tmp_path, monkeypatch):
    from beatneat.audio import song_artists
    from beatneat.audio.id3_writer import ID3WriteError
    from beatneat.automation.tag_editor import _EMPTY_VALUES
    from beatneat.domain.tag_editor import TagPatch

    plan = SongArtistPlan(
        "ready",
        "id3v24",
        DUET,
        IDS,
        values=NAMES,
        recording_id=_RECORDING_ID,
        release_id=_RELEASE_ID,
    )
    patch = TagPatch((("song_artists", NAMES),), release_fill=True)
    values = replace(_EMPTY_VALUES, artist=DUET, tag_patch=patch, song_artists=plan)
    for bad in (
        replace(plan, values=NAMES[::-1]),
        replace(plan, display="Other"),
        replace(plan, previous=NAMES[::-1], previous_ids=IDS[::-1], previous_decision="earlier"),
    ):
        with pytest.raises(ValueError):
            replace(values, song_artists=bad)
    for ids in (IDS, IDS[::-1]):
        current = song_artists.StoredSongArtists("id3v24", artist_ids=ids, display=DUET)
        monkeypatch.setattr(
            song_artists, "read_song_artists", lambda _path, original=current: original
        )
        if ids == IDS:
            assert song_artists.prepare_song_artists(tmp_path, values).names == NAMES
        else:
            with pytest.raises(ID3WriteError):
                song_artists.prepare_song_artists(tmp_path, values)


@pytest.mark.parametrize("action", ["fill", "replace", "remove"])
def test_list_is_bound_even_when_the_price_is_a_kept_original(tmp_path, action):
    original = _build_manifest(tmp_path)
    names = () if action == "remove" else NAMES
    plan = SongArtistPlan(
        "cleared" if action == "remove" else "ready",
        "id3v24",
        NAMES[0] if action == "remove" else DUET,
        IDS[:1] if action == "remove" else IDS,
        values=names,
        recording_id=_RECORDING_ID,
        release_id=_RELEASE_ID,
        previous=() if action == "fill" else NAMES[::-1],
        previous_ids=() if action == "fill" else IDS[::-1],
        previous_decision=None if action == "fill" else "earlier",
    )
    manifest = build_mutation_manifest(
        decision_id=original.decision_id,
        source=original.source,
        library_root=original.library_root,
        managed_values=replace(original.managed_values, artist=plan.display, song_artists=plan),
        target_relative_path=original.target_relative_path,
        backup_root=tmp_path / "backups",
    )
    assert requires_review_backup(manifest) == (action != "fill")
    text = serialize_mutation_manifest(manifest)
    assert deserialize_mutation_manifest(text) == manifest
    data = json.loads(text)
    data["managed_values"]["song_artists"]["artist_ids"] = ["invalid"]
    with pytest.raises(ValueError):
        deserialize_mutation_manifest(json.dumps(data))
