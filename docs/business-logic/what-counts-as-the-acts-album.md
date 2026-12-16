# What counts as the act's album

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Rules, settings and Full Auto](rules-settings-and-full-auto.md) · Next: [Singles and their later albums](singles-and-their-later-albums.md)

The release policy prefers the act's own album: the earliest official, non-compilation album owned
by the performer. Research reads MusicBrainz's types, credits and titles to decide what qualifies,
and the rules below add or remove particular kinds of release. See
[Hits collections, compilations and B-sides
collections](../album-choice-rules/hits-and-compilations.md#hits-collections-compilations-and-b-sides-collections) for the
full rules.

| Release | Counts as the act's album? | Setting |
|---|---|---|
| A MusicBrainz "Album" that collects the act's hits | No ([hits and career collections](hits-and-career-collections.md)) | [`album_choice_hits_collection_album`](settings/albums.md#setting-album-choice-hits-collection-album) |
| The act's debut LP titled "The Best of ..." that MusicBrainz types as a compilation (*The Best of the Sir Douglas Quintet*, 1965) | Yes, for Review | [`album_choice_debut_best_of_album`](settings/albums-compilations.md#setting-album-choice-debut-best-of-album) |
| An act's debut LP collecting its earlier singles, in the pre-LP era (Kitty Wells' *Country Hit Parade*) | Yes, for Review | [`album_choice_debut_singles_collection`](settings/albums-compilations.md#setting-album-choice-debut-singles-collection) |
| A themed album collecting the act's earlier themes (Frankie Laine "Rawhide": *Hell Bent for Leather*, 1961) | Yes, so a single goes to it | [`album_choice_themes_collection`](settings/albums-compilations.md#setting-album-choice-themes-collection) |
| An act's own demo album (MusicBrainz type Demo, or a "Demos" title) | Yes, unless a later regular album of the act carries the same songs (Full Blown Rose "Demos 2004" counts) | [`album_choice_demo_album`](settings/albums.md#setting-album-choice-demo-album) |
| An independent debut later replaced by a major-label album with the same recordings (Vanilla Ice's *Hooked*) | Yes: it is the original album | [`album_choice_independent_debut`](settings/albums.md#setting-album-choice-independent-debut) |
| A label showcase album credited to a group name ("Nas & Ill Will Records Presents QB's Finest") | Yes: that group's album | [`album_choice_showcase_group_album`](settings/albums.md#setting-album-choice-showcase-group-album) |
| A label compilation MusicBrainz credits to one artist | Yes, for his own songs (a duet's primary artist too) | [`album_choice_artist_credited_compilation`](settings/albums-compilations.md#setting-album-choice-artist-credited-compilation) |
| An EP or budget LP that only repackages earlier releases | No: a compilation, never the song's album. An EP with new recordings still counts ([singles](singles-and-their-later-albums.md)) | [`album_choice_repackage_release`](settings/albums-compilations.md#setting-album-choice-repackage-release) |
| A promotional release | Never the first release; a Discogs "Promo" pressing proves nothing | [`album_choice_promo_release`](settings/albums.md#setting-album-choice-promo-release) |

**Never original-album evidence** (`release_policy.py`, fixed):

- compilations and Best Of / Greatest Hits titles;
- *Various Artists* or another act's credit;
- chart brands, year ranges and decade + genre series;
- counted career spans (*100 Years of …*, *Fifty Years of …*; a bare *Years of Tears* is a studio
  album);
- Icon, Playlist, The Collection, The Singles;
- live albums and *Live at / in / from* titles; remix and DJ-mix albums;
- bootleg, pseudo-release, promotion and cancelled status; interview releases;
- checksum-valid 12–14-digit barcode-like titles;
- a two-act release titled for the act and another act joined by "&", "and", "/" or "vs" (*Fifth
  Dimension & The Mamas & The Papas*; `looks_like_split_release_title`). The act's own name,
  "… and His Orchestra" and "… & Friends" are not two acts, and "&"/"and" count only for an act
  name of two or more words, so *Heart & Soul* by Heart is not one.

A short ambiguous title such as *Gold* needs a structured primary-album classification. A release
credited under another provider-backed name of the recording's own MusicBrainz artist (the 1962
album credited *Dynamic Bobby Bland* for a Bobby "Blue" Bland recording) is that artist's release,
not another act's.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Rules, settings and Full Auto](rules-settings-and-full-auto.md) · Next: [Singles and their later albums](singles-and-their-later-albums.md)
