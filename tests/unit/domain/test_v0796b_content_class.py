"""0.7.96 part B: non-music content's classes and groupings, rules (cn)-(cu), with
follow-up g's real examples (domain/content_class.py)."""

from __future__ import annotations

import pytest

from beatneat.domain import content_class as cc
from beatneat.domain.content_class import (
    ContentFacts,
    GroupingInput,
    GroupingPolicy,
    SignalFacts,
    classify,
    plan_groupings,
)

DASH = chr(0x2013)


def _class(**facts: object) -> str:
    return classify(ContentFacts(**facts)).content_class  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        ({"path": r"M:\Music\Main Library\Comedy\Caddyshack - Cinderella Story.mp3"}, "clip"),
        (
            {"path": r"M:\My Music\_Comedy\hello.flac", "duration_seconds": 4.0},
            "sound_bite",
        ),
        ({"path": r"M:\Music\TestTones\Test Tones - 1 kHz Pulse.mp3"}, "test_signal"),
        ({"path": r"M:\Music\Misc\Test Tones - Pink Noise (-3 dBFS).mp3"}, "test_signal"),
        ({"path": r"M:\Music\KMNR_Carts\KMNR_Carts_Track07.mp3"}, "radio_promo"),
        (
            {"path": r"M:\Music\Comedy\Budweiser - Budweiser Song.mp3", "genre": "Commercials"},
            "commercial",
        ),
        ({"path": r"M:\Music\Comedy\The PJs - Theme (Full Version).mp3"}, "tv_theme"),
        (
            {
                "path": r"M:\Music\Halloween\01 Witch Cackle.mp3",
                "artist": "[no artist]",
                "album": "Halloween Sound Effects",
            },
            "sound_effects",
        ),
        ({"path": r"M:\Music\Rock\Journey - Escape.mp3", "genre": "Rock"}, "music"),
        (
            {
                "path": r"M:\Audiobooks\Chapter 1.mp3",
                "release_secondary_types": ("Audiobook",),
            },
            "spoken_word",
        ),
    ],
)
def test_names_genres_and_types_name_the_class(facts: dict[str, object], expected: str) -> None:
    assert _class(**facts) == expected


def test_personal_markers_come_first_and_keep_research_away() -> None:
    # Follow-up g: the school report, 'UNTITLED1' with unreadable '????' tags.
    report = ContentFacts(
        path=r"M:\Music\Unfiled\UNTITLED1.mp3",
        title="UNTITLED1",
        artist="????",
        album="????????2",
    )
    assert cc.personal_markers(report)
    assert classify(report).content_class == "personal"
    assert classify(report).personal
    grouped = ContentFacts(path=r"M:\x\a.mp3", album="Personal Recordings", genre="Personal")
    assert classify(grouped).content_class == "personal"
    folder = ContentFacts(path=r"M:\Music\Home Recordings\tape 3.mp3")
    assert cc.personal_markers(folder) == ("folder 'home recordings'",)
    # A recorder-like name with readable tags is not personal (an artist's "Untitled 1").
    tagged = ContentFacts(path=r"M:\Music\Untitled 1.mp3", title="Untitled 1", artist="Sigur Rós")
    assert cc.personal_markers(tagged) == ()
    assert classify(report, personal_detection=False).content_class != "personal"


def test_the_audio_decides_what_the_names_leave_open() -> None:
    chirp = ContentFacts(
        path=r"M:\Music\DJkidMusic\30.mp3",
        duration_seconds=0.5,
        signal=SignalFacts(test_signal="sweep"),
    )
    result = classify(chirp)
    assert result.content_class == "test_signal"
    assert result.too_short_to_fingerprint
    speech = ContentFacts(
        path=r"M:\Music\Sounds\track07.flac",
        duration_seconds=8.0,
        signal=SignalFacts(speech_share=0.9),
    )
    assert classify(speech).content_class == "sound_bite"
    long_speech = ContentFacts(
        path=r"M:\x\talk.mp3", duration_seconds=120.0, signal=SignalFacts(speech_share=0.8)
    )
    assert classify(long_speech).content_class == "clip"
    music = ContentFacts(path=r"M:\x\song.mp3", signal=SignalFacts(speech_share=0.05))
    assert classify(music).content_class == "music"
    # A "theme" that is speech is a clip.
    theme_talk = ContentFacts(
        path=r"M:\Music\Comedy\Seinfeld - Theme of the show.mp3",
        duration_seconds=60.0,
        signal=SignalFacts(speech_share=0.95),
    )
    assert classify(theme_talk).content_class == "clip"


def test_the_source_follows_ruling_cu() -> None:
    clip = ContentFacts(
        path=r"M:\Music\Comedy\Caddyshack - Cinderella Story.mp3", artist="Bill Murray"
    )
    assert cc.source_of(clip) == "Caddyshack"
    assert cc.source_of(clip, clip_credit="performer") == "Bill Murray"
    untagged = ContentFacts(path=r"M:\My Music\_Comedy\nyuknyuk.flac")
    assert cc.source_of(untagged) is None
    placeholder = ContentFacts(
        path=r"M:\x\Comedy\a.mp3", artist="[unknown]", album_artist="Various Artists"
    )
    assert cc.source_of(placeholder) is None


def _row(
    path: str, source: str | None, title: str, content_class: str = "clip", **extra: object
) -> GroupingInput:
    return GroupingInput(
        path=path, content_class=content_class, title=title, source=source, **extra
    )  # type: ignore[arg-type]


def test_co_a_source_with_three_clips_gets_its_own_album_smaller_ones_share() -> None:
    items = [
        _row("s1", "The Simpsons", "Genitals", source_year=1989),
        _row("s2", "The Simpsons", "Marijuana", source_year=1989),
        _row("s3", "The Simpsons", "Wiggum Typewriter", source_year=1989, current={"date": "2012"}),
        _row("s4", "The Simpsons", "Wiggum Typewriter", source_year=1989),  # a copy
        _row("a1", "Austin Powers", "Get in My Belly"),
        _row("a2", "Austin Powers", "I'm Dead Sexy", current={"date": "1984"}),
    ]
    rows = {row.path: row for row in plan_groupings(items, GroupingPolicy())}
    simpsons = rows["s1"].values
    assert simpsons["album"] == f"The Simpsons {DASH} Clips"
    assert simpsons["album_artist"] == simpsons["artist"] == "The Simpsons"
    assert simpsons["genre"] == "Comedy"
    assert simpsons["date"] == "1989"  # ruling cp
    assert rows["s3"].values["date"] == "1989" and rows["s3"].clear == ()
    # Copies share a track number; numbers count distinct clips by artist then title.
    assert rows["s3"].values["track"] == rows["s4"].values["track"]
    assert {rows[path].values["track"] for path in ("s1", "s2", "s3")} == {"1", "2", "3"}
    austin = rows["a1"].values
    assert austin["album"] == "Comedy" and austin["album_artist"] == "Various Artists"
    assert austin["artist"] == "Austin Powers"
    assert "date" not in austin  # a mixed grouping takes no date
    assert rows["a2"].clear == ("date",)  # its stale 1984 is cleared
    assert rows["a1"].album_kind == "shared" and rows["s1"].album_kind == "own"


@pytest.mark.parametrize(
    ("shape", "own"),
    [("by_source_size", False), ("own_album_per_source", True), ("shared_albums", False)],
)
def test_co_the_shape_is_a_setting(shape: str, own: bool) -> None:
    items = [_row("c1", "Cheech & Chong", "Fart"), _row("c2", "Cheech & Chong", "Message")]
    (first, _second) = plan_groupings(items, GroupingPolicy(shape=shape))  # type: ignore[arg-type]
    assert (first.values["album"] == f"Cheech & Chong {DASH} Clips") is own
    many = [_row(f"m{i}", "Monty Python", f"Clip {i}") for i in range(5)]
    rows = plan_groupings(many, GroupingPolicy(shape=shape, min_clips=3))  # type: ignore[arg-type]
    assert (rows[0].values["album"] == "Comedy") is (shape == "shared_albums")


def test_cp_dates_follow_the_setting() -> None:
    items = [
        _row(f"c{i}", "Caddyshack", f"Clip {i}", source_year=1980, current={"date": "1998"})
        for i in range(3)
    ]
    first = plan_groupings(items, GroupingPolicy())[0]
    assert first.values["date"] == "1980" and first.clear == ()
    undated = plan_groupings(items, GroupingPolicy(date="no_date"))[0]
    assert "date" not in undated.values and undated.clear == ("date",)
    kept = plan_groupings(items, GroupingPolicy(date="keep_file_dates"))[0]
    assert "date" not in kept.values and kept.clear == ()
    unknown_year = [
        _row(f"n{i}", "Neil Rogers", f"Bit {i}", content_class="radio_bit") for i in range(3)
    ]
    neil = plan_groupings(unknown_year, GroupingPolicy())[0]
    assert neil.values["album"] == f"Neil Rogers {DASH} Radio Bits"
    assert "date" not in neil.values
    assert any("not known" in note for note in neil.notes)


def test_cq_the_comedy_genre_and_the_class_genres() -> None:
    clip = [_row("x", "Seinfeld", "Classic Lines")]
    assert plan_groupings(clip, GroupingPolicy())[0].values["genre"] == "Comedy"
    assert (
        plan_groupings(clip, GroupingPolicy(comedy_genre="comedy_performance"))[0].values["genre"]
        == "Comedy Performance"
    )
    ad = [_row("b", "Budweiser", "Wassup", content_class="commercial")]
    assert plan_groupings(ad, GroupingPolicy())[0].values["genre"] == "Commercials"
    theme = [_row("t", "Russ Landau", "Survivor Theme", content_class="tv_theme")]
    row = plan_groupings(theme, GroupingPolicy())[0]
    assert row.values["album"] == "TV Themes" and row.values["genre"] == "Soundtrack"


def test_cr_unidentified_bites_take_unknown_and_never_an_own_album() -> None:
    bites = [_row(f"u{i}", None, f"Bite {i}", content_class="sound_bite") for i in range(12)]
    rows = plan_groupings(bites, GroupingPolicy())
    assert {row.values["album"] for row in rows} == {"Sound Bites"}
    assert {row.values["artist"] for row in rows} == {"[unknown]"}
    various = plan_groupings(bites, GroupingPolicy(unidentified_artist="various_artists"))
    assert various[0].values["artist"] == "Various Artists"
    held = plan_groupings(bites, GroupingPolicy(unidentified_artist="hold"))
    assert held[0].hold_reason and held[0].values == {}


def test_cs_a_no_artist_release_takes_its_series_or_label() -> None:
    effect = _row(
        "fx",
        None,
        "Witch Cackle",
        content_class="sound_effects",
        real_release=True,
        release_label="LaserLight Digital",
        current={"album_artist": "[no artist]", "genre": "BadMusic"},
    )
    row = plan_groupings([effect], GroupingPolicy())[0]
    assert row.values["artist"] == row.values["album_artist"] == "LaserLight Digital"
    assert row.values["genre"] == "Sound Effects"
    assert "album" not in row.values  # the release keeps its album
    kept = plan_groupings([effect], GroupingPolicy(no_artist_credit="no_artist"))[0]
    assert "artist" not in kept.values


def test_ct_personal_recordings_go_to_the_private_grouping() -> None:
    item = _row("p", None, "UNTITLED1", content_class="personal", current={"date": "2012-06-13"})
    row = plan_groupings([item], GroupingPolicy())[0]
    assert row.values == {
        "album": "Personal Recordings",
        "album_artist": "Personal Recordings",
        "artist": "Personal Recordings",
        "genre": "Personal",
    }
    assert row.clear == ("date",) and "track" not in row.values
    held = plan_groupings([item], GroupingPolicy(personal="hold"))[0]
    assert held.hold_reason and held.values == {}


def test_real_releases_keep_their_release() -> None:
    beer = _row(
        "b",
        "The Simpsons",
        "It Was a Very Good Beer",
        real_release=True,
        current={"genre": "Comedy"},
    )
    row = plan_groupings([beer], GroupingPolicy())[0]
    assert row.album_kind == "release" and row.values == {}


def test_test_tones_take_no_date() -> None:
    tone = _row("t", None, "100 Hz", content_class="test_signal", current={"date": "2012-12-21"})
    row = plan_groupings([tone], GroupingPolicy())[0]
    assert row.values["album"] == "Test Tones" and row.values["genre"] == "Audio Test"
    assert row.values["album_artist"] == "Various Artists"
    assert row.clear == ("date",)


def test_keyword_overrides_parse_and_refuse() -> None:
    pairs = cc.keyword_overrides("Budweiser = Budweiser neon sign;\nCaddyshack=golf course")
    assert pairs == (("Budweiser", "Budweiser neon sign"), ("Caddyshack", "golf course"))
    assert (
        cc.keywords_for(cc.keyword_overrides_text(pairs), None, "budweiser")
        == "Budweiser neon sign"
    )
    for bad in ("Budweiser", "A = b; a = c", "= x"):
        with pytest.raises(ValueError):
            cc.keyword_overrides(bad)
