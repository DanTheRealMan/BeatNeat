# Approved copies, twins and contradictions

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Non-music content](non-music-content.md) · Next: [MPEG Layer II files](mpeg-layer-ii-files.md)

An approved copy is a file whose metadata a reviewer approved or BeatNeat wrote from an
approval: applied proposals and "Verified correct as is" copies. Research uses approved copies as
evidence; the contradictions audit rewrites the older copies that a later decision shows wrong.

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Approved copies a later decision contradicts | Approved copies that a later decision contradicts are rewritten in a follow-up. | `approved_copy_contradictions` (`rewrite_follow_up`) | `report_only`: the audit and the preview list the contradictions; the execute refuses. |
| Approved copies in album rips | An approved copy inside a complete album rip stays intact. | `approved_copy_album_rips` (`leave_intact`) | `rewrite`: the item keeps its proposal, marked `album_rip`. |
| Longer tape rips | An approved copy 4-6 s longer than its twin, with no fingerprint match, is a radio or tape rip and writeable. | `approved_longer_copy_no_fingerprint` (`writeable`) | `hold`: the copy is listed for review without a proposal (`longer_copy_unconfirmed`). |
| Approved regional twins | Approved regional twins: differing editions are both kept; one edition under two titles follows the original edition. | `approved_regional_twins` (`differing_editions_kept`) | `keep_written`: every approved twin keeps its written title. `original_edition`: every approved twin is proposed onto the original edition. |
| — | The contradictions audit reads MusicBrainz's stored release facts, never the Library's majority. | `approved_contradictions_evidence` (`release_facts`) | `tags`: roles and dates from the tags, and titles from the release titles with the Library's majority as tie-break. |
| Contradiction audit recordings | Two approved copies are one recording only by a direct aligned fingerprint match. | `approved_contradictions_identity` (`aligned_pair`) | `linked`: copies linked by a shared recording id or by a chain of fingerprint matches count as one recording. |
| Approved copy on a VA compilation | An approved copy on a Various Artists compilation proves no original: research the artist's original and reopen the copy. | `album_choice_va_library_copy_evidence` (`research_artist_original`) | `keep_with_copy`: the copy settles like any approved copy; research's proposal of the same compilation, when it leads, is marked as settled by the copy. |
| Classical excerpt on a VA copy | A classical excerpt kept only by an approved copy on a Various Artists set: hold until the original recording is matched. | `album_choice_classical_va_copy` (`hold_until_original`) | `keep_with_copy`: the Various Artists set the approved copy sits on. |
| — | Research leads inherit approved fingerprint twins' decisions. | `album_choice_twin_decision_lead` (`lead_when_consistent`) | `offer_only`: the decision is always offered second for Review; research's lead stays first. `off`: research proposes nothing from twins (the library fingerprint check still compares unresolved rows). |
| Duplicate quality: remasters | Duplicate quality ranks a remaster higher: it wins a measured tie, before the location. | `duplicate_copies_quality_remaster` (`after_measured`) | `off`: a remaster is no evidence, and a remaster label keeps copies apart. |

**Examples.**

- A song approved under a hits collection is rewritten to its original album in a follow-up, once
  a later decision shows the hits collection wrong.
- Sammy Hagar "Heavy Metal" inside a complete rip of the Heavy Metal soundtrack is listed for
  review, not rewritten.
- Procol Harum "A Whiter Shade of Pale" taped from the radio, 5 s longer than its twin, is proposed
  onto the LP.
- Soul II Soul's Club Classics Vol. One and Keep On Movin' are both kept; Focus II follows Moving
  Waves.
- Frankie Goes to Hollywood "Relax": a copy on Maximum Joy (typed Compilation) does not decide.
- Crosby, Stills, Nash & Young "Woodstock": the 9:02 live take is never proposed onto Déjà Vu
  through a compilation copy.
- A dance single kept on a Various Artists compilation only because its approved twin sits there is
  researched for the artist's original, and the copy is flagged to reopen.
- The Hallelujah Chorus on a Various Artists sampler is held until its original recording is
  matched.
- Approved twins written to One Good Reason (1987-11-01): research's lead of that album is marked
  and dated precisely.
- "Dreams" from Rumours and from Rumours (Remastered) at the same bit rate: the remaster is kept.

<details>
<summary>How the approved-copy rules apply</summary>

- **The contradictions audit** (`library.approved_contradictions.audit`, read-only). It groups
  approved copies of one song (title and primary act) and act that share the recording id or a
  matching stored fingerprint. The copy decided last is the decision; older copies whose album key,
  exact album, date year or album artist differ are listed with reasons and the proposed album,
  album artist and date. `library.approved_contradictions.rewrite.preview` binds the items to the
  files; `.rewrite.execute` records each as `review.approve_values` and writes it through
  `review.apply`, keeping the file name and folder. It is a confirmed operation, never Full Auto;
  its proposals go through `library.tranche.preview` like every follow-up rewrite.
- **Release facts** (`approved_contradictions_evidence`).
  - No spelling without an authoritative title: the release group's title (`release_group_title`)
    or the printed original edition's (`original_edition_title`) decides, never one release's title
    or the Library's majority.
  - A precise date is never cut to a bare year; promotional, digital-reissue and placeholder dates
    are set aside (`group_dates`) and the more precise uncontradicted date is kept.
  - Roles come from MusicBrainz's primary and secondary types and the original edition's
    tracklist, never from the tags: a compilation tagged with the act, a Various Artists soundtrack
    tagged with the act, a later edition's bonus track (`bonus_edition`), a single's date on an
    album copy.
- **Direct matches** (`approved_contradictions_identity`). Every pair needs a direct aligned
  fingerprint match with its deciding copy (or a tape rip): no chain through a third copy, and no
  merged MusicBrainz recording id alone (`different_recordings`, `recording_unconfirmed`).
- **Album rips** (`approved_copy_album_rips`). Five or more files and half the folder on one album
  make a rip. A copy inside one is listed for review (`album_rip`) with its proposal withdrawn.
- **Tape rips** (`approved_longer_copy_no_fingerprint`). A segmented bit error rate (80-item
  windows, offsets tolerant of lead-in, lead-out and tape speed, median 0.20 or less) confirms the
  copy (`tape_rip_fingerprint`); otherwise a lone longer copy of a song with only two recordings
  pairs by length (`tape_rip_length`).
- **Regional twins** (`approved_regional_twins`). Two release groups or two tracklists (or editions
  not known to be one) are kept (`regional_twins_kept`); one edition under another title follows
  the original edition's title.
- **Placeholders and gone files** (no setting). An approved copy's placeholder album
  (`[Standalone Recordings]`, `[non-album tracks]`, empty) or date (1970-01-01) is a missing value
  in matching and in the audit (a copy with an album decides over one without), never agreement;
  `library.approved_placeholders.audit` lists the copies that carry them. Gone files (status
  unavailable, missing or error) are no approved copies, no Library copies and no written twins.
- **Various Artists compilation copies** (`album_choice_va_library_copy_evidence`). The library
  fingerprint check settles no album from a copy on a Various Artists compilation. Research's answer
  stands (the artist's album or single), the identity is confirmed, and every proposal carries `an
  approved library copy on a Various Artists compilation proves no original; reopen it v1` with the
  evidence `va_library_copy_reopen` (`Reopen: <path>`), which the contradictions audit lists with
  the reason `reopen`. Usual gates.
- **Classical excerpts** (`album_choice_classical_va_copy`). A classical excerpt's Various Artists
  lead that stands on an approved copy is marked `classical excerpt kept only by an approved copy
  on a Various Artists set; hold until the original recording is matched v1`, an identity hold
  (`classical_va_copy`): Full Auto holds the whole track on every route. A byte-identical twin
  written on a Various Artists set is not carried (`classical_va_excerpt`).
- **Twin decisions** (`album_choice_twin_decision_lead`). Approved copies whose stored fingerprint
  matches the file's (aligned over `fingerprint_alignment_max_seconds`; gone files excluded)
  decide by the contradictions audit's authority: no compilation decides, the first artist album
  wins, and singles and Various Artists originals follow their settings.
  - Research's lead of the same release group (or album) is marked `the decision of approved
    fingerprint twins leads: no compilation decides, the first artist album wins v1`, with evidence
    `approved_twin_decision`.
  - When research's lead has no proven recording (no AcoustID match of the file names it), a
    proposal of the decision leads (provider `library-twin`: album, album artist, date, track and
    disc, release). A copy left on a placeholder album such as `[Standalone Recordings]` takes the
    twins' album this way.
  - Otherwise the decision is offered second: `the decision of approved fingerprint twins is
    offered beside research's own lead; Review decides v1` (moderate).
  - Twins the rules cannot order mark the lead `twin_conflict: approved fingerprint twins disagree
    or sit on a compilation; Review decides v1` (moderate); twins on compilations only are reported
    (`twin_conflict`) and lead nothing.
  - Under the library-fingerprint rule's `ignore`, twins decide nothing.
  - A `library-twin` proposal has no Full Auto route of its own: Review writes it. Research's own
    lead marked by a twin decision keeps the usual gates.
- **Remasters among duplicates** (`duplicate_copies_quality_remaster`). In
  `library.duplicates.audit` a remaster (a title naming a remaster) wins a tie after the measured
  factors and before the location; a removed copy names the remaster as the deciding criterion, and
  a remaster label keeps no copies apart. Duplicates are ranked by measured quality first, then the
  remaster, then the location priority and ties.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Non-music content](non-music-content.md) · Next: [MPEG Layer II files](mpeg-layer-ii-files.md)
