<a id="hits-collections"></a>
# Hits and career collections

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Editions: bonus tracks, special, deluxe and later editions](editions.md) · Next: [Earlier albums, much later albums and reused proposals](earlier-and-later-albums.md)

An act's hits or career collection is not a song's original album, even when MusicBrainz types it
Album with no secondary type. Research detects such collections from their tracklists, and rules
decide when a collection still takes a song: a brand-new song, a new recording, a remix or a radio
edit first released there. See [Hits collections, compilations and B-sides
collections](../album-choice-rules/hits-and-compilations.md#hits-collections-compilations-and-b-sides-collections).

| Situation | Default | Setting |
|---|---|---|
| A MusicBrainz "Album" that collects hits | Not counted as the song's album | [`album_choice_hits_collection_album`](settings/albums.md#setting-album-choice-hits-collection-album) |
| A brand-new song on the act's hits collection | The collection, for Review | [`album_choice_hits_collection_debut`](settings/albums-compilations.md#setting-album-choice-hits-collection-debut) |
| A new song's single shortly before the act's hits collection, never on a regular album | The single | [`album_choice_single_before_hits_collection`](settings/albums-compilations.md#setting-album-choice-single-before-hits-collection) |
| A new song's single and the hits collection that introduced it, in one year and not orderable by date | The single (Kenny Rogers "Lady", 1980) | [`album_choice_unordered_single_hits_collection`](settings/albums-compilations.md#setting-album-choice-unordered-single-hits-collection) |
| A new recording the fingerprint names, first released on the act's hits, re-recordings or box-set collection | That collection, for Review | [`album_choice_collection_new_recording`](settings/albums-compilations.md#setting-album-choice-collection-new-recording) |
| A remix first released on the act's hits collection | That collection (the new-recording rule), never a "brand-new song" of it | [`album_choice_collection_remix`](settings/albums.md#setting-album-choice-collection-remix) |
| A single's radio edit of a track the act's own collection added only in a later edition | The collection, dated by the later-main-edition rule (Baz Luhrmann "Everybody's Free (To Wear Sunscreen)") | [`album_choice_radio_edit_collection`](settings/albums.md#setting-album-choice-radio-edit-collection) |
| A radio edit the rule above would move to the act's collection | A recording of its own: the collection only when its edition carries the same edit (the fingerprint names it, or its length fits); otherwise the edit keeps its own first release, with `rule_conflict` evidence | [`album_choice_radio_edit_recording`](settings/albums.md#setting-album-choice-radio-edit-recording) |
| A later Various Artists hits, budget or reissue compilation (the 2001 "Pure 80's" for a 1980s single) | Never settled by an agreement of tags, copies or twins (`a later hits, budget or reissue compilation is no album an agreement settles v1`): Review | fixed |

**Detection.** An album proposal (not a single, soundtrack or compilation original) is the act's
hits or career collection (`_tracklist_collects_earlier`, resolver `25-hits-collection`, read with
the release positions from the edition browse research already makes) when its standard tracklist
meets one of the conditions below. The standard tracklist is a first-year edition with the fewest
tracks and at least six (`_standard_tracklist`); the proposed release when it is one.

| Evidence | Rule |
|---|---|
| Mostly earlier | More than half of its tracks (one per recording) are earlier: the recording was first released, or the act released a single titled for the track, two or more years before the album (`HITS_COLLECTION_EARLIER_YEARS = 2`) |
| Spans many years | At least a third of its tracks are earlier, from three or more different years (`HITS_COLLECTION_DISTINCT_YEARS = 3`), the oldest eight or more years before the album (`MATERIALLY_EARLIER_ORIGINAL_YEARS = 8`) |

- A track's recording counts by its MusicBrainz first release date. The act's singles (either side
  of a two-sided single, the title without a trailing annotation) count only for an album dated
  1966 or earlier (`PRE_LP_ERA_LAST_ALBUM_YEAR`), whose tracks MusicBrainz often files as
  recordings of their own; they are read once per act (`artist_singles`, at most two pages of 100,
  cached 30 days). `HITS_COLLECTION_MINIMUM_TRACKS = 6`.
- Such a proposal gets *album collects the act's earlier recordings v1* (`HITS_COLLECTION_MARKER`),
  is never written by Full Auto (canonical release, catalog album and same-album date routes), and
  ranks below an earlier release of the song among the proposals: an earlier album, or its single,
  also when no album carries the song.
- A saved marked proposal is no saved original album for a reused copy.
- When no earlier release is proposed, the collection stays the first proposal, held for Review.

Example: MusicBrainz types *Fats Domino Swings* (1959, the "12,000,000 Records" LP of his earlier
singles), Tito Puente's *Oye como va* (1994) and Dave Bartholomew's *Jump Children* (1983) Album
with no secondary type. Without detection, Fats Domino "Ain't That a Shame" (a 1955 single) and "My
Blue Heaven" (1956) would go to *Fats Domino Swings*, Tito Puente "Hong Kong Mambo" to *Oye como
va*, and Dave Bartholomew "Ain't Gonna Do It" (a 1949 single) to *Jump Children*. *Fats Domino
Swings* links each track to a recording of its own first released on the LP, but the act's own
singles date ten of its twelve songs 1950-1957; *Oye como va*'s recordings were first released in
1956, 1958, 1962, 1992 and 1994.

<details>
<summary>What the detection keeps and marks</summary>

Kept as albums: an LP that gathers the act's singles of the year before (the early 1960s), a debut
that adds a few sides from one or two years earlier, a studio album with a couple of older tracks,
and a deluxe or later edition's extra discs (the standard tracklist decides).

Marked: *Fats Domino Swings*, Bon Jovi *Cross Road* (1994) and Bing Crosby *Christmas* (2014);
*Oye como va* once its tracklist is browsed again. *Jump Children* stays unmarked: MusicBrainz
dates every one of its fourteen recordings 1983 and knows two Dave Bartholomew singles.

</details>

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Editions: bonus tracks, special, deluxe and later editions](editions.md) · Next: [Earlier albums, much later albums and reused proposals](earlier-and-later-albums.md)
