# Identification

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Formats, conversions and repairs](formats-conversions-and-repairs.md) · Next: [Deep Research and the release engine](deep-research.md)

| Capability | Current behavior |
|---|---|
| Fingerprinting | Local Chromaprint (algorithm 2) through `fpcalc` (`library.fingerprint`); `library.fingerprint.missing` fingerprints everything missing as one resumable run |
| AcoustID and MusicBrainz | Opt-in recording lookup (`library.identify`) with keyring credentials, rate limits, retries, a normalized cache and truthful blocked, failed and no-match states |
| MusicBrainz mirror | Optional self-hosted mirror (`musicbrainz_mirror_url`), health in `system.status`, fallback to musicbrainz.org at 1 request/s (`musicbrainz_mirror_fallback` = `public_rate_limited`) |
| Filename identity | An explicit `Artist - Title` filename is independent identity evidence; a material duration mismatch blocks ordinary identification |
| Short clips | Under 3 s: its own "too short to fingerprint" state; under 30 s: containment matching (`fingerprint_short_clip_containment` = `contain`) |
| Decode fallback | fpcalc failures fall back to an ffmpeg decode (`fingerprint_decode_fallback` = `decode_on_failure`) |
| Audio-cohort reuse | Strong canonical evidence is reused across files with the same fingerprint and duration |
| Written twins | A file byte-identical to one whose reviewed metadata was written follows that write (`library.written_twins.lookup`) |
| Identification state | Identified, ambiguous or unresolved as research and Review decided; kept through BeatNeat's own writes, an Undo and a fingerprint of the same audio; `library.identification.repair.preview` / `.execute` derive the states earlier writes reset from durable evidence (database only, journaled, idempotent) |

<details>
<summary>Identification: finer rules</summary>

- **fpcalc.** Executable and JSON validation, timeout, cancellation and deduplication; Windows
  children use `CREATE_NO_WINDOW`. An MP3 fpcalc cannot decode is fingerprinted from a temporary
  complete-frame copy (at least 90 % of the audio, at most 256 MiB, always deleted, source
  unchanged); a track that stays unfingerprintable goes to Deep Research from its tags, filename and
  duration. Interrupted local fingerprints return to a visible retry queue and resume only when the
  automatic-fingerprinting preference permits.
- **Missing-fingerprint run.** Lane-admitted chunks (`fingerprint_run_chunk_size` 256,
  `fingerprint_run_workers` 3), `fingerprint_skip_folders`, ordering with `deferred_stale` and
  `va_first`; a chunk waits while an unbounded write (a resumed tranche job) runs.
- **AcoustID.** Deduplicated recording matches are evaluated in score order; evaluation stops once
  the persisted proposal reaches the 80 % strong-confidence threshold, otherwise it continues
  through the bounded candidate set. Complete bounded release chronology is kept for every evaluated
  recording; a recording lookup listing fewer than 25 releases (each with credit and album group) is
  complete and skips the paged release browse. AcoustID identification ranks each recording's
  releases (`rank_release_contexts`, an `original_album_rank_bonus` of at least 0.10), stops at the
  first high-confidence album, checks the next 10 cached unopened recordings, uses cached recordings
  only for further leads and carries no Deep Research resolver.
- **Dossiers.** Candidates carry distinct recording and release confidence; release confidence uses
  its own policy-calibrated user-facing bands. The Review picker appends only the fields that differ
  between alternatives (album, date, edition, provider, recording/release identity, confidence) and
  offers a full comparison tooltip.
- **Filename identity.** Conflicting fingerprint candidates cannot become Ready through raw provider
  confidence. A duration mismatch over 12 s or 8 % blocks ordinary identification unless a known
  version is declared. Candidates persisted under an earlier identity policy are re-evaluated even
  when their proof marker is current. **File name disagrees** marks conflicting proposals.
  Review compares both names, accepts verified unambiguous aliases and matching album-style names,
  and reports when a repeat Deep Research run finds the same song. Approve All skips these rows.
- **Mirror.** `musicbrainz_mirror_url` is machine-local and empty by default;
  `musicbrainz_mirror_requests_per_second` 10.0 (1-50), Settings > Identification and research. Every MusicBrainz
  request goes to the mirror at its own rate and circuit breaker; plain `http://` is accepted only
  for this computer; musicbrainz.org is never accepted as a mirror and keeps 1 request/s.
- **Credits.** MusicBrainz releases keep their artist-credit names (`artist_credit_names`, also in
  the recording cache).
- **Audio cohorts.** Strong canonical release evidence is reused across files with the same
  deduplicated Chromaprint payload and duration when their filename and tag identities agree; only
  members of one cohort serialize until the first result is durable; same-fingerprint identification
  is narrowly serialized so duplicate-audio members cannot race one provider job. Named-album reuse
  is confirmation-only (case/whitespace-equivalent title, agreeing album artists).
- **Written twins.**
  - Identification and Deep Research (and so `library.process`, Full Auto, `library.identify`,
    `library.deep_research` and the Review rechecks) first look for a committed, Apply-authorized
    write of another inventory file that started from the file's exact bytes (size and whole-file
    SHA-256): its metadata write, or a truncated-frame repair or cover write before it.
  - The twin's later committed writes bound to its record (renames keep it) are followed to the last
    metadata write still in effect; undone and byte-unchanged writes do not count; the write must
    execute an approved Review decision and visibly change a managed tag; of several twins the most
    recently written wins. An Apply counts as undone unless every Undo of it (a `file_undo` or
    `artwork_undo` whose `parent_operation_id` is the write, bulk members judged alike) ended
    `ABORTED`, `ROLLED_BACK` or `RECOVERED_NOT_PROMOTED`.
  - The twin proposal is the only candidate: provider `written-twin` (resolver `written-twin-v1`),
    confidence 1.0, exactly the written values, Review reason *Byte-identical to "<twin path>",
    whose reviewed metadata was written on <date>*, evidence `byte_identical_twin_write` /
    `byte_identical_twin_cover`, no provider request and no artwork discovery.
  - Full Auto looks the twin up again and approves the written values on every route; it embeds the
    twin's catalog cover when its address and SHA-256 were recorded, otherwise keeps the copy's
    cover (`artwork_stale_reason` `written_twin_cover_kept` / `written_twin_cover_not_carried`);
    items report `written_twin`, `artwork_choice` `written_twin` and the result
    `written_twin_count`. A twin's values, a reviewer's included, are carried only when today's
    rules accept them (`written_twin_checks` = `todays_rules`, hold `written_twin_rule_conflict`);
    the featured-credit and album-artist-variant rules apply to them too.
  - Holds: `written_twin_changed` (undone or rewritten since, or the copy changed),
    `written_twin_policy_changed` (a Full Auto twin whose research stamp, such as
    `deep-v12-<album>-<credit>-<join>`, does not name today's `original_album_policy`,
    `featured_artist_policy`, `featured_artist_join_style` and album-choice settings; not applied to
    a reviewer-approved twin), `written_twin_kept_current`, `written_twin_values_doubtful` and
    `written_twin_version_changed` (see [Review](review-and-history.md)). Twin holds are never closed
    as Verified correct as is.
  - `library.process` researches a copy whose proposal does not yet follow its twin even when
    settled (`written_twin_carried`), never one that follows it, and again one whose twin write was
    undone or rewritten; a copy whose own latest decision is manual or a keep is never researched
    for its twin.
  - The inventory stores no whole-file hashes: a possible twin is hashed on demand (streamed,
    identity-checked) and the digest cached by path, size and modification time; a file is hashed
    only when some committed write started from a file of its exact size; Full Auto's preview seeds
    the cache. A copy written from its twin's values gets no twin-specific Plex step; its poster is
    reconciled by the usual post-Apply Plex lanes.
  - `library.written_twins.lookup` (read-only) reports, for up to 256 files, the twin, its values
    and cover, whether the current proposal follows it, `version_changes` and
    `held_for_version_change`.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Formats, conversions and repairs](formats-conversions-and-repairs.md) · Next: [Deep Research and the release engine](deep-research.md)
