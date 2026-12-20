# Documentation style guide

This guide is for anyone who writes BeatNeat's documentation: the pages on GitHub, the in-app
Help and full guide, the settings explanations, tooltips, empty states and release notes. It says
how a page is built, how to emphasise, link and illustrate, what the app's renderer can show, and
the checks a change must pass. In the app, it follows the approved design system (Midnight and
Daylight themes, indigo accents, amber only for file writes).

> [!IMPORTANT]
> Three rules come before style:
>
> - **Keep every fact.** A rewrite never drops a fact. When a fact looks wrong, check the code,
>   then fix it or flag it.
> - **Generated text changes only through its generator.**
> - **No personal or real-library data, anywhere.** That includes screenshots.

## Contents

- [Where the documentation lives](#where-the-documentation-lives)
- [Voice and words](#voice-and-words)
- [Page structure](#page-structure)
- [Paragraphs, lists and tables](#paragraphs-lists-and-tables)
- [Emphasis](#emphasis)
- [Callouts](#callouts)
- [Diagrams](#diagrams)
- [Links](#links)
- [Glossary and preferred terms](#glossary-and-preferred-terms)
- [Screenshots](#screenshots)
- [The in-app renderer and its limits](#the-in-app-renderer-and-its-limits)
- [Settings explanations](#settings-explanations)
- [Tooltips and empty states](#tooltips-and-empty-states)
- [Generated documents](#generated-documents)
- [Page size and split documents](#page-size-and-split-documents)
- [The CHANGELOG and release notes](#the-changelog-and-release-notes)
- [Checks before a commit](#checks-before-a-commit)

## Where the documentation lives

| Place | Source | Audience | Rendered by |
|---|---|---|---|
| The README and the root files | `README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `AGENTS.md`, `THIRD_PARTY_NOTICES.md` | everyone | GitHub (GFM) |
| The documentation pages | `docs/**/*.md` ([index](../README.md)) | users, administrators, developers, AI agents | GitHub (GFM) |
| The full guide and the Help panel | `src/beatneat/ui/documentation_*.py`, `help_topics.py` | users | the app's own widgets (Qt rich text) |
| Settings explanations | `src/beatneat/ui/setting_details/` | users | the Settings info popup, the full guide, the settings pages |
| The settings reference | `scripts/settings_details.py` → `docs/business-logic/settings/` (a page per Settings group) and its index in `docs/business-logic.md` | users, administrators | generated |
| The operation reference | `scripts/operation_reference.py` → `docs/automation/reference/` (a page per area) and its index in `docs/automation.md` | administrators, AI agents | generated |
| The pages of a long document | `scripts/docs_split.py` → `docs/NAME/` beside `docs/NAME.md` (see [Page size](#page-size-and-split-documents)) | as the document | GitHub (GFM) |
| Diagrams | `scripts/docs_diagrams.py` → Mermaid in `docs/`, SVG in `src/beatneat/assets/docs/` | everyone | generated |
| The data dictionary | `scripts/data_dictionary.py` → `docs/data-model/` (a page per data area, How data is used) and its index in `docs/data-model.md`, from the schema and `docs/data-model/descriptions/*.toml` | administrators, developers, AI agents | generated |

GitHub pages and the in-app guide cover the same ground in different depths:

- The **app** explains what a user sees and does. It links to the exact setting.
- **GitHub** adds the reference detail: operation names, outcome codes, measurements.

When you change one, check whether the other says the same thing.
The [offline website trial](guide-website.md) uses the Markdown pages and the settings reference.

## Voice and words

Write from the reader's side of the screen, in plain words a careful person would say out loud.

- **Address the reader as "you".** Be direct and calm.
- **Sentence case** for headings, buttons and titles: "Apply 3 changes…", not "Apply 3 Changes…".
- **Name things by what they do.** Name a curation rule by its name and its setting key, never by
  an internal code: in the app, in the API and MCP results, and in every document, developer
  documents and the automation reference included.
- **Removal is recycling.** Say "Move to the Recycle Bin" or "moved to managed recovery", never
  "delete", because nothing is deleted permanently.
- **Numbers:** digits with thousands separators (18,402), durations as 3:57, sizes as 1.21 TB.
- **Honest states:** use the state words exactly. *Read* is not *Identified*; *Approved* is not
  *Applied*.
- **No exclamation marks in the app**, and no emoji in the app (see [Emoji](#emoji)).
- **Plain words over mechanism.** "Review shows what was written", not "Review projects the
  immutable metadata". The mechanism belongs in [Data safety](../data-safety.md) or
  [How it works](../business-logic.md), linked.

## Page structure

Every Markdown page has, in this order:

1. **One H1**, the page's name.
2. **A purpose paragraph** of at most three sentences: what the page covers, who it is for, and
   where to go instead.
3. **An alert**, optionally, for the one thing a reader must not miss.
4. **A Contents list** when the page is longer than about 300 lines. Link the H2s; fold the H3s
   in a `<details>` block when there are many.
5. **The sections.** H2 for a subject, H3 for a task or topic inside it, H4 only in references.
   Never skip a level.
6. **A See also** at the end, linking the related pages (see [Links](#links)).

### Templates by Diátaxis role

Each page, or each part of a long page, has one role. Do not mix a tutorial into a reference
table.

| Role | Answers | Shape |
|---|---|---|
| **Tutorial** | "Teach me" | Goal, what you need, numbered steps with the result of each, what to do next. Example: the user guide's [Quick start](../user-guide.md#quick-start). |
| **How-to** | "How do I…?" | A task title ("Remove duplicate copies safely"), one-line purpose, numbered steps, a callout for the risk, the result. Example: [Using BeatNeat with AI](../ai-and-cli-examples.md). |
| **Reference** | "What exactly is…?" | Tables and definition lists, consistent order, no narrative. Example: [Automation](../automation.md)'s operation reference. |
| **Explanation** | "Why does it…?" | A diagram of the mechanism, short paragraphs, links to the reference and the settings. Example: [How it works](../business-logic.md). |

The in-app sections follow the same shape:

- a one-sentence **summary**;
- a short lead paragraph;
- sub-headings by task (`DocHeading`, with an `anchor` for any heading worth a link);
- steps, options, tables and callouts;
- **Where to go from here**, added automatically with the related pages and settings.

## Paragraphs, lists and tables

- **At most four sentences per paragraph**, and about 100 words. Split at the sentence where the
  subject changes. A test fails on a paragraph of more than 20 sentences, in the documents and in
  the app's Help (`MAX_PARAGRAPH_SENTENCES`): a backstop for walls of text, not the target.
- **Numbered lists for steps** that happen in order. **Bulleted lists for options, facts and
  conditions.** Nest at most two levels.
- **Tables for comparisons**: choices and their effects, before and after, interface and use.
  Keep them to four or five columns. Put long explanations under the table, not in a cell.
- **Run-in bold heads** ("**Progress.** The line counts…") suit short definitions inside a
  section. A topic someone would link to gets a heading, so it has an anchor and a contents entry.
- **`<details>`** folds long reference material on GitHub (a summary line, then the detail). In
  the app the same job is done by `DocCollapsible`.

## Emphasis

| Use | For | Example |
|---|---|---|
| **Bold** | UI names (buttons, workspaces, settings, menu items) and the key word of a warning | **Review**, **Apply 3 changes…**, **Settings > Backups and recovery** |
| *Italics* | A choice's name inside a setting, a term at its definition, and sparingly for contrast | *Repair, then write* (the default) |
| `Code` | Paths, commands, keys, setting keys, operation names, values | `library.duplicates.audit`, `F1`, `fingerprint_run_workers` |
| Headings | Size hierarchy: H2 for subjects, H3 for tasks | |

- Bold a UI name each time it is an instruction ("choose **Compare copies**"). Do not bold
  ordinary words for emphasis.
- A place in the app is written as a path in bold with `>` between the levels:
  **Settings > Library and scanning > Folders and scanning > Default location**. The app's own Settings chips show `→`;
  that is their generated form.
- Keys are code: `F1`, `Ctrl+Enter`. In the app, key caps are drawn by the key-hint widget.

### Emoji

- **In the app:** none.
- **On GitHub:** only on the two front pages, and only on their headings:
  - the README's feature headings;
  - the AI examples' goal headings, with the 🟢 reads and 🟠 writes markers and their legend.
- Elsewhere, use the app's own icons as images, as `business-logic.md` does:
  `<img src="../src/beatneat/assets/icons/library.svg" width="28" alt="">`.
- An emoji never carries meaning on its own. A word sits beside it.

## Callouts

Use a callout for the one thing in a section a reader must not miss: a guarantee, a risk, a tip
that saves time. At most one or two per section.

| GitHub alert | In-app `DocCallout` tone | Colour in the app | Use for |
|---|---|---|---|
| `> [!NOTE]` | `info` | indigo | Useful context, a pointer to the deeper explanation |
| `> [!TIP]` | `tip` | neutral | A shortcut or a tuning hint |
| `> [!IMPORTANT]` | `safety` (a guarantee) or `info` | green or indigo | What BeatNeat always or never does ("Approving writes nothing") |
| `> [!WARNING]` | `warning` | red | A risk the reader can trigger |
| `> [!CAUTION]` | `warning` | red | A risk that loses data or exposes a secret |

- **Amber is never a callout colour.** Amber means a control or summary that changes files.
- On GitHub the alert's type sits alone on the first line (`> [!NOTE]`), then the text on the
  following `>` lines.
- In the app the callout has a short title ("Approving writes nothing") and one or two sentences.

## Diagrams

Draw a diagram when it explains a mechanism: a flow with three or more steps, a branch, a set of
states, or who holds what. Do not draw a list.

### On GitHub: Mermaid

Use a `mermaid` code block. GitHub renders it in both themes.

- Short node labels, at most two lines. `<br/>` breaks a line.
- The flow reads left to right (`flowchart LR`) when it is short, and top to bottom for branches.
- `stateDiagram-v2` for states; `sequenceDiagram` for who calls whom.
- Do not colour nodes by hand. GitHub's themes pick the colours, so the diagram stays readable in
  dark and light.

### In the app: SVG from the same source

The app cannot render Mermaid. A diagram that appears in both places is defined once, in
`scripts/docs_diagrams.py`:

```powershell
uv run python scripts/docs_diagrams.py --write   # the Mermaid blocks and the SVGs
uv run python scripts/docs_diagrams.py --check   # exits 1 when either is stale
```

The script writes each diagram's Mermaid block between its markers in the Markdown pages
(`<!-- diagram:NAME:begin … -->`) and its SVG to `src/beatneat/assets/docs/NAME.svg`. A full
guide section shows it with `packaged_diagram("NAME")`, which takes the title and the description
from the SVG's `<title>` and `<desc>`. A diagram is a grid of boxes (`Node`: a column, a row, a
tone, a box or a decision) and arrows (`Edge`: a label, dashed or not, a route). Four tones carry
meaning: indigo for a decision or a step you take, green for a safe end state, red for a removal
or a failure, and amber only for the step that writes a file.

An in-app SVG must:

- use only the Midnight values of the design tokens in `documentation_rendering.DIAGRAM_TOKENS`.
  The app maps each one to its Daylight value when the theme changes, and a test fails on any
  other colour;
- name one font family: `IBM Plex Sans` for text and `Barlow` for the title (both bundled).
  `QSvgRenderer` reads a `font-family` list as a single name that no font matches, and then
  falls back to the application's default face;
- have a `viewBox`, a `<title>` and a `<desc>` that says in full what the diagram shows;
- never use amber except for the step that writes a file (`write_text`), as the app does;
- stay within SVG Tiny 1.2 as `QSvgRenderer` draws it: rectangles, paths, circles, text; no
  CSS, filters, `foreignObject` or web fonts.

Some older diagrams were drawn by hand (`pipeline.svg`, `write-transaction.svg` and others). Their
`font-family` is a list, so the app draws them in its default face, Segoe UI. Keep them on the same
tokens if you edit them.

### Alt text

- An image that carries information has alt text saying what it shows, in one sentence: "Review
  states: a proposal is approved, then applied, or kept as is or skipped."
- A decorative icon has `alt=""`.

## Links

- **Relative links** between files of the repository: link `data-safety.md` from a page in
  `docs/`, and `../README.md` back up. Never link a repository file by its `https://github.com/…/blob/…`
  address: that opens a different copy. Releases, issues and badges stay absolute.
- **Anchors** follow GitHub's slugs: lower case; punctuation other than `-` and `_` dropped;
  spaces become `-`; a repeated heading gets `-1`, `-2`. When a heading may be renamed but links
  to it must survive, put `<a id="stable-name"></a>` on the line above it.
- **Link both ways.** A how-to links the setting and the explanation; the explanation links back
  to the how-to.
- **A See also** at the end of a page or of a main section: one line, two to five links, each
  with a few words on why.
- **Link text says where it goes**: "the duplicates decision", never "click here".
- **In the app**, links are rich text:
  - `<a href="doc:SECTION-OR-ANCHOR">` opens a full-guide section or sub-heading;
  - `<a href="settings:GROUP/controlObjectName">` opens Settings at the exact control. The
    `setting()` helper writes one;
  - a section's **See also** line is built from `ui/documentation_related.py`, the same map the
    Help panel uses for its related topics. Add a related topic there, not in the text.

`tests/unit/test_documentation_links.py` checks every internal link and anchor. It covers the
Markdown pages, the root files, image targets, `doc:` and `settings:` links, and the `docs/` paths
the app names. A broken link fails CI.

## Glossary and preferred terms

The terms users meet are defined in the [glossary](../glossary.md). The app's full guide has the
same list. Use these forms:

| Use | Not |
|---|---|
| **Help** (the side panel), **the full guide** (the whole guide; its page is titled Documentation) | the Documentation workspace |
| **Full Auto** (the setting is **Full Auto Process**) | Full Auto Processing, auto mode |
| **Apply** (the action), **write** (what happens to the file) | commit (for a file write) |
| **managed recovery** (the folder BeatNeat keeps originals and removed copies in) | the backup folder, the recovery dir |
| **proposal**, **approve**, **keep as is**, **skip** | suggestion, accept, reject |
| **recording** (the performance), **release** (the album edition it appeared on) | song (when the distinction matters), album (for a release) |
| **Settings > Duplicates > Audio quality** | Settings → Duplicates → Audio quality (in Markdown prose) |

When you introduce a new user-facing term, add it to `docs/glossary.md` and to the app's
Glossary section in the same change.

## Screenshots

Screenshots show the real app, but never real data.

1. **A synthetic sandbox only.** Seed a library of invented artists and offline provider doubles
   (`beatneat seed-uat` makes one). Never capture the production database, a real library path,
   a real machine name or a real account. The sandbox's own folder shows in some views (Review's
   Folder line), so give it a plain name.
2. **Isolate the sandbox completely.** Point every application folder into it: `LOCALAPPDATA`,
   `APPDATA` and `TEMP`. Patch `platformdirs.windows.get_win_folder` too; `LOCALAPPDATA` alone
   still reaches the live database. Refuse network writes and the API server's port.
3. **Real fonts.** Capture on Qt's native Windows platform (`QT_QPA_PLATFORM=windows`) with the
   windows kept off screen (`WA_DontShowOnScreen`). The offscreen platform renders no text.
4. **Both themes** where colour matters. On GitHub, show the one that matches the reader's theme
   with `<picture>`:

   ```html
   <picture>
     <source media="(prefers-color-scheme: dark)" srcset="images/review-midnight.png">
     <img src="images/review-daylight.png" alt="Review with a proposal selected: …" width="900">
   </picture>
   ```

5. **Clean frames.** Dismiss banners that report the capturing machine's state (disk space) before
   capturing. Show a realistic state: a selected row, an open panel.
6. **Small files.** About 1,400 pixels wide, quantized PNG under `docs/images/`, named
   `WORKSPACE-STATE-THEME.png`.
7. **Alt text** says what the screenshot shows, not "screenshot".

Retake a screenshot when its workspace changes visibly.

## The in-app renderer and its limits

The full guide is not Markdown. It is a list of `DocumentationSection` objects
(`ui/documentation_model.py`) drawn by the app's own widgets.

| Block | What it draws | Notes |
|---|---|---|
| `DocText` | One rich-text paragraph | The Qt rich-text subset: `<b>`, `<i>`, `<code>`, `<br>`, `<a href="doc:…">`, `<a href="settings:…">`, `{icon:name}`. A code span may carry `tone="read"`, `"write"` or `"review"`. |
| `bullets(…)`, `steps(…)` | A bulleted or numbered `DocList` | Two levels. Each item is rich text. |
| `DocTable` | A compact table | Cells are rich text. `stretch` sets column weights; keep it to four columns. |
| `DocCallout` | A callout | Tones `info`, `safety`, `warning`, `tip` (see [Callouts](#callouts)). |
| `DocCode` | A command or file to copy | Plain text, IBM Plex Mono, a Copy button. |
| `DocDiagram` | A packaged SVG | Theme-aware (see [Diagrams](#diagrams)). |
| `DocHeading` | A sub-heading | An `anchor` makes it a contents entry and a `doc:` target. |
| `DocCollapsible` | Blocks behind Show/Hide, or a card | Built only when opened. |
| `DocSettingsLinks` | A row of Settings chips | Use only within a topic, for example in How it works. |
| `DocRelated` | Where to go from here | Each section's `settings_links` join its Settings group here. |

Use `ui/related_settings.py` for the order shared by Help and the guide. Its
`settings_names` returns only group and row names for static pages. The website renders
Markdown independently and never reads saved settings. The desktop builds the rows on
demand in `ui/related_settings_widgets.py`. Format saved values with `help_cards.value_words`
before they reach labels, tooltips or accessible text. Never print an address, folder,
account, credential reference or connection record.

**What it cannot do:**

- no Markdown syntax;
- no Mermaid;
- no remote images;
- no HTML beyond the subset above;
- no colours of your own (the theme sets them);
- no images other than packaged icons and diagrams.

**Plain paragraphs.** A section's `details` are plain paragraphs: no bold, no links. New text goes
into `blocks` instead, where it can be structured.

**Search.** The Help panel's search reads a section's title, summary, details and every block's
words. Moving text into blocks keeps it searchable.

## Settings explanations

Every setting has a `SettingDetails` (`ui/setting_details/`). It is shown in three places from one
source: the info popup, Settings in detail and `docs/business-logic.md`. It has seven parts, in
order:

1. **What it decides**
2. **Choices and their effect**
3. **Default**
4. **Example**
5. **Works with other settings**
6. **When to change it**
7. **What never changes**

- Name other settings by their label, then their key in code: Much later album
  (`album_choice_much_later_album_years`).
- Give a real, invented example ("a 1957 single collected in 1963").
- No rule codes: name a rule by its name and its setting key.

The renderer breaks a long *Works with other settings* text into short paragraphs. Write each
interaction as its own sentence, so the break falls between them.

## Tooltips and empty states

- **A tooltip says what the control does, in one sentence.** The why and the how belong in Help,
  which `F1` on the control opens.
- **An empty state says why the page is empty and offers the next step**: "No proposals yet.
  Process tracks in Library to see proposals here." It never says only "No rows".

## Generated documents

| Output | Generator | Gate |
|---|---|---|
| `docs/business-logic/settings/*.md` (a page per Settings group) and the index between the markers in `docs/business-logic.md` › Settings in detail | `scripts/settings_details.py --write` | `--check` |
| `docs/automation/reference/*.md` (a page per area) and the index between the markers in `docs/automation.md` › Operation reference | `scripts/operation_reference.py --write` | `--check` |
| Diagrams (Mermaid blocks and SVGs) | `scripts/docs_diagrams.py --write` | `--check` |
| `docs/data-model/*.md` (a page per data area and How data is used) and the index between the markers in `docs/data-model.md` | `scripts/data_dictionary.py --write` | `--check` (also fails on a table or column without a description) |
| The pages of a split document, the How it works contents table, the CHANGELOG's archive list and the links to anchors that moved | `scripts/docs_split.py --write` | `--check` |

Never edit between a generator's markers, and never edit a generated page: its first line says
so. Change the source (the setting's details, the capability's description, the diagram's
definition), then run `--write`.

- A generated page starts with a comment naming its generator, then its title and a navigation
  line (the index, the previous and the next page).
- A new Settings group or operation area gets its page on the next `--write`. A page that no
  group or area produces any more is removed by `--write` and reported by `--check`.
- A group whose page passes the 400 KB budget continues on a second page from one of its Settings
  sections (`CONTINUED_AT` in `scripts/settings_details.py`; Albums and releases does). Split
  at a section, so each setting keeps its page and the links to it keep working.

## Page size and split documents

GitHub stops showing a Markdown file somewhere above 500 KB ("we can't show files that are this
big right now"), and a page of several hundred kilobytes is more than a reader takes in.

- **Every page stays under 500 KB.** `test_every_page_is_small_enough_for_github_to_show` fails
  above it, for `docs/**`, the README and the CHANGELOG. Aim for **at most 400 KB**, and for a
  page a reader can take in: about 150 KB.
- **A long document is an index and pages.** The index keeps the purpose, the contents and the
  short sections. Each long section is a page in a folder named like the document
  (`docs/user-guide.md` and `docs/user-guide/`). A section too long for one page keeps its
  heading and introduction in the index and has a page per subsection.
- **`scripts/docs_split.py` does the split** from its plan (`SPLITS`: which headings move, to
  which file). It moves the text unchanged: headings move up a level, relative paths are
  rebased, and each page gets a navigation line at its top and its end. Then it points every link
  in the repository at the page its anchor moved to. It is idempotent: on a split document only
  the link check runs.
- **Edit the pages, not the index**, once a document is split. To move another section, add it
  to `SPLITS` and run `--write`. When a change was made to a document in its unsplit form (a
  merge of older work), restore that form and run `--write`: the pages are rebuilt from it.
- **The CHANGELOG** keeps the unreleased parts and the newer versions. Older versions move,
  unchanged, to archive pages in `docs/changelog/` (`ARCHIVES`), listed under the CHANGELOG's
  "Where each series starts". Add an archive at the top of `ARCHIVES` when the CHANGELOG nears
  the budget.
- `architecture.md` and the other pages under about 150 KB stay whole.

## The CHANGELOG and release notes

### The CHANGELOG

- **Never edit a past entry.** It is history. Older versions live on the archive pages in
  `docs/changelog/` (see [Page size](#page-size-and-split-documents)); a move changes no entry's words,
  only the relative links inside it.
- New work goes under one heading per part while it is built:
  `## Unreleased: What it does (0.8.N part X)`. The release merges them into `## 0.8.N (date)`.
- **An entry's anatomy:**
  1. a summary paragraph: what changed for the user, and the facts line (migrations, settings
     profile version, operations, new settings);
  2. the measurements table, when performance changed;
  3. the changes by part, as bulleted lists with bold lead words.

### Release notes (GitHub releases)

Each release body follows the same template:

```markdown
One or two sentences: what this release changes for the user.
Migration NNNN (N in all) | settings profiles vN | N operations | new settings: none.
The full details and measurements are in CHANGELOG.md (linked).

**Measured on …, before and after**   (only when performance changed)

| Action | Before | After |
|---|---|---|

**Area**
- What changed, in one or two lines.

**Upgrading**
- Anything a user must do (a rescan, a new setting to review), or "Nothing to do."
```

- Keep the body under about 60 lines. The CHANGELOG holds the rest.
- No rule codes and no personal data. Link the CHANGELOG as the existing release bodies do.

## Checks before a commit

```powershell
uv run ruff format --check .
uv run ruff check .
uv run mypy src
uv run python scripts/settings_details.py --check
uv run python scripts/operation_reference.py --check
uv run python scripts/docs_diagrams.py --check
uv run python scripts/data_dictionary.py --check
uv run python scripts/docs_split.py --check
uv run python scripts/release_labels.py --check
uv run pytest -q -p no:cacheprovider tests/unit/test_documentation_links.py tests/unit/test_documentation_contract.py tests/unit/test_data_dictionary.py
git diff --check
```

**Privacy scan.** Before every commit, search the change for personal or local data:

- drive letters and paths of a real library or backup;
- private network addresses and share names;
- machine names, account names and short user paths;
- the names of private folders and repositories.

The maintainers keep the exact `git grep` patterns with the release checklist, outside the
repository, so the list itself does not publish them. Documentation uses generic paths
(`D:\Music`, `\\nas\music`) and invented artists.

## See also

- [Documentation index](../README.md): every page and its audience.
- [Glossary](../glossary.md): the terms users meet.
- [UI design specification](../ui/design-spec.md): tokens, type and the state vocabulary.
- [Contributing](../../CONTRIBUTING.md): the quality gates and interface parity.
