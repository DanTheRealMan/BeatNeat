# Upgrading BeatNeat
<!-- help:upgrade.intro -->

An update installs a newer BeatNeat version. It leaves your library, settings and music in
place. It does not scan, retag or rename your music.

BeatNeat can tell you when a new release is available. See
[update checks](user-guide/diagnostics-and-maintenance.md#update-checks).

## Before you update
<!-- help:upgrade.before-you-update -->

1. Make a verified
   [database backup](user-guide/diagnostics-and-maintenance.md#database-backup-and-restore).
   Keep it in case you need to [go back](#going-back).
2. Keep the automation server stopped while you update. See
   [how to keep it stopped](user-guide/automation-server.md#keep-the-automation-server-stopped).
3. Stop any MCP server in your AI assistant's settings.
4. Close the desktop. If you use the status icon, stop the server first, then choose
   **Close this icon…**.

Leave them all closed until setup finishes. If Windows setup says it cannot replace a
program, close any remaining BeatNeat windows, commands and servers, then try again.

Setup also stops if it cannot check which programs are running. Try again. If Windows still
cannot report the running programs, sign out and back in. Stop any programs that started at
sign-in before you retry.

## Update the desktop and server together
<!-- help:upgrade.update-the-desktop-and-server-together -->

Update both programs at the same time. With the Windows installer, open the new desktop
first. If it asks about a database upgrade, choose **Yes** to make and verify a backup.
Wait for the desktop to open before restarting the server.

If the versions differ, the **Writing** row on Home explains which program needs updating.
Close the desktop and stop the server. Update both together and restart them.

- Some compatible queries can still work.
- Changes and run submissions from a mismatched desktop are refused. An older desktop may
  show only a general refusal.
- If an older desktop handed writing to a newer server, **Take over writing…** can bring it
  back. See
  [taking over writing](user-guide/automation-server.md#taking-over-writing-from-the-server).

## Choose the update method
<!-- help:upgrade.choose-the-update-method -->

Use the same installation method as before. Use one method at a time, because they share
the same library data.

- **Windows installer.** Download and run the new BeatNeat setup program.
- **Guided setup.** Run `beatneat-setup update` in the installation's `bin` folder. On
  Windows you can also start **BeatNeat setup** from the Start menu. See
  [updating with guided setup](user-guide.md#update-modify-repair-roll-back-and-uninstall)
  for the sources an update accepts.
- **Manual Python installation.** Install the new `beatneat` version in a clean environment.

After the update, open a new terminal and run `beatneat --version`. On Windows, if you use a
full path, run the installation's `beatneat.exe` with `--version`. Check that it reports the
version you installed.

## Your saved keys
<!-- help:upgrade.your-saved-keys -->

You don't have to enter your keys and tokens again. After 0.9.0, BeatNeat saves them under its
own name. It copies each earlier key when it first needs it. The earlier entry stays for the
version you came from. See
[where your keys are kept](user-guide/providers-and-accounts.md#where-your-keys-are-kept).

## Windows installer notes
<!-- help:upgrade.windows-installer-notes -->

- Setup needs Windows PowerShell, even for a first installation. If your organization
  blocks scripts, ask your administrator for help.
- If the program is damaged, run setup again to repair it.
- If the uninstall check cannot start, you can choose to remove only the program files
  installed by setup.

## A start from another app
<!-- help:upgrade.a-start-from-another-app -->

Windows may redirect files into a private folder when another app starts BeatNeat. If you
see a warning, open BeatNeat once from the Start menu. Check the library there before trying
the other app again.

## Going back
<!-- help:upgrade.going-back -->

An update can upgrade the library's database. An earlier version may then be unable to open
it. If you see this message, the easiest way to keep your changes is to open the version
you used last.

> This library was last used by a newer BeatNeat. Open it with that version, or go back
> with the backup from before the update.

**Going back** in the desktop message opens this section. The command line and the server
give the same advice. The server stops before it can open a browser page. For 15 minutes
after that attempt, the status icon and the command to open Review in a browser can also
explain why the server didn't start.

If BeatNeat was stopped during an update of the database, start it again. It goes on where it was.
In rare cases it stops and says:

> An earlier update of this library was interrupted. BeatNeat can't tell whether what it left is
> safe to replace, so it changed none of it. Go back with the backup from before the update.

If the Windows program made that backup, the message names the file.

Going back requires the verified database backup you made **before the update**.
Restoring it loses later changes to the library. Keep a separate backup of the current
library before restoring anything.

Close the desktop and stop the server. If you used guided setup, choose
[Roll back…](user-guide.md#update-modify-repair-roll-back-and-uninstall). It returns to the
previous version. When the update upgraded the database, it also restores the backup taken
before the update.

If a saved setting is newer than this version, or damaged, BeatNeat still starts. It names the
setting once and goes on like this:

- The other settings apply as before.
- That one setting uses its default. Settings that protect your files, backups, money or accounts use
  their most careful choice instead.
- Settings tells you where a careful choice is in use until you choose again. If you edit a
  list with entries BeatNeat couldn't read, it keeps the old list separately in the database.
  Only the list you see is in use. Other unreadable values stay saved until you change them.

The Windows desktop, including a start from source, offers a verified backup before an upgrade.
If that upgrade fails, look for the backup name in the startup message.
It shows the place: `inventory-before-upgrade-….sqlite3` beside your library. The earlier version can't
restore it from its own Settings, because it isn't made for the newer library. Put it back by hand:

1. Close the desktop, the status icon, the server and your AI apps.
2. **Uninstall BeatNeat** in Windows **Settings > Apps > Installed apps**. Your library and settings stay.
   The setup of an earlier version doesn't remove every file of the newer one. Without this step
   it could open a library it doesn't know, or change your backup.
3. Run the setup of the earlier version and don't start BeatNeat at its end.
4. In the folder of your library, rename `inventory.sqlite3` to `inventory-newer.sqlite3`. If
   `inventory.sqlite3-wal` or `inventory.sqlite3-shm` is there, rename it in the same way.
5. Copy the backup in the same folder and name the copy `inventory.sqlite3`.
6. Open BeatNeat and scan your library. If you use a start at sign-in, choose it again.

The update upgrades your library, and an earlier version isn't made for it. You need the database
backup from before the update. That backup doesn't know what the newer version wrote. First undo
in the newer version what you don't want to keep, such as a Rename. Files that the newer version
moved stay in their new place, so scan your library after you went back. A playlist that it made
stays in Plex.

Your keys work in the earlier version too, including a key you replaced since. It may ask again
for one you first saved in the newer version. If you change a key while you use the earlier
version, enter it again after you update.

## Missing from Installed apps
<!-- help:upgrade.missing-from-installed-apps -->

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
it. Keep your data, then run setup again.
