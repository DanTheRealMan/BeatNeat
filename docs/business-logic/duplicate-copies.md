# Duplicate copies

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Previous: [Artwork and covers](artwork-and-covers.md) · Next: [Lossless conversion and file formats](lossless-conversion-and-file-formats.md)

BeatNeat finds copies of one recording, keeps the best one (one per format class, and whole
albums together) and removes the others safely. A removed copy goes to verified managed recovery by
default. Local copies can use the Windows Recycle Bin if selected. Its playlist entries, reviewed
tags and listeners' data move to the kept copy.

1. `library.duplicates.audit` (read-only; **Duplicates > Compare copies**) finds the groups.
2. `library.duplicates.remove.preview` / `.execute` remove the other copies of 1-256 confirmed
   groups.
3. `library.duplicates.restore` brings a run back.

A comparison of the whole library pauses and continues where it paused, also after a restart
([pause and continue](../automation/duplicates.md#duplicates-compare-continue)). It continues
only with the same library, comparison settings, pairs kept apart and app version, so its
result is the one an uninterrupted comparison gives.

<a id="duplicate-copies-0761"></a>

## Which copy is kept

By default the copy with the best audio of each format class is kept. The detailed quality model
(default) compares the copies' audio-quality profiles; the basic model compares lossless first, then
the higher bit rate, then the integrity audit's verdict. On a tie the location decides:
[`duplicate_copies_location_priority`](settings/duplicates.md#setting-duplicate-copies-location-priority) lists folders in
order (`*` stands for every other folder), and the copy under the most specific listed folder takes
that folder's place.

For example `X:\Audio\Main Library, *, X:\Audio\Device Copies` keeps a copy in the main library folder
first and a copy in the device backups last. Then the folder fit, reviewed tags, the standard name and
the shorter path decide. With the *Detailed* quality model one more step comes before the path: of
lossless copies that are still equal, the one whose measured audio reaches a higher frequency.

A Matroska or WebM file with a video track (a music video, a concert film) takes no part in
duplicate copies: it is never grouped, ranked, removed or swapped (0.8.62). It is a
read-only Library row, so it stays out under both choices of
[`duplicate_copies_video_tracks`](settings/duplicates.md#setting-duplicate-copies-video-tracks):
the video track checks (`application/video_tracks`) read its tracks with the Matroska reader, or
take its stored audit's `matroska_contains_video`, and leave it out even under Include, which
brings back only MP4 and WMA files with a video track.

```mermaid
flowchart LR
    C["Format class<br/>(best lossless and best lossy)"] --> Q["Audio quality<br/>(profile factors, or lossless ·<br/>bit rate · integrity)"]
    Q --> L["Location priority"] --> F["Folder fit"] --> T["Reviewed tags"]
    T --> N["Standard name"] --> P["Shorter path"]
```

| Rule | Behaviour | Where |
|---|---|---|
| Candidates | Database facts only: the same folded primary artist and title (bracketed labels and a trailing " - label" left out) with durations within the tolerance plus 3 s; the same stored Chromaprint fingerprint; the same reviewed MusicBrainz recording (an applied identification candidate; a file with two different ids has none); one folder's names that agree without track number and copy marker; one container family, bit rate, sample rate, channel count and duration to the millisecond (identical audio under other tags; a bucket of more than 16 files is a coincidence of constant bit rates and is ignored, and such a bucket only joins clusters while they stay at most 32 files). Candidates form look-alike groups ("clusters"); one of more than 128 files is reported `too_many_candidates`, never compared | `application/duplicate_copies.candidate_clusters` |
| `identical_file` | Whole-file SHA-256 equal (same size) | `DuplicateCopiesAuditor._sign` |
| `identical_audio` | The audio payload digest of one container family equal, every tag excluded (MP3/MP2: the bytes after the ID3v2 tag and before an ID3v1 trailer, hashed in the same read as the whole file; FLAC, M4A, Ogg, APE, WMA: their verified payload digests). Only files of one family, bit rate, sample rate and channel count whose durations are within 0.5 s are read, an MP3 only when another has exactly its payload length (the ID3 header and the last 128 bytes tell). Every full read counts against [`duplicate_copies_max_hashed_gb`](settings/duplicates.md#setting-duplicate-copies-max-hashed-gb); files beyond it are `hash_budget_exhausted` | `FileReader.hash_file`, `HashBudget` |
| `same_fingerprint` | The same stored fingerprint, durations within [`duplicate_copies_duration_tolerance_seconds`](settings/duplicates.md#setting-duplicate-copies-duration-tolerance-seconds), the same version words and channel count (Chromaprint fingerprints the first 120 s: an edit and the album cut can share one) | `_edges`, `_agreement` |
| `matching_fingerprint` | Look-alikes no other proof links, whose durations, versions and channels agree, and whose Chromaprint fingerprints (stored, else measured in memory by fpcalc) differ in at most 15 % of their bits when aligned (within about 5 s, over at least 30 s); 30 % or more is `keep_separate`, `fingerprint_differs` ([format classes](#duplicate-format-classes-0785)) | `_acoustic_comparison`, `domain/chromaprint` |
| `same_recording` | The same reviewed MusicBrainz recording id, durations within the tolerance, folded title and primary artist equal, the same version words and channel count | `_names_agree` |
| Versions | Words in a title's labels (brackets, a trailing " - label") name a version: live, remix, mix, edit, remaster, explicit, clean, mono, stereo, acoustic, demo, instrumental, karaoke, extended, reprise, a cappella, re-recorded, alternate, radio, single version, medley, part numbers; a live or remix album counts as live or remix. A title's own words do not ("Live and Let Die"). Files whose words differ are never grouped by a fingerprint or recording proof: `keep_separate`, `version_differs`. Identical audio is one recording whatever its tags say | `domain/duplicate_copies.version_words` |
| Album positions | Two positions of one album (the same album title with other track or disc numbers, or one folder whose file names number them differently) are never copies by their audio or fingerprint: the silent tracks of an album are identical audio. Only the same reviewed recording groups them | `_album_positions` |
| Groups | Proven pairs join into groups; a group's `proof_kind` is its weakest needed proof. Two files of a group that are not identical audio must agree on duration, version and channels, else the group is `inconsistent_group` and not formed. Pairs whose candidate keys or proofs say "same" but whose duration, version or channels differ are `keep_separate`; look-alikes nothing proves are `unproven` (fingerprinting them, `library.fingerprint`, can prove them) | `_components` |
| Ranking | Lossless (FLAC, APE, ALAC; lossless copies compare by format, not compressed rate), then the effective bit rate the inventory stores (the VBR average; a rate [derived from the audio](safety-gates.md#derived-bitrate-0758) where the header has none; in kbps), then the integrity verdict (pass and not yet audited, then attention, then a repairable or plain fail, then damaged); [`duplicate_copies_quality_order`](settings/duplicates.md#setting-duplicate-copies-quality-order) can put the integrity verdict before the bit rate. Then the location (`duplicate_copies_location_priority`: the most specific listed folder, `*` for every other folder), then the folder fit (next row), then tags BeatNeat wrote through Review or a reviewer verified as is, then the standard name (exactly the name `naming_template` renders from the copy's tags, then a name holding its words, as "01 AC-DC - Hells Bells.mp3" holds "AC_DC - Hells Bells", then no copy marker and plain typography, then no copy marker), then the shorter path. With [`duplicate_copies_keep_per_format_class`](settings/duplicates.md#setting-duplicate-copies-keep-per-format-class) (default `per_format_class`) a group of lossless and lossy copies keeps the best of each class, and every other copy is removed for the kept copy of its own class (`successor_path`). With [`duplicate_copies_quality_model`](settings/duplicates.md#setting-duplicate-copies-quality-model) `detailed` (default) the copies of each class rank by their audio-quality profiles before the location ([duplicate quality](#duplicate-quality-0788b)); `basic` is the order above exactly | `domain/duplicate_copies.rank_copies` |
| Folder fit | Within one location, how the copy's folder fits its own tags, best first: `artist_album` (the folder is named for the album, or for the artist and the album as in "Talking Heads Stop Making Sense", and its parent for the artist or album artist; a "CD1"/"Disc 2" folder counts as its album's), `album` (the folder is named for the album; a year before or after the name and a name a path limit cut short, keeping at least 24 of the album's letters and digits, count), `artist` (the folder is named for the artist), `neutral` (named for neither), and last `scrambled_ipod_folder` (an iPod's hashed folder, `F00`-`F99`), `sync_backup_folder` ([sync backups](#duplicate-albums-0766)) and `other_album` (the folder is named for the album, or the album artist, that most of its other files carry, at least two of them, and this copy's tags name another: Oasis' "Champagne Supernova" in Barenaked Ladies' "Stunt" folder). Names fold case, typography and punctuation ("AC_DC" is "AC/DC"). The group's `kept_because` names both folders ("this copy is in its album's folder below its artist's folder (REO Speedwagon\Hi Infidelity), the next copy in a scrambled iPod folder (F05)"); each copy shows `folder_fit` and `folder_fit_label`. The audit counts each folder's albums from every inventory row it loaded; a removal preview reads the named copies' folders from the database (the same answer). Off ([`duplicate_copies_prefer_fitting_folders`](settings/duplicates.md#setting-duplicate-copies-prefer-fitting-folders)): the folder fit is skipped | `domain/duplicate_copies.folder_fit`, `FolderIndex` |
| Integrity of the kept copy | A kept copy never audited gets the bounded structural audit in memory (nothing stored); a verdict that ranks it lower ranks the group again. 0.9.10: every copy that another one would go for is checked this way, until no unchecked one is left, so the order of the list decides nothing. A damaged kept copy refuses the group (`kept_copy_damaged`) | `_rank` |
| Reviewed tags | `written`: the file is exactly what a committed write produced (size and modification time of its last write) and the write's lineage includes a Review write (not only artist-name, release-id, credits or comment-frame repairs); `verified`: its latest decision is "Verified correct as is" | `TagHistory.statuses` |
| Metadata carry | When the kept copy's tags were never reviewed and a removed copy's were, the removal first writes the removed copy's reviewed values to the kept copy (the managed values its last write journaled, exactly; or the verified copy's tags read again), through the metadata transaction: one approved `duplicate-copies` decision per file (transaction-only, not a Review decision of the kept copy), journal, verified backup, staged copy, verification, isolation of a failing file, Undo per the backup strategy; the kept copy keeps its path. Refused when the carried title names another version than the kept copy's (`carry_version_differs`) or write readiness refuses the kept copy (`carry_refused`); with [`duplicate_copies_carry_metadata`](settings/duplicates.md#setting-duplicate-copies-carry-metadata) off nothing is carried. A compilation album is held back, not carried (`carry_held_compilation`, [below](#duplicate-carry-compilations-0768)) | `automation/duplicate_copy_operations._carry_plan` |
| Albums | By default only copies of one album are removed (one folder, or album titles that agree with bracketed labels left out; a kept copy receiving carried values counts with their album, a held-back carry does not); a compilation's copy of an album track stays (`different_albums`). [`duplicate_copies_album_scope`](settings/duplicates.md#setting-duplicate-copies-album-scope) `any_album` removes those too (default `same_album`). Under the whole-album rule a group may keep two copies, so each removed copy must be on the album of the copy it is removed for | `GroupItem.album_relation` |
| Required proof | [`duplicate_copies_required_proof`](settings/duplicates.md#setting-duplicate-copies-required-proof): `recording` (any proof, default), `fingerprint` (identical audio, the same fingerprint or a matching fingerprint), `identical_audio`; weaker groups are listed `proof_below_required`, never removed | `REQUIRED_PROOF_KINDS` |
| Removal | The preview audits the named files and binds the kept and removed copies, destination per file, recovery folder, carry values and settings. Removed copies go through `library.delete` in chunks of 256. Each copy's Plex playlist successor is the kept copy. The journal records the run, group and kept copy. A group whose carry failed removes nothing | `DuplicateCopyOperations.execute` |
| Playlists | With Plex on, the preview reads the static playlists once: a removed copy in one refuses its group when playlist carry is off (`playlist_carry_off`), the playlists cannot be read (`playlists_unreadable`) or the kept copy is outside the Plex folder mapping (`kept_copy_outside_plex`). Smart playlists are rules and follow the kept copy by themselves | `_check_playlists` |
| Plex | After the removals the kept copies are synchronized (`plex.sync`, every field, with retries); a failure leaves the removals and names the exact `plex.sync` retry. That sync scans only folders holding a kept copy (it drops a scan root without one of its files), so each folder a removed copy left that the sync did not scan is rescanned once (the planned batches: once after the last batch; Library Delete and the recovery restore likewise), and Plex is verified to list the removed paths no longer (`plex_rescan`). Without that rescan Plex keeps listing the removed copies, for example as extra album containers | `_synchronize_plex`, `automation/plex_removed_folders.PlexFolderRescan` |
| Restore | `library.duplicates.restore` restores every managed-recovery copy of a run (`duplicates.restore` per file; a Recycle Bin copy is restored from the Recycle Bin) and restores the old tags with either backup strategy | `restore` |

> [!NOTE]
> Look-alike groups nothing proves are never removed. Example of the folder fit's use: when a
> group's copies have equal audio and location, the standard name or the shorter path would decide,
> and could keep a copy in an iPod's scrambled `F05` folder or in another album's folder while a
> copy in its own album's folder goes; the folder fit keeps the copy in the album's folder.

<a id="duplicate-video-tracks-0861"></a>

## Files with a video track are left out

By default, Duplicates leaves out files with a video track. A music
video saved as an MP4 or M4A file often has the song's sound, title and length, so it could be
grouped with the song and either one removed. Under **Files with a video track in Duplicates**
([`duplicate_copies_video_tracks`](settings/duplicates.md#setting-duplicate-copies-video-tracks),
default **Leave out**):

- A file with a video track is never a member of a group. It is never ranked, kept, removed or
  swapped, and never a track of a whole album the album rules decide.
- It stays in Library, and its tags stay writable.
- Every path follows the setting: the comparison, saved pattern removals, removal plans and their
  batches, the fingerprint look-alikes view, the re-audit of past removals (a past removal with
  such a copy stays as it is) and Full Auto's suggested removal.
- The comparison counts the files it left out and names them; Library's State filter **With a
  video track** lists them.

A file's track list is read once per file version (a few small reads of its headers, never the
audio; MP4, M4A and WMA files) and remembered. The integrity audit's note that a file holds a video track counts too,
whatever its name. **Include** compares such files like any other, as before.

<a id="duplicate-carry-compilations-0768"></a>

## A compilation album is not carried

A removed copy's reviewed tags may name a compilation album: some are legitimate originals
(soundtracks, a hits album that debuted a new song), others are not ("Promo Only: Mainstream Radio,
September 2001" for Enrique Iglesias' "Hero"; "Movie Romance" (2002) for Simon & Garfunkel's "Mrs
Robinson"). With
[`duplicate_copies_carry_skip_compilations`](settings/duplicates.md#setting-duplicate-copies-carry-skip-compilations)
(default on) such a carry is held back: the kept copy keeps its own tags, the removal goes ahead
without writing it, and the group's `carry` reports `held: carry_held_compilation` with the reason:

| Reason (`held_reason`) | The carried album |
|---|---|
| `various_artists` | Its album artist is Various Artists ("Various Artists", "Various", "VA") |
| `compilation_release` | Its release type is compilation where the tool knows it: the MusicBrainz release type (`album_type`) the reviewed write recorded, or the MusicBrainz secondary type of the release the reviewer approved (the stored recording result; no live lookup) |
| `compilation_series` | A recognized DJ, promo or compilation series (`held_series` names it): Promo Only; Now That's What I Call...; Billboard (Top/Hot 100 and other Billboard hits series); Hits of the 50s-90s / Hits of 19xx; Totally Hits; Kidz Bop; Ministry of Sound; Top of the Pops; Jukebox Hits; Dance Mix USA; a DJ or continuous mix ("DJ Mix", "Mixed by", "Continuous Mix"). The list is `domain/duplicate_copies.COMPILATION_SERIES`; [Full Auto's compilation hold](safety-gates.md#compilation-albums-0769) uses the same series |

Exception: when the kept copy's own current tags are a compilation themselves (album artist Various
Artists or a recognized series) and the carried values come from an explicit reviewer approval (a
manual Review decision, or a reviewer's "Verified correct as is"; not Full Auto and not an earlier
carry), they are carried (`compilation_exception`). A held carry is not the kept copy's album for
the album scope: under `same_album` a compilation copy and a kept copy on another album are
`different_albums` again.

A held carry is reported:

- the audit summary counts `carry_held_compilation`;
- the removal preview and result report `carries_held_compilation` and
  `carries_held_compilation_count` (removals that went ahead without the carry);
- the removal's journal names it (`duplicate_carry_held`);
- the desktop summary says "N reviewed tag carr(ies) held back (compilation album)".

The setting is bound into the confirmation. Off: the carry is written.

<a id="duplicate-albums-0766"></a>

## Whole albums are kept together

Picking each track's best copy separately breaks whole albums: a better loose copy takes a track
out of an album, and per-track picks between two whole copies of one album can split both (tracks
1, 2, 3, 5 and 6 removed from one copy and track 4 from the other, so neither stays whole). So by
default a copy in a whole album is never removed for a loose copy, and of whole copies of one album
the best is kept whole.

Settings: Retain full albums
([`duplicate_copies_keep_whole_albums`](settings/duplicates.md#setting-duplicate-copies-keep-whole-albums), on;
Settings > Duplicates > Comparing and ranking copies > Duplicate copies: retain full albums; the Settings search finds it by "retain
full albums", "full albums" or "whole albums"),
[`duplicate_copies_whole_album_min_tracks`](settings/duplicates.md#setting-duplicate-copies-whole-album-min-tracks) (4)
and [`duplicate_copies_rank_sync_backups_last`](settings/duplicates.md#setting-duplicate-copies-rank-sync-backups-last)
(on).

```mermaid
flowchart TD
    G[Proven duplicate group] --> U{Copies in whole albums?}
    U -->|none| P[Per-track rule: the best copy is kept]
    U -->|one album| R1[Rule 1: the album's best copy is kept;<br/>a better loose copy is kept too;<br/>other loose copies and second copies in the album folder go]
    U -->|two or more| C[Cluster the albums the groups link]
    C --> RK[Rank the albums: lossless share, mean bit rate,<br/>integrity, location, folder fit, reviewed tags,<br/>standard names, reach, path]
    RK --> K[The best album is kept whole]
    RK --> L{Every file of a losing album has a proven<br/>copy in a kept album?}
    L -->|yes, and every group of it removable| RW[Removed whole]
    L -->|no| OV[Both kept whole: album_overlap_kept]
    L -->|a group refused| BK[Kept whole: album_removal_blocked]
```

| Rule | Behaviour | Where |
|---|---|---|
| Whole album | The audio files directly in one folder that share an album tag (the folded album and album artist, the artist when a file has no album artist) form a whole album when they hold every track 1..N of each disc present (N: the highest track total the disc's files carry, else its highest track number) and the album has at least `duplicate_copies_whole_album_min_tracks` tracks (default 4, 2-99). A file without a track number is not a member; two files at one position (a "-Copy(1)") are one track and never break the album; a disc folder ("CD1") holding one complete disc is a whole album of that disc. MusicBrainz release ids are not used (the inventory does not hold a release's track count; the folder's own tags decide). Every other file is a *loose copy* | `domain/duplicate_albums.whole_album_units` |
| Shown | Each member of an audit or preview group has `album_role` (`album_copy`, `loose_copy`), `album_unit` (`unit_id`, `folder`, `album`, `album_artist`, `discs`, `track_count`, `files`, `whole: true`, `position`), `album_decision`, `successor_path` and `kept_because` / `removed_because` in words; the group has `album_rule` (`per_track`, `whole_album`, `album_vs_album`), `album_cluster_id`, `album_units` (each album's `decision`, `album_rank`, `beaten_by`, `decided_by`, `characteristics`, `detail`, `because`) and `kept_paths` | `application/duplicate_copies.Member`, `GroupItem` |
| Rule 1: loose vs album | A copy in a whole album is never removed in favour of a loose copy. The kept set is the album's best copy (by the per-track ranking) plus the best loose copy when it outranks that album copy ("keep both"); every other loose copy ranks below the best kept copy and may be removed (in favour of the best kept copy, its playlist successor). A group that keeps both and has nothing else is `album_and_loose_kept` | `decide_albums`, `_group_decision` |
| Rule 2: album vs album | Groups whose copies sit in two or more whole albums link those albums into a cluster (connected albums: a deluxe and a standard edition, two copies of one album, or a compilation sharing a track). The albums of a cluster are ranked by album-level characteristics (next row); the best is kept whole. Each other album, best first, is removed whole only when every one of its files has a copy in one kept album proven by `duplicate_copies_required_proof`; otherwise it is kept whole too (`overlap_kept`, the groups `album_overlap_kept` when they remove nothing else: a deluxe edition with extra tracks, a partial copy, a weak proof). A later album may be removed for an album kept by overlap | `decide_albums` |
| Album ranking | Lossless share, then the mean effective bit rate of the lossy tracks (`duplicate_copies_quality_order` may put the integrity first), then the integrity (the worst verdict, then the share passing), the location priority, the folder fit (with `duplicate_copies_prefer_fitting_folders`), the share of reviewed tags, the mean name standardness, the shorter folder path. Each position counts with its best copy (a second copy in the folder does not lower the album). Mixed per-track quality never splits albums: the album with the better means is kept whole even where the other album's copy of one track is better on its own | `rank_albums`, `best_copies` |
| Within the kept album | Same-folder copies follow the per-track rule: the best copy of the track stays, a second copy may be removed (`album_copy_removed`); the album stays whole | `_group_decision` |
| All or nothing | A losing album is removed whole or not at all. When a group of it cannot be removed (its kept copy is damaged, a carry is refused, the copies are on different albums under `duplicate_copies_album_scope`), the album is kept whole (`blocked_kept`) and the groups are decided again. A removal preview refuses every group of a losing album when one of them is refused later (changed since the scan, playlists, recovery folder): `album_removal_blocked` | `apply_album_rules`, `_refuse_partial_albums` |
| Selection | `library.duplicates.remove.preview` / `.execute` (1-256 groups, 2-1,024 files): `group_ids` naming some of a losing album's groups take its other groups when they are within the named files (`album_extended`); an album only partly named (some files of either album missing from `paths`) is refused `album_split_selection`. The kept copies, each removed copy's successor and every album's decision are bound into the confirmation. Batch removals by `album_cluster_id`; the desktop does | `DuplicateCopyOperations._plan` |
| Audit pages | A page decides its albums with every copy of them: the look-alike clusters holding the albums' other tracks are compared too (`album_rules.context_clusters`, at most 2,000 or ten times the page); a page that cannot reach every copy leaves the album undecided (`album_context_incomplete`). The report holds the groups with album copies until every cluster is compared, then decides them together | `album_context` |
| Journal and playlists | Each removed copy's `library.delete` journal event names the copy it was removed for (`duplicate_kept_path`: a losing album's copy goes to the kept album's copy at that track), `duplicate_album_rule`, `duplicate_album_decision` and `duplicate_album_unit_id`; that copy is its Plex playlist successor and is synchronized with Plex | `_remove` |
| Sync backups | A copy under a sync tool's version or backup folder (at any depth: GoodSync `_gsdata_` / `_saved_`, Syncthing `.stversions`, Synology `#recycle` / `#snapshot`, QNAP `@Recycle` / `@Recently-Snapshot`, `$RECYCLE.BIN`, `RECYCLER`, NAS `.snapshot` / `~snapshot`, Time Machine `Backups.backupdb`) is `sync_backup_folder` in the folder fit, ranked last like a scrambled iPod folder (`duplicate_copies_rank_sync_backups_last`, with the folder fit on). It ranks after the audio and the location, so a better copy there still wins | `domain/duplicate_copies.sync_backup_folder` |
| Off | Retain full albums (`duplicate_copies_keep_whole_albums`) off: the per-track rule (documents show `album_rule: null`) | `AuditSettings.keep_whole_albums` |

<a id="duplicate-albums-removed-whole-0767"></a>
<a id="duplicate-albums-latest-removal-0768"></a>

## Albums past removals broke

`library.duplicates.albums.audit` (read-only) finds whole albums that duplicate removals broke. For
every journaled removal of a duplicates run, the folder is reconstructed as it was before the
removals: the files the inventory lists there now that are current or that a duplicates run removed
(a removed file's record stays `unavailable` with its tags). Whole albums are found in it with the
same rule.

Each album lists its removals (path, position, `run_id`, `operation_id` for `duplicates.restore`,
`restored`, `present_now`, `restorable`), the copy each was removed for and whether that copy was
`loose`, in another whole copy of the same album (`album_same`) or in another whole album
(`album_other`), its folder judged the same way. Optional `run_ids`, pages, or a JSON Lines report.

An album the album rule removed whole, as Retain full albums intends, is not broken. Each album has
a `removal_outcome` (what the removals did to it) and a `status` (what it is now):

| Album | `removal_outcome` | `status` now |
|---|---|---|
| Every position removed, each removal the album rule's whole-album removal (journaled `duplicate_album_decision` `album_removed_whole`) or made for a copy in a whole album (`kept_kind` `album_same` / `album_other`, also per-track removals that took every track for a whole album) | `removed_whole` | `removed_whole` while every position is still missing (intended; not counted as broken); `whole_again` once every track is back; `broken` when only some are restored |
| Some positions removed while others remain (a per-track split) | `broken` | `broken`; `whole_again` once every removed track is back |
| Every position removed, but a track went to a loose copy (`kept_kind` `loose`) or to a copy the inventory no longer lists (`unknown`, without the album rule's decision) | `broken` | `broken`; `whole_again` once every removed track is back |

Each position is judged by its latest removal. An earlier removal of a file that a later duplicates
removal removed again (for example a per-track removal, restored, then removed again by the album
rule) is `superseded` (`superseded_by` names the later one's `operation_id` and `run_id`); the
outcome is decided by each file's latest removal only, read from the whole journal, so an audit of
the early runs alone also sees the later removal, and lists it. Superseded removals stay listed,
flagged, and are not counted.

Each album adds `status_label`, `removal_outcome`, `removed_by_album_rule` (every removal the album
rule's whole-album removal) and `superseded_removal_count`; each removal the journaled
`album_rule` and `album_decision`.

The summary adds `albums_listed`, `albums_removed_whole`, `removals_removing_whole` and
`removals_superseded`. What the counts include:

- `albums_broken` (albums a removal broke, or broken now), `removals_breaking`, `by_kept_kind`,
  `albums_still_broken` and `removals_still_out` count real breaks only;
- `removal_count`, `kept_kinds`, `removed_by_album_rule`, `removals_breaking`, `by_kept_kind`,
  `removals_removing_whole` and `removals_still_out` count latest removals.

`next_action` suggests `duplicates.restore` only for a still-broken album. The desktop Broken
Albums view counts the albums removed whole apart ("N removed whole as intended (not broken)") and
lists them after the real breaks.

<a id="duplicate-format-classes-0785"></a>

## The best copy of each format class

By default, when duplicate copies include both compressed (lossy) and uncompressed (lossless)
files, the best lossy and the best lossless copy are kept and any other redundant copy is removed.
Different rips of one recording (another encoder, bit rate or format) never have identical audio
or the same fingerprint digest, are often not fingerprinted and seldom carry a reviewed recording
id, so without an acoustic comparison every such pair would stay `unproven`; matching fingerprints
prove them copies.

| Rule | Behaviour | Setting |
|---|---|---|
| Format classes | Lossless: FLAC, WAV, AIFF, APE, ALAC (an M4A whose codec is lossless), WMA Lossless. Lossy: every other format (MP3, MP2, AAC, Ogg Vorbis, WMA). Each copy shows `format_class` | — |
| One copy per class | When a group's copies include both classes, the best copy of each class is kept (`kept_paths` has two), ranked within its class by the usual order; every other copy is removed for the kept copy of its own class (`successor_path`; its playlist entries move there). The second kept copy is `decided_by: format_class`. Copies of one class keep one copy | [`duplicate_copies_keep_per_format_class`](settings/duplicates.md#setting-duplicate-copies-keep-per-format-class) (`per_format_class`; `single_best`: one copy per group whatever its class) |
| Whole albums | With Retain full albums, of whole albums holding the same songs the best lossless and the best lossy album are kept whole (an album's class is the class of most of its tracks); another album is removed whole only for a kept album of its own class; a loose copy is kept as its class's best only when no kept album has that class (`format_class_kept`) | the same |
| Matching fingerprints | Look-alikes (the same folded artist and title, bracketed labels aside) whose durations are within `duplicate_copies_duration_tolerance_seconds`, with the same version words and channel count, that no other proof links, are compared by their Chromaprint fingerprints (the stored one, else fpcalc measures one in memory, the first two minutes; nothing is stored; at most 200,000 per audit, look-alikes left unmeasured are `unproven`, `fingerprint_limit_reached`). Aligned within about 5 s over at least 30 s, a share of differing bits of at most 15 % proves them copies (`matching_fingerprint`); 30 % or more is another recording or performance (`keep_separate`, `fingerprint_differs`); between, they stay `unproven`. Matching fingerprints join groups closest first and only while every pair of the result agrees on duration, version and channels: six rips of Lenny Kravitz "Rock and Roll Is Dead" of 203.6 to 205.8 s all match, the 203.6 and 205.8 s rips differ by more than the tolerance, so five are copies and the 205.8 s rip stays apart (the firm proofs keep the group rule: a group with a disagreeing pair is not formed). Each matching proof names its `bit_error_rate`. Dave Matthews Band "Two Step" at 256, 224 and 128 kbps differ in 1.6-3.3 % of their bits; "Too Much" from the same album in 50 % | [`duplicate_copies_acoustic_match`](settings/duplicates.md#setting-duplicate-copies-acoustic-match) (`measure`; `stored`, `off`) |
| Summary | `kept_by_format_class`, `removable_by_format_class`, `groups_keeping_both_classes`; the audit's `acoustic` (`fingerprints_measured`, `fingerprints_compared`, `measure_limit`, `limit_reached`, `files_not_measured`) | — |

<a id="duplicate-quality-0788b"></a>

## The detailed duplicate-quality model

Copies of one format class can differ in much more than their bit rate: VBR against CBR, the
encoder, a transcode from a lossy source, decoder errors, clipping, loudness. With
[`duplicate_copies_quality_model`](settings/duplicates.md#setting-duplicate-copies-quality-model) `detailed` (default)
every copy has an **audio-quality profile**, and the copies of one format class (the per-class rule
and the whole-album rules are unchanged) pass the factors of
[`duplicate_copies_quality_factors`](settings/duplicates.md#setting-duplicate-copies-quality-factors) in order (default
`integrity`, `completeness`, `authenticity`, `resolution`, `bitrate`, `encoding`, `level`,
`fingerprint`). At each factor the copies outside the tie band of the best one drop out, so each
removed copy names the factor and both values: *removed MP3 192 kbps, 2627 non-conformant frames:
the kept copy has fewer decoder errors (no decoder error; this copy: 2627 non-conformant frame(s))*.

What is known counts (0.9.10). A copy without a decoded measurement is neither better nor worse at
that step, and the others are compared all the same: a third copy that nobody analysed never hides
the decoder errors, the wrong MD5 or the missing seconds of another one. When that copy would stay
in the end and an analysed, whole one would go, a person decides (`kept_copy_unmeasured`, below).

When every factor ties, the location priority and the usual tie-breaks decide; before the path, a
lossless copy that reaches more than 100 Hz higher
(`reach`, unless *Transcode sensitivity* is Off or the authenticity factor is taken out).

`basic` ranks the copies of a class by lossless, the inventory's bit rate and the integrity verdict,
exactly the ranking of [which copy is kept](#duplicate-copies-0761)
(`domain/duplicate_copies.rank_copies`).

| Part of a profile | What it holds | Where |
|---|---|---|
| Header facts | Codec; bit rate and its mode (CBR, VBR, ABR from the Xing/Info/VBRI header); encoder and preset (the LAME tag: version, `-V n` or `--preset`, its lowpass); sample rate, bit depth, channels and stereo mode; DRM (an `.m4p`, a protected M4A or WMA); a FLAC's MD5 signature. A few kilobytes read | `audio/quality_analysis.read_header` |
| Decoded facts | ffmpeg decodes to 16-bit PCM in memory: the spectral cutoff and how sharply it falls (FFT of 96 frames), energy above 22 kHz, the effective bit depth (ffmpeg `astats`), the stereo width, peak, RMS, integrated loudness and loudness range (EBU R128), dynamic range (DR meter), clipped runs a minute, DC offset, dropouts, silent gaps inside the track, an abrupt start or end, the decoded length, decoder damage and non-conformant frames, the FLAC MD5 check | `audio/quality_metrics`, `audio/quality_analysis.decode_profile` |
| Cache | Table `audio_quality_profiles` (migration 0073) keyed by the file's path, size and modification time and the analysis version (`audio-quality-v1`): a changed file is analysed again, an unchanged one never | `db/audio_quality_repository` |

| Factor | Steps, in order | Tie |
|---|---|---|
| DRM (always first) | A DRM-protected copy is never kept over an unprotected one of its class; a group of protected copies only still keeps one | — |
| `integrity` | The integrity verdict (pass or not audited, attention, a truncated final frame, a failure, damaged); decoder damage counted in classes (0-2, 3-20, 21-200, more: a stray header in a junk tail is minor), then non-conformant frames (0-10, 11-500, more: an old encoder's frames reading past their end), a FLAC MD5 mismatch worst. A FLAC whose MD5 matches and that decodes to its full length is whole, whatever the decoder reports (0.9.10) | the classes |
| `completeness` | No audio missing against the counted length (more than 1 s); no cut-off end or start on a copy more than 1 s shorter than the group's longest; fewer dropouts; fewer silent gaps inside the track | exact |
| `authenticity` | A lossless copy with an encoder's brick-wall lowpass (a drop of 25 dB or more) below its full band (93 % of the Nyquist frequency, at most 48 kHz's) by more than the sensitivity's margin loses to a lossless copy that reaches more than 1 kHz higher; when all end within 1 kHz of each other they tie | [`duplicate_copies_transcode_sensitivity`](settings/duplicates.md#setting-duplicate-copies-transcode-sensitivity) |
| `resolution` | Real stereo over mono content (a side signal below -50 dB); the real bit depth times sample rate of lossless copies (a 24-bit file holding 16 bits counts as 16-bit, and a copy with such empty bits or an empty upper range loses to an equal one without; a 96 kHz file whose content ends below 24.5 kHz, or at a brick wall below 26.5 kHz, counts as the 44.1 or 48 kHz it was made from); the sample rate class of lossy copies (44.1 kHz and more, 32 kHz, less) | exact |
| `bitrate` | Lossy: the effective bit rate as an MP3's ([`duplicate_copies_quality_codec_equivalence`](settings/duplicates.md#setting-duplicate-copies-quality-codec-equivalence): AAC and Vorbis 130 %, Opus 160 %, MP2 70 %), with the VBR credit under `comparable`, never more than a suspected transcode's source; lossless: a rate under 20 % of the PCM rate (mono, silence or a transcode) loses | [`duplicate_copies_quality_bitrate_band_percent`](settings/duplicates.md#setting-duplicate-copies-quality-bitrate-band-percent) (10 %) |
| `encoding` | VBR or ABR over CBR ([`duplicate_copies_quality_vbr_preference`](settings/duplicates.md#setting-duplicate-copies-quality-vbr-preference)); the encoder tier (3: LAME `-V 0`-`-V 3`, `--preset standard`/`extreme`/`insane` or 256 kbps and more; 2: another LAME setting, a known AAC, Vorbis or Opus encoder; 1: unknown; 0: FAAC, Xing, LAME before 3.90, BladeEnc, Shine); no upconversion (a lossy cutoff far below what its claimed bit rate keeps); a FLAC with an MD5 signature | exact |
| `level` | Not a quiet rip (more than [`duplicate_copies_quality_quiet_margin_lu`](settings/duplicates.md#setting-duplicate-copies-quality-quiet-margin-lu) below the group's median loudness); not clipped ([`duplicate_copies_quality_clipping_per_minute`](settings/duplicates.md#setting-duplicate-copies-quality-clipping-per-minute) clipped runs a minute or more); more dynamic range ([`duplicate_copies_quality_dr_margin_db`](settings/duplicates.md#setting-duplicate-copies-quality-dr-margin-db) ties); no DC offset (over 1 % of full scale) | the settings |
| `fingerprint` | The copy whose Chromaprint fingerprint differs least from the group's other copies (bit error rate, when the audit compared them) | 5 % |

**Files made from a lossy file** (0.9.9). A lossless file known to come from a lossy one ranks as
its source: its class is lossy, its codec and bit rate are the source's, and its own bit depth and
sample rate don't count (`domain/duplicate_copies.ranked_as`). Every ranking uses this one rule:
the basic and the detailed model, whole albums, the look-alikes, the intake inbox, the re-audit of
past removals and the target of a removed copy's playlist entries.

- **From the journal** (`application/audio_origins`, `db/audio_origin_repository`). A finished
  conversion that wasn't undone names its source. The file is followed through the inventory's path
  history, the journaled bytes of later writes, further conversions between lossless formats, and,
  for a file moved outside BeatNeat, its size and modification time.
- **The lasting mark.** Since 0.9.9 a conversion from a lossy source journals `made_from` (codec,
  bit rate, its mode, sample rate) and, for a FLAC file, the MD5 and the length of its audio from
  STREAMINFO. So the file is still known after another program wrote its tags. Older entries take
  the source's facts from the inventory, else from its size and length.
- **What counts as certain.** The size and the modification time are the ones BeatNeat's own writes
  left, or a FLAC file states the journaled audio checksum. Otherwise the origin is only possible:
  the file stays lossless and may hold the group (below).
- **Never from the measured audio.** An old recording ends as early as a converted MP3, so a cutoff
  changes no file's class.
- **When conversions disagree.** Several conversions can fit one file and name different sources.
  Then the origin is only possible too, and the lowest bit rate counts.
- **Two more steps**, compared only when such a file is in the group. `origin.source` comes first:
  a file never beats its own source. `origin.original` comes after `bitrate`: of two equal copies,
  the one not made from another file is kept.

**Copies from the Sound workshop** (0.9.11).
- The journal says what was done to a copy, and so does the note `BEATNEAT_SOUND` in its tags. The
  note helps where no journal knows the file, as in a new database. It can only lower a rank.
- A file made from a lossy one counts as that file, also when it is lossy itself: the lower of the
  two bit rates counts.
- A copy with a changed or enhanced sound ranks below every copy with its own sound. This is the
  step `origin.sound`, right after `origin.source`. An MP3 of a FLAC file is a plain MP3.
- `duplicate_copies_sound_workshop` = `leave_alone` (the default): a copy that you made of a song
  takes no part in the ranking and is kept. The group shows it as "Your copy of …", and only you
  can tick it. This holds while its original, or another copy of the song in the group, is there.
- `like_any_other`: the steps above decide.

**Held for a person** (0.9.9). A group whose kept copy isn't proven better removes nothing. These
codes in `not_removable` say why:

| Code | When |
|---|---|
| `kept_copy_flawed` | 0.9.10: the kept copy is known to be damaged and a copy known to be whole would go, because another factor, such as the bit rate, comes first in your settings. Damaged means a failed integrity check, more than two decoder errors, a wrong FLAC MD5 or more than a second of audio missing. Decoder errors do not count in a FLAC whose MD5 matches and that decodes to its full length. |
| `kept_copy_unmeasured` | 0.9.10, *Detailed* only: nobody analysed the kept copy, and an analysed, whole copy would go for it. Analyse the audio, then compare again. |
| `kept_copy_lossy` | A lossless copy would go for a lossy one. When that happens to one song of an album, the whole album stays (`album_removal_blocked`). |
| `kept_copy_origin_unclear` | The kept lossless copy may come from a lossy file, and a removed copy would win if it did. Either another program changed it since its conversion, or its audio ends early (transcode signs, below) and the removed copy isn't measured to end within 1 kHz of it. Or both copies count as lossy, BeatNeat made one of them, and the removed copy would win by the known bit rates: only a measured cutoff favours the kept one, and the recording itself may end there (*Detailed* only). |
| `kept_copy_detail_unproven` | The kept copy beats a lossless copy only by a higher bit depth or sample rate, and no decoded profile shows that the detail is real. |
| `sound_changed_copy` | The Sound workshop changed the sound of one of the two copies, and nothing else says which one is better: the changed one would stay for a file it wasn't made from, or a lossless one would go for a lossy one. |
| `own_copies` | Nothing else is in the group but copies that you made, and the setting leaves them alone. |

Two copies that hold the same encoded audio (`identical_file` or `identical_audio`: the same
checksum in both files) are never held. An equal fingerprint, or equal sound after decoding, isn't
enough for that. Your own choice of the kept copy isn't held either, for the copies it decides; the
group's other copies are still checked. A re-audit leaves the past removal as it is in all these
cases.

**Transcode signs.** The cutoff is the frequency above 8 kHz where the averaged spectrum falls most
sharply. A lossless copy of 44.1 or 48 kHz keeps content to at least 93 % of its Nyquist frequency
(20.5 kHz at 44.1 kHz); an MP3 keeps what LAME's lowpass for its bit rate keeps (its LAME tag's own
lowpass when there is one; 17 kHz at 128 kbps, 18.5 kHz at 192, 19.7 kHz at 256), 1 kHz less for
older encoders.

A brick wall lower than expected by more than the margin (`conservative` 3 kHz, `balanced` 2 kHz,
default, `aggressive` 1 kHz; `off` never) is a transcode sign. A lossy copy then counts as the bit
rate its cutoff implies (16 kHz: 128 kbps, 18.5 kHz: 256 kbps). For a lossless copy it is a hint
only: it stays lossless (`domain/lossy_origin.early_end`). Example: an MP3
that claims 192 kbps but whose audio stops at 12.8 kHz (about 80 kbps) loses to a LAME
`--alt-preset standard` VBR copy of 209 kbps (counted 261 with the VBR credit).

**VBR over CBR.** With `comparable` (default) a VBR or ABR copy's average bit rate counts
[`duplicate_copies_quality_vbr_credit_percent`](settings/duplicates.md#setting-duplicate-copies-quality-vbr-credit-percent)
(25 %) more, so LAME `-V 0` at 245 kbps (counted 306) beats CBR 256 kbps and ties CBR 320 kbps
within the 10 % band, a tie the `encoding` factor's VBR step then gives to the VBR copy; `tie_only`
gives VBR only a bit rate tie; `off` has no preference.

**Whole albums** (Retain full albums). The detailed model aggregates the track profiles per album:
DRM tracks, the lossless share, then per factor the shares of intact, complete and authentic
tracks and of tracks without clipping (deciding only when the shares differ by more than 25 %, so
one damaged track of ten never sends a better album away; an album with a track that nobody
analysed is neither better nor worse at a measured step), the mean real resolution, the lowest
sample rate class, the mean effective bit rate (the bit rate band), the share of VBR tracks and the
mean encoder tier, a quiet album and the mean dynamic range; then the location, folder fit,
reviewed tags, standard names, how high the lossless tracks reach on average (more than 100 Hz
apart) and the shorter folder path.

**Where the profiles come from.** `library.audio_quality.missing` analyses the files of a scope
once and caches their profiles
([`duplicate_copies_analysis_enabled`](settings/duplicates.md#setting-duplicate-copies-analysis-enabled), `_seconds`,
`_workers`, `_skip_folders`); a duplicates audit or preview reads the cache, and for a
copy without a cached profile
[`duplicate_copies_analysis_on_preview`](settings/duplicates.md#setting-duplicate-copies-analysis-on-preview) decides:
`headers` (default) reads its header in memory (a cluster's copies side by side, 8 at once),
`decode` also decodes up to `duplicate_copies_analysis_preview_max_files` copies in memory, `off`
uses the inventory's facts. A preview never stores a profile, and an execute compares the copies
with the same profiles its preview used (a process memo of 50,000), so the confirmation still
matches.

<details>
<summary>Calibration: the measurements behind the defaults (51 sample files)</summary>

| Measurement | Result |
|---|---|
| Cost per file | Header facts 0.002 s; a whole-file decode median 2.0 s (mean 2.1, at most 6.2 for a 60 MB FLAC); three 60 s windows median 1.0 s; reading a NAS share 73 MB/s |
| Header facts over a share | 37 ms median, 46 ms mean, 168 ms at most a file: a preview reads a cluster's headers 8 at once; the cached profiles of `library.audio_quality.missing` avoid them |
| Throughput | Worker processes (`duplicate_copies_analysis_workers`): 1 analysed 0.53 files a second, 3 (default) 1.18, 6 2.05, 8 2.51; threads did not help (3 threads 0.57: the measurements hold the GIL) |
| Clipped runs a minute | 31 files 0, most others 0.3-41 (a lossy decoder's overs of loud masters), two brick-walled masters 330 and 682: the default 50 separates them |
| Transcode signs | 2 of 51: an MP3 claiming 192 kbps with a 12.8 kHz cutoff (80 kbps), an MP3 `-V 1` of 218 kbps with a 16.6 kHz cutoff (160 kbps); no lossless file |
| Decisions | 14 groups of copies ranked by both models: 13 the same, 1 changed (a 160 kbps MP3 with 4,467 non-conformant frames lost to its clean 128 kbps copy; put `bitrate` before `integrity` to keep the bit rate first) |

</details>

## Remasters in duplicate quality

Duplicate quality ranks a remaster higher: among copies of one recording, a remaster wins a
measured tie, before the location
([`duplicate_copies_quality_remaster`](settings/duplicates.md#setting-duplicate-copies-quality-remaster), Settings > Duplicates > Audio quality). It belongs to the same rule as the remaster-outtake date
(`album_choice_remaster_outtake_date`): an outtake first released on an album's remaster takes the
album with its original date.

<a id="duplicate-reaudit-0788b"></a>

## Re-auditing past removals

Copies removed under the basic ranking can be ranked again with today's settings.
`library.duplicates.reaudit.preview` (read-only) ranks each past removal group again: the copy kept
then (a current Library file) against the copies removed for it, which wait in managed recovery and
are compared by their inventory facts and their profiles, analysed read-only where they sit
(`library.audio_quality.missing` with `scope` `past_removals`). `library.duplicates.reaudit.execute`
carries out a confirmed preview.

| Verdict | Meaning | The execute |
|---|---|---|
| `swap` | A removed copy now wins its format class | Restores it (`duplicates.restore`: verified, never overwriting), then removes the copy kept then through `library.duplicates.remove.preview`/`.execute` (proofs, album rules, metadata and playlist carry, managed recovery, the Plex sync) |
| `restore_keep_both` | A removed copy now wins, but the copy kept then must stay: it is in a whole album and the removed copy was loose (Retain full albums), or it is the best copy of the other format class | Restores the removed copy; both stay |
| `album_swap` | A whole album removed whole for another whole album now ranks first | Restores every track of it; the album kept then is removed whole only when every track has a proven copy in the restored album |
| `different_recording` | The removed copy's fingerprints (its last identification run's print against the kept copy's) show another recording, or the same take in another mix under [`duplicate_copies_other_mix`](settings/duplicates.md#setting-duplicate-copies-other-mix) | Restores it; both stay |
| `kept` | The decision stands | — |
| `needs_analysis` | A copy has no decoded profile and `require_analysis` is on (default) | — |
| `already_restored`, `recycle_bin`, `recovery_missing`, `recovery_changed`, `target_occupied`, `no_inventory_record`, `kept_copy_missing`, `kept_copy_changed` | Cannot be re-audited (counted in `not_listed`) | — |

The execute plans again with the same arguments and refuses a changed plan, fingerprints the
restored copies again (a removal cleared the record's fingerprint, the proof the removal needs) and
journals its removals under the re-audit's `run_id`. Whatever the duplicates removal refuses stays
with both copies in the Library, never neither. `library.duplicates.restore` with that `run_id`
undoes the swap.

## Duplicate ranking and proof, and the reviewed list of swaps

The music-loss audit of 2026-11-21 found 1,764 past removals that kept a clearly lower-quality copy
(a 192 kbps copy with a cut-short last frame removed for a clean 128 kbps one) and 17 that removed
another recording proven only by the same reviewed recording. The corrected rules:

| Rule | What happens | Setting |
|---|---|---|
| Repairable findings | A copy whose only integrity findings are repaired losslessly (a truncated final frame, a wrong duration header) counts as repaired when it is clearly better than every clean copy of its format class: a bit-rate gap of at least the set steps of the MP3 ladder (32 ... 128, 160, 192, 224, 256, 320 kbps; the MP3-equivalent rate, outside the tie band), or no transcode signs where they all have them. It is kept and repaired with the removal; when every factor ties, the copy that needs no repair wins. Lossless always comes before lossy. | [`duplicate_copies_repairable_defects`](settings/duplicates.md#setting-duplicate-copies-repairable-defects), [`duplicate_copies_repair_bitrate_steps`](settings/duplicates.md#setting-duplicate-copies-repair-bitrate-steps), [`duplicate_copies_repair_over_transcode`](settings/duplicates.md#setting-duplicate-copies-repair-over-transcode), [`duplicate_copies_repair_kept_copies`](settings/duplicates.md#setting-duplicate-copies-repair-kept-copies) |
| Per-format rule in a kept album's folder | A copy of the other format class in a kept album's folder (an MP3 beside the album's FLAC files) that ranks better than the copy kept in its class's whole album is kept too (`class_copy_kept`), like a better loose copy | [`duplicate_copies_keep_per_format_class`](settings/duplicates.md#setting-duplicate-copies-keep-per-format-class) |
| Proof | Files of the same reviewed recording are copies only when their fingerprints agree (a match within the match rate, or the segmented comparison's median stretch); without fingerprints they are unproven (`recording_unconfirmed`), with differing ones kept apart (`fingerprint_differs`, `other_mix`) | [`duplicate_copies_recording_proof`](settings/duplicates.md#setting-duplicate-copies-recording-proof), [`duplicate_copies_other_mix`](settings/duplicates.md#setting-duplicate-copies-other-mix) |
| Integrity of a removed copy | Its record forgets its integrity verdict and fingerprint at the removal: a removal records the verdict (`duplicate_removed_integrity`), and the re-audit reads older removals' verdicts from their recorded quality reason | — |
| One item per kept copy | The past removals made in favour of one kept copy (followed through later removals and renames) are judged together; only the best removed copy is restored; a removal restored since is a current copy, compared and never removed | — |
| Album replacements | Each kept track is followed through later renames and removals with matching identities. The re-audit compares historical whole albums that reach the same current album together and proposes at most one historical album for restoration. The current album stays whole if the restore lacks a replacement for any track. The normal duplicate checks verify the copies after restoration. | — |
| The reviewed list | `library.duplicates.reaudit.propose` records each actionable item (database table `duplicate_swap_proposals`, migration 0095): new ones `proposed`, unchanged ones keep their decision, changed ones proposed again, ones no longer actionable `stale`; `.decide` approves, rejects or reopens; `.execute` carries out only approved proposals whose plan is unchanged and marks them `applied` or `failed` | [`duplicate_reaudit_execute`](settings/duplicates.md#setting-duplicate-reaudit-execute) |

## The re-audit of past removals: no churn

The duplicate re-audit (the audio-quality re-audit of past removals) proposes swapping a past
removal when the removed copy now ranks first. It leaves out swaps that would only churn:

| Rule | What happens | Setting |
|---|---|---|
| Tie-break swaps | A past removal whose removed copy ranks first only by a tie-break (location, folder fit, tags, standard name, reach, path) is `tie_break_only` | [`duplicate_reaudit_skip_tie_break_swaps`](settings/duplicates.md#setting-duplicate-reaudit-skip-tie-break-swaps) (on) |
| Truncated final frames | A past removal whose removed copy ranks first only because the kept copy has a truncated final frame (counted as repaired while `truncated_frame_handling` repairs, since the next write repairs it) is `truncated_frame_only` | [`duplicate_reaudit_skip_truncated_frame_only`](settings/duplicates.md#setting-duplicate-reaudit-skip-truncated-frame-only) (on) |
| Counting | Both are counted under `skipped` and `not_listed` (not listed as items) and never restored | as above |
| Restored copies | A copy the re-audit restores comes back with its old raw tags unless the removal carried the reviewed metadata onto it: the execute lists it under `needs_research` (count, paths, a `library.deep_research` next step) and flags its item (`needs_research: true`) | — |

<a id="duplicate-user-data-0798a"></a>

## A removed duplicate's user data

Removing the lesser copy must not lose what a listener gave it: its playlist entries, collections,
stars, plays or tags. So before any copy is removed, its Plex user data and file rating frames are
read and carried to a retained copy. Plex keys a listener's rating, play count, last-played time and
skips by the item's guid: copies matched to one `plex://` guid share them, `local://` items and
differently matched copies keep their own, and Plex's `autoEmptyTrash` deletes them with the removed
item.

Collections and labels are tags of the item itself, never shared. Each behaviour is a setting (see
[Settings in detail](../business-logic.md#settings-in-detail)).

| Step | Rule | Setting |
|---|---|---|
| Whether a removal carries user data | Before any copy is removed, each removed copy's Plex user data and file rating frames are read, recorded in its removal journal (`duplicate_user_data`) and carried to a retained copy. A group whose user data cannot be carried is refused (Plex does not answer: `user_data_unreadable`; the retained copy is not in Plex: `user_data_target_not_in_plex`; frames unreadable: `user_data_file_unreadable`; the retained copy cannot be written: `user_data_write_refused`), or removed anyway with a report, or nothing is read | [`duplicate_copies_carry_user_data`](settings/duplicates.md#setting-duplicate-copies-carry-user-data) (`carry_or_refuse`; `carry_best_effort`, `off`) |
| Which retained copy receives it | The copy the removed copy's playlist entries go to, or the copy it was removed for | [`duplicate_copies_user_data_target`](settings/duplicates.md#setting-duplicate-copies-user-data-target) (`playlist_target`; `same_class`), `duplicate_copies_playlist_target` |
| Rating | The kept copy's own rating stays and the removed copy's is given only where there is none; or the higher; or the removed copy's. Plex ratings and each player's file frame alike | [`duplicate_copies_user_data_rating`](settings/duplicates.md#setting-duplicate-copies-user-data-rating) (`prefer_kept`; `prefer_highest`, `prefer_removed`) |
| Plays | The removed copies' plays are added (one per distinct guid), or the larger count kept, or none. Plex has no setter: each play is one `/:/scrobble` (at most 1,000 per retained copy) and Plex sets the last-played time to the carry's time (the removed copy's own time stays in the journal) | [`duplicate_copies_user_data_play_counts`](settings/duplicates.md#setting-duplicate-copies-user-data-play-counts) (`add`; `highest`, `off`) |
| Skips | Recorded and reported (`skips_not_carried`): Plex has no endpoint that adds skips | fixed |
| Plex tags | Collections and labels (always a listener's) and the moods and genres Plex marks as user-edited (the field is locked); a database backup cannot say which mood a listener added, so from a backup only collections and labels; styles live on albums and artists and are never carried | [`duplicate_copies_user_data_tags`](settings/duplicates.md#setting-duplicate-copies-user-data-tags) (`user_added`; `collections_labels`, `all`, `off`) |
| A shared Plex identity | A removed copy matched to the retained copy's guid gives only its tags (its rating and plays live on there) | fixed |
| File frames | ID3 POPM per player (Windows Media Player, MediaMonkey), PCNT, TXXX RATING / FMPS_Rating / FMPS_Playcount; Vorbis RATING, FMPS_RATING, FMPS_PLAYCOUNT; MP4 `rate` and the iTunes freeform RATING / FMPS atoms (`rtng` is the content advisory, never a rating); WMA WM/SharedUserRating and FMPS. Within one tag system, by player: a frame the kept copy lacks is added, one it has merges by the rating and play-count rules; between tag systems: the removed copy's best rating and largest play count as the kept format's FMPS frames | [`duplicate_copies_user_data_file_frames`](settings/duplicates.md#setting-duplicate-copies-user-data-file-frames) (`same_or_fmps`; `same_format_only`, `off`) |
| The write | The frames go through the normal journaled metadata transaction (verified backup, staged copy, verification, the preservation invariant managing exactly the planned identities): in the group's metadata carry when it writes the same copy, else a frames-only write whose backup is kept (Undo restores the file) | [`frames_only_backup`](settings/safety.md#setting-frames-only-backup) (`retain`) |
| A carry that fails during the removal | Under `carry_or_refuse` the group's copies stay and what the carry applied is undone at once (`user_data_carry_failed`) | `duplicate_copies_carry_user_data` |
| Undo | `library.duplicates.restore` and `library.recovery.restore` undo the carries: the rating goes back when the retained copy still has the carried one; the play count is set back with `/:/unscrobble` and one scrobble per play the copy had of its own (plays made since are kept; its last-played time becomes the undo's); added tags are removed and the field's lock restored; a frames-only write is restored from its backup | `undo_metadata_carry` (a request option) |
| The restored copy's own values | Plex lists a restored copy as a new song. Every restore tells Plex to read the folder. Once Plex lists the copy, it gets back what its removal recorded: the rating when Plex shows none, the plays when it shows none, the tags it lacks, and its places in playlists (in the place of the retained copy when that had taken it). What Plex still knows or a listener set since stays. A Plex that needs longer is asked again in the background for two days, also after a restart; Activity shows that. After that the values follow with the copy's next synchronization | fixed; the places: `plex_playlist_carry` |
| Undo of a restore | `library.recovery.restore.undo` gives the carry back before the song leaves: the rating when the retained copy still has what the restore left, the plays on top of its own, the tags and the file frames; several carries to one copy go back oldest first. What the song got in Plex after the restore goes along. Removals that share a carry go back together or not at all; a carry that can't be given back keeps its songs | newer data that can't go along: `duplicate_copies_carry_user_data`; the rest is fixed |
| Past removals | `library.duplicates.user_data.audit` compares the journaled removals not restored since with a Plex database backup (and older backups for the copies it lacks; read-only, immutable; mapped with `plex_windows_root` / `plex_server_root`) and the removed copies' frames in managed recovery; `.restore.preview` / `.execute` carry each retained copy's lost data like a removal; `.restore.undo` takes a run back. A bare backup file name is looked up in Plex's database folder (the live database's own names are refused there) | the settings above, [`plex_database_folder`](settings/plex.md#setting-plex-database-folder) |
| A Plex outage during a duplicates batch preview | `user_data_unreadable` is transient like `playlists_unreadable`: never remembered as a standing refusal, counted in the "Plex unavailable" headline, and the batch preview pauses while Plex does not answer (resumed when it answers) | [`duplicates_plex_outage`](settings/duplicates.md#setting-duplicates-plex-outage) (`pause_and_resume`; `refuse`) |

The journal `duplicate_user_data_events` (migration 0079) records each carry: `STARTED` with what
each removed copy and the retained copy held, then `CARRIED`, `PARTIAL` or `FAILED`, and `UNDONE`
or `UNDO_FAILED`. The Plex API acts for the account of the Plex token (normally the server's admin
account); a backup's other accounts are reported, and `account_id` restores another account's data
to the token's account.

## The user-data audit and restore: speed and isolation

The audit and restore of past removals' user data (`library.duplicates.user_data.audit`,
`.restore.preview` / `.execute`) read a Plex database backup and the retained copies' Plex data. A
large removal history against a large backup on a hard disk is slow, so the expensive reads are kept
and reused, and one failing file never fails the run.

| Rule | Behavior | Setting |
|---|---|---|
| Backup reads | A Plex database backup is read once per identity (path, size, modification time, account, folder mapping) and kept while the server runs, so a later call for the same or fewer files is answered from memory; `off` reads it every time | [`duplicate_user_data_backup_cache`](settings/duplicates.md#setting-duplicate-user-data-backup-cache) (`server_lifetime`; `off`) |
| Plex lookups | The retained copies' current Plex data are read by the backup's rating keys, 100 per request, each kept only when its media part is still the copy's file (confirmed by path); the others get the path lookup. `paths` looks each copy up by its path (a `file=` query costs Plex a pass over every media part) | [`duplicate_user_data_live_lookup`](settings/duplicates.md#setting-duplicate-user-data-live-lookup) (`backup_keys_first`; `paths`) |
| Parallel reads | The files on the share are checked or read this many at once (the recovery frames are kept per file) | [`duplicate_user_data_read_workers`](settings/duplicates.md#setting-duplicate-user-data-read-workers) (8; 1-32) |
| The execute | Reuses the preview's bound plan when nothing it depends on changed (the backups, the account, the runs, the settings and the removal and carry journals' high-water marks): no second planning pass, but every target's current Plex data is read (100 per request) and must still be what the plan saw (`target_changed_since_preview` otherwise), and a frames write still checks its file, before anything is written. `replan` plans everything again first | [`duplicate_user_data_restore_plan`](settings/duplicates.md#setting-duplicate-user-data-restore-plan) (`reuse_preview`; `replan`) |
| The inventory's spelling | The restore plans retained copies with the inventory's spelling of their paths, not the removal journal's, which can differ after a case-only rename ("Reflections Of My Life" to "Reflections of My Life") | **fixed** |
| A refusal leaves only that file out | The isolated writer records each file's decision and snapshot on its own: a refused one is `decision_refused`, a file changed since the preview `changed_since_preview`, an unreadable one `source_unreadable`, and the other files are written | **fixed** |

<a id="findings-after-0799-0800"></a>

## Duplicates passes: the audit, standing refusals, receipts and stale reports

A duplicates pass is the audit (`library.duplicates.audit`), a batches preview over its report, and
the planned removal. These rules keep the audit's counts equal to what a removal really does, keep
refused groups out without re-previewing them, and make each receipt say what was carried to the
kept copy.

| Rule | Behavior | Setting |
|---|---|---|
| The audit counts what a pass removes | The audit applies `duplicate_copies_album_scope` (`same_album`) as the removal does: a group whose copies are on different albums is `kept_by_album_scope`, with its `albums` (album, album artist, folders, copies) and no `remove_paths` (`album_scope_paths` names what the scope keeps), counted apart in the summary. The removal's own plan stays the same. `copies` reports such a group as `copies` with `not_removable` `different_albums` and its `remove_paths` | [`duplicates_audit_album_scope`](settings/duplicates.md#setting-duplicates-audit-album-scope) (`kept_by_album_scope`; `copies`) |
| Standing refusals are skipped, not previewed again | A remembered group refusal is checked with every member of the group: the members the call did not name are read from the Library database (no file is read). The batches preview counts the skipped groups in `standing_refusal_summary` (groups, files, by code, one line). With `named_only`, a remembered refusal stands only when the call names every member; otherwise the group is previewed (and refused) again | [`duplicates_standing_refusal_members`](settings/automation.md#setting-duplicates-standing-refusal-members) (`all_members`; `named_only`) |
| Outage refusals expire | `playlists_unreadable` and `user_data_unreadable` are transient and never recorded as standing refusals; an older record of such a refusal is removed from the refusal memory as a batches preview reads it (`expired_transient_refusals`), and the group is planned again, so it no longer keeps its group out of every plan; no migration. `keep` lets such records stand until their age passes | [`duplicates_transient_refusals`](settings/automation.md#setting-duplicates-transient-refusals) (`expire_on_read`; `keep`) |
| Duplicates during a Plex outage | Plex's playlists cannot be read, so removed copies' playlist entries could not be carried. The duplicates batches (`library.duplicates.remove.batches.preview` / `.execute`) say "Plex unavailable" first and pause (`stop_reason` `plex_unreachable`) until Plex answers; the server resumes the run, like a tranche job's Plex outage. `playlists_unreadable` is never a standing refusal. `refuse` refuses every group `playlists_unreadable`, the result still starting with "Plex unavailable" | [`duplicates_plex_outage`](settings/duplicates.md#setting-duplicates-plex-outage) (`pause_and_resume`; `refuse`) |
| The receipts show the user-data carry | Each group of `library.duplicates.remove.execute` and of each batch of `.batches.execute` says what it carried to the kept copy (`user_data_carry`: ratings, plays, playlists with their target, collections, labels, other Plex tags, file frames, the carries' states, or "nothing to carry", in one `summary` line) and the run id the carries are journaled under; each batch names `user_data_journal_run_id`. `ids_only` lists only each group's `user_data_carry_ids` | [`duplicates_receipt_user_data`](settings/duplicates.md#setting-duplicates-receipt-user-data) (`per_group`; `ids_only`) |
| A planned run's carries are found by its id | The carries of a planned run are journaled under each batch's own run id; each carry's journal entry therefore names `duplicates_run_id` and `duplicate_batch_run_id`, and `library.duplicates.user_data.journal` takes `duplicates_run_id` (a removal's or a planned run's id) | — |
| A stale report says so | When at least `duplicates_report_stale_percent` (50) of the paths a batches preview names are no Library files (they come back in `not_current_inventory`), the preview puts `report_stale` first: the newest duplicates report's age, the share of paths gone and "run library.duplicates.audit again". 0 never says so | [`duplicates_report_stale_percent`](settings/automation.md#setting-duplicates-report-stale-percent) |
| Numbered titles | The numbered titles of the repeated-title rule (`title_repeat_suffix`: "(2)", "(3)" on a title repeated inside one album or show) are distinct performances and stay apart (`numbered_title`) in the duplicates audit and removal unless their audio is identical (a real copy of the file); `copy_marker` reads a trailing " (N)" as a file manager's copy marker, and a fingerprint or recording proof groups the files | [`duplicate_copies_numbered_titles`](settings/duplicates.md#setting-duplicate-copies-numbered-titles) (`distinct_performances`; `copy_marker`) |

<a id="production-fixes-0787"></a>

## Components larger than one batch

A planned duplicates removal (`library.duplicates.remove.batches.preview`) packs look-alike copies
and the whole albums they touch into components that are never split. Mixed folders and yearly
chart collections whose every track is also on its artist's album can link thousands of albums
into one component far larger than a batch (at most `duplicates_batch_max_files`, 1,024 files,
and `duplicates_batch_max_groups`, 256 groups). Such a component is split along its whole albums
into batches of its own
([`duplicates_batch_oversized`](settings/automation.md#setting-duplicates-batch-oversized) `split_by_album`, the
default); `refuse` sets it aside in `oversized` (`component_too_large`) and plans none of it.

| Step | Rule |
|---|---|
| Atoms | The tracks of one whole album are never split; a loose copy is an atom of its own. An album larger than one batch by itself is reported `album_too_large`, not planned |
| One album's copies first | Atoms of one album and album artist that share a duplicate group (an album in the main library and its device backup, the album's loose copies in a mixed folder) are joined while they fit one batch |
| Batches | Each batch grows from the first unplanned album (path order) to the album sharing the most duplicate groups with it (more when it completes a group), within `duplicates_batch_max_files` and `duplicates_batch_max_groups` (counting every group that touches the batch). A batch with room and no neighbour that fits takes the next albums in path order |
| Groups across batches | A group whose albums land in different batches (`group_spans_batches`; `group_albums_exceed_batch` when its albums alone exceed a batch) is decided by [`duplicates_batch_split_groups`](settings/automation.md#setting-duplicates-batch-split-groups). `refuse` (default): the group is refused and its files are held in every batch (named, so their albums stay whole, but never grouped, kept or removed; an album holding one is not removed whole in the run). `plan_parts`: each batch plans the copies it holds and removes a copy only for a copy kept in the same batch |
| A preview with more groups | A split batch whose preview finds more proven groups than the 256 a batch takes is split again along its albums with half the group limit |
| Reported | `oversized_summary` (components split, their files and groups, batches, groups spanning batches, refused or planned in parts, held files, the whole albums of the split components and those holding a held file, components and albums not planned) and `attention` sentences in the preview. The plan binds the summary into its first batch, so the run's result repeats it (`oversized_summary`, `batches_from_split_components`, `held_files`) |

- A split batch's preview and execute are the same `library.duplicates.remove.preview` and
  `.execute` as any batch's; the held paths are bound into its confirmation and the plan's.
- The plan of a scope within the limits is unchanged (the same confirmation IDs).
- The trade-off: with `refuse`, a large split component can hold files in most of its sets of one
  album's copies, so most whole-album removals wait; with `plan_parts` none is held.

| Setting | Default | Choices |
|---|---|---|
| `duplicates_batch_oversized` | `split_by_album` | `refuse` |
| `duplicates_batch_split_groups` | `refuse` | `plan_parts` |

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Previous: [Artwork and covers](artwork-and-covers.md) · Next: [Lossless conversion and file formats](lossless-conversion-and-file-formats.md)
