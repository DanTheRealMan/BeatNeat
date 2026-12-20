# Ranking safeguards: flagged releases and other acts' recordings

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Titles, track numbers and album frames](titles-track-numbers-and-album-frames.md) · Next: [The accuracy engine and accuracy evidence](accuracy-engine.md)

Research can find a flagged release (a later edition, a hits collection, a reissue) or a recording
of another act or song. These rules keep such releases from leading when research knows an
original, and keep Full Auto from writing a proposal whose identity or release is not proven. See
[Ranking safeguards: flagged releases and other acts'
recordings](../album-choice-rules/ranking-safeguards.md#ranking-safeguards-flagged-releases-and-other-acts-recordings).

| Situation | Default | Setting |
|---|---|---|
| A bonus or later edition, hits collection, later compilation, remake, reissue or undated release | Ranks below an original research found, which leads for Review | [`album_choice_flagged_release_rank`](settings/albums.md#setting-album-choice-flagged-release-rank) |
| Another act's or song's recording that neither the file nor its fingerprint names | Dropped when the fingerprint names the recording, else for Review only | [`album_choice_other_act_recording`](settings/identification.md#setting-album-choice-other-act-recording) |
| Full Auto and a proposal without an album, a new album without its date, or an approval that keeps a file's empty album | Review | [`full_auto_proposal_without_release`](settings/albums-compilations.md#setting-full-auto-proposal-without-release) |
| A byte-identical twin's written values today's rules refuse (a reviewer's twin too) | Not carried; Review ([byte-identical copies](tags-and-names-a-write-produces.md#written-twin)) | [`written_twin_checks`](settings/albums-compilations.md#setting-written-twin-checks) |
| An album artist that names a related act otherwise than the file's Plex artist | Review | [`full_auto_album_artist_variant`](settings/albums-compilations.md#setting-full-auto-album-artist-variant) |
| Full Auto and another act's, song's or performance's recording | Review | [`full_auto_identity_mismatch`](settings/identification.md#setting-full-auto-identity-mismatch) |

**Research saved before these rules.** Full Auto holds a Deep Research proposal saved before the
release rules that they may change (`research_predates_release_rules`): a soundtrack credited to
the act or a single taken as the album always; a soundtrack or compilation original, an album
titled as the song or flagged on another edition, or a flagged release beside another proposal,
when the approval writes its album. Research it again with `library.deep_research`.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Titles, track numbers and album frames](titles-track-numbers-and-album-frames.md) · Next: [The accuracy engine and accuracy evidence](accuracy-engine.md)
