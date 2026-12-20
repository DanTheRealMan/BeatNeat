"""The approved role and disc changes bind exactly the original native fields."""

from dataclasses import replace

import pytest
from tests.unit.audio.test_disc_title_writers import _FORMATS, _file, _values
from tests.unit.audio.test_sort_names import _approved

from beatneat.audio.disc_titles import read_disc_title
from beatneat.audio.id3_writer import ID3WriteError, rehearse_id3_write, stage_id3_copy
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.sort_names import read_sort_names
from beatneat.domain.disc_titles import DiscTitlePlan
from beatneat.domain.sort_names import SortNamePlan


@pytest.mark.parametrize("role", ["disc_title", "artist_sort", "album_artist_sort"])
def test_matching_old_value_alone_never_allows_removal(tmp_path, role):
    source = tmp_path / "source.mp3"
    _file(source)
    first = tmp_path / "first.mp3"
    values = replace(_values(), sort_names=_approved())
    stage_id3_copy(source, first, values)
    old = first.read_bytes()
    if role == "disc_title":
        removal = replace(
            values,
            sort_names=None,
            disc_title=DiscTitlePlan("mismatch", previous=values.disc_title.title),
        )
    else:
        previous = replace(
            values.planned_sorts,
            **{"artist_sort" if role == "album_artist_sort" else "album_artist_sort": None},
        )
        removal = replace(
            values,
            disc_title=None,
            sort_names=SortNamePlan("mismatch", previous=previous),
        )
    target = tmp_path / "second.mp3"
    with pytest.raises(ID3WriteError, match="unchanged"):
        stage_id3_copy(first, target, removal)
    assert not target.exists()
    assert first.read_bytes() == old


@pytest.mark.parametrize("ext", _FORMATS)
def test_clear_replace_and_refuse_stale_values(tmp_path, ext):
    _check_replacement(tmp_path, ext)


@pytest.mark.parametrize("ext", [".flac", ".ogg", ".opus"])
def test_lowercase_vorbis_disc_and_both_sort_fields_are_native(tmp_path, ext):
    _check_replacement(tmp_path, ext, lowercase=True)


def _check_replacement(tmp_path, ext, *, lowercase=False):
    source = tmp_path / ("source" + ext)
    kind, reader = _file(source)
    initial = replace(_values(), sort_names=_approved() if kind != "apev2" else None)
    first = tmp_path / ("first" + ext)
    stage_id3_copy(source, first, initial)
    if lowercase:
        from mutagen import File

        media = File(first)
        for name in ("DISCSUBTITLE", "ARTISTSORT", "ALBUMARTISTSORT"):
            values = media.tags[name]
            del media.tags[name]
            media.tags[name.lower()] = values
        media.save()
        assert {"discsubtitle", "artistsort", "albumartistsort"} <= {
            key for key, _ in list(reader(first))
        }
        stored = read_sort_names(first)
        assert stored.native_artist and stored.native_album_artist
    original = first.read_bytes()
    disc = initial.disc_title
    sorts = initial.planned_sorts
    for with_proof in (True, False):
        target = tmp_path / (f"second-{with_proof}" + ext)
        update = replace(
            initial,
            album="Second Album",
            artist="Reeds",
            album_artist="Leaves",
            disc_title=replace(disc, previous=disc.title, title="Other takes")
            if with_proof
            else DiscTitlePlan("mismatch", previous=disc.title),
            sort_names=(
                replace(_approved("Reeds", "Leaves"), previous=sorts)
                if with_proof
                else SortNamePlan("mismatch", previous=sorts)
            )
            if sorts
            else None,
        )
        if kind == "id3":
            assert rehearse_id3_write(first, update)
        stage_id3_copy(first, target, update)
        assert read_disc_title(reader(target), kind=kind) == ("Other takes" if with_proof else None)
        if sorts:
            names = read_sort_names(target)
            assert names.artist_sort == (("Reeds",) if with_proof else ())
            assert names.album_artist_sort == (("Leaves",) if with_proof else ())
        assert media_audio_payload_digest(target) == media_audio_payload_digest(first)
        assert first.read_bytes() == original
        with pytest.raises(ID3WriteError, match="disc title"):
            stage_id3_copy(
                first,
                tmp_path / ("stale" + ext),
                replace(
                    update, disc_title=replace(update.disc_title, previous="Someone else's title")
                ),
            )
        if sorts:
            with pytest.raises(ID3WriteError) as error:
                stage_id3_copy(
                    first,
                    tmp_path / ("stale-sort" + ext),
                    replace(
                        update,
                        sort_names=replace(
                            update.sort_names, previous=replace(sorts, artist_sort="Mine")
                        ),
                    ),
                )
            assert "previous sort name" in str(error.value.__cause__)
            assert not (tmp_path / ("stale-sort" + ext)).exists()
