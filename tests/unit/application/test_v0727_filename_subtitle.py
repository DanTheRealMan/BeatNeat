"""v0.7.27: a filename that spells the tags' bracketed subtitle names the same song.

Example: "M:\\Music\\Main Library\\Various Artist\\Night Magic - Dance\\The Train.mp3" carried Quad
City DJ's "C'mon 'N' Ride It (The Train)". The 0.7.23 title rule
(``filename_title_names_another_song``) held it: "The filename's title names another song than the
tags". The filename's title is the tags' subtitle, so it is the same song. Real conflicts stay held.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application.proposal_quality import (
    filename_names_another_act_and_song,
    filename_title_hint,
    filename_title_names_another_song,
    title_is_the_others_subtitle,
)

TRAIN = "C'mon 'N' Ride It (The Train)"


@pytest.mark.parametrize(
    ("filename", "tags"),
    [
        # The production file: the filename spells the tags' subtitle.
        ("The Train.mp3", TRAIN),
        # The reverse: the filename carries the subtitle, the tags spell only it.
        ("C'mon 'N' Ride It (The Train).mp3", "The Train"),
        ("08 C'mon N Ride It [The Train].mp3", "The Train"),
        # The tags' title without its subtitle (already one title inside the other).
        ("C'mon 'N' Ride It.mp3", TRAIN),
        # Normalisation: case, apostrophes, a leading article, braces.
        ("03 train.mp3", "C'mon 'N' Ride It {The Train}"),
        ("Sail Away.mp3", "Orinoco Flow (Sail Away)"),
        ("Bang a Gong.mp3", "Get It On (Bang a Gong)"),
    ],
)
def test_a_subtitle_names_the_same_song(filename: str, tags: str) -> None:
    title = filename_title_hint(Path(filename))

    assert title is not None
    assert not filename_title_names_another_song(title, tags)


@pytest.mark.parametrize(
    ("filename", "tags"),
    [
        # The real conflicts the rule was made for stay held.
        ("13 Evening Has Fallen.mp3", "Connection 17"),
        ("05 Cowboy Up.mp3", "Should've Been a Cowboy"),
        # The titles of filenames with an explicit act (the 0.7.9 rule's form) still differ.
        ("I Survived You.mp3", "This Is The Night"),
        ("Anyone Out There.mp3", "Come Undone"),
        # A shared bracketed part is not a shared song.
        ("Theme (From Rocky).mp3", "Gonna Fly Now (From Rocky)"),
    ],
)
def test_real_conflicts_stay_held(filename: str, tags: str) -> None:
    title = filename_title_hint(Path(filename))

    assert title is not None
    assert filename_title_names_another_song(title, tags)


@pytest.mark.parametrize(
    ("title", "tags"),
    [
        ("Live", "Come Undone (Live)"),
        ("Radio Edit", "Come Undone (Radio Edit)"),
        ("Album Version", "Come Undone (Album Version)"),
        ("1993", "Come Undone (1993)"),
        ("Feat Jay Z", "Crazy in Love (feat. Jay Z)"),
        ("Part Two", "Shout (Part Two)"),
        ("Gonna Fly Now", "Theme (From Rocky)"),
        ("Rocky", "Gonna Fly Now (From Rocky)"),
    ],
)
def test_a_label_or_annotation_is_no_subtitle(title: str, tags: str) -> None:
    """A version, year, default-cut, featured or part label names no song, nor does an
    annotation the filename only partly spells: the subtitle rule leaves them to 0.7.23."""

    assert not title_is_the_others_subtitle(title, tags)
    assert not title_is_the_others_subtitle(tags, title)


def test_the_subtitle_rule_reads_both_ways() -> None:
    assert not title_is_the_others_subtitle(None, TRAIN)
    assert title_is_the_others_subtitle("The Train", TRAIN)
    assert title_is_the_others_subtitle(TRAIN, "Train")


def test_the_numbered_act_and_song_rule_shares_the_subtitle_understanding() -> None:
    """0.7.26's "NN A - B" rule: a part that spells the tags' subtitle is the tags' song."""

    path = Path("07 Night Magic - The Train.mp3")

    assert not filename_names_another_act_and_song(path, title=TRAIN, artist="Quad City DJ's")
    # Without the subtitle the same filename still names another act and song.
    assert filename_names_another_act_and_song(
        path, title="C'mon 'N' Ride It", artist="Quad City DJ's"
    )
    # The production conflicts of 0.7.26 stay held.
    assert filename_names_another_act_and_song(
        Path("04 Jack Ely - Louie, Louie.mp3"), title="Please Stay", artist="The Drifters"
    )
    assert filename_names_another_act_and_song(
        Path("12 Clay Aiken - I Survived You.mp3"),
        title="This Is The Night",
        artist="Duran Duran",
    )
    assert filename_names_another_act_and_song(
        Path("09 Duran Duran - Anyone Out There.mp3"),
        title="Come Undone",
        artist="Clay Aiken",
    )
