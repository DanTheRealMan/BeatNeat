<a id="safety-gates"></a>
# <img src="../../src/beatneat/assets/icons/backup.svg" width="28" alt=""> Safety gates

**[How BeatNeat works](../business-logic.md)** · Previous: [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex) · Next: [Operations, providers and performance](operations-providers-and-performance.md)

Every change to a file passes the same gates: Full Auto writes only what its evidence proves, every
write is previewed, journaled, backed up and verified, and damaged or unreadable sources are held
for a person instead of being written. This section describes those gates, the recovery space they
use and what happens when storage or Plex is unavailable.

> [!IMPORTANT]
> A write that cannot be verified is rolled back, and every completed write can be undone from
> History. Evidence stages (scan, audit, fingerprint, lookup, research, artwork discovery) never
> modify media.

<a id="full-auto-decisions"></a>

## Full Auto: evidence, routes and gates

Full Auto approves and writes tracks without a human click, one track at a time, and only after a
fixed series of gates. This subsection explains the gates, the evidence tiers that decide which
fields are written, the cover rules applied at write time, the outcomes a track can end with and
the preview that binds a batch.

Full Auto runs as `library.full_auto.preview` / `.execute` (desktop **Full Auto Process**,
implemented in `automation/service.py`).

```mermaid
flowchart TD
    START(["Full Auto Process · selected tracks · preview_id"]) --> G1{"Settings gate<br/>full_auto_processing_enabled · online_lookup_enabled<br/>embed_artwork · backup_directory"}
    G1 -->|missing| X1["Blocked: names the missing setting"]
    G1 --> G2{"Source health<br/>inventory · metadata · fingerprint · integrity"}
    G2 -->|truncated final frame| TF{"truncated_frame_handling"}
    TF -->|"repair (trim waits for the write)"| G3
    TF -->|write_as_is| G3
    TF -->|skip| X2
    G2 -->|fail| X2["Source Recovery Required"]
    G2 --> G3["Prepare evidence in waves of 12–48<br/>audit · fingerprint · identify · Deep Research"]
    G3 -->|provider outage| X3["Provider Retry Queued<br/>30 s → 6 h"]
    G3 --> G4{"Safeguards<br/>manual decision · research safeguard<br/>version conflict · release hold"}
    G4 -->|manual decision| KEEP["Never overridden"]
    G4 --> G5{"Identity guard<br/>filename or tags agree · recording ≥ 0.80<br/>filename and tags name one song and act<br/>safe artist re-credit"}
    G5 -->|fail| REV["Stays in Review"]
    G5 --> TIER{"Evidence tier"}
    TIER -->|strong| STRONG["Write every field"]
    TIER -->|moderate| MOD{"full_auto_moderate_evidence"}
    MOD -->|apply_confident_fields| CONF["Write proven fields, lock the rest"]
    MOD -->|hold_track| MRR
    TIER -->|held| MRR["Manual Release Review"]
    TIER -->|none| UNR["Unresolved After Complete Research"]
    STRONG --> ART["Artwork gate"]
    CONF --> ART
    ART --> TRIM["Trim a truncated final frame<br/>(repair setting, this file only)"]
    TRIM --> TX["Verified write transaction"] --> PLEX{"plex_sync_mode"}
    PLEX -->|automatic| SYNC["Plex sync + verify"] --> OUT(["Applied · No Changes"])
    PLEX -->|manual| OUT
```

> [!IMPORTANT]
> An explicit manual approval is authoritative. Full Auto writes it as approved and never
> researches it again or rechecks its album, even when the album looks like a collection. Changing
> the file resets the approval; a reviewer can reopen it in Review.

### Before the gates: rescans, missing fingerprints and reused research

- **A changed file is rescanned first.** A file that changed since it was inventoried is rescanned
  before the source-health gate, as `library.scan` of the file would, and so is every such file
  `library.process` researches. Its old row describes other bytes, and an audit of it would report
  `stale_inventory`, which the gate would take for an unreadable source. A file the rescan cannot
  read is still Source Recovery Required. While a transaction for the file still needs recovery
  attention and could record it, the file is not rescanned and the item says so
  (`transaction_recovery_pending`, see [the roll-forward](#roll-forward-0738)).
- **A reviewer's approval of a file fpcalc cannot fingerprint is written.** Such a file's
  fingerprint stays *failed*, with the source-bound *unavailable* stand-in row (see
  [Audio fpcalc cannot decode](#undecodable-audio-fingerprinting)). It passes the source-health
  gate when both of these hold:
  - the only failure is that stand-in: media inspection succeeded, the duration is positive, there
    is no other integrity failure except a handled truncated final frame, and the source is
    readable (inventory status `ok`, or `no_id3` / `no_tags` with a current audit of pass or
    attention);
  - its latest Review decision is a manual approval (`review.approve`, `review.approve_values`);
    the `manual` anchor is accepted too.

  An automatic or Full Auto approval, including a confident-field approval, still stops it
  (`_full_auto_manually_approved_without_fingerprint`), and any other health failure still refuses
  the file. Example: a 0.5-second test-tone FLAC without tags (`no_tags`), with reviewer-supplied
  values, an audit of *attention: very short audio* and fpcalc's *Empty fingerprint*, is written.
- **Research that is still current is reused.** A track whose current identification run is a
  completed Deep Research of the same file (size, modified time, fingerprint), stamped with
  today's resolver and research policy (the album and featured-artist settings are part of the
  stamp), is not researched again just because it ended ambiguous or unresolved. A changed file,
  changed settings, an incomplete run (`failed_retryable`), a due provider retry, a pre-policy
  proposal or an unproven collection album still trigger research. A soundtrack or compilation that
  Deep Research proposed on purpose as the song's first release (the Various Artists original
  policy) is not treated as an unproven collection, so an approval of it stands.

<a id="rereview-holds-0783"></a>

### Holds that protect a track's identity

Full Auto holds a track for Review when its evidence could name another recording or another act.
Each hold is a setting (Settings > Identification and research > Recording identity, except where noted); `review`, the default, holds.

| Rule | Detail | Setting |
|---|---|---|
| The fingerprint names another recording | Full Auto's full and album routes hold a proposal that is not a recording the file's fingerprint names (`fingerprint_disagrees_release`) | [`full_auto_fingerprint_disagrees_release`](settings/identification.md#setting-full-auto-fingerprint-disagrees-release) (`review`; `allow`) |
| The catalog route needs the fingerprint | The catalog route (an album a catalog names, no MusicBrainz release proof) is not taken for a proposal that is not a recording the file's fingerprint names, unless research took its identity from an edit's own recording. The track takes the identity route or is held: the album and date wait for Review, and its confident identity fields may still be written. `allow` takes the catalog route despite the marker | `full_auto_fingerprint_disagrees_release` (`review`; `allow`) |
| An unreliable header holds the album | An automatic album write of a file whose header duration disagrees with its decoded audio is held (`header_duration_unreliable`). Example: 5:33 by its header, 3:42 by its audio; players and Plex show the header's length, and which recording the file is needs a look. A file whose MPEG frames were counted ([counted lengths](../business-logic.md#counted-lengths-0785)) is not held for its header. `decoded` lets research's decoded length decide | [`full_auto_unreliable_header_duration`](settings/identification.md#setting-full-auto-unreliable-header-duration) (`review`; `decoded`) |
| A placeholder title is no identity | A proposal matched on a placeholder title ("Track01", "Track 10", "Untitled") that the fingerprint does not confirm is held (`placeholder_title`). `allow` treats such a match like any other | [`full_auto_placeholder_title`](settings/identification.md#setting-full-auto-placeholder-title) (`review`; `allow`) |
| A file name of several parts | When no part of a multi-part file name names the proposal's act or song, the proposal is another act's (`proposal_names_another_act`). Example: "Comedy - South Park - (Big Gay Al) - Back That Ass Up.mp3" tagged Al Green "Back Up Train" | [`full_auto_identity_mismatch`](settings/identification.md#setting-full-auto-identity-mismatch) (Settings > Tags and names) |

### Evidence tiers and routes

The tiers are documentation terms. The code expresses them as proof routes, returned by
`_full_auto_review_selection`, and as hold reasons.

| Tier | Route in code | When | Result |
|---|---|---|---|
| **Strong** | `written-twin` | The proposal is the values written to a byte-identical twin that still qualifies, approved by a reviewer or by Full Auto under today's album and credit settings (see [Byte-identical copies](tags-and-names-a-write-produces.md#written-twin)) | Every carried field written exactly as written to the twin, and the twin's cover when it was replaced by a catalog image |
| **Strong** | `release` | `_full_auto_candidate_has_canonical_original_release` passes, for example an AcoustID + MusicBrainz recording ≥ 0.95 with release ≥ 0.48, or independent Apple + Wikidata proof ≥ 0.98 / ≥ 0.50 | Every field written; title and artist kept only if in doubt (see [Doubtful titles](#doubtful-titles)) or an unsafe re-credit |
| **Moderate** | `album` | Album proven but the date is disputed (catalog date conflict, uncorroborated precision, undated edition) | With confident fields and the same album: all but **Date** written. An album change never keeps the replaced album's date: it writes the corroborated year, or the album change is held (`original_album_date_unverified`) and only confident title, artist and composer fixes are written |
| **Moderate** | `catalog` | Song on the album's own tracklist or an exact catalog track, a second catalog names the album, nothing contradicts it (`_catalog_album_evidence_is_sufficient`) | Album **and** date written |
| **Moderate** | identity-only | Recording ≥ 0.80 and filename or tags agree, release unproven | Title, artist (when safe) and composer written; album, album artist, date, genre, producer, publisher and cover kept. The date is written when research names the file's own album with its earlier original date ([same album dated from its original release](#same-album-original-date)) |
| **Held** | hold reason | Compilation debut, remake, live source, later edition, a much later album's bonus disc, an earlier album of the same song, an LP 8+ years after the song's single, a mislinked tracklist or a two-act release, catalog-ID title, missing chronology, album postdates the source context, the file's own soundtrack came no later than the album (`soundtrack_source_predates_album`), a sequel title (`sequel_title_recording`), another act the fingerprint does not confirm (`artist_recredit_fingerprint_disagrees`), a file more than 1.5 times as long as the proposed recording that the fingerprint does not name (`file_much_longer_than_recording`), … | Manual Release Review; confident title and artist fixes may still be written with the release kept |
| **None** | — | No candidate survives complete research | Unresolved After Complete Research |

With [`full_auto_moderate_evidence`](settings/automation.md#setting-full-auto-moderate-evidence) set to `hold_track`,
every moderate route becomes a Review hold (the default `apply_confident_fields` writes the proven
fields and locks the rest).

![Fields written by each Full Auto route](../../src/beatneat/assets/docs/full-auto-fields.svg)

<a id="same-album-original-date"></a>

### Same album dated from its original release

A file is often tagged with exactly the album research proposes, but dated with its reissue or
remaster year (Thin Lizzy *Jailbreak* 1990 → 1976, Kansas *Leftoverture* 2001 → 1976, *Midnight
Special* 1989 → 1961). With `apply_confident_fields`, the identity-only route then writes the
proposal's date (the one the release route would write) and keeps every other release field
(`_full_auto_same_album_original_date`), when all of these hold:

| Condition | Evidence |
|---|---|
| The same album | Deep Research (today's *original-album verification* and *precision-guards* stamps) names the file's album; `metadata_values_differ` ignores case, spacing and look-alike punctuation, and the file's album spelled without its diacritics is the same album |
| An earlier year | The proposal's year is before the file's tagged year; a file without a tagged year is left alone |
| The act's canonical original album | *canonical primary album release context* (fresh, or a reused proposal's *retained …*) with a MusicBrainz release and release group, *reused album dated from its original release v1*, or an exact original-era catalog album version or track |
| The song was on the first edition | The recording is linked to an original-era edition, or *reused album dated from its original release v1*, or *original album tracklist lists the song v1*; this also answers the later-edition membership hold (`original_recording_membership_unproven`), and no other hold |
| Nothing against it | No bonus-edition or later-disc bonus track, undated edition, catalog date conflict, uncorroborated precision, fingerprint disagreement, remake, edit outside the album's era, live or remix source, soundtrack or compilation original, reissue-series edition, catalog album before the recording, postdating album or version-duration conflict marker; the file's album is not a live, remix, compilation, archival (*Remastered*, *Collection*, …) or edition-suffixed (*Deluxe Edition*) title, a catalog identifier or a *Various Artists* release; the edition is not a bootleg, promotion or pseudo-release |

The album, album artist, cover, genre, producer and publisher are kept; title, artist and composer
follow the identity route, and the filename is kept unless they change. The Full Auto item reports
`date_reason` *same album dated from its original release* (`SAME_ALBUM_ORIGINAL_DATE_REASON`), the
batch counts written ones in `same_album_original_date_count` and the activity summary names them.
Plex receives the written date with the title and artist; the kept album, album artist and cover
are never published. The route is recomputed from the saved approval and its candidate, so a
replayed approval takes it too (`_full_auto_same_album_date_route`).

<a id="filename-tags-0728"></a>

### Filename and tags that name different songs or acts

When a file's name and its tags disagree about the song or the act, only the fingerprint can tell
which one the audio is. Each rule below holds the track for Review unless the fingerprint confirms
the proposal's recording (a fingerprint-led proposal the fingerprint does not dispute). The four
filename-against-tags rules are one function, `_full_auto_filename_tags_decline`, which the Review
tier estimate can call too.

**The filename names another song than the tags, and research agrees with one of them.** When the
filename and the tags name different songs (lenient title similarity below 0.60), nothing is
automatic unless the fingerprint confirms the proposal.

- A title-only filename counts too (`filename_title_names_another_song`): with no artist in the
  name, the tags alone would decide. Example: "05 Cowboy Up.mp3" carrying track 01's tags (Toby
  Keith "Should've Been a Cowboy").
- So does an "NN Artist - Title" filename whose bare track number leaves the order unknown ("15
  Summertime Girls - Y&T" is Title - Artist, so no filename identity is read). When neither name,
  in either position, is the tags' act or song, the track is held
  (`filename_names_another_act_and_song`). Example: "04 Jack Ely - Louie, Louie.mp3" carrying its
  sibling's The Drifters "Please Stay" tags.
- Not a conflict: generic names ("Track 05", "01"), bracketed or braced extras ("Title {From X}",
  "Title [Ballroom Version]"), one title inside the other (a medley or segment filename, a
  subtitle, the act's name without a separator), and filenames whose act or song agree after
  normalization. "NN - Title", "NN - Artist - Title" and chart-style prefixes
  ("1998-011-Artist-Title", "030(16) - Artist - Title") keep their usual reading.
- A filename that spells the tags' bracketed subtitle names the same song, either way round
  (`title_is_the_others_subtitle`): "The Train.mp3" tagged Quad City DJ's "C'mon 'N' Ride It (The
  Train)". A title, without its own bracketed parts, that equals a bracketed or braced part of the
  other (after the usual normalisation and a leading "The", "A" or "An") is the same song. A
  version, year, default-cut, featured or part label is no subtitle, and two titles that only
  share a bracketed part ("A (From Rocky)", "B (From Rocky)") stay different. Both the title-only
  and the "NN A - B" rules use it; real conflicts ("13 Evening Has Fallen.mp3" tagged "Connection
  17") stay held.

**An explicit "Artist - Title" filename agrees with the proposal.** Two more rules then apply
(`filename_tags_name_different_songs`, `filename_names_another_act_than_tags`):

| Rule | Holds | Does not hold |
|---|---|---|
| Another song | A tag title below 0.60 lenient similarity (a blank one too), or one that replaces a word of the proposal's (`titles_name_different_songs`): "Michael Jackson - Heal the World.mp3" tagged USA For Africa "We Are The World" scores 0.80 because of "the World"; "King of Pain" / "A Kind of Magic" | Case, punctuation, bracketed parts ("(Remastered)", "(Album Version)", a subtitle), a trailing "feat." credit, "&"/"and", a leading "The", apostrophes and look-alike characters, accents ("Rene"/"René"), misspellings ("Melody"/"Melodie", "Hopking"/"Hopkins"), "U"/"You", "Pt."/"Part", "I"/"1", contractions ("We've"/"We"), a word cut short at the end of a tag ("… Merry Little Chri"), spacing ("Everyday"/"Every Day"), numbers alone ("Calabria 2007"/"2008", "Part I"/"Part II"), a censored spelling ("D\*\*\*head" for "Dickhead", "F#ck"), one title inside the other, the other's bracketed subtitle |
| The length breaks a tie | With a material edit, extended or medley duration anomaly on the Review row: a tag title below 0.90 lenient similarity that is neither inside the proposal's title nor its subtitle ("Blacksnake Blues" / "Black Snake Slide" on a much longer file) | "Truncated" (a damaged file) and "unreliable header" anomalies; a versioned tag title ("Soulshine (radio edit)"), which the version rules decide |
| Another act | The artist tag names another act than the proposal and the filename: "Dan Hill - Lose Control.mp3" tagged Missy Elliott Feat. Ciara & Fatman Scoop (research searched the filename; Dan Hill's 1987 "Lose Control" is 1.2 s away by coincidence); "Lisa Loeb - I Do.mp3" tagged Toya; "Sting - if I Ever Lose My Faith in You.mp3" tagged Chris Botti, whose live take has Sting as guest singer | Blank, "Various Artists", "Unknown Artist", a tag wholly in brackets ("[Christmas Music]") or without Latin letters ("坂本九"); a style or featured variant, accompaniment or duet credit (`credits_name_same_act`), artist identity similarity 0.72 or more, one credit's words inside the other's ("The Jimi Hendrix Experience"/"Jimi Hendrix", "Carlos Santana"/"Santana", "Matchbox 20"/"Matchbox Twenty"), an act's initials ("JD" for Jermaine Dupri, "ELO"), two joint credits led by the same act ("John Mayall & Eric Clapton"/"John Mayall & The Bluesbreakers"), a MusicBrainz alias of the act ("John Cougar" for John Mellencamp); an upload or download source's label ("DJ Upload", "www.example.com"), also with the act in brackets in the title ("Rhythm Is A Dancer (Snap!)") |
| A cover credit | A real act in the artist tag with the proposal's act in brackets in the tag title is a cover's sign, not an exemption: "Kenny G - Forever In Love.mp3" tagged Todd Nystrom & Spectrum "Forever In Love (Kenny G)" on *The Look Of Love: Music For Your Wedding* would otherwise go strong for Kenny G's *Breathless* | A tag naming no act (above); a proposal the fingerprint confirms |

**The tags' title names another song by its words, whatever the filename says**
(`title_words_differ`, decline reason `tags_title_names_another_song`). A tags' title that differs
from the proposal's by words holds the track unless the fingerprint confirms the proposal's
recording. The filename song rule above needs a replaced word on each side; this one also catches a
word only one side has. Example: Eric Clapton "Blue Eyes Blue" (1999) would go strong on the album
route for *There's One in Every Crowd* (1975) on the strength of "Pretty Blue Eyes", with the title
kept as doubtful.

- The same title despite: case, punctuation, apostrophes, diacritics and spacing ("SOS" /
  "S.O.S."), a respelling ("Till Ya" / "'Til You", "U" / "You", a misspelling, a contraction, a
  word cut short at the end of a tag), "&"/"and", function words ("The Boys of Summer"), numbers
  written or spelt ("Freedom 90", "7 Days" / "Seven Days"), a part designation ("C'mon and Swim,
  Part One"), a featured credit, a bracketed or dash-separated version, edit, remaster, year or
  default-cut label ("(Remastered 2009)", "- Single Version"), brackets around words both have
  ("(I'll Give You) Money") and a bracketed part only one has ("(I Can't Get No) Satisfaction").
- Held by it, for example: Rainbow's *On Stage* medley "Man on the Silver Mountain / Blues /
  Starstruck" proposed for the studio album; Madonna "What It Feels Like For A Girl" proposed as
  the Spanish "Lo que siente la mujer", which the filename spells; Dr. Dre "Fuck Wit Dre Day" /
  "Dre Day" on the catalog route; "It's Beginning To Look Like Christmas" / "... a Lot Like ..." on
  the identity route. "Blacksnake Blues" / "Black Snake Slide" is held whatever the length.

**The order of the reasons.** The filename rules are reported before the tags-title rule. Of the
explicit-filename rules, the song rule (`filename_tags_name_different_songs`) is reported first,
then the act rule (`filename_names_another_act_than_tags`), and the act rule comes before the
re-credit hold: a file such as "Placebo - Where is My Mind.MP3" tagged Pixies is held by the act
rule before its re-credit hold is reached.

> [!NOTE]
> A tag that names a real act holds the track even when the file is probably the original
> recording: Snap! "Rhythm Is a Dancer" tagged "† BLΔCK WRIST †" on a megamix, or The Proclaimers
> "500 Miles" tagged Navi Redd on a mixtape. The fingerprint or a reviewer decides.

### Artist credits: another act, safe changes and the act's name

**Another act the fingerprint does not confirm.** On the identity-only and catalog routes (no
canonical release proof), a write that would credit another act while the fingerprint names other
recordings is held (`artist_recredit_fingerprint_disagrees`). Example: "Placebo - Where is My
Mind.MP3", tagged Pixies on a Pixies best-of, would get Placebo written as the artist with the
Pixies album and title. Another act means not a restyle, a MusicBrainz alias (the provider alias
graph), a featured guest, an accompaniment or a duet credit that keeps the act
(`_full_auto_credits_another_act`). The canonical release route already requires an exact catalog
version when the fingerprint disagrees.

**Safe artist changes** (`AutomationService._full_auto_artist_is_safe`, one gate for every route and
for the refresh of an automatic approval). A proposed credit is written when it names the same act
(spelling or punctuation, a generic current artist, or an `Artist - Title` filename that names it),
is not only a restyle of the library's spelling, does not only add or drop an accompaniment ("with …
& His Orchestra") and does not split the artist in Plex; otherwise the current artist is kept. Under
[`featured_artist_policy`](settings/names.md#setting-featured-artist-policy) `primary_only`, a proposal that is the
current credit's primary act without its `feat.` / `feat` / `ft.` / `featuring` guest counts as the
same act ("Toby Keith Feat.

Willie Nelson" → "Toby Keith", "Feat" with a U+2024 dot, or the guest only in the filename), so a
strong row keeps its tier. "Dr. Hook & The Medicine Show" → "Dr. Hook" and "Bobby" → "Bobby
Valentino" remain re-credits; under `include_featured` the guest exception does not apply.

**The act's name on the identity route** (`_full_auto_identity_credit_rename_unproven`). The
identity route keeps the file's release, so the track keeps the credit that release carries. A
researched credit that names the same act (`credits_name_same_act_or_restyle`, or a MusicBrainz
alias) by another name (`credit_renames_act`: more than case, punctuation, diacritics, "&"/"and", a
leading "The" or a featured credit) is written only when the file's album artist tag carries it or
research proposes the file's own album.

- Kept, although the filename names the new credit: "You Keep Me Hangin' On" (the 1966 single,
  credited to The Supremes) is not renamed "Diana Ross and The Supremes", "Indian Reservation"
  (1971, The Raiders) not "Paul Revere & The Raiders", "P!Nk" not "Pink" (a "!" read as "i" is a
  rename here).
- "Matchbox 20" → "Matchbox Twenty" is a rename too (the band's 1996 album is credited "Matchbox
  20"), written when that release says "Matchbox Twenty"; "Wings" → "Paul McCartney & Wings" with
  that album artist is written.
- Routes that write the album write the album's credit; another act entirely follows the rules
  above.

### Doubtful titles

On every automatic route the file's own title is kept when the research title is in doubt
(`research_title_in_doubt`): it adds or drops version wording (*(remix)*, *(Detroit mix)*,
*(single version)*), a year, a part number or a trailing `*`, or loses punctuation (the quotes of
*The ′′In′′ Crowd*; straight and curly apostrophes, `...`/`…` and `/`/`⁄` count as one mark). The
words are compared too, with the filename's own spelling (`filename_title_hint`) as a second
witness:

| Research title | Kept (in doubt) | Written |
|---|---|---|
| Adds words | *(MC5 Cover clean)*, *(Quad)*, */The Pink Pong Son* the filename lacks | *(Will Come Back to You)* the filename spells; plain words around a cut-short tag (*Love Sneakin' Up* → *… on You*) |
| Drops words | a subtitle (*Just My Imagination (Running Away with Me)*) | a year, *(Album/LP/Main/Explicit Version)*, a *feat.* note, *(Mulan, 1998)* |
| Replaces a word | *When I See U* → *You* and *on* → *in* when tags and filename agree, or without a filename | a filename-confirmed fix (*Freedome* → *Freedom*); a one- or two-letter spelling fix without one |
| Case, accents, spacing | a title that only drops the file's accents (*Déjà Vu* → *Deja Vu*): the file keeps its spelling on every route ([the file's own spelling](tags-and-names-a-write-produces.md#the-files-own-spelling)) | *Break Up to Make Up*, *Más Tequila* (accents added), *Badfish* |
| Drops a medley's second song | the current title or the filename names the proposed title plus another title-like segment and the decoded length is materially longer than expected: *Chicago We Can Change The World* (241 s) → the album's 171 s *Chicago*, even when the filename spells only *Chicago* (`medley_title_in_doubt`) | version and default-cut labels keep their rules above: *(Album Version)*, *(Explicit Version)* are still dropped; *(Radio Edit)*, *(Remastered 2009)* are still kept |
| Adds a sequel suffix | the file's title or its filename's title plus only a bare number (2-9, II-IV), *Again*, *Revisited*, *Redux*, *Reloaded*, *Returns*, *(Re-recorded)* or *2.0*: *88 Lines About 44 Women 2* (a 1993 remake), *Stone Free Again* (1975) (`sequel_title_in_doubt`). The proposal is another recording, so no route writes its album or date either: it is a release hold `sequel_title_recording`, and a saved automatic approval is never refreshed with it | a filename that spells the sequel title; part designations keep their rules (*Another Brick in the Wall, Part 2*, *I Eat Cannibals (Part One)* are held by the part-number rule; *C'mon and Swim, Part One* completes the title) |

<a id="reviewed-cover-evidence"></a>

### Reviewed covers at write time

A caller that reviews covers first runs `artwork.discover_many` for the batch (the *pre-review*)
and passes the chosen covers to Full Auto as `artwork_choices`. The discovery that offered a cover
may be gone by the time its track is written:

- The remembered discoveries hold their previews, so at most 256 discoveries and 48 MB are kept,
  the oldest evicted first, and every fresh discovery of the batch evicts another. A remembered
  pre-review answers in 1-3 s; a fresh discovery can take the whole 55-second search budget plus
  the cover preview.
- A fresh discovery is a new search, not a replay: preview downloads, the search budget, the
  three-cover threshold for the deeper edition search, the Plex and folder covers (which change as
  the batch writes twins) and the Review state of the candidates all vary.
- The own-cover and other-album exclusions of discovery apply only to folder and Plex covers;
  identical images are de-duplicated by URL only.

So every discovery the service runs (`artwork.discover`, `artwork.discover_many`, Full Auto's) also
records which covers it offered, without preview bytes, with the candidate's album: kept 12 hours,
at most 2,048 discoveries and an estimated 16 MB, oldest first. A reviewed cover
(`AutomationService._resolve_reviewed_artwork`) is the first match, by provider and image ID, of:

| Order | Evidence | `artwork_choice_source` |
|---|---|---|
| 1 | This candidate's remembered discovery of the unchanged file | (none) |
| 2 | What this candidate's pre-review offered; a folder or Plex cover only while the file is unchanged | `pre_review_discovery` |
| 3 | What a discovery offered another track of the same Full Auto batch whose candidate names the same album: the same release group, else the same release, else the same album and album artist (or artist) as displayed; catalog covers only | `album_sibling_discovery` (+ `artwork_choice_sibling_path`) |
| 4 | A remembered discovery of an earlier candidate of the unchanged file | `remembered_discovery` |
| 5 | A fresh discovery of this candidate | (none) |
| 6 | The reviewed `image_url` and `sha256` | `reviewed_url` |

A cover found in a pre-review needs no fresh discovery; for example, a cover offered only in the
pre-review of another track of the same album is still found. The adopted cover joins the
candidate's remembered discovery, so the embed preview, provenance, provider allow-list and plan
checks run unchanged. A cover none of them offers is not embedded (`reviewed_choice_unavailable`),
and the warning names the image and each check (*Checked: this candidate's pre-review of &lt;time&gt; UTC
offered 7 covers, not this one; the discoveries of 2 same-album track(s) of this batch did not
offer it; a fresh discovery offered 5 covers, not this one (failed: Artwork search time budget); no
reviewed image_url and sha256 were supplied*); `artwork_choice_checks` carries the same as data.

<a id="reviewed-cover-kept-album-0764"></a>

### Reviewed covers on a kept album, and choices that are not applied

Without a reviewed cover, Full Auto embeds a cover only when the file has none, its album changes or
a written twin's cover applies. A reviewed cover is an explicit per-file instruction, so it is also
embedded when the album is unchanged and a cover exists. Example: a file already tagged with the
right album that carries a generic compilation sleeve (a chart series logo) gets the reviewed
cover. The rules (`AutomationService._execute_full_auto_in_scope`):

| Situation | Cover | Item |
|---|---|---|
| A reviewed cover (`{provider_key, image_id}`, with or without its `image_url` + `sha256`; a reviewer `image_path` / `image_url`), the album unchanged, a cover present | The reviewed cover is embedded (the evidence order of [reviewed covers at write time](#reviewed-cover-evidence)) | `artwork_choice_replaced_current`; result `artwork_choice_replaced_current_count` |
| No `artwork_choices` entry, the album unchanged, a cover present | Kept (never replaced on a kept album) | — |
| `{"keep_current": true}` | Kept | — (the choice is applied) |
| A reviewed cover on a preserved release (`release_preserved`: the identity-only route keeps album, album artist, date, genre, producer, publisher and cover) | Kept | `artwork_choice_not_applied`, reason `release_preserved` |
| A reviewed cover with an album lock, or for a copy that follows a written twin | Embedded: the explicit choice wins over the lock and over the twin's own cover | — |

> [!IMPORTANT]
> The safety rules of every reviewed cover always apply. The cover must be offered by this
> process's evidence or come from its reviewed `image_url` (HTTPS, the provider's allowed hosts),
> whose download must match the reviewed `sha256`; a reviewer image file must still have the
> SHA-256 the preview bound; web-search covers need
> [`allow_web_artwork_in_full_auto`](settings/covers.md#setting-allow-web-artwork-in-full-auto); Full Auto writes the
> exact scope (this file only). A track with a reviewed cover never takes the trusted-local Plex
> fast path, which writes no cover.

**Never silent.** A reviewed cover that is not embedded, for any reason, is never reported only as
`artwork_embedded: false` and `proposed.artwork: null`. It gives the item
`artwork_choice_not_applied: true`, `artwork_choice_not_applied_reason`,
`artwork_choice_not_applied_message` (also in `warnings`: *The reviewed cover from artwork_choices
(deezer image 1000001) was not embedded: ... The file keeps its current cover.*) and
`requires_attention`, and an `artwork_choice_not_applied` event. The result counts
`artwork_choice_not_applied_count` and lists `artwork_choice_not_applied_paths` (they are also in
`attention_count`, `batch_completed`, the activity message and the desktop summary).

| Reason | Meaning | Next step |
|---|---|---|
| `release_preserved` | Full Auto wrote only the confident identity fields and kept the release fields | Approve the release in Review, or `artwork.embed` (scope exact) |
| `reviewed_choice_unavailable` | No evidence offers the image (`artwork_choice_checks` names each check), or a reviewer image file changed or cannot be read | Review the cover again |
| `reviewed_image_mismatch` | The download does not match the reviewed SHA-256 | Review the cover again |
| `provider_not_allowed` | The provider may not be embedded by Full Auto (a reviewed web-search cover with the Web fallback policy off) | Settings → Covers and art → Writing covers, or `artwork.embed` |
| `provider_error` | Fetching, checking or writing the cover failed; the track is in `artwork_retry_paths` | Retry the track's artwork |
| `track_held` | The track ended before its cover step (Manual Release Review, Provider Retry Queued, Write Refused, Source Recovery, Verified correct as is, ...); nothing was written. Only with [`full_auto_reviewed_cover_on_held_tracks`](settings/covers.md#setting-full-auto-reviewed-cover-on-held-tracks) off: otherwise the cover is embedded on hold ([held tracks' covers](#held-track-covers-0765)) | Resolve the track, then Full Auto again or `artwork.embed` |
| `track_held_excluded` | A held track whose cover is never written on hold (`artwork_on_hold_exclusion` names why, see [held tracks' covers](#held-track-covers-0765)) | Resolve the track first |
| `track_failed` | The track stopped with an error | See the item's `error` |

A written album change whose reviewed cover is not embedded is also `artwork_stale`. The preview
reports no per-track embed plan: the `artwork_choices` (bound into the `preview_id`) are the covers
execute embeds.

**Why there is no setting.** These rules follow an explicit per-file instruction, and a switch that
ignored it would be wrong. `artwork_choices` is already the per-file control (`keep_current` keeps
a cover; a path left out keeps the rule that never replaces a kept album's cover); the album-lock
and written-twin overrides of an explicit choice have no switch either; and a switch turned off
would make each such file an attention item needing `artwork.embed` by hand. Nothing new is bound
into the `preview_id` (a preview without `artwork_choices` keeps its confirmation ID).

<a id="cover-repair-0765"></a>

### Covers that cannot be fetched, Apple collections and refetched pins

An approved album change must never be left unwritten while its item reads `applied`, a reviewer's
cover must be usable on every candidate type, and a cover already embedded must not be written
again. The rules:

| Situation | Behaviour | Item / result |
|---|---|---|
| An album change whose chosen cover cannot be fetched, automatic approval | The confident fields (title, artist, composer) are written; the approval becomes identity-only (album, album artist, date, genre, producer, publisher and cover kept) and is retried on a later pass | `album_deferred`, `album_deferred_scope` `album_fields`, `album_deferred_fields`, `album_deferred_message`, `proposed.not_written`; attention; `album_change_deferred_count` / `_paths`; event `album_change_deferred` |
| The same with a manual approval | Nothing is written; the approval is kept and the track waits (`manual_release_review`, `album_cover_unavailable`); never settled as "Verified correct as is" (the album-folder check or the hold settling would record that decision over the approval) | `album_deferred_scope` `track`; `proposed.not_written` holds the whole approval |
| A reviewer cover (`image_path`, `image_url`) or any Full Auto `artwork_choices` entry for an `independent-original-album` candidate | Embedded: an explicit choice is exempt from the collection's own-cover rule, as it wins over an album lock and a written twin; the plan stays bound to the verified collection context, checked again at execution | — |
| A cover discovery picks for such a candidate | Only the Apple collection's own cover (`Artwork selection differs from the verified Apple collection` otherwise): the album rests on that one collection, and nothing ties another provider's cover to it unless a reviewer looked at it | — |
| A reviewed `sha256` that the first download does not match | The address is evicted from the image memory cache and downloaded once more, uncached; only fresh bytes that match (exactly, or a held preview with the pinned bytes that is pixel-equivalent) are embedded, else refused | `artwork_reviewed_image_refetched` (preview `reviewed_image_refetched`); else `reviewed_image_mismatch` |
| A Cover Art Archive original that answers HTTP 5xx, is gone or cannot be reached | Its thumbnails (1200, 500, 250 px) are tried; with a reviewed `sha256` the one whose SHA-256 is the pin first, else the largest that downloaded goes to the check above; also for a reviewed `image_url` | — |
| A reviewed cover byte for byte the embedded front cover | Not written again (no transaction); the choice counts as applied; an album change with it is not `artwork_stale` | `artwork_choice_already_embedded`, `artwork_choice_payload_sha256`; `artwork_choice_already_embedded_count`; event `artwork_choice_already_embedded` |

`proposed` is what the file keeps or gets; `proposed.not_written` maps each approved field that was
not written to its approved value. `outcome` stays `applied` when something was written. Every
image check is unchanged: allowed HTTPS hosts on every redirect, the SHA-256 binding, a reviewer
file that changed refuses. **No setting:** each rule follows an explicit reviewer choice or
reports what was written, and a switch that ignored either would be wrong (as above).

<a id="reviewed-covers-0769"></a>

### Reviewed covers that do not fail

Covers pinned by URL fail most often: Cover Art Archive thumbnails that fail, and addresses that
later serve other bytes than the reviewed SHA-256. Without the rules below, each such failure would
defer its album change.

| Rule | Behaviour | Governed by |
|---|---|---|
| Sibling renditions | A reviewed Cover Art Archive URL (the original, `-250`, `-500`, `-1200` or an archive.org item URL) that fails tries the image's other renditions and the original, never the failed one again. The SHA-256 binding stays: exact for the pinned rendition, else the same picture (a 64-bit difference hash within `_REVIEWED_ARTWORK_PIXEL_TOLERANCE`, 8 bits) | **fixed** |
| The viewed image's hash | A choice with `image_url` (or `provider_key` and `image_id`), `sha256` and `perceptual_hash` (16 hex digits; `artwork.discover` reports it for each preview) accepts a fresh download of that picture within the tolerance | **fixed** (the caller supplies the hash) |
| The reviewed-cover store | Full Auto's preview fetches and checks each reviewed cover named by URL and SHA-256 and keeps the accepted bytes, by SHA-256, in a bounded store in the data folder (`reviewed-covers`, 2 GB, the oldest evicted first; every read is checked against its SHA-256 and decoded again). Writes and embed previews store what they accept. A pin the store keeps exactly is answered from it without a download; a download that fails or keeps serving other bytes falls back to it | [`full_auto_reviewed_cover_store`](settings/covers.md#setting-full-auto-reviewed-cover-store) (on) |
| Cover-only retry | A reviewed cover still not obtained at the write: the approved album and tags are written and the cover is listed for a cover-only retry (`cover_retry_pending`; `artwork.cover_retries.execute` embeds it through the `artwork.embed` path, scope exact). The album change is not deferred. Off: the album change is deferred ([above](#cover-repair-0765)) | [`full_auto_reviewed_cover_retry`](settings/covers.md#setting-full-auto-reviewed-cover-retry) (on; bound by a preview with `artwork_choices`) |
| Reporting | `reviewed_cover_match` (embed preview) and `artwork_reviewed_cover_match` (Full Auto item): `exact`, `held_preview`, `reviewed_cover_store`, `viewed_perceptual_hash`; `reviewed_cover_from_store`; `cover_retry_pending_count` / `_paths`; event `cover_retry_pending` | — |

The retry list is kept in the database (`app_settings` document `reviewed-cover-retries-v1`, no
migration). Each entry names the file as written (a rename moves the entry), the reviewed choice,
the Review candidate, the reason (`provider_error`, `reviewed_image_mismatch`) and the attempts.
`artwork.cover_retries.preview` skips a file that cannot be read or changed since its inventory
(scan it again), and `artwork.cover_retries.dismiss` removes entries without writing.

<a id="held-track-covers-0765"></a>

### Held tracks' reviewed covers

A track Full Auto holds keeps its tags. When it has an explicit reviewed cover (`artwork_choices`,
not `keep_current`), that cover is embedded as a cover-only write, so a held track with the right
tags and a generic compilation sleeve does not need `artwork.embed` (scope exact) by hand.

| Rule | Behaviour | Governed by |
|---|---|---|
| When | The track ended held before its cover step: `manual_release_review` (a reviewer's decision stands, a hold for Review), settled as `verified_as_is` or `kept_source_version`, `provider_retry_queued`, `filename_review_required`, `unresolved_after_complete_research` with a candidate, ... | [`full_auto_reviewed_cover_on_held_tracks`](settings/covers.md#setting-full-auto-reviewed-cover-on-held-tracks) (on) |
| What is written | Only the front cover, through the `artwork.embed` path with scope exact: this file alone; the reviewed cover's evidence and image checks (allowed HTTPS hosts on every redirect, the reviewed SHA-256 with the uncached refetch, a changed reviewer file refused, a reviewer cover exempt from a verified Apple collection); one artwork transaction with its backup (`backup_strategy`), verification, journal and Undo. Written before a hold is settled as verified, whose decision retires the Review candidate the plan is bound to | — |
| What is not | No tag, name or album change; the outcome stays the hold (`artwork_embedded_on_hold_outcome`); a truncated final frame is not trimmed | — |
| Plex | The track's Plex item receives the cover and nothing else (the hold has no metadata decision to publish); the delayed poster re-check includes it | `plex_sync_mode` |
| Reporting | `artwork_embedded_on_hold: true`, `artwork_operation_ids`; result `artwork_embedded_on_hold_count` / `_paths`; `batch_completed`, `track_completed`, event `artwork_embedded_on_hold`, the activity message, the desktop summary | — |
| A cover that cannot be written | The reason of every reviewed cover (`reviewed_image_mismatch`, `reviewed_choice_unavailable`, `provider_not_allowed`, `provider_error`) | — |
| Already the embedded cover | Not written (`artwork_choice_already_embedded`) | — |

**Never written on hold** (`artwork_choice_not_applied_reason` `track_held_excluded`, item
`artwork_on_hold_exclusion`):

| Exclusion | Why |
|---|---|
| `source_recovery_required` | A damaged or unreadable source (or a changed one waiting for transaction recovery) is never written; it waits for source recovery |
| `write_refused` | The writer would refuse any write of this file (the write rehearsal); it is left exactly as it is |
| `recovery_capacity_required` | The recovery location reached its ceiling; no file is written until it is cleared |
| `release_preserved` | The identity-only route keeps the release fields, the cover among them |
| `cover_unavailable` | The cover chosen for an album change could not be fetched (the album change is deferred) |
| `source_unavailable` | The file cannot be read, or its inventory row is not healthy |
| `source_changed` | The file's size or modification time differs from its inventory: something else wrote it; scan it again first |
| `no_review_candidate` | No current Review candidate to bind the cover's confirmation and authorization to (see [covers without a Review candidate](#cover-only-0770), which handles this case when on) |
| `{"keep_current": true}` | The reviewer kept the current cover; nothing is reported |

With the setting off, a held track's reviewed cover is reported `track_held`. A preview with
`artwork_choices` binds the setting into its `preview_id` (one without keeps its ID).

<a id="cover-only-0770"></a>

### Covers without a Review candidate

`artwork.embed` binds a cover to a current Review candidate. A track whose tags are already right
(a "cover only" row), a values row before its approval and a track research found nothing for have
no candidate, so they get their reviewed covers through a separate cover-only write:

| Rule | Behaviour | Governed by |
|---|---|---|
| The cover-only write | `artwork.cover_only.preview` / `.execute` write a reviewed cover with no candidate: a reviewer `image_path` or `image_url` (with `sha256`, `perceptual_hash`), the `sha256` of a cover the reviewed-cover store keeps (no download), or a discovered `provider_key` and `image_id` that a discovery of this unchanged file offered (also one of `reviewer_values`), else one of the reviewer's values run now, else its reviewed `image_url` and `sha256`. Every artwork check applies (allowed hosts, decoded-image validation, the reviewed SHA-256 with the store and the viewed hash), and the write is an artwork transaction (backup, verification, journal, `artwork.undo`). Tags and names never change | explicit preview and confirmation |
| Scope | `exact` (default) binds only the file; `cohort` binds the files whose tags name the file's album and album artist, never a reviewer's album the tags do not name yet, a compilation-like title or a catalog number (then only the file) | `scope` argument |
| Authority | The confirmation and the artwork authorization bind the cover's own context (`cover-only:` and a digest of the cover), never a Review candidate; `artwork.embed.execute` never runs a cover-only plan, nor `artwork.cover_only.execute` an embed plan | **fixed** |
| Full Auto | A held track with a reviewed cover (`artwork_choices`) and no current Review candidate gets it through the same write, scope exact (`artwork_embedded_on_hold`, `artwork_cover_only_without_candidate`); off: `no_review_candidate`. A preview with `artwork_choices` binds the setting | [`full_auto_cover_only_without_candidate`](settings/covers.md#setting-full-auto-cover-only-without-candidate) (on) |
| Cover retries | A pending cover-only retry whose file has no Review candidate is written the same way (`cover_only` in its result); the retry preview binds the setting | `full_auto_cover_only_without_candidate` |
| Values rows | A cover chosen from a discovery of the reviewer's values ([values discovery](artwork-and-covers.md#values-discovery-0770)) is found again by Full Auto's `artwork_choices` (`artwork_choice_source` `values_discovery`) and by the cover-only write | — |

The public cover-only preview skips identical embedded bytes and keeps larger covers by default.
An override needs a new preview and confirmation. A previewed final-frame trim runs in the same
staging copy as the cover write. Its retained full-file backup restores both changes with one Undo.

<a id="va-originals-0769"></a>

### Various Artists originals verified as is

A soundtrack or compilation that was the song's first release (the Various Artists original marker)
is settled as **Verified correct as is** when its tags already name the release of its Review
candidate or, when there is none, of the rank-1 candidate research hid. Nothing is written. Equal
means:

| Field | Tolerance |
|---|---|
| Album | Look-alike punctuation folded (U+2236 RATIO for `:` and the other look-alikes `repair_lookalikes` knows), curly quotes, case, spacing, and `Vol.` / `Volume` |
| Album artist | The same folding |
| Date | The candidate's original date or one day either way; the same year when either has only a year |

Setting [`full_auto_verify_va_originals`](settings/albums-compilations.md#setting-full-auto-verify-va-originals) (on); off, only
exact agreement settles a track. A candidate whose research is not complete is not used.

<a id="compilation-albums-0769"></a>

### No automatic compilation albums

A chart, promo or DJ compilation is not a song's album, and a single must not be written as the
album without proof (example: a 1972 single written as the album while the file kept a Billboard
1972 sleeve). Full Auto therefore holds these writes:

| Rule | Behaviour | Governed by |
|---|---|---|
| Series albums | The automatic, confident and identity routes (and a replayed automatic approval or album deferral) never write or keep as the album a chart, promo or DJ series: the duplicate-copies carry list (Promo Only, Now That's What I Call..., Billboard, Hits of..., Totally Hits, Kidz Bop, Ministry of Sound, DJ and continuous mixes; see [a compilation album is not carried](duplicate-copies.md#duplicate-carry-compilations-0768)) plus Top of the Pops, Jukebox Hits and Dance Mix USA | [`full_auto_hold_compilation_albums`](settings/albums.md#setting-full-auto-hold-compilation-albums) (on) |
| Unproven Various Artists compilations | Nor a Various Artists album whose release type is a compilation (`compilation`, `dj-mix`, `mixtape/street`) unless research proved it the song's original | `full_auto_hold_compilation_albums` |
| The generic sleeve | An album change away from a series that would keep the series' generic sleeve embedded (no new cover) is held: `compilation_sleeve_kept` | `full_auto_hold_compilation_albums` |
| Singles as albums | An automatic write of a single (a MusicBrainz Single, a store's "- Single") as the album needs research's single-only proof that no album carries the song; otherwise `single_as_album_unproven` | [`full_auto_single_album_proof`](settings/albums.md#setting-full-auto-single-album-proof) (on) |
| Outcome | `manual_release_review`, requires attention, `recovery_classification.reason` `compilation_album_automatic` (`compilation_reasons`, `series`, `album`, `kept`), `compilation_sleeve_kept` or `single_as_album_unproven`; never settled as Verified correct as is | `full_auto_hold_compilation_albums`, `full_auto_single_album_proof` |
| A reviewer's approval | Written as it stands | **fixed** (Review authority) |

### The single rewrite

When Full Auto writes both a new cover and managed tags or a standardized filename to an MP3, the
cover rides in the metadata transaction instead of a separate artwork transaction that rewrites the
whole file first (`_execute_full_auto_single_rewrite` in `automation/service.py`).

| | Separate artwork and metadata transactions | Single rewrite |
|---|---|---|
| Durable intents / backups / staged copies / promotions | 2 / 2 / 2 / 2 | 1 / 1 / 1 / 1 |
| Receipts | artwork receipt, then metadata receipt | one metadata receipt that binds the cover |
| Full-file passes (8 MB MP3, 267 KB cover) | ≈ 30 reads, 5 writes | ≈ 16.5 reads, 3 writes |
| Measured apply time, library on local NTFS | 0.71 s | 0.38 s |
| Measured apply time, library on a loopback SMB share | 1.63 s | 0.91 s |

- **Authority.** The manifest (schema 5) binds the cover's SHA-256, byte length, MIME type, APIC
  description and full provider provenance. The manifest ID, and therefore the immutable Review
  execution snapshot, authorizes exactly those bytes; the executor refuses any other cover, a cover
  for another candidate or a non-MP3 source before recording intent. The confirmed cover's
  collection context is rechecked in the same database transaction that binds the snapshot, and the
  file must still have the exact bytes the cover was confirmed for.
- **Writing and verification.** One Mutagen save replaces the managed frames and every APIC frame
  in the staged copy of the verified backup; the copy is then checked for the unchanged audio
  payload, the managed values and exactly one front cover equal to the bound bytes before the usual
  promotion and SHA-256 verification.
- **Recovery** compares exact identities, so a crash at any step is classified exactly as for a
  tag-only Apply (not promoted, committed, or `RECOVERY_REQUIRED` for an unexplained staged copy;
  an incomplete staged copy of an Apply stopped at its intent is set aside, see
  [interrupted Applies](#interrupted-apply-0751)).
- **Undo.** The single receipt's Undo (Full Auto item Undo or History) restores the exact original
  bytes: previous tags, filename and cover together. The item reports
  `artwork_committed_with_metadata: true`, an empty `artwork_operation_ids` and the
  `metadata_operation_id`; no separate artwork History row is written for that cover.
- **Fallback.** A refusal before durable intent (changed file, naming, snapshot, collection
  context) or a transaction that compensated itself (`RECOVERED_NOT_PROMOTED`, `ABORTED`) leaves
  the file unchanged, so Full Auto runs the separate artwork-then-metadata path with its own failure
  handling and reports `single_rewrite_fallback`. A `RECOVERY_REQUIRED` outcome or a failure after
  commit stops the track without a second write.
- **Scope.** MP4/M4A and the other written formats (FLAC, Ogg Vorbis, APE, MP2, WMA), artwork-only
  changes, kept or cohort-reused covers, manual Review Apply and manual artwork embedding keep their
  separate transactions.

### Outcomes

| Outcome | Meaning | Next step |
|---|---|---|
| Applied | The verified transaction committed | Undo from Studio or History |
| No Changes | Tags and filename already match; Plex may still be reconciled | — |
| Provider Retry Queued | Temporary provider failure; retry scheduled. Reported only while research is queued or running, while a provider retry of the track's current research is pending, or when no decline reason is known: a "partial" research state alone (a catalog fallback, a failed web search) never hides why Full Auto declined a track. A retry that is already due runs first: Full Auto's preparation (and `run_due`) researches the track again before the decision (`retry_due_provider_work`), under the batch's recovery budget and the shared rate limits; a manual approval or "Verified correct as is" still closes research. A retry still due afterwards is reported "due now (eligible since ...)", never "eligible after" a past time, and `recovery_classification` carries `next_provider_retry_at` and `provider_retry_due` | Next Full Auto pass or `library.provider_retries.run_due`; retire superseded jobs with `library.provider_retries.preview_prune` / `.prune` |
| Manual Release Review | Evidence exists but release authority is unproven, or Full Auto declined the track for a reason `recovery_classification` names: `identity_safeguard`, `recording_confidence_below_threshold`, `tags_identity_disagrees`, `filename_identity_disagrees`, `filename_tags_name_different_songs`, `filename_title_names_another_song`, `filename_names_another_act_and_song`, `filename_names_another_act_than_tags`, `tags_title_names_another_song`, `manual_decision_protected`, `compilation_release_unproven`, `nothing_confident_to_write`, `automatic_compilation_lock_deferred`, `written_twin_changed`, `written_twin_policy_changed`, `written_twin_kept_current` (a written-twin hold is never closed as Verified correct as is) | Review |
| Unresolved After Complete Research | Every bounded path was exhausted | Review or Keep Unresolved |
| Source Recovery Required | Source failed health checks | Restore from backup (`library.source_recovery.review`) |
| Recovery Capacity Required | Backups would exceed Safety limits; the batch stops | Settings → Backups and recovery → Recovery space |
| Filename Review Required | Naming preflight found a conflict | Review the target path |
| Verified correct as is | A consistent album folder (at least [`full_auto_album_folder_min_tracks`](settings/albums-compilations.md#setting-full-auto-album-folder-min-tracks) files, 3 by default) left unchanged, or research proposed exactly the current title, artist, album and year | — (reopen in Review to change) |
| Kept current: live or remix source | The file comes from a live or remix album and research proposed another recording of the song; the current tags are kept ([`full_auto_keep_live_remix_sources`](settings/albums-compilations.md#setting-full-auto-keep-live-remix-sources), on; off leaves them in Review) | — (reopen in Review to change) |
| Kept as reviewed / Held by a reviewer | `reviewer_kept`, `reviewer_hold`: the track's [reviewer decision](reviewer-decisions.md#reviewer-decisions-0770) is a keep or a hold; nothing is written | `review.decisions.revoke` or a new decision |
| Reviewer decision written / pending | `reviewer_decision_written`: the decision's values are already in the file; `reviewer_decision_pending`: research has not offered the chosen release yet (incomplete research) | — |
| Cover held (store graphic) | `store_graphic_cover_held`, requires attention: the best cover of a pre-1970 single is a store graphic and [`full_auto_store_graphic_cover`](artwork-and-covers.md#store-graphic-hold-0772) is `hold`; nothing was approved or written (`proposed.not_written`), the track stays in Review and joins the artwork retry list | Choose a cover (Review's gallery, a cover decision, Write Cover Only / `artwork.cover_only`, `artwork_choices`) and run Full Auto again |
| Reviewer decision stale | `reviewer_decision_stale`, requires attention: the decision no longer fits (`recovery_classification.stale_reason`); only with [`reviewer_decision_stale_route`](settings/automation.md#setting-reviewer-decision-stale-route) `hold` (by default, `ordinary`, the track takes the ordinary route and the item reports the stale decision) | Revoke it or record a new one |

### Preview and confirmation

- `library.full_auto.preview` returns a `preview_id`: the SHA-256 of the sources (path, size,
  modified time, SHA-256) plus `original_album_policy`, `featured_artist_policy`,
  `featured_artist_join_style`, `path_update_mode`, `naming_template`,
  `include_disc_when_single`, `artwork_max_dimension`, `backup_directory`,
  `truncated_frame_handling`, `full_auto_moderate_evidence`, `album_change_track_numbers`,
  `embed_artwork`, `plex_sync_mode`, `allow_web_artwork_in_full_auto` and any reviewed
  `artwork_choices`. A preview with `artwork_choices` also binds
  `full_auto_reviewed_cover_on_held_tracks`, `full_auto_reviewed_cover_retry` and
  `full_auto_cover_only_without_candidate`; a batch with WAV or SHN files binds the lossless
  conversion's `confirmation_id` ([lossless conversion](lossless-conversion-and-file-formats.md)). Execute recomputes
  the `preview_id` and must match.
- The desktop additionally asks for confirmation when
  [`confirm_full_auto_processing`](settings/automation.md#setting-confirm-full-auto-processing) is on.
- Evidence waves are `min(48, max(12, n < 24 ? n : ⌈n/2⌉))` tracks; decisions and writes stay
  serialized in selection order.
- Artwork is embedded only from the allowlist Cover Art Archive, Apple, Deezer, Discogs, Fanart.tv,
  TheAudioDB and Last.fm (never local or Plex, and Brave only as a cover chosen in an artwork
  review, `artwork_choices`, while `allow_web_artwork_in_full_auto` is on), and only when the file
  has no cover or its album changes, never on a kept album, unless the reviewer chose the cover in
  `artwork_choices`: a reviewed cover is embedded on a kept album that already has a cover too
  ([reviewed covers on a kept album](#reviewed-cover-kept-album-0764)). A cover that cannot be
  fetched on an album change turns the approval identity-only.
- A reviewed cover (`artwork_choices`) that this candidate's discovery no longer offers (a flaky
  provider, a failed discovery, or a new manual-values candidate) comes from the evidence order of
  [reviewed covers at write time](#reviewed-cover-evidence): the track's own pre-review, the
  pre-review of a same-album track of the batch, a remembered discovery of an earlier candidate of
  the same unchanged file, or its reviewed `image_url` (allowed artwork host), whose download must
  match the reviewed `sha256` exactly or be pixel-equivalent (dHash ≤ 8) to held reviewed preview
  bytes. A cover nothing offers is refused with every check named.
- An album change written to a file that keeps its previous cover (no safe candidate, the reviewed
  cover unavailable, a provider error; or a Review Apply with `preserve_existing`) is reported as
  `artwork_stale` with its reason, counted in `artwork_stale_count` and queued in
  `artwork_retry_paths`; the old cover is never removed automatically.
- How Full Auto and every approval treat look-alike punctuation, diacritics, credit punctuation and
  a title's styling is described in [the file's own spelling](tags-and-names-a-write-produces.md#the-files-own-spelling).

<a id="write-transaction-backups-and-undo"></a>

## The write transaction, backups and Undo

Every write of a file (Apply, Bulk Apply, Full Auto, cover embeds and the repairs) goes through one
journaled transaction: it verifies a backup before it changes anything, writes a staged copy,
verifies it, and only then replaces the file, so a failure at any step can be recovered.
`application/metadata_mutation.py` (`MetadataMutationExecutor.apply`) executes an exact manifest
built by `mutation_plan.py`.

```mermaid
sequenceDiagram
    autonumber
    participant U as Apply / Full Auto
    participant J as Journal
    participant B as Backup
    participant S as Staged copy
    participant T as Target file
    U->>T: Revalidate path, size, mtime, SHA-256
    U->>U: Recovery capacity check (Safety limits)
    U->>J: INTENT_RECORDED
    U->>B: Copy + verify size and SHA-256
    U->>S: Write tags / artwork / positions
    S->>S: Format guard (MP3 Layer III payload hash, MP4 mdat)
    U->>J: PREPARED, PROMOTION_INTENT
    S->>T: Promote without replacement (link) or in-place replace with retries
    U->>T: Verify size + SHA-256 = staged
    U->>T: Case-only rename via a staging name
    U->>J: FILESYSTEM_COMMITTED → PROJECTION_UPDATED → COMMITTED
    alt backup_strategy = full_file
        B-->>B: Kept for Undo
    else database_history
        B-->>B: Released after commit
    end
    Note over U,T: Any failure before commit: RECOVERY_INTENT → restore from backup → RECOVERED_NOT_PROMOTED
    Note over U,T: Roll-forward: file already holds exactly the approved bytes, backup the original → RECOVERY_INTENT → FILESYSTEM_COMMITTED
    Note over U,T: Stopped at INTENT_RECORDED, nothing published → own staged copy to interrupted-stage → RECOVERED_NOT_PROMOTED
```

The [`backup_strategy`](settings/safety.md#setting-backup-strategy) decides what happens to the verified backup after
the commit:

| | Full file backup (`full_file`, default) | Database history only (`database_history`) |
|---|---|---|
| Verified backup during the write | Yes | Yes (temporary) |
| Backup kept after commit | Yes, until manual cleanup | No: released after the write and projection commit |
| File Undo | Yes, restart-safe | No |
| Truncated-frame repair Undo | Yes | No |
| Disk use | Grows with every write | Minimal |

> [!NOTE]
> Under Database history only, each Apply still journals the file's tags as they were before the
> write ([`journal_tag_before_state`](settings/safety.md#setting-journal-tag-before-state)), and a write of only the
> compilation frames keeps its backup by default
> ([`frames_only_backup`](settings/safety.md#setting-frames-only-backup); see
> [the write path's accuracy rules](tags-and-names-a-write-produces.md#write-path-0797a)).

### Collisions and Undo staging

- **Collision refusal.** A move never replaces an existing file; an occupied standardized target
  keeps the file at its current path and reports the skipped rename. A current file name that
  starts with "." is kept in its visible spelling; when that spelling is occupied too, the write is
  refused. Every skipped rename names the occupying file and whether it is a byte-identical copy,
  the same audio with other tags or other audio (`filename_collision`), on Apply, Bulk Apply and
  Full Auto alike; the occupying file is never touched
  ([standardized names another file holds](tags-and-names-a-write-produces.md#standardized-names-another-file-holds)).
- **Undo staging.** A tag Undo that fails removes its operation-owned
  `.<name>.<operation>.undo-stage` copy, as Apply and artwork Undo remove theirs, retrying a brief
  sharing violation. One it still cannot remove is named in the Undo's error, and the Undo stays
  `RECOVERED_NOT_PROMOTED`, so the Apply can still be undone; no hidden stage copy is left in the
  library unreported.

<a id="roll-forward-0738"></a>

### A promoted file a scanner holds open: the roll-forward

Plex (or another scanner) opens a file on a share as soon as it changes. The flush that reopens the
promoted file for writing can then fail with a sharing violation, and the rollback cannot rename
its `.<name>.rollback` copy over the file either. Without the rules below the Apply would stay
`RECOVERY_REQUIRED` although the approved bytes are in place (and promoted covers would be rolled
back the same way).

| Step | Rule |
|---|---|
| Flush and read-back of the promoted file | Retried 5 times (0.05, 0.1, 0.2, 0.4, 0.8 s) after an access denial (`_retry_access_denied`) |
| A filesystem error after an in-place promotion | Committed when the file holds exactly the approved bytes (size, SHA-256) and the backup exactly the original: `RECOVERY_INTENT` → `FILESYSTEM_COMMITTED`, receipt returned, projection and Undo as usual (`MetadataMutationExecutor._roll_forward_in_place`); covers the same way (`ArtworkMutationExecutor._roll_forward_promoted`) |
| A failed byte verification, other bytes, a moved Apply | Compensated (rollback, `RECOVERED_NOT_PROMOTED`, or `RECOVERY_REQUIRED`) |
| Rollback | Restores only from a backup that still matches the original; a final rename that fails removes the operation's `.<name>.rollback` copy |
| Startup recovery and History > Reconcile inventory | Commit a recovery-required Apply whose last checkpoint is a promotion when the destination holds exactly its after bytes, the backup exactly its before bytes, a moved Apply's original path is gone and any staged copy holds the after bytes (`file_recovery.roll_forward_file_apply`); History shows it as *Committed write not recorded* |
| Never rolled forward | Bytes that match neither side, a missing destination or backup, a changed backup, an unknown staged copy, a superseded resolution, an Undo: they stay `RECOVERY_REQUIRED` with no new event |
| The hidden `.<name>.rollback` copy | Removed through the re-verified file handle only while it holds exactly the original bytes, which the verified backup keeps; any other copy is kept and named |
| Cover Applies | The promoted cover is verified by its bytes (size, SHA-256) like a file Apply's destination: on a NAS the renamed file can carry another file ID and time than the staged copy. Startup recovery and Reconcile inventory commit a recovery-required cover Apply whose last checkpoint is `PROMOTION_INTENT` when the file holds exactly its after bytes, the backup exactly its before bytes and any staged copy the after bytes: `RECOVERY_CLEANUP_INTENT` (the transition migration `0057_artwork_recovery_roll_forward` allows) → evidence read again → `FILESYSTEM_COMMITTED` → projection (`artwork_recovery.roll_forward_artwork_apply`). Artwork recovery and projection compare files by content too. A rollback checkpoint, an intent-only head, other bytes or a missing or changed backup stay as they are |

<a id="interrupted-apply-0751"></a>

### An Apply interrupted at its intent

If the process stops while an Apply writes its staged copy, the journal holds only
`INTENT_RECORDED`, and recovery cannot verify a staged copy that has no recorded result. An Apply
records `PREPARED` only after its staged copy is complete and verified, and `PROMOTION_INTENT`
before it renames anything, so such an Apply published nothing. Without the rules below it would
stay `RECOVERY_REQUIRED`, refuse every later Apply of its decision and never reconcile, even after
a renewed approval had written the file.

```mermaid
flowchart TD
    I["Recovery-required Apply,<br/>journal stops at INTENT_RECORDED"] --> S{"Source exactly the recorded bytes,<br/>target absent (move), backup exactly<br/>the source's bytes or absent?"}
    S -->|"yes"| G{"Staged copy?"}
    G -->|"none"| N["RECOVERED_NOT_PROMOTED<br/>(decision applies again)"]
    G -->|"the operation's own and<br/>not larger than the source,<br/>not a verified result, or the<br/>Apply also changes playlist lines"| M["Copy to recovery folder/interrupted-stage/<br/>verify, receipt.json, remove by handle"] --> N
    G -->|"anything else"| R["Stays RECOVERY_REQUIRED"]
    S -->|"no"| L{"Staged copy gone and a later committed,<br/>not undone write of the file started from<br/>its bytes, or from bytes the journal reaches<br/>through committed cover writes / repairs?"}
    L -->|"yes"| U["Closed as superseded<br/>(names the later write)"]
    L -->|"no"| R
```

| Rule | Behaviour |
|---|---|
| The operation's own staged copy | Exactly the staging path its immutable manifest names (in the target's folder, `.<target stem>.<manifest id>.stage<suffix>`), a regular file that is no link or reparse point, none of source, target or backup (`file_recovery._intent_stage_reason`) |
| Incomplete | Not larger than the source (`not_larger_than_source`: the copy step writes the source's bytes in order), or not a complete verified result (`not_a_verified_result`: another audio payload than the source's, or the managed values do not read back). A larger copy that verifies completely is a finished write that lost its checkpoint and stays for attention |
| Playlist copies | An Apply that changes playlist lines makes its playlist copies before the song's, and records both only at `PREPARED`. Recovery proves each copy (`playlist_file_transactions.unrecorded_playlist_stages`): the operation's own name, and the bytes this change writes there, made again from the verified playlist backup, or the start of them. Proven copies are removed, each read again. Anything else stays and keeps the record `RECOVERY_REQUIRED`. The playlist itself was not touched, so its present text doesn't matter |
| Finished, with playlist lines | A complete staged song copy of such an Apply is set aside (`finished_but_not_recorded`), not left for attention. Finishing it alone would leave its playlist lines wrong |
| Set aside, never deleted | Copied into `<recovery folder>/interrupted-stage/<operation id>/` without its leading dot, verified by size and SHA-256, `receipt.json` written (operation, manifest, source, disposal), then removed through its opened handle after its bytes are verified again; the journal records it (`interrupted_stage`). A receipt an interrupted recovery left is recorded the next time |
| Superseded | Intent-only journal, staged copy gone, and a later committed and not undone metadata write of the same file (its intent after this one's) started from this Apply's recorded bytes on its path, or from bytes reached from them on that path through committed, not undone cover writes and truncated-frame repairs committed after this Apply's intent (at most 32 steps); append-only `superseded` resolution naming the later write and the writes between; the backup is left as it is (`superseded_apply.py`) |
| Where it runs | Startup recovery, History > Reconcile inventory (stages *Interrupted before promotion*, *Superseded by a later write*) and a retry of the same decision; each checks read-only first and reads the evidence again after `RECOVERY_INTENT`, so an unprovable record gets no new event |
| Covers, Undo, partial backups | See [the next rules](#interrupted-cover-0755) |

<a id="interrupted-cover-0755"></a>

### Cover Applies, Undo and partial copies interrupted at their intent

The same two rules (set an incomplete copy aside; close a record a later write superseded) cover
cover Applies, Undo and Applies whose backup copy was cut short. Without them such a record would
stay recovery-required forever, and a partial backup would block every retry of the decision,
because its manifest reuses the backup slot.

| Rule | Behaviour |
|---|---|
| Cover Apply, not promoted | The file holds exactly the recorded before bytes; the backup the same bytes, nothing, or a strict prefix of them (an interrupted backup copy); the staged copy `.<name>.<operation>.stage` absent or a regular file not larger than the source (`not_larger_than_source`). The operation's own incomplete copy (staged copy or partial backup) is set aside into `interrupted-stage/<operation>/` with a receipt; `RECOVERED_NOT_PROMOTED` at first classification, or `RECOVERY_CLEANUP_INTENT` → `RECOVERED_NOT_PROMOTED` for a record already closed (migration 0057's transition). A larger staged copy (a cover write that may have finished) stays for attention (`artwork_recovery._intent_outcome`, `recheck_intent_stage_artwork_apply`) |
| Cover Apply, superseded | Journal: one `INTENT_RECORDED`, then only recovery events; a later committed, not undone write (metadata, cover or truncated-frame repair) started from exactly its recorded before bytes on its source path, its own intent after this one's. The paths are compared as one file whether the journal spells it by the mapped drive (metadata writes) or the UNC path (cover writes) (`filesystem.path_identity.path_key`, also used by the file rule above). A staged copy still left (not larger than the source) is set aside first. Append-only `superseded` resolution with `superseded_by_operation_id` and `superseded_by_kind`; the backup stays (`find_superseding_cover_write`, `supersede_never_promoted_cover_apply`) |
| Undo, not promoted | Recovery sets aside an Undo's own staged copy (`.<stem>.<operation>.undo-stage<suffix>`) only when it matches a prefix or all of the Apply's verified backup (`not_larger_than_backup`). A partial safety copy must be a strict prefix of the file it copies (`partial_undo_safety_prefix_of_file`). The Apply stays committed and can be undone again. |
| Cover Undo, not promoted | The file holds exactly the Undo's before bytes (the Apply's after bytes); the safety copy `<Apply recovery folder>/undo-<id>/<name>` is exact and the staged copy `.<name>.<id>.undo.stage` a prefix of, or equal to, the Apply's retained backup, which holds exactly the Apply's before bytes (`undo_stage_prefix_of_backup`); or, without a staged copy, the safety copy is a strict prefix of the file (`partial_undo_safety_prefix_of_file`). That copy is set aside into `interrupted-stage/<id>/`; `RECOVERED_NOT_PROMOTED` at the first classification; the cover can be undone again (`artwork_recovery._assess_cover_undo_intent`) |
| Apply with a partial backup | A backup that is a strict prefix of the source's bytes, with no staged copy, is set aside (`partial_backup_prefix_of_source`), freeing the manifest's backup slot; the decision applies again |
| Where | Startup recovery (`recover_artwork_transactions`, `recover_file_transactions`), History > Reconcile inventory (stages *Interrupted before promotion*, *Superseded by a later write*), read-only first |
| Still not covered | A cover Undo already closed `RECOVERY_REQUIRED` (not re-checked); an Undo whose recorded files changed |

<a id="writer-readiness-0769"></a>

### A server writes only once it has recovered; drain and restart

- **Writer readiness.** The API and MCP servers take the database writer lease and run startup
  recovery once they hold it. Recovery runs whenever the lease is taken (at start, or later by the
  heartbeat or a write's retry), and until it has finished every write is refused: a write
  operation before it starts and any write statement outside the recovery's own thread
  (`automation/writer_readiness.py`). This way a server that took the lease late (started while the
  previous process still held it) recovers before its first write instead of failing it with HTTP
  500. A refused write is HTTP 503 with `Retry-After` and the code `writer_lease_unavailable`
  (another process holds the lease), `writer_recovering` or `writer_draining`; `system.activity`
  reports `writer.state`. A recovery that raises does not keep writes refused (as at startup); its
  error is reported.
- **Drain and restart.** `system.drain` (terminal `automation drain`) refuses new writes at once,
  lets each write in flight finish at its own boundary and return its result, then stops the
  server, releasing the lease, so a deploy needs no STOP files and no hard stop. A write is
  admitted and registered under one lock, so the drain cannot miss one that was just admitted.
  `system.drain.cancel` accepts writes again unless the server is already exiting. No setting.

<a id="startup-recovery-memo-0769"></a>

### Startup recovery remembers what it judged

Judging every recovery-required file and cover Apply again at each start hashes its files on the
share, with the same outcome every start. So recovery records, for each entry it judged and left as
it was, a fingerprint of everything that judgment read, and skips the entry at a later start while
the fingerprint is unchanged (`application/recovery_memo.py`):

| Part of the fingerprint | Why |
|---|---|
| The recovery rules (the recovery modules' source, `RULES_VERSION`) | A release with other rules judges every entry again |
| The entry's journal (event count, last sequence and type) | Any new event (History > Reconcile, a retry) judges it again |
| Every absolute path the entry's events name (also in the journaled manifest), as `os.lstat` reports it: absent, or size, modification time, creation/change time, file ID, device | A write keeps the modification time but promotes a new file (another file ID and creation time), so any write, Undo or move of the file, its backup or its staged copy is seen |
| The same for an Undo's safety copy and, from the plan, the backups of its playlists and the copies prepared beside them (0.9.9) | An entry that waited for one of these is judged again as soon as it is back or gone |
| Judged within the last 7 days | Every entry is still judged again at least weekly |

The memo never resolves anything: a skipped entry stays recovery-required and listed in History's
Recovery attention, History > Reconcile inventory always judges again, and an entry a rule can
resolve is resolved as soon as anything it reads changes. The file (`recovery-judgments-v1.json` in
the cache folder) holds operation ids, fingerprints and times only, is rewritten after each
recovery and is ignored when missing, unreadable or written under other rules. The servers print
*skipped N recovery-required entr(ies) already judged*; the desktop uses the same memo. No setting.

### Bulk Apply, capacity, retention and immediate Apply

- **Bulk Apply** checks the whole selection before confirmation. It groups writes in transactions
  of up to 256 files. A stop can leave completed writes in place. A shared playlist may require
  the transaction to roll back together. Activity offers one Undo for the run, newest first.
- **Capacity** (`recovery_capacity.py`).
  [`recovery_limit_mode`](settings/safety.md#setting-recovery-limit-mode) (`both` by default) blocks a write whose
  projected backups exceed [`recovery_max_file_count`](settings/safety.md#setting-recovery-max-file-count) (3,000) or
  [`recovery_max_bytes`](settings/safety.md#setting-recovery-max-bytes) (5 GiB);
  [`recovery_min_free_percent`](settings/safety.md#setting-recovery-min-free-percent) (5 %) only warns. A blocked
  batch stops with Recovery Capacity Required.
- **Retention.** Backups are never deleted automatically.
  [`backup_retention_days`](settings/safety.md#setting-backup-retention-days) (30) is the age used by the manual
  *Review eligible backups* preview; committed, not-undone writes are never eligible. *Clear All
  Backups* is a separate confirmed action.
- **Immediate Apply.** [`apply_changes_immediately`](settings/safety.md#setting-apply-changes-immediately) removes
  desktop confirmation windows only.

<a id="write-readiness-0748"></a>

### Write readiness and failure isolation

Every batch writer checks before planning that each file can be written, rehearses the tag write
where it can, and checks every path the write would create. A file that still fails during the write
is left out, and the rest of the batch is written again from verified backups.

```mermaid
flowchart LR
    F["Planned file"] --> D{"Stored audit:<br/>damaged source?"}
    D -->|yes| R1["Refused: damaged_source"]
    D -->|no| W{"Writer's own checks<br/>(read-only): codec,<br/>container, tag"}
    W -->|fail| R2["Refused: not_writable_codec_mismatch<br/>or not_writable_structure"]
    W -->|pass| B["Bound into the confirmation"]
    B --> X["Bulk write"]
    X -->|a file fails| C["Every written file restored;<br/>that file left out;<br/>rest written again (max 3)"]
    C --> X
    X -->|done| P["partial / completed:<br/>Plex sync, carry, Undo<br/>for written files only"]
```

| Rule | Behavior | Governed by |
|---|---|---|
| Damaged source | A file whose stored integrity audit classifies it as damaged (a fail finding, unless it is a repairable truncated final frame or the audit could not judge the bytes) is not planned. Replace it from a known-good source, scan and audit again | — |
| Codec mismatch | An `.mp3` must hold an MPEG Layer III frame within the first MiB after its ID3 tag (an `.mp2` Layer II or III), and no MP4 container; an `.m4a`/`.mp4` an MP4 container with AAC or ALAC; `.flac`, `.ogg`, `.ape` and `.wma` their own container signature (Ogg: Vorbis). The check is the writer's own, run read-only before planning. The result says what the bytes are (AAC in ADTS frames, an MP4 container, MPEG Layer II, audio that is all zero bytes because the share lost it, no audio at all, ...) and when MPEG frames begin only after non-audio bytes beyond that MiB | — |
| Damaged structure | A malformed ID3 header, ID3 frames that cannot be saved without loss, or a container damaged where its writer starts (MP4 boxes, FLAC blocks, APE layout, ASF header) is not planned | — |
| Isolation | When a file still fails during the write, the transaction restores every file of the batch from its verified backup; the failing file is left out and the others are written again, at most three more times. Each retry re-verifies every file's bytes (size and SHA-256 of the first attempt); a file that changed in between is left out. If a restore fails, nothing more is written and recovery is required | — |
| The staged copy rehearsed | A credits repair, release-identity repair or artist-name unification preview, a single Apply (preview `write_refusal`; execute refuses with 409 `write_refused` before any backup; the desktop before its confirmation) and Full Auto (its preview rehearses a write that keeps every value, then each track's approved values before its first write: outcome `write_refused`) apply the writer's own frame changes to each MP3/MP2 file's ID3v2 tag in memory, save it as the writer would (same version and encodings, several values kept), parse it back and run the staged copy's tag checks: exact credit values, the involved-people list, the tag preservation invariant. A file that fails is refused `not_writable_staging` with `predicted: true`, the `field` and the `cause` (`exact_verification_failed`, `joined_frame_not_representable`, `unmanaged_tag_changed`, ...). Nothing is written; the audio payload, the managed values and the ID3v1 trailer are still verified on the real staged copy. Other formats and tags over 64 MiB are not rehearsed | `rehearse_tag_writes` (default on) |
| Every path the write creates | A planned file is refused `not_writable_path` (`predicted: true`, `cause: path_too_long`, `path_limits`: each path's `role`, `limit`, `actual`, `maximum`) when a path its write would create could not be created: the target (a new name within 255 UTF-8 bytes and 255 UTF-16 units; a name the file already has, UTF-16 only), each new target folder, the staged copy, the recovery folder and backup (the source's own name; strict only when the recovery root is on another drive), the rollback copy, the Undo's staged, safety and rollback copies with their temporary copies (not the case-rename and interrupted-stage copies, whose failure is already safe), and with a full-path limit (`auto`: only without Windows long-path support) every full path ≤ 259 characters and folder ≤ 247. The previews of the artist-name unification, the release-identity, credits and comment-frame repairs, a single Apply and Full Auto check it; the batch writer checks each round's exact manifests and leaves such a file out before the round starts (`failed_files`, round 0, nothing rolled back); the executors refuse it before any intent. So a long staged name cannot fail a batch after part of it was written | `path_length_limit` (default `auto`) |
| A refused class | When the failing file's error names the exact value it could not write or read back (`ExactValueError`), every remaining file whose plan writes that same value is left out with it (`same_failure_class`, recorded in `failed_files` with `failure_class`) before the next round, so one pattern (an unwritable comment, for example) costs one round instead of every retry while the good files are written | `isolate_failure_class` (default on) |
| Result | *completed*, *partial* (some files written, the rest named with their reason) or *failed* (none written). The journal records the failures; a write failure is never an error of the operation. Each `failed_files[]` and `isolated_failures[]` entry has `detail`: the step, the exception kind and the first operating-system error (`errno`, `errno_name`, `winerror`, `strerror`, which path failed and its name and path lengths); an OS error is `filesystem_error` even when a writer wrapped it | — |

<a id="integrity-audit-and-truncated-frames"></a>

## The integrity audit and damaged sources

The integrity audit checks each audio file's structure without decoding it and grades it Pass,
Attention or Fail. A Fail other than a truncated final MP3 frame marks the source *damaged*, and no
automatic path ever writes a damaged source; a truncated final frame is repairable.

`application/audio_integrity.py` (`AUDIT_VERSION = "media-structural-v4"`) reads bounded regions:
the ID3 header, up to 1 MiB after it and the last 256 KiB (MP4: the first 1 MiB, the last 256 KiB
and the mdat digest). A stored audit holds for the exact size and modified time it read.

| Result | Findings |
|---|---|
| **Fail** | unavailable, changed during audit, not a regular file, damaged ID3/MP4 structure, no MPEG frame run, **truncated final frame**, missing duration/bitrate/sample rate, channels not 1–2, fingerprint duration off by ≥ 30 s **and** ≥ 15 % (unless the first frame explains it: then Attention) |
| **Attention** | unconfirmed tail, trailing bytes, audio < 10 s, bitrate < 96 kbps (the average of the frames after the first one when `leading_frame_bitrate_mismatch` is found, not the bogus first frame's bitrate the header reports), sample rate not 32 / 44.1 / 48 kHz, fingerprint duration off by ≥ 10 s **and** ≥ 5 %, a first frame without a Xing/Info/VBRI header whose bitrate differs from the average of the (≥ 8, ≤ 1,000 sampled) frames after it enough that the header duration is off by > 15 % **and** > 10 s (`leading_frame_bitrate_mismatch`; nothing is repaired), and a fingerprint-duration mismatch that finding explains: the frames after it put the audio within 15 % or 10 s of the decoded length, so the file is playable and Full Auto does not send it to source recovery |
| **Pass** | no findings for the exact current size and modified time |

The MP4/M4A audit also walks the box headers (no media data; at most 2,048 boxes and 64 tracks). An
`mp4_structure_invalid` whose top-level box runs past the end of the file names the box and how
much of it is present ("its media-data ('mdat') box declares 9,692,164 bytes but only 3,521,104 are
present (36%); the file is an incomplete copy or download"), and a `vide` track adds the Attention
finding `mp4_contains_video` (*Not an audio-only file: an MP4 video track (H.264) was found.*).

<a id="derived-bitrate-0758"></a>

**A bit rate is the audio's, not a header field's.** Mutagen reads an MP4's rate from the esds
`avgBitrate` and an MP3's from its Xing byte count, and some writers leave them 0 (for example
fragmented DASH M4As with empty moov sample tables, as video sites serve them, and MP3s whose Xing
byte count is 0; ffmpeg decodes all of them completely). When a header gives no rate, the readers
take it from the audio:

- an MP4: its audio-track sample sizes (`stsz`/`stz2`, or every fragment's `trun` with its
  `trex`/`tfhd` defaults) over its playing time, which also gives a missing MP4 length;
- an MP3: its bytes from the first frame to the trailing APEv2/ID3v1 tags over its length;
- a WMA: its Data Object over its length.

Never the file size, which counts embedded artwork (an M4A with a large cover would read 345 kb/s
instead of 128). `bitrate_missing` stays a Fail and means that neither the header nor the audio
data gives a rate (an MP4 without samples). A scan reads an unchanged row again when its stored
rate is missing but its length is known; stored audits change when the file is audited again (the
audit version stays `media-structural-v4`).

<a id="audit-formats"></a>

### The audit of each format

The format registry (`audio/formats.py`) gives every container its bounded structure check (the
reads stay within the header, the first frame and a tail window; nothing is decoded) and its
ordinary sample rates and channels: lossless and multichannel formats (FLAC, Ogg, APE, WMA) also
accept 88.2-192 kHz and up to eight channels without an Attention note.

| Format | Fail (damage) | Attention |
|---|---|---|
| FLAC | `flac_structure_invalid`: no `fLaC`, a broken metadata chain or STREAMINFO, a first frame without a valid CRC-8 at sample 0; `flac_truncated`: no frame header ends the file with a matching CRC-16, or the last frame ends before STREAMINFO's total samples (the summary gives the seconds present, declared and missing) | — |
| Ogg Vorbis | `ogg_structure_invalid`: a page CRC fails, the three Vorbis header packets are missing, the last page has no audio position; `ogg_truncated`: the last page is cut short; `ogg_unsupported_codec`: Opus, FLAC, Speex or Theora instead of Vorbis | `ogg_stray_bytes` (bytes between header pages, skipped as decoders do), `ogg_end_of_stream_missing`, `ogg_trailing_bytes` |
| APE | `ape_structure_invalid`: no `MAC ` header, an invalid descriptor/header or a seek table outside the data; `ape_truncated`: less frame data than the header declares | — |
| WMA | `asf_structure_invalid`: a broken Header Object or no audio stream; `asf_truncated`: a Data Object or packet count beyond the bytes present | `asf_contains_video`, `asf_drm_protected` |
| MP2 | the MP3 MPEG checks with Layer II or III frames | `mp2_truncated_final_frame` (Layer II; a Layer III one stays the repairable `truncated_final_frame`) |

Full STREAMINFO MD5 verification would decode every sample and is not part of the audit; the
final-frame CRC and sample count catch an incomplete copy.

<a id="damaged-sources"></a>

### Damaged sources retained for manual review

`domain/source_damage.py` classifies every stored audit once, for Library, Review, Full Auto and
the automation interfaces (`integrity_class`):

```mermaid
flowchart LR
    A{"audio_integrity_state"} -->|pass / attention / not checked| P["pass · attention · not_checked"]
    A -->|fail| F{"a fail finding other than<br/>truncated_final_frame and the<br/>audit-incomplete codes?"}
    F -->|yes| D["damaged<br/>Review → Damaged sources<br/>never written automatically"]
    F -->|no| T{"truncated_final_frame?"}
    T -->|yes| R["repairable<br/>Repair Frames / Full Auto trim"]
    T -->|no| X["fail: the file changed or was unavailable<br/>scan and audit again"]
```

- Audit-incomplete fail codes (`stale_inventory`, `changed_during_audit`, `unavailable`,
  `indirect_path`, `not_regular`) describe the audit run, not the bytes. Attention findings never
  make a source damaged on their own; a very short file with a truncated final frame (a sound clip
  of a few seconds) stays repairable. An unknown future fail code counts as damage.
- The Library filter `damaged_source` (SQL `json_each` over the stored findings, with the same
  constants) and `integrity_repairable` split *Integrity failed*; the Integrity column reads
  **Damaged (manual review)** or **Repairable (truncated final frame)**.
- `damage_summary` / `damage_findings` render each stored code in plain language with the stored
  numbers; the stored findings are unchanged.
- Review lists every damaged source in **Damaged sources**, with or without a proposal
  (`review.damaged_sources.list`); a damaged file's proposal carries the *Damaged source* badge and
  an Evidence warning.

> [!IMPORTANT]
> A damaged source is never written automatically. Full Auto's source-health gate refuses every
> integrity failure except a sole truncated final frame (its classification adds `damaged_source`
> and `damage_summary`); `review.approve_all` and the desktop's Approve All skip a damaged source
> (`skipped_damaged_sources`), a multi-row Approve skips it, and a multi-row Approve & Apply with
> one stops. A one-row approval stays the reviewer's decision; Apply's own MPEG/MP4 payload guards
> still refuse what they cannot verify.

**Source checks and damaged files in a tranche.** A tranche checks its sources before it writes:

- With [`tranche_source_checks`](settings/automation.md#setting-tranche-source-checks) `run_missing` (default), the
  freeze integrity-audits the writing items' never-audited files and fingerprints the ones without
  a fingerprint (`source_checks`), and the retry round treats a missing audit as fixable
  (`audit_missing`) instead of refusing the row `source_recovery_required`; `refuse` refuses such
  rows at the write.
- With [`tranche_damaged_source_report`](settings/automation.md#setting-tranche-damaged-source-report) `with_candidates`
  (default), the receipt's `needs_good_copy` lists each damaged source found at write time with its
  fingerprint twins and same-song copies ranked by quality (lossless, VBR, bit rate) and a
  follow-up `library.duplicates.remove.preview` (never run automatically); `list_only` lists the
  damaged files only.

### Lost and unsupported audio

A failed copy can leave audio files that are 0 bytes in the Library and in every backup, and a
library can hold audio formats BeatNeat does not read. Both are listed so that nothing is
silently missing.

| Rule | Behavior | Setting |
|---|---|---|
| Zero-length files | A 0-byte file of any extension gets the `zero_length` integrity finding (fail), which makes it a damaged source listed as `lost_audio` in `review.damaged_sources.list`. Under `at_scan` (default) a scan records it as soon as it sees the file, also for a file it could not read (an inventory error); `on_audit` records it only in `library.integrity_audit` | [`zero_length_audio_report`](settings/audio.md#setting-zero-length-audio-report) |
| Unsupported audio | Under `list` (default) each scan lists the audio files BeatNeat does not read (Shorten `.shn`, True Audio `.tta`, TAK `.tak` and disc images `.iso`) with their size, whether they are empty and what their first bytes hold, in `library.unsupported_audio.list` (present, or gone after a completed root scan); empty ones count as lost audio. Non-empty `.shn` and `.wav` files name `library.convert_lossless.candidates`. `skip` skips them silently | [`scan_unsupported_audio`](settings/audio.md#setting-scan-unsupported-audio) |
| What a damaged source's bytes hold | Under `read_container` (default) `review.damaged_sources.list` names the container each listed file's bytes hold (at most two 4 KiB reads per file: `container`, `container_label`, `container_matches_extension` and a note on what to do), for example RIFF/WAVE under an `.mp3` name; `off` shows the audit's findings only. A RIFF-wrapped MP3 is offered a lossless remux (`riff_wrapped_mp3_repair`) | [`damaged_source_container`](settings/audio.md#setting-damaged-source-container) |
| Replacement copies | A tranche receipt's `needs_good_copy` looks for a replacement of a damaged source besides the Library: under `library_recovery_and_recycle` (default) also in the managed recovery folder and the shares' recycle bins (QNAP @Recycle, Synology #recycle) at every folder level above it and the Library roots, each folder walked once (bounded) into a cached name index; `library_and_recovery` adds only the recovery folder; `library_only` searches Library files only. A clean copy often survives in a NAS recycle bin. It works only with `tranche_damaged_source_report` = `with_candidates`; candidates are matched by title and act and compared by length (`duplicate_copies_duration_tolerance_seconds`) | [`replacement_copy_search`](settings/audio.md#setting-replacement-copy-search) |

### The truncated final MP3 frame

A file copied or downloaded incompletely often ends in a partial MPEG frame. The audit reports it
as `truncated_final_frame` (at least two confirmed frames, then a frame header that runs past the
end of the file), the only Fail that can be repaired.

![Truncated final MP3 frame](../../src/beatneat/assets/docs/truncated-frame.svg)

```mermaid
flowchart LR
    D["Audit: truncated_final_frame<br/>(≥ 2 confirmed frames, then a header past the end)"] --> S{"truncated_frame_handling"}
    S -->|repair · default| WR{"Full Auto writes<br/>this file?"}
    WR -->|"no: held, settled,<br/>unresolved, unchanged"| UT["Bytes untouched"]
    WR -->|"yes: just before the write"| R["Backup → trim the partial frame (≤ 8,192 bytes)<br/>keep APEv2 / ID3v1 → verify → re-audit<br/>receipt in audio_repair_receipts"]
    S -->|write_as_is| W["Ignore the failure only when it is the sole Fail<br/>audio untouched"]
    S -->|skip| K["Source Recovery Required"]
    R --> U{"backup_strategy"}
    U -->|full_file| UF["Undo: audio.repair.undo"]
    U -->|database_history| UN["No Undo: backup released"]
```

[`truncated_frame_handling`](settings/safety.md#setting-truncated-frame-handling) chooses `repair` (default),
`write_as_is` (the failure is ignored only when it is the sole Fail; the audio is untouched) or
`skip` (Source Recovery Required).

- **Repair only when written.** The Full Auto source-health gate never changes media: for `repair`
  it only checks, read-only, that the truncated frame is the sole Fail and can be trimmed
  (otherwise Source Recovery Required). The trim runs immediately before the first write of that
  file, once Full Auto has decided to write it and the write's preview succeeded: the single
  rewrite, a cover embed, the metadata Apply or a filename-only rename. The write is then bound to
  the verified repaired bytes (a confirmed cover plan moves from the repair's *before* hash to its
  *after* hash; a metadata or rename preview is rebuilt).
- **Tracks that are not written keep their bytes.** Manual Release Review, Verified As Is, Kept
  Source Version, Keep Unresolved, Unresolved, Provider Retry, No Changes and skipped tracks keep
  their exact bytes, size and modified time, and a held track whose reviewed cover is embedded on
  hold is not trimmed either. A trim that fails stops that track as Source Recovery Required before
  any write. A write that fails after a successful trim leaves the trim committed with its receipt
  (Undo per backup strategy, as for **Repair Frames**).
- Manual Apply, Bulk Apply and `review.approve_values` never trim; they write tags around the
  untouched audio.
- **Library → Repair Frames** (1–256 rows) previews, asks, then repairs the same way; automation
  uses `audio.repair_truncated_frames.preview` (binds path, size and modified time into the
  `preview_id`) and `.execute`.
- `audio.repair.undo` requires the current file hash to equal the receipt's *after* hash and the
  backup to equal the *before* hash (`truncated_frame_repair.py`).
- Research and approvals survive the repair: only the undecodable partial frame changes and the
  fingerprint stays identical, so identification runs bound to the prior file snapshot move to the
  repaired size and modified time instead of Full Auto researching the file again.
- The trim is one partial frame (a Layer III frame is ≤ 2,881 bytes, about 26 ms); the hard cap is
  `_MAXIMUM_REPAIR_BYTES = 8,192` (`truncated_frame_repair.py`). Promotion retries 6 times.

<a id="undecodable-audio-fingerprinting"></a>

### Audio fpcalc cannot decode

Some old rips carry a stray block *inside* the MPEG stream (a tag fragment, a Lyrics3 block).
fpcalc then stops a few seconds in with `Error reading from the audio source (Invalid data found
when processing input)` although every frame around the block decodes. Such files often also end
in a truncated final frame, but trimming only that frame does not help: the stray block is the
cause. Research never modifies the source (it is repaired only when written), so
`application/fingerprint_service.py` works on a copy:

```mermaid
flowchart TD
    F["fpcalc exits with an error<br/>(FingerprintDecodeError)"] --> S{"Source still the claimed<br/>size + time, non-empty, readable?"}
    S -->|no| B["Fingerprint failed · identification blocked<br/>(missing, empty, locked, changed)"]
    S -->|yes, .mp3 with stray or partial frame bytes| C["Temporary copy in the system temp folder<br/>only complete frames (locate_complete_frames)<br/>fpcalc on the copy · copy always deleted"]
    C -->|fingerprint| R["Fingerprint ready<br/>normal Identify and Deep Research"]
    C -->|fails too| U
    S -->|yes, nothing to drop or .m4a| U{"Metadata read with<br/>a positive duration?"}
    U -->|no| B
    U -->|yes| A["Fingerprint stays failed, with its reason<br/>+ source-bound 'unavailable' fingerprint row<br/>→ Deep Research from tags, filename, duration"]
```

- **The copy.** `locate_complete_frames` (`truncated_frame_repair.py`) walks every frame and
  resynchronizes only on 4 consecutive frames of the same MPEG version, layer and sample rate, so
  text or artwork inside the stray block is not mistaken for audio. Tags, stray blocks and the
  partial final frame are left out. The copy is made only when a fingerprint failed (not
  proactively for every `truncated_final_frame`: fpcalc decodes most of those), only when bytes
  would be dropped but at least 90 % of the audio region is kept (so the fingerprint still
  describes the whole track), and only for sources up to 256 MiB. The source's bytes, size and
  modified time are unchanged; the usual size/time check still guards the result.
- **ffmpeg's error-tolerant decode.** With
  [`fingerprint_decode_fallback`](settings/identification.md#setting-fingerprint-decode-fallback) `decode_on_failure`
  (default), a file fpcalc cannot read to its end (it stops at a corrupt frame, leaving a short
  fingerprint of only a few dozen sub-fingerprints) is fingerprinted from ffmpeg's error-tolerant
  decode; `raw_only` lets fpcalc's own result stand.
- **No fingerprint at all.** The track keeps `fingerprint_state = failed` and its fpcalc reason
  (counted under blocked or failed). Full Auto still treats it as a source-health signal, so it is
  never written on an automatic approval; a reviewer's manual approval is written (see
  [before the gates](#before-the-gates-rescans-missing-fingerprints-and-reused-research)).
  - Its identification is `not_started` and it carries an *unavailable* fingerprint row (algorithm
    `unavailable`, unique to that file snapshot). That row lets Deep Research run; it never joins
    an audio cohort, a duplicate group or an AcoustID lookup.
  - Every result appends *No audio fingerprint was available (fpcalc: …); researched from tags,
    filename and duration only.*
  - Process To Approval does not fingerprint such a snapshot again; changing the file, or
    fingerprinting it explicitly, tries again.
- Timeouts and a missing fpcalc are not decode failures: they stay failed or blocked and are
  retried as before.

### The Library manifest

`library.manifest.export` writes a manifest of the Library: each file's size, SHA-256 and, for
lossless files (FLAC, WAV, AIFF, APE, lossless WavPack, DSF, DSDIFF, Shorten, True Audio), the MD5 of the audio ffmpeg
decodes. `library.manifest.verify` checks the Library or a backup copy against it and reports
missing files, `zero_length` files, and size, hash or decoded-audio mismatches
(`tags_differ_audio_same` when only the tags changed). Only the manifest file is written, never
inside a Library root.

| Setting | Default | Choices |
|---|---|---|
| [`library_manifest_decoded_md5`](settings/audio.md#setting-library-manifest-decoded-md5) | `lossless`: a restore or a re-encoded copy can be proven sample for sample (needs ffmpeg; without it the MD5 is skipped) | `off`: size and SHA-256 only (faster) |
| [`library_manifest_scope`](settings/audio.md#setting-library-manifest-scope) | `all_files`: info `.txt` files, `.md5`/`.ffp` lists and covers too (a backup needs them all) | `audio_only`: readable and unsupported audio files |

Hidden and staging names are never listed, and links are not followed.

<a id="recovery-limit-0788"></a>

## Recovery space and capacity

Writes keep their verified backups and other recoverable copies in the recovery folder. Before a
write, a capacity check makes sure the folder stays within its limits and the volume keeps a free
reserve. This subsection explains the limits, the limit BeatNeat proposes from the volume, the
forecasts that warn before a planned run, and how the folder is measured. It ends with the library
coverage audit, which finds supported files that never reached the Library.

| Setting | Default | What it limits |
|---|---|---|
| [`recovery_limit_mode`](settings/safety.md#setting-recovery-limit-mode) | `both` | Which limits apply: `disabled`, `file_count`, `disk_space` or `both` |
| [`recovery_max_bytes`](settings/safety.md#setting-recovery-max-bytes) | 5 GiB | Maximum recovery space |
| [`recovery_max_file_count`](settings/safety.md#setting-recovery-max-file-count) | 3,000 | Maximum number of recovery files |
| [`recovery_min_free_percent`](settings/safety.md#setting-recovery-min-free-percent) | 5 % | The reserve: the share of the volume's size that must stay free |

### The proposed limit

A fixed limit can be far too small for the volume it sits on, so BeatNeat proposes one from the
recovery volume (`application/recovery_limit.py`, `propose_recovery_limit`):

- **The formula.** The recovery folder's usage `U` plus
  [`recovery_limit_proposal_share_percent`](settings/safety.md#setting-recovery-limit-proposal-share-percent) `s`
  (default 50, at most 90) of the headroom `H = free - reserve`, where the reserve is
  `recovery_min_free_percent` of the volume's size. The result is rounded down to a tidy number
  (two significant figures of GiB).
- **It never uses all available space.** With `H > 0`: `U <= proposal <= U + s * H < U + H`, so a
  proposal always leaves the reserve and `(100 - s)%` of the headroom free.
- **No headroom.** With `H <= 0` the proposal is `U`: no growth, and the explanation says the volume
  has no headroom beyond the reserve.
- **No proposal.** A volume whose size cannot be read (a disconnected share) or is implausible, or a
  folder holding a link, gives no proposal, with the reason. A network volume is proposed from the
  sizes its server reports.
- **The file count.** The file-count proposal is the space proposal at the folder's average file
  size, rounded the same way; an empty folder has no average, so it gives no file-count proposal.

Example: a recovery folder that uses 200 GiB in 25,000 files, on a 10 TiB volume with 6 TiB free.

| Figure | Value |
|---|---|
| Reserve (5 % of 10 TiB) | 512 GiB |
| Headroom (6,144 GiB free - 512 GiB) | 5,632 GiB |
| Proposal at 50 % | 200 GiB + 2,816 GiB = 3,016 GiB, rounded down: **3,000 GiB**; 370,000 files |
| Proposal at 25 % | 200 GiB + 1,408 GiB = 1,608 GiB, rounded down: 1,600 GiB |
| Most the folder could hold while the reserve stays free (`U + free - reserve`) | 5,832 GiB |

### Warnings, never refusals

> [!NOTE]
> The proposal advises; it never refuses a saved limit.

- A saved Maximum recovery space above the proposal is allowed with a warning. Above what the volume
  could hold while keeping its reserve (`U + free - reserve`) the warning is strong: the recovery
  folder could fill the disk before the limit stops a write.
- The desktop asks before saving such a value (Keep This Limit, Use Proposed, Cancel);
  `settings.update` and profile imports save it and return `warnings`.
- [`recovery_limit_sizing`](settings/safety.md#setting-recovery-limit-sizing) `follow_proposal` makes every capacity
  check enforce the proposal of its own measurement instead of the saved limits (never more). As the
  folder grows the proposal grows with it, but each check allows only the share of what is then free
  beyond the reserve. `manual` (the default) applies the saved limits.

### How the recovery folder is measured

A walk of a large recovery folder on a NAS can take longer than its figures stay fresh. If every
capacity check walked the folder, concurrent writes would sit idle, so by default the checks reuse
recent figures.

| [`recovery_usage_check`](settings/safety.md#setting-recovery-usage-check) | How a write's capacity check measures the folder |
|---|---|
| `background_refresh` (default) | It answers from the last walk plus the backups allowed since, while a background walk refreshes the figures every [`recovery_usage_refresh_minutes`](settings/safety.md#setting-recovery-usage-refresh-minutes) (15). Stale figures are used only with [`recovery_usage_headroom_percent`](settings/safety.md#setting-recovery-usage-headroom-percent) (10 %) of room below every limit. Near a limit, without figures, past the hard maximum age (`max(4 x refresh, 60 min)`) and before every refusal, the folder is walked first |
| `walk_when_stale` | It walks when the figures are 120 s old |
| `walk_every_check` | It walks each time |

- The figures' age counts from the walk's end. All three settings are machine-local.
- The walk skips folders that other writers remove while it runs, runs once per root at a time, and
  falls back to its last figures plus reservations, so several runs writing at once do not fail with
  `RecoveryCapacityError`.
- The first write after a long idle time does not block on a full walk: a tranche's freeze starts a
  background walk (single flight) when the figures are older than the capacity checks reuse them
  (`recovery_warmup_walks` in the report).
- Since 0.9.7 the figures are kept in the library's database across restarts, updates and
  take-overs of writing:
  - Each count is stored, and so is the backup room of every allowed write, before the write
    starts.
  - After a start, a check answers from the stored figures only while it stays the headroom
    below every limit; nearer a limit it waits for a count. The folder is counted again in the
    background right after the start, and that count replaces them.
  - A write let through without its room stored (the limits off in the window, or a walk per
    check) stops the stored figures from counting as complete until the next count. That mark
    is stored before the write starts, or the write is refused.
  - Only the program that writes stores figures. A program that does not write (a window beside
    the automation server) holds a check's room in memory, as before 0.9.7, and stores it when it
    takes writing, before its writes start.
  - If that room can be neither stored nor marked when the program takes writing (the database
    is busy), it stays in memory and is stored a moment later; no write waits for it. Should the
    program crash in between, the next program reads figures missing that room. The headroom
    and the count after every start cover it, as they cover files added to the folder by hand.
  - A clock that went back never lets a count from before the step answer again.
  - Backups cleared or pruned by BeatNeat are taken off a stored count that ended before they
    were removed.

### Refusals and forecasts

- **Refusals.** "Recovery location limit reached" names the action's need, the folder's usage, the
  limit and, when higher, the proposal.
- **Forecasts.** The planned duplicates and Full Auto previews judge every batch's recovery need in
  order against the limits from one measurement (`recovery_forecast`, with each batch's
  `recovery_need`). The headline says what would happen, for example "3 batches would exceed the
  recovery limit (need 74.0 GiB more; proposed limit 3,000 GiB)".
- **At execute.** After a capacity refusal, a later batch is attempted only when its need fits the
  room the refusal measured (`capacity_not_attempted` otherwise). Capacity refusals are never
  standing refusals.

| Setting | Default | Alternatives |
|---|---|---|
| `recovery_limit_proposal_share_percent` | 50 | 1-90 % |
| `recovery_limit_sizing` | `manual` | `follow_proposal` |
| `recovery_usage_check` | `background_refresh` | `walk_when_stale`, `walk_every_check` |
| `recovery_usage_refresh_minutes` | 15 | 1-120 minutes |
| `recovery_usage_headroom_percent` | 10 | 1-50 % |

### The library coverage audit

A scan finds only the files its rules know. When a release adds a format or changes the discovery
rules, files already on disk can stay outside the Library until the roots are scanned again; the
coverage audit finds them (`application/library_coverage.py`).

- **`library.coverage.audit`** walks the library roots once by the scan's own rules (read-only,
  bounded, cancellable). It lists the supported files never inventoried (or marked unavailable) by
  folder and extension, the Library rows whose files are gone although still marked available
  (proven by their folder's listing), and the `library.scan` of exactly the folders to scan.
- **Rescans after a rule change.** Every completed scan records, per root it walked whole, the scan
  rules it walked by (the supported extensions and the discovery rules version). A saved root whose
  last whole scan used other rules, or that was never scanned whole under the current ones, needs a
  rescan: the desktop's Library page shows a notice and `system.status` reports `library_coverage`
  until one runs. For scans that recorded no rules, a completed whole scan since the release that
  introduced the current rules counts.

| Setting | Default | Alternatives |
|---|---|---|
| [`library_rescan_after_rule_change`](settings/library.md#setting-library-rescan-after-rule-change) | `propose` (a notice and `system.status`) | `automatic` (also starts the rescan at the next idle time) |
| [`library_coverage_check_days`](settings/library.md#setting-library-coverage-check-days) | 0 (off) | 1-365 days: proposes an audit when the oldest whole scan of a root is older |

<a id="production-fixes-0793"></a>

## Storage outages and failure isolation

A NAS that restarts, a Plex that answers HTTP 503 for hours, or one failing file should pause the
work or isolate the file, not fail healthy items or call them damaged. This subsection explains how
runs wait, pause and resume, what a tranche's pilot gate counts, and how failed rows are retried.

```mermaid
stateDiagram-v2
    [*] --> Running
    Running --> Waiting: a volume stops answering
    Waiting --> Running: it answers again (re-read, retry)
    Waiting --> Paused: still silent after source_outage_wait_seconds
    Running --> Paused: Plex unreachable at the plex step
    Paused --> Running: volumes or Plex answer (automatic resume) or operations.runs.resume
```

### Storage outages

Transient network errors and silent volumes never fail an item.

- **The wait.** A run waits for a volume that stopped answering (a transient network error, an
  unreachable share): four checks with backoff over
  [`source_outage_wait_seconds`](settings/automation.md#setting-source-outage-wait-seconds) (120 s, 0-1,800; 0: one check,
  then the pause). When the volume answers, the run reads the files again and retries them.
- **The pause.** A volume still silent pauses the run at the item boundary (`stop_reason`
  `source_unreachable`). The server resumes it once every volume it waited for answers again and the
  server accepts writes
  ([`operation_runs_resume_after_outage`](settings/automation.md#setting-operation-runs-resume-after-outage)
  `automatic`); with `manual` it stays paused for `operations.runs.resume`.
- **No false damage.** Scans and audits record nothing for an unreachable file, so a healthy source
  is never called `source_recovery_required` because of an outage.
- **Refusals.** An outage refusal never stands; `retry_refused` takes standing refusals in again.

### Plex outages

A Plex outage (HTTP 503 for hours, say) pauses a tranche job at its plex step (`stop_reason`
`plex_unreachable`, items kept), and the server resumes it when Plex answers
([`tranche_plex_outage`](settings/automation.md#setting-tranche-plex-outage) `pause_and_resume`); `fail` lets the step
fail.

### Pilot gates: what counts as a failure

A pilot gate stops a tranche for wrong writes, not for cover attention or outages. Each pilot
problem is one of three classes:

| Class | Examples |
|---|---|
| `write_failure` | A write that failed or reads back wrong |
| `attention` | A cover retry pending with the tags verified, a provider error, an album deferred for its cover, a file changed since its review (skipped) |
| `transient` | A storage or Plex outage |

- [`tranche_gate_counts`](settings/automation.md#setting-tranche-gate-counts): `write_failures` (the default) counts only
  write failures toward `tranche_gate_max_failures` and lists the others apart; `all_problems`
  counts every problem.
- A stopped job pauses its run, and `operations.runs.resume` continues it in place
  (`continue_after_gate` after a failed gate).
- [`tranche_pilot_auto_continue`](settings/automation.md#setting-tranche-pilot-auto-continue): with `stop_after_pilot`,
  `never` (the default) always pauses for a reviewer's visual check of the pilot (`pilot_review`);
  `when_clean` goes on to the rest by itself after a passing gate without any attention item.
- Both settings are bound into a job when it is created (only when not at their defaults).

### Retrying failed rows

Rows that failed for a transient reason need no retry tranche built by hand.
[`tranche_retry_round`](settings/automation.md#setting-tranche-retry-round) `once` (the default) makes a tranche's finish
step plan its rows that failed or were refused for a transient reason once more, after a storage and
Plex re-check, taking in again the standing refusals an outage explains; `off` leaves them for a
retry tranche.

### One failing track or file

- **Research batches.** A track whose research fails is released and reported while the batch goes
  on; one track never fails a whole `library.process` batch. Provider lookup identities are
  whole-request (a long credit, such as one of 29 performers, never makes two different searches
  one lookup job), and a closed lookup job keeps its outcome.
- **Write batches.** A failing file is isolated and the batch restored; unwritable files, damaged
  sources, codec mismatches and damaged structures are never planned (see
  [Logic decisions and the settings that govern them](../business-logic.md#logic-decisions-0771)).

**[How BeatNeat works](../business-logic.md)** · Previous: [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex) · Next: [Operations, providers and performance](operations-providers-and-performance.md)
