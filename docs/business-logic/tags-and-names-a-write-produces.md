# Tags and names a write produces

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Next: [Artwork and covers](artwork-and-covers.md)

A write changes only the fields it manages, and before the file is replaced it proves that
everything else in the tag survived. This subsection covers what a write sets (the release
identity, credits, the file's own spelling), what it keeps, how its file names are derived, the
audits that repair losses earlier writes caused, and how byte-identical copies and approvals reach
the file.

| Part of the file | What a write does | Details |
|---|---|---|
| Title, artist, album artist, album, track, disc, date, genre | Set to the approved values; the file's spelling is kept where research only drops its styling | [The file's own spelling](#the-files-own-spelling) |
| Composer, producer, publisher | Set only when the approved values carry another value than the file's; every other credit is kept | [Credits a write keeps](#credits-0751) |
| MusicBrainz identifiers | Written for the approved release, removed when the album changes without one, left alone otherwise | [Release identity](#release-identity-0750) |
| Front cover | Replaced only by a cover write; every other picture is kept | [Everything a write does not manage](#tag-preservation-0754) |
| Every other tag value | Kept exactly, in order; any other difference refuses the write | [Everything a write does not manage](#tag-preservation-0754) |
| File name | Standardized from `naming_template`; never replaces another file | [Standardized names another file holds](#standardized-names-another-file-holds) |

<a id="release-identity-0750"></a>

## MusicBrainz release identity of a write

Taggers such as MusicBrainz Picard store the release a file came from in the file: release,
release group, release track, album artist, release type, status, country, barcode, catalog number
and ASIN, plus the recording and the artists. Plex's agent, Picard and the duplicate-album rules
trust them, so a write that moves a track from a compilation to the artist's original album must
not leave the compilation's release in the file.

```mermaid
flowchart LR
    W["A write sets the album"] --> C{"Approved candidate carries a<br/>MusicBrainz release, and the<br/>written album is that release?"}
    C -->|"yes"| S["Write its release, release group,<br/>recording (+ artist, type, status,<br/>country when research knows them);<br/>drop the former release's edition ids"]
    C -->|"no"| A{"Album (title or album-artist<br/>identity) changes?"}
    A -->|"yes"| R["Remove the release-scoped ids;<br/>keep recording and AcoustID"]
    A -->|"no"| K["Leave the release ids alone"]
```

| Rule | Behaviour | Governed by |
|---|---|---|
| MusicBrainz release context | A researched MusicBrainz or Deep Research candidate, reviewer values with a release candidate, or a written twin of such a write, when the approval did not keep the current album. Its release, release group and recording are written; the artist ids when the written artist is the recording's credit; the album-artist id when the written album artist is the recording's only artist (or Various Artists); the release type, status and country of exactly that release. When the release changes, the release track, disc id, barcode, catalog number and ASIN and any companion research does not know are removed. | approval (album lock) |
| Album change without a release | Reviewer values without a release candidate, Apple, Deezer, Discogs, Wikidata or catalog candidates: every release-scoped identifier is removed. The recording id and AcoustID stay; artist ids stay while the artist credit is unchanged; album-artist ids while the album artist is, except a former compilation's Various Artists id. | — |
| Album unchanged | Identity-only writes (title, artist, composer; a Review lock or an approval that kept the album) leave the release identifiers alone; missing ones are filled in when the candidate names the release the file already carries. A recording id the candidate names replaces another. | approval (album lock) |
| Spelling is not a change | "Universal Mother" and "Universal mother" are one album; an artist-name unification (spelling only) and a lossless conversion change no identifier. | — |
| Part of the write | The managed identifiers are bound into the manifest (preview and confirmation show them), written in each format's own keys into the staged copy, verified there before promotion, and Undo restores the previous bytes with the old identifiers. | — |
| Repair of earlier writes | Writes made before these rules left the identifiers untouched. Library > More > Release IDs (`library.release_ids.audit`, `.repair.preview`, `.execute`, `.undo`) finds the written files whose identifiers disagree with the album that was written: write the chosen release (case a), remove a former release that research names as another album (case b), or list it as unverified when nothing names it (repaired only on request). The album and the album artist are read from the file, for the check, the plan and right before the write: a file another program gave another album since is left alone. Only the identifiers change, every file keeps its path, 1-256 files per confirmation, a failing file is isolated. | `include_unverified` argument |
| Plex afterwards | The duplicate-album rules read the identifiers on every audit, so groups the old release groups kept apart become mergeable; the repair lists them, and Duplicate Albums merges them on confirmation. A sync never merges albums an earlier sync created. | `check_plex_albums` argument |

<a id="credits-0751"></a>

## Credits a write keeps

Composer, producer and publisher are written only when the approved values carry them; the
approval routes carry the file's own value when research proposes none. Writes made by earlier
versions could replace the whole ID3 involved-people list when they set a producer (engineer, mix,
DJ-mix, arranger ... were lost) and collapse several producers into one value;
[the credits audit and repair](#credits-repair-0754) restores what they dropped.

| Rule | Behaviour | Where |
|---|---|---|
| Unchanged credit | A value equal to what the reader already reads leaves the field exactly as it is: several producers or composers, LABEL beside ORGANIZATION, the whole involved-people list | every writer (`audio/credit_values.credit_unchanged`) |
| Changed producer | Only the producer entries are replaced; every other role/person pair keeps its text and position, the new entries take the place of the first producer entry with the file's spelling of the role (else go to the end) | ID3 TIPL/IPLS (`replace_role_entries`) |
| Several producers | A value that is the readers' "; " join of distinct names is written as one entry per person (one PRODUCER value, MP4 freeform value, APEv2 value, `WM/Producer` attribute); any other value as one entry, so it reads back exactly | every writer (`credit_entries`) |
| ID3v2.3 involved people | An IPLS list is written back as IPLS (it would otherwise become a v2.4 TIPL frame on every rewrite, cover writes included); an IPLS frame beside TIPL is kept (Mutagen's translation drops it) | `id3_writer` |
| Verification | The staged copy must hold every involved-people pair the write does not manage, in order, and the musician credits (TMCL); with an unchanged producer the whole list. The managed value is compared as usual | `id3_writer._verify_involved_people` |
| Several values | A multi-valued ID3 TCOM/TPUB frame whose first value is the set value is kept with every value: an ID3v2.3 save keeps several values separate (earlier versions joined them with "/", so the frame was replaced by its first value) | `id3_writer._reader_value_unchanged` |

<a id="tag-preservation-0754"></a>

## Everything a write does not manage is preserved

A verification that compares only the managed fields cannot see a loss elsewhere in the tag (such
as a producer write that replaced the whole involved-people frame). So every writer compares,
before the staged copy can be promoted, every tag value it does **not** manage with the source
(`audio/tag_preservation.py`). This holds in every format and every write path: single and Bulk
Apply, Full Auto, the artist-name unification, the release-id and credits repairs, lossless
conversion's tag write, cover embeds and the truncated-frame repair.

> [!IMPORTANT]
> The check fails closed: any difference outside the write's managed fields and the documented
> normalizations refuses the write, and nothing is written.

| Rule | Behaviour | Where |
|---|---|---|
| What is compared | Every stored value: each ID3 frame (and each involved-people pair), each Vorbis comment and FLAC block (PICTURE, APPLICATION, SEEKTABLE, CUESHEET, an ID3 tag in front), each MP4 atom value (freeform `----` atoms, unparsed atoms, the `udta`/`meta` atoms beside `ilst`), each APEv2 item (binary ones too), each ASF attribute with its language and stream | `capture` |
| What a write manages | A metadata write: title, artist, album artist, album, track, disc, date, genre; composer, producer and publisher only when set to another value than the file's; the MusicBrainz fields of its plan; a repair's exact credits. A cover write: the front cover (picture type 3, and 0 where iTunes and older taggers store the cover) | `metadata_scope`, `cover_scope` |
| Required | Every other key keeps the same values in the same order (order between keys carries no meaning); a frame no reader can parse (a raw walk of the ID3v2 tag) must not disappear | `compare` |
| Frames no reader can parse | Mutagen drops a frame it cannot parse (an empty TOPE or TENC holding only its encoding byte, a WXXX without URL) when it loads a tag, so every save would drop it and the invariant would refuse every write of such a file. The writer hands each such frame back as an unknown frame, which a save of the same ID3 version writes verbatim (header flags included; a v2.4 tag holding one is saved as v2.4). A frame of a field the write manages (an empty title of a write that sets the title) is replaced. When it still cannot be kept, the refusal names the frame ("TOPE (ID3) (Original Artist/Performer: ...)") and says to remove it with a tag editor | `id3_writer.keep_unparsed_frames` |
| Normalizations | Text encoding (ID3v2.3 has no UTF-8); the ID3v2.4 to v2.3 save (frames keep their IDs); the chosen ID3v2.3 to v2.4 change with a new list of separate artists (the date, the original year, the involved people and joined MusicBrainz IDs take their v2.4 form); APIC "PNG"/"JPG" MIME names; the ID3v1 fields that mirror ID3v2 frames; padding, header flags, FLAC PADDING, MP4 `free` atoms and chunk offsets, APEv2 item order and read-only flag, the ASF object an attribute lives in; a vendor string of a created comment block; a malformed ID3 LINK frame; duplicates Mutagen merges when it reads a tag | documented in the module and in [data safety](../data-safety.md) |
| Refusal | Any other difference refuses the write (fail closed): nothing is written, the staged copy is removed, and the reason names each field (`detail.preservation` of the HTTP 409: field, change, value counts, previews) | `TagPreservationError` |
| Cover writes | Only front-cover pictures are replaced; every other picture (back cover, booklet, artist ...) is kept after the new front cover. MP4 covers carry no picture type, so `covr` is the cover | every cover writer |
| Several values | An ID3v2.3 save keeps several values of a frame as several values (null-separated, as Mutagen and TagLib read them); MusicBrainz identifiers keep their "/"-joined ID3v2.3 form | `id3_writer._save_rewritten_tags` |
| Stored frames | An ID3 rewrite keeps every frame as stored: v2.3 RVAD, TRDA, TSIZ, TORY and the unknown EQUA survive, a cover write keeps TYER/TDAT/TIME; the ID3v1 comment is written back | `id3_writer._load_tags_for_rewrite` |
| Several genres | A genre frame whose first genre is the managed genre is kept exactly with every genre it holds (earlier versions replaced it with the managed, first, genre alone, which the invariant allowed because the genre is managed). An approved genre change still replaces the genres | `id3_writer._reader_genre_unchanged` |
| The ID3v1 trailer | The rewrite and the capture read the ID3v2 tag without the trailer; the trailer is compared as its own items (present, comment). Otherwise Mutagen merges the trailer into the tag it loads as frames the tag lacks, and a save stores the trailer's comment as a real `COMM:ID3v1 Comment:eng` frame, unseen by a check that merges the same way ([comment frames](#comment-frames-0757)) | `load_v1=False` in `_load_tags_for_rewrite`, `tag_preservation._capture_id3` |
| Journal | Every Apply records the source's tags in its PREPARED event (`tag_before_state`: every value, credits and multi-valued keys first, pictures and values over 2,048 characters by SHA-256, at most 16 KB), so a loss stays recoverable without a retained backup. A document does not record how it was read; documents journaled by earlier versions merged the ID3v1 trailer's fields in as ID3v2 frames the tag lacked | [`journal_tag_before_state`](settings/safety.md#setting-journal-tag-before-state) (default on) |
| Exact removals | A write may remove exactly the items its plan names, each with its exact value (`WriteScope.removals`); only the comment-frame repair does, and only the `COMM:ID3v1 Comment:eng` frame it proved copied. Another value, a frame left behind or any other change is still a difference | `tag_preservation.metadata_scope`, `compare` |

## Tag frames a write keeps, and a reviewer's track numbers

- **Empty text frames.** A text frame that holds only its encoding byte and a UTF-16 byte-order mark
  (TCOP or TCOM, for example) reads as empty text, and Mutagen's save skips every text frame whose
  text is empty, so the write would refuse ("would change tag data this metadata write does not
  manage"). Such frames are written back byte for byte (`id3_writer.keep_empty_text_frames`), like
  the frames Mutagen cannot read; a frame of a field the write manages (an empty TRCK) is replaced
  as usual.
- **A reviewer's track and disc numbers.** The numbers a reviewer gives `review.approve_values`
  (each pair given) are written with or without an album change; a pair left out keeps the file's,
  or is cleared with an album change under
  [`album_change_track_numbers`](settings/albums.md#setting-album-change-track-numbers) = `release_or_clear` (default;
  `release_or_keep`). The desktop's Apply writes them too. `keep` still refuses explicit numbers.

<a id="stale-frames-rewrite-0796"></a>

## Compilation frames and the stale-frames rewrite

An album write sets the original-date frames to the album date and clears the compilation flag and a
Various Artists album-artist sort, except on a Various Artists original (the compilation-frames
rule, [`album_write_original_frames`](settings/albums-compilations.md#setting-album-write-original-frames)). It does so only on a
write that sets the album, so files written before the rule, or by another tool, can keep stale
frames. `library.stale_frames.audit` finds them and `library.stale_frames.rewrite` rewrites them.

- **What the rewrite changes.** Only those frames: each file still stale, its own values approved
  with its name locked, the Apply preview refused on any other change, the backup kept for Undo, the
  frames read back.
- **Thousands of files.** A tranche runs the rows `decision: frames_only` (batches, pilot gate,
  outage pause, receipts and the Plex step with the regroup).
- **Counted as a write.** Full Auto and the Apply preview count stale frames as a write.
- **A write without a date.** The audit calls a set compilation flag and a "Various Artists"
  album-artist sort stale even without a date. Under
  [`album_frames_without_date`](settings/albums-compilations.md#setting-album-frames-without-date) = `clear_compilation_frames`
  (default) such a write (Apply, Full Auto, a tranche, the rewrite) clears the compilation flag
  (TCMP, `cpil`, COMPILATION) and the Various Artists sort as a dated write does, and leaves the
  original-date frames byte for byte (there is no date to give them); neither needs a date. `skip`
  makes no album-frame plan without a date, and the rewrite skips such a file with
  `no_album_frame_plan`.
- **The Plex splits that remain.** They are listed with their `plex.album_duplicates.consolidate`
  call, and consolidated automatically only under
  [`stale_frames_rewrite_consolidate`](settings/plex.md#setting-stale-frames-rewrite-consolidate) = `after_verify`
  (default, the most efficient choice): after the rewrite's Plex refresh and the check, same-folder
  splits of one artist and title are consolidated, the folder's own containers only. A container of
  the same album in another folder waits for the duplicates pass. `confirm` names the consolidate
  preview in the rewrite's receipt (its group ids, scope `same_folder`), and nothing is merged until
  it is confirmed.
- **M4A and WMA.** M4A files (whose `cpil` Mutagen reads as a bool) and WMA files
  (`WM/OriginalReleaseYear`, `WM/OriginalReleaseTime`, `WM/IsCompilation`,
  `WM/AlbumArtistSortOrder`) are read, audited and written too; a format without such frames is
  `unsupported_format`.
- **Selecting files by path.** `library.stale_frames.audit`, `library.stale_frames.rewrite.preview`
  and `library.track_totals.audit` match a `paths` selection as the inventory spells it (absolute,
  normalized, a UNC spelling under a mapped drive turned into the drive's), never through a resolved
  path: on Windows a mapped drive's path resolves to its UNC path, which matches no Library path, so
  a selection by `paths` would find nothing while `limit` / `offset` pages work.

<a id="derived-names-and-failure-detail-0760"></a>

## Derived names and failure detail

A write derives several hidden file names from the file's own name (its staged copy, rollback and
Undo copies), and each must be valid on the file system the library lives on. Example: in an
artist-name unification (`library.artist_names.unify.execute`), a valid 176-character, 190-byte
target name makes a staged copy name `.<stem>.<64-hex manifest>.stage.mp3` of 248 characters and
262 UTF-8 bytes, which a NAS file system that allows 255 bytes per name (ext4 over SMB) refuses. A
cleanup that then fails must not hide the cause either: a second `OSError` from removing the
refused name must not skip the rollback record, and a bulk journal must say more than
`error_kind: OSError`.

| Rule | Behaviour | Where |
|---|---|---|
| Bounded derived names | Every name a write derives from a file's name (the Apply's staged copy, an Undo's staged copy, a cover write's staged and Undo copies, a rename's and a conversion's staging copies, the hidden rollback copies, restores and temporary copies, a numbered rename backup) is the usual name when that is within 255 UTF-8 bytes, 255 UTF-16 units and (beside its folder) 259 characters; otherwise the file's stem is shortened, never the operation id, the marker or the extension. A copy is therefore valid wherever its folder is | `domain/path_limits.bounded_operation_name` |
| Exact identity | A manifest whose staged name had to be shortened binds that in its id (`staging_name: bounded-v1`), so every other manifest keeps its identity, Review execution snapshot and backup slot, and a decision that failed with the over-long name gets a new manifest. Journal validation and recovery accept the bounded name and the unbounded name earlier versions used (both exact functions of the same id): a staged, Undo or rollback copy an earlier version left is still found and classified | `mutation_plan.staging_name`, `file_recovery`, `artwork_recovery` |
| Refused before the batch | Write readiness checks every path the write creates (see [write readiness](safety-gates.md#write-readiness-0748)); the executors check again before any intent | `path_readiness`, `path_length_limit` |
| Cleanup never hides the cause | A writer's or the transaction's removal of its own partial copy that fails is ignored (or named as `staged_copy_left`), so the rollback runs and is recorded and the original error is reported | `id3_writer.discard_partial_copy`, `metadata_mutation._remove_operation_stage` |
| Failure detail | The file journal's `RECOVERY_INTENT` and outcome events carry `failure` (the step, the exception kind and the first OS error: `errno`, `errno_name`, `winerror`, `strerror`, `path_role`: source, target, staged_copy, backup ..., and that path's lengths); the bulk journal's `COMPENSATION_INTENT` and outcome carry `error_detail` and `failed_member_index`; the raised error carries `detail` and its message says which path the file system refused. A file name that is not one of the write's own paths and a URL error are never recorded | `application/failure_detail` |

<a id="comment-frames-0757"></a>

## Comment frames earlier writes copied from the ID3v1 trailer

Earlier versions loaded every ID3 tag with Mutagen's `load_v1` merge: a trailer field the ID3v2
tag lacks becomes a frame in the loaded view, the trailer's comment the frame
`COMM:ID3v1 Comment:eng` (Mutagen's reading of the comment: up to its first NUL, stripped). The
save stored that view, so the comment became a real ID3v2 frame, and the preservation check, which
merged the same way, did not see it. Writes no longer merge the trailer
([the ID3v1 trailer](#tag-preservation-0754)), but files they wrote may still hold such a frame.
`library.comment_frames.audit` (read-only; Library > More > Comment frames) lists the MP3/MP2 files the
tool wrote that hold such a frame and decides, from evidence of the file before the tool's writes,
whether a tool write added it.

| Rule | Behaviour | Where |
|---|---|---|
| Lineage | The tool's writes that produced the file (credits audit lineage, cover writes included), newest first, kept only while their bytes link: each write started from exactly the size and SHA-256 the one before it produced, so nothing but tool writes changed the file since the oldest write used. The file must still be exactly what the newest write produced, else `changed_since_write` | `comment_frames.linked_writes`, `matches_last_write` |
| Evidence | Oldest write first: its journaled tags, its retained backup (exactly its recorded before bytes), a byte-identical copy of those bytes elsewhere in the library. A backup or a copy shows the ID3v2 tag exactly. Journaled tags prove only the frame's absence (those of earlier versions were read with the trailer merged in, and a document does not say how it was read); ones whose size bound omitted items prove neither | `comment_frames.evidence_for`, `FrameEvidence` |
| `copied` | Evidence proves the frame absent before a write of the lineage, the frame holds exactly one value, and that value is the evidence trailer's comment as Mutagen reads it | `comment_frames.audit_file` |
| `already_present` | Exact evidence shows the frame before the tool's writes; it is kept. Example: files another Mutagen-based tagger saved before BeatNeat hold the frame the same way, often with an empty trailer comment | |
| `unproven` | `no_evidence` (none, or the bytes do not link), `ambiguous_evidence` (only journaled tags list it), `different_comment` (the evidence's or the file's trailer holds another comment), `not_a_copied_comment` (not exactly one value of 1-30 Latin-1 characters); kept | |
| Removal | The repair removes the frame only with exactly its value and only while the trailer the written file keeps holds that comment (the frame's value equals the file's ID3v1 comment), so the comment is never lost | `id3_writer._remove_copied_v1_comment`, `ManagedID3Values.remove_copied_v1_comment` |
| Emptied trailer comment | An earlier save could also empty the trailer's comment, so the frame is the file's only copy: with [`comment_frames_restore_trailer`](settings/safety.md#setting-comment-frames-restore-trailer) (on) the same write puts the evidence's comment back into the trailer exactly (the credits restoration) and removes the frame; off, `trailer_comment_emptied` and the frame is kept. Without a trailer: `id3v1_trailer_missing`, kept (a repair never adds a trailer) | `credits_audit` rule `id3v1_comment_refusal` |
| Write | One `comment-frames` decision per file through the metadata transaction (journal, verified backup, staged copy, verification of every managed value, of the frame's absence and of the trailer comment, the invariant allowing exactly that removal, isolation of a failing file, Undo per the backup strategy); every other managed value is the file's own, the file keeps its path | `automation/comment_frame_operations.py` |

<a id="credits-repair-0754"></a>

## Credits earlier writes dropped: audit and repair

`library.credits.audit` (read-only) follows each written file's lineage (each write's source is the
previous write's target; cover writes included) and compares evidence of its original with the file
now. Evidence, oldest write first: the write's journaled tags, its retained backup holding exactly
the recorded before bytes, a byte-identical copy of those bytes elsewhere in the library (same
size, the audio window 256 KB before the end equal to the written file's, then SHA-256).

| Loss | Rule | Repair writes |
|---|---|---|
| Involved-people roles dropped | Every role (engineer, mix, DJ-mix, arranger ...) the evidence has and the file lacks; no write ever managed them | the evidence's pairs in order, the producer entries as the evidence had them (or the file's own when an approved write changed the producer), roles added since kept, in IPLS when the evidence used it and the file is ID3v2.3 |
| Producers collapsed | The joined producer text is unchanged but several entries became one | one entry per producer |
| Composer or label values | Several values reduced to the first, or joined with "/" or "; "; a changed first value is an approved change and is kept | the evidence's values (`ExactCredits`) |
| Joined text frames (ID3) | A frame whose several values an ID3v2.3 save joined with "/" (ISRC, catalog number, remixer, comments ...); the managed fields and MusicBrainz identifiers are excluded; joined genres have their own rule | the evidence's values |
| Joined genres (ID3) | The genre frame (TCON) whose several genres an ID3v2.3 save joined with "/" | the evidence's genres; the first becomes the managed genre (setting [`credits_restore_genres`](settings/safety.md#setting-credits-restore-genres)) |
| ID3v1 comment | The trailer comment an earlier save emptied (the trailer was rebuilt from the ID3v2 tag) | the evidence's comment, into the trailer the file still has (setting [`credits_restore_id3v1_comment`](settings/safety.md#setting-credits-restore-id3v1-comment)) |
| Statuses | `lost` (repairable), `ok`, `unverifiable` (no evidence; `probable_collapse` notes a joined credit), `changed_since_write` (the file is no longer what the last write produced; left alone), `unreadable` | — |

The repair (`library.credits.repair.preview` / `.execute`, 1-256 files) writes only the planned
credits through the metadata transaction: every other managed value is the file's own, read again;
the file keeps its path; write readiness refuses what the writer would refuse; one `credits`
decision per file; isolation of a failing file; verification of the exact values and the
preservation invariant; Undo (`.undo`) per the backup strategy. Not repaired: dropped unreadable
frames, and what the shared rules refuse (reported as `not_repaired`, each code with its
`not_repaired_reasons` message: what it means and what to do).

<a id="credits-exact-frames-0755"></a>

**Only what the writer can write and read back is planned.** Some frames cannot be written back as
the reader read them. Example: iTunes stores its sound-check comment (`COMM:iTunNORM:eng`) in an
ID3v2.4 tag as one Latin-1 string and two NUL bytes, which Mutagen reads as the value and an empty
second value, and an ID3v2.3 save of an earlier version joined them into "...00011187/". Written
back as two values into the ID3v2.3 tag the writer saves, the bytes are the same, but Mutagen's
ID3v2.3 reader takes trailing NUL bytes for padding and reads one value, so the exact verification
fails.

The same trailing empty value occurs in `iTunes_CDDB_IDs`, plain comments, `iTunSMPB`,
`iTunes_CDDB_TrackNumber`, `iTunes_CDDB_1`, `ITUNNORM` and `iTunPGAP` frames. Duplicate frames are
not a cause (Mutagen merges a repeated description on read, normalization 8).

| Rule | Behaviour | Where |
|---|---|---|
| One rule for planner and writer | A frame is planned only when `exact_frame_refusal(key, values)` is `None`: within the exact-write limits and, in ID3v2.3 and ID3v2.4, some encoding stores the values so that Mutagen reads exactly them back (the frame saved alone, in memory, and parsed) | `id3_writer.exact_frame_refusal`, `credits_audit.joined_frames` |
| Encoding | The writer keeps a frame's encoding when the values round-trip in it, else writes it as UTF-16 (each value carries a byte-order mark, so an empty last value survives); the text is exact, the encoding is normalization 1 | `id3_writer.exact_frame_encoding` |
| Every write, too | The same loss would refuse every metadata and cover write of an MP3 whose ID3v2.4 tag holds such a comment (the preservation invariant), a common case in iTunes-tagged files. Before every ID3v2.3 save, a Latin-1 frame whose last value is empty and does not read back is given UTF-16 when that reads back exactly | `id3_writer.store_values_exactly` (`_save_rewritten_tags`, the rehearsal) |
| Not planned | `joined_frame_not_writable` (over 64 values, a value over 32,768 characters or 65,536 for the frame, past the 64th frame) and `joined_frame_not_representable` (no encoding round-trips them, e.g. a lone surrogate) in `not_repaired`; the frame stays as it is | `credits_audit.joined_frame_refusals` |
| Writer refusal | A frame the rule refuses, or a frame no longer in the file, raises `ExactValueError` (field, reason) before the tag is saved; a value that does not read back raises it too (`exact_verification_failed`) | `id3_writer._write_exact_frame`, `tag_preservation.require_exact_credits_in` |
| Preview rehearsal | With [`rehearse_tag_writes`](settings/safety.md#setting-rehearse-tag-writes) the preview rehearses each MP3/MP2 write in memory and refuses a file the staged copy would refuse (`not_writable_staging`, `predicted: true`, `field`, `cause`); a single Apply and Full Auto rehearse too | [Write readiness](safety-gates.md#write-readiness-0748) |
| One refused class, one round | With [`isolate_failure_class`](settings/safety.md#setting-isolate-failure-class), a write refused with `ExactValueError` leaves out every other file of the batch whose plan writes the same field (`same_failure_class`), before the next round | [Write readiness](safety-gates.md#write-readiness-0748) |

<a id="credits-restores-0756"></a>

**Joined genres, long values and the ID3v1 comment are restored.** Each repair of these rehearses,
and stages from a copy with full verification:

| Rule | Behaviour | Where |
|---|---|---|
| Joined genres | Restored exactly when 2-64 plain genre names (non-blank, no surrounding spaces or NUL, at most 1,024 characters, unchanged by the reader's genre parsing, so no "(17)" references) round-trip in ID3v2.3 and v2.4; written through the exact-frame path, verified; the managed genre becomes the first, as the reader read the evidence. Else `genre_values_not_writable`, `genre_values_translated`, `genre_values_not_representable` | `id3_writer.genre_values_refusal`; `credits_restore_genres` |
| Long joined values | A value of a joined frame may hold 32,768 characters, the frame 65,536 (for example MusicMatch biography comments of several thousand to tens of thousands of characters) | `id3_writer.exact_frame_allowed` |
| ID3v1 comment | The evidence's comment is written into the trailer the save rebuilds, when it is 1-30 Latin-1 characters without NUL and the file has a trailer (a repair never adds one). Else `id3v1_comment_not_writable`, `id3v1_trailer_missing`. The rehearsal checks the trailer exists; the staged copy verifies the comment | `id3_writer.id3v1_comment_refusal`, `ExactCredits.id3v1_comment`; `credits_restore_id3v1_comment` |
| With a setting off | The loss is reported `not_repaired` as `genre_values_joined` or `id3v1_comment` | the two settings |

## Standardized names another file holds

A write renames a file to its standardized name (for example "Artist - Title.mp3" from
`naming_template`) only when that name is free. When another file in the same folder already holds
it, Taken file names determines whether to offer a numbered name. The other file stays in place.
When the rename is skipped, approved tags can still change at the current path. The collision
report describes the other file (`AutomationService._filename_collision`).

| Field | Meaning |
|---|---|
| `path` | The file that holds the standardized name |
| `compared_with` | The written file after a write; the source in a preview |
| `in_library` | Whether the occupant is an inventory file |
| `size_bytes`, `same_size` | The occupant's size; whether it equals the compared file's |
| `byte_identical` | Whole-file SHA-256 equal (computed only when the sizes agree) |
| `audio_identical` | The MP3 audio without ID3 tags is equal (computed only when its lengths agree) |
| `fingerprint_identical` | The Chromaprint stored for both inventory records is equal (the written file's from before the write) |

`null` is unknown. Apply and Full Auto add the warning *Filename update was skipped: the
standardized name is taken by "&lt;path&gt;" (the same audio with other tags); "&lt;name&gt;" kept its name.
Neither file was deleted, moved or renamed; decide about the duplicate.*; Full Auto marks the item
`requires_attention` and counts `filename_collision_count`. Duplicates stay a reviewer's decision
(Duplicates, or a confirmed recycle).

**Taken names in a tranche.** With
[`tranche_filename_collisions`](settings/names.md#setting-tranche-filename-collisions) `report_duplicates`
(default), a tranche compares the holder with the duplicate model: the same audio keeps the name
and gets a follow-up duplicates preview (`filename_collisions.duplicates_follow_up`), other audio
takes the first free numbered name (`filename_numbered`). `attention_only` only reports the
collision. A repeated title of one show is numbered by
[the repeated-titles rule](#write-path-0797a).

The four [shared choices](../user-guide/review-and-apply.md#long-names-and-taken-names)
override that naming behaviour. Skip keeps the path, Number offers a free suffix even for a
copy, Compare needs evidence of different audio, and Ask leaves the rename to a person.
These choices govern the file name. The separate repeated-title setting still governs tags.

<a id="written-twin"></a>

## Byte-identical copies follow their written twin

Libraries often hold exact duplicates: the same file (whole-file SHA-256) in several folders.
Researched on its own, a copy may get another proposal than the one already written to its twin
(Sarah Vaughan "They Can't Take That Away From Me": *Images*, 1954, where *Swingin' Easy*, 1957,
was written to the twin; The Rolling Stones "Satisfaction": the single, where the reviewer wrote
*Out of Our Heads*) or none at all, so identical bytes would end up with different or no metadata
and every copy would need another review. Research therefore proposes, for such a copy, exactly the
values written to its twin (`application/written_twin.py`, `db/written_twin_repository.py`).

| Rule | Behaviour |
|---|---|
| The twin | Another inventory file whose committed (`COMMITTED`, apply-authorized) metadata write started from exactly the copy's current bytes: size and whole-file SHA-256 equal to the write's `before` identity, or to the `before` identity of that file's truncated-frame repair or cover write that preceded its metadata write (the copy is the twin's original) |
| Its latest write | From the copy's bytes, the twin's own later committed writes are followed, each from the bytes the previous one left and bound to the same inventory record (renames do not break it); the values carried are those of the last metadata write in that lineage, the one still in effect on the twin. A rewrite by a later review is followed |
| Undone writes | A write any Undo reverted (or may have: every Undo that did not fail before changing the file), and a write that left the bytes unchanged, is not part of the lineage; a repair with `undone_at` neither |
| What qualifies | The write executed an approved Review decision of the twin (manual or Full Auto) and visibly changed at least one managed tag of the original bytes (case alone is no change, as everywhere in Review). A twin whose write kept every value ("Keep Current" with only a rename) carries nothing; "Verified correct as is" and other keep decisions never write |
| Several twins | The most recently written one |
| The proposal | A completed research run (resolver `written-twin-v1`) whose only candidate, provider `written-twin`, is the written title, artist, album, album artist, date, genre, composer, producer, publisher and track/disc numbers, confidence 1.0, with the twin's MusicBrainz release identifiers when the twin wrote that release's album. The Review reason reads *Byte-identical to "&lt;twin path&gt;", whose reviewed metadata was written on &lt;date&gt; (approved in Review / approved by Full Auto)*; evidence `byte_identical_twin_write` names the twin's file transaction and decision, `byte_identical_twin_cover` its cover |
| Cost | No provider request and no artwork discovery. The copy is hashed only when some committed write started from a file of exactly its size (indexed, migration `0056_written_twin_lookup_indexes`); Full Auto reuses the SHA-256 its preview computed |
| When research runs | Identification and Deep Research look for the twin first, on every surface. `library.process` (and Full Auto's preparation) researches a copy whose proposal does not follow its twin yet even when its research was settled or a provider retry is not due, never researches one that follows it, and researches again one whose twin's write was undone or rewritten since |
| The copy's own decisions | Never overridden: a copy whose latest decision is manual (an approval, values or a hold) or a keep (Verified correct as is, Kept current: live or remix source) is not researched for its twin; a manual approval is applied as it stands. Explicit research of such a copy still shows the twin's values in Review, and Full Auto declines them (`manual_decision_protected`, `written_twin_kept_current`) |
| Approval | Every route (Approve, Approve All, the desktop, Full Auto) approves the values exactly as written: no file-spelling rule, no featured-artist projection (like reviewer values) and no original-album recheck |
| Full Auto | The twin is looked up again; the track is approved (`full_auto`) and written with every carried value, and with the twin's cover when a write in its lineage replaced the front cover with a catalog image whose address and SHA-256 were recorded (the track's reviewed artwork choice: taken from discovery, or downloaded and verified; an explicit `artwork_choices` entry wins). A Plex, folder or unverifiable twin cover is not carried (`artwork_stale_reason` `written_twin_cover_not_carried`); a twin whose cover was not replaced leaves the copy's cover too (`written_twin_cover_kept`). Items add `written_twin`, the result `written_twin_count` |
| Holds | `written_twin_changed` (undone or rewritten since research, or the copy changed), `written_twin_policy_changed`, `written_twin_kept_current`, `written_twin_values_doubtful`, `written_twin_version_changed`; never closed as Verified correct as is |
| Value checks | A twin Full Auto approved is followed only when its written title, artist, album and album artist pass today's checks (`written_value_doubts` / `doubtful_written_value`): no barcode-like catalog identifier (`title_is_catalog_identifier`, applied to every researched album), no bare number code (`title_is_number_code`: 8 digits for an album, 12 for a title or credit; dates and names like "1985", "90125", "311" pass), no placeholder ("Unknown Album", "Unknown Artist", "Track 05", "Untitled", a track artist "Various Artists"), no path or file name, and not the copy's or twin's own "Artist - Title" or numbered file name (unless it is the title). Otherwise the copy keeps the written-twin proposal for Review (`written_twin_values_doubtful`, with each field, value and why). A reviewer's twin is followed as it stands. Example: a twin written with the album "884501289993" (a barcode) is not followed |
| The copy's version | A twin Full Auto approved is followed only when its written title and album keep the version the copy itself shows (`written_version_changes`, the same rules as every other Full Auto route's source-version safety): a version word in the copy's album (live, concert, demo, remix, mix, edit, version, acoustic, instrumental, extended, session, karaoke, mono, stereo, clean, explicit, outtake, alternate, re-recorded, take N, long/short cut, "... Naked") or a concert album title (`looks_like_live_album_title`: "MTV Unplugged", "Live at ...") when the written album is another; a delimited qualifier in the copy's title or its file name's title ("Centerfield [live]-Copy(1).mp3", "Soulshine (Radio Edit)"; not "Live and Let Die" or "Take Five") when the written title or album is another; research of these bytes that marked a proposal *file comes from a live album* or *a remix album* (the copy's own research runs of its size, or the twin's runs before its write) when the written album is another. A written album or title qualifier with the same word, or a live or remix album title, keeps the version. Otherwise `written_twin_version_changed` (`version_changes`: version, evidence `album` / `title` / `file name` / `research`, value). Example: the copy "Centerfield [live]-Copy(1).mp3" from John Fogerty's live album *Premonition*, or Dream Theater's "Acid Rain" from *Live Scenes From New York*, does not follow a twin written with a studio album |
| A kept later date | A twin Full Auto approved is also held as doubtful (`written_twin_values_doubtful`, field `date`) when its write kept the file's own date (the written date equals the copy's current date: the copy's bytes are the twin's before its write) and that year is later than the written album's first release that the twin's research gave (its approved candidate of that album; for a twin that itself followed a twin, the researched twin it followed). Example: Pretenders "2000 Miles" from "Christmas Hits" (2007), written as *Learning to Crawl* with 2007 while research gave 1983. Such kept years are typically a reissue or compilation year |

**Settings that may change the values.** The twin's values were written under the settings of
their time. A reviewer's approval of the twin is the reviewer's answer for those bytes and is
followed whatever today's settings are, like a manual approval.

A Full Auto approval of the twin came from research under the `original_album_policy`,
`featured_artist_policy` and `featured_artist_join_style` recorded in its research run's stamp
(`deep-v12-<album>-<credit>-<join>`). When today's settings differ, or the stamp does not name
them, Full Auto holds the copy (`written_twin_policy_changed`) and Review shows the twin's values
exactly, for a reviewer to approve or replace. `album_change_track_numbers` needs no rule: the
copy's numbers follow the same release rule from the same values.

> [!NOTE]
> **Limitations.** A twin whose write was made outside BeatNeat, or whose history was cleared,
> is not known. A copy that differs by a single byte (another tag edit, another rip) is not a twin;
> the audio-cohort reuse and normal research still apply to it. A twin cover from a Plex poster or
> a folder image stays a Review choice. A copy researched before its twin was written follows it on
> the next `library.process` or Full Auto pass.

## The file's own spelling

Research sometimes proposes a value that is only a plainer spelling of what the file already says.
Such a proposal is never written; a proposal that improves the spelling is. These rules apply to
every approval of a researched candidate: Full Auto on every route (full, album, catalog,
identity/confident fields, the refresh of an automatic lock), `review.approve`, Approve All and
bulk approvals, and the desktop Review. `review.approve_values` writes exactly what the reviewer
supplies.

- **Look-alike punctuation is repaired.** A proposal that only spells a filename-safe look-alike
  with the real character (U+2024 `.`, U+2236 `:`, U+2044/U+2215 `/`, U+2217 `*`, U+FF1F `?`,
  U+01C0 `|`, U+29F5 backslash) is written, not "no change"; an approval that writes the file
  repairs the title, artist and album it keeps, and Apply repairs the album artist. Unwritten files
  are never touched. The count is `lookalike_punctuation_repaired` per written item and for the
  batch.
- **Diacritics are never dropped.** A researched title, artist, album or album artist that differs
  from the file's value only by removing diacritics (combining marks, or an ASCII fold of ø, ł, đ,
  ħ, ŧ, ı, ð, þ, æ, œ; case, look-alike and typographic punctuation do not count) is never written:
  "Yael Naim" for the act's own album "Yael Naïm", "Motorhead" for "Motörhead", "Husker Du" for
  "Hüsker Dü" (`drops_only_diacritics`, `with_file_spelling`).
  - The approval keeps the file's spelling for that field. The Review row suggests the file's
    spelling, and its reason ends with *Keeps the file's spelling of album "Yael Naïm" (research
    drops its diacritics).*
  - The rest of the proposal is written. The kept spelling is not a locked field, so the album's
    date, positions and cover follow it, and on the identity route it is no title or artist change
    (no write, no rename).
  - A researched album artist written with an album change keeps the file's (or the written
    artist's) spelling too.
  - The Full Auto item lists `spelling_kept_fields` with a warning naming both spellings.
  - Adding missing diacritics ("Celine Dion" → "Céline Dion", "Beyonce" → "Beyoncé") is a
    correction, and a proposal that adds one mark while dropping another is written.
- **A credit's punctuation is kept.** A researched artist or album artist equal to the file's
  credit without some of its leading or trailing punctuation or its look-alike dots is never
  written either; the file's credit is kept with the look-alike repaired: ".38 Special" (tagged
  with a one-dot leader) for MusicBrainz's "38 Special", "\*NSYNC", "'Til Tuesday", "Wham!"
  (`drops_only_credit_punctuation`, `keeps_file_spelling(..., credit=True)`). The Review reason
  says *(research drops its punctuation)*.
  - Dashes, underscores and separators (",", ";", ":") are padding and are still cleaned.
  - A proposal that adds punctuation is written.
  - "Jr<U+2024>" → "Jr." is the look-alike repair.
  - Titles and albums keep only the diacritics rule.
- **A title's capitals, spaces and punctuation are kept.** A researched title equal to the file's
  except that it is all-lowercase, or lacks spaces or punctuation (or writes a punctuation mark as
  a space) is never written either; the file's title is kept: "exhale(shoop shoop)" (a
  compilation's listing) for "Exhale (Shoop Shoop)", "It Keeps Right on a Hurtin’" for "It Keeps
  Right On A-Hurtin'", "Where Is My Mind" for "Where Is My Mind?" (`drops_only_title_styling`,
  `keeps_file_spelling(..., title=True)`). The Review reason says *(research drops its capitals,
  spaces or punctuation)*.
  - A proposal that improves the title anywhere is written: title case ("Hot For Teacher" → "Hot
    for Teacher"), a typographic apostrophe, a corrected spelling, added punctuation ("Do I Have to
    Say the Words?"), added spacing. So is a tagger's filler the proposal drops (empty brackets
    such as "[-]", edge dashes or separators, one trailing period).
  - Artists and albums keep their own rules.
  - Approvals already recorded stand as recorded.
- **A reviewer's display-only spelling.** With
  [`write_display_only_spelling`](settings/names.md#setting-write-display-only-spelling) `when_decided` (default), a
  reviewer's approved spelling that differs only in display (case, an apostrophe or an ellipsis) is
  written (`display_equal_written`); `never` treats it as no change (`display_equal_skipped`).

<a id="write-path-0797a"></a>

## The write path's accuracy rules

These rules decide which approved value reaches the file when several could, and keep a narrow
write narrow. Each is a setting (see [Settings in detail](../business-logic.md#settings-in-detail)).

| Situation | Rule | Setting |
|---|---|---|
| A `frames_only` tranche row (it writes only the compilation frames of an album write, the compilation-frames rule `album_write_original_frames`) | The row's write is checked as `library.stale_frames.rewrite.execute` checks it (the Apply preview of the recorded approval: title, artist, album, album artist, date, genre, track, disc, path). A planned change of another field skips the row `frames_only_other_change` with `other_change` (the field, the file's value, the value Apply would write and the rule): an attention entry for the pilot gate, never a write failure. Example: a frames-only row must not also turn *Beauty and the Beat*'s album artist The Go-Go's into the Library majority's "Go-Go's" | none (a safety check) |
| Undo of a frames-only write | A write of only those frames keeps its verified backup, also under Database history only; the Full Auto item carries `backup_retained` and `undo` (`review.undo` of its `metadata_operation_id`); the receipt lists `undo.operation_ids` with the bulk `library.stale_frames.rewrite.undo` | [`frames_only_backup`](settings/safety.md#setting-frames-only-backup) (`retain`; `backup_strategy` follows the backup strategy) |
| A reviewer's own album artist | A reviewer's explicit album artist (`manual-values`, values rows included) is written as given, whether or not the approval kept the album; under `record_substitution` it converges like a research value and the item and preview record `value_substituted` with the rule. Example: "Chicago" stays "Chicago", not "Chicago Transit Authority" | [`manual_value_convergence`](settings/names.md#setting-manual-value-convergence) (`write_as_given`; `record_substitution`) |
| An album artist converging on an album's copies | The convergence counts only copies of the same act (the same spelling, or a related name tied by the release group or the same MusicBrainz artist), and takes the act's spelling from the preferred-spelling order (`owner_order`: your own pick, the preferred spelling, the name in your alphabet, the release's billing, the recorded Plex name), never from the majority. Apply's preview reports `value_convergence` (approved, written, rule, steps), and a skip names the value Apply would write. Example: a majority could otherwise turn MC Hammer into "hammer", or Brandy & Monica into Brandy on *Never Say Never* | [`album_artist_convergence_scope`](settings/names.md#setting-album-artist-convergence-scope) (`same_act`; `album_title`), [`album_artist_convergence_spelling`](settings/names.md#setting-album-artist-convergence-spelling) (`owner_order`; `library_majority`) |
| A title repeated inside one album or show | A title repeated inside one album or show (folder, album, album artist) gets "(2)", "(3)" on its later copies, so every file gets the standard name: the tranche preview numbers a document's values rows (`title_repeats`), a taken name of a distinct track of the same show is written numbered with the row that numbers its title (`filename_numbered.title_row`), and `library.title_repeats.audit` lists the Library's repeats. Example: "Saint Stephen" twice in one Grateful Dead concert (Cornell 1977), "Jam" five times in one show | [`title_repeat_suffix`](settings/albums.md#setting-title-repeat-suffix) (`numbered`; `off`) |
| Two approvals of one file seconds apart | A second approval of one file with other values within the window reports `approval_conflict`, so neither is silently written over the other (example: two approvals 0.14 s apart, of which the earlier was written); the contradictions audit lists `superseded_approvals` | [`approval_conflict_seconds`](settings/safety.md#setting-approval-conflict-seconds) (5 s) |

Related rules elsewhere:

- display-only spellings: [the file's own spelling](#the-files-own-spelling);
- taken standardized names:
  [standardized names another file holds](#standardized-names-another-file-holds);
- a tranche's source checks and damaged sources: [damaged sources](safety-gates.md#damaged-sources);
- fingerprints fpcalc cannot finish:
  [audio fpcalc cannot decode](safety-gates.md#undecodable-audio-fingerprinting).

## File names every write produces

Every write renames the file from the saved template (`naming_template`, `path_update_mode`,
`include_disc_when_single`, `filename_max_characters`, `filename_max_utf8_bytes`,
`path_length_limit`; `domain/naming.py`).

- The flat preset `Artist - Title` (`{artist} - {title}`) renames in place. Every format keeps
  its own extension (`.mp3`, `.m4a`, `.flac`, `.ogg`, `.ape`, `.mp2`, `.wma`), and a case-only
  rename is applied after the in-place write.
- Fields the template does not use never matter.
- Text between `<` and `>` is left out when a part in it has no value, such as the year. All songs of
  an album get the same year and genre, and one first letter in the folder, so the album stays together
  ([the rule](../metadata-policy.md#naming-policy)).
- A field too long for a Windows path is shortened in the path only; the tags keep the full value.
  The used fields share one cap, cut at a word break, so that:
  - the relative path stays ≤ 240 characters (UTF-16 units; less beside a deep library root when
    [`path_length_limit`](settings/names.md#setting-path-length-limit) bounds the full path to 259);
  - each folder stays within both name limits (255 UTF-8 bytes for a Linux NAS, 255 UTF-16 units
    for NTFS);
  - the filename stays ≤ [`filename_max_characters`](settings/names.md#setting-filename-max-characters) (180)
    characters and ≤ [`filename_max_utf8_bytes`](settings/names.md#setting-filename-max-utf8-bytes) (255) UTF-8
    bytes. The byte cap matters because 180 three-byte characters would reach 540 bytes. The
    copies a write creates beside the file bound their own names
    ([derived names](#derived-names-and-failure-detail-0760)).
- A locked or Keep Current filename is kept, and only the folders are fitted around it.

**No name is hidden.** A name that starts with "." is hidden on a NAS and from Plex: a file named
".38 Special - Hold On Loosely.mp3" would disappear from Plex. Every leading dot of a rendered file
or folder name, of a kept filename, and of the file name kept by Keep Current paths or by an
occupied destination's fallback is therefore written as U+2024 ONE DOT LEADER
("<U+2024>38 Special - Hold On Loosely.mp3"), which reads back as ".". The names "." and ".."
render "_", and no manifest may target a hidden file name. `library.rename.preview` and
`library.rename.execute` repair a hidden file.

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Next: [Artwork and covers](artwork-and-covers.md)
