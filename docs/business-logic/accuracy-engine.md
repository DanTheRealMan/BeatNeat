# The accuracy engine and accuracy evidence

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Ranking safeguards: flagged releases and other acts' recordings](ranking-safeguards.md) · Next: [Non-music content](non-music-content.md)

After research ranks a track's proposals, two more passes check the leader. The accuracy engine
looks at the song's recordings research did not open; the accuracy evidence adds Discogs release
proof and a credit model for files credited to the song's composer. Each choice is a setting in
Settings > Albums and releases, below the release-rule rows, and a value other than its default adds a segment
to the research stamp. See [The accuracy engine](../album-choice-rules/the-accuracy-engine.md#the-accuracy-engine) and
[Accuracy evidence](../album-choice-rules/accuracy-evidence.md#accuracy-evidence-discogs-proof-and-the-credit-model).

<a id="accuracy-engine-0779"></a>

## The accuracy engine

The engine reads the song's recordings research did not open (the file's fingerprint's recordings
and the search's matching hits; cached ones are free, at most four are requested), keeps those of
the file's own version, and ranks their releases with the same album-choice rules (resolver
`31-accuracy-engine`).

- It runs before the credit model and the Discogs proof, and not for a file whose performer the
  credit model chose (its artist tag names the song's composer and the fingerprint names one other
  performer).
- Under `album_choice_version_identity` = `own_recording`, a Discogs release 5 or more years before
  the fingerprint's own recording was first released (on an album or single of its own) proves
  nothing.

| Rule | Default | Setting |
|---|---|---|
| The earliest release that qualifies under the album-choice rules across the file's version leads when research's first proposal is later or missing | The earliest qualifying release, for Review | [`album_choice_earliest_release`](settings/albums.md#setting-album-choice-earliest-release), [`album_choice_earliest_release_lookups`](settings/albums.md#setting-album-choice-earliest-release-lookups) (4), [`album_choice_earliest_release_lead`](settings/albums.md#setting-album-choice-earliest-release-lead) |
| A proposal carrying a release flag (postdating, much later, catalog-only, bonus, hits collection, remake ...) | Never leads while a cleaner release is known | [`album_choice_negative_marker_routing`](settings/albums.md#setting-album-choice-negative-marker-routing) |
| A live, remix, re-recorded or other-length version | Ranks below the file's own recording (fingerprint and length), for Review | [`album_choice_version_identity`](settings/identification.md#setting-album-choice-version-identity), [`album_choice_version_tolerance_seconds`](settings/identification.md#setting-album-choice-version-tolerance-seconds) (12 s) |
| A file name naming another song or act than the tags and the fingerprint | The fingerprint and tags decide, for Review | [`album_choice_fingerprint_identity`](settings/identification.md#setting-album-choice-fingerprint-identity) |

Under the default `album_choice_earliest_release_lead` = `review`, Full Auto never approves a
proposal the engine moved up or that took over the file name (`accuracy_engine_review`). A
reviewer's approval is written as it stands.

## Compilations never lead the accuracy engine

When research has no proposal of the file's own recording, the accuracy engine leads with that
recording's earliest release, and that release can be a compilation (one an album-choice rule chose,
a Various Artists compilation, an anniversary set). A hits, budget, reissue or series compilation
(by its title, a numbered series volume or MusicBrainz's Compilation type) therefore never replaces
research's artist album or single, is added only for a file on it, and follows every other release
below an engine leader. Example: a *Greatest Hits 1989* or a numbered *Hits* volume never moves a
track off the artist's studio album. The album-choice rules govern the rest of the order.

<a id="accuracy-evidence-0779"></a>

## Accuracy evidence: Discogs proof and the credit model

Two kinds of evidence follow the engine (resolver `32-discogs-credit-proof`): Discogs release data
proves early releases MusicBrainz lacks, and the credit model moves a composer credited as the
artist into the composer field.

| Rule | Default | Setting |
|---|---|---|
| A pre-1965 single, LP or 78 MusicBrainz lacks, proven by Discogs release data (the master's year and sides, the main release's formats, label and catalog number) | Proposed for Review, research's other proposals below it; MusicBrainz's own release as early only gains the evidence | [`discogs_release_proof`](settings/albums-compilations.md#setting-discogs-release-proof) |
| The latest year a Discogs single or LP proves; a 78 | 1964; a 78 whatever its year | [`discogs_release_proof_last_year`](settings/albums-compilations.md#setting-discogs-release-proof-last-year), [`discogs_release_proof_78s_any_year`](settings/albums-compilations.md#setting-discogs-release-proof-78s-any-year) |
| An LP whose Discogs tracklist lists the song | Its album only within the singles window after the act's proven single; an LP before every single proves nothing | [`discogs_release_proof_albums`](settings/albums-compilations.md#setting-discogs-release-proof-albums) |
| Unofficial releases, reissues, EPs, undated or compilation masters, a side more than 15 s or a tenth from the file's length, a release of the song more than a year before the single | No proof | fixed |
| Full Auto and a release only Discogs proves | Review | [`discogs_release_proof_full_auto`](settings/albums-compilations.md#setting-discogs-release-proof-full-auto) |
| The artist tag names the song's composer (the composer tag, MusicBrainz's work relationships or a classical composer say so) | The performer the fingerprint's recording credits is proposed and the composer moves to the composer field, for Review; a proposal crediting the composer as performer is held | [`credit_model_composer_artist`](settings/names.md#setting-credit-model-composer-artist), [`credit_model_composer_field`](settings/names.md#setting-credit-model-composer-field) |
| A classical recording's artist | Its performer | [`credit_model_classical_artist`](settings/names.md#setting-credit-model-classical-artist) |
| Full Auto and a credit-model proposal | Review | [`credit_model_full_auto`](settings/names.md#setting-credit-model-full-auto) |

The album choice is unchanged: the soundtrack-credit rules
(`album_choice_composer_soundtrack_artist`, `album_choice_several_name_soundtrack_artist`,
`album_choice_film_composer_soundtrack_artist`) decide the album artist of the performer's release,
and `featured_artist_policy` the written credit. Full Auto's reasons
`discogs_release_proof_review_only`, `discogs_release_proof_single_year`,
`discogs_release_proof_identity`, `credit_model_review_only` and
`credit_model_composer_as_performer` leave a track for Review. The promotional-release rule
applies here too: a Discogs "Promo" pressing proves nothing.

<a id="evidence-confidence"></a>
## The evidence confidence

Research's score says how well a recording matches the file; the album and the year never enter
it. The **evidence confidence** (0.8.37) says how likely each part of a proposal is right, from the
independent kinds of evidence behind it (`application/evidence_confidence.py`).

- **Fields.** The song (title and artist), the album and the date. They nest: the album's value is
  at most the song's, the date's at most the album's. The date's value is the whole proposal's.
- **Kinds of evidence.** The audio fingerprint, MusicBrainz, Discogs, a store (Apple), Wikidata,
  the file's length, the file's own tags and name, the sung words, the Live Music Archive, a backup
  copy's tags, the folder's track lengths and your earlier decisions. Two items of one kind count
  once: two stores agreeing is one store (they share label data). Deezer counts as none.
- **Calibrated.** A logistic model per field, then an isotonic map, fitted on reviewers' decisions
  (`scripts/accuracy_eval.py fit-evidence`), so 80 % reads "eight in ten such proposals were right".
- **Confident** means the configured percentage (95% by default) **and** at least two independent
  kinds behind the field, such as a fingerprint plus a catalogue. A field that falls short displays
  at least one percentage point below the threshold. The Why area also gives the uncapped value.

BeatNeat looks up the proposal provider by its exact registered name. An unrecognized source
contributes no evidence kinds and stays in Review for individual approval under either Full Auto
routing setting.

What it changes, under [`research_confidence_routing`](settings/identification.md#setting-research-confidence-routing) = `calibrated`
(the default stays `score`):

- **Review** shows the whole proposal's evidence confidence in the queue and the selected proposal.
  Both follow the configured threshold. The Why area explains each field's value and the kinds
  behind it.
- **Full Auto** writes a field only when it is confident. A proposal whose song is not confident is
  left for Review; one whose song is confident but whose album or date is not writes the song's
  fields and keeps every release field (with `full_auto_moderate_evidence` = `hold_track`, it holds
  the whole track). The reason is `evidence_confidence_below_band`. It only ever holds back a write.
- **Hard tracks** (`research_hard_track_threshold`) are the proposals whose evidence confidence is
  under the threshold.

Candidates stored before 0.8.37 have none: `library.evidence_confidence.refresh` works it out from
their stored evidence (Full Auto and the Why area work it out on the fly meanwhile; Review shows
the score calibrated on decisions).

| Measured on a copy of a 190,000-track library (22,630 decided proposals, cross-validated) | Share | Precision |
|---|---:|---:|
| Confident whole proposals (song, album and date) | 28.4 % | 96.9 % |
| Confident songs | 80.5 % | 99.1 % |
| Confident albums | 34.7 % | 97.4 % |
| Today's score at its best threshold (0.99 or more) | 34.4 % | 90.9 % |
| Full Auto's 15,375 automatic research approvals still fully automatic | 56 % | 98.3 % of those re-decided (all: 95.0 %) |

### The monthly accuracy report and the refit

`library.accuracy_report.run` (`application/accuracy_report.py`) measures the evidence confidence
on the decisions of a window, the last 30 days by default (`accuracy_report_window_days`). It reads
the decisions exactly as `scripts/accuracy_eval.py` does (`application/accuracy_truth.py`).

- **Confident** is the stored value at the current threshold, with the two-kinds rule. A proposal
  stored without a value is worked out by the active model, as the refresh would.
- **Outcomes.** Approved as proposed is right. Other values, another candidate or kept tags are
  right only when they give the proposal's own answer.
- **Error bars.** A 95 % Wilson score interval with each share and its count. Fewer than 30
  decisions is "too few to judge".
- **Falls behind** (`accuracy_report_refit_rule`). By default, when the confident band's upper
  bound is below the target, which is the confidence threshold (`CONFIDENT`, 95 %, by default).
  The report then records a refit suggestion and never refits.

The refit (`application/evidence_confidence_refit.py`) reuses the fit that made the shipped model
(`fit_evidence`) on every decided proposal with a known answer. The saved
`confidence_refit_min_examples` minimum defaults to 500 and can be set as low as 100.

- **Preview** compares the active model on those proposals with the new model held out, per
  field.
- **Apply** needs the preview's confirmation id. It refuses a preview made against another active
  model.
- **Undo** restores the model active before.

Applied models live in `evidence_confidence_models` (migration 0122). Research uses the active one
for new proposals, and `library.evidence_confidence.refresh` brings the stored values to it.

<a id="fingerprint-leads"></a>
## Every fingerprint match reaches the album rules

Research opened at most three of the recordings the file's fingerprint names. With
[`research_fingerprint_leads`](settings/identification.md#setting-research-fingerprint-leads) = `all`
(the default since 0.8.37) it opens every one that agrees with the file (up to 24), so their
releases reach the album-choice rules; text-search hits fill the rest of the usual budget. Each
opened recording passes every identity, length and release gate as before. Measured on 44 hard
tracks with four or more fingerprint matches, both choices gave equally right answers (no fix, no
break): the rules already reach most of those releases through the text search and the
fingerprint album witnesses.

<a id="first-edition-years"></a>
## First-edition years from stores and Discogs masters

With `research_catalog_first_edition_date` set to `review`, Apple or a Discogs master can supply
the opening year for an undated proposal when the album, song and act agree. Review shows it as
an alternative with the lead's values and the suggested year. Full Auto leaves that alternative
for Review. Discogs also requires `discogs_search_enabled` and a configured credential.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Ranking safeguards: flagged releases and other acts' recordings](ranking-safeguards.md) · Next: [Non-music content](non-music-content.md)
