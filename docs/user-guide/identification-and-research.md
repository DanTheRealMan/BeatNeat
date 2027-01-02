# Identification and research

**[User guide](../user-guide.md)** · Previous: [Providers and accounts](providers-and-accounts.md) · Next: [Review and apply](review-and-apply.md)

Identification turns a track's fingerprint into sourced proposals. **Research** shows that evidence
track by track, and **Deep Research** keeps searching when the fingerprint alone does not lead to an
original album. None of these steps writes a file: every result is a proposal that waits for you in
[Review](review-and-apply.md).

> [!NOTE]
> Unresolved is preferred to invented confidence. When no original artist album can be proven, the
> track stays unresolved instead of receiving a guessed album, date or credit.

## Run identification

After fingerprinting, select ready rows and choose **Identify selected**. Provider work runs
outside the UI thread. The compact activity strip shows the current file name, the stage
(AcoustID, MusicBrainz, ranking, save), the elapsed time and, after the first file completes, a
moving-average estimate of the time remaining.

| Control | Effect |
|---|---|
| **Pause** | Takes effect at the next safe file boundary. |
| **Continue** | Researches the files a **Pause** left. |
| **Cancel…** | Asks first, finishes the active file and discards the rest, so the next research starts fresh. |

Every completed file stays saved under all four.

**A paused research survives a restart.** The files a **Pause** left, and whether it was Deep
Research, are kept on disk beside the library's database. Closing BeatNeat while research
runs pauses it the same way, after the current file.

- At the next start the research shows paused, for example "2 of 5 tracks done".
- **Continue** in the research panel or the activity strip researches exactly the tracks left.
- **Research** asks first: **Continue from 2 of 5 tracks** or **Start over**. So does every
  other way to start one: **Identify selected**, **Deep research**, Review's **Research again**
  and **Recheck the selected albums**, and the Assistant's **Start Deep Research**.
- **Cancel…** forgets the paused tracks. The group appears in **Activity** at
once as **Identification / Research** and then advances to its final summary under the same
operation identity.

Process To Approval also saves its exact path scope, pipeline stage and completed-unit boundary in
the application database. If the app exits, the next start offers **Continue**, which
continues at that boundary while the fingerprint, identification, research and artwork caches
protect the work already done. While it runs, independent Review, artwork, duplicate, Activity and
maintenance operations stay available; scan, fingerprint and integrity actions wait because they
share the Library's lifecycle state. Source-snapshot validation still refuses any file that a
concurrent authorized transaction changed.

## Review a paid recognition excerpt

AudD is off by default. In **Settings > Identification and research > Research > Advanced**, turn on
**AudD prepaid recognition** and store your own prepaid key. Enable online lookups in
**Network privacy**. Set **Spending limit for paid recognition** after deciding how much credit
to use. Its default is US$0.00. You fund the account separately.

Desktop Settings asks you to confirm any change to the pilot switch, invoice price or limit.
The confirmation shows the new pilot choice, quote, limit and how many more lookups the budget
covers. The total counts every confirmed or uncertain charge so far and does not reset.

In Library, right-click one unidentified track and choose **Review AudD recognition**.
Choose the start and length, then preview the excerpt. The preview names its price source and
date, the largest possible charge and the remaining spending limit. The published price is
US$0.005 before tax per lookup as of November 27, 2026. To use your own invoice amount, change
**AudD invoice price per lookup** in Settings. A lookup can consume one credit even if it
finds no match.

Play the full excerpt, check that you have permission to share it, and choose **Send excerpt to
AudD**. The app limits the excerpt to 10 seconds and requires that it end before the track ends.
Tracks over 64 MiB cannot be auditioned. AudD receives the exact WAV you played. AudD may use
de-identified, aggregated content to improve its service. The prepaid endpoint's retention
period is unconfirmed.
[AudD prepaid protocol](https://audd.io/auth.md) · [AudD terms](https://audd.io/legal/terms/)

Library track details and **Evidence used** in Review's **Why this proposal** panel show a
saved result labelled **From AudD paid recognition. Not confirmed**. It stays separate from the
track's tags and proposal. One attempt is recorded for each indexed track and exact source
digest, even if the file is copied or indexed again. A refusal after saving the attempt can
release the reserved charge and still use the track's attempt. Automation clients can read the
result with [`review.recognition.get`](../automation/reference/review-and-apply-operations.md#op-review-recognition-get).

## How identification works

Identify runs these steps for each track:

1. It requires a normalized current fingerprint.
2. It persists an immutable identification run with a file snapshot.
3. It persists AcoustID and per-recording MusicBrainz lookup jobs and results. Deduplicated ids are
   evaluated in score order, and the search stops when the leading persisted proposal reaches 80 %
   strong confidence. Below that it continues through the bounded candidate set until the options
   are exhausted, keeping the complete bounded release chronology of every evaluated recording.
4. It separates cached facts from candidate evaluation.
5. It builds explainable evidence and conservative candidates.
6. It distinguishes completed, no-match, partial, blocked, retryable-failure and terminal-failure
   outcomes.
7. It updates the fast current inventory projection without deleting normalized history.

What the providers contribute:

- AcoustID is limited to three requests per second and musicbrainz.org to one request per second (a
  self-hosted MusicBrainz mirror has its own rate; see [Providers and
  accounts](providers-and-accounts.md)).
- AcoustID explicitly requests recording links and stores only normalized, allowlisted match fields.
- MusicBrainz cache entries are rebuilt from validated recording, artist-credit and release fields,
  including the release group's primary type.
- A recording's releases come from its lookup when it lists fewer than 25 (the endpoint's
  linked-entity cap), each with its own artist credit. Otherwise they are fetched through bounded,
  paged browse requests instead of the truncated linked-entity set, so the chronology is always
  complete.

**Video and upload labels in file names.** A file named like a video upload, "Alex Warren - EMERALD
EYES (Official Video).mp3", "Muse - Hush (feat. Ellie Goulding) [Official Visualiser].mp3" or
"..._H264_AAC_360p.m4a", is compared without those labels: (Official Video), (Official Music Video),
(Lyric Video), [Official Visualiser], (Audio), (Official Audio), (Official HD Video), (HD), (HQ),
(MV), a year beside them, several in a row and a codec tail. A version marker is never taken off:
(Live), (Acoustic), (Remix), (Radio Edit), (Demo), (Video Version), (Live Video) and (REMASTERED)
stay for the rules that read them, and a featured credit in either title, "(feat.

Ellie Goulding)", names a performer, not another song. Compared with those labels, 13 of 18 such
files on one library conflicted with their correct fingerprint matches ("Fingerprint candidates
conflicted with the explicit Artist - Title filename").

**An edit the fingerprint confirms takes its parent album.** A music
video's intro or outro, or a single's shorter version, makes a file a few seconds longer or
shorter than the album track. When AcoustID matches the file at 0.90 or more to that edit (its
title and artist the file's, its length the file's), two catalogs (MusicBrainz and Apple Music,
Deezer, Wikidata or Discogs) name the album for the act, and the album track's length differs by
no more than an edit does (the file at least half as long, or at most two minutes and 60 %
longer), research accepts the song on its parent album, as the radio-edit and single-edit rules
say, and its evidence names the AcoustID score, the catalogs and both lengths. The setting
**Fingerprint-confirmed edit** (`album_choice_fingerprint_edit`: **Accept it on the parent
album**, the default, or **Hold it for Review**) decides it.

How a proposal is formed:

- Compilation, greatest-hits, remix, live, soundtrack and similar contexts are excluded from
  original artist-album proposals. **Settings > Albums and releases > Album choice > Original-album policy**
  (`original_album_policy`) proposes the earliest primary artist album (*Original artist album*,
  the default) or the earliest dated album-like edition (*Earliest dated album edition*). Review
  evidence explains the choice; it never applies it automatically. See [the original-release
  policy](../business-logic/the-original-release-policy-in-brief.md).
- Review proposals always include a resolved album. Identification never places a recording-only
  match in Review: it leaves that track unresolved and points you to [Deep
  Research](#deep-research).
- Candidate sets saved under an older policy are projected through the current original-album
  policy, so a verified primary album can become the recommended proposal without rewriting the
  historical provider rank.
- A change to the source file resets stale current state and keeps the historical runs and results.
- Cancelling identification stops before the next provider request, terminalizes queued attempts and
  never applies a partial candidate dossier.

## Duration integrity

When MusicBrainz supplies the matched recording's duration, identification compares it with the
local file's measured audio duration. A difference greater than 12 seconds or 8 % of the reference,
whichever is larger, becomes conflicting **Duration integrity** evidence. The Review queue marks the
affected track, and the dossier reports the local and reference time, the difference in seconds and
percent, and whether the file is shorter or longer.

> [!IMPORTANT]
> A duration anomaly is a reason to listen, never a reason to delete. The difference can be a
> legitimate edit, mix or silence, or a provider mismatch.

The Review **Duration integrity** column starts with the kind of a material anomaly and its
percentage, and the row's reason ends with the same note, for example *Duration anomaly (extended):
local 377 s vs expected 259 s (+46%).*

| Kind | Meaning |
|---|---|
| **extended** | The file is longer than the recording. |
| **medley** | Longer, and the title or filename names the proposed song plus another. Full Auto keeps a medley's title: "Chicago We Can Change The World" is not shortened to the album's 171 s "Chicago". |
| **shorter edit** | The file is shorter than the recording. |
| **possibly truncated** | Much shorter, and the integrity check reported damage. |
| **unreliable file header** | The header's playing time cannot be trusted (see below). |

An MP3 whose first frame carries a wrong, low bit rate and no VBR header reports several times its
real length from the header, which shows up as an anomaly of several hundred percent. BeatNeat
then compares the length fpcalc decoded instead and says so in the evidence (*Header duration
2692.9 s disagrees with the decoded 477.8 s*).

For an unlabelled album-version filename, a material mismatch also keeps the fingerprint result from
becoming Ready. A filename or provider label such as radio edit, long cut, remix, live or extended
keeps a strongly penalized version candidate available for your review instead of rejecting it
blindly.

## Exact source edition

In Settings, open **Identification and research**, then **Research**. Under **Advanced**, turn on
**Exact source edition** during Deep Research. Research can check an embedded barcode, catalogue
number, MusicBrainz release ID or disc ID when the current fingerprint and decoded audio length
also agree.

An adjacent CUE sheet can supply a disc ID when it lists each track of a complete CD as a separate
16-bit stereo 44.1 kHz FLAC or WAVE file with an unambiguous start. A successful Exact Audio Copy
rip log can do the same when its table and filenames match those files. Absolute paths in the
log must still name that folder. Research checks the actual audio lengths to verify where the
disc ends. Shared-image CUE sheets, explicit gap layouts and incomplete rips are skipped.

Discogs can corroborate a numeric release ID or HTTPS release link in a dedicated Discogs tag
such as `DISCOGS_RELEASE_ID`. Enable Discogs search and release data and configure a token.
Research looks for a single credited artist and a unique track with the matching title and length.

Open **Why** or **Evidence** in Review to see the matching key, edition and track. The
original-album rules still decide the proposed album. **Exact source edition** starts off.
See [Exact source edition evidence](../providers.md#exact-source-edition-evidence).

## How the original album is chosen

Recording confidence alone never makes a compilation the preferred album. Identify and Deep Research
continue through their bounded recording alternatives until a non-compilation artist album is found.
That sourced original-album context receives a limited ranking advantage without changing or
inflating the separately displayed recording-confidence score. For example,
`Phil Seymour - Precious To Me.mp3` resolves to the 1980 self-titled `Phil Seymour` release group
rather than the later `Wired for Sound` or `Radio Daze` compilations.

When only compilations carry the song:

- If MusicBrainz exposes only compilation contexts, Deep Research checks the structured web-album
  source and further recording alternatives.
- If no original artist album is proven, an official non-compilation artist Single/EP can supply the
  truthful first-release context (and its exact release and release-group artwork links). Otherwise
  the track stays unresolved instead of offering the collection for approval.
- When recording-to-release links are fragmented, a bounded exact artist/song release-group search
  checks up to ten results and orders the eligible Single/EP groups by first-release date. The
  resulting group also enables an exact Cover Art Archive lookup.
- MusicBrainz release-level artist credit is part of this proof: a generic album credited to Various
  Artists is treated as a compilation even when its release group's secondary-type field is empty.

How collections are recognized:

- Catalogue titles such as **Icon**, **Playlist**, **The Collection**, **The Singles**,
  **Super Hits**, **Original Hits**, **Hit Singles** and **The Number Ones** are collection contexts
  even when a provider omits the Compilation type.
- The same guard covers Greatest Hits / Best Of / Collection / Anthology / Singles wording, branded
  chart packages (Billboard, NRJ, NOW), numbered Hits/Classics sets, Top-N charts, music-history,
  category-legends and classic-song packages, decade retrospectives, decade-plus-genre series such
  as *The 80's: Pop Explosion*, explicit year ranges and other bounded series markers.
- Collection filters also include "complete works", "complete recordings", "collected works", career
  retrospectives and box sets, so later catalogue packages cannot outrank a self-titled original
  album.
- A bare ambiguous title such as **Gold** is not rejected by keyword, because an unrelated artist
  may have a legitimate original album with that short title. It is held until an exact online
  release-group lookup proves it is the artist's primary Album. For example, Puddle of Mudd's
  "Spaceship" resolves to the 2009 studio album *Volume 4: Songs in the Key of Love & Hate*, not the
  later *Icon* catalogue release.
- Keywords are only the first defense. A proposed album that comes from a web or track catalog but
  is absent from the recording dossier is searched online by exact artist and album, and accepted
  only when MusicBrainz independently classifies its release group as a primary Album without
  compilation, soundtrack, live or mix types. A missing or conflicting result is deferred, not
  guessed. The saved classification is reused for the other tracks of the same album cohort.
- Folder names, Plex's current album and nearby cover art never count as original-release proof.

Processing a track again, or Deep Research, replaces an older collection proposal using the current
versioned ranking policy. Older proposal proof versions and chronology caches are invalidated, so
**Process to Approval** researches those rows again instead of keeping the stale proposal. A
proposal an older policy created is never silently grandfathered: Review marks it
**Album Recheck Needed** (see [The Review queue](review-and-apply.md#the-review-queue)).

## When original-album research is incomplete

An album appearing in a store catalog does not prove that this recording belongs on the original
album, so Full Auto keeps uncertain metadata and artwork as they are.

- When the current proposal's release-provider work had a temporary failure and has a saved retry
  time, the hold is reported as **Provider retry queued** instead of a final manual review. The
  exact-selection batch runner can revisit it between chunks, within its retry limits.
- Provider recovery must still produce enough original-release evidence: being eligible for a
  retry is not an approval.
- Completed research and ambiguous later-edition tracks stay in Review, and your **Keep Current**
  and other explicit Review decisions stay protected.

## Research selected tracks

Check one or more rows in Library and choose **Research album**: the page opens and starts with
those tracks. Or open **Tools > Songs and albums > Research** and choose there. Research uses the AcoustID and
MusicBrainz pipeline and saves proposals for Review. It writes no file. Apply and Undo take place
in Review and Activity.

**Choose the tracks.** Under **Tracks**:

- **Selected in Library** takes the rows checked there. For one album, select it in Library.
- **Not identified yet** takes every track without an answer: nobody researched it, or research
  could not finish it, for example because a source did not answer. Personal recordings stay out.
- **A folder…** takes the Library's tracks in that folder.

The line below says how many tracks can be researched and about how long it takes.

- A track without a fingerprint is left out of the run and listed. **Fingerprint and research**
  makes its fingerprint first, then researches it.
- Some audio can't be fingerprinted, for example a damaged file or a very short clip. Such a track
  is left out too, and counted apart. **Deep research** can look it up by its tags.
- The line also counts the tracks research can't start with: files whose drive or folder did not
  answer at the last scan, and personal recordings. **Research has an answer for every track**
  appears only when there are none.
- Files you deleted or moved are only named: **3 files are no longer there**. They leave nothing to
  research.
- **Try deep research on tracks it can't place** starts [Deep Research](#deep-research) by itself
  after the run, for the tracks that still need it.

**While it runs**, the page shows how many tracks are done and how many proposals there are so far.

- **Pause**, **Continue** and **Cancel…** control it. You can leave the page.
- A track it has not reached stays **Waiting**. It is not counted as "couldn't place".
- One track that can't be researched never stops the others. It may have lost its fingerprint
  because the file changed, or be gone from the library. The list names it with the reason.
- The counts follow every track. A list of more than 2,000 tracks is filled again every 10 seconds.
- When this window can't change the library, the background server researches the tracks, up to
  256 at a time. The page says so and shows its progress and results. If the server stops or
  does not answer, or is busy with another job, the page says that too.

**The result.** The card says how many proposals wait in Review and what they change. **Open in
Review** shows exactly those, with their evidence. After a restart the card still counts the whole
run. The list below starts with the tracks that need you here. The buttons above it show the
others, for example **Already right**.

- **No proposal for these tracks** means that every track got an answer. When some did not, the
  card says **No new proposals**, how many have no answer and why. The **Check** step then has no
  green mark and says, for example, **3 not checked**.
- **Not finished**, above the list, shows the tracks a source did not answer for, and the ones
  research did not reach. Research them again later.
- A proposal whose album is too unsure for Review is listed under **Couldn't place**.
- **Deep research** looks again at the tracks it couldn't place, up to 256 at a time. The next
  click goes on with the ones it has not tried. Select a track to try it once more.
- **Fingerprint and research** leaves out tracks it tried in the same way.
- **Show in Library** opens the listed tracks there.
- Select rows to use a button on those alone.
- A double-click opens a track's proposal in Review, or the track in Library.

## Deep Research

Deep Research is for fingerprinted tracks that remain unresolved. Start it with **Deep research**
in Research or **Research again** in Review (under **More**, and at the top of the evidence drawer).
It needs Online lookup and MusicBrainz enabled, but no AcoustID key. In Research, a track without a
current fingerprint is left out, because its length can't be compared. A track whose audio can't be
fingerprinted is researched from its tags, its file name and its length. Deep Research is read-only: Review
approval and Apply are still required before any metadata or artwork changes.

**How it searches.**

- It parses bounded clues from the current Title/Artist tags and from filenames such as
  `2 Live Crew - Me So horny.mp3`. An explicit `Artist - Title` filename is searched before the
  embedded tags, because the tags may be exactly what needs repair. Parenthesized filename years are
  weak hints and are removed for fallback searches.
- It searches MusicBrainz recording data with progressively relaxed queries, compares the local
  duration with the expected recording lengths, and considers provider-labelled variants such as
  radio edits, DJ edits, remixes, extended mixes, instrumentals, live versions and remasters.
- It keeps going through bounded artist and title-only searches even after a strong recording match,
  because that match may link only to a later collection. It checks the complete paged MusicBrainz
  chronology, invalidates older limited chronology cache entries, rejects collection-titled
  structured web matches and never substitutes a compilation as the original album. If no primary
  artist album can be proven, the track stays unresolved.
- Strong results are enriched with the same complete release chronology and appear as normal sourced
  Review proposals.

**Structured web evidence.** When the leading recording is album-incomplete, or competing recording
entities disagree, Deep Research also searches Wikidata's structured entity data for a matching
performer and a `single taken from the album or EP` relationship.

- A matching MusicBrainz release-group identity corroborates and promotes the original album. Its
  structured publication date is kept as the proposed album date when MusicBrainz chronology is
  missing. For example, the lookup can connect `Me So Horny` by `2 Live Crew` to
  `As Nasty as They Wanna Be` even when the highest raw recording-search hit links only to a later
  compilation.
- The Wikidata entity page and the reasoning appear in Evidence; the result is still a proposal that
  needs review.
- The same bounded entity graph may contribute genre, composer, producer and record-label claims.
  They keep the Wikidata evidence URL and remain independently reviewable tag proposals.

**The filename and the performer.**

- Structured album research compares the canonical MusicBrainz performer with an explicit filename
  artist. A shared title and a similar duration cannot by themselves replace that performer: when
  the filename artist and title independently resolve to an original album, the conservative
  filename-backed proposal wins; otherwise the track stays unresolved. Artist aliases that normalize
  to the same credit still agree.
- A result with a conflicting title is rejected. A close song length is required for the narrow case
  where independent album evidence proves the performer credit should be corrected.
- In ordinary fingerprint identification too, a conflicting explicit filename keeps a candidate from
  becoming Ready, whatever the provider's raw confidence.

**The filename-only fallback.** As the final fallback, after every bounded recording and
structured-web path is exhausted, a filename that explicitly contains `Artist - Title` can support
one conservative Review proposal, but only when structured research also identifies an original
album.

- The Review Provider column and the Library Identification column say **Filename only** when no
  reference duration corroborates it, or **Filename + duration** when an agreeing indexed result
  also matches the local fingerprint duration. Evidence shows the exact local and reference seconds,
  the mismatch, or the lack of a reference.
- The fallback is never created for a retryable provider outage, never reaches high confidence and
  never bypasses Review or Apply.
- Fields that structured web research found (original album, date, genre, composer, producer or
  publisher) stay separately sourced, while the recording identity stays visibly filename-derived.

**Progress and limits.** Query and enrichment attempts appear in Activity, and bulk
progress shows the current file, the provider stage and the ETA. **Pause**, **Cancel** and
restart-safe **Continue** keep the completed per-file results.

| Limit | Value | When it is reached |
|---|---|---|
| Ranked recording alternatives fully enriched per track | 8 | Lower-ranked alternatives are not enriched. |
| Total time budget per track | 180 s | The row becomes a retryable failure with its completed evidence kept. |
| Provider-progress watchdog | 45 s | The same: a row can never stay Running indefinitely. |

## Discogs in Deep Research

With the **Discogs catalog** row enabled and its token stored (see
[Other credentials](providers-and-accounts.md#storing-provider-credentials)), Deep Research also asks Discogs for
the artist's original album when MusicBrainz finds none:

- A Discogs master counts only when its own tracklist lists the song (the exact catalog track,
  compared by duration).
- Deep Research skips Discogs when MusicBrainz and Apple already prove the album and the song's
  length, so Discogs is asked only when it can still add proof. Its tracklists are cached for a
  year.
- A catalog-only proposal whose Discogs album master lists the song within 3 s of the file shows
  the edition *Catalog-only album · Discogs tracklist confirms · Review required*; it stays
  review-only.
- The same token authenticates exact linked-release artwork lookups at Discogs's higher rate limit;
  the MusicBrainz lookup behind that artwork follows MusicBrainz's own rate limit.
- The Discogs release proof for old singles, LPs and 78s is a separate group of rules; see
  [Accuracy evidence: Discogs release proof](settings.md#accuracy-evidence-discogs-release-proof).

## Research commands in Review

For one or more Review rows, **More** (in the decision row) keeps secondary work and recovery in
one menu; the evidence drawer's **Research again** runs the same Deep Research.

| Command | What it does |
|---|---|
| **Analyze the album group** | Two or more rows: shows the album-cohort evidence (below). |
| **Research again** | One or many rows: runs [Deep Research](#deep-research). |
| **Recheck the selected albums** | Selected rows that carry an album-recheck recommendation: the recommended cancellable Deep Research path. |
| **Recheck all original albums** | Pages across every current proposed or approved Review track, legacy proposals included, and runs Deep Research again. |
| **Recheck filename conflicts** | Finds current Ready rows whose proposed title or performer contradicts an unambiguous `Artist - Title` filename and runs the same cancellable Deep Research again, writing nothing. |
| **Approve with my values…** | Approves your own values for one track, with a required evidence note, when research never offered the right release ([Approve Values](review-and-apply.md#approve-values-your-own-values)); also in Approve's menu and on `C`. The queue-wide recheck skips such approvals. |
| **Keep selected unresolved (N)** | Records an intentional dismissal. |

**Album cohort analysis.** The collection analyzer groups metadata-readable files into album cohorts
and proposes supported album artist, track and disc totals, date and genre values. It reports
duplicate positions, conflicting totals and out-of-range values instead of silently correcting them.
Select between 2 and 500 rows and choose **Analyze the album group** to see that bounded evidence.
Cohort analysis neither changes the inventory nor writes tags.

## Research again after a rule change

- Changing a research setting makes the next processing pass research again the tracks whose
  research is not settled under the new value. Your own approvals are always written as you made
  them.
- Full Auto holds a proposal researched under older release rules that the current rules may change
  (a soundtrack, a single, an album titled as the song). **Research again** (or
  `library.deep_research`) brings it up to date.

## File tags a tagger guessed

When a file carries AcoustID or MusicBrainz ids but its file name and folders name another song
and act, research proposals that only repeat its tags wait for Review with less confidence
(**Settings > Identification and research > Recording identity > Tagger's identity against the file name**,
`research_embedded_identity_conflict`).

## AI evidence for hard tracks

Two optional helpers look at the hard tracks research could not settle: the proposals waiting in
Review with a lead under the hard-track threshold (**Hard tracks**,
`research_hard_track_threshold`), the lowest scores first. **AI evidence asks about**
(`ai_evidence_tracks`) can add every track research proposed nothing for. Both helpers are off
by default. Both are **evidence only**: what they
find appears in Review's **Why this proposal** under **Evidence used**, and it never writes a file,
a tag, a cover or a decision.

**The AI research report** (**AI report provider**, `ai_research_report_provider`):

- **Claude, OpenAI or Grok** searches the web for the recording and the release it
  first appeared on, and names its sources. A source counts only when the provider's own search
  returned it. A Deezer citation is shown as **not used (Deezer)**. A report citing only Deezer
  is shown as an uncited hint.
- **Ollama or LM Studio** answers from what the model knows. It has no web access,
  so its answer cites nothing: Review shows it as a hint, and it never counts as evidence (a
  local model mostly repeats research's own proposal).
- **Gemini** is an opt-in choice for the current Review selection. Under **Why this proposal**,
  choose **Ask Gemini**, then **View Gemini result** to open the answer, sources and Google Search
  Suggestions once in your default browser. BeatNeat keeps the answer in memory until you view
  it or move on. It never saves or caches the answer, and the answer never counts as evidence.
  [Google Search grounding terms](https://ai.google.dev/gemini-api/terms#grounding-with-google-search)
- **A custom OpenAI-compatible endpoint** returns uncited hints. Set its address in Assistant
  settings and enter both token prices, or mark a free server on this computer as free.

**Cover image reading** (**Cover reading provider**, `ai_cover_reading_provider`) reads a track's
embedded front cover with a vision model. Choose Ollama or LM Studio for local reading, or choose
Claude, OpenAI, Grok, Gemini or an image-capable model at a custom endpoint. It reports the album title and the artist printed on it, other printed text, catalogue
marks, disc or side labels, and whether it is a generic sleeve. Identical covers of an album are
read once.

What leaves the computer:

- The report sends the artist, title, album, album artist and year tags, the length, research's
  three best proposals and their evidence summaries (none that names a path). With **AI report
  sends** (`ai_research_report_sends`) set to names, it also sends the file name and the names of
  its folder and the folder above. Never a drive, a share, a full path, a credential or audio.
- The cover reading sends only the picture, scaled to at most 1,024 pixels.
- `library.ai_research_report.list` shows the exact text sent for every track.

Costs and caps apply to paid providers. See the [provider setup and price table](../providers.md#ai-evidence-the-research-report-and-cover-reading).

In **Settings > AI providers > AI evidence**, choose **Compare paid services**. The table
shows recorded spending or holds, the limits in your draft, remaining balances and reset
periods. **AudD settings** opens the original approval and price controls.

**Combined monthly limit** starts at **No shared limit**. Set it to zero to block paid
reports, cover readings and AudD lookups, or enter up to $10,000. A request must fit
the remaining shared balance as well as its own limits. This check uses the AI item cap
or the AudD quote. The provider can report a higher actual charge after a request.
The combined balance resets each calendar month in UTC. AudD counts uncertain charges
in the month reserved and keeps its separate lifetime limit. Each excerpt still needs
your approval. No budget enables a service, and local models have no charge.

In the terminal, HTTP API and MCP, use `settings.update` with
`ai_evidence_monthly_ceiling_usd` (a dollar amount or `null`) and read the balances
with `library.ai_evidence.spend`. The combined limit stays on this computer.

- A track starts only while this run's and this month's remaining budgets each still cover the
  per-track cap (**AI report cap per track**, **budget per run**, **budget per month**). The cover
  reading has its own three caps.
- **AI report searches per track** sets the requested search limit. Claude and OpenAI searches
  cost $0.01 each. Grok searches cost $0.005 each.
- Grok research checks a cost estimate against the three available budgets before sending.
  Grok only reports its charge after each request, so a limit can be passed by part of one
  request. The run records the charge and stops at the limit.
- The provider's usage report supplies the numbers used to estimate each request's cost.
  `library.ai_evidence.spend` shows this month's spend against the caps.
- Store the selected provider's shared key in **Settings > AI providers > Assistant key > Change…**.

How to run them:

- Submit `library.ai_research_report.run` or `library.cover_reading.run` as an operation run
  (`operations.runs.submit`, the MCP tools or the terminal). It counts the tracks first, shows a
  percentage and an estimated time, and has **Pause**, **Continue** and **Cancel**.
- `count_only` counts the tracks and gives the cost ceiling without sending anything.
- Answers are stored as they arrive: **Continue**, or any later run, sends nothing for a track
  already answered; `refresh` asks again.
- With **AI answers in research** (`ai_evidence_in_research`, on), research's next pass adds the
  stored answers to its evidence for the track.
- A large local model can take minutes to load the first time, and a request waits at most 60
  seconds for its first word. After three failed requests in a row the run stops and says so:
  load the model first (for example `ollama run gemma4:26b`), then **Continue**. A run keeps its
  model loaded for 30 minutes.

## Finding cover artwork

With online lookups enabled, **Find cover art** searches for covers of the selected Review proposal.
Review also starts this bounded search by itself when the selected proposal changes the Album or the
source has no embedded cover, and selects the top recommendation. **Find cover art** repeats the
search at any time.

**Where it looks.**

- Exact release and album-group entries in Cover Art Archive.
- Same-folder images and exact-album sibling artwork, and configured path-matched Plex artwork.
- A strictly filtered Apple public-catalog search, and a credential-free, strictly matched Deezer
  album/recording source ([Ask Deezer](providers-and-accounts.md#storing-provider-credentials) turns it off).
- Discogs, when the Discogs catalog and its token are set up: the Discogs releases that MusicBrainz
  links (a 78's label, an EP's sleeve) whatever else was found, the album's Discogs master (often
  the original LP's front when the stores only have a CD reissue) and, for a release before 1970,
  the single's own pressings. A single titled "Till the End of Time / Love Letters" is also searched
  by its A-side, the title Discogs lists it under.
  **Settings > Covers and art > Cover sources > Candidate covers: Discogs sources** (a reviewer's discovery by default; or
  every discovery, Full Auto's and research's too; or never) and **Discogs: search the A-side** (on)
  change this.
- Optional sources include Fanart.tv, TheAudioDB, [Last.fm](providers-and-accounts.md#lastfm-covers)
  and Brave Image Search. They use keys stored in Windows credential storage under **Settings >
  Covers and art > Cover sources**. Last.fm is off by default. It requires your own API key and
  an active Last.fm Pro account for small, personal, non-commercial use only. Its
  [API terms](https://www.last.fm/api/tos) prohibit programs from using its images.
  Brave provides broader results with strict SafeSearch, quoted artist/album queries,
  square and minimum-size filtering, proxied
  previews and visible source provenance. Its candidates require manual review by default, and Full
  Auto cannot use them unless the separate web-fallback policy (`allow_web_artwork_in_full_auto`) is
  on.

**How it widens and filters.**

- If the first wave finds fewer than three structured choices, the search deep-searches a bounded
  set of other editions in the same MusicBrainz original-album group and may follow an exact linked
  catalog, so one poor cover cannot end the search. A verified "Living Years" proposal, for example,
  searches every known exact MusicBrainz edition besides Apple and the album group, instead of
  relying on one edition whose Cover Art Archive entry may be empty.
- When the proposed artist and album are known but the proposal has no MusicBrainz release-group id,
  a bounded MusicBrainz album search accepts only an independently exact artist and album match that
  is not a collection, then checks that group's Cover Art Archive editions. This is the general
  fallback for independently released and poorly cross-linked albums; it adds no track-specific
  exceptions.
- Apple artist matching accepts an exact primary credit followed by explicit collaborators (for
  example `feat.` or a comma-separated credit). A generic one-word album search cannot accept an
  unrelated artist merely because the album title matches.
- Apple results may carry a recognized remaster, deluxe, expanded or anniversary qualifier and still
  match the proposed original album. Unrelated releases and loose web-image matches are rejected.
- Catalog-only search from artist, album and title remains available when no release id exists.

**How results are shown.**

- Results are ranked within per-source and total bounds and show provider provenance and decoded
  pixel dimensions. Approved front covers rank first, and the largest verified preview dimensions
  break otherwise equal choices. The dimensions survive proposal approval and queue refreshes; after
  retrieval, the selected candidate's thumbnail dimensions are replaced with its verified full-image
  dimensions. Results stay tied to the selected Review proposal.
- Images appear as soon as each safe preview is decoded and are continuously reordered best to
  worst. Safe previews already discovered stay visible and usable. If a provider's preferred
  rendition cannot be downloaded or decoded, alternate declared renditions are checked; a candidate
  with no safe preview is omitted instead of appearing as a blank, dimensionless tile.
- The gallery contains only the images. Provenance, dimensions and ranking evidence are on each
  preview's tooltip. While discovery runs, live preview and status labels use a lightweight
  plain-text rendering path, so background image decoding cannot block Review.
- The proposed cover appears below the current artwork with an indigo pending border; approving the
  proposal outlines it in indigo and keeps it for Apply. Its verified decoded pixel dimensions stay visible
  beneath the preview. The gallery highlights the image shown in the **Proposed cover art** card in
  indigo, then outlines it after approval, so the choice stays clear while better-ranked images stream in.
- If a provider's original image exceeds the safe decoded-pixel envelope, the proposal uses the
  already decoded highest-ranked safe provider rendition. An unsafe rendition with no validated
  fallback is refused, never embedded.

**Viewing a cover.** Double-click the selected proposed cover, or focus either proposed preview and
press Enter, to open its already validated preview immediately while the search continues in the
background. After discovery completes, the same action (or **View full resolution**) retrieves the
optional full-resolution image. Both views scale to fit the resizable window. **Zoom out**,
**Zoom in**, **100%** and **Fit**, and the mouse wheel over the preview, affect only inspection,
never the image bytes selected for embedding.

**Progress, cancelling and timing.** A graphical live search panel shows preparation,
provider/edition search, safe-preview validation, ranking, per-provider outcomes, candidate count,
current detail and elapsed time. Its availability guidance, progress and final result appear in that
panel; **Find cover art** sits directly after **Search Discogs** in the compact provider-action row.
Refreshing the same selected Review row does not cancel its search. Selecting a different row
reports **Selection Changed**; only the explicit cancel action reports **Cancelled**.

<details>
<summary>Artwork search limits and timing</summary>

| Limit | Value |
|---|---|
| Independent sources searched in parallel | the saved parallel-source limit (`artwork_max_parallel_sources`, 6 by default) |
| Safe preview validation rate | 2 per second, independent of the Providers **Requests per second** setting, which keeps governing the metadata APIs and their stricter limits |
| Preview cache | bounded and in memory, so repeating a search or processing another track of the same album reuses previews at once |
| Provider fan-out | accepts no new work after 55 seconds and returns the candidates already validated |
| Each artwork metadata request | 12-second ceiling; dependent album-edition, linked-release and preview work shares the same deadline |
| Preview transport | separate 10-second ceiling; independent previews validate concurrently under the same worker and total-byte limits and cannot begin after the deadline |
| Interactive search | stops by itself after 90 seconds, so an unavailable source cannot hold Review |

**Cancel Artwork Search** stops after the active bounded provider request. The deadlines leave the
worker time to publish a normal partial result instead of racing the outer cancellation timer.

If the previous track's provider request is still closing when the selection changes, the new
track's automatic lookup stays visibly queued and starts as soon as that worker is released. The
one-shot suppression is recorded only after the new search actually starts, so a transient worker or
per-file processing conflict cannot silently consume the lookup. If an older provider ignores
cancellation, BeatNeat retires the previous worker without waiting for that bounded network
request; its late result is discarded and cannot update the newly selected track.

</details>

## How the artwork search ranks covers

- **The album's own edition** (Settings > Covers and art > Cover editions > **Cover editions**, `artwork_edition_ranking`,
  on). The search ranks the album's own explicit or clean edition first when the candidate or the
  file names it (or the release's own scan shows it), places Remastered, Deluxe and similar store
  entries below the original edition's copy, ranks stickered scans down and prefers a 1960s
  single's own sleeve or label over a store graphic. Apple previews are 600 px.
- **The original country's front** (**Cover country**, `artwork_original_country_front`): the
  album's original country's front cover first, another country's issue only when nothing else is
  usable; or any country.
- **Self-titled albums.** A reviewed Discogs cover of a self-titled album must come from the
  album's own edition (Duran Duran's 1981 debut refuses the 1993 album's front).
- **Various Artists masters on Discogs** (**Discogs: Various Artists masters**,
  `artwork_discogs_various_artists_master`): a Discogs album master credited to Various Artists,
  titled as the album and first released in its year, is the album's cover (Baz Luhrmann's
  "Something for Everybody").
- **Representative covers** for a release with no cover of its own (Settings > Covers and art > Representative covers):
  - **Representative covers: film or TV tie-ins** (`representative_cover_tie_in`): a cover from a
    film or TV tie-in single is offered after the act's other images.
  - **Representative covers: keywords** (`representative_cover_keyword_overrides`):
    `source = keywords` pairs the keyword-image search uses instead of the title's words, for
    example `Budweiser = Budweiser neon sign`.
  - **Representative covers: same-name acts** (`representative_cover_same_name_acts`,
    *Disambiguate*): a clip of the film Caddyshack is never represented by a DJ called Caddyshack.

## Covers for singles and pre-LP releases

A single from before the LP era often has no picture sleeve, and a popular song's first page of
search results can hold no 78 at all, so the search for a single works differently:

- **Linked Discogs releases** (`artwork_include_linked_discogs`, off by default), or
  `include_linked_discogs: true` on `artwork.discover`, always asks the Discogs release that
  MusicBrainz links for its images, so a pre-LP single without a picture sleeve offers its label
  scan for review. Each search then makes up to three more rate-limited requests.
- For a single, an EP or a release before 1970, the linked Discogs release is always asked, and the
  single's own 7-inch and 78 rpm releases are searched on Discogs (with the Discogs catalog and its
  token): **Linked Discogs for singles** (`artwork_linked_discogs_for_singles`) and **Discogs single
  releases** (`artwork_discogs_single_search`), both on. A store's modern graphic of such a single
  is marked as a store graphic.
- The Discogs search for a single asks the 78s and singles of the song's original year first, never
  offers bootlegs, leaves out reissues and later pressings, ranks a single or a 78 above an EP and
  the US or UK first issue first, and offers an undated release only when nothing dated is found.

| Setting (Settings > Covers and art > Discogs singles) | Key | Default |
|---|---|---|
| **Discogs searches per single** | `artwork_discogs_single_requests` | 3 |
| **EPs in the single search** | `artwork_discogs_single_eps` | After the singles and 78s |
| **Reissues in the single search** | `artwork_discogs_single_offer_reissues` | Off |
| **Undated releases in the single search** | `artwork_discogs_single_offer_undated` | On |
| **Years after the original year** | `artwork_discogs_single_year_window` | 2 years |
| **Preferred pressing countries** | `artwork_discogs_single_countries` | US, UK |

What Full Auto does when the best cover of a single is a store graphic is described in
[Full Auto and batch processing](full-auto.md).

## Your own cover: an image file or an image URL

Some albums have no cover any provider describes: a live recording of a concert, a "Test Tones" or a
"Comedy" collection. Select the track in Review (for a bootleg, first record its values with
**Approve Values**), then use the buttons next to **Embed the selected artwork**:

- **Choose an image file…** opens a file dialog in the track's folder. Pick a JPEG or PNG file: a photo
  the taper put in the show folder, or any image you prepared, on a local drive or a network share.
  It needs no online lookup and is checked like every provider image: a regular file of at most
  25 MB, a real JPEG or PNG that decodes completely, at most 16,384 pixels a side and 40 megapixels.
  The status line shows its size and the start of its SHA-256.
- **Use an image URL…** takes an HTTPS address of an image on Cover Art Archive, Apple, Deezer or
  Discogs, for example the cover of the act's official release of that show, or of another album you
  found by searching. Online lookups must be on; Embed (or **View full resolution**) downloads it
  from that provider with the usual checks. Other web addresses are refused.

The image joins the cover gallery after the discovered covers and is selected (Follow the best turns
off). Like a discovered cover, it gets a verified backup and an Activity entry. You can offer it
to the album's other tracks and update the Plex poster. **Undo** is available when the backup
is kept.

> [!WARNING]
> If you edit or replace the image file after choosing it, Embed refuses it and leaves the track
> unchanged. Choose the file again.

Automation accepts `image_path` or `image_url` in `artwork.embed.preview`. Its `backup_retained`
field tells you whether the confirmed write will keep the original for Undo. Full Auto accepts
`artwork_choices` (see [automation.md](../automation.md)).

## Covers for the album you supply

`artwork.discover` takes your own album values (`reviewer_values`: album, album artist, date)
instead of a Review candidate and searches that album the way it searches approved values. The
covers of a values row therefore come from the same ranking, and the image you choose is found again
by Full Auto and by the cover-only write.

<a id="representative-covers-0786"></a>

## A cover for a release that has none

A private CD, a children's budget album, a DJ mixtape or a bootleg often has no cover anywhere: no
catalog lists it and no search finds it. In [Write a cover](review-and-apply.md#cover-only-0771), choose *Images
discovered for this track* and press **Find a Representative Image** (an online lookup). It lists
images that stand in for the missing cover, nearest first, each marked *representative* in its
caption:

1. **The act's own album** closest in time to the album's date. An album that also names the track's
   theme or words comes first, for example the act's own Christmas album for a Christmas disc; a
   hits collection only when nothing else exists.
2. **A photo of the act**: the act's image on Wikidata (a free-licensed Wikimedia Commons file),
   Deezer's artist picture, or an image of the act's Discogs page.
3. **An image of what the words name**: a free-licensed Wikimedia Commons photo of the themes,
   places and words of the album and title ("Wedding March": a wedding and a pipe organ; "Easter
   Party Music": Easter eggs; a Christmas song: a Christmas tree; "San Antonio Rose": a red rose and
   San Antonio). Disc and track numbers, dates and similar noise are left out.
4. Last, **a generated text cover**: the album and the artist in clean type on a quiet colour.

The texts searched are the album values shown (album, album artist, date) and the track's title and
artist. Each Wikimedia image names its licence and author. Pick one, **Preview** (the details say
*Representative cover*) and **Write cover…** as for any cover.

The write is recorded as representative, so the cover-upgrade check (`artwork.cover_upgrades.check`)
can find an original cover later; until then the file keeps the stand-in. The stand-in counts for
the file wherever it is now: a later rename, standardized name or move into an album folder does not
lose it, and a different file that later takes the old name does not inherit it. A newer cover
written to the file replaces it.

Full Auto never chooses a representative cover by itself unless **Settings > Covers and art > Representative covers > Representative covers in Full Auto** says so. A cover you pinned for Full Auto (a cover decision or a reviewed pin)
is written like any reviewed cover.

| Setting (Settings > Covers and art) | Default | Choices |
|---|---|---|
| **Representative covers: kinds** | the act's album, a photo of the act, an image of the words | which kinds are searched and their order (**Move Up**, **Move Down**) |
| **Representative covers: generated text cover** | On | offer the generated text cover last |
| **Representative covers: Wikimedia licences** | every free licence | every free licence, free without share-alike, or public domain and CC0 only |
| **Representative covers in Full Auto** | only a reviewer's pin | only a reviewer's pin, never (even a pinned one waits), or automatically when no original exists |

## Text on generated covers

Generated text covers draw accented, Cyrillic, Greek and Asian letters with a font installed on
the computer instead of empty boxes, use the spelling you typed in **Find a Representative
Image**, and can show the artist alone (one cover for an act's loose tracks) or the album alone:
**Settings > Covers and art > Representative covers > Representative covers: generated cover text**
(`representative_generated_cover_text`; per call `generated_text`).

## Small covers and the preferred minimum size

Higher resolution is always preferred: a reviewed cover is written at the largest size the provider
serves of the same picture. A cover smaller than
**Settings > Covers and art > Covers chosen in Review > Reviewed covers: preferred minimum size** (300 px) is written when nothing
larger was found (the preview says *Under the preferred size*), rather than leaving the track
without a cover, and is recorded so that a larger original can replace it later. When a larger cover
of the release was offered, the small one is refused and the larger one named.
**Settings > Covers and art > Covers chosen in Review > Reviewed covers: below the preferred size** changes this: allow it when
nothing larger exists (the default), refuse it, or always allow it.

**See also:** [Identification](../business-logic.md#identification) · [The original-release policy](../business-logic.md#deep-research-and-the-original-release-policy) · [Album choice rules](../album-choice-rules.md)

**[User guide](../user-guide.md)** · Previous: [Providers and accounts](providers-and-accounts.md) · Next: [Review and apply](review-and-apply.md)
