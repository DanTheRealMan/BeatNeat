# Hits collections, compilations and B-sides collections

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Editions: bonus tracks, special, deluxe, regional and later editions](editions.md) · Next: [Ranking safeguards: flagged releases and other acts' recordings](ranking-safeguards.md)

A collection of earlier recordings is no album of its songs. These rules decide when a collection,
a demo album or a debut LP counts as the album after all.

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| New song on a hits collection | A brand-new song first released on the act's own hits collection takes that collection. | `album_choice_hits_collection_debut` (`hits_collection`) | `single`: the song's single is its album, as for any song no album carries; Full Auto writes it only up to the single-only year. |
| — | A MusicBrainz "Album" that collects hits is no artist album. | `album_choice_hits_collection_album` (`not_artist_album`) | `artist_album`: such albums are not marked; a hits collection MusicBrainz types as a plain Album can be proposed and written like a studio album, with its title and date. |
| Single before a hits collection | A new song released as the act's single shortly before its hits collection, never on a regular album, takes the single. | `album_choice_single_before_hits_collection` (`single`) | `hits_collection`: the hits-collection debut rule's answer: the collection is proposed above the single, with the collection's date and the act as album artist. |
| Single and hits collection, unorderable | A new song's single and the hits collection that introduced it, the same year and not orderable by date: the single. | `album_choice_unordered_single_hits_collection` (`single`) | `hits_collection`: the hits-collection debut rule takes the collection, above the single, for Review. `review`: the single and the collection are both offered for Review, and Full Auto holds both. |
| New recording on a collection | A new recording first released on the act's hits, re-recordings or box-set collection takes that collection. | `album_choice_collection_new_recording` (`collection`) | `next_album`: the collection does not count; research proposes the next regular album that carried the recording, or its soundtrack or compilation original, as it ranks them. `review`: the collection is offered just below research's later album and every proposal is held, so a reviewer chooses. |
| Remix on a hits collection | A remix first released on the act's hits collection takes that collection. | `album_choice_collection_remix` (`collection`) | `original_album`: the remix's collection is not proposed; the original song's album (or what research ranks next) is, as for an edit. |
| Album before the single | An album the act released before the single: the album. | `album_choice_album_before_single` (`album`) | `single`: neither the album nor the hits-collection debut rule's collection counts; the act's single is the song's album. `review`: the album leads, marked for Review, and Full Auto holds it. |
| Debut LP titled as a best-of | A debut LP titled "The Best of ..." that MusicBrainz types as a compilation is the act's album. | `album_choice_debut_best_of_album` (`artist_album`) | `compilation`: a best-of title or a Compilation type keeps the LP from being the act's album; its songs take their singles, the act's collection for Review, or nothing. |
| Debut LP of collected singles | A debut album that collects the act's earlier singles is the artist album. | `album_choice_debut_singles_collection` (`artist_album`) | `collection`: the LP is a collection; its singles stay singles. |
| Album of the act's earlier themes | A themed album collecting the act's earlier themes counts as the album. | `album_choice_themes_collection` (`album`) | `compilation`: the themed album is a compilation of earlier recordings, so the single keeps its own release. |
| Label showcase album | A label showcase album credited to a group name is the group's album. | `album_choice_showcase_group_album` (`group_album`) | `various_artists`: the showcase is a compilation (a Various Artists original, or the act's hits collection), never the group's album. |
| Compilation credited to an artist | A label compilation credited to one artist is that artist's album for his songs. | `album_choice_artist_credited_compilation` (`artist_album`) | `various_artists`: the compilation's songs take album artist Various Artists. |
| Act's own demo album | An act's own demo album counts as its album unless a later regular album replaces it with the same songs. | `album_choice_demo_album` (`album_unless_replaced`) | `always_album`: a demo album is an album like any other. `not_album`: a demo album never leads; the next proposal of the song that is no demo leads. |
| Independent debut replaced later | An independent debut later replaced by a major-label album with the same recordings is the original album. | `album_choice_independent_debut` (`original_album`) | `major_label_album`: the later album that carries the same recordings leads. |

A B-side first sold on a special edition's bonus disc (`album_choice_bonus_disc_b_side`) and a
take only on a hits collection's bonus disc (`album_choice_hits_bonus_disc`) are under
[Editions](editions.md).

**Examples.**

- Ronnie Milsap "Smoky Mountain Rain" first came out on Greatest Hits (1980): the collection.
- Fats Domino Swings (1959) collects his 1950s singles: no artist album of them.
- Paul Simon "Slip Slidin' Away": the single (1977-09) came before Greatest Hits, Etc. (1977-11):
  the single.
- Kenny Rogers "Lady": the 1980 single, not Greatest Hits (1980), which the date cannot order
  against it.
- Scorpions "I Can't Explain" (1989) on Best of Rockers 'n' Ballads; Nat King Cole's 1961 recording
  of "The Christmas Song" on The Nat King Cole Story.
- The Four Seasons' 1988 remix: The 20 Greatest Hits.
- James Brown "Night Train": the 1961 LP, then the 1962 single: the LP.
- The Best of the Sir Douglas Quintet (1965), the band's first LP, is its album. So is Kitty Wells'
  Country Hit Parade (1956), a debut of collected singles.
- Frankie Laine "Rawhide": the 1958 single goes to the themed album Hell Bent for Leather (1961).
- "Nas & Ill Will Records Presents QB's Finest": the album of QB Finest.
- Eminem Presents: The Re-Up: Eminem is the album artist of his own songs on it.
- Full Blown Rose "Demos 2004" counts as the band's album; a demo album that the act's debut LP
  re-recorded gives the song to the LP.
- Vanilla Ice "Ice Ice Baby": Hooked (Ichiban, 1989), not To the Extreme (1990).
- The 2001 compilation Pure 80's is no album of a 1980s single.

<details>
<summary>How research applies these rules</summary>

- **Hits-collection debuts** (`album_choice_hits_collection_debut`). Research proposes the act's
  own hits collection when nothing but the act's single at most a year earlier preceded it: above
  the lead single, with its title and date and the act as album artist, marked `brand-new song
  first released on the act's own hits collection v1`. That marker always holds it for Review, and
  Full Auto's compilation holds keep collection titles away too. A remix is never a brand-new song.
- **Hits collections typed Album** (`album_choice_hits_collection_album`). A marked album ranks
  below an earlier release of the song (an earlier album or the song's single), and no Full Auto
  route writes it: the identity route keeps the file's album. A collection that the hits-debut or
  new-recording rule chose is exempt.
- **Singles before hits collections** (`album_choice_single_before_hits_collection`). The act's
  singles are marked `the act's single came out before its hits collection v1` and the collection
  is not proposed. The hits-debut rule still answers for a song without such a single. Full Auto
  applies the single-only rules.
- **Unordered single and hits collection** (`album_choice_unordered_single_hits_collection`). Dates
  equal at the shared precision are unordered. Under `single` the singles are marked `the single
  and the act's hits collection cannot be ordered by date; the single counts first v1` and the
  collection is not proposed; under `review`, `the single and the act's hits collection cannot be
  ordered by date; Review decides v1` (moderate). The single-only rules apply.
- **New recordings on a collection** (`album_choice_collection_new_recording`). Only the recording
  the fingerprint names (identity and length agree), whose earliest official release is the act's
  own Album of type Compilation, takes the collection. The collection is placed above research's
  other proposals as the song's album, with its date and the act as album artist, marked `new
  recording first released on the act's collection v1` (moderate: Review).
- **Remixes on a collection** (`album_choice_collection_remix`). A recording is a remix when its own
  or the file's title or disambiguation names a mix, or when it is only on Remix or DJ-mix
  releases. A remix is never a brand-new song for the hits-debut rule, and the new-recording rule's
  collection is also marked `remix first released on the act's collection v1` (informational,
  beside the moderate mark).
- **Albums before the single** (`album_choice_album_before_single`). The act's official Album typed
  Compilation under a plain title (a collection title stays the hits-debut rule's), carrying the
  recording before every other official release of it and followed by the act's single, ranks as
  the act's album: `the act's album came out before its single; the album is the song's first
  release v1`. Under `review`: `the act's album came out before its single; Review decides v1`
  (moderate). Usual gates.
- **Best-of debuts** (`album_choice_debut_best_of_album`). Research marks a release as a debut
  collection when it is the act's official Album under a best-of title, no other album of the act
  among the opened recordings is dated earlier, the file's song came out at most a year before it,
  and its earliest edition's tracks are new (half of their first releases known, none more than a
  year before the LP; one cached editions browse). The Compilation type and the title are then set
  aside and the LP ranks under its own title, marked `the act's debut LP, titled as a best-of
  collection, is its album v1` (moderate: Review, because MusicBrainz's types can be wrong).
- **Debut singles collections** (`album_choice_debut_singles_collection`). An official Album typed
  or titled as a compilation, credited to the act, dated up to 1966, the earliest album of the act
  among the opened recordings (collections included), and carrying the song's own earlier single
  within `album_choice_much_later_album_years`, ranks as the act's album. The hits-collection
  detection skips it, and it is marked `the act's debut LP collects its earlier singles and is its
  album v1` (moderate: Review).
- **Themed albums** (`album_choice_themes_collection`). An album the hits test would mark, credited
  to the act (not Various Artists), under no collection title, whose track the file's fingerprint
  names (the act's own recording) or whose title names themes, is marked `themed album of the act's
  earlier themes counts as the album v1` instead of the hits-collection mark, and the singles rules
  give the single the later album. A themed album that MusicBrainz types Compilation (its title or
  disambiguation naming themes, the fingerprint naming its track, an earlier release of the
  recording) is marked too, so the compilation test and the hits test leave it. Usual gates.
- **Label showcases** (`album_choice_showcase_group_album`). An official Album typed or titled as a
  compilation, whose title presents the song's act ("'s" aside), whatever MusicBrainz's credit,
  ranks as the group's album, marked `label showcase album credited to a group name counts as the
  group's album v1`. The usual chronology applies; usual gates.
- **Compilations credited to an artist** (`album_choice_artist_credited_compilation`). When every
  official non-Various-Artists credit of the group is one artist, who is the song's primary artist
  (a duet's primary artist too), that artist is the album artist of his own songs on it; the
  others' songs stay Various Artists. Album and date stay the compilation's, marked `compilation
  credited to the artist counts as the artist's album v1` (on a Various Artists original, itself
  Review).
- **Demo albums** (`album_choice_demo_album`). A demo album has MusicBrainz's Demo type or is an
  Album or EP titled as demos. A later Album of the act (no demo, no compilation context) that
  carries the song (any recording the identity agrees with), and whose first edition carries at
  least half of the demo's songs (both groups' editions are read), leads: `the act's demo album was
  replaced by a later album with the same songs; that album leads v1`. Otherwise the demo keeps
  the lead: `the act's own demo album counts as its album; no later album replaced it v1`.
  Unreadable tracklists keep the demo. Under `not_album` the earliest regular album of the song
  leads, else research's next proposal that is no demo. Usual gates.
- **Independent debuts** (`album_choice_independent_debut`). An earlier Album of the act that shares
  half the recordings with the later album leads, marked "the act's independent debut counts as the
  original album over the major-label album that replaced it (rule: Independent debut replaced
  later)"; under `major_label_album`, "the major-label album that replaced the act's independent
  debut leads (rule: Independent debut replaced later)". Usual gates. The rule needs a fresh
  research of the file.
- **Later hits compilations** (no setting). A lead that is a Various Artists hits, budget or reissue
  compilation (not a soundtrack; a hits-compilation title or a compilation title) dated after the
  song (by the tag or chart folder year, the decade its title names, or another proposal of the
  song) is marked `a later hits, budget or reissue compilation is no album an agreement settles v1`
  (moderate), and an earlier proposal of the song by the act leads. The tags' agreement no longer
  verifies such an album as it is (`current_metadata`), Full Auto's proof of a Various Artists
  original ignores it, and a written twin on such a compilation is never carried
  (`hits_compilation_album`).

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Editions: bonus tracks, special, deluxe, regional and later editions](editions.md) · Next: [Ranking safeguards: flagged releases and other acts' recordings](ranking-safeguards.md)
