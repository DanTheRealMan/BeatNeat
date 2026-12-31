# Credits: album artist, featured artists, duets, bands and joint credits

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Ranking safeguards: flagged releases and other acts' recordings](ranking-safeguards.md) · Next: [Dates](dates.md)

The track artist follows the credit of the recording the file holds; the album artist follows the
release. These rules decide guests, duets, bands, joint credits, accompaniment credits and the
spelling of an act's name.

## Featured artists and the album artist

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| — | Featured artists: the proposed artist is the primary act alone. | `featured_artist_policy` (`primary_only`) | `include_featured`: the proposed artist keeps the guest, joined with the featured-artist format whatever spelling the provider used. |
| — | The album artist is the credit's primary act without its "feat." or "with" guest. | `album_artist_featured_credit` (`primary_artist`) | `as_credited`: the album artist follows the credit, guests included, so a featured track can become an album of a separate Plex artist. |
| Orchestra in the album artist | The album artist is the plain Plex name, without orchestra or accompaniment credits. | `album_artist_accompaniment_credit` (`plain_name`) | `as_credited`: the album artist is written as research, a twin or the written artist credits it (a featured or "with" guest is still dropped by `album_artist_featured_credit`). |
| Album artist of a joint track credit | An artist album's album artist is the release's own credit when the track's credit names several acts. | `album_artist_joint_track_credit` (`release_credit`) | `track_credit`: the album artist follows the track's credit, joint credits included. |
| Joint album's album artist | A joint album's album artist is the whole joint credit. | `album_artist_joint_album` (`joint_credit`) | `track_act`: the album artist follows the track's own act, usually the first act of the credit. |
| Single split between two acts | A single split between two acts: each track's own act is its album artist. | `album_artist_split_single` (`track_act`) | `a_side_act`: both sides take the A-side's act as album artist. `various_artists`: both sides take album artist Various Artists, like a compilation. |
| Artist album left as Various Artists | A candidate approval of the act's own album writes the release's credit over a raw Various Artists. | `album_artist_various_on_artist_album` (`release_credit`) | `keep_current`: the file's "Various Artists" stays when the approval keeps the album. |
| Charity ensembles | A charity ensemble keeps album artist Various Artists. | `album_choice_charity_ensemble` (`various_artists`), with more names in `album_choice_charity_ensemble_names` (empty) | `ensemble`: the album artist follows the credit ("USA for Africa"). The names setting adds comma- or semicolon-separated names (1-120 characters each, each named once, at most 64) to the built-in list. |

**Examples.**

- Shaggy "It Wasn't Me" is written as Shaggy, without "feat. Rikrok".
- A twin whose written album artist is "Louis Armstrong Feat. The Commanders" is written with the
  album artist Louis Armstrong.
- "Neil Sedaka", not "Neil Sedaka with Stan Applebaum and His Orchestra".
- "Under Pressure" (Queen & David Bowie) on Hot Space: album artist Queen.
- Ella Fitzgerald and Louis Armstrong's Ella and Louis Again: album artist "Ella Fitzgerald &
  Louis Armstrong". A joint album of Frank Sinatra and Count Basie keeps the joint credit; the
  plain-name rule does not cut it.
- The 1957 Decca single "Around the World": Victor Young's side keeps Victor Young.
- Louisiana Red's Hot Sauce (1987): album artist "Louisiana Red", not a raw "Various Artists".
- USA for Africa "We Are the World" and Band Aid: album artist Various Artists.
- Animal House: Otis Day and the Knights' track on the Various Artists soundtrack keeps album artist
  Various Artists.

<details>
<summary>How the album-artist rules apply</summary>

- **Guests** (`album_artist_featured_credit`). Under `primary_artist` an album artist that follows
  the written artist, or that research or a twin carried, is its primary act without the featured
  or "with" guest; Apply's manifest and Full Auto apply it alike. Full Auto leaves for Review a
  byte-identical twin whose written album artist names a guest (`written_twin_rule_conflict`, rule
  `featured_album_artist`); approved in Review, the copy is written with the primary artist. A
  reviewer's own value (`review.approve_values`) stands. The track artist keeps the form the
  featured-artist policy gives it. Bound into the Full Auto preview when not the default.
- **Plain names** (`album_artist_accompaniment_credit`). At write time (Apply, Full Auto and the
  desktop's manifest) a "with", "accompanied by" or "conducted by" credit naming an orchestra, a
  chorus, singers and similar is always cut; the act's own ensemble ("Count Basie and His
  Orchestra") is cut only when the Library knows the plain name. The Library's spelling of the
  plain name follows. The plain name is applied again after the Library's album spelling, which
  could otherwise bring back an orchestra credit. A reviewer's value stands. Read at write time and
  bound into the Full Auto preview when changed.
- **The release's own credit** (*Album artist of a joint track credit*,
  `album_artist_joint_track_credit`). Research marks a proposal of an artist album (an Album without
  a soundtrack or compilation type, not Various Artists, no split credit) whose track credit names
  several acts, with the release's own credit as album artist when that credit names fewer of them:
  `album artist from the release's own credit; the track's joint credit stays the track artist v1`.
  A duet album credited to both keeps the joint credit. A write does the same from the stored
  release payload, so older research needs no new research. Read at write time and bound into the
  Full Auto preview when changed.
- **Joint albums** (`album_artist_joint_album`). An Album (no soundtrack or compilation type, not
  Various Artists) whose release credits two or more acts takes the whole credit, after the
  release-credit rule, marked "joint album: the album artist is the release's joint credit, kept
  whole (rule: Joint album's album artist)". Writes keep it whole: no "with" cut, no plain name, no
  Library convergence, and Full Auto's related-act hold exempts it. A release's artist names are
  stored in its payload; for an older payload, a release credited exactly as the joint recording
  counts. The rule needs no new research.
- **Split singles** (`album_artist_split_single`). A Single or EP whose credit joins two or more
  acts with " / " and that carries the recording counts as the single of the recording's own act:
  its credit becomes that act's and the release is marked `split_single` (the acts, A-side first).
  The proposal is marked "single split between two acts; album artist by the rule Single split
  between two acts"; its album artist is the written artist (the track's own act), the A-side act or
  Various Artists. Without the rule a credit "A / B" belongs to neither act, so the side gets no
  single proposal or a Various Artists album artist.
- **Various Artists on an artist album** (`album_artist_various_on_artist_album`). The release's own
  credit is the album artist (else the written artist's act), then spelled by the usual rules (the
  plain name, the name authority).
- **Various Artists releases** (no setting). Research and Identification propose a release credited
  to Various Artists with album artist Various Artists; a collection that a rule made the act's
  album keeps the act. The stored MusicBrainz payload keeps each release's credit. At write time a
  candidate without a researched album artist, whose release is a Soundtrack or a Compilation
  credited to Various Artists, writes Various Artists (for an older payload, when the file already
  says Various Artists).
- **Charity ensembles** (`album_choice_charity_ensemble`). Research marks `charity ensemble
  recording keeps album artist Various Artists v1`, and the write applies the rule too (Apply, Full
  Auto, and research saved before it); the track artist stays the ensemble. Both settings are read
  at write time and bound into the Full Auto preview when not the default.

</details>

## Duets

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Duet | A duet takes the credited primary artist's first album. | `album_choice_duet_album` (`primary_artist`) | `earliest_album`: both singers' albums count alike and the earliest leads; the primary artist's later album is then marked as having an earlier album of the song and waits for Review. |
| Duet without the primary artist's album | A duet whose credited primary artist has no album carrying it takes the second artist's album. | `album_choice_duet_without_primary_album` (`second_artist_album`) | `duet_single`: the duet's own single titled for the song, when MusicBrainz has it on the recording, is the album instead (the single-only rules apply); without one, the other singer's album is offered for Review. `review`: the other singer's album is offered but waits for Review, and the file keeps its tags until a reviewer approves. |
| Credited artists' albums | ... the next credited artist's album, in credit order. | `album_choice_duet_credited_artist_album` (`any_credited_artist`) | `second_artist_only`: only the second credited artist's album counts; a third or later artist's album is not proposed this way. |
| Duet on both albums the same day | A duet released the same day on both singers' albums takes the album of the artist its single credits first. | `album_choice_same_day_duet_albums` (`single_credit`) | `recording_credit`: the recording's own first credited artist is the primary, whichever album that gives. `review`: both singers' albums are offered as equals and the proposal waits for Review. |
| Duet credit order | A duet's credit is written in the release's order of the artists. | `album_choice_duet_credit_order` (`release_credit`) | `tag_order`: every proposal naming the file's artists in another order takes the tags' order. |

**Examples.**

- "A Whole New World": Peabo Bryson's Through the Fire, not Regina Belle's Passion.
- George Michael & Elton John: Elton John's Duets, album artist Elton John, credited "Elton John &
  George Michael" as the single credits them.
- "Shake Ya Tailfeather": Murphy Lee's Murphy's Law.
- "When You Believe": Mariah Carey's "#1's", primary artist Mariah Carey, as the single credits
  the duet. By the recording's credit order ("Whitney Houston & Mariah Carey") it would take "My
  Love Is Your Love".

<details>
<summary>How the duet rules apply</summary>

- **The primary artist** (`album_choice_duet_album`). The primary artist's first album with the
  song leads, with that album's title and original date; Full Auto's usual gates decide it. An
  album credited only to the other singer is marked `album of the duet's other singer, not the
  credited primary artist v1`, ranks just below with 0.35 less confidence and waits for Review. It
  no longer counts as an earlier album of the song, which would hold the primary artist's album.
  An album credited to the duet itself counts as the primary artist's.
- **No album of the primary artist** (`album_choice_duet_without_primary_album`, only under the
  duet rule's `primary_artist`). The other singer's album is the song's album, with the album's own
  credit (that singer) as album artist, marked `the duet's primary artist has no album carrying it;
  the other singer's album v1`; Full Auto's usual release proof decides it. Under `review`, and
  under `duet_single` without a single, the album is marked `the duet's primary artist has no album
  carrying it; Review decides v1` (moderate).
- **Credit order** (`album_choice_duet_credited_artist_album`). Research reads each release's
  credited position; an album of an act the credit does not name never counts. A later credited
  artist's album yields to an earlier one's whatever their dates, marked `no earlier credited artist
  has an album carrying it; the next credited artist's album v1`; the second artist's album keeps
  the mark above. Usual gates.
- **Same-day albums** (`album_choice_same_day_duet_albums`). When the earliest albums credited to
  two of the duet's singers alone share one full date, and nothing of a singer came earlier, the
  duet's earliest single credited to two or more names decides. The other singer's albums become
  partner albums (as under the duet rule); the lead's are marked `the duet's albums came out the
  same day; the album of the artist its single credits first v1`, and the credit takes the single's
  order. Under `review`: `the duet's albums came out the same day; Review decides v1` (moderate).
  Without such a single, the duet rule decides.
- **The credit's order** (`album_choice_duet_credit_order`). A proposal whose release credits the
  same artists in another order than the recording takes the release's order, marked `credit
  written in the release's order of the artists v1`; Full Auto writes the same artists in another
  order as a spelling, not a re-credit. Under `tag_order`: `credit written in the file's order of
  the artists v1`. Read at write time and bound into the Full Auto preview when changed.

</details>

## Bands, soloists and credited names

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Band's release, singer in the file | The original release is the band's while the file names the singer: credit the band and use its album. | `album_choice_band_credit` (`band`) | `singer_name`: the band's release is the album, with the band as album artist, but the artist stays the singer as the file names him, for Review. `off`: no membership lookup and no band search; a release credited to the band is another act's, so the singer's song takes a soundtrack, a compilation, his best-of or nothing. |
| Solo single tagged as the band | A member's solo single tagged as the band takes the soloist. | `album_choice_solo_single_band_tag` (`soloist`) | `band_tag`: the band in the tags stays the file's act and the soloist's recording does not count. |
| Credited name or performer | The credited name, not the actual performer. | `album_choice_credited_name` (`credited_name`) | `performer`: research writes the artist's own MusicBrainz name in place of the credited one, and an alias of another name may converge at write time. |

**Examples.**

- Corey Taylor "Bother": Stone Sour's album. Van Morrison "Baby Please Don't Go": Them's single.
- Greg Lake "I Believe in Father Christmas": Greg Lake, not Emerson, Lake & Palmer.
- "All American Boy": Bill Parsons, the credited name, although Bobby Bare sang it. "Pras" may
  converge to "Pras Michel", which shares a word with it; "Bill Parsons" stays.

<details>
<summary>How these rules apply</summary>

- **Bands** (`album_choice_band_credit`). Research reads the singer's "member of band"
  relationships in MusicBrainz: one cached lookup, only when his recording is on another single
  act's album or single, or when he has no release of the song but compilations and live
  recordings. It then searches the band's recording of the song (at most two bands; the research
  cue is `singer's band recording lead`), counts the band's albums, singles and EPs as the
  singer's for the ranking, and credits the proposal to the band, marked `released by the singer's
  band; the band's release is the album v1`. That marker is moderate: the proposal always waits
  for Review.
- **Soloists** (`album_choice_solo_single_band_tag`). The fingerprint names a recording credited to
  one other act, or an opened recording of another act came out on its own single, EP or album
  before the band's releases of the song. One cached artist lookup (at most two a track) proves
  that the soloist is a member of the band in the tags. The soloist becomes the file's act, his
  proposals are marked `solo single of a member of the band in the tags; credited to the soloist
  v1` (moderate: Review), and the band's rank below them.
- **Credited names** (`album_choice_credited_name`). Research marks a credit whose identity's
  credited name shares no word with the identity's own name: `credited under the name the release
  uses, not the performer's own name v1`. At write time a MusicBrainz alias is a Library spelling
  only when it shares a word with the credit. Under `performer`: `credited to the performer's own
  name, not the name the release uses v1`. Read at write time and bound into the Full Auto preview
  when changed.

</details>

## Classical recordings and composer credits

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Classical artist | Classical: the performer or orchestra as released is the artist and album artist; the composer goes in the composer tag. | `credit_model_classical_artist` (`performer`) | `composer`: the artist stays the composer and the album artist follows it; the performer's recording still decides the album and date. `composer_performer`: the artist is "composer; performer" (Johann Strauss II; Wiener Philharmoniker) and the album artist follows it. |

Example: Schubert's "Du bist die Ruh" sung by Janet Baker: artist Janet Baker, composer Franz
Schubert. The performer comes from the credit model, which finds the performer of a file whose
artist tag names the composer; see
[Accuracy evidence](accuracy-evidence.md). With the default
`credit_model_composer_field` (`move_artist`) the composer is written to the composer field. Full
Auto leaves such proposals for Review unless `credit_model_full_auto` is `automatic`.

## Artist spelling

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Band's preferred spellings | The band's preferred spelling wins, library-wide, unless you picked another one in Artist names. | `artist_name_preferred_spellings` (`98 Degrees = 98°`) | Pairs: "variant = preferred" pairs separated by semicolons or new lines ("=>" also works), 1-200 characters each side, each variant once, at most 64 pairs. Empty: no preferred spelling; the name authority's own order decides. |
| Act billed shorter than Plex | An act that a release bills by a shorter name than its Plex artist keeps that billing. | `artist_name_release_billing` (`release_credit`) | `plex_name`: the Plex artist's name replaces the release's billing ("Harry Nilsson" for Nilsson Schmilsson). |
| Reviewer values | A reviewer's own album artist is written as given. | `manual_value_convergence` (`write_as_given`) | `record_substitution`: the value converges like any other; the Full Auto item and the Apply preview record `value_substituted` (the given and the written value and the rule), and the item asks for attention (`reviewer_values_not_written`). |
| — | An album artist converges only within one act. | `album_artist_convergence_scope` (`same_act`) | `album_title`: any album artist whose words contain the other's, on an album of the same title, counts. |
| Album artist convergence: spelling | One act's spelling on the album's copies follows the preferred-spelling order, not the majority. | `album_artist_convergence_spelling` (`owner_order`) | `library_majority`: the majority of the album's copies decides. |
| — | Approvals take the album title and album artist that most of the Library's copies of the album use. | `approved_album_spelling` (`library_majority`) | `as_researched`: the approval's own spelling. |

**Examples.**

- "98°", not "98 Degrees", unified library-wide.
- "Nilsson" on Nilsson Schmilsson, not Plex's "Harry Nilsson".
- A reviewer's "The Go-Go's" on Beauty and the Beat stays "The Go-Go's", although most of the
  album's copies say "Go-Go's".
- Brandy and Monica's "The Boy Is Mine" keeps "Brandy and Monica" on Never Say Never; Brandy's own
  spelling on the album's other copies does not replace it.
- MC Hammer's "Too Legit to Quit" is not written "hammer" because a few copies say so.
- "Bob Seeger" in a file name is written "Bob Seger", the one Library spelling it misses by a
  letter.

<details>
<summary>How the spelling rules apply</summary>

- **Preferred spellings** (`artist_name_preferred_spellings`). A listed variant joins the preferred
  spelling's identity, whose canonical spelling it is: ahead of your alphabet, Plex, MusicBrainz and
  the Library's majority, but after your own pick for the artist, while distinct MusicBrainz artists stay apart. The variant is planned as a spelling
  unification (kind `preferred_spelling`, class auto), so `library.artist_names.unify.*` writes it
  library-wide after its preview and confirmation, and approvals, Apply and Full Auto converge onto
  it. Bound into the Full Auto preview when changed. The preferred spelling wins over the billing
  rule. A preferred-spelling cycle or chain, one variant given two preferred spellings, and a
  preferred spelling naming the other's billing form are unresolvable and cannot be saved (see
  [Rule precedence](../album-choice-rules.md#rule-precedence)).
- **Release billing** (`artist_name_release_billing`). A billing form is the surname alone, always;
  a first name only with a credit naming it; never a joint credit. Approvals keep the billing, the
  contradictions and spelling-splits audits keep it (`release_billing_kept`, with `rule_conflict`),
  the Plex check counts no difference (`release_billing`), Plex sync verifies no container
  mismatch, and the artist repair calls the relation `billing`. Billing forms of one act count as
  synchronized in the Plex check, and Full Auto's related-act hold exempts a billing form. Write
  time; usual gates.
- **Reviewer values** (`manual_value_convergence`). A `manual-values` candidate's album artist
  skips the credit spelling, the plain name and the album convergence, whether or not the approval
  keeps the album; the look-alike repair every approval applies to its text stays. Without the
  rule, the album's Library spelling would replace the reviewer's value, and approving the values
  again with the album would not help while the album is unchanged.
- **Convergence within one act** (`album_artist_convergence_scope`,
  `album_artist_convergence_spelling`). An album artist on the album's other copies counts only
  when it names the same act: the same spelling key (case, "The", "&"/"and", typography), or a
  related name tied by the same release group (the applied copies of the decided release group) or
  the same MusicBrainz artist (the provider alias graph, the name authority's MusicBrainz id). A
  related name on an album of the same title is no evidence. One act's spelling follows the
  preferred-spelling order (`owner_order`): your own pick, the preferred spelling, the name in your
  alphabet, the release billing, the Plex name. When none of them names one of the act's spellings, the album artist
  stays as approved; the Library's majority decides nothing. The preview's `value_convergence`
  names the rule.
- **Album spelling** (`approved_album_spelling`). When an approval is recorded, its album title
  converges, so Apply writes exactly the approved values that the write transaction's durable
  authority checks; in the Apply manifest the album artist, which an approval does not record,
  converges too. The release group's copies that BeatNeat wrote decide, else the Library's copies
  of the album title key with a related album artist, by majority and without the written file.
  Ties, look-alikes and changes from Various Artists to an act never converge. Read at write time
  and bound into the Full Auto preview when changed.
- **File-name spellings** (no setting). A credit taken from a file name (a file-name fallback, or a
  candidate of no release credit whose artist is the file name's) is written in the one Library or
  Plex spelling it misses by a letter (the file's own tags included), at approval on every route.
  An en or em dash in a credit becomes the Library's hyphen unless the Library spells that identity
  with it (source `dash`).

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Ranking safeguards: flagged releases and other acts' recordings](ranking-safeguards.md) · Next: [Dates](dates.md)
