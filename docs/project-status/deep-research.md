# Deep Research and the release engine

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Identification](identification.md) · Next: [Review and History](review-and-history.md)

| Capability | Current behavior |
|---|---|
| Deep Research | `library.deep_research` resolves tracks from fingerprint leads, filename and tag cues, progressively relaxed MusicBrainz searches, complete release chronology and governed catalogs; it never uploads audio, scrapes pages or writes tags |
| Lanes and budget | `processing_lanes_deep_research` (6) lanes under shared limiters; a 180 s active per-track budget and a 540 s ceiling |
| Original-album policy | A deterministic original artist-album choice with compilation, chronology, edition, membership, live and remake guards; collection-only contexts never become original-album proposals |
| Accuracy engine | Ranks the song's other recordings and the file's own version by the album-choice rules; a changed lead always waits for Review |
| Exact source edition | Opt-in corroboration of embedded edition keys, disc IDs from verified CUE sheets and rip logs, and direct Discogs release IDs or links. The recording and decoded length must agree with the audio. Why and Evidence show the match. The original-album rules select the proposal. |
| Discogs release proof | The act's Discogs masters prove the earliest single or the LP after it (`discogs_release_proof_requests` 2; Discogs token) |
| Credit model | A composer credited as the artist is moved to the composer field and the performer proposed |
| Identity checks | AcoustID matches naming another act, likely sound-alikes and unreadable files wait for a listen (`identity_fingerprint_conflict` = `hold_for_listen`) |
| Settled research | A completed run under today's resolver and policies is not repeated; a rule change re-researches only the saved runs it can change |
| Deferred completion | Rows deferred by an outage are researched once more after the providers recover (`library.deep_research.deferred`) |
| Proposal quality | `review.proposal_quality.audit` and `.recheck`, and `review.original_albums.recheck` (Recheck All Original Albums) |
| AI evidence (off by default) | `library.ai_research_report.run`: a cited research report on hard tracks by Claude with web search or a local Ollama model; `library.cover_reading.run`: what an embedded cover says, read by an Ollama vision model or Claude. Budgets per item, run and month with spend tracking; evidence only, shown in Review's Why area and added to research's hard-track evidence (`ai_evidence_in_research`) |

<details>
<summary>Evidence, search, budgets and re-research</summary>

- **Candidate finding.** Fingerprint leads that agree with the tags open first: since 0.8.37 every
  agreeing AcoustID recording (up to 24, `research_fingerprint_leads` = `all`), so their releases
  reach the album-choice rules, beside at least two text-search dossiers; `first_three` keeps the
  earlier three from six lookups. Mislinks to other songs are ignored. First-year editions are browsed (cached per release group) to prove a song on the
  original album. Catalog cues come from the file's own tagged identity first; search variants cover
  standard spellings ("Wanna" to "Want to"), a title without its bracketed alternate ("Orinoco Flow
  (Sail Away)") and the primary artist without "feat."; the dossier budget is adaptive. When only
  singles and copies were found, one album-typed recording search runs.
- **Cue order.** Deep Research searches filename cues before stale tags, rejects title conflicts,
  strongly penalizes length conflicts and refuses a performer substitution based only on search
  title, duration and the other artist's album. Search hits order matching explicit filenames, then
  agreeing named tag identities, ahead of primary-Album hints; known material-duration conflicts
  rank after compatible or unknown lengths. Filename cues ignore "-Copy(1)" and " - Copy (2)";
  "Feat" with a U+2024 dot and U+2044/U+2215 are credit separators; names compare
  accent-insensitively; alias-credited releases count as the artist's; artist similarity collapses
  initials ("S.O.S." = "SOS"); MusicBrainz query phrases are NFKC-folded.
- **Structured album lookup.** The resolved canonical recording artist is compared with
  independently researched filename artist and title evidence, and parenthesized year hints are
  relaxed. A same-title, same-duration result cannot substitute another performer; unsupported
  cross-artist results stay unresolved while normalized artist aliases still agree. The
  project/self-titled exception needs title containment plus independent structured original-album,
  strong provider and strong duration evidence.
- **Filename-derived fallback.** After bounded provider exhaustion, an explicit artist-title
  filename can produce a visibly filename-derived, review-only candidate only when structured
  research also supplies an original album; a matching reference duration raises it only to the
  manual-review band, and retryable outages suppress it.
- **Catalogs.**
  - Wikidata entity search accepts only matching structured performer (P175, non-deprecated,
    qualifiers respected) and originating-album/EP statements; a matching MusicBrainz release-group
    identity independently corroborates and promotes the album while keeping the Wikidata source as
    visible evidence. Actual MusicBrainz classification success is recorded separately from a linked
    id.
  - Apple's credential-free public catalog is cross-checked when MusicBrainz splits one performance
    across compilation-only recordings and Wikidata has no originating-album claim; exact
    artist/title matching, various-artists and single rejection and the shared compilation policy
    apply. Apple original-album search permits song-titled LPs with one bounded collection lookup
    and ranks competing packages by collection release date, not track date.
  - Deezer is an original-album catalog; Discogs master search runs with a token. When MusicBrainz
    finds no recording, catalog-only album proposals are review-only (the catalog song matches
    title, artist and length within 3 s, or two catalogs name the album); albums rank ahead of
    singles and EPs among them. Joint credits are also searched under the lead act. The catalogs
    added for original albums never stop the established catalog queries early and never prove an
    album for Full Auto.
- **Independent catalog proof.** Wikidata plus Apple studio-album proof survives retryable
  MusicBrainz outages (it can replace only a contextual compilation or Various Artists release) and
  is kept beside weaker compatible MusicBrainz candidates when an original-era edition anchors
  chronology. When no MusicBrainz recording can be enriched, an independent-catalog proposal needs
  exact filename identity, duration within 2 s / 1.5 %, Wikidata originating studio-album evidence,
  a separately verified Apple collection, a matching release year and no live, variant or
  compilation conflict; it keeps the real catalog ids and never fabricates MusicBrainz ids.
  Performer-verified independent proof survives MusicBrainz outages; stale web-proof invalidation is
  scoped to Deep Research and independent-catalog proposals.
- **Web-only evidence.** Exact verified album-reference duration disagreements are kept as evidence
  kind `original_album_version_duration` (`supports=false`): the version is unverified, but this
  alone neither rejects the album nor diagnoses damage.
- **Corroboration provenance.** Conflicting known release-group ids are rejected even when album
  names agree; raw `musicbrainz-single` Single/EP results count as Album evidence only after
  primary-Album classification; only `itunes` and `wikidata` supply the independent-catalog bonus;
  same-provider classification is never labeled independent. Release-policy fixed weights are summed
  in hundredth units and converted once; the corroborated MusicBrainz 0.45 branch accepts the legacy
  float 0.44999999999999996 and still needs recording confidence 0.97, canonical ids and current
  proof.
- **Budgets.** Time queued for shared limiters, coalesced requests, retry back-off and outage waits
  is excluded from the 180 s per-track budget and never counts as a stall; a 45 s no-response stall,
  a 540 s wall-clock ceiling and a per-thread watchdog apply; `deep_research_limiter_wait_seconds`
  and `deep_research_timeouts` are reported and summaries end with elapsed, active and queued
  seconds. Outage waits last the breaker's remaining cooldown plus 1 s (at least 2 s), at most three
  per track, within `deep_research_outage_wait_seconds` (180) in total, each at most 150 s or a
  third of a longer total. A retryable MusicBrainz search failure ends the remaining relaxed queries
  for that track and keeps one durable recovery job.
- **Lanes.** Copies of one song and duplicate audio share a lane and are researched back to back;
  results keep request order. Research beside writes skips held files (`research_lane_conflict` =
  `skip_conflicting`, `skipped_lane_conflict`); known holds are skipped unless new evidence exists
  (`research_skip_known_holds` = `skip_unless_new_evidence`).
- **Deferred completion.** `deep_research_complete_deferred` = `retry_once`,
  `deep_research_completion_wait_seconds` (600).
- **Settled research** (`current_run_is_settled_research`). A completed run with a final disposition
  (not `failed_retryable`) of the exact current source and fingerprint under today's resolver
  (`DEEP_RESEARCH_RESOLVER_VERSION`) and scoring policy (`deep_research_scoring_policy_version`,
  including the album and featured-artist settings) is not repeated; proposals carrying both the
  original-album verification and the Various Artists original markers skip the album recheck.
  Research settings that differ from their default enter the research stamp (an `ac<digest>`
  segment); Full Auto and Apply rule settings are bound into the Full Auto preview only when not the
  default. A confident proposal already in Review is researched again only on request; Full Auto
  holds the ones it would write (`research_predates_release_rules`).
- **Targeted re-research.** After a rule change, `library.process` researches a saved pending or
  automatically approved, unwritten proposal once when its leading proposal could change; manual
  decisions stay authoritative and a copy reuses a proposal only from research carrying the new
  stamp. The predicates include `standard_edition_bonus_may_change`,
  `earlier_album_guards_may_change`, `later_album_guards_may_change`,
  `album_before_single_may_change`, `hits_collection_may_change`, `same_year_albums_may_change`,
  `official_first_release_may_change`, `tagged_live_album_may_change`, `counted_duration_may_change`
  and `short_clip_containment_may_change`. Old unreviewed MusicBrainz holds below the 0.84
  corroborated recording floor (contextual or Various Artists, latest decision not manual) are
  researched once under `corroborating-catalog policy v1`; unstamped proposals under
  `precision-guards policy v1` are researched once more and never retained or automatic;
  `performer-priority policy v1` refreshed title-only wrong-performer holds once. A stamp is never
  an approval.
- **Matched tracks checked again.** Check matched tracks against MusicBrainz
  (`library.musicbrainz_recheck.start`, Tools > Tags and names) reads each applied MusicBrainz
  match older than `musicbrainz_recheck_age` (90 days) from MusicBrainz as it is now. A title,
  artist credit, album or release date that MusicBrainz changed since the match, and that the
  file still carries as it was, becomes a normal Review proposal; nothing is written. It compares
  only with MusicBrainz's own data of before (the last check, the match's stored recording, or
  the newest stored before the approval) and offers a rejected change only when MusicBrainz
  changes it again. The run has Pause, Continue and Cancel, checks in chunks of ten, pauses itself
  when MusicBrainz does not answer and outlives its desktop window. Album artist, genres, credits
  and track positions are not compared; the desktop checks the whole Library.
- **Failures.** Interrupted research is due at once: startup recovery gives an interrupted lookup no
  back-off and counts no attempt. One failing track never ends a batch: Deep Research and
  identification close the run they began (attempts and jobs `failed_terminal`), `library.process`
  records it (`track_failures`, `failed_tracks`) and continues, and `library.identify`,
  `library.deep_research` and `review.original_albums.recheck` return a `failed` item.
- **Proposal-quality recheck.** `review.proposal_quality.recheck` (Review > Recheck Filename
  Conflicts) reruns filename-conflicting or original-album-risk Ready proposals; synchronous
  automation uses three bounded workers with shared provider limits. `review.proposal_quality.audit`
  reports aggregates without crossing the identifying-data boundary. More > Recheck Selected
  Albums offers optional cancellable Deep Research; MusicBrainz release attribution rejects an
  unrelated credited artist even when release-group type metadata is incomplete.

</details>

<details>
<summary>Original-album guards and proof markers</summary>

- **Collection contexts.** Collection-only release contexts never become original-album proposals.
  If no primary artist album is proven, an official non-compilation artist Single/EP may supply the
  original release; otherwise the track stays unresolved.
- **Compilations.** A hits, budget, reissue or series compilation never replaces research's artist
  album or single (`accuracy_engine.compilation_release`); a later hits compilation is never settled
  by an agreement; the AGREE shortcut's guards apply in the tool's own paths. A release titled for
  the act and another act ("&", "and", "/", "vs"; `looks_like_split_release_title`) is a compilation
  context. Wikidata album labels lose Wikipedia disambiguators (`without_catalog_disambiguator`),
  also in cached answers; store titles are kept. An album is contextual when its title looks like a
  compilation or its album artist is generic (`Various Artists`).
- **Hits collections** (`HITS_COLLECTION_MARKER`, *album collects the act's earlier recordings v1*).
  The fewest-track first-year edition of at least 6 tracks is mostly (more than half) earlier by at
  least 2 years, or at least a third earlier from at least 3 years, with the oldest at least 8 years
  back; act singles count only for albums of 1966 or earlier (the singles browse runs only for
  pre-LP-era proposals); an LP of the previous year's singles stays canonical. The marked collection
  yields to an earlier release and is refused by Full Auto's album routes;
  `album_choice_hits_collection_album` (`not_artist_album`) is the governing rule.
- **Standard-edition bonus tracks.** An edition carries the song by recording or by title key (parts
  of " / " and " = " titles, the title without a leading bracket, remaster/mono/credit notes,
  non-version annotations, a two-word alternate title; version qualifiers never match). The song is
  a bonus track only when the standard edition lacks it: the majority of first-year editions sharing
  an earliest edition's tracklist at 75 % overlap or more, and of the earliest editions; a tie
  counts as bonus. `album_choice_bonus_track_album` (`not_counted`) lets another proposal lead.
- **Earlier albums.** Up to 2 unopened album-hinted search hits are opened when the act's single
  predates the first album found (`_MAXIMUM_EARLIER_ALBUM_LEADS`). Markers: *the act's earlier album
  carries the same song v1*; *album is materially later than the song's first release v1* (8 or more
  years; catalog singles (`_catalog_single_years`) count only when a catalog lists a single or
  two-sided release by the act with a year; no catalog proof lifts it); *release tracklist gives the
  recording another song's title v1*. Full Auto refuses these on the canonical, catalog and
  same-album-date routes. Demoted proposals stay below their alternative (`_demoted_below`), not
  only by a fixed 0.35 penalty. A different-length earlier album only holds, never leads.
- **Later albums.** A leading proposal 8 or more years after the song's first release that carries
  it only on disc 2 or later or as a bonus-edition track gets *song is only a bonus or later-disc
  track of a much later album v1*: -0.35, ranked just below an earlier album of the song, never
  written by Full Auto on its own. Only MusicBrainz dates the song here (`_song_first_releases`: the
  earliest official release of any type of each opened recording), because catalogs have dated later
  collections early.
- **Reused proposals.** An earlier album or song-titled single of the same song 8 or more years
  earlier (or any earlier while the reused release is a later edition, live set, remix album or
  collection) drops the reuse; the same album dated earlier corrects the date (*reused album dated
  from its original release v1*); the first artist album after a soundtrack debut is still reused;
  singles, Various Artists originals and catalog-only proposals are left alone
  (`_with_earlier_original_policy`). Reused proposals inherit the reissue-series marker from fresh
  research of the same group, keep their tier markers and get the current catalog date check.
- **Album before the song's own single** (`ALBUM_PREDATES_SINGLE_MARKER`). An album release that is
  the recording's earliest release and its group's only release carrying it, 4-12 years before the
  act's first own single of that recording, yields to other albums, is written by no Full Auto route
  and counts as no first release or earlier album for the guards. The guard reads only the act's
  singles on the recording's own release list.
- **Album parts** (`ALBUM_PART_MARKER`, *album is a part of the act's same-year album v1*). A title
  plus subtitle (colon or spaced dash) or a disc number is a part when the act's same-year album of
  exactly that title carries the song; the part moves below that album (losing 0.35) and no Full
  Auto route writes it; if only the part was found, research opens the album's recording.
- **Fingerprint album witness** (`fingerprint_album_witness`). A fingerprint recording with the
  song's exact title, the same act (or another credit of it), an agreeing length and an artist
  album. Deep Research reads up to 12 unopened matches (cached for free, at most 4 requests, up to 2
  witnesses) and opens an agreeing one as a lead, else marks the later album; AcoustID
  identification uses cached recordings only, and marked proposals rank last.
- **Same-length siblings.** The act's unopened search results with exactly the same title, within 2
  s of the first agreeing opened recording and with an album hint, are opened (nearest first, at
  most two, cached) so the earlier-album guards see their albums.
- **Live albums.** When no opened recording carries the file's own act album and an opened act
  recording is no fingerprint lead, one cached release-group search
  (`search_album_release_groups(album=, artist=, limit=5)`) runs; a same-title act group typed Live
  marks other-album proposals the fingerprint does not name with `LIVE_SOURCE_MARKER` (never strong;
  Full Auto keeps the release). The fingerprint's best agreeing, length-fitting recording on a Live
  release titled as the file's album (`fingerprint_live_album_score`, at most 12 stored matches read
  without a request) makes the album live; another album's proposal is exempt only when the
  fingerprint names its recording at least as strongly (a tie keeps the exemption). A failed search
  marks nothing; a held track is recorded *Kept current: live or remix source*. Live-album sources
  never get a studio album automatically; explicit `Live in/at/from ...` edition or group titles are
  held when secondary Live data is absent, bare-word Live titles stay eligible.
- **Much longer files.** A file more than 1.5 times the proposed recording's length
  (`MUCH_LONGER_FILE_RATIO`) with a material anomaly (over max(12 s, 8 %)) gets no edit identity;
  Full Auto holds the release on every route (`file_much_longer_than_recording`, also for saved
  research and replayed approvals; the catalog route cannot override it) unless the fingerprint
  names the recording. Confident title, artist and composer fixes are still written. "Truncated" and
  "unreliable header" anomalies do not count for the length tie-breaker.
- **Remakes and edits.** A proposal 5 or more years after the act's first release of the song while
  the fingerprint names other recordings is a remake; remakes 10 or more years later than another
  recording by the act rank lower. An edit's identity is scored on its own shorter recording while
  its parent album is proposed (`album_choice_edit_album` = `parent_album`).
- **Various Artists originals.** They must come first: no earlier release of the act's song
  elsewhere; a year-only date loses to a dated release of the same year; a January-1 store date is
  year-only. Among soundtracks and compilations a dated soundtrack outranks a year-only same-year
  compilation. Soundtrack or multi-artist originals (album artist Various Artists, or the release's
  own credit when it is the act's) count only when no artist album carries the recording and are
  skipped when the tagged date or a catalog dates the song more than a year earlier; the act's own
  compilations never count. A remix or DJ-mix album (titles such as "Greatest Mixes", "You Can
  Dance" or "12\" Mixes", or MusicBrainz Remix and DJ-mix types) whose file is more than 10 % longer
  than the proposed album recording is an extended mix, never automatic. An official soundtrack that
  clearly predates a later artist-album candidate fails closed; conflicts are filtered per proposed
  recording or release id before ranking.
- **Release status.** Explicit Bootleg, Pseudo-Release, Promotion and Cancelled statuses give no
  original-album rank or retention authority, read from the structured status and persisted edition
  labels, never from title words; unknown stays unknown; Withdrawn is not Cancelled; such editions
  stay available for deliberate manual review.
- **Chronology and editions.** An album tied to the recording only by an undated MusicBrainz edition
  with no catalog date is moderate evidence; a classified catalog-only album keeps the group's
  first-release date; a catalog-only album 3 or more years before the recording's earliest official
  studio album is marked. Edition-year membership (`original_recording_membership_unproven`) holds
  candidates whose matched edition is more than one calendar year after the group's first year; for
  web-only proposals, same-album originating evidence beats a backdated store date. The
  catalog-predates rule is not applied when the recording is on the catalog's own group or
  MusicBrainz knows it only from compilations. The late-edition guard uses
  `album_choice_late_edition_years` (1); the original-edition tracklist proof (first-year editions
  list the song, or a Wikidata originating statement) marks *song proven on the original album by a
  catalog v1*, also in the catalog pre-check; Apple inclusion alone is not proof.
- **Tracklist proof.** Outcomes are proven, absent or unknown; an original-era tracklist of 4 or
  more titles lacking the song rejects a catalog-named album. A single counts only when its title
  names the song (A side or double-A side); original-single tracklists lead; catalog albums are
  classified without edition suffixes; "introducing" is a credit connector. Catalog verification
  matches titles regardless of word spacing ("Head Sprung" = "Headsprung"); Wikidata albums naming
  their MusicBrainz group are verified by that group's original tracklist; a leading "The" does not
  disown a featured-credit single; a catalog album is release-backed only through a recording and
  release the proposal loop can use (an album-length recording below the score floor does not void
  the bridge for a radio edit).
- **Single-only proposals.** They need the catalogs to have answered and to list no album for the
  song (raw relationships count; an album title with a bracketed alternate title matches, so "Who Am
  I? (What's My Name?)" names "What's My Name?"), no opened recording on an artist album or an era
  soundtrack, and a recording that names the file's song; an album that collected a single predating
  the file's release is not "materially later" than that file.
- **Postdating.** A proposal dated more than a year after the file's own release loses 0.35 overall
  confidence (*proposed album postdates the file's own release v1*); recording confidence is
  unchanged. Review picks a row's top proposal by overall confidence plus a release bonus.
- **Precision markers.** *song may have debuted on the file's own compilation v1*, *proposal is not
  a recording the fingerprint names v1*, *edit not released in the album's era v1*. Style-only
  credit changes and version wording are not written; later-edition bonus tracks are marked.
- **Interview and series releases.** Structured secondary Interview data and branded iTunes
  Originals series titles give no automatic studio authority.
- **Release-title fidelity.** The exact recording-linked release title is kept when its release
  group only adds a recognized balanced reissue or edition suffix (`original_album_display_title`);
  evidence keeps both titles. Remaster, deluxe, expanded, anniversary and special-edition labels are
  ignored only for the bounded album-identity comparison; the linked canonical MusicBrainz title,
  date and ids stay authoritative.

</details>

<details>
<summary>Accuracy engine, Discogs proof, credit model and twin decisions</summary>

- **Accuracy engine.** The song's other recordings (fingerprint and search) and the file's own
  version (its kind, a length within `album_choice_version_tolerance_seconds` (12), first-release
  years, same takes, an edit's parent album) are ranked by the album-choice rules. The engine leads
  when research had no proposal, when research's leader is flagged or another version, or when it is
  earlier; every changed lead waits for Review. It leaves alone a file whose performer the credit
  model chose. Settings: `album_choice_earliest_release` = `earliest_qualifying`,
  `album_choice_earliest_release_lookups` = 4, `album_choice_earliest_release_lead` = `review`,
  `album_choice_negative_marker_routing` = `earliest_clean`, `album_choice_version_identity` =
  `own_recording`, `album_choice_fingerprint_identity` = `over_file_name`. The earliest-release
  choice ("Earliest dated album edition") never makes a typed single lead.
- **Flagged releases.** Bonus or later editions, hits collections, later compilations, remakes,
  reissues and undated releases rank below an original candidate, which leads for Review
  (`album_choice_flagged_release_rank` = `below_original`); a demo on a later remaster, a live bonus
  or an album 8 or more years later does not stop a single being the song's only release. Another
  act's or song's recording that neither the file nor its fingerprint names is dropped (when the
  fingerprint names the file's recording) or offered only for Review below the file's act
  (`album_choice_other_act_recording` = `review_only`).
- **Discogs release proof.** The act's Discogs masters of the song and their main releases (sides,
  lengths, formats, label, catalog number, date, images; `discogs_release_proof_requests` 2) prove
  the earliest single (A side first) or the LP after it. Unofficial, reissue, EP, undated or
  compilation masters and other recordings prove nothing; a Discogs release 5 or more years before
  the fingerprint's own recording first appeared on an album or single proves nothing. The proof
  leads Review when MusicBrainz has nothing as early, otherwise it corroborates. A settled run is
  researched again only for a composer-credited file or a run without a release by 1964 whose
  Discogs answers name an early master of the act. Discogs data is cached for a year. Discogs master
  tracklists confirm the song (exact track, duration within 3 s, marker *Discogs master tracklist
  confirms the song and length v1*, still review-only).
- **When Discogs is asked** (`_discogs_may_add_proof`). Discogs is skipped when the top proposal is
  a MusicBrainz album release with structured catalog evidence and exact original-era catalog track
  and version markers (or Wikidata plus Apple studio-album proof) and no date, debut, single, edit,
  remake, live, remix, reissue, postdating, retained or catalog-only marker. When Discogs is asked,
  a Discogs match still stands in for a failed catalog and a Discogs failure never fails a query
  other catalogs answered.
- **Credit model.** The composer tag, cached MusicBrainz work relationships
  (`credit_model_work_lookups` = `cached_only`) or the classical composers list identify an artist
  tag that names the composer; the fingerprint's single performer is proposed as the artist and the
  composer moved to the composer field; a proposal that still credits the composer as performer is
  held for Review. Research runs the engine, then the credit model, then the Discogs proof; 13
  research settings, two Full Auto routes (Review-only by default, bound into the Full Auto preview
  when changed) and the Discogs proposal's cover govern them.
- **Twin decisions.** Approved fingerprint twins' decisions lead or are offered
  (`album_choice_twin_decision_lead` = `lead_when_consistent`; no compilation decides, the first
  artist album wins); their precise dates fill year-only leads (`album_choice_twin_precise_date` =
  `fill_year_only`).
- **Album credits.** An artist album's album artist is the release's own credit
  (`album_artist_joint_track_credit` = `release_credit`); no track number is proposed when the
  original editions disagree (`album_choice_track_position_ambiguous` = `omit`); approving the act's
  own album writes the release credit over a raw "Various Artists"
  (`album_artist_various_on_artist_album` = `release_credit`).
- **Identity checks.** Marker `identity_risk_fingerprint`; a refuted stored fingerprint is
  refreshed; twin and hold checks align fingerprints up to `fingerprint_alignment_max_seconds` (60)
  and over ten-second windows, with the raw score in the evidence.
- **Tagger identity.** Proposals that only repeat a tagger's ids contradicting the file's names are
  capped at 0.70 and marked (`research_embedded_identity_conflict` = `review`); Full Auto holds
  them.
- **Titles and candidates.** A proposal's album title is the release's own title
  (`album_title_source` = `release_title`); a catalog-only album gives way to a MusicBrainz release
  of it; "making of" and commentary tracks are never candidates.
- **Damaged and concatenated files.** A `duration_mismatch` file is held for a listen
  (`duration_mismatch_hold` = `hold_for_listen`) and shown in Review and the integrity audit; gone
  files are never approved copies, Library copies or written twins.
- **Spellings.** A file-name credit one letter off the single Library or Plex spelling takes it; en
  and em dashes become the Library's hyphen; the plain album-artist rule runs after the Library's
  album spelling; a Various Artists soundtrack candidate without an album artist keeps Various
  Artists; no look-alike characters are proposed.
- **Approvals and versions.** `approval_conflict_seconds` (5) orders approvals seconds apart and
  same-second approvals monotonically (`superseded_approvals`); `linked_recording_ids`; a film
  premiere is no soundtrack release date (`album_date_film_premiere`); windowed fingerprint
  comparison (`fingerprint_window_compare`); stereo re-recordings are recognized
  (`stereo_rerecording_signal`, `stereo_era_first_year` 1958); display-only spellings are not
  written (`write_display_only_spelling`).

</details>

<details>
<summary>Titles, credits, dates and identity gates</summary>

- **Doubtful titles** (`research_title_in_doubt`). Version wording added or dropped, a changed part
  number, an added "Medley" label, or a title the release title refutes keeps the file's title on
  every automatic route. Sequel titles (`sequel_title_in_doubt`): a proposal equal to the file's (or
  filename's) title plus only 2-9, II-IV, Again, Revisited, Redux, Reloaded, Returns, (Re-recorded)
  or 2.0 keeps the file's title and is a release hold `sequel_title_recording` (no route writes its
  album or date; automatic approvals are never refreshed with it) unless the filename spells the
  sequel title.
- **Medley titles.** A title naming the proposed title plus another title-like segment on a
  materially longer file is kept even when the filename spells only the shorter title.
- **Subtitle filenames** (`title_is_the_others_subtitle`). A title that, without its own brackets,
  equals a bracketed or braced part of the other (after normalization and a leading The/A/An) is the
  same song either way round; version, year, default-cut, featured and part labels are no subtitle;
  two titles sharing only a bracketed part stay different.
- **Title words** (`title_words_differ`). A tag title that differs from the proposal's by words (not
  by case, punctuation, diacritics, respellings, number words, featured credits,
  version/edit/remaster/year/default-cut labels or part designations) makes Full Auto decline the
  track (`tags_title_names_another_song`) unless the fingerprint confirms.
- **Filename against tags** (`_full_auto_filename_tags_decline`, one function for every filename
  rule, also called by Review's tier estimate so a held row is not shown strong).
  - With an explicit "Artist - Title" filename agreeing with the proposal, an artist tag naming
    another act (`filename_names_another_act_than_tags`) or a tag title replacing a word
    (`filename_tags_name_different_songs`) declines unless the fingerprint confirms; with a
    material edit, extended or medley anomaly a tag title below 0.90 similarity that does not nest
    is another song.
  - A "NN Title" or bare "Title" filename below 0.60 similar to the tags' title declines
    (`filename_title_names_another_song`).
  - In a bare-numbered "NN Artist - Title" filename where neither name, in either position, is the
    tags' act (similarity below 0.72) or song, Full Auto approves nothing unless the fingerprint
    confirms (`filename_names_another_act_and_song`).
  - "NN - Title", "NN - Artist - Title", "NN. Artist - Title" and chart-style prefixes keep their
    own handling.
  - The checks run in this order and report the first that fires:
    `filename_tags_name_different_songs`, `filename_names_another_act_than_tags`,
    `filename_title_names_another_song`, `filename_names_another_act_and_song`,
    `tags_title_names_another_song`.
- **Same-act and same-song tests.** Tags naming no act (`tag_artist_names_no_act`: blank,
  Various/Unknown, wholly bracketed, no Latin letters, an upload or download source label such as
  "DJ Upload", or a web address) are exempt; otherwise the same act means `credits_name_same_act`,
  artist identity similarity of at least 0.72, one credit's words inside the other's, initials,
  joint credits led by one act or a MusicBrainz alias (`_full_auto_credits_another_act`). The same
  song means `_TITLE_WORD_EQUIVALENTS`, word similarity 0.75, contractions, ID3v1-cut words,
  spacing, numbers alone, censored spellings, nesting or subtitles. The word rule is not applied to
  title-only filenames, which keep the 0.60 similarity test. A tag crediting the proposal's act only
  as a featured guest is no separate hold (it would hold a featured act's own record), and a chart
  folder's single year is not used as release evidence.
- **Identity-route act renames** (`_full_auto_identity_credit_rename_unproven`). A researched credit
  naming the same act by another name (`credit_renames_act`, e.g. "P!Nk" to "Pink") is written on
  the identity route only when the album-artist tag carries it or research proposes the file's own
  album; otherwise it is kept and listed in `locked_fields`. "Wings" to "Paul McCartney & Wings" is
  written with that album artist; a dropped featured credit under `primary_only` is no rename.
- **Credit restyles.** An added or dropped band or orchestra name, and a spelling that fewer library
  files use than the current one, keep the file's credit; credits that differ only in a leading
  "The", "&"/"+"/"and" or case keep the library's spelling, unless a recorded canonical spelling
  exists (see [artist names](settings-and-rules.md)). Titles keep their punctuation
  and case except MusicBrainz's lower-case short words ("Take on Me"); title-case corrections from
  MusicBrainz are written.
- **Official first-release dates.** A release group MusicBrainz dates clearly earlier than every
  non-promotion, bootleg, pseudo or cancelled edition of the recording
  (`official_date_unverified_groups`, at most two groups per recording) is dated by its earliest
  dated official release (`release_group_official_first_release_date`, never later than the
  recording's own official edition) for ranking, guards and the original date (*original date from
  the album's earliest official release v1*); a group with more than 100 official releases, or none
  dated, keeps MusicBrainz's date.
- **Date precision** (`release_date_order`). Dates compare at the precision both share and a tie
  goes to the precise date, so a year-only date sorts after its year's dated releases; between two
  year-only groups of one year, the one two or more of the recording's editions date comes first
  (`uncorroborated_year_only_groups`); later editions alone are no evidence for that order.
  MusicBrainz's "YYYY-01-01" placeholder dates count as the year. An uncorroborated day or month is
  reduced to the catalogs' precision instead of holding. Full dates compare by day. 1970 is a real
  year: only `1970-01-01` and zero dates are placeholders, and approved copies' placeholder albums
  and dates count as missing values (`library.approved_placeholders.audit`). Missing local dates are
  unknown, neither failure nor proof, for chronology checks. A catalog date-conflict check ignores a
  leading "The" in the credit, while date corroboration needs the exact credit.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Identification](identification.md) · Next: [Review and History](review-and-history.md)
