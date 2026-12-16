<a id="deep-research"></a>
# How Deep Research works

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Next: [The original-release policy in brief](the-original-release-policy-in-brief.md)

`application/deep_research_service.py` resolves tracks that ordinary identification left weak or
incomplete. It needs [`online_lookup_enabled`](settings/identification.md#setting-online-lookup-enabled) and
[`musicbrainz_enabled`](settings/identification.md#setting-musicbrainz-enabled), but no AcoustID key. A track fpcalc cannot
decode is researched from its tags, filename and duration alone
([audio fpcalc cannot decode](safety-gates.md#undecodable-audio-fingerprinting)).

```mermaid
flowchart TD
    A["Reuse identical audio<br/>same fingerprint + strong stamped proof"] -->|no reuse| B["Search queries<br/>filename first, then tags<br/>≤ 8 queries × 25 hits"]
    A -->|reuse| Z
    B --> C["Open the best 8 recordings<br/>fingerprint-named → filename agreement → identity → duration → album hint → score"]
    C --> D["Extra leads<br/>≤ 3 fingerprint · ≤ 3 single searches · 1 album-version search"]
    D --> E["Structured catalogs in parallel<br/>Wikidata · Apple · Deezer<br/>≤ 3 album queries × 5 results"]
    E --> F["Verify catalog-only albums<br/>performer-owned · original tracklist ≥ 4 tracks"]
    F --> G["Score and rank<br/>score + album bonus + web bonus − penalties"]
    G --> H["Policy markers<br/>remake · live · remix · edit · bonus track · date"]
    H --> P{"Top proposal proven<br/>without Discogs?*"}
    P -->|yes| Z["Top 8 proposals<br/>positions for the top 3"]
    P -->|no| DG["Discogs master search + tracklists<br/>same album queries; verify, rank and mark again"]
    DG --> Z
    G -.->|nothing survives| L["Last resorts, review-only<br/>catalog-only album (±3 s) · Filename only"]
    classDef step fill:#1f2740,stroke:#7c8cf8,color:#e8ecf4
    classDef done fill:#1e3a34,stroke:#43c79b,color:#e8ecf4
    classDef last fill:#3a2e1c,stroke:#e9a94c,color:#e8ecf4
    class A,B,C,D,E,F,G,H,P,DG step
    class Z done
    class L last
```

\* **When Discogs is asked.** Discogs is asked only when
[`discogs_search_enabled`](settings/identification.md#setting-discogs-search-enabled) and a token at
[`discogs_credential_ref`](settings/identification.md#setting-discogs-credential-ref) resolve (`provider_runtime.py`), and
only when it can still add proof (`_discogs_may_add_proof`).

- **Skipped** when the top proposal carries none of the date, debut, single, edit, remake, live,
  remix, reissue, postdating, retained or catalog-only markers and is either:
  - a MusicBrainz release of the artist's album with *independent structured catalog evidence*
    and both the *exact original-era catalog album track* and *version* markers (Apple lists the
    song on that album, in its original year, at the file's length), or
  - proven by the Wikidata + Apple *independent studio album proof*.

  The top proposal is research rank 1 and the proposal the Review queue shows first, which it
  orders by confidence plus a release bonus. When Discogs is skipped, a Discogs answer could have
  added no evidence-tier marker; a Discogs master year that disagreed with MusicBrainz and Apple
  could only have held the date for Review.
- **Asked** in every other case, for the same album queries, and research resolves again with its
  answers: no proposal or only a fallback proposal, a failed catalog query, proposals that
  contradict an `Artist - Title` filename, web-only albums, singles, soundtrack or compilation
  debuts and date conflicts. Each album query keeps one lookup job for all catalogs.

**Ranking.** The candidate score with an artist is
`min(0.99, 0.35·title + 0.30·artist + 0.20·duration + 0.15·search score)`; title-only it is
`min(0.95, 0.50·title + 0.30·duration + 0.20·search score)`. Rank = score + album bonus
(0.14 / 0.10 / 0.03) + web bonus (0.20 web-only, 0.18 same group, 0.14 otherwise) − penalties.
Candidates below 0.60 are dropped.

| Limit | Value | Constant | Setting |
|---|---|---|---|
| Per-track budget | 180 s of active research; time queued for a shared provider slot is not charged | `_DEFAULT_DEEP_RESEARCH_BUDGET_SECONDS` | fixed |
| No-progress watchdog | 45 s; a lane queued for a shared provider slot is not stalled, and each granted slot counts as progress | `_DEFAULT_DEEP_RESEARCH_STALL_SECONDS` | fixed |
| Absolute per-track ceiling | 540 s wall clock (three budgets), queueing and outage waits included | `_WALL_CLOCK_CEILING_BUDGETS` | fixed |
| MusicBrainz outage waits | ≤ 3 waits, ≤ 180 s total by default (0 defers at the first outage; one wait at most 150 s or a third of a longer total), not counted against the budget; research stops at the ceiling | `_MAXIMUM_OUTAGE_WAITS`, `_OUTAGE_WAIT_BUDGET_SECONDS` | [`deep_research_outage_wait_seconds`](settings/identification.md#setting-deep-research-outage-wait-seconds) (0–1,800 · 180) |
| Search queries / hits | 8 queries × 25 hits | | fixed |
| Recordings fully opened | 8 (+ 4 reserve) | `maximum_candidates`, `_ADAPTIVE_EXTRA_DOSSIERS` | fixed |
| Early stop | title ≥ 0.94, artist ≥ 0.90, duration ≥ 0.90, search ≥ 0.85, credible album | | fixed |
| Duration conflict without a declared version | score × 0.78 | | fixed |
| Album dated > 1 year after the file's own release | −0.35 rank | `_POSTDATES_SOURCE_RANK_PENALTY` | fixed |
| Catalog-only fallback | length within 3.0 s, or two catalogs | `_CATALOG_FALLBACK_DURATION_SECONDS` | fixed |
| Discogs tracklist corroboration | the chosen album's Discogs album master lists the song within 3.0 s of the file: marker *Discogs master tracklist confirms the song and length v1*, edition *Catalog-only album · Discogs tracklist confirms · Review required*; still review-only | `_discogs_tracklist_corroboration` | fixed |
| Discogs asked | only when the top proposal is not proven without it (see \*) | `_discogs_may_add_proof` | [`discogs_search_enabled`](settings/identification.md#setting-discogs-search-enabled) |
| Filename-only fallback | confidence 0.42 → ≤ 0.72, review-only | | fixed |

**Proof markers.** Every proposal is stamped with these proof markers:
*original-album verification v18*, *corroborating-catalog policy v1*, *performer-priority policy
v1*, *precision-guards policy v1*, *later-album guards policy v1*, *earlier-album guards policy
v1*, *standard-edition bonus policy v1*, *album-before-single policy v1* and *hits-collection
policy v1* (`release_policy.py`). A proposal without the current stamps is researched again where
the missing rule can change it, never relabelled.

**Reused proposals** (`_retained_fingerprint_proposals`). Two kinds of earlier research can supply
a canonical primary-album proposal, summarized as *Deep Research retained canonical primary Album
release context …*, which outranks fresh research of the source:

- a completed earlier run of the exact same source (same size, modified time and fingerprint),
  only when the file's album is blank, a collection title or Various Artists;
- a copy of the audio (same Chromaprint payload and duration, identity agreeing); for a named album
  only when the copy's proposal names that same album and act.

A reused proposal must first pass the original-album policy
([reused proposals](earlier-and-later-albums.md#reused-proposals-and-bonus-discs)). Because a reused copy answers without any
provider request, a copy's proposal must also carry the *later-album guards* and *earlier-album
guards* stamps, the *album-before-single policy* stamp when that guard could change it
(`album_before_single_may_change`), and the *hits-collection policy* stamp when that rule could
(`hits_collection_may_change`). Its bonus-track marker is decided again from the album's editions
when the release positions are read ([bonus tracks](editions.md#bonus-tracks-standard-edition)).

**What research never proposes or rewrites.**

- "Making of", interview, commentary and video tracks are never proposed.
- A MusicBrainz "YYYY-01-01" catalog placeholder is read as the year in Deep Research's proposals.
- A catalog-only album proposal gives way to a MusicBrainz release of the same album.

<a id="failing-track-0729"></a>

## Lookup jobs and a failing track

Every provider request of a run is a **lookup job** named by provider, kind, the fingerprint and a
lookup identity (for a search, the cue's artist and title), shared by every run that asks the same
question. Each research asks afresh: `enqueue_provider_lookup` re-queues the job with a new attempt
whatever its last outcome, which is also how a due retry runs.

| Rule | What happens | Example |
|---|---|---|
| Whole-request identity | An identity of at most 128 characters is kept; a longer one is `sha256:` and the digest of all of it (`provider_lookup_identity`) | Prince of Egypt "Humanity" credits 29 performers: 465 characters in the tags, 483 at MusicBrainz, the same first 128. Cut to 128, two different album-catalog searches would share one job |
| A job another attempt closed | The attempt records its own outcome; the job keeps its terminal outcome (no second count, no new back-off). Without an open attempt a closed job is still refused | Two runs finish the same job: the second records its attempt instead of failing with "Provider lookup job is already terminal." |
| A catalog that cannot be asked | No answer from it, not an invalid response: Apple takes at most 300 characters per field, Wikidata 500 | An over-long "Humanity" query is not closed `failed_terminal` as "A structured catalog returned an invalid original-album response." |
| A track whose research raises | Deep Research or Identification closes its run (open attempts and jobs `failed_terminal`) and shows the source `failed` / `failed_terminal` with the reason; `library.process` lists it in `track_failures` and goes on; `library.identify`, `library.deep_research` and the original-album recheck return a `failed` item | *Deep Research stopped on an unexpected error (ValueError: Provider lookup job is already terminal.); the track was released and the next pass researches it again.* |
| Runs a previous process left running | Startup recovery fails them (`failed_retryable`) with their open attempts; the automation API and MCP servers run it too, after taking the writer lease | Runs a stopped server left `running` are failed at the next start, so their tracks are researched again |
| Research interrupted by shutdown | Not a provider failure: recovery leaves the job due at once (no back-off, no attempt counted), and an attempt whose reason is the interruption (`INTERRUPTED_RESEARCH_SUMMARY`) schedules no back-off, so the next `library.process` researches the track (identification `failed`). A genuine provider failure in the run keeps its back-off | A track a shutdown interrupted is researched by the next pass instead of being reported `blocked_or_failed` at once |

A failed track is researched again on the next pass (identification `failed`). No back-off retry is
queued, because an unexpected error is not a provider outage.

## Deferred research after a provider outage

A Deep Research call can leave rows without a candidate for transient reasons, for example when
MusicBrainz answers HTTP 503 and the shared circuit breaker opens and blocks every lookup behind
it. These rows are completed instead of being left unresolved
([automation](../automation/library.md#research-completion-0794b)).

| What | Behaviour | Setting |
|---|---|---|
| Deferred rows | At the end of the call, its deferred rows are researched once more after the breakers close. Stale fingerprints are computed first; a fingerprint the identity check flagged is researched again only when the fresh one differs. The call reports `completed_after_deferral`, `still_deferred` and `fingerprinted`. | [`deep_research_complete_deferred`](settings/identification.md#setting-deep-research-complete-deferred), [`deep_research_completion_wait_seconds`](settings/identification.md#setting-deep-research-completion-wait-seconds) |
| Rows a saved run left deferred | `library.deep_research.deferred` lists them for a later pass | none |
| MusicBrainz 503 answers | A 503 halves the MusicBrainz rate for 60 s and counts toward the breaker only inside that window | [`musicbrainz_503_backoff`](settings/identification.md#setting-musicbrainz-503-backoff) |
| One track's outage wait | How long one track waits out provider outages before its jobs are deferred (see the limits table above) | [`deep_research_outage_wait_seconds`](settings/identification.md#setting-deep-research-outage-wait-seconds) |
| The breaker | Its failure threshold and its longest cooldown | [`breaker_failure_threshold`](settings/identification.md#setting-breaker-failure-threshold), [`breaker_max_cooldown_seconds`](settings/identification.md#setting-breaker-max-cooldown-seconds) |

## Research stamps, resolver versions and re-research

Every run is stamped with the resolver version (`DEEP_RESEARCH_RESOLVER_VERSION`), which names the
rules it ran, and the scoring policy (`deep-v12-<album>-<credit>-<join>`), which records the
settings it ran under (`original_album_policy`, `featured_artist_policy`,
`featured_artist_join_style`). A rule setting other than its default adds a segment to the stamp;
the defaults leave it unchanged.

- **Settled.** A completed run under today's stamps is *settled*: it is not repeated for being
  ambiguous or unresolved. A run of an earlier resolver still counts as settled where the change
  cannot matter (`settled_deep_research_resolver_versions`). Each resolver version adds a test of
  the saved runs it may change; a run of an older version must pass the test of every later one.
- **Researched once.** A proposal a version can change that is pending in Review, or approved
  automatically and not yet written, is researched once even when its run is not ambiguous.
- **Manual decisions.** A manual decision stays authoritative: no version researches a track a
  reviewer decided.
- **On request.** A rule without a saved-run signal changes a saved proposal only when research or
  identification runs again for another reason; `library.deep_research` re-researches a path on
  request.
- **Full Auto.** Full Auto holds a proposal saved before the release rules that they may change
  (`research_predates_release_rules`, see
  [ranking safeguards](ranking-safeguards.md)).

The current resolver version and each version's exact test are in
[Re-research after a rule change](../album-choice-rules.md#re-research-after-a-rule-change).

<details>
<summary>Resolver versions and the saved runs each researches again</summary>

The identifiers are stored in the database as shown. A run of the previous version stays settled
unless the test applies; "unless a reviewer decided it" holds for every row.

| Resolver version | Stamp, or the rules it added | A saved run is researched again when |
|---|---|---|
| 20 | The decoded length | it compared an unreliable header duration |
| 21 | *later-album guards policy v1* | it has a reused, later-disc or bonus-track proposal saved without the stamp (`later_album_guards_may_change`) |
| 22 | *earlier-album guards policy v1* | a Deep Research proposal saved without the stamp collected the recording's single two or more years later, is dated 1966 or earlier (`PRE_LP_ERA_LAST_ALBUM_YEAR`: an LP of that era may collect much older 78s), or names a two-act release or a Wikipedia-disambiguated title (`earlier_album_guards_may_change`) |
| `23-standard-edition-bonus` | *standard-edition bonus policy v1* | a proposal carries *song is a bonus track on some first-year editions v1* without the stamp (`standard_edition_bonus_may_change`) |
| `24-album-before-single` | *album-before-single policy v1* | a Deep Research album proposal saved without the stamp is dated 1966 or earlier, or carries *the act's earlier album carries the same song v1* or *album is materially later than the song's first release v1*, which such an album may have caused (`album_before_single_may_change`) |
| `25-hits-collection` | *hits-collection policy v1* | a Deep Research album proposal (not a single, soundtrack or compilation original) saved without the stamp, whose saved tracklist has at least six tracks, is dated 1966 or earlier or carries *single later collected on its original album v1* (`hits_collection_may_change`) |
| `26-same-year-albums` | *same-year album policy v1* | its leading Deep Research act album has a part-shaped title, or a year-only date as MusicBrainz gave it (not a catalog's precision reduction) while the run shows another album of the same year or three or more editions of that album (`same_year_albums_may_change`) |
| `27-official-first-release` | *official first-release policy v1* | its leading Deep Research proposal of an album has an original date clearly earlier than its own edition's (`official_first_release_may_change`); a copy's (audio cohort) proposal of that shape waits for the stamp |
| `28-tagged-live-album` | *tagged live-album policy v1* | its leading Deep Research album proposal, neither marked nor confirmed by the fingerprint, names another album of the file's act than the file's own (`tagged_live_album_may_change`); a copy's proposal needs no stamp, because for a named album it is reused only when it is that album |
| `29-album-choice-rules` | The album-choice rules | the album-choice settings can change it |
| `30-release-rules` | The release rules; the defaults add the release-rules mark to the stamp | the release rules can change it |
| `31-accuracy-engine` | The accuracy engine | the engine can change it |
| `32-discogs-credit-proof` | Discogs release proof and the credit model (after the engine) | the evidence can change it |
| `33-owner-rulings` | Edition-only songs, same-day singles and soundtracks, much later albums, bands, classical artists, duets without the primary's album, longer takes, remixes on collections, promotional releases, split soundtracks, repackages | one of these rules can change it |
| `35-owner-rulings-1030` | Best-of debuts, name/tags conflicts, duet credit order, regional and retitled titles, preferred spellings, charity ensembles, Various Artists soundtracks' lead acts, duet partners' albums, album editions after a soundtrack, date sources, unordered singles and soundtracks, concept albums, cover country, same-day duets, solo singles, kept covers, fuller dates, library fingerprints, twin titles | one of these rules can change it |
| `36-owner-rulings-1031` | Approved-copy contradictions, unordered singles and hits collections, later main editions, machine-renamed and instrumental file names, credited names, label showcases, B-sides before soundtracks, albums of two countries, new mixes, Various Artists copies, unordered singles and compilations, debut singles collections, albums before the single, LP years, plain album artists, library fingerprint holds, original-edition track positions, album spellings, release titles, tag-year originals, title songs, soundtracks of edits, studio casts, B-side parents, long versions, classical excerpts | one of these rules can change it |
| `37-owner-rulings-0792` | Near-match mixes, themed collections, split singles, hits bonus discs, soundtrack re-recordings, duration mismatches, later Various Artists compilations | one of these rules can change it |
| `38-owner-rulings-0794` | Demo albums, score cues, BBC sessions, remix albums, radio edits on collections, foreign editions, bonus-disc B-sides, twin decisions | one of these rules can change it |
| `39-owner-rulings-0795` | Editions with another recording, radio edits as their own recording | its lead is an edition a rule named, or a collection the radio-edit collection rule took for a radio edit; the joint-album rule needs no research, a write reads it from the stored release entry |
| `40-owner-rulings-0796` | Length and fingerprint over tags, long versions on an LP, remix-titled closest versions, independent debuts, reissue soundtrack songs, remaster outtakes, original-edition titles, implausible MusicBrainz dates, same-month composer soundtracks | the rules can change its lead; and the saved runs of fingerprinted clips under 30 s, which research can now compare with the longer copy they lie in |

Rules with no resolver: the much-longer-file hold reads the saved Review rows (the identity bound
applies when research runs again); the fingerprint's own recordings and a live album the
fingerprint names have no saved-run signal short of reading the provider cache.

</details>

<a id="repeat-failures"></a>
## Research that keeps failing

A track whose research fails the same way twice (the same unexpected error, or a provider's final
refusal, with the same reason, numbers aside; a passing outage keeps its own retry schedule) in the
same state (the app's version, the file's size, modification time and fingerprint) waits: the automatic
passes leave it until the app version or the file changes
([`research_repeat_failure_backoff`](settings/identification.md#setting-research-repeat-failure-backoff),
default `until_change`). Researching it by hand ignores the wait; a research that ends without
failing forgets the failures.

<a id="tag-match-rerun"></a>
## Fingerprint matches that confirm the tags

An AcoustID match whose recording confirms the file's tags settles the track without Deep
Research, so album-choice rule changes never reached it. With
[`research_tag_match_rerun`](settings/identification.md#setting-research-tag-match-rerun) =
`on_rules_change` (default) such a track is researched once whenever the **album-choice rules
version** changes: the rules' revision in the code (`ALBUM_CHOICE_RULES_REVISION`) or an
album-choice setting. The first version ever recorded counts from the start, so the feature does
not research the whole library at once.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Next: [The original-release policy in brief](the-original-release-policy-in-brief.md)
