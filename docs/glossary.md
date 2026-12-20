# Glossary

The words BeatNeat uses, with what each means and where to read more. The same list is in the
app: press `F1`, choose **Open the full guide**, then **Glossary**. Terms are in alphabetical
order. A word in *italics* inside a definition has its own entry.

> [!TIP]
> The state words (**Read**, **Ready**, **Approved**, **Applied** …) have their own table under
> [State words](#state-words) at the end, with their colours and symbols.

**Jump to:** [A–F](#af) · [G–M](#gm) · [N–R](#nr) · [S–Z](#sz) · [State words](#state-words)

## A–F

### Album artist

The artist an album is filed under, as distinct from each track's artist: "Various Artists" for
a compilation, the band for its own album. Settings decide how it is chosen. See the
[album choice rules](album-choice-rules.md).

### Apply

Apply writes approved changes to files. It verifies a *backup* first and records the
change in Activity. **Full file backup** (the default) keeps the original for *Undo*.
Approving alone writes nothing. See
[Deciding and applying](user-guide/review-and-apply.md#deciding-and-applying).

### Approve

Record your decision that a *proposal* is right. It writes nothing: the change waits in the apply
bar until you *Apply* it, or until *Full Auto* writes it. Keyboard: `A`.

### Audit (integrity audit)

A read-only check of a file's structure: its frames, its tag boundaries, and that its length
agrees with its header. It reports **Pass**, **Attention** or **Fail** and never changes the file. See
[The integrity audit](user-guide/scanning-and-the-library.md#the-integrity-audit).

### Backup

A copy BeatNeat verifies before writing. *Undo* can restore the file when the backup
is kept. Choose the backup strategy in **Settings > Backups and recovery**.
Some changes, such as removing a field, always keep the backup.

### Confirmation id

The identifier a *preview* returns. A write must quote it, so nothing can be written that was
not shown first. Automation clients see it as `confirmation_id`.

### Deep Research

The research step that works out a recording's original album and date, from MusicBrainz
release chronology and structured catalogs, keeping every piece of evidence it used. It runs
only for weak or incomplete results. See [Deep Research](user-guide/identification-and-research.md#deep-research).

### Duplicate copy

Another file holding the same recording, proved by its audio, not its name. Duplicates removes
only the copies the library policy allows: they go to the Recycle Bin or *managed recovery*,
never deleted. See [Duplicates](user-guide/duplicates.md).

### Evidence

What a *proposal* rests on: the fingerprint match, provider statements, release dates, covers
and earlier decisions. Review's evidence drawer (`E`) shows it, and **Why this proposal**
explains how it was weighed.

### Fingerprint

A Chromaprint summary of a file's audio, computed on your computer by `fpcalc`. AcoustID uses
it to name the *recording*. Only the fingerprint and the length are sent, never audio. See
[Fingerprinting](user-guide/fingerprinting.md).

### Full Auto

The opt-in mode that writes what the evidence proves without waiting for Review. Its setting is
**Full Auto Process** (**Settings > Automation > Full Auto**), off by default. Moderate evidence is
written only for its proven fields, and everything else waits for Review. See
[Full Auto and batch processing](user-guide/full-auto.md).

## G–M

### Help and the full guide

**Help** is the side panel that `F1` or `?` opens beside any workspace: the topic for what you
are looking at, its keys and its settings. **The full guide** opens from Help's
**Open the full guide**: every section of the documentation, on a page titled Documentation.

### Journal

The durable record of every write: what was intended, each step, and the result. It is what
makes *Undo* and recovery after a crash possible. **Activity** shows it.

### Keep as is

The Review decision that keeps a track's current tags: its candidates are set aside and the track
stays *Unresolved*.

### Managed recovery

The folder BeatNeat manages for originals it replaced and copies it removed. Nothing in it is
deleted without your choice, and *Undo* restores from it. **Settings > Backups and recovery** sets
where it is and how long it keeps files. See
[Activity, Undo and recovery](user-guide/activity-undo-and-recovery.md).

### Manifest

The exact, versioned list of changes a write is allowed to make, bound to the file it was
previewed for. If the file changes on disk after the preview, the write refuses.

### MusicBrainz mirror

Your own copy of the MusicBrainz database, set up under **Settings > Identification and research**.
It makes research faster than the public service's one request per second. See
[Your own MusicBrainz mirror](user-guide/providers-and-accounts.md#your-own-musicbrainz-mirror-optional).

## N–R

### Operation

One function of the automation interfaces (the CLI, the HTTP API and the MCP server), such as
`library.duplicates.audit`. Each has a safety class: read-only, preview, writes database, writes
media and database, plays audio, controls the server, or changes this computer (its sandbox
profiles, never your library). A write quotes
the *confirmation id* of its preview. See [Automation](automation.md).

### Operation run

A long operation running on the automation server as a resumable job, with its progress, pause,
resume and stop. A run pauses at a safe boundary when the server drains.

### Preview

The read-only first half of every write. It lists exactly what would change and why, and returns
a *confirmation id*.

### Profile (settings profile)

A file holding your settings, to export and import between computers. It never holds credentials
or this computer's paths. *Starting profiles* are presets to begin from. See
[Settings profiles](user-guide/settings.md#settings-profiles).

### Proposal

BeatNeat's suggested change to a track's tags, cover or file name, shown in Review beside the
current values and the *evidence*. It changes nothing until it is approved and applied.

### Provider

An online service BeatNeat asks: AcoustID, MusicBrainz, Wikidata, Apple's catalog, Deezer,
Discogs, the Cover Art Archive and others. Online lookup is off until you enable it. See
[Providers](providers.md).

### Recording and release

A *recording* is one performance of a song (the audio a fingerprint names). A *release* is an
album, single or compilation edition that carries it. One recording appears on many releases;
BeatNeat looks for the one it was first released on.

### Recording confidence and release confidence

Two separate scores on every proposal. *Recording confidence* says how sure the match of the
audio is; *release confidence* says how sure the chosen album is. A track can be certain of its
recording and unsure of its album.

### Research lane

A parallel line of identification or *Deep Research* work. More lanes help only with a
*MusicBrainz mirror*; the public service allows one request per second.

### Review

The workspace where you decide on proposals: **Approve**, **Keep as is**, **Skip**, or
correct the values. Decide fast, then *Apply* in batches. See
[Review and apply](user-guide/review-and-apply.md).

### Rule conflict

Two album or credit rules that your settings let disagree on one track. BeatNeat follows a
fixed precedence, records which rule won, and lists the conflicts under **Settings > Albums and releases**.

## S–Z

### Safe Mode

A session-only start that turns off network access, settings saves and media writes, for
troubleshooting.

### Scan

Reading your library folders into BeatNeat's inventory: tags and technical facts only. A scan
never changes a file. A rescan reads only new and changed files.

### Skip

Leave a proposal for later and select the next one that still needs a decision; it waits under
**Skipped** for this session. Keyboard: `S`. An approved proposal stays in the next Apply:
**Undo the decision** (`U`) takes it out, and Skip asks whether to do that. (Called Skip for now
before 0.8.58.)

### Tranche job

A reviewed decisions document written end to end by the automation server, with hash checks and
its state kept in the database. It pairs with Full Auto's dry-run plan. See
[Plan a tranche, then run it](user-guide/full-auto.md#plan-a-tranche-then-run-it).

### Undo

Reverse a write from **Activity**. File Undo needs a retained *backup* or a copy in
*managed recovery*. BeatNeat checks the file and records the reversal.

### Unresolved

A track whose candidates were not good enough to propose. BeatNeat leaves it rather than
guess. You can keep it unresolved on purpose.

### Write

What happens to a file when a change is applied: its tags, cover or name change, through the
verified transaction. Only amber controls start a write.

### Writer lease

The single claim on the database that lets one BeatNeat process write at a time: the desktop
or the automation server. The other is read-only until it takes over. See
[One writer at a time](user-guide/automation-server.md#one-writer-at-a-time).

## State words

Every track shows one state word. The colour is a second signal; the word and its symbol carry
the meaning.

| Word | Symbol | Colour | Means |
|---|:-:|---|---|
| **Not started** | ○ | neutral | No attempt has been made. |
| **Read** | ● | neutral | Tags and technical facts were read. Not identified yet. |
| **No match** | ∅ | neutral | The provider answered with nothing. |
| **Retryable** | ↻ | neutral | A temporary failure; safe to run again. |
| **Unresolved** | ? | neutral | Candidates existed but none was good enough. |
| **Up to date** | ✓ | neutral | Identified; its tags already match, so nothing needs to change. |
| **Ready** | → | indigo | A proposal is waiting for your decision. |
| **Approved** | ✓ | indigo outline | You decided; nothing is written yet. |
| **Applied** | ✓ | green | Written, verified and reversible. |
| **Blocked** | ! | red outline | Something must be set up first (a key, a tool). |
| **Failed** | ✕ | red | Stopped for good; needs your attention. |

In the app, Help's **State badges** topic (the Legend) shows them with their badges.

## See also

- [User guide](user-guide.md): every workspace, step by step.
- [How it works](business-logic.md): the decision rules behind the terms.
- [Documentation index](README.md): every page and who it is for.
