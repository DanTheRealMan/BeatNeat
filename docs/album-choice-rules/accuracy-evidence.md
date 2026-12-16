<a id="the-accuracy-evidence-of-0779"></a>
# Accuracy evidence: Discogs proof and the credit model

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [The accuracy engine](the-accuracy-engine.md)

Two kinds of evidence help where MusicBrainz is thin: Discogs release data as proof of a pre-1965
single, LP or 78 that MusicBrainz lacks, and a performer/composer credit model for files whose
artist tag names the song's composer (Disney and cast recordings, classical recordings). Both are
Review-only by default: Full Auto writes neither unless a setting allows it. Research runs the
accuracy engine first, then the credit model and the Discogs proof, so the proof compares Discogs
with MusicBrainz's earliest release of the file's own version.

| Rule | Setting (default) | Alternatives | Read by |
|---|---|---|---|
| — | `discogs_release_proof` (`propose`) | `corroborate_only`: no Discogs proposal is made; a MusicBrainz proposal of the same release (title and year) gains Discogs' evidence. `off`: Discogs release data are not read (the catalog-only album fallback stays). | research |
| — | `discogs_release_proof_last_year` (`1964`, 1900-2100) | A later year also lets Discogs prove singles of the late 1960s and after; an earlier one limits the proof to the oldest records. | research |
| — | `discogs_release_proof_78s_any_year` (on) | Off: a 78 counts only up to the last year, like any other release. | research |
| — | `discogs_release_proof_full_auto` (`review_only`) | `automatic`: Full Auto writes a Discogs single whose proof is complete, through the single-only rules. | Full Auto preview |
| — | `discogs_release_proof_requests` (`2`, 0-6) | `0`: only cached Discogs data are read, so no proof is complete without a cached main release. 1-6: at most this many lookups per track; 2 read one single in full, 4 also its LP. | research |
| — | `discogs_release_proof_length_tolerance_seconds` (`3`, 1-15) | 1-2: strict. 3-15: looser; older tracklists round lengths and transfers run a little long. | research |
| — | `discogs_release_proof_albums` (`after_single`) | `any_tracklist`: the earliest LP whose tracklist lists the song is proposed also without a proven single and before one, with the single beside it when there is one. `singles_only`: no LP is proposed; the single is the proof. | research |
| — | `discogs_release_proof_alternatives` (`3`, 1-5) | `1`: only the chosen release is offered. 2-5: up to this many Discogs proposals, the chosen one first. | research |
| — | `discogs_release_proof_cover` (`discogs_images`) | `off`: only the usual discovery offers covers. | artwork discovery |
| Promotional releases | `album_choice_promo_release` (`commercial_only`) | `any_official`: a Discogs promotional pressing counts like any release, as proof or as an earlier release of the song. | research (the Discogs proof) |
| — | `credit_model_composer_artist` (`propose_performer`) | `report_only`: no performer is proposed; a proposal that credits the composer while the fingerprint names other performers is held for Review. `off`: the tag artist is taken as the performer, and research searches that name's recordings. | research |
| Classical artist | `credit_model_classical_artist` (`performer`) | `composer`, `composer_performer`: see [Classical recordings](credits.md#classical-recordings-and-composer-credits). | research |
| — | `credit_model_composer_field` (`move_artist`) | `keep_current`: the composer field stays as the file has it; an empty one keeps the composer a catalog gave research, if any. | research |
| — | `credit_model_full_auto` (`review_only`) | `automatic`: Full Auto writes the performer as artist and the composer field, keeping the file's album, date, genre, producer and publisher. | Full Auto preview |
| — | `credit_model_work_lookups` (`cached_only`) | `fetch`: at most two lookups per track, at MusicBrainz's one request per second, for recordings of the song the fingerprint names. `off`: only the composer tag, the classical composers and the extra names count. | research |
| — | `credit_model_length_tolerance_seconds` (`3`, 1-15) | 1-2: strict; only near-identical lengths name the performer. 3-15: looser; tolerates rounding and different masterings, but more performers compete. | research |
| — | `credit_model_composer_names` (empty) | Comma-separated names (at most 64, each 1-80 characters and named once), read like the built-in classical composers. | research |

**Examples.**

- A 1950s single that MusicBrainz lacks, but that Discogs lists with its label, catalog number,
  date and sides, is proposed as "A side / B side" with its date, for Review.
- A Snow White song whose artist tag is "Frank Churchill & Larry Morey": the fingerprint's
  recording names the performer, who becomes the artist; the tagged composers join the composer
  field.
- Bruce Springsteen "Santa Claus Is Comin' to Town": the 1980 promotional pressing is no first
  release.

<details>
<summary>How the Discogs proof works</summary>

Deep Research asks Discogs' master search for the act's releases of the song when the Discogs
catalog is on (`discogs_search_enabled`, with its token). The proof reads those masters' facts and
their main releases: the master's year, tracklist, sides and lengths; the release's formats, labels,
catalog numbers, date and images. Both are cached for a year (`master-facts:v1:<id>`,
`release-facts:v1:<id>`), and the master tracklists (`master-tracklist:v1:<id>`) are read too. The
token is only ever sent as Discogs' Authorization header and is never logged or stored with the
evidence.

1. **Entries.** Each Discogs master credited to the file's act (or to the performer the credit
   model chose) that names the song is an entry: from cached facts for every master, and with the
   details within `discogs_release_proof_requests` lookups (by default the earliest single's master
   and its main release). Each entry is classified as a single (a 78 included), an EP or an album
   by its tracklist, title and formats, and flagged when it is:
   - an Unofficial Release;
   - a reissue (the main release's format says so);
   - an EP;
   - an undated master;
   - a compilation;
   - a promotional pressing (its main release's formats say "Promo");
   - a side at another length (more than 15 s or a tenth of the file's length away: another
     recording);
   - or a tracklist that does not list the song.

   A flagged entry is no proof. A side beyond `discogs_release_proof_length_tolerance_seconds` but
   not that far is still proposed, without the length agreement a complete proof needs.
2. **The proof.** The earliest dated single naming the song, its A side first, is the proof.
   - An LP of the act whose tracklist lists the song takes the single's place when it came within
     the singles window after it (`album_choice_much_later_album_years`, the singles rule).
   - An LP dated before every single means Discogs cannot order the releases: no proof, unless
     `discogs_release_proof_albums` is `any_tracklist`.
   - Any release naming the song dated more than a year before the single (an EP, an LP, a single
     at another length) means the single is a later pressing: no proof.
   - Only years up to `discogs_release_proof_last_year` count; a 78 (format Shellac) counts
     whatever its year.
   - A promotional pressing is no proof and dates the song no earlier; the first commercial release
     is the proof, marked `a promotional release does not count as the first release v1` when a
     promotional pressing came first. MusicBrainz's Promotion status never counts as a first
     release either.
   - An LP that Discogs describes as a compilation, or one on a budget reissue label, is a
     repackage (see [Singles](singles-and-their-later-albums.md)).
3. **Proposals.** When no MusicBrainz proposal is a release of the song as early, the Discogs
   release leads Review: provider `discogs-release-proof`, release id `discogs-release-<id>` or
   `discogs-master-<id>`, album "A side / B side" for a single, its date and catalog number in the
   edition, release confidence 0.45; research's other proposals rank below it. Other singles of the
   same first year (another B side, another country) and the single beside its LP are offered with
   it, up to `discogs_release_proof_alternatives`. A single titled like one of the act's albums is
   `<title> (single)`, and the album artist is the primary performer (`featured_artist_policy`).
   When MusicBrainz has the release as early, or the act's later album inside the singles window,
   the MusicBrainz proposal only gains the Discogs evidence: `Discogs release data corroborate this
   release v1`.
4. **The cover.** See [Covers](covers.md).

`discogs_release_proof` = `corroborate_only` keeps only step 3's corroboration; `off` ignores
Discogs release data.

**Full Auto.** A Discogs-only proposal declines with `discogs_release_proof_review_only` unless
`discogs_release_proof_full_auto` is `automatic` **and** research found the proof complete: the main
release's format is a 78 or a single, it has a label with a catalog number, a date, the song's side
and its length within the tolerance, it is the only single of its year, and no album carries the
song. A complete proof is then written like any single-only original: up to
`full_auto_single_only_automatic_last_year` (else `discogs_release_proof_single_year`), with the
file's title and act agreeing (else `discogs_release_proof_identity`), and under Full Auto's
compilation holds.

</details>

<details>
<summary>How the credit model works</summary>

The credit model reads the file's artist tag (TPE1) against its composer tag (TCOM), against
MusicBrainz's work relationships of the fingerprint's recordings (composer, lyricist, writer,
librettist; cached as `recording-work-credits:v1:<id>`, read from the cache only by default) and
against a list of 138 classical composers plus `credit_model_composer_names`.

1. **The cue.** Every name of the artist tag ("Frank Churchill & Larry Morey") is one of the file's
   composers, a composer that MusicBrainz's work relationships name, or a classical composer.
   Otherwise the artist tag names a performer and nothing changes.
2. **The performer.** In Deep Research's fingerprint leads, the fingerprint's recordings of the song
   (titles compared without a "Film: " prefix or a "(Film, Year)" suffix) within
   `credit_model_length_tolerance_seconds` of the file's length are read; generic credits
   ("[unknown]", Various Artists) are skipped.
   - A recording credited to the tagged artist keeps the tag: the composer performs it.
   - So does a fingerprint recording that the tags agree with, credited to the tagged artist at the
     file's length and released on the file's own album. A singer-songwriter whose composer tag
     names himself (Joey Deluxe's "Undercover" on Godzilla: The Album, whose fingerprint also named
     another act's take) keeps his credit and is not held as a composer credited as performer.
   - A tagged artist's recording on another album (a score album, a school cast, a later
     re-recording) proves nothing.
   - Of several performers, the one whose recording is closest to the file's length is chosen only
     when no other performer's recording comes within 2 seconds of it; otherwise the fingerprint
     cannot tell.
3. **The proposal.** The performer's recording is researched as a lead, and its proposals take the
   performer as the artist (`featured_artist_policy` applies), marked `artist tag names the
   composer; the fingerprint's recording names the performer v1`, which holds them while the model
   is Review-only. The tagged composer joins the composer field (`credit_model_composer_field`). A
   classical recording's artist follows `credit_model_classical_artist`, marked `classical recording
   credited by the classical-artist convention v1`. Recordings that MusicBrainz credits to the
   composer and the fingerprint does not name are dropped before the album choice.
4. **A composer as performer.** A proposal that still credits the composer while the fingerprint
   names other performers (or credits a classical composer while the convention writes the
   performer) is marked `proposal credits the song's composer as its performer v1` and always waits
   for Review.

The album choice itself is unchanged: the cast-album rule (a stage cast album stays Various
Artists), the several-names rule and the film-composer rule decide the album artist of the release
research ranks first, now for the performer's recording. `credit_model_composer_artist` =
`report_only` only holds proposals that credit the composer; `off` keeps the credits as they are.

**Full Auto.** For a Discogs-only or credit-model proposal, Full Auto's evidence route runs before
its usual routes, in both the Review-queue path and the evidence path. A credit-model proposal
declines with `credit_model_review_only` unless `credit_model_full_auto` is `automatic`; then the
performer and the composer field are written with the album, date, genre, producer and publisher
kept (the album choice stays Review's), and the title is kept when it is in doubt. A composer
credited as performer always declines (`credit_model_composer_as_performer`). Each of these Full
Auto reasons has the outcome `manual_release_review`, and a Review-only proposal carries the
sentence "Human Review is mandatory; nothing is auto-applied." `discogs_release_proof_full_auto`
and `credit_model_full_auto` are bound into the Full Auto preview only when they are not
`review_only`.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [The accuracy engine](the-accuracy-engine.md)
