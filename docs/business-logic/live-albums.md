# Live albums

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Edits, longer takes, remixes and re-recordings](edits-remixes-and-re-recordings.md) · Next: [Dates and date precision](dates-and-date-precision.md)

A file from a live album never gets a studio album automatically. Research recognises a live
source when the album's title says so, when an opened recording's release of that title is typed
Live, when one cached album search finds the act's release group of that title typed Live, or when
a recording the fingerprint names sits on that live album (`LIVE_SOURCE_MARKER`,
`_tagged_album_is_live`, `fingerprint_live_album_score`). A proposal whose recording the
fingerprint names is exempt; when the fingerprint names a recording on the live album, it must
name the proposed recording at least as strongly. See
[Edits, longer takes, remixes and
re-recordings](../album-choice-rules/edits-remixes-and-re-recordings.md#edits-longer-takes-remixes-and-re-recordings).

A proposal of another album is then marked *file comes from a live album; proposal is a studio
release v1*. It is never strong, and no Full Auto route writes its album: the identity route keeps
the release (writing at most title, artist and composer), and a held track is recorded *Kept
current: live or remix source*.

<a id="tagged-live-album"></a>

## Live albums no opened recording carries

Research may open only the studio recording of a concert track, and the studio recording is not on
the concert album, so the opened releases cannot show that the file's album is live. For example,
The Band "It Makes No Difference" tagged *The Last Waltz* (1978, the 1976 concert, 410.0 s) without
a fingerprint would go to *Northern Lights – Southern Cross* (1975): the studio take's 392.8 s is
+17.2 s away, inside the 31.4 s duration tolerance. Jimi Hendrix "Straight Ahead" tagged *Stages*
(1991, a live box set) would go to *The Cry of Love* (1971) the same way.

| Rule | Behaviour |
|---|---|
| When research asks (`DeepResearchService._tagged_album_is_live`) | The file's album is set, its title does not already say "live" (`looks_like_live_album_title`), it is the act's own album (not a compilation or soundtrack title, not a "Various Artists" album artist), no opened recording has a release or release group of that title (its type is then known, and a Live one marks it through the opened releases), and an opened recording of the act is not one the file's fingerprint names |
| The question | One album search by the album's title and the act (`search_album_release_groups`, limit 5): the shared, cached release-group answer the proposed-album classification reads. Live when a group of exactly that title (without a trailing qualifier) by the act has MusicBrainz secondary type Live. A failed search marks nothing |
| The mark | Every proposal of another album (not the file's own, not another Live group or live title) whose recording the fingerprint does not name gets *file comes from a live album; proposal is a studio release v1* (`_with_live_source_marker(..., tagged_live_album=True)`). A recording the fingerprint names is the file's audio: its tags' album is wrong, and the proposal stands |

Albums this recognises as live include The Band *The Last Waltz*, Jimi Hendrix *Stages*, Rainbow
*On Stage* (the *Man on the Silver Mountain* medley) and *Soundboard Archives 1976*, and Michael
Schenker Group *Unforgiven World Tour*. Resolver `28-tagged-live-album`.

Limitations: a live album MusicBrainz does not type Live (or files under another title) is not
recognised, nor one by a credit the album search does not match. AcoustID identification needs
none of this: its proposals are the fingerprint's recordings.

<a id="fingerprint-live-album"></a>

## A live album the fingerprint names

AcoustID can return a concert recording together with a weaker match that also lists the studio
recording. For example, Moody Blues "The Voice" (328.1 s) tagged *A Night At Red Rocks* (1993-03-09,
track 8 of 15) would go to *Long Distance Voyager* (1981), recording a05c5058, 316.6 s (+11.5 s,
inside the 25.3 s tolerance). MusicBrainz titles the release and the album group "A Night at Red
Rocks", exactly the tags' album, so no title rule applies and the album search above is never asked.

AcoustID returned the concert recording c57eab89 alone with score 1.0 (328.4 s, only on *A Night at
Red Rocks*, typed Live) and a 0.974 match that lists both c57eab89 and the studio recording. Both
became fingerprint leads; research opened the studio one first (it has an album hint, a live album
gives none) and stopped at its album, which counted as confirmed by the fingerprint through the
weaker match.

| Rule | Behaviour |
|---|---|
| The score (`fingerprint_live_album_score`) | The fingerprint's stored AcoustID matches, best score first (at most 12): the first recording that agrees with the file's title and act, does not conflict with its length and has a release or album group titled as the file's album (without a trailing qualifier, `album_title_key`) typed Live gives its score. Recordings are read without a request: opened, read by the fingerprint step, or cached |
| When research asks (`DeepResearchService._tagged_live_fingerprint_leads`) | The file's album is set, its title does not already say "live", no opened recording already shows it live (the opened releases mark those), and the fingerprint has leads |
| The answer | The file's album is a live album of the act (no album search is needed), and only the fingerprint leads named at least as strongly as that recording still exempt a proposal of another album from *file comes from a live album; proposal is a studio release v1*. A tie (one AcoustID match naming both) keeps the exemption of a recording the fingerprint names |

<details>
<summary>Examples: marked and tied</summary>

Marked when researched again: Moody Blues "The Voice"; Talking Heads "Once in a Lifetime" tagged
*Stop Making Sense* for *Remain in Light* (0.973 against 0.943); and three whose recording the
fingerprint does not name at all: Tangerine Dream "Marakesh" tagged *East* for *Optical Race*,
Albert King "Blues At Sunrise" tagged *Live Wire / Blues Power*, Dixie Dregs "Cruise Control"
tagged *Bring 'Em Back Alive* for *Free Fall*.

Ties stay unmarked: Peter Frampton "Show Me the Way" tagged *Frampton Comes Alive!*, The J. Geils
Band "First I Look at the Purse" (*"Live" Full House*), Sting "Fields of Gold", The Rolling Stones
"You Can't Always Get What You Want" (*Flashpoint*), Alabama Shakes "Hold On" and EMF "Search and
Destroy".

</details>

No resolver: a saved run has no signal for it short of reading the fingerprint matches and the
cache, so a saved proposal changes when research runs again (`library.deep_research` on request).
Limitations: a concert recording the cache does not hold is not read (AcoustID identification
usually opened it before research); a tie is decided by the audio alone.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Edits, longer takes, remixes and re-recordings](edits-remixes-and-re-recordings.md) · Next: [Dates and date precision](dates-and-date-precision.md)
