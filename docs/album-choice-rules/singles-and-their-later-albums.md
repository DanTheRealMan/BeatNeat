# Singles and their later albums

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Identity: which recording the file holds](identity.md) · Next: [Various Artists originals, soundtracks and cast albums](various-artists-originals.md)

A song first released as a single usually takes the act's later album. These rules set how much
later that album may be, when an EP or a repackage counts as the album, and how a single is written
when it is the album.

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Single later on an album | A song first released as a single that later appeared on the act's album takes that album. | `album_choice_single_later_album` (`later_album`) | `original_single`: an album more than the much-later boundary after the single is never the song's album, whatever a catalog proves. |
| — | The boundary of a much later album. | `album_choice_much_later_album_years` (`5`, 1-30 years) | Fewer years: more singles stay the album (at 1, an album two years after its single is already much later) and more album proposals wait for Review. More years: albums up to that many years after the single take the song as ordinary later albums. |
| Album years after the single | The act's album more than the boundary after the single keeps the single. | `album_choice_single_much_later_album` (`keep_single`) | `later_album`: the later album takes the song, marked `single collected on a much later album v1`, and waits for Review unless a catalog places the song on its tracklist. |
| — | The last year a single-only original is written automatically. | `full_auto_single_only_automatic_last_year` (`1966`, 1900-2100) | An earlier year: fewer single-only originals are automatic. A later year: later ones are automatic too. |
| EP after a single | The act's EP counts as the single's later album. | `album_choice_ep_later_album` (`ep_counts`) | `full_albums_only`: only an Album release group counts as the later album, so the single stays the song's album. |
| EP or budget LP of earlier releases | An EP or budget LP that only repackages earlier releases is a compilation, never the song's album. | `album_choice_repackage_release` (`compilation`) | `album`: the EP or LP counts as the song's album like any other (the EP rule for an EP, the singles rule and the Discogs proof's LP rule for an LP). |
| Single named like an album | A single titled like one of the act's albums is written `<title> (single)`. | `album_choice_single_title_clash` (`single_suffix`) | `exact_title`: the single's exact title, which Plex files together with the album of the same name. |

**Examples.**

- A 1961 single that appears on the act's 1962 album takes the album.
- Bobby Helms "Jingle Bell Rock": the 1957 single reached the act's album in 1970, 13 years later
  and beyond the boundary, so the single stays the song's album.
- Full Auto may write the 1957 "Jingle Bell Rock" single automatically; Taylor Swift's 2009
  "Crazier" single waits for Review.
- The Honeydrippers "Sea of Love": the EP Volume One is the single's later album.
- The Diamonds "The Stroll": the single, not the 1959 Wing LP that repackaged it. Matt Monro's
  1963 EP of earlier releases is no album of its songs either.
- Green Day's "Warning" single is written "Warning (single)", so Plex keeps it apart from the
  album Warning.

<details>
<summary>How research applies the singles rules</summary>

- **The later album and the boundary.** An album up to `album_choice_much_later_album_years` after
  the single takes the song. An album more than that later is marked `single collected on a much
  later album v1`. Under the much-later rule's default (`keep_single`) such an album is no album of
  the recording, so the single is the album, with its title, date and sleeve and the act as album
  artist, marked `single kept: the act's album carrying the recording came much later v1`.
- **Full Auto.** An album within the boundary is automatic with the usual proof. Under
  `keep_single`, Full Auto never writes a proposal marked `single collected on a much later album`,
  even with a catalog's proof of its tracklist; such proposals come from older research or from
  `later_album`. `album_choice_single_much_later_album` is bound into the Full Auto preview.
  Identification (the AcoustID path) does not apply the much-later rule: its later album keeps the
  much-later mark.
- **Single-only originals.** A single-only original is a song whose original release is its
  single, also when the single came before a soundtrack or a hits collection. Full Auto writes one
  automatically only up to `full_auto_single_only_automatic_last_year` (the pre-LP era by default);
  later ones wait for Review. The setting is read at write time and bound into the Full Auto
  preview when changed. A single-only original has release confidence 0.45, below any artist album.
- **EPs** (`album_choice_ep_later_album`). The act's EP titled for another song, released with or
  after the single, is proposed above the single with its own title and date and the act as album
  artist, marked `the act's later EP counts as the single's album v1`, so the song is no
  single-only original. A pre-LP EP of a later year that repackaged the single is no later album.
  An EP proposal has release confidence 0.45, so it is automatic only with the normal release proof.
- **Repackages** (`album_choice_repackage_release`). An EP repackages when every track of its
  earliest edition was first released before it, by MusicBrainz's first-release dates (one cached
  browse); the EP rule then does not apply. An LP is judged only by the
  [Discogs proof](accuracy-evidence.md): an LP Discogs describes
  as a compilation, or one on a budget reissue label (Wing, RCA Camden, Harmony, Pickwick, Crown
  and others), is flagged `compilation` and `repackage`. The proposal is marked `EP or budget LP
  that repackages earlier releases counts as a compilation v1` and the single stays the album;
  Full Auto decides it as the single. An EP with new recordings still counts as the single's later
  album.
- **Singles named like albums** (`album_choice_single_title_clash`). A single proposal (a single
  titled for the song, an original single, a B-side single, a Discogs single) whose album equals
  one of the act's album titles takes the suffix wherever a single is written as the album, marked
  `single titled like the act's album, tagged as the single v1`. The act's album titles come from
  MusicBrainz Album groups credited to the act or from a catalog album (iTunes, verified Wikidata,
  MusicBrainz; never a "- Single" or "- EP"). Full Auto decides it as it would decide the single.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Identity: which recording the file holds](identity.md) · Next: [Various Artists originals, soundtracks and cast albums](various-artists-originals.md)
