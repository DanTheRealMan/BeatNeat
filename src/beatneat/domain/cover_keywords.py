"""Keywords for a representative cover image of a track without an original cover (0.7.86).

For tracks for which no cover exists, the tool looks up an image that is representative of the
text in the song title, the album or the artist. A private church-retreat
CD, a kids' budget album, a DJ mixtape or a "Wedding March, Processional" has no original front
anywhere, so a free-licensed image of what the words name stands in for it: "Wedding March" an
organ or a wedding, "Easter Party Music" Easter, a Christmas song Christmas, a place-named song
that place.

:func:`cover_keywords` cleans the texts (disc, track and volume numbers, dates, years, URLs and
file-sharing tags, featured credits, edition and version notes in brackets), drops stop words and
music noise ("greatest hits", "selections", "mixed live") and returns search queries, the most
specific first: a theme a word names (from a fixed table), a place a word names (a small
gazetteer), then the album's and the title's remaining words (two at least, acronyms left
out). Pure and deterministic; nothing is looked up here.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

MAX_QUERY_WORDS = 4
MIN_PHRASE_WORDS = 2
_ACRONYM = re.compile(r"[A-Z0-9]{2,6}")
DEFAULT_MAX_QUERIES = 4

# Disc, track, volume and part numbers: "Disc 3", "CD1", "Vol. 2", "Volume II", "Track 01",
# "Part 4", "#2", "No. 5".
_NUMBERED = re.compile(
    r"(?<![\w'])(?:disc|disk|cd|dvd|lp|side|part|pt|vol|volume|track|tr|no|number|episode|ep)"
    r"(?:\.?\s*[0-9]{1,4}|(?:\.\s*|\s+)[ivxlc]{1,6})(?![\w'])|#\s*[0-9]{1,4}(?![\w'])",
    re.IGNORECASE,
)
_LEADING_TRACK = re.compile(r"^\s*[0-9]{1,3}\s*(?:[-._)\]]|\s-\s)\s*")
_URL = re.compile(
    r"(?:https?://\S+|www\.\S+|\b[\w-]+\.(?:com|net|org|info|biz|us|fm|co\.uk|de|nl)\b)",
    re.IGNORECASE,
)
_DATE = re.compile(
    r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4}|\d{4}[/.]\d{1,2}[/.]\d{1,2})\b"
)
_YEAR = re.compile(r"(?<![\w'])(?:1[89]|20)\d{2}(?![\w'])")
_FEATURED = re.compile(r"(?<![\w'])(?:feat\.?|ft\.|featuring)\s.*$", re.IGNORECASE)
_BRACKETED = re.compile(r"[(\[{]([^()\[\]{}]{0,120})[)\]}]")
# A bracketed note made of these words is an edition or version note, not the song's words.
_NOTE_WORDS = frozenset(
    {
        "remaster",
        "remastered",
        "remasters",
        "live",
        "mono",
        "stereo",
        "radio",
        "edit",
        "single",
        "album",
        "version",
        "explicit",
        "clean",
        "bonus",
        "track",
        "remix",
        "mix",
        "demo",
        "instrumental",
        "deluxe",
        "expanded",
        "anniversary",
        "edition",
        "disc",
        "cd",
        "vol",
        "volume",
        "extended",
        "original",
        "digital",
        "feat",
        "ft",
        "featuring",
        "with",
        "acoustic",
        "reprise",
        "take",
        "alternate",
        "dub",
        "club",
        "short",
        "long",
        "lp",
        "ep",
        "hd",
        "hq",
        "mp3",
        "flac",
        "kbps",
    }
)
# A bracketed note with one of these words names a version and its maker ("Starecase Remix",
# "Live at the Fillmore", "Single Edit"), not the song's subject.
_VERSION_WORDS = frozenset(
    {
        "remix",
        "remixed",
        "mix",
        "edit",
        "version",
        "remaster",
        "remastered",
        "live",
        "demo",
        "feat",
        "ft",
        "featuring",
        "instrumental",
        "extended",
        "radio",
        "dub",
        "rework",
        "bootleg",
        "acoustic",
        "karaoke",
    }
)
_STOP_WORDS = frozenset(
    {
        # English function words.
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "nor",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "from",
        "by",
        "with",
        "without",
        "into",
        "onto",
        "over",
        "under",
        "up",
        "down",
        "out",
        "off",
        "about",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "am",
        "it",
        "its",
        "it's",
        "this",
        "that",
        "these",
        "those",
        "i",
        "i'm",
        "me",
        "my",
        "mine",
        "you",
        "you're",
        "your",
        "yours",
        "we",
        "us",
        "our",
        "he",
        "him",
        "his",
        "she",
        "her",
        "they",
        "them",
        "their",
        "what",
        "what's",
        "who",
        "when",
        "where",
        "why",
        "how",
        "all",
        "any",
        "some",
        "no",
        "not",
        "don't",
        "can't",
        "won't",
        "do",
        "does",
        "did",
        "so",
        "too",
        "very",
        "just",
        "still",
        "again",
        "here",
        "there",
        "now",
        "then",
        "oh",
        "ooh",
        "yeah",
        "hey",
        "la",
        "na",
        "go",
        "get",
        "got",
        "let",
        "let's",
        "can",
        "will",
        "would",
        "could",
        "should",
        "one",
        "two",
        "more",
        "most",
        "much",
        "many",
        "every",
        "each",
        "own",
        "same",
        "other",
        "if",
        "than",
        "like",
        "de",
        "le",
        "les",
        "el",
        "los",
        "die",
        "der",
        "das",
        "und",
        "mr",
        "mrs",
        "ms",
        "dr",
        "st",
        # Music and catalog noise: no image is representative of these.
        "best",
        "greatest",
        "hits",
        "hit",
        "collection",
        "collections",
        "anthology",
        "essential",
        "essentials",
        "selections",
        "selection",
        "classics",
        "classic",
        "original",
        "originals",
        "edition",
        "deluxe",
        "remastered",
        "remaster",
        "music",
        "musical",
        "songs",
        "song",
        "album",
        "albums",
        "single",
        "singles",
        "ep",
        "lp",
        "mix",
        "mixed",
        "mixes",
        "mixtape",
        "remix",
        "live",
        "version",
        "versions",
        "vol",
        "volume",
        "disc",
        "disk",
        "cd",
        "part",
        "track",
        "tracks",
        "various",
        "artist",
        "artists",
        "feat",
        "featuring",
        "unknown",
        "untitled",
        "tribute",
        "presents",
        "presented",
        "anthems",
        "instrumental",
        "instrumentals",
        "favorites",
        "favourites",
        "famous",
        "sweet",
        "fun",
        "complete",
        "otr",
        "intro",
        "outro",
        "interlude",
        "theme",
        "medley",
        "radio",
        "edit",
        "show",
        "session",
        "sessions",
        "recordings",
        "recording",
        "vs",
    }
)


@dataclass(frozen=True, slots=True)
class _Theme:
    """A subject a word names and the free-image search that represents it."""

    name: str
    query: str
    triggers: tuple[str, ...]


# Ordered: a word that names several (a "Christmas carol" is a carol and Christmas) takes the
# first. Triggers are matched as whole words or phrases of the cleaned text.
_THEMES: tuple[_Theme, ...] = (
    _Theme(
        "christmas",
        "Christmas tree",
        (
            "christmas",
            "xmas",
            "noel",
            "santa",
            "santa claus",
            "sleigh",
            "jingle bell",
            "jingle bells",
            "reindeer",
            "rudolph",
            "snowman",
            "mistletoe",
            "yuletide",
            "yule",
            "nativity",
            "bethlehem",
            "silent night",
            "holy night",
            "carol",
            "carols",
            "deck the halls",
            "little drummer boy",
            "advent",
            "holly",
            "frosty",
        ),
    ),
    _Theme("easter", "Easter eggs", ("easter", "easter bunny", "resurrection")),
    _Theme(
        "wedding",
        "wedding",
        (
            "wedding",
            "weddings",
            "bridal",
            "bride",
            "groom",
            "matrimony",
            "marriage",
            "processional",
            "recessional",
            "here comes the bride",
        ),
    ),
    _Theme(
        "organ",
        "pipe organ",
        ("wedding march", "organ", "toccata", "fugue", "prelude", "processional march"),
    ),
    _Theme(
        "halloween",
        "Halloween pumpkin",
        ("halloween", "spooky", "haunted", "ghost", "ghosts", "witch", "pumpkin", "monster mash"),
    ),
    _Theme(
        "lullaby",
        "teddy bear",
        (
            "lullaby",
            "lullabies",
            "cradle",
            "rock-a-bye",
            "rockabye",
            "hush little baby",
            "rock-a-bye baby",
            "twinkle",
            "sleepy",
        ),
    ),
    _Theme(
        "kids",
        "toy blocks",
        (
            "kids",
            "kid",
            "children",
            "children's",
            "childrens",
            "nursery",
            "sing-a-long",
            "sing-a-longs",
            "singalong",
            "toddler",
            "toddlers",
        ),
    ),
    _Theme("birthday", "birthday cake", ("birthday", "happy birthday")),
    _Theme("thanksgiving", "Thanksgiving dinner", ("thanksgiving",)),
    _Theme(
        "new_year",
        "New Year fireworks",
        ("new year", "new year's", "new years", "auld lang syne"),
    ),
    _Theme("valentine", "red roses", ("valentine", "valentine's", "valentines")),
    _Theme(
        "patriotic",
        "American flag",
        ("star spangled", "god bless america", "america the beautiful", "stars and stripes"),
    ),
    _Theme(
        "worship",
        "church interior",
        (
            "hymn",
            "hymns",
            "gospel",
            "psalm",
            "psalms",
            "worship",
            "praise",
            "hallelujah",
            "alleluia",
            "amazing grace",
            "cross",
            "jesus",
            "christ",
            "lord",
            "god",
            "church",
            "chapel",
            "prayer",
            "pray",
            "holy",
            "spirit",
            "faith",
            "glory",
            "heaven",
            "grace",
            "blessed",
            "savior",
            "saviour",
            "redeemer",
        ),
    ),
    _Theme(
        "dance",
        "dance club lights",
        (
            "trance",
            "techno",
            "rave",
            "raver",
            "hardcore",
            "dj",
            "disco",
            "edm",
            "dance",
            "dancefloor",
        ),
    ),
    _Theme(
        "space",
        "galaxy",
        ("space", "galaxy", "planet", "cosmic", "cosmos", "rocket", "astronaut", "star wars"),
    ),
    _Theme(
        "comedy",
        "comedy and tragedy masks",
        ("comedy", "comedian", "funny", "laugh", "laughs", "jokes", "joke", "parody"),
    ),
    _Theme(
        "test_tone",
        "sine wave",
        (
            "test tone",
            "test tones",
            "sine",
            "sine wave",
            "pink noise",
            "white noise",
            "frequency sweep",
            "calibration",
        ),
    ),
    _Theme("bowling", "bowling", ("bowling", "bowler")),
    _Theme(
        "cowboy",
        "cowboy",
        ("cowboy", "cowboys", "rodeo", "ranch", "prairie", "western", "hick-hop"),
    ),
    _Theme("beach", "beach", ("beach", "surf", "surfin", "surfing", "tropical", "island")),
    _Theme("ocean", "ocean", ("ocean", "sea", "sail", "sailing", "waves")),
    _Theme("river", "river", ("water", "river", "rivers", "stream")),
    _Theme("rain", "rain", ("rain", "rainy", "raindrops", "storm", "thunder")),
    _Theme("snow", "snowy landscape", ("snow", "winter", "snowflake", "snowfall")),
    _Theme("moon", "full moon", ("moon", "moonlight", "midnight", "night sky")),
    _Theme("highway", "highway", ("highway", "road", "route", "freeway")),
    _Theme("train", "steam locomotive", ("train", "railroad", "railway", "locomotive")),
    _Theme("rose", "red rose", ("rose", "roses")),
    _Theme("sun", "sunrise", ("sun", "sunshine", "sunrise", "sunset", "morning")),
    _Theme("world", "planet Earth", ("world", "earth")),
)

# A small gazetteer: a place a song or album names is its image (the city, state or country).
_PLACES: tuple[str, ...] = (
    # United States: states.
    "Alabama",
    "Alaska",
    "Arizona",
    "Arkansas",
    "California",
    "Colorado",
    "Connecticut",
    "Delaware",
    "Florida",
    "Georgia",
    "Hawaii",
    "Idaho",
    "Illinois",
    "Indiana",
    "Iowa",
    "Kansas",
    "Kentucky",
    "Louisiana",
    "Maine",
    "Maryland",
    "Massachusetts",
    "Michigan",
    "Minnesota",
    "Mississippi",
    "Missouri",
    "Montana",
    "Nebraska",
    "Nevada",
    "New Hampshire",
    "New Jersey",
    "New Mexico",
    "New York",
    "North Carolina",
    "North Dakota",
    "Ohio",
    "Oklahoma",
    "Oregon",
    "Pennsylvania",
    "Rhode Island",
    "South Carolina",
    "South Dakota",
    "Tennessee",
    "Texas",
    "Utah",
    "Vermont",
    "Virginia",
    "West Virginia",
    "Washington",
    "Wisconsin",
    "Wyoming",
    # United States: cities and places.
    "San Antonio",
    "San Francisco",
    "San Diego",
    "San Jose",
    "Los Angeles",
    "Hollywood",
    "Las Vegas",
    "New Orleans",
    "Nashville",
    "Memphis",
    "Chicago",
    "Detroit",
    "Philadelphia",
    "Boston",
    "Atlanta",
    "Miami",
    "Houston",
    "Dallas",
    "Austin",
    "El Paso",
    "Denver",
    "Seattle",
    "Portland",
    "Phoenix",
    "Tulsa",
    "Kansas City",
    "St. Louis",
    "Saint Louis",
    "Baltimore",
    "Pittsburgh",
    "Cleveland",
    "Harlem",
    "Brooklyn",
    "Manhattan",
    "Broadway",
    "Malibu",
    "Santa Monica",
    "Galveston",
    "Wichita",
    "Albuquerque",
    "Chattanooga",
    "Amarillo",
    "Savannah",
    "Charleston",
    "Big Sur",
    "Yosemite",
    "Mississippi River",
    "Grand Canyon",
    "Niagara Falls",
    "Route 66",
    "Stowe",
    # The world.
    "Ibiza",
    "Paris",
    "London",
    "Rome",
    "Venice",
    "Amsterdam",
    "Berlin",
    "Vienna",
    "Prague",
    "Madrid",
    "Barcelona",
    "Lisbon",
    "Dublin",
    "Edinburgh",
    "Liverpool",
    "Manchester",
    "Moscow",
    "Istanbul",
    "Cairo",
    "Tokyo",
    "Kyoto",
    "Hong Kong",
    "Shanghai",
    "Beijing",
    "Bangkok",
    "Singapore",
    "Mumbai",
    "Bombay",
    "Delhi",
    "Sydney",
    "Melbourne",
    "Toronto",
    "Montreal",
    "Vancouver",
    "Havana",
    "Kingston",
    "Jamaica",
    "Rio de Janeiro",
    "Buenos Aires",
    "Mexico City",
    "Acapulco",
    "Tijuana",
    "Bermuda",
    "Bahamas",
    "Barbados",
    "Trinidad",
    "Hawaii",
    "Tahiti",
    "Ireland",
    "Scotland",
    "England",
    "Wales",
    "France",
    "Germany",
    "Italy",
    "Spain",
    "Portugal",
    "Greece",
    "Russia",
    "China",
    "Japan",
    "India",
    "Africa",
    "Egypt",
    "Morocco",
    "Kenya",
    "Australia",
    "Canada",
    "Mexico",
    "Brazil",
    "Argentina",
    "Cuba",
    "Alaska",
    "Arabia",
    "Siberia",
)


@dataclass(frozen=True, slots=True)
class CoverKeywords:
    """What the texts name, and the image searches that represent it (most specific first)."""

    queries: tuple[str, ...]
    themes: tuple[str, ...]
    places: tuple[str, ...]
    words: tuple[str, ...]

    def document(self) -> dict[str, list[str]]:
        return {
            "queries": list(self.queries),
            "themes": list(self.themes),
            "places": list(self.places),
            "words": list(self.words),
        }


def clean_cover_text(text: str | None) -> str:
    """``text`` without disc/track/volume numbers, dates, URLs, featured credits and notes."""

    if not text:
        return ""
    value = unicodedata.normalize("NFKC", text)
    # Look-alike punctuation the file names carry (U+2236 for ":", U+2044 for "/").
    value = value.replace(chr(0x2236), ":").replace(chr(0x2044), "/").replace(chr(0x2019), "'")
    value = value.replace("_", " ")
    value = _URL.sub(" ", value)

    def bracket(match: re.Match[str]) -> str:
        inner = match.group(1)
        words = set(re.findall(r"[a-z0-9']+", inner.casefold()))
        if (
            not words
            or words <= (_NOTE_WORDS | _STOP_WORDS)
            or words & _VERSION_WORDS
            or _FEATURED.search(inner)
        ):
            return " "
        if _NUMBERED.fullmatch(inner.strip()) or _YEAR.fullmatch(inner.strip()):
            return " "
        return f" {inner} "

    previous = None
    while previous != value:
        previous = value
        value = _BRACKETED.sub(bracket, value)
    value = _FEATURED.sub(" ", value)
    value = _LEADING_TRACK.sub(" ", value)
    value = _DATE.sub(" ", value)
    value = _NUMBERED.sub(" ", value)
    value = _YEAR.sub(" ", value)
    value = re.sub(r"[^\w'&\- ]+", " ", value)
    value = re.sub(r"(?<![\w])[-']+|[-']+(?![\w])", " ", value)
    return " ".join(value.split())


def significant_words(text: str | None) -> tuple[str, ...]:
    """The cleaned text's words that are no stop word, number or single letter (in order)."""

    words: list[str] = []
    for word in clean_cover_text(text).split():
        key = word.casefold()
        if (
            key in _STOP_WORDS
            or len(key) < 2
            or key.isdigit()
            or (re.fullmatch(r"[ivxlc]+", key) is not None and len(key) <= 4)
        ):
            continue
        words.append(word)
    return tuple(words)


def cover_keywords(
    *,
    title: str | None = None,
    album: str | None = None,
    artist: str | None = None,
    max_queries: int = DEFAULT_MAX_QUERIES,
) -> CoverKeywords:
    """The searches whose images represent the track's words, the most specific first.

    Order: the themes and places the album names, those the title names, the album's own
    words, the title's own words, then the themes and places the artist's name names (a band
    named after a city). At most ``max_queries`` (1-8), each at most four words.
    """

    if not 1 <= max_queries <= 8:
        raise ValueError("Representative cover searches take 1-8 queries.")
    texts = {
        "album": clean_cover_text(album),
        "title": clean_cover_text(title),
        "artist": clean_cover_text(artist),
    }
    themes: list[str] = []
    places: list[str] = []
    queries: list[str] = []

    def add(query: str) -> None:
        if query and query.casefold() not in {item.casefold() for item in queries}:
            queries.append(query)

    def subjects(text: str) -> None:
        for theme in _themes_in(text):
            if theme.name not in themes:
                themes.append(theme.name)
            add(theme.query)
        for place in _places_in(text):
            if place not in places:
                places.append(place)
            add(place)

    subjects(texts["album"])
    subjects(texts["title"])
    album_words = significant_words(album)
    title_words = significant_words(title)
    for words in (album_words, title_words):
        phrase = _phrase(words)
        if phrase:
            add(phrase)
    subjects(texts["artist"])
    all_words = tuple(dict.fromkeys((*album_words, *title_words)))
    return CoverKeywords(
        queries=tuple(queries[:max_queries]),
        themes=tuple(themes),
        places=tuple(places),
        words=all_words,
    )


def themes_of(text: str | None) -> tuple[str, ...]:
    """The themes a text names (``christmas``, ``wedding``, ...), by first occurrence."""

    return tuple(theme.name for theme in _themes_in(clean_cover_text(text)))


def _phrase(words: Iterable[str]) -> str:
    """A search phrase of a text's own words: at least two of them, acronyms left out.

    A live measurement found single words and acronyms worthless as searches
    ("CRHP": the Canadian Register of Historic Places; "Happened": a 1934 film poster;
    "Whereever": a typo shared with a conference photo); two words name a subject more often.
    """

    chosen = [word for word in words if not _ACRONYM.fullmatch(word)][:MAX_QUERY_WORDS]
    return " ".join(chosen) if len(chosen) >= MIN_PHRASE_WORDS else ""


def _themes_in(text: str) -> list[_Theme]:
    """The themes whose triggers occur in ``text``, ordered by their first occurrence."""

    if not text:
        return []
    folded = f" {text.casefold()} "
    found: list[tuple[int, int, _Theme]] = []
    for order, theme in enumerate(_THEMES):
        positions = [
            match.start()
            for trigger in theme.triggers
            for match in re.finditer(rf"(?<![\w']){re.escape(trigger)}(?![\w'])", folded)
        ]
        if positions:
            found.append((min(positions), order, theme))
    return [theme for _position, _order, theme in sorted(found, key=lambda item: item[:2])]


def _places_in(text: str) -> list[str]:
    """The gazetteer's places named in ``text`` (the longest name wins), by first occurrence."""

    if not text:
        return []
    folded = text.casefold()
    found: list[tuple[int, int, str]] = []
    taken: list[tuple[int, int]] = []
    for place in sorted(set(_PLACES), key=lambda item: (-len(item), item)):
        for match in re.finditer(rf"(?<![\w']){re.escape(place.casefold())}(?![\w'])", folded):
            span = (match.start(), match.end())
            if any(start < span[1] and span[0] < end for start, end in taken):
                continue
            taken.append(span)
            found.append((span[0], -len(place), place))
    return list(dict.fromkeys(place for _start, _length, place in sorted(found)))


__all__ = [
    "DEFAULT_MAX_QUERIES",
    "CoverKeywords",
    "clean_cover_text",
    "cover_keywords",
    "significant_words",
    "themes_of",
]
