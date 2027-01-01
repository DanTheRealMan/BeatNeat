# BeatNeat documentation

This is the map of the BeatNeat documentation. Find the page for what you want to do:

- use the desktop app;
- automate it from a terminal, a script or an AI assistant;
- understand how it decides;
- check what it does with your files and data;
- work on the code.

New users start with the [user guide's quick start](user-guide.md#quick-start), and the
[project README](../README.md) gives the overview. The [glossary](glossary.md) explains the words
the app uses.

> [!TIP]
> The desktop app carries the same documentation: press `F1` or `?` in any workspace for Help
> beside it, and choose **Open the full guide** there for the whole guide, where each setting
> opens the exact control it describes.

## Start here

| You are | Read first | Then |
|---|---|---|
| **New to BeatNeat** | [Quick start](user-guide.md#quick-start) | [Review and apply](user-guide/review-and-apply.md), [Data safety](data-safety.md), [Glossary](glossary.md) |
| **Running it on a large library or a server** | [Working with the automation server](user-guide/automation-server.md) | [Providers](providers.md) (a MusicBrainz mirror), [Automation](automation.md), [Privacy](privacy.md) |
| **Connecting an AI assistant** | [Using BeatNeat with AI](ai-and-cli-examples.md) | [Automation](automation.md), [Data safety](data-safety.md) |
| **Asking why it chose an album** | [How it works](business-logic.md) | [Album choice rules](album-choice-rules.md), [Metadata policy](metadata-policy.md) |
| **A developer or an AI coding agent** | [Developer guide](developer-guide.md) | [AGENTS.md](../AGENTS.md), [Architecture](architecture.md), [Contributing](../CONTRIBUTING.md) |

Each page below has one main role, shown in its **Kind** column:

- *Tutorial*: learn by doing.
- *How-to*: steps for one task.
- *Reference*: exact facts to look up.
- *Explanation*: why it works the way it does.

A long document is a short index with its pages in a folder of the same name: for example
`user-guide.md` and `user-guide/`. The index lists every page, and each page links back to it and
to the previous and next page. Older versions of the [changelog](../CHANGELOG.md) are on archive
pages in `changelog/`.

## Contents

- [Start here](#start-here)
- [Using the app](#using-the-app)
- [Automation](#automation)
- [How it decides](#how-it-decides)
- [Safety and privacy](#safety-and-privacy)
- [Developing](#developing)
- [Version history](#version-history)

## Using the app

| Page | Kind | What it covers |
|---|---|---|
| [User guide](user-guide.md) | Tutorial, how-to | Everything in the desktop app: install, scan, fingerprint, identify, review, apply, duplicates, Plex, diagnostics and every settings group. |
| [Quick start](user-guide.md#quick-start) | Tutorial | From a clone to your first reviewed, verified write. |
| [Settings](user-guide/settings.md) | How-to, reference | How settings, profiles and the machine-local settings work, tab by tab. |
| [Glossary](glossary.md) | Reference | The words BeatNeat uses, what each means and where to read more; the same list is in the app's full guide. |
| [Providers](providers.md) | How-to, reference | The online services BeatNeat asks, their credentials and limits, and how to host a MusicBrainz mirror of your own. |

<details>
<summary>Find a feature in the user guide</summary>

| Feature | Where it is in the app | Read |
|---|---|---|
| Library health, what waits for you, recent changes | Home | [Home](user-guide/the-desktop-app.md#home) |
| Albums and their covers | Library > **Albums** | [Albums: covers at a glance](user-guide/scanning-and-the-library.md#albums) |
| Charts of the whole library | Analytics | [Analytics](user-guide/the-desktop-app.md#analytics) |
| How your genres changed over time, and an artist's album by album | Analytics > **Genre explorer** | [The Genre explorer](user-guide/genre-explorer.md) |
| Files BeatNeat can't read | Home > **Show files** | [Unreadable files](user-guide/scanning-and-the-library.md#unreadable-files) |
| Why a proposal was made, and the hover card | Review | [Why this proposal](user-guide/review-and-apply.md#why-this-proposal), [The Review queue](user-guide/review-and-apply.md#the-review-queue) |
| Writing what the evidence proves | Library, once **Full Auto Process** is on (Settings > Automation > Full Auto) | [Full Auto and batch processing](user-guide/full-auto.md) |
| Duplicate copies | Duplicates | [Duplicates](user-guide/duplicates.md) |
| Undo, recovery and freeing backup space | Activity; Settings > Backups and recovery | [Activity, Undo and recovery](user-guide/activity-undo-and-recovery.md), [Backup retention and cleanup](user-guide/activity-undo-and-recovery.md#backup-retention-and-cleanup) |
| A smaller database | Settings > Backups and recovery > **Database size** | [Database size and Make the database smaller](user-guide/activity-undo-and-recovery.md#database-size-and-make-the-database-smaller) |
| Genre repair, conversions and other tools | Tools | [Tools](user-guide/tools.md) |
| Plex | Settings > Plex and media servers; Library > More | [Plex](user-guide/plex.md) |
| Other media servers | Settings > Plex and media servers > Other media servers | [Other media servers](user-guide/media-servers.md) |
| Questions about your library in plain words | The top bar's **Assistant** | [The Assistant](user-guide/the-assistant.md) |

</details>

## Automation

| Page | Kind | What it covers |
|---|---|---|
| [Automation](automation.md) | Reference | The CLI, the authenticated loopback HTTP API and the MCP server: every operation, its arguments and its safety class. |
| [Using BeatNeat with AI](ai-and-cli-examples.md) | How-to | Connect Claude Code, the Claude app, Codex or another AI app, then examples by goal (clean, identify and update, sync with Plex, improve, check and report, protect and undo) with the operations each calls, and command-line recipes. |
| [Example input](examples/inventory-list.json) | Reference | A minimal `--input-file` document for `beatneat automation call library.inventory.list`. |
| [Working with the automation server](user-guide/automation-server.md) | How-to | The desktop app beside a running server: the writer lease, taking over writing and draining the server. |
| [Headless Docker](user-guide/docker-headless.md) | How-to | The offline image, local HTTP and stdio MCP modes, and separate state, library and recovery mounts. |

## How it decides

| Page | Kind | What it covers |
|---|---|---|
| [How it works](business-logic.md) | Explanation, reference | Every decision rule, from scanning to writing and Plex, with diagrams and the setting that governs each rule. |
| [Album choice rules](album-choice-rules.md) | Reference | How a track's album and album artist are chosen, and the setting behind each choice. |
| [Metadata policy](metadata-policy.md) | Explanation | Evidence, release and naming policy, and the boundary between a proposal and a write. |

## Safety and privacy

| Page | Kind | What it covers |
|---|---|---|
| [Data safety](data-safety.md) | Explanation | What BeatNeat reads and writes, the verified write transaction, backups, Undo and recovery. |
| [Privacy](privacy.md) | Explanation | The local data BeatNeat keeps, where credentials live, and what leaves your computer. |
| [Data model: privacy and safety](data-model/privacy-and-safety.md) | Explanation | The same in terms of the stored data: what is never stored, which tables record what leaves the computer, and how backups and recovery protect it. |
| [Security policy](../SECURITY.md) | Reference | How to report a vulnerability privately, and how secrets are handled. |
| [Code signing policy](code-signing-policy.md) | Draft | How to check a Windows download and how signing would work. |

## Developing

| Page | Kind | What it covers |
|---|---|---|
| [Contributing](../CONTRIBUTING.md) | How-to | How to propose and submit changes, the quality gates and the interface-parity rule. |
| [Developer guide](developer-guide.md) | Tutorial, explanation | The starting point for developers and AI assistants: the tech stack, the repository map and a first session. |
| [AGENTS.md](../AGENTS.md) | Reference | Working rules for AI coding agents in this repository. |
| [Architecture](architecture.md) | Explanation | The layers, boundaries and data flow of the application. |
| [Developer reference](developer-reference.md) | Reference | Subsystem internals grouped by topic: the detailed technical notes behind the developer guide. |
| [Data model and data dictionary](data-model.md) | Explanation, reference | Where data lives and how it moves from a scan to a verified write and Undo, every table and column of the database, and which feature reads and writes each. |
| [Main window map](developer/main-window-map.md) | Reference | Where each part of the desktop window lives: its controllers, what each owns, and what stays in `main_window.py`. |
| [Development](development.md) | How-to | Lower-level development details and local setup. |
| [Testing, CI and release](testing-ci-release.md) | How-to, reference | The test stack, the sharded CI matrix, packaging and release artifacts. |
| [Project status](project-status.md) | Reference | Current capabilities, known limitations and the roadmap. |
| [Documentation style guide](developer/documentation-style.md) | Reference | How every page, the in-app Help and the settings explanations are written: structure, emphasis, callouts, diagrams, links, screenshots and the checks. |
| [UI design](ui/README.md) | Reference | The implemented interface contract, design specification and guidance for checking a change. |
| [Plugins](plugins.md) | Explanation | Plugins that propose: what a reviewed plugin may do, its permissions, and installing, updating and removing one. |
| [Writing a plugin](plugin-authoring.md) | How-to | For plugin authors and the reviewer: the templates, the SDK, building with componentize-py, `plugin check`, `plugin pack` and the reviewer signing step. |
| [Competitor parity](competitor-parity.md) | Explanation | How BeatNeat's features compare with other taggers, and what it deliberately does not do. |

## Version history

[CHANGELOG.md](../CHANGELOG.md) records every version. Development versions are published as
GitHub [pre-releases](https://github.com/DanTheRealMan/beatneat/releases).

---

[Back to the project README](../README.md)
