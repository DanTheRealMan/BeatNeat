"""0.9.13: which copy of a song stays, and whose tags it gets. Nothing here reads a file."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.duplicate_copies import AuditSettings
from beatneat.application.inbox_copies import (
    CopyDecision,
    LibraryCopy,
    decide,
    merged,
)
from beatneat.domain.audio_quality import LossyOrigin
from beatneat.domain.duplicate_copies import CopyFacts
from beatneat.domain.inbox import InboxChoices

# The suffix, whether it is lossless, the bit rate, and how good Duplicates calls it.
FORMATS: dict[str, tuple[str, bool, int, int]] = {
    "flac": (".flac", True, 900_000, 5),
    "wav": (".wav", True, 1_411_000, 5),
    "alac": (".m4a", True, 850_000, 5),
    "aiff": (".aiff", True, 1_411_000, 5),
    "mp3 320": (".mp3", False, 320_000, 4),
    "aac 256": (".m4a", False, 256_000, 4),
    "ogg 192": (".ogg", False, 192_000, 3),
    "opus 128": (".opus", False, 128_000, 2),
    "mp3 128": (".mp3", False, 128_000, 1),
}
PAIRS = list(product(FORMATS, FORMATS))
OLD = Path("/Library/Album/Song")
NEW = Path("/Inbox/Album/Song")


def facts(place: Path, name: str = "mp3 320", **values: Any) -> CopyFacts:
    suffix, lossless, bitrate, _good = FORMATS[name]
    known = {
        "path": str(place.with_suffix(suffix)),
        "lossless": lossless,
        "bitrate": bitrate,
        "integrity": "pass",
        "tag_status": "none",
        "sample_rate": 44_100,
        "channels": 2,
        "size_bytes": 5_000_000,
        "duration": 200.0,
    }
    return CopyFacts(**{**known, **values})


def chosen(copies: str, tags: str = "old") -> InboxChoices:
    return InboxChoices(mode="my_choice", copies=copies, copy_tags=tags)  # type: ignore[arg-type]


def decision(
    new: CopyFacts, old: CopyFacts, copies: str = "better", **settings: Any
) -> CopyDecision:
    return decide(new, [LibraryCopy(old)], chosen(copies), AuditSettings(**settings))


@pytest.mark.parametrize(("new", "old"), PAIRS, ids=[" for ".join(pair) for pair in PAIRS])
def test_each_pair_of_formats_with_each_choice(new: str, old: str) -> None:
    song, copy = facts(NEW, new), facts(OLD, old)
    lossless = FORMATS[new][1], FORMATS[old][1]
    best = FORMATS[new][3] > FORMATS[old][3]
    for second, tags in product((True, False), ("old", "new", "new_fill_gaps")):
        ranking = AuditSettings(keep_per_format_class=second)
        found = {
            copies: decide(song, [LibraryCopy(copy)], chosen(copies, tags), ranking)
            for copies in ("ask", "better", "new", "both")
        }
        assert {item.library_path for item in found.values()} == {Path(copy.path)}
        assert (found["ask"].result, found["ask"].reason) == ("ask", "your_choice")
        assert found["both"].result == "both"
        # A lossless copy never goes for a lossy one without a person.
        assert found["new"].result == ("ask" if lossless == (False, True) else "replace")
        # Duplicates keeps the best lossless and the best smaller file.
        two = second and lossless[0] != lossless[1]
        assert found["better"].result == ("both" if two else "replace" if best else "leave")
        for item in found.values():
            # The library copy's tags are only asked about when it goes, or may go.
            assert item.tags_from == (tags if item.result in ("ask", "replace") else "new")


def test_albums_stay_whole_and_only_copies_of_one_album_go() -> None:
    """The settings of Duplicates: copies of different albums are kept, and whole albums too."""

    better, old = facts(NEW, "mp3 320"), facts(OLD, "mp3 128")

    def told(copies: str, *, worse: bool = False, scope: str = "same_album", **known: Any) -> Any:
        whole = {name: known.pop(name) for name in ("whole_song", "there") if name in known}
        found = decide(
            old if worse else better,
            [LibraryCopy(better if worse else old, **known)],
            chosen(copies),
            AuditSettings(album_scope=scope),  # type: ignore[arg-type]
            whole=whole.get("whole_song", False),
            whole_there=whole.get("there", False),
        )
        return found.result, found.reason

    for copies in ("better", "new"):
        # A song from another whole album is no copy.
        assert told(copies, other_album=True, whole_song=True) == ("new", "no_copy")
        assert told(copies, other_album=True, whole=True, whole_song=True) == ("new", "no_copy")
        # A loose song can inherit an album name, but never a place in a different whole album.
        assert told(copies, other_album=True) == ("ask", "other_album")
        assert told(copies, other_album=True, gives_album=True)[0] == "replace"
        assert told(copies, other_album=True, gives_album=True, whole=True) == (
            "ask",
            "other_album",
        )
        assert (
            told(copies, other_album=True, gives_album=True, whole=True, scope="any_album")[0]
            == "ask"
        )
        assert told(copies, other_album=True, scope="any_album")[0] == "replace"
        assert told(copies, other_album=True, whole=True, scope="any_album")[0] == "ask"
        # The same sound in another place of the album, or another version.
        assert told(copies, apart="different_album_tracks") == ("ask", "other_song")
    assert told("better", worse=True)[0] == "leave"
    assert told("better", worse=True, other_album=True) == ("ask", "other_album")
    assert told("better", worse=True, other_album=True, gives_album=True)[0] == "ask"
    # The whole album arrives, and the library has only some of its songs.
    assert told("better", worse=True, whole_song=True) == ("ask", "whole_album")
    assert told("better", worse=True, whole_song=True, there=True)[0] == "leave"
    assert told("both", other_album=True, whole=True, apart="numbered_title")[0] == "both"


def test_a_song_that_is_not_in_the_library_is_new() -> None:
    for copies in ("ask", "better", "new", "both"):
        found = decide(facts(NEW), [], chosen(copies), AuditSettings())
        assert (found.result, found.reason, found.library_path) == ("new", "no_copy", None)


def test_the_same_quality_leaves_the_song_the_playlists_know() -> None:
    assert decision(facts(NEW), facts(OLD)).result == "leave"


@pytest.mark.parametrize("copies", ["better", "new", "both"])
def test_what_a_person_always_sees(copies: str) -> None:
    def reason(new: CopyFacts, old: CopyFacts) -> tuple[str, str]:
        found = decision(new, old, copies)
        return found.result, found.reason

    better, old = facts(NEW, "mp3 320"), facts(OLD, "mp3 128")
    for state in ("damaged", "fail", "repairable"):
        assert reason(facts(NEW, integrity=state), old) == ("ask", "damaged")
    assert reason(facts(NEW, duration=190.0), old) == ("ask", "other_length")
    assert reason(facts(NEW, duration=210.0), old) == ("ask", "other_length")
    assert reason(facts(NEW, duration=None), old) == ("ask", "length_unknown")
    assert reason(better, facts(OLD, "mp3 128", duration=None)) == ("ask", "length_unknown")


@pytest.mark.parametrize("copies", ["better", "new"])
def test_what_a_person_sees_before_a_library_copy_goes(copies: str) -> None:
    new, old = facts(NEW, "mp3 320"), facts(OLD, "mp3 128")

    def reason(*library: LibraryCopy, song: CopyFacts = new, **rest: Any) -> tuple[str, str]:
        found = decide(song, library, chosen(copies), AuditSettings(), **rest)
        return found.result, found.reason

    assert reason(LibraryCopy(old))[0] == "replace"
    other = facts(Path("/Library/Best of/Song"), "mp3 128")
    assert reason(LibraryCopy(old), LibraryCopy(other)) == ("ask", "several_copies")
    assert reason(LibraryCopy(old), to_recycle_bin=True) == ("ask", "recycle_bin")
    # The sound is as good as the setting of Duplicates wants, or a person decides.
    for proof, needed, enough in (
        ("same_fingerprint", "fingerprint", True),
        ("same_recording", "fingerprint", False),
        ("same_fingerprint", "identical_audio", False),
        ("identical_audio", "identical_audio", True),
    ):
        ranking = AuditSettings(required_proof=needed)  # type: ignore[arg-type]
        found = decide(new, [LibraryCopy(old, proof=proof)], chosen(copies), ranking)  # type: ignore[arg-type]
        assert (found.result == "replace") is enough
        assert enough or found.reason == "weak_proof"
    unchecked = facts(NEW, "mp3 320", integrity="not_checked")
    assert reason(LibraryCopy(old), song=unchecked)[0] == "ask"


def test_most_of_a_whole_library_album_asks_before_it_goes() -> None:
    new, old = facts(NEW, "mp3 320"), facts(OLD, "mp3 128")

    def reason(songs: int, arrived: int, copies: str = "better") -> tuple[str, str]:
        copy = LibraryCopy(old, album_songs=songs, album_arrived=arrived)
        found = decide(new, [copy], chosen(copies), AuditSettings())
        return found.result, found.reason

    assert reason(10, 1) == ("replace", "better")
    assert reason(10, 5) == ("replace", "better")
    assert reason(10, 6) == ("ask", "whole_album")
    assert reason(10, 10, "new") == ("ask", "whole_album")
    assert reason(1, 1) == ("replace", "better")  # a single is no whole album
    # Nothing of the album goes when the library copy stays.
    leaves = LibraryCopy(facts(OLD), album_songs=10, album_arrived=10)
    assert decide(new, [leaves], chosen("better"), AuditSettings()).result == "leave"


def test_a_copy_nobody_checked_is_not_worse_for_that() -> None:
    old = facts(OLD, integrity="not_checked")
    assert decision(facts(NEW), old).result == "leave"
    better = facts(NEW, integrity="not_checked"), facts(OLD, "mp3 128")
    assert decision(*better).reason == "not_checked"  # but no unchecked song takes its place


def test_a_doubt_where_a_file_comes_from_asks_when_it_matters() -> None:
    new, old = facts(NEW, "flac"), facts(OLD, "mp3 320")
    ranking = AuditSettings(keep_per_format_class=False)
    sure = decide(new, [LibraryCopy(old)], chosen("better"), ranking)
    assert sure.result == "replace"
    small = LossyOrigin(codec="mp3", bitrate_kbps=128.0)
    asked = decide(new, [LibraryCopy(old)], chosen("better"), ranking, doubtful={new.path: small})
    assert (asked.result, asked.reason) == ("ask", "unclear")
    same = decide(
        old, [LibraryCopy(new)], chosen("better"), ranking, doubtful={"/else.flac": small}
    )
    assert same.result == "leave"


# -- whose tags --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Cover:
    width: int
    height: int
    mark: str = ""


OLD_TAGS: dict[str, Any] = {
    "title": "Low Tide",
    "artist": "Marla Voss",
    "genre": "Folk",
    "comment": "",
    "bpm": 100,
    "initial_key": "Am",
    "replaygain_track_gain": "-7.00 dB",
    "rating": 4,
    "play_count": 12,
}
NEW_TAGS: dict[str, Any] = {
    "title": "Low Tide (Album Version)",
    "genre": " ",
    "comment": "From the band",
    "composer": "M. Voss",
    "bpm": 101,
    "replaygain_track_gain": "-6.50 dB",
}
REPLACE = CopyDecision("replace", "better", OLD.with_suffix(".mp3"), "old")


def test_the_three_choices_for_tags() -> None:
    always = {
        "bpm": 101,
        "replaygain_track_gain": "-6.50 dB",
        "rating": 4,
        "play_count": 12,
    }
    assert merged(REPLACE, OLD_TAGS, NEW_TAGS) == always | {
        "title": "Low Tide",
        "artist": "Marla Voss",
        "genre": "Folk",
        "comment": "From the band",
        "composer": "M. Voss",
    }
    assert merged(REPLACE, OLD_TAGS, NEW_TAGS, "new") == always | {
        "title": "Low Tide (Album Version)",
        "comment": "From the band",
        "composer": "M. Voss",
    }
    assert merged(REPLACE, OLD_TAGS, NEW_TAGS, "new_fill_gaps") == always | {
        "title": "Low Tide (Album Version)",
        "artist": "Marla Voss",
        "genre": "Folk",
        "comment": "From the band",
        "composer": "M. Voss",
    }


@pytest.mark.parametrize("choice", ["old", "new", "new_fill_gaps"])
def test_what_no_choice_for_tags_changes(choice: Any) -> None:
    small, large = Cover(300, 300, "small"), Cover(1200, 1200, "large")
    for old, new in ((small, large), (large, small)):
        found = merged(REPLACE, {"cover": old}, {"cover": new}, choice)
        assert found["cover"] is large
    assert merged(REPLACE, {"cover": small}, {}, choice)["cover"] is small
    assert merged(REPLACE, {}, {"cover": small}, choice)["cover"] is small
    same = Cover(300, 300, "other")
    kept = merged(REPLACE, {"cover": small}, {"cover": same}, choice)["cover"]
    assert kept is (small if choice == "old" else same)
    # The old key belongs to the old sound, also when nobody measured the new one.
    assert "initial_key" not in merged(REPLACE, OLD_TAGS, NEW_TAGS, choice)
    locked = merged(
        REPLACE, OLD_TAGS, NEW_TAGS, choice, locked={"title": "My Title", "comment": ""}
    )
    assert locked["title"] == "My Title" and "comment" not in locked
    # A rating of nothing is a choice, too.
    assert merged(REPLACE, {"rating": 0}, {"rating": 5}, choice)["rating"] == 0


def test_the_choice_comes_from_the_decision() -> None:
    for tags in ("old", "new", "new_fill_gaps"):
        found = decide(
            facts(NEW, "mp3 320"),
            [LibraryCopy(facts(OLD, "mp3 128"))],
            chosen("better", tags),
            AuditSettings(),
        )
        assert merged(found, OLD_TAGS, NEW_TAGS) == merged(found, OLD_TAGS, NEW_TAGS, tags)  # type: ignore[arg-type]
