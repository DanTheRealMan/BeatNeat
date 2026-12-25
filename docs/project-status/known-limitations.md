# Known limitations and caveats

**[Project status](../project-status.md)** · Previous: [Security and transaction behavior](../project-status.md#security-and-transaction-behavior) · Next: [Roadmap and backlog](../project-status.md#roadmap-and-backlog)

These limits affect what BeatNeat can verify, change or recover. Report unexpected
behavior with the version, synthetic steps and the safety impact. Leave out personal
paths, music, database contents and credentials.

## Upgrading

Make a verified database backup **before updating**. [Going back](../beatneat-upgrade.md#going-back)
to an older program version needs that backup and loses changes made since then.
An ordinary database backup covers the main database alone.

## Library and file checks

If someone replaces a song and then adds a cover in BeatNeat, the recording
check protects a waiting proposal as well as an approval. When the old song
has no usable fingerprint, BeatNeat cannot compare the two recordings.
Listen to the current file before approving it individually.
The check can miss a replacement that preserves size and modification time, or
two recordings with identical first 120 seconds and matching lengths.

- **Intake folder aliases.** A Windows mapped drive matches its corresponding UNC path. An
  unrelated spelling of the same network share, such as an IP address instead of its host name,
  may need its own entry in Intake folders. Saving a drive, share or library root warns that the
  whole tree under it will be managed by hand.
- **Unconfirmed measurements.** Filters and smart playlists can still use an earlier
  [tempo or key](../user-guide/tools.md#tempo-and-initial-key-estimates) when a new
  measurement is inconclusive. BeatNeat won't offer to write the earlier value.

- **Outside changes in Library.** This optional view needs an earlier indexed snapshot and a later
  scan. It uses indexed size and modification time without hashing the whole library. A verified
  export with an older journal matches by size and SHA-256 when its original modification time is
  unavailable. The scan cannot distinguish a timestamp-only edit to those older export bytes.
- **An extra copy after a stopped Apply.** If BeatNeat cannot verify the private
  folder or the identity of a file during cleanup, it leaves the copy in place.
  Activity tells you where to find it.
- **Files out of reach in five tools.** Audio leveling, BPM and key, Mood, Genres and Artist names
  don't say how many files the last scan could not reach. When they find nothing, that covers only
  the files the scan could read. The other tools with the
  [new page](../user-guide/tools.md#the-new-tool-page) say it.
- **Full decode check on a coarse clock.** A decode result stays current while the file's size
  and modification time are the ones it measured. On a volume that keeps times to 2 seconds, a
  change that keeps the size within the same 2 seconds looks unchanged, so the earlier result is
  reused. Verifying the file again by name measures it anyway.
- **Full decode check: a Continue may read a counted file again.** A paused run lists at most
  10,000 files it left out. Once later files push one off that list, Continue may read it once
  more. Files that keep changing between parts can be taken up again the same way, part after
  part. Each Continue checks up to the run's limit and then ends, so this costs time, not
  correctness.
- **Undo after a saved cover.** Use the batch's **Undo** in Activity after a Bulk Apply that
  wrote covers. Activity also offers Undo for a single Apply after restarting. An Apply Undo
  can still refuse when a cover written before this fix lacks the link to its Apply.
- **Older changes in Activity.** Activity reads the newest 1,000 changes of each kind: tag writes,
  Apply batches, covers, new names and removals. Of the changes that a tool notes for itself, such as
  conversions, Plex artist repairs and playlist repairs, it reads the newest 200 of each. Older ones
  have no row and no Undo there.
- **Undo and modification times.** The in-place Undo fast check can trust a file identifier,
  size and modification time already verified in that invocation. A same-size outside edit
  that restores the modification time can escape that check.
- **Removing a file that was just replaced.** Another program can replace a file right before
  BeatNeat removes it. If the new file has the same size and modification time, it is removed
  instead. It goes to managed recovery or the Recycle Bin, so you can restore it.
- **Full decode check: many unrecorded checks can drop a paused run's credit.** A result names
  at most 16 runs that counted its bytes. If 16 or more checks with no operation-run record (such
  as direct audits) save the same bytes, a paused run's name can give way, and its Continue reads
  that file again.
- **Several genres per track: what remains.** Since 0.8.36 every reader keeps a file's genres,
  the inventory stores them, the writers write several values (`genre_multi_value_format`) and the
  genre repair writes lists, descriptors with their style and Holiday with its holiday as several
  genres. What remains:
  - A row scanned before 0.8.36 holds its first genre only until *Read every genre* (the Genres
    window, `library.genres.read`) or a rescan of the changed file reads it, so Analytics, the
    Albums view and the repair plan see one genre for it until then.
  - A Review proposal, an approval and a reviewer's values carry one genre (`proposed_genre`):
    approving a different genre writes that one genre, while an unchanged first genre keeps every
    genre the file holds.
  - "/" never splits on reading ("Hip-Hop/Rap" is one genre): a "Rock/Pop" value an ID3v2.3 save
    joined counts as one value until the repair or the classifier splits it.
  - How Plex reads several values was taken from Plex's release notes and forum posts, not tested
    on this library's server: ID3v2.4's separate values need Plex Media Server 1.40 or later and
    several MP4 values 1.43.2; the default writes ";"-joined values where that matters, and the
    library's Genres option in Plex must be Embedded Tags.
- **Compressed storage keeps a few columns as text, and making the file smaller needs a
  restart.** Measured on production's 11.45 GB copy (0.8.36): compressing the duplicate-recovery
  journal would save 66 MB (56 MB after the key column its index would need), the bulk write
  journal 7 MB, the operation runs' documents 159 MB of a rolling 30-day window, and
  `candidate_evidence.summary` 0.5 MB (its values average 140 bytes): about 2 % of the file, not
  worth rewriting two append-only journals and their readers. Make the database smaller… (or
  `maintenance.database.compact` with `at_next_start`) finishes at the next start, which must find
  no other BeatNeat process with the database open (stop the automation server and the
  desktop): it copies, checks and swaps in under a minute on that copy, needs free space for one
  smaller copy on the database's drive, and keeps the previous file beside it until you delete it.
  A swap inside a running server was evaluated and not built (every thread and connection would
  have to stop, and the desktop beside it keeps the file open). Downgrading migration 0091 still
  writes every compressed value back as text in one transaction (about 20 minutes and a 16 GB
  write-ahead log on that copy, the file growing back to 22.9 GB); restoring the backup taken before
  the conversion is quicker. Since migration 0094 every CHECK constraint is plain SQL, so plain
  SQLite checks and copies the file; writing a journal row still needs the application's
  functions, which its triggers call.

## Distribution, platform and testing

1. The Windows installer is unsigned. Update checks only notify you. Download and
   installation are manual. Install `fpcalc` separately for fingerprinting.
   Guided setup checks `beatneat --version` in a fresh Windows command prompt.
   When only the path to Python contains special characters, Windows may misread
   the command. A failed check rolls back an
   update. On a new desktop installation, setup warns you when the window works but
   the command cannot start. Use Python in a folder with plain English letters and
   numbers, then run `.\install.cmd repair` from the unpacked BeatNeat source folder.

2. **Windows is the only validated platform.** macOS and Linux behavior and packaging are not
   validated; the Linux CI runs the tests but does not replace the Windows packaged-application
   verification (`scripts/build_windows.py`).
3. A SQLite library update on an installer build is announced only; the release process upgrades the
   package.
4. The `speech` extra is installed only by `uv sync --frozen --extra speech`. The installer
   build's sync (`scripts/build_windows.py`, through `check_sqlite_package.py --sync`) keeps it when
   it is installed (0.8.37); a sync run by hand must keep `--extra speech`, or the add-on is
   removed.
5. Live-provider and writable-filesystem UAT stay separate from the network-isolated,
   synthetic-media CI. Controlled local, USB and SMB media pilots are not part of release evidence,
   and neither are the 300,000-file synthetic sandbox (`scripts/seed_scale_sandbox.py`) and the UI
   sweep's write runs on it, which are run by hand; a deterministic 300,000-record paging proof is.
6. Symlink tests can skip on Windows without the privilege to create links; privileged Windows and
   network-share UAT remain valuable.
7. `tests/ui/test_main_window.py` is one file; run whole in one Windows process it can crash in
   `QApplication.setStyleSheet` after several windows (CI and matrix shards do not hit it).
8. `tests/unit/test_setting_details.py` fails when a setting has no informational, when a choice
   setting's informational names other values than the setting accepts, or when
   `docs/business-logic.md` is out of date, but not when the prose is stale; a setting whose
   behavior changes needs its text updated by hand.
9. The Settings rows are still built by the former tab constructors, controller-owned, and moved
   into their groups by the layout table; the per-row descriptions of the design system's setting
   row (a caption under each name) are not written yet.
10. On Windows, choose an install folder whose full path has at most 120 characters. Windows can't load
    some of BeatNeat's files from a deeper one, and setup then goes back to the version before. The
    suggested folder is far shorter.

## Deliberate scope limits

1. **Writes stay bounded and Review-driven.** Single Apply, 2-256-file Bulk Apply, and larger scopes
   only as planned batches of bounded size (tranche jobs, planned Full Auto and duplicates batches).
   The Library tag editor offers bounded declarative actions and exact previews; an edit of more
   than 256 tracks, up to Unlimited, is planned and written in chunks of 256 with one confirmation
   and one Undo. Album-wide editable field grids and action scripting are outside scope.
2. **Limited power-tagging.** CSV/JSON reports, M3U8 export, the Library manifest, the tag editor
   and spreadsheet tag import (with previews and a summary of imported and refused rows) exist.
   The tag editor reads file and folder names through closed, literal patterns. Regex groups
   in them and action scripting are outside scope. Replace takes literal text today. Patterns
   for Replace are [approved](../project-status.md#also-approved), with no version yet. New
   file names come from the saved naming template.
3. **Plugins** are off by default. [A plugin](../plugins.md) runs in a sandbox and
   can propose changes for Review. It cannot write tags or the database. Review has
   no Origin filter or action to reject one plugin's proposals together.
4. **Provider breadth is narrow by default.** Optional evidence sources for low-confidence
   proposals (Apple's song search, a store's first-edition year, MusicBrainz release
   tracklists, the Internet Archive's Live Music Archive, a backup copy's tags, LRCLIB lyrics with
   the speech add-on) are settings that default to off and only add evidence for Review (0.8.37
   part AC; see [providers.md](../providers.md#evidence-for-hard-tracks)).
   The [AudD pilot](../user-guide/identification-and-research.md#review-a-paid-recognition-excerpt)
   handles one individually approved short excerpt per unidentified track and source digest.
   Whole songs, private paths and tags stay local. The app keeps AudD's result as evidence.
   Arbitrary web scraping and free-form page ingestion stay outside the provider workflow.
   Discogs search runs inside research only when turned on (its master years then date an
   album's first edition, as a Review proposal). Deezer is never used to identify a song
   (0.8.59).
5. **Research depth is bounded.** The AI research report (Claude's web search, or a local model
   without web access) and cover image reading are optional, off by default, budgeted and
   evidence only (0.8.37 part AI). They run as operation runs, not from a desktop Tools card,
   and a local model's report cites nothing, so it is shown but never counted. There is no OCR
   engine; perceptual hashes match renditions of one image but cannot judge what an image shows.
6. **Removal is always recoverable.** Keep assistance is advisory; permanent deletion of media is
   absent.
7. **Backup retention is manual.** Check older recovery folders separately if you
   changed the location. Both retention and Clear All protect backups needed for
   interrupted changes, including a Bulk Undo that started after the preview.
   Use **Clear interrupted-stage copies…** in Settings to review temporary copies
   separately. The default destination is the Recycle Bin.
8. **History is immutable without selective redaction.** It contains absolute source paths and has
   no per-item erase; the database prune never touches decisions, journals or path history.
9. **Conservative holds are by design.** They reduce the raw automatic change rate and are not
   weakened to meet a yield target. New guards apply to future and saved automatic decisions only;
   media already written under an older policy is not undone, repaired or reassigned automatically.
   Files already written are not revisited by targeted re-research.
10. **Raw AAC/ADTS is not a tag-write target.** Native support needs an MP4/M4A container; a raw AAC
    stream or a mislabeled file stays an inspection error; a lossless remux to M4A or an AAC-to-MP3
    conversion is not offered.
11. Every native format is always on. A file rename leaves music folders alone.
    Local M3U and M3U8 playlists can follow confirmed moves and removals, including
    playlists in Kodi's **Playlist folder**.
12. [Writing a playlist for Navidrome](../user-guide/plex.md#rule-based-plex-playlists)
    needs an `.m3u` file in the same mapped library as its tracks. To refresh it,
    use the same saved recipe. BeatNeat stops if the file has changed.

## Library, scanning and formats

1. Any file or folder whose name starts with "." (and any name matching BeatNeat's staging
   pattern) is skipped, so a genuine track so named, or inside such a folder, is not inventoried; a
   leftover staging file is only retired from the inventory, never deleted or moved.
2. Former paths of filename-only renames made before the path history existed do not resolve through
   `library.paths.resolve`.
3. A root last scanned by a release that did not record scan rules counts by the date of its last
   complete scan after the extra formats were supported. An automatic rescan after a rule change
   starts only in the process that holds the writer lease (the desktop window, or an automation
   server at most once an hour) and only while nothing runs; a coverage audit that stops early
   proves gone rows only in the folders it listed, the others only after a complete walk.
4. The counted-length inspection does not catch MP3 files with non-audio data inside the audio
   stream.
5. Zero-filled or empty `.mp3` files (audio data a share lost) play as silence or not at all; writes
   refuse them and they need a known-good source.
6. A changed file is not rescanned while a transaction for it still needs recovery attention; a
   rescan that cannot read the file records the error and the gate still refuses it.
7. Ogg Opus, Ogg FLAC, Speex or Theora in an `.ogg` are reported and never written; an Ogg file with
   stray bytes between header pages takes only tag writes that keep its header page count (a new
   cover is refused). A copy-protected WMA or MP4 cannot be decoded or fingerprinted: its audit
   fails (`drm_protected`, Damaged, since 0.8.29), and Unreadable files offers its removal when a
   readable copy exists.
8. The combined tag-and-cover rewrite is MP3-only; other formats write the cover in its own
   transaction first.
9. The FLAC preset leaves sidecar files in place. A checksum still refers to the old bytes.
   Separate `.tag` files are listed without importing their contents. Floating-point, 32-bit and
   ADPCM WAV are left as they are (`unsupported`). A later run can process the FLACs that Full
   Auto created (`conversion_followup_paths`).
10. Plex may not index `.mp2` files (the rename is the fallback; conversion is the default), and a
    converted MP3 is a second lossy generation of the audio.
11. RIFF-wrapped MP3 candidates come from the damaged sources only.
12. A truncated-frame repair keeps the bytes it trimmed, so its Undo needs no backup (since
    0.8.37, migration 0100); a repair made before 0.8.37 under "Database history only" kept neither
    the bytes nor a backup and stays final. Since 0.8.64 a hard stop during the trim's swap, or its
    Undo's, leaves an open receipt, which the next start or Undo settles. One whose file was
    changed, moved or replaced in the meantime stays open, with the original in a private
    `.{operation}.frame-retired` folder or the backup, until Undo once the name is free. A copy of
    the original goes only after an audit judged the repaired file. When the file was written
    again after the repair (Full Auto's tag write, another tagger), both copies stay and the
    cleanup waits in Needs you until the owner chooses Keep both copies. A touched file is
    checked in memory, and its Library row waits for the next scan. A program that changes the
    repaired file in place and puts back its size and time is not noticed after the bytes were
    checked. Only Windows can hold a file, so on other systems a repair keeps both full copies of
    the original: the backup (the recovery folder's retention limit tidies it later) and the
    original in the hidden folder beside the file, which nothing removes. On a NAS share, a
    Windows hold binds the other SMB clients, but it may not stop a program running on the NAS
    itself.
13. The scheduled Library manifest check runs in the API server only; a desktop used without the
    server checks on request (see [scanning](library-and-scanning.md)).
14. Compare with backup copies matches files at the same relative path: a file the app never saw
    that was renamed outside the app counts as gone before the first scan.
15. Unreadable files: an integrity audit reports all-zero audio and a mostly undecodable file only
    after a fingerprint attempt classified them (its bounded samples tell copy protection and a
    file with no audio behind its tags). A fingerprint failure classified as damaged frames adds no
    audit finding, so such a file shows damage only where the audit's own samples find it. A
    removal carries the file's Plex user data and playlist entries to its readable copy but not its
    file rating and play-count frames (the unreadable file's own frames stay in managed recovery
    with it).
16. Find songs to trim:
    - A radio recording as long as its song is found only with a clean copy in the library. Without
      one it is left alone, even when it starts with another song.
    - Trimming can't bring back a part of the song that a recording lacks. Only a clean copy has it.
    - Without a clean copy, another song at an edge is found only when a short pause parts the two
      songs. A crossfade then goes unnoticed.
    - Speech at an edge can be a spoken intro, so a recording with the presenter talking there can be
      missed.
    - A song whose name has a word such as silence, silent or pause is left alone when an end is
      silent.
    - M4A, Ogg, Opus and WMA files are not looked at.

## Identification and research

1. Without a MusicBrainz mirror, MusicBrainz 503 and circuit pressure dominate research throughput;
   once the wait allowance is spent, work stays deferred to durable retries, and the batch runner
   skips its due-retry pass while the shared circuit is open, so some deferred paths may not be
   replayed in one run.
2. AcoustID identification runs carry no Deep Research resolver, so official-date and edition-choice
   rule changes reach them on their next run. Since 0.8.37 an AcoustID match that confirms the tags
   is researched again once when the album-choice rules change version
   (`research_tag_match_rerun`): the rules' revision in the code or an album-choice setting; a
   change elsewhere in research does not count.
3. Upgrading from 0.7.95 or earlier researches fingerprinted clips under 30 s again once, because
   containment matching changed their copy lookups (`short_clip_containment_may_change`).
4. Exact original recording-version disambiguation is unsolved; corroboration does not prove a
   catalog album is the local recording's version. Unlabeled re-recordings filed with the original
   and AcoustID mislinks are not told apart by the accuracy engine, which reads only the recordings
   research's searches and the fingerprint name and cached evidence; an edit takes its parent album.
5. The Discogs proof needs the Discogs catalog with its token, and a complete proof (Full Auto's
   automatic route) needs the main release read, which needs `discogs_release_proof_requests`
   above 0 (a cached main release costs no request); acts Discogs names differently are not
   matched. Work relationships are read only when cached unless `credit_model_work_lookups` =
   `fetch`; a performer's pseudonym that is also the composer tag reads as the composer (Review).
6. Recording decisions are not made in chunks under one session (a planned item that was not built).
7. The edition-year membership guard is not complete tracklist verification: a same-year bonus track
   can pass it and legitimate remasters without direct membership proof are held. A deluxe-only
   track is not marked bonus when MusicBrainz lists more deluxe than standard first-year editions
   and a deluxe is among the earliest. Edition formats are not in the cached edition browse, so a
   video edition is recognized only by its tracklist.
8. The Interview/series guard needs structured secondary Interview data or an iTunes Originals
   title; the live-location hold covers only explicit `Live in/at/from ...` titles. A live album
   MusicBrainz does not type Live, or filed under another title or a credit the album search does
   not match, is not recognized; the tagged-live check costs one MusicBrainz request per album not
   yet cached. The fingerprint live-album rule reads only cached or already-read recordings.
9. The `Naked` and GTIN holds are ambiguity holds: they guess no replacement and cannot recover
   overwritten source tags.
10. A witness beyond the 12 best fingerprint matches, or uncached beyond the four requests, is not
    seen; an act album MusicBrainz files under another artist is not the act's; an undated,
    bootleg-only group typed Album is still proposed when the fingerprint's own recording is
    missing. The witness and same-length rules have no saved-run signal: saved runs change only when
    research runs again for another reason.
11. The title-words rule also holds some genuine same-song retitles (a cut-short tag missing a whole
    word, a well-known short form of a longer title) until the fingerprint or a reviewer decides.
    The word rule is not applied to title-only filenames, which keep the 0.60 test.
12. The identity-route rename rule reads the album-artist tag as the release's credit, so a wrong or
    "Various Artists" album-artist tag keeps the file's credit.
13. A group with more than 100 official releases, or none dated, keeps MusicBrainz's date. Saved
    research that dropped an album MusicBrainz dated too early by a promotional release, and a
    year-only album whose precise same-year rival never reached the saved shortlist, are decided
    again only when research runs for another reason.
14. The album of a part is proposed from its own recording, which the fingerprint does not name, so
    it goes to Review. DJ-mix and mixtape files whose artist tag names a real DJ or act are held
    until the fingerprint confirms them.
15. An alias the provider alias graph does not hold yet, or a composer credited as the artist, holds
    a filename-agreeing track for Review. Since 0.8.37 a tribute or namesake act ("Garth Brooks
    Tribute", "The Doors Jr", "Hank Williams Jr.") is another act; a pun on the name ("Bass
    Zeppelin") still nests, a tag that drops a real "Jr." is held for Review, and the 0.75 word
    similarity treats near words such as "Clock" and "Block" as one.
16. A shorter edit of an album track (same act and title, disagreeing fingerprint, unproven
    tracklist membership) keeps its release for Review unless an AcoustID match of 0.90 or more
    names a recording of the song at the file's length, two catalogs name the album for the act and
    an edit explains the length difference (`album_choice_fingerprint_edit`, since 0.8.24).
17. When no other release of the song is proposed, a marked hits collection or mis-dated album stays
    the first proposal, held for Review; research does not open the song's single's own recording.
    Hits collections outside the re-research predicate (for example dated after 1966) are marked
    only when research runs again; a collection MusicBrainz dates as the first release of every
    track, with no catalogued singles, stays unmarked. The album-before-single guard reads only the
    recording's own singles.
18. An earlier album is found only through a recording research opens or the accuracy engine reads
    (the fingerprint's matches and the search's matching hits: cached ones always, at most
    `album_choice_earliest_release_lookups` requested, and only while the first proposal is missing,
    flagged or not the fingerprint's recording); one on a recording neither names is not found (the
    mislink and eight-year rules still hold the later album). The eight-year rule reads catalog
    singles only when a catalog lists one; the pre-LP (1966 or earlier) re-research is broad by
    design. The sequel suffix list is closed: "Part", "Remix", "Version" and numbers above 9 are not
    sequel suffixes.
19. The later-album guards see only what MusicBrainz lists for opened recordings: with the original
    on an unopened recording or past the 256-release browse, a bonus-disc album is held but not
    replaced and a reused album is kept unless saved proposals show the original; a studio album
    re-collecting a single less than 8 years later is still reused.
20. A studio album literally titled "Collections" trips the compilation-title heuristic. A
    catalog-only "album" decades later (a posthumous collection) does not count for the single
    policy; an album more than `album_choice_much_later_album_years` after the single needs a
    catalog's tracklist proof.
21. The duration mismatch compares the inventory's stored lengths. The release group's title
    replaces the release's own title only for a reissue series' volume or a version title it
    recognizes.
22. Research already settled is not redone for the tagger-identity rule; research the track again.
    Approvals saved before a spelling rule keep their recorded values until renewed.
23. When Discogs is skipped, a Discogs master year disagreeing with MusicBrainz and Apple can no
    longer hold the date for Review, and alternatives below the top proposal can lose a Discogs
    marker. Catalog-only proposals stay review-only: a Discogs album master plus a store listing
    prove the album's tracklist, not that the file is that recording or that a year-only master date
    is the original release.
24. A medley written with a slash ("A / B", or a slash look-alike in a file name) keeps its title
    and name since 0.8.37, with or without length evidence; a medley joined with other words ("A
    and B") is protected only when the file is materially longer than the proposal.
25. An automatically approved track whose fingerprint still fails stays Source Recovery Required in
    Full Auto; Review Apply can write it.
26. Release-rule limits. The single-before-hits, new-recording-on-collection and film-composer rules
    depend on what MusicBrainz links and titles; a cover the file credits to another act under an
    alias MusicBrainz does not list is held; an act whose tags name only a composer is not judged;
    the related-act check compares words. Composer roles are not read: under
    `album_choice_composer_soundtrack_artist` = `release_credit` any non-performer credit counts;
    credit names exist only for recordings fetched or re-cached since they are kept.
27. Rule limits by setting:
    - `album_choice_debut_best_of_album` needs half the debut's first-release dates and no earlier
      album among the opened recordings;
    - `album_choice_name_tag_artist_conflict` compares lengths only (Full Auto still needs the
      fingerprint);
    - `album_choice_regional_title` and `album_choice_retitled_reissue` count only editions
      carrying the file's recording;
    - `album_choice_va_soundtrack_lead_act` needs the tracks' credits of the soundtrack's earliest
      release;
    - `album_choice_date_source_order` keeps the catalogs' rule for a reused proposal;
    - `album_choice_concept_album` sees a concept album only by two or more credited names or a
      title naming the work;
    - `artwork_original_country_front` judges only Cover Art Archive fronts of MusicBrainz
      editions;
    - `album_choice_machine_renamed_file_name` needs the stored fingerprint, a folder naming the
      tags' song, act, album or a chart of their year, and an AcoustID match naming the file
      name's song;
    - `album_choice_debut_edition_country` needs the act's country in MusicBrainz (one cached
      lookup);
    - `album_choice_debut_singles_collection` needs the act's earliest album and a collected own
      single;
    - `album_choice_near_match_mix` needs a Library copy of the album version with a stored
      fingerprint;
    - `album_choice_themes_collection` reads "themed" from the fingerprint naming the album's
      track or theme words in its title;
    - `album_artist_split_single` sees only " / " credits;
    - `album_choice_hits_bonus_disc` needs the editions' disc numbers;
    - `album_choice_soundtrack_rerecording` needs both recordings among research's opened ones;
    - `album_choice_tag_year_original` needs a tag year or a chart folder with a year and an
      original proposal of the act;
    - `album_artist_joint_album` reads the release's artist names from stored payloads (an older
      payload is recognized only when the release is credited exactly as the joint recording);
    - `album_title_original_edition`'s regional retitle sees only the release group's editions
      that carry the file's recording (the recording's release list research fetched);
    - `album_choice_independent_debut` needs a fresh research of the file.

    The limits of the newest rules, the twin decisions and the identity check are listed under
    "Limits" in [album-choice-rules.md](../album-choice-rules.md).

## Review and decisions

**Review while the server writes.** The desktop can use a verified local automation
server with full access for [approval, saved covers, Apply and Undo](../user-guide/review-and-apply.md#deciding-and-applying).
A different desktop or MCP process holding write access cannot handle these requests.

The server records up to 500 approvals at a time. Stopping lets the current group
finish. A preview expires after ten minutes or a server restart. If the connection
drops, check the original request in Activity before starting a new one.

1. A reviewer decision recorded before the track was fingerprinted has no audio identity, so an
   audio change cannot make it stale.
2. A `reject` decision stays in force until revoked or superseded; an audio change does not retire
   it. A cover decision that no longer fits is skipped and reported by the Full Auto preview, not
   recorded stale.
3. The Decisions list computes each listed decision's fit as its page is read: an active decision
   that no longer fits joins the stale group at once (since 0.8.37), but only a reconcile records it
   stale, and a decision on a page not loaded yet is not grouped until Load more reads it. The
   Review panel shows decisions of tracks in the Review queue only; a kept track's decision is
   reached through Review > Decisions.
4. A damaged source can still be approved one row at a time, and approvals made before the
   damaged-source rule stand: a manual Apply or Bulk Apply of them still runs, guarded by the
   MPEG/MP4 payload checks, while multi-row approvals skip damaged sources and Full Auto refuses
   them.
5. Written twins: a twin written outside BeatNeat, or whose transaction history was cleared, is
   unknown; a copy differing by one byte is no twin; a twin cover from a Plex poster or folder image
   is not carried; a copy researched before its twin was written follows it on the next pass. The
   twin version rule does not read `fingerprint_live_album_score`, so a copy never researched with
   that signal is judged by its tags, file name and research markers; the value checks apply neither
   the compilation and live-album policies nor an artist check for tags naming no act (it would
   doubt acts such as "707" and "311").
6. Explicitly fingerprinting a track approved with a minimal manual run starts its identification
   over.
7. Numbering Review is per-execution reporting (counted in workflow history), not a persistent
   Review task or retroactive repair. Activity's journal lists only the newest 100 removals and,
   apart, the newest 100 folder-art events.
8. Since 0.8.37 every route approves research's typographic marks in titles and albums as plain
   ASCII marks unless the file uses them (`research_punctuation`); a decision recorded before keeps
   the marks it recorded until it is approved again, and artist names keep the Plex spelling, which
   may itself use a typographic mark.

## Full Auto and operation run limits

1. The Full Auto plan does not run Full Auto's preparation (research due first makes an item
   provisional), does not fetch covers (a reviewed cover is resolved at write time; otherwise only a
   remembered discovery names the cover) and plans each track from the library as it is now; the
   store-graphic hold is decided only from a remembered discovery.
2. A tranche phase stores its per-item results only when its planned Full Auto run returns, after
   every batch's Plex tail (an operation run of `library.full_auto.batches.execute` records each
   track as it finishes); a run a stopped
   process left unfinished is planned and written again on resume, already-written files being told
   apart by their frozen hash.
3. A confirmation preview that reuses the plan's hashes does not see a change that keeps both size
   and modification time (the transaction still verifies the bytes it writes). Overlapping Full Auto
   batches keep their own Plex scan watch, because a shared watch would mix their watermarks.
4. The storage-outage probe lists a drive's or share's root: a NAS that answers its root but not a
   folder counts as answering. A tranche job pauses only between items; a Full Auto batch in flight
   finishes its track.
5. Restart resumes belong to the background API server; outage resumes (storage or Plex) run in
   any server that holds the writer lease, the API server or an MCP server; a one-shot
   `automation call` never resumes runs on its own. Lanes are kept per server process.
   [Terminal calls](../automation/servers-clients-and-runs.md#terminal-calls) sent to the
   API writer share its lanes. An operation whose arguments name
   no files (an Undo by operation id, `duplicates.auto_deduplicate.execute`, an album-cohort cover,
   `library.provider_retries.run_due` without `paths`) counts as every file and blocks the other
   lane.
6. The Various Artists consolidation stops only before it starts (one Plex merge and a retitle); the
   duplicates removal stops between groups, the artist-name unification and the bulk repairs between
   chunks of 64 files, and the Plex artist merge between artists. A resumed Full Auto or Plex sync
   run needs a new preview's `confirmation_id`; a resumed `library.process` runs over all its paths
   again. The desktop's own Process To Approval queue does not use operation runs.
7. A drain ends synchronous writes at their operation boundary (a Full Auto batch finishes); no item
   boundary inside a synchronous batch is offered.
8. Full Auto does not rehearse the cover write of a single rewrite, nor a track whose metadata write
   is skipped but whose cover is embedded; the cover writer's staged-copy verification is the only
   check there.
9. A track whose research raises the same unexpected error twice waits until the app version or
   the file changes (`research_repeat_failure_backoff`, since 0.8.37); a fix in a provider's data
   alone does not end the wait (research the track again by hand). A due-retry research repeats
   the full Deep Research run, so a first Full Auto pass over many tracks with overdue retries
   takes longer.
10. An automatic identity-only approval saved before the same-album-date rule keeps its locked date
    on replay until the file's next research. The same-album-date rule reads only Deep Research
    markers, not catalogs: a canonical album whose first edition is missing from MusicBrainz keeps
    the reissue date automatically (a store's or a Discogs master's earlier year is offered in
    Review since 0.8.37, `research_catalog_first_edition_date`), and a file without a tagged year, a same-year proposal, a soundtrack or
    compilation original and a row whose evidence names no canonical album keep their date.
11. Numeric ETAs stay provisional for mixed write, retry and provider workloads; `calibrating`
    samples are not zero estimates.
12. The batch runner's final Plex verification can fail during a Plex outage; checkpoints keep
    completed outcomes but never authorize replaying media, and in-memory phase, cache and circuit
    aggregates are lost if the process exits first.

## Write path and recovery limits

1. Bounded names are decided against 259 characters beside their folder; on a computer without long
   paths, a file whose folder is too deep to leave room for its derived names is refused before its
   write.
2. Write readiness does not check the case-only rename's copy or the interrupted-stage copy startup
   recovery sets aside; without long paths such a copy may fail, and the interrupted Apply then
   stays recovery-required (nothing is lost).
3. A frame no reader can parse is kept only when the tag is saved in the version it was read in and
   the raw ID3v2 walk can walk the tag (not an unsynchronized ID3v2.3 tag); otherwise the invariant
   refuses the write, naming the frame.
4. The staged write opens the verified backup about ten times and the staged copy about thirteen
   times for its checks (each a network round trip on a share); reading each once and verifying from
   memory, bound to the staged copy's SHA-256, would rework the verification layer.
5. Write readiness is bounded: full payload digests and staged verification still run only at write
   time, so damage it cannot see is caught by execute's isolation. It costs a second tag read and 64
   KiB of audio per planned file (the first MiB when no frame is near the start), noticeable on an
   SMB share, and execute's re-plan repeats it. Isolation runs at most three more rounds; files left
   unwritten are listed in `not_written`, and a failed restore stops further rounds.
6. Tag-write rehearsal covers MP3/MP2 (ID3) only: M4A, FLAC, Ogg, APE and WMA plans get no
   prediction (their writers verify the staged copy), and ID3 tags over 64 MiB are not rehearsed.
   Same-class exclusion applies only to exact values; only the credits repair supplies failure
   classes.
7. An approved genre change (`proposed_genre`) replaces all of the file's genres with one value;
   an approval whose genre is the file's first genre keeps every genre (in every format since
   0.8.36), and the genre repair writes several genres.
8. An interrupted cover Undo already closed `RECOVERY_REQUIRED` is checked again at a start, and only
   exact bytes settle it (0.8.67); an Undo whose recorded files changed stays for attention.
   An interrupted rename that promoted its target while a later Apply rewrote the source in place
   (two byte-identical files) is left for attention, and a cover Apply stopped at `ROLLBACK_INTENT`
   whose file holds its before bytes is not recorded `ROLLED_BACK` automatically. A moved Apply
   interrupted between promotion and source removal is compensated, not completed; Undo's own
   `.undo-rollback` copy is not covered by the roll-forward rules; ambiguous heads (bytes matching
   neither side, missing or changed backup, unknown staged copy) stay `RECOVERY_REQUIRED`.
9. Files written before release-identity management keep stale MusicBrainz ids until
   `library.release_ids.repair.execute`; with `database_history` backups a repair cannot be undone;
   `unverified` ids are removed only with `include_unverified`; former album-artist ids stay while
   the album artist is unchanged (except Various Artists).
10. A taken standardized name stays taken outside the tranche and title-repeat rules: nothing is
    replaced, and deciding about the duplicate is a separate confirmed action. A file whose content
    does not match its extension is renamed to its content's extension by
    `library.content_mismatch.rename` (and by Full Auto when its rehearsal refuses the file) unless
    `content_mismatch_files` is `leave` (since 0.8.27).
11. The replacement-copy search knows QNAP `@Recycle`, Synology `#recycle`, Samba `.recycle` and
    Windows `$RECYCLE.BIN` folders (the last two since 0.8.37); a recycle bin under another name is
    not searched, and a Windows Recycle Bin file whose `$I` record is gone is indexed under its
    renamed `$R` name, which no title matches.
12. The recovery forecast assumes recovery copies take free space on the recovery volume (a move
    within one volume takes none, so `follow_proposal` is conservative there); the Full Auto
    forecast is an upper bound (one backup per named track); the room after a capacity refusal is
    the refusal's own measurement. With background refresh, writes by other programs into the
    recovery folder are unseen for up to the refresh interval (bounded by the headroom and the hard
    maximum age).
13. Look-alike punctuation is repaired only when a file is written: an album written at different
    times shows split in Plex (and across folders with a folder-bearing template) until its
    remaining tracks are written; an artwork-only write does not rewrite tags; an explicit Apply of
    an approval that changes nothing repairs only the album artist, because the manifest must equal
    the approved values exactly.
14. Folders are not re-rendered under Keep Current and flat formats, so a file inside a hidden
    folder keeps that folder unless `hidden_folders` is `make_visible` (0.8.37, default `keep`);
    the hidden folder itself is never renamed or removed, and a library scan still skips hidden
    folders (Library item 1). A hidden file name is made visible by `library.rename.execute`, a
    Full Auto pass or any Review Apply of the file (Keep current included); the genre repair and the
    carry tools refuse such a file (`hidden_name`) and never move it out of a hidden folder. Plex
    sees a repaired file on its next scan of the folder.
15. A playlist catch-up and its Undo (0.8.64) read the writer lease again just before each file
    is moved aside or put in place, but a rename can't be part of that check. A program that
    takes the lease over in the moment between the check and the rename can still see that one
    rename happen. Making new staged and backup copies (each under a name of its own), and
    removing a staged copy right after its record failed, rely on the check just before them.
16. A catch-up stopped after it moved a playlist aside, and before it put the new one in place,
    leaves no file there: by a takeover, a crash or a power loss. History names the playlist and
    offers **Undo** of that catch-up, which puts its earlier bytes back from its staged copy,
    never over a file, along with the other playlists the catch-up changed.
    When either staged copy is gone, the playlist is counted as not confirmed and **Undo**
    refuses it; its verified copy stays in the recovery folder.
17. A catch-up stopped just before it moved a playlist aside, after its record named the
    playlist, looks the same to **Undo**. If you remove that playlist yourself before clicking
    **Undo**, **Undo** puts it back (its original bytes, never over a file). A playlist whose
    change the Undo record doesn't confirm never offers **Undo**.
18. Each catch-up reads the staged-copy record (`stages.json`) of every catch-up the library
    keeps, to find out whether it still has a staged copy to settle; on a network share that
    takes a moment per catch-up.
19. **Try again now** on [Home](../user-guide/activity-undo-and-recovery.md#when-a-drive-is-unavailable)
    can retry a waiting album cover, artist picture or NFO. Interrupted removals,
    conversions and companion files wait for a restart. A new write that overlaps
    a waiting batch cannot restart the group. Use **Try again now** or restart.
20. [Settling a folder file](../user-guide/activity-undo-and-recovery.md#settle-a-folder-file)
    by keeping the folder as shown closes the conflict without an Undo. This is the
    only choice when a required backup is missing or damaged. Returning to the
    earlier state saves the displaced file for Undo.
21. After an interrupted repair, a song that you rename or delete before the next start can come back
    under its old name in two rare cases (0.9.1). Nothing is lost; delete the copy you don't want.
    - BeatNeat stopped between putting the new file in place and giving the hidden original its second
      name.
    - Another program held the new file open and kept the library locked at the same moment.
22. Review's Apply doesn't notice when another program put a different recording in a song's place after
    you approved it. The approved tags then go onto the new recording. Undo takes them off again.
    - Scan the folder after you replaced songs, before you apply: the scan ends the approval.
    - Full Auto refuses a song that changed since its scan.

## Artwork limits

Only new album pictures saved in one selection share a group Undo. Replacement
pictures and older receipts keep their individual Undo. A changed picture stays
in place while the matching subset can be undone.

1. `provider_key` plus `image_id` alone cannot fetch an image no discovery offered; reviewer URLs
   are accepted only on the trusted image hosts (Cover Art Archive, Apple, Deezer, Discogs and
   Wikimedia Commons) or as a generated text cover (not Fanart.tv, TheAudioDB, Last.fm or Brave);
   an `independent-original-album` candidate takes only its collection's cover.
2. A reviewer cover confirmation lives in the process that previewed it: `automation call` can
   preview, but execute needs the same process (HTTP, MCP or desktop). A written twin does not carry
   a reviewer file cover to its copy.
3. Reviewed-cover offer evidence lives in the serving process (a restart loses it; passing
   `image_url` and `sha256` survives one); a same-album track counts only within the same Full Auto
   batch; a pre-review older than 12 hours needs a fresh discovery. Discovery outcomes are not
   persisted; a refused reviewed cover's warning names the checks instead. "Nothing larger was
   offered" means this process's remembered discoveries: a fresh process without a discovery allows
   a small pin.
4. A sibling track carrying the same stale cover while the file has none (both retagged from one
   compilation) is still offered, and with `artwork_plex_source_enabled` on a Plex poster taken from
   another stale file is offered when it differs from the file's own cover.
5. A picked Cover Art Archive original that fails with HTTP 5xx, 404, 410, 403 or 429 (403 and 429
   since 0.8.37) or a network error is embedded from its largest thumbnail; another refusal (400,
   401) fails without a fallback, and for a discovered cover Full Auto then defers the album change
   rather than embed another, unreviewed cover.
6. A reviewer's album that MusicBrainz, the stores and Discogs all lack gets no provider cover; only
   editions dated in the album's first year or the next count as originals, so an album first
   released undated falls back to its representative cover; a reviewer who names a single as the
   album, while the act has a same-named Discogs album master, gets the album master's cover.
7. A catalog album of the act credited under a name that is neither a spelling variant nor a
   recorded MusicBrainz alias is marked `another_act` (only without MusicBrainz release context)
   and not recommended (a reviewer can still choose it).
8. The store-graphic gate decides once per track at the pass's first automatic approval; a held
   track is decided again (one discovery) on every later pass until a reviewer's cover answers it.
   Covers written by `artwork.cover_only`, from a reviewer's image file or from a reviewer's image
   URL (since 0.8.37: its provenance carries the URL's own image id) count as the reviewer's current
   cover, also after the file was renamed; a cover written before 0.8.37's path history is found
   only at its current path. A store graphic is only marked in discovery; the explicit/clean rule needs a
   signal, and the store-graphic ranking needs a pre-1970 release titled as the song and an archive
   or Discogs image of another design.
9. The compilation-sleeve move judges a folder by the written tracks' former album and the embedded
   covers of at most 64 tracks; a folder whose compilation album a track still names keeps its art.
   General mixed-album folder art requires its own quarantine preview. Local images sent to the
   Recycle Bin are restored from there (`recycle_bin_paths`). Whether a Plex refresh drops a
   removed local asset at once is unverified live (`still_folder_art` reports it); a NAS share may
   report every file attribute as Normal.
10. Values-discovery evidence lives in the server's memory for 12 hours. The reviewed-cover retry
    list is an `app_settings` document, not a table.
11. Every cover write trims a truncated final frame first (since 0.8.37); a trim that fails
    refuses the cover write. `include_linked_discogs` asks at most three linked releases; the
    identical-cover skip compares with the front cover only, and a file with several pictures keeps
    them.
12. A preserved release keeps its cover by design; reviewed covers reach Full Auto only through
    `artwork_choices` or recorded cover decisions; the desktop Full Auto action has no artwork
    review step of its own. Grouped or album-wide automatic artwork is not enabled: Full Auto writes
    only the individually validated source. Legacy unbound cached discoveries cannot authorize the
    exact-collection lane.
13. The Discogs single search reads one page of 50 results per query, so its candidates are what
    Discogs ranks first.
14. A picture of another person in a representative cover cannot be told from the image (tie-in
    avoidance relies on titles and metadata); keyword images are only as representative as Wikimedia
    Commons' full-text search and the fixed theme table; Deezer and Discogs images carry no stated
    licence. A generated cover drawn with an installed font is deterministic per machine only.
15. A provider-re-encoded reviewed cover is accepted only with the tool's own record of the pinned
    bytes; an older pin without a stored `perceptual_hash` and without a preview since the restart
    is refused. The self-titled cover check covers Discogs pins only (a Cover Art Archive pin names
    its own MusicBrainz release, which research chose).
16. Cover facts: a scan records the facts of MP3s (ID3 tags) only; FLAC, M4A, Ogg, APE and WMA
    pictures wait for *Read cover facts*. A write (an Apply, a cover write) marks the file's facts
    stale; they are read again in the background after the write job (`cover_facts_at_write`
    `record`, at most 2,000 files a job, only in a process that may write the database), and
    *Read cover facts* reads the rest. The first read of a large library over a
    network share takes about an hour (estimated from synthetic files; the library itself was not
    read to measure it).

## Duplicate handling limits

1. Plex has no setter for a play count or a last-played time (plays are scrobbled; the last-played
   time becomes the carry's) and no endpoint that adds skips (`skips_not_carried`); the API acts for
   the token's account. A Plex database backup cannot say which mood or genre a listener added, so
   only collections and labels carry from a backup.
2. A stale report's age is the newest report's in the reports folder, not necessarily the one the
   caller planned from.
3. Removals made before playlist targets were recorded name only the copy each removed copy was
   removed for, so their playlist repair chooses among the copies the group's removals name. A
   playlist entry Plex already deleted with its item cannot be found, and an undo cannot bring it
   back.
4. Decoded quality measurements need ffmpeg; without it only header facts are profiled
   (`decoder_missing`). A whole-file decode holds the PCM in memory up to 256 MiB; beyond that three
   windows of 100 s (the start, the middle and the end, 300 s together) are decoded. The transcode
   detector reads one averaged spectrum, so a genuinely band-limited master (an old analog
   recording) can look like a lossy source under `aggressive`. Loudness and dynamic range compare
   copies of one song, not masters across albums; decoder messages are counted per message, so a
   copy damaged once and one damaged often differ by class only.
5. The oversized-component split is a greedy partition (no optimal cut); with `refuse` a chart
   collection linking hundreds of albums holds most of their files; a split batch's group estimate
   counts every group touching it (a preview that proves more groups splits it again).
6. The compilation carry hold also holds back legitimate soundtrack and Various Artists originals
   unless the kept copy is on a compilation too and a reviewer approved the values; such kept copies
   keep their own tags until reviewed, and a held carry can make a group `different_albums` (the
   compilation copy then stays).
7. An album whose every track went per track to a copy the inventory no longer lists (`kept_kind`
   `unknown`) stays `broken`.
8. A whole album is one folder: an album split into disc folders is one whole album per complete
   disc, so a disc folder and a two-disc folder only partly overlap and both stay; MusicBrainz
   release ids are not used; compilation folders without album-artist tags are judged per track
   artist and rarely form whole albums. Callers of `library.duplicates.remove.preview` must batch by
   `album_cluster_id`.
9. The folder fit judges folder names against the copy's own tags: a copy whose tags name another
   album than its correct album folder loses to a copy in a neutral folder.
10. An MP3 copy carrying an APEv2 or Lyrics3 tag the other lacks is not `identical_audio` (the
    payload digest includes those tags) and needs a fingerprint or recording proof. Two copies whose
    tags render different standard names compare by that only.
11. A whole-library duplicates report reads several hundred GB over a share; one audit page of 200
    look-alike groups reads a few GB.
12. A metadata carry is undone only while its backup is kept (the "Database history only" strategy
    releases it; the journal keeps the kept copy's tags before the carry). Groups are formed from
    the files a removal names: a third copy left out of `paths` is not part of the group, and the
    group's id then differs from the audit's.
13. The re-audit finds a backup copy only at the same relative path in a mirror folder. A backup
    copy that was renamed or moved since is not found. Under **Only exact copies**, a copy whose
    tags changed after the backup (another SHA-256) is reported as not proven and not used.
    Hashing a backup copy reads it in full over the share once; the hash is remembered while the
    file is unchanged.
14. Without a SHA-256 in the removal's record, a backup copy is proven by its size and a whole
    fingerprint match. Such a restore keeps the backup copy's own tags and modification time, and
    the library reads the file again after restoring it.
15. Undo of a swap moves a copy restored from a backup copy to the recovery folder only while the
    library knows the file as it is (unchanged since, or changed only by BeatNeat). A copy
    changed outside the app stays and is listed. The re-audit remembers a file fpcalc couldn't read
    until the file changes; it isn't retried before then.
16. A backup original is read from the first mirror folder that holds a file at the removed
    copy's place; another mirror folder's file there isn't judged. Whole albums removed whole are
    judged from exact copies only, never from originals.
17. The check that an original looks like the removed file compares lengths, and fingerprints
    only when the removed copy's identification stored one. Without that print, an original of
    the same length is judged even if it is another recording; it can then come back beside the
    copy kept then, as another recording, and never replaces a copy without the duplicates
    removal's own proof.
18. An original whose fingerprint must be checked waits while its print isn't measured: each pass
    measures up to 256 prints, and none without fpcalc. An original fpcalc can't read waits until
    the file changes, with no proposal.
19. A lossless file made from a lossy one is known only from BeatNeat's own conversions. A file that
    another program made counts as lossless. An early end of its audio is a hint: it can be an old
    recording too, so the group may wait for your choice.
20. A converted file that another program changed isn't known for certain when it was converted
    before 0.9.9, or when it isn't a FLAC file. Then the group waits for your choice.
21. A lossless copy that was never analysed doesn't beat another one by its bit depth or sample
    rate alone. Analyse the audio, or choose the copy to keep. The *Basic* quality model doesn't
    compare bit depth or sample rate: between two lossless copies, the check for damage, the folder
    order and the tags decide.
22. A restored original keeps its older tags until research proposes new ones in Review. Your
    ratings and playlist entries follow it from the copy it replaces; that copy's reviewed tags
    don't.
23. After you remove duplicates or delete songs, run a scan before you remove more. Without it, a
    playlist file in a subfolder can keep naming a song that is gone.

## Plex limits

1. The Plex log patterns for the database-backup task were checked against a real log of a
   successful run (`patterns_verified` true); Plex's wording for a failed copy has not been
   seen, so a failure is recognised by the copy's non-zero result code, an ERROR/WARN line or the
   inferred failure wording.
2. The poster repair's undo restores only a former poster Plex still lists. Album merges (sync split
   repair, consolidation, the Various Artists repair) and artist merges have no automatic Undo; the
   journals keep every original container, item and track key for a manual split in Plex Web.
3. A joint credit is split by its joiners: a band named like a joint credit ("Earth, Wind & Fire")
   is told apart by its stored id's MusicBrainz name or, under `joint_credit_single_artist_check`
   = `artist_search` (default, since 0.8.1), by a MusicBrainz artist whose name or alias is the
   whole credit and whose id is the stored one; it is `unverified` when neither answers.
4. Whether Plex lists two same-named acts apart after a split is Plex's decision. The same-name
   check weighs words, years and at most the first 100 release-group and recording titles of each
   act; the agent-match identity check weighs words, years and names only (a candidate MusicBrainz
   knows nothing about is weighed by name); an agent match whose external ids list no MusicBrainz id
   cannot be compared (`agent_ids_unknown`).
5. The stored Plex view keeps only the fields a tranche's Plex check found different; a field
   written again since is left out. A `name_form` split needs the shorter name to be the longer
   one's last words.
6. A decided Various Artists tag is known only from BeatNeat's own records (applied proposals,
   Review decisions) and the convention albums; correct tags another tool wrote wait for research.
   The compilation flag is read only for files without an album-artist tag, at most 5,000 per
   comparison and per audit by default.
7. A track whose repair-first lane ran before its Full Auto decision (current tags, track artist
   only) is unchanged by the store-graphic hold, as by every other hold.
8. Activity-based scan ends rely on `library.update.section`; a Plex that lists no scan keeps the
   refreshing-flag-only wait, as does the artist-refresh wait. The new-item listing's `sort=id:desc`
   on tracks is checked against test fakes; if a server ignored it, comparisons would fall back to
   exact-path lookups and waits would end at their bound. A renamed file Plex indexed into an older
   item stays pending until the scan settles or the bound. Full Auto and, since 0.8.37, the
   desktop's Apply, Bulk Apply and renames pass the new-item watermark; syncs without one (a manual
   `plex.sync`, `review.apply.execute` and `review.apply.bulk_execute`) look renamed files up by
   path and keep the five-minute bound.
9. A batch requests one targeted scan per renamed folder; grouping folders under a common ancestor
   was evaluated and not done (little gain, and a larger ancestor makes Plex walk many unchanged
   files). The unification still captures playlists per batch and reads the artist catalog per
   preview.
10. The duplicate-album analysis and the release-id repair's Plex check read up to three files per
    album container for their MusicBrainz ids, because the inventory does not store them; turning
    `check_plex_albums` off per batch and running `plex.album_duplicates.audit` once at the end is
    faster.
11. Plex files a reparenting edit under the artist of that name but always into a new dateless
    `local://` container; no track edit moves a track into an existing album (none is documented; an
    `album.id.value` edit is untested), so splits are repaired by merging afterwards (inferred from
    observed behavior and python-plexapi's documentation, not a write experiment). Splits no current
    operation created are merged by `plex.album_duplicates.consolidate.execute`, by
    `plex.regroup.execute` (after `plex.check.resync` and tranche writes, and in the post-scan
    sweep) and, after the genre repair's writes, by its same-folder consolidation
    (`plex_merge_split_albums_after_writes`); a split the
    keep-separate rules keep apart is reported, not split further; cross-artist splits need a tag
    decision; a group with two agent matches is kept whole; tag reads stop at `max_tag_reads`.
    Merging albums with stale ids kept apart is a separate confirmed consolidation; whether Plex's
    agent re-matches an album after its files' release ids change is untested.
12. Plex's artist enrichment refresh may retitle a new artist item to its matched MusicBrainz name;
    artist comparisons fold case, so a case-only rename is not seen. The reparenting fields keep
    ASCII display punctuation (whether Plex accepts typographic punctuation there is untested), so a
    parent can be spelled in ASCII while its files use typographic marks; a re-filed track can land
    in a new ASCII item, Plex's agent may file it back (`refiled_tracks_still_here`, `unverified`,
    not retried), and Undo does not move re-filed tracks back. A diacritics difference is repaired
    toward the tags unless MusicBrainz names the act with them. The sort-title rule relies on Plex
    omitting a sort title equal to the title, so a sort title cleared to empty reads the same.
13. The MusicBrainz merge spelling needs a stored MusicBrainz name (never-researched artists stay
    for review, `no_musicbrainz_name`); `most_tracks` has no MusicBrainz confirmation beyond the
    several-artists guard. With `plex_artist_merge_require_canonical_tags` on, duplicates tagged
    with the other spelling are refused (`tags_still_differ`), and the unification writes no tags
    for an identity without a decided spelling, so such groups merge only with the setting off or an
    override.
14. Interrupted artist-name unifications, Plex artist merges and Plex album merges (journals ending
    at `STARTED` or `MERGED`) are not part of startup recovery or History > Recovery attention;
    `library.artist_names.journal` and `plex.album_duplicates.journal` list them (file transactions
    recover as always).
15. Playlist carry: a file moved outside BeatNeat, while `plex_playlist_carry` is off or while
    Plex is unreachable at capture (`capture_failed`) has no recorded carry, so run
    `plex.playlists.snapshot` before large batches; a removed file without a named successor stays
    `needs_successor`, and a successor not yet in Plex waits (`waiting_for_plex`); only the token
    account's own playlists are read and carried, never managed users' or smart playlists. A
    moved file's former folder is scanned after the automatic sync (`plex_rescan_former_folders`,
    since 0.8.37: the desktop's writes, `review.apply.execute` and Full Auto); the scan is
    requested, not waited for, so the old item goes when Plex finishes it (and only with Plex's
    "Empty trash automatically after every scan" on). A manual sync or a Bulk Apply through the
    API scans no former folder.
    The ratings and plays of renamed files have the same gaps: a file renamed outside
    BeatNeat, under `plex_rename_user_data_carry` `off` or while Plex is unreachable at capture
    has no recorded carry; plays are scrobbled (at most 1,000 per file) and the last-played time
    becomes the carry's; skips are not carried; a file Plex indexed without a sync from BeatNeat
    waits for `plex.renames.user_data.carry.execute` or the next sync of that file.
16. A duplicate-album merge removes the duplicate album items with their album-level rating, edits,
    collection memberships and added date; tracks keep their keys, plays, ratings and playlist
    entries. Merges last only while files stay put: a new folder of the same album becomes a new
    container and a file whose tags change can be re-filed on rescan; the durable fix is tag
    harmonization, which the audit only plans.
17. Plex sync and verification reach only files Plex has indexed; Plex's documented music formats
    exclude Monkey's Audio, so APE files are expected to be reported unmatched. When both the
    replaced and the re-added item still list a renamed path, the track is reported `not_in_plex`
    for review instead of repaired.
18. A departure from Various Artists or an album change is not proof of correct grouping or of the
    original studio album; per-track events precede final verification; autonomous Plex grouping is
    not measured; merge counters count only explicit merges. Artist-only or partial synchronization
    never authorizes the remaining fields.
19. `app_plex_url` works only when app.plex.tv is signed in and can reach the server (Remote Access
    or a resolvable plex.direct address).
20. Plex plays, ratings and matches (the Genre explorer, the Library's Plex filter and a
    track's details; 0.8.64):
    - The play counts and ratings are the token's account's. The server says only whether the
      token is its admin's (then it is account 1, when the server is also signed in to Plex).
      For any other token BeatNeat finds the account from a complete history's plays, only
      when nothing contradicts them; otherwise it stays unknown
      and Everyone counts the larger of a track's play count and its history plays. That can
      leave out plays from before Plex kept history, or count fewer plays than there were when
      the play count and the history hold different listeners' plays. A track marked unplayed
      in Plex keeps its history plays, which then contradict the plays' answer, so the account
      stays unknown. Other accounts have Plex's history only.
    - A play you delete in Plex stays counted until Read all plays again runs: every month
      early in the morning by default (the Read all Plex plays again setting: every week, every
      month or only when you choose it), or when you choose it. A read only adds plays,
      because Plex's paged history can't prove a play is gone. Read all plays again replaces
      the plays only when two full reads in a row list the same plays, so it keeps them while
      someone is playing; the automatic one then tries again the next night. It also keeps
      them when Plex doesn't say how many plays its history holds (not yet checked on a real
      server; `history_total_named` in `plex.plays.status` says whether the daily read's pages
      named it). Such a server never lets it finish, so the automatic one then waits a week or a
      month instead of trying every night. Unless the server says the sign-in is its owner's, it
      drops only the plays of accounts the reads listed, so a play another account deleted can
      stay counted.
    - A Plex track with several files counts on its first file, even when the Library has only
      another of its files.
    - A Library file whose name is partly composed and partly decomposed (accents) can miss its
      Plex match in the Library's Plex filter.
    - The Library's Plex filter shows a new read when the list is next read (a filter, a sort, a
      refresh, or a further page that finds another writer changed the list); until then its
      count and pages stay those of the read it was counted from.
    - When another writer changes the Library while a long list is open, the next page reads
      only the last page shown and the next one again. Rows further up stay as shown until the
      list is next read; a row that moved down from there shows once, where it is now, and a
      row added or moved up there is read and shown in its place.
    - A Played in bar opens the tracks it counted when the figure was read. A mark sent
      alone (by an automation client) has its tracks counted again from the current copies.
    - Continue starts a paused full re-read from the first page so both complete lists can
      be verified. The daily read has no separate controls and ends between pages when the app
      or server closes.
    - The read was built against a fake Plex server: its page time on a real library is an
      estimate (about 150 pages for 150,000 tracks).

## Other media server limits

When Navidrome is enabled, BeatNeat normally waits for it to
[read new tags before moving a file](../user-guide/media-servers.md#new-tags-first-then-the-move).
If the scan fails or a removed duplicate is still listed as missing, the new tags can
stay at the old path. Check the result and use **Review > More > Rename only…** to retry. Forcing the
move can lose plays.

1. A history or playlist Undo while the copy is still in recovery can't be re-applied later;
   carry it again from Duplicates.
2. A Duplicates restore gives a JRiver playlist's places back to the restored copy only where
   the playlist is unchanged since the removal; a changed one keeps the kept copy there.
3. A JRiver send interrupted by a Check from another window pauses; Continue finishes it.
4. When JRiver's own Auto-Import reads a changed file, it resets that file's JRiver-only values
   itself: its rating, and Genre, Album and Artist where the file has those tags. BeatNeat puts
   them back only after its own read of a file it wrote.
5. Kodi's smart playlists (`.xsp`) are never edited: a rule that names a moved folder or file
   name is only reported, for you to change in Kodi. Kodi's saved playlists follow changes only
   when the device's **Playlist folder** is set and reachable from this computer.
6. Kodi can't clear a last-played time (it sets one, but ignores an empty one): an Undo of a
   song that had none before gives it its rating and plays back and keeps the last-played time
   it was given, and a restore's give-back leaves the carried last-played time on a kept copy
   that had none.
7. Kodi 22 can't say whether it reaches a share. A share only Kodi can't reach (this computer
   sees its files) is not stale in the Clean's preview, so Kodi's Clean may still remove its
   songs: the songs it removed beyond the preview are reported after the Clean
   (`beyond_preview`), not prevented.
8. Kodi's remote control can't remove one song: a removed duplicate copy's old song stays in
   Kodi until **Clean the library** in Tools removes the songs whose files are gone.
9. Kodi lists two files with the same tags (album, disc, track, title) as one song, at whichever
   path it scanned last, and **clears the song's rating, plays and last played whenever a scan
   moves it to the other file**; the other copy's path is no longer listed. BeatNeat puts the
   history back after its own scans, doesn't scan a restored copy that shares the kept copy's
   song (or whose tags match the kept copy's), and doesn't scan a folder's parent whose other
   folders hold such a copy. Kodi's own library update can still move and clear a song.
10. Kodi 22 stamps today's date as the last-played time when a song with none gets plays
    above 0. A carry from a song with plays but no last-played time, onto a song with none,
    leaves today's date on it, and so does a restored copy's history put back that way.
11. Kodi 22 sometimes skips the scan of a folder that exists (after an earlier scan of it ran
    late, when the folder was gone). BeatNeat then scans the folder's parent once, inside
    the mapped folder; a folder directly in the mapped folder gets no such scan, and its
    change waits until Kodi lists the file.

## Library audit limits

1. The structural audit is parser validation, not full decoding, a damage verdict or write
   authority; old findings are not cleared automatically after an audit-version change, and
   large-ID3 warnings and older-version audits are re-audit candidates, not proven-healthy files.
   Stored audits keep their older wording until a file is audited again; a complete video MP4 is
   Attention, not damaged; a header-only `bitrate_missing` changes only on re-audit, and a row
   without a stored rate is corrected at the next scan.
2. The FLAC audit does not decode audio to compare STREAMINFO's MD5 (frame CRCs and sample count
   only); APE headers older than 3.98 get header sanity checks only.
3. `COMM:ID3v1 Comment:eng` frames without decisive evidence (`unproven`) are kept: they cannot be
   told apart from frames earlier taggers added.
4. Credits of files without evidence cannot be known or restored; dropped unreadable frames are not
   restored; `joined_frame_not_writable` (over 64 values or the length limits) and
   `joined_frame_not_representable` stay joined. The byte-identical-copy prefilter can miss MP4
   copies whose `moov` atom sits at the end of the file.
5. The approved-contradictions audit compares stored fingerprints; files never fingerprinted are
   compared by recording id only. (Since 0.8.37 a joint credit against one of its acts is another
   album artist, not a spelling.)
6. If the network share drops, or ffmpeg stops, while the Full decode check reads a file, that
   file's result can be wrong. The default run does not check it again; **Every file again**
   replaces the result. Use it only when ffmpeg and the share are steady: it can also replace good
   results if ffmpeg can't start. Fixed in 0.8.64.

## Automation interfaces and desktop

1. A refused or rolled-back transaction is a structured refusal on every transport (since 0.8.37
   also cover writes, duplicate removals, lossless conversions and folder-art moves: HTTP 409 with
   its code, the same in MCP and operation runs); an error no transaction anticipated still
   reaches an API client as a 500.
2. The playback bridge does not implement the newer MCP per-request envelope; a modern client must
   fall back to the `initialize` handshake. The built-in player uses Windows' default output device
   at full stream volume, positions may lag after a seek, and it stops when its process exits, so a
   CLI `automation call library.play` with the built-in player keeps running until the track or
   preview ends. The Claude app may ask the viewer to confirm `library_play` (it is not annotated
   read-only); host MCP servers are usable only by the account that published the Artifact and fail
   with `server_not_connected` outside the desktop app.
3. The 30-minute take-over idle cap is fixed. Hand writing to the server waits for this window's
   own work and its queued writes, not for work another client started through the server.
4. Background reads take turns with the window on Python's interpreter lock: beside a large read
   on a production-size library the window can pause for about 1 to 3 seconds (every journal table,
   the Library, Review and Activity are read on workers).
5. Home's recovery folder line shows the last measurement this process holds (the Settings walk, or
   a write's own check) with its age; Home never walks the folder itself, so it says "not measured
   yet" until something has. The background-walk state is only in `system.activity`
   `recovery_usage`.
6. When a newer pre-release exists, a final release behind it is reported only on the `final`
   channel. The MCP server and the terminal never schedule update checks. An update check already
   running when Safe Mode starts is discarded, not awaited. The user creates, stores, renews and
   revokes the GitHub token; it is sent with every check, including the attestation lookup.
7. Automation clients read the settings' informationals from the business logic document, not from
   `settings.get`.
8. Write Cover Only writes one track's cover (or its tags' album cohort) and reports progress per
   write, not per file; its Plex poster update follows the automation path's Plex sync.
9. Reduced motion stops Qt's animations only; the platform's own window animations follow Windows'
   settings.
10. Home's recent changes cover the journals the desktop can undo (managed tag and path Applies,
    Bulk Applies, cover embeds, filename renames and duplicate or Library removals with their
    restores); other journaled repairs and conversions are listed in Activity and their own
    journals. Home offers Undo only for the change the existing Undo reverses (the latest of each
    kind); its View opens the change's row in Activity.
    - Activity can [undo a group of Review writes or a single song](../user-guide/activity-undo-and-recovery.md#activity).
      Review the list first. A changed file or missing backup can rule out a restore.
      Use **All journal entries** to find older records outside the recent activity feed.
      Restore duplicates in Duplicates and undo Plex repairs in their own tools.
    - Eight tools run in five steps in Tools (Artist names, Release IDs, Credits, Comment frames,
      Plex artist items, Duplicate albums, Files named as another
      format, Compare with backup copies), and each audit can be stopped. Their retired windows'
      options are on the page (filters, Load more, options, More actions, the selected row in full
      and the Results tab; Artist names, Release IDs and Credits since 0.8.36, the others since
      0.8.37). Folder posters, Genres, Read cover facts, Write a cover, the Full decode check and
      the FLAC conversion open their window; Sync to Plex, Sync a folder to Plex, the integrity
      audit and
      the final-frame repair act on the Library selection or their own prompt.
11. The mouse's back and forward buttons are taken over the window's own surfaces and its scrolled
    views; a control that keeps those buttons itself (none does today) would not pass them on.
12. The Assistant keeps chat only while the window is open and accepts up to
    25 selected tracks as context. It can offer Deep Research or
    [prepare previews](../user-guide/the-assistant.md#preview-file-changes)
    for approved tags, a saved cover, genre repair or approved duplicate swaps.
    You review and confirm each write in the desktop.

    A model without tool calls can answer only from the question. OpenAI-compatible
    services must stream tool calls. BeatNeat sends them no output token limit.
    Requests stop after 60 seconds without data or 180 seconds in total. A
    **Show in Library** link names up to 500 tracks.
13. IBM Plex Sans ships as one variable font. On Windows its 600 weight is the font's SemiBold
    instance; on Linux Qt's FreeType font database resolves 600 to the Regular face and synthesizes
    bold only from 700, so semi-bold text there renders regular. Barlow and IBM Plex Mono ship as
    separate weight files and are not affected.
14. Analytics leaves out what the stored data cannot answer: the codec inside a container (formats
    are counted by file type; ALAC in an M4A is not counted as lossless), MusicBrainz ID
    coverage (the Library rows do not keep the IDs), studio and live albums, writes by field (the
    journals keep the values written, not which changed), Plex plays and ratings per track (Plex's
    own database; Analytics makes no Plex request) and the provider cache hit rate (not stored).
    Its over-time charts start with the first statistics snapshot (one point a day); a track counts
    under each of its genres (since 0.8.36), and genres group by SQLite's ASCII-only case folding,
    so "Électro" and "électro" are two genres; months and weeks follow this computer's time zone.
    Analytics' Plex repairs have no drill-down (Activity lists Plex artist repairs and merges and
    album merges, not poster, playlist or regroup repairs), and the snapshot charts drill into the
    current tracks, not the tracks of a past day.
15. The extension for the Claude app does not update itself. After a BeatNeat update it shows the
    earlier version until you save and install it again. Uninstalling BeatNeat leaves it in the Claude
    app; remove it there under Settings > Extensions.

## Database and providers

- Review's spelling indexes use deterministic functions registered by BeatNeat.
  An external SQLite connection without those functions can read the inventory and run
  `quick_check`. It needs the application functions for a full integrity check, compaction,
  rebuilding those indexes, and updates to their indexed inventory fields. The recording
  projection triggers also require the application functions to insert or change a MusicBrainz
  recording document. Run `beatneat automation status --full-integrity` for a full check of the
  live database through a read-only connection. **Back up the database** checks the backup snapshot
  (`maintenance.database.backup`). **Compact database**
  (`maintenance.database.compact`) registers the same functions before `VACUUM INTO`.
  A desktop or automation writer verifies the indexes and rebuilds mismatches when it starts.

1. `sqlite_busy_wait_seconds` is not measurable with Python's `sqlite3` API.
2. A submitted database prune stops between two batches of research runs; a stopped prune's plan is
   not resumed, and a new preview plans what is left. The prune is conservative: it keeps a research
   run whole for any reader found and protects the alias check's rows for every recording a current
   or applied candidate names. Bulk journal compaction cannot shrink an event whose lists differ
   from its intent's.
3. A schema upgrade is refused while another live process holds the writer lease (since 0.8.37:
   the start stops and names that process); a process that holds no lease (a one-shot script that
   opens the database without `create_database`) is not seen.
4. A backup retention or Clear All plan is one page of at most 10,000 transactions, oldest first
   (`remaining` says what is left); Clear All never takes a backup that recovery still needs, one
   newer than the cutoff, or a folder no journal names (`protected_operation_count`). The songs of a
   batch that has not ended count as needed, also after the batch was marked as resolved
   (`kept_for_interrupted`).
5. Fair provider turns apply only to requests that name their caller; untagged requests share the
   discovery side as `other`.
6. The tranche overlap check reads every committed Apply's and cover change's decoded payload for
   its `after` hashes (no column holds them): about 3 s for the files and 1 s for the covers per 400
   hashes on a 1.3-million-event journal.
7. The bounded `ANALYZE` the application runs (`analysis_limit` 1000) estimates a column with few
   values (an event type, a status) at about 1,001 rows a value: 29 of production's 165 indexes are
   off by 10 times or more. The journal lookups where that cost seconds name their index; other
   queries rely on the estimates.
- **An explicit downgrade below migration 0172 forgets an interrupted run's kept Pause.** A
  measurement whose program ended before it reached your Pause stays paused for you (0.8.64).
  Nothing downgrades a database when it opens; only an explicit Alembic downgrade below 0172
  (`alembic downgrade`, by hand) loses that mark, because a finished run's row never changes.
  After it, the next overnight window continues that measurement; pause it again in Activity
  once it runs.

**[Project status](../project-status.md)** · Previous: [Security and transaction behavior](../project-status.md#security-and-transaction-behavior) · Next: [Roadmap and backlog](../project-status.md#roadmap-and-backlog)
