# Dates and date precision

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Live albums](live-albums.md) · Next: [Much longer files and the fingerprint's own recordings](much-longer-files.md)

A date is never invented. MusicBrainz's chronology comes first; catalogs corroborate or contradict
it; dates compare at the precision both share; and rules decide which source wins a
disagreement. See [Dates](../album-choice-rules/dates.md#dates).

**How research dates a release** (`_CATALOG_CONSENSUS_MAXIMUM_YEARS = 2`, fixed):

- A catalog year earlier than MusicBrainz's, or less than 365 days later in another year, is a
  conflict. Two catalogs within 2 years override a conflicting MusicBrainz year.
- Month and day precision is kept only where catalogs corroborate it.
- With a conflict, a catalog naming the same album in MusicBrainz's year (and none earlier) marks
  that year corroborated (*original year corroborated despite a date conflict v1*).
- A MusicBrainz "YYYY-01-01" catalog placeholder is read as the year.

**Same album, original date.** A file already tagged with the song's original album but a reissue
or remaster date takes the album's original date, even when Full Auto cannot prove the rest of the
release; a bonus track of a reissue keeps the reissue date, when it first appeared on that album
(`SAME_ALBUM_ORIGINAL_DATE_REASON`, `_full_auto_same_album_original_date`; see
[Full Auto decisions](safety-gates.md#same-album-original-date)).

| Situation | Default | Setting |
|---|---|---|
| MusicBrainz and another source disagree on a release date | MusicBrainz wins; the order of the sources is a setting | [`album_choice_date_source_order`](settings/albums.md#setting-album-choice-date-source-order) |
| MusicBrainz's winning date looks wrong | A promotional or placeholder date gives way at once to the earliest plausible edition; a lone early edition a catalog contradicts gives way to the next source (*Breakaway*: 2004-11-30) | [`album_choice_implausible_musicbrainz_date`](settings/albums-compilations.md#setting-album-choice-implausible-musicbrainz-date) |
| MusicBrainz gives only the year, another source an uncontradicted fuller date | The fuller date ("September": 1978-11-18); MusicBrainz still wins a disagreement | [`album_choice_uncontradicted_precise_date`](settings/albums-compilations.md#setting-album-choice-uncontradicted-precise-date) |
| An LP MusicBrainz lists only as a later CD | The original LP year the file or a catalog gives (*Christmas With Marty Robbins*, 1967) | [`album_choice_reissue_only_catalog_date`](settings/albums-compilations.md#setting-album-choice-reissue-only-catalog-date) |
| A re-release single that introduced a new mix | Its own date ("Magic Carpet Ride", 1997) | [`album_choice_new_mix_rerelease`](settings/albums.md#setting-album-choice-new-mix-rerelease) |

A later main edition's song and a remaster's outtake keep the album's original date
([editions](editions.md)); a twin's precise date can
fill a year-only lead ([approved copies](approved-copies-and-twins.md)).

<a id="same-year-albums"></a>

## Same-year albums: date precision and album parts

Two kinds of same-year mistake need rules. A mis-dated year-only edition can make a later album
look as early as the real one, and an album part (one LP of a double album issued alone) can stand
in for the album.

- Kelly Clarkson "Miss Independent" (from *Totally Hits 2003*) belongs to *Thankful* (2003-04-15),
  not *Breakaway* (2004-11-30). MusicBrainz release 4b50f8e8 of *Breakaway* is a US digital release
  by the reissue label Collectables (16 tracks, two of them the Japanese edition's 2005 "AOL Live"
  bonus tracks), dated "2003": mis-dated, official, neither a bootleg nor a promo. It is the only
  2003 edition of its group, so the group's first release reads "2003". Compared as text, "2003"
  would come before "2003-04-15", and *Breakaway*'s three editions would fill the shortlist of
  three, so *Thankful* would never be proposed.
- Cream "Politician" tagged *Wheels of Fire* (1968-06-14), the double album whose two LPs were also
  issued apart, would go to *Wheels of Fire: In the Studio* (1968): the file's AcoustID recording
  sits only on the part.

| Rule | Behaviour |
|---|---|
| Date order (`release_date_order`) | Dates compare at the precision both share. "2003" ties with every 2003 date and the tie goes to the precise date, so a year-only date sorts after the dated releases of its year (as soundtracks already do); a clearly earlier date still comes first ("2003-02" before "2003-04-15", "2002" before "2003-01-10"). It orders album groups and editions under every original-album policy, and the research and AcoustID shortlists' date tie-breaks |
| Editions that agree (`uncorroborated_year_only_groups`) | Between two year-only album groups of one year, the one two or more of the recording's editions date in that year comes first. Later editions alone are no evidence: an LP dated by its year and then reissued looks the same (Taco *After Eight*, 1982, 1983, 2022; Cliff Richard *Rock 'n' Roll Juvenile*, 1979, 1989, 2001), so the rule never outranks a precise date or another year |
| Album parts (`album_part_parent_titles`) | An album titled as another title plus a subtitle after a colon or spaced dash, or a disc number ("Disc 1", "(CD 2)"), is a part when an album of exactly that title by the same act, first released the same year, carries the song: another proposal of the song or an opened recording's release. Another bracketed part names a version, an edition or the song's other title ("(Deluxe Edition)", "Car Wash (soundtrack)"), not a part |
| The part's album is opened | When the song's earliest album found is such a part and no opened recording reaches its album: one cached exact album search per title (at most two), one cached editions browse of an album of that year, and the recording of its track titled for the song, which must agree with the file's identity and length (*same-year parent album recording lead*) |
| Ranking and Full Auto | A part gets *album is a part of the act's same-year album v1*; with its album proposed it moves just below it and loses 0.35 overall confidence, otherwise the marker holds it. Full Auto writes it on no route (canonical release, catalog album, same-album date); a saved marked proposal is no saved original album |

Examples of the album changing:

- Kelly Clarkson "Miss Independent" to *Thankful* (2003-04-15);
- No Mercy "Where Do You Go" and "Please Don't Go" from *No Mercy* (1996) to *My Promise*
  (1996-10-21);
- The Troggs "Wild Thing" from the US *Wild Thing* (1966) to *From Nowhere* (1966-08);
- The Tremeloes "Silence Is Golden" from the US album (1967) to *Alan, Dave, Rick and Chip*
  (1967-11).

Within the same album, many proposals name the precise first edition instead of a year-only one
(*Abbey Road*'s GB 1969-09-26 instead of ES "1969"); album and date are unchanged. For Cream
"Politician", *Wheels of Fire* ranks above the marked part; its proposal comes from another
recording than the fingerprint's, so it is held for Review (*proposal is not a recording the
fingerprint names*). Resolver `26-same-year-albums`.

Limitation: a year-only album whose precise same-year rival never reached the saved shortlist
(fewer than three editions shown, no rival proposed) is decided again only when research runs for
another reason.

<a id="official-first-release"></a>

## Official first-release dates and same-length recordings

A release group's first date can come from a promotional sampler, and an equal search result can
hide the song's original album on another recording.

- Ne-Yo "So Sick", "Sexy Love" and "When You're Mad" belong to *In My Own Words* dated 2006-02-27,
  not "2005". MusicBrainz release group e197ccf5 has its first release date "2005" only because of
  fdaae815 "In My Own Words (Album Sampler)", status Promotion; every official release is
  2006-02-27 (GB) or 2006-02-28 (US), and the proposal's own edition eefc3bc4 is 2006-02-27. The
  sampler does not carry "Sexy Love", so the recording's own releases cannot show it.
- "Dwight Twilley Band - I'm On Fire" (from *Poptopia!*, 1997, 197.9 s) could go strong for *The
  Great Lost Twilley Album* (1993) with release confidence 0.49, no fingerprint and no tracklist
  proof. Research opened recording aff79ca0 (198.0 s, only on that outtakes album) and stopped;
  recording e669499e (197.96 s, same act and title, opened after it because equal search results
  go in recording-ID order) is on *Sincerely* (1976), the album with the 1975 hit.

| Rule | Behaviour |
|---|---|
| Groups to check (`official_date_unverified_groups`) | A release group MusicBrainz dates clearly earlier, at the precision both share, than every dated release of it that carries the recording and is not a promotion, bootleg, pseudo-release or cancelled release. A group one of the recording's own editions dates as early is proven and costs nothing. Only groups research can propose: the act's albums, then its own singles; a recording with neither checks its soundtracks and compilations (the Various Artists original). At most two groups per recording, each read once per run |
| The official date (`release_group_official_first_release_date`) | The earliest dated official release of the group, with or without a tracklist, from the official-editions pages the tracklist and release-position readers share (cached; a group research reads for positions anyway costs no request). Dates compare at their shared precision. A group with more than 100 official releases, or none dated, keeps MusicBrainz's date |
| Dating (`with_official_first_release_dates`) | When MusicBrainz's group date is clearly earlier than the official one, the group's releases carry the official date (never later than the recording's own official edition of the group). The album ranking, the earlier-album and later-edition guards and the proposal's original date use it; a promotional date counts only when no official release is dated. Deep Research and AcoustID identification share the step (`official_first_release_recording`); the stored dossiers stay what MusicBrainz returned. The proposal is marked *original date from the album's earliest official release v1*, its release chronology evidence names MusicBrainz's date, and a proposal reused from the source's earlier run takes the official date |
| Same-length recordings (`_add_sibling_recording_leads`) | Search results by the same act with exactly the same title, a length within 2 s of the first opened recording that agrees with the file and an album hint are opened, nearest length first, at most two (cached lookups; *same-length sibling recording lead*). The earlier-album guards then rank the song's earliest album first and mark the later one *the act's earlier album carries the same song v1*, which no Full Auto route writes. Perry Como "The Christmas Song" keeps *Around the Christmas Tree* (1953): his other recordings of it are 2.3 s or more away, and a same-length one on later albums changes nothing |

Most groups need no extra read, because one of the recording's own editions already dates them;
most of the rest need one. A reviewer-supplied value is not changed: its approval stands.

<details>
<summary>Examples: dates and albums that change</summary>

Dates: Ne-Yo *In My Own Words* 2005 -> 2006-02-27, *Moulin Rouge!* 2000 -> 2001-05-08, Ryan
Cabrera *Take It All Away* 2003 -> 2004-08-17, *Space Jam*'s "Hit 'em High" single 1996 ->
1997-01-17, Brandy "Sittin' Up in My Room" 1995-12-12 -> 1995-12-18, Nightmares On Wax *In a Space
Outta Sound* 2006-01 -> 2006-03-06.

Earlier act albums a same-length recording reveals: Supergrass "Alright" on *I Should Coco*
(1995), Cat Stevens "Morning Has Broken" on *Teaser and the Firecat* (1971), Eddie Rabbitt "Two
Dollars in the Jukebox" on *Rocky Mountain Music* (1976), Real McCoy "Operator" on *Space Invaders*
(1994).

</details>

Resolver `27-official-first-release`. Limitations: the same-length rule has no saved-run signal,
so a saved run is decided again only when research runs for another reason. AcoustID runs carry no
resolver; their dates change on their next run. An album MusicBrainz dated years too early by a
promotional release could have been dropped as "only on later editions"; such a run is decided
again only when research runs for another reason.

## Placeholder dates and year-only editions

- **Placeholder dates.** Only the full epoch date `1970-01-01` (also as a timestamp) and the zero
  dates are placeholders. The year `1970` and `1970-01` are real dates that matching and the
  contradictions audit compare. Example: approved 1970 copies such as "Patches" and "O-o-h Child"
  keep their dates.
- **A promotional month.** A year-only official edition does not hide a release group's more
  precise date
  ([`album_choice_promo_release`](settings/albums.md#setting-album-choice-promo-release)).

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Live albums](live-albums.md) · Next: [Much longer files and the fingerprint's own recordings](much-longer-files.md)
