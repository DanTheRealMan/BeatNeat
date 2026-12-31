# Credits: album artist, duets, bands and spellings

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Much longer files and the fingerprint's own recordings](much-longer-files.md) · Next: [Titles, track numbers and album frames](titles-track-numbers-and-album-frames.md)

Rules decide whose album a duet, a band's song or a joint album is, which name the album artist
carries, and how an act is spelled. The written credit itself follows `featured_artist_policy`
([scores and confidence](../business-logic.md#scores-and-confidence)). See [Credits: album artist, featured artists,
duets, bands and joint
credits](../album-choice-rules/credits.md#credits-album-artist-featured-artists-duets-bands-and-joint-credits).

**Duets and multi-artist credits.**

| Situation | Default | Setting |
|---|---|---|
| A duet | The credited primary artist's first album | [`album_choice_duet_album`](settings/albums.md#setting-album-choice-duet-album) |
| A duet whose credited primary artist has no album carrying it | The other singer's album, album artist that singer (Elton John's *Duets*) | [`album_choice_duet_without_primary_album`](settings/albums.md#setting-album-choice-duet-without-primary-album) |
| A duet (any multi-artist credit) whose earlier artists have no album | The next credited artist's album, in credit order ("Shake Ya Tailfeather": Murphy Lee's *Murphy's Law*) | [`album_choice_duet_credited_artist_album`](settings/albums.md#setting-album-choice-duet-credited-artist-album) |
| A duet released the same day on both singers' albums, credits reversed | The album of the artist the single credits first, that artist primary ("When You Believe": Mariah Carey's *#1's*) | [`album_choice_same_day_duet_albums`](settings/albums.md#setting-album-choice-same-day-duet-albums) |
| A duet's credit order | The release's order of the same artists | [`album_choice_duet_credit_order`](settings/albums.md#setting-album-choice-duet-credit-order) |

**Bands, soloists and credited names.**

| Situation | Default | Setting |
|---|---|---|
| The singer's band released the song (MusicBrainz "member of band") | The band is credited and its release is the album, for Review (Stone Sour "Bother"; Them "Baby, Please Don't Go") | [`album_choice_band_credit`](settings/albums.md#setting-album-choice-band-credit) |
| A member's solo single tagged as the band | The soloist, for Review (Greg Lake, not Emerson, Lake & Palmer) | [`album_choice_solo_single_band_tag`](settings/names.md#setting-album-choice-solo-single-band-tag) |
| A recording credited under another name than the performer's | The credited name ("All American Boy": Bill Parsons) | [`album_choice_credited_name`](settings/names.md#setting-album-choice-credited-name) |
| A classical recording | Its performer or orchestra as released, the composer in the composer tag | [`credit_model_classical_artist`](settings/names.md#setting-credit-model-classical-artist) |

**The album artist.**

| Situation | Default | Setting |
|---|---|---|
| A featured credit as album artist | Never: the primary artist (a reviewer's own value stands) | [`album_artist_featured_credit`](settings/names.md#setting-album-artist-featured-credit) |
| An artist album whose track carries a joint credit (Queen & David Bowie on *Hot Space*) | The album artist is the release's own credit; the joint credit stays the track artist | [`album_artist_joint_track_credit`](settings/names.md#setting-album-artist-joint-track-credit) |
| An album two or more acts made together ("Ella Fitzgerald & Louis Armstrong") | The whole joint credit is the album artist, as the release credits it (an Album, neither soundtrack nor compilation, not Various Artists, with two or more credited acts). Research marks it with its joint-album evidence marker (v1) after the release's own album credit; writes and the desktop keep it whole: no "with" cut, no plain name, no Library convergence, no related-act hold. A write reads it from the stored release entry | [`album_artist_joint_album`](settings/names.md#setting-album-artist-joint-album) |
| A single split between two acts (A-side by one act, B-side by another) | Each track's own act as album artist (Victor Young's "Around the World" keeps Victor Young) | [`album_artist_split_single`](settings/names.md#setting-album-artist-split-single) |
| An album artist with an orchestra or accompaniment credit | The plain Plex name ("Neil Sedaka") | [`album_artist_accompaniment_credit`](settings/names.md#setting-album-artist-accompaniment-credit) |
| A charity ensemble's recording (USA for Africa, Band Aid) | Album artist Various Artists | [`album_choice_charity_ensemble`](settings/albums-compilations.md#setting-album-choice-charity-ensemble) ([`album_choice_charity_ensemble_names`](settings/albums-compilations.md#setting-album-choice-charity-ensemble-names)) |
| A candidate approval of the act's own album over a raw Various Artists album artist | The release's credit is written | [`album_artist_various_on_artist_album`](settings/names.md#setting-album-artist-various-on-artist-album) |

**Spelling.**

| Situation | Default | Setting |
|---|---|---|
| The band's spelling of its name | The preferred spelling wins the artist-name authority, unified library-wide ("98°", not "98 Degrees"), unless you picked another one in Artist names | [`artist_name_preferred_spellings`](settings/names.md#setting-artist-name-preferred-spellings) |
| A release credits the act by a shorter billing name than its Plex artist ("Nilsson" on *Nilsson Schmilsson*; Plex: "Harry Nilsson") | The act's own billing on the release, as with the preferred spelling 98°; the Plex name only where the credit names no other billing form. The spelling audits, the Plex check and Plex sync keep the billing and flag no spelling split | [`artist_name_release_billing`](settings/names.md#setting-artist-name-release-billing) |
| Album title and album-artist spellings | The spelling most of the Library's copies of the same album use | [`approved_album_spelling`](settings/albums-compilations.md#setting-approved-album-spelling) |

Fixed rules of the credit at write time:

- Billing forms of one act (a surname either way, a band billing, an initialism) are synchronized
  in the Plex check and kept by the spelling audit.
- A credit taken from a file name is written in the Library's or the tags' spelling it misses by a
  letter ("Bob Seeger" becomes Bob Seger).
- An en or em dash in a credit becomes the Library's hyphen.
- The plain album artist (`album_artist_accompaniment_credit`) is applied again after the Library's
  album spelling.

## Joint credits and their MusicBrainz ids

An album artist that joins two or more acts ("Paul McCartney & Stevie Wonder") keeps the whole joint
credit (the joint-album rule, [`album_artist_joint_album`](settings/names.md#setting-album-artist-joint-album)), so
its MusicBrainz ids must name every member: a file that carries only one member's id is filed by
Plex under that one act after every re-sync. BeatNeat finds such files, writes the missing ids on
request, and first rules out credits that only look joint: one artist's credited name, a possessive
or generic tail, and a group MusicBrainz holds as one artist.

```mermaid
flowchart TD
    A["Album artist joins act names<br/>('&', 'and', 'with', '+', '/', 'x')"] --> T{"Tail like 'and His Orchestra'<br/>or '& Family'?"}
    T -->|yes| S1["single_act (non_act_tail)"]
    T -->|no| W{"One MusicBrainz artist named<br/>or aliased as the whole credit?"}
    T -->|no| C{"The stored id's own credit<br/>names the album artist?"}
    W -->|"the stored id"| S2["single_act (musicbrainz_artist_name / _alias)"]
    W -->|"another artist"| F2["still joint; names whole_credit_artist"]
    C -->|yes| CN["credited_name: the name stays<br/>in the tags, never re-synced"]
    W -->|no| J{"Ids cover every act?"}
    C -->|no| J
    J -->|yes| OK["joint credit with every member's id"]
    J -->|"fewer, Plex's artist among them"| ONE["id_names_one_member:<br/>library.joint_credit_ids.preview offered"]
```

| Rule | Behavior | Setting |
|---|---|---|
| A joint credit whose ids name one member | The album artist joins two or more acts ('&', 'and', 'with', '+', '/', 'x' between act names), the stored ids cover fewer, and Plex's artist is one of them: `id_diagnosis` `id_names_one_member`. The file is left out of `plex.check`'s `resync_paths` (a re-sync cannot hold) | [`plex_check_joint_credit_ids`](settings/plex.md#setting-plex-check-joint-credit-ids) (`diagnose_and_offer`; `diagnose_only`, `off`) |
| The id rewrite | `library.joint_credit_ids.preview` / `.execute` writes the full credit's ids in the credit's order, resolved from a reviewer's `member_ids`, the research store's recording payload, or the release's or recording's MusicBrainz artist credit, through the metadata transaction; nothing is written without its confirmation. `cached_then_lookup` (default) uses the stored and cached answers first, then one MusicBrainz lookup of the file's release and recording (cached afterwards); `cached_only` makes no lookup, and a file whose members no cached answer names is refused `member_ids_unresolved` until a reviewer names them | [`joint_credit_ids_lookups`](settings/names.md#setting-joint-credit-ids-lookups) |
| The library-wide audit | `library.joint_credit_ids.audit` finds the pattern library-wide. An act whose own name joins words ("Simon & Garfunkel") is `single_act`. The audit reports `credited_name` as its own status, and `classification` splits its results into joint credits, credited names and unverified ones | — |
| One artist's credited name | Before a joint credit is diagnosed, the stored id's credit on the file's release, release group and recording (and the research store's recording payload) is read, cached, and online under `joint_credit_ids_lookups` (at most 500 online lookups per check). A credit that names the stored id with the album artist as its credited name is `credited_name`: the credited-name rule ([`album_choice_credited_name`](settings/names.md#setting-album-choice-credited-name)) keeps that name in the tags. Example: MusicBrainz credits the release "Eric Burdon Declares 'War'" (3ac5f3e5...) to one artist, War (3e6bbdb8...), under the credited name "Eric Burdon & War", so the file `Eric Burdon & War - Spill the Wine.m4a` carries the right id and Plex shows the entity's own name. `plex.check` accepts or reports the difference ([`plex_check_credited_names`](settings/plex.md#setting-plex-check-credited-names)), the re-sync preview leaves such files out (`left_out`), and the rewrite skips them | `plex_check_credited_names` (`accept`; `report`; read only while `plex_check_joint_credit_ids` is not `off`) |
| Possessive or generic tails | A tail that starts with His, Her or Their, or is only Orchestra, Gang, Chorus, Choir, Strings, Family, Friends, Company, Others or Guests (a leading "The" aside; never "Band", "the Family Stone" or a named orchestra), stays with the act before it: "Percy Faith and His Orchestra", "Willie Nelson & Family" and "Mickey Mouse And The Gang" are one act each, and the file is `single_act` (`single_act_reason` `non_act_tail`) whatever its ids; nothing is diagnosed or offered. `split` counts the tail as an act of its own, so a file with one id is `id_names_one_member`. Applied before the single-artist check | [`joint_credit_non_act_tails`](settings/names.md#setting-joint-credit-non-act-tails) (`not_acts`) |
| Groups MusicBrainz holds as one artist | Before a credit is called joint (`id_names_one_member`, `unverified` or `other_act`), a cached MusicBrainz artist search looks for one artist whose name or alias is the whole credit (its featured guest left out): "Prince and The Revolution", "Neil Young & Crazy Horse", "Gloria Estefan and Miami Sound Machine". When the stored id is that artist the file is `single_act` (`single_act_reason` `musicbrainz_artist_name` / `musicbrainz_artist_alias`), with or without a release or recording id; when it is another artist the diagnosis stays and names `whole_credit_artist` (likely the right id); `single_artist_check` says what the search found. Online lookups follow `joint_credit_ids_lookups` and the per-call online-lookup bound. `off` makes no search: only the stored id's own MusicBrainz name tells a single act | [`joint_credit_single_artist_check`](settings/names.md#setting-joint-credit-single-artist-check) (`artist_search`) |
| Genuine joint credits | Stay diagnosed as joint credits: Paul McCartney & Stevie Wonder, The Velvet Underground & Nico | — |

Both the tail rule and the single-artist check apply to `plex.check`'s joint-credit diagnosis and to
`library.joint_credit_ids.audit` / `.preview`.

<a id="tribute-acts"></a>
## Tribute and namesake acts

A credit that holds every word of another act's name plus a tribute word ("tribute", "salute",
"revival", "jr", "junior") names another act: "Garth Brooks Tribute", "The Doors Jr" and "Hank
Williams Jr." are never Garth Brooks, The Doors or Hank Williams (0.8.37). A tag that drops a
real "Jr." is therefore held for Review rather than called the same act.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Much longer files and the fingerprint's own recordings](much-longer-files.md) · Next: [Titles, track numbers and album frames](titles-track-numbers-and-album-frames.md)
