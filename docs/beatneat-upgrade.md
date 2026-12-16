# Upgrading to BeatNeat

Make a verified database backup before updating. Save it for going back to your current
version. [Keep the automation server stopped](user-guide/automation-server.md#keep-the-automation-server-stopped)
while you update. Stop any MCP server in your AI assistant's settings. Close the desktop.
If you use the status icon, stop the server first, then choose **Close this icon…**.
Leave both closed until setup finishes. If Windows setup says it cannot replace a program,
close any remaining BeatNeat windows, commands and servers, then try again.
Setup also stops if it cannot check which programs are running. Try again.
If Windows still cannot report the running programs, sign out and back in,
then stop any programs that started at sign-in before you retry.

Update the desktop and server together. With the Windows installer, open the new desktop
first. If it asks about a database upgrade, choose **Yes** to make and verify a backup.
Wait for the desktop to open before restarting the server.

## Updating from 0.8.67 or earlier

The 0.8.67 update checker looks for the earlier repository and file name. It cannot
offer later BeatNeat releases. The earlier `mp3-cleaner-setup update` command refuses the new source
before it changes anything. Choose the same installation method as before.

- **Windows installer.** Download and run the new BeatNeat setup program.
- **Guided setup.** Unpack the new source archive outside the program folder.
  Open a terminal there as the same user. Run `.\install.ps1 update --source .` on Windows
  or `./install.sh update --source .` on Linux and macOS. Open a new terminal after the
  update and check `beatneat --version`.
- **Manual Python installation.** Install the `beatneat` distribution in a clean environment.
  Keep the previous environment separate so two packages never own the same launcher.

## What stays where it is

**An update leaves your existing library in place.** BeatNeat can move your library's
data later if you choose. Keep its settings, covers and history together. The update
does not scan, retag or rename your music.

On Windows the existing library normally uses `%LOCALAPPDATA%\DanTheRealMan\MP3 Cleaner\v0`.
A fresh installation uses `%LOCALAPPDATA%\DanTheRealMan\BeatNeat\v0`. A new recovery folder
is called **BeatNeat Recovery**. An existing **MP3 Cleaner Recovery** keeps its name.
BeatNeat looks for both. Keep the locations saved in your recovery settings.

Your Windows taskbar pin keeps its identity. Plex recognizes the same client, and existing
lyrics keep their labels. Change your scripts to use `beatneat`.
Unpin and pin the app again to change an old taskbar tooltip. Navidrome may list BeatNeat
as a second player. Scripts that read the status response now see `"application": "BeatNeat"`.
Existing plug-in identifiers, automation operation names and credential references stay valid.
The BeatNeat logo keeps its size when you enlarge the text in Settings.

For a personal shortcut to a copy run from its folder, replace `assets/mp3-cleaner.ico`
with `assets/beatneat.ico` on Windows or `assets/mp3-cleaner.svg` with `assets/beatneat-icon.svg`
on Linux. The earlier icon files have been retired.

## Commands and AI apps

**Change your commands and setting names before updating from 0.8.68 or earlier.**
Setup names the replacements before it removes its old commands. It leaves personal
scripts and changed copies alone. A terminal or AI app that tries to start a removed
command reports that it cannot find the program.

### Update your scripts and settings

Open a new terminal and run `beatneat --version`. On Windows, if you use a full path,
run the new installation's `beatneat.exe` with `--version`. Check that it reports the
version you installed before you edit any scripts or scheduled tasks.

| Earlier name | Use now |
|---|---|
| `mp3-cleaner` | `beatneat` |
| `mp3-cleaner.exe` | `beatneat.exe` in the new installation folder |
| `mp3-cleaner-setup` | `beatneat-setup` in the installation's `bin` folder |
| `mp3-cleaner-addons.command` on macOS | `beatneat-addons.command` |
| `python -m mp3_cleaner` | `python -m beatneat` |
| `MP3_CLEANER_` at the start of an environment variable | `BEATNEAT_` |

Edit personal scripts and scheduled tasks yourself. Keep the same quotes, arguments,
account and working folder. If you used the Windows installer, use `BeatNeat Desktop.exe`
for a background server in Task Scheduler. Use `beatneat.exe` for terminal commands and MCP.

For an environment variable, change just the prefix and keep its value.
For example, `MP3_CLEANER_WORKER_PROCESSES_CAP` becomes `BEATNEAT_WORKER_PROCESSES_CAP`.
If both spellings are present, BeatNeat uses the new one. An old name on its own
can leave the choice of library, credentials, permissions or connection unclear. In
that case BeatNeat stops before opening your library and gives the new name. Change
it and start again.

BeatNeat ignores other old settings. The desktop shows one reminder above the activity
strip when it opens. You can keep working. In a terminal the reminder goes to the error
stream. Keep saved credential references, token files and account names.

### Review an AI app's command

When the desktop finds a connected app that still starts the old command after the
update, it offers a review once. Choose **Review earlier commands…** to see what would
change, or **Later** to leave every connection alone. Repair also leaves these earlier
commands in place until you review them.

1. Open **Settings > AI providers > AI apps** or the **AI apps** page of guided setup.
   Choose **Review earlier commands…**. This button appears only when BeatNeat finds
   an earlier command for the full server in a connected app.
2. Select an app and check the proposed change. To leave the command as it is,
   choose **Close**.
3. Choose **Change command now** to accept. BeatNeat updates that app immediately,
   even if you cancel setup later. The server name, arguments, options and permissions
   stay the same. Restart the AI app to use the new command.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/earlier-commands-midnight.png">
  <img src="images/earlier-commands-daylight.png" alt="Claude app selected with a proposed change from mp3-cleaner.exe to beatneat.exe and the Change command now button." width="600">
</picture>

If **Change command now** is unavailable, check the app's server settings by hand.
An app with several settings files, more than one full-server connection or an unfamiliar
command needs a manual update. After changing it, restart the app and choose **Look again**
in BeatNeat. The review button disappears after the last earlier command is replaced.

Playback connections stay as they are. If you use the standalone playback bridge,
[reinstall it](automation/servers-clients-and-runs.md) and point the client to
`beatneat_playback_bridge.py`. Keep playback-only access.

New MCP connections use `beatneat`. Use `beatneat://status`, `beatneat://capabilities`
and the `beatneat_readiness` tool. An earlier address gets the usual MCP error for an
unknown resource. Update saved addresses in the client.

## Move your library's data

If you have one library under the old name, BeatNeat can offer to give its folder the
new name. The offer comes once, on a later start after the update, first-start guide or
restore is finished. Fresh installations already use the new folder.

1. To keep the folder where it is, choose **Later**. The offer stays in
   **Settings > Updates and diagnostics > Diagnostics and maintenance**. Choose **Move
   library data at next start…** there to ask again. Close other apps using the library
   and [keep the automation server stopped](user-guide/automation-server.md#keep-the-automation-server-stopped)
   when you close BeatNeat and open it again.
2. Check both paths. The whole folder moves on the same drive, including your history
   and any files inside it. Your music folders and separate recovery folders stay in place.
   If BeatNeat lists older shortcuts, sign-in entries or AI apps, the old program they
   start will stop working. Choose **Repair** in setup to renew those entries.
3. **Back up first** is optional. Pick a folder on a local drive outside both locations.
   BeatNeat shows the space and estimated time before you decide. A complete backup saves
   the library database together with reviewed covers and saved work. A database backup
   alone does not count toward the date shown here.
4. Choose **Move now** to confirm. Windows may take up to a minute to release the folder.
   You can cancel while you wait. Leave the small text file at the old location.
   It keeps earlier programs from opening an empty library there.
5. The result and **Activity** show both paths. Give the new path to any backup program
   or virus scanner that uses the old one. Restart your server and AI apps.

**Move back at next start** is available on the result screen and in the same Settings
group. Review both paths again and choose **Move back**. This returns the same library
with all changes made since the move. It leaves your program version unchanged.

If the drive fills up, BeatNeat shows how much space is free and how much the backup
files or move records need. Allow extra space for the file system.

If **Back up first** was interrupted, choose **Review incomplete move backups** in the
move window or beside the database backup controls in **Settings > Updates and
diagnostics > Diagnostics and maintenance**. Connect the backup drive and check the
folder and size. Choose **Close** to keep the copy or **Send this copy to the Recycle
Bin** to remove it. BeatNeat checks the files again first. It leaves changed folders
alone. You can still use a previous complete backup.

If the move has to wait, **Not now** clears the request. **Try again at the next start**
asks you to review the move again. You still decide whether to move. If the server is
running, choose that retry button and follow the
[steps to keep it stopped](user-guide/automation-server.md#keep-the-automation-server-stopped).

If BeatNeat cannot rename the folder safely, for example because its parent is a link,
**Close** clears the request. You can keep using the library where it is. If the
move was interrupted, leave both locations untouched and reopen BeatNeat to check them.
Only the desktop can offer or carry out a move.

## What you may need to do

- **Guided shortcuts.** If your previous setup performed the update, the first desktop start can
  offer to change its shortcuts and remove old setup commands. Review the list and choose
  whether to change them. You can return to **Settings > Updates and diagnostics** later.
  To finish from a terminal, run `beatneat-setup repair` in the installation's `bin` folder.
  Existing program folders stay in place.
  Deleted shortcuts stay deleted. Setup leaves changed shortcuts alone and reports them.
  New guided installations use an empty `beatneat-app` folder on all three platforms.
- **Windows installer.** Setup needs Windows PowerShell even for a first installation.
  If your organization blocks scripts, ask your administrator for help.
  The last page shows the new program and the saved previous one. Update the paths in
  personal shortcuts, Task Scheduler and your AI assistant's MCP server settings.
  Use `BeatNeat Desktop.exe` for the desktop and for a background server in Task Scheduler.
  Use `beatneat.exe` for terminal commands and MCP. Keep the arguments.
  If the old app or its server starts during copying, setup stops the update and tries to
  restore the previous installation. It reports the problem and closes without offering
  to launch BeatNeat. Close the old app and its server, then run setup again.
  If copying stopped partway through, the server's sign-in entry can stay off until you
  reopen setup. Check any offer to restore it. Setup keeps interrupted copies in folders
  named `BeatNeat.interrupted-<identifier>`. Leave them alone until setup has finished.
  If the program is damaged, run setup again to repair it. If the uninstall check cannot
  start, you can choose to remove only the program files installed by setup.
- **Two libraries.** When just one folder has songs, file changes or review decisions,
  BeatNeat remembers that folder, even if the server starts first. If neither has history,
  saved settings in just one folder select it. With no settings in either, BeatNeat opens
  and remembers the new folder. The playback client can then use it too.
  If both have history, open the desktop to choose. It shows both folders, song counts
  and last changes. If both have settings but no history, the desktop also asks. In this
  case the server and commands use the BeatNeat folder without saving a choice. The
  server logs the folder it uses. Restart it after making your choice. The playback
  client needs a stored choice when both folders exist. Diagnostic checks, backups
  and uninstall can read a choice without saving one.
- **Songs added later.** If BeatNeat picked a folder automatically and the other library
  gains songs, Home shows both paths. **Dismiss** hides the notice until the other library
  changes. **Ask me at the next start** saves a request. Close all BeatNeat programs
  and start the desktop again to choose. If a server still has the library open, BeatNeat
  keeps using the present folder. Home explains how to
  [keep the server stopped](user-guide/automation-server.md#keep-the-automation-server-stopped)
  when you close the desktop and open it again. **Cancel** keeps
  the request for next time. If either library cannot be read, Home names it and
  keeps the question pending. Your answer applies while both folders exist.
  The libraries stay separate.
- **Reset the choice.** Close all BeatNeat programs. Delete only the plain choice file
  `.beatneat-v0-data-folder` at the path shown in the question or warning. Leave both
  library folders, links and the protective file named `v0` alone. Start the desktop.
  It checks both locations again and may choose automatically or ask you.
- **An unavailable library.** Reconnect a missing drive before opening BeatNeat.
  If just one database is unreadable, the desktop can **Open the other one this time**
  without saving a choice. Pending changes may need the last program that used the
  library to open it and close normally. If one library is damaged, close all BeatNeat
  programs and repair, rename or move that folder. The desktop and server name the
  unreadable folder. The playback client lists both paths for you to check.
- **A file in place of the old folder.** Leave it there. If you open a library that has
  already moved, the file keeps older programs from creating an empty library. The desktop
  explains this once. Home and the server log also show the explanation. Automation
  clients can read it in `system.status` under `home.runtime.library_location_notice`.
- **A start from another app.** Windows may redirect files into a private folder. If you
  see a warning, open BeatNeat once from the Start menu. Check the library there before
  trying the other app again.
- **Different versions.** The **Writing** row on Home explains which program needs
  updating. Close the desktop and stop the server. Update both together and restart
  them. Some compatible queries can still work. Changes and run submissions from a
  mismatched desktop are refused. An older desktop may show only a general refusal.
  If it handed writing to a newer server, **Take over writing** can bring it back.

## Going back

BeatNeat 0.8.67 cannot open a library after 0.8.68 upgrades its database. This applies
wherever you keep the library. Going back requires a verified database backup from
**before the update**. Restoring it loses later changes to the library. Keep a separate
backup of the current library before restoring anything.

**Move back** helps tools that still look in the old folder. It keeps the updated
database and all later changes. It cannot undo an upgrade.

Close the desktop and stop the server. If you used guided setup, choose
[Roll back](user-guide.md#update-modify-repair-roll-back-and-uninstall). With the Windows
installer, open the saved program folder shown on the last page. Its name ends in
`.previous-<identifier>`. Run the old `MP3 Cleaner.exe` there. Keep that copy if you might
need it. You can choose to remove it when uninstalling. Leave its `unins000.exe` alone.
The two versions share one entry in Installed apps. If the saved uninstaller removed
that entry, [repair the current installation](#missing-from-installed-apps).

Disable the BeatNeat server's sign-in entry before going back, or it will start again the
next time you sign in.

Do not install an older version over BeatNeat. Use the saved program or uninstall BeatNeat
first. If you already installed the old version over it, run BeatNeat setup again in the
registered folder for a repair.

A version that knows only the old folder cannot open a library created under the new name.
Guided setup refuses that downgrade. An older installer started by hand lacks this check.
It can open an empty library. Do not copy databases between the folders.

## Missing from Installed apps

Close BeatNeat, its status icon and its servers. Run the Windows installer again.
Choose the original program folder and the same option for one person or all users.
Setup can restore the entry in place when the program files, saved setup record and
Start menu shortcut agree. If you select the desktop shortcut, setup checks that
one too. It keeps existing shortcuts and checks them again after copying the
program. Your sign-in choices stay the same.

If setup stops, read which check failed. Compare the folder you selected with
**Properties > Target** on the shortcut. Keep personal shortcuts separate. Setup
cannot use a missing Start menu shortcut, a link with added arguments or a link
to a different installation as proof. It leaves them alone.

If you also deleted the Start menu shortcut, move the current BeatNeat program
folder aside and run the new setup at its original path without moving your library data.

If setup names the current folder's `unins000.exe`, verify the folder before using
it. Keep the saved version and your data, then run setup again. Never use the
uninstaller in a saved `.previous-` folder for this repair.
