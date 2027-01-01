"""Deterministic, explainable MusicBrainz release-context policies."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Literal

from beatneat.domain.identification import WRITTEN_TWIN_PROVIDER
from beatneat.providers.musicbrainz import MusicBrainzRelease

OriginalAlbumPolicy = Literal["earliest_album", "earliest_release", "prefer_user_edition"]
ORIGINAL_ALBUM_VERIFICATION_MARKER = "original-album verification v18"
# Capability stamp, not proof that a catalog was available or a release is original.
CORROBORATING_CATALOG_POLICY_MARKER = "corroborating-catalog policy v1"
PERFORMER_PRIORITY_POLICY_MARKER = "performer-priority policy v1"
# Capability stamp (v0.7.4): research ran with the v0.7.2 precision guards (original-tracklist
# absence, reissue-series editions, original-single leads). Proposals without it predate
# those guards; they are refreshed once and are never automatic.
PRECISION_GUARDS_POLICY_MARKER = "precision-guards policy v1"
# Evidence-tier markers (emitted by Deep Research, read by the Full Auto gate).
# Positive: an exact store album track with matching length on an original-year collection.
EXACT_CATALOG_VERSION_MARKER = "exact original-era catalog album version verified v1"
# Moderate: a structured catalog dates the same album earlier, less than a year later, or in a
# different year than its classified MusicBrainz release group.
CATALOG_DATE_CONFLICT_MARKER = "catalog original-date conflict v1"
# Informational (0.7.19), only beside a date conflict: a catalog naming the same album confirms
# the proposal's original year and no catalog dates the album earlier. Full Auto may then write
# that year with an album change; without it an album change with a disputed date is held.
CATALOG_YEAR_CORROBORATED_MARKER = "original year corroborated despite a date conflict v1"
# Informational (v0.7.8): catalogs disagreed with MusicBrainz, but two or more independent catalogs
# agree on one year within two years of it, so that year is written (A Boy Named Goo 1995).
CATALOG_DATE_CONSENSUS_MARKER = "original year from agreeing catalogs v1"
# Moderate (v0.7.8): only some first-year editions of the album carry the song, so it may be a
# regional or format bonus track rather than an original album track (Prong "Corpus Delecti").
# 0.7.24 (resolver 23): only when the album's standard edition lacks the song, meaning its
# earliest official release or most of its first-year editions with the album's tracklist, not a
# video, translated, partial or differently titled listing (``_is_bonus_edition_track``).
BONUS_EDITION_TRACK_MARKER = "song is a bonus track on some first-year editions v1"
# Moderate (v0.7.8): the proposal is a different recording ten or more years after the same
# artist's earliest release of the song, so it is probably a later remake (Dick Haymes 1955).
LATER_REMAKE_MARKER = "proposal is a much later remake of the song v1"
# Informational (v0.7.8, library policy): the song debuted on a soundtrack; its first
# artist album is still the proposal (an album more than five years later needs catalog proof).
SOUNDTRACK_DEBUT_MARKER = "song debuted on a soundtrack before this artist album v1"
# Moderate (v0.7.8, library policy): no artist album carries the song, so its original
# soundtrack or compilation is the album, with that release's own album artist.
VA_ORIGINAL_MARKER = "original release is a soundtrack or compilation v1"
VARIOUS_ARTISTS = "Various Artists"
# A review-only album proposal built from catalogs alone when MusicBrainz knows no recording
# (0.7.8). Full Auto never applies it: the provider carries no MusicBrainz recording.
CATALOG_ONLY_PROVIDER = "catalog-original-album"
CATALOG_ONLY_MARKER = "original album from catalogs only v1"
# Informational: the proposed album's Discogs master (an album master of the same artist)
# lists the song on its own main-release tracklist with a length within 3 s of the file. It is
# shown to reviewers only; a catalog-only proposal stays review-only (no MusicBrainz recording).
DISCOGS_TRACKLIST_CORROBORATION_MARKER = "Discogs master tracklist confirms the song and length v1"
# v0.7.9: the file comes from a live album while the proposal is a studio release (a version
# mismatch), and an edit identified through its own shorter recording (parent-album policy).
LIVE_SOURCE_MARKER = "file comes from a live album; proposal is a studio release v1"
EDIT_IDENTITY_MARKER = "identity from the edit's own recording v1"
ALBUM_VERSION_LEAD_SOURCE = "album-version recording lead"
SOUNDTRACK_BEFORE_SINGLE_MARKER = (
    "a soundtrack or compilation released the song before its single v1"
)
# v0.7.10: the file comes from a remix album (MusicBrainz type Remix or DJ-mix, or a title such
# as "Greatest Mixes") and outlasts the proposed recording: an extended mix, not an edit.
REMIX_SOURCE_MARKER = "file comes from a remix album and outlasts the proposal v1"
# Reason prefix of a Full Auto "correct as is" decision (v0.7.8): the file's own album folder
# names the album and its artist consistently; the track leaves the manual queue and is not
# researched again until its file changes.
VERIFIED_AS_IS_REASON = "Verified correct as is"
# 0.7.17: Full Auto keeps the current tags of a live or remix source whose research proposed
# the studio/album recording; the track leaves Review with this reason.
SOURCE_VERSION_KEPT_REASON = "Kept current: live or remix source"
# Moderate: the only MusicBrainz edition tying the recording to the album is undated and no
# catalog dates the album, so nothing shows the recording was on the album's first edition.
UNDATED_EDITION_MARKER = "original edition date unverified v1"
# Informational: the proposed album is dated more than a year after the file's own tagged
# release (usually its compilation), so it ranks below alternatives; Full Auto refuses it.
POSTDATES_SOURCE_MARKER = "proposed album postdates the file's own release v1"
# Moderate (legacy, v0.6.70 research): a month/day original date no catalog corroborated.
UNCORROBORATED_DATE_PRECISION_MARKER = "original date precision uncorroborated v1"
# Informational (v0.6.72+): the written date was reduced to the precision catalogs support.
DATE_PRECISION_REDUCED_MARKER = "original date reduced to corroborated precision v1"
# Positive (song level): an exact store album track on an original-year collection.
EXACT_CATALOG_TRACK_MARKER = "exact original-era catalog album track verified v1"
# Moderate: the recording was released on a compilation/soundtrack/tribute a year or more
# before the proposed artist album, so that album may be a later home for it.
EARLIER_COMPILATION_DEBUT_MARKER = "recording debuted on an earlier compilation v1"
# Library policy: a radio/single edit takes its song's original (parent) album
# and date once the song itself is proven on that album; "exact_version" would hold edits.
EDIT_ALBUM_POLICY: Literal["parent_album", "exact_version"] = "parent_album"
# Library policy: a song first released as a single takes the artist album that later
# collected it, however much later; a song no album ever carried takes the single itself as its
# album, with the single's release date. "original_single" restores the old 5-year cap.
SINGLE_LATER_ALBUM_POLICY: Literal["later_album", "original_single"] = "later_album"
# The proposal is the song's single because no artist album carries the song.
ORIGINAL_SINGLE_MARKER = "original single release; no album carries the song v1"
# Informational: the proposed album collected this recording's earlier single (> 1 year later).
SINGLE_LATER_ALBUM_MARKER = "single later collected on its original album v1"
# Moderate: that album came more than five years after the single (a mislabeled compilation is
# possible), unless a catalog places the song on the album in its original year.
SINGLE_MUCH_LATER_ALBUM_MARKER = "single collected on a much later album v1"
# The recording is linked only to a later reissue of the album, but a catalog places the song on
# the album in its original year (Wikidata originating statement or plain original-year store
# collection), so the reissue link does not reject the original album.
LATE_EDITION_CATALOG_PROOF_MARKER = "song proven on the original album by a catalog v1"
# Moderate: the file comes from a compilation/soundtrack dated before the proposed album and the
# recording had no single by then, so the song may have debuted on that compilation (Wilson
# Phillips "Daniel" on the 1991 tribute Two Rooms, then Shadows and Light in 1992).
SOURCE_COMPILATION_DEBUT_MARKER = "song may have debuted on the file's own compilation v1"
# Moderate: the file's fingerprint names agreeing recordings, but the proposal comes from another
# recording (a same-length re-recording, e.g. Gene Autry's 1957 remakes of his 1940s hits).
FINGERPRINT_DISAGREES_MARKER = "proposal is not a recording the fingerprint names v1"
# Moderate: the file matches the album only by an exact track title of a different length (an
# edit under the parent-album policy), but its own recording was not released within a year of
# the album, so it may be a separate performance (Jesse Fuller re-recorded his songs for years).
EDIT_ERA_UNPROVEN_MARKER = "edit not released in the album's era v1"
# Research cue source for recordings named by the file's AcoustID fingerprint.
FINGERPRINT_LEAD_SOURCE = "AcoustID fingerprint recording lead"
# Informational (v0.7.2): the catalog-named album's own original-era editions list the song.
ORIGINAL_TRACKLIST_PROVEN_MARKER = "original album tracklist lists the song v1"
# Moderate (v0.7.2): the proposed edition is titled as a reissue series ("Blues Masters, Volume
# 10") inside a differently titled group, so its date can be a posthumous reissue's (Otis Spann,
# 1990 CD; the 1960s original LP is not catalogued).
REISSUE_SERIES_EDITION_MARKER = "edition is a reissue-series volume v1"
# Moderate (v0.7.4): a catalog-only album dated years before every studio album MusicBrainz
# lists the recording on (Marc Cohn "Turn On Your Radio": Apple's "Walking in Memphis"
# collection dated 1991; the recording starts on Burning the Daze, 1998).
CATALOG_ALBUM_PREDATES_RECORDING_MARKER = "catalog album predates the recording's studio albums v1"
# Research cue source for a recording reached through its original single's own tracklist.
SINGLE_TRACKLIST_LEAD_SOURCE = "original single tracklist recording lead"
# Capability stamp (0.7.22): research ran with the later-album guards below. A reused proposal
# needs it to stand in for a file's research without asking the providers again.
LATER_ALBUM_GUARDS_POLICY_MARKER = "later-album guards policy v1"
# Moderate (0.7.22): the proposed album came out MATERIALLY_EARLIER_ORIGINAL_YEARS or more after
# the song's first release and carries the song only on a later disc or as a bonus track of its
# edition (Earth, Wind & Fire "Boogie Wonderland" on disc 2 of the 2013 deluxe "Now, Then &
# Forever"; its album is I Am, 1979). It ranks below an earlier album of the song.
LATER_ALBUM_BONUS_TRACK_MARKER = "song is only a bonus or later-disc track of a much later album v1"
# Informational (0.7.22): a reused proposal's date was a later edition's; MusicBrainz dates the
# same album earlier, and that original date is written (Carla Thomas "Gee Whiz").
RETAINED_ORIGINAL_DATE_MARKER = "reused album dated from its original release v1"
# Full Auto reason (0.7.23): research names the file's own album as the act's original album with
# its original release date, earlier than the file's reissue or remaster date (Thin Lizzy
# "Jailbreak" tagged 1990, released 1976). The identity-only route keeps the album, cover, genre,
# producer and publisher and writes that date. Reported as the Full Auto item's ``date_reason``.
SAME_ALBUM_ORIGINAL_DATE_REASON = "same album dated from its original release"
# 0.7.22: an original album or single this many years before a proposed album is materially
# earlier; a reused proposal that late is not kept ahead of fresh research.
MATERIALLY_EARLIER_ORIGINAL_YEARS = 8
# Capability stamp (0.7.23): research ran with the earlier-album guards below. A copy's proposal
# needs it to stand in for a file's research without asking the providers again.
EARLIER_ALBUM_GUARDS_POLICY_MARKER = "earlier-album guards policy v1"
# Moderate (0.7.23): an earlier studio album of the same act carries the same song, as another
# MusicBrainz recording or the same one, so this later album is not the song's original album.
# When that album's track has the file's length it ranks first (The 5th Dimension "Medley:
# Aquarius / Let the Sunshine In" on The Age of Aquarius, 1969); otherwise, an edit's album
# version for example, this album is only held.
EARLIER_ALBUM_SAME_SONG_MARKER = "the act's earlier album carries the same song v1"
# Moderate (0.7.23): the album came MATERIALLY_EARLIER_ORIGINAL_YEARS or more after the act's
# song-titled single, an earlier album of the song or the recording's first release: an LP that
# collected old singles (Kay Starr "Wheel of Fortune", a 1952 single, on the 1964 LP "The Fabulous
# Favorites"; Stan Kenton "And Her Tears Flowed Like Wine", 1944, on "Stan Kenton Classics", 1952).
# Unlike SINGLE_MUCH_LATER_ALBUM_MARKER, no catalog proof of the album's tracklist lifts it.
MATERIALLY_LATER_ALBUM_MARKER = "album is materially later than the song's first release v1"
# Moderate (0.7.23): MusicBrainz links the recording to a track of this release whose own title
# names another song, so the release does not carry the song (Nick Gilder "Hot Child in the City"
# linked to track 2 of "Rock America", 1980, titled "I've Got Your Number"). It ranks below any
# other album of the song.
TRACKLIST_TITLE_MISMATCH_MARKER = "release tracklist gives the recording another song's title v1"
# Capability stamp (0.7.24): research decided BONUS_EDITION_TRACK_MARKER by the album's standard
# edition. A proposal marked before it is researched once more
# (``standard_edition_bonus_may_change``).
STANDARD_EDITION_BONUS_POLICY_MARKER = "standard-edition bonus policy v1"
# Moderate (0.7.25): MusicBrainz dates the album ALBUM_BEFORE_SINGLE_YEARS to
# ALBUM_BEFORE_SINGLE_MAXIMUM_YEARS before the act's own single of the song, and nothing
# corroborates that date: the album's release is the recording's earliest release and the only
# release of its group that carries the recording. It is a later collection with a wrong date, or
# a reissue whose group date predates the song, not the song's original album (The Chordettes
# "Lollipop", a 1958 single, on "The Little Adventures of The Chordettes", a 55-track digital
# collection MusicBrainz dates 1950-03-10; Otis Redding "(Sittin' on) The Dock of the Bay", 1968,
# on "Pain in My Heart", 1964). It ranks below any other album of the song and no longer counts
# as the song's first release or earlier album.
ALBUM_PREDATES_SINGLE_MARKER = "album dated years before the song's own single v1"
# 0.7.25: the album is this many years or more before the act's single. In a measured cache
# (about 100,000 recordings) an album's own later single follows its only linked release by one
# to three years (Eminem "The Real Slim Shady", Technotronic "Move This"); at four to twelve
# years the releases left are mis-dated collections and mislinked editions.
ALBUM_BEFORE_SINGLE_YEARS = 4
# 0.7.25: ... and at most this many. A single more than twelve years after the album reissues an
# old hit and says nothing about the album's date (Lorraine Ellison "Stay With Me", 1966 LP, 1989
# single; Cream "White Room", 1968, 1989; The Doobie Brothers "Listen to the Music", 1972, 1989;
# Bill Anderson "Still", 1963, 1983). The cases the guard is for were 4 to 10 years in a
# measured library.
ALBUM_BEFORE_SINGLE_MAXIMUM_YEARS = 12
# Capability stamp (0.7.25): research ran with the album-before-single guard. A proposal saved
# before it that the guard can change is researched once more (``album_before_single_may_change``).
ALBUM_BEFORE_SINGLE_POLICY_MARKER = "album-before-single policy v1"
# Moderate (0.7.26): the album's standard tracklist is mostly recordings the act released years
# before it (on singles or earlier releases), or spans recordings of many different years: a hits
# or career collection, although MusicBrainz types it Album without the Compilation type (Fats
# Domino "Fats Domino Swings", 1959, Imperial LP 9062 "12,000,000 Records": his 1950-1957 singles;
# Tito Puente "Oye como va", 1994: recordings first released 1956-1992; Bon Jovi "Cross Road",
# 1994). It is not the song's original album: no route writes it, and it ranks below an earlier
# release of the song (the single when that is the original).
HITS_COLLECTION_MARKER = "album collects the act's earlier recordings v1"
# 0.7.26: a track counts as released earlier when its recording's first release, or the act's
# own single titled for it, came this many years or more before the album. An LP that gathers
# the act's singles of the year before is a normal album (the early-1960s LPs).
HITS_COLLECTION_EARLIER_YEARS = 2
# 0.7.26: the rule reads a standard tracklist of at least this many tracks (no single or EP).
HITS_COLLECTION_MINIMUM_TRACKS = 6
# 0.7.26: a tracklist "spans many years" when at least a third of its tracks are earlier, from at
# least this many different years, the oldest MATERIALLY_EARLIER_ORIGINAL_YEARS or more before
# the album (Tito Puente: 1956, 1958, 1962 and 1992 recordings on a 1994 album).
HITS_COLLECTION_DISTINCT_YEARS = 3
# Capability stamp (0.7.26): research ran with the hits-collection rule. A proposal saved before
# it that the rule can change is researched once more (``hits_collection_may_change``).
HITS_COLLECTION_POLICY_MARKER = "hits-collection policy v1"
# Moderate (0.7.31): the album is a part of the act's album of the same year, issued on its own
# under that album's title plus a subtitle or a disc number, and the album itself carries the
# song (Cream "Politician" on "Wheels of Fire: In the Studio", 1968, one of the two LPs of the
# double album "Wheels of Fire", 1968-06-14, also issued apart, like "Wheels of Fire: Live at the
# Fillmore"). The album is the song's original album: the part ranks below its proposal, and no
# route writes the part.
ALBUM_PART_MARKER = "album is a part of the act's same-year album v1"
# Research cue source (0.7.31) for the recording of the song on such a parent album, opened when
# only the part was found.
ALBUM_PART_PARENT_LEAD_SOURCE = "same-year parent album recording lead"
# Capability stamp (0.7.31): research compared album dates at the precision both share (a
# year-only "2003" is not earlier than "2003-04-15") and preferred a part's same-year parent
# album. A proposal saved before it that either rule can change is researched once more
# (``same_year_albums_may_change``).
SAME_YEAR_ALBUM_POLICY_MARKER = "same-year album policy v1"
# Informational (0.7.32): MusicBrainz dates the release group by a release that is not official
# (a promotional sampler, a bootleg, a pseudo-release), so the original date is the group's
# earliest official release instead (Ne-Yo "In My Own Words": "2005" from the promotional "Album
# Sampler" fdaae815; every official edition is 2006-02-27 or later).
OFFICIAL_FIRST_RELEASE_MARKER = "original date from the album's earliest official release v1"
# Research cue source (0.7.32) for another MusicBrainz recording of the song by the same act,
# with the same title and a length within SIBLING_RECORDING_MAXIMUM_MS of the recording research
# opened (Dwight Twilley Band "I'm on Fire": aff79ca0, 198.0 s, only on the 1993 outtakes album;
# e669499e, 197.96 s, on "Sincerely", 1976).
SIBLING_RECORDING_LEAD_SOURCE = "same-length sibling recording lead"
SIBLING_RECORDING_MAXIMUM_MS = 2000
# Capability stamp (0.7.32): research dated albums by their earliest official release and opened
# the song's same-length sibling recordings. A proposal saved before it whose original date is
# earlier than its own edition's is researched once more (``official_first_release_may_change``).
OFFICIAL_FIRST_RELEASE_POLICY_MARKER = "official first-release policy v1"
# Capability stamp (0.7.33): research asked whether the file's own album is a live release of its
# act when no opened recording carries it (one cached album search), and marked a proposal of
# another album LIVE_SOURCE_MARKER unless the fingerprint names its recording (The Band "It Makes
# No Difference" from "The Last Waltz"). A proposal saved before it that the check can change is
# researched once more (``tagged_live_album_may_change``).
TAGGED_LIVE_ALBUM_POLICY_MARKER = "tagged live-album policy v1"
# Release confidence for a single-only original: enough for Review, below any artist album.
SINGLE_ONLY_RELEASE_CONFIDENCE = 0.45
MUCH_LATER_ALBUM_YEARS = 5
# ---- the album-choice rules (0.7.73) ------------------------------------------------------------
# The rules for how a track's album is chosen, each the default of a setting
# (``AlbumChoicePolicy``; docs/album-choice-rules.md).
# Capability stamp (0.7.73): research ran with the album-choice rules below. A proposal saved
# before it that the rules can change is researched once more (``album_choice_rules_may_change``).
ALBUM_CHOICE_POLICY_MARKER = "album-choice policy v1"
# Informational (ruling e): a soundtrack album credited to the one artist who performs
# the song counts as that artist's album (Aimee Mann "Magnolia", 1999).
ARTIST_SOUNDTRACK_MARKER = "soundtrack credited to the artist counts as the artist's album v1"
# Moderate (ruling i): MusicBrainz credits the soundtrack to the song's artist on some
# releases and to Various Artists on others; it counts as that artist's album for the artist's
# songs (The Bodyguard -> Whitney Houston), and Review confirms it.
MIXED_CREDIT_SOUNDTRACK_MARKER = (
    "soundtrack credited to the artist and to Various Artists counts as the artist's album v1"
)
# Informational (ruling g): an album credited to the artist issued decades after the
# song's original soundtrack (an archival score: Harold Faltermeyer's 2024 "Top Gun") does not
# replace that soundtrack; it is on the soundtrack proposal that was kept.
ARCHIVAL_SCORE_MARKER = "a much later score album does not replace the original soundtrack v1"
# Moderate (0.7.73): the soundtrack's artist credit names the song's artist and more, and the
# saved MusicBrainz data cannot tell one act ("Prince and The Revolution") from several names
# ("Ryuichi Sakamoto, David Byrne & Cong Su"), so its album artist is the credit as before.
SOUNDTRACK_CREDIT_UNVERIFIED_MARKER = "soundtrack credit may name one act or several v1"
# Informational (ruling d): the act's own single titled for the song came out before
# the soundtrack that carries it (even by days) and no album carries the song, so the single is
# the album (Taylor Swift "Crazier", before "Hannah Montana: The Movie").
LEAD_SINGLE_BEFORE_SOUNDTRACK_MARKER = "the act's single came out before the soundtrack v1"
# Moderate (ruling d, ``album_choice_b_side_before_soundtrack``): the act first released the
# song on a single or EP titled for another song (a B-side) before a soundtrack carried it, and
# no album carries it, so that single is the album (Weezer "Susanne" on "Buddy Holly", before
# "Mallrats").
B_SIDE_SINGLE_MARKER = "song is another side of the act's single, released before the soundtrack v1"
# Moderate (0.7.73): the act's single and the soundtrack that carries the song have the same date
# at the precision both share, so neither is provably first.
SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER = (
    "the single and the soundtrack cannot be ordered by date v1"
)
# Moderate (ruling b): the album is the duet's other singer's; the song takes the
# credited primary artist's first album (Peabo Bryson & Regina Belle "A Whole New World" on
# Regina Belle's "Passion", below Peabo Bryson's "Through the Fire").
DUET_PARTNER_ALBUM_MARKER = "album of the duet's other singer, not the credited primary artist v1"
# Moderate (ruling c): a brand-new song first released on the act's own hits
# collection takes that collection (Ronnie Milsap "Smoky Mountain Rain" on "Greatest Hits", 1980).
HITS_COLLECTION_DEBUT_MARKER = "brand-new song first released on the act's own hits collection v1"
# Informational (ruling a): the act's album carries the song only as a bonus track of
# some editions, so it does not count and the original soundtrack or compilation is kept (Aaliyah
# "Try Again" on "Romeo Must Die").
BONUS_ONLY_ARTIST_ALBUM_MARKER = "the act's album carries the song only as a bonus track v1"
# Informational (0.7.73, ``album_choice_va_original_later_album=keep_va_original``): the original
# soundtrack or compilation is kept although an artist album carried the song later.
VA_ORIGINAL_KEPT_MARKER = "original soundtrack or compilation kept over a later artist album v1"
# ---- 0.7.77: rules (j)-(o) and the release rules (b)-(e) -----------------------------------------
# Capability stamp (0.7.77): research ran with the rulings and fixes below. A proposal saved before
# them that they can change is researched once more (``release_rules_may_change``).
RELEASE_RULES_POLICY_MARKER = "release-rules policy v1"
# Informational (ruling j): the act released the new song as its single shortly before its hits
# collection carried it, and no regular album carries it, so the single is the album (Paul Simon
# "Slip Slidin' Away", 1977-09, before "Greatest Hits, Etc.", 1977-11).
SINGLE_BEFORE_HITS_COLLECTION_MARKER = "the act's single came out before its hits collection v1"
# Moderate (ruling k): the recording (a new recording of the song) was first released on the act's
# own hits, re-recordings or box-set collection, which is taken as its album (Scorpions "I Can't
# Explain" on "Best of Rockers 'n' Ballads"; Nat King Cole's 1961 "The Christmas Song" on "The Nat
# King Cole Story"; Nick Drake "Black Eyed Dog" on "Fruit Tree"). Review confirms the recording.
COLLECTION_NEW_RECORDING_MARKER = "new recording first released on the act's collection v1"
# Informational (ruling l): a film soundtrack credited to one composer or one music-director act
# takes that credit as album artist (James and the Giant Peach -> Randy Newman).
FILM_COMPOSER_SOUNDTRACK_MARKER = "film soundtrack credited to one composer v1"
# Informational (rulings f and l): a stage cast album keeps album artist Various Artists, also
# when MusicBrainz credits its recordings to the composer (Les Miserables, South Pacific).
STAGE_CAST_ALBUM_MARKER = "stage cast album credited to its composer v1"
# Moderate (ruling l): the soundtrack's credit names one composer, and nothing tells a film's
# soundtrack from a stage show's cast album; Review confirms its album artist.
SOUNDTRACK_STAGE_UNVERIFIED_MARKER = "soundtrack may be a film's or a stage show's v1"
# Informational (ruling m): a label compilation MusicBrainz credits to one artist is that artist's
# album for his own songs (Eminem Presents: The Re-Up -> Eminem).
ARTIST_CREDITED_COMPILATION_MARKER = (
    "compilation credited to the artist counts as the artist's album v1"
)
# Informational (ruling n): the single shares its title with one of the act's albums, so it is
# tagged "<title> (single)" (Green Day's "Warning" single -> "Warning (single)").
SINGLE_TITLE_CLASH_MARKER = "single titled like the act's album, tagged as the single v1"
SINGLE_TITLE_CLASH_SUFFIX = " (single)"
# Informational (ruling o): the act's EP titled for another song, released with or after the
# single, carries the song, so the EP is its album (The Honeydrippers "Sea of Love" ->
# "Volume One").
EP_LATER_ALBUM_MARKER = "the act's later EP counts as the single's album v1"
# Moderate (release rule c): the only albums research found for the song are later collections,
# remakes or bonus editions, which do not count, so the act's single is offered first.
ONLY_LATER_ALBUMS_MARKER = (
    "the song's only albums are later collections, remakes or bonus editions v1"
)
# Moderate (release rules b-d): this proposal leads because research's leading release was flagged
# as no original of the song and ranked below it; Review confirms the proposal that moved up.
FLAGGED_RELEASE_ALTERNATIVE_MARKER = "leads because a flagged release ranked below it v1"
# Moderate (release rule e): another act's recording of the song, which neither the file's tags or
# name nor its fingerprint name; it is offered only for Review, below the file's own act.
OTHER_ACT_RECORDING_MARKER = (
    "another act's recording of the song, not named by the file or its fingerprint v1"
)
OTHER_SONG_RECORDING_MARKER = "another song, not named by the file or its fingerprint v1"
# ---- 0.7.79 (part A): the accuracy engine (roadmap items 20-22) ---------------------------------
# Capability stamp: research ran the accuracy engine (resolver 31). A proposal saved before it
# that the engine can change is researched once more (``accuracy_engine_may_change``).
ACCURACY_ENGINE_POLICY_MARKER = "accuracy-engine policy v1"
# Moderate under ``album_choice_earliest_release_lead=review`` (informational under
# ``normal_gates``): the earliest release that qualifies under the album-choice rules across every
# recording of the file's own version (its fingerprint's recordings and the search's matching
# recordings) leads, ahead of research's first proposal (roadmap item 20).
EARLIEST_QUALIFYING_RELEASE_MARKER = (
    "earliest qualifying release across the song's matching recordings v1"
)
# Informational, the same choice under ``album_choice_earliest_release_lead=normal_gates``.
EARLIEST_QUALIFYING_RELEASE_NOTE = "moved up as the song's earliest qualifying release v1"
# Moderate (roadmap item 21): research's first proposal carried a release flag (a later, bonus,
# catalog-only, postdating ... release); the earliest clean release of the song leads instead.
NEGATIVE_MARKER_ROUTED_MARKER = "flagged proposal routed below the earliest clean release v1"
# Moderate (roadmap item 22): the proposal's recording is another version of the song (live,
# remix, re-recording, another take or length) than the recording the file's fingerprint and
# length name, so it ranks below the file's own version.
OTHER_VERSION_MARKER = "proposal is another version than the file's own recording v1"
# Moderate (roadmap item 22): the file's fingerprint and length name a recording its tags agree
# with while its file name names another song or act; the fingerprint and tags decide the
# identity, for Review.
FINGERPRINT_IDENTITY_MARKER = (
    "identity from the fingerprint and tags over a conflicting file name v1"
)
# ---- 0.7.84: rules (p)-(z) -----------------------------------------------------------------------
# Each is the default of a setting (``AlbumChoicePolicy``; docs/album-choice-rules.md).
# Research version 33 (``curation_rules_may_change``).
# Moderate (ruling p): the song's only original release is an edition of an album (a bonus,
# deluxe, special or later edition) or the act's own collection that added it, so that edition is
# the song's album, with its own title and date (The Lion King "The Morning Report", first on the
# 2003 Special Edition; Deftones "The Boy's Republic", a White Pony bonus track). Full Auto leaves
# it for Review: MusicBrainz may lack the single or B-side that came first (examples:
# Roxy Music "Virginia Plain", Radiohead "Talk Show Host").
EDITION_ONLY_RELEASE_MARKER = (
    "the song's only original release is the edition or collection that added it v1"
)
# Informational (ruling q): the act's single and the soundtrack that carries the song came out the
# same day; the single counts first (Ice-T "Colors", 1988-04-26).
SAME_DAY_SINGLE_FIRST_MARKER = "the act's single and the soundtrack came out the same day v1"
# Informational (ruling q, ``album_choice_same_day_single_soundtrack=soundtrack``): the soundtrack
# counts first.
SAME_DAY_SOUNDTRACK_FIRST_MARKER = (
    "the soundtrack and the act's single came out the same day; the soundtrack counts first v1"
)
# Informational (ruling r): the act's album carrying the single's own recording came
# ``album_choice_much_later_album_years`` or more after the single, so the single stays the album
# (Bobby Helms "Jingle Bell Rock": the 1957 Decca single, not the 1970 album).
SINGLE_KEPT_OVER_LATER_ALBUM_MARKER = (
    "single kept: the act's album carrying the recording came much later v1"
)
# Moderate (ruling s): the recording the file's singer is credited with was released by the band
# the singer belongs to; the band is credited and its release is the album (Corey Taylor "Bother"
# on Stone Sour's album; Van Morrison "Baby Please Don't Go" on Them's single). Review confirms
# the credit.
BAND_RELEASE_MARKER = "released by the singer's band; the band's release is the album v1"
# Research cue source (ruling s) for the band's recording of the song.
BAND_RECORDING_LEAD_SOURCE = "singer's band recording lead"
# Informational (ruling u): the duet's credited primary artist has no album carrying it, so the
# other singer's album is the song's album, with that singer as album artist (George Michael &
# Elton John "Don't Let the Sun Go Down on Me" on Elton John's "Duets").
DUET_SECOND_ARTIST_ALBUM_MARKER = (
    "the duet's primary artist has no album carrying it; the other singer's album v1"
)
# Moderate (ruling u, ``album_choice_duet_without_primary_album=review``): Review decides.
DUET_SECOND_ARTIST_REVIEW_MARKER = (
    "the duet's primary artist has no album carrying it; Review decides v1"
)
# Informational (ruling v): the file is a longer or unedited take of the song, first released later
# on another release; that release is its album, not the album of the shorter take (Marvin Gaye "I
# Heard It Through the Grapevine", 5:02, first on "The Big Chill", 1983).
LONGER_TAKE_MARKER = "a longer take of the song takes its own first release v1"
# Informational (ruling w): the remix was first released on the act's own hits collection, which
# is its album as for any new recording (ruling k).
COLLECTION_REMIX_MARKER = "remix first released on the act's collection v1"
# Informational (ruling x): a promotional release (MusicBrainz status Promotion, a Discogs "Promo"
# format) of the song came first; the first commercial release is the original.
PROMO_RELEASE_SKIPPED_MARKER = "a promotional release does not count as the first release v1"
# Informational (ruling y): a soundtrack credited to one singer and one composer, split between the
# singer's songs and the composer's score, takes the track's own act as album artist (The Electric
# Horseman: Willie Nelson for his songs, Dave Grusin for the score).
SPLIT_SOUNDTRACK_MARKER = "soundtrack split between a singer's songs and a composer's score v1"
# Informational (ruling z): the EP or budget LP only repackages recordings the act released
# earlier, so it is a compilation and not the song's album (Matt Monro's 1963 "From Russia with
# Love" EP; The Diamonds on the 1959 Wing LP "America's Famous Song Stylists").
REPACKAGE_COMPILATION_MARKER = (
    "EP or budget LP that repackages earlier releases counts as a compilation v1"
)
# ---- 0.7.90 (part A): rules (aa)-(an) ------------------------------------------------------------
# Each is the default of a setting (``AlbumChoicePolicy``; docs/album-choice-rules.md).
# Research version 35 (``curation_rules_0790_may_change``).
# Moderate (ruling aa): the act's debut LP, titled as a best-of collection and typed Compilation by
# MusicBrainz, is the act's album ("The Best of the Sir Douglas Quintet", 1965). Review confirms:
# MusicBrainz's Compilation type is set aside on the act's release history alone.
DEBUT_BEST_OF_ALBUM_MARKER = "the act's debut LP, titled as a best-of collection, is its album v1"
# Informational (ruling ab): the file name and the tags name different acts and no fingerprint
# decides; the file's length matched only this act's MusicBrainz recording of the title, so it
# leads ("The Race Is On": George Jones 2:05 against Jack Jones 2:31).
NAME_TAG_LENGTH_EVIDENCE_MARKER = (
    "the file's length chose between the acts its name and tags give v1"
)
# Moderate (ruling ab, ``album_choice_name_tag_artist_conflict=review``, or evidence that does not
# decide): both acts' recordings are offered and Review decides.
NAME_TAG_ARTIST_REVIEW_MARKER = "the file name and the tags name different acts; Review decides v1"
# Informational (ruling ac): the multi-artist credit is written in the release's order.
RELEASE_CREDIT_ORDER_MARKER = "credit written in the release's order of the artists v1"
# Informational (ruling ac, ``tag_order``): the credit keeps the order the file's tags give.
TAG_CREDIT_ORDER_MARKER = "credit written in the file's order of the artists v1"
# Informational (ruling ad): the file is written under another region's title of this album, which
# it keeps (a UK title against the original US one).
REGIONAL_TITLE_KEPT_MARKER = "album title kept: written under another region's title v1"
# Informational (ruling ae): the album takes the title most of its editions are issued under, not
# its original edition's.
BEST_KNOWN_TITLE_MARKER = "album titled as it is generally known and issued v1"
# Informational (ruling ae, ``original_title``): the original edition's title.
ORIGINAL_TITLE_MARKER = "album titled as its original edition v1"
# Informational (ruling ag): a charity ensemble's recording keeps album artist Various Artists.
CHARITY_ENSEMBLE_MARKER = "charity ensemble recording keeps album artist Various Artists v1"
# Moderate (ruling ah, extends ruling i): a soundtrack MusicBrainz credits only to Various Artists
# is its lead act's album for that act's songs (Buster: Phil Collins; La Bamba: Los Lobos).
VA_SOUNDTRACK_LEAD_ACT_MARKER = (
    "soundtrack credited to Various Artists counts as its lead act's album v1"
)
# Informational (ruling ai, extends ruling u): no earlier credited artist has an album carrying the
# song, so the next credited artist's album is its album ("Shake Ya Tailfeather": Murphy Lee's
# "Murphy's Law").
DUET_CREDITED_ARTIST_ALBUM_MARKER = (
    "no earlier credited artist has an album carrying it; the next credited artist's album v1"
)
# Informational (ruling aj, the VA-originals rule): the act's album edition that added the song
# after its soundtrack or compilation debut is its first artist album (Steve Holy "Good Morning
# Beautiful": the Angel Eyes soundtrack, 2001, then the reissue of "Blue Moon").
VA_ORIGINAL_ALBUM_EDITION_MARKER = (
    "the act's album edition that added the song after its soundtrack debut v1"
)
# Informational (ruling ak): the release date is the first source's of the date-source order, over
# a source that disagrees (MusicBrainz over Wikipedia's data by default).
DATE_SOURCE_ORDER_MARKER = "release date from the first source of the date-source order v1"
# Informational (ruling al): the act's single and the soundtrack cannot be ordered by the day; the
# soundtrack counts first (Michael McDonald "Sweet Freedom": the Running Scared soundtrack).
UNORDERED_SOUNDTRACK_FIRST_MARKER = (
    "the single and the soundtrack cannot be ordered by the day; the soundtrack counts first v1"
)
# Informational (ruling am, beside ruling f): a concept album or rock opera credited to its writers
# is the song's original, kept Various Artists like a cast album (Chess, 1984; Jesus Christ
# Superstar, 1970).
CONCEPT_ALBUM_MARKER = "concept album credited to its writers, kept like a cast album v1"
# 0.7.90 (part A): rules (ao)-(aw).
# Informational (ruling ao): the duet came out the same day on both singers' albums; the album of
# the artist the duet's single credits first ("When You Believe": Mariah Carey's "#1's").
SAME_DAY_DUET_SINGLE_CREDIT_MARKER = (
    "the duet's albums came out the same day; the album of the artist its single credits first v1"
)
# Moderate (ruling ao, ``album_choice_same_day_duet_albums=review``): Review decides.
SAME_DAY_DUET_REVIEW_MARKER = "the duet's albums came out the same day; Review decides v1"
# Moderate (ruling ap): the file is tagged as a band, but the song's original release is a solo
# single of one of its members (Greg Lake's "I Believe in Father Christmas", tagged Emerson, Lake
# & Palmer); the proposal is credited to the soloist, for Review.
SOLOIST_CREDIT_MARKER = (
    "solo single of a member of the band in the tags; credited to the soloist v1"
)
# Informational (ruling at): the first source dates the album only to the year or month; a fuller
# date of that year no source contradicts is written ("September": 1978-11-18).
DATE_PRECISION_REFINED_MARKER = "fuller release date from a source no other source contradicts v1"
# 0.7.97 part A (stereo_rerecording_signal): a stereo copy of a song whose
# original release predates stereo is a re-recording (examples: the Four Aces, Ned Miller; one
# such copy had been written to the original mono single). Held for Review under
# ``hold`` (an identity hold), noted under ``report``.
STEREO_RERECORDING_HOLD_MARKER = (
    "a stereo copy of a song first released before stereo: a re-recording; Review decides v1"
)
STEREO_RERECORDING_NOTE_MARKER = (
    "a stereo copy of a song first released before stereo: likely a re-recording (noted) v1"
)

# Informational (ruling av): the file's acoustic fingerprint matches a library copy whose metadata
# was approved; that copy's act decides a name/tags conflict.
LIBRARY_FINGERPRINT_IDENTITY_MARKER = (
    "the file's fingerprint matches an approved library copy of this act v1"
)
# Informational (ruling aw): the album title follows the library twin's written title, confirmed
# as the same song by the same recording or a matching fingerprint ("Breakin'" for "Breakdance").
REGIONAL_TWIN_TITLE_MARKER = "album titled as the library twin of the same song is written v1"
# ---- 0.7.91: rules (ay)-(bn) ---------------------------------------------------------------------
# Each is the default of a setting (``AlbumChoicePolicy``; docs/album-choice-rules.md).
# Research version 36 (``curation_rules_0791_may_change``).
# Informational (ruling az, refines c and j): the act's single and the hits collection that
# introduced the new song came out in the same year and the dates cannot order them; the single
# counts first (Kenny Rogers "Lady": the 1980 single, not Greatest Hits, 1980).
UNORDERED_SINGLE_HITS_COLLECTION_SINGLE_MARKER = (
    "the single and the act's hits collection cannot be ordered by date; the single counts first v1"
)
# Moderate (ruling az, ``album_choice_unordered_single_hits_collection=review``).
UNORDERED_SINGLE_HITS_COLLECTION_REVIEW_MARKER = (
    "the single and the act's hits collection cannot be ordered by date; Review decides v1"
)
# Informational (ruling ba, refines p): the song was added only on a later main edition of the
# album (the same title, no deluxe or bonus edition); the album keeps its original date (*NSYNC's
# 1998 US edition added "(God Must Have Spent) A Little More Time on You": *NSYNC, 1997-05-30).
LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER = (
    "song added on a later main edition of the album; the album's original date is kept v1"
)
# Moderate (ruling bb): the file name repeats an outside fingerprint match of another song, while
# the tags and the folder name the hit; the tags and folder decide (five chart-folder files in
# one review: "So What" renamed to Gilbert O'Sullivan's song, the tags Field Mob's).
MACHINE_RENAMED_FILE_NAME_MARKER = (
    "file name repeats a fingerprint match of another song; the tags and folder name the song v1"
)
# Moderate (ruling bc): the file name says instrumental or a cappella, the tags name the vocal song
# and the lengths agree; someone listens before it is written (Ne-Yo "Because of You").
INSTRUMENTAL_FILE_NAME_MARKER = (
    "file name names an instrumental or a cappella version the tags do not; hold for a listen v1"
)
# Informational (ruling bd): the release credits the recording under another name than the
# performer's own; the credited name is written ("All American Boy": Bill Parsons, sung by Bobby
# Bare).
CREDITED_NAME_MARKER = "credited under the name the release uses, not the performer's own name v1"
# Informational (ruling bd, ``album_choice_credited_name=performer``).
PERFORMER_NAME_MARKER = "credited to the performer's own name, not the name the release uses v1"
# Informational (ruling be, beside m): a label showcase album credited to a group name counts as
# that group's album ("Nas & Ill Will Records Presents QB's Finest": QB's Finest).
SHOWCASE_GROUP_ALBUM_MARKER = (
    "label showcase album credited to a group name counts as the group's album v1"
)
# Informational (ruling bg): the act's album was issued in two countries in the same year; the
# edition of the act's original country leads (Herman's Hermits: the UK "Herman's Hermits", not
# the US "Introducing Herman's Hermits").
ORIGINAL_COUNTRY_EDITION_MARKER = (
    "the album of the act's original country leads its other country's album of that year v1"
)
# Moderate (ruling bg, ``album_choice_debut_edition_country=review``).
COUNTRY_EDITIONS_REVIEW_MARKER = (
    "the act's albums of two countries cannot be ordered by date; Review decides v1"
)
# Informational (ruling bh): the recording, a new mix, was first released on a re-release of the
# single; the proposal carries that re-release's date (Mighty Dub Katz "Magic Carpet Ride", the
# Fatboy Slim mix: the 1997 re-release, not the 1995 single).
NEW_MIX_RERELEASE_DATE_MARKER = (
    "a re-release single introduced this mix; dated by that re-release v1"
)
# Informational (ruling bi): an approved library copy sits on a Various Artists compilation; that
# is no proof of the song's original, so research decides and the copy needs reopening (Devon'e
# "Energy": 100% Pure Dance).
VA_LIBRARY_COPY_NOT_EVIDENCE_MARKER = (
    "an approved library copy on a Various Artists compilation proves no original; reopen it v1"
)
# Informational (ruling bj, beside al): the act's single and a multi-artist compilation cannot be
# ordered by the day; the single counts first (The Pussycat Dolls "Santa Baby": the Stickwitu
# single, not Sweet Tracks 2005).
UNORDERED_SINGLE_COMPILATION_SINGLE_MARKER = (
    "the single and a Various Artists compilation cannot be ordered by date; the single counts "
    "first v1"
)
# Moderate (ruling bj, ``album_choice_unordered_single_compilation=review``).
UNORDERED_SINGLE_COMPILATION_REVIEW_MARKER = (
    "the single and a Various Artists compilation cannot be ordered by date; Review decides v1"
)
# Moderate (ruling bk, extends aa): the act's debut LP, typed Compilation because it collects the
# act's earlier singles, is its album (Kitty Wells' Country Hit Parade, 1956).
DEBUT_SINGLES_COLLECTION_MARKER = (
    "the act's debut LP collects its earlier singles and is its album v1"
)
# Informational (ruling bl): the act's album came out before its single; the album is the song's
# first release (James Brown "Night Train": the 1961 LP, then the 1962 single).
ALBUM_BEFORE_SINGLE_FIRST_MARKER = (
    "the act's album came out before its single; the album is the song's first release v1"
)
# Moderate (ruling bl, ``album_choice_album_before_single=review``).
ALBUM_BEFORE_SINGLE_REVIEW_MARKER = "the act's album came out before its single; Review decides v1"
# Informational (ruling bm): MusicBrainz lists only a later CD reissue of the album; the original
# LP's year is kept (Christmas With Marty Robbins: 1967, not the 2001 CD).
ORIGINAL_LP_YEAR_KEPT_MARKER = (
    "only a later CD reissue is catalogued; the original LP year is kept v1"
)
# Informational (ruling bn): the album artist is the act's plain name, without the orchestra or
# accompaniment credit ("Neil Sedaka", not "Neil Sedaka with Stan Applebaum and His Orchestra").
ACCOMPANIMENT_CREDIT_DROPPED_MARKER = (
    "album artist written as the act's plain name, without the accompaniment credit v1"
)
# 0.7.91 (review fixes).
# Informational: the file's fingerprint matches an approved library copy, whose identity and album
# research corroborates; the hold is settled (``album_choice_library_fingerprint_holds``).
LIBRARY_COPY_SETTLED_MARKER = (
    "identity and album settled by an approved library copy's matching fingerprint v1"
)
# Moderate: approved library copies with the file's fingerprint name different songs or albums
# (Shirley Bassey "Goldfinger": two albums); Review decides.
LIBRARY_COPIES_DISAGREE_MARKER = (
    "approved library copies with the file's fingerprint disagree; Review decides v1"
)
# Moderate: research found nothing, and an approved library copy with the file's fingerprint is
# proposed as it was written, for Review (never written automatically: an approved copy can be
# wrong, as one review's "The Slim Shady LP" showed).
LIBRARY_COPY_UNCORROBORATED_MARKER = (
    "approved library copy's values proposed without research's corroboration; Review confirms v1"
)
# Informational: the decided release is the original edition; its tracklist gives the position
# (Ladies' Night: 1/6 of the 1979 LP, not 10/12 of the 2013 reissue).
ORIGINAL_EDITION_POSITION_MARKER = "track position from the original edition's tracklist v1"
# Informational (0.7.91): the file's tag year or chart folder dates the original; the
# original recording ranks ahead of a re-recording (acoustic, a cappella, re-recorded, live) or a
# release later than that year, which research had leading.
TAG_YEAR_ORIGINAL_FIRST_MARKER = (
    "the original the tag year or chart folder dates ranked ahead of a re-recording or later "
    "release v1"
)
# Informational (0.7.91): a catalog-only album proposal (its date and spelling the
# catalog's) gives way to a MusicBrainz release of the same album.
REAL_RELEASE_LEAD_MARKER = "a MusicBrainz release of the catalog-only album leads v1"
# ---- 0.7.91: rules (bo)-(bt) ---------------------------------------------------------------------
# Informational (bo): a pop title song by another performer on a film soundtrack credited to the
# score's composer (the James Bond title songs) keeps album artist Various Artists, not ruling
# (l)'s composer.
TITLE_SONG_SOUNDTRACK_MARKER = (
    "title song by another performer on a soundtrack credited to its composer; album artist "
    "Various Artists v1"
)
# Informational (bp): the soundtrack after the act's single carried only edits of the song; the
# full version takes the single (Melanie B "Word Up").
SOUNDTRACK_EDIT_SINGLE_MARKER = (
    "the soundtrack carried only edits; the full version takes the single before it v1"
)
# Informational (bq): a studio-cast album is credited to Various Artists (Bali Ha'i).
STUDIO_CAST_ALBUM_MARKER = "studio cast album; album artist Various Artists v1"
# Moderate (br): an edit on a soundtrack whose full take was first released as a B-side takes
# that single, its parent (Roxy Music "Lover").
EDIT_B_SIDE_PARENT_MARKER = (
    "an edit whose full take was first released as a B-side takes that single v1"
)
# Moderate (bs): a long version takes the release it first appeared on: the compilation, or the
# single when it was released as one (Der Kommissar's long version).
LONG_VERSION_FIRST_RELEASE_MARKER = "long version takes the release it first appeared on v1"
# Moderate, identity hold (bt): a classical excerpt whose album stands only because an approved
# copy sits on a Various Artists set waits until its original recording is matched (Hallelujah
# Chorus).
CLASSICAL_VA_COPY_HOLD_MARKER = (
    "classical excerpt kept only by an approved copy on a Various Artists set; hold until the "
    "original recording is matched v1"
)
# ---- 0.7.92: rules (bu)-(by) ---------------------------------------------------------------------
# Informational (bu): a soundtrack or compilation mix whose fingerprint is close to, but does not
# match, an approved copy of the act's album version (Chromaprint bit error 0.15-0.30, a similar
# length) takes the album it is closest to (Guns N' Roses "Knockin' on Heaven's Door": Use Your
# Illusion II, not Days of Thunder).
NEAR_MATCH_MIX_MARKER = (
    "soundtrack mix close to the album version; takes the album it is closest to v1"
)
# Moderate (bu, ``review``, or an album only an approved copy names): the album and the
# soundtrack both wait for Review.
NEAR_MATCH_MIX_REVIEW_MARKER = (
    "soundtrack mix close to the album version; the album or its own release for Review v1"
)
# Informational (bv): a themed album collecting the act's earlier themes counts as the act's album
# (Frankie Laine "Rawhide": Hell Bent for Leather, 1961); the compilation detector leaves it.
THEMES_COLLECTION_ALBUM_MARKER = "themed album of the act's earlier themes counts as the album v1"
# Informational (bw): a single split between two acts; its album artist follows ruling bw (each
# track's own act by default: Victor Young's "Around the World").
SPLIT_SINGLE_MARKER = "single split between two acts; album artist by ruling bw v1"
# Informational (bx): a take released only on the bonus disc of the act's own hits collection takes
# that edition, disc number included (Crowded House live: Recurring Dream, UK edition, disc 2).
HITS_BONUS_DISC_EDITION_MARKER = (
    "take released only on a hits collection's bonus disc takes that edition and disc v1"
)
# Moderate (bx, ``review``).
HITS_BONUS_DISC_REVIEW_MARKER = (
    "take released only on a hits collection's bonus disc; the edition for Review v1"
)
# Informational (by): the soundtrack original stays on the soundtrack (Black Lab "Keep Myself
# Awake": the Buffy soundtrack), the act's later acoustic or live re-recording takes its own album
# (Unplugged, 2011).
SOUNDTRACK_ORIGINAL_KEPT_MARKER = (
    "soundtrack original stays on the soundtrack, not its later re-recording's album v1"
)
RERECORDING_OWN_ALBUM_MARKER = (
    "acoustic or live re-recording takes its own album, not the soundtrack original v1"
)
# Moderate (by): the fingerprint and the length cannot tell the original from the re-recording, or
# ``review``: both wait for Review.
SOUNDTRACK_RERECORDING_UNDECIDED_MARKER = (
    "soundtrack original or its acoustic or live re-recording; fingerprint and length cannot "
    "tell them apart v1"
)
# ---- 0.7.92: review fixes ------------------------------------------------------------------------
# Moderate, identity hold: the file's decoded audio runs materially longer than its
# header's length (4:19 against 17:15): damaged or several recordings joined. Research compared
# the header's length; the track waits for a listen (``duration_mismatch_hold``).
DURATION_MISMATCH_MARKER = (
    "duration_mismatch: the decoded audio runs far longer than the file header; damaged or "
    "concatenated, hold for a listen v1"
)
# Moderate (the hits-compilation guard): research's lead is a hits, budget or reissue
# compilation of Various Artists dated after the song (the 2001 "Pure 80's" for a 1980s single);
# no agreement of the file's tags, an approved copy or a written twin settles it.
HITS_COMPILATION_LEAD_MARKER = (
    "a later hits, budget or reissue compilation is no album an agreement settles v1"
)
# ---- 0.7.94 part B: rules (bz)-(cf) -----
# Informational (bz): the act's own demo album counts as its album; no later regular album of the
# act carries the same songs (Full Blown Rose "Demos 2004").
DEMO_ALBUM_COUNTS_MARKER = (
    "the act's own demo album counts as its album; no later album replaced it v1"
)
# Informational (bz): a later regular album of the act carries the demo album's songs and replaces
# it; that album leads (or, under album_choice_demo_album=not_album, the demo never counts).
DEMO_ALBUM_REPLACED_MARKER = (
    "the act's demo album was replaced by a later album with the same songs; that album leads v1"
)
# Informational (ca): a score cue first released on a Various Artists song soundtrack keeps it;
# the composer's later score album does not replace it.
SCORE_CUE_VA_SOUNDTRACK_MARKER = (
    "score cue first on a Various Artists song soundtrack; the composer's later score album does "
    "not replace it v1"
)
# Informational (cb): an archival BBC recording first released on a Various Artists soundtrack
# takes the act's own BBC Sessions album, which came out within a year of the soundtrack.
BBC_SESSIONS_ALBUM_MARKER = (
    "archival BBC recording; the act's BBC Sessions album within a year of the soundtrack leads v1"
)
# Informational (cb): the act's BBC album came more than a year after the soundtrack, which stays.
BBC_SOUNDTRACK_KEPT_MARKER = (
    "archival BBC recording; the act's BBC album came more than a year after the soundtrack, "
    "which stays v1"
)
# Informational (cc): a remix first released on the act's single takes the act's later remix
# album as the later album.
REMIX_ALBUM_LATER_ALBUM_MARKER = (
    "remix first released on a single; the act's later remix album counts as the later album v1"
)
# Moderate (cc): no library copy on the remix album confirms by fingerprint
# that the file is the remix album's mix (MusicBrainz can merge distinct mixes into one recording);
# Review confirms the remix album.
REMIX_ALBUM_UNCONFIRMED_MARKER = (
    "remix album's mix not confirmed by a library copy's fingerprint; Review confirms it v1"
)
# Informational (cd): a single's radio edit of a track the act's own collection added only in a
# later edition takes the collection (Baz Luhrmann "Everybody's Free (To Wear Sunscreen)").
RADIO_EDIT_COLLECTION_MARKER = (
    "radio edit of a track the act's collection added in a later edition; the collection leads v1"
)
# Informational (ce): the act's later album carries the song only on a foreign edition; that
# edition is the song's first artist album (Jet "Hey Kids": the US edition of Shine On).
FOREIGN_EDITION_ALBUM_MARKER = (
    "the act's later album carries the song only on a foreign edition; that edition is its album v1"
)
# Informational (cf): a B-side first sold on a special edition's bonus disc takes that edition
# over the act's later B-sides collection (Moby "Whispering Wind").
BONUS_DISC_B_SIDE_EDITION_MARKER = (
    "B-side first sold on a special edition's bonus disc; that edition leads over the later "
    "B-sides collection v1"
)
# Informational (ch, 0.7.95): the edition a ruling names (ce's foreign edition, cf's
# special edition) carries another recording than the file; the file recording's own first release
# leads, the recording rule (v) winning (Jet "Hey Kids": the 2003 B-side single).
EDITION_OTHER_RECORDING_MARKER = (
    "the edition a ruling names carries another recording; the file recording's own first "
    "release leads (ruling ch) v1"
)
# Moderate (bz-cf): a ruling's release research had no proposal of; the proposal was built from
# MusicBrainz release chronology (no track position) and Review confirms it.
RULING_0794_BUILT_PROPOSAL_MARKER = (
    "proposal built from MusicBrainz release chronology for a ruling of 2026-11-01; Review "
    "confirms it v1"
)
# ---- 0.7.94 part B: A2, research leads inherit approved twins' decisions ---------
# Informational: the decision of approved copies with the file's fingerprint (no compilation
# decides, the first artist album wins) leads, agreeing with research.
TWIN_DECISION_LEAD_MARKER = (
    "the decision of approved fingerprint twins leads: no compilation decides, the first artist "
    "album wins v1"
)
# Moderate: the twins' decision is offered while research leads with another release; Review
# decides.
TWIN_DECISION_OFFERED_MARKER = (
    "the decision of approved fingerprint twins is offered beside research's own lead; Review "
    "decides v1"
)
# Moderate: approved fingerprint twins were decided on releases the rules cannot order, or a twin
# sits on a compilation against the others (twin_conflict); Review decides.
TWIN_CONFLICT_MARKER = (
    "twin_conflict: approved fingerprint twins disagree or sit on a compilation; Review decides v1"
)
# Informational (extends ruling at): a fingerprint twin's decision of the same release gives the
# precise date a year-only lead lacked.
TWIN_PRECISE_DATE_MARKER = (
    "a fingerprint twin's decision of the same release gives the precise release date v1"
)
# ---- 0.7.94 part B: A7, the release's album credit; A8, identity checks ----------
# Informational (A7): the album artist is the release's own credit; the track's joint credit stays
# the track artist (Queen for Hot Space, "Under Pressure" credited Queen & David Bowie).
RELEASE_CREDIT_ALBUM_ARTIST_MARKER = (
    "album artist from the release's own credit; the track's joint credit stays the track artist v1"
)
# Informational (cj, 0.7.95): a joint album (a release MusicBrainz credits to two or
# more artists) has the joint credit as its album artist ("Diana Ross & The Supremes and The
# Temptations"); writes keep it whole (no "with" cut, no plain name, no Library convergence).
JOINT_ALBUM_CREDIT_MARKER = (
    "joint album: the album artist is the release's joint credit, kept whole (ruling cj) v1"
)
# Informational (A7): the song's original editions number it differently; no track number.
TRACK_POSITION_AMBIGUOUS_MARKER = (
    "track_position_ambiguous: the original editions number the song differently; no track "
    "number v1"
)
# Moderate, identity hold (A8): the file's AcoustID top match names another act's recording than
# the tags (Tool "Schism" under another act's tags); hold for a listen.
IDENTITY_CONFLICT_FINGERPRINT_MARKER = (
    "identity_conflict_fingerprint: the AcoustID top match names another act's recording than "
    "the tags; hold for a listen v1"
)
# A8 (the run summary, no marker): the stored fingerprint disagrees with the file's AcoustID match
# (no approved copy of the match's song confirms it); the research completion pass (A1)
# fingerprints the file again and, when the fresh fingerprint differs, researches it again.
FINGERPRINT_REFRESH_NOTE = (
    "the stored fingerprint disagrees with the AcoustID match; a fresh fingerprint is needed"
)
# Moderate, identity hold (A8): the file's AcoustID match links to no
# MusicBrainz recording and its fingerprint is far from every library copy of the titled song
# (bit error 0.30 or more; Gangsta's Paradise, Angel, Weak, Runaway in chart folders): likely a
# sound-alike or another recording; hold for a listen.
IDENTITY_RISK_FINGERPRINT_MARKER = (
    "identity_risk_fingerprint: no MusicBrainz recording for the AcoustID match and the "
    "fingerprint is far from every library copy of the song; hold for a listen v1"
)
# Moderate, identity hold (A8): fpcalc could not read the file; research used the tags alone.
UNFINGERPRINTABLE_MARKER = (
    "unfingerprintable: fpcalc could not read the file; researched from its tags alone, Review "
    "confirms v1"
)
# ---- 0.7.96 part A: rules (cv)-(dg) -----
# Informational (cv, refines bb): the file's length and fingerprint match a recording of the song;
# that song wins over the tags, the folder and the file name.
LENGTH_FINGERPRINT_IDENTITY_MARKER = (
    "the file's length and fingerprint name the song; they win over its tags, folder and file "
    "name (ruling cv) v1"
)
# Informational (cw, refines bs): a long version on the act's same-year LP and on a 12-inch single
# from that LP takes the LP.
LONG_VERSION_LP_MARKER = (
    "long version on the act's same-year LP and a 12-inch single from it; the LP leads "
    "(ruling cw) v1"
)
# Informational (cx, extends bu): the album the soundtrack mix is closest to titles its version a
# remix; it still counts (Fuel "Won't Back Down" goes to Natural Selection).
NEAR_MATCH_REMIX_TITLE_MARKER = (
    "the album titles the closest version a remix; it still takes the soundtrack mix (ruling cx) v1"
)
# Informational (da): the act's independent debut album counts as the original album over the
# major-label album that replaced it with the same recordings (Vanilla Ice "Hooked").
INDEPENDENT_DEBUT_ALBUM_MARKER = (
    "the act's independent debut counts as the original album over the major-label album that "
    "replaced it (ruling da) v1"
)
# Informational (da, major_label_album): the major-label album that replaced the act's
# independent debut with the same recordings leads.
MAJOR_LABEL_ALBUM_MARKER = (
    "the major-label album that replaced the act's independent debut leads (ruling da) v1"
)
# Informational (db): the act's album added the soundtrack song only on a reissue a year or more
# after its first edition; the Various Artists soundtrack stays (Boyz II Men "End of the Road").
REISSUE_SOUNDTRACK_SONG_MARKER = (
    "the act's album added the soundtrack song only on a later reissue; the soundtrack stays "
    "(ruling db) v1"
)
# Informational (dc, refines p with ba): an outtake first released on an album's remaster takes the
# original album's date.
REMASTER_OUTTAKE_DATE_MARKER = (
    "outtake first released on the album's remaster; the original album's date (ruling dc) v1"
)
# Informational (de): the album title as printed on the decided original edition (look-alikes
# normalized; another script's stylization read through the release group's title).
PRINTED_TITLE_MARKER = "album title as printed on the decided original edition (ruling de) v1"
# Informational (df, refines ak): MusicBrainz's date looked wrong (promotional, placeholder or a
# lone outlier another source contradicts); the best reasonable date of the other evidence.
IMPLAUSIBLE_MUSICBRAINZ_DATE_MARKER = (
    "MusicBrainz's date looks wrong; the best reasonable date of the other evidence (ruling df) v1"
)
# Informational (dg): the act's single came out the same month as the soundtrack credited to its
# composer; the single leads (Blondie "Call Me", not Giorgio Moroder's American Gigolo).
SAME_MONTH_COMPOSER_SOUNDTRACK_SINGLE_MARKER = (
    "the act's single came out the same month as its composer-credited soundtrack; the single "
    "leads (ruling dg) v1"
)

SingleLaterAlbumChoice = Literal["later_album", "original_single"]
VaOriginalLaterAlbumChoice = Literal["first_artist_album", "keep_va_original"]
BonusTrackAlbumChoice = Literal["not_counted", "review"]
DuetAlbumChoice = Literal["primary_artist", "earliest_album"]
HitsCollectionDebutChoice = Literal["hits_collection", "single"]
HitsCollectionAlbumChoice = Literal["not_artist_album", "artist_album"]
SingleBeforeSoundtrackChoice = Literal["artist_single", "soundtrack"]
ArtistSoundtrackChoice = Literal["artist_album", "soundtrack"]
ComposerSoundtrackArtistChoice = Literal["various_artists", "release_credit"]
ArchivalScoreChoice = Literal["keep_original_soundtrack", "artist_album"]
SeveralNameSoundtrackArtistChoice = Literal["various_artists", "joint_credit"]
MixedCreditSoundtrackChoice = Literal["lead_artist_album", "various_artists"]
EditAlbumChoice = Literal["parent_album", "exact_version"]
SingleBeforeHitsCollectionChoice = Literal["single", "hits_collection"]
CollectionNewRecordingChoice = Literal["collection", "next_album", "review"]
FilmComposerSoundtrackArtistChoice = Literal["composer", "various_artists"]
ArtistCreditedCompilationChoice = Literal["artist_album", "various_artists"]
SingleTitleClashChoice = Literal["single_suffix", "exact_title"]
EpLaterAlbumChoice = Literal["ep_counts", "full_albums_only"]
FlaggedReleaseRankChoice = Literal["below_original", "research_order"]
OtherActRecordingChoice = Literal["review_only", "as_ranked"]
# 0.7.79 (part A): the accuracy engine.
EarliestReleaseChoice = Literal["earliest_qualifying", "research_order"]
EarliestReleaseLeadChoice = Literal["review", "normal_gates"]
NegativeMarkerRoutingChoice = Literal["earliest_clean", "including_date_marks", "flagged_only"]
VersionIdentityChoice = Literal["own_recording", "research_order"]
FingerprintIdentityChoice = Literal["over_file_name", "file_name_vetoes"]
# 0.7.84: rules (p)-(z).
EditionOnlyReleaseChoice = Literal["edition", "review"]
SameDaySingleSoundtrackChoice = Literal["artist_single", "soundtrack", "review"]
SingleMuchLaterAlbumChoice = Literal["keep_single", "later_album"]
BandCreditChoice = Literal["band", "singer_name", "off"]
DuetWithoutPrimaryAlbumChoice = Literal["second_artist_album", "duet_single", "review"]
LongerTakeChoice = Literal["own_first_release", "song_album"]
CollectionRemixChoice = Literal["collection", "original_album"]
PromoReleaseChoice = Literal["commercial_only", "any_official"]
SplitSoundtrackChoice = Literal["singer_and_composer", "various_artists"]
RepackageReleaseChoice = Literal["compilation", "album"]
# 0.7.90 (part A): rules (aa)-(an).
DebutBestOfAlbumChoice = Literal["artist_album", "compilation"]
NameTagArtistConflictChoice = Literal["evidence", "review", "tags"]
DuetCreditOrderChoice = Literal["release_credit", "tag_order"]
RegionalTitleChoice = Literal["keep_written", "rewrite_original"]
RetitledReissueChoice = Literal["best_known_title", "original_title", "group_title"]
CharityEnsembleChoice = Literal["various_artists", "ensemble"]
VaSoundtrackLeadActChoice = Literal["lead_act_album", "various_artists"]
DuetCreditedArtistAlbumChoice = Literal["any_credited_artist", "second_artist_only"]
VaOriginalAlbumEditionChoice = Literal["album_edition", "original_editions_only"]
UnorderedSingleSoundtrackChoice = Literal["soundtrack", "review"]
ConceptAlbumChoice = Literal["various_artists", "release_credit", "not_counted"]
# 0.7.90 (part A): rules (ao)-(aw).
SameDayDuetAlbumsChoice = Literal["single_credit", "recording_credit", "review"]
SoloSingleBandTagChoice = Literal["soloist", "band_tag"]
UncontradictedPreciseDateChoice = Literal["keep_precise", "first_source_precision"]
LibraryFingerprintIdentityChoice = Literal["accept", "ignore"]
RegionalTwinTitleChoice = Literal["confirmed_only", "twin_title", "never"]
# 0.7.91: rules (ay)-(bn) and their review fixes.
UnorderedSingleHitsCollectionChoice = Literal["single", "hits_collection", "review"]
LaterMainEditionDateChoice = Literal["original_album_date", "edition_date"]
MachineRenamedFileNameChoice = Literal["tags_and_folder", "file_name"]
InstrumentalFileNameChoice = Literal["hold_for_listen", "tags"]
CreditedNameChoice = Literal["credited_name", "performer"]
ShowcaseGroupAlbumChoice = Literal["group_album", "various_artists"]
DebutEditionCountryChoice = Literal["original_country", "earliest_date", "review"]
NewMixRereleaseChoice = Literal["own_date", "original_date"]
VaLibraryCopyEvidenceChoice = Literal["research_artist_original", "keep_with_copy"]
UnorderedSingleCompilationChoice = Literal["single", "compilation", "review"]
DebutSinglesCollectionChoice = Literal["artist_album", "collection"]
AlbumBeforeSingleChoice = Literal["album", "single", "review"]
ReissueOnlyCatalogDateChoice = Literal["original_lp_year", "catalog_date"]
LibraryFingerprintHoldsChoice = Literal["settle", "report", "off"]
TrackPositionEditionChoice = Literal["original_edition", "proposed_release"]
AlbumTitleSource = Literal["release_title", "release_group_title"]
TagYearOriginalChoice = Literal["original_first", "research_order"]
TitleSongSoundtrackChoice = Literal["various_artists", "composer"]
SoundtrackEditSingleChoice = Literal["single", "soundtrack"]
StudioCastAlbumChoice = Literal["various_artists", "release_credit"]
EditBSideParentChoice = Literal["b_side_single", "soundtrack"]
LongVersionChoice = Literal["first_release", "research_order"]
ClassicalVaCopyChoice = Literal["hold_until_original", "keep_with_copy"]
NearMatchMixChoice = Literal["closest_album", "own_release", "review"]
ThemesCollectionChoice = Literal["album", "compilation"]
SplitSingleAlbumArtistChoice = Literal["track_act", "a_side_act", "various_artists"]
HitsBonusDiscChoice = Literal["bonus_disc_edition", "research_order", "review"]
SoundtrackRerecordingChoice = Literal["by_recording", "soundtrack", "review"]
DurationMismatchChoice = Literal["hold_for_listen", "decoded_length"]
# 0.7.94 part B: rules (bz)-(cf) and A2, A7, A8, A9.
DemoAlbumChoice = Literal["album_unless_replaced", "always_album", "not_album"]
ScoreCueSoundtrackChoice = Literal["va_soundtrack", "score_album"]
BbcSessionSoundtrackChoice = Literal["bbc_album_within_year", "soundtrack", "bbc_album"]
RemixAlbumChoice = Literal["later_album", "single"]
RadioEditCollectionChoice = Literal["collection", "single"]
ForeignEditionAlbumChoice = Literal["foreign_edition", "keep_va_original"]
BonusDiscBSideChoice = Literal["special_edition", "b_sides_collection"]
TwinDecisionLeadChoice = Literal["lead_when_consistent", "offer_only", "off"]
TwinPreciseDateChoice = Literal["fill_year_only", "off"]
JointTrackCreditChoice = Literal["release_credit", "track_credit"]
TrackPositionAmbiguousChoice = Literal["omit", "first_edition"]
IdentityFingerprintConflictChoice = Literal["hold_for_listen", "fingerprint_identity", "tags"]
# 0.7.95: rule ch and the rule-conflict evidence.
EditionRecordingChoice = Literal["recording_first_release", "ruled_edition"]
RadioEditRecordingChoice = Literal["edit_first_release", "collection_any_take"]
JointAlbumChoice = Literal["joint_credit", "track_act"]
RuleConflictEvidenceChoice = Literal["record", "off"]
# 0.7.96 part A: rules (cv)-(dg).
LengthFingerprintIdentityChoice = Literal["length_and_fingerprint", "tags_and_folder"]
LongVersionLpChoice = Literal["lp", "twelve_inch"]
NearMatchRemixTitleChoice = Literal["closest_album", "not_remix"]
IndependentDebutChoice = Literal["original_album", "major_label_album"]
ReissueSoundtrackSongChoice = Literal["soundtrack", "reissue_album"]
RemasterOuttakeDateChoice = Literal["original_album_date", "edition_date"]
AlbumTitleOriginalEditionChoice = Literal["printed_original_edition", "chosen_release"]
ImplausibleMusicBrainzDateChoice = Literal["best_reasonable", "musicbrainz"]
SameMonthComposerSoundtrackChoice = Literal["single", "soundtrack", "review"]
# 0.7.97 part A.
StereoRerecordingChoice = Literal["hold", "report", "off"]
FilmPremiereDateChoice = Literal["ignore", "allow"]


@dataclass(frozen=True, slots=True)
class AlbumChoicePolicy:
    """The album-choice settings research and Full Auto read (0.7.73).

    Every default is the library policy or the behaviour before 0.7.73; docs/album-choice-rules.md
    maps each field to its rule and code. Research reads every field except
    ``single_only_automatic_last_year`` (Full Auto's); ``edit_album`` is read by both.
    """

    # Singles: a single later collected on the act's album takes that album.
    single_later_album: SingleLaterAlbumChoice = "later_album"
    # An album more than this many years after the single or the soundtrack debut needs catalog
    # proof of its tracklist before it is automatic (MUCH_LATER_ALBUM_YEARS).
    much_later_album_years: int = MUCH_LATER_ALBUM_YEARS
    # VA originals: a later artist album takes the song.
    va_original_later_album: VaOriginalLaterAlbumChoice = "first_artist_album"
    # Ruling a: an album carrying the song only as a bonus track of some editions.
    bonus_track_album: BonusTrackAlbumChoice = "not_counted"
    # Ruling a: an album group whose every edition carrying the recording came more than this
    # many years after the group's first release does not carry the song.
    late_edition_years: int = 1
    # Ruling b: a duet takes the credited primary artist's first album.
    duet_album: DuetAlbumChoice = "primary_artist"
    # Ruling c: a brand-new song first released on the act's own hits collection.
    hits_collection_debut: HitsCollectionDebutChoice = "hits_collection"
    # 0.7.26: an MB-typed Album that is really a hits or singles collection.
    hits_collection_album: HitsCollectionAlbumChoice = "not_artist_album"
    # Ruling d (B-sides): a B-side single before a soundtrack, never on an album.
    b_side_before_soundtrack: SingleBeforeSoundtrackChoice = "artist_single"
    # Ruling d: a lead single before the soundtrack it promotes, never on an album.
    lead_single_before_soundtrack: SingleBeforeSoundtrackChoice = "artist_single"
    # Ruling e: a soundtrack credited to the one artist who performs the song.
    artist_soundtrack: ArtistSoundtrackChoice = "artist_album"
    # Ruling f: a cast album or film musical credited to others (the composers).
    composer_soundtrack_artist: ComposerSoundtrackArtistChoice = "various_artists"
    # Ruling g: a decades-later archival score album credited to the artist ...
    archival_score: ArchivalScoreChoice = "keep_original_soundtrack"
    # ... this many years or more after the song's original soundtrack.
    archival_score_years: int = 10
    # Ruling h: a soundtrack credited to several names, the song's artist among them.
    several_name_soundtrack_artist: SeveralNameSoundtrackArtistChoice = "various_artists"
    # Ruling i: a soundtrack credited to the artist on some releases and VA on others.
    mixed_credit_soundtrack: MixedCreditSoundtrackChoice = "lead_artist_album"
    # Edits: an edit takes its song's (parent) album once the song is proven on it.
    edit_album: EditAlbumChoice = "parent_album"
    # Full Auto: a single-only original up to this year is automatic (pre-LP singles).
    single_only_automatic_last_year: int = 1966
    # 0.7.77, ruling j: a new song's single shortly before the act's hits collection.
    single_before_hits_collection: SingleBeforeHitsCollectionChoice = "single"
    # 0.7.77, ruling k: a new recording first released on the act's own collection.
    collection_new_recording: CollectionNewRecordingChoice = "collection"
    # 0.7.77, ruling l: a film soundtrack credited to one composer or music-director act.
    film_composer_soundtrack_artist: FilmComposerSoundtrackArtistChoice = "composer"
    # 0.7.77, ruling m: a label compilation MusicBrainz credits to one artist.
    artist_credited_compilation: ArtistCreditedCompilationChoice = "artist_album"
    # 0.7.77, ruling n: a single titled like one of the act's albums.
    single_title_clash: SingleTitleClashChoice = "single_suffix"
    # 0.7.77, ruling o: an EP as the later album of a single.
    ep_later_album: EpLaterAlbumChoice = "ep_counts"
    # 0.7.77, release rules b-d: flagged releases rank below an original research found.
    flagged_release_rank: FlaggedReleaseRankChoice = "below_original"
    # 0.7.77, release rule e: another act's recording of the song.
    other_act_recording: OtherActRecordingChoice = "review_only"
    # 0.7.79 (part A), roadmap item 20: the earliest qualifying release across the song's matching
    # recordings leads ...
    earliest_release: EarliestReleaseChoice = "earliest_qualifying"
    # ... reading at most this many recordings from MusicBrainz beyond research's own (cached
    # recordings cost nothing) ...
    earliest_release_lookups: int = 4
    # ... and waits for Review (review) or meets Full Auto's usual proof (normal_gates).
    earliest_release_lead: EarliestReleaseLeadChoice = "review"
    # Roadmap item 21: a proposal carrying a release flag never leads Review while a clean release
    # of the song is known (earliest_clean; including_date_marks: a reduced or conflicting date
    # alone routes too), or only 0.7.77's flagged-release order (flagged_only).
    negative_marker_routing: NegativeMarkerRoutingChoice = "earliest_clean"
    # Roadmap item 22: the file's own recording (fingerprint and length) decides its version; other
    # versions rank below it (own_recording), or research's order (research_order).
    version_identity: VersionIdentityChoice = "own_recording"
    # Two recordings of the song not both named by the fingerprint count as the same performance
    # when their lengths differ by at most this many seconds.
    version_tolerance_seconds: int = 12
    # Roadmap item 22: the fingerprint and the tags agreeing on the recording overrule a file name
    # that names another song or act (over_file_name, for Review), or the file name vetoes them.
    fingerprint_identity: FingerprintIdentityChoice = "over_file_name"
    # 0.7.84, ruling p: a song whose only original release is an edition of an album (bonus,
    # deluxe, special, later) or the act's own collection takes that edition with its own title and
    # date (edition), or waits for Review as before (review).
    edition_only_release: EditionOnlyReleaseChoice = "edition"
    # Ruling q: the act's single and the soundtrack of the same day: the single counts first
    # (artist_single), the soundtrack (soundtrack), or both wait for Review as before (review).
    same_day_single_soundtrack: SameDaySingleSoundtrackChoice = "artist_single"
    # Ruling r: the act's album carrying the single's own recording more than
    # ``much_later_album_years`` after the single: keep the single (keep_single), or the later
    # album, held for Review unless a catalog proves it (later_album, 0.7.73).
    single_much_later_album: SingleMuchLaterAlbumChoice = "keep_single"
    # Ruling s: the recording of the file's singer released by the singer's band: credit the band
    # and take its release (band), take the band's release under the singer's name (singer_name),
    # or the band's releases do not count (off, before 0.7.84).
    band_credit: BandCreditChoice = "band"
    # Ruling u: a duet whose credited primary artist has no album carrying it: the second artist's
    # album, album artist that artist (second_artist_album), the duet's single (duet_single), or
    # Review decides (review).
    duet_without_primary_album: DuetWithoutPrimaryAlbumChoice = "second_artist_album"
    # Ruling v: a longer or unedited take first released later on another release takes that
    # release (own_first_release), or the song's original album like an edit (song_album).
    longer_take: LongerTakeChoice = "own_first_release"
    # Ruling w: a remix first released on the act's hits collection takes that collection
    # (collection, ruling k), or the collection is not proposed for a remix and the original
    # song's album, as research ranks it, is (original_album).
    collection_remix: CollectionRemixChoice = "collection"
    # Ruling x: promotional releases never count as the first release (commercial_only), or any
    # release counts (any_official, before 0.7.84 for the singles a Discogs proof reads).
    promo_release: PromoReleaseChoice = "commercial_only"
    # Ruling y: a soundtrack split between one singer's songs and one composer's score: the
    # track's own act is album artist (singer_and_composer), or Various Artists (ruling h).
    split_soundtrack: SplitSoundtrackChoice = "singer_and_composer"
    # Ruling z: an EP or budget LP that only repackages earlier releases is a compilation, never
    # the song's album (compilation), or it counts as an album (album, before 0.7.84).
    repackage_release: RepackageReleaseChoice = "compilation"
    # 0.7.90 (part A), ruling aa: the act's debut LP titled "The Best of ..." and typed Compilation
    # is its album (artist_album), or a compilation (compilation, before).
    debut_best_of_album: DebutBestOfAlbumChoice = "artist_album"
    # Ruling ab: the file name and the tags name different acts, no fingerprint: the file's length
    # against each act's recordings decides (evidence), Review decides (review), or the tags do.
    name_tag_artist_conflict: NameTagArtistConflictChoice = "evidence"
    # Ruling ac: a multi-artist credit in the release's order (release_credit) or the tags' order.
    duet_credit_order: DuetCreditOrderChoice = "release_credit"
    # Ruling ad: a file written under another region's title of the album keeps it (keep_written)
    # or takes the title research chooses (rewrite_original).
    regional_title: RegionalTitleChoice = "keep_written"
    # Ruling ae: a retitled reissue's album title: the title most editions carry (best_known_title),
    # the original edition's (original_title), or MusicBrainz's group title (group_title, before).
    retitled_reissue: RetitledReissueChoice = "best_known_title"
    # Ruling ag: a charity ensemble's recording keeps album artist Various Artists, or the
    # ensemble's name; ``charity_ensemble_names`` adds names to the built-in list.
    charity_ensemble: CharityEnsembleChoice = "various_artists"
    charity_ensemble_names: str = ""
    # Ruling ah: a soundtrack credited only to Various Artists is its lead act's album for that
    # act's songs (lead_act_album), or Various Artists (various_artists, before).
    va_soundtrack_lead_act: VaSoundtrackLeadActChoice = "lead_act_album"
    # Ruling ai: the next credited artist's album when the earlier names have none
    # (any_credited_artist), or ruling u's second artist only (second_artist_only).
    duet_credited_artist_album: DuetCreditedArtistAlbumChoice = "any_credited_artist"
    # Ruling aj: the act's album edition that added the song after its soundtrack debut is its
    # first artist album (album_edition), or only original editions count (original_editions_only).
    va_original_album_edition: VaOriginalAlbumEditionChoice = "album_edition"
    # Ruling ak: the sources whose date wins a disagreement, in order (comma-separated;
    # ``domain/curation_rules.date_source_order``).
    date_source_order: str = "musicbrainz, catalog_consensus"
    # Ruling al: a single and a soundtrack that cannot be ordered by the day: the soundtrack
    # (soundtrack) or both for Review (review, before).
    unordered_single_soundtrack: UnorderedSingleSoundtrackChoice = "soundtrack"
    # Ruling am: a concept album credited to its writers: Various Artists like a cast album
    # (various_artists), its own credit (release_credit), or not counted (not_counted, before).
    concept_album: ConceptAlbumChoice = "various_artists"
    # 0.7.90 (part A), ruling ao: a duet released the same day on both singers' albums with
    # reversed credits: the album of the artist the single credits first (single_credit), the
    # recording's first credited artist (recording_credit, before), or Review (review).
    same_day_duet_albums: SameDayDuetAlbumsChoice = "single_credit"
    # Ruling ap: a solo single tagged as the soloist's band is credited to the soloist (soloist) or
    # the band in the tags stays the file's act (band_tag, before).
    solo_single_band_tag: SoloSingleBandTagChoice = "soloist"
    # Ruling at: a fuller date of the first source's year that no source contradicts is written
    # (keep_precise), or the first source's own precision (first_source_precision, before).
    uncontradicted_precise_date: UncontradictedPreciseDateChoice = "keep_precise"
    # Ruling av: a fingerprint match with an approved library copy is identity evidence for a
    # name/tags conflict (accept) or not (ignore, before).
    library_fingerprint_identity: LibraryFingerprintIdentityChoice = "accept"
    # Ruling aw: a regional album title follows its library twin's written title only with
    # confirmation (confirmed_only), also on the names alone (twin_title), or never (before).
    regional_twin_title: RegionalTwinTitleChoice = "confirmed_only"
    # 0.7.91: rules (ay)-(bn). Ruling az (refines c and
    # j): the act's single and the hits collection that introduced the song, in the same year and
    # not orderable by date: the single (single), the collection (hits_collection, ruling c), or
    # Review (review).
    unordered_single_hits_collection: UnorderedSingleHitsCollectionChoice = "single"
    # Ruling ba (refines p): a song added only on a later main edition of an album takes the
    # original album's title and date (original_album_date), or that edition's (edition_date).
    later_main_edition_date: LaterMainEditionDateChoice = "original_album_date"
    # Ruling bb: a file name that repeats an outside fingerprint match of another song, while the
    # tags and the folder name the hit: the tags and folder decide (tags_and_folder), or the file
    # name does (file_name, before). A library copy's fingerprint agreeing with the file name wins.
    machine_renamed_file_name: MachineRenamedFileNameChoice = "tags_and_folder"
    # Ruling bc: "instrumental" / "a cappella" in the file name, vocal tags, the same length: hold
    # for a listen (hold_for_listen), or the tags decide (tags, before).
    instrumental_file_name: InstrumentalFileNameChoice = "hold_for_listen"
    # Ruling bd: a recording credited under another name than the performer's: the credited name
    # (credited_name), or the performer's own name (performer).
    credited_name: CreditedNameChoice = "credited_name"
    # Ruling be (beside m): a label showcase album credited to a group name is that group's album
    # (group_album), or a Various Artists compilation (various_artists, before).
    showcase_group_album: ShowcaseGroupAlbumChoice = "group_album"
    # Ruling bg: the act's albums of two countries in the same year: the original country's
    # (original_country), the date order (earliest_date, before), or Review (review).
    debut_edition_country: DebutEditionCountryChoice = "original_country"
    # Ruling bh: a re-release single that introduced a new mix: its own date (own_date), or the
    # original single's (original_date, before).
    new_mix_rerelease: NewMixRereleaseChoice = "own_date"
    # Ruling bi: an approved library copy on a Various Artists compilation is no proof of the
    # song's original: research decides and the copy is flagged for reopening
    # (research_artist_original), or the copy's compilation is followed (keep_with_copy).
    va_library_copy_evidence: VaLibraryCopyEvidenceChoice = "research_artist_original"
    # Ruling bj (beside al): the act's single and a multi-artist compilation that cannot be ordered
    # by the day: the single (single), the compilation (compilation, ruling al's rule), or Review.
    unordered_single_compilation: UnorderedSingleCompilationChoice = "single"
    # Ruling bk (extends aa): the act's debut LP collecting its earlier singles is its album
    # (artist_album), or a collection (collection, before).
    debut_singles_collection: DebutSinglesCollectionChoice = "artist_album"
    # Ruling bl: the act's album released before its single: the album (album), the single
    # (single, before), or Review (review).
    album_before_single: AlbumBeforeSingleChoice = "album"
    # Ruling bm: MusicBrainz lists only a later CD reissue of an LP: the original LP year is kept
    # (original_lp_year), or the catalog's date is written (catalog_date, before).
    reissue_only_catalog_date: ReissueOnlyCatalogDateChoice = "original_lp_year"
    # 0.7.91: unresolved identities and versions are compared with approved library
    # copies' fingerprints; a corroborated match settles the hold (settle), is only reported
    # (report), or no comparison runs (off).
    library_fingerprint_holds: LibraryFingerprintHoldsChoice = "settle"
    # 0.7.91: the track position of an original release from the original edition's tracklist
    # (original_edition), or from the proposed release (proposed_release, before).
    track_position_edition: TrackPositionEditionChoice = "original_edition"
    # 0.7.91: a proposal's album title is its release's own title (release_title; the
    # release group's only when the release has none), or the release group's (release_group_title,
    # before: "Phil Seymour 1", "R" for "Rated R").
    album_title_source: AlbumTitleSource = "release_title"
    # 0.7.91: when the file's tag year or chart folder dates the original, the original
    # recording ranks ahead of later re-recordings and later reissues of the same album
    # (original_first), or research's order stands (research_order, before).
    tag_year_original: TagYearOriginalChoice = "original_first"
    # 0.7.91, rules (bo)-(bt). Ruling bo: a pop title song
    # by another performer on a film soundtrack credited to its composer takes album artist
    # Various Artists (various_artists), or the composer as ruling l gives (composer, before).
    title_song_soundtrack: TitleSongSoundtrackChoice = "various_artists"
    # Ruling bp: a soundtrack that carried only edits does not take the full version from the act's
    # single released shortly before it (single), or a month tie gives the soundtrack (soundtrack,
    # ruling al, before).
    soundtrack_edit_single: SoundtrackEditSingleChoice = "single"
    # Ruling bq: a studio-cast album takes album artist Various Artists (various_artists), or its
    # own credit (release_credit, before).
    studio_cast_album: StudioCastAlbumChoice = "various_artists"
    # Ruling br: a soundtrack edit whose full take was first released as a B-side takes that
    # single (b_side_single), or the soundtrack its own recording first appeared on (soundtrack).
    edit_b_side_parent: EditBSideParentChoice = "b_side_single"
    # Ruling bs: a long version takes the compilation it first appeared on, or the single when it
    # was released as one (first_release), or research's order stands (research_order, before).
    long_version: LongVersionChoice = "first_release"
    # Ruling bt: a classical excerpt whose album stands only on an approved copy on a Various
    # Artists set is held until its original recording is matched (hold_until_original), or keeps
    # the copy's album (keep_with_copy, before).
    classical_va_copy: ClassicalVaCopyChoice = "hold_until_original"
    # 0.7.92, rules (bu)-(by). Ruling bu:
    # a soundtrack mix whose fingerprint is close to but does not match the album version takes
    # the album the version is closest to (closest_album), its own release (own_release), or both
    # wait for Review (review).
    near_match_mix: NearMatchMixChoice = "closest_album"
    # Ruling bv: a themed album collecting the act's earlier themes is the act's album (album),
    # or a compilation (compilation, before).
    themes_collection: ThemesCollectionChoice = "album"
    # Ruling bw: a single split between two acts takes each track's own act as album artist
    # (track_act), the A-side's act (a_side_act), or Various Artists (various_artists).
    split_single_album_artist: SplitSingleAlbumArtistChoice = "track_act"
    # Ruling bx: a take released only on a hits collection's bonus disc takes that edition and
    # disc (bonus_disc_edition), research's order stands (research_order), or Review (review).
    hits_bonus_disc: HitsBonusDiscChoice = "bonus_disc_edition"
    # Ruling by: a soundtrack original stays on the soundtrack and a later acoustic or live
    # re-recording takes its own album (by_recording), the soundtrack for both (soundtrack), or
    # both wait for Review (review).
    soundtrack_rerecording: SoundtrackRerecordingChoice = "by_recording"
    # 0.7.92 (``duration_mismatch_hold``): a file whose decoded audio runs far
    # longer than its header is marked duration_mismatch and research compares the header's length
    # (hold_for_listen), or the decoded length as before (decoded_length).
    duration_mismatch: DurationMismatchChoice = "hold_for_listen"
    # ---- 0.7.94 part B: rules (bz)-(cf) -----
    # Ruling bz: the act's own demo album counts unless a later regular album replaces it with the
    # same songs (album_unless_replaced), always (always_album, before), or never (not_album).
    demo_album: DemoAlbumChoice = "album_unless_replaced"
    # Ruling ca: a score cue first on a VA song soundtrack keeps it (va_soundtrack), or takes the
    # composer's later score album (score_album, before).
    score_cue_soundtrack: ScoreCueSoundtrackChoice = "va_soundtrack"
    # Ruling cb: an archival BBC recording first on a VA soundtrack takes the act's BBC album
    # within a year (bbc_album_within_year), keeps the soundtrack (soundtrack), or takes the BBC
    # album however late (bbc_album).
    bbc_session_soundtrack: BbcSessionSoundtrackChoice = "bbc_album_within_year"
    # Ruling cc: a remix first on the act's single takes its later remix album (later_album), or
    # keeps the single (single, before).
    remix_album: RemixAlbumChoice = "later_album"
    # Ruling cd: a single's radio edit of a track the act's collection added in a later edition
    # takes the collection (collection), or keeps the single (single, before).
    radio_edit_collection: RadioEditCollectionChoice = "collection"
    # Ruling ce: a later artist album carrying the song only on a foreign edition: that edition
    # (foreign_edition), or the VA original stays (keep_va_original, before).
    foreign_edition_album: ForeignEditionAlbumChoice = "foreign_edition"
    # Ruling cf: a B-side first on a special edition's bonus disc, later on a B-sides collection:
    # the special edition (special_edition), or the collection (b_sides_collection, before).
    bonus_disc_b_side: BonusDiscBSideChoice = "special_edition"
    # A2: approved fingerprint twins' decision leads when consistent (lead_when_consistent), is
    # offered for Review (offer_only), or is not proposed (off, before); their precise date fills
    # a year-only lead of the same release (fill_year_only) or not (off).
    twin_decision_lead: TwinDecisionLeadChoice = "lead_when_consistent"
    twin_precise_date: TwinPreciseDateChoice = "fill_year_only"
    # A7: an artist album's album artist is the release's credit (release_credit), or the track's
    # joint credit (track_credit, before); original editions numbering the song differently give
    # no track number (omit) or the first edition's (first_edition, before).
    joint_track_credit: JointTrackCreditChoice = "release_credit"
    track_position_ambiguous: TrackPositionAmbiguousChoice = "omit"
    # A8: an AcoustID top match naming another act and title than the tags holds the track
    # (hold_for_listen), leads research (fingerprint_identity), or is ignored (tags, before).
    identity_fingerprint_conflict: IdentityFingerprintConflictChoice = "hold_for_listen"
    # A9: the fingerprint alignment window of the twin and hold checks (seconds either way).
    fingerprint_alignment_seconds: int = 60
    # 0.7.96 part B: a clip under 30 s matches a longer copy that contains it
    # (``fingerprint_short_clip_containment`` = contain), or short clips are not compared.
    short_clip_containment: bool = True
    # 0.7.95, ruling ch: an edition a ruling names (ce, cf) that carries another
    # recording than the file yields to the file recording's own first release
    # (recording_first_release; the recording rule v wins), or is taken anyway (ruled_edition).
    edition_recording: EditionRecordingChoice = "recording_first_release"
    # Ruling cm: a radio edit keeps its own first release; ruling cd's collection only with the
    # same edit (edit_first_release), or whatever take it carries (collection_any_take, before).
    radio_edit_recording: RadioEditRecordingChoice = "edit_first_release"
    # Ruling cj: a joint album's album artist is the joint credit (joint_credit), or the track's
    # own act (track_act, before).
    joint_album: JointAlbumChoice = "joint_credit"
    # 0.7.95: two rules disagreeing on a track leave rule_conflict evidence (record)
    # or none (off); the precedence decides either way (application/rule_conflicts.py).
    rule_conflict_evidence: RuleConflictEvidenceChoice = "record"
    # 0.7.96 part A: rules (cv)-(dg).
    # Ruling cv: the file's length and fingerprint matching a song win over its tags, folder and
    # file name (length_and_fingerprint), or ruling bb's tags and folder decide (tags_and_folder).
    length_fingerprint_identity: LengthFingerprintIdentityChoice = "length_and_fingerprint"
    # Ruling cw: a long version on a same-year LP and a 12-inch "from the LP": the LP (lp) or the
    # 12-inch single (twelve_inch).
    long_version_lp: LongVersionLpChoice = "lp"
    # Ruling cx: ruling bu's closest album version counts when the album titles it a remix
    # (closest_album), or a remix-titled version is passed over (not_remix).
    near_match_remix_title: NearMatchRemixTitleChoice = "closest_album"
    # Ruling da: an independent debut later replaced by a major-label album with the same
    # recordings is the original album (original_album), or the major-label album is
    # (major_label_album).
    independent_debut: IndependentDebutChoice = "original_album"
    # Ruling db: a VA soundtrack original the act's album added only on a reissue a year or more
    # after its first edition keeps the soundtrack (soundtrack), or takes the reissue
    # (reissue_album).
    reissue_soundtrack_song: ReissueSoundtrackSongChoice = "soundtrack"
    # Ruling dc: an outtake first released on a remaster takes the original album's date
    # (original_album_date), or the edition's (edition_date, ruling p before).
    remaster_outtake_date: RemasterOuttakeDateChoice = "original_album_date"
    # Ruling de: the title printed on the decided original edition (printed_original_edition), or
    # the chosen release's own title (chosen_release, 0.7.91-0.7.95).
    album_title_original_edition: AlbumTitleOriginalEditionChoice = "printed_original_edition"
    # Ruling df: MusicBrainz's date only when it looks right (best_reasonable), or always
    # (musicbrainz, ruling ak before).
    implausible_musicbrainz_date: ImplausibleMusicBrainzDateChoice = "best_reasonable"
    # Ruling dg: the act's single in the same month as its composer-credited soundtrack: the
    # single (single), the soundtrack (soundtrack, ruling al) or Review (review).
    same_month_composer_soundtrack: SameMonthComposerSoundtrackChoice = "single"
    # 0.7.97 part A: ruling bu's near match is checked in 15-second windows
    # (window_compare), a stereo copy of a pre-stereo original is a re-recording
    # (stereo_rerecording_signal: hold, report, off; stereo_era_first_year), and a film's
    # premiere is no soundtrack album's date (film_premiere_dates: ignore, allow). The decoder
    # (ffmpeg_executable) is a tool path, no research rule.
    window_compare: bool = True
    stereo_rerecording_signal: StereoRerecordingChoice = "hold"
    stereo_era_first_year: int = 1958
    film_premiere_dates: FilmPremiereDateChoice = "ignore"
    ffmpeg_executable: str = "ffmpeg"
    # 0.8.x (unreleased): a song the fingerprint confirms as an edit (a video, radio or single
    # edit) whose parent album two catalogs agree on takes that album (parent_album), or stays
    # held for Review (review) (``application/fingerprint_edit_album``).
    fingerprint_edit: Literal["parent_album", "review"] = "parent_album"
    # 0.7.79 part B: the research stamps of the Discogs release proof and the credit model
    # (``DiscogsProofPolicy.research_stamp`` + ``CreditModelPolicy.research_stamp``), "" for
    # their defaults; a changed value changes this policy's research stamp too.
    evidence_stamp: str = ""

    def research_stamp(self) -> str:
        """A short stamp of the research fields that differ from the defaults; "" when none.

        It becomes a segment of the Deep Research scoring-policy stamp, so a changed rule makes
        unsettled research run again while the default stamp stays byte-identical.
        """

        default = AlbumChoicePolicy()
        changed = sorted(
            (name, str(getattr(self, name)))
            for name in ALBUM_CHOICE_RESEARCH_FIELDS
            if getattr(self, name) != getattr(default, name)
        )
        if self.evidence_stamp:
            changed.append(("evidence", self.evidence_stamp))
        if not changed:
            return ""
        digest = hashlib.sha256(repr(changed).encode("utf-8")).hexdigest()[:8]
        return f"ac{digest}"


# The policy fields research reads (every one but Full Auto's single-only year).
ALBUM_CHOICE_RESEARCH_FIELDS = (
    "single_later_album",
    "much_later_album_years",
    "va_original_later_album",
    "bonus_track_album",
    "late_edition_years",
    "duet_album",
    "hits_collection_debut",
    "hits_collection_album",
    "b_side_before_soundtrack",
    "lead_single_before_soundtrack",
    "artist_soundtrack",
    "composer_soundtrack_artist",
    "archival_score",
    "archival_score_years",
    "several_name_soundtrack_artist",
    "mixed_credit_soundtrack",
    "edit_album",
    # 0.7.77
    "single_before_hits_collection",
    "collection_new_recording",
    "film_composer_soundtrack_artist",
    "artist_credited_compilation",
    "single_title_clash",
    "ep_later_album",
    "flagged_release_rank",
    "other_act_recording",
    # 0.7.79 (part A)
    "earliest_release",
    "earliest_release_lookups",
    "earliest_release_lead",
    "negative_marker_routing",
    "version_identity",
    "version_tolerance_seconds",
    "fingerprint_identity",
    # 0.7.84: rules (p)-(z).
    "edition_only_release",
    "same_day_single_soundtrack",
    "single_much_later_album",
    "band_credit",
    "duet_without_primary_album",
    "longer_take",
    "collection_remix",
    "promo_release",
    "split_soundtrack",
    "repackage_release",
    # 0.7.90 (part A): rules (aa)-(an).
    "debut_best_of_album",
    "name_tag_artist_conflict",
    "duet_credit_order",
    "regional_title",
    "retitled_reissue",
    "charity_ensemble",
    "charity_ensemble_names",
    "va_soundtrack_lead_act",
    "duet_credited_artist_album",
    "va_original_album_edition",
    "date_source_order",
    "unordered_single_soundtrack",
    "concept_album",
    # 0.7.90 (part A): rules (ao)-(aw).
    "same_day_duet_albums",
    "solo_single_band_tag",
    "uncontradicted_precise_date",
    "library_fingerprint_identity",
    "regional_twin_title",
    # 0.7.91: rules (ay)-(bn) and their review fixes.
    "unordered_single_hits_collection",
    "later_main_edition_date",
    "machine_renamed_file_name",
    "instrumental_file_name",
    "credited_name",
    "showcase_group_album",
    "debut_edition_country",
    "new_mix_rerelease",
    "va_library_copy_evidence",
    "unordered_single_compilation",
    "debut_singles_collection",
    "album_before_single",
    "reissue_only_catalog_date",
    "library_fingerprint_holds",
    "track_position_edition",
    "album_title_source",
    "tag_year_original",
    "title_song_soundtrack",
    "soundtrack_edit_single",
    "studio_cast_album",
    "edit_b_side_parent",
    "long_version",
    "classical_va_copy",
    "near_match_mix",
    "themes_collection",
    "split_single_album_artist",
    "hits_bonus_disc",
    "soundtrack_rerecording",
    "duration_mismatch",
    # 0.7.94 part B.
    "demo_album",
    "score_cue_soundtrack",
    "bbc_session_soundtrack",
    "remix_album",
    "radio_edit_collection",
    "foreign_edition_album",
    "bonus_disc_b_side",
    "twin_decision_lead",
    "twin_precise_date",
    "joint_track_credit",
    "track_position_ambiguous",
    "identity_fingerprint_conflict",
    "fingerprint_alignment_seconds",
    # 0.7.95. (rule_conflict_evidence adds evidence only; it changes no outcome.)
    "edition_recording",
    "radio_edit_recording",
    "joint_album",
    # 0.7.96 part A: rules (cv)-(dg).
    "length_fingerprint_identity",
    "long_version_lp",
    "near_match_remix_title",
    "independent_debut",
    "reissue_soundtrack_song",
    "remaster_outtake_date",
    "album_title_original_edition",
    "implausible_musicbrainz_date",
    "same_month_composer_soundtrack",
    # 0.7.96 part B.
    "short_clip_containment",
    # 0.7.97 part A.
    "window_compare",
    "stereo_rerecording_signal",
    "stereo_era_first_year",
    "film_premiere_dates",
    # 0.8.x (unreleased).
    "fingerprint_edit",
)
DEFAULT_ALBUM_CHOICE_POLICY = AlbumChoicePolicy()
# 0.7.84: the album-choice rules as Identification (the AcoustID path) applies them: before
# ruling r, a much later album of the single's recording still counts there.
IDENTIFICATION_ALBUM_CHOICE_POLICY = AlbumChoicePolicy(single_much_later_album="later_album")
MIN_CORROBORATED_ORIGINAL_RECORDING_CONFIDENCE = 0.84
_DISFAVORED_SECONDARY_TYPES = frozenset(
    {"compilation", "dj-mix", "interview", "live", "mixtape/street", "remix", "soundtrack"}
)
_COMPILATION_TITLE_MARKERS = (
    "greatest hits",
    "best of",
    "the very best of",
    "anthology",
    "collection",
    "songs of the ",
    "hits of the ",
    "now that's what i call",
    "various artists",
    "budget line",
    "the essential",
    "essential collection",
    "complete singles",
    "complete works",
    "complete albums",
    "complete recordings",
    "collected works",
    "career retrospective",
    "box set",
    "boxed set",
    "singles collection",
    "ultimate collection",
    "definitive collection",
    "gold: the best",
    "single hits",
    "super hits",
    "original hits",
    "biggest hits",
    "hit singles",
    "number ones",
    "classic masters",
    "20th century masters",
    "millennium collection",
    "platinum collection",
    "essential classics",
    "premier hits",
    "top ten:",
    "les annees",
    "100 classic",
    "original master tapes",
    "golden oldies",
    "portrait of a legend",
    "for collectors only",
    "a man and his music",
    "ultimate ",
    "music of my life",
    "hit recordings",
    "time machine",
    "bonus track",
    "bonus edition",
    "anniversary deluxe edition",
    "only dance ",
)
_COUNTED_YEARS_OF_TITLE = re.compile(
    r"\b(?:\d{1,3}|ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|"
    r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[\s-]"
    r"(?:one|two|three|four|five|six|seven|eight|nine)|golden)\s+years\s+of\b"
)
# Latin accents only: MusicBrainz's accented "Janelle Monae" (a-acute) and a filename's plain
# spelling name the same artist.
# Kana voicing marks (U+3099/U+309A) and other scripts' combining marks stay significant.
_LATIN_COMBINING_MARKS = re.compile("[\u0300-\u036f]")


def fold_latin_diacritics(value: str) -> str:
    """Compatibility-fold text and drop Latin accents, for identity comparison only (0.7.18)."""

    decomposed = unicodedata.normalize("NFKD", value)
    return unicodedata.normalize("NFKC", _LATIN_COMBINING_MARKS.sub("", decomposed))


_COMPILATION_EXACT_TITLES = frozenset(
    {
        "best",
        "chronology",
        "greatest",
        "icon",
        "playlist",
        "the best",
        "the collection",
        "the singles",
    }
)
# These very short catalogue titles are too ambiguous to reject outright: legitimate original
# artist albums can share them. They must nevertheless be re-researched unless the saved dossier
# explicitly proves either a canonical primary MusicBrainz album or an independently classified
# primary release group.
_STRUCTURED_VERIFICATION_EXACT_TITLES = frozenset({"gold"})
_COMPILATION_TITLE_PATTERNS = (
    # Apple's branded series combines exclusive performances and interviews; the title
    # remains a hold when secondary Interview is omitted or absent from persisted proof.
    # A bare "Interview" or "Originals" can be a legitimate artist album title.
    re.compile(r"^itunes\s+originals(?:\s*[:\-]|$)"),
    # A primary Album flag can omit the Live secondary type. Explicit performance-location
    # phrasing must not become studio authority, including a parenthesized live edition.
    # Do not reject the bare word: titles such as "Live Through This" remain unaffected.
    re.compile(r"(?:^|[\s:(\[])live\s+(?:at|in|from)\s+\S"),
    re.compile(r"\bcompilation\b"),
    re.compile(r"\bgreatest\b.*\bhits\b"),
    # A counted career span is a retrospective ("100 Years of Bill Haley", "Fifty Years of
    # Soul", "The Golden Years of ..."). A bare "Years of" is not: Bobby "Blue" Bland's 1993
    # studio album "Years of Tears" and Morrissey's "Years of Refusal" (0.7.18).
    _COUNTED_YEARS_OF_TITLE,
    # Billboard is a chart publisher, not an original-release imprint. Album titles using
    # its brand are chart-derived catalogue packages even when the provider omitted the
    # Compilation secondary type (for example, "Billboard Hot R&B Hits").
    re.compile(r"\bbillboard\b"),
    # Branded radio/chart packages are compilations even when the catalog omits a
    # Compilation secondary type (for example, "NRJ Summer Hits Only 2007").
    re.compile(r"\bnrj\b"),
    re.compile(r"\bnow\s+\d+\s+hits\b"),
    re.compile(r"\b(?:19)?\d0s\s+(?:retro|classics|hits)\b"),
    re.compile(r"\b['\u2019]?\d{2}\s+hots?\s+up\b"),
    # Decade-branded genre packages remain catalogue compilations when punctuation or an
    # apostrophe separates the era from the series theme (for example, "The 80's: Pop
    # Explosion"). Keep the suffix bounded to genre/package language so an unrelated
    # original album that merely mentions a decade is not rejected globally.
    re.compile(
        r"\b(?:the\s+)?(?:19)?\d0['\u2019]?s\s*(?::\s*)?"
        r"(?:pop|rock|dance|soul|disco|country|r&b)\s+"
        r"(?:explosion|classics|collection|hits|party)\b"
    ),
    # Collection series also place the theme before the decade/year (for example,
    # "Sounds of the Sixties: 1965" and "Total Dance Explosion").  Keep the generic
    # Explosion form bounded to catalogue-oriented genre/package wording.
    re.compile(
        r"\bsounds\s+of\s+the\s+(?:fifties|sixties|seventies|eighties|nineties|"
        r"(?:19)?\d0['\u2019]?s)(?:\s*:\s*(?:19|20)\d{2})?\b"
    ),
    re.compile(r"\btotal\s+(?:dance|pop|rock|soul|disco|country|r&b)\s+explosion\b"),
    re.compile(r"\bdance\s+explosion\b"),
    re.compile(r"\bultimate\s+(?:dance|party)\b"),
    re.compile(r"\bbiggest\s+(?:and|&)\s+(?:the\s+)?best\b"),
    re.compile(r"\bgreatest\b.*\bsingles\b"),
    re.compile(r"\bno\.?\s*1\s+singles\b"),
    re.compile(r"\bthe\s+singles\b"),
    re.compile(r"\bhitdossier\b"),
    re.compile(r"\bhistory\s+of\s+.*\bmusic\b"),
    re.compile(r"\b(?:rock|pop|soul|country|dance)\s+on\s*:\s*(?:19|20)\d{2}\b"),
    # A bounded year span is characteristic of a retrospective period collection. A single
    # year remains allowed because it can legitimately be an original album title.
    re.compile(r"\b(?:19|20)\d{2}\s*(?:-|to|/)\s*(?:(?:19|20)\d{2}|\d{2})\b"),
    re.compile(r"\bother\b.*\bclassics\b"),
    re.compile(r"\b(?:soul|rock|pop|r&b|jazz|country)\s+classics\b"),
    re.compile(r"\b(?:country|rock|pop|soul|r&b|motown)\s+legends\b"),
    re.compile(r"\bclassic\s+(?:[a-z'&]+\s+){0,4}songs\b"),
    re.compile(r"\bclassics\s*:\s*[^:]+$"),
    re.compile(r"\b(?:the\s+)?number\s+ones\b"),
    # Leading item counts and chart ranks are catalogue-packaging signals. Keep this
    # bounded to literal digits plus Hits/Classics (rather than rejecting every numbered
    # album title) and to the conventional "Top N" form.
    re.compile(r"\b\d+\s+(?:[a-z&'-]+\s+){0,4}(?:hits|classics)\b"),
    re.compile(r"\btop\s+\d+\b"),
    re.compile(r"\b(?:100|1000)\s+(?:[a-z&'-]+\s+){0,5}songs\b"),
    re.compile(r"\b(?:power|jukebox|summer|dance|rock|pop|country|soul|r&b)\s+hits\b"),
    re.compile(r"\bhits\s+(?:only\s+)?(?:of\s+)?(?:19|20)\d{2}\b"),
    re.compile(r"\b\d+\s+(?:all[- ]time\s+)?hits\b"),
    re.compile(r"\b\d+\s+from\s+\d+\b"),
    # Numbered catalogue volumes and marketing-unit packages are not artist studio albums.
    # Keep Volume bounded to collection vocabulary so legitimate artist albums such as
    # "Volume 2" are not rejected merely for having a sequence number.
    re.compile(
        r"\b(?:hits?|crush|classics?|collection|gold|songs?|oldies|party)\b"
        r"[^:]{0,80}\bvol(?:ume)?\.?\s*\d+\b"
    ),
    re.compile(r"\b\d+\s+(?:ounces|hours|years|decades)\s+of\s+(?:gold|hits|music)\b"),
    # A bare occurrence is too broad: "The Genius Hits the Road" is Ray Charles's
    # original 1960 album, not a hits package.  Retain catalogue-title coverage for
    # titles such as "Smashes, Thrashes & Hits" and "Rock & Roll Hits" where the
    # term is the release-title conclusion.
    re.compile(r"\bhits\s*$"),
    re.compile(r"\boriginal\b.*\brecordings\b"),
    re.compile(r"\b100$"),
    re.compile(r"\bep$"),
)
# Soundtrack titles (0.7.73: apart, so an act's own soundtrack album keeps its title; see
# ``looks_like_compilation_title``).
_SOUNDTRACK_COMPILATION_TITLE_PATTERNS = (
    re.compile(r"\boriginal\s+(?:motion\s+picture|film|television|tv)\s+soundtrack\b"),
    re.compile(r"\boriginal\s+soundtrack\b"),
    re.compile(r"\bsoundtrack\s+album\b"),
    re.compile(
        r"\bmusic\s+from(?:\s+and\s+inspired\s+by)?\s+the\s+"
        r"(?:motion\s+picture|film|television\s+series|tv\s+series)\b"
    ),
    re.compile(r"\b(?:motion\s+picture|film|television|tv)\s+soundtrack\b"),
    re.compile(r"\boriginal\s+(?:broadway|motion\s+picture)\s+cast\s+recording\b"),
    re.compile(r"\bost(?:\s+part\s+\d+)?\b"),
)
_TITLE_DASH_TRANSLATION = str.maketrans("\u2010\u2011\u2012\u2013\u2014\u2015", "------")


@dataclass(frozen=True, slots=True)
class RankedReleaseContext:
    """One release plus policy-specific confidence and human-readable evidence."""

    release: MusicBrainzRelease
    confidence: float
    summary: str


# 0.7.91: where a proposal's album title comes from (``album_title_source``). Research
# and Identification set it for the track they research (:func:`album_title_source`), so every
# title of a release they propose follows the setting without threading it through each rule.
_ALBUM_TITLE_SOURCE: ContextVar[AlbumTitleSource] = ContextVar(
    "album_title_source", default="release_title"
)
# A trailing bracketed edition qualifier that is no part of an album's title ("Rumours (Super
# Deluxe Edition)", "(2011 Remaster)", "[Bonus Tracks]", "(Expanded)"): a version of the music
# ("(Acoustic Version)", "(Live)") is kept.
_RELEASE_EDITION_SUFFIX = re.compile(
    r"\s*[\(\[\{][^\)\]\}]*\b(?:deluxe|re-?master(?:ed)?|expanded|anniversary|special\s+"
    r"edition|limited\s+edition|collector'?s\s+edition|international\s+edition|reissue|"
    r"bonus\s+tracks?)\b[^\)\]\}]*[\)\]\}]\s*$",
    re.IGNORECASE,
)

# A reissue series' volume title and another version's title (``deep_research_service``'s
# ``_REISSUE_SERIES_TITLE`` and ``_OTHER_VERSION_ALBUM_TITLE``): such a release's own title is no
# title of the album its group names.
_RELEASE_SERIES_TITLE = re.compile(
    r"\b(?:vol(?:ume)?\.?\s*\d+|masters\b|collection\b|anthology\b|essential\b|classics\b|"
    r"best of\b|greatest\b|the very best\b|legends?\b)",
    re.IGNORECASE,
)
_RELEASE_VERSION_TITLE = re.compile(
    r"\b(?:clean|explicit|edited|acoustic|live|remix(?:es|ed)?|instrumentals?|karaoke|demos?|"
    r"mono|stereo|unplugged)\b",
    re.IGNORECASE,
)


@contextmanager
def album_title_source(source: AlbumTitleSource) -> Iterator[None]:
    """Research and Identification name their album titles by ``source`` inside this block."""

    token = _ALBUM_TITLE_SOURCE.set(source)
    try:
        yield
    finally:
        _ALBUM_TITLE_SOURCE.reset(token)


def original_album_display_title(
    release: MusicBrainzRelease, *, source: AlbumTitleSource | None = None
) -> str:
    """The album title a proposal of ``release`` carries (0.7.91).

    ``release_title`` (default, ``album_title_source``): the release's own title, a trailing
    bracketed edition qualifier removed ("Rumours (Super Deluxe Edition)" is "Rumours"); the
    release group's title only when the release has none. MusicBrainz names a release group
    after any of its releases, so its title can be another edition's: "Phil Seymour 1" for the
    LP "Phil Seymour", "Na Na Hey Hey Kiss Him Goodbye" for Steam's "Steam", "R" for "Rated R".
    ``release_group_title`` (before 0.7.91): :func:`release_group_display_title`.
    """

    chosen = source or _ALBUM_TITLE_SOURCE.get()
    if chosen == "release_group_title":
        return release_group_display_title(release)
    title = " ".join((release.title or "").split())
    if not title:
        return release.release_group_title or release.title
    group = " ".join((release.release_group_title or "").split())
    if group and group.casefold() != title.casefold():
        # The release is no edition of the album under its own name: a reissue series' volume
        # ("Blues Masters, Volume 10" in "Portraits in Blues") or another version's title ("As
        # Clean as They Wanna Be" in "As Nasty as They Wanna Be"); the group names the album.
        series = _RELEASE_SERIES_TITLE.search(title) and not _RELEASE_SERIES_TITLE.search(group)
        version = _RELEASE_VERSION_TITLE.search(title) and not _RELEASE_VERSION_TITLE.search(group)
        if series or version:
            return release_group_display_title(release)
    stripped = _RELEASE_EDITION_SUFFIX.sub("", title).strip()
    return stripped or title


def release_group_display_title(release: MusicBrainzRelease) -> str:
    """Do not add a group's reissue suffix to an exact recording-linked release title.

    This selects an existing provider title, never invents one by stripping the only
    known title. Different names and performance/version qualifiers keep the existing
    group title. Release identity, chronology and membership checks are unchanged.
    (The album title of every proposal before 0.7.91; ``album_title_source``
    ``release_group_title``.)
    """
    group_title = release.release_group_title
    if not group_title:
        return release.title
    edition = (
        r"(?:\d{2,4}(?:st|nd|rd|th)?\s+)?(?:deluxe(?:\s+edition)?|"
        r"expanded(?:\s+edition)?|remaster(?:ed)?(?:\s+edition)?|"
        r"anniversary(?:\s+edition)?|special\s+edition)(?:\s+\d{2,4})?"
    )
    # Require a whole exact base title plus a recognized, balanced suffix. No fuzzy
    # similarity, punctuation removal or arbitrary parenthesized variant is allowed.
    pattern = re.escape(" ".join(unicodedata.normalize("NFC", release.title).split()))
    pattern += rf"\s+(?:\(\s*{edition}\s*\)|\[\s*{edition}\s*\])"
    normalized_group = " ".join(unicodedata.normalize("NFC", group_title).split())
    if re.fullmatch(pattern, normalized_group, flags=re.IGNORECASE):
        return release.title
    return group_title


def proposal_release_contexts(
    releases: tuple[MusicBrainzRelease, ...],
    *,
    policy: OriginalAlbumPolicy,
    current_album: str | None,
    recording_artist: str | None,
) -> tuple[RankedReleaseContext, ...]:
    """The three eligible album contexts considered for one fingerprint recording."""
    ranked = rank_release_contexts(
        releases, policy=policy, current_album=current_album, recording_artist=recording_artist
    )
    return tuple(
        item
        for item in ranked
        if original_album_rank_bonus(item.release, recording_artist=recording_artist) >= 0.10
    )[:3]


def rank_release_contexts(
    releases: tuple[MusicBrainzRelease, ...],
    *,
    policy: OriginalAlbumPolicy,
    current_album: str | None,
    recording_artist: str | None = None,
) -> tuple[RankedReleaseContext, ...]:
    """Rank release contexts without mutating provider data or selecting automatically."""

    if policy not in {"earliest_album", "earliest_release", "prefer_user_edition"}:
        raise ValueError("Unknown original-album policy.")
    if current_album is not None and (
        not isinstance(current_album, str) or not current_album.strip() or len(current_album) > 500
    ):
        raise ValueError("Current album must be bounded non-blank text or None.")

    uncorroborated = uncorroborated_year_only_groups(releases)
    ranked = sorted(
        releases,
        key=lambda release: _sort_key(
            release,
            policy=policy,
            current_album=current_album,
            recording_artist=recording_artist,
            uncorroborated_groups=uncorroborated,
        ),
    )
    return tuple(
        RankedReleaseContext(
            release=release,
            confidence=_policy_confidence(
                release,
                policy=policy,
                current_album=current_album,
                recording_artist=recording_artist,
            ),
            summary=_policy_summary(
                release,
                policy=policy,
                current_album=current_album,
                recording_artist=recording_artist,
            ),
        )
        for release in ranked
    )


def _sort_key(
    release: MusicBrainzRelease,
    *,
    policy: OriginalAlbumPolicy,
    current_album: str | None,
    recording_artist: str | None,
    uncorroborated_groups: frozenset[str] = frozenset(),
) -> tuple[object, ...]:
    # 0.7.31: dates compare at the precision both share (``release_date_order``). Compared as
    # text, a year-only "2003" sorted before "2003-04-15": Kelly Clarkson's "Miss Independent"
    # went to "Breakaway" (2004) through one mis-dated "2003" edition, ahead of "Thankful"
    # (2003-04-15), whose editions agree on that date.
    release_date = release_date_order(release.date)
    group_date = release_date_order(release.release_group_first_release_date or release.date)
    official_penalty = 0 if release.status and release.status.casefold() == "official" else 1
    if policy == "earliest_album":
        return (
            _album_class(release, recording_artist=recording_artist),
            official_penalty,
            group_date[0],
            # Within the year, a year-only group date no other edition corroborates comes after
            # one its editions corroborate; then the precise date before the year-only one.
            release.release_group_id is not None
            and release.release_group_id in uncorroborated_groups,
            group_date[1:],
            release_date,
            release.title.casefold(),
            release.release_id,
        )
    if policy == "earliest_release":
        return (
            release_date,
            official_penalty,
            group_date,
            release.title.casefold(),
            release.release_id,
        )
    similarity = _album_similarity(current_album, release.title)
    return (
        -similarity,
        official_penalty,
        _album_class(release, recording_artist=recording_artist),
        release_date,
        release.title.casefold(),
        release.release_id,
    )


def release_date_order(value: str | None) -> tuple[int, int, int]:
    """Sort key of a MusicBrainz date, earliest first, at the precision both dates share (0.7.31).

    A year-only date says nothing about its place within the year, so "2003" is not earlier than
    "2003-04-15": compared at the precision they share they tie, and the tie goes to the precise
    date. A year-only date therefore sorts after the dated releases of its year, and a year-month
    date after the dated days of its month, as the soundtrack order has since 0.7.10
    (``_various_release_order``). A date clearly earlier at the shared precision still sorts first
    ("2003-02" before "2003-04-15", "2002" before "2003-01-10"). A missing or invalid date sorts
    last. As text, "2003" sorted before "2003-04-15": Kelly Clarkson's "Miss Independent" went to
    "Breakaway" (2004; MusicBrainz group first release "2003", from one mis-dated edition) instead
    of "Thankful" (2003-04-15).
    """

    parts = _release_date_parts(value)
    if parts is None:
        return (9999, 13, 32)
    if len(parts) >= 3 and parts[1] == 1 and parts[2] == 1:
        # 0.7.91: "YYYY-01-01" is a catalog import's placeholder for a year alone (MusicBrainz
        # "1960-01-01", "1983-01-01"), not a New Year's Day release.
        return (parts[0], 13, 32)
    return (
        parts[0],
        parts[1] if len(parts) >= 2 else 13,
        parts[2] if len(parts) >= 3 else 32,
    )


def uncorroborated_year_only_groups(
    releases: tuple[MusicBrainzRelease, ...],
) -> frozenset[str]:
    """Release groups whose year-only first date no two of the recording's editions agree on.

    The group's first release date is a year alone, and fewer than two of the recording's
    editions of the group are dated that year (0.7.31). Example: "Breakaway" (Kelly
    Clarkson, release group 0d0ddce6) has its first release "2003" from one edition only, a US
    digital release by the reissue label Collectables (4b50f8e8, 16 tracks, two of them the
    Japanese edition's 2005 "AOL Live" bonus tracks), while the album came out on 2004-11-30 and
    its other editions are dated 2004 to 2024. A group whose other editions are all later is not
    enough by itself: an LP dated by its year and then reissued looks the same (Taco "After Eight",
    1982, 1983, 2022; Cliff Richard "Rock 'n' Roll Juvenile", 1979, 1989, 2001). So this only
    breaks a tie within one year, between two year-only dates (``_sort_key``): two or more
    editions of that year agree, one alone does not. It never makes a group later than another
    year's, nor later than a precise date of its year, which comes first anyway.
    """

    editions: dict[str, list[MusicBrainzRelease]] = {}
    for release in releases:
        if release.release_group_id is not None:
            editions.setdefault(release.release_group_id, []).append(release)
    uncorroborated: set[str] = set()
    for group_id, items in editions.items():
        first = _release_date_parts(items[0].release_group_first_release_date)
        if first is None or len(first) != 1:
            continue
        agreeing = sum(
            1
            for item in items
            if (parts := _release_date_parts(item.date)) and parts[0] == first[0]
        )
        if agreeing < 2:
            uncorroborated.add(group_id)
    return frozenset(uncorroborated)


def official_date_unverified_groups(
    releases: tuple[MusicBrainzRelease, ...],
    *,
    recording_artist: str | None = None,
) -> tuple[str, ...]:
    """Release groups whose first release date may come from a release that is not official.

    MusicBrainz dates a release group by its earliest release of any status, a promotional
    sampler too (0.7.32: Ne-Yo's "In My Own Words", e197ccf5, is "2005" from the promotional
    "Album Sampler" fdaae815; its official editions are 2006-02-27 and later). A group is listed
    when its first release date is clearly earlier, at the precision both share, than every dated
    release of the group that carries this recording and is not explicitly non-original
    (``non_original_release_status``), and there is at least one. A group the recording's own
    edition dates as early is proven and not listed, and nothing is asked about it.

    Only groups research can propose are listed: the act's albums (``original_album_rank_bonus``
    0.10 or more), then its own singles (``is_original_single_context``), each earliest group
    date first; a recording with neither lists its other Album groups instead (the soundtrack or
    compilation the original-release policy takes then).
    """

    by_group: dict[str, list[MusicBrainzRelease]] = {}
    for release in releases:
        if release.release_group_id is not None:
            by_group.setdefault(release.release_group_id, []).append(release)
    own_original = any(
        original_album_rank_bonus(release, recording_artist=recording_artist) >= 0.10
        or is_original_single_context(release, recording_artist=recording_artist)
        for release in releases
    )
    listed: list[tuple[int, tuple[int, int, int], str]] = []
    for group_id, items in by_group.items():
        reported = _release_date_parts(items[0].release_group_first_release_date)
        editions = [
            parts
            for item in items
            if non_original_release_status(item.status) is None
            and (parts := _release_date_parts(item.date)) is not None
        ]
        if reported is not None:
            # 0.7.85 (ruling x): an edition dated only to the year (or month) of
            # the group's date neither confirms nor refutes its month or day; with a more
            # precise edition known it is left out. "Music From Chicago Cab": MusicBrainz dates
            # the group 1998-07 (a promotional issue); its official editions are Belgium "1998"
            # and the US 1998-08-25.
            precise = [
                parts
                for parts in editions
                if not (len(parts) < len(reported) and parts == reported[: len(parts)])
            ]
            if precise:
                editions = precise
        if (
            reported is None
            or not editions
            or not all(_date_is_clearly_earlier(reported, parts) for parts in editions)
        ):
            continue
        if any(
            original_album_rank_bonus(item, recording_artist=recording_artist) >= 0.10
            for item in items
        ):
            kind = 0
        elif any(
            is_original_single_context(item, recording_artist=recording_artist) for item in items
        ):
            kind = 1
        elif not own_original and any(
            (item.primary_type or "").casefold() == "album"
            and non_original_release_status(item.status) is None
            for item in items
        ):
            kind = 2
        else:
            continue
        listed.append(
            (kind, release_date_order(items[0].release_group_first_release_date), group_id)
        )
    return tuple(group_id for _kind, _date, group_id in sorted(listed))


def with_official_first_release_dates(
    releases: tuple[MusicBrainzRelease, ...],
    official_first_dates: Mapping[str, str],
) -> tuple[MusicBrainzRelease, ...]:
    """The releases with each group dated by its earliest official release (0.7.32).

    ``official_first_dates`` maps release groups to the date of their earliest official release
    (``MusicBrainzGateway.release_group_official_first_release_date``). When a group's
    MusicBrainz first release date is clearly earlier than that, at the precision both share, a
    release that is not official dated it (Ne-Yo "In My Own Words": "2005" from a promotional
    sampler, official since 2006-02-27): its releases take the official date, or the recording's
    own official edition of the group when that is earlier still. A group no official release
    dates keeps MusicBrainz's date, and so does every other release.
    """

    corrected: dict[str, str] = {}
    for release in releases:
        group_id = release.release_group_id
        if group_id is None or group_id in corrected:
            continue
        official = official_first_dates.get(group_id)
        reported = _release_date_parts(release.release_group_first_release_date)
        official_parts = _release_date_parts(official)
        if (
            official is None
            or reported is None
            or official_parts is None
            or not _date_is_clearly_earlier(reported, official_parts)
        ):
            continue
        own = [
            item.date
            for item in releases
            if item.release_group_id == group_id
            and (item.status or "").casefold() == "official"
            and item.date is not None
            and _release_date_parts(item.date) is not None
        ]
        first: str = min((official, *own), key=release_date_order)
        first_parts = _release_date_parts(first)
        if first_parts is not None and _date_is_clearly_earlier(reported, first_parts):
            corrected[group_id] = first
    if not corrected:
        return releases
    return tuple(
        replace(release, release_group_first_release_date=corrected[release.release_group_id])
        if release.release_group_id in corrected
        else release
        for release in releases
    )


def _album_class(release: MusicBrainzRelease, *, recording_artist: str | None = None) -> int:
    if non_original_release_status(release.status):
        return 4
    primary = release.primary_type.casefold() if release.primary_type else None
    secondary = {item.casefold() for item in release.secondary_types}
    disfavored = is_compilation_context(release, recording_artist=recording_artist)
    if primary == "album" and not disfavored:
        return 0
    if primary is None and not secondary:
        return 1
    if primary == "album":
        return 2
    return 3


def non_original_release_status(value: str | None) -> str | None:
    """Recognize explicit non-original status, including persisted country/status editions.

    A missing status is not proof either way. Withdrawn releases may have been officially
    issued, so they are not equated with cancelled releases. Never inspect album titles here:
    an official album can legitimately have 'Bootleg' in its name.
    """
    blocked = {"bootleg", "pseudo-release", "promotion", "cancelled"}
    return next(
        (
            part.strip().casefold()
            for part in (value or "").split("·")
            if part.strip().casefold() in blocked
        ),
        None,
    )


def is_compilation_context(
    release: MusicBrainzRelease,
    *,
    recording_artist: str | None = None,
) -> bool:
    """Return whether a release is unsuitable as an original artist-album proposal.

    0.7.73: a soundtrack Deep Research's album-choice rules made the artist's album
    (``MusicBrainzRelease.artist_soundtrack``, rulings e and i) is judged without its Soundtrack
    type and soundtrack title; its other types, credit and collection titles still count.
    """

    if non_original_release_status(release.status):
        return True
    artist_soundtrack = getattr(release, "artist_soundtrack", None) is not None
    # 0.7.90 (ruling aa): the act's debut LP titled as a best-of collection (Deep Research's
    # mark) is judged without its Compilation type and its collection title.
    debut_collection = bool(getattr(release, "debut_collection", False))
    secondary = {item.casefold() for item in release.secondary_types}
    if artist_soundtrack:
        secondary.discard("soundtrack")
    if debut_collection:
        secondary.discard("compilation")
    if secondary & _DISFAVORED_SECONDARY_TYPES:
        return True
    if debut_collection and getattr(release, "collection_rule", None) == "showcase":
        # 0.7.91 (ruling be): a label showcase album presenting the act's group name is the
        # group's album, whatever MusicBrainz's credit (Various Artists, the label, the group).
        return False
    if (
        release.artist_credit is not None
        and _artist_key(release.artist_credit) == "various artists"
    ):
        # MusicBrainz sometimes has parallel release groups for the same compilation and only
        # one carries the Compilation secondary type. Release-level Various Artists credit is
        # independent evidence that the album is not the recording artist's original LP.
        return True
    if not release_belongs_to_recording_artist(release, recording_artist):
        # A songwriter's, cover artist's, or unrelated Various Artists release is not an
        # original album for the resolved recording artist, even when MusicBrainz omits a
        # Compilation secondary type.
        return True
    if debut_collection:
        return False
    titles = (release.title, release.release_group_title or "")
    return any(
        looks_like_compilation_title(title, soundtrack_titles=not artist_soundtrack)
        # 0.7.23: a two-act split release MusicBrainz types as a plain Album ("Fifth Dimension &
        # The Mamas & The Papas", 1993) is a compilation of both acts.
        or looks_like_split_release_title(title, recording_artist)
        for title in titles
        if title
    )


# ---- soundtrack credits (0.7.73, rulings e, f, h and i) ----------------------------------------

SoundtrackCredit = Literal["various_artists", "performer", "joint", "other", "unknown"]
# What follows the performer's name in a credit that names one act, not several: "Prince and
# The Revolution", "Bob Marley & The Wailers", "Elvis Presley with the Jordanaires".
_ACT_CREDIT_CONTINUATION = re.compile(
    r"^(?:the|his|her|their|and his|and her|and their)\b|^(?:orchestra|band|trio|quartet|"
    r"quintet|chorus|choir|combo|all stars|friends|strings|singers|players|boys|girls)\b"
)
_CREDIT_LIST_SEPARATOR = re.compile(r"^\s*(?:,|;|/|&|\+|\band\b|\bwith\b|\bx\b)\s*(.+)$")


def _credit_lists_other_names(credit: str, performer: str) -> bool | None:
    """Whether a credit that begins with the performer lists further names (0.7.73).

    True: "Ryuichi Sakamoto, David Byrne & Cong Su" after "Ryuichi Sakamoto"; False: nothing
    follows; None: the rest may name the performer's own act ("Prince and The Revolution") or
    the performer is not where the credit starts. Used only when MusicBrainz's credit names are
    unknown (a cache written before 0.7.73).
    """

    folded_credit = " ".join(fold_latin_diacritics(credit).casefold().split())
    folded_performer = " ".join(fold_latin_diacritics(performer).casefold().split())
    if not folded_performer or not folded_credit.startswith(folded_performer):
        return None
    rest = folded_credit[len(folded_performer) :]
    if not rest.strip():
        return False
    if rest[:1].isalnum():
        return None
    found = _CREDIT_LIST_SEPARATOR.match(rest)
    if found is None:
        return None
    following = found.group(1).strip()
    if not following or _ACT_CREDIT_CONTINUATION.match(following):
        return None
    return True


def soundtrack_release_credit(
    release: MusicBrainzRelease,
    recording_artist: str | None,
    *,
    performer_names: Sequence[str] = (),
    performer_count: int = 1,
) -> SoundtrackCredit:
    """Whom a release's artist credit names, against the song's performer (0.7.73).

    * ``various_artists``: Various Artists;
    * ``performer``: the performer alone (ruling e), also the performer's own act credited as
      one MusicBrainz artist ("Prince and The Revolution" for Prince);
    * ``joint``: several names, the performer among them (ruling h: "Ryuichi Sakamoto, David
      Byrne & Cong Su" for Ryuichi Sakamoto);
    * ``other``: names that are not the performer's (ruling f: the composers of a cast album,
      "Rodgers & Hammerstein" for Mary Martin);
    * ``unknown``: no credit, or a credit beginning with the performer whose rest may be the
      performer's own act or other names, and MusicBrainz's credit names are unknown.

    ``performer_names`` are other provider-backed names of the performer (the recording's
    credited and canonical names).

    0.7.77: ``performer_count`` is how many MusicBrainz artists the recording's
    own credit names. A soundtrack credited exactly like a recording that names several artists
    ("Alan Menken & David Zippel", "Elton John & Hans Zimmer") is credited to several names
    (``joint``, ruling h), not to one performer: its album artist is Various Artists.
    """

    credit = " ".join((release.artist_credit or "").split())
    if not credit or not recording_artist:
        return "unknown"
    key = _artist_key(credit)
    if key == "various artists":
        return "various_artists"
    performer_keys = {
        candidate.removeprefix("the ")
        for name in (recording_artist, *performer_names)
        if name and (candidate := _artist_key(name))
    }
    if key.removeprefix("the ") in performer_keys:
        names = getattr(release, "artist_credit_names", None)
        if performer_count > 1 or (names is not None and len(names) > 1):
            return "joint"
        return "performer"
    belongs = release_belongs_to_recording_artist(release, recording_artist)
    names = getattr(release, "artist_credit_names", None)
    if names is not None:
        if len(names) <= 1:
            return "performer" if belongs else "other"
        named = any(
            _artist_key(name).removeprefix("the ") in performer_keys
            or release_belongs_to_recording_artist(
                replace(release, artist_credit=name), recording_artist
            )
            for name in names
        )
        return "joint" if named else "other"
    if not belongs:
        return "other"
    lists = _credit_lists_other_names(credit, recording_artist)
    return "joint" if lists else "unknown"


SoundtrackGroupCredit = Literal[
    "various_artists", "performer", "mixed", "joint", "other", "unknown"
]


def soundtrack_group_credit(
    releases: Sequence[MusicBrainzRelease],
    recording_artist: str | None,
    *,
    performer_names: Sequence[str] = (),
    performer_count: int = 1,
) -> tuple[SoundtrackGroupCredit, MusicBrainzRelease | None]:
    """Whom the official releases of one soundtrack group credit, and the release that names
    someone other than Various Artists (0.7.73).

    ``mixed``: some releases credit the performer alone and the others Various Artists (ruling
    i: The Bodyguard). Any release whose credit is unknown makes the group ``unknown``; any
    Various Artists release makes a group that otherwise credits others or several names
    ``various_artists`` (the other singers' songs of a mixed soundtrack stay Various Artists).
    """

    official = [
        release for release in releases if (release.status or "official").casefold() == "official"
    ] or list(releases)
    kinds: dict[SoundtrackCredit, MusicBrainzRelease] = {}
    for release in official:
        kind = soundtrack_release_credit(
            release,
            recording_artist,
            performer_names=performer_names,
            performer_count=performer_count,
        )
        kinds.setdefault(kind, release)
    found = set(kinds)
    credited = next(
        (kinds[kind] for kind in ("performer", "joint", "other", "unknown") if kind in kinds),
        None,
    )
    if found == {"performer"}:
        return "performer", credited
    if found == {"performer", "various_artists"}:
        return "mixed", credited
    if "unknown" in found:
        return "unknown", credited
    if "various_artists" in found or not found:
        return "various_artists", credited
    if "joint" in found:
        return "joint", credited
    return "other", credited


# ---- film soundtracks and stage cast albums (0.7.77, rulings f and l) ---------------------------

# A stage show's cast album or highlights set: MusicBrainz types it Soundtrack like a film's, and
# often credits its recordings to the composer (Les Miserables to Claude-Michel Schonberg).
_STAGE_CAST_TITLE = re.compile(
    r"\b(?:original\s+(?:broadway|london|west\s+end|off[\s-]broadway|australian|canadian|"
    r"stage|cast)\b|broadway\b|west\s+end\b|cast\s+(?:recording|album)\b|"
    r"(?:studio|revival|touring|tour|new)\s+cast\b|the\s+musical\b|"
    r"highlights\s+from\b|national\s+tour\b|stage\s+(?:show|production|version)\b)",
    re.IGNORECASE,
)
# A film's soundtrack (or a film score): the title says so.
_FILM_SOUNDTRACK_TITLE = re.compile(
    r"\b(?:motion\s+picture|from\s+the\s+(?:film|movie)|music\s+from\s+the\s+(?:film|movie)|"
    r"film\s+(?:score|soundtrack|music)|the\s+movie\b|soundtracks?\b|original\s+score\b|"
    r"o\.?s\.?t\.?(?=\s|$|\))|filmi\b)",
    re.IGNORECASE,
)
SoundtrackStage = Literal["stage", "film", "unknown"]


def soundtrack_stage_kind(
    titles: Iterable[str | None],
    *,
    source_titles: Iterable[str | None] = (),
) -> SoundtrackStage:
    """Whether a soundtrack is a stage show's cast album, a film's, or unknown (0.7.77).

    ``titles`` are the soundtrack's own release and release-group titles and disambiguations;
    ``source_titles`` the file's album and folder, which only ever say "stage" ("Broadway
    Blockbusters", "Highlights From Les Miserables"). A stage cue anywhere wins; a film cue in
    the soundtrack's own titles says "film"; otherwise nothing tells them apart.
    """

    own = [" ".join(fold_latin_diacritics(title).split()) for title in titles if title]
    source = [" ".join(fold_latin_diacritics(title).split()) for title in source_titles if title]
    if any(_STAGE_CAST_TITLE.search(title) for title in (*own, *source)):
        return "stage"
    if any(_FILM_SOUNDTRACK_TITLE.search(title) for title in own):
        return "film"
    return "unknown"


_CREDIT_NAME_JOINER = re.compile(
    r"\s*(?:&|,|;|\+|/|\band\b|\bwith\b|\bx\b|\bfeat\.?|\bfeaturing\b|\bft\.?|"
    r"\bpresents\b|\bvs\.?)\s*",
    re.IGNORECASE,
)


def credit_name_count(release: MusicBrainzRelease) -> int | None:
    """How many artists a release's credit names (0.7.77, ruling l); None when unknown.

    MusicBrainz's credit names when the cache kept them (0.7.73); otherwise a credit without any
    joiner is one name ("Randy Newman", "Jatin-Lalit": a hyphen joins one act's name), and one with
    a joiner ("Menken & Ashman", but also "Earth, Wind & Fire") may be one act or several.
    """

    names = getattr(release, "artist_credit_names", None)
    if names is not None:
        return len(names)
    credit = " ".join((release.artist_credit or "").split())
    if not credit:
        return None
    return None if _CREDIT_NAME_JOINER.search(credit) else 1


# Joiners of two acts in a split release title (0.7.23), folded to " and ".
_SPLIT_TITLE_JOINER = re.compile(r"\s*(?:&|\+|/|\bvs\.?(?=\s)|\bversus\b)\s*", re.IGNORECASE)
_SPLIT_TITLE_EXPLICIT_JOINER = re.compile(r"/|\bvs\.?(?=\s)|\bversus\b", re.IGNORECASE)
_SPLIT_TITLE_ORDINALS = {
    "1st": "first",
    "2nd": "second",
    "3rd": "third",
    "4th": "fourth",
    "5th": "fifth",
    "6th": "sixth",
    "7th": "seventh",
    "8th": "eighth",
    "9th": "ninth",
    "10th": "tenth",
}
# The other side of "<act> and ..." that names the act's own backing, not another act.
_SPLIT_TITLE_ACCOMPANIMENT = re.compile(
    r"(?:(?:his|her|their)\s+)?(?:friends|orchestra|band|strings|chorus|choir|combo|trio|"
    r"quartet|quintet|all stars|rhythm section)"
)


def _split_title_key(value: str) -> str:
    """Words of a title or credit: accents, case, joiners, punctuation and ordinals folded."""

    text = _SPLIT_TITLE_JOINER.sub(" and ", fold_latin_diacritics(value)).casefold()
    words = "".join(character if character.isalnum() else " " for character in text).split()
    key = " ".join(_SPLIT_TITLE_ORDINALS.get(word, word) for word in words)
    return key.removeprefix("the ")


def looks_like_split_release_title(title: str | None, act: str | None) -> bool:
    """A release titled for the act and another act joined by "&", "and", "/" or "vs" (0.7.23).

    "Fifth Dimension & The Mamas & The Papas" (1993) is a budget release of two acts' hits that
    MusicBrainz types as a plain Album; the track's act is The 5th Dimension. The act's own
    name ("Simon & Garfunkel" by Simon & Garfunkel, a self-titled album) and its accompaniment
    ("... and His Orchestra", "... & Friends") are not another act. With "&" or "and" the act's
    name needs two words, so a one-word act's phrase title ("Heart & Soul") is not a split.
    """

    if not title or not act:
        return False
    title_key = _split_title_key(title)
    act_key = _split_title_key(act)
    if not title_key or not act_key or title_key == act_key:
        return False
    if title_key.startswith(f"{act_key} and "):
        other = title_key[len(act_key) + 5 :]
    elif title_key.endswith(f" and {act_key}"):
        other = title_key[: -len(act_key) - 5]
    elif title_key.endswith(f" and the {act_key}"):
        other = title_key[: -len(act_key) - 9]
    else:
        return False
    other = other.removeprefix("the ").strip()
    if not other or _SPLIT_TITLE_ACCOMPANIMENT.fullmatch(other):
        return False
    return bool(_SPLIT_TITLE_EXPLICIT_JOINER.search(title)) or len(act_key.split()) >= 2


# 0.7.31: where an album title adds a subtitle to another title: a colon (also the ratio sign
# U+2236 the library's tags use for one) or a spaced dash.
_ALBUM_PART_SEPARATOR = re.compile(r"\s*[:\u2236]\s+|\s+[-\u2013\u2014]\s+")
# A trailing disc number, also in brackets: "Disc 1", ", CD 2", "(Disc One)". Another bracketed
# part names a version, an edition or the song's other title ("(Deluxe Edition)", "(soundtrack)",
# "Whoomp! (There It Is)"), not a part of another album.
_ALBUM_PART_DISC = re.compile(
    r"^(?P<main>.+?)[\s,]+[\(\[]?\s*(?:disc|disk|cd)\s*(?:\d{1,2}|one|two|three|four)\s*[\)\]]?\s*$",
    re.IGNORECASE,
)


def album_part_parent_titles(title: str | None) -> tuple[str, ...]:
    """Titles of the album that ``title`` may name a part of, longest first (0.7.31).

    A part of an album issued on its own carries the album's title plus a subtitle or a disc
    number: "Wheels of Fire: In the Studio" and "Wheels of Fire: Live at the Fillmore" (Cream's
    1968 double album "Wheels of Fire", each LP also issued apart), "Album - Disc 1", "Album
    (Disc 2)". Every title before a colon or spaced dash counts ("A: B: C" gives "A: B" and "A"),
    as does the title before a trailing disc number. Another bracketed part does not ("Car Wash
    (soundtrack)", "Album (Deluxe Edition)"). Only a candidate: the part rule
    (``ALBUM_PART_MARKER``) also needs a release group of exactly that title by the same act in
    the same year that carries the song.
    """

    text = " ".join((title or "").split())
    parents: list[str] = []
    for match in _ALBUM_PART_SEPARATOR.finditer(text):
        parents.append(text[: match.start()].strip())
    found = _ALBUM_PART_DISC.match(text)
    if found is not None:
        parents.append(found.group("main").strip(" ,-"))
    unique: list[str] = []
    for parent in sorted(parents, key=len, reverse=True):
        if (
            parent
            and re.search(r"\w", parent)
            and _fold_title(parent) != _fold_title(text)
            and all(_fold_title(parent) != _fold_title(other) for other in unique)
        ):
            unique.append(parent)
    return tuple(unique)


_LIVE_ALBUM_TITLE = re.compile(
    r"\b(?:unplugged|in concert|woodstock\b|dance craze|live (?:at|in|from|on)\b)|"
    r"[\(\[]live[\)\]]|\blive!?\s*$",
    re.IGNORECASE,
)


def looks_like_live_album_title(title: str | None) -> bool:
    """A concert album by its title ("Woodstock 94", "MTV Unplugged", "Live at ...") (0.7.9).

    Deliberately narrow: "Live Through This" and "Alive" are studio albums.
    """

    return bool(title and _LIVE_ALBUM_TITLE.search(title))


_REMIX_ALBUM_TITLE = re.compile(
    r"\b(?:remix(?:es|ed)?|re-mixed|megamix|mixes|you can dance|"
    r"(?:12\"|12\u2033|12-inch|12 inch|extended|club|dance) mix(?:es)?)(?!\w)",
    re.IGNORECASE,
)


def looks_like_remix_album_title(title: str | None) -> bool:
    """A remix album by its title ("Greatest Mixes", "You Can Dance", "Remixed") (0.7.10)."""

    return bool(title and _REMIX_ALBUM_TITLE.search(title))


def looks_like_compilation_title(title: str, *, soundtrack_titles: bool = True) -> bool:
    """Return whether a bounded album title carries a known secondary-release marker.

    0.7.73: with ``soundtrack_titles=False`` a title that only names a soundtrack ("The
    Bodyguard: Original Soundtrack Album") is not one: an act's own soundtrack album (rulings e
    and i) is that act's album under its full title.
    """

    normalized = _fold_title(title)
    if re.match(r"^\d{4}-\d{2}-\d{2}\s*:", normalized):
        # Date-and-venue titles are normally live archives/bootlegs, not original studio LPs.
        return True
    return (
        normalized in _COMPILATION_EXACT_TITLES
        or any(marker in normalized for marker in _COMPILATION_TITLE_MARKERS)
        or any(pattern.search(normalized) for pattern in _COMPILATION_TITLE_PATTERNS)
        or (
            soundtrack_titles
            and any(
                pattern.search(normalized) for pattern in _SOUNDTRACK_COMPILATION_TITLE_PATTERNS
            )
        )
    )


def title_is_catalog_identifier(title: str | None) -> bool:
    """Flag a bare long GTIN-shaped title for review, not as proof of a barcode.

    Catalogs can expose a UPC in the album-title field. A primary Album flag and
    release date do not resolve that ambiguity. Keep short numeric album titles
    and date-like eight-digit names outside this bounded automatic-only hold.
    GS1 check digits weight payload digits 3/1 from the right (modulo ten).
    """
    normalized = unicodedata.normalize("NFKC", title or "").strip()
    if re.fullmatch(r"[0-9]{12,14}", normalized) is None:
        return False
    total = sum(
        int(digit) * (3 if index % 2 == 0 else 1)
        for index, digit in enumerate(reversed(normalized[:-1]))
    )
    return (-total) % 10 == int(normalized[-1])


# Digits, optionally grouped by single spaces or dashes ("8 84501 28999 3", "5099-9-0").
_NUMBER_CODE = re.compile(r"[0-9]+(?:[ -][0-9]+)*")


def title_is_number_code(title: str | None, *, minimum_digits: int = 8) -> bool:
    """A value that is only a number code of at least ``minimum_digits`` digits (0.7.37).

    The wider form of ``title_is_catalog_identifier`` for values already written: a barcode
    with or without its groups or a valid check digit, or a bare catalog number. Short numbers
    are names ("1985", "90125", "311", "707"); an eight-digit calendar date (1900-2099) is a
    date, not a code.
    """

    normalized = unicodedata.normalize("NFKC", title or "").strip()
    if _NUMBER_CODE.fullmatch(normalized) is None:
        return False
    digits = re.sub(r"[^0-9]", "", normalized)
    if len(digits) < minimum_digits:
        return False
    return not (len(digits) == 8 and _is_calendar_date(digits))


def _is_calendar_date(digits: str) -> bool:
    year, month, day = int(digits[:4]), int(digits[4:6]), int(digits[6:])
    return 1900 <= year <= 2099 and 1 <= month <= 12 and 1 <= day <= 31


def title_requires_structured_original_album_verification(title: str) -> bool:
    """Return whether a short ambiguous title needs explicit online release-type proof."""

    return _fold_title(title) in _STRUCTURED_VERIFICATION_EXACT_TITLES


# 0.7.90 (ruling am): a title that names a stage work recorded as an album before any staging.
_CONCEPT_WORK_TITLE = re.compile(
    r"\b(?:rock\s+opera|an\s+opera|a\s+musical|musical\s+version|concept\s+album)\b",
    re.IGNORECASE,
)


# 0.7.90 (ruling aa): a title that presents the album as the act's best-of collection.
BEST_OF_TITLE = re.compile(
    r"\b(?:the\s+)?best\s+of\b|\bgreatest\s+hits\b|^the\s+best\b", re.IGNORECASE
)


def is_debut_best_of_candidate(release: MusicBrainzRelease, recording_artist: str | None) -> bool:
    """A release that may be the act's debut LP under a best-of title (0.7.90, ruling aa): an
    official Album credited to the act, titled "The Best of ..." (or "Greatest Hits"), typed
    Compilation by MusicBrainz or titled as one, with no other disfavoured type (live, remix,
    soundtrack ...). Whether it is the act's debut is research's (its tracks' first releases)."""

    if (release.primary_type or "").casefold() != "album" or non_original_release_status(
        release.status
    ):
        return False
    credit = " ".join((release.artist_credit or "").split())
    if not credit or _artist_key(credit) == "various artists":
        return False
    if not release_belongs_to_recording_artist(release, recording_artist):
        return False
    secondary = {item.casefold() for item in release.secondary_types}
    if (secondary - {"compilation"}) & _DISFAVORED_SECONDARY_TYPES:
        return False
    titles = [title for title in (release.title, release.release_group_title) if title]
    if not any(BEST_OF_TITLE.search(title) for title in titles):
        return False
    return "compilation" in secondary or any(
        looks_like_compilation_title(title) for title in titles
    )


def is_debut_singles_collection_candidate(
    release: MusicBrainzRelease, recording_artist: str | None
) -> bool:
    """A release that may be the act's debut LP of collected singles (0.7.91, ruling bk): an
    official Album credited to the act, typed Compilation by MusicBrainz or titled as one, with no
    other disfavoured type. Whether it is the act's debut is research's."""

    if (release.primary_type or "").casefold() != "album" or non_original_release_status(
        release.status
    ):
        return False
    credit = " ".join((release.artist_credit or "").split())
    if not credit or _artist_key(credit) == "various artists":
        return False
    if not release_belongs_to_recording_artist(release, recording_artist):
        return False
    secondary = {item.casefold() for item in release.secondary_types}
    if (secondary - {"compilation"}) & _DISFAVORED_SECONDARY_TYPES:
        return False
    titles = [title for title in (release.title, release.release_group_title) if title]
    return "compilation" in secondary or any(
        looks_like_compilation_title(title) for title in titles
    )


# 0.7.91 (ruling be): "<label or artist> Presents <group>" names a label showcase.
_SHOWCASE_TITLE = re.compile(r"^(?P<presenter>.+?)\s+presents:?\s+(?P<group>.+)$", re.IGNORECASE)


def showcase_group_name(release: MusicBrainzRelease) -> str | None:
    """The group a label showcase album presents ("Nas & Ill Will Records Presents QB's Finest":
    "QB's Finest"), or None."""

    for title in (release.release_group_title, release.title):
        match = _SHOWCASE_TITLE.match(" ".join((title or "").split()))
        if match:
            return match.group("group").strip()
    return None


def is_showcase_group_album(release: MusicBrainzRelease, recording_artist: str | None) -> bool:
    """A label showcase album credited to a group name that is the song's act (0.7.91, ruling
    be): an official Album typed Compilation (or titled as one), with no other disfavoured type,
    whose title presents a group ("... Presents QB's Finest") that is the recording's act, or that
    MusicBrainz credits to the act itself. Not Various Artists."""

    if (release.primary_type or "").casefold() != "album" or non_original_release_status(
        release.status
    ):
        return False
    secondary = {item.casefold() for item in release.secondary_types}
    if (secondary - {"compilation"}) & _DISFAVORED_SECONDARY_TYPES:
        return False
    group = showcase_group_name(release)
    if group is None or not recording_artist:
        return False
    titles = [title for title in (release.title, release.release_group_title) if title]
    if "compilation" not in secondary and not any(
        looks_like_compilation_title(title) for title in titles
    ):
        return False
    act = _possessive_free_key(_primary_credit_name(recording_artist))
    presented = _possessive_free_key(group)
    # The group the title presents is the song's act (a possessive "QB's Finest" is "QB Finest");
    # MusicBrainz may credit such an album to Various Artists, to the presenter or to the group.
    return bool(
        act
        and presented
        and (presented == act or presented.removeprefix("the ") == act.removeprefix("the "))
    )


def _possessive_free_key(value: str) -> str:
    # The artist key without a possessive's "s" ("QB's Finest" and "QB Finest" are one name).
    return " ".join(word for word in _artist_key(value).split() if word != "s")


def _primary_credit_name(credit: str) -> str:
    """The first credited name of a credit ("QB Finest feat. Nas" -> "QB Finest")."""

    return re.split(
        r"\s+(?:feat\.?|featuring|ft\.?|with|&|and|x)\s+|,\s*", credit.strip(), maxsplit=1
    )[0]


def is_concept_album(release: MusicBrainzRelease, recording_artist: str | None) -> bool:
    """A concept album or rock opera credited to its writers, not to the song's performer
    (0.7.90, ruling am): Chess (1984, Benny Andersson, Tim Rice & Björn Ulvaeus; Murray Head "One
    Night in Bangkok"), Jesus Christ Superstar (1970, Andrew Lloyd Webber & Tim Rice; Murray Head
    "Superstar").

    An official Album without a compilation, live, remix, soundtrack or other disfavoured type,
    whose credit is known, is not Various Artists and does not own the recording
    (``release_belongs_to_recording_artist``), and names several writers (two names or more), or
    one name with a title that names the work ("Jeff Wayne's Musical Version of ...").
    """

    if (release.primary_type or "").casefold() != "album" or non_original_release_status(
        release.status
    ):
        return False
    if {item.casefold() for item in release.secondary_types} & _DISFAVORED_SECONDARY_TYPES:
        return False
    credit = " ".join((release.artist_credit or "").split())
    if not credit or not recording_artist or _artist_key(credit) == "various artists":
        return False
    if release_belongs_to_recording_artist(release, recording_artist):
        return False
    names = credit_name_count(release)
    if names is not None and names >= 2:
        return True
    if names is None and _CREDIT_NAME_JOINER.search(credit):
        # An old cache's joined credit ("Andrew Lloyd Webber & Tim Rice"): several names, or one
        # act's name with a joiner; the work's title decides.
        return bool(
            _CONCEPT_WORK_TITLE.search(release.title or "")
            or _CONCEPT_WORK_TITLE.search(release.release_group_title or "")
            or _credit_has_several_names(credit)
        )
    return bool(
        _CONCEPT_WORK_TITLE.search(release.title or "")
        or _CONCEPT_WORK_TITLE.search(release.release_group_title or "")
    )


def _credit_has_several_names(credit: str) -> bool:
    """A joined credit of two or more people's names ("A B & C D", "A B, C D & E F"): every
    part has two words or more, so "Earth, Wind & Fire" or "Simon & Garfunkel" are one act."""

    parts = [part.strip() for part in re.split(r"\s*(?:,|&|\band\b)\s*", credit) if part.strip()]
    return len(parts) >= 2 and all(len(part.split()) >= 2 for part in parts)


def various_artists_release_credit(release: MusicBrainzRelease) -> bool:
    """The release is credited to Various Artists (0.7.92: a proposal of such a
    release keeps album artist Various Artists, never the performer)."""

    return bool(release.artist_credit) and _artist_key(release.artist_credit or "") in {
        "various artists",
        "various artist",
        "various",
    }


def release_belongs_to_recording_artist(
    release: MusicBrainzRelease,
    recording_artist: str | None,
) -> bool:
    """Return whether release credit can reasonably own the resolved recording."""

    if not recording_artist or not release.artist_credit:
        return True
    release_key = _artist_key(release.artist_credit)
    recording_key = _artist_key(recording_artist)
    if not release_key or not recording_key or release_key == "various artists":
        return False
    if release_key == recording_key:
        return True
    # A leading article is not identity: "Four Aces feat. Al Alberts" owns The Four Aces'
    # 1953 single. "con" is the Italian pressing's "with".
    release_key = release_key.removeprefix("the ")
    recording_key = recording_key.removeprefix("the ")
    if release_key == recording_key:
        return True
    connectors = {"and", "feat", "featuring", "ft", "with", "presents", "introducing", "con"}
    raw_release_tokens = set(release_key.split())
    raw_recording_tokens = set(recording_key.split())
    release_tokens = raw_release_tokens - connectors
    recording_tokens = raw_recording_tokens - connectors
    return bool(
        release_tokens
        and recording_tokens
        and bool((raw_release_tokens | raw_recording_tokens) & connectors)
        and (release_tokens.issubset(recording_tokens) or recording_tokens.issubset(release_tokens))
    )


def proposal_requires_original_album_recheck(
    album: str | None,
    query_summary: str,
    *,
    provider: str | None = None,
) -> bool:
    """Reject missing, collection-like, or pre-policy persisted album proposals.

    0.7.36: the values written to a byte-identical twin (provider ``written-twin``) were already
    reviewed and written; research cannot re-derive them, so they never need a recheck.
    """

    if provider == WRITTEN_TWIN_PROVIDER:
        return False
    provider_requires_album = provider in {
        "acoustid+musicbrainz",
        "musicbrainz-deep-research",
        "independent-original-album",
        "Filename only · Deep Research fallback",
        "Filename + duration · Deep Research fallback",
    }
    missing_album = album is None or album.strip() in {"", "-", "—"}
    # 0.7.16: a soundtrack or compilation that current Deep Research proposed on purpose as the
    # song's first release (VA-original policy, 0.7.8) is not an unproven collection. Treating it
    # as one made Full Auto research it again on every pass and dropped manual approvals of it.
    deliberate_va_original = (
        VA_ORIGINAL_MARKER in query_summary and ORIGINAL_ALBUM_VERIFICATION_MARKER in query_summary
    )
    # 0.7.73: so is the act's own hits collection that first released a brand-new song (ruling
    # c), and the act's own soundtrack album under its soundtrack title (rulings e and i).
    deliberate_collection = bool(
        ORIGINAL_ALBUM_VERIFICATION_MARKER in query_summary
        and (
            HITS_COLLECTION_DEBUT_MARKER in query_summary
            # 0.7.90 (ruling aa): the act's debut LP titled as a best-of collection.
            or DEBUT_BEST_OF_ALBUM_MARKER in query_summary
            or (
                (
                    ARTIST_SOUNDTRACK_MARKER in query_summary
                    or MIXED_CREDIT_SOUNDTRACK_MARKER in query_summary
                    # 0.7.90 (ruling ah): a Various Artists soundtrack the act leads.
                    or VA_SOUNDTRACK_LEAD_ACT_MARKER in query_summary
                )
                and album is not None
                and not looks_like_compilation_title(album, soundtrack_titles=False)
            )
        )
    )
    collection_album = bool(
        album
        and looks_like_compilation_title(album)
        and not deliberate_va_original
        and not deliberate_collection
    )
    ambiguous_album = bool(album and title_requires_structured_original_album_verification(album))
    summary = query_summary.casefold()
    structured_ambiguous_album = bool(
        ambiguous_album
        and ORIGINAL_ALBUM_VERIFICATION_MARKER in query_summary
        and (
            "canonical primary album release context" in summary
            or "independent studio album proof v1" in summary
            or "exact musicbrainz artist-album classification" in summary
        )
    )
    obsolete_deep_research = bool(
        provider in {"musicbrainz-deep-research", "independent-original-album"}
        and ORIGINAL_ALBUM_VERIFICATION_MARKER not in query_summary
    )
    return (
        (provider_requires_album and missing_album)
        or collection_album
        or title_is_catalog_identifier(album)
        or (ambiguous_album and not structured_ambiguous_album)
        or obsolete_deep_research
    )


def _fold_title(value: str) -> str:
    value = value.translate(_TITLE_DASH_TRANSLATION)
    return " ".join(
        unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().split()
    ).casefold()


def _artist_key(value: str) -> str:
    normalized = (
        " ".join(fold_latin_diacritics(value).split())
        .casefold()
        .replace("&", " and ")
        .replace("+", " and ")
    )
    return " ".join(
        "".join(character if character.isalnum() else " " for character in normalized).split()
    )


def original_album_rank_bonus(
    release: MusicBrainzRelease | None,
    *,
    recording_artist: str | None = None,
) -> float:
    """Reward sourced artist-album context without overpowering recording identity."""

    if release is None or is_compilation_context(release, recording_artist=recording_artist):
        return 0.0
    primary = release.primary_type.casefold() if release.primary_type else None
    if primary == "album":
        return 0.14
    if primary is None and not release.secondary_types:
        return 0.10
    return 0.03


def is_original_single_context(
    release: MusicBrainzRelease,
    *,
    recording_artist: str | None = None,
) -> bool:
    """Accept an official artist single/EP only when no original album can be proven.

    Some recordings debuted outside an LP. Treating every such track as unresolved pushes
    research toward later box sets and opaque collections. Callers must still prefer a verified
    primary album whenever one exists.
    """

    primary = release.primary_type.casefold() if release.primary_type else None
    return bool(
        primary in {"single", "ep"}
        and (release.status is None or release.status.casefold() == "official")
        and not is_compilation_context(release, recording_artist=recording_artist)
    )


def is_chronologically_plausible_original_album(
    release: MusicBrainzRelease,
    *,
    releases: tuple[MusicBrainzRelease, ...],
    recording_artist: str | None = None,
    maximum_single_to_album_years: int | None = None,
    maximum_original_edition_years: int | None = None,
    song_on_original_album_proven: bool = False,
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
) -> bool:
    """Reject an album whose group contains this recording only through later reissues.

    A deluxe/expanded/international reissue bonus track did not appear on the original album,
    so the group's first-release date must not be inherited. Catalog proof that the *song* is on
    the album in its original year (a structured originating statement, or an exact store album
    track on an original-year collection) lifts that rule: MusicBrainz often files remasters as
    separate recordings linked only to the reissue.

    Under the later-album single policy an album that collected an earlier single is the
    original album however late it came; the old policy capped that gap at five years.

    0.7.73: ``policy`` decides the three choices (``album_choice_single_later_album``,
    ``album_choice_late_edition_years``, ``album_choice_edit_album``); the two maximums, when
    given, override its years.

    0.7.84 (ruling r, ``album_choice_single_much_later_album=keep_single``): an album of this
    recording more than ``album_choice_much_later_album_years`` after its own single is not its
    album, also under the later-album single policy: the single stays the album (Bobby Helms
    "Jingle Bell Rock", the 1957 single, not the 1970 album). ``later_album`` keeps the 0.7.73
    rule (the album, held for Review unless a catalog proves it).
    """

    late_years = (
        policy.late_edition_years
        if maximum_original_edition_years is None
        else maximum_original_edition_years
    )
    if not (
        song_on_original_album_proven and policy.edit_album == "parent_album"
    ) and _recording_only_on_late_editions(release, releases=releases, maximum_years=late_years):
        return False
    if (
        policy.single_later_album == "later_album"
        and policy.single_much_later_album == "later_album"
    ):
        return True
    if maximum_single_to_album_years is None:
        maximum_single_to_album_years = policy.much_later_album_years
    candidate_year = _release_year(release.release_group_first_release_date or release.date)
    if candidate_year is None:
        return True
    anchor_years = [
        year
        for item in releases
        if is_original_single_context(item, recording_artist=recording_artist)
        and (year := _release_year(item.release_group_first_release_date or item.date)) is not None
    ]
    if not anchor_years:
        return True
    return candidate_year <= min(anchor_years) + maximum_single_to_album_years


def earliest_original_single_year(
    releases: tuple[MusicBrainzRelease, ...],
    *,
    recording_artist: str | None = None,
) -> int | None:
    """Year of the earliest official artist single/EP carrying this recording, if any."""

    years = [
        year
        for release in releases
        if is_original_single_context(release, recording_artist=recording_artist)
        and (year := _release_year(release.release_group_first_release_date or release.date))
        is not None
    ]
    return min(years) if years else None


def earlier_compilation_debut(
    original_release_date: str | None,
    releases: tuple[MusicBrainzRelease, ...],
    *,
    recording_artist: str | None = None,
    candidate_release_group_id: str | None = None,
) -> MusicBrainzRelease | None:
    """Return the earliest compilation/soundtrack/tribute carrying this recording a year
    or more before the proposed album, if any.

    Such a recording debuted outside the artist album (a tribute or charity cut, a film
    song); the artist album may be a later home, so automatic approval is not safe. Same-
    year hit compilations are ignored because singles routinely precede the album.
    """

    candidate_year = _release_year(original_release_date)
    if candidate_year is None:
        return None
    earlier: list[tuple[int, MusicBrainzRelease]] = []
    for release in releases:
        if release.release_group_id is not None and (
            release.release_group_id == candidate_release_group_id
        ):
            continue
        if non_original_release_status(release.status) or not is_compilation_context(
            release, recording_artist=recording_artist
        ):
            continue
        years = [
            year
            for value in (release.release_group_first_release_date, release.date)
            if (year := _release_year(value)) is not None
        ]
        if years and min(years) <= candidate_year - 1:
            earlier.append((min(years), release))
    return min(earlier, key=lambda item: (item[0], item[1].release_id))[1] if earlier else None


def recording_only_on_late_editions(
    release: MusicBrainzRelease,
    *,
    releases: tuple[MusicBrainzRelease, ...],
    maximum_years: int = 1,
) -> bool:
    """Public form of the late-edition test used by the original-album chronology rule."""

    return _recording_only_on_late_editions(release, releases=releases, maximum_years=maximum_years)


def _recording_only_on_late_editions(
    release: MusicBrainzRelease,
    *,
    releases: tuple[MusicBrainzRelease, ...],
    maximum_years: int,
) -> bool:
    """Return whether every recording-linked edition of this group is a much later reissue.

    An undated edition, or one within ``maximum_years`` of the group's first release, keeps the
    benefit of the doubt, so ordinary album tracks and same-era regional editions are unaffected.
    """

    group_year = _release_year(release.release_group_first_release_date)
    if group_year is None or release.release_group_id is None:
        return False
    for item in (release, *releases):
        if item.release_group_id != release.release_group_id:
            continue
        edition_year = _release_year(item.date)
        if edition_year is None or edition_year - group_year <= maximum_years:
            return False
    return True


def earlier_current_soundtrack_context(
    candidate_release: MusicBrainzRelease,
    *,
    releases: tuple[MusicBrainzRelease, ...],
    current_album: str | None,
) -> MusicBrainzRelease | None:
    """Find a clearly earlier soundtrack album in the exact-recording release context.

    Music written for a film can debut on its soundtrack before a later artist album. Because
    every item in ``releases`` belongs to the same MusicBrainz recording, an official soundtrack
    row is recording-level chronology rather than folder/Plex context. When ``current_album`` is
    supplied, the soundtrack title must also match it; callers may omit that check after a prior
    bad mutation changed the current Album. This fail-closed signal never makes generic
    compilations eligible.
    """

    candidate_date = _release_date_parts(
        candidate_release.release_group_first_release_date or candidate_release.date
    )
    if candidate_date is None:
        return None
    matches: list[tuple[tuple[int, ...], MusicBrainzRelease]] = []
    for release in releases:
        secondary = {item.casefold() for item in release.secondary_types}
        primary = release.primary_type.casefold() if release.primary_type else None
        release_date = _release_date_parts(release.release_group_first_release_date or release.date)
        titles = (release.title, release.release_group_title or "")
        if (
            release.release_id == candidate_release.release_id
            or "soundtrack" not in secondary
            # 0.7.73: the act's own soundtrack album (rulings e and i) is its earlier album, which
            # the earlier-album guards weigh, not a soundtrack debut.
            or getattr(release, "artist_soundtrack", None) is not None
            or primary != "album"
            or (release.status is not None and release.status.casefold() != "official")
            or release_date is None
            or not _date_is_clearly_earlier(release_date, candidate_date)
            or (
                current_album is not None
                and max(_album_similarity(current_album, title) for title in titles) < 0.80
            )
        ):
            continue
        matches.append((release_date, release))
    return min(matches, key=lambda item: (item[0], item[1].release_id))[1] if matches else None


# Titles that name a film, show or cast recording (0.7.19): "Any Given Sunday: Music From The
# Motion Picture", "Saw IV: Music From And Inspired By Saw IV", "Hannah Montana: The Movie". A
# bare "Music from ..." is not enough ("Music from Big Pink" is The Band's studio album).
_SOUNDTRACK_TITLE = re.compile(
    r"\bsoundtracks?\b|\bmotion picture\b|\boriginal score\b|\bost\b|"
    r"\bmusic from and inspired by\b|"
    r"\bmusic from (?:the )?(?:film|movie|original|television|tv)\b|"
    r"\bfrom the (?:film|movie|motion picture|television series)\b|\bthe movie\b|"
    r"\boriginal (?:broadway |london |off-broadway )?cast\b",
    re.IGNORECASE,
)


def looks_like_soundtrack_title(title: str | None) -> bool:
    """Whether an album title names a film, show or cast soundtrack (0.7.19)."""

    return bool(title and _SOUNDTRACK_TITLE.search(unicodedata.normalize("NFKC", title)))


def soundtrack_date_comes_first(
    soundtrack_date: str | None, album_date: str | None, *, ties: bool = True
) -> bool:
    """A soundtrack dated ``soundtrack_date`` came before, or with, an album (0.7.19).

    The dates compare at the precision both share, and a tie goes to the soundtrack as in the
    VA-original order: "2000-01-04" comes before "2000-09-26", and "1980-06" against a
    year-only "1980" cannot be ordered, so the soundtrack may be the first release. Only an
    album provably earlier ("1980-05" against "1980-06") keeps the artist album first. With
    ``ties=False`` only a soundtrack provably earlier counts (for callers without the dossier's
    more precise dates).
    """

    soundtrack_parts = _release_date_parts(soundtrack_date)
    album_parts = _release_date_parts(album_date)
    if soundtrack_parts is None or album_parts is None:
        return False
    if not ties:
        return _date_is_clearly_earlier(soundtrack_parts, album_parts)
    return not _date_is_clearly_earlier(album_parts, soundtrack_parts)


def most_precise_album_date(dates: tuple[str | None, ...]) -> str | None:
    """The most precise of ``dates`` in the first date's year (0.7.19).

    The first date is the proposal's written original date, the authority for the year. A
    MusicBrainz release-group date of that year may add the month and day that a catalog
    precision reduction removed from the written date ("2000" -> "2000-09-26").
    """

    # A "YYYY-01-01" date is a catalog's year-only placeholder.
    years = (value[:4] if value and value.endswith("-01-01") else value for value in dates)
    parsed = [(value, _release_date_parts(value)) for value in years if value]
    usable = [(value, parts) for value, parts in parsed if parts is not None]
    if not usable:
        return None
    year = usable[0][1][0]
    return max(
        ((value, parts) for value, parts in usable if parts[0] == year),
        key=lambda item: len(item[1]),
    )[0]


_EVIDENCE_ALBUM_DATE = re.compile(
    r"(?:release-group first release|album's sourced original release date is) "
    r"(\d{4}(?:-\d{2}){0,2})\b"
)


def album_dates_in_evidence(summaries: tuple[str, ...]) -> tuple[str, ...]:
    """Album first-release dates stated by dossier evidence (0.7.19).

    MusicBrainz release chronology ("release-group first release 2000-09-26") and catalog album
    evidence ("The album's sourced original release date is 1996-10-14"). A catalog's
    "YYYY-01-01" is a year-only placeholder and counts as the year.
    """

    dates: list[str] = []
    for summary in summaries:
        for match in _EVIDENCE_ALBUM_DATE.finditer(summary):
            value = match.group(1)
            dates.append(value[:4] if value.endswith("-01-01") else value)
    return tuple(dates)


def soundtrack_source_predates_album(
    *,
    source_album: str | None,
    source_date: str | None,
    album: str | None,
    album_dates: tuple[str | None, ...],
    ties: bool = True,
) -> bool:
    """The file's own soundtrack album came out before the proposed artist album (0.7.19).

    Library policy: a song first released on a various-artists soundtrack keeps that soundtrack.
    The file's tags name the soundtrack (by its title) and date it; unless the proposed album
    provably came first (``soundtrack_date_comes_first``), the artist album may not be the
    song's first release. Example: Mystikal "Jump" on *Any Given Sunday: Music From The
    Motion Picture* (2000-01-04) against *Let's Get Ready* (2000-09-26), whose written date a
    catalog had reduced to "2000". The act's own soundtrack album counts too: it is then the
    act's first album with the song. The same album under a longer title (*Purple Rain (Music
    From the Motion Picture)* / *Purple Rain*, *Set It Off: Music From ...* / *Set It Off*) is
    not a different release.
    """

    if not album or not source_album or not looks_like_soundtrack_title(source_album):
        return False
    if any(
        _album_similarity(left, right) >= 0.80
        for left in (source_album, _album_title_core(source_album))
        for right in (album, _album_title_core(album))
    ):
        return False
    return soundtrack_date_comes_first(source_date, most_precise_album_date(album_dates), ties=ties)


def _album_title_core(title: str) -> str:
    """An album title before its subtitle: "Any Given Sunday: Music From ..." -> "Any Given
    Sunday"."""

    core = re.split(r"\s*[:\u2236(\[]|\s+[-\u2013\u2014]\s+", title, maxsplit=1)[0].strip()
    return core or title


def _release_date_parts(value: str | None) -> tuple[int, ...] | None:
    if value is None:
        return None
    parts = value.split("-")
    if not 1 <= len(parts) <= 3 or any(not part.isdigit() for part in parts):
        return None
    parsed = tuple(int(part) for part in parts)
    if not 1000 <= parsed[0] <= 9999:
        return None
    if len(parsed) >= 2 and not 1 <= parsed[1] <= 12:
        return None
    if len(parsed) == 3 and not 1 <= parsed[2] <= 31:
        return None
    return parsed


def _date_is_clearly_earlier(left: tuple[int, ...], right: tuple[int, ...]) -> bool:
    shared_precision = min(len(left), len(right))
    return left[:shared_precision] < right[:shared_precision]


def _release_year(value: str | None) -> int | None:
    if value is None or len(value) < 4 or not value[:4].isdigit():
        return None
    year = int(value[:4])
    return year if 1000 <= year <= 9999 else None


def has_original_album_context(
    releases: tuple[MusicBrainzRelease, ...],
    *,
    recording_artist: str | None = None,
) -> bool:
    """Return whether enrichment found a non-compilation artist album."""

    return any(
        original_album_rank_bonus(release, recording_artist=recording_artist) >= 0.10
        for release in releases
    )


def _policy_confidence(
    release: MusicBrainzRelease,
    *,
    policy: OriginalAlbumPolicy,
    current_album: str | None,
    recording_artist: str | None,
) -> float:
    # Sum fixed weights in exact hundredth units before converting once. Repeated binary
    # addition of 0.04 stored an intended 0.45 as 0.44999999999999996, below its policy gate.
    # The user-edition similarity term remains continuous; no score quantization is added.
    score_units = 24.0
    score_units += 4.0 if release.status and release.status.casefold() == "official" else 0.0
    score_units += 4.0 if release.date else 0.0
    score_units += 4.0 if release.release_group_first_release_date else 0.0
    if policy == "earliest_album":
        score_units += max(
            0.0,
            13.0 - 4.0 * _album_class(release, recording_artist=recording_artist),
        )
    elif policy == "earliest_release":
        score_units += 8.0 if release.date else 0.0
    else:
        score_units += 13.0 * _album_similarity(current_album, release.title)
    return max(0.0, min(0.49, score_units / 100.0))


def _policy_summary(
    release: MusicBrainzRelease,
    *,
    policy: OriginalAlbumPolicy,
    current_album: str | None,
    recording_artist: str | None,
) -> str:
    if policy == "earliest_album":
        classification = (
            "primary album"
            if _album_class(release, recording_artist=recording_artist) == 0
            else "non-primary context"
        )
        return (
            f"Earliest-album policy classified this as {classification}; release-group first date "
            f"is {release.release_group_first_release_date or 'unknown'} and edition date is "
            f"{release.date or 'unknown'}."
        )
    if policy == "earliest_release":
        return (
            f"Earliest-release policy uses edition date {release.date or 'unknown'} before release "
            "type."
        )
    similarity = _album_similarity(current_album, release.title)
    return (
        f"User-edition policy compared the existing album with this release title; existing album "
        f"similarity is {similarity:.2f}."
    )


def _album_similarity(current_album: str | None, candidate_album: str) -> float:
    if not current_album:
        return 0.0
    return SequenceMatcher(
        None,
        current_album.casefold().strip(),
        candidate_album.casefold().strip(),
    ).ratio()
