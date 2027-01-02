# BeatNeat auf Deutsch

BeatNeat hilft Ihnen, Ihre Musiksammlung zu ordnen. Bitte vergleichen Sie die deutschen Entwürfe mit dem englischen Original. Ist klar, was sich ändert, was erhalten bleibt und wann Sie den Vorgang rückgängig machen können? Nennen Sie in Ihrer Antwort die Satznummer und schlagen Sie eine bessere Formulierung vor.

Platzhalter wie `{count}` ersetzt BeatNeat später durch Werte. Die Zahlen vor den Varianten zeigen, welche Form bei welcher Anzahl erscheint.

Diese Liste hat 2 Teile. So finden Sie eine Satznummer:

| Teil | Seiten | Nummern |
| ---: | --- | --- |
| [Teil 1](de.md) | Start, Prüfen, Bibliothek, Duplikate, Aktivität | 1–186, 400–944, 1567–1575, 1579–1600, 1623–1626, 1682–1689, 1704, 1800–1813, 1853–2040, 2110–2118, 2122–2139, 2143–2233, 2239–2248, 3120, 3212–3213, 3264–3265, 3286, 3289–3292, 3385–3515, 3519–3528, 3532–3536, 3633–3718, 3819–3836, 3933–3949, 4140–4166, 4250–4274 |
| [Teil 2](de-2.md) | Werkzeuge, Analysen, Einstellungen, Einrichtung, Menüs, Dialoge und Hilfe | 190–397, 948–1566, 1576–1578, 1601–1622, 1627–1681, 1690–1702, 1705–1708, 1850–1852, 2100–2102, 2120–2121, 2140–2141, 2234–2238, 2249–3118, 3123–3210, 3240–3263, 3280–3285, 3287–3288, 3293–3384, 3516–3517, 3529–3531, 3537–3632, 3719–3818, 3837–3932, 3950–4105, 4167–4242 |

## 1. Warnungen und Bestätigungen (1194)

### Zuerst prüfen · mögliche Datenverluste (348)

#### Start

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 1 | Review normally asks first. With “Apply approved changes immediately (no confirmation window)” on, routine changes can be written without asking again. Activity offers one Undo for the batch while its backups are kept. | Unter „Prüfen“ werden Sie normalerweise um Bestätigung gebeten. Ist „Freigegebene Änderungen sofort anwenden (ohne Bestätigungsfenster)“ aktiviert, können einfache Änderungen ohne Rückfrage geschrieben werden. Unter „Aktivität“ können Sie den ganzen Stapel rückgängig machen, solange die Sicherungen erhalten bleiben. |
| 2 | Home has no record of a verified backup of the library database. A backup puts the database back as it was if the file is ever damaged or lost. | Auf der Startseite ist keine geprüfte Sicherung der Bibliotheksdatenbank verzeichnet. Bei Dateischäden oder Verlust lässt sich der gesicherte Stand wiederherstellen. |
| 3 | Ratings and plays not carried for {detail} | Bewertungen und Wiedergaben nicht übernommen für {detail} |
| 4 | Lidarr can retag shared files | Lidarr kann Tags gemeinsamer Dateien ändern |
| 5 | Check {label}'s settings: Lidarr can retag shared files | Einstellungen von {label} prüfen. Lidarr kann Tags gemeinsamer Dateien ändern |
| 6 | {label} saves managed fields in file tags | {label} speichert verwaltete Felder in Datei-Tags |
| 7 | No verified backup has been recorded here | Hier ist keine geprüfte Sicherung verzeichnet |
| 8 | Open the list of files whose audio can't be read, each with why and its readable copy; remove the ones you have another copy of (recoverable), or replace their audio from a backup. | Dateien mit unlesbaren Audiodaten, Grund und lesbarer Kopie anzeigen. Dateien mit einer weiteren Kopie können Sie wiederherstellbar entfernen oder die Audiodaten aus einer Sicherung ersetzen. |
| 9 | {label}: ratings and plays of removed copies not carried ({detail}) | {label}: Bewertungen und Wiedergaben entfernter Kopien nicht übernommen ({detail}) |
| 10 | Restore the exact files and paths from their verified backups. A confirmation follows. | Die genauen Dateien und Pfade aus ihren geprüften Sicherungen wiederherstellen. Es folgt eine Bestätigung. |
| 11 | Restore the folder as it was before this choice. A confirmation follows. | Den Ordner auf den Stand vor dieser Auswahl zurücksetzen. Es folgt eine Bestätigung. |
| 12 | {drives} free. Home asks below {warning}% (Cache volume: warn below); writes need room for their backups. | {drives}. Start warnt bei weniger als {warning} % freiem Speicherplatz (Warnschwelle für das Cache-Laufwerk). Beim Schreiben wird Platz für Sicherungen benötigt. |
| 13 | This build cannot leave files untouched | Diese Version kann Dateien nicht unverändert lassen |
| 14 | Files already written stay written. Check Activity for available Undo actions. | Gespeicherte Änderungen bleiben erhalten. Unter „Aktivität“ sehen Sie, welche Änderungen Sie rückgängig machen können. |

#### Prüfen

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 15 | Changes applied in {elapsed} s · Undo available | Änderungen in {elapsed} s angewendet · Rückgängig ist möglich |
| 16 | Undo keeps the old picture for {kept} of {count} cover writes. The other cover writes cannot be undone. | Bei {kept} von {count} Coveränderungen bleibt das bisherige Bild für „Rückgängig“ erhalten. Die übrigen Änderungen lassen sich nicht rückgängig machen. |
| 19 | Remove {fields} | Felder entfernen: {fields} |
| 20 | BeatNeat can't read its record of this Rename. So it can't undo the Rename or finish it. | BeatNeat kann den Eintrag zu dieser Umbenennung nicht lesen und sie daher weder rückgängig machen noch abschließen. |
| 21 | opens one confirmation listing every change before anything is written. Activity offers one Undo for the batch while its backups are kept (the default). | Vor dem Schreiben sehen Sie alle Änderungen zusammen und bestätigen sie einmal. Unter „Aktivität“ können Sie den ganzen Stapel rückgängig machen, solange die Sicherungen erhalten bleiben (Standardeinstellung). |
| 22 | Only the album frames change: the original-date frames follow the album date, and the compilation flag and a Various Artists album-artist sort are cleared | Nur die Albumfelder ändern sich. Die Felder für das Originaldatum übernehmen das Albumdatum. Die Kennzeichnung als Zusammenstellung und die Sortierung nach „Various Artists“ als Albuminterpret werden entfernt |
| 1579 | 1 · Skip the selected proposals that need a decision (S). {n} is approved: Skip leaves it in the next Apply; use Undo the decision (U) to take it out.<br>2 · Skip the selected proposals that need a decision (S). {n} are approved: Skip leaves them in the next Apply; use Undo the decision (U) to take them out. | 1 · Die ausgewählten offenen Vorschläge überspringen (S). {n} ist freigegeben und bleibt für das nächste Anwenden vorgemerkt. Mit „Entscheidung zurücknehmen“ (U) entfernen Sie ihn.<br>2 · Die ausgewählten offenen Vorschläge überspringen (S). {n} sind freigegeben und bleiben für das nächste Anwenden vorgemerkt. Mit „Entscheidung zurücknehmen“ (U) entfernen Sie sie. |
| 1801 | With your backup setting, these changes cannot be undone. Change it in Settings &gt; Backups and recovery. | Mit Ihrer Sicherungseinstellung können Sie diese Änderungen nicht rückgängig machen. Ändern Sie die Einstellung unter Einstellungen &gt; Sicherungen und Wiederherstellung. |
| 1813 | The previous disc title is cleared. No new title is confirmed. | Der bisherige CD-Titel wird entfernt. Ein neuer Titel ist nicht bestätigt. |
| 1955 | Undo is possible. The original is kept (about {size} on {drive}). | Rückgängig machen ist möglich. Das Original bleibt erhalten (ca. {size} auf {drive}). |
| 1957 | Saving originals and writing the letters… | Originale werden gesichert und Zeichen werden geschrieben… |
| 1958 | Only the checked fields will change. | Nur die markierten Felder ändern sich. |
| 1963 | Needs the repaired album title. | Erfordert den korrigierten Albumtitel. |
| 1965 | One Undo restores all originals (about {size} on {drive}). | Einmal Rückgängig stellt alle Originale wieder her (ca. {size} auf {drive}). |
| 1967 | {song} changed. Check the refreshed list and confirm again. | {song} hat sich geändert. Prüfen Sie die aktualisierte Liste und bestätigen Sie erneut. |
| 1977 | Older ID3v1 tags stay as they are. Some players may still show the garbled name. | Ältere ID3v1-Tags bleiben unverändert. Manche Player zeigen den Namen eventuell weiterhin mit Zeichenfehlern an. |
| 3501 | 1 · Puts {n} file back as it was before Apply, from its checked backup.<br>2 · Puts {n} files back as they were before Apply, each from its checked backup. | 1 · Stellt {n} Datei aus ihrer geprüften Sicherung so wieder her, wie sie vor dem Anwenden war.<br>2 · Stellt {n} Dateien so wieder her, wie sie vor dem Anwenden waren, jede aus ihrer geprüften Sicherung. |
| 3502 | Put back each file from its checked backup, the last one first. | Jede Datei aus ihrer geprüften Sicherung zurücklegen, die letzte zuerst. |
| 3503 | Stop if a file changed since, or another file is in its old place. Nothing is written over. | Anhalten, wenn sich eine Datei seitdem geändert hat oder an ihrem alten Platz eine andere Datei liegt. Nichts wird überschrieben. |
| 3519 | Undo this Review change | Änderung aus „Prüfen“ rückgängig machen |
| 3520 | goes to the recovery folder | kommt in den Wiederherstellungsordner |
| 3521 | as before, unless it changed since | wie vorher, außer sie wurde seitdem geändert |
| 3522 | Put back the covers this Apply replaced. | Die Cover zurücklegen, die bei diesem Anwenden ersetzt wurden. |
| 3523 | Other files, your settings and the earlier entries in Activity | Andere Dateien, Ihre Einstellungen und die früheren Einträge unter „Aktivität“ |
| 3524 | To write the changes again, approve and apply them again in Review. | Um die Änderungen erneut zu schreiben, geben Sie sie in „Prüfen“ noch einmal frei und wenden Sie sie an. |
| 3535 | Each file is backed up and verified first. BeatNeat then keeps the old tags, so Activity can undo the change. | Jede Datei wird zuerst gesichert und geprüft. BeatNeat behält danach die alten Tags, sodass die Änderung unter „Aktivität“ rückgängig gemacht werden kann. |
| 3536 | Keep the old tags for Undo, record the change in Activity, then release the temporary backups. | Die alten Tags zum Rückgängigmachen behalten, die Änderung unter „Aktivität“ festhalten und dann die vorübergehenden Sicherungen freigeben. |
| 4144 | This track | Dieser Titel |
| 4145 | Approve or Keep as is. Neither writes the file. | Freigeben oder Beibehalten. Beides lässt die Datei unverändert. |
| 4146 | Approved files: {n} ready to write | Freigegebene Dateien: {n} bereit zum Schreiben |
| 4147 | Check title | Titel prüfen |
| 4148 | Check song | Lied prüfen |
| 4149 | Check the title | Prüfe den Titel |
| 4150 | MusicBrainz changed this recording after BeatNeat matched your file. Is {title} right? | MusicBrainz hat diese Aufnahme nach dem Abgleich geändert. Stimmt {title}? |
| 4151 | Check the title before you approve. Nothing is written yet. | Prüfe den Titel vor der Freigabe. Noch wurde nichts geschrieben. |
| 4154 | kept, not {value} | beibehalten statt {value} |
| 4160 | This song only. | Nur dieses Lied. |
| 4161 | You keep this cover. | Du behältst dieses Cover. |
| 4162 | This cover will not be written with the tags. | Dieses Cover wird nicht mit den Tags geschrieben. |
| 4165 | 1 · You keep {n} tag as it is.<br>2 · You keep {n} tags as they are. | 1 · Du behältst {n} Tag bei.<br>2 · Du behältst {n} Tags bei. |
| 4260 | Use for this album | Für dieses Album verwenden |
| 4261 | Keep the covers as they are | Cover so behalten |
| 4262 | You decide for the whole album | Du entscheidest für das ganze Album |
| 4263 | Nothing is written yet. | Noch wird nichts geschrieben. |
| 4267 | Songs with a saved choice keep it. | Gespeicherte Entscheidungen bleiben bestehen. |

#### Bibliothek

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 23 | Move the selected albums' files to the BeatNeat recovery folder, after one confirmation. Nothing is deleted permanently. | Verschiebt die Dateien der ausgewählten Alben nach einmaliger Bestätigung in den Wiederherstellungsordner von BeatNeat. Nichts wird dauerhaft gelöscht. |
| 24 | Move the selected albums' files to the Windows Recycle Bin, or to the BeatNeat recovery folder for network files, after one confirmation. Nothing is deleted permanently. | Verschiebt die Dateien der ausgewählten Alben nach einmaliger Bestätigung in den Windows-Papierkorb, Netzwerkdateien in den Wiederherstellungsordner von BeatNeat. Nichts wird dauerhaft gelöscht. |
| 25 | Look for each selected file in the mirror folders (Settings &gt; Tags and names &gt; Genres &gt; Genre repair: mirror folders); when a copy is the same recording and decodes with fewer errors, the file gets that copy's audio and keeps its own tags and cover. Never automatic; Undo is in Activity. | Die ausgewählten Dateien in den Spiegelordnern suchen (Einstellungen &gt; Tags und Namen &gt; Genres &gt; Genrereparatur). Nur wenn dieselbe Aufnahme mit weniger Fehlern dekodiert wird, ihren Ton übernehmen. Tags und Cover bleiben erhalten. Nie automatisch. Rückgängig unter Aktivität. |
| 26 | Replace this file with a good copy (from the original CD, a purchase, a download of the audio itself or a backup), then scan and check it again. BeatNeat doesn't write to a damaged file automatically: Full Auto refuses it, and Approve All and approvals of several rows skip it. | Ersetzen Sie diese Datei durch eine gute Kopie (von der Original-CD, aus einem Kauf, einem Download der Audiodatei selbst oder einer Sicherung). Scannen und prüfen Sie sie dann erneut. In eine beschädigte Datei schreibt BeatNeat nicht automatisch: Die Vollautomatik lehnt sie ab, und „Alle freigeben“ und die Freigabe mehrerer Zeilen überspringen sie. |
| 27 | A forgotten padding block between the tags and the audio is joined to the tags (nothing re-encoded); anything else is encoded again with the same sample rate, bit depth and channels. The preview says how many samples, if any, the decoder already drops. Never automatic; Undo is in Activity. | Einen verwaisten Füllblock vor dem Ton den Tags zuordnen, ohne neu zu kodieren. In anderen Fällen mit gleicher Abtastrate, Bittiefe und Kanalzahl neu kodieren. Die Vorschau zeigt, wie viele Samples der Dekoder bereits auslässt. Nie automatisch. Rückgängig unter Aktivität. |
| 28 | Remove the incomplete last piece (at most 26 ms, which no player can play) of the selected MP3 files that need it. The rest of the sound and the tags stay exactly the same. You can undo it in Activity. | Bei den ausgewählten MP3-Dateien, die es brauchen, das unvollständige letzte Stück entfernen (höchstens 26 ms, die kein Player abspielen kann). Der übrige Ton und die Tags bleiben genau gleich. Unter „Aktivität“ können Sie es rückgängig machen. |
| 1901 | Use saved research to fill empty fields. Existing values stay as they are. | Leere Felder anhand der gespeicherten Recherche ergänzen. Vorhandene Werte bleiben erhalten. |
| 1906 | Fill empty fields | Leere Felder ergänzen |
| 1907 | Songs checked {checked} · To fill {changes} · Need research first {research} | Geprüfte Titel {checked} · Zu ergänzen {changes} · Recherche nötig {research} |
| 1914 | Songs changed {changes} · Left out while writing {skipped} | Geänderte Titel {changes} · Beim Schreiben ausgelassen {skipped} |
| 1915 | The table shows the first {n} songs in the preview. | Die Tabelle zeigt die ersten {n} Titel der Vorschau. |
| 1916 | Check each song again and leave out any that have changed since the preview. | Jeden Titel erneut prüfen und seit der Vorschau geänderte Titel auslassen. |
| 1978 | For each song it restores, Undo also clears any Review approvals you gave after Fill. | Für jeden wiederhergestellten Titel entfernt das Rückgängigmachen auch die Freigaben, die Sie nach dem Ergänzen in der Prüfung erteilt haben. |
| 2001 | Copy lyrics between a song and a file beside it | Liedtexte zwischen einem Titel und einer Datei im selben Ordner kopieren |
| 2004 | Use the lyrics in the song or choose its .lrc or .txt file. Later changes stay separate. | Verwenden Sie den Liedtext im Titel oder wählen Sie die zugehörige .lrc- oder .txt-Datei. Spätere Änderungen bleiben getrennt. |
| 2020 | Fill empty lyrics tag | Leeres Liedtextfeld ausfüllen |
| 2021 | Create a UTF-8 file beside this song. The song stays as it is. | Eine UTF-8-Datei im selben Ordner erstellen. Der Titel bleibt unverändert. |
| 2022 | Copy the words from this file into the song. The lyrics file stays as it is. | Den Text der ausgewählten Datei in den Titel kopieren. Die Liedtextdatei bleibt unverändert. |
| 2023 | BeatNeat verifies a backup before saving. Undo restores the original song. | BeatNeat prüft vor dem Speichern eine Sicherung. Rückgängig stellt den ursprünglichen Titel wieder her. |
| 2024 | BeatNeat verifies a backup before saving. Undo removes only the unchanged file it created. | BeatNeat prüft vor dem Speichern eine Sicherung. Rückgängig entfernt nur die unveränderte Datei, die BeatNeat erstellt hat. |
| 2025 | Later edits to one copy leave the other alone. | Spätere Änderungen an einer Kopie wirken sich nicht auf die andere aus. |
| 2029 | Remove the exported lyrics file | Exportierte Liedtextdatei entfernen |
| 2030 | Restore the original song | Ursprünglichen Titel wiederherstellen |
| 2031 | BeatNeat checks the file and its backup first. A file that changed stays in place. | BeatNeat prüft zuerst die Datei und ihre Sicherung. Eine geänderte Datei bleibt erhalten. |
| 2214 | Preview the saved pattern in every library folder. Selections and filters have no effect. | Das gespeicherte Muster in allen Bibliotheksordnern prüfen. Auswahl und Filter haben keinen Einfluss. |
| 2215 | Also keep a copy of every song | Auch eine Kopie jedes Titels behalten |
| 2216 | Undo can move an unchanged song back. Without a copy, it cannot recover a lost or damaged song. | Rückgängig kann einen unveränderten Titel zurückverschieben. Ohne Kopie kann ein verlorener oder beschädigter Titel nicht wiederhergestellt werden. |
| 2217 | BeatNeat keeps verified copies for Undo. Audio and tags stay the same. | BeatNeat behält geprüfte Kopien zum Rückgängigmachen. Ton und Tags bleiben gleich. |
| 2220 | Rename {songs} in {albums}? | {songs} in {albums} umbenennen? |
| 2224 | Undo this album | Umbenennen dieses Albums rückgängig machen |
| 2225 | Move this album back to its earlier paths. | Dieses Album an seine früheren Pfade zurückverschieben. |
| 2226 | This album moved without a copy. Undo requires the same unchanged files. | Dieses Album wurde ohne Kopie verschoben. Rückgängig erfordert dieselben unveränderten Dateien. |
| 2239 | Tags written: {tags} · Covers written: {covers} of {planned}. {reason} | Tags geschrieben: {tags} · Cover geschrieben: {covers} von {planned}. {reason} |
| 2240 | Pick the song whose album details are right. The ticked fields go to the other selected songs. A field that is empty on that song is skipped, never cleared. | Wählen Sie das Lied, dessen Albumangaben stimmen. Die angehakten Felder gehen an die anderen ausgewählten Lieder. Ein Feld, das bei diesem Lied leer ist, wird übersprungen, nie geleert. |
| 3504 | 1 · {n} file ({size}) moves out of its folder and leaves the Library. The list below shows where it goes.<br>2 · {n} files ({size}) move out of their folders and leave the Library. The list below shows where they go. | 1 · {n} Datei ({size}) wird aus ihrem Ordner verschoben und verlässt die Bibliothek. Die Liste unten zeigt, wohin sie kommt.<br>2 · {n} Dateien ({size}) werden aus ihren Ordnern verschoben und verlassen die Bibliothek. Die Liste unten zeigt, wohin sie kommen. |
| 3505 | 1 · Remove {n} file<br>2 · Remove {n} files | 1 · {n} Datei entfernen<br>2 · {n} Dateien entfernen |
| 3506 | Undo in Activity brings the files back from the recovery folder. | „Rückgängig“ unter „Aktivität“ holt die Dateien aus dem Wiederherstellungsordner zurück. |
| 3507 | Files in the Windows Recycle Bin can only be restored there. Undo does not bring them back. | Dateien im Windows-Papierkorb lassen sich nur dort wiederherstellen. „Rückgängig“ holt sie nicht zurück. |
| 3508 | Delete could not start. No file was moved. | Das Entfernen konnte nicht beginnen. Es wurde keine Datei verschoben. |
| 3509 | Delete was cancelled. The files stay where they are. | Das Entfernen wurde abgebrochen. Die Dateien bleiben, wo sie sind. |
| 3510 | Delete was cancelled · {moved} moved · {left} not moved | Entfernen abgebrochen · {moved} verschoben · {left} nicht verschoben |
| 3511 | Delete paused · {moved} moved · {left} left · Continue moves them | Entfernen angehalten · {moved} verschoben · {left} übrig · „Fortsetzen“ verschiebt sie |
| 3512 | Delete is still paused. No more files were moved. | Das Entfernen ist noch angehalten. Es wurden keine weiteren Dateien verschoben. |
| 3513 | Delete is still paused. The files left could not be checked. Continue checks them again. | Das Entfernen ist noch angehalten. Die übrigen Dateien konnten nicht geprüft werden. „Fortsetzen“ prüft sie erneut. |
| 3514 | Delete finished · {moved} moved · {failed} failed | Entfernen abgeschlossen · {moved} verschoben · {failed} fehlgeschlagen |
| 3515 | Stays in place. {reason} | Bleibt an ihrem Platz. {reason} |
| 3525 | A written change was undone. The file is as it was before. | Eine geschriebene Änderung wurde rückgängig gemacht. Die Datei ist wieder, wie sie vorher war. |
| 3712 | Remove the saved view {name}? | Gespeicherte Ansicht {name} entfernen? |
| 3819 | BeatNeat can't read the audio of these files. Remove the ones you have another readable copy of. Activity can restore the batch from the recovery folder. When a backup copy decodes better, replace the file's audio from it instead. | BeatNeat kann den Ton dieser Dateien nicht lesen. Entfernen Sie nur Dateien mit einer weiteren lesbaren Kopie. Unter Aktivität lässt sich die Gruppe aus dem Wiederherstellungsordner zurückholen. Ist eine Sicherung besser lesbar, ersetzen Sie stattdessen den Ton daraus. |
| 3820 | End the replacement after the current file (it asks first); the files done so far stay replaced, and Undo puts them back. It can't pause part-way. | Nach Rückfrage den Austausch nach dieser Datei beenden. Bereits ersetzte Dateien bleiben ersetzt. Rückgängig stellt sie wieder her. Keine Pause möglich. |
| 3821 | Take the selected files' audio from the backup copies that decode better, under their own tags (asks first). | Nach Rückfrage den Ton ausgewählter Dateien aus besser lesbaren Sicherungen übernehmen. Eigene Tags bleiben erhalten. |
| 3822 | Remove the selected files that have a readable copy (all of them when none is selected): recoverable, asks first. | Ausgewählte Dateien mit lesbarer Kopie entfernen (ohne Auswahl alle passenden). Mit Rückfrage und Wiederherstellung. |
| 3823 | No selected file has a readable copy to keep instead. | Keine ausgewählte Datei hat eine lesbare Ersatzkopie. |
| 3824 | Select files whose backup decodes better (Check backups finds them). | Dateien mit besser lesbarer Sicherung auswählen (Sicherungen prüfen). |
| 3825 | {words} · the removal stays paused with {left} left | {words} · Entfernung pausiert, noch {left} |
| 3826 |  · paused with {files} left; Continue checks them again and asks you to confirm them |  · pausiert, noch {files}. Fortsetzen prüft erneut und fragt nach Bestätigung |
| 3827 | Nothing can be removed:  | Nichts entfernbar:  |
| 3828 | Removal cancelled. No files changed. | Entfernung abgebrochen. Keine Datei geändert. |
| 3829 | Removal cancelled · nothing changed | Entfernung abgebrochen · Nichts geändert |
| 3933 | Check each file and its readable copy are exactly as they were in the preview. | Prüfen, ob jede Datei und ihre lesbare Kopie noch genau der Vorschau entsprechen. |
| 3934 | Give each file's Plex rating, plays, collections and labels to its readable copy, and record it. | Bewertung, Wiedergaben, Sammlungen und Labels aus Plex auf die lesbare Kopie jeder Datei übertragen und dies festhalten. |
| 3935 | Move each file to the Recycle Bin or the recovery folder (never deleted) and point its Plex playlist entries at its copy. | Jede Datei in den Papierkorb oder den Wiederherstellungsordner verschieben (nie löschen) und ihre Plex-Wiedergabelisten auf die Kopie umstellen. |
| 3936 | Ask Plex to rescan the folders and check it no longer lists the removed files. | Plex bitten, die Ordner erneut zu durchsuchen, und prüfen, ob die entfernten Dateien nicht mehr aufgeführt sind. |
| 3937 | Undo in Activity brings the files back from the recovery folder and takes back what moved in Plex. Restore files in the Recycle Bin in Windows. | Rückgängig unter Aktivität holt die Dateien aus dem Wiederherstellungsordner zurück und nimmt die Änderungen in Plex zurück. Dateien im Papierkorb stellen Sie in Windows wieder her. |
| 3938 | 1 · Each file's Plex playlist entries go to its readable copy, and {count} file gives its Plex rating, plays, collections and labels to its copy.<br>2 · Each file's Plex playlist entries go to its readable copy, and {count} files give their Plex ratings, plays, collections and labels to their copies. | 1 · Die Einträge jeder Datei in Plex-Wiedergabelisten gehen an ihre lesbare Kopie. Bei {count} Datei erhält die Kopie auch Bewertung, Wiedergaben, Sammlungen und Labels aus Plex.<br>2 · Die Einträge jeder Datei in Plex-Wiedergabelisten gehen an ihre lesbare Kopie. Bei {count} Dateien erhalten die Kopien auch Bewertungen, Wiedergaben, Sammlungen und Labels aus Plex. |
| 3939 | Each file's Plex playlist entries go to its readable copy. | Die Einträge jeder Datei in Plex-Wiedergabelisten gehen an ihre lesbare Kopie. |
| 3940 | This moves {destinations}.  | Verschoben werden {destinations}.  |
| 3941 | Their readable copies keep their place in Plex playlists. Restore in Activity brings them back. | Die lesbaren Kopien behalten ihren Platz in Plex-Wiedergabelisten. Wiederherstellen unter Aktivität holt die Dateien zurück. |

#### Duplikate

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 29 | Some companion files could not enter recovery. Check their paths above. | Einige Begleitdateien konnten nicht gesichert werden. Prüfen Sie die Pfade oben. |
| 30 | 1 · {n} copy was not removed (status {status}); they stay where they were.<br>2 · {n} copies were not removed (status {status}); they stay where they were. | 1 · {n} Kopie wurde nicht entfernt und bleibt an ihrem Ort (Status {status}).<br>2 · {n} Kopien wurden nicht entfernt und bleiben an ihrem Ort (Status {status}). |
| 31 | These copies cannot be removed now: {reasons} | Diese Kopien lassen sich derzeit nicht entfernen: {reasons} |
| 32 | Recovery settings changed. Choose Remove again. | Wiederherstellungseinstellungen geändert. Wählen Sie erneut „Entfernen“. |
| 33 | A copy changed during the byte check. Compare again before retrying. | Eine Kopie hat sich während der Byteprüfung geändert. Vergleichen Sie sie vor einem neuen Versuch erneut. |
| 34 | The removal stopped: {detail} | Entfernen gestoppt: {detail} |
| 35 | These copies are kept or removed with their whole albums, so another copy cannot be chosen here. | Diese Kopien bleiben oder gehen zusammen mit ihren Alben. Daher können Sie hier keine andere Kopie wählen. |
| 36 | Preview removal for this group on different albums. A separate confirmation applies. | Vorschau für die Entfernung dieser Gruppe auf verschiedenen Alben. Hierfür ist eine gesonderte Bestätigung erforderlich. |
| 37 | Review where the copies marked Remove will go and what the kept copy will receive before confirming the removal. | Prüfen Sie vor der Bestätigung, wohin die zu entfernenden Kopien verschoben werden und was die verbleibende Kopie übernimmt. |
| 38 | Back up and verify the listed companion files before moving them. | Aufgeführte Begleitdateien vor dem Verschieben sichern und prüfen. |
| 39 | Move the listed audio files to the {trash}. | Aufgeführte Audiodateien in den {trash} verschieben. |
| 40 | Apply the listed Plex changes and record each transfer. | Aufgeführte Plex-Änderungen anwenden und jede Übertragung protokollieren. |
| 41 | Copy the listed audio files to the recovery folder and verify them before removal. | Aufgeführte Audiodateien vor dem Entfernen in den Wiederherstellungsordner kopieren und prüfen. |
| 42 | {size} could be freed. The removal moves {destinations}. Nothing is deleted permanently. | {size} könnten frei werden. Beim Entfernen wird Folgendes verschoben: {destinations}. Nichts wird endgültig gelöscht. |
| 43 | Undo takes back the carries where backups are available. | „Rückgängig“ macht Übertragungen rückgängig, für die Sicherungen vorliegen. |
| 44 | Undo restores files from the recovery folder and takes back the carries where backups are available. | „Rückgängig“ stellt Dateien aus dem Wiederherstellungsordner wieder her und macht Übertragungen rückgängig, für die Sicherungen vorliegen. |
| 45 | Restore audio copies moved to the {trash} from there. | Stellen Sie in den {trash} verschobene Audiokopien direkt dort wieder her. |
| 46 | Write the removed copies' reviewed tags and rating frames to the kept copy, backed up and verified first (only when there are any). | Falls vorhanden, geprüfte Tags und Bewertungsframes der entfernten Kopien in die behaltene Kopie schreiben. Zuvor eine Sicherung erstellen und prüfen. |
| 47 | From your backup in {path}, with its older tags; tags researched after restore. It is not byte-identical to the removed copy. | Aus Ihrer Sicherung in {path} mit älteren Tags. Diese werden nach der Wiederherstellung neu recherchiert. Die Kopie ist nicht bytegleich mit der entfernten Kopie. |
| 48 | End after the current swap and forget the swaps not started; it asks first. The swaps carried out stay carried out, and Activity shows how to bring their copies back. | Nach Rückfrage den aktuellen Austausch abschließen und ausstehende Vorgänge verwerfen. Ausgeführte Änderungen bleiben bestehen. Unter „Aktivität“ erfahren Sie, wie Sie die Kopien zurückholen. |
| 49 | No two copies have the same bytes (their tags or audio data differ). | Keine zwei Kopien sind bytegleich. Tags oder Audiodaten unterscheiden sich. |
| 50 | {largest} of {copies} copies are byte-identical; the others differ in their bytes. | {largest} von {copies} Kopien sind bytegleich. Die übrigen unterscheiden sich. |
| 51 | Removing one group's copies is one confirmed step: it can't pause or be cancelled part-way, and Restore brings them back. | Das Entfernen der Kopien einer Gruppe ist ein bestätigter Schritt, der weder pausiert noch abgebrochen werden kann. „Wiederherstellen“ bringt sie zurück. |
| 52 | Removing one group's copies is one confirmed step (each copy to the Recycle Bin or recovery, recorded): it can't hold part-way. | Das Entfernen der Kopien einer Gruppe ist ein bestätigter Schritt und kann nicht pausiert werden. Jede Verschiebung in den Papierkorb oder zur Wiederherstellung wird protokolliert. |
| 53 | Check the affected playlists and restore the entries this repair changed. | Betroffene Wiedergabelisten prüfen und die durch diese Reparatur geänderten Einträge wiederherstellen. |
| 54 | Past duplicate removals compared again with today's ranking and proof. Each row is a swap that would bring a better copy or another recording back from the recovery folder, from a backup copy proven to be the removed file, or from your backup's original with its older tags (researched after restore). Review swaps before carrying them out. The swap repairs a copy with a repairable finding. Activity shows how to restore the copies a swap removed. | Frühere Entfernungen wurden mit der heutigen Rangfolge und den aktuellen Nachweisen neu geprüft. Jede Zeile schlägt vor, eine bessere Kopie oder eine andere Aufnahme zurückzuholen. Sie stammt aus dem Wiederherstellungsordner, aus einer nachweislich identischen Sicherung oder aus dem Original Ihrer Sicherung mit älteren Tags. Diese werden danach neu recherchiert. Prüfen Sie jeden Austausch vor der Ausführung. Behebbare Fehler werden dabei repariert. Unter „Aktivität“ erfahren Sie, wie Sie die entfernten Kopien zurückholen. |
| 55 | When the copy you keep is not in a playlist yet, it takes the place of the removed one. When it is there already, only the entry of the removed copy goes. No song is in a playlist twice after that. Smart playlists and music files are not changed. Undo takes the added entries out and puts the old ones back, as long as Plex still has them. | Ist die Kopie, die Sie behalten, noch nicht in einer Wiedergabeliste, nimmt sie den Platz der entfernten ein. Ist sie schon darin, verschwindet nur der Eintrag der entfernten Kopie. Danach ist kein Titel doppelt in einer Wiedergabeliste. Intelligente Wiedergabelisten und Musikdateien werden nicht geändert. „Rückgängig“ nimmt die hinzugefügten Einträge heraus und setzt die alten wieder ein, solange Plex sie noch hat. |
| 56 | Point the entry at the retained copy, or remove it where the playlist holds that copy already. | Eintrag auf die behaltene Kopie umstellen oder entfernen, wenn die Kopie bereits in der Liste steht. |
| 57 | The app could not verify where to move the copies. | Das Ziel für die Kopien konnte nicht geprüft werden. |
| 58 | The app could not check space in the recovery folder. | Der freie Platz im Wiederherstellungsordner konnte nicht geprüft werden. |
| 60 | The whole albums only partly overlap (not every track of one has a proven copy in the other); both are kept whole and nothing is removed from them. | Die vollständigen Alben überschneiden sich nur teilweise. Manche Titel haben im anderen Album keine nachgewiesene Kopie. Beide Alben bleiben vollständig erhalten. |
| 61 | Another track of this whole album cannot be removed; an album is removed whole or not at all, so every copy in it is kept. | Ein anderer Titel des Albums kann nicht entfernt werden. Da Alben nur vollständig entfernt werden, bleiben alle Kopien erhalten. |
| 62 | The selection names only some files of whole albums the rule decides together; name every file of both albums so the losing album is removed whole, never in part. | Die Auswahl enthält nur einen Teil der beiden Alben, über die gemeinsam entschieden wird. Wählen Sie alle Dateien beider Alben aus, damit das unterlegene Album vollständig entfernt wird. |
| 63 | The kept copy's metadata carry was not written; nothing was removed. | Die Metadaten konnten nicht in die zu behaltende Kopie geschrieben werden. Nichts wurde entfernt. |
| 64 | The removed copy's reviewed title names another version than the kept copy's tags; its metadata is not carried and the group is not removed. | Der geprüfte Titel der zu entfernenden Kopie nennt eine andere Version als die Tags der zu behaltenden Kopie. Die Metadaten werden nicht übertragen und die Gruppe bleibt erhalten. |
| 65 | The copy the rule keeps is a damaged source; nothing is removed. | Die nach der Regel zu behaltende Kopie ist beschädigt. Nichts wird entfernt. |
| 66 | A removed copy is in a static Plex playlist but the kept copy is outside the Plex folder mapping, so its entries could not follow it. | Eine zu entfernende Kopie steht in einer statischen Plex-Wiedergabeliste. Die zu behaltende Kopie liegt außerhalb der Plex-Ordnerzuordnung und kann die Einträge nicht übernehmen. |
| 67 | The copy the rule keeps could not be read just now (its storage did not answer); compare again when it answers. Nothing is removed. | Der Speicherort der nach der Regel zu behaltenden Kopie reagiert nicht. Vergleichen Sie erneut, wenn er wieder erreichbar ist. Nichts wird entfernt. |
| 68 | A removed copy is in a static Plex playlist and playlist carry is off in Settings; its entries would be lost. | Eine zu entfernende Kopie steht in einer statischen Plex-Wiedergabeliste. Die Übertragung von Wiedergabelisten ist deaktiviert. Ihre Einträge gingen verloren. |
| 69 | The Plex playlists could not be read, so the removed copies' playlist entries cannot be recorded; try again when Plex answers. | Die Plex-Wiedergabelisten konnten nicht gelesen werden. Die Einträge der zu entfernenden Kopien lassen sich daher nicht erfassen. Versuchen Sie es erneut, wenn Plex antwortet. |
| 70 | A copy to remove is the same file as the kept copy (another name for it: a link, a hard link, a folder junction, or a mapped drive and its network name); removing it would remove the kept copy, so nothing in the group is removed. | Die zu entfernende und die zu behaltende Kopie sind dieselbe Datei unter verschiedenen Namen, etwa über einen Link, einen Hardlink, eine Ordnerverknüpfung oder ein Netzlaufwerk. Um die gewählte Kopie zu schützen, wird nichts aus der Gruppe entfernt. |
| 71 | The removed copies' user data was not carried to the retained copy; nothing was removed (what was applied was undone). | Die Benutzerdaten der zu entfernenden Kopien wurden nicht übertragen. Bereits angewendete Änderungen wurden rückgängig gemacht. Nichts wurde entfernt. |
| 72 | A copy's rating and play-count frames could not be read, so they could not be carried. | Die Frames für Bewertung und Wiedergabezahl einer Kopie konnten weder gelesen noch übertragen werden. |
| 73 | A removed copy has a Plex rating, plays or tags, but the retained copy that would receive them is not in Plex; synchronize it and preview again. | Eine zu entfernende Kopie hat eine Plex-Bewertung, Wiedergaben oder Tags. Die zu behaltende Kopie ist nicht in Plex. Synchronisieren Sie sie und öffnen Sie die Vorschau erneut. |
| 74 | Plex did not answer, so the removed copies' ratings, plays and tags could not be recorded. Try again when Plex answers, or choose Carry what can be carried in Duplicate copies: user data to allow such removals and report what could not be carried. | Plex hat nicht geantwortet. Bewertungen, Wiedergaben und Tags der zu entfernenden Kopien konnten nicht erfasst werden. Versuchen Sie es erneut, wenn Plex antwortet. Alternativ können Sie unter „Doppelte Kopien: Benutzerdaten“ mit „Übertragen, was möglich ist“ das Entfernen erlauben und fehlende Übertragungen melden lassen. |
| 75 | The retained copy cannot be written with the removed copy's rating and play-count frames (see refusal&#95;detail). | Die Frames für Bewertung und Wiedergabezahl der zu entfernenden Kopie können nicht in die zu behaltende Kopie geschrieben werden (siehe refusal&#95;detail). |
| 76 | Copy it back to its folder (never over a file that is there now) and verify it. | In den ursprünglichen Ordner zurückkopieren, ohne vorhandene Dateien zu überschreiben, und prüfen. |
| 77 | Some copies could not be restored. Check Activity for details. | Einige Kopien konnten nicht wiederhergestellt werden. Einzelheiten finden Sie unter „Aktivität“. |
| 78 | 1 · {n} copy is in the {trash}. Restore those from there.<br>2 · {n} copies are in the {trash}. Restore those from there. | 1 · {n} Kopie liegt im {trash}. Stellen Sie sie dort wieder her.<br>2 · {n} Kopien liegen im {trash}. Stellen Sie sie dort wieder her. |
| 79 | Restore verified copies from the recovery folder and reverse any changes to the kept copy where possible. Restore copies in the {trash} from there. | Geprüfte Kopien aus dem Wiederherstellungsordner wiederherstellen und Änderungen an der behaltenen Kopie nach Möglichkeit rückgängig machen. Stellen Sie Kopien im {trash} direkt dort wieder her. |
| 80 | Undo any supported transfers of ratings, plays, tags and rating frames. | Übertragungen von Bewertungen, Wiedergaben, Tags und Bewertungsframes rückgängig machen, soweit unterstützt. |
| 81 | 1 · {n} copy comes back, {backups} of them copied from backup copies (the backup copies don't change)<br>2 · {n} copies come back, {backups} of them copied from backup copies (the backup copies don't change) | 1 · {n} Kopie kommt zurück, davon {backups} aus Sicherungskopien (diese bleiben unverändert)<br>2 · {n} Kopien kommen zurück, davon {backups} aus Sicherungskopien (diese bleiben unverändert) |
| 82 | Fingerprint the restored copies, then remove the copies they replace through the normal duplicate removal checks for proof, whole albums, carries and Plex. | Fingerabdrücke der wiederhergestellten Kopien erstellen. Die ersetzten Kopien nach den üblichen Prüfungen für Nachweise, vollständige Alben, Übertragungen und Plex entfernen. |
| 83 | Repair a restored copy's repairable finding (the existing repairs). | Behebbare Fehler einer wiederhergestellten Kopie mit den vorhandenen Reparaturfunktionen beheben. |
| 84 | Playlist entries, Plex user data and reviewed tags follow the kept copy. | Wiedergabelisteneinträge, Plex-Benutzerdaten und geprüfte Tags werden der behaltenen Kopie zugeordnet. |
| 85 | 1 · {n} copy leaves the Library<br>2 · {n} copies leave the Library | 1 · {n} Kopie verlässt die Bibliothek<br>2 · {n} Kopien verlassen die Bibliothek |
| 86 | 1 · {n} copy moves to the recovery folder<br>2 · {n} copies move to the recovery folder | 1 · {n} Kopie wird in den Wiederherstellungsordner verschoben<br>2 · {n} Kopien werden in den Wiederherstellungsordner verschoben |
| 87 | 1 · {n} copy is your backup's original, not byte-identical to the removed copy: restored with its older tags, no tag is written or carried onto it, and its tags are researched after restore.<br>2 · {n} copies are your backup's original, not byte-identical to the removed copy: restored with its older tags, no tag is written or carried onto it, and its tags are researched after restore. | 1 · {n} Kopie ist das Original aus Ihrer Sicherung und nicht bytegleich mit der entfernten Kopie. Sie kommt mit ihren älteren Tags zurück. Es werden keine Tags geschrieben oder übertragen. Die Tags werden danach neu recherchiert.<br>2 · {n} Kopien sind Originale aus Ihrer Sicherung und nicht bytegleich mit den entfernten Kopien. Sie kommen mit ihren älteren Tags zurück. Es werden keine Tags geschrieben oder übertragen. Die Tags werden danach neu recherchiert. |
| 88 | 1 · {n} restored copy is repaired<br>2 · {n} restored copies are repaired | 1 · {n} wiederhergestellte Kopie wird repariert<br>2 · {n} wiederhergestellte Kopien werden repariert |
| 89 | 1 · {n} copy comes back from the recovery folder<br>2 · {n} copies come back from the recovery folder | 1 · {n} Kopie wird aus dem Wiederherstellungsordner zurückgeholt<br>2 · {n} Kopien werden aus dem Wiederherstellungsordner zurückgeholt |
| 90 | The copies the swap restored from the recovery folder stay in the Library; Undo moves the copies it copied from backup copies to the recovery folder. | Aus dem Wiederherstellungsordner zurückgeholte Kopien bleiben in der Bibliothek. „Rückgängig“ verschiebt die aus Sicherungskopien erstellten Kopien in den Wiederherstellungsordner. |
| 91 | Restore each better copy from the recovery folder, or copy it from your backup, and check that it is the same file. | Jede bessere Kopie aus dem Wiederherstellungsordner zurückholen oder aus Ihrer Sicherung kopieren und prüfen, dass es dieselbe Datei ist. |
| 92 | Choose the recovery folder for local removals before confirming a swap. | Wählen Sie vor der Bestätigung den Wiederherstellungsordner als Ziel für lokale Entfernungen. |
| 1567 | No retention-expired backups · retention preserves current Undo evidence · Clear All can retire {count} terminal directories ({files} files · {size}); {protected} recovery/unknown directories remain protected{totals}{note} | Keine Sicherungen mit abgelaufener Frist · Die Nachweise zum Rückgängigmachen bleiben erhalten. „Alle Sicherungen entfernen“ kann {count} Ordner abgeschlossener Vorgänge entfernen ({files} Dateien · {size}). Geschützte Wiederherstellungsordner oder unbekannte Ordner: {protected}{totals}{note} |
| 1568 | Clear all backups paused · {scope} · {left} transactions left; Continue checks them again and asks you to confirm them | Alle Sicherungen entfernen pausiert · {scope} · {left} Vorgänge übrig. Mit „Fortsetzen“ prüft BeatNeat sie erneut und bittet um Bestätigung. |
| 1569 | Clear all backups paused while previewing · {scope}; Continue checks the folders left | Alle Sicherungen entfernen: Vorschau pausiert · {scope}. Mit „Fortsetzen“ prüft BeatNeat die übrigen Ordner. |
| 1570 | No retention-expired backups · current Undo and recovery evidence remains protected | Keine Sicherungen mit abgelaufener Frist · Die für Rückgängigmachen und Wiederherstellung benötigten Nachweise bleiben geschützt. |
| 1571 | Also the Undo backups of older changes | Auch die zum Rückgängigmachen älterer Änderungen benötigten Sicherungen |
| 1572 | Every finished change older than the chosen age loses its backup: those changes can no longer be undone. | Für jede abgeschlossene Änderung, die älter ist als der gewählte Zeitraum, entfällt die Sicherung. Sie können diese Änderungen dann nicht mehr rückgängig machen. |
| 1573 | Only backups Undo no longer needs · Recommended | Nur Sicherungen, die zum Rückgängigmachen nicht mehr benötigt werden · Empfohlen |
| 1574 | Changes that failed, were rolled back or were already undone. Every change you can still undo keeps its backup. | Fehlgeschlagene, zurückgerollte oder bereits rückgängig gemachte Änderungen. Für jede Änderung, die Sie noch rückgängig machen können, bleibt die Sicherung erhalten. |
| 1575 | 3. Restart BeatNeat with no other BeatNeat process running: the start writes and checks the copy and swaps it in; the current file is kept beside it. | 3. BeatNeat neu starten: Beenden Sie zuerst alle anderen BeatNeat-Prozesse. Beim Start schreibt BeatNeat die Kopie, prüft sie und setzt sie ein. Die aktuelle Datei bleibt daneben erhalten. |
| 3120 | The copy the rule keeps wins only by its higher bit depth or sample rate, and nothing measured shows that the extra detail is real. Choose Analyse the audio, or choose the copy to keep. | Die nach der Regel zu behaltende Kopie liegt nur wegen ihrer höheren Bittiefe oder Abtastrate vorn, und keine Messung zeigt, dass die zusätzlichen Details echt sind. Wählen Sie „Audio analysieren“ oder bestimmen Sie, welche Kopie behalten wird. |
| 3212 | The rule would keep a lossy copy and remove a lossless one. Nothing is removed until you choose the copy to keep. | Nach der Regel würde eine verlustbehaftete Kopie behalten und eine verlustfreie entfernt. Nichts wird entfernt, bis Sie die zu behaltende Kopie auswählen. |
| 3213 | Nothing shows for certain which copy is better: the one the rule keeps may come from a file of lower quality, such as an MP3, or the recording itself has no higher frequencies. Nothing is removed until you choose the copy to keep. | Es ist nicht sicher erkennbar, welche Kopie besser ist: Die nach der Regel zu behaltende Kopie stammt möglicherweise aus einer Datei mit geringerer Qualität, etwa einer MP3-Datei, oder die Aufnahme selbst enthält keine höheren Frequenzen. Nichts wird entfernt, bis Sie die zu behaltende Kopie auswählen. |
| 3289 | The copy that would stay has more damage. Choose which copy to keep before removing any. | Die Kopie, die bleiben würde, hat mehr Schäden. Wählen Sie vor dem Entfernen aus, welche Kopie bleiben soll. |
| 3290 | The sound of one or more copies has not been measured. Choose Analyse the audio before removing any copies. | Der Ton einer oder mehrerer Kopien wurde noch nicht gemessen. Wählen Sie „Audio analysieren“, bevor Sie Kopien entfernen. |
| 3291 | BeatNeat repairs a small fault in this file when it removes the others. The sound stays the same. | BeatNeat behebt einen kleinen Fehler in dieser Datei, wenn es die anderen entfernt. Der Ton bleibt gleich. |
| 3292 | You cleared “Remove this copy”, so it stays. | Sie haben „Diese Kopie entfernen“ abgewählt, deshalb bleibt sie. |
| 3528 | Moves files where you can get them back | Verschiebt Dateien so, dass Sie sie zurückholen können |

#### Aktivität

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 115 | Undo the tag change first, then the repair Apply ran before it, each through its own Undo, so the file is exactly as it was before Apply. The row's own Undo undoes the tag change alone and keeps the repair. A confirmation follows. | Zuerst die Tag-Änderung und dann die vorher beim Anwenden ausgeführte Reparatur einzeln rückgängig machen. So wird die Datei exakt auf den Stand vor dem Anwenden zurückgesetzt. „Rückgängig machen“ in der Zeile selbst betrifft nur die Tags und behält die Reparatur bei. Danach folgt eine Bestätigung. |
| 116 | Put this song's original back from the backup folder. The other songs stay trimmed. A confirmation follows. | Original dieses Titels aus dem Sicherungsordner wiederherstellen. Die übrigen Titel bleiben gekürzt. Danach folgt eine Bestätigung. |
| 117 | Put back every file this Bulk Apply wrote and kept, newest first, each from its verified backup. A file changed since, or without a backup, is left as it is and listed. A confirmation follows. | Alle mit „Stapel anwenden“ geschriebenen und beibehaltenen Dateien aus ihren geprüften Sicherungen wiederherstellen, die neueste zuerst. Dateien ohne Sicherung oder mit späteren Änderungen bleiben unverändert und werden aufgelistet. Danach folgt eine Bestätigung. |
| 118 | Undo the repairs too? | Auch die Reparaturen rückgängig machen? |
| 119 | 1 · Put back the {n} file Review wrote, newest first, each from its verified backup and at its old place.<br>2 · Put back the {n} files Review wrote, newest first, each from its verified backup and at its old place. | 1 · Die {n} unter „Prüfen“ geschriebene Datei aus ihrer geprüften Sicherung am ursprünglichen Ort wiederherstellen.<br>2 · Die {n} unter „Prüfen“ geschriebenen Dateien aus ihren geprüften Sicherungen am ursprünglichen Ort wiederherstellen, die neueste zuerst. |
| 120 | 1 · Put back the {n} file Review wrote, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before its tags.<br>2 · Put back the {n} files Review wrote, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before their tags. | 1 · Die {n} unter „Prüfen“ geschriebene Datei aus ihrer geprüften Sicherung am ursprünglichen Ort wiederherstellen. Die vor dem Schreiben der Tags ausgeführten Reparaturen rückgängig machen.<br>2 · Die {n} unter „Prüfen“ geschriebenen Dateien aus ihren geprüften Sicherungen am ursprünglichen Ort wiederherstellen, die neueste zuerst. Die vor dem Schreiben der Tags ausgeführten Reparaturen rückgängig machen. |
| 121 | Leave a file that changed since, or has no backup, as it is, and list it. | Später geänderte Dateien und Dateien ohne Sicherung unverändert lassen und auflisten. |
| 122 | Restore it from its verified backup through its own Undo, newest first, then undo its repairs, newest first. | Jede Datei einzeln aus ihrer geprüften Sicherung wiederherstellen, die neueste zuerst. Danach die Reparaturen rückgängig machen, ebenfalls die neueste zuerst. |
| 123 | 1 · Put back the {n} file this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place.<br>2 · Put back the {n} files this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place. | 1 · Die {n} mit „Stapel anwenden“ geschriebene und beibehaltene Datei aus ihrer geprüften Sicherung am ursprünglichen Ort wiederherstellen.<br>2 · Die {n} mit „Stapel anwenden“ geschriebenen und beibehaltenen Dateien aus ihren geprüften Sicherungen am ursprünglichen Ort wiederherstellen, die neueste zuerst. |
| 124 | 1 · Put back the {n} file this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before its tags.<br>2 · Put back the {n} files this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before their tags. | 1 · Die {n} mit „Stapel anwenden“ geschriebene und beibehaltene Datei aus ihrer geprüften Sicherung am ursprünglichen Ort wiederherstellen. Die vor dem Schreiben der Tags ausgeführten Reparaturen rückgängig machen.<br>2 · Die {n} mit „Stapel anwenden“ geschriebenen und beibehaltenen Dateien aus ihren geprüften Sicherungen am ursprünglichen Ort wiederherstellen, die neueste zuerst. Die vor dem Schreiben der Tags ausgeführten Reparaturen rückgängig machen. |
| 125 | Save any displaced file in recovery. Restore the previous file or its absence. | Eine gegebenenfalls verdrängte Datei im Wiederherstellungsordner sichern. Die vorherige Datei oder den Zustand ohne sie wiederherstellen. |
| 126 | Restore the folder as it was just before you settled this change. | Den Ordner auf den Stand direkt vor Ihrer Entscheidung zurücksetzen. |
| 127 | Undo this choice? | Diese Auswahl rückgängig machen? |
| 128 | End after the current file and forget the files left; it asks first. The files put back so far stay put back, and the files left keep their changes, each with its own Undo. | Nach Bestätigung die aktuelle Datei abschließen und die übrigen aus der Warteliste entfernen. Wiederhergestellte Dateien bleiben so. Die übrigen behalten ihre Änderungen, die sich einzeln rückgängig machen lassen. |
| 129 | {reason} Files already written stay written. Check Activity for available Undo actions. | {reason} Gespeicherte Änderungen bleiben erhalten. Unter „Aktivität“ sehen Sie, welche Änderungen Sie rückgängig machen können. |
| 130 | Check each file is still the one its Apply left; a changed or missing file is left as it is and its cover stays saved. | Prüfen, ob jede Datei noch dem Stand nach dem Anwenden entspricht. Geänderte oder fehlende Dateien werden übersprungen. Ihre Cover bleiben gespeichert. |
| 131 | 1 · Embed the cover chosen in Review in {n} file whose approved tags were already applied.<br>2 · Embed the cover chosen in Review in {n} files whose approved tags were already applied. | 1 · Das unter „Prüfen“ gewählte Cover in {n} Datei einbetten, deren freigegebene Tags bereits angewendet wurden.<br>2 · Das unter „Prüfen“ gewählte Cover in {n} Dateien einbetten, deren freigegebene Tags bereits angewendet wurden. |
| 132 | The old picture is not kept. These cover writes cannot be undone. | Das bisherige Bild wird nicht aufbewahrt. Diese Coveränderungen lassen sich nicht rückgängig machen. |
| 133 | Could not confirm which covers were written. Check Activity. | Welche Cover geschrieben wurden, ließ sich nicht bestätigen. Sehen Sie unter „Aktivität“ nach. |
| 134 | Confirm the listed files to embed each waiting cover. BeatNeat backs up and verifies each file. Undo needs the backup, which BeatNeat keeps by default. | Bestätigen Sie die aufgeführten Dateien, um die ausstehenden Cover einzubetten. BeatNeat sichert und prüft jede Datei. Zum Rückgängigmachen brauchen Sie die Sicherung. BeatNeat behält sie standardmäßig. |
| 135 | The changed file goes to the recovery folder and the original is in its place again with its tags, as before the conversion. Activity keeps both the change and its Undo. | Die geänderte Datei kommt in den Wiederherstellungsordner. Das Original ist mit seinen Tags wieder an seinem Platz, wie vor der Konvertierung. „Aktivität“ behält die Änderung und ihre Rücknahme. |
| 136 | The changed file goes to the recovery folder and the original is in its place again with its tags, as before the leveling. Activity keeps both the change and its Undo. | Die geänderte Datei kommt in den Wiederherstellungsordner. Das Original ist mit seinen Tags wieder an seinem Platz, wie vor der Lautstärkeanpassung. „Aktivität“ behält die Änderung und ihre Rücknahme. |
| 137 | Move the changed file to the recovery folder and put back an original it replaced, verified. | Die geänderte Datei in den Wiederherstellungsordner verschieben, ein ersetztes Original zurücklegen und prüfen. |
| 138 | Restore the original audio bytes recorded for this repair. | Die für diese Reparatur gespeicherten ursprünglichen Audiobytes wiederherstellen. |
| 139 | None of the songs left has a backup to go back to. | Für keinen der übrigen Titel gibt es eine Sicherung, zu der BeatNeat zurückkehren könnte. |
| 140 | The album cover Undo could not be verified. Check Activity. | Die Rücknahme der Albumcover-Änderung ließ sich nicht bestätigen. Sehen Sie unter „Aktivität“ nach. |
| 141 | Undo did not finish · check Activity | Wiederherstellung nicht abgeschlossen · siehe „Aktivität“ |
| 142 | BeatNeat can't tell whether the Undo worked. Look in Activity. | BeatNeat kann nicht feststellen, ob das Rückgängigmachen geklappt hat. Sehen Sie unter „Aktivität“ nach. |
| 143 | The file was not restored. | Die Datei wurde nicht wiederhergestellt. |
| 144 | The folder change could not be verified. Check Activity. | Die Ordneränderung konnte nicht geprüft werden. Sehen Sie unter „Aktivität“ nach. |
| 145 | Could not confirm the folder choice · check Activity | Ordnerauswahl nicht bestätigt · siehe „Aktivität“ |
| 146 | Undo did not finish · nothing more was changed | Wiederherstellung nicht abgeschlossen · keine weiteren Änderungen |
| 147 | {outcome} Left as they are: {files}. | {outcome} Unverändert geblieben: {files}. |
| 148 | 1 · {outcome} Left as they are: {files}; and {n} more.<br>2 · {outcome} Left as they are: {files}; and {n} more. | 1 · {outcome} Unverändert geblieben: {files} und {n} weitere Datei.<br>2 · {outcome} Unverändert geblieben: {files} und {n} weitere Dateien. |
| 149 | Its cleanup is waiting: the file could not be read to check it, so both copies of the original are kept. | Die Bereinigung steht noch aus. Die Datei konnte zur Prüfung nicht gelesen werden. Deshalb bleiben beide Kopien des Originals erhalten. |
| 150 | The tag change was undone, but a repair could not be: {problems} Undo it from its own row in Activity. | Die Tag-Änderung wurde rückgängig gemacht, eine Reparatur jedoch nicht. {problems} Machen Sie sie in ihrer eigenen Zeile unter „Aktivität“ rückgängig. |
| 151 | The repair Undo is incomplete. Check Activity for its result. | Die Rücknahme der Reparatur ist unvollständig. Das Ergebnis steht unter „Aktivität“. |
| 152 | Tags undone · a repair is still in place | Tags zurückgesetzt · eine Reparatur bleibt erhalten |
| 153 | The sidecar Undo did not verify. | Die Wiederherstellung der Begleitdatei ließ sich nicht bestätigen. |
| 154 | Some files were not put back | Einige Dateien wurden nicht wiederhergestellt |
| 155 | Undo did not finish · Activity names the songs | Wiederherstellung nicht abgeschlossen · Titel unter „Aktivität“ aufgeführt |
| 156 | That change can no longer be undone from here | Diese Änderung lässt sich hier nicht mehr rückgängig machen |
| 157 | Move it to the recovery folder and restore any picture it replaced. | Das Bild in den Wiederherstellungsordner verschieben und ein ersetztes Bild wiederherstellen. |
| 158 | The saved pictures could not be checked. Look in Activity. | Die gespeicherten Bilder konnten nicht geprüft werden. Sehen Sie unter „Aktivität“ nach. |
| 159 | 1 · Move {n} picture to the recovery folder. Leave all other files in place.<br>2 · Move {n} pictures to the recovery folder. Leave all other files in place. | 1 · {n} Bild in den Wiederherstellungsordner verschieben. Alle anderen Dateien bleiben an ihrem Platz.<br>2 · {n} Bilder in den Wiederherstellungsordner verschieben. Alle anderen Dateien bleiben an ihrem Platz. |
| 160 | Verify a recovery copy before removing each matching picture. | Vor dem Entfernen jedes passenden Bilds eine Wiederherstellungskopie prüfen. |
| 161 | 1 · {n} interrupted change needs a check: {names}.<br>2 · {n} interrupted changes need a check: {names}. | 1 · {n} unterbrochene Änderung muss geprüft werden: {names}.<br>2 · {n} unterbrochene Änderungen müssen geprüft werden: {names}. |
| 162 | 1 · BeatNeat couldn't prove whether it took effect<br>2 · BeatNeat couldn't prove whether they took effect | 1 · BeatNeat konnte nicht feststellen, ob die Änderung wirksam wurde<br>2 · BeatNeat konnte nicht feststellen, ob die Änderungen wirksam wurden |
| 163 | 1 · BeatNeat couldn't prove whether {n} of them took effect<br>2 · BeatNeat couldn't prove whether {n} of them took effect | 1 · Bei {n} davon konnte BeatNeat nicht feststellen, ob die Änderung wirksam wurde<br>2 · Bei {n} davon konnte BeatNeat nicht feststellen, ob die Änderungen wirksam wurden |
| 164 | 1 · {n} is written but not yet recorded in the library<br>2 · {n} are written but not yet recorded in the library | 1 · {n} Änderung ist geschrieben, aber noch nicht in der Bibliothek erfasst<br>2 · {n} Änderungen sind geschrieben, aber noch nicht in der Bibliothek erfasst |
| 165 | These files stay in the Windows Recycle Bin, including items removed before the recovery folder became the default. Right-click a file in the Recycle Bin and choose Restore to put it back. | Diese Dateien bleiben im Windows-Papierkorb, auch die, die entfernt wurden, bevor der Wiederherstellungsordner zum Standard wurde. Klicken Sie im Papierkorb mit der rechten Maustaste auf eine Datei und wählen Sie „Wiederherstellen“, um sie zurückzulegen. |
| 166 | Move the repaired file to the recovery folder and copy the original back, verified. | Die reparierte Datei in den Wiederherstellungsordner verschieben, das Original zurückkopieren und prüfen. |
| 167 | The original file comes back from the recovery folder, byte for byte; the repaired file goes there in its place. Activity keeps both the repair and its Undo. | Die Originaldatei kommt Byte für Byte aus dem Wiederherstellungsordner zurück. Die reparierte Datei kommt stattdessen dorthin. „Aktivität“ behält die Reparatur und ihre Rücknahme. |
| 168 | This list shows what still needs attention now, not every earlier warning. Some files may be written already, and only Library or Review still shows the old state. Nothing here writes a music file. | Diese Liste zeigt, was jetzt noch Aufmerksamkeit erfordert, nicht jede frühere Warnung. Manche Dateien sind vielleicht schon geschrieben, und nur „Bibliothek“ oder „Prüfen“ zeigt noch den alten Stand. Von hier aus wird keine Musikdatei geschrieben. |
| 169 | The selected files need a new decision in Review. Activity never writes them again by itself. | Die ausgewählten Dateien brauchen eine neue Entscheidung in „Prüfen“. „Aktivität“ schreibt sie nie von selbst noch einmal. |
| 170 | The comparison does not match this change. Check the file in Activity again. | Der Vergleich passt nicht zu dieser Änderung. Prüfen Sie die Datei erneut unter „Aktivität“. |
| 171 | Keeping the folder as shown closes this change. It leaves the files alone. | Wenn Sie den Ordner wie angezeigt beibehalten, wird diese Änderung abgeschlossen. Die Dateien bleiben unverändert. |
| 172 | What should be in the folder? | Was soll im Ordner sein? |
| 173 | Choosing the earlier state moves the current file to {folder}. You can undo this in Activity. | Wenn Sie den früheren Zustand wählen, wird die aktuelle Datei nach {folder} verschoben. Unter „Aktivität“ können Sie dies rückgängig machen. |
| 174 | Keep the written bytes and restore the verified original when there was one. | Die geschriebenen Bytes behalten und ein gegebenenfalls vorhandenes geprüftes Original wiederherstellen. |
| 175 | Move the written sidecar to recovery. If it replaced a sidecar, put the original back. | Die geschriebene Begleitdatei in den Wiederherstellungsordner verschieben. Falls sie eine Begleitdatei ersetzt hat, das Original wiederherstellen. |
| 176 | A repair that cannot be undone stays in place and is named; its own row in Activity offers its Undo. | Kann eine Reparatur nicht rückgängig gemacht werden, bleibt sie erhalten und wird benannt. Ihr eigener Eintrag unter „Aktivität“ bietet die Rücknahme an. |
| 177 | Restore the tags, original path and any linked files or cover changed by this Apply. | Tags, ursprünglichen Pfad sowie alle beim Anwenden geänderten verknüpften Dateien oder Cover wiederherstellen. |
| 178 | Restore one song from its verified backup. The other songs in this group stay as they are. | Einen Titel aus seiner geprüften Sicherung wiederherstellen. Die anderen Titel der Gruppe bleiben unverändert. |
| 179 | Undo the Review change for this song? | Änderung aus „Prüfen“ für diesen Titel rückgängig machen? |
| 180 | Undo the tag change, then the repair Apply ran before it, so the file is exactly as it was before Apply. | Erst die Tag-Änderung rückgängig machen, dann die beim Anwenden zuvor ausgeführte Reparatur. So entspricht die Datei wieder genau dem Stand vor dem Anwenden. |
| 181 | Album Undo needs every verified backup. The copies can be cleared under the {days}-day retention setting after this date. | Zum Rückgängigmachen einer Albumänderung sind alle geprüften Sicherungen nötig. Nach diesem Datum können sie gemäß der Frist von {days} Tagen entfernt werden. |
| 182 | 1 · {n} could not be put back.<br>2 · {n} could not be put back. | 1 · {n} Titel konnte nicht wiederhergestellt werden.<br>2 · {n} Titel konnten nicht wiederhergestellt werden. |
| 183 | 1 · {n} could not be put back: {reason}.<br>2 · {n} could not be put back: {reason}. | 1 · {n} Titel konnte nicht wiederhergestellt werden: {reason}.<br>2 · {n} Titel konnten nicht wiederhergestellt werden: {reason}. |
| 184 | Save the trimmed file in the backup folder and put the original back, verified. | Die gekürzte Datei im Sicherungsordner speichern, das Original wiederherstellen und prüfen. |
| 185 | 1 · The original file of {n} song comes back from the backup folder, byte for byte, and the trimmed file goes there. A song that changed after the trim is left as it is and named.<br>2 · The original files of {n} songs come back from the backup folder, byte for byte, and the trimmed files go there. A song that changed after the trim is left as it is and named. | 1 · Die Originaldatei von {n} Titel wird Byte für Byte aus dem Sicherungsordner wiederhergestellt. Die gekürzte Datei kommt in diesen Ordner. Nach dem Kürzen geänderte Titel bleiben unverändert und werden aufgelistet.<br>2 · Die Originaldateien von {n} Titeln werden Byte für Byte aus dem Sicherungsordner wiederhergestellt. Die gekürzten Dateien kommen in diesen Ordner. Nach dem Kürzen geänderte Titel bleiben unverändert und werden aufgelistet. |
| 186 | 1 · The {n} file this change wrote goes back to its verified backup: tags and paths as they were before it. Activity keeps both the change and its Undo.<br>2 · The {n} files this change wrote go back to their verified backups: tags and paths as they were before it. Activity keeps both the change and its Undo. | 1 · Die {n} geänderte Datei wird aus ihrer geprüften Sicherung mit den vorherigen Tags und Pfaden wiederhergestellt. „Aktivität“ protokolliert die Änderung und ihre Rücknahme.<br>2 · Die {n} geänderten Dateien werden aus ihren geprüften Sicherungen mit den vorherigen Tags und Pfaden wiederhergestellt. „Aktivität“ protokolliert die Änderung und ihre Rücknahme. |
| 2034 | BeatNeat could not verify an interrupted lyrics copy. | BeatNeat konnte eine unterbrochene Liedtextkopie nicht prüfen. |
| 2035 | Keep this file and close the entry | Diese Datei behalten und den Eintrag schließen |
| 2036 | Leave the song, lyrics file and any backup as they are. Close only this entry. | Titel, Liedtextdatei und Sicherung bleiben unverändert. Nur dieser Eintrag wird geschlossen. |
| 2037 | You cannot reopen this entry or undo this copy. | Sie können diesen Eintrag nicht erneut öffnen und die Kopie nicht rückgängig machen. |
| 3286 | The result of the Undo is not known | Das Ergebnis der Rücknahme ist nicht bekannt |
| 3526 | Check every file before you confirm. This closes the recovery entry and records your decision in Activity. BeatNeat will leave every file where it is. | Prüfen Sie jede Datei, bevor Sie bestätigen. Damit schließen Sie den Wiederherstellungseintrag, und Ihre Entscheidung wird unter „Aktivität“ festgehalten. BeatNeat lässt jede Datei, wo sie ist. |
| 3527 | Decision recorded in Activity. No files changed. | Ihre Entscheidung ist unter „Aktivität“ festgehalten. Keine Datei wurde geändert. |
| 3633 | When an Apply, a cover write or an Undo was interrupted before it published anything, startup recovery moved its own incomplete copy into the backup folder's interrupted-stage folder and kept it. The file the operation started from was unchanged, so these copies are no longer needed. Nothing is removed until you confirm the preview. | Nach einer unterbrochenen Änderung, einem Cover-Schreibvorgang oder Rückgängig hat die Startwiederherstellung die unfertige Kopie unter interrupted-stage im Sicherungsordner abgelegt. Die Ausgangsdatei blieb unverändert. Diese Kopien werden nicht mehr benötigt. Erst nach Bestätigung der Vorschau wird etwas entfernt. |
| 3634 | Clears the copies of {folders}: {files}, {size}. | Entfernt die Kopien aus {folders}: {files}, {size}. |
| 3635 | 1 · {folders} kept: its operation still needs recovery attention or is still open.<br>2 · {folders} kept: their operation still needs recovery attention or is still open. | 1 · {folders} bleibt: Vorgang offen oder Wiederherstellung nötig.<br>2 · {folders} bleiben: Vorgang offen oder Wiederherstellung nötig. |
| 3636 | They go to the Windows Recycle Bin, where you can restore them until it is emptied. | Sie kommen in den Windows-Papierkorb und lassen sich bis zum Leeren wiederherstellen. |
| 3637 | Clear {folders} of interrupted-stage copies? | Unterbrochene Kopien aus {folders} entfernen? |
| 3638 | Moves copies to the Recycle Bin | Verschiebt Kopien in den Papierkorb |
| 3639 | The incomplete copies of {folders} ({files}, {size}) go to the Windows Recycle Bin. | Unfertige Kopien aus {folders} ({files}, {size}) kommen in den Windows-Papierkorb. |
| 3640 | In the Windows Recycle Bin | Im Windows-Papierkorb |
| 3641 | the copies of operations that still need recovery | Kopien noch wiederherzustellender Vorgänge |
| 3642 | Check every planned file is exactly as it was in the preview; stop and remove nothing if one changed. | Alle Dateien mit der Vorschau vergleichen. Bei Abweichungen anhalten und nichts entfernen. |
| 3643 | Move each planned folder to the Windows Recycle Bin. | Alle vorgesehenen Ordner in den Windows-Papierkorb verschieben. |
| 3644 | Record the cleanup in Activity. | Bereinigung unter Aktivität festhalten. |
| 3645 | Restore them from the Windows Recycle Bin until it is emptied. | Vor dem Leeren aus dem Windows-Papierkorb wiederherstellen. |
| 3646 | Preview what would be cleared first. | Zuerst Vorschau der zu entfernenden Kopien ansehen. |
| 3647 | Review what goes, then clear the copies. | Auswahl prüfen und Kopien entfernen. |
| 3648 | Cleanup cancelled. The folders already cleared stay in the Recycle Bin. | Bereinigung abgebrochen. Entfernte Ordner bleiben im Papierkorb. |
| 3657 | Decide the files again in Review instead; a fresh decision is needed before any write. | Dateien erneut in Prüfung beurteilen. Vor jedem Schreiben ist eine neue Entscheidung nötig. |
| 3658 | BeatNeat can prove what happened to this entry: record it. No file is changed. | BeatNeat kann den Ablauf belegen. Ergebnis festhalten. Keine Datei wird geändert. |
| 3659 | Record that you checked these files and they are as you expect. Only the journal changes; Undo puts the entry back. | Prüfung und erwarteten Zustand bestätigen. Nur das Journal ändert sich. Rückgängig stellt den Eintrag wieder her. |
| 3660 | Put this entry back in the recovery list. No file changes. | Eintrag wieder in die Wiederherstellungsliste setzen. Keine Datei ändert sich. |
| 3661 | This entry cannot be settled from its records. | Aufzeichnungen reichen zur Klärung nicht aus. |
| 3662 | Check this entry before marking it resolved. | Eintrag vor dem Markieren als geklärt prüfen. |
| 3663 | This entry has no recovery decision to undo. | Keine Entscheidung zum Rückgängigmachen vorhanden. |
| 3664 | Marked as resolved. Undo puts it back in the recovery list. | Als geklärt markiert. Rückgängig setzt den Eintrag zurück auf die Liste. |
| 3665 | If these files are as you expect, mark the entry as resolved. No file changes. | Sind die Dateien wie erwartet, markieren Sie den Eintrag als geklärt. Keine Datei ändert sich. |
| 3670 | Full file backup (the default) keeps the originals for Undo. Remove older backups to free space in the recovery folder. Library files are never touched, and nothing is removed until you confirm the preview. | Die vollständige Dateisicherung (Standard) bewahrt Originale für Rückgängig auf. Entfernen Sie ältere Sicherungen für mehr Platz im Wiederherstellungsordner. Bibliotheksdateien bleiben unverändert. Erst nach Bestätigung der Vorschau wird etwas entfernt. |
| 3671 | On a network share the Windows Recycle Bin cannot take them, so they are removed from the recovery folder. The NAS may keep them in its own recycle bin until it is emptied, so the space may not come back until then. | Auf einem Netzlaufwerk kann der Windows-Papierkorb die Dateien nicht aufnehmen. Sie werden aus dem Wiederherstellungsordner entfernt. Das NAS kann sie im eigenen Papierkorb behalten. Platz wird dann erst beim Leeren frei. |
| 3672 | They go to the Windows Recycle Bin, where you can restore them until it is emptied. | Sie kommen in den Windows-Papierkorb und lassen sich bis zum Leeren wiederherstellen. |
| 3673 | On a network share the Windows Recycle Bin cannot take them, so they are removed from the recovery folder. This share has a recycle bin folder ({folder}): while the NAS recycle bin is on, it keeps them until it is emptied, so the space may not come back until then. | Der Windows-Papierkorb nimmt keine Dateien vom Netzlaufwerk auf. Sie werden aus dem Wiederherstellungsordner entfernt. Hier gibt es einen Papierkorb ({folder}). Ist er aktiv, behält das NAS die Dateien und gibt den Platz erst beim Leeren frei. |
| 3674 | They are removed from the recovery folder. | Sie werden aus dem Wiederherstellungsordner entfernt. |
| 3675 | Nothing to remove: no change older than {days} (before {cutoff}) has a backup this choice removes. | Nichts zu entfernen: Keine passende Sicherung für Änderungen älter als {days} (vor {cutoff}). |
| 3676 | Removes the backups of {changes} older than {days} (before {cutoff}): {files}, {size}. | Entfernt Sicherungen für {changes}, älter als {days} (vor {cutoff}): {files}, {size}. |
| 3677 | Space that comes back: {size} once the Recycle Bin is emptied. | Frei nach Leeren des Papierkorbs: {size}. |
| 3678 | Space that comes back: up to {size}, once the NAS recycle bin is emptied if the share keeps one. | Bis zu {size} frei, bei NAS-Papierkorb erst nach dem Leeren. |
| 3679 | Space that comes back: {size}. | Freier Platz: {size}. |
| 3680 | Undo is lost: {changes} can no longer be undone. | Rückgängig nicht mehr möglich für {changes}. |
| 3681 | Undo is kept: these changes failed, were rolled back or were already undone; every change you can still undo keeps its backup. | Rückgängig bleibt möglich. Diese Änderungen sind fehlgeschlagen, wurden zurückgesetzt oder schon rückgängig gemacht. Alle noch umkehrbaren Änderungen behalten ihre Sicherung. |
| 3682 | 1 · {changes} older than the cutoff remains for the next run (at most {limit} at a time); run Free recovery space again to continue.<br>2 · {changes} older than the cutoff remain for the next run (at most {limit} at a time); run Free recovery space again to continue. | 1 · {changes} vor dem Stichtag bleibt übrig (höchstens {limit} pro Durchlauf). Wiederherstellungsspeicher erneut freigeben.<br>2 · {changes} vor dem Stichtag bleiben übrig (höchstens {limit} pro Durchlauf). Wiederherstellungsspeicher erneut freigeben. |
| 3683 | 1 · {count} backup stays, because a change that is not finished still needs it.<br>2 · {count} backups stay, because a change that is not finished still needs them. | 1 · {count} Sicherung für eine offene Änderung bleibt erhalten.<br>2 · {count} Sicherungen für offene Änderungen bleiben erhalten. |
| 3684 | 1 · {changes} older than the cutoff keeps its backup because Undo still needs it. Choose Also the Undo backups of older changes to remove it too.<br>2 · {changes} older than the cutoff keep their backups because Undo still needs them. Choose Also the Undo backups of older changes to remove them too. | 1 · {changes} vor dem Stichtag behält die Sicherung für Rückgängig. Zum Entfernen auch Sicherungen für Rückgängig auswählen.<br>2 · {changes} vor dem Stichtag behalten die Sicherungen für Rückgängig. Zum Entfernen auch Sicherungen für Rückgängig auswählen. |
| 3685 | {changes} can no longer be undone. | Keine Rücknahme mehr möglich für {changes}. |
| 3686 | Every change you can still undo keeps its backup. | Alle umkehrbaren Änderungen behalten ihre Sicherung. |
| 3687 | removal from the network recovery folder | Entfernung aus dem Netzwerk-Wiederherstellungsordner |
| 3688 | Free {size} of recovery space? | {size} Wiederherstellungsspeicher freigeben? |
| 3689 | Moves backups to the Recycle Bin | Verschiebt Sicherungen in den Papierkorb |
| 3690 | Removes backups | Entfernt Sicherungen |
| 3691 | The backups of {changes} older than {days} ({files}, {size}) go to {where}. {undo} | Sicherungen für {changes}, älter als {days} ({files}, {size}): {where}. {undo} |
| 3692 | In the Windows Recycle Bin | Im Windows-Papierkorb |
| 3693 | Removed from the recovery folder | Aus Wiederherstellungsordner entfernt |
| 3694 | No longer possible | Nicht mehr möglich |
| 3695 | Check every planned backup file is exactly as it was in the preview; stop and remove nothing if one changed. | Jede Sicherung mit der Vorschau vergleichen. Bei einer Abweichung anhalten und nichts entfernen. |
| 3696 | Move the planned backup folders to the Windows Recycle Bin together. | Vorgesehene Sicherungsordner zusammen in den Windows-Papierkorb verschieben. |
| 3697 | Remove the planned backup files and their emptied folders from the network recovery folder (the NAS may keep them in its own recycle bin). | Vorgesehene Sicherungen und ihre leeren Ordner aus dem Netzwerkordner entfernen. Das NAS kann sie im Papierkorb behalten. |
| 3698 | Measure the recovery folder again. | Wiederherstellungsordner erneut messen. |
| 3699 | Restore them from the Windows Recycle Bin until it is emptied. | Vor dem Leeren aus dem Windows-Papierkorb wiederherstellen. |
| 3700 | Only the NAS recycle bin, if the share has one, can give them back. | Nur über den NAS-Papierkorb wiederherstellbar, sofern vorhanden. |
| 3701 | Preview what would be removed first. | Zuerst Vorschau der zu entfernenden Dateien ansehen. |
| 3702 | Review what goes, then free the space. | Entfernung prüfen, dann Platz freigeben. |
| 3703 | Removed the backups of {changes} ({files}, {size}) {where}. | Sicherungen für {changes} ({files}, {size}) entfernt: {where}. |
| 3704 |  The NAS may keep them in its own recycle bin until it is emptied. |  Das NAS kann sie bis zum Leeren im Papierkorb behalten. |
| 3705 | 1 ·  {changes} older than the cutoff remains: preview again to continue.<br>2 ·  {changes} older than the cutoff remain: preview again to continue. | 1 ·  Noch {changes} vor dem Stichtag. Vorschau erneut öffnen.<br>2 ·  Noch {changes} vor dem Stichtag. Vorschau erneut öffnen. |
| 3706 | Nothing was removed: {detail} Preview again. | Nichts entfernt: {detail} Vorschau erneut öffnen. |

### Weitere Warnungen und Bestätigungen (846)

#### Start

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 400 | The last verified backup ({amount}) finished {age}. Home asks for one every {interval}. | Die letzte geprüfte Sicherung ({amount}) wurde {age} abgeschlossen. Die Startseite erinnert alle {interval} daran. |
| 401 | Database backup is overdue | Datenbanksicherung überfällig |
| 402 | A confirmation follows. | Es folgt eine Bestätigung. |
| 403 | Continue needs a new confirmation of what is left: open it in Activity. | Zum Fortsetzen müssen Sie die verbleibenden Schritte erneut bestätigen. Öffnen Sie dazu Aktivität. |
| 404 | Your changes appear here. Undo needs the saved backup. | Hier sehen Sie Ihre Änderungen. Mit der Sicherung können Sie sie rückgängig machen. |
| 405 | measured overnight; nothing is written until you preview and confirm | nachts gemessen. Erst nach Vorschau und Bestätigung wird geschrieben |
| 406 | {percent}% of its limit is in use ({detail}). | {percent} % des Limits sind belegt ({detail}). |
| 407 | The recovery folder is near its limit | Der Wiederherstellungsordner ist fast voll |
| 408 | This window can only read, because another window or the background server is writing. It can't save decisions or apply changes. | Dieses Fenster kann nur lesen, weil ein anderes Fenster oder der Hintergrundserver schreibt. Es kann keine Entscheidungen speichern und keine Änderungen anwenden. |
| 409 | Check the reconnected drive and settle the interrupted file change. | Das wieder verbundene Laufwerk prüfen und die unterbrochene Dateiänderung klären. |
| 410 | Review the matching album pictures before moving them to recovery. | Passende Albumbilder prüfen, bevor sie in die Wiederherstellung verschoben werden. |
| 411 | Compare the folder now with the earlier file and choose what to keep. | Aktuellen Ordner mit der früheren Datei vergleichen und auswählen, was bleiben soll. |
| 412 | Preview names shortened at word breaks. With “Apply approved changes immediately (no confirmation window)” on, routine renames run without asking again. Undo requires a kept backup. | Vorschau der an Wortgrenzen gekürzten Namen. Ist „Freigegebene Änderungen sofort anwenden (ohne Bestätigungsfenster)“ aktiviert, erfolgen einfache Umbenennungen ohne Rückfrage. Zum Rückgängigmachen muss die Sicherung erhalten bleiben. |
| 413 | Every file's backup and result were verified before it counted. | Vor dem Zählen jeder Datei wurden Sicherung und Ergebnis geprüft. |
| 1580 | BeatNeat checks unfinished{since} · {checks}. Restart BeatNeat to try again. | BeatNeat-Prüfungen nicht abgeschlossen{since} · {checks}. Starten Sie BeatNeat neu, um es erneut zu versuchen. |
| 1581 | Server checks unfinished{since} · {checks}. Restart the server to try again. | Serverprüfungen nicht abgeschlossen{since} · {checks}. Starten Sie den Server neu, um es erneut zu versuchen. |
| 2110 | Undoing a tag edit | Eine Tag-Änderung wird rückgängig gemacht |
| 2111 | Tag edit undone | Tag-Änderung rückgängig gemacht |
| 2112 | Repairing garbled letters | Fehlerhafte Zeichen werden korrigiert |
| 2113 | Garbled letters repaired | Fehlerhafte Zeichen korrigiert |
| 2114 | Checking disc titles, sort names, artist lists and conductors | CD-Titel, Sortiernamen, Interpretenlisten und Dirigenten werden geprüft |
| 2115 | Disc titles, sort names, artist lists and conductors preview | Vorschau für CD-Titel, Sortiernamen, Interpretenlisten und Dirigenten |
| 2116 | Filling disc titles, sort names, artist lists and conductors | CD-Titel, Sortiernamen, Interpretenlisten und Dirigenten werden ergänzt |
| 2117 | Disc titles, sort names, artist lists and conductors filled | CD-Titel, Sortiernamen, Interpretenlisten und Dirigenten ergänzt |
| 2118 | Songs | Titel |

#### Prüfen

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 414 | Tags change in 1 file. Each file is backed up and verified first, and Activity can undo the change. | Die Tags einer Datei ändern sich. BeatNeat sichert und prüft die Datei zuerst. Unter „Aktivität“ können Sie die Änderung rückgängig machen. |
| 415 | Back up the file under {folder} and verify the copy. | Eine Sicherung in {folder} anlegen und überprüfen. |
| 416 | Undo restores every file of the batch from its verified backup, in reverse order. | „Rückgängig“ stellt jede Datei des Stapels in umgekehrter Reihenfolge aus der geprüften Sicherung wieder her. |
| 417 | Undo is available for the whole batch. | Sie können den gesamten Stapel rückgängig machen. |
| 418 | Check the file is exactly as it was when you approved it. | Prüfen, ob die Datei seit Ihrer Freigabe unverändert ist. |
| 419 | Keep the verified backups and record the change in Activity so Undo can restore it. | Die geprüften Sicherungen aufbewahren und die Änderung unter „Aktivität“ festhalten. So lässt sie sich rückgängig machen. |
| 420 | Put the verified copy in place without replacing any other file; for a rename or a move, retire the old path only after the new one is verified. | Die geprüfte Kopie einsetzen, ohne eine andere Datei zu überschreiben. Beim Umbenennen oder Verschieben den alten Pfad erst nach Prüfung des neuen Pfads aufgeben. |
| 421 | Each file is backed up and verified first, and Activity can undo the whole batch. | Zuerst wird jede Datei gesichert und die Sicherung geprüft. Unter „Aktivität“ können Sie den gesamten Stapel rückgängig machen. |
| 422 | Each file is backed up and verified first, and Activity can undo the change. | Die Sicherung wird zuerst erstellt und geprüft. Unter „Aktivität“ können Sie die Änderung rückgängig machen. |
| 423 | Activity can restore the exact originals. | Unter „Aktivität“ können Sie die Originale exakt wiederherstellen. |
| 424 | Changes applied in {elapsed} s · verified backup: {path} · Undo available | Änderungen in {elapsed} s angewendet · Sicherung geprüft: {path} · Rückgängig verfügbar |
| 425 | Undo restores the exact backup and the original path. | „Rückgängig“ stellt die Datei aus der Sicherung exakt am ursprünglichen Pfad wieder her. |
| 426 | Write only the listed tag and path changes into a staged copy and verify it. | Nur die aufgeführten Tag- und Pfadänderungen auf eine Arbeitskopie anwenden und diese überprüfen. |
| 427 | Unchanged: {items}. | Unverändert: {items}. |
| 428 | Approved · Apply in the bar below lists every change in one confirmation before writing. | Freigegeben · „Anwenden“ in der Leiste unten zeigt vor dem Schreiben alle Änderungen zur Bestätigung an. |
| 429 | Decision required · Approve or Keep as is; neither writes the file. | Bitte entscheiden Sie sich für „Freigeben“ oder „So lassen“. Beides lässt die Datei unverändert. |
| 430 | Embedded image is not decodable | Das eingebettete Bild ist nicht lesbar |
| 431 | Choose a current persisted candidate for one file. Multi-row approval uses each file's top-ranked proposal. | Wählen Sie für eine Datei einen gespeicherten Vorschlag aus. Bei mehreren Zeilen wird für jede Datei der am höchsten eingestufte Vorschlag freigegeben. |
| 432 | Requires an explicit full-resolution preview and configured verified backup directory. | Erfordert die Vorschau in voller Auflösung und einen eingerichteten Ordner für geprüfte Sicherungen. |
| 433 | {dimensions} · Current artwork kept; proposed cover excluded | {dimensions} · Aktuelles Cover bleibt, Vorschlag ausgeschlossen |
| 434 | Use a JPEG or PNG file (local or on a network share) as this proposal's cover. It is validated like a provider image; Embed refuses it if the file changes. | Wählt eine JPEG- oder PNG-Datei auf diesem Rechner oder im Netzwerk als Cover. Sie wird wie ein Anbieterbild geprüft. Nach einer Änderung wird sie nicht eingebettet. |
| 435 | {dimensions} · Approved; included with Apply | {dimensions} · Freigegeben, wird beim Anwenden eingebettet |
| 436 | Exclude the selected proposed cover from Embed and Approve &amp; Apply while keeping the metadata proposal available. | Schließt das vorgeschlagene Cover beim Einbetten und bei „Freigeben und anwenden“ aus. Der Vorschlag für die Metadaten bleibt verfügbar. |
| 437 | {dimensions} · Selected; approve to include with Apply | {dimensions} · Ausgewählt, zum Einbetten beim Anwenden bitte freigeben |
| 438 | Nothing will be replaced | Es wird nichts ersetzt |
| 439 | Embedded art could not be read | Eingebettetes Cover nicht lesbar |
| 440 | Pick a cover (the gallery's selection is filled in), preview the files it is written to and the decoded image, confirm, write and Undo. Tags and names stay. | Wählen Sie ein Cover aus. Die Galerieauswahl ist voreingestellt. Prüfen Sie die Dateien und das dekodierte Bild vor der Bestätigung. Das Schreiben lässt sich rückgängig machen. Tags und Namen bleiben erhalten. |
| 441 | "{album}" keeps its folder: a song of it can't move, and the album stays together. | „{album}“ behält seinen Ordner. Ein Titel lässt sich nicht verschieben und das Album bleibt zusammen. |
| 442 | The renamed file changed before BeatNeat recorded it. | Die umbenannte Datei hat sich geändert, bevor BeatNeat die Umbenennung festhalten konnte. |
| 443 | "{album}" has {count} songs. BeatNeat renames up to {total} at a time, so its folder keeps its name. | „{album}“ hat {count} Titel. BeatNeat benennt höchstens {total} auf einmal um. Daher behält der Ordner seinen Namen. |
| 444 | Another album is called "{album}", so the year and genre are left out. | Ein anderes Album heißt „{album}“. Daher entfallen Jahreszahl und Genre. |
| 445 | Another album is called "{album}", so the genre is left out. | Ein anderes Album heißt „{album}“. Daher entfällt das Genre. |
| 446 | Another album is called "{album}", so the year is left out. | Ein anderes Album heißt „{album}“. Daher entfällt die Jahreszahl. |
| 447 | 1 · "{album}" keeps its folder: {n} song of another album is in it too. Select it as well.<br>2 · "{album}" keeps its folder: {n} songs of another album are in it too. Select them as well. | 1 · „{album}“ behält seinen Ordner. Darin liegt auch {n} Titel eines anderen Albums. Wählen Sie ihn ebenfalls aus.<br>2 · „{album}“ behält seinen Ordner. Darin liegen auch {n} Titel eines anderen Albums. Wählen Sie sie ebenfalls aus. |
| 448 | "{album}" keeps its folder: {count} of its {total} songs are selected. Select all of them to give the folder its new name. | „{album}“ behält seinen Ordner. Auswahl: {count} von {total} Titeln. Wählen Sie alle Titel aus, damit der Ordner seinen neuen Namen erhält. |
| 449 | The rename failed, and the files moved so far are back in their places. The renamed file changed before BeatNeat recorded it. | Das Umbenennen ist fehlgeschlagen, und die bis dahin verschobenen Dateien sind wieder an ihrem Platz. Die umbenannte Datei hat sich geändert, bevor BeatNeat die Umbenennung festhalten konnte. |
| 450 | "{album}" stays in {count} folders because the years differ. | „{album}“ bleibt auf {count} Ordner verteilt, weil sich die Jahreszahlen unterscheiden. |
| 451 | 1 · {n} other file stays in the old folder "{folder}": {names}.<br>2 · {n} other files stay in the old folder "{folder}": {names}. | 1 · Im bisherigen Ordner „{folder}“ bleibt {n} weitere Datei: {names}.<br>2 · Im bisherigen Ordner „{folder}“ bleiben {n} weitere Dateien: {names}. |
| 452 | These {count} songs have so many long names, lyrics files or playlist lines that one Rename can't record them all. Nothing was renamed. Select fewer songs and rename them in two or more steps. | Diese {count} Titel haben so viele lange Namen, Liedtextdateien oder Wiedergabelisteneinträge, dass BeatNeat nicht alles in einem Schritt protokollieren kann. Es wurde nichts umbenannt. Wählen Sie weniger Titel aus und benennen Sie sie in mehreren Schritten um. |
| 453 | 1 · "{album}" keeps its folder: {n} file in it isn't in the Library yet. Scan it, then rename the whole album.<br>2 · "{album}" keeps its folder: {n} files in it aren't in the Library yet. Scan them, then rename the whole album. | 1 · „{album}“ behält seinen Ordner. Darin ist {n} Datei, die noch in der Bibliothek fehlt. Scannen Sie sie und benennen Sie dann das gesamte Album um.<br>2 · „{album}“ behält seinen Ordner. Darin sind {n} Dateien, die noch in der Bibliothek fehlen. Scannen Sie sie und benennen Sie dann das gesamte Album um. |
| 454 | "{album}" gets the year {year}: {count} of {total} songs say {stated&#95;year}. | Der Ordner für „{album}“ erhält die Jahreszahl {year}. Bei {count} von {total} Titeln steht {stated&#95;year}. |
| 455 | Preview again. | Öffnen Sie die Vorschau erneut. |
| 456 | The file changed or is in use. Preview the album again. | Die Datei wurde geändert oder ist in Gebrauch. Öffnen Sie die Albumvorschau erneut. |
| 457 | The file changed. Preview the album again. | Die Datei wurde geändert. Öffnen Sie die Albumvorschau erneut. |
| 458 | The confirmed album members changed. Preview the album again. | Die bestätigte Titelliste des Albums hat sich geändert. Öffnen Sie die Albumvorschau erneut. |
| 459 | The approval changed. Review it again. | Die Freigabe hat sich geändert. Prüfen Sie sie erneut. |
| 460 | Approved. {reason} | Freigegeben. {reason} |
| 461 | This file sounds different from the one you approved. Listen to it and approve it again. | Diese Datei klingt anders als die von Ihnen freigegebene. Hören Sie sie sich an und geben Sie sie erneut frei. |
| 462 | This file changed outside BeatNeat after you approved it, and its sound can't be compared. Listen to it and approve it again. | Die Datei wurde nach Ihrer Freigabe außerhalb von BeatNeat geändert. Ein Audiovergleich ist nicht möglich. Hören Sie sich die Datei an und geben Sie sie erneut frei. |
| 463 | Check that the file is available and retry. | Prüfen Sie, ob die Datei verfügbar ist, und versuchen Sie es erneut. |
| 464 | Bulk Apply needs at least two approved files that are still exactly as approved. {reason} | Zum Anwenden im Stapel müssen mindestens zwei freigegebene Dateien seit der Freigabe unverändert sein. {reason} |
| 465 | {names} can't be read now. | Jetzt nicht lesbar: {names}. |
| 466 | {names} changed since the preview. | Seit der Vorschau geändert: {names}. |
| 467 | 1 · {reason} Check {n} more before applying.<br>2 · {reason} Check {n} more before applying. | 1 · {reason} Prüfen Sie vor dem Anwenden noch {n} weitere Aufnahme.<br>2 · {reason} Prüfen Sie vor dem Anwenden noch {n} weitere Aufnahmen. |
| 468 | This file sounds different from the one this proposal describes. Listen to it before approving this proposal. | Diese Datei klingt anders als die im Vorschlag beschriebene. Hören Sie sie sich an, bevor Sie diesen Vorschlag freigeben. |
| 469 | Another program has this file open. Close that program, then preview again. | Diese Datei ist in einem anderen Programm geöffnet. Schließen Sie das Programm und öffnen Sie die Vorschau erneut. |
| 470 | Left out: {reason} | Ausgelassen: {reason} |
| 471 | Left out: {name}: {reason}. It stays in Review. | Ausgelassen: {name}: {reason}. Die Datei bleibt unter „Prüfen“. |
| 472 | the confirmation does not match what this Apply would write now. | Die Bestätigung stimmt nicht mehr mit den nun vorgesehenen Änderungen überein. |
| 473 | the confirmation does not match what this Bulk Apply would write now. | Die Bestätigung stimmt nicht mehr mit den nun vorgesehenen Änderungen im Stapel überein. |
| 474 | The file changed. The fingerprint tool (fpcalc) is missing. Set it up in Settings &gt; Identification and research &gt; Fingerprints, then preview again. | Die Datei wurde geändert. Das Werkzeug für Audiofingerabdrücke (fpcalc) fehlt. Richten Sie es unter Einstellungen &gt; Erkennung und Recherche &gt; Audiofingerabdrücke ein und öffnen Sie die Vorschau erneut. |
| 475 | The song moved. Review it again. | Der Titel wurde verschoben. Prüfen Sie ihn erneut. |
| 476 | Not recorded: {details} | Nicht erfasst: {details} |
| 477 | Nothing was written. {reason} | Es wurde nichts geschrieben. {reason} |
| 478 | 1 · Only one approved file is left after {n} left out ({reason}); apply it on its own.<br>2 · Only one approved file is left after {n} left out ({reason}); apply it on its own. | 1 · Nach dem Auslassen von {n} Datei bleibt nur eine freigegebene Datei übrig ({reason}). Wenden Sie die Änderungen einzeln an.<br>2 · Nach dem Auslassen von {n} Dateien bleibt nur eine freigegebene Datei übrig ({reason}). Wenden Sie die Änderungen einzeln an. |
| 479 | This file holds a different recording than the one you approved. Scan it, then check it again. | Die Aufnahme in dieser Datei ist eine andere als die von Ihnen freigegebene. Scannen Sie die Datei und prüfen Sie sie erneut. |
| 480 | The file changed outside BeatNeat after this proposal. Check the recording. | Seit diesem Vorschlag wurde die Datei außerhalb von BeatNeat geändert. Prüfen Sie die Aufnahme. |
| 481 | The file changed outside BeatNeat after this proposal. Its length is unchanged. Check the recording. | Seit diesem Vorschlag wurde die Datei außerhalb von BeatNeat geändert. Die Dauer ist gleich geblieben. Prüfen Sie die Aufnahme. |
| 482 | The proposal changed. Review the song again. | Der Vorschlag hat sich geändert. Prüfen Sie den Titel erneut. |
| 483 | The write was refused before it started. {reason} | Der Schreibvorgang wurde vor dem Start abgelehnt. {reason} |
| 484 | A reviewer rejected the release this track was approved for. Choose again in Review. | Die für diesen Titel freigegebene Veröffentlichung wurde bei der Prüfung abgelehnt. Wählen Sie unter „Prüfen“ erneut aus. |
| 485 | What would be written for {names} changed since the preview. | Seit der Vorschau hat sich geändert, was für diese Dateien geschrieben würde: {names}. |
| 486 | Review the song again. | Prüfen Sie den Titel erneut. |
| 487 | {reason} Its length is unchanged. | {reason} Die Dauer ist gleich geblieben. |
| 488 | Nothing was written: {said} {advice} | Es wurde nichts geschrieben: {said} {advice} |
| 489 | The file changed outside BeatNeat and its sound can't be compared. Listen to it before approving this proposal. | Die Datei wurde außerhalb von BeatNeat geändert. Ein Audiovergleich ist nicht möglich. Hören Sie sich die Aufnahme an, bevor Sie diesen Vorschlag freigeben. |
| 490 | The file changed and BeatNeat could not verify the recording you approved. Scan it, then check it again. | Die Datei wurde geändert und BeatNeat konnte die von Ihnen freigegebene Aufnahme nicht bestätigen. Scannen Sie die Datei und prüfen Sie sie erneut. |
| 491 | Apply the approved changes (asks first by default) | Freigegebene Änderungen anwenden (fragt standardmäßig nach) |
| 492 | Requires one selected proposal, a saved containing library root, verified backup settings, and either the normal confirmation or the saved immediate-Apply preference. | Wählen Sie einen Vorschlag aus. Der zugehörige Musikordner muss gespeichert und die Sicherungseinstellungen müssen geprüft sein. Bestätigen Sie die Änderung, sofern Sie das sofortige Anwenden nicht aktiviert haben. |
| 493 | Approve the selected proposals and open the confirmation to write them now. | Ausgewählte Vorschläge freigeben und die Bestätigung zum sofortigen Schreiben öffnen. |
| 494 | records your decision; no file is written until you apply. | Ihre Entscheidung wird gespeichert. Erst beim Anwenden ändert sich die Datei. |
| 495 | one confirmation lists every change first | vorher alle Änderungen zusammen bestätigen |
| 496 | Changes {items}. | Änderungen an {items}. |
| 497 | approve values research never offered (album, date, credits) for one selected track with a required evidence note; Apply writes them as usual. | für einen ausgewählten Titel eigene Werte freigeben, die die Recherche nicht ergab (Album, Datum, Mitwirkende). Eine Begründung ist erforderlich. „Anwenden“ schreibt die Werte wie gewohnt. |
| 498 | Media writes are disabled in Safe Mode | Im abgesicherten Modus lassen sich Musikdateien nicht ändern. |
| 499 | No changes selected. | Keine Änderungen ausgewählt. |
| 500 | Apply not started · first approve this proposal or keep it unresolved | Nicht angewendet · Geben Sie den Vorschlag zuerst frei oder lassen Sie ihn offen. |
| 501 | the audio changed: another recording or another file | Audio geändert, andere Aufnahme oder andere Datei |
| 502 | the written values are gone (an Undo or a later write) | die geschriebenen Werte fehlen nach dem Rückgängigmachen oder erneutem Schreiben |
| 503 | Never write the track automatically. | Diesen Titel nie automatisch schreiben. |
| 504 | The current tags are right: close the Review row; Full Auto leaves the track. | Die aktuellen Tags stimmen. Die Zeile in „Prüfen“ wird geschlossen. Die Vollautomatik lässt den Titel unverändert. |
| 505 | A stale decision no longer decides the track. Full Auto follows Settings &gt; Automation &gt; Full Auto &gt; Advanced &gt; Stale decisions. Revoke it or record a new one. | Eine veraltete Entscheidung gilt nicht mehr für diesen Titel. Die Vollautomatik folgt der Einstellung unter Einstellungen &gt; Automatisierung &gt; Vollautomatik &gt; Erweitert &gt; Veraltete Entscheidungen. Widerrufen Sie die Entscheidung oder speichern Sie eine neue. |
| 506 | Record a decision that stays for the selected track or tracks: it is kept when BeatNeat researches or renames them again, and Full Auto follows it first. Nothing is written to the files. | Eine Entscheidung festhalten, die für die ausgewählten Titel bestehen bleibt: Sie gilt weiter, wenn BeatNeat sie erneut recherchiert oder umbenennt, und die Vollautomatik richtet sich zuerst danach. In die Dateien wird nichts geschrieben. |
| 507 | Never propose or approve automatically the candidate's MusicBrainz release (one row: the chosen candidate; several: each row's proposal). | Diese MusicBrainz-Ausgabe nie automatisch vorschlagen oder freigeben. Bei einer Zeile gilt die getroffene Auswahl, bei mehreren der Vorschlag jeder Zeile. |
| 508 | Withdraw one of this track's open decisions, with a reason. The Review row and any approval it made stay as they are. | Widerruft mit Begründung eine offene Entscheidung für diesen Titel. Die Zeile in „Prüfen“ und eine etwaige Freigabe bleiben erhalten. |
| 509 | the tags the reviewer kept changed | die beibehaltenen Tags haben sich geändert |
| 510 | Your own values for one selected track become its approval, now and later. | Ihre eigenen Werte gelten für einen ausgewählten Titel jetzt und künftig als Freigabe. |
| 511 | Check before approving | Vor der Freigabe prüfen |
| 512 | Listen before approving | Vor der Freigabe anhören |
| 513 | You approved these values. They are written exactly as recorded when you apply. | Sie haben diese Werte freigegeben. Beim Anwenden werden sie genau wie erfasst geschrieben. |
| 514 | You approved this proposal. It is written when you apply. | Sie haben diesen Vorschlag freigegeben. Er wird erst beim Anwenden geschrieben. |
| 515 | The act's album came out before its single; choose which counts. | Das Album des Interpreten erschien vor der Single. Entscheiden Sie, welche Veröffentlichung zählt. |
| 516 | The album is dated years before the song's own single, so its date is probably wrong. | Das angegebene Albumdatum liegt Jahre vor dem Erscheinen der Single und ist daher wahrscheinlich falsch. |
| 517 | Copies you approved with the file's fingerprint name different songs or albums. | Die von Ihnen freigegebenen Kopien mit dem Fingerabdruck dieser Datei nennen unterschiedliche Lieder oder Alben. |
| 518 | Research found nothing to confirm these values; they are the values written to a copy you approved. | Die Recherche konnte diese Angaben nicht bestätigen. Sie wurden in eine von Ihnen freigegebene Kopie geschrieben. |
| 519 | Copies you approved with the same fingerprint disagree, or one sits on a compilation. | Die von Ihnen freigegebenen Kopien mit demselben Fingerabdruck widersprechen einander oder eine davon ist einer Zusammenstellung zugeordnet. |
| 520 | Copies you approved chose another release than research; both are offered. | Die von Ihnen freigegebenen Kopien nennen eine andere Veröffentlichung als die Recherche. Beide stehen zur Auswahl. |
| 521 | The recording was released by the singer's band; the band is credited. | Die Band des Sängers hat die Aufnahme veröffentlicht und ist als Interpret angegeben. |
| 522 | The song is a bonus track on only some first-year editions of the album. | Das Lied ist nur auf einigen Ausgaben aus dem Erscheinungsjahr des Albums als Bonustitel enthalten. |
| 523 | This proposal was built from MusicBrainz's release history for an album rule. | Für diesen Vorschlag hat eine Albumregel die Veröffentlichungsdaten von MusicBrainz ausgewertet. |
| 524 | The catalog's album is dated years before every studio album with this recording. | Das Albumdatum im Katalog liegt Jahre vor allen Studioalben mit dieser Aufnahme. |
| 525 | This new recording was first released on the act's own collection. | Diese neue Aufnahme erschien erstmals auf einer eigenen Zusammenstellung des Interpreten. |
| 526 | Research found no original album, only this compilation. | Die Recherche fand kein Originalalbum, nur diese Zusammenstellung. |
| 527 | The act's albums of two countries cannot be ordered by date. | Die Alben des Interpreten stammen aus zwei Ländern. Aus den Daten geht nicht hervor, welches zuerst erschien. |
| 528 | The act's debut LP is titled like a best-of collection. | Die erste LP des Interpreten trägt einen Titel, der nach einer Hitsammlung klingt. |
| 529 | The act's debut LP collects its earlier singles. | Die erste LP des Interpreten vereint seine früheren Singles. |
| 530 | A Discogs album master of the act may carry the song later. | Ein späteres Album des Interpreten könnte das Lied enthalten. Darauf deutet der Haupteintrag bei Discogs hin. |
| 531 | Only Discogs knows this release; MusicBrainz has none of the song as early. | Nur Discogs führt diese Veröffentlichung. Bei MusicBrainz ist keine so frühe Veröffentlichung des Lieds verzeichnet. |
| 532 | Discogs lists several singles of the song in its first year; the earliest leads. | Discogs führt für das Erscheinungsjahr des Lieds mehrere Singles auf. Die früheste hat Vorrang. |
| 533 | This album belongs to the duet's other singer, not the credited primary artist. | Das Album stammt vom anderen Mitglied des Duetts und nicht vom angegebenen Hauptinterpreten. |
| 534 | The duet's primary artist has no album that carries it. | Kein Album des Hauptinterpreten enthält das Duett. |
| 535 | An earlier album of the act is not classified yet, so the original is unproven. | Ein früheres Album des Interpreten ist noch nicht eingeordnet. Welches Album das Original ist, bleibt daher offen. |
| 536 | An earlier album of the act carries the same song. | Dasselbe Lied ist schon auf einem früheren Album des Interpreten zu finden. |
| 537 | An earlier album of the act may be the original; nothing proves this one is. | Ein früheres Album des Interpreten könnte das Original sein. Für dieses Album fehlt der Nachweis. |
| 538 | The recording first appeared on a compilation before this album. | Die Aufnahme erschien zuerst auf einer Zusammenstellung, noch vor diesem Album. |
| 539 | This edit's full take was first released as a B-side. | Die vollständige Aufnahme dieser Schnittfassung erschien zuerst als B-Seite. |
| 540 | This edit was not released in the album's era; it may be another performance. | Diese Schnittfassung erschien nicht zur Zeit des Albums. Es könnte sich um eine andere Darbietung handeln. |
| 541 | The song's only original release is the edition or collection that added it. | Als ursprüngliche Veröffentlichung des Lieds kommt nur die Ausgabe oder Sammlung infrage, auf der es hinzukam. |
| 542 | Research's first choice was flagged, so this release moved up. | Die erste Wahl der Recherche erhielt einen Warnhinweis. Dadurch rückte diese Veröffentlichung auf. |
| 543 | Research's first choice was flagged; the earliest clean release leads instead. | Die erste Wahl der Recherche erhielt einen Warnhinweis. Nun steht die früheste Veröffentlichung ohne Warnhinweis an erster Stelle. |
| 544 | This take is only on the bonus disc of a hits collection. | Diese Aufnahme ist nur auf der Bonus-Disc einer Hitsammlung zu finden. |
| 545 | The album collects the act's earlier recordings, so it is probably not the song's original album. | Das Album vereint frühere Aufnahmen des Interpreten. Es ist daher wohl nicht das Originalalbum des Lieds. |
| 546 | This is a brand-new song first released on the act's hits collection. | Dieses ganz neue Lied erschien erstmals auf der Hitsammlung des Interpreten. |
| 547 | Research's choice is a later hits, budget or reissue compilation. | Die Recherche hat eine spätere Hitsammlung, eine preisgünstige Zusammenstellung oder eine neu aufgelegte Sammlung ausgewählt. |
| 548 | The song is only a bonus or later-disc track of a much later album. | Das Lied erschien auf einem viel späteren Album nur als Bonustitel oder auf einer der weiteren Discs. |
| 549 | A long version takes the release it first appeared on. | Eine Langfassung wird der Veröffentlichung zugeordnet, auf der sie zuerst erschien. |
| 550 | The album came out much later than the song's first release. | Das Album erschien viel später als das Lied. |
| 551 | The soundtrack is credited both to the artist and to Various Artists. | Der Soundtrack ist sowohl unter dem Namen des Interpreten als auch unter „Verschiedene Interpreten“ aufgeführt. |
| 552 | The song's only albums are later collections, remakes or bonus editions. | Das Lied ist nur auf späteren Sammlungen, Neuaufnahmen oder Ausgaben mit Bonustiteln zu finden. |
| 553 | This album is a part of the act's album of the same year. | Dieses Album ist Teil eines Albums, das der Interpret im selben Jahr veröffentlicht hat. |
| 554 | The proposed album came out more than a year after the file's own release. | Das vorgeschlagene Album erschien mehr als ein Jahr nach der Veröffentlichung, von der die Datei stammt. |
| 555 | The edition is a volume of a reissue series. | Diese Ausgabe gehört zu einer Reihe von Neuauflagen. |
| 556 | No copy in your library confirms by fingerprint that this is the remix album's mix. | Kein Fingerabdruck einer Kopie in Ihrer Bibliothek bestätigt, dass dieser Mix vom Remixalbum stammt. |
| 557 | An earlier automatic approval kept the file's old album instead of this proposal. | Bei einer früheren automatischen Freigabe blieb das bisherige Album der Datei anstelle des hier vorgeschlagenen Albums erhalten. |
| 558 | An earlier automatic approval wrote the file's old compilation album instead of this proposal. | Bei einer früheren automatischen Freigabe wurde die bisherige Zusammenstellung in die Datei geschrieben und nicht das hier vorgeschlagene Album. |
| 559 | The duet's albums came out the same day. | Die Alben mit dem Duett erschienen am selben Tag. |
| 560 | The single was collected on an album more than five years later. | Die Single erschien erst mehr als fünf Jahre später auf einem Album. |
| 561 | The single and the soundtrack cannot be ordered by date. | Aus den Daten geht nicht hervor, ob zuerst die Single oder der Soundtrack erschien. |
| 562 | The song may have debuted on the compilation the file comes from. | Möglicherweise erschien das Lied erstmals auf der Zusammenstellung, von der die Datei stammt. |
| 563 | No source shows the song on the album's original tracklist. | Keine Quelle führt das Lied in der ursprünglichen Titelliste des Albums auf. |
| 564 | The release's tracklist gives this recording another song's title. | In der Titelliste der Veröffentlichung steht für diese Aufnahme der Titel eines anderen Lieds. |
| 565 | Nothing dates the edition that ties the recording to this album. | Für die Ausgabe, die diese Aufnahme mit dem Album verbindet, ist kein Datum belegt. |
| 566 | The single and a Various Artists compilation cannot be ordered by date. | Aus den Daten geht nicht hervor, ob zuerst die Single oder die Zusammenstellung verschiedener Interpreten erschien. |
| 567 | The single and the act's hits collection cannot be ordered by date. | Aus den Daten geht nicht hervor, ob zuerst die Single oder die Hitsammlung des Interpreten erschien. |
| 568 | A copy you approved sits on a Various Artists compilation, which proves no original; that copy needs another look. | Eine von Ihnen freigegebene Kopie ist einer Zusammenstellung verschiedener Interpreten zugeordnet. Das belegt keine Erstveröffentlichung. Prüfen Sie die Kopie erneut. |
| 569 | The soundtrack is credited to Various Artists; it counts as its lead act's album. | Der Soundtrack ist unter „Verschiedene Interpreten“ aufgeführt. Er zählt als Album des Hauptinterpreten. |
| 570 | The album's version has another length, so the exact version is unproven. | Die Albumfassung hat eine andere Dauer. Welche Fassung genau vorliegt, ist daher unklar. |
| 571 | A catalog dates the album differently than MusicBrainz. | Ein Katalog nennt für das Album ein anderes Datum als MusicBrainz. |
| 572 | No catalog confirms the month or day of the original date. | Kein Katalog bestätigt den Monat oder den Tag der Erstveröffentlichung. |
| 573 | This classical excerpt stays on its album only because a copy you approved sits on a Various Artists set; it waits until its original recording is matched. | Dieser Klassikausschnitt bleibt nur deshalb auf seinem Album, weil eine von Ihnen freigegebene Kopie auf einer Sammlung verschiedener Interpreten liegt. Die Entscheidung wartet, bis die Originalaufnahme zugeordnet ist. |
| 574 | The audio runs far longer than the file's header says; it may be damaged or several recordings joined. | Das Audiomaterial ist viel länger als im Dateikopf angegeben. Die Datei könnte beschädigt sein oder mehrere aneinandergefügte Aufnahmen enthalten. |
| 575 | The fingerprint's best match is another act's recording, not the one the tags name. | Der beste Treffer für den Fingerabdruck ist eine Aufnahme eines anderen Interpreten als in den Tags angegeben. |
| 576 | The proposed recording is not one the fingerprint names. | Die vorgeschlagene Aufnahme gehört nicht zu den Treffern für den Fingerabdruck. |
| 577 | The file name says “{file&#95;name}”, which disagrees with the fingerprint and the tags. | Der Dateiname „{file&#95;name}“ widerspricht dem Fingerabdruck und den Tags. |
| 578 | The file name says something else, which disagrees with the fingerprint and the tags. | Der Dateiname widerspricht dem Fingerabdruck und den Tags. |
| 579 | The fingerprint's match has no MusicBrainz recording and is far from every copy of the song in your library. | Für den Treffer zum Fingerabdruck gibt es bei MusicBrainz keine Aufnahme. Er weicht stark von allen Kopien des Lieds in Ihrer Bibliothek ab. |
| 580 | The file name says instrumental or a cappella, but the tags name the vocal song. | Der Dateiname weist auf eine Instrumental- oder A-cappella-Fassung hin, die Tags auf die gesungene Fassung. |
| 581 | The proposal looks like a much later remake of the song. | Der Vorschlag scheint eine viel spätere Neuaufnahme des Lieds zu sein. |
| 582 | The file comes from a live album, but the proposal is a studio release. | Die Datei stammt von einem Livealbum, der Vorschlag bezieht sich aber auf eine Studioveröffentlichung. |
| 583 | The file name names another song; the tags and the folder decided. | Der Dateiname nennt ein anderes Lied. Ausschlaggebend waren die Tags und der Ordnername. |
| 584 | The file name and the tags name different acts. | Der Dateiname und die Tags nennen verschiedene Interpreten. |
| 585 | This mix is close to the album version; choose the album or the mix's own release. | Dieser Mix ähnelt der Albumfassung. Wählen Sie das Album oder die eigene Veröffentlichung des Mixes. |
| 586 | The artist or title may differ. The fingerprint did not confirm this recording. | Interpret oder Titel weichen möglicherweise ab. Der Fingerabdruck hat diese Aufnahme nicht bestätigt. |
| 587 | The proposal is another version of the song than the file's own recording. | Der Vorschlag betrifft eine andere Fassung des Lieds als die in der Datei. |
| 588 | The file comes from a remix album and runs longer than the proposed recording. | Die Datei stammt von einem Remixalbum und ist länger als die vorgeschlagene Aufnahme. |
| 589 | The fingerprint and the length cannot tell the soundtrack original from its acoustic or live re-recording. | Anhand von Fingerabdruck und Dauer lässt sich das Original vom Soundtrack nicht von der akustischen oder live eingespielten Neuaufnahme unterscheiden. |
| 590 | This is a stereo copy of a song first released before stereo, so it is probably a re-recording. | Diese Stereokopie eines Lieds aus der Zeit vor der Stereotechnik ist wahrscheinlich eine Neuaufnahme. |
| 591 | The names embedded by a tagging program differ from the file and folder names. | Die von einem Tagging-Programm eingetragenen Namen weichen vom Datei- und Ordnernamen ab. |
| 592 | The file could not be fingerprinted, so it was researched from its tags alone. | Für die Datei ließ sich kein Fingerabdruck erstellen. Die Recherche stützt sich daher nur auf die Tags. |
| 593 | The proposal credits the song's composer as its performer. | Der Vorschlag nennt den Komponisten des Lieds als Interpreten. |
| 594 | The artist tag names the song's composer; the fingerprint's recording names the performer. | Das Interpreten-Tag nennt den Komponisten des Lieds. Die über den Fingerabdruck gefundene Aufnahme nennt den Interpreten. |
| 595 | The file is tagged as the band, but the song is a solo single of one of its members. | Die Tags nennen die Band, doch das Lied ist eine Solosingle eines ihrer Mitglieder. |
| 596 | The soundtrack's credit may name one act or several. | Beim Soundtrack könnten ein oder mehrere Interpreten angegeben sein. |
| 597 | Nothing tells whether this is a film soundtrack or a stage cast album. | Es ist unklar, ob es sich um einen Filmsoundtrack oder die Aufnahme einer Bühnenbesetzung handelt. |
| 598 | MusicBrainz changed this recording after the track was matched. Check the new values before you approve them. | MusicBrainz hat diese Aufnahme nach der Zuordnung des Titels geändert. Prüfen Sie die neuen Angaben, bevor Sie sie freigeben. |
| 1585 | 1 · {n} damaged source is skipped and stays in Review &gt; Damaged sources for manual review.<br>2 · {n} damaged sources are skipped and stay in Review &gt; Damaged sources for manual review. | 1 · {n} beschädigte Quelle wird übersprungen und bleibt zur manuellen Prüfung unter Prüfen &gt; Beschädigte Quellen.<br>2 · {n} beschädigte Quellen werden übersprungen und bleiben zur manuellen Prüfung unter Prüfen &gt; Beschädigte Quellen. |
| 1586 | 1 · {n} proposal has a different date. Approval uses the file's date.<br>2 · {n} proposals have a different date. Approval uses the file's date. | 1 · {n} Vorschlag hat ein abweichendes Datum. Bei der Freigabe gilt das Datum aus der Datei.<br>2 · {n} Vorschläge haben ein abweichendes Datum. Bei der Freigabe gilt das Datum aus der jeweiligen Datei. |
| 1587 | This records decisions only. It does not write any MP3 file. | Nur Ihre Entscheidungen werden gespeichert. Es wird in keine MP3-Datei geschrieben. |
| 1588 | 1 · {n} proposal has a different date. Approval uses the proposed date.<br>2 · {n} proposals have a different date. Approval uses the proposed date. | 1 · {n} Vorschlag hat ein abweichendes Datum. Bei der Freigabe gilt das vorgeschlagene Datum.<br>2 · {n} Vorschläge haben ein abweichendes Datum. Bei der Freigabe gilt das jeweils vorgeschlagene Datum. |
| 1589 | 1 · Approve {n} current metadata proposal?<br>2 · Approve {n} current metadata proposals? | 1 · {n} aktuellen Metadatenvorschlag freigeben?<br>2 · {n} aktuelle Metadatenvorschläge freigeben? |
| 1590 | 1 · {n} proposal from an unrecognized source left for individual review<br>2 · {n} proposals from an unrecognized source left for individual review | 1 · {n} Vorschlag aus unbekannter Quelle bleibt zur Einzelprüfung<br>2 · {n} Vorschläge aus unbekannter Quelle bleiben zur Einzelprüfung |
| 1591 | Every proposed change is kept back. This confirms the file as it is. It leaves Review as Up to date, and research waits until it changes. Nothing is written. | Alle vorgeschlagenen Änderungen sind ausgeschlossen. Sie bestätigen die Datei unverändert. Sie verlässt „Prüfen“ mit dem Status „Aktuell“. Die Recherche wartet, bis sich die Datei ändert. Es wird nichts geschrieben. |
| 1592 | Nothing needs to change. This confirms the file as it is. It leaves Review as Up to date, and research waits until it changes. Nothing is written. | Keine Änderung nötig. Sie bestätigen die Datei unverändert. Sie verlässt „Prüfen“ mit dem Status „Aktuell“. Die Recherche wartet, bis sich die Datei ändert. Es wird nichts geschrieben. |
| 1593 | The selected songs need no changes. Each confirmed song leaves Review as Up to date. Research waits until it changes. If something now needs changing, Review names the song it left out. | Die ausgewählten Titel brauchen keine Änderungen. Jeder bestätigte Titel verlässt „Prüfen“ mit dem Status „Aktuell“. Die Recherche wartet, bis er sich ändert. Ist inzwischen eine Änderung nötig, nennt „Prüfen“ den ausgelassenen Titel. |
| 1594 | Approve the {n} selected proposals (A). Approval writes nothing; a damaged source is approved on its own. | Die {n} ausgewählten Vorschläge freigeben (A). Bei der Freigabe wird nichts geschrieben. Beschädigte Quellen müssen Sie einzeln freigeben. |
| 1595 | Keep the {n} selected files as they are{key}: their proposals leave Review and nothing is written. | Die {n} ausgewählten Dateien unverändert lassen{key}. Die Vorschläge verschwinden aus „Prüfen“. Es wird nichts geschrieben. |
| 1596 | Nothing to change · Approve as is confirms the file and takes it out of Review; nothing is written. A cover can still be chosen first. | Keine Änderung nötig · „Unverändert freigeben“ bestätigt die Datei und entfernt sie aus „Prüfen“. Es wird nichts geschrieben. Sie können vorher noch ein Cover auswählen. |
| 1597 | Check again first. An older version of the integrity check found a problem in this file, and it could not be checked again just now, so Apply leaves it as it is. Use Tools &gt; Audio files &gt; Integrity check, then apply it again. | Zuerst erneut prüfen. Eine ältere Version der Integritätsprüfung hat ein Problem in dieser Datei gefunden. Die erneute Prüfung war gerade nicht möglich. Deshalb bleibt die Datei beim Anwenden unverändert. Wählen Sie Werkzeuge &gt; Audiodateien &gt; Integritätsprüfung und wenden Sie die Änderungen dann erneut an. |
| 1598 | Damaged sources · {damaged} of the {selected} selected files are damaged sources. A multi-row approval skips them; approve a damaged source on its own. | Beschädigte Quellen · Beschädigte Dateien in der Auswahl: {damaged} von {selected}. Bei der Freigabe mehrerer Zeilen werden sie übersprungen. Geben Sie jede beschädigte Quelle einzeln frei. |
| 1599 | Apply skipped: the file is damaged · nothing changed | Anwenden übersprungen: Datei beschädigt · nichts geändert |
| 1600 | Apply skipped: check again first · nothing changed | Anwenden übersprungen: zuerst erneut prüfen · nichts geändert |
| 1623 | By default, Full Auto uses its usual rules for the track. In Settings &gt; Automation &gt; Full Auto &gt; Advanced &gt; Stale decisions, you can also flag the track for attention or hold it for review. | Standardmäßig gelten für diesen Titel die üblichen Regeln der Vollautomatik. Unter Einstellungen &gt; Automatisierung &gt; Vollautomatik &gt; Erweitert &gt; Veraltete Entscheidungen können Sie den Titel zusätzlich markieren oder zur Prüfung zurückhalten lassen. |
| 1624 | Reconcile every track with an open decision (at most 500)? | Entscheidungen für alle Titel mit einer offenen Entscheidung abgleichen (höchstens 500)? |
| 1625 | Reconcile the {tracks} of the selected decisions? | Entscheidungen für {tracks} abgleichen? |
| 1626 | A decision is recorded as stale if the audio or kept tags changed, research no longer offers the chosen release or the written values are gone. A candidate or values decision that still fits becomes the track's manual Review approval on its current research. No file is written. | Wenn sich das Audio oder die beibehaltenen Tags geändert haben, die gewählte Veröffentlichung in der Suche fehlt oder die geschriebenen Werte fehlen, wird die Entscheidung als veraltet vermerkt. Ein passender Vorschlag oder passende Werte gelten als manuelle Freigabe für die aktuelle Suche. Keine Datei wird geschrieben. |
| 1682 | The edition is longer than 40 characters, so it is left out. | Die Ausgabe ist länger als 40 Zeichen und entfällt daher. |
| 1684 | Two versions of this album share one folder. Give them different album titles to keep them apart. | Zwei Versionen dieses Albums teilen sich einen Ordner. Geben Sie ihnen unterschiedliche Albumtitel, um sie getrennt abzulegen. |
| 1687 | Another album is called "{album}", so the edition is left out. | Ein anderes Album heißt „{album}“. Daher entfällt die Ausgabe. |
| 1688 | Another album is called "{album}", so the release type is left out. | Ein anderes Album heißt „{album}“. Daher entfällt die Veröffentlichungsart. |
| 1689 | Some details are left out because another album is called "{album}". | Einige Angaben entfallen, da ein anderes Album „{album}“ heißt. |
| 1704 | The release labels would make the path too long. | Mit den Angaben zur Veröffentlichung wäre der Pfad zu lang. |
| 1800 | Undo is possible. The originals are kept (about {size} on {drive}). | Die Änderung kann rückgängig gemacht werden. Die Originale bleiben erhalten (etwa {size} auf {drive}). |
| 1802 | Disc title from approved MusicBrainz release {release}. | CD-Titel aus der bestätigten MusicBrainz-Ausgabe {release}. |
| 1803 | 1 · Add {n} disc title from an approved MusicBrainz release.<br>2 · Add {n} disc titles from approved MusicBrainz releases. | 1 · {n} CD-Titel aus einer bestätigten MusicBrainz-Ausgabe ergänzen.<br>2 · {n} CD-Titel aus bestätigten MusicBrainz-Ausgaben ergänzen. |
| 1804 | 1 · The disc title stays as it is in {n} file. See How this is done.<br>2 · Disc titles stay as they are in {n} files. See How this is done. | 1 · Der CD-Titel bleibt in {n} Datei unverändert. Siehe „So funktioniert es“.<br>2 · Die CD-Titel bleiben in {n} Dateien unverändert. Siehe „So funktioniert es“. |
| 1805 | The file may already have a disc title. BeatNeat leaves it alone. | Die Datei enthält möglicherweise schon einen CD-Titel. BeatNeat lässt ihn unverändert. |
| 1806 | The saved track list is incomplete. Research the song again to get the disc title. | Die gespeicherte Titelliste ist unvollständig. Suchen Sie erneut nach Informationen zu diesem Lied, um den CD-Titel zu erhalten. |
| 1807 | Disc titles are not supported for this file format or tag version. | Dieses Dateiformat oder diese Tag-Version unterstützt keine CD-Titel. |
| 1808 | The title of disc {disc} isn't known, so it stays empty. | Der Titel von CD {disc} ist unbekannt. Das Feld bleibt leer. |
| 1810 | No disc title added. The song or its position could not be matched to the approved release. | Kein CD-Titel ergänzt. Der Titel oder seine Position ließ sich der bestätigten Ausgabe nicht zuordnen. |
| 1811 | Full Auto can fill missing disc titles from approved MusicBrainz releases only when writing other tag changes. When the album or disc changes, the old disc title is cleared even if no new title is known. | Die Vollautomatik kann fehlende CD-Titel aus bestätigten MusicBrainz-Ausgaben ergänzen, wenn sie auch andere Tags ändert. Bei einem Wechsel des Albums oder der CD entfällt der alte CD-Titel, auch wenn kein neuer bekannt ist. |
| 1812 | An older tag or several possible disc titles are kept. | Ein älterer Tag oder mehrere mögliche CD-Titel bleiben erhalten. |
| 1853 | Artist sort | Sortiername des Interpreten |
| 1854 | Album artist sort | Sortiername des Albuminterpreten |
| 1855 | Sort names come from the approved MusicBrainz release. | Die Sortiernamen stammen von der bestätigten MusicBrainz-Veröffentlichung. |
| 1856 | No sort names added. {reason} | Keine Sortiernamen ergänzt. {reason} |
| 1857 | Both names are already filled. | Beide Namen sind bereits eingetragen. |
| 1858 | Sort names are not supported for this file. | Diese Datei unterstützt keine Sortiernamen. |
| 1859 | Research this song first. | Recherchieren Sie diesen Titel zuerst. |
| 1860 | The saved credits do not match a single artist for this song. | Die gespeicherten Angaben passen zu keinem eindeutigen Interpreten für diesen Titel. |
| 1861 | Songs with a skipped sort name · {count}. See the steps for details. | Titel mit mindestens einem übersprungenen Sortiernamen · {count}. Einzelheiten finden Sie unter den Schritten. |
| 1862 | Full Auto fills empty artist and album artist sort names from the approved MusicBrainz release only when the artist ID matches. If an artist changes, the old sort name is cleared even if no new one is known. | Die Vollautomatik ergänzt fehlende Sortiernamen für Interpret und Albuminterpret aus der bestätigten MusicBrainz-Veröffentlichung nur bei passender Interpreten-ID. Bei einem Wechsel des Interpreten entfällt der alte Sortiername, auch wenn kein neuer bekannt ist. |
| 1863 | No release was approved. | Es wurde keine Veröffentlichung bestätigt. |
| 1864 | Already filled. | Bereits eingetragen. |
| 1865 | A joint credit has no single sort name. | Für mehrere zusammen genannte Interpreten gibt es keinen gemeinsamen Sortiernamen. |
| 1866 | The name differs from the saved artist credit. | Der Name weicht von der gespeicherten Interpretenangabe ab. |
| 1867 | This artist is credited under another name. | Dieser Interpret ist unter einem anderen Namen angegeben. |
| 1868 | The artist IDs do not match one artist. | Die Interpreten-IDs gehören nicht zu einem einzigen Interpreten. |
| 1869 | Needs research first. No saved artist ID. | Zuerst recherchieren. Es ist keine Interpreten-ID gespeichert. |
| 1870 | Needs research first. No matching artist ID. | Zuerst recherchieren. Keine passende Interpreten-ID gefunden. |
| 1871 | Needs research first. No saved main name. | Zuerst recherchieren. Der Hauptname ist nicht gespeichert. |
| 1872 | Needs research first. No usable sort name. | Zuerst recherchieren. Kein brauchbarer Sortiername gefunden. |
| 1873 | The old Various Artists sort name is cleared. | Der bisherige Sortiername „Various Artists“ wird entfernt. |
| 1874 | MusicBrainz couldn't be reached. | MusicBrainz war nicht erreichbar. |
| 1875 | An older tag or several possible sort names are kept. | Ein älterer Tag oder mehrere mögliche Sortiernamen bleiben erhalten. |
| 1950 | Find and fix garbled letters in Review | Zeichenfehler in der Prüfung finden und korrigieren |
| 1951 | Fix garbled letters… | Zeichenfehler korrigieren… |
| 1952 | Check up to 256 songs against saved research. Untick any change you want to leave out. | Bis zu 256 Titel mit gespeicherten Rechercheergebnissen vergleichen. Wählen Sie unerwünschte Änderungen ab. |
| 1953 | Fix garbled letters | Zeichenfehler korrigieren |
| 1954 | The saved research for this song writes the name this way. | In den gespeicherten Rechercheergebnissen zu diesem Titel steht der Name so. |
| 1956 | Checking saved research… | Gespeicherte Rechercheergebnisse werden geprüft… |
| 1959 | Letters fixed. You can undo this change in Activity. | Zeichen korrigiert. Unter „Aktivität“ können Sie die Änderung rückgängig machen. |
| 1960 | No letters changed. | Keine Zeichen geändert. |
| 1961 | Choose 1 to 256 current proposals and check the letters again. | Wählen Sie 1 bis 256 aktuelle Vorschläge und prüfen Sie die Zeichen erneut. |
| 1962 | The saved research proves no change to the letters in the unlocked fields. | Die Recherche belegt keine Zeichenfehler in den freigegebenen Feldern. |
| 1964 | The saved research for each song spells the names this way. | Die gespeicherten Rechercheergebnisse zu jedem Titel bestätigen diese Schreibweisen. |
| 1966 | Tick at least one change. | Markieren Sie mindestens eine Änderung. |
| 1970 | Garbled letters | Zeichenfehler |
| 1971 | Saved research proves how to repair the letters in at least one unlocked field. | Die gespeicherte Recherche belegt die richtige Schreibweise für mindestens ein nicht gesperrtes Feld. |
| 1972 | Checking saved research for garbled letters… | Gespeicherte Recherche wird auf Zeichenfehler geprüft… |
| 1973 | Could not check for garbled letters. Reload Review to try again. | Zeichenfehler konnten nicht geprüft werden. Laden Sie die Prüfliste erneut. |
| 1974 | Garbled letters repaired | Zeichenfehler korrigiert |
| 1975 | Garbled letter repair undone | Zeichenkorrektur rückgängig gemacht |
| 1976 | Wait for Fix garbled letters to finish. | Warten Sie, bis die Zeichenkorrektur abgeschlossen ist. |
| 2122 | Separate artists | Einzelne Interpreten |
| 2123 | From the approved MusicBrainz recording. | Aus der bestätigten MusicBrainz-Aufnahme. |
| 2124 | The separate artists belong to the previous credit. | Die einzelnen Interpreten gehören zur bisherigen Interpretenangabe. |
| 2125 | The existing list of artists is kept. | Die vorhandene Interpretenliste bleibt erhalten. |
| 2126 | Already filled. | Bereits ausgefüllt. |
| 2127 | Needs research first. The complete recording credit is missing. | Zuerst recherchieren. Für die Aufnahme fehlt die vollständige Interpretenangabe. |
| 2128 | Separate artists are not supported for this file. | Für diese Datei lassen sich die Interpreten nicht einzeln speichern. |
| 2129 | The artist credit or IDs do not match the approved recording. | Die Interpretenangabe oder die IDs stimmen nicht mit der bestätigten Aufnahme überein. |
| 2130 | Only collaborations need a separate list. | Nur bei mehreren Interpreten ist eine eigene Liste nötig. |
| 2131 | This file's tag version can't hold a list that servers read. Nothing was added. | Die Tag-Version dieser Datei kann keine Liste speichern, die Server lesen können. Es wurde nichts hinzugefügt. |
| 2132 | An older tag or several possible credits are kept. | Ein älterer Tag oder mehrere mögliche Interpretenangaben bleiben erhalten. |
| 2133 | Replace the previous credit's separate artists. | Die einzelnen Interpreten der bisherigen Angabe werden ersetzt. |
| 2134 | {main} is credited as {name}. | {main} wird als {name} genannt. |
| 2135 | MusicBrainz artist IDs | MusicBrainz-Interpreten-IDs |
| 2136 | Separate artists · Lists changed {changed} · Left as they are {kept} | Einzelne Interpreten · Geänderte Listen {changed} · Unverändert {kept} |
| 2137 | When writing other tags, Full Auto can add the separate artists of an approved song credit. If the credit changes, a list matching the previous names and IDs can be replaced or removed. The original file is kept in either case. Other existing artist lists stay as they are. | Wenn die Vollautomatik andere Tags schreibt, kann sie die Interpreten einer bestätigten Angabe einzeln speichern. Ändert sich die Angabe, kann die Vollautomatik eine Liste ersetzen oder entfernen, die den bisherigen Namen und IDs entspricht. In beiden Fällen bleibt die Originaldatei erhalten. Andere Listen bleiben unverändert. |
| 2138 | With database history only, additions cannot be undone unless the original is kept for another change. | Bei reinem Datenbankverlauf lassen sich Ergänzungen nur rückgängig machen, wenn das Original wegen einer anderen Änderung aufbewahrt wird. |
| 2139 | Separate artists stay as they are: {names} | Die einzelnen Interpreten bleiben unverändert: {names} |
| 2143 | The credit changed since your approval. | Die Interpretenangabe hat sich seit Ihrer Freigabe geändert. |
| 2144 | The guest is in the title, by your setting. | Gemäß Ihrer Einstellung steht der Gast im Titel. |
| 2145 | The artist credit cannot be stored as a separate list. | Die Interpretenangabe lässt sich nicht als eigene Liste speichern. |
| 2146 | You kept the artist, so the list stays as it is. | Sie haben den Interpreten beibehalten. Die Liste bleibt unverändert. |
| 2147 | MusicBrainz has no ID for one of the artists. | Für einen der Interpreten fehlt die MusicBrainz-ID. |
| 2148 | Another tag in the file also holds the artist. | Ein weiterer Tag in der Datei enthält ebenfalls den Interpreten. |
| 2149 | The old list was removed. This file's tag version can't hold a new one. | Die alte Liste wurde entfernt. Die Tag-Version dieser Datei kann keine neue Liste speichern. |
| 2160 | Conductor | Dirigent |
| 2161 | One conductor on the approved MusicBrainz recording. | MusicBrainz nennt für die freigegebene Aufnahme genau einen Dirigenten. |
| 2162 | Needs research first. No current performance credits for this recording. | Zuerst ist eine Recherche nötig. Für diese Aufnahme fehlen aktuelle Angaben zu den Mitwirkenden. |
| 2163 | MusicBrainz lists no conductor for this recording. | MusicBrainz nennt für diese Aufnahme keinen Dirigenten. |
| 2164 | The file already has a conductor. | Die Datei enthält bereits eine Angabe zum Dirigenten. |
| 2165 | Check the recording and conductor credits in Review. | Kontrollieren Sie in der Überprüfung die Aufnahme und die Angaben zum Dirigenten. |
| 2166 | This file does not support a conductor tag. | Diese Datei unterstützt kein Tag für den Dirigenten. |
| 2167 | Left out by Only songs I approved myself. | Durch „Nur Titel, die ich selbst freigegeben habe“ ausgeschlossen. |
| 2168 | Full Auto found the work, but not exactly this recording. | Die Vollautomatik hat das Werk gefunden, konnte aber die genaue Aufnahme nicht bestätigen. |
| 2169 | The audio fingerprint confirms the recording chosen by Full Auto. | Der Audiofingerabdruck bestätigt die von der Vollautomatik gewählte Aufnahme. |
| 2170 | The position on the release confirms the recording chosen by Full Auto. | Die Position auf der Veröffentlichung bestätigt die von der Vollautomatik gewählte Aufnahme. |
| 2171 | No linked work. | Kein Werk verknüpft. |
| 2172 | MusicBrainz recording | MusicBrainz-Aufnahme |
| 2173 | Conductor · Added {changed} · Left as they are {kept} | Dirigent · Ergänzt {changed} · Unverändert {kept} |
| 2180 | At least two conductors are credited on this recording. Check it in Review. | Für diese Aufnahme sind mindestens zwei Dirigenten angegeben. Kontrollieren Sie die Aufnahme in der Überprüfung. |
| 2181 | The file already has a conductor in another field ({field}). | Die Datei enthält bereits eine Angabe zum Dirigenten in einem anderen Feld ({field}). |
| 2182 | This recording is a medley. Check the conductor in Review. | Diese Aufnahme ist ein Medley. Kontrollieren Sie den Dirigenten in der Überprüfung. |
| 2183 | The credit may cover only part of the recording. Check it in Review. | Die Angabe gilt möglicherweise nur für einen Teil der Aufnahme. Kontrollieren Sie sie in der Überprüfung. |
| 2184 | The conductor has a special role, such as guest or assistant. Check it in Review. | Der Dirigent hat eine besondere Rolle, etwa als Gast oder Assistent. Kontrollieren Sie die Angabe in der Überprüfung. |
| 2185 | At least two spellings in your library match this conductor. Choose one in Artist name spellings. | In Ihrer Bibliothek gibt es mindestens zwei Schreibweisen für diesen Dirigenten. Wählen Sie unter „Schreibweisen von Interpreten“ eine davon aus. |
| 2186 | This recording has at least two linked works. Check the conductor in Review. | Mit dieser Aufnahme sind mindestens zwei Werke verknüpft. Kontrollieren Sie den Dirigenten in der Überprüfung. |
| 2200 | After this Undo, {songs} will stay in {folder} without {picture}. | Nach dem Rückgängigmachen ist der Ordner {folder} ohne {picture}. Das betrifft {songs}. |
| 2201 | The picture is still in {folder}. | Das Bild ist noch in {folder}. |
| 2202 | MusicBrainz no longer has this recording. Check the song's identification in Review. | MusicBrainz führt diese Aufnahme nicht mehr. Prüfen Sie die Zuordnung des Titels in der Überprüfung. |
| 2203 | Songs whose recording is no longer at MusicBrainz: {n} | Titel, deren Aufnahme bei MusicBrainz fehlt: {n} |
| 2210 | MusicBrainz credits the same conductor more than once. Check the recording in Review. | MusicBrainz nennt denselben Dirigenten mehrmals. Kontrollieren Sie die Aufnahme in der Überprüfung. |
| 2211 | This approval specifies exact tag values. It cannot supply a conductor. | Diese Freigabe legt genaue Tag-Werte fest. Der Dirigent lässt sich daraus nicht ableiten. |
| 2233 | The picture goes back to {folder}. | Das Bild kommt zurück in {folder}. |
| 3532 | its original, at {path} | ihr Original unter {path} |
| 3533 | made by Apply | beim Anwenden erstellt |
| 3534 | 1 · {n} skipped proposal waits again<br>2 · {n} skipped proposals wait again | 1 · {n} übersprungener Vorschlag wartet wieder<br>2 · {n} übersprungene Vorschläge warten wieder |
| 4140 | Choose a song | Wähle einen Titel |
| 4141 | Here you see what would change, old beside new, and decide. | Vergleiche die bisherigen und neuen Werte und entscheide. |
| 4142 | Start with the first | Mit dem ersten beginnen |
| 4143 | Up and Down walk through the list | Mit ↑ und ↓ durch die Liste gehen |
| 4152 | Match confidence {score} | Übereinstimmung {score} |
| 4153 | becomes {title} | wird zu {title} |
| 4155 | Show all tags | Alle Tags anzeigen |
| 4156 | Hide unchanged tags | Unveränderte Tags ausblenden |
| 4157 | {n} unchanged | {n} unverändert |
| 4158 | Cover now | Bisheriges Cover |
| 4159 | Compare large | Groß vergleichen |
| 4163 | in the file | in der Datei |
| 4164 | Chosen file | Gewählte Datei |
| 4166 | Chosen link | Gewählter Link |
| 4250 | Which song has which cover | Welches Lied hat welches Cover? |
| 4251 | See the covers | Cover ansehen |
| 4252 | 1 · This album has {n} cover<br>2 · This album has {n} different covers | 1 · Dieses Album hat {n} Cover<br>2 · Dieses Album hat {n} verschiedene Cover |
| 4253 | 1 · {n} song<br>2 · {n} songs | 1 · {n} Lied<br>2 · {n} Lieder |
| 4254 | Back to the list | Zurück zur Liste |
| 4255 | Album {index} of {total} | Album {index} von {total} |
| 4256 | Previous album | Voriges Album |
| 4257 | Next album | Nächstes Album |
| 4258 | No cover | Kein Cover |
| 4259 | Not checked | Nicht geprüft |
| 4264 | Saving your cover choices… | Deine Coverwahl wird gespeichert… |
| 4265 | Cover choice saved. No files changed. | Coverwahl gespeichert. Keine Datei geändert. |
| 4266 | Could not save this choice. Check the album and try again. | Die Auswahl konnte nicht gespeichert werden. Prüfe das Album und versuche es erneut. |
| 4268 | Turn on saving reviewed covers in Settings first. | Schalte zuerst in den Einstellungen das Speichern geprüfter Cover ein. |
| 4269 | Chosen in Review for this album. | In der Prüfung für dieses Album gewählt. |
| 4270 | Keep the current covers on this album. | Die aktuellen Cover dieses Albums behalten. |
| 4271 | Check all covers in Albums first. | Prüfe zuerst alle Cover unter Alben. |
| 4272 | Could not check this album. Go back to the list and try again. | Album konnte nicht geprüft werden. Geh zur Liste zurück und versuche es erneut. |
| 4273 | The selection changed. Choose again. | Die Auswahl hat sich geändert. Wähle erneut. |
| 4274 | Choose an album with up to 256 songs. | Wähle ein Album mit bis zu 256 Liedern. |

#### Bibliothek

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 599 | Its main cover is small: search for a larger one with Write a cover. Nothing is written until you confirm. | Das Hauptcover ist klein. Suchen Sie mit „Cover schreiben“ ein größeres. Erst nach Ihrer Bestätigung wird geschrieben. |
| 600 | Write the album's main cover (the picture most of its tracks carry) to its odd tracks, after you look at it in the write confirmation. | Schreibt das Hauptcover des Albums, das die meisten Titel enthalten, auch in die abweichenden Titel. Sie sehen es vorher im Bestätigungsdialog. |
| 601 | Select at most {max} Mixed covers albums at a time. | Wählen Sie höchstens {max} Alben mit verschiedenen Covern gleichzeitig aus. |
| 602 | None of the selected albums is Mixed covers. | Keines der ausgewählten Alben enthält verschiedene Cover. |
| 603 | Write a cover reviews up to {max} tracks at a time. Show the tracks in Library and choose a smaller selection. | „Cover schreiben“ prüft bis zu {max} Titel gleichzeitig. Zeigen Sie die Titel in der Bibliothek an und wählen Sie weniger aus. |
| 604 | At most {max} files move to the Recycle Bin at a time; these albums hold {count}. | Höchstens {max} Dateien können gleichzeitig in den Papierkorb verschoben werden. Diese Alben enthalten {count}. |
| 605 | Its most common pictures tie: the write confirmation shows them side by side and writes the one you pick to the tracks that do not carry it. | Mehrere Bilder sind gleich häufig. Sie sehen sie bei der Schreibbestätigung nebeneinander. Das gewählte Bild wird in die Titel geschrieben, denen es fehlt. |
| 606 | Wait for the album covers being written. | Warten Sie, bis die Albumcover geschrieben sind. |
| 607 | A cover chosen in Review waits to be written ({tracks}); the files keep their previous cover | Ein unter „Prüfen“ ausgewähltes Cover wartet auf das Schreiben ({tracks}). Die Dateien behalten ihr bisheriges Cover. |
| 608 | Write each selected Mixed covers album's main cover to its odd tracks, after you look at every cover and track in one write confirmation. | Schreibt bei ausgewählten Alben mit verschiedenen Covern jeweils das Hauptcover in die abweichenden Titel. Sie prüfen vorher alle Cover und Titel in einer gemeinsamen Bestätigung. |
| 609 | Choose a Recovery folder in Settings &gt; Backups and recovery &gt; Backups and Undo before Full Auto Process. | Wählen Sie vor der Vollautomatik einen Wiederherstellungsordner unter Einstellungen &gt; Backups und Wiederherstellung &gt; Backups und Rückgängig. |
| 610 | A Full Auto Process batch is already active. | Ein vollautomatischer Stapel läuft bereits. |
| 611 | Enable artwork embedding in Settings &gt; Covers and art &gt; Writing covers before Full Auto Process. | Aktivieren Sie vor der Vollautomatik das Einbetten von Covern unter Einstellungen &gt; Cover und Bilder &gt; Cover schreiben. |
| 612 | For the selected tracks, BeatNeat chooses the best cover, approves the best proposals and writes the changes, with a backup of each file and Undo in Activity. Process to approval can run beside it with other songs. | Für die ausgewählten Titel wählt BeatNeat das beste Cover, gibt die besten Vorschläge frei und schreibt die Änderungen, mit einer Sicherung jeder Datei und „Rückgängig“ unter „Aktivität“. „Bis zur Freigabe“ kann gleichzeitig mit anderen Titeln laufen. |
| 614 | Full Auto is disabled. Click to see which settings it needs. | Die Vollautomatik ist ausgeschaltet. Klicken Sie hier, um die nötigen Einstellungen zu sehen. |
| 615 | Enable Online Lookup in Settings &gt; Identification and research &gt; Online sources before Full Auto Process. | Aktivieren Sie vor der Vollautomatik die Online-Suche unter Einstellungen &gt; Erkennung und Recherche &gt; Online-Quellen. |
| 616 | Full Auto Process is unavailable in Safe Mode because it changes files. | Die Vollautomatik ändert Dateien und ist deshalb im abgesicherten Modus nicht verfügbar. |
| 617 | Select one or more tracks in Library to run Full Auto Process. | Wählen Sie in „Bibliothek“ mindestens einen Titel für die Vollautomatik aus. |
| 618 | Disabled by default. Enable Full Auto Process in Settings &gt; Automation &gt; Full Auto to let BeatNeat select artwork, approve proposals, and apply verified file changes. | Standardmäßig aus. Aktivieren Sie die Vollautomatik unter Einstellungen &gt; Automatisierung &gt; Vollautomatik, damit BeatNeat Cover auswählt, Vorschläge freigibt und geprüfte Änderungen anwendet. |
| 619 | Cancel the paused job on the background server: its progress is discarded. It asks first. | Den pausierten Auftrag auf dem Hintergrundserver nach Bestätigung abbrechen. Der Fortschritt geht verloren. |
| 620 | Open Write a cover for this album's files: search, an image file or address, a stored cover or a stand-in. Nothing is written until you confirm. | Öffnet „Cover schreiben“ für die Dateien dieses Albums. Nutzen Sie die Suche, eine Bilddatei, eine Adresse, ein gespeichertes Cover oder einen Ersatz. Erst nach Ihrer Bestätigung wird geschrieben. |
| 621 | Find files BeatNeat wrote that hold a copied ID3v1 comment, and preview and confirm removing exactly those frames. | Von BeatNeat geschriebene Dateien mit kopierten ID3v1-Kommentaren finden. Nur das Entfernen dieser Felder vorab prüfen und bestätigen. |
| 622 | Paused on the background server. Continue goes on from where it paused, or Start over cancels it and starts again. | Auf dem Hintergrundserver pausiert. „Fortsetzen“ macht an derselben Stelle weiter. „Von vorn“ bricht ab und startet neu. |
| 623 | Convert the selected tracks, a folder or the filtered Library to another audio format, with a preview first (WAV and SHN to FLAC is one of its presets). A FLAC from a lossless source is kept only after its decoded audio is proven identical to the original's; originals move to the recovery folder when Settings &gt; Audio and formats &gt; Formats and conversion &gt; Converted originals says so. Pause, Continue and Cancel work as for every long job, and Undo is available. | Auswahl, Ordner oder gefilterte Bibliothek nach Vorschau konvertieren, etwa WAV und SHN in FLAC. Bei verlustfreien Quellen wird FLAC nur bei identischem dekodiertem Ton behalten. Ob Originale in den Wiederherstellungsordner kommen, regeln die Einstellungen unter Audio und Formate &gt; Formate und Konvertierung &gt; Konvertierte Originale. Pausieren, Fortsetzen, Abbrechen und Rückgängig sind verfügbar. |
| 624 | Replace or restore the file from a known-good source before fingerprinting. | Ersetzen Sie die Datei vor dem Erstellen des Fingerabdrucks durch eine zuverlässige Kopie oder stellen Sie sie wieder her. |
| 625 | Find files BeatNeat wrote whose credits an earlier write dropped or joined, and preview and confirm writing them back exactly. | Von BeatNeat geschriebene Dateien mit entfernten oder zusammengefassten Mitwirkenden finden. Die genaue Wiederherstellung vorab prüfen und bestätigen. |
| 626 | A saved integrity check found damage in the current source. | Eine gespeicherte Integritätsprüfung hat Schäden an der aktuellen Quelldatei festgestellt. |
| 627 | Give each selected MP3 whose header shows players a wrong playing time a correct header. The sound stays the same, and BeatNeat checks that. The original goes to the recovery folder, and Undo is in Activity. | Jeder ausgewählten MP3-Datei, deren Header Playern eine falsche Spieldauer nennt, einen richtigen Header geben. Der Ton bleibt gleich, und BeatNeat prüft das. Das Original kommt in den Wiederherstellungsordner. „Rückgängig“ finden Sie unter „Aktivität“. |
| 628 | 1 · Narrow the selection to {n} track or fewer, or raise Maximum tracks per tag edit in Settings.<br>2 · Narrow the selection to {n} tracks or fewer, or raise Maximum tracks per tag edit in Settings. | 1 · Wählen Sie höchstens {n} Titel aus oder erhöhen Sie in den Einstellungen die Höchstzahl der Titel je Tag-Bearbeitung.<br>2 · Wählen Sie höchstens {n} Titel aus oder erhöhen Sie in den Einstellungen die Höchstzahl der Titel je Tag-Bearbeitung. |
| 629 | Could not turn on the tag editor. Check Settings. | Der Tag-Editor konnte nicht aktiviert werden. Prüfen Sie die Einstellungen. |
| 630 | Select the tracks whose tags you want to edit. | Wählen Sie die Titel aus, deren Tags Sie bearbeiten möchten. |
| 631 | Export stopped. Choose a file format or a filename ending in .csv, .json or .m3u8. Nothing was written. | Export gestoppt. Wählen Sie ein Dateiformat oder einen Dateinamen mit der Endung .csv, .json oder .m3u8. Es wurde nichts geschrieben. |
| 632 | Export failed: Plex's plays couldn't be read just now. | Export fehlgeschlagen. Die Plex-Wiedergaben konnten gerade nicht gelesen werden. |
| 633 | Export stopped. The path privacy choice is unclear. Nothing was written. | Export gestoppt. Die Auswahl zum Pfadschutz ist nicht eindeutig. Es wurde nichts geschrieben. |
| 634 | Files whose damage a tag write can't fix: an MP4 that was cut off, no MPEG audio, or an unreadable bit rate or length. BeatNeat never writes them automatically. | Dateien mit Schäden, die sich durch das Schreiben von Tags nicht beheben lassen: eine abgeschnittene MP4-Datei, kein MPEG-Audio oder eine unlesbare Bitrate oder Länge. BeatNeat schreibt sie nie automatisch. |
| 635 | Files with a video track (a music video saved as an MP4, M4A or WMA file). Duplicates leaves them out: they are never grouped, kept or removed as copies of a song. | Dateien mit einer Videospur, etwa Musikvideos im Format MP4, M4A oder WMA. Die Duplikatsuche lässt sie aus. Sie werden nie als Kopien eines Titels gruppiert, behalten oder entfernt. |
| 636 | {label} · Repair duration header (or Full Auto, as set in Backups and recovery) rewrites the header; the audio does not change. | {label} · Die Reparatur der Dauerangabe oder die Vollautomatik gemäß „Sicherungen und Wiederherstellung“ schreibt den Header neu. Der Ton bleibt unverändert. |
| 637 | {label} · Repair Frames (or Full Auto, as set in Backups and recovery) trims the cut-short last frame. | {label} · Die Frame-Reparatur oder die Vollautomatik gemäß „Sicherungen und Wiederherstellung“ entfernt den unvollständigen letzten Frame. |
| 638 | Find Folder.jpg and Windows Media Player AlbumArt images that Plex shows as the poster of every album in a mixed-album folder; preview their move to the recovery folder (Undo available) and repair the Plex posters. | Folder.jpg und AlbumArt-Bilder von Windows Media Player finden, die Plex für alle Alben eines gemischten Ordners anzeigt. Das Verschieben in den Wiederherstellungsordner vorab ansehen und die Plex-Poster reparieren. Rückgängig verfügbar. |
| 639 | Safe Mode does not permit media-file changes. | Im abgesicherten Modus sind Änderungen an Mediendateien gesperrt. |
| 640 | Compare these tracks with Plex and update the fields that differ; files are not changed. | Diese Titel mit Plex vergleichen und abweichende Felder aktualisieren. Dateien bleiben unverändert. |
| 641 | Select at most {max} tracks to sync at a time. | Wählen Sie höchstens {max} Titel auf einmal zum Synchronisieren aus. |
| 642 | Find files whose content is another format than their extension, and preview and confirm renaming each to its content's extension in the same folder (Undo available). | Dateien finden, deren Inhalt nicht zur Dateiendung passt. Die Umbenennung im selben Ordner mit der passenden Endung vorab prüfen und bestätigen. Rückgängig verfügbar. |
| 643 | Open Repair MP4 containers in Tools for the selected files: an M4A whose container size still counts a video track a downloader removed gets the right size. Every audio sample, tag and cover stays; preview first, Undo in Activity. | MP4-Reparatur unter Werkzeuge öffnen. Bei M4A-Dateien, deren Containergröße eine entfernte Videospur mitzählt, die Größe korrigieren. Ton, Tags und Cover bleiben erhalten. Zuerst Vorschau, Rückgängig unter Aktivität. |
| 644 | Find artists spelled more than one way, choose each one's canonical spelling, and preview and confirm writing it to the tags, renaming the files and syncing Plex. | Namensvarianten finden und eine einheitliche Schreibweise wählen. Vor dem Bestätigen Tag-Änderungen, Umbenennungen und Plex-Synchronisierung vorab prüfen. |
| 645 | A later scan found a change that BeatNeat didn't make. | Ein späterer Scan hat eine Änderung gefunden, die nicht von BeatNeat stammt. |
| 646 | Some songs are already being checked for approval. Choose other songs to run both jobs at once. | Einige Titel werden bereits zur Freigabe geprüft. Wähle andere Titel, um beide Aufträge gleichzeitig auszuführen. |
| 647 | Select up to 500 scanned tracks. | Wählen Sie bis zu 500 gescannte Titel aus. |
| 648 | Find Plex artists that list the same album more than once, review each group's cause and proposal, and preview and confirm merging the duplicates into one album in Plex. | Interpreten mit mehrfach gelistetem Album in Plex finden. Ursache und Vorschlag je Gruppe prüfen, die Zusammenführung vorab ansehen und bestätigen. |
| 649 | Find Plex artist items whose title is another spelling of their artist, that hold another act's tracks or several acts, and preview and confirm the repair in Plex. Undo puts titles and matches back. | Abweichende Schreibweisen, falsch zugeordnete Titel und vermischte Interpreten finden. Die Korrektur in Plex vorab prüfen und bestätigen. Rückgängig stellt Namen und Zuordnungen wieder her. |
| 650 | A Plex synchronization is already active. | Eine Plex-Synchronisierung läuft bereits. |
| 651 | Select tracks in Library to sync with Plex. | Wählen Sie in „Bibliothek“ Titel aus, die mit Plex synchronisiert werden sollen. |
| 652 | Compare the selected tracks with Plex, update what differs there and check it. No music file changes. | Die ausgewählten Titel mit Plex vergleichen, dort Abweichungen aktualisieren und das Ergebnis prüfen. Keine Musikdatei ändert sich. |
| 653 | Startup recovery is running: changes wait until it has finished. Try again in a moment. | Die Wiederherstellung beim Start läuft. Änderungen müssen warten. Versuchen Sie es gleich noch einmal. |
| 654 | Read-only: startup recovery failed, so this window changes nothing. Close BeatNeat and start it again. | Nur Lesen. Die Wiederherstellung beim Start ist fehlgeschlagen. Dieses Fenster ändert nichts. Schließen Sie BeatNeat und starten Sie es neu. |
| 655 | Find files BeatNeat wrote whose MusicBrainz release identifiers still name another album, and preview and confirm writing the chosen release's identifiers. | Von BeatNeat geschriebene Dateien finden, deren MusicBrainz-IDs noch auf ein anderes Album verweisen. Die IDs der gewählten Veröffentlichung vor dem Schreiben prüfen und bestätigen. |
| 656 | Preview the selected files and their recovery destinations before confirming. | Vor der Bestätigung die ausgewählten Dateien und ihre Wiederherstellungsziele anzeigen. |
| 657 | Take the selected folder or file off this list. No file is changed or moved. | Den ausgewählten Ordner oder die Datei aus dieser Liste entfernen. Dateien werden weder geändert noch verschoben. |
| 658 | The files selected in Apply are renamed, not those selected in Library. | Umbenannt werden die in „Anwenden“ ausgewählten Dateien, nicht die in „Bibliothek“ ausgewählten. |
| 659 | Choose a backup directory in Settings &gt; Backups and recovery before renaming files. | Wählen Sie vor dem Umbenennen einen Sicherungsordner unter Einstellungen &gt; Sicherungen und Wiederherstellung. |
| 660 | Select files in Apply. If none is selected there, the tracks selected in Library are used. | Wählen Sie in „Anwenden“ Dateien aus. Ist dort nichts ausgewählt, gelten die in „Bibliothek“ ausgewählten Titel. |
| 661 | Choose a filename or folder naming format in Settings &gt; Tags and names first. | Wählen Sie zuerst unter Einstellungen &gt; Tags und Namen ein Format für Datei- oder Ordnernamen. |
| 662 | One rename takes up to 256 files. | Ein Umbenennen umfasst bis zu 256 Dateien. |
| 663 | {precedence} Preview the new names from the saved naming format, then confirm. Only the names change, and Undo puts them back. | {precedence} Sehen Sie sich die neuen Namen nach dem gespeicherten Namensformat in der Vorschau an und bestätigen Sie dann. Nur die Namen ändern sich, und „Rückgängig“ stellt sie wieder her. |
| 664 | Filename updates are disabled in Safe Mode. | Im abgesicherten Modus sind Umbenennungen deaktiviert. |
| 665 | Nothing is selected in Apply, so the tracks selected in Library are renamed. | In „Anwenden“ ist nichts ausgewählt. Deshalb werden die in „Bibliothek“ ausgewählten Titel umbenannt. |
| 666 | Preview the new names from the saved naming format, then confirm. Only the names change, and Undo puts them back. | Die neuen Namen nach dem gespeicherten Namensformat in der Vorschau ansehen und dann bestätigen. Nur die Namen ändern sich, und „Rückgängig“ stellt sie wieder her. |
| 667 | Safe Mode: files are not changed. | Abgesicherter Modus. Dateien werden nicht geändert. |
| 668 | Confirm Approval, then review and confirm Apply. | Zuerst die Freigabe bestätigen. Dann die Änderungen prüfen und das Anwenden bestätigen. |
| 669 | Preview and confirm recovery with the background server. | Wiederherstellung über den Hintergrundserver vorab prüfen und bestätigen. |
| 670 | Preview and confirm repair with the background server. | Reparatur über den Hintergrundserver vorab prüfen und bestätigen. |
| 671 | The Library selection changed. Select the tracks again. | Die Auswahl in der Bibliothek hat sich geändert. Wählen Sie die Titel erneut aus. |
| 672 | Wait for the conflicting active task to finish. | Warten Sie, bis die laufende Aufgabe abgeschlossen ist. |
| 673 | 1 · A cover chosen in Review could not be fetched when {n} track was written, so it keeps the previous cover.<br>2 · A cover chosen in Review could not be fetched when {n} tracks were written, so they keep the previous cover. | 1 · Beim Schreiben von {n} Titel konnte das unter „Prüfen“ gewählte Cover nicht abgerufen werden. Der Titel behält sein bisheriges Cover.<br>2 · Beim Schreiben von {n} Titeln konnte das unter „Prüfen“ gewählte Cover nicht abgerufen werden. Die Titel behalten ihr bisheriges Cover. |
| 674 | Review and write front covers for selected tracks that have no proposal in Review. Use an image file, a link to an image, a saved cover or one BeatNeat found. Preview, confirm, write; Undo is available. | Frontcover für ausgewählte Titel ansehen und schreiben, die in „Prüfen“ keinen Vorschlag haben. Nehmen Sie eine Bilddatei, einen Link zu einem Bild, ein gespeichertes Cover oder eines, das BeatNeat gefunden hat. Erst Vorschau, dann Bestätigung, dann Schreiben. „Rückgängig“ ist verfügbar. |
| 1900 | Fill missing disc titles, sort names, artist lists and conductors | Fehlende CD-Titel, Sortiernamen, Interpretenlisten und Dirigenten ergänzen |
| 1902 | In Settings, turn on Fill missing disc titles, Fill missing sort names, Save each song artist separately or Fill missing conductor first. | Aktivieren Sie in den Einstellungen zuerst „CD-Titel“, „Fehlende Sortiernamen ergänzen“, „Jeden Interpreten eines Titels einzeln speichern“ oder „Fehlenden Dirigenten ergänzen“. |
| 1903 | Selected in Library ({n}) | In der Bibliothek ausgewählt ({n}) |
| 1904 | The whole library | Ganze Bibliothek |
| 1905 | Songs to check | Zu prüfende Titel |
| 1908 | Changes ({n}) | Änderungen ({n}) |
| 1909 | Left out ({n}) | Ausgelassen ({n}) |
| 1910 | Unchanged ({n}) | Unverändert ({n}) |
| 1911 | Results | Ergebnisse |
| 1912 | Notes | Hinweise |
| 1913 | Reason | Grund |
| 1917 | Elapsed {time} | Verstrichen {time} |
| 1918 | Stopped. Choose Continue to pick up where you left off. | Angehalten. Mit „Fortsetzen“ geht es an dieser Stelle weiter. |
| 1919 | Stopping after this portion… | Wird nach diesem Abschnitt angehalten… |
| 1921 | Filled missing release fields ({n}) | Fehlende Veröffentlichungsfelder ergänzt ({n}) |
| 1922 | Needs research first. | Zuerst ist eine Recherche nötig. |
| 1923 | Not supported for this file format. | Für dieses Dateiformat nicht unterstützt. |
| 1924 | Checking saved research… | Gespeicherte Recherche wird geprüft… |
| 1925 | Filling empty fields… | Leere Felder werden ergänzt… |
| 1926 | New preview for these songs | Neue Vorschau für diese Titel |
| 1927 | Fill did not finish. Choose Preview to see which fields are still empty. | Das Ergänzen ist nicht abgeschlossen. Wählen Sie Vorschau, um die noch leeren Felder zu sehen. |
| 1928 | Recovery limits | Sicherungsgrenzen |
| 1929 | New preview for the rest | Neue Vorschau für den Rest |
| 1930 | The recovery folder has room for {n} more originals. These songs can be filled now. | Im Wiederherstellungsordner ist Platz für {n} weitere Originale. Diese Titel können jetzt ergänzt werden. |
| 1931 | The recovery folder has room for one more original. This song can be filled now. | Im Wiederherstellungsordner ist Platz für ein weiteres Original. Dieser Titel kann jetzt ergänzt werden. |
| 1932 | {n} songs of your selection are left for later. | {n} ausgewählte Titel bleiben für später. |
| 1933 | One song of your selection is left for later. | Ein ausgewählter Titel bleibt für später. |
| 1934 | The album has changed since approval. | Das Album wurde seit der Freigabe geändert. |
| 1935 | The disc number has changed since approval. | Die CD-Nummer wurde seit der Freigabe geändert. |
| 1936 | The track number has changed since approval. | Die Titelnummer wurde seit der Freigabe geändert. |
| 1937 | Continue checking the original selection of {n} songs. | Die Prüfung der ursprünglichen Auswahl von {n} Titeln fortsetzen. |
| 1938 | Continue filling the songs you already confirmed. | Die bereits bestätigten Titel weiter ergänzen. |
| 2000 | Local lyrics | Lokale Liedtexte |
| 2002 | Compare lyrics in a song and a file without going online. | Liedtexte im Titel und in einer Datei offline vergleichen. |
| 2003 | Select one song to compare lyrics. | Wählen Sie einen Titel zum Vergleich der Liedtexte aus. |
| 2005 | Turn on Local lyrics in Settings to copy lyrics. You can still undo an export. | Aktivieren Sie „Lokale Liedtexte“ in den Einstellungen zum Kopieren. Einen Export können Sie weiterhin rückgängig machen. |
| 2006 | From the song to a file | Vom Titel in eine Datei |
| 2007 | From a file into the song… | Aus einer Datei in den Titel… |
| 2008 | Choose a version to copy | Version zum Kopieren auswählen |
| 2009 | Lyrics files (&#42;.lrc &#42;.txt) | Liedtexte (&#42;.lrc &#42;.txt) |
| 2010 | Lyrics in the song | Liedtext im Titel |
| 2011 | Lyrics file | Liedtextdatei |
| 2012 | The lyrics tag is empty. | Das Liedtextfeld ist leer. |
| 2013 | A new file will contain the words shown here. | Eine neue Datei enthält dann den hier angezeigten Text. |
| 2014 | The existing file stays as it is. | Die vorhandene Datei bleibt unverändert. |
| 2015 | Checking the song and file… | Titel und Datei werden geprüft… |
| 2016 | Verifying the backup and the copy… | Sicherung und Kopie werden geprüft… |
| 2017 | Check the words and the file name before you copy. | Prüfen Sie vor dem Kopieren den Text und den Dateinamen. |
| 2018 | Copy lyrics… | Liedtext kopieren… |
| 2019 | Create lyrics file | Liedtextdatei erstellen |
| 2026 | Lyrics copied and verified. | Liedtext kopiert und geprüft. |
| 2027 | Undo copy… | Kopieren rückgängig machen… |
| 2028 | Copy to undo | Kopie zum Rückgängigmachen |
| 2032 | Copy undone. | Kopie rückgängig gemacht. |
| 2033 | Could not verify this copy. Check the song and try again. | Die Kopie konnte nicht geprüft werden. Prüfen Sie den Titel und versuchen Sie es erneut. |
| 2038 | Lyrics of {title} | Liedtext von {title} |
| 2039 | Earlier lyrics file: {path} | Frühere Liedtextdatei: {path} |
| 2040 | Turn this on to save the lyrics in a song as an .lrc or .txt file, or to fill an empty lyrics tag from such a file. | Aktivieren Sie diese Option, um den Liedtext eines Titels als .lrc- oder .txt-Datei zu speichern oder ein leeres Liedtextfeld aus einer solchen Datei zu füllen. |
| 2174 | Only songs I approved myself | Nur Titel, die ich selbst freigegeben habe |
| 2175 | This choice affects conductors only. | Diese Auswahl gilt nur für Dirigenten. |
| 2176 | Conductors to add {ready} · Need research {research} · No known conductor {unknown} · Already present {present} · Check in Review {conflict} · Unsupported {unsupported} · Filtered out {excluded} | Dirigenten ergänzen {ready} · Recherche nötig {research} · Kein Dirigent bekannt {unknown} · Schon vorhanden {present} · Zu prüfen {conflict} · Nicht unterstützt {unsupported} · Herausgefiltert {excluded} |
| 2177 | Approved by you {manual} · Full Auto with proof {automatic} · Full Auto without proof {unproven} | Von Ihnen freigegeben {manual} · Vollautomatik mit Nachweis {automatic} · Vollautomatik ohne Nachweis {unproven} |
| 2178 | No linked work {n} of {ready}. Some may be songs with an orchestra. | Bei {n} von {ready} Titeln ist kein Werk verknüpft. Darunter können Lieder mit Orchester sein. |
| 2187 | Research conductors | Dirigenten recherchieren |
| 2188 | No approved recordings need new performance credits. | Keine genehmigten Aufnahmen brauchen neue Angaben zur Aufführung. |
| 2189 | Look up these recordings at MusicBrainz now? Only recording IDs are sent. | Diese Aufnahmen jetzt bei MusicBrainz nachschlagen? Nur die Aufnahme-IDs werden gesendet. |
| 2190 | Researching conductors… | Dirigenten werden recherchiert… |
| 2191 | Your setting keeps automatic lookups to saved answers. This lookup leaves it unchanged. | Automatische Abfragen nutzen nur gespeicherte Antworten. Diese Einstellung bleibt unverändert. |
| 2192 | Recordings needing research: {n} | Aufnahmen mit Recherchebedarf: {n} |
| 2193 | 1 · Refreshed {n} recording.<br>2 · Refreshed {n} recordings. | 1 · {n} Aufnahme aktualisiert.<br>2 · {n} Aufnahmen aktualisiert. |
| 2194 | The public service may answer if the mirror is unavailable. | Ist der Spiegelserver nicht erreichbar, kann der öffentliche Dienst antworten. |
| 2195 | BeatNeat tries your MusicBrainz mirror first. | BeatNeat fragt zuerst Ihren MusicBrainz-Spiegelserver ab. |
| 2196 | Turn on online lookups and MusicBrainz in Settings, then count again. | Aktivieren Sie Online-Abfragen und MusicBrainz in den Einstellungen und zählen Sie erneut. |
| 2197 | Choose Research conductors again to count the remaining recordings. | Wählen Sie erneut Dirigenten recherchieren, um die übrigen Aufnahmen zu zählen. |
| 2198 | The lookup stopped because the service is unavailable. | Die Abfrage wurde gestoppt, weil der Dienst nicht erreichbar ist. |
| 2199 | Turn on MusicBrainz work lookups in Settings, then count again. | Aktivieren Sie die Werksuche bei MusicBrainz in den Einstellungen und zählen Sie erneut. |
| 2204 | {n} recordings are no longer at MusicBrainz. | {n} Aufnahmen sind nicht mehr bei MusicBrainz verzeichnet. |
| 2205 | One recording is no longer at MusicBrainz. | Eine Aufnahme ist nicht mehr bei MusicBrainz verzeichnet. |
| 2212 | 1 · {n} still needs research.<br>2 · {n} still need research. | 1 · {n} Aufnahme muss noch recherchiert werden.<br>2 · {n} Aufnahmen müssen noch recherchiert werden. |
| 2213 | Choose Preview to check the songs. | Prüfen Sie die Titel mit Vorschau. |
| 2218 | Albums that require copies anyway: {n} | Alben, die immer Kopien benötigen: {n} |
| 2219 | Recovery folder · Files: {files} · {size} | Wiederherstellungsordner · Dateien: {files} · {size} |
| 2221 | This preview is incomplete. Preview again before renaming. | Diese Vorschau ist unvollständig. Vor dem Umbenennen erneut prüfen. |
| 2222 | Wait for the active task to finish. | Warten Sie, bis der laufende Vorgang beendet ist. |
| 2223 | Rename stopped. Check Activity for completed albums and Undo. | Umbenennen angehalten. Fertige Alben und Rückgängig finden Sie in Aktivität. |
| 2227 | Verify the files and refuse any occupied return path. | Dateien prüfen und belegte Rückwege ablehnen. |
| 2228 | Activity keeps the record of this Undo. | Diese Rücknahme bleibt in Aktivität verzeichnet. |
| 2229 | 1 · {n} approved song goes back to Review.<br>2 · {n} approved songs go back to Review. | 1 · {n} freigegebener Titel geht zurück in die Prüfung.<br>2 · {n} freigegebene Titel gehen zurück in die Prüfung. |
| 2230 | Preview skips full song reads. During Rename, one full read of the songs to move covers {size}. The first albums give the read speed for estimating time left. | Die Vorschau liest keine Titel vollständig. Beim Umbenennen umfasst ein vollständiger Lesedurchgang {size}. Aus dem Lesetempo der ersten Alben ergibt sich die geschätzte Restzeit. |
| 2231 | At the last measured speed, that read takes {duration}. | Bei der zuletzt gemessenen Geschwindigkeit dauert dieser Durchgang {duration}. |
| 2232 | Keeping copies of every song is unavailable in this preview. | In dieser Vorschau ist es nicht möglich, Kopien aller Titel zu behalten. |
| 2241 | 1 · Write tags to {n} song<br>2 · Write tags to {n} songs | 1 · Tags in {n} Lied schreiben<br>2 · Tags in {n} Lieder schreiben |
| 2242 | Each song is backed up and checked before its tags change. | Jedes Lied wird gesichert und geprüft, bevor sich seine Tags ändern. |
| 2243 | One Undo in Activity restores the tags. | Ein Rückgängig in Aktivität stellt die Tags wieder her. |
| 2244 | {file} · list {listed} · differs | {file} · Liste {listed} · weicht ab |
| 2245 | 1 · Copy album details to {n} song<br>2 · Copy album details to {n} songs | 1 · Albumangaben auf {n} Lied kopieren<br>2 · Albumangaben auf {n} Lieder kopieren |
| 2246 | Skipped, empty on the song to copy from: {fields} | Übersprungen, beim Quell-Lied leer: {fields} |
| 2247 | To undo, undo the cover writes in Activity first, then the tags. | Machen Sie zum Rückgängigmachen zuerst die Cover in Aktivität rückgängig, dann die Tags. |
| 2248 | Covers written: {covers} of {planned}. {reason} | Cover geschrieben: {covers} von {planned}. {reason} |
| 3713 | Export progress requires the active database writer. | Der Exportfortschritt erfordert Schreibzugriff auf die Datenbank. |
| 3714 | Saving view preferences requires the active database writer. | Ansichtseinstellungen erfordern Schreibzugriff auf die Datenbank. |
| 3715 | A saved view can include up to 40 columns. | Eine Ansicht kann bis zu 40 Spalten enthalten. |
| 3716 | That custom text column is already in the view. | Diese eigene Textspalte ist bereits in der Ansicht. |
| 3717 | The saved view returned an unreadable result. | Die Ansicht lieferte ein unlesbares Ergebnis. |
| 3718 | 1 · . {count} track on this page needs a custom tag index. Choose Index custom tags from the Tracks column menu.<br>2 · . {count} tracks on this page need a custom tag index. Choose Index custom tags from the Tracks column menu. | 1 · . {count} Titel auf dieser Seite braucht einen Index für eigene Tags. Im Spaltenmenü der Titel Eigene Tags indexieren wählen.<br>2 · . {count} Titel auf dieser Seite brauchen einen Index für eigene Tags. Im Spaltenmenü der Titel Eigene Tags indexieren wählen. |
| 3830 | The list could not be read | Liste konnte nicht gelesen werden |
| 3831 | The check ended safely · nothing changed | Prüfung sicher beendet · nichts geändert |
| 3832 | The comparison ended safely · nothing changed | Vergleich sicher beendet · nichts geändert |
| 3833 | 1 ·  · {count} more file can't be decoded (Tools &gt; Full decode check lists them)<br>2 ·  · {count} more files can't be decoded (Tools &gt; Full decode check lists them) | 1 ·  · {count} weitere Datei nicht dekodierbar (Werkzeuge &gt; Vollständige Dekodierprüfung)<br>2 ·  · {count} weitere Dateien nicht dekodierbar (Werkzeuge &gt; Vollständige Dekodierprüfung) |
| 3834 |  · {files} could not be read during measurement |  · Bei Messung nicht lesbar: {files} |
| 3835 | {files} can't be read · {copies} | Nicht lesbar: {files} · {copies} |
| 3836 | 1 ·  · {count} more file failed on an older version: Retry on Home first<br>2 ·  · {count} more files failed on an older version: Retry on Home first | 1 ·  · {count} weiterer Fehler mit älterer Version: zuerst auf der Startseite erneut versuchen<br>2 ·  · {count} weitere Fehler mit älterer Version: zuerst auf der Startseite erneut versuchen |
| 3942 | its audio is not recorded as unreadable (fingerprint it first) | die Audiodaten sind nicht als unlesbar vermerkt (zuerst Fingerabdruck erstellen) |
| 3943 | its readable copy is gone | die lesbare Kopie fehlt |
| 3944 | the chosen copy is not one of its copies | die gewählte Datei ist keine Kopie davon |
| 3945 | the backups could not be compared (ffmpeg is not available) | die Sicherungen konnten nicht verglichen werden (ffmpeg fehlt) |
| 3946 | Plex did not answer, so its ratings and plays could not be kept | Plex hat nicht geantwortet. Bewertungen und Wiedergaben konnten nicht gesichert werden |
| 3947 | its readable copy is not in Plex yet; synchronize it first | die lesbare Kopie fehlt noch in Plex. Synchronisieren Sie sie zuerst |
| 3948 | its Plex ratings and plays could not be carried; it was kept | die Datei wurde behalten, da ihre Plex-Bewertungen und Wiedergaben nicht übertragen werden konnten |
| 3949 | Some companion files could not enter recovery. | Einige Begleitdateien konnten nicht zur Wiederherstellung verschoben werden. |

#### Duplikate

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 675 | Preview the pattern again. | Öffnen Sie die Mustervorschau erneut. |
| 676 | Every copy is kept: no copy is marked Remove. | Alle Kopien bleiben erhalten. Keine Kopie ist zum Entfernen markiert. |
| 677 | The byte check failed: {detail} | Byteprüfung fehlgeschlagen: {detail} |
| 678 | Removal cancelled. All copies stay where they are. | Entfernen abgebrochen. Alle Kopien bleiben an ihrem Ort. |
| 679 | The selection changed. Preview the pattern again. | Auswahl geändert. Öffnen Sie die Mustervorschau erneut. |
| 680 | {headline} Choose Continue to pick up this removal. | {headline} Mit „Fortsetzen“ setzen Sie das Entfernen fort. |
| 681 | Preview these groups again. | Öffnen Sie die Vorschau dieser Gruppen erneut. |
| 682 | Moved to the Recycle Bin or the recovery folder. | In den Papierkorb oder den Wiederherstellungsordner verschoben. |
| 683 | Removal cancelled · no file changed. | Entfernen abgebrochen · keine Datei geändert. |
| 684 | The pattern has no removable groups now. | Das Muster enthält derzeit keine Gruppen zum Entfernen. |
| 685 | Nothing was removed. | Nichts wurde entfernt. |
| 686 | 1 · Paused after {n} removal.<br>2 · Paused after {n} removals. | 1 · Nach {n} Entfernung pausiert.<br>2 · Nach {n} Entfernungen pausiert. |
| 687 | The selection changed. Choose Remove to plan it again. | Auswahl geändert. Wählen Sie zum Neuplanen „Entfernen“. |
| 688 | The removal of this group could not be planned: {detail} | Entfernung dieser Gruppe konnte nicht geplant werden: {detail} |
| 689 | Pattern preview stopped. No copies were removed. | Mustervorschau angehalten. Keine Kopien entfernt. |
| 690 | These copies cannot be removed now. | Diese Kopien lassen sich derzeit nicht entfernen. |
| 691 | Review the current groups and try again. | Prüfen Sie die aktuellen Gruppen und versuchen Sie es erneut. |
| 692 | 1 · {n} copy stayed in place.<br>2 · {n} copies stayed in place. | 1 · {n} Kopie blieb an ihrem Ort.<br>2 · {n} Kopien blieben an ihrem Ort. |
| 693 | Nothing more was changed. | Es wurde nichts weiter geändert. |
| 694 | Choose a different copy to keep and review the changes before removal. | Wählen Sie eine andere Kopie zum Behalten und prüfen Sie die Änderungen vor dem Entfernen. |
| 695 | 1 group keeps every copy: {words} | In einer Gruppe bleiben alle Kopien erhalten: {words} |
| 696 | Check each copy is exactly as it was in the preview. | Prüfen, ob alle Kopien noch genau der Vorschau entsprechen. |
| 697 | Recovery space checked. | Speicherplatz für Wiederherstellung geprüft. |
| 698 | The copy you chose to keep stays in place. | Die von Ihnen ausgewählte Kopie bleibt an ihrem Ort. |
| 699 | The reviewed album of {name} is a compilation, so it is not carried; the kept copy keeps its own tags. | Das geprüfte Album von {name} ist eine Zusammenstellung und wird deshalb nicht übertragen. Die behaltene Kopie behält ihre eigenen Tags. |
| 700 | Record the run. | Den Vorgang festhalten. |
| 701 | Clear all filters before previewing removal for the whole pattern. | Setzen Sie alle Filter zurück, um die Entfernung für das gesamte Muster in der Vorschau zu sehen. |
| 702 | Restores from the backup copy in {path}. | Wiederherstellung aus der Sicherungskopie in {path}. |
| 703 | Open Past removals to review, check the swaps left again and confirm them. Declining keeps the swaps paused. | Öffnen Sie „Frühere Entfernungen prüfen“, prüfen Sie die verbleibenden Vorschläge erneut und bestätigen Sie sie. Bei Ablehnung bleibt der Austausch pausiert. |
| 704 | Pause after the current swap: each swap started is finished, and the swaps not started are kept, also when you close BeatNeat. Continue checks them again and asks you to confirm them. | Nach dem aktuellen Austausch pausieren. Jeder begonnene Austausch wird abgeschlossen. Noch nicht begonnene Vorgänge bleiben auch beim Schließen von BeatNeat gespeichert. „Fortsetzen“ prüft sie erneut und bittet um Ihre Bestätigung. |
| 705 | All {copies} copies are byte-identical. | Alle {copies} Kopien sind bytegleich. |
| 706 | The byte check stopped before it finished. | Die Byteprüfung wurde vorzeitig beendet. |
| 707 | 1 · {n} changed since the scan.<br>2 · {n} changed since the scan. | 1 · {n} Datei wurde seit der Suche geändert.<br>2 · {n} Dateien wurden seit der Suche geändert. |
| 708 | 1 · {n} left out: a video track, or a track list that could not be read.<br>2 · {n} left out: a video track, or a track list that could not be read. | 1 · {n} Datei ausgelassen wegen Videospur oder unlesbarer Spurliste.<br>2 · {n} Dateien ausgelassen wegen Videospur oder unlesbarer Spurliste. |
| 709 | 1 · {n} could not be read.<br>2 · {n} could not be read. | 1 · {n} Datei konnte nicht gelesen werden.<br>2 · {n} Dateien konnten nicht gelesen werden. |
| 710 | 1 · {n} file with a video track was left out of Duplicates. It stays in Library and is never grouped, kept or removed as a copy of a song.<br>2 · {n} files with a video track were left out of Duplicates. They stay in Library and are never grouped, kept or removed as copies of a song. | 1 · {n} Datei mit Videospur wurde ausgelassen. Sie bleibt in der Bibliothek und wird nie als Kopie eines Titels gruppiert, beibehalten oder entfernt.<br>2 · {n} Dateien mit Videospur wurden ausgelassen. Sie bleiben in der Bibliothek und werden nie als Kopien eines Titels gruppiert, beibehalten oder entfernt. |
| 711 | 1 · {n} file could not be checked for a video track, so it is left out until it can be read.<br>2 · {n} files could not be checked for a video track, so they are left out until they can be read. | 1 · {n} Datei konnte nicht auf eine Videospur geprüft werden. Sie bleibt ausgeschlossen, bis sie gelesen werden kann.<br>2 · {n} Dateien konnten nicht auf Videospuren geprüft werden. Sie bleiben ausgeschlossen, bis sie gelesen werden können. |
| 712 | Copies changed. Compare again to refresh these results.  | Kopien geändert. Vergleichen Sie erneut, um die Ergebnisse zu aktualisieren.  |
| 713 | The library changed during the comparison. Compare again to refresh these results. | Die Bibliothek hat sich während des Vergleichs geändert. Vergleichen Sie erneut, um die Ergebnisse zu aktualisieren. |
| 714 | The library has changed. Compare again to refresh these results. | Die Bibliothek hat sich geändert. Vergleichen Sie erneut, um die Ergebnisse zu aktualisieren. |
| 715 | Cancelled. Playlists are unchanged. | Abgebrochen. Die Wiedergabelisten bleiben unverändert. |
| 716 | Preview the playlist repair first. | Öffnen Sie zuerst die Vorschau der Reparatur. |
| 717 | 1 · {n} entry pointed at the retained copy. {stale} already present. {failed} left unchanged.<br>2 · {n} entries pointed at the retained copy. {stale} already present. {failed} left unchanged. | 1 · {n} Eintrag verweist nun auf die behaltene Kopie. Bereits vorhanden: {stale}. Unverändert: {failed}.<br>2 · {n} Einträge verweisen nun auf die behaltene Kopie. Bereits vorhanden: {stale}. Unverändert: {failed}. |
| 718 | Put the affected playlist entries back as they were before this repair. | Die betroffenen Einträge der Wiedergabeliste so zurücksetzen, wie sie vor dieser Reparatur waren. |
| 719 | 1 · {n} entry restored. {failed} failed.<br>2 · {n} entries restored. {failed} failed. | 1 · {n} Eintrag wiederhergestellt. Fehlgeschlagen: {failed}.<br>2 · {n} Einträge wiederhergestellt. Fehlgeschlagen: {failed}. |
| 720 | Keep the suggested copy, as Approve in Review (A or Enter). Nothing is removed until you preview and confirm the decisions. | Die vorgeschlagene Kopie behalten, wie bei Freigeben in der Prüfung (A oder Eingabe). Erst nach Vorschau und Bestätigung Ihrer Entscheidungen wird etwas entfernt. |
| 721 | No approved swap. Approve swaps from Waiting for review first. | Kein Austausch genehmigt. Genehmigen Sie zuerst Vorschläge unter „Prüfung ausstehend“. |
| 722 | Read each playlist again and check the entry is still where the preview found it. | Jede Wiedergabeliste erneut lesen und prüfen, ob der Eintrag noch an der in der Vorschau gezeigten Position steht. |
| 723 | No playlist entry to repair · {summary}. | Kein Wiedergabelisteneintrag zu reparieren · {summary}. |
| 724 | Record the repair in Activity, so it can be undone. | Die Reparatur unter „Aktivität“ festhalten, damit sie sich rückgängig machen lässt. |
| 725 | The confirmation lists the first {count}; Results lists them all. | Die Bestätigung zeigt die ersten {count} Einträge. Unter „Ergebnisse“ sehen Sie alle. |
| 726 | 1 · {n} playlist entry point to removed copies in {lists}: {replace} to point at the retained copy, {stale} stale where the playlist holds it already, {missing} retained copies not in Plex yet, {none} without a retained copy<br>2 · {n} playlist entries point to removed copies in {lists}: {replace} to point at the retained copy, {stale} stale where the playlist holds it already, {missing} retained copies not in Plex yet, {none} without a retained copy | 1 · {n} Eintrag in {lists} verweist auf entfernte Kopien. Auf behaltene Kopie umstellen: {replace}, bereits vorhanden: {stale}, noch nicht in Plex: {missing}, ohne behaltene Kopie: {none}<br>2 · {n} Einträge in {lists} verweisen auf entfernte Kopien. Auf behaltene Kopie umstellen: {replace}, bereits vorhanden: {stale}, noch nicht in Plex: {missing}, ohne behaltene Kopie: {none} |
| 727 | 1 · {n} play carries to the kept copy<br>2 · {n} plays carry to the kept copy | 1 · {n} Wiedergabe wird auf die verbleibende Kopie übertragen<br>2 · {n} Wiedergaben werden auf die verbleibende Kopie übertragen |
| 728 | A rating of {rating} carries to the kept copy | Die verbleibende Kopie übernimmt die Bewertung von {rating} |
| 731 | The copy in a whole album and a better loose copy are both kept; nothing is left to remove. | Die Kopie im vollständigen Album und die bessere Einzelkopie bleiben beide erhalten. Es gibt nichts zu entfernen. |
| 732 | This audit page did not reach every copy of the whole albums this group links; audit the whole library (report) to decide them. | Diese Prüfseite erfasst nicht alle Kopien der verknüpften vollständigen Alben. Prüfen Sie für die Entscheidung die gesamte Bibliothek im Bericht. |
| 733 | Every copy of the group belongs to a whole album that is kept whole; nothing is left to remove. | Alle Kopien der Gruppe gehören zu vollständig erhaltenen Alben. Es gibt nichts zu entfernen. |
| 734 | The folded primary artists disagree. | Die vereinheitlichten Namen der Hauptinterpreten stimmen nicht überein. |
| 735 | Comparing these files failed unexpectedly; nothing is proven. | Beim Vergleich trat ein unerwarteter Fehler auf. Es liegt kein Nachweis vor. |
| 736 | To carry metadata or remove a copy on a network share, choose a folder in Settings → Backups and recovery → Backups and Undo → Recovery folder. | Zum Übertragen von Metadaten oder Entfernen einer Kopie auf einer Netzwerkfreigabe wählen Sie einen Ordner unter Einstellungen → Sicherungen und Wiederherstellung → Sicherungen und Rückgängig machen → Wiederherstellungsordner. |
| 737 | The removed copy's reviewed album is a compilation. Your Duplicate copies: compilation albums setting leaves the kept copy's tags as they are. | Das geprüfte Album der zu entfernenden Kopie ist eine Zusammenstellung. Ihre Einstellung für Zusammenstellungen lässt die Tags der zu behaltenden Kopie unverändert. |
| 738 | The kept copy cannot receive the removed copy's reviewed metadata. | Die zu behaltende Kopie kann die geprüften Metadaten der zu entfernenden Kopie nicht übernehmen. |
| 739 | A file changed since the Library scan (size or modification time); rescan its folder. | Größe oder Änderungszeit einer Datei hat sich seit dem Bibliotheksscan geändert. Scannen Sie ihren Ordner erneut. |
| 740 | Two positions of one album (different track or disc numbers): never copies of each other, even with identical audio. | Zwei Positionen auf einem Album mit unterschiedlichen Titel- oder CD-Nummern gelten selbst bei identischem Audio nie als Kopien voneinander. |
| 741 | The copies are on different albums. Your Duplicate copies: albums setting limits removal to copies from the same album. | Die Kopien liegen auf verschiedenen Alben. Ihre Albumeinstellung erlaubt nur das Entfernen von Kopien desselben Albums. |
| 742 | The durations differ by more than the tolerance. | Der Längenunterschied überschreitet die Toleranz. |
| 743 | The files' acoustic fingerprints differ enough to indicate another recording or performance. Your Duplicate copies: matching fingerprints setting keeps them apart. | Die akustischen Fingerabdrücke deuten auf unterschiedliche Aufnahmen oder Darbietungen hin. Nach Ihrer Einstellung für übereinstimmende Fingerabdrücke bleiben die Dateien getrennt. |
| 744 | The audit measured as many fingerprints as one audit may before these files were compared. Fingerprint the library and compare again. | Die Höchstzahl an Fingerabdrücken pro Prüfung wurde vor dem Vergleich dieser Dateien erreicht. Erstellen Sie Fingerabdrücke für die Bibliothek und vergleichen Sie erneut. |
| 745 | No group of the named files has this id now; audit again. | Keine Gruppe dieser Dateien hat mehr diese ID. Prüfen Sie erneut. |
| 746 | The comparison reached the limit in Duplicate copies: audio read per audit before checking these files. | Vor der Prüfung dieser Dateien wurde das eingestellte Leselimit für Audiodaten pro Prüfung erreicht. |
| 747 | Proofs link the files, but two of them that are not identical audio disagree on duration, version or channels; the files are not grouped. | Es gibt Übereinstimmungen, doch zwei Dateien mit unterschiedlichem Audio weichen bei Dauer, Version oder Kanälen ab. Die Dateien werden nicht gruppiert. |
| 748 | The group's copies are kept or removed with their whole albums, so another kept copy cannot be chosen for it; every copy is kept. | Über diese Kopien wird mit ihren vollständigen Alben entschieden. Die zu behaltende Kopie kann daher nicht geändert werden. Alle Kopien bleiben erhalten. |
| 749 | One file is mono and the other stereo. | Eine Datei ist mono, die andere stereo. |
| 750 | No identical audio, fingerprint (the same, or a matching one) or reviewed recording id links the files. | Weder identisches Audio noch gleiche oder passende Fingerabdrücke noch eine geprüfte Aufnahme-ID verbinden die Dateien. |
| 751 | The named files do not form a proven duplicate group. | Die angegebenen Dateien bilden keine nachgewiesene Duplikatgruppe. |
| 752 | The file is not a current Library file; scan its folder first. | Die Datei ist nicht im aktuellen Bibliotheksbestand. Scannen Sie zuerst ihren Ordner. |
| 753 | The group is not one of the named group&#95;ids. | Die Gruppe ist nicht unter den angegebenen group&#95;ids. |
| 754 | Your Duplicates: numbered titles setting treats numbered titles on one album or show as distinct performances unless their audio is identical. | Nach Ihrer Einstellung gelten nummerierte Titel desselben Albums oder derselben Show als verschiedene Darbietungen, sofern ihr Audio nicht identisch ist. |
| 755 | The fingerprints show the same take in another mix (every stretch close, few matching): another recording. Your Duplicate copies: same take, another mix setting keeps both. | Die Fingerabdrücke zeigen dieselbe Darbietung in einer anderen Abmischung. Alle Abschnitte sind ähnlich, aber nur wenige stimmen überein. Das gilt als andere Aufnahme. Ihre Einstellung für verschiedene Abmischungen behält beide. |
| 756 | The group's proof falls short of your Duplicate copies: required proof setting. | Die Nachweise der Gruppe reichen gemäß „Doppelte Kopien: erforderlicher Nachweis“ nicht aus. |
| 757 | The files carry the same reviewed recording id, but no agreeing fingerprints confirm it as your Duplicate copies: recording proof setting requires. Fingerprint the files and compare again. | Die geprüfte Aufnahme-ID ist gleich. Die laut Ihren Einstellungen erforderliche Bestätigung durch übereinstimmende Fingerabdrücke fehlt. Erstellen Sie die Fingerabdrücke und vergleichen Sie erneut. |
| 758 | You marked these copies as not duplicates. | Sie haben diese Kopien als „Keine Duplikate“ markiert. |
| 759 | The folded titles disagree. | Die vereinheitlichten Titel stimmen nicht überein. |
| 760 | Too many look-alike files to compare in one group. | Zu viele ähnliche Dateien für einen Vergleich in einer Gruppe. |
| 761 | A file of the group is not available. | Eine Datei der Gruppe ist nicht verfügbar. |
| 762 | A file could not be read to compare its audio. | Eine Datei konnte für den Audiovergleich nicht gelesen werden. |
| 763 | The titles (or albums) name different versions. | Die Titel oder Alben nennen unterschiedliche Versionen. |
| 764 | The file has a video track. Files with a video track are left out of Duplicates (Files with a video track in Duplicates), so it is never removed or kept as a copy; it stays in Library. | Die Datei hat eine Videospur. Laut Ihren Duplikateinstellungen werden solche Dateien weder entfernt noch als Kopie ausgewählt. Die Datei bleibt in der Bibliothek. |
| 765 | BeatNeat could not read this file's list of tracks, so it cannot tell whether it has a video track. It is left out until it can be checked, and it stays in Library. | BeatNeat konnte die Spurliste dieser Datei nicht lesen und daher keine Videospur ausschließen. Bis zur Prüfung bleibt sie vom Vergleich ausgeschlossen und in der Bibliothek. |
| 766 | Check each recovery copy is the one the removal made. | Prüfen, ob jede Sicherungskopie beim Entfernen erstellt wurde. |
| 767 | Verified the restored copies in their folders. | Wiederhergestellte Kopien in ihren Ordnern geprüft. |
| 768 | Nothing was restored. | Nichts wurde wiederhergestellt. |
| 769 | Record the restore. | Wiederherstellung protokollieren. |
| 770 | 1 · Restored {n} duplicate copy.<br>2 · Restored {n} duplicate copies. | 1 · {n} doppelte Kopie wiederhergestellt.<br>2 · {n} doppelte Kopien wiederhergestellt. |
| 771 | Restore from Activity to bring back the copies moved to the recovery folder.  | Holen Sie die in den Wiederherstellungsordner verschobenen Kopien über „Aktivität“ zurück.  |
| 772 | Activity shows how to bring back the copies this swap removed.  | Unter „Aktivität“ erfahren Sie, wie Sie die beim Austausch entfernten Kopien zurückholen.  |
| 773 | {copies}: changed since you approved; not included. | {copies}: seit Ihrer Genehmigung geändert und daher ausgelassen. |
| 774 | 1 · {n} approved swap changed since you approved and is not included.<br>2 · {n} approved swaps changed since you approved and are not included. | 1 · {n} Austausch wurde seit Ihrer Genehmigung geändert und ist ausgeschlossen.<br>2 · {n} Austauschvorschläge wurden seit Ihrer Genehmigung geändert und sind ausgeschlossen. |
| 775 | Approve the selected swaps (changes no file until you carry them out). | Ausgewählte Vorschläge genehmigen. Dateien ändern sich erst bei der Ausführung. |
| 776 | Preview approved swaps and see which copies return or leave the Library. Activity shows how to bring back the copies that were removed. | Vorschau der genehmigten Vorschläge. Sie sehen, welche Kopien in die Bibliothek zurückkehren oder sie verlassen. Unter „Aktivität“ erfahren Sie, wie Sie entfernte Kopien zurückholen. |
| 777 | A swap batch can hold {limit} proposals. Start with a pilot or select rows. | Ein Durchgang fasst {limit} Vorschläge. Starten Sie einen Testlauf oder wählen Sie Zeilen aus. |
| 778 | There are no waiting proposals in this pattern. Compare again. | Für dieses Muster stehen keine Vorschläge aus. Vergleichen Sie erneut. |
| 779 | Nothing to carry out: no approved swap still applies (find swaps again). | Nichts auszuführen. Kein genehmigter Vorschlag trifft noch zu. Suchen Sie erneut. |
| 780 | Preview the matching swaps and see which copies move to the recovery folder. | Zeigt passende Vorschläge und die Kopien, die in den Wiederherstellungsordner verschoben würden. |
| 781 | 1 · paused with {n} swap left; Continue checks them again and asks you to confirm them<br>2 · paused with {n} swaps left; Continue checks them again and asks you to confirm them | 1 · pausiert, noch {n} Vorschlag. „Fortsetzen“ prüft ihn erneut und fragt nach Ihrer Bestätigung<br>2 · pausiert, noch {n} Vorschläge. „Fortsetzen“ prüft sie erneut und fragt nach Ihrer Bestätigung |
| 790 | The removal could not finish. | Entfernen konnte nicht abgeschlossen werden. |
| 791 | This window is read-only while {holder} writes. Take over writing to remove copies. | Solange {holder} schreibt, ist dieses Fenster schreibgeschützt. Übernehmen Sie den Schreibzugriff, um Kopien zu entfernen. |
| 792 | This window is read-only while {holder} writes. Take over writing to resume removing copies. | Solange {holder} schreibt, ist dieses Fenster schreibgeschützt. Übernehmen Sie den Schreibzugriff, um das Entfernen der Kopien fortzusetzen. |
| 793 | Available when Full Auto finishes. | Nach Abschluss der Vollautomatik verfügbar. |
| 797 | Exact-byte verification failed safely. | Bytevergleich sicher fehlgeschlagen. |
| 801 | Available when Removing duplicate copies finishes. | Verfügbar, sobald die Duplikate entfernt sind. |
| 804 | Stale · file changed; refresh required | Veraltet · Datei geändert, bitte aktualisieren |
| 811 | No removal of duplicates can be undone now. | Derzeit lässt sich kein Entfernen von Duplikaten rückgängig machen. |
| 1582 | Review eligible backups paused · {done} of {total} backup folders checked; Continue reads the records again and checks the rest | Prüfung der infrage kommenden Sicherungen pausiert · {done} von {total} Sicherungsordnern geprüft. „Fortsetzen“ liest die Aufzeichnungen erneut und prüft den Rest. |
| 1583 | 1. Compress: in short steps you can pause or cancel; each step is checked before it is kept. | 1. Komprimieren: in kurzen Schritten, die Sie pausieren oder abbrechen können. BeatNeat prüft jeden Schritt vor dem Speichern. |
| 1584 | 2. Schedule: the smaller copy is made at the next start, while nothing can write. | 2. Einplanen: Beim nächsten Start erstellt BeatNeat die kleinere Kopie, solange keine Schreibvorgänge möglich sind. |
| 3385 | More irregular spots than the {format} you keep. | Mehr auffällige Stellen als die {format}-Datei, die bleibt. |
| 3386 | Fails its built-in damage check, unlike the {format} you keep. | Die eingebaute Prüfsumme stimmt nicht, anders als bei der {format}-Datei, die bleibt. |
| 3387 | Faults count before the bit rate in your settings. | In Ihren Einstellungen zählen Fehler vor der Bitrate. |
| 3388 | The bit rate counts before faults in your settings. | In Ihren Einstellungen zählt die Bitrate vor den Fehlern. |
| 3389 | Its bit rate is too far below the highest one here, {rate} kbps. | Die Bitrate liegt zu weit unter der höchsten hier, {rate} kbps. |
| 3390 | Another copy here is better at this step: {step}. | Eine andere Kopie hier ist bei diesem Schritt besser: {step}. |
| 3391 | 1 · {n} irregular spot<br>2 · {n} irregular spots | 1 · {n} auffällige Stelle<br>2 · {n} auffällige Stellen |
| 3392 | Built-in check failed | Prüfsumme falsch |

#### Aktivität

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 816 | Restore only this chunk's files from their verified backups. The row's Undo restores every chunk of the run, newest first. | Nur die Dateien dieses Teils aus ihren geprüften Sicherungen wiederherstellen. „Rückgängig machen“ in der Zeile stellt alle Teile des Laufs wieder her, den neuesten zuerst. |
| 817 | {detail} A confirmation follows. | {detail} Danach folgt eine Bestätigung. |
| 818 | Undo this file with its tool's own Undo: the changed file goes to the recovery folder and the original is in its place again. A confirmation follows. | Die Änderung mit der Rückgängig-Funktion des Werkzeugs zurücknehmen. Die geänderte Datei kommt in den Wiederherstellungsordner, das Original wieder an seinen Platz. Danach folgt eine Bestätigung. |
| 819 | Move just this matching picture to the recovery folder after confirmation. | Nach Bestätigung nur dieses übereinstimmende Bild in den Wiederherstellungsordner verschieben. |
| 820 | Check the saved pictures and choose whether to undo the ones that still match. | Prüfen Sie die gespeicherten Bilder und entscheiden Sie, ob Sie die unveränderten rückgängig machen möchten. |
| 821 | Restore the original audio bytes recorded for this repair. A confirmation follows. | Die für diese Reparatur erfassten ursprünglichen Audiodaten wiederherstellen. Danach folgt eine Bestätigung. |
| 822 | Withdraw the approvals not applied yet; the proposals wait for a decision again. No file changes. | Noch nicht angewendete Freigaben zurückziehen. Die Vorschläge warten erneut auf eine Entscheidung. Keine Datei wird geändert. |
| 823 | Review the Undo for this song alone. Earlier audio repairs stay in place. | Wiederherstellung nur für diesen Titel prüfen. Frühere Audioreparaturen bleiben erhalten. |
| 824 | Preview these Review changes and put the files back newest first. | Änderungen aus „Prüfen“ ansehen und Dateien wiederherstellen, beginnend mit der neuesten. |
| 825 | Verify the current image and save a recovery copy. | Das aktuelle Bild prüfen und eine Wiederherstellungskopie speichern. |
| 826 | Restore and verify the previous image state. | Den vorherigen Bildzustand wiederherstellen und prüfen. |
| 827 | Restore the artist image state from before this change. | Den vorherigen Zustand des Interpretenbilds wiederherstellen. |
| 828 | 1 · {n} change was interrupted and needs your choice.<br>2 · {n} changes were interrupted and need your choice. | 1 · {n} Änderung wurde unterbrochen. Bitte entscheiden Sie, wie es weitergeht.<br>2 · {n} Änderungen wurden unterbrochen. Bitte entscheiden Sie, wie es weitergeht. |
| 829 | Check and resolve shows each file as it is now; Details lists each one. | „Prüfen und lösen“ zeigt den aktuellen Zustand jeder Datei. „Details“ listet alle Dateien auf. |
| 830 | The changes of {names} were interrupted when BeatNeat stopped. | Als BeatNeat beendet wurde, wurden die Änderungen an {names} unterbrochen. |
| 831 | See each affected file as it is now and mark what BeatNeat can't prove as resolved. No file is changed. | Betroffene Dateien im aktuellen Zustand ansehen und als gelöst markieren, was BeatNeat nicht nachweisen kann. Keine Datei wird geändert. |
| 832 | Decide the affected files again in Review; a fresh decision is needed before any write. | Unter „Prüfen“ erneut über die betroffenen Dateien entscheiden. Vor jedem Schreiben ist eine neue Entscheidung nötig. |
| 833 | The existing recovery: check each file and finish recording the change, or record that the original was never replaced. No media file is written. | Wiederherstellung: Jede Datei prüfen und die Änderung vollständig erfassen oder vermerken, dass das Original nie ersetzt wurde. Keine Mediendatei wird beschrieben. |
| 834 | “{name}” was in the middle of {kind} when BeatNeat stopped. | Als BeatNeat beendet wurde, lief für „{name}“ gerade folgender Vorgang: {kind}. |
| 835 | Check each file still holds exactly what the Bulk Apply wrote. | Prüfen, ob jede Datei noch genau dem mit „Stapel anwenden“ geschriebenen Stand entspricht. |
| 836 | Check each file still holds exactly what Review wrote. | Prüfen, ob jede Datei noch genau dem unter „Prüfen“ geschriebenen Stand entspricht. |
| 837 | Record the counts and the files left on the batch's row in Activity. | Die Anzahl und die übersprungenen Dateien im Stapeleintrag unter „Aktivität“ festhalten. |
| 838 | Record each file's Undo in Activity. | Die Rücknahme für jede Datei unter „Aktivität“ festhalten. |
| 839 | Restore it from its verified backup through its own Undo, newest first. | Jede Datei einzeln aus ihrer geprüften Sicherung wiederherstellen, die neueste zuerst. |
| 840 | Each file's own Undo is recorded; approve and apply a file again in Review to write it again. | Die Rücknahme wird für jede Datei protokolliert. Um sie erneut zu schreiben, geben Sie sie unter „Prüfen“ wieder frei und wenden Sie die Änderungen an. |
| 841 | Writing the covers waits for the running job to finish. | Die Cover werden erst nach Abschluss des laufenden Auftrags geschrieben. |
| 842 | Writing the covers is not available in Safe Mode. | Im abgesicherten Modus können Sie keine Cover schreiben. |
| 843 | Writing the covers waits for the tool's write to finish. | Die Cover werden erst geschrieben, wenn das Werkzeug den Schreibvorgang abgeschlossen hat. |
| 844 | Undo waits for the running job to finish. | Die Wiederherstellung wartet auf das Ende des laufenden Auftrags. |
| 845 | Undo is not available in Safe Mode. | Im abgesicherten Modus können Sie Änderungen nicht rückgängig machen. |
| 846 | Undo waits for the tool's write to finish. | Die Wiederherstellung wartet, bis das Werkzeug den Schreibvorgang abgeschlossen hat. |
| 847 | Undo waits for the running Undo to finish. | Die nächste Wiederherstellung wartet auf den Abschluss der laufenden. |
| 848 | Check the file or its absence and verify the saved copy. | Die Datei oder ihr Fehlen prüfen und die gespeicherte Kopie überprüfen. |
| 849 | Verify the folder and record the Undo in Activity. | Den Ordner prüfen und die Rücknahme unter „Aktivität“ festhalten. |
| 850 | Pause after the current file: the files put back so far stay put back, and the files left are kept, also when you close BeatNeat. Continue checks them again and asks you to confirm them. | Nach der aktuellen Datei pausieren. Wiederhergestellte Dateien bleiben so. BeatNeat merkt sich die übrigen Dateien auch beim Schließen. „Fortsetzen“ prüft sie erneut und bittet Sie um Bestätigung. |
| 851 | Check the files the stopped Bulk Apply wrote again and confirm them. Declining keeps the Undo paused. | Die Dateien des angehaltenen Stapels erneut prüfen und bestätigen. Wenn Sie ablehnen, bleibt die Wiederherstellung pausiert. |
| 852 | An Undo restores one recorded change's files together (a chunked run, chunk by chunk): it can't hold part-way. | Alle Dateien einer protokollierten Änderung werden zusammen wiederhergestellt. Bei einem aufgeteilten Durchlauf geschieht das Teil für Teil. Der Vorgang lässt sich nicht mittendrin pausieren. |
| 853 | An Undo of one recorded change finishes in one piece so the files are never half restored, so it can't be cancelled part-way; a chunked run's Undo ends by itself at a refusal. | Damit keine Datei nur teilweise wiederhergestellt wird, lässt sich die Rücknahme einer protokollierten Änderung nicht mittendrin abbrechen. Bei einem aufgeteilten Durchlauf endet sie automatisch, wenn ein Teil abgelehnt wird. |
| 854 | This step writes one file with a backup and checks it. It can't pause or be cancelled part-way. Activity shows what can be undone. | Dieser Schritt schreibt eine Datei mit Sicherung und prüft sie. Er lässt sich nicht mittendrin anhalten oder abbrechen. Unter „Aktivität“ sehen Sie, was sich rückgängig machen lässt. |
| 855 | Cover write cancelled. | Schreiben der Cover abgebrochen. |
| 856 | The waiting covers changed. Open Activity again. | Die ausstehenden Cover haben sich geändert. Öffnen Sie „Aktivität“ erneut. |
| 857 | {names}. Their tags were applied, but the cover their approval saved is not in the file yet (embedding was off, the window closed first, or a file failed). The covers stay saved. | {names}. Die Tags wurden angewendet. Das bei der Freigabe gespeicherte Cover fehlt noch in der Datei. Das Einbetten war deaktiviert, das Fenster wurde vorher geschlossen oder ein Dateifehler ist aufgetreten. Die Cover bleiben gespeichert. |
| 858 | Back up each file, embed the cover and verify it, one file after the other. | Datei für Datei sichern, das Cover einbetten und prüfen. |
| 859 | The waiting covers or the write access changed meanwhile. Open Activity again. | Die ausstehenden Cover oder der Schreibzugriff haben sich inzwischen geändert. Öffnen Sie „Aktivität“ erneut. |
| 860 | No confirmed cover is waiting to be written. | Es steht kein bestätigtes Cover zum Schreiben aus. |
| 861 | Record each cover write in Activity. | Jeden Schreibvorgang für ein Cover unter „Aktivität“ festhalten. |
| 862 | Update the background server to confirm the cover backups. | Aktualisieren Sie den Hintergrundserver, um die Cover-Sicherungen zu bestätigen. |
| 863 | Each cover write has its own Undo in Activity. | Jedes geschriebene Cover lässt sich unter „Aktivität“ einzeln rückgängig machen. |
| 864 | The write access changed meanwhile. Open Activity again. | Der Schreibzugriff hat inzwischen gewechselt. Öffnen Sie „Aktivität“ erneut. |
| 865 | {summary}. Undo restores the exact files and paths from verified backups. | {summary}. „Rückgängig machen“ stellt Dateien und Pfade exakt aus geprüften Sicherungen wieder her. |
| 866 | Check the file is exactly as the conversion left it; a file changed since is refused. | Prüfen, ob die Datei genau dem Stand nach der Konvertierung entspricht. Später geänderte Dateien werden abgelehnt. |
| 867 | Check the file is exactly as the leveling left it; a file changed since is refused. | Prüfen, ob die Datei genau dem Stand nach der Lautstärkeanpassung entspricht. Später geänderte Dateien werden abgelehnt. |
| 868 | Record the Undo in Activity and update the library. | Die Rücknahme unter „Aktivität“ festhalten und die Bibliothek aktualisieren. |
| 869 | The changed copy stays in the recovery folder. | Die geänderte Kopie bleibt im Wiederherstellungsordner. |
| 870 | Check the file still matches the repaired file. | Prüfen, ob die Datei noch der reparierten Datei entspricht. |
| 871 | Restore the recorded original bytes and verify the file. | Die gespeicherten Originalbytes wiederherstellen und die Datei prüfen. |
| 872 | Restore the newest eligible artwork transaction from its verified backup. | Letzte umkehrbare Coveränderung aus der geprüften Sicherung wiederherstellen. |
| 873 | Restore every file in the newest eligible batch from verified backups. | Alle Dateien des letzten umkehrbaren Stapels aus geprüften Sicherungen wiederherstellen. |
| 874 | Restore the newest eligible tag or path transaction from its verified backup. | Letzte umkehrbare Tag- oder Pfadänderung aus der geprüften Sicherung wiederherstellen. |
| 875 | Restore every original path in the newest eligible rename transaction. | Alle ursprünglichen Pfade der letzten umkehrbaren Umbenennung wiederherstellen. |
| 876 | Restores the exact verified pre-artwork backup after confirmation. | Stellt nach Bestätigung die geprüfte Sicherung von vor der Coveränderung exakt wieder her. |
| 877 | Restores every file in the latest committed batch after confirmation. | Stellt nach Bestätigung alle Dateien des letzten abgeschlossenen Stapels wieder her. |
| 878 | Restores the exact verified pre-Apply backup and original path after confirmation. | Stellt nach Bestätigung die geprüfte Sicherung vor dem Anwenden und den ursprünglichen Pfad exakt wieder her. |
| 879 | Restores every original path after exact target and backup verification. | Stellt nach genauer Prüfung von Ziel und Sicherung jeden ursprünglichen Pfad wieder her. |
| 880 | Decisions and the steps of each change, in your local time. This list is a record: nothing here writes a file. | Entscheidungen und die Schritte jeder Änderung, in Ihrer Ortszeit. Diese Liste ist ein Nachweis: Von hier aus wird keine Datei geschrieben. |
| 881 | Open the Recycle Bin from the Windows desktop. | Öffnen Sie den Papierkorb auf dem Windows-Desktop. |
| 882 | The write access changed, or another job is writing. Review Undo again. | Der Schreibzugriff hat gewechselt, oder ein anderer Auftrag schreibt gerade. Prüfen Sie die Rücknahme erneut. |
| 883 | That change was undone already · nothing changed | Änderung bereits rückgängig gemacht · nichts geändert |
| 884 | The choice is no longer available. Check the folder again. | Diese Auswahl ist nicht mehr verfügbar. Prüfen Sie den Ordner erneut. |
| 885 | That file was undone already · nothing changed | Änderung an dieser Datei bereits rückgängig gemacht · nichts geändert |
| 886 | The write access changed meanwhile. Check the folder again. | Der Schreibzugriff hat inzwischen gewechselt. Prüfen Sie den Ordner erneut. |
| 887 | The group changed. Open Activity again. | Die Gruppe hat sich geändert. Öffnen Sie „Aktivität“ erneut. |
| 888 | Undo did not finish | Wiederherstellung nicht abgeschlossen |
| 889 | Nothing is left to undo. | Es gibt nichts mehr rückgängig zu machen. |
| 890 | Nothing was undone. | Es wurde nichts rückgängig gemacht. |
| 891 | The changed file went to the recovery folder; the original is in its place. | Die geänderte Datei liegt im Wiederherstellungsordner. Das Original ist wieder an seinem Platz. |
| 892 | The write access changed meanwhile. Review the pictures again. | Der Schreibzugriff hat inzwischen gewechselt. Prüfen Sie die Bilder erneut. |
| 893 | The Undo preview could not start. Try again. | Die Vorschau der Wiederherstellung konnte nicht gestartet werden. Versuchen Sie es erneut. |
| 894 | The original file was restored and verified. | Die Originaldatei wurde wiederhergestellt und geprüft. |
| 895 | The files came back from their backups. | Die Dateien wurden aus ihren Sicherungen wiederhergestellt. |
| 896 | The result could not be read. | Das Ergebnis konnte nicht gelesen werden. |
| 897 | The written sidecar was moved to the recovery folder. | Die geschriebene Begleitdatei wurde in den Wiederherstellungsordner verschoben. |
| 898 | That song was undone already · nothing changed | Änderung an diesem Titel bereits rückgängig gemacht · nichts geändert |
| 899 | Undo could not start. Check Activity and try again. | Die Wiederherstellung konnte nicht gestartet werden. Sehen Sie unter „Aktivität“ nach und versuchen Sie es erneut. |
| 900 | The write access changed meanwhile. Review Undo again. | Der Schreibzugriff hat inzwischen gewechselt. Prüfen Sie die Rücknahme erneut. |
| 901 | Check that the picture still matches the file that was written. | Prüfen, ob das Bild noch der geschriebenen Datei entspricht. |
| 902 | Verify the album folder and record the Undo in Activity. | Den Albumordner prüfen und die Rücknahme unter „Aktivität“ festhalten. |
| 903 | Undo this album cover change. | Diese Albumcover-Änderung rückgängig machen. |
| 904 | The picture selection changed. Review it again in Activity. | Die Bildauswahl hat sich geändert. Prüfen Sie sie erneut unter „Aktivität“. |
| 905 | Refresh cached covers in Tools &gt; Media servers &gt; Kodi after restoring or removing a picture. Scan the folder in Kodi to show an embedded picture again. | Aktualisieren Sie nach dem Wiederherstellen oder Entfernen eines Bilds den Bild-Cache unter „Werkzeuge &gt; Medienserver &gt; Kodi“. Lesen Sie den Ordner in Kodi ein, damit ein eingebettetes Bild wieder angezeigt wird. |
| 906 | No matching pictures to undo. | Keine passenden Bilder zum Rückgängigmachen gefunden. |
| 907 | Review the remaining pictures in Activity. | Prüfen Sie die übrigen Bilder unter „Aktivität“. |
| 908 | 1 · Undid {done} of {n} picture.<br>2 · Undid {done} of {n} pictures. | 1 · Änderung an {done} von {n} Bild rückgängig gemacht.<br>2 · Änderungen an {done} von {n} Bildern rückgängig gemacht. |
| 909 | No media write was attempted. | Es wurde nicht versucht, Mediendateien zu schreiben. |
| 910 | 1 · {n} requires Review.<br>2 · {n} require Review. | 1 · {n} erfordert eine Entscheidung in „Prüfen“.<br>2 · {n} erfordern eine Entscheidung in „Prüfen“. |
| 911 | Check and resolve shows each file as it is now. No file was changed during this check. | „Prüfen und lösen“ zeigt den aktuellen Zustand jeder Datei. Bei der Prüfung wurde keine Datei geändert. |
| 912 | Check the file is exactly as the repair left it; a file changed since is refused. | Prüfen, ob die Datei genau dem Stand nach der Reparatur entspricht. Später geänderte Dateien werden abgelehnt. |
| 913 | Record the Undo in Activity and read the file's facts again. | Die Rücknahme unter „Aktivität“ festhalten und die Angaben zur Datei erneut lesen. |
| 914 | The repaired file stays in the recovery folder. | Die reparierte Datei bleibt im Wiederherstellungsordner. |
| 915 | See each affected file of the selected entries as it is now, and mark what BeatNeat can't prove as resolved. No file is changed. | Prüfen Sie den aktuellen Zustand jeder betroffenen Datei der ausgewählten Einträge. Markieren Sie als gelöst, was BeatNeat nicht nachweisen kann. Keine Datei wird geändert. |
| 916 | Check the files from older conversions, companion file changes and removals that stopped. Nothing is retried or changed. | Dateien früherer unterbrochener Konvertierungen, Begleitdateiänderungen und Entfernungen prüfen. Nichts wird wiederholt oder geändert. |
| 917 | Check a file that was written already, and show its new state in Library and Review. No music file is changed. | Eine schon geschriebene Datei prüfen und ihren neuen Stand in „Bibliothek“ und „Prüfen“ zeigen. Keine Musikdatei wird geändert. |
| 918 | 1 · Opened {matched} of {n} affected file · nothing is written before you approve it again in Review<br>2 · Opened {matched} of {n} affected files · nothing is written before you approve them again in Review | 1 · {matched} von {n} betroffenen Datei geöffnet · Es wird nichts geschrieben, bevor Sie sie in „Prüfen“ erneut freigeben<br>2 · {matched} von {n} betroffenen Dateien geöffnet · Es wird nichts geschrieben, bevor Sie sie in „Prüfen“ erneut freigeben |
| 919 | Open the affected files in Review. Nothing is written before you approve it there. | Die betroffenen Dateien in „Prüfen“ öffnen. Es wird nichts geschrieben, bevor Sie es dort freigeben. |
| 920 | 1 · For {n} selected item, BeatNeat can check the file and bring Library and Review up to date, or close a change that never wrote the file. No music file is changed.<br>2 · For {n} selected items, BeatNeat can check the files and bring Library and Review up to date, or close changes that never wrote a file. No music file is changed. | 1 · Bei {n} ausgewählten Eintrag kann BeatNeat die Datei prüfen und „Bibliothek“ und „Prüfen“ auf den neuen Stand bringen oder eine Änderung schließen, die die Datei nie geschrieben hat. Keine Musikdatei wird geändert.<br>2 · Bei {n} ausgewählten Einträgen kann BeatNeat die Dateien prüfen und „Bibliothek“ und „Prüfen“ auf den neuen Stand bringen oder Änderungen schließen, die nie eine Datei geschrieben haben. Keine Musikdatei wird geändert. |
| 921 | Putting the file back can be undone in Activity. | Sie können die Wiederherstellung der Datei unter „Aktivität“ rückgängig machen. |
| 922 | The verified copies stay in the recovery folder. | Die geprüften Kopien bleiben im Wiederherstellungsordner. |
| 923 | Record the Undo in Activity. | Die Rücknahme unter „Aktivität“ festhalten. |
| 924 | Verify that the sidecar still matches the recorded write. | Prüfen, ob die Begleitdatei noch dem protokollierten Schreibvorgang entspricht. |
| 925 | Check the saved change and its backup. | Die gespeicherte Änderung und ihre Sicherung prüfen. |
| 926 | Record the Undo in Activity. | Die Rücknahme unter „Aktivität“ festhalten. |
| 927 | Record both Undos in Activity. | Beide Rücknahmen unter „Aktivität“ festhalten. |
| 928 | Then undo each repair, newest first, through its own Undo: each checks the file is exactly its result before it puts the original back. | Dann jede Reparatur einzeln rückgängig machen, die neueste zuerst. Vor der Wiederherstellung wird jeweils geprüft, ob die Datei noch genau dem Reparaturergebnis entspricht. |
| 929 | Restore the file from the tag change's verified backup. | Die Datei aus der geprüften Sicherung der Tag-Änderung wiederherstellen. |
| 930 | Any audio repair made before this change stays in place. | Vor dieser Änderung ausgeführte Audioreparaturen bleiben erhalten. |
| 931 | 1 · {n} queued Apply will wait in Approved when you reopen.<br>2 · {n} queued Applies will wait in Approved when you reopen. | 1 · Beim nächsten Öffnen wartet {n} vorgemerkte Anwendung unter „Freigegeben“.<br>2 · Beim nächsten Öffnen warten {n} vorgemerkte Anwendungen unter „Freigegeben“. |
| 932 | 1 · {n} cover will wait in Review when you reopen.<br>2 · {n} covers will wait in Review when you reopen. | 1 · Beim nächsten Öffnen wartet {n} Cover unter „Prüfen“.<br>2 · Beim nächsten Öffnen warten {n} Cover unter „Prüfen“. |
| 933 | Safe Mode · online lookup, automatic processing, and media writes are disabled | Abgesicherter Modus · Online-Suche, automatische Verarbeitung und Schreiben in Mediendateien sind deaktiviert |
| 934 | Check that each file is exactly as the trim left it. | Prüfen, ob jede Datei noch genau dem Stand nach dem Kürzen entspricht. |
| 935 | Record each Undo in Activity and read the file's facts again. | Jede Rücknahme unter „Aktivität“ festhalten und die Angaben zur Datei erneut lesen. |
| 936 | 1 · {n} song has its original file back.<br>2 · {n} songs have their original files back. | 1 · {n} Titel hat seine Originaldatei zurück.<br>2 · {n} Titel haben ihre Originaldateien zurück. |
| 937 | The trimmed files stay in the backup folder. | Die gekürzten Dateien bleiben im Sicherungsordner. |
| 938 | Undo cancelled · nothing changed | Rückgängig machen abgebrochen · nichts geändert |
| 939 | Check each file is exactly as the change left it; a file changed since is refused. | Jede Datei muss genau dem Stand nach der Änderung entsprechen. Später geänderte Dateien werden abgelehnt. |
| 940 | Record the Undo in Activity, which keeps both. | Die Rücknahme unter „Aktivität“ festhalten. Dort bleiben beide Vorgänge erhalten. |
| 941 | Put the verified copy from before the change back in place and verify it. | Die geprüfte Kopie von vor der Änderung wiederherstellen und erneut prüfen. |
| 942 | 1 · {n} file came back from its verified backup.<br>2 · {n} files came back from their verified backups. | 1 · {n} Datei wurde aus ihrer geprüften Sicherung wiederhergestellt.<br>2 · {n} Dateien wurden aus ihren geprüften Sicherungen wiederhergestellt. |
| 943 | The files came back from their verified backups. | Die Dateien wurden aus ihren geprüften Sicherungen wiederhergestellt. |
| 944 | The Undo stays in Activity too; the files' backups stay until backup cleanup. | Auch die Rücknahme bleibt unter „Aktivität“. Die Sicherungen der Dateien bleiben, bis Sicherungen bereinigt werden. |
| 3264 | 1 · Kodi forgot {n} picture<br>2 · Kodi forgot {n} pictures | 1 · Kodi hat {n} Bild vergessen<br>2 · Kodi hat {n} Bilder vergessen |
| 3265 | 1 · Gave back {n} approval<br>2 · Gave back {n} approvals | 1 · {n} Freigabe wiederhergestellt<br>2 · {n} Freigaben wiederhergestellt |
| 3649 | Nothing to clear: no interrupted-stage copy can be cleared now. | Keine unterbrochene Kopie kann derzeit entfernt werden. |
| 3650 | Nothing to clear: the backup folder has no interrupted-stage copies. | Keine unterbrochenen Kopien im Sicherungsordner. |
| 3651 | Available when the cleanup check finishes. | Nach der Bereinigungsprüfung verfügbar. |
| 3652 | Clearing copies is off in Safe Mode. | Entfernen im abgesicherten Modus deaktiviert. |
| 3653 | There is no interrupted-copies cleanup to cancel. | Keine Bereinigung zum Abbrechen. |
| 3654 | The cleanup could not finish. | Bereinigung nicht abgeschlossen. |
| 3655 | Could not update the cleanup. {detail} | Bereinigung nicht aktualisiert. {detail} |
| 3656 | The preview could not be completed: {detail} | Vorschau nicht abgeschlossen: {detail} |
| 3666 | Available after restarting outside Safe Mode. | Nach Neustart außerhalb des abgesicherten Modus verfügbar. |
| 3667 | Choose a recovery entry to check. | Wiederherstellungseintrag zur Prüfung wählen. |
| 3668 | This recovery entry is already resolved. | Eintrag bereits geklärt. |
| 3669 | There are no files to open in Review. | Keine Dateien für die Prüfung vorhanden. |
| 3707 | Available when the running recovery folder check finishes. | Nach Prüfung des Wiederherstellungsordners verfügbar. |
| 3708 | Freeing recovery space is off in Safe Mode. | Im abgesicherten Modus ist die Freigabe deaktiviert. |
| 3709 | Nothing to free with this choice. | Mit dieser Auswahl wird kein Platz frei. |
| 3710 | The preview could not be completed: {detail} | Vorschau nicht abgeschlossen: {detail} |
| 3711 | Recovery space cleanup could not finish | Bereinigung nicht abgeschlossen |

## 2. Übrige Texte nach Seite (16360)

| Seite | Anzahl |
| --- | ---: |
| [Start](../de.po) | 682 |
| [Prüfen](../de.po) | 1941 |
| [Bibliothek](../de.po) | 1450 |
| [Duplikate](../de.po) | 1004 |
| [Aktivität](../de.po) | 856 |
| [Werkzeuge](../de.po) | 6923 |
| [Analysen](../de.po) | 1244 |
| [Einstellungen](../de.po) | 1079 |
| [Einrichtung](../de.po) | 386 |
| [Vollautomatik](../de.po) | 158 |
| [Eingang](../de.po) | 4 |
| [Menüs, Dialoge und Hilfe](../de.po) | 633 |
