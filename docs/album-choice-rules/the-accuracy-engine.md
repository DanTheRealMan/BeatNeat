<a id="the-accuracy-engine-of-0779-part-a"></a>
# The accuracy engine

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [MPEG Layer II files](mpeg-layer-ii-files.md) · Next: [Accuracy evidence: Discogs proof and the credit model](accuracy-evidence.md)

Research opens at most eight of a song's MusicBrainz recordings and often stops after one. The
accuracy engine reads the song's other recordings, keeps the file's own version, ranks them with
research's own rules and decides whether an earlier or cleaner release should lead. It runs once
per track, after research ranked its proposals and before the credit model and the Discogs proof.

| Setting (default) | Decides | Alternatives |
|---|---|---|
| `album_choice_earliest_release` (`earliest_qualifying`) | Whether the earliest qualifying release of the file's version leads (the *added* and *earlier* cases below). | `research_order`: research's order stands and no release is added; the engine still routes flagged proposals and other versions. |
| `album_choice_earliest_release_lookups` (`4`, 0-12) | How many MusicBrainz recordings the engine may request per track beyond research's; cached ones are free. | `0`: the cache only; recordings the cache lacks stay unread. 1-3: fewer requests and shorter research. 5-12: more of the song's recordings are read; each request adds about a second of research. |
| `album_choice_earliest_release_lead` (`review`) | Whether a release the engine moved up waits for Review or meets Full Auto's usual proof. | `normal_gates`: the release carries an informational mark, and Full Auto's release proof, identity and album rules decide it as they decide research's own proposals. |
| `album_choice_negative_marker_routing` (`earliest_clean`) | Whether a flagged proposal can lead Review while a cleaner release is known. | `including_date_marks`: a proposal whose only mark is a date the catalogs reduce to its year or contradict is routed too. `flagged_only`: only the flagged-release order of research's own proposals applies; the engine routes no flagged proposal. |
| `album_choice_version_identity` (`own_recording`) | Whether the file's own recording decides its version. | `research_order`: every recording of the song by the act counts as the file's; another version is only caught by the older live, remix and remake checks. |
| `album_choice_version_tolerance_seconds` (`12`, 1-60) | The length difference within which another recording is the same performance; the floor of research's material length tolerance. | 1-8: stricter; recordings a few seconds apart are other versions. 13-60: looser; more recordings count as the file's own performance and lend it their releases. |
| `album_choice_fingerprint_identity` (`over_file_name`) | Whether the fingerprint and tags overrule a conflicting file name. | `file_name_vetoes`: a recording whose title or act the file name contradicts is not proposed, and the track often gets no proposal. |

**Example.** Etta James recorded "The Wallflower" in 1955. A file of the copy on the Back to the
Future soundtrack, which MusicBrainz files as another recording, joins the 1955 original's version
group, because every one of the file's own recordings was first released on a compilation or a
soundtrack.

<details>
<summary>What the engine does, step by step</summary>

1. **It reads the song's other recordings.** Besides research's recordings it reads the recordings
   the file's AcoustID fingerprint names (its stored matches, best score first, at most 12) and the
   search hits that name the file's song and act without a length conflict. A recording the
   provider cache holds costs nothing and is always read. At most
   `album_choice_earliest_release_lookups` recordings are requested from MusicBrainz, and only
   while research's first proposal is missing, carries a release flag or a routing marker, or is
   not a recording the fingerprint names.
2. **It keeps the file's own version.** The file's own recordings are those its fingerprint names
   (score 0.5 or more) whose length does not materially conflict with the file. The version group
   adds the other recordings of the song by the act that are the same version:
   - the same version kind, by their titles' delimited qualifiers, MusicBrainz's release types
     (only Live albums: a live take; only Remix or DJ-mix albums: a remix) and disambiguation
     (live, remix or extended mix, re-recording, demo or alternate take, acoustic or unplugged,
     instrumental or karaoke, another language; an edit, single, radio, mono, stereo or remastered
     version is the studio take);
   - a length within `album_choice_version_tolerance_seconds` of the file;
   - not first released 5 or more years apart from the own recordings, unless it is the same take
     (a length within 2 s of one of them: a copy MusicBrainz files as another recording) or, when
     every own recording was first released on a compilation or soundtrack, an earlier recording:
     the original those copies reissue.

   Under `album_choice_edit_album` = `parent_album` a longer studio recording stays in the group,
   because an edit takes its parent album. Catalog tracks of another length, and albums that only
   another version's recording is on, are dropped from the catalog answers the engine ranks with.
3. **It ranks the group with research's own rules.** The group's releases are ranked by the same
   ranking and release positions as research's, every album-choice and release rule included, so
   "earliest qualifying" means what the rules mean: the earliest artist album, else the song's
   single, else its original soundtrack or compilation, with every rule's exception.
4. **It decides which release leads.** Only a MusicBrainz release of the group's recordings that is
   visible in Review can lead; a catalog's album bridged to a recording without its release cannot.
   - *Added*: research had no proposal, so the group's leader becomes the proposal. A compilation
     other than the file's own album, or of another year, is not proposed this way.
   - *Routed*: research's first proposal carries a release flag or a routing marker that the
     group's leader does not. Severity, highest first: the severe release flags, the mild release
     flags, the routing markers below, a reduced or conflicting date.
   - *Other version*: research's first proposal is a recording of another version than the file's
     own (outside the group: another kind, length or performance).
   - *Earlier*: both are clean (a reduced date at most), and the group's leader is dated earlier at
     the precision both share, is by the same act, and is not a release the rules rank below
     research's. A single, or a soundtrack or compilation debut, never replaces an artist album
     that way, because the rules give a later album the song.
   - Otherwise research's order stands (*confirmed* when both name the same release).
   - A hits, budget, reissue or series compilation (titled as one, a numbered series volume such as
     "Hits 5", or of MusicBrainz's Compilation type) never replaces research's artist album or
     single in any of these cases, is *added* only for a file whose own album it is, and follows
     every other release below a release the engine moved up.

   The release that moves up carries evidence naming the recordings the engine read and research's
   previous first proposal; research's proposals follow it with less confidence, another version
   marked as such.
5. **The fingerprint and tags against a file name** (`album_choice_fingerprint_identity`). When the
   file name names another song or act than the tags, while the fingerprint names a recording the
   tags agree with, the engine ranks that recording under the tags' identity (as if the file name
   were built from the tags; the source is never read or renamed) and marks the proposal
   `identity from the fingerprint and tags over a conflicting file name v1`, which waits for Review
   (Full Auto never approves it). Without such a recording the file name decides. The related check
   of embedded tagger ids against the file name (`research_embedded_identity_conflict`) is under
   [Identity](identity.md).

**With the credit model and the Discogs proof.** A file whose performer the credit model chose (its
artist tag names the song's composer and the fingerprint names one other performer) is left to the
credit model: the engine does not run for it, since its tags name the composer rather than the
recording's act. A singer-songwriter whose composer tag repeats the artist keeps the engine, also
when the fingerprint names several other acts; the credit model then only holds proposals that
credit the composer. The engine gives the Discogs proof the year the file's own recording was first
released: under `album_choice_version_identity` = `own_recording` a Discogs release 5 or more years
earlier is another performance and proves nothing, unless MusicBrainz knows the recording only from
compilations or soundtracks.

**Routing markers** (severity 2): `proposed album postdates the file's own release`, `single
collected on a much later album`, `song may have debuted on the file's own compilation`, `edit not
released in the album's era`, `catalog album predates the recording's studio albums`,
`original-album reference duration differs`, `file comes from a live album; proposal is a studio
release`, `file comes from a remix album and outlasts the proposal`, and the other-version marker.
The release flags of the [ranking
safeguards](ranking-safeguards.md) rank above them:
catalog-only, bonus track, undated or reissue edition and an earlier compilation debut are the
mild flags; remake, materially later album, hits collection, album before the single, mislinked
tracklist, later bonus, earlier album, album part and another act's recording the severe ones.

**Why a reduced date does not route by default.** Reviewers accept proposals whose date the
catalogs reduced to the year about as often as proposals without any mark, while the routing
markers mark proposals they rarely accept. With offline evidence nearly every proposal carries the
date mark, so routing on it would move correct albums. `including_date_marks` routes on it too.

**Full Auto and the engine.**

- Full Auto holds every approval of a proposal that carries one of the engine's moderate markers
  (`accuracy_engine_review`, with the `marker`), whatever route would approve it. The identity route
  would keep the album but write the rest, and an engine-added compilation proposal would otherwise
  write its act as album artist. Review, `review.approve` and `review.approve_values` are never
  refused.
- The engine's four moderate markers block every release proof and the catalog route.
- Under `album_choice_earliest_release_lead` = `normal_gates` the moved-up release carries only the
  informational mark `moved up as the song's earliest qualifying release v1`, and Full Auto's usual
  gates decide it; another version and the fingerprint identity stay Review.
- The engine adds no Full Auto setting, and the preview's confirmation IDs do not depend on it.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [MPEG Layer II files](mpeg-layer-ii-files.md) · Next: [Accuracy evidence: Discogs proof and the credit model](accuracy-evidence.md)
