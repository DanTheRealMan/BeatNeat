# Covers

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Titles, track numbers and album frames](titles-track-numbers-and-album-frames.md) · Next: [Non-music content](non-music-content.md)

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Cover country | The original country's front cover. | `artwork_original_country_front` (`original_country`) | `any_country`: an edition's country does not matter; the edition-aware ranking and cross-provider agreement decide. |
| Replace a kept row's cover | A kept row's reviewed or embedded cover is replaced only when it is wrong or missing, not merely small or from another edition. | `reviewed_cover_replace_on` (`wrong_or_missing`) | `also_small_or_foreign`: a kept row's reviewed cover is written in every case. |
| Mixed covers: compilation albums | A compilation album's tracks may each keep their own original album's cover: such an album is not flagged Mixed covers and is not offered one cover. | `mixed_covers_compilations` (`leave`) | `include`: compilation albums are flagged and planned like any album, and every track would get the compilation's main cover after you confirm. |
| Representative covers: film or TV tie-ins | Representative covers avoid a film or TV tie-in or another person first; otherwise the act's own cover. | `representative_cover_tie_in` (`avoid_tie_in`) | `nearest_first`: the act's album or single nearest in time comes first; tie-ins are only labelled. |
| — | A Discogs proof proposal's cover comes from its Discogs release's images first. | `discogs_release_proof_cover` (`discogs_images`) | `off`: only the usual discovery (the Discogs single search and the stores) offers covers. |

**Examples.**

- Thriller: the US edition's front, not the Japanese edition's obi scan.
- A correct 300-pixel front stays; a larger scan of the same front is no reason to replace it.
- A Various Artists compilation whose tracks carry their original singles' covers stays as it is; it is not Mixed covers.
- Full Blown Rose: the "Tru Calling" single's TV-show cover is offered last.
- The 1993 "Duran Duran" front (Discogs R-486950) is refused for the 1981 debut album "Duran
  Duran".

<details>
<summary>How the cover rules apply</summary>

- **The original country** (`artwork_original_country_front`). Artwork discovery reads the
  group's dated editions (one cached browse) and their countries; the original country is the
  earliest edition's. A Cover Art Archive front of an edition issued in another country ranks below
  every front of the original country's editions and the release group's representative cover,
  whatever its agreement or edition tier. It is still offered, and recommended when nothing else is
  usable. Store and Discogs images, whose edition and country are not known, are not judged by
  country. The rule changes the recommended cover; a reviewer can choose any.
- **Kept rows' covers** (`reviewed_cover_replace_on`). The rule covers Full Auto's kept album
  (`replaces_kept_album_cover`) and a held keep row's cover-only write. A file without a cover gets
  the reviewed one; a pin whose `replace_reason` is `wrong` or `missing`, or another picture,
  replaces the current cover. A pin reason of `small` or `foreign_edition`, or the same picture at
  another size (perceptual hashes within 8 bits), keeps it (`artwork_current_cover_kept`) and
  nothing is written for it. `artwork.cover_upgrades.*` skip small reviewed covers
  (`small_cover_kept`). Bound into the Full Auto preview when not the default.
- **Compilation albums' covers** (`mixed_covers_compilations`). An album whose album artist is
  Various Artists, or most of whose tracks carry the compilation flag, is left out of Mixed covers
  by default: its tracks keep their own original albums' covers, and the Albums view's details
  say why that is fine. Include them only to give a compilation one cover; the write still waits
  for the write confirmation.
- **Kept covers in a tranche** (no setting). A tranche item's summary carries
  `artwork_current_cover_kept`, and the verification accepts a front cover that is the decided
  picture (the pin's SHA-256, else its `perceptual_hash` or the reviewed-cover store's bytes within
  the reviewed-cover tolerance), so a kept same picture does not fail as
  `reviewed_cover_not_embedded`; its message names an album the approval keeps.
- **Tie-ins** (`representative_cover_tie_in`). A tie-in is a soundtrack title, MusicBrainz's
  Soundtrack type, a title naming the film or show a soundtrack of the song is from, or the same
  picture at another source (by perceptual hash); the candidate is marked `tie_in`. Tie-ins rank
  after every other own cover, photo of the act and keyword image, still before a generated text
  cover; the cover-kind order (`representative_cover_kinds`) applies after that. The rule changes
  the ranking only; embedding works as before.
- **Self-titled albums** (no setting). A reviewed Discogs cover pinned to a self-titled album must
  be of its edition; another edition's cover is refused at write time (`self_titled_edition`,
  `year_mismatch`).
- **Discogs proof covers** (`discogs_release_proof_cover`). Artwork discovery for a Discogs proof
  proposal asks that Discogs release's (or master's) own images first (provider "Discogs release
  proof"), then the usual discovery's covers; Discogs' artwork policy decides which images may be
  used, and the ranking and every image check apply.
- **A-side covers** (no setting). The A-side cover search skips an "A / B" album with more than four
  tracks: such an album is no single.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Titles, track numbers and album frames](titles-track-numbers-and-album-frames.md) · Next: [Non-music content](non-music-content.md)
