<a id="original-release-policy"></a>
# The original-release policy in brief

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [How Deep Research works](how-deep-research-works.md) · Next: [Rules, settings and Full Auto](rules-settings-and-full-auto.md)

A track's album is the release its recording first came out on. Research checks, in this order:

```mermaid
flowchart TD
    Q1{"Is the song on an artist album?<br/>official · non-compilation · performer-owned"} -->|yes| A1["Earliest artist album<br/>original_album_policy"]
    Q1 -->|no| Q2{"First released on a soundtrack or<br/>multi-artist compilation that provably<br/>precedes every other release?"}
    Q2 -->|yes| A2["That release<br/>Album Artist = Various Artists<br/>(review-only)"]
    Q2 -->|no| Q3{"Only ever released on singles?"}
    Q3 -->|yes| A3["The original single"]
    Q3 -->|no| Q4{"Does a structured catalog name an album?<br/>title + artist + length ±3 s, or 2 catalogs"}
    Q4 -->|yes| A4["Catalog-only album<br/>(review-only)"]
    Q4 -->|no| A5["Unresolved<br/>never a compilation guess"]
    classDef q fill:#1f2740,stroke:#7c8cf8,color:#e8ecf4
    classDef ok fill:#1e3a34,stroke:#43c79b,color:#e8ecf4
    classDef hold fill:#3a2e1c,stroke:#e9a94c,color:#e8ecf4
    classDef none fill:#3a2224,stroke:#e9736b,color:#e8ecf4
    class Q1,Q2,Q3,Q4 q
    class A1,A3 ok
    class A2,A4 hold
    class A5 none
```

| Policy | Rule | Setting / constant |
|---|---|---|
| 💿 **Original album** | The earliest official, non-compilation album owned by the performer ([what counts](what-counts-as-the-acts-album.md)). `earliest_release` (Earliest dated album edition) ranks the album-like releases by their own edition date first; a typed single or EP still never leads, and Deep Research proposes the original single only when no album qualifies, as under the default. | [`original_album_policy`](settings/albums.md#setting-original-album-policy) (`earliest_album` default · `earliest_release`; the legacy `prefer_user_edition` is treated as `earliest_album`) |
| 📀 **Singles** | A song never on an album uses its original single; a single later on an album uses that album, unless the album came much later ([singles](singles-and-their-later-albums.md)). | `SINGLE_LATER_ALBUM_POLICY = "later_album"`, [`album_choice_single_later_album`](settings/albums.md#setting-album-choice-single-later-album) |
| 🎬 **Various Artists originals** | A song first released on a soundtrack or multi-artist compilation uses it with Album Artist *Various Artists*, unless the act later released it on an artist album; then the first artist album is proposed and the soundtrack debut is marked ([Various Artists originals](various-artists-originals.md)). | [`album_choice_va_original_later_album`](settings/albums.md#setting-album-choice-va-original-later-album) |
| ✂️ **Edits** | A single or radio edit is scored on its own shorter recording while the parent album is proposed ([edits](edits-remixes-and-re-recordings.md)). | `EDIT_ALBUM_POLICY = "parent_album"`, [`album_choice_edit_album`](settings/albums.md#setting-album-choice-edit-album) |
| 🔎 **Catalog-only album** | When MusicBrainz offers nothing, an album a structured catalog names (title, artist and length within 3 s, or two catalogs) after verification (performer-owned, an original tracklist of four or more tracks). Always review-only. | `_CATALOG_FALLBACK_DURATION_SECONDS` |
| ❔ **Unresolved** | Nothing qualifies: research never guesses a compilation. | none |

> [!NOTE]
> Research proposes; it never writes. A proposal with a marker that holds it waits for Review, and
> Full Auto writes only proposals whose evidence is strong and that no rule holds. A reviewer's
> own approval is written as it stands: no rule on this page changes it.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [How Deep Research works](how-deep-research-works.md) · Next: [Rules, settings and Full Auto](rules-settings-and-full-auto.md)
