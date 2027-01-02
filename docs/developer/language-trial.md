# Review the draft translations

BeatNeat opens in English. The developer trial loads one offline catalog for one run.
German, French and Spanish are **drafts for native review**. None has a language
selector or a saved preference. A fourth test catalog expands English words with
accents and at least 35% more letters, rounding up for each word.

Try the six setup pages, the workspace menu, Home, Library tracks and albums,
Activity and its journal, the activity strip and common confirmation controls.
Follow one Review proposal from its comparison and explanation to the evidence
drawer and decision menu. Check the F1 answer and keys, a refusal in safe mode,
the approved changes bar and one file's Apply and Undo prompts. Only the trial
loads Qt's own translations for stock controls. It removes them on exit.

Compare the setup wizard with terminal setup. Check the choices for the status
icon, the server and optional tools. The words can change while the command
keys and the saved choices stay the same. The separate Windows installer
keeps its own text.

In a temporary library, compare the queue filters with the badges on the same
tracks in Library. Check the cover proposal, album table, decision menu and
the approval count. In Settings, search for a backup option in English and
in the draft. Both searches should reach the same control. The read-only
banner and the menu should call the action to take over writing by the same name.

Use the recovery check and Activity to compare a file that needs attention
with a completed change. Check the file count for one file and several files.
Keep the distinction between closing a question and undoing a change. Check
the paths and recorded reasons against the English view. Leave files alone
when checking the controls for clearing backups and interrupted copies.

In Settings, open Tags and names and try the button for the year. Its spoken
instruction uses the label on the button. Its tooltip shows the exact text
that goes into the template, including braces and optional punctuation.
Try an invalid template and check the message in place of the example.
Compare the spoken name with the visible button and the explanation with its
description. Search for a pattern heading in English and in the draft before
opening the settings group. Try a missing year and a missing genre, then a
profile with an invalid template. The template itself keeps the original tokens.

Compare a local and a server Review preview. Check the album year, a folder
that stays in place and a changed file. A recording warning must still tell
you what needs checking. The display can translate a known refusal while
the recorded reason, filenames and any unfamiliar details remain intact.
Check Full Auto progress and its counts in the same language.

Address readers formally in German and French and informally in Spanish.
The language drafts stay off in 0.9.2. A language can be released when native
speakers have checked the program's texts and the
[important part of the Help](../project-status.md#german-french-and-spanish).
The ordinary desktop has no language option.
Use the [offline guide preview](guide-website.md#review-a-language) to compare drafts with
English and check which sections still need approval.
[The release checks](../../tests/unit/test_language_release.py) exercise
English startup with a German system locale, reject a command-line or
profile switch, and check where the packaged code selects a catalog.
Only the developer script opts into a draft for a session.

In Why, compare the same recorded proposal in English and a draft. Check the
verdict, the rule and precedence labels, the reasons for review, the source names
and the evidence for each field. Check the spoken labels too. A rule can have
several valid statements, depending on the evidence and date precision. An ID
alone cannot tell the reader which sentence to show. The reader checks both the
ID and the original wording. If it cannot reconstruct a complete statement, it
shows the original sentence intact. Try an older entry and a custom description.

The trial also covers Duplicates, Tools and their shared run page, several tool
dialogs, and the main Analytics tabs including Accuracy. Try an album with two
copies and a previous removal. In Tools, compare a change to files with restoring
approvals, repairing JRiver playlists and cleaning Kodi. The last three change
library records. Their confirmations identify the library and leave the music
files alone. Only a server refresh or a refresh of Kodi's cached covers can run
on this page without a confirmation. Cancel at the question to leave the target
unchanged.

In Analytics, switch tabs, combine filters and clear them. Check chart labels
and tooltips against the underlying values. A genre, artist, device name or
path is data and keeps its original spelling.

In the Genre explorer, try the map, decade grid, artist fingerprints, mood
map and key wheel. Use German at a narrow width with larger text. Open
the help beneath the relationship charts. Check that the last line stays
visible as the card widens and narrows, then close and reopen the help.
Hover over shortened labels, use the keyboard and compare the spoken
description with the selected mark. The title on a mark can change with
the language. Its selection key and the tracks it opens must stay the same.
Keep genre and family names as supplied. Compare the table with its CSV
export, which keeps the source wording and column order.

Under Owned and played, check the account chooser with an account named
Everyone. The translated choice for all accounts has a separate value.
Try the read controls with the synthetic service. The action keys stay the
same in every language. Compare track and play shares, then switch to
the year played. Check both release strips, including years with no date.
On a crowded chart, hover over a shortened heading for the full text.
In Flow, a compact column can give just the starting year and the count.

The reader translates a known play summary only when it recognizes the
whole note. It checks the years and any breakdown by program against
the figure. A new explanation or extra diagnostic keeps the original
wording. The table displays local dates and numbers. The CSV keeps the
source period, column names and numbers. In an artist comparison, a year
that would lose digits is available on the album tooltip.

At 1280 × 720, try the tray, the writing controls and the setup and recovery
windows with the expanded test language. Check the prompts before confirming
anything. Before **Check now**, Health explains how to check the folders and
recovery drive. Afterward, an unreadable recovery drive must be named and
prevent an all clear. A low space warning or an empty folder list should never
leave someone waiting for a check to finish. Log entries and unfamiliar server
replies keep their original wording.

In French, look for **Annuler la modification** when a message explains Undo.
**Annuler** cancels a request. Check that **Start** and **Copy** describe actions
in the panel and the log window. On a slow connection, try Undo in Activity
and Review. Both should say when to try again.

In Columns, compare a built-in column with a custom tag of the same name.
Only the built-in caption changes language. Check the labels in the windows
for unreadable files, artist images, tag import and linking an AcoustID account.
Use the examples in `tests/ui/test_language_desktop_dialogs.py` to check these
windows without contacting a service.

Most Settings pages, setting details and Help remain in English. Recorded activity,
service responses, diagnostics and some dialogs can still contain English.
Support copies keep the recorded evidence.

## Reproduce the review

Use an empty directory for the seed, under the system temporary directory. Use a
separate output folder for each round of pictures. These PowerShell commands assume
a checkout with the locked dependencies installed.

```powershell
$root = Join-Path $env:TEMP "mp3-cleaner-uat-draft"
$pictures = Join-Path $env:TEMP "draft-pictures"
uv run python scripts/language_trial.py --root $root --seed
foreach ($theme in "light", "midnight") {
    $folder = Join-Path $pictures $theme
    foreach ($language in "en", "de", "fr", "es", "pseudo") {
        uv run python scripts/language_trial.py --root $root --language $language --theme $theme --pictures $folder
    }
}
```

The harness uses the synthetic UAT library. It opens real widgets offscreen, with
illustrative paths and a synthetic preflight for the two confirmations. It declines
both prompts. The Assistant page uses an empty list of local programs and
accounts. No service is contacted. The UI tests separately confirm a synthetic
write and check that Undo restores the original bytes.

The script captures 41 views of the original workflow on each run. Compare the
1,500-pixel pictures with the narrow ones in Daylight and Midnight. The desktop uses its minimum width of 1,080
pixels. The draft setup and write dialogs use 720 pixels at normal text size.
The smaller Home view also shows the collapsed menu. Review hides the queue
to show the comparison. Check that the Keep heading clears Now and that the
arrow beside Approve opens the other actions. Compare the Library tables and
their filters. Inspect the Activity feed and journal, expand Why and check both
ends of the evidence drawer. Check the alert count, its spoken name and the
list it opens on each workspace. Inspect the pictures alongside
the fit hints. These also flag intentionally shortened labels with full tooltips.

Omit `--pictures` to measure startup alone. Compare fresh processes on one
machine with one seed. Alternate English and a draft. The JSON gives elapsed and
process CPU seconds from the desktop imports to first paint, the time spent loading
the catalogs and the process peak working set in MiB before installation and at
first paint. The interval excludes the Python launch and the creation of the seed.

## Dates, times, numbers and stable controls

The trial uses [messages.py](../../src/beatneat/messages.py) for standalone
labels and typed message fields. Use `display_time` for a stored moment, with
`seconds=True` when precision matters. An offset-free stored timestamp is UTC.
Use `display_date` on the local calendar date and `display_number` on a count
or a measurement. Set `decimals` to keep the precision of a fixed-point label.
The trial changes the displayed separators and clock format without changing
the time zone, the process locale or the units. For example, a German Home
card shows `3,76 KB` and `20:18`. English keeps its existing formats, including
the Windows short clock on Home.

A translated table header needs a stable column ID. For existing tables, keep the
IDs that English layouts already saved. Check a round trip between English and a
draft with a changed width and sort order. Filter values, action IDs, shortcuts
and the roles used for sorting must also survive a language change.

The Review queue and Research status use explicit state, including while a
request is pending or has failed. The Plex playlists dialog tracks its initial
read separately from its notice. The loudness tags search result carries the
action to open. Tray log filters store the ISO date, kind and topic separately
from their labels. Test these transitions in a draft even if the English labels
still look unique.

When adding an adapter to the shared Tools page, update the effect and operation
tables in [the adapter tests](../../tests/ui/test_tool_effects.py). A protected
change can update a library without writing a file. Check Apply, each action in
More, and Undo against the automation catalog. A supplied confirmation always
requires consent. The page checks the exact preview again after the question.

In Library, try each export with file names only, paths relative to a folder and
full paths. The first choice remains file names only. Each entry carries its
privacy ID. A blank, ambiguous or unexpected caption stops the export. The file
dialog maps the offered filters to CSV, JSON and M3U8. If it returns an unknown
filter, only a recognized file extension can select the format. Cancelling a
dialog leaves the destination untouched. Compare exported bytes with an English
run using the same choices and synthetic library.

In Automation settings, check the Claude playback row, the accessible label,
the save dialog and the installation steps. Cancelling leaves the explanation
in place. The suggested BeatNeat.mcpb name and the package itself stay the
same in each language. When checking album names, include three folders whose
years differ and a folder name that leaves out both year and genre.

## Add or review a message

1. In [review_messages.py](../../src/beatneat/ui/review_messages.py), declare the
   English source, a stable context, a note explaining the decision, and any typed
   fields. Use `plural` and the integer count `n` for counts. Keep full sentences
   together. Pass text such as paths as data. Localize displayed numbers and dates
   through the message fields. Keep stored values and partial tag dates as supplied.
2. Call the message when rendering. Use IDs, roles and enum values in decisions and
   navigation. Never pass a displayed label back as an instruction. Keep the stored
   English source for the existing search index. A missing text falls back to English.
3. Extract the template with `uv run python scripts/message_catalog.py --template`.
   Copy the new source blocks to `translations/de.po`, `fr.po` and `es.po` in
   context order. Preserve the comments and locations. Enter one UTF-8 quoted
   string per line, with the same named fields, no markup and no fuzzy flags.
   German needs two plural forms. French and Spanish need a third for whole
   multiples of a million. French uses its first form for zero and one.
4. Run `uv run python scripts/message_catalog.py --write` to generate the template
   and binary catalogs. Commit both alongside the editable sources. Rebuilding
   uses Python alone. There are no dates or machine paths in the generated files.
5. Run `uv run python scripts/reading_lists.py --write` to refresh the volunteer
   lists in [German](../../translations/reading/de.md),
   [French](../../translations/reading/fr.md) and [Spanish](../../translations/reading/es.md).
   Commit all of them with the catalog changes.
   - GitHub shows no page above 500,000 bytes, so a long list has more parts, such as `de-2.md`.
     The script divides it by program pages, alike in all languages, and removes a part that is
     no longer needed.
   - The first part has a table of the numbers in each part. A number never changes.
6. Run `uv run python scripts/message_catalog.py --check` and
   `uv run python scripts/reading_lists.py --check`. Run the tests in
   `tests/unit/test_message_catalog.py`, `tests/unit/test_message_checks.py`,
   `tests/unit/test_reading_lists.py` and the `tests/ui/test_language_*.py` files.
   Stale files, missing forms or placeholders, and choices driven by translated
   labels fail the checks.

### Texts of the tool pages

A tool page's texts have their own files, one for each group, so that several people can
work on tools without sharing a file:

- [messages_tools_plex.py](../../src/beatneat/ui/messages_tools_plex.py): Plex and media servers.
- [messages_tools_tags.py](../../src/beatneat/ui/messages_tools_tags.py): tags, names and covers.
- [messages_tools_audio.py](../../src/beatneat/ui/messages_tools_audio.py): audio files.
- [messages_tools_split.py](../../src/beatneat/ui/messages_tools_split.py): albums in one file.
- [messages_tools_shared.py](../../src/beatneat/ui/messages_tools_shared.py): the steps, chips and
  buttons every tool page uses.

`review_messages.py` offers them all, so a page keeps its one import. Start each context with
`tools.` and each name with the tool's name. A name or context can be declared once only.

Until all three drafts have a tool text, it shows in English and `--check` names it. The test
`test_no_tool_text_waits_for_its_translation` fails for as long as one waits, and no other check
does. Translate the texts before a release. `--template` lists the waiting texts too.

For each new message, check where it appears. Include warnings and confirmations
before a write, removal or restore, and messages about refusing a change, keeping
a copy or losing Undo. Omit labels and headings. A tool text can get its number
before its translation; the lists show it once all three drafts have it. In
[reading_contexts.txt](../../scripts/reading_contexts.txt), give each selected
context the next unused number. Use `risk` for possible data loss and the decisions
that prevent it, and `other` for the remaining warnings and confirmations.
Keep the number when revising the wording or changing the priority. Never reuse a
retired number. A reader can quote the same number in any language. Each number
covers one catalog entry, including all its plural forms. The second part counts
all remaining entries by page, with shared messages counted once. Assign any new
context family to a page in [reading_lists.py](../../scripts/reading_lists.py).

Use `--list-exceptions` to inspect existing literal display text and possible
caption-based choices by file, line and use. This static inventory also flags some
reads of user input. It checks the display calls and other surfaces recognized in
[message_inventory.py](../../scripts/message_inventory.py). It cannot establish
all possible flows through Python or JavaScript. When moving legacy text into the
catalog, review the matching source changes, refresh the per-file counts and
fingerprints with `--record-exceptions`, and check the diff. Never accept a new
literal as a shortcut. Recording exceptions still rejects a known translated choice.

## Draft glossary for native reviewers

Read each example with the matching control. **Keep** preserves a value.
**Approve** records a decision. **Apply** is the separate file write. **Cancel**
dismisses a prompt. **Undo** restores an executed change. **Revoke** withdraws
an approval before the write. A title, artist, path or image supplied by the user
must stay recognizable in every language.

Use the same names for destinations in Home, setup and the workspace menu.
Check that a number beside Review still counts proposals when the menu is
collapsed. On the Assistant page, compare the descriptions of local and cloud
processing before and after selecting a service. Check which information may
leave the computer and which choices require an account.

| Workspace | German | French | Spanish |
|---|---|---|---|
| Home | Start | Accueil | Inicio |
| Library | Bibliothek | Bibliothèque | Biblioteca |
| Tools | Werkzeuge | Outils | Herramientas |
| Activity | Aktivität | Activité | Actividad |
| Settings | Einstellungen | Paramètres | Ajustes |

### German

Use **Sie**. *Freigeben* makes a later step possible. *Speichern* would imply a
write. *Beibehalten* refers to one field, *So lassen* to the whole proposal.
*Fortsetzen* resumes a paused job. Use *Weiter* for navigation. *Cover* is the
usual music term. *Umschlag* suggests a physical sleeve.

| English | Draft | Example |
|---|---|---|
| Keep | Beibehalten | Sie können den bisherigen Titel beibehalten. |
| Approve | Freigeben | Geben Sie den Vorschlag frei, wenn der Titel stimmt. |
| Apply | Anwenden | Erst beim Anwenden ändern sich die Tags in der Datei. |
| Pause | Pausieren | Sie können die Suche nach diesem Album pausieren. |
| Continue | Fortsetzen | Setzen Sie die Suche nach der Pause fort. |
| Cancel | Abbrechen | Mit „Abbrechen“ schließen Sie die Bestätigung, ohne die Datei zu ändern. |
| Undo | Rückgängig machen | Sie können die Änderung mit der Sicherung rückgängig machen. |
| Revoke | Freigabe zurückziehen | Ziehen Sie die Freigabe zurück, bevor Sie die Änderung anwenden. |
| Trim | Kürzen | Kürzen Sie die Stille am Anfang des Titels. |
| Duplicate | Duplikat | Prüfen Sie beide Dateien, bevor Sie ein Duplikat auswählen. |
| Cover | Cover | Das aktuelle Cover bleibt in der Datei. |

### French

Use **vous**. *Approuver* accepts the proposal. *Valider* can also sound like
final confirmation. Reserve *Annuler* on its own for closing a prompt. Name the
change for Undo and the approval for Revoke. *Reprendre* follows a pause. Use
*Continuer* to move to a new step. *Pochette* is specific to a music release.

| English | Draft | Example |
|---|---|---|
| Keep | Conserver | Vous pouvez conserver le titre actuel. |
| Approve | Approuver | Approuvez la proposition si le titre est correct. |
| Apply | Appliquer | Les tags du fichier changent quand vous appliquez les modifications. |
| Pause | Mettre en pause | Vous pouvez mettre la recherche en pause après cet album. |
| Continue | Reprendre | Reprenez la recherche quand vous le souhaitez. |
| Cancel | Annuler | Cliquez sur « Annuler » pour fermer la fenêtre sans modifier le fichier. |
| Undo | Annuler la modification | Annulez la modification pour restaurer le fichier à partir de la sauvegarde. |
| Revoke | Retirer l’approbation | Retirez votre approbation avant d’appliquer les changements. |
| Trim | Raccourcir | Raccourcissez le morceau en coupant le silence au début. |
| Duplicate | Doublon | Comparez les deux fichiers avant de choisir le doublon. |
| Cover | Pochette | La pochette actuelle reste dans le fichier. |

### Spanish

Use **tú**. *Conservar* means leaving a value in place. *Guardar* suggests a
write. *Reanudar* follows *Pausar*. Use *Continuar* for a new step. *Deshacer*
reverses an executed change. *Retirar la aprobación* names the pending decision
more clearly than *Revocar*. *Carátula* identifies the album image.

| English | Draft | Example |
|---|---|---|
| Keep | Conservar | Puedes conservar el título actual. |
| Approve | Aprobar | Aprueba la propuesta si el título es correcto. |
| Apply | Aplicar | Las etiquetas del archivo cambian al aplicar los cambios. |
| Pause | Pausar | Puedes pausar la búsqueda después de este álbum. |
| Continue | Reanudar | Reanuda la búsqueda cuando quieras. |
| Cancel | Cancelar | Pulsa «Cancelar» para cerrar la ventana sin modificar el archivo. |
| Undo | Deshacer | Deshaz el cambio para restaurar el archivo desde la copia de seguridad. |
| Revoke | Retirar la aprobación | Retira la aprobación antes de aplicar los cambios. |
| Trim | Recortar | Recorta el silencio al principio de la canción. |
| Duplicate | Duplicado | Compara los dos archivos antes de elegir el duplicado. |
| Cover | Carátula | La carátula actual se conserva en el archivo. |
