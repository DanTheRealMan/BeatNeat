<a id="album-choice-0773"></a>
<a id="release-rules-0777"></a>
# Rules, settings and Full Auto

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [The original-release policy in brief](the-original-release-policy-in-brief.md) · Next: [What counts as the act's album](what-counts-as-the-acts-album.md)

Every rule of the release policy is a setting with a default, so a library can follow its own
curation policy. This part explains what all the rules have in common; the topics below give each
rule.

- **Where they are.** Settings, below the featured-artist rows: the album-choice rows
  first, then the release rules, the accuracy engine and the accuracy evidence, then the further
  curation rules and the rule-conflict rows, and below them the non-music content rules and the
  remaining curation rules. Three cover rules sit in
  Settings > Covers and art with the representative covers: the original country's front
  (`artwork_original_country_front`), a kept row's cover (`reviewed_cover_replace_on`) and tie-in
  covers (`representative_cover_tie_in`); see [Artwork](artwork-and-covers.md#artwork-discovery-and-embedding) and
  [Covers](../album-choice-rules/covers.md#covers).
- **Explained.** Each setting's explanation (F1 or its info button in Settings, and
  [Settings in detail](../business-logic.md#settings-in-detail)) says what the rule decides, what every choice does,
  one real example and how it works with the neighbouring rules.
  [Every rule and its setting](../album-choice-rules.md#every-rule-and-its-setting) maps every rule
  to its setting, default, alternatives and example.
- **Checked for conflicts.** Every rule is registered in the rule-conflict detector
  ([rule conflicts](rule-conflicts-and-precedence.md)).
- **Researched again.** A value other than a rule's default adds a segment to the research stamp,
  so unsettled research runs again; each set of rules re-researches only the saved runs it can
  change ([research stamps](how-deep-research-works.md#research-stamps-resolver-versions-and-re-research)).
- **Evidence that cannot decide.** Evidence that cannot settle a rule (a single and a soundtrack of
  one date at the precision both share; a soundtrack credit that may name one act or several)
  sends the track to Review with its marker.
- **Manual decisions.** A reviewer's approval is written as it stands.
- **Few added lookups.** A rule adds one cached MusicBrainz lookup only where it needs it: an
  edition browse for a best-of debut, one search per act for a name/tags conflict, a release
  lookup for a Various Artists soundtrack, a dated-editions browse for a cover's country, at most
  two band-membership lookups where a fingerprint or an opened recording names a soloist, and the
  act's country (from the cached band-membership lookup) for albums of two countries.

**Results that wait for Review.** Many defaults below say "for Review". These also wait for a
reviewer whatever the evidence:

| Rule | What waits |
|---|---|
| Song only on an edition (`album_choice_edition_only_release`), band credit (`album_choice_band_credit`) | the proposal |
| Duet without the primary artist's album (`album_choice_duet_without_primary_album`) | its `review` choice |
| Best-of debut (`album_choice_debut_best_of_album`), Various Artists soundtrack's lead act (`album_choice_va_soundtrack_lead_act`), name/tags conflict (`album_choice_name_tag_artist_conflict`) | the proposal; the conflict when undecided |
| Solo single tagged as the band (`album_choice_solo_single_band_tag`), same-day duet albums (`album_choice_same_day_duet_albums`) | the proposal; the duet rule's review choice |
| Debut singles collection, machine-renamed file name, instrumental file name | the proposal |
| Unordered single and hits collection, albums of two countries, unordered single and compilation, album before the single | their review choices |
| Near-match mix (`album_choice_near_match_mix`) | an album only an approved copy carries |
| Hits collection's bonus disc (`album_choice_hits_bonus_disc`), soundtrack re-recording (`album_choice_soundtrack_rerecording`) | their review choices, and a re-recording's take that fingerprint and length cannot tell apart |
| A later Various Artists hits, budget or reissue compilation as the lead | the proposal |
| Duration mismatch (`duration_mismatch_hold`) | the whole track |

**Full Auto.** Full Auto never writes a much later album that a single's recording reached under
the default of `album_choice_single_much_later_album`. It reads a few rule settings when it writes;
when one of these is not its default it is bound into the Full Auto preview, so a changed value
needs a new preview ([Full Auto and the album
choice](../album-choice-rules.md#full-auto-and-the-album-choice)):

| Bound setting | What Full Auto writes with it |
|---|---|
| [`album_choice_single_much_later_album`](settings/albums.md#setting-album-choice-single-much-later-album) | whether a much later album may ever be written |
| [`album_choice_charity_ensemble`](settings/albums-compilations.md#setting-album-choice-charity-ensemble), [`album_choice_charity_ensemble_names`](settings/albums-compilations.md#setting-album-choice-charity-ensemble-names), [`album_choice_duet_credit_order`](settings/albums.md#setting-album-choice-duet-credit-order), [`artist_name_preferred_spellings`](settings/names.md#setting-artist-name-preferred-spellings) | the album artist, the credit order and the artist spelling |
| [`album_artist_accompaniment_credit`](settings/names.md#setting-album-artist-accompaniment-credit), [`album_choice_credited_name`](settings/names.md#setting-album-choice-credited-name), [`approved_album_spelling`](settings/albums-compilations.md#setting-approved-album-spelling) | the album artist and the album title spelling |
| [`reviewed_cover_replace_on`](settings/covers.md#setting-reviewed-cover-replace-on) | whether a kept row's cover is replaced |

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [The original-release policy in brief](the-original-release-policy-in-brief.md) · Next: [What counts as the act's album](what-counts-as-the-acts-album.md)
