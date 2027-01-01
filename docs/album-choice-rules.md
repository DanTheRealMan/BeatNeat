# Album choice rules

This page explains how BeatNeat decides which album, album artist, title and date a track gets,
and lists every rule that refines that choice: what the rule does, the setting that controls it,
its default and what each alternative does. It is written for people who curate a music library
with BeatNeat. The first sections give the policy in order, the topic sections explain each
rule with real examples, and the reference sections at the end (reason codes, re-research, Full
Auto, every rule, precedence and limits) serve sophisticated users and integrators.

> [!NOTE]
> Every rule on this page is a setting with a default. Research applies the rules when it proposes
> an album; Review or Full Auto writes the proposal. A reviewer's own approval (Review,
> `review.approve`, `review.approve_values`, a recorded reviewer decision) is never researched
> again and is written as it stands: no setting on this page changes it.

**See also:** [Documentation index](README.md) · [Business logic](business-logic.md), with its
[Settings reference](business-logic.md#settings-reference) and
[Settings in detail](business-logic.md#settings-in-detail) · [Developer guide](developer-guide.md)

## Contents

1. [Quick start](#quick-start)
2. [The policy in order](#the-policy-in-order)
3. [How the album is chosen](#how-the-album-is-chosen)
4. [Rules by topic](#rules-by-topic)
   - [Identity: which recording the file holds](album-choice-rules/identity.md)
   - [Singles and their later albums](album-choice-rules/singles-and-their-later-albums.md)
   - [Various Artists originals, soundtracks and cast
     albums](album-choice-rules/various-artists-originals.md)
   - [Edits, longer takes, remixes and re-recordings](album-choice-rules/edits-remixes-and-re-recordings.md)
   - [Editions: bonus tracks, special, deluxe, regional and later
     editions](album-choice-rules/editions.md)
   - [Hits collections, compilations and B-sides
     collections](album-choice-rules/hits-and-compilations.md)
   - [Ranking safeguards: flagged releases and other acts'
     recordings](album-choice-rules/ranking-safeguards.md)
   - [Credits: album artist, featured artists, duets, bands and joint
     credits](album-choice-rules/credits.md)
   - [Dates](album-choice-rules/dates.md)
   - [Titles, track numbers and album frames](album-choice-rules/titles-track-numbers-and-album-frames.md)
   - [Covers](album-choice-rules/covers.md)
   - [Non-music content](album-choice-rules/non-music-content.md)
   - [Approved copies, twins and contradictions](album-choice-rules/approved-copies-twins-and-contradictions.md)
   - [MPEG Layer II files](album-choice-rules/mpeg-layer-ii-files.md)
   - [The accuracy engine](album-choice-rules/the-accuracy-engine.md)
   - [Accuracy evidence: Discogs proof and the credit
     model](album-choice-rules/accuracy-evidence.md)
5. [Reason codes](#reason-codes)
6. [Re-research after a rule change](#re-research-after-a-rule-change)
7. [Full Auto and the album choice](#full-auto-and-the-album-choice)
8. [Every rule and its setting](#every-rule-and-its-setting)
9. [Rule precedence](#rule-precedence)
10. [Limits](#limits)

## Quick start

**How BeatNeat picks a track's album.** Research first settles which recording the file holds,
from its audio fingerprint, its length, its tags and its file name. It then looks for that
recording's first release:

1. the act's earliest regular album that carries the recording on its first editions;
2. without one, the song's own single;
3. without either, the soundtrack or multi-artist compilation that first released it, with album
   artist Various Artists, its date and its cover.

The rules on this page refine that order for editions, soundtracks, hits collections, edits,
remixes, duets and many other cases. They then decide the album artist, the artist's spelling, the
album title, the track number and the date. Research proposes the result with its evidence and its
reason codes; Review shows it, and Full Auto writes it only when the evidence is strong and no rule
holds it for a reviewer.

**Where the settings are.**

- **Desktop:** Settings > Tags and names, below the featured-artist rows; the band's preferred spellings
  sit beside the artist-name spelling rows. A few rules sit with their subject: covers in
  Settings > Covers and art, duplicate quality in Settings > Duplicates > Audio quality, MPEG Layer II files in Settings > Audio and formats > Formats and conversion, the windowed
  fingerprint comparison in Settings > Identification and research. Each row's info button explains what the
  rule decides, what every choice does, one real example and how it works with the neighbouring
  rules.
- **Every interface:** `settings.get` and `settings.update` (HTTP `GET`/`PATCH /v1/settings`, MCP
  `settings_get` / `settings_update`, terminal `beatneat automation call settings.update`).
  Settings profiles carry every rule setting.
- **Reference:** each setting has a row in the
  [Settings reference](business-logic.md#settings-reference) and a full explanation in
  [Settings in detail](business-logic.md#settings-in-detail).

To change a rule from the terminal, put the change in a file and check it before you save it:

```json
{"changes": {"album_choice_bonus_disc_b_side": "b_sides_collection"}}
```

```powershell
beatneat automation call settings.conflicts --input-file changes.json
beatneat automation call settings.update --input-file changes.json
```

> [!TIP]
> `settings.conflicts` lists the rule conflicts a change would allow, with the winner each
> [precedence](#rule-precedence) gives. `library.ruling_impact.preview` lists the decided rows of
> every tranche job that depend on a setting (with the value about to be chosen), and builds a
> follow-up tranche document of them. Both name each rule by its name, as Settings shows it, and
> by its setting key.

> [!IMPORTANT]
> A changed rule does not rewrite anything by itself. The next Library processing pass researches
> again the tracks whose research is not settled under the new values
> ([Re-research after a rule change](#re-research-after-a-rule-change)); every write still goes
> through Review, Full Auto or a confirmed operation.

**The decision order.** Each decision has one precedence: an earlier step wins over a later one.

```mermaid
flowchart TD
  A["File: audio fingerprint, length, tags, folder, file name"] --> B["1. Identity: which recording the file holds"]
  B --> C["2. The recording's own first release"]
  C --> D["3. The edition a rule names"]
  D --> E["4. Narrow album rules"]
  E --> F["5. General album rules: artist album, single, Various Artists original"]
  F --> G["Album artist"]
  G --> H["Artist spelling"]
  H --> I["Album title and track number"]
  I --> J["Date"]
  J --> K{"Does a rule hold it for Review?"}
  K -- "yes" --> R["Review: a reviewer decides"]
  K -- "no" --> L["Full Auto may write it when the evidence is strong"]
```

**Terms used on this page.**

| Term | Meaning |
|---|---|
| Proposal | A release research offers for a track: album, album artist, date, track and disc position, cover, with its evidence. Review shows the leading proposal first. |
| Reason code | A marker research adds to a proposal's evidence (its `query_summary`), or an outcome or reason Full Auto records. [Reason codes](#reason-codes) lists them. |
| Moderate marker | A reason code that holds the proposal for Review: it blocks every Full Auto release proof and the catalog route, so the track can only take the identity route (which keeps the file's album) or wait for a reviewer. |
| Informational marker | A reason code that explains a choice; Full Auto's usual gates decide the proposal. |
| Identity hold | A moderate marker that holds the whole track on every Full Auto route, the identity route included, until someone has identified it, usually by listening. |
| Automatic | Full Auto may write the proposal when its evidence is otherwise strong. |
| Review | The proposal waits for a reviewer whatever the evidence. |
| Bound into the Full Auto preview | A setting Full Auto reads when it writes. When it is not the default it becomes part of the preview's confirmation ID, so a changed value needs a new preview. |
| Research stamp | The identifier of the rules research ran under. A rule setting other than its default changes it, so research that is not settled under the new value runs again. |
| Rule name | What Settings calls a rule (*Song only on a foreign edition*), next to its setting key (`album_choice_foreign_edition`). The app, Review's evidence and the API and MCP results (`settings.conflicts`, `library.ruling_impact.preview`, a tranche row's `depends_on`) all name a rule this way. |

## The policy in order

The rules apply in this order. The first five steps list their rules, each with its setting.
[Every rule and its setting](#every-rule-and-its-setting) gives each setting's default and
alternatives, and [Rule precedence](#rule-precedence) orders the rules exactly.

1. **The identity of the recording.** Research first settles which recording the file holds:
   identity holds and fingerprints, the length and fingerprint together over the tags, a file name
   a tagger renamed, "instrumental" in a file name, approved copies on Various Artists sets, a
   stereo copy of a mono-era hit. See [Identity](album-choice-rules/identity.md). The
   rules:
   - *Library copy's fingerprint as identity* (`album_choice_library_fingerprint_identity`)
   - *Length and fingerprint over tags* (`album_choice_length_fingerprint_identity`)
   - *Machine-renamed file name* (`album_choice_machine_renamed_file_name`)
   - *Instrumental in the file name* (`album_choice_instrumental_file_name`)
   - *Approved copy on a VA compilation* (`album_choice_va_library_copy_evidence`)
   - *Classical excerpt on a VA copy* (`album_choice_classical_va_copy`)
   - *Fingerprint names another act*, the fingerprint identity check
     (`identity_fingerprint_conflict`)
   - *Stereo re-recordings* (`stereo_rerecording_signal`)
2. **The recording's own first release.** No rule moves a file onto another recording's release.
   A longer take, a radio edit, a long version, a soundtrack mix and an acoustic or live
   re-recording each take the first release of their own recording. See [Edits, longer takes,
   remixes and re-recordings](album-choice-rules/edits-remixes-and-re-recordings.md). The rules:
   - *Longer take* (`album_choice_longer_take`)
   - *Ruled edition with another recording* (`album_choice_edition_recording`)
   - *Radio edit on a collection* (`album_choice_radio_edit_recording`)
   - *Soundtrack original and its re-recording* (`album_choice_soundtrack_rerecording`)
   - *Closest album version titled a remix* (`album_choice_near_match_remix_title`)
   - *Soundtrack mix close to the album version* (`album_choice_near_match_mix`)
   - *Long version on an LP and a 12-inch* (`album_choice_long_version_lp`)
   - *Long version* (`album_choice_long_version`)
   - *Soundtrack edit of a B-side* (`album_choice_edit_b_side_parent`)
3. **Editions.** Inside the album the album rules chose, a rule may name one edition: a song only
   on a special, deluxe, foreign or later edition takes that edition; a later main edition and an
   outtake on a remaster keep the album's original date; the act's original country's album
   leads. See [Editions](album-choice-rules/editions.md). The
   rules:
   - *Song only on a foreign edition* (`album_choice_foreign_edition_album`)
   - *B-side first on a bonus disc* (`album_choice_bonus_disc_b_side`)
   - *Hits collection's bonus disc* (`album_choice_hits_bonus_disc`)
   - *Outtake on a remaster* (`album_choice_remaster_outtake_date`)
   - *Song only on an edition* (`album_choice_edition_only_release`)
   - *Albums of two countries* (`album_choice_debut_edition_country`)
   - *Song added on a later main edition* (`album_choice_later_main_edition_date`)
4. **The narrow album rules.** A narrower rule wins over the general rule it refines: a single and
   a soundtrack of the same day or month, a single before a hits collection, a remix on a
   collection, an album much later than the single, a radio edit on a collection, a soundtrack
   song an album added only on a reissue, an independent debut. The rules:
   - *Single before a soundtrack of edits* (`album_choice_soundtrack_edit_single`)
   - *Single and VA compilation, unorderable* (`album_choice_unordered_single_compilation`)
   - *Single in a composer soundtrack's month* (`album_choice_same_month_composer_soundtrack`)
   - *Single and soundtrack the same day* (`album_choice_same_day_single_soundtrack`)
   - *B-side before a soundtrack* (`album_choice_b_side_before_soundtrack`)
   - *Soundtrack edit of a B-side* (also in step 2)
   - *Single and hits collection, unorderable* (`album_choice_unordered_single_hits_collection`)
   - *Single before a hits collection* (`album_choice_single_before_hits_collection`)
   - *Remix on a hits collection* (`album_choice_collection_remix`)
   - *Album years after the single* (`album_choice_single_much_later_album`)
   - *Remix album after a remix single* (`album_choice_remix_album`)
   - *Radio edit of a collection's later track* (`album_choice_radio_edit_collection`)
   - *Soundtrack song added on a reissue* (`album_choice_reissue_soundtrack_song`)
   - *Independent debut replaced later* (`album_choice_independent_debut`)
5. **The general album rules.** A single takes the act's later album; a soundtrack or compilation
   original keeps its release until a regular artist album carries the song; a bonus track of some
   editions does not count; the act's EP, hits collection, new recording on a collection, demo
   album or repackage counts or does not. See [Singles](album-choice-rules/singles-and-their-later-albums.md),
   [Various Artists originals](album-choice-rules/various-artists-originals.md) and
   [Hits collections](album-choice-rules/hits-and-compilations.md). The rules:
   - *Single later on an album* (`album_choice_single_later_album`)
   - *Soundtrack or compilation original* (`album_choice_va_original_later_album`)
   - *Bonus-track album* (`album_choice_bonus_track_album`, `album_choice_late_edition_years`)
   - *Album edition after a soundtrack* (`album_choice_va_original_album_edition`)
   - *Single and soundtrack the day cannot order* (`album_choice_unordered_single_soundtrack`)
   - *Act's own demo album* (`album_choice_demo_album`)
   - *New song on a hits collection* (`album_choice_hits_collection_debut`)
   - *Lead single before its soundtrack* (`album_choice_lead_single_before_soundtrack`)
   - *New recording on a collection* (`album_choice_collection_new_recording`)
   - *EP after a single* (`album_choice_ep_later_album`)
   - *EP or budget LP of earlier releases* (`album_choice_repackage_release`)
6. **The album artist.** A reviewer's own value first; then cast and concept albums, which stay
   Various Artists; a title song on a composer's soundtrack; a film soundtrack's composer; the
   release's own credit (a joint album's whole credit, a split single's sides, a soundtrack's lead
   act); last, the plain name without accompaniment. See
   [Credits](album-choice-rules/credits.md).
7. **The artist's spelling.** Your own pick in Artist names; the band's preferred spelling; the
   name in your alphabet (only while that setting is on); the release's billing and the credited
   name; the Plex artist's name; the plain name; last, one act's spelling on the album's other
   copies. An artist with the pair "Тихий Лис = Quiet Fox Collective" and the alphabet name
   "Tikhiy Lis" is written "Quiet Fox Collective", and "Тихий Лис" when that is your own pick.
8. **The album title and track number.** Approved regional twins; a retitled reissue's best-known
   title; the title printed on the decided original edition; then a song title repeated inside one
   album or show is numbered. See [Titles](album-choice-rules/titles-track-numbers-and-album-frames.md).
9. **The date.** The original LP year when only a later CD is catalogued; an uncontradicted
   fuller date; MusicBrainz's date only when it looks plausible (a film premiere dates nothing);
   the date-source order; then a release's own date (a new mix, an outtake, an edition). See
   [Dates](album-choice-rules/dates.md).
10. **The write.** A Various Artists album keeps its compilation frames; an album write aligns the
    original-date frames, the compilation flag and a Various Artists sort; every other frame is
    preserved byte for byte.
11. **Copies, duplicates and covers.** Album rips stay intact; approved copies are one recording
    only by a direct fingerprint match or as a tape rip, and are then rewritten to the decision;
    duplicates are ranked by measured quality, then a remaster, then the location; a tie-in cover
    is offered after the act's other images. See
    [Approved copies](album-choice-rules/approved-copies-twins-and-contradictions.md) and [Covers](album-choice-rules/covers.md).
12. **Non-music content.** A personal recording joins only the private grouping; a clip that is a
    track of a real release keeps it; then unidentified clips, the grouping shape, the credit, the
    date and the genre. See [Non-music content](album-choice-rules/non-music-content.md).

## How the album is chosen

Research, Identification, Full Auto and the write each have a part in the album choice:

1. **Deep Research ranks the releases.** It opens the song's MusicBrainz recordings and ranks their
   releases by the original album policy (`original_album_policy`).
   - An *artist album* is an official release group of type Album without a compilation,
     soundtrack, live, remix or DJ-mix type, credited to the performer and without a collection
     title.
   - A release is kept only when the recording is on its first editions.
   - Without an artist album, the song's titled single is the fallback; without either, the song's
     earliest soundtrack or multi-artist compilation.
2. **Guards after the ranking.** Research marks soundtrack debuts, earlier albums of the song,
   album parts and duet partners' albums, and reads each release's track positions: bonus tracks of
   some editions, much later bonus discs, mislinked tracklists, hits and career collections.
3. **The rules of this page.** Each rule then adjusts, marks or replaces the leading proposal. The
   [accuracy engine](album-choice-rules/the-accuracy-engine.md) checks the leader against the song's other recordings,
   the [accuracy evidence](album-choice-rules/accuracy-evidence.md) adds Discogs
   proof and the performer credit, and the final checks mark identity holds and approved twins.
4. **Identification** (the AcoustID path) ranks with the same release ranking and compilation
   test, without the guards Deep Research adds; its proposals do not apply the soundtrack-credit
   rules or the duet rule. The settings on this page govern Deep Research's proposals.
5. **Full Auto decides what it may write.** A strong route writes the whole release, the
   confident-field route writes what is proven and keeps the rest, and the identity route keeps
   the file's album. The compilation holds keep chart and promo series and unproven singles out of
   automatic writes. See [Full Auto and the album choice](#full-auto-and-the-album-choice).
6. **The album artist at write time.** Apply's manifest and Full Auto's change check share one
   rule: a researched or reviewer-supplied album artist is written as it stands (spelled by the
   credit rules); a kept album keeps its own album artist; otherwise the album artist follows the
   written artist.

**Settings that shape the choice but encode no rule.**

| Choice | Setting (default) | Alternatives |
|---|---|---|
| The earliest artist album or the earliest dated edition | `original_album_policy` (`earliest_album`) | `earliest_release`: the releases that qualify as an album rank by their own edition date first. The legacy value `prefer_user_edition` is treated as `earliest_album`. |
| Compilation albums in automatic writes | `full_auto_hold_compilation_albums` (on) | Off: an automatic route may write or keep a compilation album when the evidence otherwise allows it. |
| A single written as the album | `full_auto_single_album_proof` (on) | Off: a single may be written as the album whenever the automatic evidence allows it. |
| Various Artists originals that differ only in typography | `full_auto_verify_va_originals` (on) | Off: only the exact settle applies, so a Various Artists original that differs only in typography or by a day stays held for Review. |
| Live and remix sources | `full_auto_keep_live_remix_sources` (on) | Off: such tracks stay in Review instead of keeping their current tags. |
| Album-folder consistency | `full_auto_album_folder_min_tracks` (`3`, 2-20) | `2`: two-track folders of one album are settled too. 4-20: only folders with at least that many tracks of the album are settled. |
| Moderate evidence | `full_auto_moderate_evidence` (`apply_confident_fields`) | `hold_track` holds uncertain releases but may correct the song. `skip` leaves a partially verified song untouched and reports why. |

<details>
<summary>Fixed evidence thresholds (not settings)</summary>

These values are evidence readings, tie-breaks and scoring mechanics. A different value changes
error rates rather than a preference, so they are not settings.

| Threshold | Used by | Why it is fixed |
|---|---|---|
| An album 8 or more years after the song's first release is materially later | Earlier-album guards, reused proposals, much later bonus discs, hits detection | An evidence threshold calibrated on reviewed examples (Kay Starr, Stan Kenton, Earth, Wind & Fire) and shared by four detections. |
| An album dated 4 to 12 years before the act's own single is mis-dated | The album-before-single guard | Calibrated on a large MusicBrainz cache. |
| A hits collection: 2 years earlier, 6 tracks, 3 distinct years | Hits-collection detection | A calibrated detection; whether a detected collection counts is `album_choice_hits_collection_album`. |
| The bonus-track verdict: the standard edition and most first-year editions | The bonus-track reading | An evidence reading; what a bonus-track album does is `album_choice_bonus_track_album`. |
| A soundtrack ties a same-date compilation and wins; a year-only Various Artists date sorts after the dated releases of its year | Ordering Various Artists releases | A deterministic tie-break. |
| A Various Artists debut dated more than a year after the file's own release, or later than a catalog album, is not the original | Various Artists originals | Evidence that MusicBrainz lacks the artist album. |
| A proposal more than a year after the file's own tagged release loses 0.35 | Ranking | Ranking mechanics. |
| Release confidence 0.45 for a single-only original and for a Various Artists original | Scoring | Scoring mechanics: below any artist album. |
| A later remake: another recording 10 or more years later | Remake markers | Identity evidence. |
| A date precision no catalog corroborates is reduced to the year | Catalog evidence | Evidence policy: the written date stays what is proven. |
| An AcoustID score of 0.5 makes a recording the file's own; 5 years apart is another performance; a length within 2 s is the same take | The accuracy engine | Evidence thresholds of research. |

</details>

<details>
<summary>Code map (for developers)</summary>

| Part | Where |
|---|---|
| Ranking and the artist-album test | `application/release_policy.py` (`rank_release_contexts`, `is_compilation_context`, `is_chronologically_plausible_original_album`, `AlbumChoicePolicy` and its `research_stamp`) |
| Deep Research's passes, guards, rules and final checks | `application/deep_research_service.py` (`DeepResearchService._ranked_proposals`, the release positions, `_finish`; the resolver version and one `*_may_change` test per version for [re-research](#re-research-after-a-rule-change)) |
| Rules that build proposals from MusicBrainz's release chronology | `application/fifth_set_rulings.py`, `application/ninth_set_rulings.py` |
| Pure rule helpers | `domain/curation_rules.py`, `domain/curation_rules_0791.py`, `domain/curation_rules_0792.py`, `domain/curation_rules_0794.py`, `domain/curation_rules_0796.py` |
| Identification | `application/identification_service.py` |
| The accuracy engine | `application/accuracy_engine.py` |
| Discogs proof and the credit model | `application/discogs_proof.py`, `providers/discogs_release.py`, `application/credit_model.py`, `providers/musicbrainz_works.py` |
| Bands, track credits and countries | `providers/musicbrainz_bands.py`, `providers/musicbrainz_track_credits.py` |
| Approved copies, twins and the identity check | `application/library_copies.py`, `application/twin_decisions.py`, `application/fingerprint_identity_check.py`, `application/written_twin.py` |
| The contradictions audit | `automation/approved_contradiction_operations.py`, `application/contradiction_evidence.py` |
| Credits and spellings at write time | `application/credit_spelling.py`, `application/album_spelling.py`, `application/release_album_credit.py`, `application/release_identity.py`, `domain/artist_names.py`, `domain/spelling_splits.py` |
| Full Auto's routes and holds | `automation/service.py` (`_full_auto_review_selection`, `_full_auto_release_rules_gate`, `_full_auto_evidence_route`, `_decision_album_artist`, `_ALBUM_CHOICE_REVIEW_MARKERS`, `_IDENTITY_HOLD_MARKERS`) |
| Rule conflicts and precedence | `application/rule_conflicts.py` (`RULES`, `PRECEDENCE`) |
| Album frames, repeated titles, fingerprints, lengths | `domain/album_frames.py`, `audio/album_frames.py`, `domain/title_repeats.py`, `domain/chromaprint.py`, `domain/duration.py`, `audio/stereo_signal.py` |
| Covers | `application/artwork_service.py`, `application/representative_artwork.py`, `application/self_titled_cover.py` |
| Non-music content | `domain/content_class.py`, `audio/content_signal.py`, `application/content_classes.py`, `application/content_speech.py` |
| Settings rows | `ui/album_choice_settings.py`, `ui/release_rule_settings.py`, `ui/accuracy_engine_settings.py`, `ui/accuracy_evidence_settings.py`, `ui/curation_rule*_settings.py`, `ui/v079*_settings.py`; explanations in `ui/setting_details/` |

</details>

## Rules by topic

Each topic lists its rules with their setting, default and alternatives, then worked examples, then
how research applies the rules (folded). The tables give each rule's name as Settings shows it; the
prose names a rule by what it does and by its setting key.

- [Identity: which recording the file holds](album-choice-rules/identity.md)
- [Singles and their later albums](album-choice-rules/singles-and-their-later-albums.md)
- [Various Artists originals, soundtracks and cast albums](album-choice-rules/various-artists-originals.md)
- [Edits, longer takes, remixes and re-recordings](album-choice-rules/edits-remixes-and-re-recordings.md)
- [Editions: bonus tracks, special, deluxe, regional and later editions](album-choice-rules/editions.md)
- [Hits collections, compilations and B-sides collections](album-choice-rules/hits-and-compilations.md)
- [Ranking safeguards: flagged releases and other acts' recordings](album-choice-rules/ranking-safeguards.md)
- [Credits: album artist, featured artists, duets, bands and joint credits](album-choice-rules/credits.md)
- [Dates](album-choice-rules/dates.md)
- [Titles, track numbers and album frames](album-choice-rules/titles-track-numbers-and-album-frames.md)
- [Covers](album-choice-rules/covers.md)
- [Non-music content](album-choice-rules/non-music-content.md)
- [Approved copies, twins and contradictions](album-choice-rules/approved-copies-twins-and-contradictions.md)
- [MPEG Layer II files](album-choice-rules/mpeg-layer-ii-files.md)
- [The accuracy engine](album-choice-rules/the-accuracy-engine.md)
- [Accuracy evidence: Discogs proof and the credit model](album-choice-rules/accuracy-evidence.md)

<a id="reason-codes"></a>
<a id="reason-codes-of-0777"></a>
<a id="reason-codes-of-0779"></a>
<a id="reason-codes-of-0779-part-a"></a>
<a id="reason-codes-of-0784"></a>
<a id="reason-codes-of-0790"></a>
<a id="reason-codes-of-0791"></a>
<a id="reason-codes-of-0792"></a>

## Reason codes

Research adds markers to a proposal's evidence (`query_summary`); Review shows them, and Full Auto
reads them. Full Auto records outcome and reason codes for what it holds. The marker strings are
stored identifiers and keep their exact wording.

A few markers were stored with an internal reference to their rule. Review, the API and this
table show those in plain words, in quotes, with the rule's name in its place. The effects:

- **Holds for Review**: a moderate marker. It blocks every Full Auto release proof and the catalog
  route; the track can only take the identity route, which keeps the file's album, or wait for a
  reviewer.
- **Identity hold**: Full Auto holds the whole track on every route, the identity route included.
- **Informational**: the marker explains a choice; Full Auto's usual gates decide. "On a Various
  Artists original, itself Review" means the proposal waits for Review because it is such an
  original, not because of the marker.
- **Capability stamp**: research ran with these rules.

| Code | Meaning | Effect |
|---|---|---|
| `album-choice policy v1` | Research ran the album-choice rules (resolver `29-album-choice-rules` or later). | Capability stamp |
| `release-rules policy v1` | Research ran the release rules and ranking safeguards (resolver `30-release-rules` or later). | Capability stamp |
| `accuracy-engine policy v1` | Research ran the accuracy engine (resolver `31-accuracy-engine` or later). | Capability stamp |
| "the file's length and fingerprint name the song; they win over its tags, folder and file name (rule: Length and fingerprint over tags)" | Length and fingerprint over tags (`album_choice_length_fingerprint_identity`) | Informational |
| `file name repeats a fingerprint match of another song; the tags and folder name the song v1` | Machine-renamed file name (`album_choice_machine_renamed_file_name`) | Identity hold |
| `file name names an instrumental or a cappella version the tags do not; hold for a listen v1` | Instrumental in the file name (`album_choice_instrumental_file_name`) | Identity hold |
| `the file's length chose between the acts its name and tags give v1` | File name and tags name two acts (`album_choice_name_tag_artist_conflict`) | Informational |
| `the file name and the tags name different acts; Review decides v1` | File name and tags name two acts, undecided or under `review` | Holds for Review |
| `the file's fingerprint matches an approved library copy of this act v1` | Library copy's fingerprint as identity (`album_choice_library_fingerprint_identity`) | Informational; Full Auto counts it as the fingerprint's confirmation |
| `identity_conflict_fingerprint: the AcoustID top match names another act's recording than the tags; hold for a listen v1` | Fingerprint names another act (`identity_fingerprint_conflict`) | Identity hold |
| `identity_risk_fingerprint: no MusicBrainz recording for the AcoustID match and the fingerprint is far from every library copy of the song; hold for a listen v1` | Fingerprint names another act (`identity_fingerprint_conflict`) | Identity hold |
| `unfingerprintable: fpcalc could not read the file; researched from its tags alone, Review confirms v1` | Fingerprint names another act (`identity_fingerprint_conflict`) | Identity hold |
| `the stored fingerprint disagrees with the AcoustID match; a fresh fingerprint is needed` | Fingerprint names another act, in the run summary | The completion pass fingerprints the file again |
| `embedded tagger identity conflicts with the file and folder names v1` | `research_embedded_identity_conflict` | Holds for Review |
| `identity and album settled by an approved library copy's matching fingerprint v1` | `album_choice_library_fingerprint_holds`, with the mark of Library copy's fingerprint as identity | Informational |
| `approved library copies with the file's fingerprint disagree; Review decides v1` | `album_choice_library_fingerprint_holds` | Identity hold |
| `approved library copy's values proposed without research's corroboration; Review confirms v1` | `album_choice_library_fingerprint_holds`, without a proposal | Holds for Review |
| `a stereo copy of a song first released before stereo: a re-recording; Review decides v1` | `stereo_rerecording_signal` | Identity hold under `hold`; informational under `report` |
| `duration_mismatch: the decoded audio runs far longer than the file header; damaged or concatenated, hold for a listen v1` | `duration_mismatch_hold` | Identity hold |
| `identity from the fingerprint and tags over a conflicting file name v1` | `album_choice_fingerprint_identity` (accuracy engine) | Holds for Review |
| `single collected on a much later album v1` | The singles rule: an album more than `album_choice_much_later_album_years` after the single | Routing marker; under `later_album` it holds for Review unless a catalog proves the tracklist; under `keep_single` Full Auto never writes it |
| `single kept: the act's album carrying the recording came much later v1` | Album years after the single (`album_choice_single_much_later_album`) | Informational |
| `the act's later EP counts as the single's album v1` | EP after a single (`album_choice_ep_later_album`) | Informational |
| `EP or budget LP that repackages earlier releases counts as a compilation v1` | EP or budget LP of earlier releases (`album_choice_repackage_release`) | Informational |
| `single titled like the act's album, tagged as the single v1` | Single named like an album (`album_choice_single_title_clash`) | Informational |
| `original release is a soundtrack or compilation v1` | Soundtrack or compilation original: no later artist album | Holds for Review |
| `song debuted on a soundtrack before this artist album v1` | Soundtrack or compilation original: a later artist album | Holds for Review |
| `original soundtrack or compilation kept over a later artist album v1` | `album_choice_va_original_later_album` = `keep_va_original` | Informational (on a Various Artists original, itself Review) |
| `the act's album edition that added the song after its soundtrack debut v1` | Album edition after a soundtrack (`album_choice_va_original_album_edition`) | Informational, beside the soundtrack-debut mark |
| "the act's album added the soundtrack song only on a later reissue; the soundtrack stays (rule: Soundtrack song added on a reissue)" | Soundtrack song added on a reissue (`album_choice_reissue_soundtrack_song`) | Informational |
| `song is another side of the act's single, released before the soundtrack v1` | B-side before a soundtrack (`album_choice_b_side_before_soundtrack`) | Holds for Review |
| `the act's single came out before the soundtrack v1` | Lead single before its soundtrack (`album_choice_lead_single_before_soundtrack`) | Informational |
| `the single and the soundtrack cannot be ordered by date v1` | Lead single before its soundtrack, Single and soundtrack the same day, Single and soundtrack the day cannot order: a tie the dates cannot settle | Holds for Review |
| `the act's single and the soundtrack came out the same day v1` | Single and soundtrack the same day (`album_choice_same_day_single_soundtrack`) | Informational |
| `the soundtrack and the act's single came out the same day; the soundtrack counts first v1` | Single and soundtrack the same day under `soundtrack` | Informational (on a soundtrack original, itself Review) |
| `the single and the soundtrack cannot be ordered by the day; the soundtrack counts first v1` | Single and soundtrack the day cannot order (`album_choice_unordered_single_soundtrack`) | Informational (on a soundtrack original, itself Review) |
| "the act's single came out the same month as its composer-credited soundtrack; the single leads (rule: Single in a composer soundtrack's month)" | Single in a composer soundtrack's month (`album_choice_same_month_composer_soundtrack`) | Informational |
| `the soundtrack carried only edits; the full version takes the single before it v1` | Single before a soundtrack of edits (`album_choice_soundtrack_edit_single`) | Informational |
| `the single and a Various Artists compilation cannot be ordered by date; the single counts first v1` | Single and VA compilation, unorderable (`album_choice_unordered_single_compilation`) | Informational |
| `the single and a Various Artists compilation cannot be ordered by date; Review decides v1` | Single and VA compilation, unorderable under `review` | Holds for Review |
| `soundtrack credited to the artist counts as the artist's album v1` | Soundtrack credited to the artist (`album_choice_artist_soundtrack`) | Informational |
| `a much later score album does not replace the original soundtrack v1` | Archival score album (`album_choice_archival_score`) | Informational (on a Various Artists original, itself Review) |
| `film soundtrack credited to one composer v1` | Film soundtrack by one composer (`album_choice_film_composer_soundtrack_artist`) | Informational (on a Various Artists original, itself Review) |
| `soundtrack may be a film's or a stage show's v1` | Film soundtrack by one composer: the evidence cannot tell a film from a stage show | Holds for Review |
| `stage cast album credited to its composer v1` | Soundtrack credited to composers, Film soundtrack by one composer: a stage show | Informational |
| `soundtrack credit may name one act or several v1` | Soundtrack credited to several names: the credit names are unknown | Holds for Review |
| `studio cast album; album artist Various Artists v1` | Studio-cast album (`album_choice_studio_cast_album`) | Informational |
| `concept album credited to its writers, kept like a cast album v1` | Concept albums (`album_choice_concept_album`) | Informational (on a Various Artists original, itself Review) |
| `title song by another performer on a soundtrack credited to its composer; album artist Various Artists v1` | Title song on a composer's soundtrack (`album_choice_title_song_soundtrack`) | Informational |
| `soundtrack split between a singer's songs and a composer's score v1` | Soundtrack of a singer and a composer (`album_choice_split_soundtrack`) | Informational (on a soundtrack original, itself Review) |
| `soundtrack credited to the artist and to Various Artists counts as the artist's album v1` | Soundtrack credited to an artist and Various Artists (`album_choice_mixed_credit_soundtrack`) | Holds for Review |
| `soundtrack credited to Various Artists counts as its lead act's album v1` | Various Artists soundtrack's lead act (`album_choice_va_soundtrack_lead_act`) | Holds for Review |
| `score cue first on a Various Artists song soundtrack; the composer's later score album does not replace it v1` | Score cue on a song soundtrack (`album_choice_score_cue_soundtrack`) | Informational |
| `archival BBC recording; the act's BBC Sessions album within a year of the soundtrack leads v1` | BBC recording first on a soundtrack (`album_choice_bbc_session_soundtrack`) | Informational |
| `archival BBC recording; the act's BBC album came more than a year after the soundtrack, which stays v1` | BBC recording first on a soundtrack (`album_choice_bbc_session_soundtrack`) | Informational |
| `edit not released in the album's era` | An edit whose album came out in another era; also `album_choice_longer_take` = `song_album` | Routing marker |
| `a longer take of the song takes its own first release v1` | Longer take (`album_choice_longer_take`) | Informational |
| "the edition a rule names carries another recording; the file recording's own first release leads (rule: Ruled edition with another recording)" | Ruled edition with another recording (`album_choice_edition_recording`) | Informational |
| `radio edit of a track the act's collection added in a later edition; the collection leads v1` | Radio edit of a collection's later track (`album_choice_radio_edit_collection`) | Informational |
| `an edit whose full take was first released as a B-side takes that single v1` | Soundtrack edit of a B-side (`album_choice_edit_b_side_parent`) | Holds for Review |
| `long version takes the release it first appeared on v1` | Long version (`album_choice_long_version`) | Holds for Review |
| "long version on the act's same-year LP and a 12-inch single from it; the LP leads (rule: Long version on an LP and a 12-inch)" | Long version on an LP and a 12-inch (`album_choice_long_version_lp`) | Informational |
| `soundtrack mix close to the album version; takes the album it is closest to v1` | Soundtrack mix close to the album version (`album_choice_near_match_mix`) | Informational |
| `soundtrack mix close to the album version; the album or its own release for Review v1` | Soundtrack mix close to the album version: only a copy names the album, or under `review` | Holds for Review |
| "the album titles the closest version a remix; it still takes the soundtrack mix (rule: Closest album version titled a remix)" | Closest album version titled a remix (`album_choice_near_match_remix_title`) | Informational |
| `remix first released on a single; the act's later remix album counts as the later album v1` | Remix album after a remix single (`album_choice_remix_album`) | Informational |
| `remix album's mix not confirmed by a library copy's fingerprint; Review confirms it v1` | Remix album after a remix single: no library copy confirms the mix | Holds for Review |
| `a re-release single introduced this mix; dated by that re-release v1` | Re-release with a new mix (`album_choice_new_mix_rerelease`) | Informational |
| `soundtrack original stays on the soundtrack, not its later re-recording's album v1` | Soundtrack original and its re-recording (`album_choice_soundtrack_rerecording`) | Informational |
| `acoustic or live re-recording takes its own album, not the soundtrack original v1` | Soundtrack original and its re-recording (`album_choice_soundtrack_rerecording`) | Informational |
| `soundtrack original or its acoustic or live re-recording; fingerprint and length cannot tell them apart v1` | Soundtrack original and its re-recording: undecided, or under `review` | Holds for Review |
| `the original the tag year or chart folder dates ranked ahead of a re-recording or later release v1` | `album_choice_tag_year_original` | Informational |
| `song is a bonus track on some first-year editions v1` | Bonus-track album under `review`: the bonus-track album stays first | Holds for Review |
| `the act's album carries the song only as a bonus track v1` | Bonus-track album (`album_choice_bonus_track_album`) | Informational (on a Various Artists original, itself Review) |
| `the song's only original release is the edition or collection that added it v1` | Song only on an edition (`album_choice_edition_only_release`); replaces the bonus-track mark | Holds for Review |
| `song added on a later main edition of the album; the album's original date is kept v1` | Song added on a later main edition (`album_choice_later_main_edition_date`) | Informational, beside the edition-only mark |
| `take released only on a hits collection's bonus disc takes that edition and disc v1` | Hits collection's bonus disc (`album_choice_hits_bonus_disc`) | Informational |
| `take released only on a hits collection's bonus disc; the edition for Review v1` | Hits collection's bonus disc under `review` | Holds for Review |
| `B-side first sold on a special edition's bonus disc; that edition leads over the later B-sides collection v1` | B-side first on a bonus disc (`album_choice_bonus_disc_b_side`) | Informational |
| `the act's later album carries the song only on a foreign edition; that edition is its album v1` | Song only on a foreign edition (`album_choice_foreign_edition_album`) | Informational |
| "outtake first released on the album's remaster; the original album's date (rule: Outtake on a remaster)" | Outtake on a remaster (`album_choice_remaster_outtake_date`) | Informational |
| `the album of the act's original country leads its other country's album of that year v1` | Albums of two countries (`album_choice_debut_edition_country`) | Informational |
| `the act's albums of two countries cannot be ordered by date; Review decides v1` | Albums of two countries under `review` | Holds for Review |
| "proposal built from MusicBrainz release chronology for an album-choice rule; Review confirms it" | Act's own demo album, Score cue on a song soundtrack, BBC recording first on a soundtrack, Remix album after a remix single, Radio edit of a collection's later track, Song only on a foreign edition or B-side first on a bonus disc named a release that research did not propose | Holds for Review |
| `brand-new song first released on the act's own hits collection v1` | New song on a hits collection (`album_choice_hits_collection_debut`) | Holds for Review |
| `the act's single came out before its hits collection v1` | Single before a hits collection (`album_choice_single_before_hits_collection`) | Informational |
| `the single and the act's hits collection cannot be ordered by date; the single counts first v1` | Single and hits collection, unorderable (`album_choice_unordered_single_hits_collection`) | Informational |
| `the single and the act's hits collection cannot be ordered by date; Review decides v1` | Single and hits collection, unorderable under `review` | Holds for Review |
| `new recording first released on the act's collection v1` | New recording on a collection (`album_choice_collection_new_recording`) | Holds for Review |
| `remix first released on the act's collection v1` | Remix on a hits collection (`album_choice_collection_remix`) | Informational, beside the new-recording mark |
| `the act's album came out before its single; the album is the song's first release v1` | Album before the single (`album_choice_album_before_single`) | Informational |
| `the act's album came out before its single; Review decides v1` | Album before the single under `review` | Holds for Review |
| `the act's debut LP, titled as a best-of collection, is its album v1` | Debut LP titled as a best-of (`album_choice_debut_best_of_album`) | Holds for Review |
| `the act's debut LP collects its earlier singles and is its album v1` | Debut LP of collected singles (`album_choice_debut_singles_collection`) | Holds for Review |
| `themed album of the act's earlier themes counts as the album v1` | Album of the act's earlier themes (`album_choice_themes_collection`) | Informational |
| `label showcase album credited to a group name counts as the group's album v1` | Label showcase album (`album_choice_showcase_group_album`) | Informational |
| `compilation credited to the artist counts as the artist's album v1` | Compilation credited to an artist (`album_choice_artist_credited_compilation`) | Informational (on a Various Artists original, itself Review) |
| `the act's own demo album counts as its album; no later album replaced it v1` | Act's own demo album (`album_choice_demo_album`) | Informational |
| `the act's demo album was replaced by a later album with the same songs; that album leads v1` | Act's own demo album (`album_choice_demo_album`) | Informational |
| "the act's independent debut counts as the original album over the major-label album that replaced it (rule: Independent debut replaced later)" | Independent debut replaced later (`album_choice_independent_debut`) | Informational |
| "the major-label album that replaced the act's independent debut leads (rule: Independent debut replaced later)" | Independent debut replaced later under `major_label_album` | Informational |
| `a later hits, budget or reissue compilation is no album an agreement settles v1` | The later-hits-compilation guard (no setting) | Holds for Review |
| `leads because a flagged release ranked below it v1` | `album_choice_flagged_release_rank` | Holds for Review |
| `the song's only albums are later collections, remakes or bonus editions v1` | `album_choice_flagged_release_rank`: a single against a severely flagged later album | Holds for Review |
| `another act's recording of the song, not named by the file or its fingerprint v1` | `album_choice_other_act_recording` | Holds for Review |
| `another song, not named by the file or its fingerprint v1` | `album_choice_other_act_recording` | Holds a title conflict for Review |
| `a MusicBrainz release of the catalog-only album leads v1` | Catalog-only leads (no setting) | Informational |
| `earliest qualifying release across the song's matching recordings v1` | `album_choice_earliest_release`, with `album_choice_earliest_release_lead` = `review` | Holds for Review |
| `moved up as the song's earliest qualifying release v1` | The same, with `album_choice_earliest_release_lead` = `normal_gates` | Informational |
| `flagged proposal routed below the earliest clean release v1` | `album_choice_negative_marker_routing` | Holds for Review |
| `proposal is another version than the file's own recording v1` | `album_choice_version_identity`, on the demoted proposal | Holds for Review |
| `original single proven by Discogs release data v1` | `discogs_release_proof` | Informational, with the Review-only marker |
| `original album proven by a Discogs tracklist v1` | `discogs_release_proof`, with the singles rule | Informational |
| `Discogs-only release proposal; Review confirms it v1` | `discogs_release_proof_full_auto` = `review_only`, or an incomplete proof | Holds for Review |
| `several Discogs singles of the song in its first year v1` | `discogs_release_proof` | Holds for Review |
| `a Discogs album master may carry the song later v1` | `discogs_release_proof`: an LP master whose tracklist was not read | Holds for Review |
| `Discogs release data corroborate this release v1` | `discogs_release_proof` = `corroborate_only`, or MusicBrainz has the release as early | Informational |
| `Discogs release data complete: format, label, date, side, length v1` | `discogs_release_proof_full_auto` = `automatic` only | Informational |
| `a promotional release does not count as the first release v1` | Promotional releases (`album_choice_promo_release`) | Informational |
| `artist tag names the composer; the fingerprint's recording names the performer v1` | `credit_model_composer_artist` | Holds for Review while `credit_model_full_auto` is `review_only` |
| `classical recording credited by the classical-artist convention v1` | Classical artist (`credit_model_classical_artist`) | Informational |
| `proposal credits the song's composer as its performer v1` | `credit_model_composer_artist` | Holds for Review |
| `singer's band recording lead` | Band's release, singer in the file (`album_choice_band_credit`): a research cue | Lead source |
| `released by the singer's band; the band's release is the album v1` | Band's release, singer in the file (`album_choice_band_credit`) | Holds for Review |
| `solo single of a member of the band in the tags; credited to the soloist v1` | Solo single tagged as the band (`album_choice_solo_single_band_tag`) | Holds for Review |
| `credited under the name the release uses, not the performer's own name v1` | Credited name or performer (`album_choice_credited_name`) | Informational |
| `credited to the performer's own name, not the name the release uses v1` | Credited name or performer under `performer` | Informational |
| `album of the duet's other singer, not the credited primary artist v1` | Duet (`album_choice_duet_album`) | Holds for Review |
| `the duet's primary artist has no album carrying it; the other singer's album v1` | Duet without the primary artist's album (`album_choice_duet_without_primary_album`) | Informational |
| `the duet's primary artist has no album carrying it; Review decides v1` | Duet without the primary artist's album under `review`, and under `duet_single` without a single | Holds for Review |
| `no earlier credited artist has an album carrying it; the next credited artist's album v1` | Credited artists' albums (`album_choice_duet_credited_artist_album`) | Informational |
| `the duet's albums came out the same day; the album of the artist its single credits first v1` | Duet on both albums the same day (`album_choice_same_day_duet_albums`) | Informational |
| `the duet's albums came out the same day; Review decides v1` | Duet on both albums the same day under `review` | Holds for Review |
| `credit written in the release's order of the artists v1` | Duet credit order (`album_choice_duet_credit_order`) | Informational |
| `credit written in the file's order of the artists v1` | Duet credit order under `tag_order` | Informational |
| `charity ensemble recording keeps album artist Various Artists v1` | Charity ensembles (`album_choice_charity_ensemble`) | Informational |
| `album artist from the release's own credit; the track's joint credit stays the track artist v1` | `album_artist_joint_track_credit` | Informational |
| "joint album: the album artist is the release's joint credit, kept whole (rule: Joint album's album artist)" | Joint album's album artist (`album_artist_joint_album`) | Informational |
| "single split between two acts; album artist by the rule Single split between two acts" | Single split between two acts (`album_artist_split_single`) | Informational |
| `release date from the first source of the date-source order v1` | Release date sources (`album_choice_date_source_order`) | Informational |
| `fuller release date from a source no other source contradicts v1` | Fuller date no source contradicts (`album_choice_uncontradicted_precise_date`) | Informational |
| "MusicBrainz's date looks wrong; the best reasonable date of the other evidence (rule: MusicBrainz date that looks wrong)" | MusicBrainz date that looks wrong (`album_choice_implausible_musicbrainz_date`) | Informational |
| `only a later CD reissue is catalogued; the original LP year is kept v1` | Only a later CD catalogued (`album_choice_reissue_only_catalog_date`) | Informational |
| `a fingerprint twin's decision of the same release gives the precise release date v1` | `album_choice_twin_precise_date` | Informational |
| `album title kept: written under another region's title v1` | Another region's title (`album_choice_regional_title`) | Informational |
| `album titled as it is generally known and issued v1` | Retitled reissue (`album_choice_retitled_reissue`) | Informational |
| `album titled as its original edition v1` | Retitled reissue under `original_title` | Informational |
| `album titled as the library twin of the same song is written v1` | Library twin's album title (`album_choice_regional_twin_title`) | Informational |
| "album title as printed on the decided original edition (rule: Album title from the original edition)" | Album title from the original edition (`album_title_original_edition`) | Informational |
| `track position from the original edition's tracklist v1` | `album_choice_track_position_edition` | Informational |
| `track_position_ambiguous: the original editions number the song differently; no track number v1` | `album_choice_track_position_ambiguous` | Informational |
| `an approved library copy on a Various Artists compilation proves no original; reopen it v1` | Approved copy on a VA compilation (`album_choice_va_library_copy_evidence`) | Informational |
| `classical excerpt kept only by an approved copy on a Various Artists set; hold until the original recording is matched v1` | Classical excerpt on a VA copy (`album_choice_classical_va_copy`) | Identity hold |
| `the decision of approved fingerprint twins leads: no compilation decides, the first artist album wins v1` | `album_choice_twin_decision_lead` | Informational |
| `the decision of approved fingerprint twins is offered beside research's own lead; Review decides v1` | `album_choice_twin_decision_lead` | Holds for Review |
| `twin_conflict: approved fingerprint twins disagree or sit on a compilation; Review decides v1` | `album_choice_twin_decision_lead` | Holds for Review |
| `two rules disagreed; the precedence decided (rule_conflict) v1` | Any precedence conflict, with `rule_conflict` evidence (`rule_conflict_evidence` = `record`) | Informational |
| Full Auto `proposal_without_release` (`missing`: album, date) | `full_auto_proposal_without_release` | Review |
| Full Auto `written_twin_rule_conflict` (`rule_conflicts`) | `written_twin_checks` | Review |
| Full Auto `written_twin_policy_changed` | A byte-identical twin researched under other album-choice settings | Declined |
| Full Auto `research_predates_release_rules` | Stale research the release rules may change | Review (research again) |
| Full Auto `proposal_names_another_act` (`identity_conflict`), `proposal_names_another_version` (`version`) | `full_auto_identity_mismatch` | Review |
| Full Auto `album_artist_variant` (`album_artist`, `current_album_artist`) | `full_auto_album_artist_variant` | Review |
| Full Auto `filename_names_another_act_than_tags` | File name and tags name two acts: a name/tags conflict without the fingerprint's confirmation | Review |
| Full Auto `accuracy_engine_review` (`marker`) | The accuracy engine's moderate markers | Review, every route |
| Full Auto `discogs_release_proof_review_only` | `discogs_release_proof_full_auto` | Review (outcome `manual_release_review`) |
| Full Auto `discogs_release_proof_single_year` | A complete Discogs proof after `full_auto_single_only_automatic_last_year` | Review (outcome `manual_release_review`) |
| Full Auto `discogs_release_proof_identity` | The file's title or act disagrees with the Discogs proof | Review (outcome `manual_release_review`) |
| Full Auto `credit_model_review_only` | `credit_model_full_auto` | Review (outcome `manual_release_review`) |
| Full Auto `credit_model_composer_as_performer` | `credit_model_composer_artist` | Review (outcome `manual_release_review`) |
| Full Auto `instrumental_file_name`, `machine_renamed_file_name`, `library_copies_disagree` | Instrumental in the file name, Machine-renamed file name, the library fingerprint check | Review, every route |
| Full Auto `identity_conflict_fingerprint`, `identity_risk_fingerprint`, `unfingerprintable` | Fingerprint names another act (`identity_fingerprint_conflict`) | Review, every route |
| Full Auto `duration_mismatch` | `duration_mismatch_hold` | Review, every route |
| Full Auto `stereo_rerecording` | `stereo_rerecording_signal` | Review, every route |
| Full Auto `classical_va_copy` | Classical excerpt on a VA copy (`album_choice_classical_va_copy`) | Review, every route |
| Full Auto `library_fingerprint_check` | The library fingerprint check's matches for a held row | Report |
| Full Auto `reviewer_values_not_written` (reason `reviewer_album_artist_not_written`) | A write that would not carry a reviewer's album artist; also `manual_value_convergence` = `record_substitution` (`value_substituted`) | Requires attention |
| Written twin `release_missing`, `compilation_album`, `unproven_various_artists_album`, `release_marker` | `written_twin_checks` | Not carried |
| Written twin `featured_album_artist` | `album_artist_featured_credit` = `primary_artist` | Review |
| Written twin `va_album_track_artist` | A twin with the track artist as album artist on research's Various Artists original | Review |
| Written twin `classical_va_excerpt` | Classical excerpt on a VA copy (`album_choice_classical_va_copy`) | Not carried |
| Written twin `hits_compilation_album` | The later-hits-compilation guard | Not carried |
| Audit `album_rip` | Approved copies in album rips (`approved_copy_album_rips`) | Listed for review |
| Audit `tape_rip_fingerprint`, `tape_rip_length` | Longer tape rips (`approved_longer_copy_no_fingerprint`) | The copy is proposed |
| Audit `longer_copy_unconfirmed` | Longer tape rips under `hold` | Listed without a proposal |
| Audit `regional_twins_kept` | Approved regional twins (`approved_regional_twins`) | Both titles kept |
| Audit `reopen` | Approved copy on a VA compilation (`album_choice_va_library_copy_evidence`) | The copy is listed to reopen |
| Audit `different_recordings`, `recording_unconfirmed` | `approved_contradictions_identity` | No proposal |
| Audit `bonus_edition` | `approved_contradictions_evidence` | A later edition's bonus track is no decision |
| Audit `release_billing_kept` | Act billed shorter than Plex (`artist_name_release_billing`) | The billing stays |
| Artwork `artwork_current_cover_kept`, `small_cover_kept` | Replace a kept row's cover (`reviewed_cover_replace_on`) | The current cover stays |
| Artwork `self_titled_edition`, `year_mismatch` | A reviewed Discogs cover of another edition of a self-titled album | Refused at write time |

## Re-research after a rule change

Two stored identifiers decide which saved research runs again: the research stamp, which records
the settings research ran under, and the resolver version, which records the rules it ran.

- **The research stamp.** Research's scoring stamp has the form `deep-v12-<album>-<credit>-<join>`.
  An album-choice setting other than its default adds one segment, `ac<digest>`
  (`deep-v12-ac<digest>-...`), and the evidence settings fold their own segments into it
  (`dg<digest>` for the Discogs proof, `cm<digest>` for the credit model). With the defaults the
  stamp is unchanged. After a change, Library processing researches every track whose research is
  not settled under the new values. Settings that Full Auto reads at write time are not in the
  stamp; they are [bound into the Full Auto preview](#full-auto-and-the-album-choice) instead. The
  promotional-pressing and repackage rules reach the Discogs proof without changing its own stamp.
- **The resolver version.** Each resolver version names the rules research ran. A new version does
  not research the whole library again: a settled run of the previous version stays settled
  unless the new rules may change it, by the test in the table below.
- **What settled means.** Settledness decides research only for an ambiguous or unresolved result
  and for a run without proposals. A confident proposal waiting in Review, or approved, is not
  researched again by the version alone: `library.deep_research` on its path researches it. Full
  Auto holds the ones it would write that the release rules may change
  (`research_predates_release_rules`).
- **Twins.** Full Auto declines a byte-identical copy whose twin was researched under other
  album-choice settings (`written_twin_policy_changed`). Reused proposals of a byte-identical copy
  are reused as they were and carry their own stamp.

**Resolver versions.** The identifiers are stored in the database exactly as shown. The current
version is `42-identification-fixes`.

| Resolver version | A settled run of the previous version is researched again when |
|---|---|
| `29-album-choice-rules` | its leading proposal is a soundtrack or compilation original, follows a soundtrack or compilation debut, is a bonus track while the run proposes something else, is a titled single without the original-single mark, is an original single while the file's album looks like a hits collection, or is credited to two or more acts while the run proposes another album; or the run has no proposal and the file's album looks like a soundtrack or its album artist is Various Artists. |
| `30-release-rules` | its leading Deep Research proposal, saved without the release-rules stamp, is a soundtrack or compilation original or the act's soundtrack album (Soundtrack credited to composers, Film soundtrack by one composer, Compilation credited to an artist), a single or a hits-collection debut (Single before a hits collection, Single named like an album, EP after a single), carries a release flag while the run proposes something else (flagged releases), or names another act than the file's tags (other acts' recordings); or the run has no proposal and the file's album looks like a soundtrack or its album artist is Various Artists. |
| `31-accuracy-engine` | its leading Deep Research proposal, saved without the engine's stamp, carries a release flag or a routing marker (severity 2 or more; a reduced date alone does not count) or is not a recording the fingerprint names; or the run has no proposal and the file has a fingerprint (the engine reads the fingerprint's recordings and may take the tags' identity over the file name). |
| `32-discogs-credit-proof` | Checked before the accuracy engine's test: the file's artist tag reads as the song's composer (by its tags alone) and no saved proposal was credited by the credit model; or no saved proposal is a release of the song dated by 1964 (or a Discogs proposal) while the run's stored Discogs catalog answers include a master of the file's act dated by then (read only when needed). |
| `33-owner-rulings` | its leading Deep Research proposal is still marked a bonus track of some editions while no other proposal names another album or single (Song only on an edition), carries an unproven edit era or a differing original-album reference length (Longer take), is the act's later EP (EP or budget LP of earlier releases), the act's hits-collection debut or collection (Band's release, singer in the file; Remix on a hits collection), a soundtrack credited to several names (Soundtrack of a singer and a composer), or a duet credit without an album artist of its own (Duet without the primary artist's album); or any of its proposals waits for a same-date single and soundtrack (Single and soundtrack the same day), collected the single much later (Album years after the single) or is a Discogs proof (Promotional releases, EP or budget LP of earlier releases); or the run has no proposal and the file's album looks like a soundtrack or its album artist is Various Artists (Song only on an edition, Longer take). A soundtrack or compilation original is not researched again for the band rule (Band's release, singer in the file) alone. |
| `34-counted-duration` | the source's length was counted from its frames (the header gave an estimate) and differs from that estimate by more than 2 seconds and 2 %. |
| `35-owner-rulings-1030` | any of its proposals waits for an unordered single and soundtrack (Single and soundtrack the day cannot order), carries a catalog date conflict or consensus (Release date sources) or is a duet partner's album (Duet on both albums the same day); its leading Deep Research proposal is a soundtrack or compilation original under Various Artists (Various Artists soundtrack's lead act, Album edition after a soundtrack), the other singer's album of a duet or a credit of three or more acts (Credited artists' albums), a charity ensemble's (Charity ensembles), an album titled as a best-of collection (Debut LP titled as a best-of), or dated only to the year or month that a catalog of the album corroborates (Fuller date no source contradicts); or the file's name and tags name different acts (File name and tags name two acts). |
| `36-owner-rulings-1031` | any of its proposals is titled as an extra track; its leading Deep Research proposal is the act's hits-collection debut (Single and hits collection, unorderable; Album before the single), an edition taken as the song's only release (Song added on a later main edition), a Various Artists original that is a compilation (Single and VA compilation, unorderable), dated "YYYY-01-01", or proposed on an edition more than a year after its original date with a track position; the file's name says instrumental or a cappella while its title does not (Instrumental in the file name); its leading catalog-only album has a MusicBrainz release among the proposals, or its leading re-recording or later reissue has an original of the file's tag year behind it; or its lead is a title song credited to a film composer (Title song on a composer's soundtrack), the file names a long version (Long version), or a classical excerpt's lead is a Various Artists set an approved copy carried (Classical excerpt on a VA copy). |
| `37-owner-rulings-0792` | the file's decoded audio runs far longer than its header; or its leading Deep Research proposal is a bonus-edition track, an edition taken as the song's only release or a new recording on the act's own collection under a collection title (Hits collection's bonus disc), a soundtrack or compilation original beside an acoustic or live album of the act or such an album beside a soundtrack (Soundtrack original and its re-recording), or a Various Artists hits, budget or reissue compilation. |
| `38-owner-rulings-0794` | its leading Deep Research proposal is a demo album (Act's own demo album), a B-sides or rarities collection not credited to Various Artists (B-side first on a bonus disc), a soundtrack credited to the act under a score title (Score cue on a song soundtrack), a Various Artists original kept over a bonus-only artist album (Song only on a foreign edition), a Various Artists soundtrack beside a BBC album (BBC recording first on a soundtrack), the act's single beside a remix album (Remix album after a remix single) or for a radio-edit file (Radio edit of a collection's later track), or positioned from the original edition's tracklist; or library processing finds approved copies the file's fingerprint matches (twin decisions; read only when needed). |
| `39-owner-rulings-0795` | its leading Deep Research proposal is an edition a rule named (Song only on a foreign edition, B-side first on a bonus disc, Hits collection's bonus disc; the edition-recording rule, Ruled edition with another recording) or an act's collection that the radio-edit collection rule (Radio edit of a collection's later track) took for a radio edit (Radio edit on a collection). |
| `40-owner-rulings-0796` | its leading Deep Research proposal followed the tags over a machine-renamed file name or was held by the fingerprint identity check (Length and fingerprint over tags), took a long version's first release (Long version on an LP and a 12-inch) or a soundtrack mix's closest album (Closest album version titled a remix), is an album edition after a soundtrack debut (Soundtrack song added on a reissue), won a date disagreement for MusicBrainz (MusicBrainz date that looks wrong), took a soundtrack over a same-month single or a composer's soundtrack (Single in a composer soundtrack's month), is an edition-only or late-edition release of an outtake (Outtake on a remaster), or carries a look-alike character or another script in its album (Album title from the original edition); or the source is a fingerprinted clip under 30 s (containment matching can compare it with the longer copy it lies in). |
| `41-recording-signals-0797` | its lead took a soundtrack mix's closest album version (Soundtrack mix close to the album version), was first released before 1958 while the file has two channels, or carries a fuller date on a soundtrack. |
| `42-identification-fixes` | its file name carries upload labels such as "(Official Video)", which this version takes off before comparing, or one of its leading proposals is held for its length or era, which a fingerprint-confirmed edit can explain from this version on. |

**Rules a version does not reach by itself.** These change a saved run only through
`library.deep_research` on its path:

- concept albums (`album_choice_concept_album`), the credit order
  (`album_choice_duet_credit_order`), regional and retitled titles (`album_choice_regional_title`,
  `album_choice_retitled_reissue`), a band in the tags (`album_choice_solo_single_band_tag`) and a
  library twin's title (`album_choice_regional_twin_title`); the library-fingerprint rule
  (`album_choice_library_fingerprint_identity`) acts through the name/tags conflict;
- machine-renamed file names (`album_choice_machine_renamed_file_name`), credited names
  (`album_choice_credited_name`), label showcases (`album_choice_showcase_group_album`), the
  original country (`album_choice_debut_edition_country`), new mixes
  (`album_choice_new_mix_rerelease`), Various Artists compilation copies
  (`album_choice_va_library_copy_evidence`), debut singles collections
  (`album_choice_debut_singles_collection`) and LP years
  (`album_choice_reissue_only_catalog_date`), the library fingerprint check
  (`album_choice_library_fingerprint_holds`) and the release's own album title
  (`album_title_source`);
- soundtracks of edits (`album_choice_soundtrack_edit_single`), studio casts
  (`album_choice_studio_cast_album`) and B-side parents (`album_choice_edit_b_side_parent`);
- near-match mixes (`album_choice_near_match_mix`: a library copy's near-match fingerprint), themed
  albums (`album_choice_themes_collection`: the hits-collection runs, whose fingerprint test a saved
  run cannot show) and split singles (`album_artist_split_single`);
- the fingerprint identity check (`identity_fingerprint_conflict`) and the fingerprint alignment
  (`fingerprint_alignment_max_seconds`);
- independent debuts (`album_choice_independent_debut`), which need a fresh research of the file.

**Rules that need no new research.** They act at write time, in audits or in artwork discovery:

- the release's own album credit (`album_artist_joint_track_credit`) and joint albums
  (`album_artist_joint_album`): a write reads the credit from the stored release entry (its artist
  names; for an older payload, a release credited exactly as the joint recording); a write also
  keeps Various Artists for a release credited to Various Artists;
- release billing (`artist_name_release_billing`) and album frames (`album_write_original_frames`),
  at write time and in the audits;
- tie-in covers (`representative_cover_tie_in`), when covers are discovered;
- album rips (`approved_copy_album_rips`), tape rips (`approved_longer_copy_no_fingerprint`) and
  regional twins (`approved_regional_twins`), in the contradictions audit;
- remaster quality among duplicates (`duplicate_copies_quality_remaster`), in
  `library.duplicates.audit`.

## Full Auto and the album choice

Full Auto writes a proposal only when its evidence is strong and no rule holds it. Review,
`review.approve` and `review.approve_values` are never refused, and a reviewer's own approval of a
track is written as it stands: the twin checks judge only values carried from another file.

**What holds a proposal.**

- **Moderate markers** (Holds for Review in [Reason codes](#reason-codes)) block every release proof
  and the catalog route, so such a track can only take the identity route, which keeps the file's
  album, or wait for Review.
- **Identity holds** hold the whole approval on every route, the identity route included: a
  machine-renamed file name, an "instrumental" file name, library copies that disagree, a classical
  excerpt on a Various Artists copy, a duration mismatch (checked from the record itself), the three
  fingerprint identity markers and a stereo re-recording.
- **The release-rules gate** runs on every Full Auto approval, and on an automatic decision
  replayed: the stale-research hold (`research_predates_release_rules`),
  `full_auto_proposal_without_release`, `full_auto_identity_mismatch` (not for a byte-identical
  twin, which its own checks govern), `full_auto_album_artist_variant`, the accuracy engine's
  moderate markers (`accuracy_engine_review`) and the identity holds.
- **The evidence route** runs before the usual routes for a Discogs-only or credit-model proposal,
  in both the Review-queue path and the evidence path; see
  [Accuracy evidence](album-choice-rules/accuracy-evidence.md).
- **Proofs it never accepts.** A proposal marked `single collected on a much later album` under
  `album_choice_single_much_later_album` = `keep_single`, catalog proof or not; a Various Artists
  original marked as a later hits, budget or reissue compilation; a name/tags conflict without the
  fingerprint's confirmation. The mark `the file's fingerprint matches an approved library copy of
  this act v1` counts as that confirmation, also when the library fingerprint check settles a row
  with it.
- **Proposals Review writes.** A proposal built from MusicBrainz's release chronology for a rule,
  and a twin decision built as a `library-twin` proposal, have no Full Auto route of their own.

**What it writes.**

- An artist's own soundtrack album is a proven album like a studio album; Full Auto writes the
  artist as album artist.
- An approval whose album artist differs from the track artist while nothing else changes (a
  reviewer's "Various Artists" for Jatin-Lalit's "Kuch Kuch Hota Hai") is written; it is not
  reported as `no_changes_plex_synchronized`. An item whose write would not carry a reviewer's album
  artist requires attention (`reviewer_values_not_written`, reason
  `reviewer_album_artist_not_written`).
- Every write route aligns the album frames (`album_write_original_frames`). The related-act hold
  exempts a release's billing form and a joint album's whole credit.
- The informational markers leave the usual gates, and so does `rule_conflict` evidence.

**Settings bound into the Full Auto preview.** Full Auto reads these when it writes. A value other
than the default becomes part of the preview's confirmation ID, so a changed value needs a new
preview; every other confirmation ID is unchanged.

| Setting | Why Full Auto reads it |
|---|---|
| `full_auto_single_only_automatic_last_year` | The last year a single-only original is written automatically. |
| `album_choice_edit_album` | Whether an edit's parent album may be written. |
| `album_choice_single_much_later_album` | Whether a much later album may ever be written. |
| `full_auto_proposal_without_release`, `written_twin_checks`, `album_artist_featured_credit`, `full_auto_album_artist_variant`, `full_auto_identity_mismatch` | The ranking safeguards' write checks. |
| `album_choice_charity_ensemble`, `album_choice_charity_ensemble_names`, `album_choice_duet_credit_order`, `artist_name_preferred_spellings` | The album artist, the credit order and the artist spelling it writes. |
| `reviewed_cover_replace_on` | Whether a kept row's cover is replaced. |
| `album_artist_accompaniment_credit`, `album_choice_credited_name`, `approved_album_spelling` | The album artist and album title spelling it writes. |
| `album_artist_joint_track_credit` | The album artist of an artist album with a joint track credit. |
| `discogs_release_proof_full_auto`, `credit_model_full_auto` | Whether Discogs-only and credit-model proposals may be written (bound only when not `review_only`). |

The other album-choice settings are research's (artwork discovery's for the cover-country rule):
they change what research proposes, and Full Auto's usual gates decide the proposals. A rule
conflict with no winner cannot be saved while `rule_conflict_updates` is `refuse_unresolvable`.

<a id="every-ruling-and-its-setting"></a>
<a id="the-rulings-of-0784"></a>
<a id="the-rulings-of-0790"></a>
<a id="the-rulings-of-0791"></a>
<a id="the-rulings-of-0792"></a>
<a id="the-rulings-of-0794"></a>
<a id="the-rulings-of-0795"></a>
<a id="the-rulings-of-0796"></a>
<a id="the-rulings-of-0797"></a>

## Every rule and its setting

Each rule below is the default of the setting named, and the alternatives are the setting's other
choices. The setting's explanation (its info button in Settings, and [Settings in
detail](business-logic.md#settings-in-detail)) says what the rule decides, what every choice does,
one real example and how it works with the neighbouring rules. The Rule column starts with the
rule's name where the rule has one; a row whose description starts with "..." refines the row
above it.

Three further rules decided individual tracks and are not settings. A unit test reads this table:
every setting it names must exist, its default must be the one named here, and its explanation must
have an example.

| Rule | Setting | Default | Alternatives | Example |
|---|---|---|---|---|
| Singles take the later album | `album_choice_single_later_album` | `later_album` | `original_single` | a 1961 single on the act's 1962 album takes the album |
| ... the boundary of a much later album (singles) | `album_choice_much_later_album_years` | `5` | 1-30 years | Jingle Bell Rock: 1957 single, 1970 album: 13 years, beyond it |
| ... a single-only original written by Full Auto | `full_auto_single_only_automatic_last_year` | `1966` | 1900-2100 | the 1957 Jingle Bell Rock single may be automatic; the 2009 Crazier single waits for Review |
| VA originals take the first artist album | `album_choice_va_original_later_album` | `first_artist_album` | `keep_va_original` | Berlin "Take My Breath Away": Top Gun soundtrack (1986), then the act's album |
| Edits take the parent album | `album_choice_edit_album` | `parent_album` | `exact_version` | The Doors "Light My Fire" single edit takes "The Doors" (1967) |
| Featured artists: primary only | `featured_artist_policy` | `primary_only` | `include_featured` | Shaggy "It Wasn't Me" written as Shaggy, without "feat. Rikrok" |
| Bonus-track album — a bonus track of some editions does not count | `album_choice_bonus_track_album` | `not_counted` | `review` | Aaliyah "Try Again": Romeo Must Die, not the album's bonus track |
| Bonus-track album ... a later or regional edition that added the song | `album_choice_late_edition_years` | `1` | 0-10 years | Pink Floyd "Arnold Layne" only on the 2007 edition of Piper: the 1967 single stays |
| Duet — a duet takes the credited primary artist's first album | `album_choice_duet_album` | `primary_artist` | `earliest_album` | "A Whole New World": Peabo Bryson's Through the Fire, not Regina Belle's Passion |
| New song on a hits collection — a brand-new song on the act's hits collection takes it | `album_choice_hits_collection_debut` | `hits_collection` | `single` | Ronnie Milsap "Smoky Mountain Rain": Greatest Hits (1980) |
| A MusicBrainz "Album" that collects hits is no artist album | `album_choice_hits_collection_album` | `not_artist_album` | `artist_album` | Fats Domino Swings (1959) collects his 1950s singles |
| A B-side single before a soundtrack takes the single | `album_choice_b_side_before_soundtrack` | `artist_single` | `soundtrack` | Weezer "Susanne": the "Buddy Holly" single, not Mallrats |
| Lead single before its soundtrack — a lead single before its soundtrack takes the single | `album_choice_lead_single_before_soundtrack` | `artist_single` | `soundtrack` | Taylor Swift "Crazier": the single, days before Hannah Montana: The Movie |
| Soundtrack credited to the artist — a soundtrack credited to the artist is the artist's album | `album_choice_artist_soundtrack` | `artist_album` | `soundtrack` | Aimee Mann: Magnolia (1999), album artist Aimee Mann |
| Soundtrack credited to composers — cast albums credited to composers stay Various Artists | `album_choice_composer_soundtrack_artist` | `various_artists` | `release_credit` | South Pacific, Mary Poppins: Various Artists |
| Archival score album — a decades-later archival score does not replace the soundtrack | `album_choice_archival_score` | `keep_original_soundtrack` | `artist_album` | Faltermeyer's 2024 Top Gun score keeps the 1986 soundtrack |
| Archival score album ... the years that make a score archival | `album_choice_archival_score_years` | `10` | 1-60 years | Silvestri's 2009 Back to the Future score, 24 years after 1985 |
| Soundtrack credited to several names — a soundtrack credited to several names is Various Artists | `album_choice_several_name_soundtrack_artist` | `various_artists` | `joint_credit` | The Last Emperor (Sakamoto, Byrne, Cong Su) |
| Soundtrack credited to an artist and Various Artists — a soundtrack of the artist and Various Artists is the artist's album | `album_choice_mixed_credit_soundtrack` | `lead_artist_album` | `various_artists` | The Bodyguard: Whitney Houston for her songs |
| Single before a hits collection — a single shortly before the hits collection takes the single | `album_choice_single_before_hits_collection` | `single` | `hits_collection` | Paul Simon "Slip Slidin' Away", before Greatest Hits, Etc. |
| New recording on a collection — a new recording first on the act's collection takes it | `album_choice_collection_new_recording` | `collection` | `next_album`, `review` | Scorpions "I Can't Explain" (1989) on Best of Rockers 'n' Ballads |
| Film soundtrack by one composer — a film soundtrack of one composer takes the composer | `album_choice_film_composer_soundtrack_artist` | `composer` | `various_artists` | James and the Giant Peach: Randy Newman |
| Compilation credited to an artist — a label compilation credited to one artist is his album for his songs | `album_choice_artist_credited_compilation` | `artist_album` | `various_artists` | Eminem Presents: The Re-Up: Eminem |
| Single named like an album — a single titled like the act's album is `<title> (single)` | `album_choice_single_title_clash` | `single_suffix` | `exact_title` | Green Day "Warning" single: "Warning (single)" |
| EP after a single — an EP counts as the single's later album | `album_choice_ep_later_album` | `ep_counts` | `full_albums_only` | The Honeydrippers "Sea of Love": Volume One |
| Song only on an edition — a song only on an edition or the act's collection takes that edition | `album_choice_edition_only_release` | `edition` | `review` | The Lion King "The Morning Report": the 2003 Special Edition |
| Single and soundtrack the same day — a single and a soundtrack of the same day: the single | `album_choice_same_day_single_soundtrack` | `artist_single` | `soundtrack`, `review` | Ice-T "Colors", both 1988-04-26 |
| Album years after the single — the act's album 5+ years after the single keeps the single | `album_choice_single_much_later_album` | `keep_single` | `later_album` | Bobby Helms "Jingle Bell Rock": the 1957 single, not the 1970 album |
| Band's release, singer in the file — the band's original release, the singer in the file: the band | `album_choice_band_credit` | `band` | `singer_name`, `off` | Corey Taylor "Bother": Stone Sour's album; Van Morrison: Them's single |
| Classical artist — the performer as released, the composer in the composer tag | `credit_model_classical_artist` | `performer` | `composer`, `composer_performer` | Schubert "Du bist die Ruh": Janet Baker, composer Franz Schubert |
| Duet without the primary artist's album — a duet whose primary artist has no album takes the other singer's | `album_choice_duet_without_primary_album` | `second_artist_album` | `duet_single`, `review` | George Michael & Elton John: Elton John's Duets |
| Longer take — a longer take first released later takes its own first release | `album_choice_longer_take` | `own_first_release` | `song_album` | Marvin Gaye "Grapevine", 5:02: The Big Chill, not In the Groove |
| Remix on a hits collection — a remix first on the act's hits collection takes it | `album_choice_collection_remix` | `collection` | `original_album` | The Four Seasons' 1988 remix: The 20 Greatest Hits |
| Promotional releases — promotional releases never count as the first release | `album_choice_promo_release` | `commercial_only` | `any_official` | Springsteen "Santa Claus Is Comin' to Town": not the 1980 promo |
| Soundtrack of a singer and a composer — a singer's and a composer's soundtrack: each track's own act | `album_choice_split_soundtrack` | `singer_and_composer` | `various_artists` | The Electric Horseman: Willie Nelson, Dave Grusin |
| EP or budget LP of earlier releases — an EP or budget LP of earlier releases is a compilation | `album_choice_repackage_release` | `compilation` | `album` | The Diamonds "The Stroll": the single, not the 1959 Wing LP |
| Debut LP titled as a best-of — a debut LP titled "The Best of ..." typed Compilation is the act's album | `album_choice_debut_best_of_album` | `artist_album` | `compilation` | The Best of the Sir Douglas Quintet (1965), the band's first LP |
| File name and tags name two acts, no fingerprint: the length decides | `album_choice_name_tag_artist_conflict` | `evidence` | `review`, `tags` | "The Race Is On": George Jones 2:05, Jack Jones 2:31 |
| Duet credit order — a duet's credit in the release's order | `album_choice_duet_credit_order` | `release_credit` | `tag_order` | "Elton John & George Michael" as the single credits them |
| Another region's title — another region's written title is not rewritten | `album_choice_regional_title` | `keep_written` | `rewrite_original` | a file tagged with the US title of a UK album keeps it |
| Retitled reissue — a retitled reissue takes the title it is issued under | `album_choice_retitled_reissue` | `best_known_title` | `original_title`, `group_title` | "Highway Songs" on three editions, not the 1975 "Ten Years Gone" |
| Band's preferred spellings — the band's preferred spelling | `artist_name_preferred_spellings` | `98 Degrees = 98°` | pairs, empty | "98°", not "98 Degrees", unified library-wide |
| Charity ensembles — a charity ensemble keeps album artist Various Artists | `album_choice_charity_ensemble` | `various_artists` | `ensemble` | USA for Africa "We Are the World"; Band Aid |
| Various Artists soundtrack's lead act — a Various Artists soundtrack is its lead act's album | `album_choice_va_soundtrack_lead_act` | `lead_act_album` | `various_artists` | La Bamba: Los Lobos; Buster: Phil Collins |
| Credited artists' albums — the next credited artist's album, in credit order | `album_choice_duet_credited_artist_album` | `any_credited_artist` | `second_artist_only` | "Shake Ya Tailfeather": Murphy Lee's Murphy's Law |
| Album edition after a soundtrack — the act's album edition after a soundtrack debut | `album_choice_va_original_album_edition` | `album_edition` | `original_editions_only` | Good Morning Beautiful: Steve Holy's Blue Moon (2002 reissue) |
| Release date sources — MusicBrainz wins a date disagreement; the order is a setting | `album_choice_date_source_order` | `musicbrainz, catalog_consensus` | any order of musicbrainz, catalog_consensus, discogs, wikidata, apple, deezer | Tejas: 1976-11-29 (MusicBrainz, Apple), not 1977 (Wikipedia) |
| Single and soundtrack the day cannot order — a single and a soundtrack the day cannot order: the soundtrack | `album_choice_unordered_single_soundtrack` | `soundtrack` | `review` | Michael McDonald "Sweet Freedom": Running Scared |
| Concept albums — concept albums stay Various Artists like cast albums | `album_choice_concept_album` | `various_artists` | `release_credit`, `not_counted` | Chess (1984); Jesus Christ Superstar (1970) |
| Cover country — the original country's front cover | `artwork_original_country_front` | `original_country` | `any_country` | Thriller: the US edition's front, not the Japanese edition's obi scan |
| Duet on both albums the same day — a same-day duet takes the album of the artist its single credits first | `album_choice_same_day_duet_albums` | `single_credit` | `recording_credit`, `review` | "When You Believe": Mariah Carey's "#1's", primary artist Mariah Carey |
| Solo single tagged as the band — a member's solo single tagged as the band takes the soloist | `album_choice_solo_single_band_tag` | `soloist` | `band_tag` | Greg Lake "I Believe in Father Christmas", not Emerson, Lake & Palmer |
| Mixed covers: compilation albums — per-track original covers inside a compilation album are fine | `mixed_covers_compilations` | `leave` | `include` | a Various Artists compilation whose tracks carry their original singles' covers is not Mixed covers and is not offered one cover |
| Replace a kept row's cover — a kept row's cover is replaced only when wrong or missing | `reviewed_cover_replace_on` | `wrong_or_missing` | `also_small_or_foreign` | a correct 300-pixel front stays; a larger scan of the same front is no reason |
| Fuller date no source contradicts — an uncontradicted fuller date of MusicBrainz's year is kept | `album_choice_uncontradicted_precise_date` | `keep_precise` | `first_source_precision` | "September": 1978-11-18, not MusicBrainz's 1978 |
| Library copy's fingerprint as identity — an approved library copy's matching fingerprint is identity evidence | `album_choice_library_fingerprint_identity` | `accept` | `ignore` | "The Race Is On": the approved Jack Jones copy has the file's fingerprint |
| Library twin's album title — a regional title follows its library twin only when confirmed | `album_choice_regional_twin_title` | `confirmed_only` | `twin_title`, `never` | "Breakdance" retitled "Breakin'" only when the same recording or fingerprint confirms it |
| Approved copies a later decision contradicts — approved copies a later decision contradicts are rewritten in a follow-up | `approved_copy_contradictions` | `rewrite_follow_up` | `report_only` | a song approved under a hits collection, rewritten to its original album |
| Single and hits collection, unorderable — a single and the hits collection that introduced the song, unorderable: the single | `album_choice_unordered_single_hits_collection` | `single` | `hits_collection`, `review` | Kenny Rogers "Lady": the 1980 single, not Greatest Hits (1980) |
| Song added on a later main edition — a song added only on a later main edition keeps the original album's date | `album_choice_later_main_edition_date` | `original_album_date` | `edition_date` | \*NSYNC's US edition song: "\*NSYNC" (1997-05-30), not 1998-03-24 |
| Machine-renamed file name — a machine-renamed file name yields to the tags and folder | `album_choice_machine_renamed_file_name` | `tags_and_folder` | `file_name` | "Taylor Hicks - The Distance.mp3" tagged "Do I Make You Proud" in a 2006 chart folder |
| Instrumental in the file name — "Instrumental" in the file name, vocal tags, same length: hold for a listen | `album_choice_instrumental_file_name` | `hold_for_listen` | `tags` | Ne-Yo "Because Of You (Instrumental)" tagged as the vocal song |
| Credited name or performer — the credited name, not the actual performer | `album_choice_credited_name` | `credited_name` | `performer` | "All American Boy": Bill Parsons, sung by Bobby Bare |
| Label showcase album — a label showcase album credited to a group name is the group's album | `album_choice_showcase_group_album` | `group_album` | `various_artists` | "Nas & Ill Will Records Presents QB's Finest": QB Finest's album |
| B-side before a soundtrack — a B-side of the act's own single, later on a VA soundtrack: the single | `album_choice_b_side_before_soundtrack` | `artist_single` | `soundtrack` | Foo Fighters "Have a Cigar": the "Learn to Fly" single, not M:I-2 |
| Albums of two countries — UK vs US editions of a debut album: the original country's | `album_choice_debut_edition_country` | `original_country` | `earliest_date`, `review` | Herman's Hermits: the UK "Herman's Hermits", not "Introducing Herman's Hermits" |
| Re-release with a new mix — a re-release single that introduced a new mix keeps its own date | `album_choice_new_mix_rerelease` | `own_date` | `original_date` | "Magic Carpet Ride", the Fatboy Slim mix: 1997, not 1995 |
| Approved copy on a VA compilation — an approved copy on a VA compilation proves no original; reopen it | `album_choice_va_library_copy_evidence` | `research_artist_original` | `keep_with_copy` | a single kept on a VA dance compilation only because its approved twin sits there |
| Single and VA compilation, unorderable — a single and a VA compilation the date cannot order: the single | `album_choice_unordered_single_compilation` | `single` | `compilation`, `review` | The Pussycat Dolls "Santa Baby": the Stickwitu single, not Sweet Tracks 2005 |
| Debut LP of collected singles — a debut album of collected singles is the artist album | `album_choice_debut_singles_collection` | `artist_album` | `collection` | Kitty Wells' Country Hit Parade (1956) |
| Album before the single — an album released before the single: the album | `album_choice_album_before_single` | `album` | `single`, `review` | James Brown "Night Train": the 1961 LP, then the 1962 single |
| Only a later CD catalogued — the original LP year when the catalog lists only a later CD | `album_choice_reissue_only_catalog_date` | `original_lp_year` | `catalog_date` | Christmas With Marty Robbins: 1967, not the 2001 CD |
| Orchestra in the album artist — the album artist is the plain Plex name | `album_artist_accompaniment_credit` | `plain_name` | `as_credited` | "Neil Sedaka", not "Neil Sedaka with Stan Applebaum and His Orchestra" |
| Title song on a composer's soundtrack — a pop title song on a soundtrack credited to its composer: Various Artists | `album_choice_title_song_soundtrack` | `various_artists` | `composer` | Shirley Bassey "Goldfinger": the soundtrack, album artist Various Artists, not John Barry |
| Single before a soundtrack of edits — a single shortly before a soundtrack that carried only edits: the full version takes the single | `album_choice_soundtrack_edit_single` | `single` | `soundtrack` | Melanie B "Word Up": the single, not the Austin Powers soundtrack's edit |
| Studio-cast album — a studio-cast album: Various Artists | `album_choice_studio_cast_album` | `various_artists` | `release_credit` | "Bali Ha'i" on a South Pacific studio cast album: Various Artists |
| Soundtrack edit of a B-side — a soundtrack edit whose full take was first a B-side: the B-side single, its parent | `album_choice_edit_b_side_parent` | `b_side_single` | `soundtrack` | Roxy Music "Lover": the single it was the B-side of |
| Long version — long versions: the compilation they first appeared on, or the single if released as one | `album_choice_long_version` | `first_release` | `research_order` | "Der Kommissar (Long Version)": the compilation |
| Classical excerpt on a VA copy — a classical excerpt kept only by an approved copy on a VA set: hold until the original recording is matched | `album_choice_classical_va_copy` | `hold_until_original` | `keep_with_copy` | Hallelujah Chorus on a VA sampler: held |
| Soundtrack mix close to the album version — a soundtrack mix whose fingerprint is close to, but does not match, the album version: the album the version is closest to | `album_choice_near_match_mix` | `closest_album` | `own_release`, `review` | Guns N' Roses "Knockin' on Heaven's Door": the Days of Thunder copy goes to Use Your Illusion II |
| Album of the act's earlier themes — a themed album collecting the act's earlier themes counts as the album | `album_choice_themes_collection` | `album` | `compilation` | Frankie Laine "Rawhide": the 1958 single goes to Hell Bent for Leather (1961) |
| Single split between two acts — a single split between two acts: each track's own act is album artist | `album_artist_split_single` | `track_act` | `a_side_act`, `various_artists` | The 1957 Decca "Around the World": Victor Young's track keeps Victor Young |
| Hits collection's bonus disc — a take only on a hits collection's bonus disc takes that edition, disc number included | `album_choice_hits_bonus_disc` | `bonus_disc_edition` | `research_order`, `review` | Crowded House live "Don't Dream It's Over": Recurring Dream, UK edition, disc 2 |
| Soundtrack original and its re-recording — a soundtrack original stays on the soundtrack; a later acoustic or live re-recording takes its own album | `album_choice_soundtrack_rerecording` | `by_recording` | `soundtrack`, `review` | Black Lab "Keep Myself Awake": the Buffy soundtrack; Unplugged (2011) for the re-recording |
| Act's own demo album — an act's own demo album counts as its album unless a later regular album replaces it with the same songs | `album_choice_demo_album` | `album_unless_replaced` | `always_album`, `not_album` | Full Blown Rose "Demos 2004" counts; a demo album its debut LP re-recorded gives the song to the LP |
| Score cue on a song soundtrack — a score cue first on a Various Artists song soundtrack keeps it over the composer's later score album | `album_choice_score_cue_soundtrack` | `va_soundtrack` | `score_album` | a composer's cue on a film's VA song soundtrack, a year later on his own score album: the song soundtrack |
| BBC recording first on a soundtrack — an archival BBC recording first on a Various Artists soundtrack takes the act's BBC Sessions album within a year, else the soundtrack | `album_choice_bbc_session_soundtrack` | `bbc_album_within_year` | `soundtrack`, `bbc_album` | a BBC session take on a March soundtrack and the band's BBC Sessions album in November: the BBC album |
| Remix album after a remix single — a remix album counts as the later album of a remix first released on a single | `album_choice_remix_album` | `later_album` | `single` | a club remix on a 12-inch single in May, the act's remix album in October: the remix album, when a library copy's fingerprint confirms the mix |
| Radio edit of a collection's later track — a single's radio edit of a track the act's own collection added only in a later edition takes the collection | `album_choice_radio_edit_collection` | `collection` | `single` | Baz Luhrmann "Everybody's Free (To Wear Sunscreen)": Something for Everybody, dated by the main-edition date rule |
| Song only on a foreign edition — a later artist album carrying the song only on a foreign edition: that edition, over the VA original | `album_choice_foreign_edition_album` | `foreign_edition` | `keep_va_original` | Jet "Hey Kids": the US edition of Shine On, not the soundtrack |
| B-side first on a bonus disc — a B-side first sold on a special edition's bonus disc, later on a B-sides collection: the special edition | `album_choice_bonus_disc_b_side` | `special_edition` | `b_sides_collection` | Moby "Whispering Wind": the special edition of Play, disc 2 |
| Research leads inherit approved fingerprint twins' decisions | `album_choice_twin_decision_lead` | `lead_when_consistent` | `offer_only`, `off` | approved twins written to One Good Reason (1987-11-01): research's lead of that album is marked and dated precisely |
| ... a twin's precise date fills a year-only lead of the same release | `album_choice_twin_precise_date` | `fill_year_only` | `off` | Paul Carrack's One Good Reason: 1987 becomes 1987-11-01 |
| An artist album's album artist is the release's own credit | `album_artist_joint_track_credit` | `release_credit` | `track_credit` | "Under Pressure" (Queen & David Bowie) on Hot Space: album artist Queen |
| No track number when the original editions number the song differently | `album_choice_track_position_ambiguous` | `omit` | `first_edition` | Glitter: track 5 on the US CD, 6 on the Japanese edition: no number |
| Act billed shorter than Plex — an act a release bills by a shorter name than its Plex artist keeps that billing | `artist_name_release_billing` | `release_credit` | `plex_name` | "Nilsson" on Nilsson Schmilsson, not Plex's "Harry Nilsson" |
| Ruled edition with another recording — a take's own first release beats an edition another rule names: an edition carrying another recording yields to the file recording's own first release | `album_choice_edition_recording` | `recording_first_release` | `ruled_edition` | Jet "Hey Kids": the 2003 B-side of the UK "Are You Gonna Be My Girl" single, not Shine On's US edition with the 2006 re-recording |
| Fingerprint names another act — approved chart-folder files whose audio matches no copy of the titled song are held to identify by listening | `identity_fingerprint_conflict` | `hold_for_listen` | `fingerprint_identity`, `tags` | an approved file under a song's title whose AcoustID match links no recording and whose fingerprint is far from every copy of the song: identity_risk_fingerprint, held |
| Joint album's album artist — a joint album's album artist is the whole joint credit | `album_artist_joint_album` | `joint_credit` | `track_act` | Ella Fitzgerald and Louis Armstrong's Ella and Louis Again: "Ella Fitzgerald & Louis Armstrong" |
| Representative covers: film or TV tie-ins — representative covers avoid a film or TV tie-in or another person first, else the act's own cover | `representative_cover_tie_in` | `avoid_tie_in` | `nearest_first` | Full Blown Rose: the "Tru Calling" single's TV-show cover is offered last |
| Compilation frames on an album write — an album write sets the original-date frames to the album date and clears the compilation flag and a Various Artists album-artist sort, except on a VA original | `album_write_original_frames` | `align` | `preserve` | Santana's Abraxas tracks ripped from a 1990 compilation: TDOR 1970, no TCMP, no TSO2 "Various Artists" |
| Radio edit on a collection — a radio edit is a recording of its own: the radio-edit collection rule takes the collection only when it carries the same edit | `album_choice_radio_edit_recording` | `edit_first_release` | `collection_any_take` | a radio edit whose act's collection carries only the album take keeps its single; Baz Luhrmann's "Sunscreen" edit still takes Something for Everybody |
| Length and fingerprint over tags — a file whose length and fingerprint both match a song its tags, folder or file name do not name: the length and fingerprint win | `album_choice_length_fingerprint_identity` | `length_and_fingerprint` | `tags_and_folder` | Taylor Hicks: tags and folder say "Do I Make You Proud", file name and AcoustID say "The Distance", which runs as long as the file: The Distance |
| Long version on an LP and a 12-inch — a long version on the act's same-year LP and a 12-inch single "from the LP": the LP | `album_choice_long_version_lp` | `lp` | `twelve_inch` | After the Fire "Der Kommissar (Long Version)": ATF (1982-09), not the 12-inch of 1982-11 |
| Closest album version titled a remix — a soundtrack mix takes the closest album version even when the album titles it a remix | `album_choice_near_match_remix_title` | `closest_album` | `not_remix` | Fuel "Won't Back Down" from Daredevil: Natural Selection |
| Approved copies in album rips — an approved copy inside a complete album rip stays intact | `approved_copy_album_rips` | `leave_intact` | `rewrite` | Sammy Hagar "Heavy Metal" in the complete Heavy Metal soundtrack rip: listed for review, not rewritten |
| Longer tape rips — an approved copy 4-6 s longer than its twin with no fingerprint match is a radio or tape rip and writeable | `approved_longer_copy_no_fingerprint` | `writeable` | `hold` | Procol Harum "A Whiter Shade of Pale" taped from the radio, 5 s longer: proposed onto the LP |
| Independent debut replaced later — an independent debut later replaced by a major-label album with the same recordings is the original album | `album_choice_independent_debut` | `original_album` | `major_label_album` | Vanilla Ice "Ice Ice Baby": Hooked (Ichiban, 1989), not To the Extreme (1990) |
| Soundtrack song added on a reissue — a Various Artists soundtrack song the act's album added only on a reissue keeps the soundtrack | `album_choice_reissue_soundtrack_song` | `soundtrack` | `reissue_album` | Boyz II Men "End of the Road": Boomerang, not the 1993 reissue of Cooleyhighharmony |
| Outtake on a remaster — an outtake first released on an album's remaster takes the album with its original date | `album_choice_remaster_outtake_date` | `original_album_date` | `edition_date` | Robin Trower "Day of the Eagle (outtake 2)": Bridge of Sighs, 1974 |
| Duplicate quality: remasters — duplicate quality ranks a remaster higher: it wins a measured tie, before the location | `duplicate_copies_quality_remaster` | `after_measured` | `off` | "Dreams" from Rumours and Rumours (Remastered) at the same bit rate: the remaster is kept |
| Approved regional twins — approved regional twins: differing editions are both kept, one edition under two titles follows the original edition | `approved_regional_twins` | `differing_editions_kept` | `keep_written`, `original_edition` | Soul II Soul's Club Classics Vol. One and Keep On Movin' both kept; Focus II follows Moving Waves |
| Album title from the original edition — the album title printed on the decided original edition; another script's stylization read through the release group's title; a regional retitle follows the original country | `album_title_original_edition` | `printed_original_edition` | `chosen_release` | Ministry's Greek-letter title is written "Psalm 69"; T'Pau's US "T'Pau" is written "Bridge of Spies" |
| MusicBrainz date that looks wrong — MusicBrainz's date wins only when it looks plausible; else the best reasonable date | `album_choice_implausible_musicbrainz_date` | `best_reasonable` | `musicbrainz` | Kelly Clarkson's Breakaway: 2004-11-30, not a lone "2003" edition |
| Single in a composer soundtrack's month — a single released the same month as its composer-credited soundtrack takes the single | `album_choice_same_month_composer_soundtrack` | `single` | `soundtrack`, `review` | Blondie "Call Me": the February 1980 single, not American Gigolo |
| The approved-contradictions audit reads MusicBrainz's stored release facts, never the Library's majority | `approved_contradictions_evidence` | `release_facts` | `tags` | Frankie Goes to Hollywood "Relax": a copy on Maximum Joy (typed Compilation) does not decide |
| Two approved copies are one recording only by a direct aligned fingerprint match | `approved_contradictions_identity` | `aligned_pair` | `linked` | CSN "Woodstock": the 9:02 live take is never proposed onto Deja Vu through a compilation copy |
| A candidate approval of the act's own album writes the release's credit over a raw Various Artists | `album_artist_various_on_artist_album` | `release_credit` | `keep_current` | Louisiana Red's Hot Sauce (1987): album artist "Louisiana Red" |
| Non-music content — non-music content is classified and grouped from its names and data | `content_class_detection` | `names_and_signal` | `names_only`, `off` | an untagged 4-second clip in a Comedy folder is a sound bite by folder and length; an untitled chirp a test signal by its audio |
| Non-music grouping shape — a source with three or more distinct clips gets its own album, smaller sources share a class album | `content_grouping_shape` | `by_source_size` | `shared_albums`, `own_album_per_source` | a show with many clips: "The Simpsons – Clips"; Austin Powers with two clips joins Comedy under Various Artists |
| Non-music grouping date — a single-source grouping takes its source's first year, a mixed grouping no date | `content_grouping_date` | `source_first_year` | `no_date`, `keep_file_dates` | "The Simpsons – Clips" 1989, "Caddyshack – Clips" 1980; the mixed Test Tones grouping no date |
| Comedy genre — the comedy genre is "Comedy" | `content_comedy_genre` | `comedy` | `comedy_performance` | files tagged "Comedy Performance" become "Comedy" |
| Unidentified sound bites — an unidentified sound bite takes the artist "[unknown]" | `content_unidentified_artist` | `unknown` | `various_artists`, `hold` | unidentified bites on Sound Bites take the artist "[unknown]" |
| [no artist] sound-effects releases — a "[no artist]" sound-effects release takes its series or label | `content_no_artist_credit` | `label_or_series` | `no_artist` | Halloween Sound Effects (1999): "LaserLight Digital" |
| Personal recordings — personal recordings go to a private grouping, out of research | `content_personal_recordings` | `private_grouping` | `hold`, `off` | a family voice memo: "Personal Recordings", genre Personal, no date |
| Film and TV clip credit — film and TV clips are credited to the show or film | `content_clip_credit` | `show_or_film` | `performer` | "Caddyshack - Cinderella Story": Caddyshack, not Bill Murray |
| Repeated titles — a song title repeated inside one album or show gets "(2)", "(3)" on its later copies | `title_repeat_suffix` | `numbered` | `off` | Grateful Dead, Cornell 1977-05-08: the second "Saint Stephen" is "Saint Stephen (2)" |
| A reviewer's own album artist is written as given | `manual_value_convergence` | `write_as_given` | `record_substitution` | The Go-Go's on Beauty and the Beat stays "The Go-Go's" although most copies say "Go-Go's" |
| An album artist converges only within one act | `album_artist_convergence_scope` | `same_act` | `album_title` | Brandy and Monica's "The Boy Is Mine" keeps "Brandy and Monica" on Never Say Never |
| One act's spelling follows the preferred-spelling order, not the majority | `album_artist_convergence_spelling` | `owner_order` | `library_majority` | MC Hammer's "Too Legit to Quit" is not written "hammer" because a few copies say so |
| A stereo copy of a song first released before stereo is a re-recording | `stereo_rerecording_signal` | `hold` | `report`, `off` | A stereo "Love Is a Many-Splendored Thing" against the Four Aces' 1955 mono single is held |
| A film's premiere is no soundtrack album's date | `album_date_film_premiere` | `ignore` | `allow` | Pretty in Pink: 1986-01-29 (the premiere) dates nothing |
| MPEG Layer II under .mp3 — MPEG Layer II audio under an .mp3 name is converted to MP3 | `mp2_in_mp3_container` | `convert_to_mp3` | `rename_to_mp2`, `report` | an MPEG-1 Layer II file named .mp3 becomes a 320 kbps MP3 with its tags and cover |

<a id="rule-precedence"></a>

## Rule precedence

The rule-conflict detector makes sure the rules cannot be configured to conflict. Each decision has
one precedence: an earlier tier wins over a later one. The table equals
`application/rule_conflicts.PRECEDENCE`, each tier's rules by name as `settings.conflicts` returns
them, and a unit test keeps them equal.

`settings.conflicts` (HTTP `POST /v1/settings/conflicts` with an optional `changes` object, MCP
`settings_conflicts`, terminal `beatneat automation call settings.conflicts`) and
Settings > Albums and releases > Rule conflicts list the conflicts that the current settings
allow. The operation names each rule by its name and its setting key, as Settings does.

| Decision | Tier (earlier wins) | Rules | Why |
|---|---|---|---|
| `release` | 1. identity | Library copy's fingerprint as identity, Length and fingerprint over tags, Machine-renamed file name, Instrumental in the file name, Approved copy on a VA compilation, Classical excerpt on a VA copy, Fingerprint names another act, Stereo re-recordings | which recording the file holds is settled first: identity holds and fingerprints; the length and fingerprint together win over the tags; a stereo copy of a mono-era hit is a re-recording |
| `release` | 2. recording | Longer take, Ruled edition with another recording, Radio edit on a collection, Soundtrack original and its re-recording, Closest album version titled a remix, Soundtrack mix close to the album version, Long version on an LP and a 12-inch, Long version, Soundtrack edit of a B-side | a take's own first release: no rule may move a file onto another recording's release (a radio edit is a recording of its own; Closest album version titled a remix and Long version on an LP and a 12-inch refine Soundtrack mix close to the album version and Long version) |
| `release` | 3. edition | Song only on a foreign edition, B-side first on a bonus disc, Hits collection's bonus disc, Outtake on a remaster, Song only on an edition, Albums of two countries, Song added on a later main edition | the edition a rule names, inside the album the album rules chose; Hits collection's bonus disc extends Song only on an edition and yields to its review; an outtake on a remaster keeps the album's date |
| `release` | 4. narrow album rules | Single before a soundtrack of edits, Single and VA compilation, unorderable, Single in a composer soundtrack's month, Single and soundtrack the same day, B-side before a soundtrack, Soundtrack edit of a B-side, Single and hits collection, unorderable, Single before a hits collection, Remix on a hits collection, Album years after the single, Remix album after a remix single, Radio edit of a collection's later track, Soundtrack song added on a reissue, Independent debut replaced later | a narrower rule wins over the general rule it refines (the pairs are listed below the table) |
| `release` | 5. general album rules | Single later on an album, Soundtrack or compilation original, Bonus-track album, Album edition after a soundtrack, Single and soundtrack the day cannot order, Act's own demo album, New song on a hits collection, Lead single before its soundtrack, New recording on a collection, EP after a single, EP or budget LP of earlier releases | the singles and VA-originals policies and the rules that define them |
| `album_artist` | 1. reviewer value | Reviewer values | a reviewer's own album artist is written as given |
| `album_artist` | 2. cast and concept albums | Soundtrack credited to composers, Concept albums, Studio-cast album, Charity ensembles | stage and studio casts, concept albums and charity ensembles keep Various Artists |
| `album_artist` | 3. title songs | Title song on a composer's soundtrack | a title song stays Various Artists over Film soundtrack by one composer |
| `album_artist` | 4. composer | Film soundtrack by one composer, Soundtrack of a singer and a composer, Soundtrack credited to several names | a one-composer film soundtrack, a singer's and a composer's split soundtrack, several names |
| `album_artist` | 5. release credit | Joint album's album artist, Single split between two acts, Soundtrack credited to an artist and Various Artists, Various Artists soundtrack's lead act, Album artist of a joint track credit, Artist album left as Various Artists | the release's own album credit (a joint album's whole joint credit; an artist album's credit over a raw Various Artists) |
| `album_artist` | 6. plain name | Orchestra in the album artist | the album artist without accompaniment |
| `artist_spelling` | 1. user override | override | your own pick in Artist names |
| `artist_spelling` | 2. preferred spelling | Band's preferred spellings | the band's own preferred spelling (98°) |
| `artist_spelling` | 3. your alphabet | Artist names in your alphabet | the artist's name in your alphabet, only while that setting is on |
| `artist_spelling` | 4. release billing | Act billed shorter than Plex, Credited name or performer | the act's own billing on the release (Nilsson) and the credited name |
| `artist_spelling` | 5. recorded authority | Artist name spelling | the Plex artist's name, else MusicBrainz's |
| `artist_spelling` | 6. plain name | Orchestra in the album artist | an album artist's plain name, spelled by the tiers above |
| `artist_spelling` | 7. album convergence | Album artist convergence: spelling | one act's spelling on the album's other copies, only after the tiers above |
| `date` | 1. original LP year | Only a later CD catalogued | a later CD's catalog date never wins |
| `date` | 2. precise date | Fuller date no source contradicts | an uncontradicted fuller date refines Release date sources |
| `date` | 3. plausible date | MusicBrainz date that looks wrong, Film premiere dates | MusicBrainz's date only when it looks right; a film's premiere is no soundtrack album's date |
| `date` | 4. source order | Release date sources | MusicBrainz over Wikipedia |
| `date` | 5. release dates | Re-release with a new mix, Outtake on a remaster, Song added on a later main edition | a new mix's own date, an outtake's original album date, an edition's |
| `title` | 1. regional twins | Approved regional twins, Another region's title | approved regional twins keep or follow the original edition |
| `title` | 2. best-known title | Retitled reissue | a retitled reissue's best-known title |
| `title` | 3. printed title | Album title from the original edition, Album title source | the title printed on the decided original edition |
| `title` | 4. repeated title | Repeated titles | a song title repeated inside one album or show is numbered on its later copies, after the title is decided |
| `copies` | 1. album rips | Approved copies in album rips | a copy inside a complete album rip stays intact |
| `copies` | 2. identity | Contradiction audit recordings, Longer tape rips | a direct fingerprint match, or a tape rip |
| `copies` | 3. follow-up rewrite | Approved copies a later decision contradicts | approved copies rewritten to the decision |
| `copies` | 4. taken names | Taken file names | a copy of the same audio holding a standardized name is a duplicate, never numbered |
| `duplicates` | 1. measured quality | Measured quality | the audio-quality factors in order |
| `duplicates` | 2. remaster | Duplicate quality: remasters | a remaster wins a measured tie |
| `duplicates` | 3. location | Location priority | the location priority and ties |
| `cover` | 1. tie-ins last | Representative covers: film or TV tie-ins | a film or TV tie-in cover after the act's other images |
| `cover` | 2. kind order | Representative covers: kinds | the kinds in the order Settings lists |
| `write` | 1. field policies | Field policy: Date, Field policy: Album | a field your policy keeps is never written; an album change whose date it keeps holds the track, never a half-written album |
| `write` | 2. Various Artists albums | Soundtrack or compilation original | a Various Artists album keeps its compilation frames |
| `write` | 3. album write | Compilation frames on an album write | the original date, compilation flag and Various Artists sort aligned |
| `write` | 4. tag preservation | Tag preservation | every other frame byte for byte |
| `content_album` | 1. privacy | Personal recordings | a personal recording joins only the private grouping, whatever else applies |
| `content_album` | 2. real release | Real release | a clip that is a track of a real release keeps that release |
| `content_album` | 3. unidentified source | Unidentified sound bites | an unidentified clip names no source, so it never gets an album of its own |
| `content_album` | 4. grouping shape | Non-music grouping shape, Non-music content | a source's own album from three distinct clips, else its class's shared album |
| `content_credit` | 1. readable credit | [no artist] sound-effects releases | a "[no artist]" release takes its series or label as a readable artist |
| `content_credit` | 2. show or film | Film and TV clip credit | a clip is credited to its show or film |
| `content_credit` | 3. credited name | Credited name or performer, Album artist of a joint track credit | the release's own credit |
| `content_date` | 1. real release date | Real release | a real release's own first release date |
| `content_date` | 2. grouping date | Non-music grouping date | a single source's first year, else no date (stale dates and original-date frames cleared) |
| `content_date` | 3. album write | Compilation frames on an album write | original-date frames follow the grouping's date |
| `genre` | 1. content class genre | Comedy genre, Non-music content | Comedy for comedy clips, the class's genre for the other groupings |
| `genre` | 2. catalog genre | Catalog genre | the sourced genre of a music track |

**Narrow album rules.** In the `release` decision's tier 4, each narrower rule refines a general
rule:

- *Single and VA compilation, unorderable* (`album_choice_unordered_single_compilation`), *Single
  before a soundtrack of edits* (`album_choice_soundtrack_edit_single`) and *Single in a composer
  soundtrack's month* (`album_choice_same_month_composer_soundtrack`) over *Single and soundtrack
  the day cannot order* (`album_choice_unordered_single_soundtrack`);
- *Single and soundtrack the same day* (`album_choice_same_day_single_soundtrack`) after *Lead
  single before its soundtrack* (`album_choice_lead_single_before_soundtrack`);
- *Single before a hits collection* (`album_choice_single_before_hits_collection`) and *Single and
  hits collection, unorderable* (`album_choice_unordered_single_hits_collection`) after *New song
  on a hits collection* (`album_choice_hits_collection_debut`);
- *Remix on a hits collection* (`album_choice_collection_remix`) after *New recording on a
  collection* (`album_choice_collection_new_recording`);
- *Album years after the single* (`album_choice_single_much_later_album`) after the singles rule,
  *Single later on an album* (`album_choice_single_later_album`);
- *Soundtrack song added on a reissue* (`album_choice_reissue_soundtrack_song`) over *Album edition
  after a soundtrack* (`album_choice_va_original_album_edition`);
- *Independent debut replaced later* (`album_choice_independent_debut`) beside *Act's own demo
  album* (`album_choice_demo_album`).

**Named rules.** The precedence also names these rules, some of them without a setting:

| Name | Setting | What it is |
|---|---|---|
| Single later on an album | `album_choice_single_later_album` | A single takes the act's later album. |
| Soundtrack or compilation original | `album_choice_va_original_later_album` | A soundtrack or compilation original until an artist album carries the song; on a write, a Various Artists album keeps its compilation frames. |
| Fingerprint names another act | `identity_fingerprint_conflict` | The fingerprint identity check. |
| Stereo re-recordings | `stereo_rerecording_signal` | A stereo copy of a mono-era hit is a re-recording. |
| Album artist of a joint track credit | `album_artist_joint_track_credit` | An artist album's album artist is the release's own credit. |
| Artist album left as Various Artists | `album_artist_various_on_artist_album` | An artist album's credit over a raw Various Artists. |
| Reviewer values | `manual_value_convergence` | A reviewer's own album artist is written as given. |
| override | none | The spelling you picked for an artist in Artist names. |
| Artist names in your alphabet | `artist_names_alphabet` | An artist's name in your alphabet. |
| Artist name spelling | `artist_name_canonical_source` | The Plex artist's name, else MusicBrainz's. |
| Album artist convergence: spelling | `album_artist_convergence_spelling` | One act's spelling on the album's copies. |
| Film premiere dates | `album_date_film_premiere` | A premiere is no soundtrack date. |
| Album title source | `album_title_source` | The release's own title or its group's. |
| Contradiction audit recordings | `approved_contradictions_identity` | A direct fingerprint match between approved copies. |
| Taken file names | `tranche_filename_collisions` | A taken name: a duplicate or a numbered name. |
| Measured quality | none | The audio-quality factors in order. |
| Duplicate quality: remasters | `duplicate_copies_quality_remaster` | A remaster wins a measured tie. |
| Location priority | none | The location priority and its ties. |
| Representative covers: kinds | `representative_cover_kinds` | The representative cover kinds in order. |
| Tag preservation | none | Every frame a write does not manage stays byte for byte. |
| Real release | none | A clip that is a track of a real release. |
| Catalog genre | none | The sourced genre of a music track. |

**What the detector checks.** The detector checks 48 pairs: 36 pairs that can be precedence
conflicts and 12 that can be inert. Under the defaults 34 precedence conflicts are active; none is
inert and none unresolvable.

- **Precedence conflicts** that the settings allow, each with its winner and an example:
  - *Song only on a foreign edition* (`album_choice_foreign_edition_album`) and *B-side first on a
    bonus disc* (`album_choice_bonus_disc_b_side`) against *Longer take*
    (`album_choice_longer_take`) and *Ruled edition with another recording*
    (`album_choice_edition_recording`): Jet "Hey Kids";
  - *Single and soundtrack the day cannot order* and *Single and VA compilation, unorderable*:
    "Santa Baby";
  - *Single and soundtrack the day cannot order* and *Single before a soundtrack of edits*: "Word
    Up";
  - *Single in a composer soundtrack's month* and *Single and soundtrack the day cannot order*:
    Blondie;
  - *Hits collection's bonus disc* (`album_choice_hits_bonus_disc`) against *Song only on an
    edition* (`album_choice_edition_only_release`) or *Bonus-track album*
    (`album_choice_bonus_track_album`) set to `review`: Crowded House;
  - *Title song on a composer's soundtrack* (`album_choice_title_song_soundtrack`) and *Film
    soundtrack by one composer* (`album_choice_film_composer_soundtrack_artist`): "Goldfinger";
  - *Act billed shorter than Plex* (`artist_name_release_billing`) and the Plex name, *Artist name
    spelling* (`artist_name_canonical_source`): Nilsson;
  - *Band's preferred spellings* (`artist_name_preferred_spellings`) and *Orchestra in the album
    artist* (`album_artist_accompaniment_credit`): 98°;
  - *Radio edit of a collection's later track* (`album_choice_radio_edit_collection`) against
    *Radio edit on a collection* (`album_choice_radio_edit_recording`) and *Ruled edition with
    another recording*: radio edits;
  - *Joint album's album artist* (`album_artist_joint_album`) and *Orchestra in the album artist*:
    a joint album of Frank Sinatra and Count Basie;
  - *Representative covers: film or TV tie-ins* (`representative_cover_tie_in`) and the cover-kind
    order, *Representative covers: kinds* (`representative_cover_kinds`): Tru Calling;
  - *Compilation frames on an album write* (`album_write_original_frames`) and the Various Artists
    originals policy, *Soundtrack or compilation original* (`album_choice_va_original_later_album`):
    a Various Artists original keeps its frames;
  - *Fuller date no source contradicts* (`album_choice_uncontradicted_precise_date`) and *Release
    date sources* (`album_choice_date_source_order`): "September";
  - *Only a later CD catalogued* (`album_choice_reissue_only_catalog_date`) and *Release date
    sources*;
  - *MusicBrainz date that looks wrong* (`album_choice_implausible_musicbrainz_date`) and *Release
    date sources*: Breakaway;
  - *Length and fingerprint over tags* (`album_choice_length_fingerprint_identity`) over
    *Machine-renamed file name* (`album_choice_machine_renamed_file_name`) and over the fingerprint
    identity check, *Fingerprint names another act* (`identity_fingerprint_conflict`): Taylor
    Hicks;
  - *Long version on an LP and a 12-inch* (`album_choice_long_version_lp`) and *Long version*
    (`album_choice_long_version`): After the Fire;
  - *Approved copies in album rips* (`approved_copy_album_rips`) and *Approved copies a later
    decision contradicts* (`approved_copy_contradictions`): album rips;
  - *Longer tape rips* (`approved_longer_copy_no_fingerprint`) and the aligned identity,
    *Contradiction audit recordings* (`approved_contradictions_identity`): tape rips;
  - *Independent debut replaced later* and *Act's own demo album*: Vanilla Ice;
  - *Soundtrack song added on a reissue* and *Album edition after a soundtrack*: Boyz II Men;
  - *Outtake on a remaster* (`album_choice_remaster_outtake_date`) and *Song only on an edition*:
    Robin Trower;
  - *Approved regional twins* (`approved_regional_twins`) and *Another region's title*
    (`album_choice_regional_title`): regional twins;
  - *Retitled reissue* (`album_choice_retitled_reissue`) and *Album title from the original
    edition* (`album_title_original_edition`): best-known titles;
  - *Repeated titles* (`title_repeat_suffix`) against a reviewer's value as given, *Reviewer
    values* (`manual_value_convergence`): Saint Stephen;
  - a same-audio holder of a taken name, *Taken file names* (`tranche_filename_collisions`),
    against *Repeated titles*: a duplicate, never numbered;
  - a reviewer's value against the album convergence, *Album artist convergence: spelling*
    (`album_artist_convergence_spelling`): The Go-Go's;
  - the Library's majority against the preferred-spelling order (active under
    `library_majority`);
  - *Stereo re-recordings* (`stereo_rerecording_signal`) against the singles policy, *Single later
    on an album*;
  - non-music content:
    - *Personal recordings* (`content_personal_recordings`) against *Non-music grouping shape*
      (`content_grouping_shape`): a personal recording goes to the private grouping;
    - *Unidentified sound bites* (`content_unidentified_artist`) against *Non-music grouping
      shape*: unidentified clips stay on the shared album as "[unknown]";
    - *[no artist] sound-effects releases* (`content_no_artist_credit`) against *Album artist of a
      joint track credit* (`album_artist_joint_track_credit`): a "[no artist]" sound-effects
      release takes its label;
    - *Film and TV clip credit* (`content_clip_credit`) against *Credited name or performer*
      (`album_choice_credited_name`): Caddyshack, not Bill Murray;
    - *Non-music grouping date* (`content_grouping_date`) against *Compilation frames on an album
      write*: a no-date grouping also clears the original-date frames.
- **Inert settings**, which another setting switches off:
  - *Song only on a foreign edition* while Various Artists originals are kept;
  - *Single and soundtrack the same day* without *Lead single before its soundtrack*;
  - *Song only on an edition* without *Bonus-track album*;
  - *Single before a hits collection* and *Single and hits collection, unorderable* without *New
    song on a hits collection*;
  - *Remix on a hits collection* without *New recording on a collection*;
  - *Album years after the single* without the singles rule;
  - *Title song on a composer's soundtrack* while *Film soundtrack by one composer* is Various
    Artists;
  - *Closest album version titled a remix* (`album_choice_near_match_remix_title`) while *Soundtrack
    mix close to the album version* (`album_choice_near_match_mix`) is `own_release`;
  - *Album title from the original edition* while `album_title_source` is `release_group_title`;
  - *Single in a composer soundtrack's month* while *Lead single before its soundtrack* is
    `soundtrack`;
  - *Non-music grouping date* while *Non-music grouping shape* is `shared_albums`;
  - and *Non-music grouping shape*, *Non-music grouping date*, *Comedy genre*
    (`content_comedy_genre`), *Unidentified sound bites*, *[no artist] sound-effects releases*,
    *Personal recordings* and *Film and TV clip credit* without detection, while *Non-music
    content* (`content_class_detection`) is `off`.
- **Unresolvable configurations**: a preferred-spelling cycle or chain, one variant given two
  preferred spellings, and a preferred spelling that names the other's billing form against *Act
  billed shorter than Plex*.

**Saving and deciding.** `settings.update`, the desktop's Save and a profile import refuse a change
that introduces an unresolvable conflict. At decision time research and the spelling audits follow
the precedence and record `rule_conflict` evidence (both rules and the winner, weight 0, so it
changes no score) with the informational mark `two rules disagreed; the precedence decided
(rule_conflict) v1`.

| Setting (default) | Alternatives |
|---|---|
| `rule_conflict_updates` (`refuse_unresolvable`) | `warn_only`: every change is saved; the unresolvable conflicts are listed with it and in Rule conflicts, and the first preferred spelling named wins. |
| `rule_conflict_evidence` (`record`) | `off`: the same decisions, without the evidence or the mark. |

## Limits

**Identity and fingerprints**

- **Machine-renamed names** (`album_choice_machine_renamed_file_name`). Only the first two AcoustID
  matches are read, and a folder must name the tags' song, act or album or be a chart folder of the
  tags' year; a file without either keeps its name. Research follows the tags under a built name;
  the rule never renames the file.
- **"Instrumental" names** (`album_choice_instrumental_file_name`). Only the words instrumental, a
  cappella and acapella count; lengths are not compared, so the hold waits for a listen in every
  case.
- **Name and tags** (`album_choice_name_tag_artist_conflict`). Only lengths are compared (one search
  per act); recordings of the same length by both acts, or an act MusicBrainz lacks, leave the
  conflict undecided, for Review. Full Auto writes a name/tags conflict only with the fingerprint's
  confirmation.
- **Library copies** (`album_choice_library_fingerprint_identity`,
  `album_choice_regional_twin_title`). Only copies whose metadata BeatNeat wrote or a reviewer
  verified, within ten seconds of the file's length and with stored fingerprints, count; at most
  200.
- **The library fingerprint check.** Copies within ten seconds of the file's length whose title
  names the song (the tags', the file name's or research's) are compared, at most 200; a copy's
  album settles only research's own leading proposal.
- **The fingerprint identity check** (`identity_fingerprint_conflict`). It needs the AcoustID
  matches Identification stored for the current fingerprint; the risk test needs library copies of
  the tags' song with fingerprints.
- **Twin decisions.** "No proven recording" means that no AcoustID match of the file names
  research's lead, so a library without AcoustID matches lets twins lead more often; their
  proposals are Review-only.
- **Duration mismatch.** The check compares the inventory's lengths. A file last inspected before
  MP3 lengths were counted from frames, without a Xing frame and with a first frame whose bitrate
  is higher than the stream's average, can be held until it is scanned again.

**Singles and soundtracks**

- **Dates of singles and soundtracks** (`album_choice_lead_single_before_soundtrack`,
  `album_choice_same_day_single_soundtrack`). The lead-single rule needs MusicBrainz dates of the
  single and the soundtrack. Only two full dates of one day are "the same day"; a month tie is the
  unordered single/soundtrack rule's case, and a tie at the year waits for Review. A soundtrack
  known only from the file's tags is not ordered.
- **Composer credits** (`album_choice_composer_soundtrack_artist`). The rules read release credits,
  not composer relationships: under `album_choice_composer_soundtrack_artist` = `release_credit` any
  soundtrack credited to someone other than the song's artist takes that credit (Supertramp on
  Magnolia would take Aimee Mann).
- **Credit names** (`album_choice_several_name_soundtrack_artist`). MusicBrainz's credit names are
  stored for recordings fetched or cached again since the credit names were kept; a recording cached
  earlier (up to `musicbrainz_fixed_id_cache_days`, 180) keeps only the joined credit. A credit that
  begins with the performer and continues with "and The ...", "& The ..." or "with ..." then stays
  as it was and is marked for Review.
- **Film or stage** (`album_choice_film_composer_soundtrack_artist`). The film-composer rule reads
  only release credits and titles: a soundtrack whose title names neither a film nor a stage show
  goes to Review, and a stage show's cast album titled like a film's soundtrack may take the
  composer (Review confirms it).
- **Split soundtracks** (`album_choice_split_soundtrack`). Two credited names are read as a singer
  and a composer; a score of two composers whose tracks credit each alone is split the same way.
  Choose Various Artists for such a library.
- **Lead acts** (`album_choice_va_soundtrack_lead_act`). The rule needs the track credits of the
  soundtrack's earliest release; a soundtrack whose lead act shares tracks evenly with another has
  none.
- **Concept albums** (`album_choice_concept_album`). Two or more credited names, or one with a title
  that names the work; a concept album credited to one writer under a plain title ("Jeff Wayne") is
  not seen.
- **Score cues** (`album_choice_score_cue_soundtrack`). The score album must be a soundtrack
  credited to the recording's act of the same film (or titled as a score); a score album typed as a
  plain Album is not seen.
- **BBC recordings** (`album_choice_bbc_session_soundtrack`). Only the same MusicBrainz recording on
  a BBC-titled album of the act counts; the year is counted from the release groups' first dates.

**Collections and editions**

- **Hits collections and new recordings** (`album_choice_single_before_hits_collection`,
  `album_choice_collection_new_recording`). These rules need the act's single, collection and the
  fingerprint's recording in MusicBrainz; a recording MusicBrainz files only on a later album, or
  never linked to its collection, keeps research's answer.
- **Single titles** (`album_choice_single_title_clash`). The rule knows the act's albums that
  MusicBrainz or a catalog names.
- **Best-of debuts** (`album_choice_debut_best_of_album`). Only an LP for which the opened
  recordings show no earlier album, with half of its earliest edition's first-release dates known; a
  debut whose tracks MusicBrainz links to earlier singles more than a year before stays a
  collection.
- **Debut singles collections** (`album_choice_debut_singles_collection`). Pre-LP era LPs (to 1966)
  that are the earliest album of the act among the opened recordings; an earlier album that
  MusicBrainz links to no recording of the song is not seen, so the mark waits for Review.
- **Albums before the single** (`album_choice_album_before_single`). Only compilation-typed albums
  under plain titles; a plain album dated before the single is the album already.
- **Themed albums** (`album_choice_themes_collection`). "Themed" is read from the fingerprint naming
  the album's track (the act's own recording) or from theme words in the title (themes, western,
  film, TV and similar); a Compilation-typed themed album also needs the theme words. A hits
  collection whose track the fingerprint names but which carries a collection title stays a
  collection.
- **Demo albums** (`album_choice_demo_album`). "The same songs" compares the two groups' first
  editions' titles (half of the demo's songs); without readable tracklists the demo stays the album.
- **Remixes on collections** (`album_choice_collection_remix`). A remix whose title, disambiguation
  and releases do not say so (The Four Seasons' "December '63", 1988) is judged as a new recording
  only through the new-recording rule (the recording the fingerprint names, first released on the
  collection).
- **Remix albums** (`album_choice_remix_album`). A remix file is read from its title, its file name
  or the recording's disambiguation; a file named with the remix in brackets meets the file-name
  gate, which can drop the remix recording before the rule runs.
- **Repackages** (`album_choice_repackage_release`). An EP is judged by MusicBrainz's first-release
  dates of its tracks (one cached browse); an LP only by Discogs (its Compilation format or a budget
  label of the built-in list). A budget label that also issued originals keeps them from proving an
  album: the single stays.
- **Edition-only releases** (`album_choice_edition_only_release`). A later edition is proposed only
  when MusicBrainz's original-era tracklist of the album is known and does not list the song, only
  for a recording the fingerprint names, and only when research would otherwise propose nothing.
  - An edition is never taken for a proposal with any other release flag, against a catalog's proof
    that the song is on the album's original tracklist (Rozalla "Everybody's Free": only
    MusicBrainz's editions miss it), for a duet partner's album, or when an opened recording shows
    the act released the song elsewhere no later.
  - A bonus-track lead takes an edition of a later year only when the album's original-era
    tracklist is known and lacks the song (Poe "Angry Johnny" stays on the 1995 album "Hello").
  - Without these guards, remasters that MusicBrainz links only to deluxe editions would be lifted
    (The Who "Let's See Action" on the 2023 "Who's Next : Life House", Tina Turner on a 2015
    "Private Dancer").
  - A single or B-side that MusicBrainz does not link to the song's recordings stays unseen, so
    Full Auto leaves the edition for Review. The edition's title is MusicBrainz's release title.
- **Foreign editions** (`album_choice_foreign_edition_album`). The rule needs the album's dated
  editions with countries; an undated or countryless edition carrying the song leaves the Various
  Artists original.
- **Special-edition B-sides** (`album_choice_bonus_disc_b_side`). Only the same recording on a disc
  after the first of an edition of another album of the act, dated before the collection, counts.
- **Bonus discs** (`album_choice_hits_bonus_disc`). The rule needs the release group's editions with
  disc numbers; the song's take must appear on no first disc of any edition.
- **Countries** (`album_choice_debut_edition_country`). The rule needs the act's MusicBrainz country
  (its own or its area's) and the albums' editions' countries, and compares albums of the same year
  only.

**Versions**

- **Versions.** The accuracy engine knows a version by its title's qualifiers, MusicBrainz's release
  types and, when the cached recording carries it, its disambiguation; by lengths (12 s, the same
  take within 2 s) and by first-release years (5). An unlabelled re-recording of the same length
  that MusicBrainz files as one recording with the original, or an AcoustID mislink that names the
  original, is not told apart (Paul Revere & Mark Lindsay's 1980s re-recording of "Kicks"). An edit
  takes its parent album, so a shorter different version (the Chef Aid "Bubblegoose") still takes
  the album of the longer one.
- **The engine's reach.** The engine reads only the recordings that research's searches and the
  fingerprint name; a song MusicBrainz lacks, or whose album is on a recording neither names, keeps
  research's answer. The Discogs proof addresses the pre-LP releases MusicBrainz lacks.
- **Longer takes** (`album_choice_longer_take`). The shorter take is known only from catalog tracks
  with a length (Apple Music); an album whose catalog lists no length, or a MusicBrainz album of
  another recording of the song, is left to the engine's version identity.
- **Near-match mixes** (`album_choice_near_match_mix`). The rule needs a Library copy of the album
  version with a stored fingerprint within ten seconds of the file's length; a copy that is not
  approved names only an album research proposes too. MusicBrainz recordings carry no fingerprints,
  so a mix without such a copy keeps research's answer.
- **Soundtrack re-recordings** (`album_choice_soundtrack_rerecording`). Both recordings must be
  among the opened ones; research often opens only the take the fingerprint names, which already
  gives the right album. An acoustic or live take is read from its title, disambiguation or
  releases.
- **Later hits compilations.** A compilation is "later" by the file's tag or chart folder year, the
  decade its title names, or another proposal; without any of these it is not marked.

**Credits and spellings**

- **Bands** (`album_choice_band_credit`). Only MusicBrainz's "member of band" relationships count; a
  singer whose bands MusicBrainz does not list, or a band recording that neither the fingerprint nor
  the band search (one search per band, at most two bands) finds, is not judged. The lookup and
  searches cost up to five MusicBrainz requests for a triggered track, cached for the fixed-ID cache
  period.
- **Duets.** The duet rules need the recording's credit to name its artists separately (the cached
  artist identities); a duet credited as one name is judged as one act.
- **Same-day duets** (`album_choice_same_day_duet_albums`). Only albums credited to one singer alone
  and a single credited to two or more names count; without such a single the duet rule decides.
- **Soloists** (`album_choice_solo_single_band_tag`). The soloist's recording must be named by the
  fingerprint or opened by search; a band tag on a song the band also recorded earlier keeps the
  band.
- **Credited names** (`album_choice_credited_name`). A credited-as name is one with no word of three
  letters in common with the artist's own name; a credit that MusicBrainz gives only as the joined
  credit (an old cache entry) is not marked.
- **Split singles** (`album_artist_split_single`). Only a credit that joins the acts with " / "
  counts; a split single MusicBrainz credits to one act or to Various Artists is not seen.
- **Other acts and related acts.** The other-act check compares names: a cover the file correctly
  credits to another act under an alias MusicBrainz does not list is held for Review, and an act
  whose tags name only a composer is not judged. The album-artist-variant check compares words, so
  a related act with an unrelated name (a member's solo name) is not detected.
- **Album spelling.** The majority of the release group's written copies decides, else the
  Library's copies with the album title key and a related album artist; an act renamed beyond
  shared words ("LFO" / "Lyte Funkie Ones") is not related.
- **File-name spellings.** A credit is respelled only within one letter (two from nine letters on)
  of one Library or Plex spelling; a credit of four letters or fewer is never respelled.

**Dates and titles**

- **Date sources** (`album_choice_date_source_order`). A reused proposal (an earlier run of the same
  file) keeps the catalogs' rule; MusicBrainz's month and day still need a catalog's corroboration
  to be written.
- **LP years** (`album_choice_reissue_only_catalog_date`). The original year comes from the file's
  own tags of the same album or from a catalog; MusicBrainz's release formats are not read.
- **Regional and retitled titles** (`album_choice_regional_title`, `album_choice_retitled_reissue`).
  Only the editions that carry the file's recording are counted; an album whose regional editions
  MusicBrainz files in separate groups is not judged; a regional title needs known countries.

**Covers**

- **Cover country** (`artwork_original_country_front`). Only Cover Art Archive fronts of MusicBrainz
  editions have a country; store, Discogs and representative covers are judged without it.
- **Kept rows' covers** (`reviewed_cover_replace_on`). Another edition's cover is known only from
  the pin's `replace_reason`; without one, only the same picture at another size is recognised.

**Accuracy evidence**

- **Discogs data.** The proof needs the Discogs catalog on (`discogs_search_enabled`) with its
  token, and Discogs' master search must have found the act's masters of the song; an act that
  Discogs names otherwise (a band "and his Orchestra", a pseudonym) is not matched. A complete
  proof needs the main release read (its formats, label and catalog number), which costs a lookup;
  from cached data alone (`discogs_release_proof_requests` = `0`) no proof is complete, so Full
  Auto's automatic route never writes one. A master's year is its earliest release's, so a first
  issue abroad can make a single a year early. An LP master whose tracklist was not read only marks
  the single for Review.
- **Promotional pressings** (`album_choice_promo_release`). Only Discogs' format descriptions name a
  promotional pressing; MusicBrainz's Promotion status never counted. A promotional single that
  MusicBrainz marks Official is not recognised.
- **The credit model.** It needs the fingerprint's recordings of the song in MusicBrainz: a
  composer-credited file whose recording MusicBrainz lacks keeps its credit. Work relationships are
  read from the cache unless `credit_model_work_lookups` is `fetch`, so until requests fill the
  cache the cue comes from the tags or the classical list. A performer who recorded under a
  pseudonym that is also the file's composer tag reads as the composer: "Georgia Bill - Georgia
  Rag", whose fingerprint's recording credits Blind Willie McTell (the 1931 Okeh 78 was issued as
  Georgia Bill), takes MusicBrainz's credit of the recording, for Review. A duet or cast credit is
  written as MusicBrainz credits the recording (`featured_artist_policy` applies).

**Approved copies and Identification**

- **Approved contradictions** (`approved_copy_contradictions`). Copies are grouped by song (title
  and primary act) before their recordings are compared; a copy whose title the decision spells
  otherwise is not seen.
- **Identification.** Proposals from the AcoustID path do not apply the soundtrack credit rules or
  the duet rule; Deep Research's proposals are the ones these settings govern.
- **Reused proposals.** Proposals of a byte-identical copy are reused as they were; a copy
  researched under an older resolver carries that resolver's stamp.
