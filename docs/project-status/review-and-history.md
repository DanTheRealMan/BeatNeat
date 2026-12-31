# Review and History

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Deep Research and the release engine](deep-research.md) · Next: [Full Auto, tranches and operation runs](full-auto-and-runs.md)

| Capability | Current behavior |
|---|---|
| Review queue | Paged queue (`review.queue.list`) with before/after metadata, evidence, confidence, provenance, duration integrity, candidate alternatives (`review.candidates.list`, `review.dossier.get`) and a Keep current choice for every managed field |
| Review hover card | Hovering a queue row for about half a second shows the proposal's gist from the same structured why: the state, a damaged file's damage first, the verdict, two meters, only the values that change, at most two reasons to check and the sources and rules; a summary for a multi-row selection; built off the GUI thread for the hovered row only and cached by candidate id (`review_row_hover`: card, short text, off) |
| Why this proposal | Part of the proposal card, under its header (folded by default, remembered folded sections): two meters, the verdict, Check before approving, the steps in order of precedence with the deciding rule and the kept and overruled sources, the evidence and the rules that changed nothing, in plain words. The engine stores a small record of it beside its sentence (`why_json`, migration 0087: rule ids, facts and the file as it was, rendered when read); older proposals are mapped from their sentence (292,140 of 292,142 production candidates map fully). `review.why.get`, `review.dossier.get` and `review.queue.list` (`include_why`) expose it |
| Wikidata release evidence | **Check Wikidata release** (`review.release_corroboration.get`) gives linked CC0 evidence for a selected proposal that has an album title and performer but no attached MusicBrainz release identity. It is on by default and follows Network privacy. It does not feed ranking or Apply. |
| Approvals | `review.approve`, conservative `review.approve_all`, `review.approve_values` (reviewer values), `review.keep`, `review.reject`; approval grants no write authority |
| Reviewer decisions | Durable decisions that follow renames (`review.decisions.record`, `.list`, `.revoke`, `.reconcile`) |
| Damaged sources | A Damaged sources (N) tab; approvals in bulk skip damaged sources |
| Apply and Undo | `review.apply.preview` / `.execute`, `review.apply.bulk_preview` / `.bulk_execute` (2-256), `review.undo`, `review.bulk_undo`. Exact track companions and eligible folder images are previewed and journaled with a path change. Apply keeps the confirmed backup choice through a queue or restart. The configured drive or share spelling applies to new backups. Undo and recovery use the path recorded in each journal. |
| Local lyrics | [Copy local lyrics](../user-guide/review-and-apply.md#copy-local-lyrics) compares a selected song and its adjacent UTF-8 file. The separate opt-in starts off. One confirmation creates a new file or fills an empty tag. Each copy has a verified backup and Undo. |
| Reviewed lyrics | `review.lyrics.preview` / `.execute` and `review.undo`. Lookup is opt-in. Fill an empty lyrics tag or also save an exact synced lyrics file when `lyrics_write_lrc` is on. |
| Album and Library lyrics | `library.lyrics.batch.lookup` checkpoints a resumable LRCLIB run. `library.lyrics.batch.preview` and `.execute` confirm exact groups of up to 16 empty tags and optional synced lyrics files. Each batch has one verified Undo. |
| History | Paged, append-only History (`history.list`) of decisions, file, artwork, batch and filename transactions, recoverable removals and workflow failures |
| Recovery attention | `history.recovery_attention` and `.reconcile` finish exact projections or route paths back to Review |
| Rechecks | Recheck Filename Conflicts, Recheck Selected Albums and Recheck All Original Albums (see [Deep Research](deep-research.md)). A matching Deep Research result retains the original unused manual approval and candidate. A changed proposal requires another decision. |

<details>
<summary>Review and History: finer rules</summary>

- **Queue rows.** Workflow-stage counts come from actionable current rows (effective metadata,
  filename/path or missing-artwork decisions), not stale inventory flags or already-current
  candidates; applied and approved rows keep their own stage counts. A provider result whose
  normalized title, artist and album already match a file that has embedded artwork stays in
  Research but creates no Review row; matching files without artwork still enter Review so artwork
  can be found. Rows separately label metadata changes, missing-artwork work and no-change states;
  active queries separate a newer proposal from earlier applied history. Review and Library
  count a write only while its research run still belongs to the file and Undo has not
  reversed it. The journal flags later changes observed by a scan on the page of decisions.
  Review keeps a draft and the chosen alternative when it reloads the same proposal.
  A waiting action checks every selected song and proposal, the chosen alternative,
  the edited values and the evidence note. A change cancels the entire action.
- **Duration evidence.** Rows carry `duration_local_seconds`, `duration_expected_seconds`,
  `duration_delta_percent`, `duration_kind` (`edit`, `extended`, `medley`, `truncated`, `header`)
  and `duration_header_seconds`, derived from stored `duration_integrity` evidence (exact local and
  reference seconds, percentage and direction, for a listening review). The `medley` and `truncated`
  kinds are Review heuristics and never authorize a write or removal.
- **Choices.** Effective choices, including per-field Keep current, are frozen into the approval and
  feed the exact preview and manifest without broadening write authority. Completing the last
  changed field's Keep current enables Approve; that approval persists the effective values and
  shows the row as **No Changes** across refreshes, restarts and every interface only when no
  filename or path change remains, otherwise the filename/path proposal stays pending. Fresh single
  and bulk Apply authority materializes legacy "preserve current" Album, Date and Genre values
  before the manifest is built. Missing Album, Date or Genre evidence keeps the current tag in every
  interface; absence never becomes deletion.
- **Review with the server writing.** The [verified local server](../user-guide/automation-server.md#when-the-window-opens-read-only)
  can handle **Approve all**, the Apply bar, Bulk Apply and Undo. An **Approve all**
  preview lasts ten minutes on the same server. The server saves up to 500 approvals
  together and reports any proposals that changed. Stopping keeps earlier groups.
- **Saved covers.** The server records the chosen cover with its approval, shows the
  saved choice in the Apply preview and writes it after the tags. Its Undo checks the
  matching receipt. After a stopped batch, open **Activity** for any saved covers still
  waiting to be written.
- **Approve and apply now.** The verified local writer prepares the exact selected approvals
  and commits them together after confirmation. The desktop then previews Apply from those
  approval IDs and the same file identities. Declining Apply keeps the recorded approvals.
- **Genres.** Genre proposals use canonical spelling (provider labels become concise forms such as
  Rock, Folk, Country, Electronic), prefer release and album evidence and choose a directly sourced
  specific child over a broad parent. Strong same-album consensus may fill a missing value; artist
  consensus only refines a compatible parent. MusicBrainz recording genres can provide a sourced
  broad Genre when structured album research supplies none.
- **Display normalization.** Current and proposed text is compared after display normalization
  (compatible Unicode, typographic quote and dash variants, case, repeated whitespace, invisible
  formatting controls), so `I can't` against `I can’t` shows no false change.
- **Plain punctuation.** Research's typographic marks in a title or an album (a U+2010 hyphen,
  curly apostrophes and quotes, dashes, the ellipsis) are shown, approved and written as plain
  ASCII marks unless the file's own value uses that mark (`research_punctuation` = `plain`,
  0.8.37), on every route; artist names keep the Plex spelling, and a reviewer's own values and a
  written twin's are recorded exactly.
- **Approval rules.** Single and bounded bulk decisions are preflighted and transactional. Approve
  All and multi-row Approve skip damaged sources (`skipped_damaged_sources`), rows marked
  **File name disagrees**, rejected releases and risky album rows. A multi-row Approve & Apply that includes a
  damaged source stops; a one-row approval stays the reviewer's decision. An **Album Recheck
  Needed** row keeps Approve and Approve & Apply; automation approval returns
  `album_recheck_recommended`. Approving one proposal keeps that row selected and enables Apply when
  its backup and safety prerequisites are met.
- **Reviewer values** (`review.approve_values`, desktop Approve Values…). Title, artist, album,
  album artist, date (`YYYY`, `YYYY-MM`, `YYYY-MM-DD`), genre, composer and track/disc numbers with
  a required evidence note, stored as a `manual-values` candidate and shown in History as "Approved
  values". `release_candidate_id` keeps a candidate's release context; track and disc numbers are
  accepted without an album change; approved credits take the Library's spelling
  (`approved_credit_spelling` = `library`). Without research (`approve_values_without_research`, on)
  a minimal manual identification run is recorded (status `completed`, disposition `manual_values`,
  resolver/scoring `manual-values-v1`, no provider attempt, the scanned size and mtime) on the
  fingerprint row or a source-bound anchor `manual:v1:<record>:<size>:<mtime>`; results add
  `identification_run_created` and `identification_run_id`; Library processing then does not
  fingerprint the unchanged track, while an explicit fingerprint starts its identification over.
- **Manual approvals** are authoritative: never re-researched or album-rechecked; a file change
  resets them. Approvals saved before a spelling rule keep their recorded values: an automatic one
  until research or a lock refresh renews it, a manual one until a reviewer approves again.
- **Reviewer decisions.**
  - Kinds `keep`, `hold`, `values`, `candidate` (by MusicBrainz `release_id`, not a candidate id),
    `reject` and `cover`; append-only with events `approved`, `closed`, `stale`, `superseded`,
    `revoked`, transitions enforced by a trigger. A decision belongs to the inventory record and
    follows renames; `reviewer_decision_id` reopens the row inside the approval's transaction.
  - A `candidate` or `values` decision becomes the track's manual approval on whatever research run
    is current. A decision that no longer fits (stale reasons `audio_changed`, `tags_changed`,
    `release_not_in_evidence`, `written_values_changed`) is recorded stale and never written again;
    a decision is never re-applied after an Undo.
  - A rejected release is never re-proposed or approved automatically: Full Auto holds it
    (`reviewer_rejected_release`), Approve All skips it, `review.candidates.list` marks
    `reviewer_rejected`, and a reviewer's own approval retires the rejection. A disagreeing manual
    approval, values approval or keep-unresolved supersedes an active decision. `review.queue.list`
    adds `reviewer_decision` and `undecided_only`.
  - A stale decision lets the track take Full Auto's ordinary route, reported stale
    (`reviewer_decision_stale_route` = `ordinary`; `ordinary_attention`, `hold`); an undone write is
    never written again. `reviewer_decision_pending_attention` (off). With
    `reviewer_decisions_close_research` off, Library processing researches a row that a keep or
    written decision closed; recording a keep closes its own row whatever the value. A cover
    decision that no longer fits, or whose file changed, is skipped and reported
    (`artwork_choice_decision_errors`).
  - Desktop: Evidence > Reviewer decision shows the selected tracks' open decisions and records Keep
    Current Tags…, Hold…, Reject This Release…, Choose This Candidate's Release…, My Values… and
    Cover… (also under More); each dialog lists the tracks and requires a note; nothing is
    written to files; no decision is recorded while a background task processes the track. Review >
    Decisions lists every decision (filters by kind and status, stale first; current, decided and
    former paths; events) with Revoke… (reason required), Reconcile… (confirmed) and Open track;
    every write is a `review.decisions.*` call on a worker thread.
- **Written-twin checks.** A twin Full Auto approved itself is followed only when its written title,
  artist, album and album artist pass the value checks (`doubtful_written_value`: barcode-like
  catalog identifiers, bare 8-digit album or 12-digit title or credit codes, placeholders, paths or
  file names, the copy's or twin's own composite name; names that are numbers such as "1985",
  "90125" or "311" pass), else `written_twin_values_doubtful` with `doubtful_values`. It is followed
  only when it keeps the copy's version (`written_version_changes`: the shared source-version rules
  on the copy's album, title qualifier, file-name title and research live/remix markers), else
  `written_twin_version_changed` with `version_changes`; an album that merely looks like a remix
  collection (`looks_like_remix_album_title`) is no version evidence. A twin whose write kept the
  file's own date, when that year is later than the written album's first release, is held
  (`written_twin_values_doubtful`, field `date`); a catalog-corroborated year that research itself
  wrote (`_full_auto_disputed_album_year`) is followed; a twin that followed a twin is dated by the
  researched twin it followed. A reviewer's twin is followed as it stands.
- **History.** File, Batch and Artwork tabs use the full workspace height and expose the newest
  eligible restart-safe Undo beside each feed. Group identification appears at once as
  Identification / Research and ends as a completed, stopped, cancelled or failed summary under the
  same operation identity. Folder-art events are listed apart (`folder_art_recovery`, display kinds
  "Folder Artwork Quarantine" and "Folder Artwork Restore"); removal lists are "newest N" views per
  group. Immutable detached decision snapshots are protected against direct update or delete.
- **Recovery attention.** It uses the latest head of every file, artwork and batch transaction, so
  the startup count cannot hide behind a recent-history limit. Its full-row-highlighted History tab
  separates blocked inventory projection from explicit recovery failure; a single or multi-selection
  can finish an exact eligible projection without rewriting media or route paths to Review for fresh
  authority. Stages include *Interrupted before promotion*, *Superseded by a later write* and
  *Committed write not recorded* (`interrupted_stage_path`, `superseded_by_operation_id`); reconcile
  items add `resolution` and the result `resolutions`. History > Reconcile always judges again.
- **Damaged files list** (the Review filters rail's Other lists). Plain-language damage, guidance to replace the file from a known-good
  source, Show in Library and Open proposal; a red row, badge and Evidence warning.
- **Confidence tones.** A proposal row is green at 80 % or above, grey from 55 % through 79 %, red
  below 55 % and untinted without a score; the number stays visible and Help's state badges page
  documents the thresholds.
- **Links.** Allowlisted provider-source links and encoded MusicBrainz/Discogs search links.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Deep Research and the release engine](deep-research.md) · Next: [Full Auto, tranches and operation runs](full-auto-and-runs.md)
