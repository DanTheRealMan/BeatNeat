# Research and curation rules

**[Data safety](../data-safety.md)** · Previous: [Plex](plex.md) · Next: [Full Auto, batches and runs](full-auto-batches-and-runs.md)

## Rules change proposals, not the write path

The library-curation rules (the album-choice, release, accuracy and naming rules under **Settings > Albums and releases** and **Settings > Covers and art**, described in [Album choice rules](../album-choice-rules.md) and
[How BeatNeat works](../business-logic.md)) only order, build, mark, date, spell and hold research
proposals and audit items. Nothing is written without a reviewer's approval or a proven Full Auto
route, and every write goes through the preview, a verified backup, the journal and Undo. Rules that
also change what a write contains are listed in [Reviewer values, spellings and album
artists](../data-safety.md#reviewer-values-spellings-and-album-artists).

The rule-conflict detector is pure: `settings.conflicts` reads settings, and `settings.update`
refuses a change that leaves rules without a winner before anything is saved.
`library.ruling_impact.preview` only reads.

## What always waits for Review

- A proposal built from MusicBrainz release chronology (for example by the B-side-edit rule
  `album_choice_edit_b_side_parent` and the long-version rule `album_choice_long_version`).
- A twin decision research does not corroborate (provider `library-twin`), and an unconfirmed remix
  album.
- An album that only an approved copy names (the near-match-mix rule,
  `album_choice_near_match_mix`), the review choices of that rule and of the hits-bonus-disc
  (`album_choice_hits_bonus_disc`) and soundtrack re-recording
  (`album_choice_soundtrack_rerecording`) rules, an undecided take, and a later hits compilation
  research led with.
- A stereo re-recording.

## What holds the whole track in Full Auto

On every Full Auto route the whole track is held when:

- the machine-renamed file-name rule (`album_choice_machine_renamed_file_name`) or the
  instrumental-in-the-file-name rule (`album_choice_instrumental_file_name`) applies, or approved
  copies disagree;
- the classical-excerpt rule (`album_choice_classical_va_copy`) applies; it also keeps a
  byte-identical twin written on a Various Artists set from being carried;
- AcoustID reports an identity conflict, the audio is a likely sound-alike, or the file is
  unreadable;
- the decoded audio runs far longer than the header (`duration_mismatch`).

## Read-only checks and audits

- The approved-contradictions audit, `library.track_totals.audit`, the release-facts reads,
  `library.title_repeats.audit`, the contradictions audit's `superseded_approvals` and
  `linked_recording_ids`, and `approval_conflict` are read-only reports (bound queries over the
  inventory, provider results and the provider cache). Their proposals are written only through
  `library.tranche.preview` / `.execute`, with its preview, verified backup and Undo.
- The library-copy check of unresolved rows reads approved copies and stored fingerprints only; it
  adds evidence and never writes. The library-fingerprint-identity rule
  (`album_choice_library_fingerprint_identity`) and the regional-twin-title rule
  (`album_choice_regional_twin_title`) compare stored fingerprints of approved copies in memory
  (read-only).
- `library.tranche.accuracy`, `library.ruling_impact.preview`, the preview's overlaps, the freeze's
  `changed_by`, the hold memory and discovery's completeness read only.
- Post-write audits report only; they never write.
- The research completion pass only researches and fingerprints again (fpcalc reads the file; a
  fingerprint equal to the stored one only updates its time); `library.deep_research.deferred` is
  read-only.
- The wider fingerprint alignment never weakens the match threshold: a bit error of 0.15 over at
  least 30 seconds of overlap.
- The MusicBrainz HTTP 503 slow-down never exceeds `musicbrainz_requests_per_second` (nor one
  request per second on musicbrainz.org).
- Gone files (unavailable, missing or error) are never evidence: no approved copy, Library copy or
  written twin is read from them. Placeholder albums and dates on approved copies are missing
  values, never agreement.

## Personal recordings and speech recognition

- Personal recordings stay on the computer. A file the personal-recordings rule
  (`content_personal_recordings`) classifies as personal (a personal folder, a
  voice-recorder file name without readable tags, "home recording", "voicemail from" or "family" in
  the name, the private grouping's own tags) is skipped by library processing and identify, so its
  audio fingerprint and names are never sent to a provider, and the content-class audit leaves its
  tags, source, title and transcript out of its items.
- The optional speech add-on (`uv sync --frozen --extra speech`) only reads audio: faster-whisper
  decodes an untitled clip in memory to transcribe it and never writes the file.
  `content_speech_recognition` = `local_whisper` (off by default) uses an already installed
  faster-whisper with an already cached model (`local_files_only`); no audio leaves the computer.
- No model is downloaded unless the machine-local `content_speech_model_download` allows it (default
  `never`); then only the model is downloaded, from the Hugging Face hub. Transcripts never become
  tags by themselves.

**[Data safety](../data-safety.md)** · Previous: [Plex](plex.md) · Next: [Full Auto, batches and runs](full-auto-batches-and-runs.md)
