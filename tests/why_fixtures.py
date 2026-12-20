"""Engine sentences shaped like real ones, with invented names (0.8.25, part W).

Each entry copies the structure of a real ``identification_candidates.query_summary`` from a
sample of the Review queue (every provider kind, the longest and typical texts),
with the songs, acts, albums and paths replaced by invented ones. The tests map each one to a
structured why and check that nothing is left unrecognised and nothing a person reads carries a
rule code, a bare version or an internal identifier.
"""

from __future__ import annotations

from dataclasses import dataclass

POLICIES = (
    "corroborating-catalog policy v1. performer-priority policy v1. precision-guards policy v1. "
    "later-album guards policy v1. earlier-album guards policy v1. standard-edition bonus policy "
    "v1. album-before-single policy v1. hits-collection policy v1. same-year album policy v1. "
    "official first-release policy v1. tagged live-album policy v1. album-choice policy v1. "
    "release-rules policy v1. accuracy-engine policy v1."
)
RESEARCH = (
    "Deep Research used {cue}, MusicBrainz indexed search, canonical recording data, "
    "local-versus-reference duration, and original-release chronology (original-album "
    "verification v18)"
)


@dataclass(frozen=True, slots=True)
class Sample:
    """One engine sentence and the candidate around it."""

    key: str
    kind: str
    provider: str
    title: str
    artist: str
    album: str
    confidence: float
    summary: str
    date: str | None = "1991-09"


SAMPLES: tuple[Sample, ...] = (
    Sample(
        "research-longest",
        "deep_research",
        "musicbrainz-deep-research",
        "Afterglow",
        "Neon Atlas",
        "Copper Sky",
        0.7,
        RESEARCH.format(cue="earliest-release resolver")
        + ", canonical primary Album release context, plus independent structured catalog "
        "evidence; MusicBrainz's date looks wrong; the best reasonable date of the other evidence "
        "(ruling df) v1; original date reduced to corroborated precision v1; exact original-era "
        "catalog album track verified v1; exact original-era catalog album version verified v1; "
        "identity from the edit's own recording v1; earliest qualifying release across the song's "
        "matching recordings v1; identity from the fingerprint and tags over a conflicting file "
        "name v1; the decision of approved fingerprint twins leads: no compilation decides, the "
        "first artist album wins v1; embedded tagger identity conflicts with the file and folder "
        "names v1. Human review remains required. " + POLICIES,
    ),
    Sample(
        "research-fingerprint",
        "deep_research",
        "musicbrainz-deep-research",
        "Harbour Lights",
        "The Copper Foxes",
        "Back Roads",
        0.97,
        RESEARCH.format(cue="AcoustID fingerprint recording lead")
        + ", canonical primary Album release context, plus independent structured catalog "
        "evidence; fuller release date from a source no other source contradicts v1; exact "
        "original-era catalog album track verified v1; exact original-era catalog album version "
        "verified v1; identity from the edit's own recording v1. Human review remains required. "
        + POLICIES,
    ),
    Sample(
        "research-filename",
        "deep_research",
        "musicbrainz-deep-research",
        "Estuary",
        "Glass Owls",
        "Tidewater",
        0.95,
        RESEARCH.format(cue="filename")
        + ", canonical primary Album release context, plus independent structured catalog "
        "evidence; exact original-era catalog album track verified v1; exact original-era "
        "catalog album version verified v1. Human review remains required. " + POLICIES,
    ),
    # 0.8.24 (part F): a video edit the fingerprint confirms, on its parent album.
    Sample(
        "research-fingerprint-edit",
        "deep_research",
        "musicbrainz-deep-research",
        "Drive Slow",
        "Night Train",
        "Coastline 37",
        0.95,
        RESEARCH.format(cue="AcoustID fingerprint recording lead")
        + ", canonical primary Album release context, plus independent structured catalog "
        "evidence; exact original-era catalog album track verified v1; identity from the edit's "
        "own recording v1; fingerprint-confirmed edit on its parent album v1 (AcoustID "
        "fingerprint recording lead). Human review remains required. " + POLICIES,
    ),
    Sample(
        "research-old-engine",
        "deep_research",
        "musicbrainz-deep-research",
        "Lantern",
        "Glass Owls",
        "Tidewater",
        0.9,
        RESEARCH.format(cue="current tags").replace("v18", "v13")
        + ", plus independent structured catalog original-album proof. Human review remains "
        "required. catalog-chronology policy v1.",
    ),
    Sample(
        "research-soundtrack",
        "deep_research",
        "musicbrainz-deep-research",
        "Main Title",
        "Ana Ruiz",
        "Night Harbour (Original Soundtrack)",
        0.9,
        "Deep Research found no artist album carrying this recording; its earliest official "
        'release is the soundtrack "Night Harbour (Original Soundtrack)" (1984-05-02), taken as '
        'the original album with album artist "Various Artists", credited to others than the '
        "song's artist (Leo Marsh & Ida Fry), one name or several (original-album verification "
        "v18); original-album verification v18; original release is a soundtrack or compilation "
        "v1; soundtrack credit may name one act or several v1. Human review remains required.",
        date="1984-05-02",
    ),
    Sample(
        "fingerprint-match",
        "fingerprint_match",
        "acoustid+musicbrainz",
        "High Plains",
        "Maddie Rowe",
        "Open Country",
        0.99,
        "Chromaprint matched an AcoustID recording; MusicBrainz supplied recording and release "
        "context. Human review remains required.",
    ),
    Sample(
        "catalog-listen",
        "catalog_original_album",
        "catalog-original-album",
        "Velvet Road",
        "Cal Brennan",
        "Radio Sessions",
        0.56,
        "Deep Research completed original-album verification v18; original album from catalogs "
        "only v1: no MusicBrainz recording matched, and Discogs name the album with an agreeing "
        "track length; Discogs master tracklist confirms the song and length v1: the album's "
        "Discogs master lists the song on its own tracklist within 3 s of the file. Human Review "
        "is mandatory; nothing is auto-applied; identity_conflict_fingerprint: the AcoustID top "
        "match names another act's recording than the tags; hold for a listen v1.",
    ),
    Sample(
        "catalog-duration",
        "catalog_original_album",
        "catalog-original-album",
        "Love Again",
        "Pierre Lune",
        "Mirrors",
        0.56,
        "Deep Research completed original-album verification v18; original album from catalogs "
        "only v1: no MusicBrainz recording matched, and Apple Music catalog name the album with "
        "an agreeing track length. Human Review is mandatory; nothing is auto-applied; "
        "duration_mismatch: the decoded audio runs far longer than the file header; damaged or "
        "concatenated, hold for a listen v1.",
    ),
    Sample(
        "filename-only",
        "filename_fallback",
        "Filename only · Deep Research fallback",
        "Anything",
        "Jay Monroe",
        "City Lights",
        0.48,
        "Deep Research completed original-album verification v18 and bounded recording searches "
        "did not establish an identity agreeing with the explicit filename. The proposed artist "
        "and title are a last-resort filename assumption; original-album fields come from "
        "structured web research. Human Review is mandatory; nothing is auto-applied.",
    ),
    Sample(
        "filename-duration",
        "filename_duration_fallback",
        "Filename + duration · Deep Research fallback",
        "Something I Should Say",
        "Paper Kites",
        "Paper Kites",
        0.66,
        "Deep Research completed original-album verification v18 and bounded recording searches "
        "did not establish an identity agreeing with the explicit filename. The proposed artist "
        "and title are a last-resort filename assumption corroborated by reference duration; "
        "original-album fields come from structured web research. Human Review is mandatory; "
        "nothing is auto-applied; the decision of approved fingerprint twins leads: no "
        "compilation decides, the first artist album wins v1.",
    ),
    Sample(
        "filename-old-engine",
        "filename_duration_fallback",
        "Filename + duration · Deep Research fallback",
        "Old Song",
        "Paper Kites",
        "Paper Kites",
        0.66,
        "Deep Research completed original-album verification v4 and exhausted bounded recording "
        "searches and enrichment. The proposed artist and title are a last-resort filename "
        "assumption corroborated by reference duration. Human Review is mandatory; nothing is "
        "auto-applied.",
    ),
    Sample(
        "library-twin",
        "library_twin",
        "library-twin",
        "Never Let Go",
        "Steel Harbor",
        "Never Let Go",
        0.85,
        "The decision of approved copies with the file's fingerprint (\"D:\\Music\\Backups\\Film "
        'Songs\\Moonfall [Original Soundtrack]\\Steel Harbor - Never Let Go.mp3"), under the '
        "contradictions audit's authority; the decision of approved fingerprint twins leads: no "
        "compilation decides, the first artist album wins v1. Human review remains required.",
    ),
    Sample(
        "library-copy",
        "library_copy",
        "library-copy",
        "Spin Around",
        "Bright Static",
        "Youthful",
        0.8,
        "The file's fingerprint matches the approved library copy "
        '"D:\\Music\\Main Library\\Various '
        'Artists\\Dance Nights\\Bright Static - Spin Around.mp3"; its written values are proposed '
        "as they stand; the file's fingerprint matches an approved library copy of this act v1; "
        "approved library copy's values proposed without research's corroboration; Review "
        "confirms v1; the decision of approved fingerprint twins leads: no compilation decides, "
        "the first artist album wins v1; identity_conflict_fingerprint: the AcoustID top match "
        "names another act's recording than the tags; hold for a listen v1. Human review remains "
        "required.",
    ),
    Sample(
        "discogs-proof",
        "discogs_release_proof",
        "discogs-release-proof",
        "When I Find You",
        "Arlo Stidwell",
        "When I Find You / Please Stay",
        0.72,
        "Deep Research completed original-album verification v18; original single proven by "
        "Discogs release data v1; original single release; no album carries the song v1; "
        'Discogs-only release proposal; Review confirms it v1: Discogs 78 "When I Find You / '
        'Please Stay" by Arlo Stidwell (1956) on Abbott Record Co. 140 US (master 1555), side A; '
        "MusicBrainz has no release of the song as early. Human Review is mandatory; nothing is "
        "auto-applied; a stereo copy of a song first released before stereo: a re-recording; "
        "Review decides v1.",
        date="1956",
    ),
    Sample(
        "independent-album",
        "independent_original_album",
        "independent-original-album",
        "Northern Line",
        "Cold Harbour",
        "Northern Line",
        0.6,
        "Deep Research verified independent studio album proof v1 (original-album verification "
        "v18): exact filename artist/title and duration, Wikidata originating studio album, Apple "
        "collection identity and agreeing chronology. Human review remains required.",
    ),
    Sample(
        "written-twin",
        "written_twin",
        "written-twin",
        "Layla Rose",
        "Eric Stone",
        "Layla Rose",
        1.0,
        'Byte-identical to "D:\\Music\\Backups\\Player\\F15\\Eric Stone - Layla Rose.mp3", whose '
        "reviewed metadata was written on 2026-10-05 (approved in Review); this proposal is the "
        "values written to it. written-twin v1.",
    ),
    Sample(
        "manual-frames",
        "manual_values",
        "manual-values",
        "At The Tone",
        "Jon Smyth",
        "The Long Way Home",
        1.0,
        "Reviewer-supplied values approved manually (title, artist, album, album_artist, date). "
        "Evidence: (cl) frames: rewrite the file's own values so only the album frames change "
        "(album_artist_sort, compilation, original_date: original-date frames to the album date, "
        "the compilation flag and a Various Artists album-artist sort cleared; "
        "library.stale_frames.rewrite).",
    ),
    Sample(
        "manual-bootleg",
        "manual_values",
        "manual-values",
        "Pappy Check",
        "The Trio",
        "2003-02-14 The Fillmore, Denver, CO",
        1.0,
        "Reviewer-supplied values approved manually (title, artist, album, album_artist, date, "
        "genre, track_number, track_total, disc_number, disc_total). Evidence: untagged bootleg "
        "tagged from its show folder (bootleg rule: date/venue from the folder and info files, "
        "genre Live Performance).",
        date="2003-02-14",
    ),
)
SAMPLES_BY_KEY = {sample.key: sample for sample in SAMPLES}
