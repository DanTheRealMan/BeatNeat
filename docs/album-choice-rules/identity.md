# Identity: which recording the file holds

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Next: [Singles and their later albums](singles-and-their-later-albums.md)

Before any album rule, research settles which recording the file holds. These rules decide when
the fingerprint, the length, the tags, the folder or the file name wins, and when a track waits
for someone to listen to it. The rules for approved copies on Various Artists sets
(`album_choice_va_library_copy_evidence`, `album_choice_classical_va_copy`) belong to this step
too; they are under [Approved copies](approved-copies-twins-and-contradictions.md).

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Length and fingerprint over tags | A file whose length and fingerprint both match a song that its tags, folder or file name do not name: the length and fingerprint win. | `album_choice_length_fingerprint_identity` (`length_and_fingerprint`) | `tags_and_folder`: the machine-renamed rule and the fingerprint identity check decide, whatever the length says. |
| Machine-renamed file name | A file name that a tagger renamed from an outside fingerprint match yields to the tags and folder. | `album_choice_machine_renamed_file_name` (`tags_and_folder`) | `file_name`: the file name and the AcoustID match decide. |
| Instrumental in the file name | "Instrumental" or "a cappella" in the file name but not in the vocal tags: hold for a listen. | `album_choice_instrumental_file_name` (`hold_for_listen`) | `tags`: the tags' vocal song is proposed without the mark. |
| File name and tags name two acts | The file name and the tags name two acts and no fingerprint match decides: the length decides. | `album_choice_name_tag_artist_conflict` (`evidence`) | `review`: research follows the file name and every proposal waits for Review. `tags`: the tags decide; research searches the tagged act first and drops the other act's recordings (the file is never read or renamed for it). |
| Library copy's fingerprint as identity | An approved library copy whose fingerprint matches the file is identity evidence. | `album_choice_library_fingerprint_identity` (`accept`) | `ignore`: only an AcoustID match or the length evidence decides; otherwise the proposal waits for Review. Approved fingerprint twins then decide nothing either. |
| Fingerprint names another act | An AcoustID top match that names another act, or one that no MusicBrainz recording backs and no library copy confirms: hold the file to identify it by listening. | `identity_fingerprint_conflict` (`hold_for_listen`) | `fingerprint_identity`: research looks up the fingerprint's identity first and offers the tags' second; the evidence names the conflict but adds no hold. `tags`: research follows the tags; nothing is compared or marked. |
| — | An automatic tagger's ids (AcoustID or MusicBrainz) that the file name and folders contradict are no proof of identity. | `research_embedded_identity_conflict` (`review`) | `off`: such proposals keep the confidence research gave them. |
| — | Approved library copies with the file's fingerprint settle an unresolved identity. | `album_choice_library_fingerprint_holds` (`settle`) | `report`: the matching copies are added as evidence with a run note; nothing is marked or settled. `off`: no comparison runs (the library-fingerprint rule still decides a name/tags conflict). |
| Stereo re-recordings | A stereo copy of a song first released before stereo is a re-recording. | `stereo_rerecording_signal` (`hold`), with `stereo_era_first_year` (`1958`, 1955-1970) | `report`: the lead is marked (informational) and written as research decided. `off`: no stereo measurement. An earlier first year counts only the earliest mono years; a later one counts later mono releases too. |
| — | Decoded audio that runs far longer than the file header says means a damaged file or several recordings joined: hold for a listen. | `duration_mismatch_hold` (`hold_for_listen`) | `decoded_length`: research compares the decoded length and the unreliable-header rule decides the Full Auto hold; Review and the audit still name the mismatch. |
| — | Fingerprints are compared in windows, so another recording or an edit is told apart from another mix of the same take. | `fingerprint_window_compare` (`on`) | `off`: the whole-file bit error decides alone. |
| — | How far apart two copies' lead-ins may be when their fingerprints are aligned. | `fingerprint_alignment_max_seconds` (`60`, 10-90 seconds) | Wider: twins with longer lead-in differences are found, at more CPU per comparison (bounded; scores are cached). Narrower: closer to a ten-second alignment. |

The accuracy engine's rule that the fingerprint and tags overrule a conflicting file name
(`album_choice_fingerprint_identity`) is described under
[The accuracy engine](the-accuracy-engine.md).

**Examples.**

- Taylor Hicks: the tags and the folder say "Do I Make You Proud"; the file name and the AcoustID
  match say "The Distance", which runs as long as the file. The length and fingerprint win: "The
  Distance". Without that length agreement, a file named "Taylor Hicks - The Distance.mp3" and
  tagged "Do I Make You Proud" in a 2006 chart folder is researched as the tags' song.
- "The Race Is On": George Jones's recording runs 2:05, Jack Jones's 2:31. A file named for one act
  and tagged for the other, without a fingerprint match, takes the act whose recording fits its
  length. An approved copy of Jack Jones's recording with the file's fingerprint decides it too.
- Ne-Yo "Because Of You (Instrumental)", tagged as the vocal song, is held for a listen.
- A stereo "Love Is a Many-Splendored Thing", measured against the Four Aces' 1955 mono single, is
  held as a re-recording.
- A file whose header says 4:19 while its audio decodes to 17:15 is held for a listen as damaged
  or concatenated.

<details>
<summary>How research applies the identity rules</summary>

- **Length and fingerprint** (`album_choice_length_fingerprint_identity`). When the fingerprint's
  recording runs as long as the file (within 3 s) at an AcoustID score of 0.90 or more, the
  machine-renamed rule yields and the fingerprint's song leads instead of the fingerprint identity
  check's hold. The proposal is marked "the file's length and fingerprint name the song; they win
  over its tags, folder and file name (rule: Length and fingerprint over tags)", with
  `rule_conflict` evidence naming both rules and the winner. Usual gates.
- **Machine-renamed file names** (`album_choice_machine_renamed_file_name`). The rule applies when
  the file name contradicts the tags, a folder names the tags' song, act or album or is a chart
  folder of the tags' year, one of the first two AcoustID matches is the file name's song and not
  the tags', and no approved copy with the file's fingerprint has the file name's title (that copy
  is the exception). Research then runs under a name built from the tags (the real path is kept;
  the file is never renamed) and marks every proposal `file name repeats a fingerprint match of
  another song; the tags and folder name the song v1`. It is an identity hold: Full Auto holds
  every route (`machine_renamed_file_name`).
- **"Instrumental" in a file name** (`album_choice_instrumental_file_name`). When the file name
  carries "instrumental", "a cappella" or "acapella" and the tags' title does not, every vocal
  proposal is marked `file name names an instrumental or a cappella version the tags do not; hold
  for a listen v1`, with the file name's word as evidence. It is an identity hold
  (`instrumental_file_name`).
- **The file name and the tags name different acts** (`album_choice_name_tag_artist_conflict`).
  Before research's searches, under `evidence`, one MusicBrainz search per act compares the file's
  length with each act's recordings of the title. An act with a recording within max(4 s, 3 %) of
  the file, while the other act's are more than three times as far, wins. When the tags' act wins,
  it becomes the file's identity (its cue first) and the other act's recordings go. The proposal is
  marked `the file's length chose between the acts its name and tags give v1`; undecided, or under
  `review`, every proposal is marked `the file name and the tags name different acts; Review
  decides v1` (moderate). Full Auto still writes a name/tags conflict only with the fingerprint's
  confirmation (`filename_names_another_act_than_tags`).
- **Approved library copies as identity evidence** (`album_choice_library_fingerprint_identity`).
  Approved copies are applied proposals and "Verified correct as is" copies within 10 s of the
  file's length whose title names the song; a copy matches at a Chromaprint bit error rate of at
  most 0.15 over 240 items. When copies of exactly one act match, that act decides the name/tags
  conflict before the length evidence, and the proposals are marked `the file's fingerprint matches
  an approved library copy of this act v1`. Full Auto's identity check accepts that mark as the
  fingerprint's confirmation, so such a proposal is automatic as with a fingerprint.
- **The fingerprint identity check** (*Fingerprint names another act*,
  `identity_fingerprint_conflict`). It runs before research:
  - a stored AcoustID top match of 0.90 or more that names another act and title than the tags:
    research looks up the fingerprint's identity first and marks every proposal
    `identity_conflict_fingerprint: the AcoustID top match names another act's recording than the
    tags; hold for a listen v1` (evidence `identity_conflict_fingerprint`);
  - an AcoustID match that links to no MusicBrainz recording, with a fingerprint 0.30 or more from
    every library copy of the tags' song: `identity_risk_fingerprint: no MusicBrainz recording for
    the AcoustID match and the fingerprint is far from every library copy of the song; hold for a
    listen v1`. This also holds approved chart-folder files whose audio matches no copy of the
    titled song: every Full Auto route holds them, a replayed automatic approval included, while a
    reviewer's own approval stays exempt;
  - a stored fingerprint that none of two or more library copies of the match's song confirms: the
    run summary says `the stored fingerprint disagrees with the AcoustID match; a fresh fingerprint
    is needed`, and the completion pass fingerprints the file again;
  - a file fpcalc could not read: `unfingerprintable: fpcalc could not read the file; researched
    from its tags alone, Review confirms v1`.

  The three markers are identity holds. The top match is read from the MusicBrainz cache when the
  cache holds it.
- **Embedded tagger identity** (`research_embedded_identity_conflict`). When the file carries an
  automatic tagger's ids (AcoustID or MusicBrainz) while its file name and folders name another
  song and act, research's proposals that only repeat its tags get a recording confidence of at
  most 0.70 and the marker `embedded tagger identity conflicts with the file and folder names v1`,
  a Review hold: the ids are no fingerprint of this file's audio.
- **The library fingerprint check** (`album_choice_library_fingerprint_holds`). For an unresolved
  identity or version (no proposal, an identity or version mark, or no AcoustID match naming the
  lead), research compares the file with approved copies found by the tags', the file name's and
  research's titles:
  - copies that disagree hold everything: `approved library copies with the file's fingerprint
    disagree; Review decides v1`, an identity hold (Full Auto reason `library_copies_disagree`);
  - copies of one song and album that research's leading proposal names settle it: the
    library-copy mark above and `identity and album settled by an approved library copy's matching
    fingerprint v1`, which Full Auto counts as the fingerprint's confirmation;
  - copies on an album research does not propose only confirm the identity;
  - without any proposal, the copy's values are proposed for Review: `approved library copy's
    values proposed without research's corroboration; Review confirms v1` (moderate).

  The settlement settles only research's own leading proposal (a copy's album never moves another
  proposal up), never a Various Artists album that the proposal credits to a track artist, and
  never takes an LP titled after two songs for a single. Full Auto reports a held row's matches
  (`library_fingerprint_check`).
- **Stereo re-recordings** (`stereo_rerecording_signal`). A two-channel file whose side signal is
  within 30 dB of the mid, and whose lead was first released before `stereo_era_first_year`, is
  marked `a stereo copy of a song first released before stereo: a re-recording; Review decides v1`,
  an identity hold (reason `stereo_rerecording`).
- **Duration mismatch** (`duration_mismatch_hold`). A decoded length more than 15 % and ten seconds
  above the header's (or above the counted frames, unless fpcalc repeats the header's estimate)
  means the file is damaged or several recordings are joined. Research then compares the header's
  length and marks every proposal `duration_mismatch: the decoded audio runs far longer than the
  file header; damaged or concatenated, hold for a listen v1`, an identity hold. Full Auto holds
  the whole track on every route (`duration_mismatch`), also from the stored record when the
  research is older or the proposal came from AcoustID. Review names it "Duration mismatch
  (damaged or concatenated)" (kind `mismatch`), and the integrity audit (`media-structural-v6`)
  reports `duration_mismatch`; a `media-structural-v5` audit stays current unless the stored
  lengths show the mismatch.
- **Windowed comparison** (`fingerprint_window_compare`). Two fingerprints are compared in
  15-second windows at their best offsets, with the verdicts `same_recording`,
  `same_take_other_mix`, `other_recording` and `edit_or_overlay`. A near match that is another
  recording or an edit takes no album version (an edit is a recording of its own), and the
  contradictions audit calls such a pair different.
- **Alignment** (`fingerprint_alignment_max_seconds`). Offsets up to about 10 s are scored exactly;
  beyond them, every offset up to the window is scored on an eighth of the sub-fingerprints and the
  three best are refined exactly: at most about 300 exact-offset costs per comparison at 60 s,
  cached per pair and window. The copies' length window widens with it. The alignment serves every
  approved-copy comparison of research (the holds, near-match mixes, twins, the fingerprint
  identity check) and Full Auto's hold check, and the unaligned score is kept in the evidence:
  copies with a few seconds more lead-in would otherwise score as different recordings.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Next: [Singles and their later albums](singles-and-their-later-albums.md)
