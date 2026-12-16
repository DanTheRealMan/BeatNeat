# Dates

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Credits: album artist, featured artists, duets, bands and joint credits](credits.md) · Next: [Titles, track numbers and album frames](titles-track-numbers-and-album-frames.md)

The date of the chosen release is MusicBrainz's date unless a rule finds it implausible or a source
adds a precision that no other source contradicts.

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Release date sources | MusicBrainz wins a date disagreement; the source order is a setting. | `album_choice_date_source_order` (`musicbrainz, catalog_consensus`) | `catalog_consensus` alone: catalogs agreeing on a nearby year win; any other disagreement holds the date for Review (a catalog original-date conflict). Any order of `musicbrainz`, `catalog_consensus`, `discogs`, `wikidata` (`wikipedia` is accepted), `apple` (`itunes`) and `deezer`, each once: the first source that dates the album wins, and a disagreement no listed source settles waits for Review. Empty: every disagreement waits for Review. |
| Fuller date no source contradicts | An uncontradicted fuller date of MusicBrainz's year is kept. | `album_choice_uncontradicted_precise_date` (`keep_precise`) | `first_source_precision`: the date keeps MusicBrainz's own precision; a year stays a year. |
| MusicBrainz date that looks wrong | MusicBrainz's date wins only when it looks plausible; otherwise the best reasonable date. | `album_choice_implausible_musicbrainz_date` (`best_reasonable`) | `musicbrainz`: MusicBrainz's earliest date wins every disagreement. |
| Only a later CD catalogued | The original LP year when the catalog lists only a later CD reissue. | `album_choice_reissue_only_catalog_date` (`original_lp_year`) | `catalog_date`: MusicBrainz's CD date is written. |
| Film premiere dates | A film's premiere is no soundtrack album's date. | `album_date_film_premiere` (`ignore`) | `allow`: its date counts like an album's, so the precise-date rule could write it as the fuller date. |
| — | An approved fingerprint twin's precise date fills a year-only lead of the same release. | `album_choice_twin_precise_date` (`fill_year_only`) | `off`: the proposal keeps its year; the twins' date is not used. |

A new mix's own date (`album_choice_new_mix_rerelease`) is under
[Edits, longer takes, remixes and re-recordings](edits-remixes-and-re-recordings.md); an
edition's or an outtake's date (`album_choice_later_main_edition_date`,
`album_choice_remaster_outtake_date`) under
[Editions](editions.md).

**Examples.**

- Tejas: 1976-11-29 (MusicBrainz and Apple), not 1977 (Wikipedia).
- "September": 1978-11-18, not MusicBrainz's bare 1978.
- Kelly Clarkson's Breakaway: 2004-11-30, not a lone "2003" edition.
- Christmas With Marty Robbins: 1967, not the 2001 CD.
- Pretty in Pink: 1986-01-29, the film's premiere, dates nothing.
- Paul Carrack's One Good Reason: 1987 becomes 1987-11-01, the approved twins' date.

<details>
<summary>How the date rules apply</summary>

- **The source order** (`album_choice_date_source_order`). The first source of the order that dates
  the album wins (MusicBrainz's own date, the catalogs' consensus, one catalog's), marked `release
  date from the first source of the date-source order v1`. MusicBrainz's date keeps the precision
  that the catalogs of its year corroborate; a catalog that disagrees on the month or day reduces
  nothing, and a date that is not MusicBrainz's falls to the catalogs' consensus.
- **The precise date** (`album_choice_uncontradicted_precise_date`). With no conflict, the fullest
  catalog date of MusicBrainz's year that begins with MusicBrainz's date, and that every date of
  that year agrees with, is written, marked `fuller release date from a source no other source
  contradicts v1`.
- **Plausible dates** (`album_choice_implausible_musicbrainz_date`). A promotional or placeholder
  date (`YYYY-01-01` without a country) gives way at once; a lone early edition that a catalog
  contradicts gives way to the next source. The proposal is marked "MusicBrainz's date looks wrong;
  the best reasonable date of the other evidence (rule: MusicBrainz date that looks wrong)".
- **The original LP year** (`album_choice_reissue_only_catalog_date`). When MusicBrainz's date is in
  the CD era (1983 or later) and an LP-era year at least ten years earlier comes from the file's own
  tags of the same album or from a catalog of the same album, that year is written alone (its day
  is unproven), marked `only a later CD reissue is catalogued; the original LP year is kept v1`.
- **Film premieres** (`album_date_film_premiere`). Wikidata marks a film or TV entity linked as the
  album (`album_kind` `film`), and the catalog evidence drops its date: a premiere neither
  corroborates nor refines the album's date.
- **Twins' dates** (`album_choice_twin_precise_date`). A lead of the same release dated by the year
  alone takes the twins' full date of that year, marked `a fingerprint twin's decision of the same
  release gives the precise release date v1`.
- **Placeholder dates** (no setting). MusicBrainz placeholder dates such as 1960-01-01 and
  1983-01-01 sort as their year, and proposals write them as the year. Apply writes the approved
  date exactly; the write transaction's durable authority compares it with the approval.
- **Precision** (no setting). A date precision that no catalog corroborates is reduced to the year;
  the written date stays what is proven.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Credits: album artist, featured artists, duets, bands and joint credits](credits.md) · Next: [Titles, track numbers and album frames](titles-track-numbers-and-album-frames.md)
