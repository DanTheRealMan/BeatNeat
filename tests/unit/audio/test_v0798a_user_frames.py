"""0.7.98 part A: a removed duplicate's rating and play-count frames, merged into the
kept copy's by player and written through the staged-copy writers with the preservation
invariant (synthetic files only).

The goal: duplicate removal checks whether the removed track is in a playlist or a collection,
was rated or was tagged, and applies that metadata to the remaining track so nothing is lost
when the lesser-quality duplicate is removed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.asf import ASF, ASFDWordAttribute
from mutagen.id3 import COMM, ID3, PCNT, POPM, TALB, TIT2, TPE1, TXXX
from mutagen.mp4 import MP4

from beatneat.application.mutation_plan import managed_values_document
from beatneat.audio import tag_preservation
from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values, stage_id3_copy
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import (
    asf_bytes,
    mpeg_frames,
    write_ape,
    write_flac,
    write_m4a,
)
from beatneat.audio.user_frames import read_user_frames
from beatneat.domain.user_frames import (
    UserFrame,
    UserFramePlan,
    UserFrames,
    normalized_rating,
    plan_user_frames,
)

WMP = "Windows Media Player 9 Series"


def _mp3(path: Path, frames: list[Any]) -> Path:
    path.write_bytes(mpeg_frames(layer=3, frames=80))
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["High Hopes"]))
    tags.add(TPE1(encoding=3, text=["Panic! at the Disco"]))
    tags.add(TALB(encoding=3, text=["Pray for the Wicked"]))
    tags.add(COMM(encoding=3, lang="eng", desc="", text=["kept byte for byte"]))
    for frame in frames:
        tags.add(frame)
    tags.save(path, v2_version=3)
    return path


def _values(path: Path, plan: UserFramePlan | None) -> ManagedID3Values:
    metadata = inspect_media(path).metadata
    return ManagedID3Values(
        title=metadata.title,
        artist="; ".join(metadata.artists) or None,
        album_artist=metadata.album_artist,
        album=metadata.album,
        track_number=metadata.track_number,
        track_total=metadata.track_total,
        disc_number=metadata.disc_number,
        disc_total=metadata.disc_total,
        date=metadata.date,
        genre=metadata.genre,
        user_frames=plan,
    )


# -- the pure merge -------------------------------------------------------------------------------


def test_ratings_normalize_to_stars_per_player() -> None:
    assert normalized_rating(f"id3:popm:{WMP.casefold()}", "196") == 0.8
    assert normalized_rating("id3:popm:no@email", "255") == 1.0
    assert normalized_rating("id3:popm:no@email", "0") is None
    assert normalized_rating("vorbis:rating", "80") == 0.8
    assert normalized_rating("id3:txxx:rating", "4") == 0.8
    assert normalized_rating("vorbis:fmps_rating", "0.6") == 0.6
    assert normalized_rating("asf:wm/shareduserrating", "99") == 1.0
    assert normalized_rating("mp4:rate", "garbage") is None


@pytest.mark.parametrize(
    ("policy", "rating"),
    [("prefer_kept", "64"), ("prefer_highest", "196"), ("prefer_removed", "196")],
)
def test_a_kept_rating_stays_unless_the_setting_says_otherwise(policy: str, rating: str) -> None:
    identity = f"id3:popm:{WMP.casefold()}"
    kept = UserFrames("id3", (UserFrame(identity, f"POPM:{WMP}", "64", 2),))
    removed = UserFrames("id3", (UserFrame(identity, f"POPM:{WMP}", "196", 5),))

    outcome = plan_user_frames(kept, [("removed.mp3", removed)], rating_policy=policy)

    assert outcome.plan is not None
    (frame,) = outcome.plan.frames
    assert frame.rating == rating
    assert frame.play_count == 7  # add: the plays of both copies


def test_frames_the_kept_copy_lacks_are_added_and_play_counts_merge() -> None:
    kept = UserFrames("id3", (UserFrame("id3:pcnt", "PCNT", None, 3),))
    removed = UserFrames(
        "id3",
        (
            UserFrame("id3:pcnt", "PCNT", None, 7),
            UserFrame("id3:popm:no@email", "POPM:no@email", "255", 7),
            UserFrame("id3:txxx:rating", "TXXX:RATING", "5", None),
        ),
    )

    added = plan_user_frames(kept, [("r.mp3", removed)]).plan
    highest = plan_user_frames(kept, [("r.mp3", removed)], play_count_policy="highest").plan
    off = plan_user_frames(kept, [("r.mp3", removed)], play_count_policy="off").plan

    assert added is not None and highest is not None and off is not None
    counts = {frame.identity: frame.play_count for frame in added.frames}
    assert counts["id3:pcnt"] == 10
    assert {frame.identity: frame.play_count for frame in highest.frames}["id3:pcnt"] == 7
    # off: the POPM rating still comes (with a zero counter), the play counter does not.
    assert {frame.identity for frame in off.frames} == {"id3:popm:no@email", "id3:txxx:rating"}
    assert {frame.identity: frame.play_count for frame in off.frames}["id3:popm:no@email"] == 0


def test_another_tag_system_carries_as_fmps_or_is_listed() -> None:
    kept = UserFrames("vorbis", ())
    removed = UserFrames(
        "id3",
        (UserFrame(f"id3:popm:{WMP.casefold()}", f"POPM:{WMP}", "196", 12),),
    )

    fmps = plan_user_frames(kept, [("r.mp3", removed)]).plan
    listed = plan_user_frames(kept, [("r.mp3", removed)], file_frame_policy="same_format_only")

    assert fmps is not None
    assert {(frame.key, frame.rating, frame.play_count) for frame in fmps.frames} == {
        ("FMPS_RATING", "0.8", None),
        ("FMPS_PLAYCOUNT", None, 12),
    }
    assert listed.plan is None
    assert listed.not_carried[0]["reason"] == "other_tag_system"


def test_nothing_to_carry_plans_nothing() -> None:
    kept = UserFrames("id3", (UserFrame("id3:txxx:rating", "TXXX:RATING", "4", None),))
    same = UserFrames("id3", (UserFrame("id3:txxx:rating", "TXXX:Rating", "4", None),))

    assert plan_user_frames(kept, [("r.mp3", same)]).plan is None
    assert plan_user_frames(kept, [("r.mp3", UserFrames("id3", ()))]).plan is None
    assert plan_user_frames(kept, [("r.mp3", same)], file_frame_policy="off").plan is None


def test_the_plan_round_trips_through_the_manifest_document(tmp_path: Path) -> None:
    plan = UserFramePlan(
        "id3",
        (
            UserFrame("id3:pcnt", "PCNT", None, 9),
            UserFrame("id3:txxx:fmps_rating", "TXXX:FMPS_Rating", "0.8", None),
        ),
    )
    source = _mp3(tmp_path / "a.mp3", [])
    values = _values(source, plan)
    document = managed_values_document(values, 3)

    assert document["user_frames"] == plan.document()
    assert UserFramePlan.from_document(document["user_frames"]) == plan
    assert "user_frames" not in managed_values_document(_values(source, None), 3)
    with pytest.raises(ValueError):
        UserFramePlan("id3", (UserFrame("vorbis:rating", "RATING", "80", None),))


# -- the writers ----------------------------------------------------------------------------------


def test_mp3_frames_are_written_and_everything_else_is_kept(tmp_path: Path) -> None:
    source = _mp3(
        tmp_path / "kept.mp3",
        [
            cast(Any, POPM)(email=WMP, rating=64, count=1),
            cast(Any, TXXX)(encoding=1, desc="MusicMatch_Mood", text=["Upbeat"]),
        ],
    )
    removed = _mp3(
        tmp_path / "removed.mp3",
        [
            cast(Any, POPM)(email="no@email", rating=255, count=7),
            cast(Any, PCNT)(count=7),
        ],
    )
    kept_frames = read_user_frames(source)
    removed_frames = read_user_frames(removed)
    assert kept_frames is not None and removed_frames is not None
    plan = plan_user_frames(kept_frames, [(str(removed), removed_frames)]).plan
    assert plan is not None
    staged = tmp_path / "staged.mp3"

    stage_id3_copy(source, staged, _values(source, plan))

    tags = ID3(staged)
    popm = {frame.email: (frame.rating, frame.count) for frame in tags.getall("POPM")}
    assert popm == {WMP: (64, 1), "no@email": (255, 7)}
    assert tags.getall("PCNT")[0].count == 7
    assert [str(text) for text in tags.getall("TXXX:MusicMatch_Mood")[0].text] == ["Upbeat"]
    assert [str(text) for text in tags.getall("COMM::eng")[0].text] == ["kept byte for byte"]


def test_an_unplanned_rating_change_is_refused_by_the_preservation_invariant(
    tmp_path: Path,
) -> None:
    source = _mp3(tmp_path / "kept.mp3", [cast(Any, POPM)(email=WMP, rating=64, count=1)])
    before = tag_preservation.capture(source, ".mp3")
    changed = _mp3(tmp_path / "changed.mp3", [cast(Any, POPM)(email=WMP, rating=255, count=1)])
    after = tag_preservation.capture(changed, ".mp3")
    plan = UserFramePlan("id3", (UserFrame("id3:pcnt", "PCNT", None, 1),))

    with pytest.raises(tag_preservation.TagPreservationError):
        tag_preservation.require_preserved(
            before, after, tag_preservation.metadata_scope(_values(source, plan)), label="MP3"
        )
    # The identity the plan manages may change.
    managed = UserFramePlan(
        "id3", (UserFrame(f"id3:popm:{WMP.casefold()}", f"POPM:{WMP}", "255", 1),)
    )
    tag_preservation.require_preserved(
        before, after, tag_preservation.metadata_scope(_values(source, managed)), label="MP3"
    )


def test_flac_m4a_and_wma_frames_are_written(tmp_path: Path) -> None:
    flac = write_flac(
        tmp_path / "kept.flac",
        comments={"title": ["High Hopes"], "artist": ["Panic! at the Disco"], "rating": ["60"]},
    )
    flac_plan = UserFramePlan(
        "vorbis",
        (
            UserFrame("vorbis:fmps_playcount", "FMPS_PLAYCOUNT", None, 7),
            UserFrame("vorbis:rating", "rating", "100", None),
        ),
    )
    staged_flac = tmp_path / "staged.flac"
    stage_id3_copy(flac, staged_flac, _values(flac, flac_plan))
    flac_frames = read_user_frames(staged_flac)
    assert flac_frames is not None
    assert {(frame.identity, frame.rating, frame.play_count) for frame in flac_frames.frames} == {
        ("vorbis:fmps_playcount", None, 7),
        ("vorbis:rating", "100", None),
    }

    m4a = write_m4a(tmp_path / "kept.m4a", title="High Hopes")
    m4a_plan = UserFramePlan(
        "mp4",
        (
            UserFrame("mp4:fmps_rating", "----:com.apple.iTunes:FMPS_Rating", "0.8", None),
            UserFrame("mp4:rate", "rate", "80", None),
        ),
    )
    staged_m4a = tmp_path / "staged.m4a"
    stage_id3_copy(m4a, staged_m4a, _values(m4a, m4a_plan))
    tags = MP4(staged_m4a).tags
    assert tags is not None and tags["rate"] == ["80"]
    assert bytes(tags["----:com.apple.iTunes:FMPS_Rating"][0]) == b"0.8"

    wma = tmp_path / "kept.wma"
    wma.write_bytes(asf_bytes(tags={"Title": "High Hopes", "Author": "Panic! at the Disco"}))
    wma_plan = UserFramePlan(
        "asf", (UserFrame("asf:wm/shareduserrating", "WM/SharedUserRating", "99", None),)
    )
    staged_wma = tmp_path / "staged.wma"
    stage_id3_copy(wma, staged_wma, _values(wma, wma_plan))
    attributes = ASF(staged_wma).tags
    assert attributes is not None
    (value,) = attributes["WM/SharedUserRating"]
    assert isinstance(value, ASFDWordAttribute) and value.value == 99


def test_the_apev2_writer_refuses_a_rating_plan(tmp_path: Path) -> None:
    ape = write_ape(tmp_path / "kept.ape", tags={"Title": "High Hopes", "Artist": "Panic!"})
    plan = UserFramePlan("id3", (UserFrame("id3:pcnt", "PCNT", None, 1),))

    with pytest.raises(ID3WriteError):
        stage_id3_copy(ape, tmp_path / "staged.ape", _values(ape, plan))
