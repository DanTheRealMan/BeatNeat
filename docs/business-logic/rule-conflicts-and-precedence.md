<a id="rule-conflicts-0795"></a>
# Rule conflicts and precedence

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Approved copies, twins and contradictions](approved-copies-and-twins.md) · Next: [Reviewer decisions](reviewer-decisions.md)

The rule settings let a library choose alternatives, and some combinations would let two rules
disagree on one track. The rule-conflict detector (`application/rule_conflicts.py`) finds such
configurations so the policy cannot be configured to conflict. It models the rules with one
precedence per decision ([Rule precedence](../album-choice-rules.md#rule-precedence)).

The desktop (Settings > Albums and releases > Rule conflicts and Review's `rule_conflict`
evidence) names each rule by its Settings label, and so does this section; the table at its end
gives each rule's setting. `settings.conflicts` and the `rule_conflict` evidence written from
0.8.36 on name the rules the same way, with each rule's setting key in `settings.conflicts`.
Evidence stored before keeps its old text; the desktop shows rule names for both.

| Decision | Precedence (the first wins) |
|---|---|
| The release | Identity, then the recording's own first release (*Longer take*, *Ruled edition with another recording*), then the edition rules (*Song only on a foreign edition*, *B-side first on a bonus disc*, *Hits collection's bonus disc*, *Song only on an edition*), then the narrower album rules (*Single and VA compilation, unorderable*, *Single before a soundtrack of edits*, *Single and soundtrack the same day* ...), then the general ones |
| The artist spelling | Your own pick (Tools > Artist names), then the preferred spelling (*Band's preferred spellings*), the name in your alphabet, the release billing (*Act billed shorter than Plex*) and the Plex name (*Artist name spelling*); the plain album artist (*Orchestra in the album artist*) is spelled by them |
| The album artist | Cast albums, then *Title song on a composer's soundtrack* over the film composer (*Film soundtrack by one composer*) |
| The date | The LP year (*Only a later CD catalogued*) over a precise uncontradicted date (*Fuller date no source contradicts*) over the source order (*Release date sources*) |
| Non-music content | Its own decisions: `content_album`, `content_credit`, `content_date`, `genre` |

Every place that spells an artist (Artist names, approvals, the album's spelling and the check of
approved copies) takes your own pick, else the preferred spelling, else the name in your alphabet
(only while that setting is on), else Plex's name and the rest: an artist with the pair "Тихий Лис =
Quiet Fox Collective" and the alphabet name "Tikhiy Lis" is written "Quiet Fox Collective", and
"Тихий Лис" when that is your own pick. With *The spelling most copies use* for an album's artist,
the copies decide instead of these rules, except for an artist whose spelling you picked yourself.

An approval recorded with the preferred spelling before you picked another one is not written: it
says so, and you approve the track again.

| What | Behaviour | Setting |
|---|---|---|
| Two rules the settings let disagree on one track (the pairs are listed below the table) | Listed by `settings.conflicts` and Settings > Albums and releases > Rule conflicts with the winner, the precedence and a real example. At decision time research and the spelling audits follow the precedence and record `rule_conflict` evidence (both rules, the winner), shown in Review | [`rule_conflict_evidence`](settings/albums-compilations.md#setting-rule-conflict-evidence) |
| A setting another switches off (listed below the table) | Listed as inert; *Song only on a foreign edition* steps back when Various Artists originals are kept, and *Hits collection's bonus disc* waits for Review when *Song only on an edition* or *Bonus-track album* asks for it | none |
| A configuration the precedence cannot decide (a preferred-spelling cycle or chain, one variant with two preferred spellings) | Refused by `settings.update`, the desktop's Save and a profile import (`refuse_unresolvable`), or saved and listed (`warn_only`) | [`rule_conflict_updates`](settings/albums-compilations.md#setting-rule-conflict-updates) |

**Two rules the settings let disagree on one track:**

- *Song only on a foreign edition* / *B-side first on a bonus disc* and *Longer take* / *Ruled
  edition with another recording*;
- *Single and soundtrack the day cannot order* and *Single and VA compilation, unorderable*;
- *Single and soundtrack the day cannot order* and *Single before a soundtrack of edits*;
- *Hits collection's bonus disc* and *Song only on an edition* or *Bonus-track album* set to
  review;
- *Title song on a composer's soundtrack* and *Film soundtrack by one composer*;
- *Act billed shorter than Plex* and the Plex name (*Artist name spelling*);
- *Band's preferred spellings* and *Orchestra in the album artist*;
- *Band's preferred spellings* naming a billing form against *Act billed shorter than Plex*;
- *Fuller date no source contradicts* and *Release date sources*;
- *Only a later CD catalogued* and *Release date sources*;
- *Radio edit of a collection's later track* against *Radio edit on a collection* / *Ruled edition
  with another recording*.

**A setting another switches off** (listed as inert):

- *Single and soundtrack the same day* without the artist single of *Lead single before its
  soundtrack*;
- *Song only on an edition* without the "not counted" of *Bonus-track album*;
- *Single before a hits collection* / *Single and hits collection, unorderable* without *New song
  on a hits collection*;
- *Remix on a hits collection* without *New recording on a collection*;
- *Album years after the single* without the singles rule (*Single later on an album*);
- *Title song on a composer's soundtrack* with *Film soundtrack by one composer* = Various Artists;
- *Song only on a foreign edition* while Various Artists originals are kept (*Soundtrack or
  compilation original*).

<details>
<summary>The rules above and their settings</summary>

| Rule | Setting | In short |
|---|---|---|
| Act billed shorter than Plex | [`artist_name_release_billing`](settings/names.md#setting-artist-name-release-billing) | The act's own billing name |
| Album years after the single | [`album_choice_single_much_later_album`](settings/albums.md#setting-album-choice-single-much-later-album) | An album years after the single keeps the single |
| Artist name spelling | [`artist_name_canonical_source`](settings/names.md#setting-artist-name-canonical-source) | The Plex artist's name, else MusicBrainz's |
| B-side first on a bonus disc | [`album_choice_bonus_disc_b_side`](settings/albums.md#setting-album-choice-bonus-disc-b-side) | A B-side first on a bonus disc |
| Band's preferred spellings | [`artist_name_preferred_spellings`](settings/names.md#setting-artist-name-preferred-spellings) | The band's preferred spelling |
| Bonus-track album | [`album_choice_bonus_track_album`](settings/albums.md#setting-album-choice-bonus-track-album) | A bonus track of some editions does not count |
| Film soundtrack by one composer | [`album_choice_film_composer_soundtrack_artist`](settings/albums.md#setting-album-choice-film-composer-soundtrack-artist) | A film soundtrack of one composer |
| Fuller date no source contradicts | [`album_choice_uncontradicted_precise_date`](settings/albums-compilations.md#setting-album-choice-uncontradicted-precise-date) | An uncontradicted fuller date is kept |
| Hits collection's bonus disc | [`album_choice_hits_bonus_disc`](settings/albums-compilations.md#setting-album-choice-hits-bonus-disc) | A hits collection's bonus disc |
| Lead single before its soundtrack | [`album_choice_lead_single_before_soundtrack`](settings/albums.md#setting-album-choice-lead-single-before-soundtrack) | A lead single before its soundtrack |
| Longer take | [`album_choice_longer_take`](settings/albums.md#setting-album-choice-longer-take) | A longer take takes its own first release |
| New recording on a collection | [`album_choice_collection_new_recording`](settings/albums-compilations.md#setting-album-choice-collection-new-recording) | A new recording on a collection |
| New song on a hits collection | [`album_choice_hits_collection_debut`](settings/albums-compilations.md#setting-album-choice-hits-collection-debut) | A new song on a hits collection |
| Only a later CD catalogued | [`album_choice_reissue_only_catalog_date`](settings/albums-compilations.md#setting-album-choice-reissue-only-catalog-date) | The original LP year when only a later CD is catalogued |
| Orchestra in the album artist | [`album_artist_accompaniment_credit`](settings/names.md#setting-album-artist-accompaniment-credit) | The album artist is the plain name |
| Radio edit of a collection's later track | [`album_choice_radio_edit_collection`](settings/albums.md#setting-album-choice-radio-edit-collection) | A radio edit takes the collection |
| Radio edit on a collection | [`album_choice_radio_edit_recording`](settings/albums.md#setting-album-choice-radio-edit-recording) | A radio edit is its own recording |
| Release date sources | [`album_choice_date_source_order`](settings/albums.md#setting-album-choice-date-source-order) | MusicBrainz wins a date disagreement |
| Remix on a hits collection | [`album_choice_collection_remix`](settings/albums.md#setting-album-choice-collection-remix) | A remix first on a hits collection |
| Ruled edition with another recording | [`album_choice_edition_recording`](settings/albums-compilations.md#setting-album-choice-edition-recording) | An edition with another recording yields to the recording's own first release |
| Single and hits collection, unorderable | [`album_choice_unordered_single_hits_collection`](settings/albums-compilations.md#setting-album-choice-unordered-single-hits-collection) | A single and its hits collection, unorderable: the single |
| Single and soundtrack the day cannot order | [`album_choice_unordered_single_soundtrack`](settings/albums.md#setting-album-choice-unordered-single-soundtrack) | A single and a soundtrack the day cannot order: the soundtrack |
| Single and soundtrack the same day | [`album_choice_same_day_single_soundtrack`](settings/albums.md#setting-album-choice-same-day-single-soundtrack) | A single and a soundtrack the same day |
| Single and VA compilation, unorderable | [`album_choice_unordered_single_compilation`](settings/albums-compilations.md#setting-album-choice-unordered-single-compilation) | A single and a VA compilation, unorderable: the single |
| Single before a hits collection | [`album_choice_single_before_hits_collection`](settings/albums-compilations.md#setting-album-choice-single-before-hits-collection) | A single before a hits collection |
| Single before a soundtrack of edits | [`album_choice_soundtrack_edit_single`](settings/albums.md#setting-album-choice-soundtrack-edit-single) | A single before a soundtrack of edits |
| Single later on an album | [`album_choice_single_later_album`](settings/albums.md#setting-album-choice-single-later-album) | A single later on the act's album: the later album |
| Song only on a foreign edition | [`album_choice_foreign_edition_album`](settings/albums-compilations.md#setting-album-choice-foreign-edition-album) | A song only on a foreign edition |
| Song only on an edition | [`album_choice_edition_only_release`](settings/albums-compilations.md#setting-album-choice-edition-only-release) | A song only on an edition |
| Soundtrack or compilation original | [`album_choice_va_original_later_album`](settings/albums.md#setting-album-choice-va-original-later-album) | A soundtrack or compilation original the act later released on an artist album: the first artist album |
| Title song on a composer's soundtrack | [`album_choice_title_song_soundtrack`](settings/albums.md#setting-album-choice-title-song-soundtrack) | A title song on a composer's soundtrack: Various Artists |

</details>

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Approved copies, twins and contradictions](approved-copies-and-twins.md) · Next: [Reviewer decisions](reviewer-decisions.md)
