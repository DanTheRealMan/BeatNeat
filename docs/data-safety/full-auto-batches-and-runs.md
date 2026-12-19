# Full Auto, batches and runs

**[Data safety](../data-safety.md)** · Previous: [Research and curation rules](research-and-curation-rules.md) · Next: [The writer lease, drain and readiness](../data-safety.md#the-writer-lease-drain-and-readiness)

## Windows and lanes

Full Auto can research several of your selected songs at once. It still decides what to
change in the order you selected them. You may see it start work on later songs while it
finishes saving earlier ones.

- Full Auto can prepare evidence in groups of 12 to 48 selected tracks. Each group is
  called a window. Up to three tasks at a time handle fingerprints and ordinary matches.
  Deep Research and saved artwork use up to six. One task can prepare the next group
  while the app finishes decisions and writes for the current one.
- A newly queued provider task starts whenever a worker frees, and known unreadable sources are
  quarantined before network research.
- Metadata and filename mutations and every database commit stay on one deterministic
  selection-ordered write lane.
- Up to four independent members of one verified album cohort may stage and promote the same already
  validated artwork bytes concurrently; each member still receives its own recovery backup,
  source-identity checks, transaction journal and serialized projection.

## Unreadable sources

Full Auto separately classifies an unreadable source. It may report a still-exact transaction backup
after size and SHA-256 verification, but it never restores that backup without a separate explicit
recovery operation. The public `library.source_recovery.review` operation exposes only this
classification step for up to 1,000 exact current inventory paths. It cannot select a backup, create
restore authority or mutate a file; restoration still requires the existing exact preview and
confirmation workflow, or an external known-good source you supply.

## When the recovery limit blocks a write

When the configured recovery-location limit blocks a planned backup, Full Auto emits one prominent
batch alert, classifies that exact item as `recovery_capacity_required`, and stops at the verified
track boundary. It does not research the rest of a batch against a limit that cannot improve while
the writer owns the recovery root, start the blocked media mutation, delete recovery evidence, or
misreport the stop as an unexpected failure. After reviewed terminal recovery files are moved to the
Recycle Bin or the limit is deliberately changed, resubmit the exact stopped and unstarted tracks.
See [Backups, the recovery limit and Undo](../data-safety.md#backups-the-recovery-limit-and-undo).

## Confirmation previews

Preview identity reuse (`full_auto_preview_identity_reuse`, default `size_mtime_memo`): a batch's
confirmation preview may take a file's SHA-256 from the plan's preview of the same write round when
the file's size and modification time are unchanged. The write's transaction still hashes the bytes
it reads, binds its backup to them and verifies them before promotion, so a write never promotes
over bytes it did not back up. A change that keeps both the size and the modification time is not
seen by the confirmation itself; `rehash` hashes every file again for the confirmation.

If research finds a new lyrics or image destination, that song waits for a
[fresh preview and confirmation](../automation/full-auto.md#running-a-full-auto-batch).
The proposed paths in the result cannot authorize a write. After a Navidrome scan,
Full Auto checks the move again. A completed tag write keeps its receipt and Undo.

By default Full Auto also keeps the song in place when a `.cue` file beside it names it
or cannot be checked. Tags can still change in place. Full Auto never follows a file
path from a cue sheet or rewrites the sheet. Manual Apply and Rename have no such check.

## Tranche jobs

- A tranche `frames_only` row is written only when its Apply preview changes nothing but the
  compilation-rule frames; any other planned change skips it before the file is touched
  (`frames_only_other_change`), as `library.stale_frames.rewrite.execute` does.
- The tranche's source checks read the files (the integrity audit, journaled as always; fpcalc). The
  fingerprint decode fallback reads the source once with ffmpeg into a temporary mono 11025 Hz copy
  that is always deleted. A damaged file stays refused; its replacement copies are proposals for the
  duplicates lane (managed recovery, never a deletion).
- Retry round (`tranche_retry_round`, default `once`): a retried row whose file no longer has its
  frozen hash is skipped (`source_changed_since_review`); every retry goes through its own plan,
  preview, backup and verification; a standing refusal is taken in again only when an outage
  explains it.
- A tranche item already written is never planned again; a file a killed process wrote is recognized
  by its frozen hash and not rewritten.
- A taken standardized name: the file holding it is only read (never moved, renamed or deleted). A
  copy of the same audio keeps its own name and is named for the duplicates lane; other audio takes
  the first free numbered name in the same folder.
- Numbered titles (the repeated-titles rule, `title_repeat_suffix`) are written only
  through approvals (the tranche preview's rows, or a follow-up row), so the durable authority's
  title check is unchanged.

## Storage outages

A storage outage never writes, fails or quarantines anything:

- A tranche job stops between items and waits, rereads and retries, or pauses with its unfinished
  items `recorded`.
- A track written before the outage keeps its receipt and is never written twice (its frozen hash
  tells an earlier attempt).
- The server resumes such a run only while it accepts writes (never read-only, recovering or
  draining), each run once (a database claim).
- Scans and integrity audits record nothing for a file whose storage does not answer, so a healthy
  file is never left marked unreadable or damaged by an outage, and no outage refusal is remembered
  as standing.
- For absolute Linux paths, the outage check uses the visible mount for that path, including bind
  mounts that share a device with their parent. The application falls back to the normal mount-point
  check if the mount table is unavailable. For paths through symbolic links, the lookup uses the
  supplied path. [Linux mount table](https://www.kernel.org/doc/html/latest/filesystems/proc.html#proc-pid-mountinfo-information-about-mounts)

## Operation runs and the research lane

- A run (`operations.runs.submit`) is admitted exactly as the direct call is (the writer lease,
  recovery and drain refuse it the same way) and runs the same operation with the same preview
  binding, source identity, backup, journal, recovery and Undo; only where its result goes differs.
  A resume never reuses a stored confirmation for Full Auto or a Plex sync: it needs the
  confirmation of a new preview of the paths left.
- The run's record is stored by its own short transactions, never inside an operation's transaction.
  A finished run never changes (the database refuses it), so an interrupted run is never turned into
  a success. Retention deletes only finished runs' records, never a journal, backup or History
  entry.
- A file is never researched while a media write is working on it: a research operation and a write
  that name a common file (or an operation whose files cannot be told) are never admitted together,
  under the same lock as the write gate. Research never writes a file.
- Research beside writes (`research_lane_conflict`): a research call is registered with the files it
  may read, under the lock that admits writes, and its handler reads only those; a file a write
  holds is never researched at the same time.
- `system.drain` counts and refuses both lanes; `stop_runs` stops runs only at their safe boundaries
  (between tracks), never inside a track's write.

## Resuming after a drain

The restarted API server resumes only the runs a drain paused that need no new preview, never while
it is read-only, recovering or draining, each at most once (a database claim), exactly as
`operations.runs.resume` would: the same arguments, the same lane admission, and every write through
its preview binding, verified backup, journal and Undo. Operator pauses, interrupted runs, cancelled
runs and preview-bound runs are never resumed on their own.

**[Data safety](../data-safety.md)** · Previous: [Research and curation rules](research-and-curation-rules.md) · Next: [The writer lease, drain and readiness](../data-safety.md#the-writer-lease-drain-and-readiness)
