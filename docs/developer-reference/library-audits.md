# Library audits

**[Developer reference](../developer-reference.md)** · Previous: [Plex](plex.md) · Next: [Settings, curation rules and profiles](settings-and-rules.md)

Read-only audits report structural damage, credits, release ids, stale frames, track totals,
coverage and contradictions; each repair they offer is a separate previewed operation.

<details>
<summary><strong>Source damage classification</strong></summary>

`domain/source_damage.py`:

- `classify_source_integrity(state, findings_document)` returns `SourceDamage`: `classification`
  (`not_checked`, `pass`, `attention`, `repairable`, `damaged`, `fail`), `findings` in plain
  language, `damaged`, `label`, `summary`.
- A fail finding is damage unless its code is in `NON_DAMAGE_FAIL_CODES`
  (`REPAIRABLE_FINDING_CODES` = `truncated_final_frame`, plus `AUDIT_INCOMPLETE_FINDING_CODES`).
- `plain_finding_text(code, summary)` renders one code with the stored summary's numbers.
- `DAMAGED_SOURCE_GUIDANCE` and `SOURCE_INTEGRITY_LABELS` are the shared wording.
- `InventoryRecord` derives `integrity_class`, `damaged_source`, `damage_summary` and
  `damage_findings` in `__post_init__` (`field(init=False)`, never persisted; `replace()`
  recomputes them).

</details>

<details>
<summary><strong>MP4 structure audit</strong></summary>

`application/audio_integrity.py`:

- `_mp4_layout(handle, file_size)` walks box headers with `_Mp4BoxWalk` (`_MP4_BOX_LIMIT` 2,048,
  `_MP4_TRACK_LIMIT` 64) for `(handler, first sample entry)` per track and the first top-level box
  past the end (`_Mp4Layout.truncated`).
- `_mp4_structure_summary` and `_mp4_video_finding` (`mp4_contains_video`, `MP4_VIDEO_SEVERITY`
  attention, `_MP4_VIDEO_CODECS`).

</details>

<details>
<summary><strong>MP3 structural audit</strong></summary>

The MP3 audit reads a bounded audio-start sample, not a fixed physical prefix.

- ID3v2.2/2.3/2.4 header flags and synchsafe bounds are validated before seeking; a v2.4 footer
  must mirror the header. Protocol references:
  [ID3v2.4 structure](https://id3.org/id3v2.4.0-structure),
  [ID3v2.3 structure](https://id3.org/id3v2.3.0).
- Head/tail windows exclude the skipped tag and reuse overlapping bytes; structural I/O is at most
  1 MiB + 256 KiB + 20 bytes, not counting independent parser I/O.
- Open-handle and post-parser file identity checks reject same-size/mtime replacements.
- A complete bounded APEv2 trailer is validated before it is excluded from the MPEG tail walk:
  exact bounds, optional header/footer agreement, reserved bits, item sizes/counts/keys/UTF-8 and
  no audio overlap. Unknown or excessive tags keep their findings; binary values and locators are
  never interpreted as audio or fetched. The frame walk still fails on truncation before a valid
  tag and keeps independent large-ID3/technical warnings.
- The audit version (`AUDIT_VERSION`; `media-structural-v3` added the APEv2 trailer validation,
  `media-structural-v4` the audio-start sample) invalidates older reuse evidence when it changes;
  the policy-version comparison re-audits old Attention before a trusted-local Plex repair.
- The audit is not a full decoder, a damage verdict, or write/Review authority, and it changes no
  media bytes. No-change candidates keep health Attention; deferred/manual/recovery classification
  precedence is unaffected. Protected source findings need an exact fresh audit and the selection
  and Review gates, never blanket clearance.
- Restored structural eligibility is not original-album proof; exact release proofs still govern
  any repair.

</details>

<details>
<summary><strong>Release-ID audit and repair</strong></summary>

`application/release_id_audit.py` is the read-only audit: `load_write_index` (committed, not
undone `file_apply` events with their decisions and candidates), `written_files` (current
inventory files; lineage through transaction-only writes: `album_write_of`), `read_identifiers`
(8 lanes), `classify`, `release_title_evidence`, `mark_conflict_groups` and `summarize`.

`automation/release_id_operations.py` (`ReleaseIdOperations`; thin delegates on
`AutomationService`) implements the audit, the repair plan (`RepairPlan`), execute and Undo, and
the Plex check (`_plex_album_groups`). Writes go through `IsolatedMetadataWriter` with
`record_release_ids_decision` and `no_move_scope`. The desktop runs it on the Tools page
(`ui/tool_catalog.ReleaseIdsTool`; its words in `ui/tool_details.py`); 0.8.36 retired its own
window.

Tests: `tests/unit/automation/test_v0750_release_identity.py` (write routes, Undo, audit, repair,
isolation, the Plex merge afterwards), `tests/unit/automation/test_v0750_release_ids_interfaces.py`,
`tests/ui/test_v0836rd_tool_pages.py`.

</details>

<details>
<summary><strong>Credits audit and repair</strong></summary>

`application/credits_audit.py` is read-only and works with the playback server's read-only engine:

- `load_write_journal`: committed, not undone `file_apply` and `artwork_apply` writes with their
  before/after identities, credit fields and journaled before-states (`_metadata_write` and
  `_cover_write` build each write);
- `journal_index`: each committed write's raw target and source, read in SQL
  (`read_journal_index`) and cached per database until `journal_generation` (both journals' last
  sequence and count) changes; `name_key` finds the candidate writes of a path by its last part;
  `extend_write_journal` adds to a journal every write `chain_of` can reach from some paths (each
  key with all its writes, then their sources' keys), with the same builders and order as
  `load_write_journal`, replacing lists rather than changing them in place;
- `chain_of`: a file's lineage;
- `find_evidence`: the journal, a retained backup, or a byte-identical copy with the
  `audio_window` prefilter;
- `compare_credits`, `joined_frames` / `joined_frame_refusals`, `_classified_joined_frames`,
  `not_repaired_losses`, `audit_file`, `audit_files`, `summarize`;
- genres and ID3v1 comments: `RepairScope`, `id3v1_comment_plan`, `lost_id3v1_comment`,
  `_joined_genre`, `NOT_REPAIRED_REASONS` / `not_repaired_reasons`.

`automation/credits_operations.py` (`CreditsOperations`; `_scope`, `_plan_classes`) mirrors the
release-ID repair: `IsolatedMetadataWriter` with `db/credits_repository.record_credits_decision`
(provider `credits`) and `no_move_scope`. The desktop tool is `CreditsTool` on the five-step
page (`ui/tool_catalog.py`; its words in `ui/credit_details.py`).

Tests: `tests/unit/automation/test_v0753_credits_repair.py`,
`tests/unit/automation/test_v0755_credits_repair_staging.py`.

</details>

<details>
<summary><strong>Comment-frames audit and repair</strong></summary>

`application/comment_frames` (`linked_writes`, `evidence_for`, `audit_file`, `FramePlan`; journaled
tags are absence-only evidence: `FrameEvidence.trailer_merged`) finds ID3v2 comment frames an
earlier write copied from the ID3v1 trailer. `db/comment_frames_repository` records the
`comment-frames` decision; `automation/comment_frame_operations` (`CommentFrameOperations`) plans,
executes and undoes the repair. Setting `comment_frames_restore_trailer`. The desktop dialog is
`CommentFramesTool` on the five-step page (`ui/tool_catalog.py`; 0.8.37, its window retired).

Tests: `tests/unit/automation/test_v0757_comment_frames.py`.

</details>

<details>
<summary><strong>Artist-name audit and unification</strong></summary>

`automation/artist_name_operations.py` (`ArtistNameOperations`) implements the audit (ten-minute
model cache, pages, JSONL report), overrides, the unify plan, preview and execute (decisions,
execution snapshots, single or bulk executor, projection, authority records, Plex sync, Plex artist
merges with verification), Undo and the journal.

- Every move of a unification passes `AutomationService._artist_unify_move_scope`, the one seam: it
  opens `_plex_playlists().scope(moving_sources, operation_kind="artist.unify", moving=...,
  lazy=True)` once per batch, captures right before the write when a file moves, and
  `MoveRecorder.moved` forwards each committed (source, target) pair to the carry.
- Unify Undo goes through the hooked single and bulk Undo.
- `_plan_file` calls `write_refusal` (with the path limits and the rehearsal) before it builds a
  `FilePlan`; `execute` writes through `_write_isolating` (see "Failure isolation" under [The write
  path](the-write-path.md)).
- The Plex side is in "Plex steps of an artist-name unification" under [Plex](plex.md).

Tests: `tests/unit/automation/test_v0746_artist_names.py` (fake Plex),
`tests/unit/automation/test_v0746_artist_name_formats.py` (every format),
`tests/unit/automation/test_v0746_artist_names_interfaces.py`.

</details>

<details>
<summary><strong>Read-only measurement scripts</strong></summary>

- `scripts/audit_path_limits.py` (path limits).
- `scripts/measure_duplicate_copies.py` (see "Duplicate-copy measurement" under
  [Duplicates](duplicates.md)).
- `scripts/measure_plex_artists.py` (see "Plex artist repair" under [Plex](plex.md)).

</details>

<details>
<summary><strong>Library coverage audit</strong></summary>

- `application/library_coverage.audit_library_coverage(factory, roots, ...)`: the inventory under
  the roots in one query and one `os.scandir` walk that pops the seen rows; the remaining rows
  are gone when their folder was listed (or the walk completed and no unreadable folder or
  offline root is above them).
- Service `library_coverage_status` and `library_coverage_audit`; operation and run spec
  `library.coverage.audit` (hooks `items`).
- Tests: `tests/unit/application/test_v0788_library_coverage.py`,
  `tests/unit/automation/test_v0788_library_coverage_interfaces.py`.

</details>

<details>
<summary><strong>The approved-contradictions audit</strong></summary>

- `automation/approved_contradiction_operations.py`: `ApprovedContradictionOperations.audit`
  (`library.approved_contradictions.audit`: song-key groups, union-find by `_same_audio`),
  `preview_rewrite` / `execute_rewrite` (`.rewrite.preview` / `.rewrite.execute`:
  `approve_values(lock_filename=True)`, then `preview_review_apply` / `execute_review_apply` with
  `path_update_mode` `keep_current`). Setting `approved_copy_contradictions` = `rewrite_follow_up`.
- Evidence: `application/contradiction_evidence.py` (`ReleaseFacts`, `ReleaseFactsReader`,
  `group_dates`, `pair_identity`, `FolderAlbums`) feeds `_with_facts`, `_recordings`,
  `_album_keys`, `regional_twin`, `editions_differ` and `_component_items`. The audit reads
  MusicBrainz's stored release facts, never the Library's majority
  (`approved_contradictions_evidence` = `release_facts`); two approved copies are one recording
  only by a direct aligned fingerprint match (`approved_contradictions_identity` =
  `aligned_pair`).
- Authority: `album_role(va_authority=)` uses the existing detectors (`compilation_series`,
  `release_policy.looks_like_compilation_title`, for VA albums `is_hits_compilation_title`;
  research's `VA_ORIGINAL_MARKER` / `HITS_COMPILATION_LEAD_MARKER` in the applied candidate's
  `query_summary`, read as `_Copy.summary`); `ruled_album` (the album-choice settings);
  `_album_date` (the copy whose date decides); `_Spellings` (`LibraryAlbumSpellings`,
  `ArtistNameAuthorityStore`); `ArtistSpellingAuthority`, `ReleaseTitles`; `_review_item`.
  Settings `approved_contradictions_spelling`, `approved_contradictions_va_authority`.
- Values: placeholders count as missing values; a copy with an album decides; a missing decision
  value keeps the copy's own. `_Copy.sequence` / `order` orders same-second approvals.
  `superseded_approvals`, `linked_recording_ids`.
- Album rips stay intact (`approved_copy_album_rips` = `leave_intact`); regional twins: differing
  editions are both kept, one edition under two titles follows the original edition
  (`approved_regional_twins`); a longer tape rip is writeable
  (`approved_longer_copy_no_fingerprint`).
- `write_reviewed_values` is the shared approve-values + Apply write (`expected` refuses a
  convergent write).

</details>

<details>
<summary><strong>Placeholder audit</strong></summary>

- `placeholder_audit` behind `library.approved_placeholders.audit` reports approved values that
  are placeholders (`is_placeholder_date`, `is_placeholder_album`).

</details>

<details>
<summary><strong>Stale album frames and track totals</strong></summary>

- `application/stale_frames_audit.py` (`library.stale_frames.audit`) lists files whose album
  frames are stale (see "Album frames" under [The write path](the-write-path.md)); the rewrite is
  `library.stale_frames.rewrite.*`.
- `application/track_totals_audit.py` (`library.track_totals.audit`).

</details>

<details>
<summary><strong>The library manifest</strong></summary>

- `application/library_manifest.py`: `export_manifest`, `verify_manifest`, `read_manifest`
  (`library.manifest.export` / `.verify`); `decoded_md5` runs ffmpeg `-f md5`. Settings
  `library_manifest_scope`, `library_manifest_decoded_md5`. `export_manifest` takes
  `count_first` (list every file first: progress against the whole scope) and `hash_files`
  (sizes only), and remembers a stop it saw anywhere, so a walk cut short is never written as
  complete.

</details>

<details>
<summary><strong>Library integrity audits</strong></summary>

- `application/library_history.py`: `load_history` reads what the app recorded about Library
  paths in one pass (inventory paths and path history, the journal index of
  `credits_audit.journal_index` for moves and writes, lossless conversions, the repair journals,
  truncated-frame receipts, managed removals and their restores). `LibraryHistory.chain` follows
  a path through moves to a present file; `removal_of` gives its latest unrestored removal;
  `recovery_state` says where the removed copy is.
- `application/backup_comparison.py`: `list_audio` (folder listings only), `classify_missing`,
  `classify_changed` and `compare` (the classes `unexpected`, `removed_by_app`,
  `poorer_duplicate`, `before_first_scan`; counted `unchanged`, `moved_by_app`,
  `written_by_app`). A pair whose folder does not answer is skipped.
- `application/manifest_check.py`: `run_check` (the incremental manifest, `diff` against the
  previous check, the report, pruning the check's own files) and `latest_report`.
- `application/manifest_schedule.py`: `decide`, `latest_moment`, `next_moment`, the state file
  and `ManifestCheckMonitor`, which the API server starts in
  `AutomationService.start_update_scheduler` and which submits `library.manifest.check` as an
  operation run (transport `schedule`).
- `application/genre_loss.py`: `find_genre_losses` and `judge` over the genre repair's
  `JournalIndex` (now with every before-state genre and the tag system); the genre repair adds
  its rows in `_plan_lost_genres`.
- `automation/integrity_operations.py`: `library.genres.loss_audit`,
  `library.backup_compare.audit` (reports under the data folder's `backup-compare`, a stopped
  comparison kept per mirror set) and `library.manifest.check`. The desktop adapter is
  `ui/backup_compare_tool.py`; the settings rows `ui/integrity_settings.py`.

</details>

<details>
<summary><strong>Full-decode verification</strong></summary>

- `audio/decode_verify.py`: `verify_file` (one ffmpeg decode to a pipe, measured as it streams
  by `PcmScanner`: 10 ms frame levels for the dropouts, whole zero frames for the zero runs; the
  FLAC MD5 through ffmpeg's `md5` muxer at the file's bit depth), `verify_detached` (a worker
  process of `application/parallel_work`). The runner is `quality_analysis._run` with
  `on_stdout`. The decode reads the duration directly from the file. For an incomplete
  WavPack block, `wavpack_decode_header` uses the sample count and rate. For a truncated
  Matroska segment, `truncated_duration` accepts a complete duration and a single audio
  track near the start. The strict readers for other operations keep their checks.
- `domain/decode_verify.py`: `DecodeMeasurement`, `verdict` (`THRESHOLDS` per sensitivity),
  plain-words `Finding`s.
- `db/decode_verify_repository.py` (`decode_verifications`, migration 0101): keyed by the
  normalized path, current while the Library row's size and modification time are the measured
  ones; `summary_in` (joins the Library), `counts_in` (Analytics, no join), `rejudge`, `prune`,
  `damaged_keys`. `duration_recheck_keys` selects only Verified v1 and v2 decodes missing
  both codec and length for `.wv`, `.mka`, `.mkv` and `.webm`. A v3 measurement settles
  that recheck even when no length is available. Each full save takes its generation from
  `decode_full_saves` in the same transaction. Rejudging the sensitivity must still match the
  generation read at the start, even after pruning and reinsertion. Stream-only updates and
  run credits leave the full decode generation unchanged.
- `automation/decode_verify_runs.py`: `library.decode_verify.check` (cache-only research),
  `.audit` (a run; chunks admitted as `.check`), `.findings`. `application/decode_damage.py`
  feeds Damaged sources, Approve All, Full Auto's source health and Home. During a targeted
  recheck, `_Verifier.kept_reason` requires two matching results for a readable file at
  its Library size and modification time before replacing Verified with Can't be decoded.

</details>

<details>
<summary><strong>Finding songs to trim</strong></summary>

A wrong proposal is worse than a missed one: every rule below leaves a song alone when it is in doubt.

| Module | What it does |
|---|---|
| `domain/audio_trim.py` | `TrimRequest`: the one planned cut the trim tool takes |
| `domain/edge_silence.py` | Silence at an edge from the levels of 10 ms frames: exact zeros, or under the level setting |
| `domain/trim_evidence.py` | Another song at an edge: the evidence, what is held back and why |
| `domain/trim_plan.py` | One proposal per file, from both, and how certain it is |
| `audio/edge_audio.py` | `read_edges` (a seek to each end) and `read_whole` (one decode: the levels, the exact length in samples, both ends) |
| `audio/edge_texture.py` | `EdgeSound`: whether a quiet stretch holds a tone or hum (no add-on needed) |
| `audio/song_edges.py` | Lines a file up with another copy to the sample; how much the sound changes at a place |
| `application/audio_trim_copies.py` | Pairs of copies lined up by their stored fingerprints; reads no file |
| `application/audio_trim_reads.py` | The reads, in worker processes |
| `application/audio_trim_find.py` | The job, a folder at a time |
| `db/audio_trim_repository.py` | `audio_trim_scans` (measurements by size and time) and `audio_trim_findings` (migration 0188) |
| `automation/audio_trim_find_operations.py` | `audio.trim.find`, `.findings`, `.dismiss` |
| `ui/audio_trim_page.py` | The page; `audio_trim_detail.py` the chosen song, `trim_waveform.py` its picture, `audio_trim_work.py` the calls (`SongTrimmer`, `CutBook`) |

**Where the song begins.** The two copies' spectra are lined up at five places, so a copy that runs a
little faster still fits; the waveform then gives the sample. The cut goes where the file's bands hold
no more than the copy explains: from there the other song can no longer be heard. At a hard switch
that is the song's first sample. Levels are the louder channel's and spectra the sum of both, so an
intro in opposite phase is heard. The end is the start of the same song played backwards.

**Hidden files are no songs.** A repair keeps the original and the new file beside a song under a hidden
name for a moment, or until the next start after a stop. Scans leave such names out, and so does
`load_songs`, whatever the Library holds: they are not read, listed, counted or taken for another copy.

**Another song is always Check it yourself.** Two files that differ never tell which one is damaged: an
extended mix, an album version and a copy that lost its first seconds all look alike. Tags don't tell
either: a comment or a label can hold the name of a radio program. So `RecordingVerdict` has no
confidence at all, `plan_trim` gives such a proposal `check`, and the table refuses any other
(`ck_audio_trim_findings_certain`).

Beside another copy it is a question only with one of these; otherwise it is left alone
(`longer_version`):

- **A break and another sound:** a pause between the two songs, and a sound of its own for the other one.
- **The shift** (`recorders_shift`), and two other songs of the folder with about the same one: another
  song at one edge, about as much of the own song missing at the other, both in the middle of sound, and
  a copy that begins and ends naturally.

**What always holds.** Any difference in the title, its labels or the bracketed labels of the file name
makes another version (`same_version`). Speech always holds a cut. Music after two seconds of silence at
the end is a hidden track, whatever else speaks for a recording.

**What is offered** (`TrimOffer`). With another copy the two files are to be compared (`compare`), and
`CutBook` gives no request until the song is chosen. A file as long as its recording is not cut.

**Shown without a cut.** Speech and the right length hold a cut, but they do not hide a file that shows
the shift with at least `SHIFTED_SECONDS` at both ends, the smaller of the two at least two thirds of the
larger. That one is a `compare` on **Check it yourself** with no cut and no request. Its first reason
says what was measured. It calls the copy complete only when that is as long as the recording
(`copy_is_complete`): a copy that lost its first seconds looks the same. Two cases stay unmentioned:

- nothing is missing at the other end, such as beside a spoken intro;
- the file only holds more music, which may be what the other copy lost.

**Sounds in a silence.** A click is short and broadband. A tonal sound is music, however short, and the
silence ends there. A faint tone or hum under the level setting makes the silence **Check it yourself**.

**One odd song is its own result.** `unreadable` is the decoder's finding about the file. Every other
read that goes wrong is `failed`: it is listed (`AudioTrimRepository.not_read`), never used, and tried
again by the next run, and an earlier finding stands. Only a decoder that cannot start is raised. The
finder judges and saves each song by itself when something about it breaks, and names it in `problems`.
A stored finding that cannot be read is an item with a `problem`.

**Nothing is proposed for a song before its whole album was looked at**, so a pause in the middle never
leaves a cut inside an album that plays on. What was read is kept earlier: at the end of each folder, and
at least every 30 seconds while files are read. A killed run loses no more than that.

**After a trim that did not finish** the page takes nothing from the run, only from the journal
(`unfinished_trims`):

- It counts the songs of the run. The page says so once and opens Activity for Undo. For a run that failed
  or was refused while the page was open, that is at once, with the error.
- It names each trim that a start looks at again (`repair_owners.looked_at_again`), with the words
  Activity has for it (`activity_feed.not_finished`), for as long as it is open. The page does not look
  at the files itself: [the recovery](../data-safety/audio-repairs-and-conversions.md#one-repair-from-start-to-undo)
  does, and writes the reason into the journal.
- A refused run (`refused`) is followed by a new preview of the songs that were agreed to, which names
  the ones that changed.

**A dismissal belongs to the audio** (`audio_identity`, a hash of the decoded samples). It moves with a
file that gets another name or other tags. A finding whose other copy has left the Library is not shown.

**Positions** are counted from exact frame places (`edge_silence.frame_place`): at 22,050 Hz a frame of
10 ms is 220.5 samples.

**Scans.** Raise `SCAN_VERSION` when a measurement changes. The judgement is made again from the
kept measurement on every run, so a changed rule or setting needs no new version.

**Test songs** are made in `tests/trim_songs.py`: sustained chords with a lead voice, crowds, hiss,
crossfades and a station's sound. Add the case a rule must leave alone there before the rule.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Plex](plex.md) · Next: [Settings, curation rules and profiles](settings-and-rules.md)
