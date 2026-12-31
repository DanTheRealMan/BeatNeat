# Artwork and covers

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Previous: [Tags and names a write produces](tags-and-names-a-write-produces.md) · Next: [Duplicate copies](duplicate-copies.md)

BeatNeat looks for each album's cover in the Cover Art Archive, the store catalogs, Discogs and
optional sources, ranks what it finds, and embeds a cover only through a write with a verified
backup and Undo. Discovery itself only reads: a reviewer, or Full Auto within its rules, decides
which cover is written.

- **Start with** [How discovery works](#how-discovery-works) and [How covers are
  ranked](#how-covers-are-ranked) for where covers come from and why one is recommended, and with
  [Representative covers](#representative-covers) and [The preferred cover
  size](#the-preferred-cover-size) for albums without any original cover.
- **For every rule,** the subsections on singles, store graphics, reviewer values and folder art
  list each rule, outcome and setting.

<a id="artwork-discovery-and-embedding"></a>

## How discovery works

Discovery asks its sources in parallel waves. When the first wave finds fewer than three structured
covers, it widens the search to the album's other editions and the Discogs releases MusicBrainz
links; a web image search is the last resort and only for manual Review.

```mermaid
flowchart TD
    W1["Wave 1 — parallel, up to artwork_max_parallel_sources (6)<br/>CAA release · CAA album group* · Apple · Deezer<br/>Fanart.tv* · TheAudioDB* · Last.fm* · local folder* · Plex*"]
    W1 --> C{"≥ 3 structured covers?"}
    C -->|yes| RANK
    C -->|no| E1["Known sibling editions (≤ 8)"] --> E2["MusicBrainz album match → release group"] --> E3["Other editions of the group (≤ 8)"] --> E4["Exact Discogs release links (≤ 3)"]
    E4 --> B{"Anything found?"}
    B -->|no| BR["Brave Image Search* (manual Review)"] --> RANK
    B -->|yes| RANK["Rank: front covers only → edition tier → cross-provider dHash agreement (≤ 12) → more providers → ≥ 400 px → CAA → catalogs → local/Plex"]
    RANK --> V["Validate previews: JPEG/PNG/WebP · ≤ 16,384 px · ≤ 40 MP · ≤ 3 MB each · 12 MB budget"]
```

\* Enabled by [`artwork_release_group_enabled`](settings/covers.md#setting-artwork-release-group-enabled),
[`fanarttv_enabled`](settings/covers.md#setting-fanarttv-enabled),
[`theaudiodb_enabled`](settings/covers.md#setting-theaudiodb-enabled), [`lastfm_enabled`](settings/covers.md#setting-lastfm-enabled),
[`artwork_local_sources_enabled`](settings/covers.md#setting-artwork-local-sources-enabled),
[`artwork_plex_source_enabled`](settings/covers.md#setting-artwork-plex-source-enabled) and
[`brave_image_search_enabled`](settings/covers.md#setting-brave-image-search-enabled); the keyed sources also need
their `*_credential_ref`.

| Limit | Value | Source | Setting |
|---|---|---|---|
| Parallel sources | 6 (1–8) | `artwork_service.py` `_MAX_PARALLEL_ARTWORK_SOURCES` | `artwork_max_parallel_sources` |
| Shared deadline | 55 s | `_DEFAULT_INTERACTIVE_SEARCH_SECONDS` | fixed |
| Per request | 12 s (image transport 10 s) | providers | fixed |
| Desktop stop | 90 s | `main_window.py` `_cover_art_timeout_timer` | fixed |
| Candidates | 12, ≤ 6 per source | `_MAX_CANDIDATES` | fixed |
| Full image | ≤ 25 MB; embedded size scaled to the maximum dimension | `_MAX_FULL_IMAGE_BYTES` | `artwork_max_dimension` (3,000) |
| Replacement prompt | extra desktop confirmation | — | `confirm_artwork_replacement` |
| Embedding | every cover write: Embed, the cover Approve & Apply embeds with the tags, `artwork.embed`, cover-only writes and retries | — | `embed_artwork` (required by Full Auto) |

**Previews and originals.** Discovery decodes a preview rendition of every candidate, not the
original. The original is fetched only when the cover is picked for embedding; a refusal or a rate
limit then fails that cover (Full Auto defers the album change) rather than switching to a cover
nobody reviewed. A full-size Cover Art Archive original that fails with HTTP 5xx, is gone (HTTP 404
or 410) or whose bytes are no decodable image (for example an HTTP 500 answer carrying a 170-byte
HTML page typed image/jpeg) is replaced by the largest (1200 px) thumbnail of the same image.

**The album cohort.** Approving a cover offers the same validated image to the rest of the exact
album cohort (the same album and album artist, at most 500 tracks); each file gets its own verified
backup and History event.

## A researched candidate's discovery and the Discogs sources

The originals of tracks held for "no cover" are often on Discogs, some only under the A-side title
as the album. Discovery for reviewer values (`reviewer_values`) always asks the Discogs sources;
discovery for a researched candidate (`artwork.discover` with a `candidate_id`) asks them as the
setting says.

| Rule | Setting |
|---|---|
| A candidate's discovery also asks the linked Discogs releases whatever the cover count (`linked_discogs_reason` `candidate_discogs`), the Discogs album masters of its album by its album artist and year (another act's left out) and the single search for a release before 1970. By default it does so in a reviewer's discovery (`artwork.discover`, `artwork.discover_many`, Review's artwork search) | [`artwork_candidate_discogs_sources`](settings/covers.md#setting-artwork-candidate-discogs-sources) (`review_discovery`; `always`, `never`) |
| A release titled "A-Side / B-Side" (a spaced slash) is searched by its A-side too, as a single and as an album master, in a candidate's and a reviewer's discovery | [`artwork_a_side_album_search`](settings/covers.md#setting-artwork-a-side-album-search) (on) |

## Discovery for presented and Various Artists albums

`artwork.discover` must still find a front while the MusicBrainz album search is unavailable, when
Deezer and Discogs hold it ("P. Diddy & Bad Boy Records Present… We Invented the Remix", Baz
Luhrmann's "Something for Everybody"). An album no source holds (Full Blown Rose's "Demos") stays
without one.

- A presenter's prefix is no part of an album's title, and a catalog that finds nothing for the
  full title is asked for the presented title (Deezer's "We Invented The Remix").
- A reviewer's album search keeps an album credited to the act by the researched candidate's
  comparison (Deezer's "Diddy" for P. Diddy).
- A Discogs album master credited to Various Artists of the album's own year is the album's cover,
  and the album is also searched on Discogs as free text (master 278046)
  ([`artwork_discogs_various_artists_master`](settings/covers.md#setting-artwork-discogs-various-artists-master)).
- An LP titled after two songs ("Tell Me / The Mountain's High") with more than four tracks is no
  single for the A-side cover search.
- Generated text covers can be drawn for a reviewer (`artwork.generated.render`).

<a id="cover-editions-0769"></a>

## How covers are ranked

Only front covers are recommended. Among them the edition of the album the file holds ranks first,
then the design most providers agree on, then size and source.

A Cover Art Archive image is a front only when it is typed `Front` (a second clean `Front` scan
counts). A disc, back, booklet or obi scan is never recommended, so without a front cover nothing is
recommended and Full Auto skips the cover. A cover of [another act's album](#another-acts-album)
ranks after the act's own fronts and is never recommended.

**Edition tier.** A lower tier ranks first, before agreement. A design (an agreement group) takes
its best member's tier, and within one design an unmarked entry precedes an edition-titled one.

| Evidence | Tier | Example |
|---|---|---|
| Provider album title differs from the candidate album | 3 | a track-search album of another title |
| Title marked single, EP, deluxe, anniversary, limited, expanded, promo, special/collector's/legacy edition, bonus | 2 | "McCartney (Archive Collection Special Edition)" |
| CAA front that also carries an obi, sticker, spine or other type | 2 | Transister promo sticker, Destiny Fulfilled obi |
| Design shared with a Single/EP entry of the album's own name (no own archive cover in it) | 2 | Norah Jones "Come Away With Me" single artwork |
| Title marked remaster(ed) or version | 1 | "McCartney (2011 Remaster)" |
| Title names the album only by its main title or quoted hit | 1 | "Aladdin (Originalt Dansk Soundtrack)" for "Aladdin: Original Motion Picture Soundtrack" |
| Any cover whose design differs from the original editions' fronts of a reviewer's album | 1 | The Kings' "and More" store artwork |
| CAA cover of another edition, or of a matched release dated after the original, whose design differs from the album-group or original-era own cover | 1 | 98° and Rising 2CD Christmas edition |
| Anything else | 0 | |

**The album's own edition.** Reviewers choose explicit and clean store editions both ways, so the
edition is never guessed: with [`artwork_edition_ranking`](settings/covers.md#setting-artwork-edition-ranking) (on)
the ranking follows the candidate.

| Rule | Behavior |
|---|---|
| Explicit or clean | Deezer (`explicit_lyrics`) and Apple (`collectionExplicitness`) report each image's `explicitness`. When the candidate's or the file's title names the edition (`[Explicit]`, `(Clean)`), or else the release's own Cover Art Archive front shows it (compared with the two store covers at the pixels where they differ), the other edition ranks below. Without a signal nothing moves |
| Edition titles | Within one design an entry titled Remastered, Expanded, Deluxe, Bonus Track Version or Anniversary ranks below the original edition's copy when one exists |
| Stickers | A Cover Art Archive scan whose comment names a sticker, an obi or a hype sticker ranks down (a comment that says "no sticker" does not) |
| Pre-1970 singles | A store graphic of a single released by 1969 (its release titled as the song) ranks below the release's own Cover Art Archive or Discogs image of another design. Without such an image nothing moves |
| Apple previews | 600 px, reported with their true size |

With the setting off, none of these edition signals moves a cover. Tiny scans lose to a full-size
cover either way.

<a id="another-acts-album"></a>

## Another act's album

A catalog searched by album title can answer with another act's album of the same title. Such a
cover is marked `another_act`, offered for review and never recommended.

- **When it happens.** Without MusicBrainz release context (no release and no album group: explicit
  values without `release_candidate_id`, a catalog-only proposal), the catalogs match the album by
  its title, and Apple's album-title fallback answers with any act's album of a title of two or more
  words. Example: a search for Gabrielle's *Find Your Way* can return the vocal group Acappella's
  album of that title, and one for Nick Gilder's *City Nights* another act's *City Nights*.
- **The mark.** A cover is `another_act` when it comes from a catalog searched by album title
  (Apple, Deezer, Last.fm, TheAudioDB) and its album artist (the provider's "artist · album") is
  another act than the candidate's artist and album artist.
- **The same act.** A spelling or style variant, a featured guest, an accompaniment ("… & His
  Orchestra"), a duet credit that keeps the act (`credits_name_same_act`, the re-credit rule) or a
  MusicBrainz alias from the provider alias graph.
- **Never marked.** Cover Art Archive, Discogs and Fanart.tv covers (MusicBrainz-matched releases);
  folder, Plex and web covers (no album artist); a generic candidate artist; a soundtrack or
  compilation album (credited to others by nature: Céline Dion's *Sleepless in Seattle* soundtrack
  is credited to Various Artists); an exact Apple collection.
- **What follows.** A marked cover does not count toward the three structured covers, so the
  MusicBrainz album match (artist and album, exact on both) and its album group's editions, then the
  linked Discogs releases, are asked. The marked cover ranks after the act's own front covers. When
  no provider offers the act's album, nothing is recommended and Full Auto keeps the current cover;
  a reviewer can still choose the marked cover.
- **With release context.** For a researched candidate, such an Apple or Deezer album is not offered
  at all when the file-name-against-tags act comparison also calls its artist another act (joint
  credits led by one act, one credit's words inside the other's, initials). Example: without this
  guard, Toni Basil's *Word of Mouth* (1981) would be recommended Cowboy Mouth's album, with Jaco
  Pastorius's and Mike & the Mechanics' as alternates. The Apple gateway's cached reads already
  filter by artist, so the guard matters for fresh searches.

<a id="linked-discogs-0765"></a>

## Linked Discogs releases

The Discogs release an exact MusicBrainz release links can hold the only image of a release: a
pre-LP single without a picture sleeve has only a label scan, on Discogs, while store graphics
(Deezer, Apple) meet the three-cover threshold on their own (example: Billy Bland, "Let the Little
Girl Dance", Discogs 8160036).

- Discovery asks the linked Discogs releases (`DiscogsLinkedArtworkGateway`; at most three: the
  candidate's release, its known editions, the album group's editions) when fewer than three covers
  of the act were found, and always for [singles, EPs and releases before
  1970](#singles-discogs-0770).
- `artwork.discover` and `artwork.discover_many` take `include_linked_discogs: true` to always ask
  them, through the same gateway (Discogs' rate limit, the provider cache, the stored token, which
  is never logged). The result reports `include_linked_discogs`, and the source outcome says
  "requested".
- [`artwork_include_linked_discogs`](settings/covers.md#setting-artwork-include-linked-discogs) (default off) makes
  that the default for every discovery, the desktop's and Full Auto's included; each search then
  makes up to three more rate-limited requests.
- A label scan is offered for review, never recommended (it is not a front).
- No cheap signal tells a store's label-style graphic from a real sleeve, so a store image is marked
  `store_graphic` only for a single or EP released by 1969 ([below](#singles-discogs-0770)); the
  [edition ranking](#cover-editions-0769) treats pre-1970 singles' store graphics the same way.

<a id="singles-discogs-0770"></a>

## Singles, EPs and releases before 1970

A single's original artwork is often only on Discogs (a sleeve or a label scan), and the
album-master search skips singles, so singles get their own Discogs searches and always ask their
linked releases.

| Rule | Behavior | Governed by |
|---|---|---|
| Which releases | A single or an EP (the candidate release's MusicBrainz primary type; without one a store's "- Single" / "- EP" title or a release titled as the song) or any release dated before 1970 (`single_release_kind`). The reviewer's album that MusicBrainz knows as an Album group is never a single, however it is titled | **fixed** |
| Linked releases | Such a release always asks its linked Discogs releases (at most three), whatever the number of covers found; the result reports `linked_discogs_reason` (`single`, `ep`, `pre_1970`, `requested`, `few_covers`). An explicit `include_linked_discogs: false` keeps the fewer-than-three-covers rule for one search | `artwork_linked_discogs_for_singles` (on) |
| The single's own releases | A single or an EP is also searched on Discogs by artist and song title (`DiscogsSingleArtworkGateway`, database search with the token, each query cached 30 days, a negative answer 12 hours): releases whose title names the song (the whole title or a side of "A / B"), formatted as a 7-inch, 10-inch, 45 or 78 rpm (shellac) single or EP, no LP or album. Their primary image (a sleeve, or the label) is offered; another act's single of the song is not. The queries and their order are [the single search](#single-search-0771) | `artwork_discogs_single_search` (on; with `discogs_search_enabled` and its token) |
| Store graphics | For a single or EP released by 1969, a store's (Apple, Deezer) image whose design no image of the release itself (Cover Art Archive, Discogs) shows is marked `non_original` `store_graphic` in the discovery: a modern graphic, not the sleeve. It is still offered, and still recommended when nothing else is (the edition ranking puts it below a release image of another design). What Full Auto does with it is [its own setting](#store-graphic-hold-0772) | **fixed** (reporting) |

<a id="single-search-0771"></a>

**The single search.** Discogs' unfiltered relevance query crowds a popular song's original 78s off
its first page (Bill Haley's "Rock Around The Clock" has hundreds of releases and no 78 among the
first 25; Elvis Presley's "Heartbreak Hotel" and Patti Page's "Tennessee Waltz" behave alike),
offers undated reissues and "Unofficial Release" bootlegs, and ranks four-track EPs like the single.
Format-filtered queries answer with the originals (`format=Shellac&year=1954` returns Bill Haley's
1954 US and UK 78s; `format=Single&year=1963` the Kingsmen's 1963 45s), so the search asks them
first.

<details><summary>The single search, rule by rule</summary>

| Rule | Behavior | Governed by |
|---|---|---|
| Queries | In order, each a request at one per second unless it is cached: the 78s (`format=Shellac`) of the original year for a single up to 1959, the singles (`format=Single`) of that year, the unfiltered query (it answers a small catalog whole: Les Paul & Mary Ford's 1951 78s and 45s), the 78s of any year. A single after 1959 asks the singles of its year, then the unfiltered query; an EP its EPs of the year, then the unfiltered query. The search stops at the first query that finds an original single (dated, no reissue, within the year window) | `artwork_discogs_single_requests` (3; 1-6) |
| The song's title | The query asks the song's core title (without a leading parenthetical, a trailing qualifier or a leading "The"), and a side names the song by any of its spellings: "(We're Gonna) Rock Around the Clock" is "Rock Around The Clock", "The Tennessee Waltz" is "Tennessee Waltz", "Louie, Louie" is "Louie Louie", and a translated title "X = Y" matches by either part | **fixed** |
| Never offered | An "Unofficial Release" (a bootleg is never the single's own artwork); an LP, album or compilation | **fixed** |
| Reissues | A release marked Reissue, Repress or Remastered is left out when the original year is known; offered after the originals when chosen, or when the year is unknown | `artwork_discogs_single_offer_reissues` (off) |
| Later pressings | A release more than this many years after the original year is left out | `artwork_discogs_single_year_window` (2; 0-10) |
| Undated releases | Offered only when no dated release is left, ranked last | `artwork_discogs_single_offer_undated` (on) |
| EPs | After the singles and 78s (`after_singles`), with them (`with_singles`), or never for a single (`never`); an EP's own search prefers EPs | `artwork_discogs_single_eps` (`after_singles`) |
| Order | Originals before reissues; the original year first; a single or 78 before an EP; the release's own country (MusicBrainz's, read as Discogs names it: GB is UK) and then the preferred countries in order; a stock copy before a promo; the whole title before the A side before another side; then the lowest release number | `artwork_discogs_single_countries` (`US, UK`) |
| Cache | One entry per query (`single-release-search:v2:`, with the release's country); older `single-release-artwork:v1:` entries are not read | **fixed** |

</details>

<a id="store-graphic-hold-0772"></a>

## Store graphics in Full Auto

When the cover Full Auto ranks first for a single or EP released by 1969 is a store graphic,
[`full_auto_store_graphic_cover`](settings/covers.md#setting-full-auto-store-graphic-cover) decides what happens; an
album change that keeps the previous album's cover because of it is flagged.

| Choice | What Full Auto does | Item `artwork_store_graphic` |
|---|---|---|
| `keep_current` (default) | Keeps the file's current cover; a file without one gets the graphic | `kept_current` |
| `never_embed` | Never embeds the graphic | `not_embedded` |
| `embed` | Embeds it | `embedded` |
| `hold` | Holds the whole track with nothing written (below) | `held` |
| `hold_cover` | Writes the tags and holds only the cover (attention, artwork retry) | `cover_held` |

A reviewed cover (`artwork_choices`, a cover decision) is always the reviewer's. A preview binds a
choice other than the default.

| Rule | Behavior | Governed by |
|---|---|---|
| Whole-track hold | With `hold`, a track whose best cover is a store graphic is held with nothing written: no tags, no name, no cover, no Plex step. Outcome `store_graphic_cover_held`, requires attention, joins `artwork_retry_paths` and is kept for Review (never settled as Verified correct as is or kept as is); the item names the values the approval would have written (`proposed.not_written`), `artwork_store_graphic` `held` and `recovery_classification.approval` | `full_auto_store_graphic_cover` (`hold`) |
| Decided before the approval | Every automatic approval goes through `approve`, which consults the track's store-graphic gate first (armed for the track the pass decides), because holding the track only at the cover step would leave Full Auto's own approval standing on a track it did not write. Only a route whose cover step would embed a cover is concerned (the file has no cover or its album changes; not the identity-only route, which keeps the release and its cover; not a written twin; no reviewed cover): its covers are discovered once, and when the recommended cover is a store graphic nothing is approved (`approval` `not_made`) and the row stays in Review. The cover step reuses that discovery, or its failure, so there is no second download. An approval that existed before the pass (a reviewer's, an approved reviewer decision, an earlier pass's) is held at the cover step and never removed (`approval` `kept`) | **fixed** (Review authority) |
| The cover-only hold | `hold_cover` writes the tags and holds only the cover (attention, artwork retry; `artwork_store_graphic` `cover_held`). A saved setting or a v36 settings profile that stores `hold` holds the whole track | `full_auto_store_graphic_cover` (`hold_cover`) |
| Answering the hold | A reviewed cover (`artwork_choices`, a cover decision under `reviewer_decision_covers_in_full_auto`) is the reviewer's: the next pass approves the track and writes it with that cover. A current cover a reviewer wrote (`artwork.cover_only`, the desktop's Write Cover Only, a reviewer's image file: the embedded bytes are those of a cover-only or reviewer-file artwork transaction of the file) is kept whatever the setting but `embed` (`kept_reviewed`), and the track is written | **fixed** |
| Old covers after an album change | A written album change whose file keeps its previous album's cover because of the setting (`kept_current`, `cover_held`) is flagged as on every other route, so a file retagged from a compilation to its single does not silently keep the compilation's cover: `artwork_stale` (`artwork_stale_reason` `store_graphic_kept_current` or `store_graphic_cover_held`), attention, the artwork retry list and the stale-cover warning. `report` gives the warning only. A reviewer's cover (`kept_reviewed`) is never flagged; reporting only, not bound into the preview | `full_auto_store_graphic_album_change` (`flag`) |
| Reporting | `store_graphic_cover_counts` (with `kept_reviewed`, `cover_held`), `store_graphic_cover_held_count` and `_paths`, `batch_completed.store_graphic_cover_held_count`, the item's `artwork_store_graphic_provider`, the event `artwork_store_graphic` (`action` `held` with `outcome`, `approval`, `not_written`); the desktop's Full Auto queue shows Cover Held | — |

<a id="values-discovery-0770"></a>

## Covers for a reviewer's values and album

When a reviewer supplies the album instead of choosing a researched candidate, discovery searches
that album, and the covers it finds stay available to Full Auto and to cover-only writes.

**Values rows.** A values row (the reviewer supplies the album artist, album and date) is approved
with `review.approve_values` only at write time, so without help its cover would be chosen outside
the tool. `artwork.discover` and `artwork.discover_many` take `reviewer_values` (`album`, and
optionally `album_artist`, `artist`, `title`, `date`; the file's own artist and title fill what is
not named) instead of `candidate_id` and search the reviewer's album exactly as for a
`manual-values` candidate (below).

The covers are remembered for the file under the values' context (`context_id`
`reviewer-values:...`, 12 hours as offered evidence), so Full Auto's `artwork_choices`
(`artwork_choice_source` `values_discovery`) and `artwork.cover_only` find the chosen cover again;
its reviewed URL and SHA-256 still work after a restart.

<a id="reviewer-album-0730"></a>

**The reviewer's album.** Explicit values without `release_candidate_id` carry no MusicBrainz
release, and a plain catalog search would fall back to the song title and offer only the file's
folder or Plex image (often the old compilation's cover). For a `manual-values` candidate without a
release or album group, discovery (`reviewer_album`, `find_reviewer_album_editions`) therefore
searches the reviewer's album itself by its **album artist** (else the artist), **album** and
**year**:

<details><summary>The reviewer's album search, step by step</summary>

| Step | Rule | Example |
|---|---|---|
| Album title | Matches exactly, without a trailing qualifier, by its main title before a subtitle (":" or a spaced dash; not "Volume 2"), or by the quoted hit an album is named for (`album_titles_match`); typographic quotes are searched as ASCII | "The Man With The Golden Gun (Original Motion Picture Soundtrack)", "No Quarter: Jimmy Page & Robert Plant Unledded", 'Sandy Posey Featuring "I Take It Back"'; not "The Kings Are Here and More" or the single "I Take It Back / The Boy I Love" |
| MusicBrainz album group | Searched by album and artist (5 results), then by the album's main title alone (25), because a credit spelled another way never matches the artist phrase. Act: `credits_name_same_act` or the alias graph; any act only for a soundtrack/compilation title or a "Various Artists" album artist. An Album group before a single of the name; the year nearest the reviewer's; a group first released more than 2 years later is another album; at most 2 groups | "Page & Plant" → "Jimmy Page & Robert Plant" *No Quarter* (1994); not the Lawrence Children's Choir's *Sing We Now of Christmas* compilation; not the Hollies' 1992 *He Ain't Heavy, He's My Brother* |
| Original editions | The group's official editions titled as the album (any, when none is) and dated in its first year or the next (one browse with dates and MusicBrainz's Cover Art Archive flag); the fronts of at most 3 with a front are read and offered first | The Kings' *The Kings Are Here* (1980): the 1980 Canadian LP 643c66b4, not the 2000 CD or the undated US CD a plain browse order puts first |
| Apple, Deezer | Album search by artist and album, else by the album title alone (Apple: US, then GB); no song-title fallback; another act's album of the title is not offered (the [another-act guard](#another-acts-album)) | Deezer's VA *Aladdin (Original Motion Picture Soundtrack)* |
| Without a clean original front of an Album group | The group's representative front (Cover Art Archive, Fanart.tv), then Discogs album masters (`discogs_search_enabled` + token; singles' masters skipped; nearest year first; more than 2 years later skipped). When MusicBrainz has only a single of the title and Discogs an album master, the single's covers are not offered | Hollies 1969 US LP (master 407705), not the UK single's label scan |
| Linked Discogs | Releases linked from the original editions, when fewer than 3 covers were found | *Become What You Are* (Discogs 1242903) |
| Ranking | The original editions' archive fronts are tier 0; with them known, any cover of another design (two stores agreeing on reissue art, the file's current cover, the group's representative) takes the other-edition tier; a title naming the album only by its main title ranks after a full match | The Kings: Apple and Deezer both carry the "and More" artwork as "The Kings Are Here" |

</details>

With an attached release (`release_candidate_id`) or for a researched candidate, discovery follows
that release as described above.

<a id="contextual-artwork-0735"></a>

## The library's own covers

The covers already in the library (a file's embedded cover, folder images, sibling tracks, Plex
posters) are offered only when they belong to the target album, and never as the file's own cover
over again.

**A file's embedded cover.** Reading an embedded cover (current-art preview, sibling-track and local
covers, Plex artwork comparison, group selections) accepts only JPEG, PNG and WebP whose declared
type matches the bytes. The tagger aliases "image/jpg" and "image/pjpeg" (any case) over JPEG bytes
are read as image/jpeg, and the cover is reported, and so re-embedded, as image/jpeg. A type that
names another format (image/png over JPEG bytes) is refused, and the writer accepts only the
standard types.

**Folder, sibling and Plex covers of the target album.** A library cover belongs to the target album
only when its source does:

- a folder image needs a directory named for the album;
- a sibling track's cover needs the sibling's own album and artist tags;
- a Plex poster needs the Plex album the file is in to have the candidate's album title
  (`album_title_key` without a trailing qualifier; a Plex track without an album does not pass) and
  an album artist that is not another act than the candidate's artist and album artist ("Various
  Artists" names no act);
- a folder, sibling or Plex cover whose preview is the file's own embedded front cover (the same
  bytes, or a difference hash within 8, the Plex comparison's *same image* bound) is not offered;
  the discovery's outcomes name "&lt;source&gt; own cover".

Why: Plex takes an album's poster from its files. After an album change that found no safe cover
(for example a Christmas song moved from a compilation to the singer's own album), the re-sync files
the track under the new album with the compilation's cover still embedded, so the "current Plex
artwork" would be that compilation cover, and embedding it would put the compilation cover back. A
sibling of the target album with that album's cover is still offered. Full Auto never embeds folder,
sibling or Plex covers unattended, so a file without a cover of its new album keeps reporting
`no_safe_candidate`.

<a id="reviewer-cover-0752"></a>

## The reviewer's own image

Some albums have no cover any provider describes: a live bootleg show, a "Test Tones" or a "Comedy"
album. The reviewer then names the image, and it takes the place of a discovered one in the same
plan.

| Source | Accepted | Checked | Bound by the confirmation |
|---|---|---|---|
| `image_path` (desktop: **Choose Image File…**) | A local or UNC `.jpg`, `.jpeg` or `.png` file: a photo the taper put in the show folder, an image the operator prepared | A regular file (no link or reparse point), 1 byte to 25 MB, unchanged while it is read; JPEG or PNG by its bytes; a complete decode within 16,384 px a side and 40 MP | Its path and SHA-256; execution refuses when the file's content changed |
| `image_url` (desktop: **Use Image URL…**) | HTTPS on Cover Art Archive (`coverartarchive.org`, `archive.org`), Apple (`*.mzstatic.com/image/`), Deezer (`cdn-images.dzcdn.net/images/cover/`) or Discogs (`i.discogs.com`), for example the act's other album; optional `provider_key` naming the same provider | Fetched by that provider's image client: the allow-list on the request, every redirect and the final address, the image rate limit, 25 MB, the same decode; a Cover Art Archive original keeps its 1200 px fallback; an optional `sha256` must match the download or the embedded rendition; needs online lookups | Its URL, final address and the download's SHA-256 (the plan's bytes are written; execution downloads nothing) |

- The embedded rendition follows `artwork_max_dimension` and the format's cover types as for any
  cover; the cohort scope (`exact`, or the exact same-album cohort), the transaction, Undo and the
  Plex poster follow-up are the same as for a discovered cover.
- In Full Auto a reviewer image is only ever an explicit `artwork_choices` entry (`{"image_path"}`
  or `{"image_url"}`). The preview binds the file's SHA-256, so a file changed before the run
  refuses the confirmation (preview again), and one that is missing, no image or changed by the
  track's write leaves the cover as it is (`reviewed_choice_unavailable`; the album change is still
  written and the track joins the artwork retry list).
- A byte-identical copy following a written twin does not inherit a reviewer's image file; choose it
  for the copy explicitly.
- A provider's image id alone cannot name an image no discovery offered; use its URL.

<a id="representative-covers-0786"></a>

## Representative covers

Some tracks have no original cover anywhere: private recordings, kids' and budget albums, DJ
mixtapes, holiday and novelty tracks. Rather than leave them without art, BeatNeat can find a
representative image (the act's own album, a photo of the act, an image of what the title names) or
draw a text cover. By default one is embedded only through a reviewed pin, and it is marked so that
a later run can replace it with an original.

**Finding one.** `artwork.discover_representative` (desktop: Write Cover Only > Find a
Representative Image) takes a file and/or the texts (title, artist, album, album artist, date; the
file's tags fill what is not named) and returns ranked candidates, nearest first, in the kinds and
order of [`representative_cover_kinds`](settings/covers.md#setting-representative-cover-kinds):

| Kind | What it is | Sources |
|---|---|---|
| `artist_album` | The act's own album closest in time to the track's date; an album that carries the song ranks first (the album the song appeared on later) | Deezer's artist albums and track search; MusicBrainz's album and EP release groups with their Cover Art Archive fronts (compilations, live albums, DJ mixes and remix albums left out) |
| `artist_photo` | A picture of the performing act (never "Various Artists") | The Wikidata item MusicBrainz links (its image, P18, a free-licensed Commons file); Deezer's artist picture; the Discogs artist page's images (the stored token) |
| `keyword_image` | A free-licensed image of what the words name | Wikimedia Commons searches (bitmaps) for the themes ("Wedding March": a wedding and a pipe organ; "Easter Party Music": Easter eggs; a Christmas title: a Christmas tree), the places ("San Antonio Rose": San Antonio) and the other words of the album and title; disc, track and volume numbers, dates, years, URLs, featured credits and version notes are left out (`domain/cover_keywords.py`) |
| `generated_text_cover` | Last, when [`representative_cover_generated`](settings/covers.md#setting-representative-cover-generated) is on: a 1,000 x 1,000 PNG with the album and artist in clean type | Drawn locally (Pillow), deterministic; its address `mp3gen:text-cover/v1/...` is its own description |

- Every candidate is `representative: true` with `representative_kind`, its source, its licence and
  attribution where known (a Commons image's licence class, name, URL, author and credit line),
  `pin_target` (with `representative_kind`), `perceptual_hash`, `sha256` and pixel size.
- [`representative_cover_license`](settings/covers.md#setting-representative-cover-license) keeps public-domain, CC0,
  attribution and share-alike licences by default (`free`; `free_no_share_alike`, `public_domain`);
  an unknown or non-free licence is never offered.
- Within a kind, a candidate at least `reviewed_cover_min_pixels` on its short side ranks before a
  smaller one.
- [`representative_cover_tie_in`](settings/covers.md#setting-representative-cover-tie-in) (`avoid_tie_in`, default)
  ranks a film or TV tie-in cover of the act after its other covers, photos and keyword images,
  before the generated cover; `nearest_first` keeps the nearest-first order.
- Each provider keeps its rate limit (Deezer at most 2 a second; MusicBrainz, Discogs, Wikidata and
  Commons 1) and its cache; Wikidata and Commons need no key and are asked with a descriptive
  User-Agent.
- Nothing is written. With a path, the discovery is remembered for the unchanged file (context
  `representative:...`, 12 hours) so a pin by `provider_key` and `image_id` finds it.

**The generated text cover.**
[`representative_generated_cover_text`](settings/covers.md#setting-representative-generated-cover-text) chooses what
it shows: the album and the artist (`album_and_artist`, default), the artist alone (`artist_only`:
no title, no year, a cover an act's tracks can share) or the album alone (`album_only`); a pin's
`generated_text` makes the same choice. The texts the reviewer passes win over the file's tags (the
reviewer's ASCII artist over the file's accented album artist, for example). Pillow's bundled font
has Basic Latin only, so letters it lacks (accented, Cyrillic) are drawn with an installed font: one
that covers the whole text, else letter by letter. Covers the bundled font can draw stay byte for
byte the same.

**Writing one.** A representative cover is embedded only through an explicit reviewed pin:
`artwork.cover_only` (Write Cover Only), Full Auto's `artwork_choices` (a held track's reviewed
cover and cover retries too) and tranche cover pins. Full Auto never picks one itself unless
[`full_auto_representative_covers`](settings/covers.md#setting-full-auto-representative-covers) is
`automatic_when_none` (default `pins_only`; `never` refuses even a pinned one). A pin by URL names
`representative_kind`; a Wikimedia image or a generated cover is always representative.

Every artwork check applies:

- allowed hosts (Commons images only on `upload.wikimedia.org` and `thumb.wikimedia.org` under
  `/wikipedia/commons/`, Deezer artist pictures on `cdn-images.dzcdn.net/images/artist/`);
- decoded-image validation;
- the reviewed SHA-256 or perceptual hash;
- backup, verification, journal and Undo.

**The journal mark and the upgrade path.** The artwork transaction of a representative cover carries
`cover_marker` (`representative`, `representative_kind`) in every event, so a later run can tell it
from an original. Such a cover is always its own artwork transaction (Full Auto does not fold it
into the metadata rewrite).

`artwork.cover_upgrades.list` lists the files whose newest committed, not undone cover write is
marked, with `still_embedded`. A file is followed from the path the journal recorded to where it is
now, through the inventory path history:

- a rename, a standardized name or a move into an album folder keeps the mark;
- a later cover write of the moved file replaces it;
- a different file that later takes the old path never inherits it.

Each entry names its current `path` and its `journal_path`. `artwork.cover_upgrades.check` searches
each such file's album again (the values discovery of `artwork.discover`) and reports
`original_found` with the best original's `pin_target`, which a reviewer looks at and writes with
`artwork.cover_only`.

## The preferred cover size

A larger, higher-quality cover is always preferred, but a small cover is better than none when
nothing else exists.

- **The largest rendition first.** A reviewed cover's writer (Full Auto's `artwork_choices`, a held
  track's cover, a cover retry, `artwork.cover_only`) first takes the largest rendition of the same
  image the provider serves: a Cover Art Archive 250, 500 or 1200 rendition becomes the original
  (else the 1200), an Apple 600 rendition the 3,000 px one, a Deezer 250 or 500 cover the 1,000 px
  one. The larger rendition is kept only when it decodes larger and is the same picture by its
  perceptual hash (`larger_rendition_url`).
- **Discogs thumbnails.** A Discogs thumbnail becomes its full image through a discovery
  (`reviewed_cover_discogs_full_size`).
- **Below the minimum.** A cover still under
  [`reviewed_cover_min_pixels`](settings/covers.md#setting-reviewed-cover-min-pixels) (300) on its short side is
  decided by [`reviewed_cover_below_minimum`](settings/covers.md#setting-reviewed-cover-below-minimum):

| Choice | A cover under the preferred size |
|---|---|
| `allow_when_no_larger` (default) | Embedded when no other acceptable front at least the minimum was offered for the file (its discoveries this process remembers; for a representative cover, another candidate of its kind) or the pin says `allow_small: true`; reported `cover_below_preferred_size` (width, height, minimum; informational, no attention) and marked in the journal (`below_preferred_size`, `allow_small`), so `artwork.cover_upgrades.check` looks for a larger original later. Refused (`reviewed_cover_too_small`) when a larger front was offered; the refusal names it |
| `refuse` | Refused (`reviewed_cover_too_small`) |
| `always_allow` | Embedded and marked whatever else was offered |

Example: a 1949 78-rpm single whose only image anywhere is a 224 x 224 Discogs label scan is
embedded and marked; a 150 px Discogs thumbnail whose 600 px release image a discovery offered is
replaced by that image.

| Setting | Default | Choices |
|---|---|---|
| `representative_cover_kinds` | `artist_album`, `artist_photo`, `keyword_image` | any of the three, in order |
| `representative_cover_generated` | on | bool |
| `representative_generated_cover_text` | `album_and_artist` | `artist_only`, `album_only` |
| `representative_cover_license` | `free` | `free_no_share_alike`, `public_domain` |
| `full_auto_representative_covers` | `pins_only` | `never`, `automatic_when_none` |
| `representative_cover_tie_in` | `avoid_tie_in` | `nearest_first` |
| `reviewed_cover_below_minimum` | `allow_when_no_larger` | `refuse`, `always_allow` |

## Reviewed covers: size, Discogs pins and large originals

A reviewed cover is one a reviewer pinned: Full Auto's `artwork_choices` on a written or held track,
a tranche's cover, a cover retry or `artwork.cover_only`. These rules make sure the pinned picture
is the one written, at a useful size. The settings with a key below are in Settings > Covers and art > Covers chosen in Review.

| Rule | Detail | Setting |
|---|---|---|
| A reviewed cover has a preferred minimum size | The minimum applies to a reviewed cover's short side (0: no minimum), so a pinned thumbnail, such as one of Discogs' 150-pixel `uri150` images, is not embedded as an album cover. What happens below it is [`reviewed_cover_below_minimum`](settings/covers.md#setting-reviewed-cover-below-minimum): by default the smaller cover is embedded only when no larger rendition of the same image and no other acceptable front at or above the minimum was found; with `refuse` it is refused (`reviewed_cover_too_small`, attention, no cover retry, and the file keeps its cover) | [`reviewed_cover_min_pixels`](settings/covers.md#setting-reviewed-cover-min-pixels) (300 px) |
| A Discogs thumbnail takes its full image | A reviewed Discogs thumbnail URL is replaced by the full image of the same stored Discogs image when a discovery offered it (`discogs_full_size`); `artwork.discover` names the full-size `pin_target` | [`reviewed_cover_discogs_full_size`](settings/covers.md#setting-reviewed-cover-discogs-full-size) (on) |
| A Discogs pin as the reviewer downloaded it | Discogs' image proxy serves one signed URL as other bytes depending on the request's Accept header, so a reviewer's SHA-256 can differ from the tool's download. When they differ, the same signed URL is fetched again with a browser's and other common Accept headers; when one returns exactly the reviewed bytes and the tool's download is the same picture (a perceptual hash within 8 bits), the pin is accepted (`discogs_same_url_variant`) in `artwork.cover_only`, Full Auto's `artwork_choices` (a tranche's cover pins) and the preview's prefetch | [`reviewed_cover_discogs_same_url`](settings/covers.md#setting-reviewed-cover-discogs-same-url) (on) |
| Pin both hashes | `artwork.discover` reports each candidate's `perceptual_hash` and `preview_sha256` (of the bytes the tool fetched), and each `pin_target` a `perceptual_hash`; a pin names `sha256` and `perceptual_hash` | — |
| A null pin field is absent | A null optional pin field (`image_id`, `image_url`, `sha256`, `perceptual_hash`) counts as absent in Full Auto's `artwork_choices`, a tranche's cover and `artwork.cover_only`: `{provider_key, image_id: null, image_url, sha256, perceptual_hash}` is the reviewed image by its URL. A pin left without any image is refused naming the null; a malformed discovered-image pin names its problem | — |
| A Cover Art Archive original too large to use | An original too large to use (example: the Cover Art Archive original of Journey's *Escape* is 26.5 MB) falls back to the image's renditions in turn, to the one whose SHA-256 is the pin, every time. The failed original is remembered, so later rows ask for that rendition first and the larger-rendition step does not download it again. `drop`: an original too large to decode is replaced by the discovery's preview when it holds one, or the candidate is dropped | [`reviewed_cover_caa_large_original`](settings/covers.md#setting-reviewed-cover-caa-large-original) (`pinned_rendition`; `drop`) |
| A cover retry is checked | After a cover retry, each retried file's front is compared with its pin (its SHA-256, else the pinned picture's perceptual hash). A retry whose front is another picture, such as another album's front, stays pending and is reported | [`cover_retry_verification`](settings/covers.md#setting-cover-retry-verification) (`perceptual_check`; `off`) |

<a id="folder-artwork-0743"></a>

## Folder artwork in mixed-album folders

A folder image is right for a folder of one album, but Plex lends it to every album of a folder that
holds several. BeatNeat audits such folders, moves their images to recovery on request and
repairs the Plex posters; it never touches audio.

```mermaid
flowchart LR
    A["Audit (read-only):<br/>folder images + albums of the tracks"] --> B{"Mixed-album folder<br/>outside the manual lane?"}
    B -->|no| K["Keep the image<br/>(right for its one album)"]
    B -->|yes| C["Preview, confirm:<br/>move images to managed recovery<br/>(network) or Recycle Bin (local)"]
    C --> D["Plex repair per album"]
    D -->|tracks embed one cover| E["Upload it, verify by content"]
    D -->|no embedded cover| F["Refresh album, verify the folder<br/>image is gone: needs a cover"]
    C --> U["Undo: restore exact bytes<br/>and attributes"]
```

| Rule | Behavior | Governed by |
|---|---|---|
| Which images are folder art | Plex local-media poster names `cover`, `folder`, `front`, `album`, `albumart`, `poster`, `thumb`, `default` (`.jpg`, `.jpeg`, `.png`, `.tbn`), Plex backgrounds (`art`, `background`, `backdrop`, `fanart`), Windows Media Player `AlbumArtSmall.jpg` and `AlbumArt_{GUID}_Large.jpg` / `_Small.jpg`, hidden or not. Links and reparse points are skipped | — |
| Single vs mixed | The folder's tracks are grouped by album title (case, punctuation, bracketed qualifiers and a trailing disc number ignored, so "Essential Dance 2000 (Disc 2)" is "Essential Dance 2000"). Two or more titles make a mixed-album folder; one title (even by several album artists, as on a compilation) is a single-album folder whose image is right and is never touched. Tracks without an album title do not count. Tags come from the inventory when its row is current (same size and mtime), otherwise from the file (at most 256 reads per folder) | — |
| Manual lane | Configured intake folders and their subfolders; none when the list is empty. Additional exclusions and their subfolders stay in place. | `intake_folders` setting and `excluded_roots` argument |
| Quarantine | Exact preview (path, size, mtime of every image), then a confirmation id, then the move: network images are copied to `<backup>/folder-art-recovery/<batch>/<operation>/<n>/<name>`, verified by SHA-256 and only then removed from the share (a read-only attribute is cleared only for the removal); local images go to the Recycle Bin. Each folder is one journaled operation (more than 24 images: several) in `duplicate_recovery_events` (kind `library_delete`, `details.artifact = folder_art`); its STARTED event carries the plan. One preview covers the selected folders. The moves share a batch. Never audio | recovery folder, recovery limits |
| Undo | `library.folder_art.restore` takes the batch id or one folder operation id and restores every managed-recovery image not restored yet: SHA-256 checked, copied to a hidden staging name, renamed into place, attributes (hidden, system, read-only, archive) set back. An occupied name is refused and its copy kept. Recycle Bin images are restored from the Recycle Bin | — |
| Plex repair | For every Plex album with tracks in the folders: tracks whose embedded covers agree (perceptual hash within 8 bits) give one cover (the largest), uploaded through the poster route and verified; an album whose poster is a folder image (still in the folder or recorded at quarantine) and whose tracks embed no cover is refreshed, then verified to no longer show that image (`refreshed_no_poster` and `refreshed_other_poster` need a cover, `still_folder_art` means Plex kept it). An album whose poster is already its cover is left alone | `plex_*` settings |
| `plex.compare` | With content verification, a poster that matches (within 8 bits) a folder image of the track's mixed-album folder is `folder_art_override`, with or without an embedded cover (not `presence_only` or `different_image`); `needs_cover` is true when the file embeds none. Folder-image fingerprints are cached by exact path, size and mtime (30 days). The delayed poster re-check uploads the embedded cover over such a poster like a different image and lists the others as `needs_cover_paths` | — |
| Notices | Full Auto (`folder_art_attention`, event `folder_art_attention`) and Plex Sync (`folder_art_attention`) report written or synchronized tracks in a mixed-album folder with folder art and point to `library.folder_art.quarantine.preview`. Only a compilation's sleeve is quarantined automatically (below) | `full_auto_quarantine_compilation_folder_art` |

<a id="compilation-sleeves-0770"></a>

**A compilation's sleeve as folder art.** When a batch moves a folder's tracks off a compilation to
their own albums, the folder becomes a mixed-album folder whose `Folder.jpg` or `AlbumArt*.jpg` is
the compilation's sleeve, and Plex shows that sleeve for every album of the folder. Full Auto moves
such images itself and checks the posters twice:

| Rule | Behavior | Governed by |
|---|---|---|
| Which folders | A folder of a written track whose album before the write was a compilation (a recognized chart, promo or DJ series, or a Various Artists album) and is another album now, when the folder is a mixed-album folder outside the manual lane with folder art and no track of it still names that compilation (`compilations_left`) | `full_auto_quarantine_compilation_folder_art` (on; bound by every Full Auto preview) |
| Which images | The folder images whose perceptual hash is within 8 bits of no track's embedded front cover (at most 64 tracks read): they show no album of the folder. An image an album of the folder still embeds, or one that cannot be read, stays (`kept` with its reason) | **fixed** |
| The move | To verified managed recovery in the recovery folder, local images too (never the Recycle Bin), one journaled operation per folder with `origin` `full_auto_compilation_sleeve`; recovery limits apply; `library.folder_art.restore` (the batch id in `undo`) puts them back. Without a recovery folder nothing moves (`no_backup_directory`) | recovery folder, recovery limits |
| Report | `folder_art_quarantine` (`status`, `moved_count`, `folders` with `moved`, `kept`, `compilations` or the skip `reason`, `moved_folders`, `undo`) and the event `folder_art_quarantined`; the moved folders' written tracks join the delayed poster check | — |
| Second poster check | After the first delayed poster check the posters are checked once more, one settle delay later (shared with a second metadata round when there was one), and any poster Plex put back is re-synchronized (`plex_delayed_artwork_recheck.second_recheck`) | `plex_second_poster_recheck` (on) |

Plex's album posters themselves (lost, shrunken or too large to upload) are covered under [Album
posters in Plex](plex-synchronization.md#album-posters-in-plex).

## Cover rules of the release policy

Three rules of the release policy choose covers. They sit in Settings > Covers and art with the
representative covers, and each is registered in the rule-conflict detector. See
[Covers](../album-choice-rules/covers.md#covers).

| Situation | Default | Setting |
|---|---|---|
| Which country's cover | The original country's front; another country's issue only when nothing else is usable. Discovery adds one cached dated-editions browse for the cover's country | [`artwork_original_country_front`](settings/covers.md#setting-artwork-original-country-front) |
| A kept row's reviewed or embedded cover | Replaced only when wrong or missing, not merely small or another edition's (a pin may say why: `replace_reason`). Bound into the Full Auto preview when it is not the default | [`reviewed_cover_replace_on`](settings/covers.md#setting-reviewed-cover-replace-on) |
| A representative cover whose nearest own release is a film or TV tie-in (Full Blown Rose: the "Tru Calling" single's cover is the show's) | Tie-in covers (a soundtrack title, MusicBrainz's Soundtrack type, a title naming the film or show a soundtrack of the song is from, the same picture elsewhere) rank after the act's other covers, photos and keyword images, before the generated cover; each candidate names why (`tie_in`) | [`representative_cover_tie_in`](settings/covers.md#setting-representative-cover-tie-in) |

- The tranche verification accepts a cover kept on purpose under the kept-row rule, and the same
  picture already embedded: `artwork_current_cover_kept` reaches the tranche's summary, and the
  message of an eligible row does not say "kept row".
- Representative covers, which non-music groupings use too, take keyword images by a reviewer's
  keywords
  ([`representative_cover_keyword_overrides`](settings/covers.md#setting-representative-cover-keyword-overrides))
  and weigh acts of the same name
  ([`representative_cover_same_name_acts`](settings/covers.md#setting-representative-cover-same-name-acts)).

## Reviewed covers a provider serves differently

A reviewed (pinned) cover is the exact picture a reviewer chose. These settings, in Library →
Reviewed covers, decide what happens when the provider serves it differently later.

| Setting | Default · alternative | What it does |
|---|---|---|
| [`reviewed_cover_reencoded_pin`](settings/covers.md#setting-reviewed-cover-reencoded-pin) | `perceptual_match` · `exact_bytes` | A reviewed cover its provider (Deezer, Apple) serves re-encoded on a later fetch is accepted as the pinned picture when the tool's record of the pinned bytes matches: same size, perceptual hash within 4 bits, grey sample within 6 levels (`perceptual_reencoded`) |
| [`reviewed_cover_caa_rendition_fallback`](settings/covers.md#setting-reviewed-cover-caa-rendition-fallback) | `other_renditions` · `pinned_url_only` | A pinned Cover Art Archive rendition such as a `-1200.jpg` answering HTTP 500: the same image's original, then its other sizes, the first that is the pinned picture (`caa_rendition_fallback`, URLs and failure recorded); a cover retry tries them before the failing address |
| [`reviewed_cover_caa_large_original`](settings/covers.md#setting-reviewed-cover-caa-large-original) | `pinned_rendition` · `drop` | A reviewed Cover Art Archive pin whose original is too large or unsafe to decode falls back to the image's renditions in turn, the one whose SHA-256 is the pin, every time, and the original is remembered (later rows ask for the pinned rendition first; the larger-rendition step does not download it again); a usable original is still asked for first. `drop`: the discovery's preview, else the candidate is dropped ([reviewed covers](operations-providers-and-performance.md#group-processing-0794-part-a)) |
| [`cover_retry_verification`](settings/covers.md#setting-cover-retry-verification) | `perceptual_check` · `off` | Each cover-only retry checks the retried file's front against its pin (SHA-256, else the pinned picture's perceptual hash); another picture keeps the retry pending and is reported (`verification_mismatch_count`; a tranche's `cover_retry_mismatch`) ([reviewed covers](operations-providers-and-performance.md#group-processing-0794-part-a)) |
| [`full_auto_reviewed_cover_resolution`](settings/covers.md#setting-full-auto-reviewed-cover-resolution) | `store_first` · `discover_first` | A cover pinned by its address and SHA-256 is written from the copy the plan fetched, checked and stored (with its larger rendition, stored once per picture, or the pinned bytes when none is larger); a tranche passes such pins without the discovery's `image_id`, and Full Auto resolves a stored pin before any fresh discovery (`artwork_choice_source` `reviewed_cover_store`); a Discogs thumbnail pin keeps its discovery route. `discover_first`: a fresh discovery first ([stored covers](operations-providers-and-performance.md#group-processing-0796-part-c)) |

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Previous: [Tags and names a write produces](tags-and-names-a-write-produces.md) · Next: [Duplicate copies](duplicate-copies.md)
