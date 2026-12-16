"""v0.7.24 standard-edition bonus tracks (resolver 23) from a review of library tracks.

Full Auto held standard album tracks for Review as "a bonus track on some first-year editions":
one first-year MusicBrainz edition without the song was enough. That edition was a VHS (Janet
Jackson "Escapade" on Rhythm Nation 1814), the second disc of a double album issued alone (The
Notorious B.I.G. "Hypnotize" on Life After Death), a Spanish listing (Bobby Brown "My
Prerogative" on Don't Be Cruel), a combined track ("Holiday / Boulevard of Broken Dreams", "Two
Hearts / [incidental music]"), an alternate title ("Get It On" on the UK Electric Warrior) or an
annotated one ("Jamaica Farewell (Based On Traditional Aire)"). A song is now a bonus track only
when the album's standard edition lacks it. The edition tracklists below are shaped like the
MusicBrainz editions research read for those rows (a provider cache); no provider is contacted.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Sequence
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.application.library_processing as processing
from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    _earliest_editions,
    _is_bonus_edition_track,
    _ranked_proposal,
    _retained_fingerprint_proposals,
    _song_title_keys,
    _track_title_keys,
    earlier_album_guards_may_change,
    later_album_guards_may_change,
    settled_deep_research_resolver_versions,
    standard_edition_bonus_may_change,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_BEFORE_SINGLE_POLICY_MARKER,
    ALBUM_CHOICE_POLICY_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    EARLIER_ALBUM_GUARDS_POLICY_MARKER,
    HITS_COLLECTION_POLICY_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    LATER_ALBUM_GUARDS_POLICY_MARKER,
    OFFICIAL_FIRST_RELEASE_POLICY_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    SAME_YEAR_ALBUM_POLICY_MARKER,
    STANDARD_EDITION_BONUS_POLICY_MARKER,
    TAGGED_LIVE_ALBUM_POLICY_MARKER,
)
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.providers.musicbrainz import MusicBrainzEdition, MusicBrainzEditionTrack


def _album_choice_ran(candidates: Any) -> list[Any]:
    """These saved proposals ran resolver 29's album-choice rules (0.7.73), which would research
    a VA original, a soundtrack debut or a bonus track among others once more
    (``album_choice_rules_may_change``, test_v0773_album_choice_rules.py)."""

    stamped: list[Any] = []
    for candidate in candidates:
        summary = (
            f"{candidate.query_summary} {ALBUM_CHOICE_POLICY_MARKER}."
            f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
        )
        if dataclasses.is_dataclass(candidate) and not isinstance(candidate, type):
            stamped.append(dataclasses.replace(candidate, query_summary=summary))
        else:
            stamped.append(SimpleNamespace(**{**vars(candidate), "query_summary": summary}))
    return stamped


_NOW = datetime(2026, 9, 30, tzinfo=UTC)
_SONG = "song-recording"

# ---- edition fixtures ----------------------------------------------------------------------------

Track = str | tuple[str, str]


def _recording(title: str) -> str:
    """One recording per title across editions, as MusicBrainz links most reissued tracks."""

    return "rec-" + re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")


def _edition(
    release_id: str, date: str | None, country: str, *discs: Sequence[Track]
) -> MusicBrainzEdition:
    tracks = []
    for disc_number, disc in enumerate(discs, start=1):
        for position, track in enumerate(disc, start=1):
            title, recording = (track, _recording(track)) if isinstance(track, str) else track
            tracks.append(
                MusicBrainzEditionTrack(disc_number, len(disc), position, title, recording)
            )
    return MusicBrainzEdition(release_id, date, country, len(discs), tuple(tracks))


# Harry Belafonte, Calypso (1956). The 2-disc edition (four tracks a side) titles the song
# "Jamaica Farewell (Based On Traditional Aire)" under another recording.
_CALYPSO = [
    "Day-O", "I Do Adore Her", ("Jamaica Farewell", _SONG), "Will His Love Be Like His Rum?",
    "Dolly Dawn", "Star-O", "The Jack-Ass Song", "Hosanna", "Come Back Liza", "Brown Skin Girl",
    "Man Smart (Woman Smarter)",
]  # fmt: skip
_JAMAICA_FAREWELL = (
    _edition("calypso-us", "1956", "US", _CALYPSO),
    _edition(
        "calypso-us-set", "1956", "US",
        ["Day O", "I Do Adore Her", ("Jamaica Farewell (Based On Traditional Aire)", "rec-jf-2"),
         '"Will His Love Be Like His Rum?"'],
        ["Star O", "Hosanna", "Brown Skin Girl (Calypso)", "Dolly Dawn"],
    ),
    _edition("calypso-fr", "1956-05", "FR", ["Matilda", *_CALYPSO]),
    _edition("calypso-us-1992", "1992", "US", _CALYPSO),
)  # fmt: skip

# T. Rex, Electric Warrior (1971-09-24): the UK edition titles the song "Get It On". The
# proposed recording is the single's, on no edition of the album.
_WARRIOR = [
    "Mambo Sun", "Cosmic Dancer", "Jeepster", "Monolith", "Lean Woman Blues", "Get It On",
    "Planet Queen", "Girl", "The Motivator", "Life's a Gas", "Rip Off",
]  # fmt: skip
_BANG_A_GONG = (
    _edition("warrior-gb", "1971-09-24", "GB", _WARRIOR),
    _edition(
        "warrior-us", "1971-09-24", "US",
        [("Bang a Gong (Get It On)", "rec-get-it-on") if title == "Get It On" else title
         for title in _WARRIOR],
    ),
    _edition("warrior-jp", "1985", "JP", _WARRIOR),
)  # fmt: skip

# Janet Jackson, Rhythm Nation 1814 (1989): twenty tracks with the interludes, fourteen without,
# and the UK VHS of the long-form video, whose chapters are not the album's tracks.
_RHYTHM_NATION = [
    "Interlude: Pledge", "Rhythm Nation", "Interlude: T.V.", "State of the World",
    "Interlude: Race", "The Knowledge", "Interlude: Let's Dance", "Miss You Much",
    "Interlude: Come Back Interlude", "Love Will Never Do (Without You)",
    "Livin' in a World (They Didn't Make)", "Alright", "Interlude: Hey Baby", ("Escapade", _SONG),
    "Interlude: No Acid", "Black Cat", "Lonely", "Come Back to Me", "Someday Is Tonight",
    "Interlude: Livin'... in Complete Darkness",
]  # fmt: skip
_RHYTHM_NATION_SHORT = [track for track in _RHYTHM_NATION if not str(track).startswith("Interlude")]
_ESCAPADE = (
    _edition("rn-xe", "1989", "XE", _RHYTHM_NATION),
    _edition("rn-us", "1989", "US", _RHYTHM_NATION),
    _edition("rn-jp", "1989", "JP", _RHYTHM_NATION_SHORT),
    _edition(
        "rn-gb-vhs", "1989", "GB",
        ["Janet Jackson's Rhythm Nation 1814", "Miss You Much", "The Knowledge", "Rhythm Nation",
         "Project 1814: Rhythm Nation", "The Beginning", "The Dance", "The Story",
         "The Production", "The Artist", "The Reward"],
    ),
    _edition("rn-nl", "1989-09-15", "NL", _RHYTHM_NATION),
    _edition("rn-us-cd", "1989-09-19", "US", _RHYTHM_NATION_SHORT),
)  # fmt: skip

# The Notorious B.I.G., Life After Death (1997-03-25): an Indian cassette of the second disc.
_LAD_ONE = [
    "Life After Death Intro", "Somebody's Gotta Die", ("Hypnotize", _SONG), "Kick In the Door",
    "#!*@ You Tonight", "Last Day", "I Love the Dough", "What's Beef?", "B.I.G. Interlude",
    "Mo Money Mo Problems", "Niggas Bleed", "I Got a Story to Tell",
]  # fmt: skip
_LAD_TWO = [
    "Notorious Thugs", "Miss U", "Another", "Going Back to Cali", "Ten Crack Commandments",
    "Playa Hater", "Nasty Boy", "Sky's the Limit", "The World Is Filled...", "My Downfall",
    "Long Kiss Goodnight", "You're Nobody (Til Somebody Kills You)",
]  # fmt: skip
_HYPNOTIZE = (
    _edition("lad-ca", "1997", "CA", _LAD_ONE, _LAD_TWO),
    _edition("lad-us", "1997-03-25", "US", _LAD_ONE, _LAD_TWO),
    _edition("lad-ca-2", "1997-03-25", "CA", _LAD_ONE, _LAD_TWO),
    _edition("lad-in", "1997-05-07", "IN", _LAD_TWO),
)

# Bobby Brown, Don't Be Cruel (1988-06-20): an Argentine edition in Spanish, the 9-track LP with
# combined tracks. The proposed recording is another release's.
_CRUEL = [
    "Cruel Prelude", "Don't Be Cruel", ("My Prerogative", "rec-prerogative"), "Roni",
    "Rock Wit'cha", "Every Little Step", "I'll Be Good to You", "Take It Slow",
    "All Day All Night", "I Really Love You Girl", "Cruel Reprise",
]  # fmt: skip
_MY_PREROGATIVE = (
    _edition("cruel-us", "1988-06-20", "US", _CRUEL),
    _edition("cruel-us-2", "1988-06-20", "US", _CRUEL),
    _edition(
        "cruel-ar", "1988", "AR",
        ["Preludio Cruel", "No Seas Cruel", "Mi Prerrogativa", "Roni", "Rock Con Vos",
         "Cada Pasito", "Seré Bueno Con Vos", "Tomalo Con Calma", "Todo El Dia Toda La Noche",
         "Realmente Te Amo Nena", "Repetición Cruel"],
    ),
    _edition(
        "cruel-lp", "1988", "US",
        ["Cruel Prelude / Don't Be Cruel", ("My Prerogative", "rec-prerogative"), "Roni",
         "Rock Wit'cha", "Every Little Step", "I'll Be Good to You", "Take It Slow",
         "All Day All Night", "I Really Love You Girl / Cruel Reprise"],
    ),
)  # fmt: skip

# Phil Collins, Buster (1988): the European soundtrack joins each song to its incidental music.
_BUSTER = [
    ("Two Hearts", _SONG), "Just One Look", "Big Noise", "The Robbery", "I Got You Babe",
    "Loco in Acapulco", "How Do You Do It", "I Just Don't Know What to Do With Myself",
    "Sweets for My Sweet", "Will You Still Be Waiting", "Groovy Kind of Love",
]  # fmt: skip
_BUSTER_EUROPE = [
    "Two Hearts / [incidental music]", "Just One Look / [incidental music]", "Big Noise",
    "The Robbery", "I Got You Babe / [incidental music]", "Loco in Acapulco",
    "How Do You Do It / [incidental music]",
    "I Just Don't Know What to Do With Myself / [incidental music]", "Sweets for My Sweet",
    "Will You Still Be Waiting", "Groovy Kind of Love",
]  # fmt: skip
_TWO_HEARTS = (
    _edition("buster-xe", "1988", "XE", _BUSTER_EUROPE),
    _edition("buster-xe-2", "1988", "XE", _BUSTER_EUROPE),
    _edition("buster-us", "1988", "US", [*_BUSTER, "Keep On Running"]),
    _edition("buster-gb", "1988-09-12", "GB", _BUSTER),
)

# Green Day, American Idiot (2004-09-20): a digital listing that combines tracks.
_IDIOT = [
    "American Idiot", "Jesus of Suburbia", "Holiday", ("Boulevard of Broken Dreams", _SONG),
    "Are We the Waiting", "St. Jimmy", "Give Me Novacaine", "She's a Rebel", "Extraordinary Girl",
    "Letterbomb", "Wake Me Up When September Ends", "Homecoming", "Whatsername",
]  # fmt: skip
_BOULEVARD = (
    _edition("idiot-za", "2004", "ZA", _IDIOT),
    _edition("idiot-gb", "2004-09-20", "GB", _IDIOT),
    _edition(
        "idiot-xw", "2004-09-21", "XW",
        ["American Idiot", "Jesus of Suburbia", "Holiday / Boulevard of Broken Dreams",
         "Are We the Waiting / St. Jimmy", "Give Me Novacaine / She's a Rebel",
         "Extraordinary Girl / Letterbomb", "Wake Me Up When September Ends", "Homecoming",
         "Whatsername"],
    ),
    _edition("idiot-us", "2004-09-21", "US", _IDIOT),
)  # fmt: skip

# XTC, Skylarking (1986-10-27): the UK edition has "Mermaid Smiled"; US pressings replaced it with
# "Dear God", and a Canadian edition carries both.
_SKYLARKING = [
    "Summer's Cauldron", "Grass", "The Meeting Place", "That's Really Super, Supergirl",
    "Ballet for a Rainy Day", "1000 Umbrellas", "Season Cycle", "Earn Enough for Us", "Big Day",
    "Another Satellite", "Mermaid Smiled", "The Man Who Sailed Around His Soul", "Dying",
    "Sacrificial Bonfire",
]  # fmt: skip
_SKYLARKING_US = [
    *(title for title in _SKYLARKING if title not in {"Mermaid Smiled", "Dying"}),
    ("Dear God", "rec-dear-god-us"),
    "Dying",
]
_DEAR_GOD = (
    _edition("sky-gb", "1986-10-27", "GB", _SKYLARKING),
    _edition("sky-gb-2", "1986-10-27", "GB", _SKYLARKING),
    _edition("sky-gb-3", "1986", "GB", _SKYLARKING),
    _edition("sky-us", "1986-10-27", "US", _SKYLARKING_US),
    _edition("sky-ca", "1986", "CA", [*_SKYLARKING, ("Dear God", _SONG)]),
    _edition("sky-jp", "1986-11-21", "JP", _SKYLARKING),
    _edition("sky-us-2", "1986-12-08", "US", _SKYLARKING_US),
    _edition("sky-2001", "2001-06-11", "GB", [*_SKYLARKING, ("Dear God", _SONG)]),
)

# The Lion King soundtrack (1994-05-31): "The Morning Report" joined the 2003 special edition.
_LION_KING = [
    "Circle of Life", "I Just Can't Wait to Be King", "Be Prepared", "Hakuna Matata",
    "Can You Feel the Love Tonight", "This Land (instrumental)", "... To Die For (instrumental)",
    "Under the Stars (instrumental)", "King of Pride Rock (instrumental)",
    "Can You Feel the Love Tonight (end title)",
]  # fmt: skip
_MORNING_REPORT = (
    _edition("lion-us", "1994-05-31", "US", _LION_KING),
    _edition("lion-jp", "1994-06-17", "JP", _LION_KING),
    _edition(
        "lion-2003",
        "2003-09-30",
        "US",
        [*_LION_KING[:5], ("The Morning Report", "rec-morning-2003"), *_LION_KING[5:]],
    ),
    _edition("lion-2014", "2014-06-24", "US", [*_LION_KING, ("The Morning Report", _SONG)]),
)

# Keyshia Cole, Just Like You (2007): the US edition lacks Sean Paul's "(When You Gonna) Give It
# Up to Me"; the first-dated UK edition has only its radio version; other editions carry it.
_JUST_LIKE_YOU = [
    "Let It Go", "Didn't I Tell You", "Fallin' Out", "Give Me More", "I Remember",
    "Shoulda Let You Go", "Heaven Sent", "Same Thing (interlude)", "Got to Get My Heart Back",
    "Was It Worth It", "Just Like You", "Losing You", "Last Night", "Work It Out",
    "Let It Go (remix)",
]  # fmt: skip
_GIVE_IT_UP = (
    _edition(
        "jly-jp", "2007", "JP",
        [*_JUST_LIKE_YOU[:1], ("(When You Gonna) Give It Up to Me", _SONG), *_JUST_LIKE_YOU[1:],
         "I Should Have Cheated", "Love"],
    ),
    _edition(
        "jly-gb", "2007-01-01", "GB",
        [*_JUST_LIKE_YOU[:1], ("(When You Gonna) Give It Up to Me [radio version]", "rec-radio"),
         *_JUST_LIKE_YOU[1:], "I Should Have Cheated"],
    ),
    _edition("jly-us", "2007-09-25", "US", _JUST_LIKE_YOU),
    _edition(
        "jly-gb-2", "2007-10-15", "GB",
        [*_JUST_LIKE_YOU[:1], ("(When You Gonna) Give It Up to Me", "rec-radio"),
         *_JUST_LIKE_YOU[1:], "I Should Have Cheated"],
    ),
)  # fmt: skip

# UFO, Covenant (2000-07-12): the limited edition's second disc is live; its "Let It Roll" is a
# 2000 performance of the 1975 song, on no single-disc edition.
_COVENANT = [
    "Love Is Forever", "Unraveled", "Miss the Lights", "Midnight Train", "Fool's Gold",
    "In the Middle of Madness", "The Smell of Money", "Rise Again", "Serenade", "Cowboy Joe",
    "The World and His Dog",
]  # fmt: skip
_COVENANT_LIVE = [
    "Mother Mary", "This Kids", ("Let It Roll", _SONG), "Out in the Streets", "Venus",
    "Pushed to the Limit", "Love to Love",
]  # fmt: skip
_LET_IT_ROLL = (
    _edition("covenant-de", "2000-07-12", "DE", _COVENANT, _COVENANT_LIVE),
    _edition("covenant-jp", "2000-07-21", "JP", _COVENANT, [*_COVENANT_LIVE, "Doctor Doctor"]),
    _edition("covenant-jp-cd", "2000-07-21", "JP", _COVENANT),
)


# ---- the standard edition decides ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("editions", "recording_id", "title"),
    [
        pytest.param(_JAMAICA_FAREWELL, _SONG, "Jamaica Farewell", id="calypso-annotated-title"),
        pytest.param(_BANG_A_GONG, "rec-single", "Bang a Gong (Get It On)", id="uk-title"),
        pytest.param(_ESCAPADE, _SONG, "Escapade", id="rhythm-nation-vhs"),
        pytest.param(_HYPNOTIZE, _SONG, "Hypnotize", id="second-disc-alone"),
        pytest.param(_MY_PREROGATIVE, "rec-other", "My Prerogative", id="spanish-listing"),
        pytest.param(_TWO_HEARTS, _SONG, "Two Hearts", id="buster-incidental-music"),
        pytest.param(_BOULEVARD, _SONG, "Boulevard of Broken Dreams", id="combined-tracks"),
    ],
)
def test_a_standard_album_track_is_not_a_bonus_track(
    editions: tuple[MusicBrainzEdition, ...], recording_id: str, title: str
) -> None:
    assert not _is_bonus_edition_track(editions, recording_id, title)


@pytest.mark.parametrize(
    ("editions", "title"),
    [
        # Most first-year editions (and the earliest UK ones) have "Mermaid Smiled" instead.
        pytest.param(_DEAR_GOD, "Dear God", id="skylarking-us-pressings"),
        # No 1994 edition carries it; the 2003 special edition added it (0.7.9 rule).
        pytest.param(_MORNING_REPORT, "The Morning Report", id="lion-king-2003"),
        # The earliest edition (UK, 2007-01-01) has only the radio version.
        pytest.param(_GIVE_IT_UP, "(When You Gonna) Give It Up to Me", id="just-like-you"),
    ],
)
def test_a_song_the_standard_edition_lacks_is_a_bonus_track(
    editions: tuple[MusicBrainzEdition, ...], title: str
) -> None:
    assert _is_bonus_edition_track(editions, _SONG, title)


def test_as_many_editions_without_the_song_as_with_it_keep_the_marker() -> None:
    """The Police "Murder by Numbers": the LPs lack it, the CDs and cassettes carry it."""

    lp = ["Synchronicity I", "Walking in Your Footsteps", "O My God", "Mother", "Miss Gradenko",
          "Synchronicity II", "Every Breath You Take", "King of Pain",
          "Wrapped Around Your Finger", "Tea in the Sahara"]  # fmt: skip
    cd = [*lp, ("Murder by Numbers", _SONG)]
    editions = (
        _edition("sync-xe-cd", "1983-06", "XE", cd),
        _edition("sync-us-cd", "1983-06-01", "US", cd),
        _edition("sync-gb-lp", "1983-06-17", "GB", lp),
        _edition("sync-jp-lp", "1983-06-17", "JP", lp),
    )

    assert _is_bonus_edition_track(editions, _SONG, "Murder by Numbers")
    # One more CD edition, and the earliest one carries it: an album track.
    assert not _is_bonus_edition_track(
        (*editions, _edition("sync-us-cd-2", "1983", "US", cd)), _SONG, "Murder by Numbers"
    )


def test_an_edition_of_another_programme_does_not_decide() -> None:
    """The US "Help!" (a soundtrack LP) shares the UK album's group; neither decides the other's
    tracks, but a song only such an edition carries is not the standard edition's."""

    uk = ["Help!", "The Night Before", "You've Got to Hide Your Love Away", "I Need You",
          "Another Girl", "You're Going to Lose That Girl", "Ticket to Ride", "Act Naturally",
          "It's Only Love", "You Like Me Too Much", "Tell Me What You See",
          "I've Just Seen a Face", ("Yesterday", _SONG), "Dizzy Miss Lizzy"]  # fmt: skip
    us = ["Help!", "The Night Before", "From Me to You Fantasy",
          "You've Got to Hide Your Love Away", "I Need You", "In the Tyrol", "Another Girl",
          "Another Hard Day's Night", "Ticket to Ride", "The Bitter End / You Can't Do That",
          "You're Going to Lose That Girl", "The Chase"]  # fmt: skip
    editions = (
        _edition("help-gb", "1965-08-06", "GB", uk),
        *(_edition(f"help-us-{number}", "1965-08-13", "US", us) for number in range(4)),
    )

    assert not _is_bonus_edition_track(editions, _SONG, "Yesterday")
    # A live album filed under Neil Young's "Silver & Gold": its "Long May You Run" is on no
    # edition of the album's own tracklist, so it is a bonus track of that album.
    silver = ["Good to See You", "Silver & Gold", "Daddy Went Walkin'",
              "Buffalo Springfield Again", "The Great Divide", "Horseshoe Man", "Red Sun",
              "Distant Camera", "Razor Love", "Without Rings"]  # fmt: skip
    live = ["Intro", "Looking Forward", "Out of Control", "Buffalo Springfield Again",
            "Philadelphia", "Daddy Went Walkin'", "Distant Camera", "Red Sun",
            ("Long May You Run", _SONG), "Harvest Moon", "The Great Divide", "Slowpoke",
            "Good to See You", "Silver & Gold"]  # fmt: skip
    assert _is_bonus_edition_track(
        (
            _edition("sg-gb", "2000-04-24", "GB", silver),
            _edition("sg-us", "2000-04-25", "US", silver),
            _edition("sg-au-live", "2000-07-10", "AU", live),
        ),
        _SONG,
        "Long May You Run",
    )


def test_the_earliest_release_uses_the_most_precise_dates() -> None:
    editions = (
        _edition("year", "1956", "US", _CALYPSO),
        _edition("month", "1956-05", "FR", _CALYPSO),
        _edition("day", "1956-05-10", "GB", _CALYPSO),
        _edition("later", "1956-06-01", "DE", _CALYPSO),
    )

    assert [edition.release_id for edition in _earliest_editions(editions)] == ["month"]
    assert [edition.release_id for edition in _earliest_editions(editions[:1])] == ["year"]


@pytest.mark.parametrize(
    ("title", "keys"),
    [
        ("Get It On", {"getiton"}),
        ("Bang a Gong (Get It On)", {"bangagonggetiton", "bangagong", "getiton"}),
        (
            "Jamaica Farewell (Based On Traditional Aire)",
            {"jamaicafarewellbasedontraditionalaire", "jamaicafarewell"},
        ),
        (
            "Holiday / Boulevard of Broken Dreams",
            {"holidayboulevardofbrokendreams", "holiday", "boulevardofbrokendreams"},
        ),
        (
            "De Nuevo En Ruta = On the Road Again",
            {"denuevoenrutaontheroadagain", "denuevoenruta", "ontheroadagain"},
        ),
        ("Planet Earth (remastered)", {"planetearthremastered", "planetearth"}),
        ("(They Long to Be) Close to You", {"theylongtobeclosetoyou", "closetoyou"}),
        # A version qualifier names another recording.
        (
            "(When You Gonna) Give It Up to Me [radio version]",
            {"whenyougoingtogiveituptomeradioversion", "giveituptomeradioversion"},
        ),
        ("Hypnotize (remix)", {"hypnotizeremix"}),
    ],
)
def test_tracklist_titles_answer_to_their_parts_and_annotations(title: str, keys: set[str]) -> None:
    assert _track_title_keys(title) == keys


def test_the_songs_own_qualifier_is_dropped_only_for_a_remaster_or_credit_note() -> None:
    assert _song_title_keys("The Red Rooster (rehearsal)") == {"theredroosterrehearsal"}
    assert _song_title_keys("Around the Way Girl (Marley Rub)") == {
        "aroundthewaygirlmarleyrub",
        "marleyrub",
    }
    assert _song_title_keys("Crazy in Love (feat. Jay-Z)") == {"crazyinlovefeatjayz", "crazyinlove"}
    assert _song_title_keys("Planet Earth (2010 Remaster)") == {
        "planetearth2010remaster",
        "planetearth",
    }
    # So a rehearsal is not the album's "The Red Rooster".
    album = ["Rockin' Daddy", "I Ain't Superstitious", "Sittin' on Top of the World",
             "Worried About My Baby", "What a Woman!", "Poor Boy", "Built for Comfort",
             "Who's Been Talking?", "The Red Rooster", "Do the Do", "Highway 49",
             "Wang-Dang-Doodle"]  # fmt: skip
    editions = (
        _edition("wolf-us", "1971-08", "US", album),
        _edition("wolf-gb", "1971", "GB", album),
        _edition("wolf-2002", "2002", "US", [*album, ("The Red Rooster (rehearsal)", _SONG)]),
    )
    assert _is_bonus_edition_track(editions, "rec-rehearsal", "The Red Rooster (rehearsal)")


# ---- the marker in research ----------------------------------------------------------------------


class _EditionCatalog:
    def __init__(self, editions: dict[str, tuple[MusicBrainzEdition, ...]]) -> None:
        self._editions = editions
        self.reads: list[str] = []

    def release_group_editions(self, group_id: str, **_kwargs: object) -> tuple[Any, ...]:
        self.reads.append(group_id)
        return self._editions.get(group_id, ())


_SUMMARY = (
    f"Deep Research used current tags ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary "
    f"Album release context. Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}."
)


def _proposal(
    title: str,
    album: str,
    group: str,
    date: str,
    *,
    recording_id: str = _SONG,
    summary: str = _SUMMARY,
    rank: int = 1,
) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research", provider_recording_id=recording_id,
        provider_release_id=f"{group}-release", title=title, artist="Test Act", album=album,
        release_group_id=group, release_date=date, original_release_date=date,
        edition="US · Official", source_url=None, confidence_score=0.99,
        recording_confidence_score=0.99, release_confidence_score=0.49, rank=rank,
        query_summary=summary, retrieved_at=_NOW,
    )  # fmt: skip


def _positions(
    catalog: _EditionCatalog,
    *proposals: CandidateProposal,
    first_releases: Sequence[tuple[str, str, int]] = (),
) -> tuple[CandidateProposal, ...]:
    service = DeepResearchService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type,return-value]
        musicbrainz=catalog,
        now=lambda: _NOW,
    )
    return service._with_release_positions(proposals, song_first_releases=first_releases)


def test_research_marks_only_the_standard_editions_bonus_track() -> None:
    catalog = _EditionCatalog({"calypso": _JAMAICA_FAREWELL, "skylarking": _DEAR_GOD})

    calypso, skylarking = _positions(
        catalog,
        _proposal("Jamaica Farewell", "Calypso", "calypso", "1956-05"),
        _proposal("Dear God", "Skylarking", "skylarking", "1986-10-27", rank=2),
    )

    assert BONUS_EDITION_TRACK_MARKER not in calypso.query_summary
    assert (calypso.release_track_number, calypso.release_track_total) == (3, 11)
    assert BONUS_EDITION_TRACK_MARKER in skylarking.query_summary
    # One cached browse per proposal, as before (no request is added).
    assert catalog.reads == ["calypso", "skylarking"]


def test_a_reused_proposal_loses_a_marker_the_standard_edition_disproves() -> None:
    """A proposal reused from research before the rule carried its saved markers forward."""

    saved = _SUMMARY.replace(
        ". Human review",
        f"; {BONUS_EDITION_TRACK_MARKER}; {LATER_ALBUM_BONUS_TRACK_MARKER}. Human review",
    )
    catalog = _EditionCatalog({"rn": _ESCAPADE, "skylarking": _DEAR_GOD})

    (escapade,) = _positions(
        catalog, _proposal("Escapade", "Rhythm Nation 1814", "rn", "1989-09-15", summary=saved)
    )
    (dear_god,) = _positions(
        catalog, _proposal("Dear God", "Skylarking", "skylarking", "1986-10-27", summary=saved)
    )

    assert escapade.query_summary == _SUMMARY
    assert BONUS_EDITION_TRACK_MARKER in dear_god.query_summary
    assert LATER_ALBUM_BONUS_TRACK_MARKER in dear_god.query_summary


def test_a_live_remake_on_a_bonus_disc_is_still_held() -> None:
    """UFO "Let It Roll" on Covenant: most first-year editions (and the earliest) carry the live
    disc, so the song is not a first-year bonus track, but it is on the second disc of an album
    25 years after the song, which holds it (0.7.22), as the remake marker does (0.7.8)."""

    catalog = _EditionCatalog({"covenant": _LET_IT_ROLL})

    assert not _is_bonus_edition_track(_LET_IT_ROLL, _SONG, "Let It Roll")
    (proposal,) = _positions(
        catalog,
        _proposal("Let It Roll", "Covenant", "covenant", "2000-07-12"),
        first_releases=[("Let It Roll", "Test Act", 1975)],
    )
    assert BONUS_EDITION_TRACK_MARKER not in proposal.query_summary
    assert LATER_ALBUM_BONUS_TRACK_MARKER in proposal.query_summary
    assert (proposal.release_disc_number, proposal.release_disc_total) == (2, 2)


def test_a_failed_edition_read_leaves_the_saved_marker() -> None:
    class Failing(_EditionCatalog):
        def release_group_editions(self, group_id: str, **_kwargs: object) -> tuple[Any, ...]:
            raise ValueError("unavailable")

    saved = _SUMMARY.replace(". Human review", f"; {BONUS_EDITION_TRACK_MARKER}. Human review")

    (proposal,) = _positions(
        Failing({}), _proposal("Escapade", "Rhythm Nation 1814", "rn", "1989", summary=saved)
    )

    assert proposal.query_summary == saved


# ---- resolver 23: only bonus-track proposals are researched again --------------------------------


def _saved(summary: str, **changes: object) -> Any:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": "Calypso",
        "artist": "Harry Belafonte",
        "title": "Jamaica Farewell",
        "original_release_date": "1956-05",
        "release_date": "1956",
        "query_summary": summary,
        "release_disc_number": 1,
        "status": "proposed",
        "confidence_score": 0.82,
        "recording_confidence_score": 0.99,
        "release_confidence_score": 0.49,
    }
    values.update(changes)
    return SimpleNamespace(**values)


# Research that ran every later guard: Calypso (1956) is a pre-LP-era album, which resolvers 24
# (0.7.25) and 25 (0.7.26) research once more without their own stamps
# (test_v0725_album_before_single.py, test_v0726_hits_collection.py).
_STAMPED = (
    f"{_SUMMARY} {LATER_ALBUM_GUARDS_POLICY_MARKER}. {EARLIER_ALBUM_GUARDS_POLICY_MARKER}."
    f" {ALBUM_BEFORE_SINGLE_POLICY_MARKER}. {HITS_COLLECTION_POLICY_MARKER}."
)
_MARKED = _STAMPED.replace(". Human review", f"; {BONUS_EDITION_TRACK_MARKER}. Human review")


def test_resolver_23_repeats_only_research_that_marked_a_bonus_track() -> None:
    # 0.7.25 bumped the resolver to 24 (test_v0725_album_before_single.py) and 0.7.26 to 25
    # (test_v0726_hits_collection.py).
    # 0.7.31 bumped it to 26 (test_v0731_same_year_albums.py).
    # 0.7.32 bumped it to 27 (test_v0732_official_first_release.py).
    # 0.7.33 bumped it to 28 (test_v0733_tagged_live_album.py).
    # 0.7.73 bumped it to 29 (test_v0773_album_choice_rules.py).
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    marked = _saved(_MARKED)
    plain = _saved(_STAMPED)
    decided = _saved(f"{_MARKED} {STANDARD_EDITION_BONUS_POLICY_MARKER}.")

    assert standard_edition_bonus_may_change(marked)
    assert not standard_edition_bonus_may_change(plain)
    assert not standard_edition_bonus_may_change(decided)
    # The earlier guards have nothing to change in these proposals.
    for candidate in (marked, plain, decided):
        assert not earlier_album_guards_may_change(candidate)
    assert not later_album_guards_may_change(plain)
    # 0.7.84: a bonus-track lead and no other album of the song: ruling p (resolver 33).
    assert settled_deep_research_resolver_versions(
        240.0, 239.2, _album_choice_ran([plain, marked])
    ) == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
        "37-owner-rulings-0792",
        "36-owner-rulings-1031",
        "35-owner-rulings-1030",
        "34-counted-duration",
        "33-owner-rulings",
    )
    plain = _saved(_STAMPED, album="Another Album", release_group_id="another")
    marked = _saved(_MARKED, release_group_id="calypso")
    decided = _saved(
        f"{_MARKED} {STANDARD_EDITION_BONUS_POLICY_MARKER}.", release_group_id="calypso"
    )
    assert settled_deep_research_resolver_versions(
        240.0, 239.2, _album_choice_ran([plain, marked])
    ) == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
        "37-owner-rulings-0792",
        "36-owner-rulings-1031",
        "35-owner-rulings-1030",
        "34-counted-duration",
        "33-owner-rulings",
        "32-discogs-credit-proof",
        "31-accuracy-engine",
        "30-release-rules",
        "29-album-choice-rules",
        "28-tagged-live-album",
        "27-official-first-release",
        "26-same-year-albums",
        "25-hits-collection",
        "24-album-before-single",
        "23-standard-edition-bonus",
    )
    assert settled_deep_research_resolver_versions(
        240.0, 239.2, _album_choice_ran([plain, decided])
    ) == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
        "37-owner-rulings-0792",
        "36-owner-rulings-1031",
        "35-owner-rulings-1030",
        "34-counted-duration",
        "33-owner-rulings",
        "32-discogs-credit-proof",
        "31-accuracy-engine",
        "30-release-rules",
        "29-album-choice-rules",
        "28-tagged-live-album",
        "27-official-first-release",
        "26-same-year-albums",
        "25-hits-collection",
        "24-album-before-single",
        "23-standard-edition-bonus",
        "22-earlier-album-same-song",
        "21-later-album-guards",
        "20-decoded-duration",
        "19-duration-priority",
    )


def test_research_stamps_the_standard_edition_rule() -> None:
    ranked = _ranked_proposal(_proposal("Escapade", "Rhythm Nation 1814", "rn", "1989"), 1, 0.0)

    assert ranked.query_summary.endswith(
        f" {STANDARD_EDITION_BONUS_POLICY_MARKER}. {ALBUM_BEFORE_SINGLE_POLICY_MARKER}."
        f" {HITS_COLLECTION_POLICY_MARKER}. {SAME_YEAR_ALBUM_POLICY_MARKER}."
        f" {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
        f" {ALBUM_CHOICE_POLICY_MARKER}."
        f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
    )
    assert not standard_edition_bonus_may_change(
        SimpleNamespace(query_summary=f"{ranked.query_summary}; {BONUS_EDITION_TRACK_MARKER}")
    )


def test_a_copys_reused_proposal_is_stamped_and_carries_its_bonus_marker() -> None:
    inventory = SimpleNamespace(
        path=Path("Harry Belafonte - Jamaica Farewell.mp3"),
        title="Jamaica Farewell",
        artist="Harry Belafonte",
        album="Billboard Top Hits: 1957",
        album_artist="Various Artists",
    )
    copy = SimpleNamespace(
        provider="musicbrainz-deep-research", provider_recording_id=_SONG,
        provider_release_id="calypso-fr", release_group_id="calypso", title="Jamaica Farewell",
        artist="Harry Belafonte", album="Calypso", release_date="1956-05",
        original_release_date="1956-05", edition="FR · Official", source_url=None,
        confidence_score=0.99, recording_confidence_score=0.99, release_confidence_score=0.49,
        rank=1, query_summary=_MARKED, retrieved_at=_NOW, genre=None, composer=None,
        producer=None, publisher=None,
    )  # fmt: skip

    ((_score, _rank, reused),) = _retained_fingerprint_proposals(
        inventory,  # type: ignore[arg-type]
        [copy],  # type: ignore[list-item]
        scope="audio_cohort",
    )

    assert BONUS_EDITION_TRACK_MARKER in reused.query_summary
    assert reused.query_summary.endswith(
        f" {STANDARD_EDITION_BONUS_POLICY_MARKER}. {ALBUM_BEFORE_SINGLE_POLICY_MARKER}."
        f" {HITS_COLLECTION_POLICY_MARKER}. {SAME_YEAR_ALBUM_POLICY_MARKER}."
        f" {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
    )
    # Research then decides the carried marker from the standard edition.
    (decided,) = _positions(_EditionCatalog({"calypso": _JAMAICA_FAREWELL}), reused)
    assert BONUS_EDITION_TRACK_MARKER not in decided.query_summary


def _library(
    monkeypatch: pytest.MonkeyPatch,
    candidate: object,
    decision: object | None = None,
    *,
    others: tuple[object, ...] = (),
) -> LibraryProcessingService:
    class Review:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            return (candidate, *others)

        def get_latest_decision(self, _path: Path) -> object | None:
            return decision

    class Work:
        def __init__(self, _session: object) -> None:
            pass

        def current_run_is_settled_research(
            self, _record_id: int, *, resolver_version: str, scoring_policy_version: str
        ) -> bool:
            return resolver_version == "22-earlier-album-same-song"

    monkeypatch.setattr(processing, "IdentificationReviewRepository", Review)
    monkeypatch.setattr(processing, "IdentificationWorkRepository", Work)
    monkeypatch.setattr(processing, "_candidate_has_unreviewed_metadata_changes", lambda *_: False)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_policy_version="deep-v12-earliest_album-primary_only-feat",
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: True)
    return service


def _record(tmp_path: Path) -> Any:
    return SimpleNamespace(
        id=1,
        path=tmp_path / "Harry Belafonte - Jamaica Farewell.mp3",
        candidate_count=1,
        identification_state=IdentificationState.IDENTIFIED,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.82,
        album="Calypso",
        album_artist="Harry Belafonte",
        artist="Harry Belafonte",
        title="Jamaica Farewell",
        duration_seconds=183.0,
        fingerprint_duration_seconds=183.0,
    )


def test_library_processing_researches_a_bonus_track_proposal_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _record(tmp_path)

    service = _library(monkeypatch, _saved(_MARKED))
    assert service._research_is_settled(record) is False
    assert service._needs_deep_research(record) is True

    decided = _library(monkeypatch, _saved(f"{_MARKED} {STANDARD_EDITION_BONUS_POLICY_MARKER}."))
    # 0.7.84: a bonus-track lead with no other album of the song is researched once more under
    # resolver 33 (ruling p may take the edition that added it; test_v0784_curation_rules.py).
    assert decided._research_is_settled(record) is False

    # A reviewer's decision stays authoritative.
    manual = _library(
        monkeypatch, _saved(_MARKED), decision=SimpleNamespace(origin="manual", decision="approved")
    )
    assert manual._needs_deep_research(record) is False
