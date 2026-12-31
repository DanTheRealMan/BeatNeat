# Approved copies, twins and contradictions

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Non-music content](non-music-content.md) · Next: [Rule conflicts and precedence](rule-conflicts-and-precedence.md)

Approved copies of one recording should agree. Research uses approved copies and fingerprint twins
as evidence, and the contradictions audit lists approved copies that a later decision of the same
recording contradicts and proposes a confirmed rewrite. See [Approved copies, twins and
contradictions](../album-choice-rules/approved-copies-twins-and-contradictions.md#approved-copies-twins-and-contradictions) and
[byte-identical copies](tags-and-names-a-write-produces.md#written-twin).

| Situation | Default | Setting |
|---|---|---|
| An approved copy whose album, edition or album-artist spelling a later decision of the same recording (recording id or fingerprint) contradicts | Listed by `library.approved_contradictions.audit` and rewritten in a confirmed follow-up through `review.approve_values` and Apply | [`approved_copy_contradictions`](settings/albums-compilations.md#setting-approved-copy-contradictions) |
| The evidence the audit reads | `release_facts`: MusicBrainz's stored release facts, never the Library's majority (details below) | [`approved_contradictions_evidence`](settings/albums-compilations.md#setting-approved-contradictions-evidence) |
| When two approved copies are one recording | `aligned_pair`: each proposal needs a direct aligned fingerprint match with its deciding copy (no chain through a third copy, no merged recording id alone); a clearly different copy is no item (`different_recordings`), a doubtful one is listed for review (`recording_unconfirmed`) | [`approved_contradictions_identity`](settings/albums-compilations.md#setting-approved-contradictions-identity) |
| The audit's spellings | Artist spellings follow your own pick, the preferred spellings, the name in your alphabet, the artist-name authority, then the plain album artist; album titles the release's own title (the majority only breaks ties); a case-only difference never outranks an authoritative title; spelling-only items never ride along with an album change; each item names its `spelling_basis` | [`approved_contradictions_spelling`](settings/albums-compilations.md#setting-approved-contradictions-spelling) |
| A Various Artists copy | Decides only as a proven original: research's VA-original mark, or dated no later than every dated copy on the act's own album or single | [`approved_contradictions_va_authority`](settings/albums-compilations.md#setting-approved-contradictions-va-authority) |
| An approved copy inside a complete album rip (5+ files, half the folder) | Left intact: the audit lists it for review (`album_rip`), never proposed | [`approved_copy_album_rips`](settings/albums-compilations.md#setting-approved-copy-album-rips) |
| An approved copy 4-6 s longer than its twin with no fingerprint match (a radio or tape rip) | Writeable: a lead-in, lead-out and tape-speed tolerant segmented alignment confirms it (`tape_rip_fingerprint`), else the song's only recording pairs it by its length (`tape_rip_length`) | [`approved_longer_copy_no_fingerprint`](settings/albums-compilations.md#setting-approved-longer-copy-no-fingerprint) |
| Approved regional twins (*Moving Waves* / *Focus II*; *Club Classics Vol. One* / *Keep On Movin'*) | Differing editions (two release groups, two tracklists, or not known to be one) are both kept; one edition under two titles follows the original edition | [`approved_regional_twins`](settings/albums-compilations.md#setting-approved-regional-twins) |
| Approved fingerprint twins of the track | Research proposes their decision under the audit's authority (no compilation decides, the first artist album wins); it leads when research agrees, else it is offered for Review; twins that disagree are reported (`twin_conflict`) | [`album_choice_twin_decision_lead`](settings/albums-compilations.md#setting-album-choice-twin-decision-lead) |
| A twin's precise date | Fills a year-only lead of the same release | [`album_choice_twin_precise_date`](settings/albums-compilations.md#setting-album-choice-twin-precise-date) |

**How the audit reads the evidence** (`release_facts`). It reads MusicBrainz's stored release facts
of the copy's own applied release, else of another applied candidate of the same album:

- Roles come from the release group's types and credit and from whether the recording is on the
  original edition. Each copy's album has a role (`compilation`, `va_original`, `single`,
  `artist_album`). Examples: *Maximum Joy* is a compilation, *Saturday Night Fever* with Yvonne
  Elliman a Various Artists soundtrack, *Let's Stay Together* an album, and *McCartney II*'s and
  Aaliyah's later tracks `bonus_edition`.
- Albums are keyed by release group and ordered by its first plausible date (promotional and
  placeholder dates set aside: *1984* by Van Halen is not 1983).
- Dates are never cut to a year (the fuller-date rule), and album titles follow the printed
  original edition (the original-edition title rule). The Library's majority never decides
  (`library_majority_tie_break` no longer exists).
- Without these rules the audit would propose raw Library majorities (The Go-Go's to "Go-Go's",
  "Beauty and the Beat" to "Beauty And The Beat", "Billy Vaughn" to "Billy Vaughn and His
  Orchestra") and move artist-album copies onto Various Artists compilations ("Relax" onto
  "Maximum Joy").

Fixed rules of approved copies:

- Files that are gone are no approved copies or twins.
- Approved copies are found past the first 200 rows of a length window.
- Placeholder albums (`[Standalone Recordings]`, empty) and dates (1970-01-01) of approved copies
  are missing values, listed by `library.approved_placeholders.audit`.
- A written twin with the track artist as a Various Artists original's album artist waits for
  Review (`va_album_track_artist`).

## Album roles in the contradictions audit

The contradictions audit never proposes moving an artist-album copy onto a later Various Artists
hits compilation. Each copy's album has a role (`compilation`, `va_original`, `single`,
`artist_album`):

- A compilation never decides.
- The first artist album wins. A single or a Various Artists original wins only as the album-choice
  settings say (`album_choice_single_later_album`, `album_choice_single_much_later_album`,
  `album_choice_album_before_single`, `album_choice_va_original_later_album`).
- An artist-album copy is never proposed onto a compilation. Examples: Rufus is not moved onto
  *Pure Funk*, \*NSYNC not onto *Hit Explosion '97 Volume 2*, The Cars not onto
  *Classic Rock: 1978-1979*.
- What the rules cannot order is `needs_review`, with both candidates.
- An edition takes the earliest year under the default date rules.
- Spellings follow
  [`approved_contradictions_spelling`](settings/albums-compilations.md#setting-approved-contradictions-spelling): by default the
  artist-name authority for artists and album artists and the release's own title for albums;
  `library_majority` takes the Library's majority.

<a id="joint-credit-album-artist"></a>
## A joint credit against one act

The contradictions audit calls two album artists a spelling difference when one's words are all
within the other's. Since 0.8.37 a joint credit against one of its acts ("Diana Ross & The
Supremes and The Temptations" against "The Temptations") is another album artist (`album_artist`):
a joint album's album artist is the joint credit.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Non-music content](non-music-content.md) · Next: [Rule conflicts and precedence](rule-conflicts-and-precedence.md)
