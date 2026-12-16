<a id="earlier-albums-and-much-later-lps"></a>
# Earlier albums, much later albums and reused proposals

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Hits and career collections](hits-and-career-collections.md) · Next: [Edits, longer takes, remixes and re-recordings](edits-remixes-and-re-recordings.md)

Research must not propose a later album when the act released the song earlier. These guards
compare every album proposal, fresh or reused, with the act's earlier albums and singles of the
same song. They mark an album that came much later, a later album that carries the song only on a
bonus disc and a release whose tracklist names another song, and they keep a reused proposal to
the same policy. Full Auto never writes an album with one of these markers (canonical release,
catalog album and same-album date routes).

| Guard | What it marks or does | Marker and constants |
|---|---|---|
| ⏮️ Earlier album of the same song | Any album proposal, fresh or reused, whose act has an earlier studio album carrying the same song (another recording or the same) is marked and never automatic, whatever the gap. With the file's length on that album it is the album: the later one ranks just below it (−0.35 or more). The recordings the file's fingerprint names count too, also under another credit of the act ("The Jimi Hendrix Experience"), in Deep Research and AcoustID identification alike ([the fingerprint's own recordings](much-longer-files.md#fingerprint-album-witness)). | `EARLIER_ALBUM_SAME_SONG_MARKER`, `_with_earlier_original_policy`, `fingerprint_album_witness` |
| 🕰️ Much later LP | An album 8 or more years after the act's song-titled single (MusicBrainz or a catalog), an earlier album of the song or the recording's first release is marked and never automatic; no catalog proof lifts it (a 1950s LP collecting 1940s 78s) | `MATERIALLY_LATER_ALBUM_MARKER`, `MATERIALLY_EARLIER_ORIGINAL_YEARS = 8` |
| 🔀 Mislinked tracklist | A release whose own tracklist gives the recording another song's title is marked, never automatic, and ranks below any other album of the song | `TRACKLIST_TITLE_MISMATCH_MARKER`, `_tracklist_names_another_song` |
| 💽 Much later bonus disc | An album 8 or more years after the song's first release that carries it only on a later disc or as a bonus track is marked, never automatic, and ranks (−0.35 confidence) below an earlier album of the song | `LATER_ALBUM_BONUS_TRACK_MARKER`, `_demote_later_album_bonus_tracks` |
| ♻️ Reused proposal | A proposal reused from an earlier run or a copy of the audio is not reused when the act's album or song-titled single of the same song is 8 or more years earlier, or earlier at all while the reused release is a later edition, live set or collection; fresh research then decides. The same album dated earlier keeps the album and writes its original date | `MATERIALLY_EARLIER_ORIGINAL_YEARS = 8`, `_reused_under_original_album_policy` |

Unchanged by these guards: a single released first and collected on the act's album within a year,
soundtrack debuts, and soundtrack or compilation originals.

Examples of later albums the guards keep from leading: Nick Gilder "Hot Child in the City" on
*Rock America* (1980; the original is *City Nights*, 1978), The 5th Dimension "Medley: Aquarius /
Let the Sunshine In" on *Fifth Dimension & The Mamas & The Papas* (1993; *The Age of Aquarius*,
1969), Kay Starr "Wheel of Fortune" (a 1952 single) on *The Fabulous Favorites* (1964) and Stan
Kenton "And Her Tears Flowed Like Wine" (1944) on *Stan Kenton Classics* (1952).

<details>
<summary>How research checks every album proposal</summary>

**More of the song's recordings.** Research stops opening recordings once one has an album, so an
earlier album carrying the song as another MusicBrainz recording could stay unseen. When the act's
song-titled single (on an opened recording) came out in an earlier year than the first album
found, up to two unopened, album-hinted search hits of the same song by the act are opened (cached
lookups); with none and a full search page, one album-typed recording search supplies them
(`_add_earlier_album_leads`). A soundtrack or compilation debut does not trigger it.

**Every album proposal, fresh or reused** (`_with_earlier_original_policy`), is checked against the
act's albums and song-titled singles of the same song from every opened recording (same title and
act; declared live, remix and demo versions and another part of a work do not count), the
catalogs' singles and two-sided "Song / Other" releases of the act, and the recording's own first
official release:

| Evidence | Result |
|---|---|
| An earlier studio album of the act carries the song, with the file's length (the duration tolerance of the duration check) | *the act's earlier album carries the same song v1*; the album ranks just below that album's proposal and loses at least 0.35 confidence, staying below it in Review |
| An earlier studio album carries the song at another length (an edit's album version, perhaps another performance) | the same marker; the proposal keeps its rank |
| The album is 8 or more years after the act's single, an earlier album or the recording's first release | *album is materially later than the song's first release v1* (no catalog tracklist proof lifts it) |
| A single, soundtrack or compilation original (*original single …*, *VA original …*, *soundtrack … before its single*), or a catalog-only proposal | left alone |

**Mislinked tracklists.** When the leading proposals' release positions are read (no added
request), a release whose own editions list the proposal's recording only under a title that shares
no word and few letters with the song gets *release tracklist gives the recording another song's
title v1* and ranks below any other album of the song (*Rock America* track 2 "I've Got Your
Number" for the "Hot Child in the City" recording). A medley, a subtitle or another spelling still
names the song.

</details>

<a id="reused-proposals-and-bonus-discs"></a>

## Reused proposals and much later bonus discs

A reused proposal follows the original-album policy like any other. It is checked against the act's
albums and song-titled singles of the same song (same title and act; declared live, remix and demo
versions do not count), from today's MusicBrainz recordings (every opened recording of the song)
and from every saved proposal of the song:

| Evidence | Result |
|---|---|
| The same album (release group or equivalent title, edition suffixes ignored) dated earlier | Kept; the album's original date is written (*reused album dated from its original release v1*) |
| Another album or single of the act 8 or more years earlier | Not reused; fresh research decides (the single/later-album rule may still propose the album, marked) |
| Any earlier album or single while the reused release is a later edition, live set, remix album or collection (title, or today's MusicBrainz types and credit) | Not reused |
| Nothing earlier, or only a soundtrack or compilation (VA original) | Kept: a genuine original, or the first artist album after a soundtrack debut |

A copy's proposal is reused only from research stamped *later-album guards policy v1*; older ones
are researched afresh. Without the check, a reused proposal would outrank fresh research whatever
its date, and a copy of the audio could reuse any of its proposals that named the file's current
album, even one ranked below the original.

Examples the check corrects:

- Al Green "Tired of Being Alone" with a 2016 reissue (original: *Al Green Gets Next to You*,
  1971);
- Stevie Wonder "Send One Your Love" on *A Time to Love* (2005; *Journey Through the Secret Life of
  Plants*, 1979);
- Nine Days on *Snapshots* (2016; *The Madding Crowd*, 2000);
- Nelly on *Still Hot In Herre* (2022; *Country Grammar*, 2000);
- John Mellencamp on a much later live set (*Nothin' Matters and What If It Did*, 1980);
- Arlo Guthrie on *All Over the World* (1991; *Hobo's Lullaby*, 1972);
- Carla Thomas *Gee Whiz* with a 2007 reissue date (1961).

**Much later bonus discs.** When the leading proposals' release positions are read, an album 8 or
more years after the song's first release (the earliest official release of any opened recording
of the song, any type) that carries it on disc 2 or later of a multi-disc edition, or as a bonus
track of some editions, gets *song is only a bonus or later-disc track of a much later album v1*.
A double album that introduced the song (disc 2, same year) is not marked.

Full Auto never writes a marked album on its own (canonical and catalog routes); with an earlier
album of the song among the proposals it loses 0.35 confidence and ranks just below that album.
Example: Earth, Wind & Fire "Boogie Wonderland" (*I Am*, 1979) and "Shining Star" (*That's the
Way of the World*, 1975) are not taken from the 2013 deluxe *Now, Then & Forever*, whose second
disc collects the hits.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Hits and career collections](hits-and-career-collections.md) · Next: [Edits, longer takes, remixes and re-recordings](edits-remixes-and-re-recordings.md)
