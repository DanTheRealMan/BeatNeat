# Edits, longer takes, remixes and re-recordings

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Earlier albums, much later albums and reused proposals](earlier-and-later-albums.md) · Next: [Live albums](live-albums.md)

Research never moves a file onto another recording's release. An edit takes its song's parent
album, but a longer take, a long version, a remix, a soundtrack mix and an acoustic or live
re-recording each take the first release of their own recording. See [Edits, longer takes, remixes
and re-recordings](../album-choice-rules/edits-remixes-and-re-recordings.md#edits-longer-takes-remixes-and-re-recordings).

| Situation | Default | Setting |
|---|---|---|
| A single or radio edit of an album track | Scored on its own shorter recording while the parent album is proposed | [`album_choice_edit_album`](settings/albums.md#setting-album-choice-edit-album) (`EDIT_ALBUM_POLICY = "parent_album"`) |
| A file more than 1.5 times as long as the proposed recording | No edit of it: research lends it no identity, and no Full Auto route writes that recording's release unless the fingerprint names it ([much longer files](much-longer-files.md#much-longer-file)). Full Auto leaves a song with a length warning, an edit too, to you in Review | fixed (`MUCH_LONGER_FILE_RATIO = 1.5`, `domain/duration.py`) |
| A file from a remix or DJ-mix album more than 10 % longer than the album recording | An extended mix: it never gets the album automatically | fixed (ratio 1.10) |
| A different recording of the same song by the act 10 or more years after another | Marked as a later remake and ranked −0.35; a proposal 5 or more years after the act's first release, when the fingerprint names other recordings, is marked as a re-recording | fixed (`_LATER_REMAKE_YEARS = 10`, `_RERECORDING_YEARS = 5`) |
| A re-recording or later release proposed ahead of the original | The original the tag year or chart folder dates leads | [`album_choice_tag_year_original`](settings/albums-compilations.md#setting-album-choice-tag-year-original) |
| A longer or unedited take first released later elsewhere | Its own first release, not the album of the shorter take (Marvin Gaye "Grapevine", 5:02: *The Big Chill*) | [`album_choice_longer_take`](settings/albums.md#setting-album-choice-longer-take) |
| A long version | The single that carried it, else the compilation it first appeared on ("Der Kommissar"), for Review | [`album_choice_long_version`](settings/albums.md#setting-album-choice-long-version) |
| A long version on the act's same-year LP and on a 12-inch single "from the LP" | The LP (it refines the long-version rule) | [`album_choice_long_version_lp`](settings/albums.md#setting-album-choice-long-version-lp) |
| A soundtrack mix whose fingerprint is close to, but does not match, the album version (Chromaprint bit error about 0.15-0.30, similar length) | The album the version is closest to (Guns N' Roses "Knockin' on Heaven's Door": *Use Your Illusion II*, not *Days of Thunder*) | [`album_choice_near_match_mix`](settings/albums.md#setting-album-choice-near-match-mix) |
| The closest album version is one the album titles a remix (Fuel "Won't Back Down") | The near-match rule still takes that album (*Natural Selection*); the other-version mark is dropped | [`album_choice_near_match_remix_title`](settings/albums.md#setting-album-choice-near-match-remix-title) |
| A soundtrack edit whose full take was first a B-side | The B-side single, its parent (Roxy Music "Lover"), for Review | [`album_choice_edit_b_side_parent`](settings/albums.md#setting-album-choice-edit-b-side-parent) |
| A soundtrack original and the act's later acoustic or live re-recording | The original stays on the soundtrack, the re-recording takes its own album; held when fingerprint and length cannot tell them apart (Black Lab "Keep Myself Awake": the *Buffy* soundtrack; *Unplugged*, 2011) | [`album_choice_soundtrack_rerecording`](settings/albums.md#setting-album-choice-soundtrack-rerecording) |
| A remix first released on the act's single | The act's later remix album counts as the later album | [`album_choice_remix_album`](settings/albums.md#setting-album-choice-remix-album) |

An edition a rule names that carries another recording yields to the file recording's own first
release ([editions](editions.md)), and a radio edit is
a recording of its own ([hits collections](hits-and-career-collections.md)). The accuracy engine ranks a live,
remix, re-recorded or other-length version below the file's own recording
([accuracy engine](accuracy-engine.md#accuracy-engine-0779)).

## Recording signals: mixes, re-recordings and film premieres

Three signals tell recordings and dates apart where titles cannot. Research version 41
(`41-recording-signals-0797`) researches again the saved runs these signals can change.

| Signal | Rule | Setting |
|---|---|---|
| Fingerprint windows | A whole-file bit error rate cannot tell another mix, another recording and an edit apart. 15-second windows aligned at their best offsets classify a pair (`same_recording`, `same_take_other_mix`, `other_recording`, `edit_or_overlay`): the near match of the soundtrack-mix rule ([`album_choice_near_match_mix`](settings/albums.md#setting-album-choice-near-match-mix)) needs a same-take mix, the contradictions audit's identity uses the windows, and the hold memory reaches a copy whose windows all match | [`fingerprint_window_compare`](settings/identification.md#setting-fingerprint-window-compare) (on) |
| Stereo re-recordings | A stereo copy of a mono hit released before stereo is a re-recording: a stereo file (side signal within 30 dB of the mid) whose lead was first released before the stereo era is marked a re-recording and held for Review | [`stereo_rerecording_signal`](settings/identification.md#setting-stereo-rerecording-signal) (`hold`; `report`, `off`), [`stereo_era_first_year`](settings/identification.md#setting-stereo-era-first-year) (1958) |
| Film premiere dates | A film's premiere is no soundtrack album's date (for example *Pretty in Pink*): a Wikidata film or TV entity linked as the album dates nothing | [`album_date_film_premiere`](settings/albums-compilations.md#setting-album-date-film-premiere) (`ignore`; `allow`) |

**The contradictions audit** also reports `linked_recording_ids`: copies whose prints match although
they carry two MusicBrainz recording ids for one recording (for example "Hey Kids"); this is a
report only, with no setting. It lists `superseded_approvals` too (see
[the write path's accuracy rules](tags-and-names-a-write-produces.md#write-path-0797a)).

**Deferred research waiting for a fingerprint.** `library.fingerprint.missing` with
`deferred_stale` refreshes exactly the rows whose deferred research runs wait for a current
fingerprint (`va_first`: Various Artists first) and names `library.deep_research` with
`complete_deferred` as the next step.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Earlier albums, much later albums and reused proposals](earlier-and-later-albums.md) · Next: [Live albums](live-albums.md)
