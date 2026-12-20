"""Capital Letters Check: tables of cases, on invented titles and album names only.

Run from the repository (``uv run pytest examples/plugins/capital-letters-check``) or from this
plugin's folder; the plugin's ``src`` folder is put on the path below. No case reaches a
network or a library: the frames go through the SDK with a fake host.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "src"
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

from capital_letters_check import CONTRIBUTION, PLUGIN, names_from  # noqa: E402
from capital_letters_check.readable import assess  # noqa: E402

# -- capitals that become readable ----------------------------------------------------------

CAPITALS = [
    ("THE LONG ROAD HOME", "The Long Road Home"),
    ("NOTES FROM A QUIET HARBOUR", "Notes from a Quiet Harbour"),
    ("SILVER LANTERN", "Silver Lantern"),
    ("UNDER THE COPPER SKY", "Under the Copper Sky"),
    ("A WALK BY THE MILLPOND", "A Walk by the Millpond"),
    ("SONGS FOR AN EMPTY PLATFORM", "Songs for an Empty Platform"),
    ("RAIN ON THE WINDOWSILL", "Rain on the Windowsill"),
    ("WHERE THE FERRY TURNS", "Where the Ferry Turns"),
    ("THE ORCHARD AT NIGHT", "The Orchard at Night"),
    ("MORNING IN THE VALLEY", "Morning in the Valley"),
    ("HALFWAY TO THE LIGHTHOUSE", "Halfway to the Lighthouse"),
    ("PAPER BOATS AND PENNIES", "Paper Boats and Pennies"),
    ("THE KEEPER OF THE GATE", "The Keeper of the Gate"),
    ("SLOW TRAINS TO NOWHERE", "Slow Trains to Nowhere"),
    ("WINTER COMES EARLY", "Winter Comes Early"),
    ("BLUE HOUR SERENADE", "Blue Hour Serenade"),
    ("THE CLOCKMAKER", "The Clockmaker"),
    ("LANTERNS", "Lanterns"),
    ("HARBOURLIGHTS", "Harbourlights"),
    ("MOONFLOWER", "Moonflower"),
    ("ECHOES ACROSS THE FIELD", "Echoes Across the Field"),
    ("COUNTING THE STARS", "Counting the Stars"),
    ("THE GLASS GARDEN", "The Glass Garden"),
    ("NORTHBOUND", "Northbound"),
    ("A LETTER NEVER SENT", "A Letter Never Sent"),
    ("WAITING FOR THE TIDE", "Waiting for the Tide"),
    ("THE LAST BUS HOME", "The Last Bus Home"),
    ("SMOKE AND MIRRORS OF MAY", "Smoke and Mirrors of May"),
    ("OVER THE HILLS OR UNDER", "Over the Hills or Under"),
    ("THE HOUSE WE LEFT BEHIND", "The House We Left Behind"),
    ("THE WORLD WE BUILT", "The World We Built"),
    ("WHAT THE RIVER KNOWS", "What the River Knows"),
    ("STONES IN THE STREAM", "Stones in the Stream"),
    ("ONE MORE TOMORROW", "One More Tomorrow"),
    ("THE WIDE OPEN DOOR", "The Wide Open Door"),
    ("DREAMING OF", "Dreaming Of"),
    ("THE PLACE WE CAME FROM", "The Place We Came From"),
    ("ACROSS THE ICE", "Across the Ice"),
    ("BRIGHT AS THE DAWN", "Bright as the Dawn"),
    ("FOR THE OLD MILL", "For the Old Mill"),
]


@pytest.mark.parametrize(("text", "readable"), CAPITALS)
def test_capitals_become_readable(text: str, readable: str) -> None:
    outcome = assess(text)
    assert (outcome.verdict, outcome.proposal) == ("propose", readable)
    assert outcome.reason == "The title is written all in capital letters."


# -- small letters that become readable -----------------------------------------------------

SMALL = [
    ("notes from a quiet harbour", "Notes from a Quiet Harbour"),
    ("the long road home", "The Long Road Home"),
    ("silver lantern", "Silver Lantern"),
    ("under the copper sky", "Under the Copper Sky"),
    ("a walk by the millpond", "A Walk by the Millpond"),
    ("waiting for the tide", "Waiting for the Tide"),
    ("moonflower", "Moonflower"),
    ("the clockmaker", "The Clockmaker"),
    ("slow trains to nowhere", "Slow Trains to Nowhere"),
    ("what it's for", "What It's For"),
    ("paper boats and pennies", "Paper Boats and Pennies"),
    ("winter comes early", "Winter Comes Early"),
    ("northbound (live)", "Northbound (Live)"),
    ("the orchard at night - demo", "The Orchard at Night - Demo"),
    ("lanterns", "Lanterns"),
    ("echoes across the field", "Echoes Across the Field"),
    ("the glass garden: part two", "The Glass Garden: Part Two"),
    ("songs for an empty platform", "Songs for an Empty Platform"),
    ("halfway to the lighthouse", "Halfway to the Lighthouse"),
    ("the keeper of the gate", "The Keeper of the Gate"),
]


@pytest.mark.parametrize(("text", "readable"), SMALL)
def test_small_letters_become_readable(text: str, readable: str) -> None:
    outcome = assess(text)
    assert (outcome.verdict, outcome.proposal) == ("propose", readable)
    assert outcome.reason == "The title is written all in small letters."


# -- apostrophes, "feat.", brackets and punctuation -----------------------------------------

PUNCTUATED = [
    ("DON'T WAIT FOR THE TRAIN", "Don't Wait for the Train"),
    ("IT'S A LONG WAY DOWN", "It's a Long Way Down"),
    ("I'M STILL HERE", "I'm Still Here"),
    ("I'LL SEE YOU AT THE PIER", "I'll See You at the Pier"),
    ("WE'VE COME THIS FAR", "We've Come This Far"),
    ("O'MALLEY'S LANTERN", "O'Malley's Lantern"),
    ("L'AUBE DORÉE", "L'Aube Dorée"),
    ("ROCK'N'ROLL HARBOUR", "Rock'n'roll Harbour"),
    ("'TIL THE MORNING", "'til the Morning"),
    ("WON\u2019T YOU STAY", "Won\u2019t You Stay"),
    ("LITTLE BOATS (FEAT. ODA VALE)", "Little Boats (feat. Oda Vale)"),
    ("LITTLE BOATS FEAT. ODA VALE", "Little Boats feat. Oda Vale"),
    ("LITTLE BOATS (FT. ODA VALE)", "Little Boats (ft. Oda Vale)"),
    ("LITTLE BOATS FEATURING ODA VALE", "Little Boats featuring Oda Vale"),
    ("NIGHT FERRY (LIVE)", "Night Ferry (Live)"),
    ("NIGHT FERRY [REMASTERED 2031]", "Night Ferry [Remastered 2031]"),
    ("NIGHT FERRY (THE QUIET MIX)", "Night Ferry (The Quiet Mix)"),
    ("NIGHT FERRY (ACOUSTIC VERSION)", "Night Ferry (Acoustic Version)"),
    ("NIGHT FERRY - RADIO EDIT", "Night Ferry - Radio Edit"),
    ("NIGHT FERRY: THE RETURN", "Night Ferry: The Return"),
    ("NIGHT FERRY / DAY FERRY", "Night Ferry / Day Ferry"),
    ("NIGHT FERRY, PART ONE", "Night Ferry, Part One"),
    ("NIGHT FERRY!", "Night Ferry!"),
    ("WHO KEEPS THE KEYS?", "Who Keeps the Keys?"),
    ('THE "SILENT" ROOM', 'The "Silent" Room'),
    ("THE GARDEN (OF STONES)", "The Garden (Of Stones)"),
    ("FOX & HOUND TAVERN", "Fox & Hound Tavern"),
    ("SALT, SAND AND SUN", "Salt, Sand and Sun"),
    ("TWENTY-ONE CANDLES", "Twenty-One Candles"),
    ("HALF-LIGHT HOURS", "Half-Light Hours"),
    ("NORTH VS. SOUTH", "North vs. South"),
    ("MR. FINCH GOES WEST", "Mr. Finch Goes West"),
    ("DR. WREN'S CURE", "Dr. Wren's Cure"),
    ("ST. AGNES STREET", "St. Agnes Street"),
    ("BOOK OF DAYS: CHAPTER ONE", "Book of Days: Chapter One"),
]


@pytest.mark.parametrize(("text", "readable"), PUNCTUATED)
def test_apostrophes_feat_and_brackets(text: str, readable: str) -> None:
    outcome = assess(text)
    assert (outcome.verdict, outcome.proposal) == ("propose", readable)


# -- accents and the letters of other Latin alphabets ----------------------------------------

ACCENTED = [
    ("ÉTÉ SUR LA DUNE", "Été Sur La Dune"),
    ("ÇA RECOMMENCE", "Ça Recommence"),
    ("NOCHE DE SEÑALES", "Noche De Señales"),
    ("CANÇÃO DO VENTO", "Canção Do Vento"),
    ("ÜBER DEN WOLKEN", "Über Den Wolken"),
    ("GRÜSSE AUS DEM SÜDEN", "Grüsse Aus Dem Süden"),
    ("STRAẞE DER LATERNEN", "Straße Der Laternen"),
    ("SØNDAG I HAVNEN", "Søndag I Havnen"),
    ("ÅRET SOM GICK", "Året Som Gick"),
    ("ŁĄKA O ŚWICIE", "Łąka O Świcie"),
    ("ŽELEZNÁ CESTA", "Železná Cesta"),
    ("ÐÆR VAR VEGUR", "Ðær Var Vegur"),
    ("ÞOKA YFIR FIRÐI", "Þoka Yfir Firði"),
    ("IJZEREN BRUG", "IJzeren Brug"),
    ("CRÈME BRÛLÉE BLUES", "Crème Brûlée Blues"),
    ("été sur la dune", "Été Sur La Dune"),
    ("über den wolken", "Über Den Wolken"),
    ("noche de señales", "Noche De Señales"),
    ("søndag i havnen", "Søndag I Havnen"),
    ("crème brûlée blues", "Crème Brûlée Blues"),
]


@pytest.mark.parametrize(("text", "readable"), ACCENTED)
def test_accented_latin_letters_keep_their_accents(text: str, readable: str) -> None:
    outcome = assess(text)
    assert (outcome.verdict, outcome.proposal) == ("propose", readable)


# -- acronyms, Roman numerals and listed names stay as written ------------------------------

KEPT_INSIDE = [
    ("LIVE ON THE BBC", "Live on the BBC"),
    ("LIVE FROM HQ", "Live from HQ"),
    ("THE DJ AT THE PIER", "The DJ at the Pier"),
    ("TALES FOR TV", "Tales for TV"),
    ("A UFO OVER THE BAY", "A UFO Over the Bay"),
    ("MADE IN THE UK", "Made in the UK"),
    ("SONGS OF THE USA", "Songs of the USA"),
    ("THE FIRST EP", "The First EP"),
    ("THE LOST LP", "The Lost LP"),
    ("MY IPHONE IS RINGING", "My iPhone Is Ringing"),
    ("SOLD ON EBAY", "Sold on eBay"),
    ("AN IPOD IN THE DRAWER", "An iPod in the Drawer"),
    ("A NIGHT OF R&B", "A Night of R&B"),
    ("TRIBUTE TO AC/DC", "Tribute to AC/DC"),
    ("S.O.S. AT SEA", "S.O.S. at Sea"),
    ("BACK TO L.A.", "Back to L.A."),
    ("THE QRS AFFAIR", "The QRS Affair"),
    ("A CD FOR THE CAR", "A CD for the Car"),
    ("MP3 MEMORIES", "MP3 Memories"),
    ("ROOM 4B", "Room 4B"),
    ("THE 1920S BALLROOM", "The 1920S Ballroom"),
    ("PART II", "Part II"),
    ("PART III: THE RETURN", "Part III: The Return"),
    ("CHAPTER IV", "Chapter IV"),
    ("BOOK VI OF THE SEA", "Book VI of the Sea"),
    ("SUITE NO. IX", "Suite No. IX"),
    ("KING ALDRIC XIV", "King Aldric XIV"),
    ("VOLUME XX", "Volume XX"),
    ("THE X ROOM", "The X Room"),
    ("THE MIX TAPE", "The Mix Tape"),
    ("ok, maybe tomorrow", "OK, Maybe Tomorrow"),
    ("my iphone is ringing", "My iPhone Is Ringing"),
]


@pytest.mark.parametrize(("text", "readable"), KEPT_INSIDE)
def test_acronyms_numerals_and_listed_names_stay_as_written(text: str, readable: str) -> None:
    outcome = assess(text)
    assert (outcome.verdict, outcome.proposal) == ("propose", readable)


LEFT_ALONE = [
    "The Long Road Home",
    "Notes from a Quiet Harbour",
    "nOTES fROM a hARBOUR",
    "Silver LANTERN",
    "Night Ferry (LIVE)",
    "the Clockmaker",
    "DJ Mira's Night Ferry",
    "AC/DC",
    "iPhone",
    "eBay",
    "R&B",
    "OK",
    "S.O.S",
    "U.F.O.",
    "1999",
    "2031 - 2032",
    "",
    "   ",
    "東京の夜",
    "سفر الليل",
    "לילה בנמל",
    "रात की नाव",
    "ナイトフェリー",
    "밤의 항구",
    "...",
    "BBC",
    "QRS",
    "MP3",
]


@pytest.mark.parametrize("text", LEFT_ALONE)
def test_mixed_case_scripts_without_case_and_written_names_are_kept(text: str) -> None:
    outcome = assess(text)
    assert outcome.verdict == "keep" and outcome.proposal is None


def test_listed_names_are_written_as_listed() -> None:
    assert assess("ac/dc").proposal == "AC/DC"
    assert assess("IPHONE").proposal == "iPhone"
    assert assess("EBAY").proposal == "eBay"
    assert assess("THE ORCHARD").proposal == "The Orchard"
    # A name the user adds keeps its spelling too.
    names = names_from("MoonPad, NightBoat ")
    assert assess("MY MOONPAD AT NIGHT", names=names).proposal == "My MoonPad at Night"
    assert assess("THE NIGHTBOAT", names=names).proposal == "The NightBoat"
    assert assess("MY MOONPAD AT NIGHT").proposal == "My Moonpad at Night"


# -- unsure: a finding of attention, and no proposal ----------------------------------------

UNSURE = [
    ("ZOLA", "acronym"),
    ("OKAPI", None),
    ("ARO", "acronym"),
    ("EVO", "acronym"),
    ("NOVA", "acronym"),
    ("ΘΑΛΑΣΣΑ ΤΗΣ ΝΥΧΤΑΣ", "Greek"),
    ("θάλασσα της νύχτας", "Greek"),
    ("İNCİ LİMANI", "Turkish"),
    ("\u0131ş\u0131k yolu", "Turkish"),
    ("GÜNEŞ YOLU", "Turkish"),
    ("НОЧНОЙ ПАРОМ", "script"),
    ("ночной паром", "script"),
    ("ԳԻՇԵՐԱՅԻՆ", "script"),
    ("ᲦᲐᲛᲘᲡ ᲒᲖᲐ", "script"),
    ("\uff2e\uff29\uff27\uff28\uff34 \uff26\uff25\uff32\uff32\uff39", "script"),
    ("LOVE 愛", "acronym"),
]


@pytest.mark.parametrize(("text", "why"), UNSURE)
def test_when_unsure_it_flags_attention_and_proposes_nothing(text: str, why: str | None) -> None:
    outcome = assess(text)
    if why is None:  # a longer single word is proposed
        assert outcome.verdict == "propose"
        return
    assert (outcome.verdict, outcome.proposal) == ("attention", None)
    words = {
        "acronym": "acronym",
        "Greek": "Greek",
        "Turkish": "Turkish",
        "script": "script",
    }
    assert words[why] in outcome.reason


def test_the_reason_names_the_field() -> None:
    assert assess("SILVER LANTERN", what="album name").reason == (
        "The album name is written all in capital letters."
    )
    assert "album name" in assess("NOVA", what="album name").reason


# -- through the frames: what the plugin sends ----------------------------------------------


class FakeHost:
    """The app's side of ``host(frame)``: answers ``ok`` and keeps what it was asked."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    def __call__(self, frame: str) -> str:
        self.frames.append(json.loads(frame))
        return '{"type":"ok"}'


def _run(tracks: list[dict[str, Any]], **options: Any) -> dict[str, Any]:
    host = FakeHost()
    PLUGIN.bind(host)
    ready = json.loads(PLUGIN.handle('{"type":"initialize","api":"1.0","grants":{}}'))
    assert ready == {"type": "ready", "api": "1.0"}
    frame = {
        "type": "run_batch",
        "contribution": CONTRIBUTION,
        "run": "run-1",
        "batch": {"index": 1, "count": 1},
        "tracks": tracks,
        "options": options,
    }
    results = json.loads(PLUGIN.handle(json.dumps(frame)))
    assert results["type"] == "results"
    results["host_frames"] = host.frames
    return results


def test_a_batch_proposes_titles_and_albums_and_never_touches_artists() -> None:
    results = _run(
        [
            {
                "ref": "t1",
                "title": "THE LONG ROAD HOME",
                "album": "NOTES FROM A QUIET HARBOUR",
                "artist": "THE MILLPOND QUARTET",
                "album_artist": "THE MILLPOND QUARTET",
            },
            {"ref": "t2", "title": "Silver Lantern", "album": "silver lantern", "artist": "ODA"},
            {"ref": "t3", "title": "Already Fine", "album": "Fine Too", "artist": "VALE"},
        ]
    )
    proposals = {item["track"]: item for item in results["proposals"]}
    assert proposals["t1"]["fields"] == {
        "title": "The Long Road Home",
        "album": "Notes from a Quiet Harbour",
    }
    assert proposals["t1"]["reason"] == (
        "The title is written all in capital letters. The album name is written all in "
        "capital letters."
    )
    assert proposals["t2"]["fields"] == {"album": "Silver Lantern"}
    assert "t3" not in proposals
    assert all(set(item["fields"]) <= {"title", "album"} for item in results["proposals"])
    assert results["findings"] == []
    assert results["host_frames"][-1] == {"type": "progress", "done": 3, "total": 3}


def test_an_unsure_title_is_a_finding_and_no_proposal() -> None:
    results = _run([{"ref": "t1", "title": "NOVA", "album": "Fine"}])
    assert results["proposals"] == []
    [finding] = results["findings"]
    assert finding["track"] == "t1" and finding["level"] == "attention"
    assert finding["field"] == "title" and "acronym" in finding["summary"]


@pytest.mark.parametrize(
    ("choice", "fields"),
    [
        ("Titles and albums", {"title", "album"}),
        ("Titles only", {"title"}),
        ("Albums only", {"album"}),
    ],
)
def test_the_fields_option(choice: str, fields: set[str]) -> None:
    results = _run(
        [{"ref": "t1", "title": "THE LONG ROAD HOME", "album": "SILVER LANTERN"}], fields=choice
    )
    assert set(results["proposals"][0]["fields"]) == fields


def test_the_names_option_keeps_more_names_as_written() -> None:
    results = _run([{"ref": "t1", "title": "MY MOONPAD AT NIGHT"}], names="MoonPad")
    assert results["proposals"][0]["fields"] == {"title": "My MoonPad at Night"}


def test_a_track_without_title_or_album_is_left_alone() -> None:
    results = _run([{"ref": "t1", "title": None, "album": ""}])
    assert results["proposals"] == [] and results["findings"] == []


def test_every_reason_and_summary_is_short_plain_text() -> None:
    texts = [assess(text).reason for text, _readable in CAPITALS + SMALL + PUNCTUATED]
    texts += [assess(text).reason for text, _why in UNSURE]
    assert all(0 < len(text) <= 200 for text in texts)
    assert all("\n" not in text and "·" not in text for text in texts)


def test_the_table_is_about_two_hundred_cases() -> None:
    count = (
        len(CAPITALS)
        + len(SMALL)
        + len(PUNCTUATED)
        + len(ACCENTED)
        + len(KEPT_INSIDE)
        + len(LEFT_ALONE)
        + len(UNSURE)
    )
    assert count >= 190
