"""v0.7.28: an "Artist - Title" filename that agrees with the proposal while the tags disagree.

Production (reviewed by hand and held; Full Auto would have written them, including a rename):

* "Dan Hill - Lose Control.mp3" in "Billboard Top 100 of 2005", tagged Missy Elliott Feat. Ciara &
  Fatman Scoop "Lose Control" (*The Cookbook*): research searched the filename and proposed Dan
  Hill's 1987 "Lose Control", within 1.2 s by coincidence, on the full route. The 0.7.9 rule
  compares titles only, and the title is the same (``filename_names_another_act_than_tags``).
* "Lisa Loeb - I Do.mp3" in a 2001 chart folder tagged Toya "I Do": the same pattern.
* "Michael Jackson - Heal the World.mp3" tagged USA For Africa "We Are The World" (419.7 s, +9.3 %
  against *Heal the World*'s 384 s): "the World" carried the lenient title similarity to 0.80,
  above the 0.60 rule (``titles_name_different_songs``).
* "Sting - if I Ever Lose My Faith in You.mp3" tagged Chris Botti (*In Boston*, 2009): 331.6 s is
  Botti's live take with Sting as guest singer.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application.proposal_quality import (
    FILENAME_TAG_TITLE_CONFLICT_THRESHOLD,
    filename_names_another_act_than_tags,
    filename_tags_name_different_songs,
    lenient_title_similarity,
    tags_name_another_act,
    titles_name_different_songs,
)

_MISSY = "Missy Elliott Feat\u2024 Ciara & Fatman Scoop"


# ---- Task B: titles that share words but name different songs ----------------------------------


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("We Are The World", "Heal the World"),  # the production case (0.80 lenient similarity)
        ("King of Pain", "A Kind of Magic"),
        ("Heart of Glass", "Heart of Gold"),
        # Real conflicts from 0.7.23-0.7.27 stay different.
        ("This Is The Night", "I Survived You"),
        ("Come Undone", "Anyone Out There"),
    ],
)
def test_titles_that_replace_a_word_are_different_songs(first: str, second: str) -> None:
    assert titles_name_different_songs(first, second)
    assert titles_name_different_songs(second, first)
    assert filename_tags_name_different_songs(first, second)


@pytest.mark.parametrize(
    ("tag_title", "proposed_title"),
    [
        ("LOSE CONTROL", "Lose Control"),  # case
        ("Lose Control!", "Lose Control"),  # punctuation
        ("Lose Control (Remastered)", "Lose Control"),
        ("Lose Control (Album Version)", "Lose Control"),
        ("Lose Control (feat. Ciara & Fat Man Scoop)", "Lose Control"),
        ("Lose Control feat. Ciara", "Lose Control"),
        ("Orinoco Flow", "Orinoco Flow (Sail Away)"),  # a subtitle in brackets
        ("The Train", "C'mon 'N' Ride It (The Train)"),  # the bracketed subtitle (0.7.27)
        ("Girls & Boys", "Girls and Boys"),
        ("Boys of Summer", "The Boys of Summer"),
        ("Don\u2019t Cry", "Don't Cry"),  # typographic apostrophe
        ("Mr\u2024 Vain", "Mr. Vain"),  # a look-alike dot
        ("Rene", "Ren\u00e9"),  # diacritics
        ("Hopking Blues", "Hopkins Blues"),  # a misspelling
        ("Melody D'Amour", "Melodie d'amour"),
        ("Girls Just Wanna Have Fun", "Girls Just Want to Have Fun"),
        ("When I See U", "When I See You"),
        ("Shout, Pt. 1", "Shout, Part I"),
        ("Fire Like This", "Fire Like Dis"),
        ("Stayin' Alive", "Staying Alive"),
        ("We Gotta Get Out of This Place", "We\u2019ve Gotta Get Out of This Place"),
        ("Alright", "All Right"),
        ("Everyday", "Every Day"),
        ("Blacksnake Blues", "Black Snake Blues"),
        # A tag cut short (ID3v1 keeps 30 characters).
        ("Have Yourself A Merry Little Chri", "Have Yourself a Merry Little Christmas"),
        ("Ghost Riders (In The Sky)", "(Ghost) Riders in the Sky"),
        # Numbers alone: another part or version is not another song.
        ("Calabria 2007", "Calabria 2008"),
        ("Shout, Part I", "Shout, Part II"),
        ("Theme From Shaft", "Shaft"),  # one title inside the other
        # A censored spelling (Kate Nash "D***head", tagged with U+2217 asterisks).
        ("D\u2217\u2217\u2217head", "Dickhead"),
        ("F**k You!", "Fuck You"),
        ("F#ck It", "Fuck It"),
    ],
)
def test_same_song_variants_stay_the_same_song(tag_title: str, proposed_title: str) -> None:
    """The word rule adds no hold to a same-song variant; the 0.7.9 threshold keeps its verdict
    (a long bracketed subtitle or "Theme From" still shares too little: those rows stay held)."""

    assert not titles_name_different_songs(tag_title, proposed_title)
    assert not titles_name_different_songs(proposed_title, tag_title)
    assert filename_tags_name_different_songs(tag_title, proposed_title) is (
        lenient_title_similarity(tag_title, proposed_title) < FILENAME_TAG_TITLE_CONFLICT_THRESHOLD
    )


def test_the_0_7_9_threshold_still_decides_titles_that_share_little() -> None:
    """ "Des'ree - You Gotta Be.mp3" tagged Nicki French "Total Eclipse of the Heart"."""

    assert FILENAME_TAG_TITLE_CONFLICT_THRESHOLD == 0.60
    assert filename_tags_name_different_songs("Total Eclipse of the Heart", "You Gotta Be")
    # A blank tag title keeps its 0.7.9 verdict: the filename is the only witness.
    assert filename_tags_name_different_songs(None, "You Gotta Be")
    assert filename_tags_name_different_songs("", "You Gotta Be")
    assert not filename_tags_name_different_songs("You Gotta Be", None)


@pytest.mark.parametrize(
    ("tag_title", "proposed_title", "different"),
    [
        # Not plainly the same song (below 0.90, no title inside the other): the length decides.
        ("Hotel California", "Hotel Californication", True),
        ("Blacksnake Blues", "Black Snake Slide", True),
        # Plainly the same song: another version, which the length alone does not make a song.
        ("Soulshine (radio edit)", "Soulshine", False),
        ("Lucky Star (New Mix)", "Lucky Star", False),
        ("Crazy Train (Dance Remix)", "Crazy Train", False),
        ("Lose Control", "Lose Control", False),
    ],
)
def test_a_material_duration_anomaly_breaks_the_tie(
    tag_title: str, proposed_title: str, different: bool
) -> None:
    assert not filename_tags_name_different_songs(tag_title, proposed_title)
    assert (
        filename_tags_name_different_songs(
            tag_title, proposed_title, material_duration_anomaly=True
        )
        is different
    )


# ---- Task A: the tags name another act -----------------------------------------------------------


@pytest.mark.parametrize(
    ("tag_artist", "proposed_artist"),
    [
        (_MISSY, "Dan Hill"),
        ("Toya", "Lisa Loeb"),
        ("USA For Africa", "Michael Jackson"),
        ("Chris Botti", "Sting"),
        ("Seal", "Guns N\u2019 Roses"),
        ("Foster And Lloyd", "Radney Foster & Pat Green"),
    ],
)
def test_tags_naming_another_act(tag_artist: str, proposed_artist: str) -> None:
    assert tags_name_another_act(tag_artist, proposed_artist)


@pytest.mark.parametrize(
    ("tag_artist", "proposed_artist", "tag_title"),
    [
        # No act in the tags.
        (None, "Dan Hill", None),
        ("", "Dan Hill", None),
        ("   ", "Dan Hill", None),
        ("Various Artists", "Dan Hill", None),
        ("Various", "Dan Hill", None),
        ("VA", "Dan Hill", None),
        ("Unknown Artist", "Dan Hill", None),
        ("[Christmas Music]", "London Symphony Orchestra", None),
        ("\u5742\u672c\u4e5d", "Kyu Sakamoto", None),  # 坂本九: another script
        # Credit style (0.7.6/0.7.9/0.7.20 rules) and look-alike punctuation.
        ("Missy Elliott Feat\u2024 Ciara & Fatman Scoop", "Missy Elliott", None),
        ("Ciara feat. Missy Elliott", "Missy Elliott", None),
        ("Simon & Garfunkel", "Simon and Garfunkel", None),
        ("The Beatles", "Beatles", None),
        ("Beyonc\u00e9", "Beyonce", None),
        ("Mr\u2024 Cheeks", "Mr. Cheeks", None),
        ("Guns N\u2019 Roses", "Guns N' Roses", None),
        ("Louis Armstrong and His Orchestra", "Louis Armstrong", None),
        ("Bob Marley & The Wailers", "Bob Marley", None),
        # One credit's words inside the other's.
        ("The Jimi Hendrix Experience", "Jimi Hendrix", None),
        ("Carlos Santana", "Santana", None),
        ("Jelly Roll Morton\u2019s Red Hot Peppers", "Jelly Roll Morton", None),
        ("Matchbox 20", "Matchbox Twenty", None),
        # An act's initials, and joint credits led by the same act.
        ("Jermaine Dupri feat. Da Brat & Usher", "JD & Da Brat", None),
        ("ELO", "Electric Light Orchestra", None),
        ("John Mayall & Eric Clapton", "John Mayall & The Bluesbreakers", None),
        # A source label names no act, whatever the title credits (0.7.31: a title crediting the
        # act in brackets no longer exempts a real act, test_v0731_cover_credit.py).
        ("DJ Upload", "Snap!", "Rhythm Is A Dancer (Snap!)"),
    ],
)
def test_tags_naming_no_act_or_the_same_act(
    tag_artist: str | None, proposed_artist: str, tag_title: str | None
) -> None:
    assert not tags_name_another_act(tag_artist, proposed_artist, tag_title=tag_title)


def test_the_filename_decides_which_proposals_the_act_rule_covers() -> None:
    lose_control = Path("M:/Billboard Top 100 of 2005/Dan Hill - Lose Control.mp3")

    def check(path: Path, tag_artist: str | None, artist: str = "Dan Hill") -> bool:
        return filename_names_another_act_than_tags(
            path,
            tag_artist=tag_artist,
            tag_title="Lose Control",
            proposed_artist=artist,
            proposed_title="Lose Control",
        )

    assert check(lose_control, _MISSY)
    assert check(lose_control.with_name("Dan Hill - Lose Control-Copy(1).mp3"), _MISSY)
    # The tags agree with the proposal, or name no act.
    assert not check(lose_control, "Dan Hill")
    assert not check(lose_control, "The Dan Hill Band")
    assert not check(lose_control, "Various Artists")
    assert not check(lose_control, None)
    # The filename names the tags' act, or no act: the 0.7.9 identity rules decide those.
    assert not check(lose_control.with_name("Missy Elliott - Lose Control.mp3"), _MISSY)
    assert not check(lose_control.with_name("Lose Control.mp3"), _MISSY)
    assert not check(lose_control.with_name("05 Lose Control.mp3"), _MISSY)
    # The filename disagrees with the proposal: not this rule.
    assert not check(lose_control, _MISSY, artist="Missy Elliott")
