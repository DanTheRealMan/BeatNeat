# Titles, track numbers and album frames

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Credits: album artist, duets, bands and spellings](credits.md) · Next: [Ranking safeguards: flagged releases and other acts' recordings](ranking-safeguards.md)

An album change writes the new release's title, track positions and date frames. Rules decide
which title a release goes by, which track number an edition gives, and how the compilation frames
of a file ripped from a compilation follow an album write. See [Titles, track numbers and album
frames](../album-choice-rules/titles-track-numbers-and-album-frames.md#titles-track-numbers-and-album-frames).

| Situation | Default | Setting |
|---|---|---|
| An album change and the track numbers | The new release's positions; when unknown, clear (default) or keep | [`album_change_track_numbers`](settings/albums.md#setting-album-change-track-numbers) (`release_or_clear` · `release_or_keep` · `keep`) |
| An original proposed on a later reissue | The track position from the original edition's tracklist (*Ladies' Night* 1/6) | [`album_choice_track_position_edition`](settings/albums-compilations.md#setting-album-choice-track-position-edition) |
| The original editions number the song differently | No track number (`track_position_ambiguous`) | [`album_choice_track_position_ambiguous`](settings/albums-compilations.md#setting-album-choice-track-position-ambiguous) |
| A proposal's album title | The release's own title, an edition qualifier removed ("Rated R", not the release group's "R") | [`album_title_source`](settings/albums.md#setting-album-title-source) |
| Release-group title against release title | The title printed on the decided original edition: look-alike characters normalized, another script's stylization read through the release group's title (*Psalm 69*), a same-year regional retitle following the original country (*Bridge of Spies*). The regional-title, retitled-reissue and twin-title rules keep their titles | [`album_title_original_edition`](settings/albums-compilations.md#setting-album-title-original-edition) |
| A file written under another region's title of the album | Keeps it | [`album_choice_regional_title`](settings/albums-compilations.md#setting-album-choice-regional-title) |
| An album reissued under another title | The title most of its editions are issued under, not always the original | [`album_choice_retitled_reissue`](settings/albums-compilations.md#setting-album-choice-retitled-reissue) |
| A regional album title whose library twin is written under another title | Retitled to the twin's title ("Breakdance" to "Breakin'") only when the same recording or fingerprint confirms the same song | [`album_choice_regional_twin_title`](settings/albums-compilations.md#setting-album-choice-regional-twin-title) |
| A single written as the album, titled like one of the act's albums | "&lt;title&gt; (single)" | [`album_choice_single_title_clash`](settings/albums.md#setting-album-choice-single-title-clash) |
| A file ripped from a compilation that an album write gave the artist album (Santana's *Abraxas* showing 1990 in Plex) | The write sets the original-date frames the file has (TDOR, TORY, originalyear; MP4 and Vorbis equivalents) to the album date and removes the compilation flag and a Various Artists album-artist sort, except on a Various Artists album. The preview and receipt list the frames before (`album_frames`), Undo restores the backup, and `library.stale_frames.audit` lists earlier writes still carrying such frames ([stale frames](tags-and-names-a-write-produces.md#stale-frames-rewrite-0796)) | [`album_write_original_frames`](settings/albums-compilations.md#setting-album-write-original-frames) |

Fixed title rules:

- **Catalog album titles.** A Wikipedia disambiguator in a Wikidata label is dropped: "Car Wash
  (soundtrack)" becomes "Car Wash" ("(album)", "(EP)", "(soundtrack)", "(mixtape)", qualified by a
  year, the act or "film"; `without_catalog_disambiguator`, `providers/wikidata.py`). Other
  catalogs' titles are the releases' own.
- Album spellings that differ only by look-alike characters are one title.
- `library.track_totals.audit` lists compilation track numbers left on album writes.

<a id="slash-medleys"></a>
## Medleys written with a slash

A title or file name that writes a medley with a slash ("Chicago / We Can Change the World",
"Medley: A / B", or a slash look-alike in a file name) and names the proposal as one of its songs
keeps its title, and so its file name, on every automatic route, with or without length evidence
(0.8.37). Each part must read as a title: "24/7" is no medley.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Credits: album artist, duets, bands and spellings](credits.md) · Next: [Ranking safeguards: flagged releases and other acts' recordings](ranking-safeguards.md)
