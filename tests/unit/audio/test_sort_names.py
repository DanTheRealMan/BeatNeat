"""Sort tags are independent user choices, including nonstandard ID3v2.3 spellings."""

from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2, TSO2, TSOP, TXXX
from mutagen.mp4 import MP4

from beatneat.audio import synthetic_media


def _source(path: Path, *, version: int = 3) -> Path:
    if path.suffix in {".mp3", ".mp2"}:
        layer = 3 if path.suffix == ".mp3" else 2
        path.write_bytes(synthetic_media.mpeg_frames(layer=layer))
        tags = ID3()
        tags.add(TIT2(encoding=1, text=["Fresh Ink"]))
        tags.save(path, v2_version=version)
        return path
    if path.suffix in {".mp4", ".m4a"}:
        return synthetic_media.write_m4a(path, title="Fresh Ink")
    writer = {
        ".flac": synthetic_media.write_flac,
        ".ogg": synthetic_media.write_ogg_vorbis,
        ".opus": synthetic_media.write_ogg_opus,
    }[path.suffix]
    return writer(path, comments={"title": ["Fresh Ink"]})


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize(
    ("artist", "album"),
    [
        ("TSOP", "TSO2"),
        ("ARTISTSORT", "ALBUMARTISTSORT"),
        ("Artist Sort Order", "Album Artist Sort Order"),
        ("artist_sort", "AlbumArtist Sort"),
        ("Sort Artist", "Sort Album Artist"),
        ("Artist Sort Name", "Album Artist Sort Name"),
        ("Sort Artist Name", "Sort Album Artist Name"),
    ],
)
def test_reader_recognizes_personal_id3_sort_spellings(
    tmp_path: Path, version: int, artist: str, album: str
) -> None:
    from beatneat.audio.sort_names import read_sort_names

    source = _source(tmp_path / "source.mp3", version=version)
    tags = ID3(source)
    for key, custom in ((artist, "My artist"), (album, "My album artist")):
        if key in {"TSOP", "TSO2"}:
            tags.add((TSOP if key == "TSOP" else TSO2)(encoding=1, text=[custom]))
        else:
            tags.add(TXXX(encoding=1, desc=key, text=[custom]))
    tags.save(source, v2_version=version)
    observed = read_sort_names(source)
    assert observed.artist_sort == ("My artist",)
    assert observed.album_artist_sort == ("My album artist",)


def test_reader_does_not_lose_mp4_freeform_and_vorbis_aliases(tmp_path: Path) -> None:
    from beatneat.audio.sort_names import read_sort_names

    source = _source(tmp_path / "source.m4a")
    audio = MP4(source)
    audio["----:com.apple.iTunes:Artist Sort"] = [b"Personal"]
    audio["soaa"] = ["Collective"]
    audio.save()
    observed = read_sort_names(source)
    assert observed.artist_sort == ("Personal",)
    assert observed.album_artist_sort == ("Collective",)
    source = synthetic_media.write_flac(
        tmp_path / "source.flac",
        comments={"artist sort": ["Personal", "Alternative"], "ALBUMARTISTSORT": ["Collective"]},
    )
    observed = read_sort_names(source)
    assert observed.artist_sort == ("Personal", "Alternative")
    assert observed.album_artist_sort == ("Collective",)


def test_reader_distinguishes_no_fields_from_unsupported_and_unreadable(tmp_path: Path) -> None:
    from beatneat.audio.sort_names import read_sort_names, supports_sort_names

    empty = read_sort_names(_source(tmp_path / "source.mp2"))
    assert empty.artist_sort == empty.album_artist_sort == ()
    for suffix in (".wma", ".ape", ".mka", ".wav"):
        path = tmp_path / f"song{suffix}"
        assert not supports_sort_names(path)
        assert read_sort_names(path) is None
    assert read_sort_names(tmp_path / "missing.mp3") is None


def _approved(artist="Feathers, The", album="Alders, The"):
    from beatneat.domain.sort_names import SortNamePlan, SortNames

    return SortNamePlan(
        status="ready",
        values=SortNames(artist, album),
        release_id="12345678-1234-4234-9234-123456789010",
        recording_id="12345678-1234-4234-9234-123456789011",
        artist_id="12345678-1234-4234-9234-123456789012" if artist else None,
        album_artist_id="12345678-1234-4234-9234-123456789013" if album else None,
        artist_reason=None if artist else "Already filled.",
        album_artist_reason=None if album else "Already filled.",
    )


def _values(plan):
    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.domain.album_frames import AlbumFramePlan

    return ManagedID3Values(
        title="Fresh Ink",
        artist="The Feathers",
        album_artist="The Alders",
        album="White Pages",
        track_number=1,
        track_total=3,
        disc_number=1,
        disc_total=1,
        date="2025",
        genre=None,
        album_frames=AlbumFramePlan("2025"),
        sort_names=plan,
    )


@pytest.mark.parametrize(
    ("suffix", "version"),
    [
        (".mp3", 3),
        (".mp3", 4),
        (".mp2", 3),
        (".mp2", 4),
        (".m4a", None),
        (".mp4", None),
        (".flac", None),
        (".ogg", None),
        (".opus", None),
    ],
)
def test_only_planned_sort_values_round_trip_without_changing_audio_or_id3_version(
    tmp_path: Path, suffix: str, version: int | None
) -> None:
    from beatneat.audio.id3_writer import rehearse_id3_write, stage_id3_copy
    from beatneat.audio.media import media_audio_payload_digest
    from beatneat.audio.sort_names import read_sort_names

    source = _source(tmp_path / f"source{suffix}", version=version or 3)
    before = source.read_bytes()
    staged = tmp_path / f"stage{suffix}"
    values = _values(_approved("Feathers, The", "Älders, The"))
    if version is not None:
        assert rehearse_id3_write(source, values)
    stage_id3_copy(source, staged, values)
    observed = read_sort_names(staged)
    assert observed.artist_sort == ("Feathers, The",)
    assert observed.album_artist_sort == ("Älders, The",)
    if version is not None:
        assert ID3(staged, translate=False).version[1] == version
        assert ID3(staged)["TSOP"].text == ["Feathers, The"]
        assert ID3(staged)["TSO2"].text == ["Älders, The"]
    elif suffix in {".m4a", ".mp4"}:
        assert MP4(staged)["soar"] == ["Feathers, The"]
        assert MP4(staged)["soaa"] == ["Älders, The"]
    assert media_audio_payload_digest(source) == media_audio_payload_digest(staged)
    assert source.read_bytes() == before


def test_id3v24_keeps_both_personal_names_and_version_when_the_plan_adds_nothing(tmp_path: Path):
    from beatneat.audio.id3_writer import rehearse_id3_write, stage_id3_copy
    from beatneat.domain.sort_names import SortNamePlan

    source = _source(tmp_path / "source.mp3", version=4)
    tags = ID3(source)
    tags.add(TSOP(encoding=3, text=["My filing name"]))
    tags.add(TSO2(encoding=3, text=["Album under A"]))
    tags.save(source, v2_version=4)
    staged = tmp_path / "stage.mp3"
    values = _values(SortNamePlan("present"))
    assert rehearse_id3_write(source, values)
    stage_id3_copy(source, staged, values)
    saved = ID3(staged, translate=False)
    assert saved.version[1] == 4
    assert saved["TSOP"].text == ["My filing name"]
    assert saved["TSO2"].text == ["Album under A"]


def test_stage_refuses_a_newly_occupied_slot_before_clearing_compilation_frames(tmp_path: Path):
    from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy

    source = _source(tmp_path / "source.mp3")
    tags = ID3(source)
    tags.add(TSO2(encoding=1, text=["Various Artists"]))
    tags.save(source, v2_version=3)
    before = source.read_bytes()
    staged = tmp_path / "stage.mp3"
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, staged, _values(_approved()))
    assert not staged.exists() and source.read_bytes() == before


def test_other_role_does_not_replace_a_personal_sort_name_and_no_other_tag_writer_can_mix_in(
    tmp_path: Path,
):
    from dataclasses import replace

    from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy

    source = _source(tmp_path / "source.mp3")
    tags = ID3(source)
    tags.add(TXXX(encoding=1, desc="artist_sort", text=["An artist", "An alternative"]))
    tags.save(source, v2_version=3, v23_sep=None)
    staged = tmp_path / "stage.mp3"
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, staged, _values(_approved()))
    assert not staged.exists()
    values = _values(_approved(artist=None))
    with pytest.raises(ValueError):
        replace(values, lyrics="A lyric", album_frames=None)
    stage_id3_copy(source, staged, values)
    saved = ID3(staged)
    assert saved["TXXX:artist_sort"].text == ["An artist", "An alternative"]
    assert "TSOP" not in saved
    assert saved["TSO2"].text == ["Alders, The"]


def test_nonempty_invalid_tag_shape_and_unknown_roles_are_rejected():
    from beatneat.domain.sort_names import SortNamePlan, SortNames

    for value in ("", None, "  ", "x\x00a", "X" * 501):
        with pytest.raises(ValueError):
            SortNames(value, None)
    plan = _approved().document()
    assert SortNamePlan.from_document(plan).document() == plan
    for broken in (
        {**plan, "status": "present"},
        {**plan, "artist_id": None},
        {**plan, "recording_id": "wrong"},
        {**plan, "values": {**plan["values"], "other": "New"}},
    ):
        with pytest.raises(ValueError):
            SortNamePlan.from_document(broken)


def test_sort_spelling_and_proof_bind_confirmation_while_old_manifests_are_identical(tmp_path):
    import json
    from pathlib import PureWindowsPath

    from beatneat.application.metadata_mutation import capture_source_identity
    from beatneat.application.mutation_plan import (
        build_mutation_manifest,
        deserialize_mutation_manifest,
        serialize_mutation_manifest,
    )

    root = tmp_path / "library"
    root.mkdir()
    source = _source(root / "song.mp3")
    base = {
        "decision_id": "approved",
        "source": capture_source_identity(source),
        "library_root": root,
        "target_relative_path": PureWindowsPath(source.name),
        "backup_root": tmp_path / "backup",
    }
    old = build_mutation_manifest(managed_values=_values(None), **base)
    assert "sort_names" not in json.loads(serialize_mutation_manifest(old))["managed_values"]
    manifest = build_mutation_manifest(managed_values=_values(_approved()), **base)
    document = serialize_mutation_manifest(manifest)
    assert manifest.manifest_id != old.manifest_id
    assert deserialize_mutation_manifest(document) == manifest
    with pytest.raises(ValueError, match="tampered"):
        deserialize_mutation_manifest(document.replace("Alders, The", "Old Name"))


@pytest.mark.parametrize("suffix", [".ape", ".wma", ".wav", ".mka", ".wv"])
def test_backend_refuses_sort_changes_before_creating_unsupported_copy(tmp_path, suffix):
    from dataclasses import replace

    from beatneat.audio.formats import media_backend, media_format_for_path
    from beatneat.audio.id3_writer import ID3WriteError

    source = tmp_path / f"unsupported{suffix}"
    target = tmp_path / f"stage{suffix}"
    backend = media_backend(media_format_for_path(source))
    with pytest.raises(ID3WriteError, match=r"(?i)sort names"):
        backend.stage_metadata_copy(
            source, target, replace(_values(_approved()), album_frames=None)
        )
    assert not target.exists()


def test_empty_sort_guard_covers_unknown_frames_and_unparseable_atoms():
    from beatneat.audio.sort_names import require_empty_sort_fields
    from beatneat.audio.tag_preservation import TagItem, TagSnapshot

    for key in ("ID3:TSOP", "ID3:unknown:TXXX", "MP4:unparsed:soaa", "MP4:unparsed:----"):
        with pytest.raises(ValueError):
            require_empty_sort_fields(
                TagSnapshot("id3", (), (TagItem(key, ""),)), _approved().values.fields()
            )


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize("name", ["XSOP", "XSO2"])
def test_legacy_sort_frames_are_occupied_even_if_the_id3_library_keeps_them_raw(
    tmp_path, version, name
):
    from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy
    from beatneat.audio.sort_names import read_sort_names

    source = _source(tmp_path / "source.mp3", version=version)
    source.write_bytes(source.read_bytes().replace(b"TIT2", name.encode("ascii"), 1))
    before = source.read_bytes()
    observed = read_sort_names(source)
    assert bool(observed.artist_sort) == (name == "XSOP")
    assert bool(observed.album_artist_sort) == (name == "XSO2")
    staged = tmp_path / "stage.mp3"
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, staged, _values(_approved()))
    assert source.read_bytes() == before and not staged.exists()


@pytest.mark.parametrize("suffix", [".mp3", ".mp2"])
@pytest.mark.parametrize("with_id3", [False, True])
def test_ape_sorts_on_an_mpeg_file_block_id3_additions(tmp_path, suffix, with_id3):
    from mutagen.apev2 import APEv2

    from beatneat.audio.id3_writer import ID3WriteError, rehearse_id3_write, stage_id3_copy
    from beatneat.audio.sort_names import read_sort_names

    source = tmp_path / f"song{suffix}"
    if with_id3:
        _source(source)
    else:
        source.write_bytes(synthetic_media.mpeg_frames(layer=3 if suffix == ".mp3" else 2))
    extra = APEv2()
    extra["ArtistSort"] = "My folder"
    extra["Album Artist Sort Order"] = "My filing name"
    extra.save(source)
    before = source.read_bytes()
    observed = read_sort_names(source)
    assert observed.artist_sort == ("My folder",)
    assert observed.album_artist_sort == ("My filing name",)
    staged = tmp_path / f"stage{suffix}"
    with pytest.raises(ID3WriteError):
        rehearse_id3_write(source, _values(_approved()))
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, staged, _values(_approved()))
    assert source.read_bytes() == before and not staged.exists()


@pytest.mark.parametrize("suffix", [".mp3", ".mp2"])
def test_first_id3_header_uses_the_normal_version_even_when_filling_sorts(tmp_path, suffix):
    from beatneat.audio.id3_writer import rehearse_id3_write, stage_id3_copy

    source = tmp_path / f"input{suffix}"
    source.write_bytes(synthetic_media.mpeg_frames(layer=3 if suffix == ".mp3" else 2))
    ordinary, added = tmp_path / f"ordinary{suffix}", tmp_path / f"added{suffix}"
    stage_id3_copy(source, ordinary, _values(None))
    assert rehearse_id3_write(source, _values(_approved()))
    stage_id3_copy(source, added, _values(_approved()))
    assert ID3(added, translate=False).version == ID3(ordinary, translate=False).version
    assert ID3(added, translate=False)["TSOP"].text == ["Feathers, The"]


@pytest.mark.parametrize("suffix", [".mp3", ".mp2", ".m4a", ".mp4", ".flac", ".opus", ".ogg"])
def test_only_the_bound_compilation_sort_is_replaced(tmp_path, suffix):
    from dataclasses import replace

    from mutagen import File

    from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy
    from beatneat.audio.sort_names import read_sort_names

    source = _source(tmp_path / f"source{suffix}")

    def put(old):
        if suffix in {".mp3", ".mp2"}:
            tags = ID3(source)
            tags.add(TSO2(encoding=1, text=[old]))
            tags.save(source, v2_version=3)
        else:
            media = File(source)
            media["soaa" if suffix in {".mp4", ".m4a"} else "ALBUMARTISTSORT"] = [old]
            media.save()

    put("Various Artists")
    staged = tmp_path / f"stage{suffix}"
    plan = replace(_approved(), cleared_album_artist_sort="Various Artists")
    values = _values(plan)
    with pytest.raises(ValueError):
        replace(values, album_frames=None)
    with pytest.raises(ValueError):
        replace(plan, cleared_album_artist_sort="My filing order")
    stage_id3_copy(source, staged, values)
    assert read_sort_names(staged).album_artist_sort == ("Alders, The",)
    put("My filing order")
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, tmp_path / f"bad{suffix}", values)
    assert read_sort_names(source).album_artist_sort == ("My filing order",)


def test_confirmed_repeated_sort_requires_the_same_old_values_at_staging():
    from dataclasses import replace

    from beatneat.audio.sort_names import check_sort_targets
    from beatneat.domain.sort_names import SortNamePlan

    old = "Various Artists"
    plan = replace(
        _approved(),
        cleared_album_artist_sort=old,
        cleared_album_artist_values=(old, old + " "),
    )
    assert SortNamePlan.from_document(plan.document()) == plan
    tags = ID3()
    tags.add(TSO2(encoding=3, text=[old + " ", old]))
    assert check_sort_targets(tags, plan) == plan.values.fields()
    for changed in ([old], [old, old], [old, "My own order"]):
        tags["TSO2"].text = changed
        with pytest.raises(ValueError, match="changed since preview"):
            check_sort_targets(tags, plan)
    with pytest.raises(ValueError):
        replace(plan, cleared_album_artist_values=(old, "Mine"))
    with pytest.raises(ValueError):
        replace(plan, cleared_album_artist_sort=None)
    with pytest.raises(ValueError):
        SortNamePlan.from_document({**plan.document(), "cleared_album_artist_values": old})


def test_sort_name_plans_before_the_repeated_value_guard_still_load():
    from beatneat.domain.sort_names import SortNamePlan

    plan = _approved()
    earlier = plan.document()
    del earlier["cleared_album_artist_values"]
    assert SortNamePlan.from_document(earlier) == plan
    del earlier["cleared_album_artist_sort"]
    assert SortNamePlan.from_document(earlier) == plan
