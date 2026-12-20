# Singles and their later albums

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [What counts as the act's album](what-counts-as-the-acts-album.md) · Next: [Various Artists originals, soundtracks and cast albums](various-artists-originals.md)

A song never released on an album takes its original single. A single later released on the act's
album takes that album, unless the album came much later. Rules decide when an album is too late,
when an EP counts, how a single written as the album is titled, and what happens when an album
seems to predate its own single. See
[Singles and their later albums](../album-choice-rules/singles-and-their-later-albums.md#singles-and-their-later-albums).

| Situation | Default | Setting |
|---|---|---|
| A single later on the act's album | The later album, with no year cap of its own | [`album_choice_single_later_album`](settings/albums.md#setting-album-choice-single-later-album) |
| The act's album carries the single's own recording more than `album_choice_much_later_album_years` after it | The single stays the album (Bobby Helms "Jingle Bell Rock", 1957, not the 1970 album) | [`album_choice_single_much_later_album`](settings/albums.md#setting-album-choice-single-much-later-album), [`album_choice_much_later_album_years`](settings/albums.md#setting-album-choice-much-later-album-years) (5) |
| The act's EP after a single | Counts as the single's later album, for Review | [`album_choice_ep_later_album`](settings/albums.md#setting-album-choice-ep-later-album) |
| The act's album released before its single | The album (James Brown's "Night Train" LP, 1961) | [`album_choice_album_before_single`](settings/albums.md#setting-album-choice-album-before-single) |
| A single written as the album, titled like one of the act's albums | "&lt;title&gt; (single)" | [`album_choice_single_title_clash`](settings/albums.md#setting-album-choice-single-title-clash) |
| Full Auto and a single written as the album | Written automatically only for pre-LP singles, through 1966 | [`full_auto_single_only_automatic_last_year`](settings/albums.md#setting-full-auto-single-only-automatic-last-year) (1966) |

Singles beside a hits collection or a soundtrack have their own rules
([hits collections](hits-and-career-collections.md),
[Various Artists originals](various-artists-originals.md)); a
re-release single's own date is in [dates](dates-and-date-precision.md); a pre-1965 single
MusicBrainz lacks can be proven by Discogs ([accuracy evidence](accuracy-engine.md#accuracy-evidence-0779)).

<a id="album-before-single"></a>

## Albums dated before the song's single

An album release that seems to predate the act's own single of the song by years is usually a
mis-dated later collection. An album release (not a single or EP) of an opened recording is not the
song's original album (`_albums_predating_own_single`, from the recording's own release list; no
request is added) when all of these hold:

| Evidence | Rule |
|---|---|
| The act's own single | The recording's earliest single or EP credited to the act and titled for the song (an A-side or one side of a double A) came 4 to 12 years after the album release: its own date, or its group's first date when it has none (`ALBUM_BEFORE_SINGLE_YEARS = 4`, `ALBUM_BEFORE_SINGLE_MAXIMUM_YEARS = 12`) |
| No other edition | The release is the only release of its group that carries the recording, so no other edition of the album dates the song there |
| Nothing earlier | No other official release of the recording is dated earlier |

- Such a proposal gets *album dated years before the song's own single v1*
  (`ALBUM_PREDATES_SINGLE_MARKER`), is never written by Full Auto (canonical release, catalog
  album and same-album date routes), and ranks below any other album proposal of the song, like a
  mislinked tracklist.
- In reverse, the release is no longer the song's earlier album, the recording's first release or
  the song's first release for the [reused-proposal and earlier-album
  guards](earlier-and-later-albums.md).
- Limitation: when no other album carries the song, the marked album stays the first proposal,
  held for Review; the song's single is not proposed in its place.

Example: MusicBrainz dates *The Little Adventures of The Chordettes* 1950-03-10 (no country). It is
its release group's only official edition and lists 55 tracks on one disc, from "Mr. Sandman" (1954)
to "Never on a Sunday" (1961): a later digital collection with a wrong date. "Lollipop" was a 1958
single; the act's own singles "Lollipop" and "Lollipop / Baby Come-A Back-A" are dated 1958-02.

Unmarked, the collection would be the original album of "Lollipop" and "Just Between You and Me",
and its date would make the song's next album, *Never on Sunday* (1959), "materially later than the
song's first release" and give it "the act's earlier album carries the same song". With the rule,
*Never on Sunday* is judged against the song's real releases.

<details>
<summary>What the rule keeps and what it marks</summary>

Kept as albums:

- an album track the act released as a single years later, when other editions or earlier
  releases carry the recording (Jeff Buckley "Hallelujah": *Grace*, 1994, a single in 2007);
- an album's own later singles one to three years after it (Eminem "The Real Slim Shady",
  Technotronic "Move This");
- a later edition of an older album, judged by its own date;
- a single more than 12 years after the album, which reissues an old hit and proves nothing
  (Lorraine Ellison "Stay With Me", 1966, a 1989 single; Cream "White Room", 1968, 1989; The
  Doobie Brothers "Listen to the Music", 1972, 1989; Bill Anderson "Still", 1963, 1983).

Marked: mis-dated collections (*Best of Love, Volume 5*, 1995, with 1999 songs; *The Best of
Santana*, 1991, with "Smooth"), The Chordettes' collection, Otis Redding "(Sittin' on) The Dock of
the Bay" (1968) on a *Pain in My Heart* (1964) link, Frank Sinatra "Strangers in the Night" (1966)
on an undated *Songs for Swingin' Lovers!* link, and a *Poses* bonus disc.

</details>

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [What counts as the act's album](what-counts-as-the-acts-album.md) · Next: [Various Artists originals, soundtracks and cast albums](various-artists-originals.md)
