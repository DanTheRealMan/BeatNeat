# The Assistant

**[User guide](../user-guide.md)** · Previous: [Working with the automation server](automation-server.md) · Next: [Settings](settings.md)

The Assistant answers questions about your library in plain words, in a panel beside the current
workspace. It reads the Library through the same read-only operations the automation interfaces
offer. It can offer Deep Research and prepare [change previews](#preview-file-changes). You
decide what to run and confirm each change in the window.

## Open the Assistant

Open it with **Assistant** in the top bar (next to **Help**) or `Ctrl+Shift+A`; the same button or
key closes it, and so do **Close** and `Esc`, which return the focus to where you were. It opens on
the right side of the window that it shares with Help: opening one closes the other. The panel
says what the Assistant sees, for example "Sees: Library · 3 selected tracks": the workspace you
are looking at and the tracks you selected there (Library or Review).

| Key | What it does |
|---|---|
| `Ctrl+Shift+A` | Open or close the Assistant. |
| `Enter` | Send the question. |
| `Shift+Enter` | Start a new line in the question. |
| `Esc` | Close the Assistant. |

Turning **Assistant** off (`assistant_enabled`, Settings > AI providers > Assistant) removes the button and the
shortcut when you do not want an AI assistant in the window.

## Set it up: provider, key and privacy

The [first-run setup](the-desktop-app.md#first-run-setup) does all of this in one step: it finds
the AI programs on this computer, or takes a key, and tests the answer. You can also do it later:

Before you can send a question, choose a provider and confirm what it may receive.
Setup can [look for local models and test a connection](../privacy.md#ai-plugins-and-connection-tests)
without using library data. The panel shows which step you still need to take.

1. **Choose who answers** in Settings > AI providers > Assistant > **Assistant provider**
   (`assistant_provider`):
   - **Claude (Anthropic)**: Anthropic's Messages API at `api.anthropic.com`, with
     **Claude model** (`assistant_claude_model`): Claude Sonnet 5.5 (recommended), Claude Opus
     5.5 (the most capable) or Claude Haiku 5.5 (the fastest and cheapest). It needs your Anthropic
     API key.
   - **OpenAI-compatible endpoint**: any service or local server that speaks OpenAI's chat
     completions (OpenAI, a hosted gateway, LM Studio, vLLM, llama.cpp). Enter **Assistant
     endpoint** (`assistant_endpoint_url`, the base address, usually ending in `/v1`) and
     **Assistant model** (`assistant_model`); a key only if the endpoint asks for one.
   - **Ollama (a model on this computer)**: a model you run with Ollama. Enter **Assistant
     model** (for example `llama3.1:8b`); the endpoint defaults to `http://127.0.0.1:11434`.
   - **OpenAI**, **Grok** or **Gemini**: choose a named cloud service and store its key. The
     **Assistant model** field can be left empty to use the documented default.
   - **LM Studio**: load a model and start the local developer server. The default address is
     `http://localhost:1234/v1` and the default model is Gemma 4 E4B. See the
     [provider setup](../providers.md#the-assistants-ai-providers).
   The model must support tool calls (function calling) to read the Library.
2. **Store your key** with **Store key…** (in the panel, or **Change…** on the **Assistant key** row in
   Settings): the key is asked for with hidden typing and kept in the Windows Credential Manager
   (`keyring:beatneat/assistant-claude` or `…/assistant-openai-compatible`). It is sent only to
   that provider, and never shown again, saved in settings, logged or exported in a settings
   profile. **Remove key** removes it after a confirmation.
3. **Confirm what is sent**: the panel names the provider and its address and lists what each
   question sends (see [What is sent, and to whom](#what-is-sent-and-to-whom)). **Confirm and
   start** records your confirmation for this provider, its address and this privacy level;
   choosing another provider, address or **Assistant privacy** asks again. The confirmation is
   interface state of this installation, like the tour's progress: settings profiles do not carry
   it.

An endpoint is `https://`, or `http://` only for this computer (localhost, 127.0.0.1, ::1); it may
not contain a user name, password, query or fragment. Changing the provider, the model, the
endpoint or the privacy level starts a new chat. Safe Mode sends nothing, so the Assistant shows
why instead of its input.

## Ask a question

Type a question and press `Enter` (or **Send**), for example *Which of my albums have no cover?*,
*What is waiting in Review?*, *Which tracks of these albums are on live albums?* or *Why is this
track unresolved?* with a track selected. While it works the panel says what it reads ("Reading
albums…") and **Stop** ends the answer at once.

Under each answer the panel shows:

- what the Assistant read and offered, for example "Read: library search, albums · Offered Deep
  Research of 43 tracks (not started)";
- links that act on the answer: **Show the 38 albums in Library** (Library then lists exactly those
  tracks, "from the Assistant"; **Clear filters** shows every track again), **Show the 12 tracks in
  Library** (the Library search it used), **Review this track**, **Open Review**, **Open Activity**
  or **Open Duplicates**;
- when it offers to prepare proposals, a card: "Prepare proposals for 43 tracks with Deep
  Research?", why, and **Start Deep Research** and **Not now**.

Nothing starts until you click **Start Deep Research**. The click checks again that the research can
run now (another job, a read-only window, online lookup off or tracks without a fingerprint leave it
"Not started" with the reason, and you can click again later). Once it runs, the card follows it:
"Researching…", then "Prepared: 12 proposals in Review", with **Review them**.

**Not now** ends the offer ("Not started"); a newer offer, or **New chat**, ends an offer you did
not start. The Assistant is told only that it offered, so it never claims that proposals exist.

The chat lives only while the window is open. **New chat** (in the provider menu at the top of the
panel) starts again; **Assistant settings…** opens Settings at the Assistant's rows.

## What the Assistant can and cannot do

| It can | It cannot |
|---|---|
| Search the Library and list its albums (with their covers, years, genres and formats) | Apply, approve, reject or undo anything |
| Read a track's details and its proposals, the Review queue and the Library's progress | Write tags, covers or file names, or move files to the Recycle Bin |
| Read the statistics history, recent changes, duplicate groups and settings | Sync or change Plex |
| Offer to prepare proposals: Deep Research of exact tracks (at most 250 at a time), which you start | Start research itself, or change a setting (it tells you which one to change and where) |

The Assistant can call an allow-list of read-only operations and prepare the previews below. It can offer Deep Research of exact tracks. Your click starts research, and
the results enter Review under your own album-choice rules. Deep Research needs **Network
privacy** (online lookup) and
MusicBrainz on, tracks with a current fingerprint, no other job running and a window that holds
the database writer lease; otherwise the Assistant does not offer it (and says why), and a click
that finds one of these says why it did not start. You then review, approve and apply the
proposals as always.

## Preview file changes

Ask the Assistant to preview an approved Review proposal for a track. Choose **Review tag
changes** under the answer to see the file and the exact values. The confirmation dialog opens
even when **Apply changes immediately** is on. Choose **Apply approved tags** to start the
ordinary verified Apply transaction. It keeps a full backup for Undo in Activity. The file
keeps its current name and location. If the approval or file changes, prepare a fresh preview.

| Ask the Assistant to preview | What you review and confirm |
|---|---|
| Genre repair for named tracks | Select or name up to 25 tracks. **Review genre changes** shows each planned genre and its source. The repair uses stored evidence and keeps the current paths. |
| A cover saved in Review | Save a cover decision for the track in Review first. **Review cover** displays the verified image for that file. Choose **Write cover** and confirm. The write keeps a full backup for Undo. If the track needs a separate audio repair, repair it before preparing the cover preview. |
| Approved duplicate swaps | Approve the swaps in **Duplicates > More > Past removals to review** first. Name the swaps in the Assistant. **Review duplicate swaps** lists the copies to restore or recycle before you confirm. |

A new question or chat expires any card you have yet to open. The duplicate re-audit checks each
approval again when it starts.

## What is sent, and to whom

Each question sends to the provider you chose, and to no one else:

- what you type;
- the workspace you are looking at and up to 25 of the tracks you selected (their tags);
- the results of what the Assistant reads for the answer.

**Assistant privacy** (`assistant_privacy`) decides how much of a track is sent:

| Choice | What is sent |
|---|---|
| **Titles, artists and albums; folder paths hidden** (default) | Tag values (title, artist, album, album artist, year, genre, track numbers, credits), audio facts (format, length, bit rate) and states. No folder path and no file name: tracks are named by short references such as `t12`, which only this window turns back into files. A path or a file name inside a text (an error message, a proposal's evidence) is replaced by "[path hidden]" or "[file name hidden]", and the settings of this computer (its folders, programs and servers) are left out. |
| **Titles, artists, albums, and file and folder names** | The same, plus each track's file name and immediate folder name. |

To share drive or network-share names and every folder in a path, turn on **Assistant full
folder paths** (`assistant_send_full_folder_paths`) and confirm the new privacy choice in the
Assistant. Full paths can reveal your user name and where your files are stored. The choice
defaults to off and stays on this computer.

Credentials, keyring references, machine settings, fingerprints and audio stay private. The line
under the input always says what is sent. A local model on this computer keeps the request here.
With Claude or a hosted endpoint, that provider's terms and privacy policy apply to what is sent.
Nothing about the chat is stored: it is kept in memory until the window closes.

## Errors, stopping and tokens

Errors appear as a banner in the panel, in plain words: a key the provider refused, a model or
address it does not know, too many requests, a busy provider, no answer within 60 seconds (180 in
all), or a chat too long to send. Nothing is retried on its own, so no tokens are spent without
you; send again when you are ready. **Stop** is not an error: the answer ends and the panel says
"Stopped. Nothing more was sent."

The line under the input counts the tokens this chat has used, as the provider reported them ("at
least" when a provider reports none). One question can take several model calls (one per round of
reads, at most eight); the last one is asked to answer with what it found.

**See also:** [Privacy](../privacy.md) · [Using BeatNeat with AI](../ai-and-cli-examples.md)

**[User guide](../user-guide.md)** · Previous: [Working with the automation server](automation-server.md) · Next: [Settings](settings.md)
