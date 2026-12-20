# Metadata policy

This page states the policy behind every metadata proposal BeatNeat makes: how evidence becomes
a proposal, how the original album and date are chosen, how file names are formed, and where a
proposal ends and a write begins. It is for reviewers who want to know why a proposal looks the
way it does, and for developers who change the research or the writers. The individual rules,
their thresholds and the settings that govern them are in
[How BeatNeat works](business-logic/the-original-release-policy-in-brief.md) and the
[album choice rules](album-choice-rules.md).

## Contents

- [Evidence and decisions](#evidence-and-decisions)
- [Release policy](#release-policy)
- [Naming policy](#naming-policy)
- [Mutation boundary](#mutation-boundary)
- [Related documentation](#related-documentation)

## Evidence and decisions

BeatNeat keeps four things apart: the existing tags, the provider evidence, the candidate
proposals and your explicit decisions.

> [!IMPORTANT]
> A high confidence score is evidence, not authorization. Approving a proposal in Review records an
> immutable decision snapshot; it does not itself write tags, artwork, file names or folders.

### Sources of evidence

- **AcoustID** identifies recording candidates from a current algorithm-2 Chromaprint fingerprint.
- **MusicBrainz** supplies recording, release, release-group, artist-credit, date and edition
  context.
- **MusicBrainz recording genres** (bounded) may fill a missing Genre proposal. They are ranked by
  catalog count, normalized for display, kept with their provenance, and remain review-only.

### Recording and release confidence

Recording confidence and release confidence are shown separately, because one can be strong while
the other is unresolved. They use separately calibrated bands:

| Confidence | Bands | Why |
|---|---|---|
| Recording identity | 0.55 / 0.80 / 0.95 | The general thresholds. |
| Release | 0.33 / 0.44 / 0.48 | The release policy is deliberately narrow; a verified release score near its intentional 0.49 ceiling is therefore not mislabeled as unmatched. |

### Local identity cues

- An explicit `Artist - Title` file name is independent local identity evidence. An ordinary
  AcoustID candidate that conflicts with that cue cannot become Ready through raw confidence alone.
- The measured scan or fingerprint duration is compared with the expected recording duration. A
  difference greater than 12 seconds or 8 %, whichever is larger, blocks ordinary identification
  unless a known edit, mix, live or extended variant is declared. A missing reference duration is
  neutral and never invented.

### Byte-identical twins

A file byte-identical (by whole-file SHA-256) to the original of another file whose reviewed
metadata BeatNeat wrote is proposed exactly the values written to that twin. The twin's
committed, not undone, latest write is evidence a reviewer already weighed, so it is proposed
before any provider request and approved exactly as written.

- The copy's own manual decision or keep is never overridden.
- A twin that Full Auto approved under other album or credit settings than today's is left for
  Review.

### Credit aliases

Deep Research also queries a bounded local artist-credit alias when the canonical recording credit
is broader, such as a band credit that contains a named singer. Punctuation-insensitive,
token-subset matching lets both sourced credits support the same original-album search, without
treating them as identical or bypassing Review.

## Release policy

The original-album policy ranks a bounded, complete MusicBrainz release chronology: the recording
lookup's own list when it holds fewer than 25 credited releases, otherwise a paged browse. It
excludes compilation, greatest-hits, remix, live, soundtrack and similar secondary contexts,
including guarded title heuristics when the provider's type metadata is incomplete. The album, date,
track and disc values and edition labels remain proposals until they are reviewed.

### The policy in brief

| Rule | What it proposes |
|---|---|
| **Artist album first** | A song on an artist album takes the earliest official, non-compilation album owned by the performer (**Settings > Albums and releases > Album choice > Original-album policy**). |
| **Edits take the parent album** | Single and radio edits are scored on their own recording while the parent album is proposed; a remix-album file more than 10 % longer is an extended mix. |
| **Another performance, not an edit** | A file more than 1.5 times as long as the proposed recording is another performance, an extended mix or a medley: Full Auto keeps its album and date unless the fingerprint names the recording (Lou Rawls "World of Trouble", 441.6 s, is not the 191.5 s take on *Black and Blue*). |
| **Singles** | A song never released on an album uses its original single; a single later released on an album uses that album. |
| **Various Artists originals** | A song first released on a soundtrack or multi-artist compilation uses that release with album artist *Various Artists*, unless the act later released it on an artist album: then the first artist album is proposed and the soundtrack debut is marked. Full Auto never replaces the file's own soundtrack album with an artist album that did not provably come first. |
| **Track numbers** | An album change writes the new release's positions; when they are unknown, **Settings > Albums and releases > Album choice > Track numbers on album change** clears (the default) or keeps the old numbers. |
| **Full Auto** | Strong evidence is applied automatically; for moderate evidence **Settings > Automation > Full Auto > Moderate evidence** writes only the confident fields (the default) or holds the track for Review. |

### Recordings that count toward the earliest album

- **Same-length recordings.** MusicBrainz may file one take as several recordings. Research opens
  the act's same-titled recordings within 2 s of the one it found, so their albums count toward the
  earliest album.
- **The fingerprint's recordings.** The recordings the file's fingerprint names count the same way,
  also under another credit of the act: Jimi Hendrix "All Along the Watchtower" is not taken from
  "Hey Joe" (1975) when the fingerprint's own recording is The Jimi Hendrix Experience's on
  *Electric Ladyland* (1968).
- **Live sources.** A file from a live album is another version of the studio song, so Full Auto
  never writes a studio album for it.
  - A live album the opened recordings do not carry counts too: one cached album search finds the
    act's release group of the file's album title typed Live (The Band's *The Last Waltz*).
  - A recording the fingerprint names on the file's own album, typed Live, tells it as well.
  - Only a fingerprint that names the studio recording, at least as strongly as the live one, lets
    the studio album be proposed as strong. Example: The Moody Blues "The Voice" tagged *A Night At
    Red Rocks* is the concert take (score 1.0) the fingerprint names, not *Long Distance Voyager*'s
    (0.974, in a match listing both).

### Covers of the target album

A folder image, a sibling track's cover or the current Plex poster is offered for a candidate only
when it belongs to the candidate's album (a folder or sibling tags that name the album; a Plex album
of that title and act), and never when it is the file's own embedded cover. Plex takes an album's
poster from its files, so after an album change the file's previous cover would otherwise show as
the new album's poster.

### Album dates

- The proposed album date is the original release group's first-release date, not a later
  compilation or reissue date.
- That is the group's earliest **official** release: when MusicBrainz dates a group earlier than
  the recording's own editions, research reads the group's official releases, and a promotional,
  bootleg or pseudo-release date counts only when no official release is dated (Ne-Yo's *In My
  Own Words* is 2006-02-27, not the "2005" of its promotional sampler).
- MusicBrainz chronology is primary. A validated Wikidata album publication date or a strictly
  matched Apple track-catalog date may fill a missing chronology.
- If no source supplies a valid partial ISO date (`YYYY`, `YYYY-MM` or `YYYY-MM-DD`), the current
  tag is kept.
- Approval snapshots the effective date, and Apply rejects any manifest whose date differs from that
  durable decision.

### Edition qualifiers

Recognized trailing edition qualifiers such as remastered, deluxe, expanded, anniversary or special
edition may establish that an independent catalog result refers to the same canonical MusicBrainz
album. The proposal still keeps the canonical original release-group title and date; a
storefront's later-edition label never replaces them. Unrecognized title differences remain
separate albums.

### Spellings research keeps

A researched title, artist, album or album artist keeps the file's spelling when it only:

- drops the file's diacritics;
- drops an artist credit's edge punctuation; or
- loses information: all lower case, or without some of its spaces or punctuation
  ("exhale(shoop shoop)" for "Exhale (Shoop Shoop)").

Title case, typographic apostrophes, corrected spellings and added punctuation are written.

### Identity guards in Full Auto

Two Full Auto rules keep the file's own identity where research may have found another one:

- **Title words.** A proposal whose title differs from the file's title by words (not by case,
  punctuation, diacritics, a respelling, a featured credit, a version or remaster label, a part
  designation or numbers) may be another song that shares words ("Pretty Blue Eyes" for "Blue Eyes
  Blue"). Nothing is written unless the fingerprint confirms the proposed recording.
- **Renamed acts.** When Full Auto keeps the file's release (the identity route), a credit that
  renames the act ("The Supremes" to "Diana Ross and The Supremes", "P!Nk" to "Pink", "Matchbox 20"
  to "Matchbox Twenty") is written only when that release carries it: the file's album artist tag,
  or a proposal of the file's own album.

Review and manual approvals are unchanged by these guards.

### Genre, composer, producer and publisher

- These values are accepted only from bounded, structured provider claims, and map to `TCON`,
  `TCOM`, the `TIPL`/`IPLS` producer credit and `TPUB`.
- Blank, oversized or unstructured values are rejected.
- A missing provider value keeps the current frame. Sourced replacements are frozen in the Review
  decision and checked again by both the runtime and the database transaction guards.
- The same rule applies to Album and Date: the absence of provider evidence is never an instruction
  to delete an existing managed frame.

### File-name identity and the last-resort fallback

- Deep Research searches an explicit file-name identity before possibly stale embedded tags, and
  parenthesized-year text remains a weak cue. Title conflicts are rejected.
- Structured original-album research may follow a corrected canonical performer only when high
  recording confidence, a close duration and an independent artist-to-original-album relationship
  corroborate that correction. The conflicting local artist remains negative evidence that needs
  Review. This supports session-project and pseudonym cases without letting an unrelated
  fingerprint result override a reliable file name, and without song-specific hard-coded metadata.
- If bounded MusicBrainz recording searches, enrichment and structured original-album research all
  end without a provider-backed recording identity, an explicit `Artist - Title` file name may
  create one last-resort Review proposal:
  - Its recording provider shows as **Filename only · Deep Research fallback** or **Filename +
    duration · Deep Research fallback**.
  - Agreement with a reference duration can raise the score only into the manual-review range; an
    absent or contradictory duration stays explicit evidence.
  - Retryable provider failures suppress the fallback, and no file-name-derived proposal is ever
    approved or applied automatically.
  - Structured web album, date and credit fields may accompany it, but do not disguise its
    file-name origin.

### Independent structured album evidence

- Independent structured album evidence does not have to share the recording provider's release id.
  If MusicBrainz exposes only an opaque or incompletely typed collection, an exact artist and title
  Apple catalog relationship may propose the original artist album with its own source URL. It
  outranks the uncorroborated collection, but never bypasses Review or authorizes an automatic
  write.
- When several exact structured relationships exist, their sourced release dates are ordered before
  the album name or the provider's response order.
- A conflicting MusicBrainz release is withheld whenever it does not match the independently
  verified album, even when the collection inherited the recording's original date; matching
  reissues of the same album remain eligible.
- The verification revision is stored, so complete processing automatically rechecks proposals
  made under an older release policy.

## Naming policy

Naming is centralized in `domain/naming.py`.

- **Templates** use a closed set of twelve parts (`domain/naming_parts.py`), sanitize Windows reserved
  names and characters, and reject traversal, absolute paths and unsafe components. You choose
  **Keep current path and filename** or an explicitly previewed naming template.
- **Text between `<` and `>`** is left out when a part in it has no value. A part that can be missing
  (`{year}`, `{genre}`, `{track}`, `{disc}`, `{edition}`, `{release_type}`) must stand there.
- **Edition and release type** are optional folder parts. Only a pattern asking for them reads
  saved MusicBrainz recordings (`application/release_folder_evidence.py`). The approval, run,
  recording and release must match the written album title. Artist spelling may differ. Review
  previews the displayed choice on a worker. Rename counts the last applied choice left after Undo.
  - The edition is the cleaned release comment, up to 40 characters. A longer comment is omitted.
    The type is Live, Compilation, Soundtrack or Remix, in that order, then the primary type.
  - Each part uses the year vote. Three quarters of known values must agree. A known plain
    edition counts against a label. Unknown releases abstain. A tie or no votes keeps an
    existing value. Rename all songs together to change it. Neither part separates albums.
  - When two values of a requested part each account for at least a quarter of the songs, the
    preview explains the shared folder once. Values compare as Windows folder names. Apply,
    Bulk Apply, Rename and Full Auto expose `release_note` and `message` in `album_years`.
    Browser Review uses the same Apply messages.
- **One album, one folder.** The year, the genre and the first letter are settled once for all songs
  of an album (`domain/album_name_rule.py`, `application/album_name_parts.py`): the folder the song is
  in, else the folder the album's other songs are in, else what the same plan decided, else the year
  research found for this album or at least three quarters of its dated songs carry (one or two must
  agree). BeatNeat uses the genre research found. If research found none, the songs with a genre
  must agree. Only a Rename of every song of an album in one transaction may give it another folder.
  The renderer refuses a template that needs these values when no caller settled them.
  - **What is one album.** The template without its new parts decides. Where its folders hold the album,
    the songs it puts in one folder are one album, whoever their artists are. Elsewhere the album artist
    and the album title decide.
  - **Which folder is the album's.** The very one the template gives it, with its new parts or without
    them, and only with values that can be true: a year from 1860 on, the letter of an album artist, a
    genre of one of its songs or one BeatNeat knows. The folder 0.9.1 shortened for the song counts as
    well. A name that only looks alike or begins alike does not, nor does a folder of another template.
  - **A template without new parts** never comes here. It names every song by itself, path by path as
    0.9.1 does.
  - **After another template is chosen** nothing moves by itself. The next write files its song by the
    new one, and a Rename of the whole album brings all its songs over.
  - **The letter in a file name** is that of the song's own album artist. A folder has one only when all
    album artists of the album share it.
  - **Names.** Two names are the same when the file system says so
    ("Straße" and "Strasse" are two), and an existing folder is used as it is spelled on disk.
  - **Two albums and one folder name.** A year or a genre is left out when songs of another album are in
    the folder it would give, or when an album with that very title has approved or applied songs. A
    file that only waits in Review changes nothing. A folder the album is in already stays its own,
    unless more songs of others are in it than of its own.
  - **Several albums in one folder.** Where a template files them together, each album settles its own
    year, and the folder gets one only when they are the same.
  - **One album in several folders.** A Rename of the whole album gives it one. The folders stay apart
    only when the songs of two of them each agree on a year and these years differ. Then each folder
    gets its own year, or none when its songs agree on none. Where the template's folders do not name
    the album, all its songs get one year.
  - **What a Rename counts.** Only the tags of the songs it renames. It writes no tags and withdraws
    their approvals, so an approval that is not applied does not decide where an album goes. An Apply
    uses the approved values of the songs it writes.
  - **Folder pictures in a Rename.** They move after all songs. Songs of the same Rename may be in the
    old folder by then; any other audio there refuses the Rename. A picture whose name is taken in the
    new folder keeps its album where it is, and the other albums move.
  - **Long names.** The older parts get the room they had in 0.9.1. New parts that do not fit then are
    left out for the whole album.
  - **Scans, logs and playlists** go along after the songs when all of them get one new folder
    (`application/folder_rest_plan.py` decides, `application/folder_rest.py` moves), and the empty folder
    goes. The list is part of the confirmation. A folder that isn't clearly the album's own keeps its
    files, and files of any other kind always stay (`domain/album_extras.py`).
- **Placement.** A template that renders only a file name keeps the source's current folder; a
  template that renders folder components reorganizes relative to the saved library root. Review
  Apply, Bulk Apply, the standalone Rename, MCP, the API and the CLI all use the same placement
  rule.
- **Occupied destinations.** An occupied Review Apply destination is never overwritten: the rename
  is withheld while the approved tags are still applied at the current path. The standalone Rename
  reports and skips that track.
- **Legacy track and disc numbers.** Existing tags may use `0`, an oversized number or an impossible
  total as a legacy "unknown" position. Inspection normalizes an invalid number and its total to
  unknown; when only the total is invalid, the valid number is kept without that total. Apply and
  Rename repeat this normalization at their strict manifest boundary, so legacy inventory cannot
  block an otherwise valid approved change. No replacement position is invented, and explicit
  manifest values from a caller remain limited to integers from 1 through 9999.

## Mutation boundary

Apply is a separate, single-selection authorization after Review.

```mermaid
flowchart LR
  decision["Review decision<br/>immutable snapshot"] --> manifest["Versioned manifest<br/>manifest ID"]
  manifest --> confirm["Confirmation<br/>bound to the manifest ID"]
  confirm --> execute["Execute<br/>revalidate, journal, stage, verify"]
  execute --> promote["Promote without replacement"]
  promote --> removal["Source removal<br/>a separate decision"]
```

- **The manifest.** An immutable, versioned manifest binds the selected decision, the exact source
  identity (size, modification time, SHA-256), the managed tag values, the source and target, the
  operation-unique backup and staging paths, and whether source removal is required.
  Authorization is bound to that manifest ID; target promotion and source removal are separate
  decisions.
- **Execution** revalidates the source identity, records durable intent before it changes the file
  system, writes and validates a staged copy, publishes it without replacement and verifies the
  promoted identity.
- **What changes.** Managed frames may change. Unrelated ID3 frames and artwork are preserved unless
  an independently selected artwork transaction explicitly replaces the cover (`APIC`).
- **Recovery.** Append-only events drive startup recovery, History, rollback and restart-safe Undo.
  Concurrent or ambiguous bytes fail closed instead of being overwritten.

### Look-alike punctuation

Older taggers wrote filename-safe look-alikes instead of characters Windows forbids in file names.
They compare as their real character, and a write spells them with the real character:

| Look-alike | Real character |
|---|---|
| U+2024 (one-dot leader) | `.` |
| U+2236 (ratio) | `:` |
| U+2044 (fraction slash), U+2215 (division slash) | `/` |
| U+2217 (asterisk operator) | `*` |
| U+FF1F (fullwidth question mark), outside CJK text | `?` |
| U+01C0 (dental click), where no letter touches it | `\|` |
| U+29F5 (reverse solidus operator) | `\` |

- A proposal that differs only this way is a change.
- An approval that writes the file records the title, artist and album it keeps with the real
  punctuation, so the manifest still equals the approved values exactly, and the manifest repairs
  the album artist.
- An approval that changes nothing records the file's values unchanged, so a file that is not
  written keeps its bytes.
- The ellipsis and typographic apostrophes and dashes are real characters and are kept.

## Related documentation

- [Documentation index](README.md)
- [How it works](business-logic.md) and the [album choice rules](album-choice-rules.md)
- [Data safety](data-safety.md): the write transaction in detail
- [User guide: Review and apply](user-guide/review-and-apply.md)
