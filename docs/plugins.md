# Plugins

Plugins are small, reviewed programs that add evidence, checks and reports to BeatNeat and
propose changes into Review. This page is for people who use them: what a plugin can and cannot
do, the permissions you give it, how its proposals reach your files, and the sandbox it runs in.
To write one, see [Writing a plugin](plugin-authoring.md).

> [!IMPORTANT]
> This version installs, updates, grants, runs and removes plugins, keeps Review safe from them
> and has the sandbox they run in. **Plugins allowed** is off by default. Rejecting all of one
> plugin's proposals at once and an Origin filter in Review are not implemented yet.

## What a plugin can and cannot do

A plugin can:

- add a **source**: evidence for a track, such as a release year a library catalogue holds;
- add a **check**: findings, such as titles written all in capital letters;
- add a **report**: a read-only table, such as the composers and labels your tracks name;
- **propose** tag changes into Review, for the fields you allow.

A plugin cannot:

- write a file, a tag or the database, or change a setting;
- see a password or key the app stores;
- reach the network, except the hosts it names and you allow;
- read your files: it gets the facts the app reads (tags, length, format) and, only if you allow
  it, short audio excerpts the app decodes;
- approve anything. Full Auto, Approve all and Album mode never approve a plugin's proposal.

## Installing a plugin

Only plugins on the **reviewed list** install: the project reads each plugin version, checks
every permission it asks for and signs the list that ships with the app. A package that is not
exactly the reviewed one, or asks for more than was reviewed, is refused.

1. Open Settings > Plugins > Installed plugins and choose **Install…**, then the plugin's
   `.mp3cplugin` package.
2. The preview names the plugin, its version, its author and the reviewed list that holds it,
   and lists every permission it asks for, each with a tick box and what it means in plain
   words. Warnings are shown above the button, for example when **Memory per plugin** is too
   small for it.
3. Tick what it may do. **Network hosts and reading audio always start unticked.** Each change
   of a tick checks the plugin again and shows the new preview.
4. **Install** installs exactly what the preview shows. The confirmation works once, for ten
   minutes, and only while nothing about the plugin has changed.

**Update…** does the same for a newer version of an installed plugin; a permission it did not
ask for before starts unticked. **Enable** and **Disable** switch a plugin on and off (Enable
checks its package and the reviewed list again). **Remove…** shows where its package goes and
how many of its proposals wait in Review, then removes it: the package moves to the plugin
folder's `removed` folder, nothing is deleted, and its history stays. **When a plugin is
removed** decides whether its waiting proposals are withdrawn (the default) or kept.

**Plugins allowed** decides whether any plugin may run on this computer; it is off by default.
**Developer mode** lets you install unsigned plugins you write yourself from the plugin folder's
`development` folder; they carry an "In development" badge.

## Running a plugin

Select an enabled plugin in Settings > Plugins > Installed plugins and choose **Run…**. Choose
what to run (one of its checks, sources or reports) and over which tracks (the whole Library or
the tracks selected in Library), then **Start**.

- A run has the same controls as every long job: **Pause** holds it before its next batch of
  tracks and keeps its place, even if you close BeatNeat or restart the computer; **Continue**
  goes on with the next batch, never repeating or skipping one; **Cancel…** asks first, then ends
  the run and discards its place. What it already sent stays: its proposals keep waiting in
  Review. **Start** with a paused run asks whether to continue it or start over.
- Progress reads like every job's: "500 of 1,200 tracks done · 42% · about 3 min left".
- The run keeps going when you close its window; Home and the activity strip list it with Pause,
  Continue and Cancel.
- **Closing BeatNeat** pauses a run of this window at its next batch, so Continue picks it up
  later. A run on the automation server keeps running there.
- The run freezes its list of tracks when it starts: a track added meanwhile is not in it, and a
  track removed (or replaced by another file of the same name) is counted as done and shown as
  skipped. Continue never sends a batch again whose results were already kept, even after a
  crash.
- When it ends or pauses, the window lists what it found: findings, evidence, the proposals
  waiting in Review and, for a report, the CSV and JSON files the app wrote in the plugin
  folder's `runs` folder. **Open Review** shows the proposals.

## Plugin evidence in Deep Research

A plugin's source finds evidence for tracks, such as the release year a library catalogue
holds. The app keeps each track's newest evidence from each source. While **Plugin evidence in
Deep Research** is on (the default), Deep Research adds it to every proposal it makes for the
track:

- each item is labelled with the plugin, such as "From a plugin · Library Catalogue Source
  1.0.0 — Date: …", and Why this proposal lists the plugin as a source under its own name;
- it never counts as a kind of evidence, so it never makes a field Confident and never changes
  research's values, ranks or scores;
- only plugins that are enabled now count, with the version installed now.

Turn the setting off to keep Deep Research to its built-in sources; plugins still propose into
Review.

## Permissions

| Permission | What the plugin gets |
|---|---|
| Read library metadata: tags only | Tracks' tags, length, format, bit rate and whether they have a cover, without file paths |
| Read library metadata: tags and file paths | The same, with each track's file path |
| Read audio | Short excerpts the app decodes (at most 30 seconds), never the file itself |
| Network: a named host | HTTPS requests the app makes for it, to that host only |
| Propose changes to a field | Proposals for that field only, into Review |
| Propose covers | Cover proposals from the hosts it names |
| Write reports | Its reports, which the app writes as CSV and JSON files |

- Reading audio together with a network host needs its own permission, **Send what it hears**,
  shown with a warning that names the hosts.
- **Permissions…** changes them later. Unticking a permission (a revoke) takes effect at once
  and needs no confirmation of its own; it also ends every confirmation given before it, so
  ticking it again needs a new preview and its confirmation.
- A plugin may send at most **Proposals per run** (500) and **Proposals per day** (2,000)
  proposals, and one waiting proposal per track.

## Review and Undo

A plugin's proposal waits in Review like any other, with a badge such as "From a plugin ·
Example Tag Tidy 1.2.0", and its evidence is shown under the plugin's name. It never counts as a
kind of evidence, so it never makes a field Confident on its own. You approve a plugin's
proposals one at a time (several at once only when the reviewed list allows it). A change is
written to your file only when you approve it and Apply, with the usual verified backup, and
**Undo** puts the file back as it was.

Every install, update, grant, revoke, enable, disable and removal is recorded in the plugin
journal.

## The sandbox

Each plugin runs sealed in WebAssembly (from the optional Plugins add-on), in a process of its
own inside the system's sandbox, within **Time per batch**, **Memory per plugin** and
**Processor share per plugin**. Settings > Plugins > Plugins > **Plugin sandbox** says which
layers this computer gives.

- **Windows**: each plugin gets an AppContainer of its own: no network, not even to this
  computer, and no files except its own copy of the program. A plugin's first start creates its
  AppContainer profile for your account, and the first plugin start a copy of the program in the
  data folder's `plugins\host` folder (the runtime folder).
- **Linux** and **macOS**: the system's own sandbox where it works; otherwise plugins run in
  WebAssembly alone, and Settings says so.
- A plugin that runs over its time or memory, crashes or sends something broken is stopped:
  that batch's tracks are failed, nothing it sent is kept, and the journal records it.

**Remove plugin sandbox…** (Settings > Plugins > Installed plugins > Remove plugin sandbox)
lists every plugin AppContainer profile the app made for your account and the runtime folder,
asks you, then removes them and says what it removed. Installed plugins and their permissions stay; the next
plugin start makes the sandbox again. Removing a plugin removes its own profile, and the
uninstaller removes them all.

## Limits

- **Proposals per run** and **Proposals per day** (500 and 2,000 by default).
- **Time per batch** (60 seconds by default): starting the plugin and everything it does for one
  batch.
- **Memory per plugin** (512 MB by default, at least 256 MB, which a Python plugin needs to
  start).
- **Processor share per plugin** (50 % by default).

A plugin's reviewed limits can only lower these. A run sends a plugin its tracks in batches of
50, or one album at a time when it asks for albums; a paused run continues at the next batch.

## The example plugins

Three example plugins come with the source: Library Catalogue Source (release years from the
German National Library's catalogue, `services.dnb.de`, only when exactly one record matches the
album), Capital Letters Check (readable titles for ones in all capitals) and Credits Index (a
report of composers, producers and labels). They are templates for authors and ship unsigned, so
they install only once the project signs a reviewed list that names them.

## From the API, MCP and the command line

The API, MCP and the command line can do everything the desktop can, with the same preview and
confirmation (`system.plugins.*`, including `system.plugins.sandbox.preview` and
`system.plugins.sandbox.remove`), unless **Automation may install plugins** is off; that switch
and **Developer mode** change only in desktop Settings. For example:

```bash
uv run beatneat automation call system.plugins.list --input '{}'
uv run beatneat automation call system.plugins.install.preview --input '{"package_path": "D:/Plugins/example-tag-tidy-1.2.0.mp3cplugin"}'
uv run beatneat plugin sandbox preview
```

`library.plugins.run` runs a plugin as an operation run, with the same Pause, Continue and
Cancel (`operations.runs.pause`, `operations.runs.resume`, `operations.runs.cancel`;
`operations.runs.stop` is a deprecated alias of pause), and `library.plugins.results` reads
what it found:

```bash
uv run beatneat automation call library.plugins.run --input '{"plugin_id": "example-tag-tidy", "contribution": "title-spacing", "scope": {"library": true}}'
uv run beatneat automation call library.plugins.results --input '{"run_id": "<run id>", "kind": "finding"}'
```

## Related documentation

- [Writing a plugin](plugin-authoring.md)
- [Documentation index](README.md)
- [Automation](automation.md)
- [Settings in detail: Plugins](business-logic/settings/plugins.md)
- [Contributing](../CONTRIBUTING.md)
