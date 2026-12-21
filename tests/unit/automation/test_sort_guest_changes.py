"""An artist's sort belongs to the main credit through a change of guest."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TMOO, TPE1, TPE2, TSO2, TSOP
from mutagen.mp4 import MP4
from tests.unit.application.test_sort_name_plan import ACT, ALBUM, GUEST
from tests.unit.audio.test_sort_names import _source, _values
from tests.unit.automation.test_sort_names_apply import _confirm, _preview

from beatneat.application import uat_seed
from beatneat.application.sort_names import plan_sort_names
from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy
from beatneat.audio.release_identity import (
    apply_id3_musicbrainz,
    apply_mp4_musicbrainz,
    apply_vorbis_musicbrainz,
)
from beatneat.audio.sort_names import read_sort_names
from beatneat.automation.service import AutomationService
from beatneat.domain.release_identity import MusicBrainzTags
from beatneat.domain.sort_names import SortNamePlan, SortNames, sort_belongs_to_old_artist
from beatneat.providers.musicbrainz import MusicBrainzArtistIdentity

MAIN = "Johnny Example"
SORT = "Example, Johnny"
ORDERS = (SORT, "Example, Johnny feat. Act, Guest", "Example, J.")
FORMATS = ("mp3", "flac", "m4a")
FORMS = (
    "feat. Guest Act",
    "ft. Guest Act",
    "featuring Guest Act",
    "with Guest Act",
    "(feat. Guest Act)",
    "[ft. Guest Act]",
    "(with Guest Act)",
)


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("form", FORMS)
def test_changing_the_guest_alone_preserves_the_main_artists_sort(form, order):
    credit = f"{MAIN} {form}"
    for old, new in ((credit, MAIN), (MAIN, credit), (credit, MAIN + " with Other Guest")):
        assert not sort_belongs_to_old_artist(old, new, order, (), ())
        assert not sort_belongs_to_old_artist(old, new, order, (ACT, GUEST), (ACT,))
    assert sort_belongs_to_old_artist(credit, "Jane Finch with Guest Act", order, (), ())


def _song(path, credit, order, with_ids, *, id3_version=3):
    _source(path)
    ids = MusicBrainzTags(artist_ids=(ACT, GUEST), album_artist_ids=(ACT, GUEST))
    if path.suffix == ".mp3":
        tags = ID3(path)
        if credit:
            for role in (TPE1, TPE2):
                tags.add(role(encoding=1, text=[credit]))
        for role in (TSOP, TSO2):
            tags.add(role(encoding=1, text=[order]))
        if with_ids:
            apply_id3_musicbrainz(tags, ids)
        if id3_version == 4:
            # A v2.4-only mood keeps the version even on an Apply before opting in to Fill.
            tags.add(TMOO(encoding=3, text=["Calm"]))
        tags.save(path, v2_version=id3_version)
    else:
        mp4 = path.suffix == ".m4a"
        audio = MP4(path) if mp4 else FLAC(path)
        if credit:
            for role in ("©ART", "aART") if mp4 else ("ARTIST", "ALBUMARTIST"):
                audio[role] = [credit]
        for role in ("soar", "soaa") if mp4 else ("ARTISTSORT", "ALBUMARTISTSORT"):
            audio[role] = [order]
        if with_ids:
            (apply_mp4_musicbrainz if mp4 else apply_vorbis_musicbrainz)(audio.tags, ids)
        audio.save()


def _seed(tmp_path, monkeypatch, fmt, *, old, order, with_ids=False, guest=False):
    original = uat_seed._SyntheticMusicBrainz.recording

    def recording(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        identities = (MusicBrainzArtistIdentity(ACT, MAIN, MAIN, SORT),)
        if guest:
            identities += (
                MusicBrainzArtistIdentity(GUEST, "Guest Act", "Guest Act", "Act, Guest"),
            )
        credit = MAIN + (" feat. Guest Act" if guest else "")
        values = {"artist_credit": credit, "artist_identities": identities}
        return replace(result, releases=(replace(result.releases[0], **values),), **values)

    monkeypatch.setattr(uat_seed._SyntheticMusicBrainz, "recording", recording)
    monkeypatch.setitem(
        uat_seed._SYNTHETIC_WRITERS, fmt, lambda path: _song(path, old, order, with_ids)
    )
    return uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-guest", media_format=fmt)


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("with_ids", (False, True))
@pytest.mark.parametrize("guest", (False, True))
@pytest.mark.parametrize("order", ORDERS)
def test_apply_keeps_both_sorts_when_the_guest_leaves(
    tmp_path, monkeypatch, fmt, with_ids, guest, order
):
    seeded = _seed(
        tmp_path,
        monkeypatch,
        fmt,
        old=MAIN + " feat. Guest Act",
        order=order,
        with_ids=with_ids,
        guest=guest,
    )
    assert bool(read_sort_names(seeded.source_path).identifiers.artist_ids) == with_ids
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"fill_missing_sort_names": True})
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = _preview(service, seeded)
        values = preview["manifest"]["managed_values"]
        assert values["artist"] == MAIN
        assert all("after" not in row for row in preview["sort_names"])
        result = _confirm(service, seeded, preview)
        saved = read_sort_names(Path(result["target_path"]))
        assert saved.artist_sort == saved.album_artist_sort == (order,)


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("changed", (False, True))
def test_apply_adds_a_guest_but_clears_sorts_only_for_a_new_main_artist(
    tmp_path, monkeypatch, fmt, changed
):
    old = MAIN + " (feat. Guest Act)" if changed else MAIN
    new = "Jane Finch" if changed else MAIN
    order = "Example, J."
    seeded = _seed(tmp_path, monkeypatch, fmt, old=old, order=order)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"fill_missing_sort_names": True})
        artist, album_artist = new + " ft. Guest Act", new + " [featuring Guest Act]"
        approval = service.approve_values(
            seeded.source_path,
            artist=artist,
            album_artist=album_artist,
            evidence_note="Synthetic credits with a guest.",
        )
        choice = replace(seeded, candidate_id=approval["candidate_id"])
        preview = _preview(service, choice)
        values = preview["manifest"]["managed_values"]
        assert (values["artist"], values["album_artist"]) == (artist, album_artist)
        assert [
            (row["before"], row["after"]) for row in preview["sort_names"] if "after" in row
        ] == ([(order, None), (order, None)] if changed else [])
        result = _confirm(service, choice, preview)
        saved = read_sort_names(Path(result["target_path"]))
        assert saved.artist_sort == saved.album_artist_sort == (() if changed else (order,))


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("guest", (False, True))
def test_only_proven_replacements_can_take_over_an_uncredited_sort(
    tmp_path, monkeypatch, fmt, guest
):
    old = "An earlier spelling"
    seeded = _seed(tmp_path, monkeypatch, fmt, old=None, order=old, guest=guest)
    original = seeded.source_path.read_bytes()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"fill_missing_sort_names": True})
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = _preview(service, seeded)
        assert [
            (row["before"], row["after"]) for row in preview["sort_names"] if "after" in row
        ] == ([] if guest else [(old, SORT), (old, SORT)])
        result = _confirm(service, seeded, preview)
        saved = read_sort_names(Path(result["target_path"]))
        assert saved.artist_sort == saved.album_artist_sort == (old if guest else SORT,)
        service.undo_review_apply(result["operation_id"])
        assert seeded.source_path.read_bytes() == original


@pytest.mark.parametrize("old", ("Earlier spelling", SORT))
def test_an_uncredited_role_needs_its_own_distinct_replacement(tmp_path, monkeypatch, old):
    seeded = _seed(tmp_path, monkeypatch, "mp3", old=None, order=old)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.approve(seeded.source_path, seeded.candidate_id)
        with service.session_factory() as session:
            for ids, role in (
                (MusicBrainzTags(artist_ids=(ACT,)), "artist_sort"),
                (MusicBrainzTags(album_artist_ids=(ACT,)), "album_artist_sort"),
            ):
                plan = plan_sort_names(
                    session,
                    seeded.candidate_id,
                    seeded.source_path,
                    artist=MAIN,
                    album_artist=MAIN,
                    album=ALBUM,
                    musicbrainz=ids,
                )
                assert plan.changes() == (
                    {} if old == SORT else {role: {"current": old, "planned": SORT}}
                )


def test_a_sort_without_a_credit_cannot_be_cleared_by_itself(tmp_path):
    source = tmp_path / "song.mp3"
    _song(source, None, SORT, False)
    before = source.read_bytes()
    for role in ("artist_sort", "album_artist_sort"):
        plan = SortNamePlan("mismatch", previous=SortNames(**{role: SORT}))
        with pytest.raises(ID3WriteError, match="unchanged"):
            stage_id3_copy(source, tmp_path / "target.mp3", _values(plan))
        assert source.read_bytes() == before
        assert not (tmp_path / "target.mp3").exists()
