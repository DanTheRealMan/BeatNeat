<a id="the-release-rules-of-0777"></a>
# Ranking safeguards: flagged releases and other acts' recordings

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Hits collections, compilations and B-sides collections](hits-and-compilations.md) · Next: [Credits: album artist, featured artists, duets, bands and joint credits](credits.md)

Research's ranking can put a flagged release first: a bonus or later edition, a hits collection,
a remake, a reissue, or another act's recording found by its title. These safeguards keep such
releases below an original research found, and keep Full Auto from writing proposals that lack an
album or a date or that today's rules reject.

| Safeguard | Setting (default) | Alternatives |
|---|---|---|
| A flagged release ranks below an original research found. | `album_choice_flagged_release_rank` (`below_original`) | `research_order`: the flags only hold a proposal for Review; research's order stands, so the flagged release may stay first. |
| Another act's or another song's recording that the file and its fingerprint do not name is for Review only, below the file's own act. | `album_choice_other_act_recording` (`review_only`) | `as_ranked`: the match is ranked by its evidence like any recording, so it can lead Review and reach Full Auto's routes. |
| Full Auto leaves for Review a proposal that names another act or another performance than the file's name and title. | `full_auto_identity_mismatch` (`review`) | `write_confident_fields`: Full Auto's usual routes decide such a proposal like any other. |
| Full Auto approves no proposal without an album, no new album without its date, and no approval that keeps a file's empty album. | `full_auto_proposal_without_release` (`review`) | `identity_fields`: the identity route approves the confident title and artist and keeps the file's album, date and cover, so a file without an album stays without one. |
| A byte-identical twin's written values are carried only when today's rules accept them. | `written_twin_checks` (`todays_rules`) | `as_written`: a reviewer's approval of the twin is followed whatever today's rules say; a Full Auto twin still passes the value checks. |
| Full Auto leaves for Review an album artist that names a related act otherwise than the file's current one. | `full_auto_album_artist_variant` (`review`) | `write`: the planned album artist is written. |

The album-artist safeguard for featured guests (`album_artist_featured_credit`) is under
[Credits](credits.md).

**Examples.**

- Paul Simon's demo of "Slip Slidin' Away" on a 2004 remaster does not hide the 1977 single.
- A file named "08 The Clovers - Love Potion Number Nine.mp3" that research matched to Jewel
  Akens's recording is left for Review.
- A file of "Wrapped Around Your Finger" whose proposal is a live or instrumental performance the
  file's title and name do not mention is left for Review.
- A twin written to the compilation Ultimate Santana, or to the unproven Various Artists album
  Sounds of the Big Screen, is not carried to its byte-identical copy.
- A Deep Research proposal of the 1958 LP "Bo Diddley", flagged as a hits collection on its other
  editions, saved for the 1955 single "I'm a Man" before these rules: Full Auto holds it.
- Sibling tracks filed under "Jimi Hendrix" in Plex are not given "The Jimi Hendrix Experience" as
  album artist automatically.

<details>
<summary>How the safeguards work</summary>

- **Flagged releases** (`album_choice_flagged_release_rank`). When the proposal Review would show
  first carries a release flag, the best less flagged proposal of the same song by the same act
  leads, marked `leads because a flagged release ranked below it v1` (moderate), and the flagged
  ones rank below it with less confidence.
  - Severe flags: a later remake, a materially later album, a hits collection, an album before the
    act's single, a mislinked tracklist, a later album's bonus track, an earlier album of the song,
    an album part, another act's recording, a multi-artist hits or series compilation.
  - Mild flags: a bonus track of some editions, an undated or reissue-series edition, an earlier
    compilation debut, a catalog-only album.
  - Another edition of the same album, or another release of the same recording, shares a group or
    recording flag and is no alternative. A later or undated edition yields to the dated original
    edition of its album. A proposal that moves up from beyond the positioned ones is read first.
  - A single of the song that Review would not show (release confidence below 0.44) leads only
    against a severely flagged album dated after it (a hits collection, a remake, a much later
    album), marked `the song's only albums are later collections, remakes or bonus editions v1`
    (moderate). A collection the hits-debut or new-recording rule chose is never demoted.
  - A single counts as the song's album elsewhere only when the other album is not a later edition,
    not a declared live, demo or remix version, and less than 8 years later.
- **Other acts' recordings** (`album_choice_other_act_recording`). A Deep Research proposal that the
  fingerprint does not name, whose act is not the file's (by the tags, then the file name; generic
  names are skipped) or whose title is not the file's song, is dropped when the fingerprint names
  the file's recording. The comparison uses the lead credit and its MusicBrainz names and
  aliases. A featured guest alone does not identify the lead. A different song by the same
  artist gets a separate title warning. Either conflict without fingerprint leads costs 0.35
  of the overall confidence and ranks below every proposal of the file's own act and song.
  Both warnings require individual Review. Re-run research to reassess an older proposal.
- **Identity mismatches** (`full_auto_identity_mismatch`). Full Auto leaves for Review a proposal
  that its file name contradicts (`proposal_names_another_act`, with `identity_conflict`), or whose
  title names another performance than the file's title and name (an instrumental, karaoke, live,
  demo or acoustic version: `proposal_names_another_version`, with `version`). A saved automatic
  approval of such a proposal is not replayed either. The check does not apply to a byte-identical
  twin, which its own checks govern.
- **Proposals without a release** (`full_auto_proposal_without_release`). The track is held as
  `proposal_without_release`, with what is missing (the album or the date), and waits for Review.
  Without the safeguard, an identity-only approval of a file without an album writes only its album
  artist.
- **Written twins** (`written_twin_checks`). A twin's values, a reviewer's included, are carried
  only with an album and its date, without a hits or series compilation title, without a Various
  Artists album research did not find to be the song's original, and without research evidence that
  holds that release today.
  - The conflicts are `release_missing`, `compilation_album`, `unproven_various_artists_album` and
    `release_marker` (a hits collection, a remake, a bonus track, a disagreeing fingerprint and
    similar), and in Full Auto under `album_artist_featured_credit` = `primary_artist` also
    `featured_album_artist`. Research does not carry such a twin; Full Auto declines one carried
    before (`written_twin_rule_conflict`, with `rule_conflicts`).
  - The other twin conflicts are `va_album_track_artist` (a twin with the track artist as album
    artist on research's Various Artists original), `classical_va_excerpt` and
    `hits_compilation_album`.
  - Full Auto also declines a byte-identical copy whose twin was researched under other
    album-choice settings (`written_twin_policy_changed`).
- **Stale research** (no setting). Full Auto holds a Deep Research proposal saved before these
  safeguards that they may change (`research_predates_release_rules`, research again): a
  soundtrack credited to the act or a single taken as the album always (Les Misérables, Hercules),
  and any other proposal the safeguards may change (its act aside, which Full Auto's identity gates
  judge) when the approval writes its album.
- **Album artist variants** (`full_auto_album_artist_variant`). An album artist names a related act
  when one name's words contain the other's and they differ beyond spelling. Nothing is approved:
  the track is held as `album_artist_variant`, with the planned (`album_artist`) and the current
  album artist (`current_album_artist`), so an act's tracks are not split between two Plex
  artists.
- **Catalog-only leads** (no setting). A leading catalog-only album proposal gives way to a later
  proposal of a MusicBrainz release of the same album (by title key) by the same act, which is
  first in Review too: `a MusicBrainz release of the catalog-only album leads v1`.
- **Extra tracks** (no setting). "Making of", behind-the-scenes, interview, commentary,
  documentary, video, EPK and track-by-track titles are dropped as candidates unless the file's own
  title names such a word.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Hits collections, compilations and B-sides collections](hits-and-compilations.md) · Next: [Credits: album artist, featured artists, duets, bands and joint credits](credits.md)
