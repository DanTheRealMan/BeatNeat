# Deep Research and the release engine

**[Developer reference](../developer-reference.md)** · Previous: [Identification and the MusicBrainz mirror](identification.md) · Next: [Review, reviewer decisions and History](review-and-history.md)

`application/deep_research_service.py` searches filename and tag cues, opens recordings and
catalogs, and ranks original-release proposals through `application/release_policy.py`, the curation
rules and `proposal_quality`. Every rule change that can move a saved result bumps the resolver id
(see [Research and resolver versions](../developer-guide.md#research-and-resolver-versions)). The
user-level rules are in [`business-logic.md`](../business-logic.md) and
[`album-choice-rules.md`](../album-choice-rules.md).

<details>
<summary><strong>Resolver versions and settled runs</strong></summary>

Every Deep Research run records its resolver id (`DEEP_RESEARCH_RESOLVER_VERSION`; the full chain
is in [Research and resolver versions](../developer-guide.md#research-and-resolver-versions) below) and
a scoring stamp (`deep-v12-...`). A new resolver id would normally
re-research every saved run, so each id that changes only a recognizable subset declares the
previous id equivalent (`_*_EQUIVALENT_RESOLVER_VERSIONS` constants in
`application/deep_research_service.py`) together with a `*_may_change` predicate.

- `settled_deep_research_resolver_versions(header_seconds, decoded_seconds, candidates=(),
  record=None, ...)` returns the resolver ids whose completed run is still the answer for a source
  (`candidates` are the run's proposals). A run of the previous id still counts unless its
  predicate holds; a `19-duration-priority` run counts unless the header duration is unreliable
  (disagrees with the decoded duration).
- Some predicates need the source record (album, album artist and artist); without one the
  function judges nothing. Library processing passes the record.
- Run-level predicates read the whole run; `LibraryProcessingService._same_year_albums_may_change`
  reads the run only when the leading proposal could qualify.
- A rule with no saved-run signal (it needs fingerprint matches or the cache, for example the
  fingerprint album witnesses and the tagged-live fingerprint leads) does not bump the resolver:
  saved runs change only when research runs again.
- Most policies that a predicate tests also stamp their proposals with a capability marker
  (`*_POLICY_MARKER` in `application/release_policy.py`); a proposal saved without the stamp is
  the one the predicate may re-research.

</details>

<details>
<summary><strong>Original-album verification marker and capability stamps</strong></summary>

- `release_policy.ORIGINAL_ALBUM_VERIFICATION_MARKER` (`"original-album verification v18"`) is the
  authority/refresh marker of automatic original-album proof. Raising its number rechecks older
  automatic proof; explicit manual decisions keep their authority and are never revoked by a marker
  change. Its earlier numbers record what each recheck covered: v14 independent-corroboration
  provenance, v15 interview classification, v16 web-only catalog membership, v17 release-group
  display titles; automatic proposals stamped before v18 cannot regain authority by carrying a
  MusicBrainz group ID. Valid earlier proof is not revoked when a rule adds a new path without
  tightening proof.
- `PERFORMER_PRIORITY_POLICY_MARKER` (`"performer-priority policy v1"`) and
  `CORROBORATING_CATALOG_POLICY_MARKER` (`"corroborating-catalog policy v1"`) are capability
  stamps: they record that research ran with a policy and are neither provider success nor
  recording/release/original-album authority.
- No marker change forces a refresh of previously reviewed material.
- Raw provider caches stay unchanged across these markers.

</details>

<details>
<summary><strong>Dossier ordering</strong></summary>

Deep Research orders its dossiers by:

1. an explicit filename identity;
2. the named tag identity (named performer);
3. among those, a material search-duration conflict ranks behind non-conflicts, using the
   canonical duration-anomaly predicate (an unknown duration is not proof of anything);
4. primary-Album hints;
5. score.

Early stop requires canonical identity agreement. The ordering changes no canonical checks and no
request budgets. The `performer-priority policy v1` stamp permits one due refresh of an old,
unreviewed, title-only wrong-performer proposal, only when no historical decision exists.
Canonical original-release authority checks chronology before all provider and fallback branches.

</details>

<details>
<summary><strong>Decoded duration</strong></summary>

Research compares the decoded length when the header duration disagrees with it. A settled run of
`19-duration-priority` still counts for every other source.

</details>

<details>
<summary><strong>Later-album guards</strong></summary>

- Reused proposals follow the original-album policy; a reused proposal needs the
  `LATER_ALBUM_GUARDS_POLICY_MARKER` stamp to stand in for a file's research without asking the
  providers again.
- A much later album that carries the song only on a later disc or as a bonus track of its edition
  is held (`LATER_ALBUM_BONUS_TRACK_MARKER`).
- Saved-run predicate: `later_album_guards_may_change` (a reused, later-disc or bonus-edition
  proposal).

</details>

<details>
<summary><strong>Earlier album of the same song</strong></summary>

- Every album proposal yields to the act's earlier album of the same song
  (`EARLIER_ALBUM_SAME_SONG_MARKER`).
- An album 8 or more years (`MATERIALLY_EARLIER_ORIGINAL_YEARS`) after the song's single is held
  (`MATERIALLY_LATER_ALBUM_MARKER`).
- A release whose tracklist gives the recording another title is demoted
  (`TRACKLIST_TITLE_MISMATCH_MARKER`).
- Two-act releases are compilations.
- Wikidata labels lose Wikipedia disambiguators.
- Saved-run predicate: `earlier_album_guards_may_change` (a Deep Research proposal that collected
  the recording's single 2 or more years later, is dated 1966 or earlier
  (`PRE_LP_ERA_LAST_ALBUM_YEAR`), or names a two-act or disambiguated title).

</details>

<details>
<summary><strong>Standard-edition bonus tracks</strong></summary>

- `BONUS_EDITION_TRACK_MARKER` (*song is a bonus track on some first-year editions v1*) is set only
  when the album's standard edition lacks the song: its earliest official release, or most
  first-year editions with the album's tracklist (`_is_bonus_edition_track`, from the same edition
  browse).
- A reused proposal's carried marker is decided again.
- Saved-run predicate: `standard_edition_bonus_may_change` (a proposal carrying the marker without
  the `STANDARD_EDITION_BONUS_POLICY_MARKER` stamp, *standard-edition bonus policy v1*).

</details>

<details>
<summary><strong>Album before single</strong></summary>

- An album release that is the recording's earliest release and its group's only link to the
  recording, dated 4 to 12 years (`ALBUM_BEFORE_SINGLE_YEARS`, `ALBUM_BEFORE_SINGLE_MAXIMUM_YEARS`)
  before the act's own single of that recording (`_albums_predating_own_single`, from the opened
  recording's release list), is marked `ALBUM_PREDATES_SINGLE_MARKER` (*album dated years before
  the song's own single v1*).
- Such an album yields to the song's other albums and does not count as the song's first release
  or earlier album for the later-album and earlier-album guards.
- Saved-run predicate: `album_before_single_may_change` (a Deep Research act-album proposal without
  the `ALBUM_BEFORE_SINGLE_POLICY_MARKER` stamp that is dated 1966 or earlier or carries an
  earlier-album or materially-later marker).

</details>

<details>
<summary><strong>Hits collections</strong></summary>

- An album is a hits collection (`HITS_COLLECTION_MARKER`, *album collects the act's earlier
  recordings v1*) when its standard tracklist (a first-year edition with the fewest tracks, at
  least `HITS_COLLECTION_MINIMUM_TRACKS` = 6) is mostly recordings the act released
  `HITS_COLLECTION_EARLIER_YEARS` = 2 or more years before it, or has a third of such tracks from
  `HITS_COLLECTION_DISTINCT_YEARS` = 3 or more years with the oldest 8 or more years back.
- `_tracklist_collects_earlier` reads each track recording's first release date, kept by the same
  edition browse under the v2 cache keys, and, for an album of 1966 or earlier, the act's own
  singles from `MusicBrainzGateway.artist_singles` (one cached browse per act).
- A hits collection yields to an earlier release of the song (an earlier album or its single) and
  every Full Auto album route refuses it.
- Saved-run predicate: `hits_collection_may_change` (a Deep Research act-album proposal without the
  `HITS_COLLECTION_POLICY_MARKER` stamp that has a saved tracklist of six or more tracks and is
  dated 1966 or earlier or carries `SINGLE_LATER_ALBUM_MARKER`, *single later collected on its
  original album v1*).

</details>

<details>
<summary><strong>Same-year albums and date precision</strong></summary>

- Release-context dates compare at the precision both share
  (`release_policy.release_date_order`): a year-only date sorts after the dated releases of its
  year. This applies in `_sort_key` for groups and editions under every policy and in the research
  and AcoustID shortlists' date tie-breaks. `uncorroborated_year_only_groups` breaks a tie between
  two year-only groups of one year.
- An album titled as another title plus a subtitle or disc number (`album_part_parent_titles`),
  whose same-year album of exactly that title (`_same_album_title`, the shared `album_title_key`)
  by the same act carries the song, is marked `ALBUM_PART_MARKER` (*album is a part of the act's
  same-year album v1*) and moves below that album's proposal (`_with_album_part_policy`,
  `_moved_below_alternatives`). No route writes the part.
- `_add_album_part_parent_leads` opens the parent album's recording when only the part was found
  (`ALBUM_PART_PARENT_LEAD_SOURCE`).
- Saved-run predicate: `same_year_albums_may_change`, run-level: the leading proposal's part-shaped
  title, or its year-only, unreduced date with another same-year album or three or more of its
  editions in the run. Stamp: `SAME_YEAR_ALBUM_POLICY_MARKER`.

</details>

<details>
<summary><strong>Official first-release dates</strong></summary>

- A release group that MusicBrainz dates clearly earlier than every edition of the recording that
  is not explicitly non-original (`release_policy.official_date_unverified_groups`) is dated by its
  earliest official release (`OFFICIAL_FIRST_RELEASE_MARKER`).
- The date comes from `MusicBrainzGateway.release_group_official_first_release_date`, read from the
  shared `_official_edition_page` pages and cached as `release-group-official-first-date:v1`
  (`with_official_first_release_dates`), through
  `identification_service.official_first_release_recording`.
- Shared by Deep Research (`DeepResearchService._with_official_first_release_dates`, after every
  lead helper; its corrections reach `_resolve_proposals` / `_ranked_proposals` as
  `official_dates`) and AcoustID identification (`_proposals(official_dates=...)`).
- Deep Research opens same-length sibling recordings of the song by the same act
  (`_add_sibling_recording_leads`, `SIBLING_RECORDING_LEAD_SOURCE`, within
  `SIBLING_RECORDING_MAXIMUM_MS` = 2000).
- Saved-run predicate: `official_first_release_may_change` (the leading Deep Research album
  proposal lacks the `OFFICIAL_FIRST_RELEASE_POLICY_MARKER` stamp and has an original date clearly
  earlier than its edition's).

</details>

<details>
<summary><strong>Tagged live albums</strong></summary>

- `DeepResearchService._tagged_album_is_live` runs after the official dates and before the
  catalogs. It asks one `search_album_release_groups(album=, artist=, limit=5)` when no opened
  recording carries the file's own act album and an opened recording of the act is not a
  fingerprint lead.
- `_with_live_source_marker(..., tagged_live_album=, fingerprint_leads=)` marks another album's
  proposal (`_studio_proposal_of_tagged_live_album`) with `LIVE_SOURCE_MARKER`, unless the
  fingerprint names its recording. `tagged_live_album` travels through `_resolve_proposals` /
  `_ranked_proposals`.
- Fingerprint path: `fingerprint_live_album_score(inventory, leads, recording_for)` (module level,
  shared with read-only measurement) and `DeepResearchService._tagged_live_fingerprint_leads(...)`
  run after the official dates and before `_tagged_album_is_live`, which is skipped when they find
  the file's live album. `tagged_live_leads` (the fingerprint leads scoring at least the live
  recording's score, from `fingerprint_recording_leads`) travels through `resolve` /
  `_resolve_proposals` / `_ranked_proposals` and replaces `fingerprint_leads` only in the
  `_with_live_source_marker` call. Recordings are read from `recordings`, `fingerprint_recordings`
  (the lead step's reads) or `cached_recording`, never requested. This path has no saved-run signal.
- Saved-run predicate: `tagged_live_album_may_change(candidate, record)` on the leading proposal
  (the source record's album, album artist and artist). Stamp: `TAGGED_LIVE_ALBUM_POLICY_MARKER`.
- Full Auto needs no extra gate: `LIVE_SOURCE_MARKER` fails
  `_full_auto_candidate_has_canonical_original_release`.

</details>

<details>
<summary><strong>Edit identity and much longer files</strong></summary>

- `domain/duration.py`: `MUCH_LONGER_FILE_RATIO = 1.5` and
  `file_much_longer_than_recording(local, recording)` (more than 1.5 times as long and a material
  anomaly).
- `deep_research_service._with_edit_identity` lends no identity to a proposal the file is that much
  longer than (the recording's length comes from `proposable`).
- Full Auto's matching hold is described under "Files much longer than the recording".

</details>

<details>
<summary><strong>Web-only catalog membership</strong></summary>

- Store inclusion and MusicBrainz album-type classification do not stand in for original-edition
  membership. Deep Research labels unproven web-only results explicitly and keeps their provenance
  for Review, including during outages.
- Explicit Wikidata originating-studio relationships can remain useful with strong recording
  identity. The independent two-catalog proof and recording-linked original editions are separate
  paths.
- Same-album originating evidence wins over a store's backdated date.
- Manual decisions are protected before automatic membership checks, including after a
  research-run reset. The rule does not adjudicate earlier recordings and does not authorize Undo
  or replacement of user media.
- When Deep Research retains the conflict marker
  `original-album reference duration differs: exact version unverified`, automatic web-only release
  authority is revalidated: both canonical-release eligibility and the pre-apply automatic guard
  require Review (or a current release-provider retry). The originating song/album relationship
  stays evidence, not a resolution of the version conflict. The check reads the stored marker; it
  does not erase evidence, relabel old candidates, reset backoff, force a network refresh or change
  resolver/authority markers. Manually reviewed decisions keep their precedence. Regression cases
  exercise the high-confidence and automatic-reapproval paths, provider recovery, terminal/stale
  failures and manual Keep Current.

</details>

<details>
<summary><strong>Two-catalog proof and corroboration</strong></summary>

- Independent corroboration provenance:
  - known contradictory release-group IDs cannot fall back to equivalent titles;
  - raw `musicbrainz-single` results must pass explicit primary-Album classification;
  - only `itunes` / `wikidata` can supply an independent catalog bonus/summary or the independent
    project-artist bridge;
  - internal classification stays reviewable and cannot hide available valid independent
    corroboration;
  - tests cover contradictory IDs, raw Single/EP bypass, self-corroboration, unknown providers,
    valid independent evidence and old automatic proof;
  - original recording version disambiguation is a separate, open limitation.
- Deep Research keeps the strict two-catalog candidate when surviving MusicBrainz candidates
  corroborate the exact identity/album and an original-era edition anchors the chronology. A
  material recording-duration conflict, a differing album, an earlier soundtrack debut or an
  absent original-era anchor prevents this path. Ranking still prefers stronger direct MusicBrainz
  proof.
- `original_album_version_duration` evidence keeps an exact verified Apple album-reference duration
  disagreement on a web-only proposal; the summary tells the song's origin from the unverified
  version without inferring damage or Undo. The existing evidence list carries this kind.
- Old, proposed MusicBrainz dossiers below the weakest corroborated recording boundary (0.84) of a
  Review-required contextual or Various Artists track may get one new research pass unless the
  latest durable decision is manual. New ranked proposals carry `corroborating-catalog policy v1`.
  Backoff and all approval gates are unaffected.
- Two-catalog studio proof and web-only promotion use the Wikidata performer-album ownership guard
  (see Providers).

</details>

<details>
<summary><strong>Original-album display titles</strong></summary>

`release_policy.original_album_display_title` keeps release-group reissue suffixes out of original
Album proposals: it selects the existing exact release title only when the group consists of that
exact base plus a recognized balanced edition suffix. It does not fuzzily match names, strip the
only known title, replace dates or prove tracklist membership. Both identification services record
both source titles and the selected title in release evidence.

</details>

<details>
<summary><strong>Audio-cohort reuse</strong></summary>

Reuse of a named-album result across an audio cohort (copies with the same fingerprint) is
confirmation-only:

- exact album equality after case/whitespace normalization plus artist similarity of at least 0.90;
- then all filename/tag guards, recording confidence 0.95, release confidence 0.48, bound IDs,
  current canonical proof (`original-album verification v18`) and the non-original-status guards;
- version/edition suffixes are never stripped for this match.

The same-fingerprint repository still requires another inventory member's completed run;
`source_snapshot` retry semantics are separate. Per-file Review and transaction authority stay
separate from the reuse. Tests: a named-album cohort test file and parametrized provider-bypass
integration cases.

</details>

<details>
<summary><strong>Soundtrack chronology</strong></summary>

Soundtrack filtering is bound to each proposal and runs before candidate sort, rank and truncation;
there is no global soundtrack veto.

- Binding: recording ID and explicit release ID, or the group ID only when no release ID is
  available. Missing release bindings keep the conservative same-recording hold.
- The global predicate remains only a no-candidate diagnostic/fallback safeguard, not authority to
  suppress an earlier valid proposal.
- Tests cover same-recording later editions, separate recordings, reversed input order,
  exact/group/unbound/conflicting IDs and weak or duration-conflicting evidence.
- This does not prove the original tracklist.

</details>

<details>
<summary><strong>Release status and title holds</strong></summary>

- Explicit `Bootleg`, `Pseudo-Release`, `Promotion` and `Cancelled` release statuses are never
  automatic original-album authority, including persisted country/status editions and retained
  fingerprint proposals. A date and a primary Album type do not override this.
- Source Redux/re-recording markers require exact-version review before automatic album/title
  replacement.
- Performance-location title hold: a primary Album flag can omit the secondary Live type, so a
  bounded shared hold on explicit performance-location titles covers it. Saved-title rechecks
  reject the held titles. The hold is not authority to undo prior commits or to substitute a
  studio take.
- Interview releases: an explicit secondary Interview type is classified in shared release policy,
  in fresh and cached exact MusicBrainz classification and in fresh search-priority hints. A
  branded iTunes Originals title is held even when type data is missing and in persisted dossiers
  (the series combines exclusive performances and interviews; a bare "Interview" or "Originals"
  can be a legitimate album title). The MusicBrainz classification cache (v2 keys) does not reuse
  old positive interview verdicts; recording caches are kept. The guard alone is no reason to
  substitute another recording or undo changes.

</details>

<details>
<summary><strong>Release-policy scoring</strong></summary>

- Fixed weights are held in hundredth units and converted once (no repeated binary addition);
  continuous user-edition similarity is not quantized.
- The independently corroborated MusicBrainz 0.45 eligibility branch also accepts exactly its
  one-step-lower legacy float representation; this is not a general rounding tolerance and applies
  at no other threshold.
- Recording confidence 0.97, canonical IDs, current independent proof, source/manual/version
  guards and exact write scope remain required.
- Tests cover every date/status combination for all three policies, adjacent floats, materially
  lower scores, invalid proof and Full Auto routing of a genuine no-media-write result to Plex.

</details>

<details>
<summary><strong>Album-choice rules as settings</strong></summary>

- `application/release_policy.AlbumChoicePolicy` holds the album-choice settings; it is built from
  `UserSettings` by `provider_runtime.album_choice_policy` (each field from
  `album_choice_<field>`, `single_only_automatic_last_year` from
  `full_auto_single_only_automatic_last_year`) and passed to `DeepResearchService(
  album_choice_policy=)` and to Full Auto's `_full_auto_release_proof(policy=)`. Research reads
  every field except `single_only_automatic_last_year` (Full Auto's); `edit_album` is read by
  both. `docs/album-choice-rules.md` maps each field to its rule and code.
- Research version `29-album-choice-rules`; `album_choice_rules_may_change(candidates, record)`
  decides which saved `28-tagged-live-album` runs research again (see the resolver list).
- Policy stamp: `deep_research_scoring_policy_version(..., album_choice)` adds `ac<digest>` only
  when a research field differs from its default (`AlbumChoicePolicy.research_stamp`), before the
  album segment. `written_twin.research_policy_matches` reads the last three segments and compares
  the album-choice segment when given `album_choice_stamp`.
- Research hooks in `application/deep_research_service.py` (setting keys in parentheses):
  - `_with_artist_soundtracks`: a soundtrack credited to the one artist who performs the song
    (`album_choice_artist_soundtrack`), a soundtrack credited to the artist on some releases and
    to Various Artists on others (`album_choice_mixed_credit_soundtrack`), a decades-later archival
    score album (`album_choice_archival_score`, `album_choice_archival_score_years`).
    `MusicBrainzRelease.artist_soundtrack` is set only here, and `is_compilation_context` honours
    it.
  - `release_policy.soundtrack_release_credit` / `soundtrack_group_credit` classify the credit
    kinds; `MusicBrainzRelease.artist_credit_names` is cached as `artist-credit-names`.
  - `_soundtrack_album_artist`: the album artist of a cast album or film musical credited to
    others (`album_choice_composer_soundtrack_artist`) and of a soundtrack credited to several
    names (`album_choice_several_name_soundtrack_artist`).
  - `_single_soundtrack_order` and `_soundtrack_before_single_candidates`: a lead single before
    the soundtrack it promotes, never on an album (`album_choice_lead_single_before_soundtrack`).
  - `_b_side_single_proposal`: a B-side single before a soundtrack, never on an album
    (`album_choice_b_side_before_soundtrack`).
  - `_duet_partner_release_ids` / `_with_duet_primary_policy`: a duet takes the credited primary
    artist's first album (`album_choice_duet_album`).
  - `_hits_collection_debut_candidates`: a brand-new song first released on the act's own hits
    collection (`album_choice_hits_collection_debut`).
  - `_without_bonus_only_album` with `_Resolution.bonus_alternatives`: an album carrying the song
    only as a bonus track of some editions (`album_choice_bonus_track_album`,
    `album_choice_late_edition_years`).
  - `_chosen_first_in_review`: Review shows a deliberately leading Various Artists original or
    hits-collection debut first.
- The 18 portable settings (`V0773_PROFILE_FIELDS`): `album_choice_single_later_album`,
  `album_choice_much_later_album_years`, `album_choice_va_original_later_album`,
  `album_choice_bonus_track_album`, `album_choice_late_edition_years`, `album_choice_duet_album`,
  `album_choice_hits_collection_debut`, `album_choice_hits_collection_album`,
  `album_choice_b_side_before_soundtrack`, `album_choice_lead_single_before_soundtrack`,
  `album_choice_artist_soundtrack`, `album_choice_composer_soundtrack_artist`,
  `album_choice_archival_score`, `album_choice_archival_score_years`,
  `album_choice_several_name_soundtrack_artist`, `album_choice_mixed_credit_soundtrack`,
  `album_choice_edit_album`, `full_auto_single_only_automatic_last_year`. Desktop:
  `ui/album_choice_settings.py` (Settings); informationals
  `ui/setting_details/album_choice.py`; reference rows in `ui/documentation_business_logic.py`.

</details>

<details>
<summary><strong>Album-choice policy and research stamps</strong></summary>

- Every `AlbumChoicePolicy` field (`application/release_policy.py`) listed in
  `ALBUM_CHOICE_RESEARCH_FIELDS` changes the `ac<digest>` research stamp when it is not the
  default; `provider_runtime.album_choice_policy` maps the settings onto the policy.
- `DiscogsProofPolicy` (stamp `dg<digest>`) and `CreditModelPolicy` (stamp `cm<digest>`) fold
  into the album-choice stamp through `AlbumChoicePolicy.evidence_stamp`, so no stamp caller
  changes when they change.
- `discogs_proof_policy` also carries `promo_releases` and `repackages_are_compilations`, which
  are not part of the Discogs proof's own stamp.
- Rule families append a policy marker to a ranked proposal: `release-rules policy v1`
  (`RELEASE_RULES_POLICY_MARKER`) and `accuracy-engine policy v1` (`_ranked_proposal`).
- `docs/album-choice-rules.md` describes the rules. Its table "Every rule and its setting" is a
  contract read by `tests/unit/test_v0784_ruling_settings_table.py`: each setting exists, its
  default and alternatives match the code, and its informational has an example.

</details>

<details>
<summary><strong>Settled research and the resolver chain</strong></summary>

- Each resolver id has an `_<NAME>_EQUIVALENT_RESOLVER_VERSIONS` tuple naming the previous id
  (`_RELEASE_RULES_...`, `_ACCURACY_ENGINE_...`, `_EVIDENCE_...`, `_CURATION_RULES_...`,
  `_COUNTED_DURATION_EQUIVALENT_RESOLVER_VERSIONS`): a settled run of the previous resolver is
  still the answer unless that resolver's `*_may_change` predicate holds for the source.
- The predicates are checked newest first: `counted_duration_may_change` before
  `curation_rules_may_change`, before `evidence_rules_may_change`, before
  `accuracy_engine_may_change`, before `release_rules_may_change`.
- `evidence_rules_may_change(candidates, record, discogs_answers)` reads
  `IdentificationWorkRepository.current_run_discogs_answers` only when needed (from
  `library_processing._research_is_settled`).

</details>

<details>
<summary><strong>Release rules</strong></summary>

Thirteen settings (`V0777_PROFILE_FIELDS`), eight of them `AlbumChoicePolicy` fields. Research
hooks in `application/deep_research_service.py`:

- `_hits_collection_after_single` (`album_choice_single_before_hits_collection`): a new song the
  act released as a single shortly before its own hits collection (the collection at most a year
  later), when no regular album carried it, keeps the single.
- `_collection_new_recording_candidates` / `_with_collection_new_recording`
  (`album_choice_collection_new_recording`): a new recording whose first release was the act's
  own hits, re-recordings or box-set collection gets that collection; only for the recording the
  fingerprint names, whose title, act and length agree with the file.
- `_soundtrack_album_artist` with `soundtrack_stage_kind` and `credit_name_count`
  (`release_policy.py`): the film composer as a soundtrack's album artist
  (`album_choice_film_composer_soundtrack_artist`), which narrows the composer-soundtrack rule
  (`album_choice_composer_soundtrack_artist`), beside the several-name soundtrack rule
  (`album_choice_several_name_soundtrack_artist`).
- `_compilation_artist_owner` (`album_choice_artist_credited_compilation`): a label compilation
  that is the song's original release and that MusicBrainz credits to the song's primary artist
  gets that artist as album artist (the other acts' songs on it are unchanged).
- `_act_album_title_keys` / `_with_single_title_clash` (`album_choice_single_title_clash`,
  `single_suffix` default or `exact_title`): a single written as the album whose title equals one
  of the act's album titles is written "<title> (single)", so Plex keeps it apart from the album.
- `_later_act_ep` (`album_choice_ep_later_album`, `ep_counts` default): the act's later EP counts
  as the album of a single-only song when its title does not name the song and it came out with
  or after the single (pre-LP-era EPs of a later year excepted); it carries a single-only
  original's release confidence (0.45).
- `_with_flagged_releases_ranked` with `_release_flag_severity` / `_shares_flag_scope`, at the end
  of `_with_release_positions` (`album_choice_flagged_release_rank`, `below_original` default):
  when the proposal Review would show first is flagged as not the song's original release and
  research also found another release of the same song by the same act, the best less flagged
  proposal leads and the flagged ones rank below it; a later or undated edition yields to the
  dated original edition of its album. A hidden single of the song leads only against a severely
  flagged album dated after it (marked `ONLY_LATER_ALBUMS_MARKER`, held for Review).
- `_with_other_act_recordings` (`album_choice_other_act_recording`, `review_only` default):
  another act's recording, or another song, not named by the file's fingerprint is dropped when
  the fingerprint names other recordings; otherwise it is marked, loses 0.35 of its confidence
  and ranks below the file's own act.
- `_song_has_album_elsewhere(late_edition_years=)`.
- The remaining five settings are Full Auto's (`full_auto_proposal_without_release`,
  `full_auto_album_artist_variant`, `full_auto_identity_mismatch`, `album_artist_featured_credit`,
  `written_twin_checks`; see [Full Auto, tranches, batches and operation
  runs](full-auto-and-runs.md)).
- Desktop rows `ui/release_rule_settings.py` (below the album-choice rows); informationals
  `ui/setting_details/release_rules.py`; reference rows in `ui/documentation_business_logic.py`.

</details>

<details>
<summary><strong>The accuracy engine</strong></summary>

- `application/accuracy_engine.py`, pure functions over research's types: `FileIdentity`,
  `build_pool`, `version_group` (the file's own version), `matches_of_version` (the catalog
  answers of that version), `routing_severity`, `review_leader`, `decide` (`EngineDecision`:
  `added`, `routed`, `other_version`, `earlier`, `confirmed`, `unchanged`), `resolved_inventory`
  (when the file name conflicts with the tags, the tags' identity wins, through a file name built
  from them).
- Hook: `DeepResearchService._with_accuracy_engine`, called in `_research_track` after
  `_with_release_positions` and before the credit model and the Discogs release proof; skipped
  when the credit model chose a performer (`_track_state.performer_choice`). It sets
  `_track_state.engine_own_year = own_original_year(group)`, which
  `_with_discogs_release_proof` reads to refuse a Discogs release 5 or more years earlier.
- It reads the fingerprint leads (`fingerprint_recording_leads`), the opened and fingerprint
  recordings, `cached_recording` for search hits and at most
  `album_choice_earliest_release_lookups` requests, then ranks the group with
  `_ranked_proposals(..., reuse_saved=False)` and `_with_release_positions`. `_Resolution`
  carries `album_matches`, `catalog_song_albums` and `catalogs_consulted` for it.
- Seven `AlbumChoicePolicy` fields: `album_choice_earliest_release`,
  `album_choice_earliest_release_lookups`, `album_choice_earliest_release_lead`,
  `album_choice_negative_marker_routing`, `album_choice_version_identity`,
  `album_choice_version_tolerance_seconds`, `album_choice_fingerprint_identity`.
- Full Auto: `_ACCURACY_ENGINE_REVIEW_MARKERS` (also in `_ALBUM_CHOICE_REVIEW_MARKERS`) hold every
  approval in `_full_auto_release_rules_gate` (reason `accuracy_engine_review`).
- Desktop rows `ui/accuracy_engine_settings.py` (below the release-rule rows); informationals
  `ui/setting_details/accuracy_engine.py`; reference rows in `ui/documentation_business_logic.py`.

</details>

<details>
<summary><strong>Discogs release proof and the credit model</strong></summary>

- `application/discogs_proof.py`: `DiscogsProofPolicy` (stamp `dg<digest>`),
  `discogs_song_entries`, `choose_discogs_proof`, `discogs_proof_proposals`,
  `corroboration_evidence`; the `promo` and `repackage` flags (`_PROMO`, `_COMPILATION_FORMAT`,
  `budget_label` / `_BUDGET_LABELS`), each with its proof marker.
- `application/credit_model.py`: `CreditModelPolicy` (stamp `cm<digest>`),
  `artist_tag_composer_cue`, `performer_from_recordings`, `with_performer_credit`,
  `with_composer_as_performer`, `CLASSICAL_COMPOSERS`.
- Research hooks (`application/deep_research_service.py`): `_composer_cue` (per track);
  `_performer_leads` / `_work_credit_cue` from `_add_fingerprint_leads` (the performer's recording
  joins the fingerprint leads; `_CREDITED_PERFORMER` lets `_research_identity_agrees` accept it);
  `_without_composer_recordings` in `_ranked_proposals`; `_with_credit_model` and
  `_with_discogs_release_proof` after `_with_release_positions` and the accuracy engine.
- Full Auto (`automation/service.py`): `_full_auto_evidence_route` (the Review-queue and evidence
  paths) with `_full_auto_discogs_proof_route`; `_FULL_AUTO_EVIDENCE_DEFAULTS` are bound into the
  preview; `_discover_candidate_artwork` passes `discogs_proof_release` (see [Artwork](artwork.md)).
- Sixteen settings: `discogs_release_proof`, `discogs_release_proof_last_year`,
  `discogs_release_proof_78s_any_year`, `discogs_release_proof_full_auto`,
  `discogs_release_proof_requests`, `discogs_release_proof_length_tolerance_seconds`,
  `discogs_release_proof_albums`, `discogs_release_proof_alternatives`,
  `discogs_release_proof_cover`, `credit_model_composer_artist`, `credit_model_classical_artist`
  (the classical-composer credit), `credit_model_composer_field`, `credit_model_full_auto`,
  `credit_model_work_lookups`, `credit_model_length_tolerance_seconds`,
  `credit_model_composer_names`.
- Desktop rows `ui/accuracy_evidence_settings.py` (below the release-rule rows); informationals
  `ui/setting_details/accuracy_evidence.py`; reference rows in `ui/documentation_business_logic.py`.

</details>

<details>
<summary><strong>Edition, single, band, take and repackage rules</strong></summary>

Ten `AlbumChoicePolicy` fields (`V0784_PROFILE_FIELDS`):

- `album_choice_edition_only_release`: `_with_release_positions` ends with
  `_with_edition_only_release`. `song_releases` (every opened recording's releases) rides on
  `_Resolution` and the engine's call; `_edition_only_refuted` excludes remasters, flagged
  releases and songs released elsewhere no later, and drops a refuted edition proposal.
- Late-edition fallback: `_ranked_proposals` runs `_ranked_proposals_pass` and, only when that
  pass proposed nothing but saw a late edition, a second pass with the late-edition fallback for
  the fingerprint's recording (`_late_edition_only_album`, `_song_released_no_later`,
  `_original_tracklist_lacks_song`). By default a known-lacking original tracklist proposes the
  later edition.
- The pass adds:
  - the same-day order (`album_choice_same_day_single_soundtrack`): a single of the soundtrack's
    own day still comes before the soundtrack it promotes;
  - the kept-single mark (`album_choice_single_much_later_album`,
    `_single_kept_over_much_later_album`): by default a much later album keeps the single;
  - the band transform at the pass's start and the band credit at its end
    (`album_choice_band_credit`);
  - the second singer's album (`album_choice_duet_without_primary_album`);
  - the shorter-take catalog albums (`album_choice_longer_take`, `_shorter_take_catalog_albums`,
    `_longer_take_matches`, `_va_original_candidates(own_takes=)`);
  - the repackaged EP (`album_choice_repackage_release`, `_release_repackages_earlier`, one cached
    editions browse).
- `_add_band_recording_leads` runs after the album-part leads (`musicbrainz_bands`,
  `_track_state.singer_bands`).
- Remixes (`album_choice_collection_remix`): `_hits_collection_debut_candidates` skips them and
  `_collection_new_recording_candidates` marks them.
- `_soundtrack_album_artist` answers a soundtrack credited to two names
  (`album_choice_split_soundtrack`: each track's own act) before the several-name soundtrack rule.
- Promo pressings (`album_choice_promo_release`) use the Discogs proof's `promo` flag.
- Full Auto (`automation/service.py`): `EDITION_ONLY_RELEASE_MARKER`, `BAND_RELEASE_MARKER` and
  `DUET_SECOND_ARTIST_REVIEW_MARKER` are in `_ALBUM_CHOICE_REVIEW_MARKERS`; the much-later-album
  clause of `_full_auto_candidate_has_canonical_original_release` honours
  `single_much_later_album`; the policy is bound into the preview and summarized by the
  `settings.get` capability.
- Desktop rows `ui/curation_rule_settings.py` (below the accuracy-evidence rows); informationals
  `ui/setting_details/curation_rules.py`.
- Tests: `tests/unit/application/test_v0784_curation_rules.py`,
  `tests/unit/application/test_v0784_discogs_rulings.py`,
  `tests/unit/automation/test_v0784_curation_rules_interfaces.py`,
  `tests/ui/test_v0784_curation_rule_settings.py`.

</details>

<details>
<summary><strong>Proposal-quality checks</strong></summary>

- `proposal_quality.titles_differ_by_performer_credit`: titles that differ by a performer credit.
- `official_date_unverified_groups` (release policy) drops a coarser edition whose date matches a
  more precise date's prefix.
- `proposal_quality.title_is_placeholder` and
  `proposal_quality.filename_segments_name_another_act_and_song` feed Full Auto's evidence gate
  (see [Full Auto, tranches, batches and operation
  runs](full-auto-and-runs.md)).

</details>

<details>
<summary><strong>Order of the rule passes</strong></summary>

- `_with_third_set_rulings` runs after the accuracy engine and `_with_fourth_set_rulings` after
  it. `DeepResearchService._with_fifth_set_rulings` (which calls
  `fifth_set_rulings.with_fifth_set_rulings`) runs after the fourth set and
  `_with_ninth_set_rulings` (`application/ninth_set_rulings.py`) after the fifth.
- The third and fifth sets build a proposal from the release when research lacks one
  (`_proposal_from_release`; `_with_release_lead` in the third set; `_with_ruling_lead` in the
  fifth, which promotes research's own proposal or builds one marked
  `RULING_0794_BUILT_PROPOSAL_MARKER`).
- `_ranked_proposals_pass` starts with `_with_split_singles`. `_with_release_positions` runs
  `_positioned_proposals` and then `_with_hits_bonus_disc`; `_original_edition_position` and
  `_is_themes_album` live in it.
- `_finish` starts with `_with_hits_compilation_guard`; `twin_decisions.with_twin_decisions` runs
  after `_with_library_fingerprint_holds`. `_finish` also runs `_with_near_match_mix`,
  `_without_extra_tracks`, `_without_placeholder_dates`, `_with_identity_check`,
  `_with_classical_va_copy_hold`, `_with_real_release_lead`, `_with_tag_year_original_first` and
  `_with_embedded_identity_conflict`. Every path that saves proposals goes through `_finish`.

</details>

<details>
<summary><strong>Policy fields and markers</strong></summary>

- Each rule's choice is an `AlbumChoicePolicy` field in `application/release_policy.py`, listed in
  `ALBUM_CHOICE_RESEARCH_FIELDS` (see [Settings, curation rules and
  profiles](settings-and-rules.md)); `provider_runtime.album_choice_policy` maps the
  settings to them. Markers live in `release_policy`. Of the fifteen markers of the debut
  collection, credit and soundtrack lead-act rules, `DEBUT_BEST_OF_ALBUM_MARKER`,
  `VA_SOUNDTRACK_LEAD_ACT_MARKER` and `NAME_TAG_ARTIST_REVIEW_MARKER` are moderate and the rest
  informational.
- Pure helpers per rule set: `domain/curation_rules.py`, `domain/curation_rules_0791.py`,
  `domain/curation_rules_0792.py`, `domain/curation_rules_0794.py`, `domain/curation_rules_0796.py`.
  docs/album-choice-rules.md describes each rule.

</details>

<details>
<summary><strong>Debut collections, credits, dates and soundtrack lead acts</strong></summary>

- `domain/curation_rules.py` (pure): `date_source_order` / `DATE_SOURCES` /
  `DATE_SOURCE_PROVIDER_KEYS`, `preferred_spellings`, `CHARITY_ENSEMBLES` / `is_charity_ensemble`,
  `credit_names` / `reordered_credit`, `convention_album_key`. `release_policy` adds
  `is_concept_album`, `is_debut_best_of_candidate` and the choice literals;
  `is_compilation_context` honours `MusicBrainzRelease.debut_collection`.
- `album_choice_debut_best_of_album` (a debut LP titled "The Best of ..." typed Compilation is the
  act's album): `_with_debut_best_of_albums` / `_tracklist_is_new_material`.
- `album_choice_name_tag_artist_conflict` (file name and tags name two acts, no fingerprint: the
  length decides): `_name_tag_artist_conflict`, `_resolve_name_tag_conflict` (sets
  `_CREDITED_PERFORMER`), `name_tag_length_verdict`.
- `album_choice_duet_credit_order` (a duet's credit in the release's order): the release-order
  credit in the candidate loop and `_with_tag_credit_order`.
- `album_choice_regional_title` (*Another region's title*) and `album_choice_retitled_reissue`
  (*Retitled reissue*): `_album_title_by_rulings`.
- `album_choice_charity_ensemble` (+ `album_choice_charity_ensemble_names`):
  `_with_charity_ensemble_artist`.
- `album_choice_va_soundtrack_lead_act` (a Various Artists soundtrack is its lead act's album):
  `_learn_soundtrack_lead_acts` (`_MAXIMUM_LEAD_ACT_LOOKUPS` 2) and
  `_with_artist_soundtracks(lead_acts=)`. `provider_runtime.album_choice_policy` builds
  `MusicBrainzReleaseCreditsGateway` only under `lead_act_album`.
- `album_choice_duet_credited_artist_album` (the next credited artist's album, in credit order):
  `_duet_second_artist_release_ids` (release id to credited position).
- `album_choice_va_original_album_edition` (*Album edition after a soundtrack*; the act's album
  edition after a soundtrack debut): `_va_original_album_edition` and
  `_releases_before_various(late_edition_years=)`.
- `album_choice_date_source_order` (*Release date sources*; MusicBrainz wins a date
  disagreement, order configurable): `_catalog_evidence_tier(date_sources=)`,
  `_date_by_source_order`.
- `album_choice_unordered_single_soundtrack` (*Single and soundtrack the day cannot order*; a
  single and a soundtrack the day cannot order: the soundtrack): `_single_soundtrack_order`
  (`unordered`, `unordered_year`).
- `album_choice_concept_album` (concept albums stay Various Artists): `concept_albums=` through
  `_earliest_various_release`, `_has_soundtrack_album`, `_song_has_album_elsewhere`.
- `album_choice_same_day_duet_albums` (a same-day duet takes the album of the artist its single
  credits first): `_same_day_duet` / `_SameDayDuet` / `_with_same_day_duet_credit` (the partner
  albums at the call site of `_duet_partner_release_ids`).
- `album_choice_solo_single_band_tag` (a member's solo single tagged as the band takes the
  soloist): `_soloist_fingerprint_leads` (in `_add_fingerprint_leads`), `_add_soloist_leads`
  (after the band leads), `_with_soloist_choice`; the bands gateway is also built for it.
- `album_choice_uncontradicted_precise_date` (*Fuller date no source contradicts*; an
  uncontradicted fuller date of MusicBrainz's year is kept): `_uncontradicted_fuller_date`,
  `_catalog_evidence_tier(refine_precision=)`.
- `album_choice_library_fingerprint_identity` (an approved library copy's matching fingerprint is
  identity evidence): `application/library_copies.py` (`approved_copies`, `fingerprints_match`),
  `_approved_copies` (cached per track), `_library_fingerprint_act`,
  `_resolve_name_tag_conflict(decided=)`, `_with_name_tag_choice(library=)`; Full Auto's
  `_candidate_fingerprint_confirms` and identity check.
- `album_choice_regional_twin_title` (a regional title follows its library twin only when
  confirmed): `_regional_twins`, `_album_title_by_rulings(twins=, recording_id=)`.

</details>

<details>
<summary><strong>Collections, editions, file names and placeholder dates</strong></summary>

- `domain/curation_rules_0791.py` (pure): `split_accompaniment`, `version_word`, `is_two_title_lp`,
  `year_only_placeholder` / `without_placeholder`, `is_extra_track` /
  `names_extra_track_the_song_does_not`.
- `release_policy`: `is_debut_singles_collection_candidate`, `is_showcase_group_album`,
  `release_date_order` (YYYY-01-01 counts as the year), `is_compilation_context` (a showcase album
  is exempt); `MusicBrainzRelease.collection_rule`; `ArtistBands.country` (one cached lookup;
  older cache entries without it are re-fetched).
- `album_choice_unordered_single_hits_collection` (*Single and hits collection, unorderable*):
  `_hits_collection_single_order`.
- In `_with_debut_best_of_albums`: `album_choice_showcase_group_album` (the showcase check),
  `album_choice_album_before_single` (`_is_album_before_single`) and
  `album_choice_debut_singles_collection` (`_is_debut_singles_collection`).
- `album_choice_unordered_single_compilation` (*Single and VA compilation, unorderable*; the
  unordered-soundtrack rule does not extend to VA compilations): `_releases_tied_with_various` /
  `_va_original_candidates`.
- `album_choice_later_main_edition_date` (a song added only on a later main edition keeps the
  original album's date): `_is_main_edition`, limited to `_MAIN_EDITION_MAXIMUM_YEARS` (2) after
  the album (`_within_main_edition_years`).
- `album_choice_new_mix_rerelease`: `_new_mix_rerelease_date`.
- `album_choice_reissue_only_catalog_date` (*Only a later CD catalogued*; the original LP year
  when the catalog lists only a later CD): `_original_lp_year`.
- `album_choice_debut_edition_country` (UK vs US debut editions: the original country's):
  `_with_original_country_album`.
- `album_choice_credited_name` (*Credited name or performer*; the credited name, not the actual
  performer):
  `_with_credited_name_choice`; at write time
  `credit_spelling.converged_credit(keep_credited_names=)`.
- `album_choice_machine_renamed_file_name` (*Machine-renamed file name*; a machine-renamed file
  name yields to the tags and folder): `_machine_renamed_identity` (the source path reaches it
  through the thread-local `_SOURCE_PATH`).
- `album_choice_instrumental_file_name` ("instrumental" in the file name, vocal tags, same
  length: hold for a listen): `_with_instrumental_file_name`.
- `album_choice_track_position_edition`: `_original_edition_position` in
  `_with_release_positions`.
- `_finish` drops extra tracks (`_without_extra_tracks`: "making of", interview, commentary or
  video tracks are never proposals) and placeholder dates (`_without_placeholder_dates`).

</details>

<details>
<summary><strong>Title songs, edits, cast albums and long versions</strong></summary>

- `album_choice_title_song_soundtrack` (*Title song on a composer's soundtrack*; a pop title song
  on a soundtrack credited to its composer is Various Artists): `_is_title_song`
  (`JAMES_BOND_FILMS`, the performer's own release) in `_soundtrack_album_artist`.
- `album_choice_soundtrack_edit_single` (*Single before a soundtrack of edits*):
  `_soundtracks_carry_only_edits` / `_is_shorter_edit` turn the unordered single/soundtrack month
  tie into the lead-single-first rule (`album_choice_lead_single_before_soundtrack`) when the
  soundtrack carried only edits.
- `album_choice_studio_cast_album`: `_is_cast_recording` in the artist-album path.
- `album_choice_edit_b_side_parent`: `_with_edit_b_side_parent` and the B-side path's marker
  (`soundtrack` drops a longer take's releases from `earlier`).
- `album_choice_long_version` (*Long version*): `_with_long_version_first_release`
  (`names_long_version`).
- `album_choice_classical_va_copy` (a classical excerpt kept only by an approved copy on a VA set
  is held until the original recording is matched): `_with_classical_va_copy_hold` in `_finish`
  (`is_classical_excerpt`) and the written-twin conflict `classical_va_excerpt`
  (`carry_written_twin(classical_va_copy=)`).

</details>

<details>
<summary><strong>Near-match mixes, themed albums, split singles and re-recordings</strong></summary>

- `domain/curation_rules_0792.py` (pure): `is_near_match` / `similar_length`,
  `split_single_acts` / `split_single_act_of`, `names_acoustic_or_live`,
  `is_hits_compilation_title`, `is_placeholder_album` / `is_placeholder_date` /
  `without_placeholder_*`. `release_policy`: the six `AlbumChoicePolicy` research fields
  `near_match_mix`, `themes_collection`, `split_single_album_artist`, `hits_bonus_disc`,
  `soundtrack_rerecording`, `duration_mismatch`, and `various_artists_release_credit`.
- `album_choice_near_match_mix` (*Soundtrack mix close to the album version*; a soundtrack mix
  close to but not matching the album version takes the closest album): `_with_near_match_mix` in
  `_finish` (`approved_copies(include_library=True)`, `_near_match_copy_proposal`).
- `album_choice_themes_collection`: `_is_themes_album` in `_with_release_positions` and the
  `collection_rule` `"themes"` (`_is_themes_collection`) in
  `_with_debut_best_of_albums(fingerprint_leads=)` (`self._track_state.fingerprint_leads`).
- `album_artist_split_single` (a single split between two acts: each track's own act):
  `_with_split_singles`, `_split_single_album_artist`; research marks
  `MusicBrainzRelease.split_single`.
- `album_choice_hits_bonus_disc` (*Hits collection's bonus disc*; a hits collection's bonus disc
  takes that edition, disc number included): `_with_hits_bonus_disc`.
- `album_choice_soundtrack_rerecording` (a soundtrack original stays; a later acoustic or live
  re-recording takes its own album): `_with_fourth_set_rulings` (`_soundtrack_rerecording_pair`,
  `_which_take`, `_is_acoustic_or_live_take`).

</details>

<details>
<summary><strong>The hits-compilation guard</strong></summary>

- `_with_hits_compilation_guard` (`_is_later_hits_compilation`, `_title_decade_end`) at the start
  of `_finish` keeps a later hits compilation from leading; `current_metadata` refuses it. The
  written-twin conflict `hits_compilation_album` and `_full_auto_album_guard` (which ignores a VA
  original marked with `HITS_COMPILATION_LEAD_MARKER`) apply it at write time.

</details>

<details>
<summary><strong>Demo albums, score cues, BBC sessions, remixes, radio edits and special editions</strong></summary>

- `application/fifth_set_rulings.py` holds the implementations; pure helpers in
  `domain/curation_rules_0794.py`; policy fields `demo_album` ... `bonus_disc_b_side` in
  `AlbumChoicePolicy`.
- Settings:
  - `album_choice_demo_album` (*Act's own demo album*): an act's own demo album counts as its
    album unless a later regular album replaces it with the same songs.
  - `album_choice_score_cue_soundtrack`: a score cue first on a Various Artists song soundtrack
    keeps it over the composer's later score album.
  - `album_choice_bbc_session_soundtrack`: an archival BBC recording first on a VA soundtrack
    takes the act's BBC Sessions album within a year, else the soundtrack.
  - `album_choice_remix_album`: a remix album counts as the later album of a remix first
    released on a single.
  - `album_choice_radio_edit_collection` (*Radio edit of a collection's later track*): a single's
    radio edit of a track the act's collection added only in a later edition takes the
    collection.
  - `album_choice_foreign_edition_album` (*Song only on a foreign edition*): a later artist album
    carrying the song only on a foreign edition takes that edition over the VA original.
  - `album_choice_bonus_disc_b_side` (*B-side first on a bonus disc*): a B-side first sold on a
    special edition's bonus disc, later on a B-sides collection, takes the special edition.
- `album_choice_edition_recording` (*Ruled edition with another recording*; an edition carrying
  another recording yields to the file recording's own first release):
  `fifth_set_rulings.file_recordings`,
  `edition_carries_another_recording`, `_recording_first_release` (used by `_foreign_edition`,
  `_bonus_disc_b_side` and the hits-bonus-disc check in `deep_research_service`).
- `album_choice_radio_edit_recording` (*Radio edit on a collection*; a radio edit is a recording
  of its own: the collection is taken only when it carries the same edit): in
  `_radio_edit_collection`.

</details>

<details>
<summary><strong>Length-and-fingerprint identity, LP long versions, independent debuts and printed titles</strong></summary>

- Pure helpers in `domain/curation_rules_0796.py`: dates and plausibility, length agreement,
  printed titles, album rips, tape-rip lengths, remaster / 12-inch / remix names, shared
  recordings.
- In `deep_research_service`:
  - `album_choice_length_fingerprint_identity` (*Length and fingerprint over tags*; length and
    fingerprint win over tags, folder and file name): `_machine_renamed_identity` and
    `_with_identity_check`.
  - `album_choice_long_version_lp` (*Long version on an LP and a 12-inch*):
    `_with_long_version_first_release(lp=)`.
  - `album_choice_near_match_remix_title` (*Closest album version titled a remix*; the closest
    album version even when titled a remix): `_with_near_match_mix`.
  - `album_choice_reissue_soundtrack_song` (*Soundtrack song added on a reissue*; a VA soundtrack
    song an album added only on a reissue keeps the soundtrack):
    `_va_original_album_edition(kept_soundtrack=)` and `_album_promoting_single`.
  - `album_choice_implausible_musicbrainz_date` (*MusicBrainz date that looks wrong*;
    MusicBrainz's date wins only when it looks plausible): `_implausible_musicbrainz_date` in
    `_catalog_evidence_tier`.
  - `album_choice_same_month_composer_soundtrack` (*Single in a composer soundtrack's month*):
    `_month_tied_composer_soundtrack` and `_soundtrack_before_single_candidates`.
- In `application/ninth_set_rulings.py`:
  - `album_choice_independent_debut` (*Independent debut replaced later*; `_independent_debut`);
  - `album_choice_remaster_outtake_date` (*Outtake on a remaster*; `_remaster_outtake_date`);
  - `album_title_original_edition` (*Album title from the original edition*; the title
    printed on the decided original edition: `_printed_titles`).

</details>

<details>
<summary><strong>Recording signals: windows, stereo re-recordings and film premieres</strong></summary>

- `fingerprint_window_compare`: the near-match check compares 15-second windows
  (`domain/chromaprint.window_compare`), which may show another recording or an edit.
- `stereo_rerecording_signal` and `stereo_era_first_year`: `audio/stereo_signal.py`,
  `deep_research_service._same_take` / `_with_stereo_rerecording`; a two-channel copy of a song
  first released before the stereo era may be a re-recording.
- `album_date_film_premiere` (a film's premiere is no soundtrack album's date):
  `_catalog_evidence_tier(matches_without_premieres=)`; `providers/wikidata.py` marks film
  entities `album_kind` `film`.

</details>

<details>
<summary><strong>Release titles and tag-year originals</strong></summary>

- `release_policy.original_album_display_title(source=)` gives the release's own title
  (`release_group_display_title` is the release group's), chosen by the `album_title_source`
  context variable that `DeepResearchService.identify` / `_proposals` and
  `IdentificationService.identify` / `_proposals` set
  (`IdentificationService(album_title_source=)`). Setting `album_title_source`.
- `_with_real_release_lead` and `_with_tag_year_original_first` (`_tag_year_original_index`,
  `_is_rerecording`, `_chart_folder_year`; setting `album_choice_tag_year_original`) in `_finish`;
  both put their lead first in Review through `_promoted_first`.

</details>

<details>
<summary><strong>Library copies in research</strong></summary>

- `_with_library_fingerprint_holds` (`_library_copy_settles` with the AGREE guards; provider
  `library-copy`) and `album_choice_va_library_copy_evidence` (an approved copy on a VA compilation
  proves no original; evidence `va_library_copy_reopen`). Setting
  `album_choice_library_fingerprint_holds`.
- `library_copies.approved_copies` excludes status unavailable, missing and error. `ApprovedCopy`
  carries `bit_error_rate`, `duration_seconds`, `approved`, `alignment_seconds`,
  `raw_bit_error_rate`, `fingerprint_note()`, album artist, date, track total, `summary`,
  `release_id` and positions; `is_various_artists_compilation_copy`; `fingerprint_comparison`.
- `approved_copies(titles=)` prefilters by title words in SQL, so no row limit cuts matches before
  the title filter.

</details>

<details>
<summary><strong>Twin decisions</strong></summary>

- `application/twin_decisions.py` (`with_twin_decisions`, in `_finish` after
  `_with_library_fingerprint_holds`) lets research leads inherit approved fingerprint twins'
  decisions, using the contradictions audit's `_Copy`, `_roles` and `ruled_album`.
- Settings `album_choice_twin_decision_lead` (`lead_when_consistent`) and
  `album_choice_twin_precise_date` (a twin's precise date fills a year-only lead of the same
  release).

</details>

<details>
<summary><strong>Release album credits and ambiguous positions</strong></summary>

- `application/release_album_credit.py` (`release_credit_album_artist`,
  `payload_release_credit_album_artist`): an artist album's album artist is the release's own
  credit (*Album artist of a joint track credit*, setting `album_artist_joint_track_credit`).
  Research's post-pass is `fifth_set_rulings.with_release_credit_album_artists`; write time reads
  it (see [The write path](the-write-path.md)).
- `album_choice_track_position_ambiguous` (`omit`): `_original_positions_disagree` (running order
  across discs) in `_positioned_proposals` omits a track number the original editions disagree
  on.

</details>

<details>
<summary><strong>Fingerprint identity check</strong></summary>

- `application/fingerprint_identity_check.py` (`check_fingerprint_identity`, called in
  `_research_track`; the top match is read from the gateway's cache first) holds a file whose
  audio matches another act (*Fingerprint names another act*, setting
  `identity_fingerprint_conflict`).
- `IdentificationWorkRepository.fingerprint_unlinked_match_score`; `_with_identity_check` in
  `_finish`; three identity holds in `_IDENTITY_HOLD_MARKERS`.

</details>

<details>
<summary><strong>Research completion after outages</strong></summary>

- `automation/research_completion.py`: `deferral_reason`, the completion pass in
  `identify(deep=True, complete_deferred=)` and `library.deep_research.deferred` (the deferred
  rows). A new outcome carries `summary_kind` from the provider resolution, fingerprint
  check, watchdog or exception. The saved run keeps the kind separately from the shortened
  summary. A normal answer has an explicit kind so quoted error text cannot request a retry.
  The older phrase checks apply only when the kind is absent.
- `DeepResearchService(outage_wait_seconds=)`. Provider side: see "Service-unavailable
  slow-down and breaker policy" under [Providers and network](providers-and-network.md).
- Settings: `deep_research_complete_deferred`, `deep_research_completion_wait_seconds`,
  `deep_research_outage_wait_seconds`.

</details>

<details>
<summary><strong>Hold memory</strong></summary>

- `application/hold_memory.py` (`HoldMemory`, `Copy`, `new_evidence`; read-only) finds a new copy
  of a recording that another copy's active reviewer hold already holds. It is keyed by the
  recording, not the path: the same stored fingerprint; a strong AcoustID recording (score 0.9
  or more) both copies matched; or the same song (title and act, folded) whose fingerprints match
  after alignment (`library_copies.fingerprints_match`). A superseded, revoked or stale hold does
  not count.
  `new_evidence` says why research should look again anyway: the resolver changed since the
  hold, or the copy's fingerprint names a strong AcoustID recording the held copy's does not.
- `AutomationService._known_holds` in `identify(deep=True)`; setting `research_skip_known_holds`.

</details>

<details>
<summary><strong>Embedded tagger identity conflicts</strong></summary>

- `domain/embedded_identity.py` (`FileNameEvidence`, `specific_folders`, `identity_conflict`,
  `repeats_tags`) and `audio/release_identity.embedded_tagger_ids`.
- `DeepResearchService._with_embedded_identity_conflict` runs in `_finish`: it caps the proposals
  that repeat the tagger's ids at `CONFLICT_RECORDING_CONFIDENCE`, adds
  `EMBEDDED_IDENTITY_CONFLICT_MARKER` and evidence, and keeps the track from `current_metadata`.
- `service._full_auto_release_rules_gate` raises `manual_release_review`
  (`embedded_identity_conflict`); the marker is in `_ALBUM_CHOICE_REVIEW_MARKERS`. Setting
  `research_embedded_identity_conflict`.

</details>

<details>
<summary><strong>The accuracy engine and compilations</strong></summary>

- `application/accuracy_engine.py`: `compilation_release(proposal, releases)` recognizes
  compilation titles (without the rule exemption), `_NUMBERED_SERIES`, and MusicBrainz's
  Compilation type from the group's and opened recordings' releases (`_releases_of`).
- `decide` returns `unchanged` when a compilation candidate would replace research's artist album
  or single (`_compilation_yields_to`) and adds one only for the file's own album; `_lead` ranks
  compilations after the other releases.

</details>

<details>
<summary><strong>Placeholder dates</strong></summary>

- `domain/curation_rules_0792._PLACEHOLDER_DATES` does not hold `"1970"` (a real year);
  `is_placeholder_date` also recognizes an epoch timestamp (`_EPOCH_TIMESTAMP`). Callers:
  `library_copies.approved_copies`, `approved_contradiction_operations._copies` and
  `placeholder_audit`.

</details>

<details>
<summary><strong>Deep Research lanes</strong></summary>

- `provider_runtime.deep_research_lanes`: how many tracks Deep Research works on at once, the
  setting `processing_lanes_deep_research` but at most 6 unless a MusicBrainz mirror
  (`musicbrainz_mirror_url`) answers the lookups.

</details>

<details>
<summary><strong>Exact source edition evidence</strong></summary>

- `audio/cd_edition_toc.py` derives a MusicBrainz disc ID only after every declared CD track has
  an exact number of physical CD sectors. A complete EAC log must agree with those lengths. CUE
  and log filenames match same-folder entries, and the source position and file snapshots are
  checked again before evidence is kept. [MusicBrainz disc ID calculation](https://musicbrainz.org/doc/Disc_ID_Calculation).
- `application/exact_edition.py` binds edition matches to the source recording and decoded length.
  Discogs accepts a direct numeric release key through the existing token-gated client and compares
  the identified recording against a complete single-artist tracklist. Both sources produce
  `exact_source_edition` evidence with zero weight and leave proposal values and ranking intact.

</details>

<details>
<summary><strong>The evidence confidence and its refit</strong></summary>

- `application/evidence_confidence.py` (0.8.37 part AC2): `classify` sorts an evidence item into
  a kind (the item's kind, else its source's catalogue: `catalogue_kind`), `kinds_by_field` the
  kinds behind each field, `features` the model's inputs, `evidence_confidence` the per-field
  values and the confident flags (0.95 or more from `MINIMUM_KINDS` kinds, nested), and
  `proposal_evidence_confidence` what `replace_candidates` stores beside each candidate.
- `application/evidence_confidence_fit.py`: the pure-Python logistic regression (Newton's method
  on sparse rows), the isotonic map (blended between blocks) and the measures.
- `application/evidence_confidence_model.py`: the fitted numbers, generated; never edit by hand.
- **Refit** as decisions accumulate: build the ground truth from a read-only copy
  (`scripts/accuracy_eval.py truth --database <copy> --out <private folder>`), then
  `fit-evidence --truth <truth.jsonl> --database <copy> --examples <private cache> --out
  <report.json> --write-model <candidate module>`. Use a fresh private cache when refitting
  from a new copy or from examples cached before citation eligibility was stored.
  The report's `baseline` shows the current model's precision and share at 95 %. Its
  `evaluation` measures the same examples using held-out predictions from the refit. Each fold
  learns its weights and calibration from its training examples. If the current model already
  trained on those examples, its baseline is descriptive.
- The refit can learn from exact source editions, eligible cited research reports and lyrics
  stored with the proposal. A report with a missing or excluded citation contributes no feature.
  Exact source editions and cited reports leave the independent-kind count alone. Lyrics keep
  their existing role as evidence for song identity.
- Use real reviewer decisions to verify at least 95 % precision in the confident band before
  regenerating `src/beatneat/application/evidence_confidence_model.py`, then run `ruff format`
  on the module. The model's name carries a digest of its numbers, so
  `library.evidence_confidence.refresh` works out every stored value again.
- A new evidence kind: add the item kind to `_ITEM_FIELDS` (and `_KIND_OF_ITEM` unless its
  source names a catalogue), a name to `KINDS`, and refit; until the refit its features weigh
  nothing, while it already counts toward the two-kind rule.
- The file's tags at proposal time (`FileFacts`, from the why record's snapshot) are not read
  yet: too few decided proposals carry them.

</details>

<details>
<summary><strong>The accuracy report and the in-app refit</strong></summary>

- `application/accuracy_truth.py` holds what the report, the refit and
  `scripts/accuracy_eval.py` share: `matches` and its helpers, `decided_proposals` (the lead of
  each research run and each person's latest decision about it; `since` reads one window and
  only its tracks' runs), `judged`, `evidence_examples` and `fit_evidence` (with progress and stop
  hooks and a baseline model). It reads through a `Rows` connection: `sqlite3` in the script,
  `SessionRows` over a SQLAlchemy session in the app.
- `application/accuracy_report.py`: `build_report` counts the window's decisions by confident
  band (the stored `EvidenceConfidence` at the current threshold, or one worked out by the active
  model through `evidence_confidence_refresh.facts_of_candidates`), by field (`FIELD_CONFIDENCE`
  maps title and artist to the song) and by evidence kind. Each share has a Wilson interval
  (`wilson_interval`) and a status (`status_of`; `MINIMUM_SAMPLE` = 30). `falls_behind` applies
  `accuracy_report_refit_rule` against the threshold's target. `decide_monthly` is the
  `ManifestCheckMonitor` slot (`accuracy_report_day` at `accuracy_report_time`, the 1st at
  04:00 by default; a missed month after `START_DELAY`; a new install's month is its
  baseline).
- `application/evidence_confidence_refit.py`: `preview` fits with `fit_evidence` on
  `decided_rows` (`MINIMUM_EXAMPLES` = 500, five folds), measures the active model on the same
  examples (`model_measures`) and stores the waiting preview; `execute` and `undo` switch the
  `evidence_confidence_models` row marked active. `active_model(session)` is what research
  (`review_repository.replace_candidates`), the refresh and the report use: the active row's
  model, cached by id and name, else the shipped `default_model()`.
- **Continue** (0.8.59). Both run with the run framework's `checkpoint` hooks
  (`automation/runs.py`): `save_checkpoint` after each finished step, `checkpoint` handed back
  on Continue. The position lives in the run's own result under `CHECKPOINT_KEY` (written by the
  flusher while it runs, kept with a paused result, left in an interrupted run's row for its
  successor); `public_result` hides it from every document. The report saves its `_Tallies`, the
  window's end and the last decision key after each `CHUNK`; `continuation_of` checks it and
  `_measure` goes on after that key. The preview saves each fit (`fit_key`: weights and
  calibration) through `fit_evidence(on_fit=)`, and `fitted=` reuses them when
  `examples_digest` is unchanged. Both read the decisions up to the stored `decision_bound`
  (the start, or a newer stored decision), so a Continue reads the same ones.
- `db/accuracy_report_repository.py` reads and writes both tables (migration 0122).
  `automation/accuracy_report_operations.py` holds the operations, the writer rule
  (`derived_writes_allowed`) and the API server's monitor (`accuracy_report_monitor`).
- The desktop: `ui/accuracy_report_panel.py` (Analytics > Accuracy), `ui/refit_dialog.py`, the
  check-up's `REFIT_FINDING` card (`ui/tools_checkup.py`) and `ui/accuracy_controller.py`, whose
  runs and calls (`ui/operation_run_job.py`) go to the automation server when the window cannot
  write.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Identification and the MusicBrainz mirror](identification.md) · Next: [Review, reviewer decisions and History](review-and-history.md)
