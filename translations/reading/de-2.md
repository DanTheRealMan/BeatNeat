# BeatNeat auf Deutsch · Teil 2

[Anleitung und Übersicht aller Teile](de.md)

Platzhalter wie `{count}` ersetzt BeatNeat später durch Werte. Die Zahlen vor den Varianten zeigen, welche Form bei welcher Anzahl erscheint.

## 1. Warnungen und Bestätigungen (1603)

### Zuerst prüfen · mögliche Datenverluste (692)

#### Werkzeuge

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 190 | Look for cleaner copies of the selected damaged MP3 and FLAC files in the mirror folders and take their audio under the files' own tags (asks first). | Sucht in den Spiegelordnern nach besseren Kopien der ausgewählten beschädigten MP3- und FLAC-Dateien. Übernimmt nach Rückfrage deren Audio und behält die bisherigen Tags bei. |
| 196 | Plex did not return the new playlist identity. Check its name in Plex. | Plex hat die Kennung der neuen Wiedergabeliste nicht zurückgegeben. Prüfen Sie den Namen in Plex. |
| 198 | 1 · Leave out {n} matching track beyond the preview.<br>2 · Leave out {n} matching tracks beyond the preview. | 1 · {n} passenden Titel außerhalb der Vorschau auslassen.<br>2 · {n} passende Titel außerhalb der Vorschau auslassen. |
| 199 | Remove {name} from your saved recipes? | „{name}“ aus Ihren gespeicherten Rezepten entfernen? |
| 200 | This sync can merge parts of a split album in Plex. For Various Artists albums it can also merge empty album entries left after tracks move. Plex has no automatic Undo for these merges. | Bei der Synchronisierung können Teile eines aufgeteilten Albums in Plex zusammengeführt werden. Bei Alben von „Various Artists“ gilt das auch für leere Albumeinträge, die nach dem Verschieben von Titeln übrig bleiben. Plex kann dies nicht automatisch rückgängig machen. |
| 201 | End after the active bounded Plex request. Requests already accepted by Plex cannot be recalled. | Nach der laufenden, zeitlich begrenzten Plex-Anfrage beenden. Von Plex bereits angenommene Anfragen lassen sich nicht zurücknehmen. |
| 203 | BeatNeat backs up each file and verifies the copy first. Undo needs the saved backup. | BeatNeat sichert zuerst jede Datei und prüft die Kopie. Um die Änderung rückgängig zu machen, benötigen Sie die Sicherung. |
| 205 | Also remove the identifiers of files whose former release nothing names (the Unverified rows become selectable). | Entfernt auch Kennungen, für die kein Beleg die frühere Ausgabe nennt. Die ungeprüften Zeilen lassen sich dann auswählen. |
| 206 | Plex indexes a renamed file as a new item. Its playlist entries are carried to the new name, and its Plex stars, play count, collections and labels are given to the new item once Plex indexes it, unless Ratings and plays is set to leave them to Plex (then the stars and plays stay only when Plex matches it to the same track again). The file's own rating and play-count tags stay in the file. | Plex nimmt eine umbenannte Datei als neuen Eintrag auf. Die Wiedergabelisten übernehmen den neuen Namen. Nach der Erfassung erhält der neue Eintrag Sterne, Wiedergabezähler, Sammlungen und Labels aus Plex. Wenn Sie „Bewertungen und Wiedergaben“ Plex überlassen, bleiben Sterne und Wiedergaben nur erhalten, wenn Plex denselben Titel wiedererkennt. Die Tags für Bewertung und Wiedergabezahl bleiben in der Datei. |
| 207 | Each file keeps its path. BeatNeat backs it up and verifies the copy first. Undo needs the saved backup. | Jede Datei behält ihren Pfad. BeatNeat sichert sie zuerst und prüft die Kopie. Um die Änderung rückgängig zu machen, benötigen Sie die Sicherung. |
| 208 | Synchronize Plex for the written files, then merge emptied duplicate artists. | Plex für die geänderten Dateien synchronisieren und danach leere doppelte Interpreteneinträge zusammenführen. |
| 209 | After the write, synchronize Plex for the written files and merge the emptied duplicate Plex artists into the one spelling. A Plex merge has no automatic Undo. | Gleicht danach die geänderten Dateien mit Plex ab und führt die nun leeren Interpreteneinträge unter der gewählten Schreibweise zusammen. Diese Zusammenführung in Plex lässt sich nicht automatisch rückgängig machen. |
| 210 | If Plex is enabled, BeatNeat updates it. Artists merged in Plex stay merged. | Wenn Plex aktiviert ist, aktualisiert BeatNeat es. In Plex zusammengeführte Interpreten bleiben zusammengeführt. |
| 211 | Every file of this {operation} goes back to its verified backup from before the write: tags and paths as they were. | Für alle Dateien aus dieser Aktion ({operation}) wird die geprüfte Sicherung vor dem Schreiben wiederhergestellt. Tags und Pfade erhalten wieder ihren ursprünglichen Stand. |
| 212 | Check each file is exactly as the write left it; a file changed since is refused. | Prüfen, ob die Dateien seit dem Schreiben unverändert sind. Geänderte Dateien werden abgelehnt. |
| 213 | Back up each local playlist and write its new lines. | Jede lokale Wiedergabeliste sichern und die neuen Zeilen schreiben. |
| 214 | A full-file backup is kept, so each repair can be undone. | Eine vollständige Sicherungskopie jeder Datei bleibt erhalten. So können Sie jede Reparatur rückgängig machen. |
| 215 | The repair keeps the trimmed bytes for Undo. | Die abgeschnittenen Bytes bleiben erhalten, damit Sie die Reparatur rückgängig machen können. |
| 216 | The repair is one confirmed batch of verified writes: it can't pause or be cancelled part-way, and Undo reverses it. | Alle bestätigten Schreibvorgänge werden in einem Durchgang geprüft und ausgeführt. Sie können die Reparatur weder anhalten noch abbrechen, aber anschließend rückgängig machen. |
| 217 |  · cleanup waiting for {count}: both copies of the original are kept |  · Bereinigung ausstehend: {count}. Beide Kopien des Originals bleiben erhalten |
| 218 | Each file's repair is one step with a backup and a check of the new file: it can't pause or be cancelled part-way, and Undo in Activity takes it back. | Die Reparatur jeder Datei ist ein einziger Schritt mit einer Sicherung und einer Prüfung der neuen Datei. Sie lässt sich nicht mittendrin anhalten oder abbrechen. „Rückgängig“ unter „Aktivität“ nimmt sie zurück. |
| 219 | 1 · The incomplete final MP3 frame of {n} file is trimmed: at most about 26 ms that cannot be decoded. Every complete frame and the tags stay byte for byte. {undo}<br>2 · The incomplete final MP3 frame of {n} files is trimmed: at most about 26 ms that cannot be decoded. Every complete frame and the tags stay byte for byte. {undo} | 1 · Bei {n} Datei wird der unvollständige letzte MP3-Frame entfernt, also höchstens etwa 26 ms, die sich nicht dekodieren lassen. Alle vollständigen Frames und Tags bleiben Byte für Byte erhalten. {undo}<br>2 · Bei {n} Dateien wird der unvollständige letzte MP3-Frame entfernt, also jeweils höchstens etwa 26 ms, die sich nicht dekodieren lassen. Alle vollständigen Frames und Tags bleiben Byte für Byte erhalten. {undo} |
| 220 | Back up each file and verify the copy. | Jede Datei sichern und die Kopie prüfen. |
| 234 | Another copy is in your library: {name}. It is shorter at this place, and BeatNeat can't tell which of the two is complete. Compare them before you trim. | Die Bibliothek enthält eine weitere Kopie: {name}. Sie ist an dieser Stelle kürzer. BeatNeat kann nicht feststellen, welche Kopie vollständig ist. Vergleichen Sie beide vor dem Kürzen. |
| 235 | Near silence, with faint noise in it. Listen before you trim. | Fast still, mit leisen Geräuschen. Hören Sie vor dem Kürzen hinein. |
| 236 | {side}: {seconds} s removed, maybe of the next song | {side}: {seconds} s entfernt, vielleicht vom nächsten Lied |
| 237 | {side}: {seconds} s removed, maybe of the previous song | {side}: {seconds} s entfernt, vielleicht vom vorherigen Lied |
| 238 | BeatNeat cannot tell for certain. Listen and decide. | BeatNeat ist sich nicht sicher. Hören Sie hinein und entscheiden Sie selbst. |
| 240 | Restore the verified backup for the last written track or album? | Geprüfte Sicherung für den zuletzt bearbeiteten Titel oder das zuletzt bearbeitete Album wiederherstellen? |
| 241 | 1 · Write the displayed tag changes for {n} file? A verified backup of the file is kept.<br>2 · Write the displayed tag changes for {n} files? A verified backup is kept for each file. | 1 · Angezeigte Tag-Änderungen in {n} Datei schreiben? Eine geprüfte Sicherung bleibt erhalten.<br>2 · Angezeigte Tag-Änderungen in {n} Dateien schreiben? Für jede Datei bleibt eine geprüfte Sicherung erhalten. |
| 242 | Keep a verified copy of each original. | Geprüfte Kopie jedes Originals behalten. |
| 244 | Apply previewed audio leveling? | Lautstärke wie in der Vorschau anpassen? |
| 245 | The original is kept in the recovery folder for Undo. | Das Original bleibt für „Rückgängig“ im Wiederherstellungsordner. |
| 246 | This lossy re-encode loses audio quality. | Diese verlustbehaftete Neukodierung mindert die Audioqualität. |
| 247 | Apply gain to decoded audio. Re-encoding a lossy file can reduce quality. | Wendet die Verstärkung auf das dekodierte Audio an. Eine erneute Kodierung verlustbehafteter Dateien kann die Qualität mindern. |
| 248 | Remove the old playback tags to keep players from applying the old gain. | Alte Wiedergabe-Tags entfernen, damit Player die alte Verstärkung nicht anwenden. |
| 251 | 1 · {n} file gets the audio of a backup copy that is the same recording and decodes with fewer errors; each file keeps its own tags and cover. The backup copies are only read.<br>2 · {n} files get the audio of a backup copy that is the same recording and decodes with fewer errors; each file keeps its own tags and cover. The backup copies are only read. | 1 · {n} Datei erhält das Audio einer Sicherungskopie derselben Aufnahme mit weniger Dekodierfehlern. Tags und Cover bleiben erhalten. Die Sicherungskopien werden nur gelesen.<br>2 · {n} Dateien erhalten das Audio von Sicherungskopien derselben Aufnahmen mit weniger Dekodierfehlern. Jede Datei behält ihre Tags und ihr Cover. Die Sicherungskopien werden nur gelesen. |
| 252 | audio samples lie past the end of the file: the copy is cut short and its audio is lost | Audiodaten reichen über das Dateiende hinaus. Die Kopie ist abgeschnitten, das fehlende Audio ist verloren |
| 253 | the damaged frames may contain sound. Use a complete copy | die beschädigten Frames enthalten möglicherweise Ton. Verwenden Sie eine vollständige Kopie |
| 254 | the backup copy is another recording | die Sicherungskopie enthält eine andere Aufnahme |
| 255 | 1 · encoded again · {n} sample lost<br>2 · encoded again · {n} samples lost | 1 · neu kodiert · {n} Sample verloren<br>2 · neu kodiert · {n} Samples verloren |
| 256 | its gapless information would change | die Angaben zur lückenlosen Wiedergabe würden sich ändern |
| 257 | removing the first frame could change what you hear | das Entfernen des ersten Frames könnte den hörbaren Ton verändern |
| 258 | May be missing audio. Choose this file in Tools &gt; Audio files &gt; Repair MP3 duration headers to review the proposed changes. | Möglicherweise fehlt Audio. Wählen Sie die Datei unter „Werkzeuge &gt; Audiodateien &gt; MP3-Dauerangaben reparieren“, um die Vorschläge zu prüfen. |
| 259 | its header describes a longer file: it may be cut short | die Kopfzeile gibt eine längere Datei an. Möglicherweise fehlt das Ende |
| 260 | audio appears to be missing. Replace this file with a complete copy | es scheint Audio zu fehlen. Ersetzen Sie die Datei durch eine vollständige Kopie |
| 261 | Remove only the listed unplayed first frames or zero bytes and make any listed header and checksum changes. Both files must decode to identical audio. | Nur die aufgeführten, nicht abgespielten ersten Frames oder Nullbytes entfernen und die aufgeführten Kopfzeilen und Prüfsummen ändern. Beide Dateien müssen nach dem Dekodieren identisches Audio ergeben. |
| 262 | no backup folder is set (Settings &gt; Backups and recovery) | kein Sicherungsordner festgelegt (Einstellungen &gt; Sicherungen und Wiederherstellung) |
| 263 | 1 ·  {n} repair is not finished. Activity gives the reason and the place of the original's copy in the backup folder.<br>2 ·  {n} repairs are not finished. Activity gives the reason and the place of the original's copy in the backup folder. | 1 ·  {n} Reparatur ist noch offen. Unter „Aktivität“ finden Sie den Grund und den Ort der Originalkopie im Sicherungsordner.<br>2 ·  {n} Reparaturen sind noch offen. Unter „Aktivität“ finden Sie den Grund und den Ort der Originalkopie im Sicherungsordner. |
| 264 | Move the original to the recovery folder and verify it, then give the repaired file its name. | Das Original in den Wiederherstellungsordner verschieben und prüfen, dann der reparierten Datei seinen Namen geben. |
| 265 | Remove the unplayed first frame and add {header}. | Ersten, nicht abgespielten Frame entfernen und {header} hinzufügen. |
| 266 | Replace with {header} and a new seek table. The VBRI fields are removed. | Durch {header} und eine neue Sprungtabelle ersetzen. Die VBRI-Felder werden entfernt. |
| 267 | Every file verified; the originals are in the recovery folder and Undo is in Activity. | Alle Dateien sind geprüft. Die Originale liegen im Wiederherstellungsordner. „Rückgängig“ finden Sie unter „Aktivität“. |
| 268 | its header describes a shorter file: listen to it first | die Kopfzeile gibt eine kürzere Datei an. Hören Sie zuerst hinein |
| 269 | May be missing audio.  | Möglicherweise fehlt Audio.  |
| 270 | Remove the zero bytes. This cannot restore missing audio. | Nullbytes entfernen. Fehlendes Audio lässt sich damit nicht wiederherstellen. |
| 272 | Back up each original. | Jedes Original sichern. |
| 278 | Apply these BPM and key tags? | Diese BPM- und Tonart-Tags anwenden? |
| 281 | Keep the original in the backup folder. | Original im Sicherungsordner aufbewahren. |
| 282 | 1 · Trim {n} song?<br>2 · Trim {n} songs? | 1 · {n} Lied kürzen?<br>2 · {n} Lieder kürzen? |
| 283 | {seconds} seconds are cut off in all.  | Insgesamt werden {seconds} Sekunden entfernt.  |
| 285 | 1 · {n} of them are Check it yourself: listen before you trim.<br>2 · {n} of them are Check it yourself: listen before you trim. | 1 · Bei {n} Liedern steht „Selbst prüfen“. Hören Sie vor dem Kürzen hinein.<br>2 · Bei {n} Liedern steht „Selbst prüfen“. Hören Sie vor dem Kürzen hinein. |
| 286 | One of them is Check it yourself: listen before you trim. | Bei einem Lied steht „Selbst prüfen“. Hören Sie vor dem Kürzen hinein. |
| 287 | Undo puts the original files back. | Rückgängig stellt die Originaldateien wieder her. |
| 288 | removed, and {seconds} s of it may be this song's own end | entfernt, davon gehören vielleicht {seconds} s zum Ende dieses Liedes |
| 289 | removed, and {seconds} s of it may be this song's own start | entfernt, davon gehören vielleicht {seconds} s zum Anfang dieses Liedes |
| 290 | Put the copy in its place, under the same name. | Kopie unter demselben Namen an die Stelle des Originals setzen. |
| 291 | The songs of the last trim get their original files back. | Die zuletzt gekürzten Lieder erhalten ihre Originaldateien zurück. |
| 292 | Undo this trim? | Kürzen rückgängig machen? |
| 302 | Images sent to the Windows Recycle Bin are restored there. | Bilder im Windows-Papierkorb werden dort wiederhergestellt. |
| 304 | Undo also reverses companion images this cover write added. | Rückgängig machen entfernt auch die bei diesem Schreibvorgang hinzugefügten Begleitbilder. |
| 305 | 1 · Move the shared images of {n} mixed-album folder to the destinations below.<br>2 · Move the shared images of {n} mixed-album folders to the destinations below. | 1 · Gemeinsame Bilder aus {n} Ordner mit mehreren Alben an die unten genannten Ziele verschieben.<br>2 · Gemeinsame Bilder aus {n} Ordnern mit mehreren Alben an die unten genannten Ziele verschieben. |
| 306 | Upload {covers} and refresh {albums}. | {covers} hochladen und {albums} aktualisieren. |
| 307 | Restore the verified original files from recovery. | Geprüfte Originaldateien aus der Wiederherstellung zurückholen. |
| 308 | Use Undo for images in the recovery folder. Restore Recycle Bin items in Windows. | Mit „Rückgängig“ stellen Sie Bilder aus dem Wiederherstellungsordner wieder her. Stellen Sie Elemente im Papierkorb über Windows wieder her. |
| 309 | Every track is backed up and its cover is verified after writing. | Jeder Titel wird gesichert und sein Cover nach dem Schreiben geprüft. |
| 310 | Undo restores the backed-up covers and removes images this write created. | Rückgängig machen stellt die gesicherten Cover wieder her und entfernt die bei diesem Schreibvorgang erstellten Bilder. |
| 312 | Backup space: {warning} | Speicherplatz für Sicherungen: {warning} |
| 313 | The old pictures are not kept. These cover writes cannot be undone. | Die bisherigen Bilder werden nicht aufbewahrt. Diese Coveränderungen können nicht rückgängig gemacht werden. |
| 314 | Undo can restore {retained} of {total} tracks. The other original pictures are not kept. | Mit „Rückgängig“ wiederherstellbare Titel: {retained} von {total}. Die übrigen Originalbilder werden nicht aufbewahrt. |
| 315 | Restore each file from its verified backup and verify it. | Jede Datei aus ihrer geprüften Sicherung wiederherstellen und prüfen. |
| 316 | 1 · The {n} file this cover write changed is restored from its verified backup.<br>2 · The {n} files this cover write changed are restored from their verified backups. | 1 · Die durch diese Coveränderung geänderte Datei ({n}) wird aus ihrer geprüften Sicherung wiederhergestellt.<br>2 · Die {n} durch diese Coveränderung geänderten Dateien werden aus ihren geprüften Sicherungen wiederhergestellt. |
| 318 | 1 · The front cover is written into {n} file. Each file is backed up and verified first.<br>2 · The front cover is written into {n} files. Each file is backed up and verified first. | 1 · Das Frontcover wird in {n} Datei geschrieben. Die Datei wird vorher gesichert und überprüft.<br>2 · Das Frontcover wird in {n} Dateien geschrieben. Jede Datei wird vorher gesichert und überprüft. |
| 319 | Trim the incomplete final MP3 frame before writing the cover. Undo restores both changes. | Den unvollständigen letzten MP3-Frame vor dem Schreiben des Covers entfernen. „Rückgängig“ macht beide Änderungen rückgängig. |
| 320 | Use the next chosen cover for every album in this audited selection. | Das nächste ausgewählte Cover für jedes Album dieser geprüften Auswahl verwenden. |
| 321 | Files already written stay written. If their backups are kept, Undo can still put them back. | Bereits geschriebene Dateien bleiben geändert. Sind ihre Sicherungen noch vorhanden, lassen sie sich mit „Rückgängig“ wiederherstellen. |
| 324 | If the cover is made smaller, keep a full-size picture in the album folder. | Wird das Cover verkleinert, bleibt ein Bild in voller Größe im Albumordner. |
| 325 | The chosen picture replaces the current front cover. | Das ausgewählte Bild ersetzt das bisherige Frontcover. |
| 326 | Each checked track gets the cover reviewed for its album. Every write is verified. | Jeder markierte Titel erhält das für sein Album geprüfte Cover. Jeder Schreibvorgang wird überprüft. |
| 327 |  The incomplete final frame is trimmed first. Undo restores it. |  Zuerst wird der unvollständige letzte Frame entfernt. „Rückgängig“ stellt ihn wieder her. |
| 330 | Cancelled with {n} left. Files already written stay written. | Abgebrochen. Noch ausstehend: {n}. Gespeicherte Änderungen bleiben erhalten. |
| 331 | Cancelling after the batch being written. Files already written stay written. | Abbruch nach der laufenden Gruppe. Gespeicherte Änderungen bleiben erhalten. |
| 332 | The recovery folder cannot hold the next batch's backups. | Im Wiederherstellungsordner fehlt Platz für die Sicherungen der nächsten Gruppe. |
| 334 | They do not fit: the repair stops at the first batch that cannot be held. | Der Platz reicht nicht. Die Korrektur hält vor der ersten Gruppe an, deren Sicherung nicht mehr hineinpasst. |
| 335 | Only the genre changes, and the name of a track whose path is too long; every other tag and the audio stay. | Nur das Genre und bei zu langem Pfad der Dateiname ändern sich. Alle anderen Tags und das Audio bleiben unverändert. |
| 336 | Pause after the batch being written: what was written stays, and Continue repairs the rest with the same confirmation. | Nach der laufenden Gruppe pausieren. Gespeicherte Änderungen bleiben erhalten. Mit „Fortsetzen“ korrigieren Sie den Rest mit derselben Bestätigung. |
| 337 | 1 · {n} track is renamed to fit: its path is too long to keep.<br>2 · {n} tracks are renamed to fit: their paths are too long to keep. | 1 · {n} Titel wird wegen eines zu langen Pfads umbenannt.<br>2 · {n} Titel werden wegen zu langer Pfade umbenannt. |
| 338 | You can undo a batch in Activity while its verified backups are kept. | Sie können eine Gruppe in „Aktivität“ rückgängig machen, solange ihre geprüften Sicherungen erhalten bleiben. |
| 339 | You can undo a batch in Activity while its verified backups are kept. | Sie können eine Gruppe in „Aktivität“ rückgängig machen, solange ihre geprüften Sicherungen erhalten bleiben. |
| 340 | Restore this batch from its verified backups. | Diese Gruppe aus ihren geprüften Sicherungen wiederherstellen. |
| 341 | Back up each file and check the copy. Write and verify the genre, then record the change. | Jede Datei sichern und die Kopie prüfen. Das Genre schreiben und prüfen, dann die Änderung protokollieren. |
| 343 | Rebuild the playlist in the new order and read it back. | Die Wiedergabeliste in der neuen Reihenfolge neu aufbauen und erneut lesen. |
| 344 | Each removed copy's place goes to the kept copy at the same position; where the playlist holds the kept copy already, the place goes. Smartlists and media files are not touched. | Die behaltene Kopie ersetzt jede entfernte Kopie an derselben Position. Ist sie bereits in der Wiedergabeliste, entfällt der Eintrag der entfernten Kopie. Smartlists und Mediendateien bleiben unverändert. |
| 345 | Each repaired playlist gets back exactly the order it had just before the change. A playlist changed in JRiver since is left alone. | Jede reparierte Wiedergabeliste erhält genau die Reihenfolge zurück, die sie unmittelbar vor der Änderung hatte. Eine seitdem in JRiver geänderte Wiedergabeliste bleibt unberührt. |
| 346 | Rebuild it in its saved order and read it back. | Die Liste in ihrer gesicherten Reihenfolge neu aufbauen und erneut lesen. |
| 347 | Put each removed copy whose places all moved back on JRiver's waiting changes, so its old entry can go in that separate step (only under Remove). | Jede entfernte Kopie, deren Positionen alle neu vergeben wurden, wieder zu den ausstehenden JRiver-Änderungen hinzufügen. So kann ihr alter Eintrag in diesem separaten Schritt entfernt werden (nur unter „Entfernen“). |
| 348 | Replace the existing shared cover | Das vorhandene gemeinsame Cover ersetzen |
| 350 | Check each source and folder again. Back up any replaced picture. | Jede Quelle und jeden Ordner erneut prüfen. Vor dem Ersetzen jedes Bild sichern. |
| 351 | Move the new picture to the recovery folder. | Das neue Bild in den Wiederherstellungsordner verschieben. |
| 352 | Replace this folder's shared picture with the saved album cover. | Das gemeinsame Bild dieses Ordners durch das gespeicherte Albumcover ersetzen. |
| 353 | Restore the original picture from its verified backup. | Das Originalbild aus der geprüften Sicherung wiederherstellen. |
| 354 | The pictures keep their own Undo in Activity. Kodi scans have no Undo. | Das Speichern der Bilder können Sie unter „Aktivität“ weiterhin rückgängig machen. Kodi-Scans lassen sich nicht rückgängig machen. |
| 355 | Verify the backups and refuse any playlist changed since the repair. | Sicherungen prüfen und seit der Reparatur geänderte Wiedergabelisten ablehnen. |
| 356 | Put back the original bytes of the playlists in this repair. | Den ursprünglichen Inhalt der bei dieser Reparatur geänderten Wiedergabelisten wiederherstellen. |
| 357 | Check the exact playlists again, keep verified backups, then replace them. | Die betroffenen Wiedergabelisten erneut prüfen, geprüfte Sicherungskopien aufbewahren und dann die Listen ersetzen. |
| 358 | Removed as a duplicate, but the copy it kept is not in the Library | Als Duplikat entfernt. Die behaltene Kopie fehlt in der Bibliothek. |
| 359 | Removed as a duplicate without a recorded kept copy | Als Duplikat entfernt, ohne dass eine behaltene Kopie verzeichnet wurde |
| 360 | The Bulk Apply that wrote it was interrupted. Use Check and resolve in Activity first. | „Stapel anwenden“ hat sie geschrieben und wurde unterbrochen. Wählen Sie zuerst „Prüfen und lösen“ unter „Aktivität“. |
| 361 | Undo the carries its removal made (playlist entries, ratings) where all copies are back. | Wenn alle Kopien wieder da sind, die beim Entfernen übertragenen Wiedergabelisteneinträge und Bewertungen zurücksetzen. |
| 362 | Check each recovery copy against its removal's record and that its path is free. | Jede Wiederherstellungskopie mit dem Entfernungseintrag abgleichen und prüfen, ob ihr Pfad frei ist. |
| 363 | 1 · {n} file of the same albums come back with them (Recovery: restore whole albums).<br>2 · {n} files of the same albums come back with them (Recovery: restore whole albums). | 1 · {n} weitere Datei aus denselben Alben wird mit wiederhergestellt (Wiederherstellung &gt; Ganze Alben wiederherstellen).<br>2 · {n} weitere Dateien aus denselben Alben werden mit wiederhergestellt (Wiederherstellung &gt; Ganze Alben wiederherstellen). |
| 364 | 1 · {n} file comes back from the recovery folder to the place it was removed from. BeatNeat checks that it is the same file, and never writes over another one.<br>2 · {n} files come back from the recovery folder to the places they were removed from. BeatNeat checks that they are the same files, and never writes over another one. | 1 · {n} Datei kommt aus dem Wiederherstellungsordner an den Ort zurück, von dem sie entfernt wurde. BeatNeat prüft, dass es dieselbe Datei ist, und überschreibt nie eine andere.<br>2 · {n} Dateien kommen aus dem Wiederherstellungsordner an die Orte zurück, von denen sie entfernt wurden. BeatNeat prüft, dass es dieselben Dateien sind, und überschreibt nie eine andere. |
| 365 | Save any existing sidecar to verified recovery before replacing it. | Eine vorhandene Begleitdatei vor dem Ersetzen zur Wiederherstellung sichern und die Sicherung prüfen. |
| 366 | Replace this sidecar after saving its existing bytes to verified recovery. | Diese Begleitdatei ersetzen, nachdem ihr bisheriger Inhalt zur Wiederherstellung gesichert und geprüft wurde. |
| 367 | Review the fields. Replacing the existing file keeps its verified bytes for Undo. | Prüfen Sie die Felder. Beim Ersetzen wird der geprüfte Dateiinhalt gesichert, damit Sie den Vorgang rückgängig machen können. |
| 368 | The saved sidecar changed. Check its entry again before undoing it. | Die gespeicherte Begleitdatei hat sich geändert. Prüfen Sie den Eintrag erneut, bevor Sie das Schreiben rückgängig machen. |
| 369 | merge into {key} | mit {key} zusammenführen |
| 370 | 1 · keep; merge {n} duplicate into it<br>2 · keep; merge {n} duplicates into it | 1 · beibehalten und mit {n} Duplikat zusammenführen<br>2 · beibehalten und mit {n} Duplikaten zusammenführen |
| 371 | Merge the duplicate albums into the primary album in Plex. | Die doppelten Alben in Plex mit dem Hauptalbum zusammenführen. |
| 372 | {duplicates} of {groups} join their primary albums in Plex ({tracks}). Tracks keep their play counts, ratings and playlist entries; the duplicate albums' own ratings and edits are not carried over. | Geplante Zusammenführung in Plex: {duplicates} aus {groups} mit den jeweiligen Hauptalben ({tracks}). Wiedergabezähler, Bewertungen und Wiedergabelisteneinträge der Titel bleiben erhalten. Bewertungen und Änderungen der doppelten Alben selbst werden nicht übernommen. |
| 374 | Merge the duplicate items into the primary item, then set its title where planned. | Die doppelten Einträge mit dem Haupteintrag zusammenführen und dessen Titel gegebenenfalls wie geplant festlegen. |
| 375 | The tool can't undo a merge of Plex artists: Plex doesn't bring back a merged item. Split Apart in Plex Web makes new items. BeatNeat keeps the names and Plex IDs of every merged item, for a repair by hand. | Das Werkzeug kann eine Zusammenführung von Interpreten in Plex nicht rückgängig machen: Plex holt einen zusammengeführten Eintrag nicht zurück. „Trennen“ in Plex Web legt neue Einträge an. BeatNeat behält die Namen und Plex-IDs aller zusammengeführten Einträge für eine Reparatur von Hand. |
| 376 | Items merged: {items} · tracks kept: {tracks} · titles set: {titles}. Only Plex changes: tracks keep their play counts, ratings and playlist entries. | Zusammengeführte Einträge: {items} · beibehaltene Titel: {tracks} · gesetzte Titel: {titles}. Nur Plex wird geändert. Wiedergabezähler, Bewertungen und Wiedergabelisteneinträge der Musiktitel bleiben erhalten. |
| 377 | A Plex merge has no automatic Undo. | Eine Zusammenführung in Plex lässt sich nicht automatisch rückgängig machen. |
| 378 | Undo puts the earlier title, sort title and locks back. When a repair removed the match with an artist, Undo matches the item to that artist again. An item whose title changed since then needs a look first. Tracks that moved to another artist stay where their tags place them. | „Rückgängig“ stellt den früheren Titel, den Sortiertitel und die Sperren wieder her. Hat eine Reparatur die Zuordnung zu einem Interpreten entfernt, ordnet „Rückgängig“ den Eintrag diesem Interpreten wieder zu. Einen Eintrag, dessen Titel sich seitdem geändert hat, müssen Sie zuerst ansehen. Musiktitel, die zu einem anderen Interpreten gewechselt sind, bleiben dort, wo ihre Tags sie einordnen. |
| 379 | Every item of this repair gets its previous title, lock and agent match back. Re-filed tracks stay where their tags file them. | Jeder reparierte Eintrag erhält seinen vorherigen Titel, seine Sperre und seine Agentenzuordnung zurück. Neu zugeordnete Titel bleiben bei dem durch ihre Tags bestimmten Interpreten. |
| 383 | The files already written stay written. Check Activity for available Undo actions. | Gespeicherte Änderungen bleiben erhalten. Unter „Aktivität“ sehen Sie, welche Änderungen Sie rückgängig machen können. |
| 384 | The files already written stay written. | Die bereits geschriebenen Dateien bleiben geändert. |
| 385 | No more files are written. {note} | Es werden keine weiteren Dateien geschrieben. {note} |
| 386 | Files already written stay written. Check Activity for available Undo actions. | Gespeicherte Änderungen bleiben erhalten. Unter „Aktivität“ sehen Sie, welche Änderungen Sie rückgängig machen können. |
| 387 | Tools that change files use these five steps. Apply stays off until a preview has run. File Undo needs a kept backup. | Werkzeuge, die Dateien ändern, verwenden diese fünf Schritte. Erst nach der Vorschau können Sie „Anwenden“ wählen. Zum Rückgängigmachen brauchen Sie die aufbewahrte Sicherung. |
| 388 | Plex keeps one album per folder, so the same album in several folders, or with tags that disagree, shows several times under one artist. This tool lists each group with its cause and merges the groups that can be consolidated into their primary album in Plex. Different releases, artists or editions stay separate; media files never change, and a Plex merge has no automatic Undo. | Plex führt pro Ordner ein Album. Dasselbe Album kann daher bei abweichenden Tags oder mehreren Ordnern mehrfach unter einem Interpreten erscheinen. Dieses Werkzeug zeigt jede Gruppe mit der Ursache und führt geeignete Gruppen in Plex mit ihrem Hauptalbum zusammen. Andere Ausgaben und Interpreten bleiben getrennt. Die Dateien bleiben unverändert. Die Zusammenführung in Plex lässt sich nicht automatisch rückgängig machen. |
| 389 | Clean Kodi's library of songs whose files are gone. Refresh cached covers for a replacement. For a new picture, Kodi must scan the folder. | Entfernt Titel ohne Datei aus der Kodi-Bibliothek. Nach dem Ersetzen eines Covers können Sie den Zwischenspeicher aktualisieren. Für neue Bilder muss Kodi den Ordner einlesen. |
| 390 | Clean removes songs whose files are gone. Refresh cached covers for a replacement. For a new picture, Kodi must scan the folder. | Die Bereinigung entfernt Titel ohne Datei. Aktualisieren Sie nach einem Coverwechsel die zwischengespeicherten Bilder. Bei neuen Bildern muss Kodi den Ordner einlesen. |
| 391 | Merge the checked duplicate items of an artist into its primary item: verified by reading Plex again, with no automatic Undo. It plans first and asks before Plex changes; media files never change. | Führt markierte Duplikate eines Interpreten mit dem Haupteintrag zusammen. Vor der Änderung in Plex sehen Sie eine Vorschau und bestätigen den Vorgang. Anschließend wird Plex zur Kontrolle erneut gelesen. Keine automatische Wiederherstellung. Mediendateien bleiben unverändert. |
| 1662 | 1 · Use the present version of {n} saved file from this filter?<br>2 · Use the present versions of {n} saved files from this filter? | 1 · Die aktuelle Fassung von {n} gespeicherten Datei aus diesem Filter verwenden?<br>2 · Die aktuellen Fassungen von {n} gespeicherten Dateien aus diesem Filter verwenden? |
| 1665 | 1 · Give up the earlier record for {n} selected file?<br>2 · Give up the earlier records for {n} selected files? | 1 · Den früheren Eintrag für {n} ausgewählte Datei aufgeben?<br>2 · Die früheren Einträge für {n} ausgewählte Dateien aufgeben? |
| 1666 | The earlier record is given up. BeatNeat can't tell any more whether this file was damaged before. | Der frühere Eintrag geht verloren. BeatNeat kann dann nicht mehr feststellen, ob diese Datei vorher beschädigt war. |
| 2249 | This decision has no Undo. It was made before BeatNeat kept the earlier record. | Diese Entscheidung lässt sich nicht rückgängig machen. Sie wurde getroffen, bevor BeatNeat den früheren Eintrag aufbewahrt hat. |
| 2250 | Each cover is verified after writing. Tracks without a backup can't be undone. | Jedes Cover wird nach dem Schreiben geprüft. Titel ohne Sicherung lassen sich nicht rückgängig machen. |
| 2708 | Written {when}: {tracks}. Each file gets back exactly what it held before. | Geschrieben {when}: {tracks}. Jede Datei erhält genau das zurück, was sie vorher enthielt. |
| 2709 | Earlier changes could not be read, so their Undo is missing here: {detail} | Frühere Änderungen konnten nicht gelesen werden und lassen sich deshalb hier nicht rückgängig machen: {detail} |
| 2733 | Lossless gain: the audio changes, without encoding it again. | Verlustfreie Pegelanpassung: Das Audio ändert sich, ohne neu kodiert zu werden. |
| 2734 | Re-encode: the audio is encoded again. | Neu kodieren: Das Audio wird neu kodiert. |
| 2735 | Tags only: the audio stays as it is. | Nur Tags: Das Audio bleibt, wie es ist. |
| 2740 | 1 · {n} of them also gets new loudness tags for the track and its album.<br>2 · {n} of them also get new loudness tags for the track and its album. | 1 · {n} davon erhält auch neue Lautstärke-Tags für den Titel und sein Album.<br>2 · {n} davon erhalten auch neue Lautstärke-Tags für den Titel und sein Album. |
| 2741 | 1 · {n} track gets a lossless gain: its audio changes, without encoding it again.<br>2 · {n} tracks get a lossless gain: their audio changes, without encoding it again. | 1 · {n} Titel erhält eine verlustfreie Pegelanpassung: Sein Audio ändert sich, ohne neu kodiert zu werden.<br>2 · {n} Titel erhalten eine verlustfreie Pegelanpassung: Ihr Audio ändert sich, ohne neu kodiert zu werden. |
| 2742 | 1 · {n} track is encoded again: its audio changes.<br>2 · {n} tracks are encoded again: their audio changes. | 1 · {n} Titel wird neu kodiert: Sein Audio ändert sich.<br>2 · {n} Titel werden neu kodiert: Ihr Audio ändert sich. |
| 2743 | 1 · {n} track gets loudness tags. Its audio stays as it is.<br>2 · {n} tracks get loudness tags. Their audio stays as it is. | 1 · {n} Titel erhält Lautstärke-Tags. Sein Audio bleibt, wie es ist.<br>2 · {n} Titel erhalten Lautstärke-Tags. Ihr Audio bleibt, wie es ist. |
| 2746 | 1 · {n} lossy file is encoded again, which loses audio quality.<br>2 · {n} lossy files are encoded again, which loses audio quality. | 1 · {n} verlustbehaftete Datei wird neu kodiert. Dabei geht Audioqualität verloren.<br>2 · {n} verlustbehaftete Dateien werden neu kodiert. Dabei geht Audioqualität verloren. |
| 2748 | 1 · {n} file becomes another file. Its original is kept for Undo.<br>2 · {n} files become other files. Their originals are kept for Undo. | 1 · {n} Datei wird zu einer anderen Datei. Ihr Original wird zum Rückgängigmachen aufbewahrt.<br>2 · {n} Dateien werden zu anderen Dateien. Ihre Originale werden zum Rückgängigmachen aufbewahrt. |
| 2752 | 1 · {n} track gets the listed change.<br>2 · {n} tracks get the listed changes. | 1 · {n} Titel erhält die aufgeführte Änderung.<br>2 · {n} Titel erhalten die aufgeführten Änderungen. |
| 2754 | 1 · {n} track has loudness tags for its old audio. They are removed.<br>2 · {n} tracks have loudness tags for their old audio. They are removed. | 1 · {n} Titel hat Lautstärke-Tags für sein bisheriges Audio. Sie werden entfernt.<br>2 · {n} Titel haben Lautstärke-Tags für ihr bisheriges Audio. Sie werden entfernt. |
| 2755 | 1 · {n} track has loudness tags already. They get new values.<br>2 · {n} tracks have loudness tags already. They get new values. | 1 · {n} Titel hat schon Lautstärke-Tags. Sie erhalten neue Werte.<br>2 · {n} Titel haben schon Lautstärke-Tags. Sie erhalten neue Werte. |
| 2759 | Verified backups kept. | Geprüfte Sicherungen wurden aufbewahrt. |
| 2763 | The background server may have gone on. Look in Activity. | Der Hintergrundserver hat vielleicht weitergemacht. Sehen Sie unter „Aktivität“ nach. |
| 2775 | Each group of changes needs its own preview and confirmation. | Jede Gruppe von Änderungen erfordert eine eigene Vorschau und Bestätigung. |
| 2778 | Not known if it was changed. Look in Activity. | Es ist nicht bekannt, ob dieser Titel geändert wurde. Sehen Sie unter „Aktivität“ nach. |
| 2779 | 1 · {n} file stays as it is: {detail}<br>2 · {n} files stay as they are. {detail} | 1 · {n} Datei bleibt, wie sie ist: {detail}<br>2 · {n} Dateien bleiben, wie sie sind. {detail} |
| 2780 | 1 · Cancelled. {n} change stays. Undo goes on with it.<br>2 · Cancelled. {n} changes stay. Undo goes on with them. | 1 · Abgebrochen. {n} Änderung bleibt bestehen. „Rückgängig machen“ macht damit weiter.<br>2 · Abgebrochen. {n} Änderungen bleiben bestehen. „Rückgängig machen“ macht damit weiter. |
| 2781 | 1 · {n} file gets back exactly what it held before.<br>2 · {n} files get back exactly what they held before. | 1 · {n} Datei erhält genau das zurück, was sie vorher enthielt.<br>2 · {n} Dateien erhalten genau das zurück, was sie vorher enthielten. |
| 2782 | You can undo this change in Activity. | Diese Änderung können Sie unter „Aktivität“ rückgängig machen. |
| 2783 | Undo these changes? | Diese Änderungen rückgängig machen? |
| 2785 | Cancelled. The changes already made stay made. | Abgebrochen. Bereits vorgenommene Änderungen bleiben bestehen. |
| 2786 | Writing stopped before it was finished. | Das Schreiben wurde vorzeitig beendet. |
| 2787 | In tests 49 of 59 suggested moods (83%) matched what listeners said. Play a few before you fill many. | In Tests stimmten 49 von 59 vorgeschlagenen Stimmungen (83 %) mit dem Urteil von Hörern überein. Hören Sie sich einige Titel an, bevor Sie viele Tags ausfüllen. |
| 2788 | In tests 49 of 59 suggested moods (83%) were right | In Tests waren 49 von 59 vorgeschlagenen Stimmungen (83 %) richtig |
| 2803 | Fills empty mood tags only | Füllt nur leere Stimmungs-Tags aus |
| 2804 | 1 · Filled {n} mood tag. Verified backup kept.<br>2 · Filled {n} mood tags. Verified backups kept. | 1 · {n} Stimmungs-Tag ausgefüllt. Geprüfte Sicherung wurde aufbewahrt.<br>2 · {n} Stimmungs-Tags ausgefüllt. Geprüfte Sicherungen wurden aufbewahrt. |
| 2815 | 1 · Fill the empty mood tag of {n} track?<br>2 · Fill the empty mood tags of {n} tracks? | 1 · Das leere Stimmungs-Tag von {n} Titel ausfüllen?<br>2 · Die leeren Stimmungs-Tags von {n} Titeln ausfüllen? |
| 2816 | 1 · Fill {n} mood tag<br>2 · Fill {n} mood tags | 1 · {n} Stimmungs-Tag ausfüllen<br>2 · {n} Stimmungs-Tags ausfüllen |
| 2817 | 1 · {n} track is left out<br>2 · {n} tracks are left out | 1 · {n} Titel wird ausgelassen<br>2 · {n} Titel werden ausgelassen |
| 2818 | Each track gets the mood its measurement suggests: {moods}. | Jeder Titel erhält die Stimmung, die seine Messung vorschlägt: {moods}. |
| 2819 | One Undo, here or in Activity, puts every file back, also after a restart. Verified backups are kept. | Einmal „Rückgängig machen“, hier oder unter „Aktivität“, stellt alle Dateien wieder her, auch nach einem Neustart. Geprüfte Sicherungen werden aufbewahrt. |
| 2821 | The file has a mood tag. BeatNeat leaves it as it is. | Die Datei hat ein Stimmungs-Tag. BeatNeat lässt es, wie es ist. |
| 2823 | 1 · Undo the mood tag of {n} track?<br>2 · Undo the mood tags of {n} tracks? | 1 · Stimmungs-Tag von {n} Titel rückgängig machen?<br>2 · Stimmungs-Tags von {n} Titeln rückgängig machen? |
| 2826 | 1 · {n} original file was already back.<br>2 · {n} original files were already back. | 1 · {n} Originaldatei war bereits wiederhergestellt.<br>2 · {n} Originaldateien waren bereits wiederhergestellt. |
| 2827 | 1 · {n} file was put back before. A later repair may have changed it. Look in Activity.<br>2 · {n} files were put back before. A later repair may have changed them. Look in Activity. | 1 · {n} Datei wurde schon früher wiederhergestellt. Eine spätere Reparatur hat sie möglicherweise geändert. Sehen Sie unter „Aktivität“ nach.<br>2 · {n} Dateien wurden schon früher wiederhergestellt. Eine spätere Reparatur hat sie möglicherweise geändert. Sehen Sie unter „Aktivität“ nach. |
| 2829 | The sound could not be matched to the original, so some of it may already be damaged. After the repair, nothing shows that any more. Listen to the song or compare it with a backup first, and tick it only if it sounds right. | Der Ton ließ sich nicht mit dem Original abgleichen und könnte bereits beschädigt sein. Nach der Reparatur ist das nicht mehr erkennbar. Hören Sie zuerst das Lied an oder vergleichen Sie es mit einer Sicherung. Markieren Sie es nur, wenn es richtig klingt. |
| 2830 | Music may have been in these gaps. After the repair, nothing shows where. Listen to the song, and tick it only if it sounds complete. | In diesen Lücken war vielleicht Musik. Nach der Reparatur ist nicht mehr zu erkennen, wo. Hören Sie sich den Titel an und kreuzen Sie ihn nur an, wenn er vollständig klingt. |
| 2831 | The length tag says that the song lasts longer than what plays, so music may be missing. Listen to the song, and tick it only if it sounds complete. | Laut Dauer-Tag ist der Titel länger als das, was abgespielt wird. Vielleicht fehlt also Musik. Hören Sie sich den Titel an und kreuzen Sie ihn nur an, wenn er vollständig klingt. |
| 2832 | The file also holds about {seconds} seconds of audio in another format. After the repair, players may show {after} and stop there. Tick it only if that is the right length. | Die Datei enthält außerdem etwa {seconds} Sekunden Audio in einem anderen Format. Nach der Reparatur zeigen Player möglicherweise {after} an und hören dort auf. Kreuzen Sie die Datei nur an, wenn das die richtige Länge ist. |
| 2833 | May lose audio. Choose the file in Tools &gt; Audio files &gt; Repair files. | Dabei geht möglicherweise Audio verloren. Wählen Sie die Datei unter „Werkzeuge &gt; Audiodateien &gt; Dateien reparieren“ aus. |
| 2834 | Tags, covers and ratings stay. Each new file is checked before it takes the old one's place, and the original is kept. | Tags, Cover und Bewertungen bleiben erhalten. Jede neue Datei wird geprüft, bevor sie den Platz der alten einnimmt, und das Original wird aufbewahrt. |
| 2835 | 1 · {n} file changed since the check and is left out.<br>2 · {n} files changed since the check and are left out. | 1 · {n} Datei hat sich seit der Prüfung geändert und wird ausgelassen.<br>2 · {n} Dateien haben sich seit der Prüfung geändert und werden ausgelassen. |
| 2836 | 1 · {n} file may be missing audio. You ticked it yourself. After the repair, nothing shows that any more.<br>2 · {n} files may be missing audio. You ticked them yourself. After the repair, nothing shows that any more. | 1 · In {n} Datei fehlt möglicherweise Audio. Sie haben sie selbst angekreuzt. Nach der Reparatur ist das an nichts mehr zu erkennen.<br>2 · In {n} Dateien fehlt möglicherweise Audio. Sie haben sie selbst angekreuzt. Nach der Reparatur ist das an nichts mehr zu erkennen. |
| 2837 | 1 · {n} file is no longer in the library and is left out.<br>2 · {n} files are no longer in the library and are left out. | 1 · {n} Datei ist nicht mehr in der Bibliothek und wird ausgelassen.<br>2 · {n} Dateien sind nicht mehr in der Bibliothek und werden ausgelassen. |
| 2838 | Another window or program is making these repairs now. Look in Activity. | Ein anderes Fenster oder Programm führt diese Reparaturen gerade aus. Sehen Sie unter „Aktivität“ nach. |
| 2839 | Stopped before it finished. Check again to see which files still need a repair. | Vorzeitig beendet. Prüfen Sie erneut, um zu sehen, welche Dateien noch eine Reparatur brauchen. |
| 2840 | 1 · {n} file could not be repaired. This repair left it as it was.<br>2 · {n} files could not be repaired. This repair left them as they were. | 1 · {n} Datei konnte nicht repariert werden. Diese Reparatur hat sie so gelassen, wie sie war.<br>2 · {n} Dateien konnten nicht repariert werden. Diese Reparatur hat sie so gelassen, wie sie waren. |
| 2844 | 1 · The repair of {n} file is undone.<br>2 · The repairs of {n} files are undone. | 1 · Die Reparatur von {n} Datei ist rückgängig gemacht.<br>2 · Die Reparaturen von {n} Dateien sind rückgängig gemacht. |
| 2847 | Only the first of its two repairs was made. | Nur die erste ihrer beiden Reparaturen wurde ausgeführt. |
| 2848 | Its repair did not finish. Activity says why. | Ihre Reparatur wurde nicht abgeschlossen. Der Grund steht unter „Aktivität“. |
| 2849 | It is not known whether the file was repaired. Look in Activity. | Es ist nicht bekannt, ob die Datei repariert wurde. Sehen Sie unter „Aktivität“ nach. |
| 2911 | {file}: may be missing audio, ticked by you | {file}: Möglicherweise fehlt Audio, von Ihnen angekreuzt |
| 2913 | The background server does not answer. It may have gone on. Look in Activity. | Der Hintergrundserver antwortet nicht. Möglicherweise hat er weitergemacht. Sehen Sie unter „Aktivität“ nach. |
| 2914 | {repair} (may be missing audio) | {repair} (möglicherweise fehlt Audio) |
| 2917 | Look for a complete copy in Tools &gt; Audio files &gt; Compare with backup copies. | Suchen Sie unter „Werkzeuge &gt; Audiodateien &gt; Mit Sicherungen vergleichen“ nach einer vollständigen Kopie. |
| 2918 | The original is kept, and Undo puts it back. | Das Original wird aufbewahrt. „Rückgängig machen“ stellt es wieder her. |
| 2920 | 1 · {n} file got only the first of its two repairs.<br>2 · {n} files got only the first of their two repairs. | 1 · Bei {n} Datei wurde nur die erste ihrer beiden Reparaturen ausgeführt.<br>2 · Bei {n} Dateien wurde nur die erste ihrer beiden Reparaturen ausgeführt. |
| 2926 | 1 · {n} file was put back before and then repaired again. It is repaired now.<br>2 · {n} files were put back before and then repaired again. They are repaired now. | 1 · {n} Datei wurde schon früher wiederhergestellt und danach erneut repariert. Sie ist jetzt repariert.<br>2 · {n} Dateien wurden schon früher wiederhergestellt und danach erneut repariert. Sie sind jetzt repariert. |
| 2927 | Choose which files to check and which repairs to look for. The check only reads. Every repair keeps the tags, covers and ratings, checks the new file before it takes the old one's place, and keeps the original for Undo. | Wählen Sie, welche Dateien geprüft werden und nach welchen Reparaturen gesucht wird. Die Prüfung liest nur. Jede Reparatur erhält Tags, Cover und Bewertungen, prüft die neue Datei, bevor sie den Platz der alten einnimmt, und bewahrt das Original zum Rückgängigmachen auf. |
| 2928 | 1 · Repair {n} file<br>2 · Repair {n} files | 1 · {n} Datei reparieren<br>2 · {n} Dateien reparieren |
| 2930 | 1 · {n} file could not be put back. Undo tries it again.<br>2 · {n} files could not be put back. Undo tries them again. | 1 · {n} Datei konnte nicht wiederhergestellt werden. „Rückgängig machen“ versucht es noch einmal.<br>2 · {n} Dateien konnten nicht wiederhergestellt werden. „Rückgängig machen“ versucht es noch einmal. |
| 2931 | The original files come back exactly as they were. | Die Originaldateien kommen genau so zurück, wie sie waren. |
| 2932 | 1 · Undo the repair of {n} file<br>2 · Undo the repair of {n} files | 1 · Reparatur von {n} Datei rückgängig machen<br>2 · Reparatur von {n} Dateien rückgängig machen |
| 2933 | 1 · {n} file has a repair that did not finish. Activity says why.<br>2 · {n} files have a repair that did not finish. Activity says why. | 1 · Bei {n} Datei wurde die Reparatur nicht abgeschlossen. Der Grund steht unter „Aktivität“.<br>2 · Bei {n} Dateien wurde die Reparatur nicht abgeschlossen. Der Grund steht unter „Aktivität“. |
| 2934 | 1 · It is not known whether {n} file was repaired.<br>2 · It is not known whether {n} files were repaired. | 1 · Es ist nicht bekannt, ob {n} Datei repariert wurde.<br>2 · Es ist nicht bekannt, ob {n} Dateien repariert wurden. |
| 2937 | A silent extra piece at the start gives players the wrong length. The repair removes it without changing the sound. | Ein zusätzlicher stiller Abschnitt am Anfang verfälscht die Spieldauer. Die Reparatur entfernt ihn, ohne den Ton zu ändern. |
| 2938 | Some players may skip parts of the song. Repair files rebuilds the file from the sound it can read. | Einige Player könnten Teile des Lieds überspringen. „Dateien reparieren“ baut die Datei aus dem lesbaren Ton neu auf. |
| 2939 | {seconds} seconds of audio can't be read any more. No repair brings them back. | {seconds} Sekunden Audio sind nicht mehr lesbar. Keine Reparatur bringt sie zurück. |
| 2941 | The song ends abruptly. The repair removes the broken ending. If music is missing, look for a complete copy first. | Das Lied bricht abrupt ab. Die Reparatur entfernt das defekte Ende. Fehlt Musik, suchen Sie zuerst eine vollständige Kopie. |
| 2942 | Empty gaps interrupt this MP3. The repair removes the gaps. | Lücken unterbrechen diese MP3-Datei. Die Reparatur entfernt sie. |
| 2948 | Only tags change. Each file gets a verified backup first. | Nur Tags ändern sich. Von jeder Datei wird zuerst eine geprüfte Sicherung angelegt. |
| 2954 | Only one place gave this tempo. Listen before you write it. | Nur eine Stelle ergab dieses Tempo. Hören Sie sich den Titel an, bevor Sie es schreiben. |
| 2958 | 1 · Write the listed tags to {n} track?<br>2 · Write the listed tags to {n} tracks? | 1 · Die aufgeführten Tags in {n} Titel schreiben?<br>2 · Die aufgeführten Tags in {n} Titel schreiben? |
| 2959 | A song whose tag says something else is listed with both values. Nothing changes until you tick it and apply. | Ein Titel, in dessen Tag etwas anderes steht, wird mit beiden Werten aufgeführt. Nichts ändert sich, bis Sie ihn ankreuzen und die Änderung anwenden. |
| 2960 | 1 · {n} tag that has a value gets another one.<br>2 · {n} tags that have a value get another one. | 1 · {n} Tag, das schon einen Wert hat, erhält einen anderen.<br>2 · {n} Tags, die schon einen Wert haben, erhalten einen anderen. |
| 2965 | 1 · Undo the BPM and key tags of {n} track?<br>2 · Undo the BPM and key tags of {n} tracks? | 1 · BPM- und Tonart-Tags von {n} Titel rückgängig machen?<br>2 · BPM- und Tonart-Tags von {n} Titeln rückgängig machen? |
| 2968 | 1 · {n} in doubt: {file}. {detail}<br>2 · {n} in doubt. The first one is {file}. {detail} | 1 · {n} unklar: {file}. {detail}<br>2 · {n} unklar. Der erste: {file}. {detail} |
| 3000 | Saving your choice did not finish: {detail} It may have been saved anyway. Check again. | Das Speichern Ihrer Auswahl wurde nicht abgeschlossen: {detail} Sie ist möglicherweise trotzdem gespeichert. Prüfen Sie erneut. |
| 3001 | The action did not finish: {detail} It may have been saved anyway. Check again. | Die Aktion wurde nicht abgeschlossen: {detail} Möglicherweise wurde trotzdem gespeichert. Prüfen Sie erneut. |
| 3002 | Undo can take back only a part of these changes. | „Rückgängig“ kann nur einen Teil dieser Änderungen zurücknehmen. |
| 3003 | 1 · {n} file may have changed and could not be put back. Look in Activity.<br>2 · {n} files may have changed and could not be put back. Look in Activity. | 1 · {n} Datei hat sich möglicherweise geändert und konnte nicht wiederhergestellt werden. Sehen Sie unter „Aktivität“ nach.<br>2 · {n} Dateien haben sich möglicherweise geändert und konnten nicht wiederhergestellt werden. Sehen Sie unter „Aktivität“ nach. |
| 3004 | This was cancelled in Activity before it finished. Activity shows what was done. | Der Vorgang wurde unter „Aktivität“ vorzeitig abgebrochen. Dort sehen Sie, was bis dahin erledigt wurde. |
| 3005 | Another program changed the album or the album artist in this file after the last scan, so it is left alone. Scan its folder, then check again. | Ein anderes Programm hat nach dem letzten Scan das Album oder den Albuminterpreten in dieser Datei geändert. Deshalb bleibt sie unangetastet. Scannen Sie ihren Ordner und prüfen Sie dann erneut. |
| 3006 | Its new parts are joined again (no Undo) | Die neuen Teile werden wieder zusammengeführt (kein Rückgängig) |
| 3008 | These can be another artist, so each one waits for your tick. | Dahinter kann ein anderer Interpret stecken. Deshalb wartet jeder Eintrag auf Ihr Häkchen. |
| 3009 | 1 · The artist and album artist tags change in {n} file.<br>2 · The artist and album artist tags change in {n} files. | 1 · Die Tags für Interpret und Albuminterpret ändern sich in {n} Datei.<br>2 · Die Tags für Interpret und Albuminterpret ändern sich in {n} Dateien. |
| 3010 | Plex can split an album while the names change. BeatNeat then joins its new parts again, which has no Undo. | Plex kann ein Album aufteilen, während sich die Namen ändern. BeatNeat führt die neuen Teile dann wieder zusammen. Das lässt sich nicht rückgängig machen. |
| 3011 | 1 · Your spelling for {n} artist is saved as your choice, also when you cancel here.<br>2 · Your spellings for {n} artists are saved as your choice, also when you cancel here. | 1 · Ihre Schreibweise für {n} Interpreten ist als Ihre Auswahl gespeichert, auch wenn Sie hier abbrechen.<br>2 · Ihre Schreibweisen für {n} Interpreten sind als Ihre Auswahl gespeichert, auch wenn Sie hier abbrechen. |
| 3012 | 1 · Then Plex merges {n} duplicate artist with {songs}. BeatNeat can't undo a Plex merge.<br>2 · Then Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge. | 1 · Danach führt Plex {n} doppelten Interpreten zusammen ({songs}). BeatNeat kann eine Zusammenführung in Plex nicht rückgängig machen.<br>2 · Danach führt Plex {n} doppelte Interpreten zusammen ({songs}). BeatNeat kann eine Zusammenführung in Plex nicht rückgängig machen. |
| 3013 | 1 · No file is written, because your files already agree. Plex merges {n} duplicate artist with {songs}. BeatNeat can't undo a Plex merge.<br>2 · No file is written, because your files already agree. Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge. | 1 · Es wird keine Datei geschrieben, weil Ihre Dateien schon übereinstimmen. Plex führt {n} doppelten Interpreten zusammen ({songs}). BeatNeat kann eine Zusammenführung in Plex nicht rückgängig machen.<br>2 · Es wird keine Datei geschrieben, weil Ihre Dateien schon übereinstimmen. Plex führt {n} doppelte Interpreten zusammen ({songs}). BeatNeat kann eine Zusammenführung in Plex nicht rückgängig machen. |
| 3014 | 1 · {n} of them gets a new name from your template.<br>2 · {n} of them get a new name from your template. | 1 · {n} davon erhält einen neuen Namen nach Ihrer Vorlage.<br>2 · {n} davon erhalten einen neuen Namen nach Ihrer Vorlage. |
| 3015 | 1 · Plex merged {n} artist. No file was written.<br>2 · Plex merged {n} artists. No file was written. | 1 · Plex hat {n} Interpreten zusammengeführt. Es wurde keine Datei geschrieben.<br>2 · Plex hat {n} Interpreten zusammengeführt. Es wurde keine Datei geschrieben. |
| 3017 | 1 · {n} file could not be written. Activity shows why.<br>2 · {n} files could not be written. Activity shows why. | 1 · {n} Datei konnte nicht geschrieben werden. Der Grund steht unter „Aktivität“.<br>2 · {n} Dateien konnten nicht geschrieben werden. Der Grund steht unter „Aktivität“. |
| 3019 | You ticked both artists, so these files take the second name: {names}. | Sie haben beide Interpreten angekreuzt. Diese Dateien erhalten deshalb den zweiten Namen: {names}. |
| 3020 | The artist that Plex keeps changed after the question. Check again to merge it. | Der Interpret, den Plex behält, hat sich nach der Rückfrage geändert. Prüfen Sie erneut, um die beiden zusammenzuführen. |
| 3021 | 1 · {n} artist changed since this check and is left out. Check again to see it.<br>2 · {n} artists changed since this check and are left out. Check again to see them. | 1 · {n} Interpret hat sich seit dieser Prüfung geändert und wird ausgelassen. Prüfen Sie erneut, um ihn zu sehen.<br>2 · {n} Interpreten haben sich seit dieser Prüfung geändert und werden ausgelassen. Prüfen Sie erneut, um sie zu sehen. |
| 3023 | 1 · The check got no answer from Plex, so {n} artist is left out. Check again.<br>2 · The check got no answer from Plex, so {n} artists are left out. Check again. | 1 · Plex hat bei der Prüfung nicht geantwortet. Deshalb wird {n} Interpret ausgelassen. Prüfen Sie erneut.<br>2 · Plex hat bei der Prüfung nicht geantwortet. Deshalb werden {n} Interpreten ausgelassen. Prüfen Sie erneut. |
| 3024 | Undo puts your files back. BeatNeat can't undo a merge in Plex. | „Rückgängig“ stellt Ihre Dateien wieder her. Eine Zusammenführung in Plex kann BeatNeat nicht rückgängig machen. |
| 3025 | 1 · Merge {n} artist in Plex<br>2 · Merge {n} artists in Plex | 1 · {n} Interpreten in Plex zusammenführen<br>2 · {n} Interpreten in Plex zusammenführen |
| 3026 | BeatNeat can't undo a merge in Plex, so this artist waits for your tick. | BeatNeat kann eine Zusammenführung in Plex nicht rückgängig machen. Deshalb wartet dieser Interpret auf Ihr Häkchen. |
| 3028 | It wasn't in the question you confirmed. Check again to merge it. | Dieser Interpret stand nicht in der Rückfrage, die Sie bestätigt haben. Prüfen Sie erneut, um ihn zusammenzuführen. |
| 3029 | With your backup setting this can't be undone, so this artist waits for your tick. | Mit Ihrer Sicherungseinstellung lässt sich das nicht rückgängig machen. Deshalb wartet dieser Interpret auf Ihr Häkchen. |
| 3030 | Plex has no artist with this spelling yet, so nothing joins it in this run. Check again afterwards. | In Plex gibt es noch keinen Interpreten mit dieser Schreibweise. In diesem Durchlauf wird deshalb nichts mit ihm zusammengeführt. Prüfen Sie danach erneut. |
| 3031 | Not merged in Plex: “{name}”. {reason} | Nicht in Plex zusammengeführt: „{name}“. {reason} |
| 3032 | 1 · Nothing was written: {n} file can't be changed now. “Show every step” says why.<br>2 · Nothing was written: {n} files can't be changed now. “Show every step” says why. | 1 · Es wurde nichts geschrieben: {n} Datei lässt sich jetzt nicht ändern. Den Grund sehen Sie mit „Schritte anzeigen“.<br>2 · Es wurde nichts geschrieben: {n} Dateien lassen sich jetzt nicht ändern. Den Grund sehen Sie mit „Schritte anzeigen“. |
| 3034 | Plex did not take over everything. “Show every step” says what. | Plex hat nicht alles übernommen. Was fehlt, sehen Sie mit „Schritte anzeigen“. |
| 3035 | {names}. After the files are written they merge into one. | {names}. Nach dem Schreiben der Dateien werden sie zu einem Interpreten zusammengeführt. |
| 3036 | It changed in Plex after the question. Check again to merge it. | Dieser Interpret hat sich nach der Rückfrage in Plex geändert. Prüfen Sie erneut, um ihn zusammenzuführen. |
| 3037 | Plex did not answer, so no artist was merged there. | Plex hat nicht geantwortet. Dort wurde deshalb kein Interpret zusammengeführt. |
| 3038 | After the files are written, Plex reads them again and merges its duplicate artists. BeatNeat can't undo a Plex merge, so those artists wait for your tick. | Nach dem Schreiben liest Plex die Dateien neu ein und führt seine doppelten Interpreten zusammen. BeatNeat kann eine Zusammenführung in Plex nicht rückgängig machen. Deshalb warten diese Interpreten auf Ihr Häkchen. |
| 3040 | BeatNeat chooses the spelling of the selected artist again. No file changes. | BeatNeat wählt die Schreibweise des ausgewählten Interpreten wieder selbst. Keine Datei ändert sich. |
| 3042 | This artist changed since the check, so the write left it out. Check again to see it. | Dieser Interpret hat sich seit der Prüfung geändert und wurde beim Schreiben ausgelassen. Prüfen Sie erneut, um ihn zu sehen. |
| 3044 | The check got no answer from Plex, so the write left this artist out. Check again. | Plex hat bei der Prüfung nicht geantwortet. Deshalb wurde dieser Interpret beim Schreiben ausgelassen. Prüfen Sie erneut. |
| 3046 | Merge the duplicate artists in Plex. One that changed since is left out. | Doppelte Interpreten in Plex zusammenführen. Hat sich einer seitdem geändert, wird er ausgelassen. |
| 3048 | 1 · Undo restored {n} file.<br>2 · Undo restored {n} files. | 1 · „Rückgängig“ hat {n} Datei wiederhergestellt.<br>2 · „Rückgängig“ hat {n} Dateien wiederhergestellt. |
| 3049 | An alias, a typo or an accent can be another artist. Tick it only when it is the same one. | Hinter einem Alias, einem Tippfehler oder einem Akzent kann ein anderer Interpret stecken. Setzen Sie das Häkchen nur, wenn es derselbe ist. |
| 3050 | The last write did not finish this artist. Check again to see what is left. | Beim letzten Schreiben wurde dieser Interpret nicht fertig. Prüfen Sie erneut, um zu sehen, was noch fehlt. |
| 3051 | Your files use this spelling. Plex still lists the artist more than once, so only Plex changes. | Ihre Dateien verwenden diese Schreibweise. Plex führt den Interpreten aber noch mehr als einmal auf. Deshalb ändert sich nur Plex. |
| 3053 | Plex or MusicBrainz lists these as different artists, so BeatNeat keeps them apart. | Plex oder MusicBrainz führt diese Namen als verschiedene Interpreten. Deshalb hält BeatNeat sie getrennt. |
| 3055 | No track was changed. | Es wurde kein Titel geändert. |
| 3056 | Some tracks may be changed already. Look in Activity. | Einige Titel sind möglicherweise schon geändert. Sehen Sie unter „Aktivität“ nach. |
| 3057 | 1 · {n} track was changed before that. Activity lists it.<br>2 · {n} tracks were changed before that. Activity lists them. | 1 · Davor wurde {n} Titel geändert. Er steht unter „Aktivität“.<br>2 · Davor wurden {n} Titel geändert. Sie stehen unter „Aktivität“. |
| 3061 | Files may have changed since this check. | Dateien haben sich seit dieser Prüfung möglicherweise geändert. |
| 3063 | Nothing was written. | Es wurde nichts geschrieben. |
| 3064 | Pause waits for the batch being written. What is written stays written. | „Pausieren“ wartet auf den Stapel, der gerade geschrieben wird. Was geschrieben ist, bleibt geschrieben. |
| 3066 | Check compares the genres of every track with your genre rules. No file changes. | „Prüfen“ vergleicht die Genres aller Titel mit Ihren Genreregeln. Keine Datei ändert sich. |
| 3068 | 1 · {n} track holds a genre that can't be written, so it is left out.<br>2 · {n} tracks hold a genre that can't be written, so they are left out. | 1 · {n} Titel enthält ein Genre, das sich nicht schreiben lässt, und wird deshalb ausgelassen.<br>2 · {n} Titel enthalten ein Genre, das sich nicht schreiben lässt, und werden deshalb ausgelassen. |
| 3069 | Repair reads these tracks again and shows the changes before anything is written. | Die Korrektur liest diese Titel erneut und zeigt die Änderungen, bevor etwas geschrieben wird. |
| 3071 | Activity can undo verified fields. | In Aktivität lassen sich geprüfte Felder zurücksetzen. |
| 3072 | Album and date are cleared | Album und Datum werden geleert |
| 3074 | Ends after the current request to Plex. It asks first. | Endet nach der laufenden Anfrage an Plex. Sie werden vorher gefragt. |
| 3075 | Cancelled. Nothing was sent to Plex. | Abgebrochen. Es wurde nichts an Plex gesendet. |
| 3076 | Cancelled. Plex keeps what it already received. | Abgebrochen. Plex behält, was es schon erhalten hat. |
| 3077 | 1 · Update Plex for {n} track<br>2 · Update Plex for {n} tracks | 1 · Plex für {n} Titel aktualisieren<br>2 · Plex für {n} Titel aktualisieren |
| 3078 | 1 · {n} change in Plex, locked so Plex keeps it.<br>2 · {n} changes in Plex, locked so Plex keeps them. | 1 · {n} Änderung in Plex, gesperrt, damit Plex sie behält.<br>2 · {n} Änderungen in Plex, gesperrt, damit Plex sie behält. |
| 3079 | 1 · {n} split album is merged into one.<br>2 · {n} split albums are merged, each into one. | 1 · {n} aufgeteiltes Album wird zu einem zusammengeführt.<br>2 · {n} aufgeteilte Alben werden jeweils zu einem zusammengeführt. |
| 3080 | 1 · {n} track is not in Plex yet: BeatNeat asks Plex to scan its folder, waits, then updates it.<br>2 · {n} tracks are not in Plex yet: BeatNeat asks Plex to scan their folders, waits, then updates them. | 1 · {n} Titel ist noch nicht in Plex: BeatNeat lässt Plex seinen Ordner scannen, wartet und aktualisiert ihn dann.<br>2 · {n} Titel sind noch nicht in Plex: BeatNeat lässt Plex ihre Ordner scannen, wartet und aktualisiert sie dann. |
| 3081 | Only Plex changes. Your music files and Plex's own library settings stay as they are. | Nur Plex ändert sich. Ihre Musikdateien und die Bibliothekseinstellungen von Plex bleiben, wie sie sind. |
| 3082 | 1 · {n} request to Plex failed.<br>2 · {n} requests to Plex failed. | 1 · {n} Anfrage an Plex ist fehlgeschlagen.<br>2 · {n} Anfragen an Plex sind fehlgeschlagen. |
| 3083 | Activity shows which fields you can undo. | Aktivität zeigt, welche Felder Sie zurücksetzen können. |
| 3085 | The update leaves these as they are. | Die Aktualisierung lässt diese, wie sie sind. |
| 3086 | 1 · {n} split album is left out: it changed since the comparison.<br>2 · {n} split albums are left out: they changed since the comparison. | 1 · {n} aufgeteiltes Album ausgelassen: Es hat sich seit dem Vergleich geändert.<br>2 · {n} aufgeteilte Alben ausgelassen: Sie haben sich seit dem Vergleich geändert. |
| 3087 | Nothing was sent to Plex. | Es wurde nichts an Plex gesendet. |
| 3088 | 1 · {n} track is left out: it changed since the comparison.<br>2 · {n} tracks are left out: they changed since the comparison. | 1 · {n} Titel ausgelassen: Er hat sich seit dem Vergleich geändert.<br>2 · {n} Titel ausgelassen: Sie haben sich seit dem Vergleich geändert. |
| 3089 | 1 · {n} track is left out: its change is newer than the list. Compare again to see it.<br>2 · {n} tracks are left out: their changes are newer than the list. Compare again to see them. | 1 · {n} Titel ausgelassen: Seine Änderung ist neuer als die Liste. Vergleichen Sie erneut, um sie zu sehen.<br>2 · {n} Titel ausgelassen: Ihre Änderungen sind neuer als die Liste. Vergleichen Sie erneut, um sie zu sehen. |
| 3090 | 1 · {n} track is left out: it could not be compared again.<br>2 · {n} tracks are left out: they could not be compared again. | 1 · {n} Titel ausgelassen: Er konnte nicht erneut verglichen werden.<br>2 · {n} Titel ausgelassen: Sie konnten nicht erneut verglichen werden. |
| 3091 | Only compared: an automatic update of Plex is paused. Continue or cancel it before you update Plex here. | Nur verglichen: Eine automatische Aktualisierung von Plex ist pausiert. Setzen Sie sie fort oder brechen Sie sie ab, bevor Sie Plex hier aktualisieren. |
| 3092 | 1 · Merges {n} split album. Plex has no Undo for a merge.<br>2 · Merges {n} split albums. Plex has no Undo for a merge. | 1 · Führt {n} aufgeteiltes Album zusammen. In Plex lässt sich eine Zusammenführung nicht rückgängig machen.<br>2 · Führt {n} aufgeteilte Alben zusammen. In Plex lässt sich eine Zusammenführung nicht rückgängig machen. |
| 3093 | 1 · {n} split album is not ticked: Plex has no Undo for a merge.<br>2 · {n} split albums are not ticked: Plex has no Undo for a merge. | 1 · {n} aufgeteiltes Album ist nicht angekreuzt: In Plex lässt sich eine Zusammenführung nicht rückgängig machen.<br>2 · {n} aufgeteilte Alben sind nicht angekreuzt: In Plex lässt sich eine Zusammenführung nicht rückgängig machen. |
| 3094 | Nothing was sent to Plex. This list is new: something changed since the last comparison. | Es wurde nichts an Plex gesendet. Diese Liste ist neu: Seit dem letzten Vergleich hat sich etwas geändert. |
| 3095 | Activity can undo verified fields and their locks. Covers and merges stay as they are. | In Aktivität lassen sich geprüfte Felder und ihre Sperren zurücksetzen. Cover und Zusammenführungen bleiben erhalten. |
| 3097 | 1 · Only some tracks of {n} album get another album or album artist, so Plex shows it apart.<br>2 · Only some tracks of {n} albums get another album or album artist, so Plex shows them apart. | 1 · Nur einige Titel von {n} Album erhalten ein anderes Album oder einen anderen Albuminterpreten. Plex zeigt es deshalb aufgeteilt.<br>2 · Nur einige Titel von {n} Alben erhalten ein anderes Album oder einen anderen Albuminterpreten. Plex zeigt sie deshalb aufgeteilt. |
| 3098 | Ends after the current request to Plex. Continue goes on with what is left. | Endet nach der laufenden Anfrage an Plex. „Fortsetzen“ macht mit dem Rest weiter. |
| 3100 | 1 · An automatic update of Plex is paused with {n} file left. Continue it, or only compare: nothing is sent then.<br>2 · An automatic update of Plex is paused with {n} files left. Continue it, or only compare: nothing is sent then. | 1 · Eine automatische Aktualisierung von Plex ist pausiert, {n} Datei steht noch aus. Setzen Sie sie fort oder vergleichen Sie nur: Dann wird nichts gesendet.<br>2 · Eine automatische Aktualisierung von Plex ist pausiert, {n} Dateien stehen noch aus. Setzen Sie sie fort oder vergleichen Sie nur: Dann wird nichts gesendet. |
| 3101 | Plex gets only these fields, locked so it keeps them. Your music files never change. | Plex erhält nur diese Felder. Sie werden gesperrt, damit Plex sie behält. Ihre Musikdateien ändern sich nie. |
| 3102 | Plex only scans the folders. Your music files never change. | Plex scannt nur die Ordner. Ihre Musikdateien ändern sich nie. |
| 3103 | The connection to the background server was lost. It may have gone on: look in Activity, then compare again. | Die Verbindung zum Hintergrundserver ist abgebrochen. Er hat möglicherweise weitergearbeitet: Sehen Sie unter „Aktivität“ nach und vergleichen Sie dann erneut. |
| 3104 | Plex scans only the requested folders. | Plex durchsucht nur die angeforderten Ordner. |
| 3105 | BeatNeat sends only the listed fields and locks them in Plex. | BeatNeat sendet nur die aufgeführten Felder und sperrt sie in Plex. |
| 3106 | The update stopped before it finished, so Plex may have only some of the changes. Compare again to see what is left. | Die Aktualisierung wurde vorzeitig beendet. Plex hat deshalb möglicherweise nur einen Teil der Änderungen. Vergleichen Sie erneut, um zu sehen, was noch fehlt. |
| 3108 | Plex files this track under another album. The update moves it to the album in your file: the one Plex already shows, or a new one. Tracks that are not sent stay where they are. | Plex führt diesen Titel unter einem anderen Album. Die Aktualisierung verschiebt ihn in das Album aus Ihrer Datei: in das, das Plex schon zeigt, oder in ein neues. Titel, die nicht gesendet werden, bleiben, wo sie sind. |
| 3110 | Your file has no value here. Your setting for blank values clears it in Plex too. | Ihre Datei hat hier keinen Wert. Durch Ihre Einstellung für leere Werte wird das Feld auch in Plex geleert. |
| 3112 | Plex shows something else than your file. The update sends your file's value and locks it, so Plex keeps it. | Plex zeigt etwas anderes als Ihre Datei. Die Aktualisierung sendet den Wert aus Ihrer Datei und sperrt ihn, damit Plex ihn behält. |
| 3113 | The file or Plex changed after the comparison, so the update left this out. Compare again to see it. | Die Datei oder Plex hat sich nach dem Vergleich geändert. Die Aktualisierung hat diesen Eintrag deshalb ausgelassen. Vergleichen Sie erneut, um die Änderung zu sehen. |
| 3115 | 1 · Plex shows this album {n} times, with some of its tracks in each. The update merges them. Plex has no Undo for that.<br>2 · Plex shows this album {n} times, with some of its tracks in each. The update merges them. Plex has no Undo for that. | 1 · Plex zeigt dieses Album {n}-mal, jeweils mit einem Teil seiner Titel. Die Aktualisierung führt die Teile zusammen. Das lässt sich in Plex nicht rückgängig machen.<br>2 · Plex zeigt dieses Album {n}-mal, jeweils mit einem Teil seiner Titel. Die Aktualisierung führt die Teile zusammen. Das lässt sich in Plex nicht rückgängig machen. |
| 3116 | The update did not merge this album. Show every step has the reason. | Die Aktualisierung hat dieses Album nicht zusammengeführt. Den Grund sehen Sie mit „Schritte anzeigen“. |
| 3118 | No scan has read this whole folder yet, or a new version finds more kinds of files, so songs can be missing here. Scan it in Library, then compare again. | Noch kein Scan hat diesen Ordner vollständig gelesen, oder eine neue Version findet mehr Dateiarten. Hier können deshalb Titel fehlen. Scannen Sie den Ordner in der Bibliothek und vergleichen Sie dann erneut. |
| 3123 | Not checked, because the last scan could not reach: {folders}. | Nicht geprüft, weil der letzte Scan sie nicht erreichen konnte: {folders}. |
| 3124 | 1 · {n} file in this folder could not be read, so BeatNeat offers no cover.<br>2 · {n} files in this folder could not be read, so BeatNeat offers no cover. | 1 · {n} Datei in diesem Ordner konnte nicht gelesen werden. Deshalb bietet BeatNeat kein Cover an.<br>2 · {n} Dateien in diesem Ordner konnten nicht gelesen werden. Deshalb bietet BeatNeat kein Cover an. |
| 3125 | BeatNeat could not read this folder: {reason} | BeatNeat konnte diesen Ordner nicht lesen: {reason} |
| 3128 | BeatNeat can't reach this library folder, so its folders were not checked. Connect it, then scan your library. | BeatNeat kann diesen Bibliotheksordner nicht erreichen. Die Ordner darin wurden deshalb nicht geprüft. Stellen Sie die Verbindung her und scannen Sie dann Ihre Bibliothek. |
| 3129 | Delete did not finish. Activity shows which files were moved. | Das Entfernen wurde nicht abgeschlossen. Unter „Aktivität“ sehen Sie, welche Dateien verschoben wurden. |
| 3130 | Restore did not finish. Activity shows which files are back. | Das Wiederherstellen wurde nicht abgeschlossen. Unter „Aktivität“ sehen Sie, welche Dateien wieder da sind. |
| 3131 | Not every track checked · {count} | Nicht alle Titel geprüft · {count} |
| 3132 | Found nothing so far. Open to check the rest: | Bisher ohne Befund. Zum Prüfen der übrigen Titel öffnen: |
| 3133 | Nothing found so far. | Bisher nichts gefunden. |
| 3134 | {checked} of {total} tools checked the whole library as it is now. | Ganze Bibliothek auf dem jetzigen Stand geprüft: {checked} von {total} Werkzeugen. |
| 3135 | This file changed after the last scan, so it is left alone. Scan its folder, then check again. | Diese Datei hat sich nach dem letzten Scan geändert. Deshalb bleibt sie unangetastet. Scannen Sie ihren Ordner und prüfen Sie dann erneut. |
| 3136 | {checked} of {total} tools up to date | {checked} von {total} Werkzeugen aktuell |
| 3137 | Not up to date: {tools}. | Nicht aktuell: {tools}. |
| 3138 | Nothing found so far | Bisher nichts gefunden |
| 3143 | The job ended before it was done. Check again to see what is left. | Der Auftrag endete, bevor er fertig war. Prüfen Sie erneut, um zu sehen, was noch übrig ist. |
| 3145 | The list holds the first {limit} places. The repair takes all {n}. | Die Liste enthält die ersten {limit} Positionen. Die Reparatur umfasst alle {n}. |
| 3146 | JRiver had another address then. Continue and Undo make sure first that this is still the same JRiver library. | JRiver hatte damals eine andere Adresse. Vor dem Fortsetzen oder Rückgängigmachen stellt BeatNeat zuerst sicher, dass es noch dieselbe JRiver-Bibliothek ist. |
| 3148 | 1 · {n} playlist that changed in JRiver since stays as it is.<br>2 · {n} playlists that changed in JRiver since stay as they are. | 1 · {n} Wiedergabeliste, die seitdem in JRiver geändert wurde, bleibt, wie sie ist.<br>2 · {n} Wiedergabelisten, die seitdem in JRiver geändert wurden, bleiben, wie sie sind. |
| 3149 | 1 · {n} playlist was not repaired.<br>2 · {n} playlists were not repaired. | 1 · {n} Wiedergabeliste wurde nicht repariert.<br>2 · {n} Wiedergabelisten wurden nicht repariert. |
| 3150 | 1 · Rebuilt {n} playlist as it was.<br>2 · Rebuilt {n} playlists as they were. | 1 · {n} Wiedergabeliste so neu erstellt, wie sie vorher war.<br>2 · {n} Wiedergabelisten so neu erstellt, wie sie vorher waren. |
| 3151 | Songs are missing now in: {names} | Jetzt fehlen Titel in: {names} |
| 3152 | The repair of {when} stopped before it was done. | Die Reparatur vom {when} endete, bevor sie fertig war. |
| 3153 | As before the repair | Wie vor der Reparatur |
| 3154 | The Undo was cancelled in Activity. Check again to see what it put back. | Das Rückgängigmachen wurde unter „Aktivität“ abgebrochen. Prüfen Sie erneut, um zu sehen, was wiederhergestellt wurde. |
| 3155 | This repair is undone already. | Diese Reparatur wurde bereits rückgängig gemacht. |
| 3156 | Songs in their order | Titel in ihrer Reihenfolge |
| 3157 | 1 · {n} place repaired<br>2 · {n} places repaired | 1 · {n} Position repariert<br>2 · {n} Positionen repariert |
| 3158 | The Undo isn't finished. Undo again to finish it. | Das Rückgängigmachen ist noch nicht abgeschlossen. Starten Sie es erneut, um es abzuschließen. |
| 3159 | Only a part of its songs | Nur ein Teil ihrer Titel |
| 3160 | The repair of {when} | Die Reparatur vom {when} |
| 3161 | Not checked, because an earlier change stopped halfway: {names}. Continue or undo that one first. | Nicht geprüft, weil eine frühere Änderung mittendrin abgebrochen ist: {names}. Setzen Sie diese zuerst fort oder machen Sie sie rückgängig. |
| 3162 | The copy at this place was removed, and the playlist holds the copy you kept already. The place goes. | Die Kopie an dieser Position wurde entfernt, und die Wiedergabeliste enthält die behaltene Kopie bereits. Die Position entfällt. |
| 3163 | Clean can't leave a song out: Kodi removes every song whose file is gone. Tick them all, or don't run it. | Die Bereinigung kann keinen Titel auslassen: Kodi entfernt jeden Titel, dessen Datei nicht mehr vorhanden ist. Kreuzen Sie alle an oder verzichten Sie auf die Bereinigung. |
| 3164 | 1 · Remove {n} song from Kodi…<br>2 · Remove {n} songs from Kodi… | 1 · {n} Titel aus Kodi entfernen…<br>2 · {n} Titel aus Kodi entfernen… |
| 3165 | Clean is library-wide and has no Undo. Kodi removes every song whose file it can't find when Clean runs, and can't put them back: also songs beyond the ones listed here, and every song on a share that Kodi can't reach then. BeatNeat saves the ratings and plays of the listed songs only. | Die Bereinigung betrifft die ganze Bibliothek und lässt sich nicht rückgängig machen. Kodi entfernt jeden Titel, dessen Datei es während der Bereinigung nicht findet, und kann ihn nicht wiederherstellen: auch Titel, die hier nicht aufgeführt sind, und jeden Titel auf einer Netzwerkfreigabe, die Kodi dann nicht erreicht. BeatNeat sichert nur die Bewertungen und Wiedergaben der aufgeführten Titel. |
| 3166 | 1 · Kodi removed {n} song.<br>2 · Kodi removed {n} songs. | 1 · Kodi hat {n} Titel entfernt.<br>2 · Kodi hat {n} Titel entfernt. |
| 3167 | Nothing is ticked for you, because there is no Undo. Clean takes all these songs or none. | Es ist nichts für Sie angekreuzt, weil sich die Bereinigung nicht rückgängig machen lässt. Sie umfasst alle diese Titel oder keinen. |
| 3168 | There is no Undo: Kodi can't put removed songs back. | Das lässt sich nicht rückgängig machen: Kodi kann entfernte Titel nicht wiederherstellen. |
| 3171 | Ask Kodi to clean its whole library: every song whose file it can't find then, also songs that aren't listed here. | Kodi die ganze Bibliothek bereinigen lassen. Das betrifft jeden Titel, dessen Datei Kodi dann nicht findet, auch hier nicht aufgeführte Titel. |
| 3172 | 1 · Kodi removes {n} song from {device}, with its rating and plays. It also removes songs beyond this one if their files are gone by then, and every song on a share that Kodi can't reach then. BeatNeat saves the rating and plays of the listed song only.<br>2 · Kodi removes {n} songs from {device}, with their ratings and plays. It also removes songs beyond these if their files are gone by then, and every song on a share that Kodi can't reach then. BeatNeat saves the ratings and plays of the listed songs only. | 1 · Kodi entfernt {n} Titel samt Bewertung und Wiedergaben von {device}. Es entfernt auch weitere Titel, wenn deren Dateien bis dahin nicht mehr vorhanden sind, und jeden Titel auf einer Netzwerkfreigabe, die Kodi dann nicht erreicht. BeatNeat sichert nur die Bewertung und die Wiedergaben des aufgeführten Titels.<br>2 · Kodi entfernt {n} Titel samt Bewertungen und Wiedergaben von {device}. Es entfernt auch weitere Titel, wenn deren Dateien bis dahin nicht mehr vorhanden sind, und jeden Titel auf einer Netzwerkfreigabe, die Kodi dann nicht erreicht. BeatNeat sichert nur die Bewertungen und Wiedergaben der aufgeführten Titel. |
| 3173 | I understand that Kodi's Clean has no Undo | Mir ist klar, dass sich die Bereinigung in Kodi nicht rückgängig machen lässt |
| 3174 | Remove the songs whose files are gone from Kodi. There is no Undo. | Entfernt die Titel, deren Dateien nicht mehr vorhanden sind, aus Kodi. Das lässt sich nicht rückgängig machen. |
| 3175 | Every folder you ticked changed since the check. Check again. | Alle angekreuzten Ordner haben sich seit der Prüfung geändert. Prüfen Sie erneut. |
| 3177 | 1 · {n} cover is left out, because its folder changed since the check: {names}.<br>2 · {n} covers are left out, because their folders changed since the check: {names}. | 1 · {n} Cover wird ausgelassen, weil sich sein Ordner seit der Prüfung geändert hat: {names}.<br>2 · {n} Cover werden ausgelassen, weil sich ihre Ordner seit der Prüfung geändert haben: {names}. |
| 3178 | 1 · Saved and verified {done} of {n} cover.<br>2 · Saved and verified {done} of {n} covers. | 1 · {done} von {n} Cover gespeichert und geprüft.<br>2 · {done} von {n} Covern gespeichert und geprüft. |
| 3179 | After that, refresh the folder in Cached pictures. Kodi shows the songs' own pictures again after it scans the folder. | Danach den Ordner unter „Bild-Cache“ aktualisieren. Kodi zeigt die eigenen Bilder der Titel wieder an, sobald es den Ordner eingelesen hat. |
| 3180 | It is not known whether the cover was saved. Check Activity before you try again. | Es ist nicht bekannt, ob das Cover gespeichert wurde. Sehen Sie unter „Aktivität“ nach, bevor Sie es erneut versuchen. |
| 3181 | Whole folders are gone. Tick above the list that they were really deleted, or connect their drive and check again. | Ganze Ordner fehlen. Bestätigen Sie über der Liste mit einem Häkchen, dass sie wirklich gelöscht wurden. Oder verbinden Sie ihr Laufwerk und prüfen Sie erneut. |
| 3182 | Is a drive off? Then connect it and check again: Kodi can't put these songs back. | Ist ein Laufwerk ausgeschaltet? Dann verbinden Sie es und prüfen Sie erneut: Kodi kann diese Titel nicht wiederherstellen. |
| 3185 | This folder was really deleted | Dieser Ordner wurde wirklich gelöscht |
| 3186 | These folders were really deleted | Diese Ordner wurden wirklich gelöscht |
| 3187 | 1 · No files found at Kodi's paths in {n} folder. Check the folder and its drive.<br>2 · No files found at Kodi's paths in {n} folders. Check the folders and their drives. | 1 · In {n} Ordner wurde unter den in Kodi gespeicherten Pfaden keine Datei gefunden. Prüfe den Ordner und das Laufwerk.<br>2 · In {n} Ordnern wurde unter den in Kodi gespeicherten Pfaden keine Datei gefunden. Prüfe die Ordner und Laufwerke. |
| 3190 | 1 · No files found at Kodi's paths in {n} small folder ({songs}). Check the folder and its drive.<br>2 · No files found at Kodi's paths in {n} small folders ({songs}). Check the folders and their drives. | 1 · In {n} kleinem Ordner ({songs}) wurde unter den in Kodi gespeicherten Pfaden keine Datei gefunden. Prüfe den Ordner und das Laufwerk.<br>2 · In {n} kleinen Ordnern ({songs}) wurde unter den in Kodi gespeicherten Pfaden keine Datei gefunden. Prüfe die Ordner und Laufwerke. |
| 3191 | 1 · and {n} smaller folder ({songs})<br>2 · and {n} smaller folders ({songs}) | 1 · und {n} kleinerer Ordner ({songs})<br>2 · und {n} kleinere Ordner ({songs}) |
| 3197 | Kodi can't find this file any more, so Clean removes the song from Kodi's library. | Kodi findet diese Datei nicht mehr. Die Bereinigung entfernt den Titel deshalb aus der Kodi-Bibliothek. |
| 3198 | BeatNeat saves its rating and plays first. Kodi can't put the song back. | BeatNeat sichert zuerst Bewertung und Wiedergaben. Kodi kann den Titel nicht zurückholen. |
| 3199 | This folder has another picture. The confirmation shows both before you replace it. | Dieser Ordner hat ein anderes Bild. Die Bestätigung zeigt beide Bilder, bevor Sie es ersetzen. |
| 3200 | 1 · {n} write is left out: its files or its servers changed since the check.<br>2 · {n} writes are left out: their files or their servers changed since the check. | 1 · {n} Schreibvorgang wird ausgelassen: Seine Dateien oder seine Server haben sich seit der Prüfung geändert.<br>2 · {n} Schreibvorgänge werden ausgelassen: Ihre Dateien oder ihre Server haben sich seit der Prüfung geändert. |
| 3204 | This list was sent already. Check again to see what is left. | Diese Liste wurde bereits gesendet. Prüfen Sie erneut, um zu sehen, was noch übrig ist. |
| 3206 | A change isn't finished yet | Eine Änderung ist noch nicht abgeschlossen |
| 3207 | This change of Plex did not finish, and how far it came was not recorded. Plex may have received some of it. Preview it again to see what is left. | Diese Änderung in Plex wurde nicht abgeschlossen. Wie weit sie kam, wurde nicht protokolliert. Plex hat möglicherweise einen Teil davon erhalten. Öffnen Sie die Vorschau erneut, um zu sehen, was noch fehlt. |
| 3208 | An update of Plex started, and its end is not recorded yet. Plex may have received some of the changes. | Eine Aktualisierung von Plex wurde gestartet. Ihr Ende ist noch nicht protokolliert. Plex hat möglicherweise einen Teil der Änderungen erhalten. |
| 3209 | Plex synchronization stopped before it finished; media files were unchanged. Plex may have received some of the changes. Compare again to see what is left. | Die Plex-Synchronisierung wurde vorzeitig beendet. Die Mediendateien blieben unverändert. Plex hat möglicherweise einen Teil der Änderungen erhalten. Vergleichen Sie erneut, um zu sehen, was noch fehlt. |
| 3210 | Plex synchronization did not finish, and how far it came was not recorded. Plex may have received some of the changes. Compare again to see what is left. | Die Plex-Synchronisierung wurde nicht abgeschlossen. Wie weit sie kam, wurde nicht protokolliert. Plex hat möglicherweise einen Teil der Änderungen erhalten. Vergleichen Sie erneut, um zu sehen, was noch fehlt. |
| 3240 | As before the write | Wie vor dem Schreiben |
| 3242 | Plex Sync verified | Plex-Synchronisierung bestätigt |
| 3243 | Plex Sync finished | Plex-Synchronisierung beendet |
| 3244 | 1 · Plex Sync finished, but {n} track still needs you<br>2 · Plex Sync finished, but {n} tracks still need you | 1 · Plex-Synchronisierung beendet, aber {n} Titel ist noch offen<br>2 · Plex-Synchronisierung beendet, aber {n} Titel sind noch offen |
| 3245 | Plex Sync cancelled · Plex already has {counts} | Plex-Synchronisierung abgebrochen · Plex hat schon erhalten: {counts} |
| 3250 | 1 · {n} request failure<br>2 · {n} request failures | 1 · {n} fehlgeschlagene Anfrage<br>2 · {n} fehlgeschlagene Anfragen |
| 3252 | 1 · {n} direct update completed.<br>2 · {n} direct updates completed. | 1 · {n} direkte Aktualisierung abgeschlossen.<br>2 · {n} direkte Aktualisierungen abgeschlossen. |
| 3253 | 1 · {n} track is still missing or different in Plex.<br>2 · {n} tracks are still missing or different in Plex. | 1 · {n} Titel fehlt noch in Plex oder weicht dort noch ab.<br>2 · {n} Titel fehlen noch in Plex oder weichen dort noch ab. |
| 3261 | There is no automatic Undo, because Plex can't split a merged album reliably. BeatNeat's record keeps the old albums, so you can check the merge or split it by hand in Plex Web. | Das lässt sich nicht automatisch rückgängig machen, weil Plex ein zusammengeführtes Album nicht zuverlässig aufteilen kann. BeatNeat protokolliert die alten Alben. So können Sie die Zusammenführung prüfen oder das Album in Plex Web von Hand aufteilen. |
| 3281 | There is no Undo: Kodi can't put a forgotten picture back. | Das lässt sich nicht rückgängig machen: Kodi kann ein vergessenes Bild nicht wiederherstellen. |
| 3283 | 1 · Kodi forgets the pictures it keeps of {n} file on {device}. It reads the file again the next time it shows it.<br>2 · Kodi forgets the pictures it keeps of {n} files on {device}. It reads the files again the next time it shows them. | 1 · Kodi vergisst auf {device} die Bilder, die es von {n} Datei im Cache hat. Wenn Kodi sie das nächste Mal anzeigt, liest es die Datei neu ein.<br>2 · Kodi vergisst auf {device} die Bilder, die es von {n} Dateien im Cache hat. Wenn Kodi sie das nächste Mal anzeigt, liest es die Dateien neu ein. |
| 3287 | Undo brings the earlier record back while the file stays as it is now. Your music stays untouched. | „Rückgängig“ holt den früheren Eintrag zurück, solange die Datei so bleibt, wie sie jetzt ist. Ihre Musik bleibt unverändert. |
| 3288 | 1 · {n} file was accepted on {when}. Undo brings its earlier record back.<br>2 · {n} files were accepted on {when}. Undo brings their earlier records back. | 1 · {n} Datei wurde am {when} übernommen. „Rückgängig“ holt ihren früheren Eintrag zurück.<br>2 · {n} Dateien wurden am {when} übernommen. „Rückgängig“ holt ihre früheren Einträge zurück. |
| 3293 | Compared by size only: a damaged song that kept its size is not noticed. To compare the contents too, choose By size and SHA-256 in Settings. | Nur nach Größe verglichen: Ein beschädigter Titel mit unveränderter Größe wird nicht bemerkt. Um auch die Inhalte zu vergleichen, wählen Sie in den Einstellungen „Nach Größe und SHA-256“. |
| 3294 | BeatNeat removed {path} as a duplicate, and it can't check that the copy it kept still has the whole song. If you can, listen to that copy to the end. | BeatNeat hat {path} als Duplikat entfernt und kann nicht prüfen, ob die behaltene Kopie noch den ganzen Titel enthält. Hören Sie diese Kopie nach Möglichkeit bis zum Ende an. |
| 3295 | BeatNeat changed or removed {path}, and it can't check that the song is whole. The original is gone, or another program changed the song since. If you still have it, listen to it to the end. | BeatNeat hat {path} geändert oder entfernt und kann nicht prüfen, ob der Titel vollständig ist. Das Original ist nicht mehr da, oder ein anderes Programm hat den Titel seitdem geändert. Wenn Sie ihn noch haben, hören Sie ihn bis zum Ende an. |
| 3296 | 1 · {n} file may be back, but its restore did not end. Look in Activity.<br>2 · {n} files may be back, but their restore did not end. Look in Activity. | 1 · {n} Datei ist vielleicht wieder da, aber ihre Wiederherstellung wurde nicht abgeschlossen. Sehen Sie unter „Aktivität“ nach.<br>2 · {n} Dateien sind vielleicht wieder da, aber ihre Wiederherstellung wurde nicht abgeschlossen. Sehen Sie unter „Aktivität“ nach. |
| 3297 | No move, removal or change by BeatNeat explains these files. | Kein Verschieben, Entfernen oder Ändern durch BeatNeat erklärt diese Dateien. |
| 3298 | Tick it to bring it back. BeatNeat removed it on purpose, so it is never ticked for you. | Kreuzen Sie sie an, um sie zurückzuholen. BeatNeat hat sie mit Absicht entfernt. Deshalb ist sie nie schon angekreuzt. |
| 3299 | BeatNeat cannot restore this file from the backup. There is no verified recovery copy. | BeatNeat kann diese Datei nicht aus der Sicherung wiederherstellen. Es gibt keine geprüfte Wiederherstellungskopie. |
| 3300 | BeatNeat removed it as a duplicate, but the copy that was kept has changed since. | BeatNeat hat sie als Duplikat entfernt, aber die behaltene Kopie hat sich seitdem geändert. |
| 3301 | BeatNeat removed it as a duplicate, and can't check that the copy it kept has the song. | BeatNeat hat sie als Duplikat entfernt und kann nicht prüfen, ob die behaltene Kopie den Titel enthält. |
| 3302 | BeatNeat changed or removed it, and can't check that it is whole. | BeatNeat hat sie geändert oder entfernt und kann nicht prüfen, ob sie vollständig ist. |
| 3303 | A file is still at this place, so nothing is restored over it. Compare it with the backup copy first. | An dieser Stelle liegt noch eine Datei. Deshalb wird nichts darüber wiederhergestellt. Vergleichen Sie sie zuerst mit der Sicherungskopie. |
| 3304 | No file came back. Nothing was written. | Es kam keine Datei zurück. Es wurde nichts geschrieben. |
| 3305 | 1 · {n} file was not restored yet and is still ticked.<br>2 · {n} files were not restored yet and are still ticked. | 1 · {n} Datei wurde noch nicht wiederhergestellt und ist weiterhin angekreuzt.<br>2 · {n} Dateien wurden noch nicht wiederhergestellt und sind weiterhin angekreuzt. |
| 3306 | 1 · {n} file was not tried, because the restore stops after a failure. It is still ticked: choose Restore to go on.<br>2 · {n} files were not tried, because the restore stops after a failure. They are still ticked: choose Restore to go on. | 1 · {n} Datei wurde nicht versucht, weil die Wiederherstellung nach einem Fehler anhält. Sie ist noch angekreuzt: Mit „Wiederherstellen“ geht es weiter.<br>2 · {n} Dateien wurden nicht versucht, weil die Wiederherstellung nach einem Fehler anhält. Sie sind noch angekreuzt: Mit „Wiederherstellen“ geht es weiter. |
| 3307 | 1 · {n} file was not undone:<br>2 · {n} files were not undone: | 1 · {n} Datei wurde nicht zurückgenommen:<br>2 · {n} Dateien wurden nicht zurückgenommen: |
| 3308 | {file} is not restored. {reason} | {file} wird nicht wiederhergestellt. {reason} |
| 3309 | 1 · {n} file was not undone. The reason is below.<br>2 · {n} files were not undone. The reasons are below. | 1 · {n} Datei wurde nicht zurückgenommen. Der Grund steht unten.<br>2 · {n} Dateien wurden nicht zurückgenommen. Die Gründe stehen unten. |
| 3310 | 1 · {n} file left the Library, but its Undo is not finished yet:<br>2 · {n} files left the Library, but their Undo is not finished yet: | 1 · {n} Datei ist nicht mehr in der Bibliothek, aber ihre Rücknahme ist noch nicht abgeschlossen:<br>2 · {n} Dateien sind nicht mehr in der Bibliothek, aber ihre Rücknahme ist noch nicht abgeschlossen: |
| 3311 | BeatNeat has no record of its removal any more. | BeatNeat hat keine Aufzeichnung mehr darüber, wie sie entfernt wurde. |
| 3312 | The Library still has the file from before it was saved. Scan it, then undo again. | Die Bibliothek kennt noch die Datei von vor dem Speichern. Scannen Sie sie, und wählen Sie dann noch einmal „Rückgängig“. |
| 3313 | 1 · BeatNeat gives up the earlier record. It can't tell any more whether this file was damaged before.<br>2 · BeatNeat gives up the earlier records. It can't tell any more whether these files were damaged before. | 1 · BeatNeat gibt den früheren Eintrag auf. Es kann dann nicht mehr feststellen, ob diese Datei vorher beschädigt war.<br>2 · BeatNeat gibt die früheren Einträge auf. Es kann dann nicht mehr feststellen, ob diese Dateien vorher beschädigt waren. |
| 3314 | 1 · Undo brings the earlier record back. The file stays as it is now.<br>2 · Undo brings the earlier records back. The files stay as they are now. | 1 · „Rückgängig“ holt den früheren Eintrag zurück. Die Datei bleibt, wie sie jetzt ist.<br>2 · „Rückgängig“ holt die früheren Einträge zurück. Die Dateien bleiben, wie sie jetzt sind. |
| 3315 | 1 · {n} file is not undone yet. Its new record stays until you choose Undo again.<br>2 · {n} files are not undone yet. Their new records stay until you choose Undo again. | 1 · {n} Datei ist noch nicht zurückgesetzt. Ihr neuer Eintrag bleibt, bis Sie „Rückgängig“ noch einmal wählen.<br>2 · {n} Dateien sind noch nicht zurückgesetzt. Ihre neuen Einträge bleiben, bis Sie „Rückgängig“ noch einmal wählen. |
| 3316 | BeatNeat knows only that the file was saved after its record was made. It can't tell whether the song was damaged or cut short. After this, it will not notice damage that is there now. | BeatNeat weiß nur, dass die Datei nach ihrem Eintrag gespeichert wurde. Es kann nicht feststellen, ob der Titel beschädigt oder abgeschnitten wurde. Einen Schaden, der jetzt schon da ist, bemerkt BeatNeat danach nicht mehr. |
| 3317 | The file was saved after its record was made, and the record has no sound to compare with. BeatNeat can't tell a normal save from damage. | Die Datei wurde nach ihrem Eintrag gespeichert, und der Eintrag enthält keinen Ton zum Vergleichen. BeatNeat kann ein normales Speichern nicht von einem Schaden unterscheiden. |
| 3318 | Saved after the record was made, and the record has no sound to compare with. Damage would not be noticed. | Nach dem Eintrag gespeichert, und der Eintrag enthält keinen Ton zum Vergleichen. Ein Schaden würde nicht bemerkt. |
| 3319 | No record was replaced. | Es wurde kein Eintrag ersetzt. |
| 3346 | Puts back the original of each file from the recovery folder. | Legt das Original jeder Datei aus dem Wiederherstellungsordner zurück. |
| 3347 | Check only reads. It compares the fingerprints and marks nothing for removal. | „Prüfen“ liest nur. Es vergleicht die Fingerabdrücke und markiert nichts zum Entfernen. |
| 3348 | Groups you decided. Nothing moves until you press Remove and confirm. | Gruppen, über die Sie entschieden haben. Nichts wird verschoben, bevor Sie „Entfernen“ wählen und bestätigen. |
| 3349 | 1 · Moved {n} copy, then the removal ended early: {detail}<br>2 · Moved {n} copies, then the removal ended early: {detail} | 1 · {n} Kopie verschoben, dann endete das Entfernen vorzeitig: {detail}<br>2 · {n} Kopien verschoben, dann endete das Entfernen vorzeitig: {detail} |
| 3350 | Something about the copies differs, so listen before you remove one. Not decided yet. | Etwas an den Kopien ist verschieden. Hören Sie sie deshalb an, bevor Sie eine entfernen. Noch nicht entschieden. |
| 3351 | Lost with {name}: {what}. | Mit {name} geht verloren: {what}. |
| 3352 | 1 · {n} more copy loses something too.<br>2 · {n} more copies lose something too. | 1 · Auch bei {n} weiteren Kopie geht etwas verloren.<br>2 · Auch bei {n} weiteren Kopien geht etwas verloren. |
| 3353 | Ratings, plays and labels of the copies that go are lost: Settings does not pass them on. | Bewertungen, Wiedergaben und Labels der entfernten Kopien gehen verloren: Nach den Einstellungen werden sie nicht übertragen. |
| 3354 | Decided: keep {stay}, remove {n}. Nothing moves until you confirm. | Entschieden: {stay} behalten, {n} entfernen. Nichts wird verschoben, bevor Sie bestätigen. |
| 3355 | Measure the sound of these copies first. BeatNeat needs it to suggest which one to keep. | Messen Sie zuerst den Ton dieser Kopien. Erst dann kann BeatNeat vorschlagen, welche Kopie bleiben soll. |
| 3356 | Nothing was moved: the recovery settings changed meanwhile. Press Remove again. | Es wurde nichts verschoben: Die Einstellungen für die Wiederherstellung haben sich inzwischen geändert. Wählen Sie „Entfernen“ noch einmal. |
| 3357 | The paused removal can't go on after the update. The groups left were not touched. Check again to remove their copies. | Das pausierte Entfernen kann nach dem Update nicht weitergehen. Die übrigen Gruppen wurden nicht angetastet. Prüfen Sie erneut, um ihre Kopien zu entfernen. |
| 3358 | The removal could not be planned: {detail} Nothing was moved. | Das Entfernen konnte nicht geplant werden: {detail} Es wurde nichts verschoben. |
| 3359 | the recovery folder can't be reached now | der Wiederherstellungsordner ist zurzeit nicht erreichbar |
| 3360 | its copy in the recovery folder is missing | ihre Kopie im Wiederherstellungsordner fehlt |
| 3361 | The removal could not start: {detail} No copy was moved now. | Das Entfernen konnte nicht beginnen: {detail} Es wurde jetzt keine Kopie verschoben. |
| 3362 | Mark this copy for removal. Nothing moves until you confirm. (R) | Diese Kopie zum Entfernen markieren. Nichts wird verschoben, bevor Sie bestätigen. (R) |
| 3363 | 1 · Moved {n} copy to the recovery folder and the Windows Recycle Bin. The copies you kept stay where they are.<br>2 · Moved {n} copies to the recovery folder and the Windows Recycle Bin. The copies you kept stay where they are. | 1 · {n} Kopie in den Wiederherstellungsordner und den Windows-Papierkorb verschoben. Die Kopien, die Sie behalten haben, bleiben, wo sie sind.<br>2 · {n} Kopien in den Wiederherstellungsordner und den Windows-Papierkorb verschoben. Die Kopien, die Sie behalten haben, bleiben, wo sie sind. |
| 3364 | Copy the file to the recovery folder and verify the copy before the file leaves its folder. | Die Datei in den Wiederherstellungsordner kopieren und die Kopie prüfen, bevor die Datei ihren Ordner verlässt. |
| 3365 | It was not checked for damage. | Sie wurde nicht auf Schäden geprüft. |
| 3366 | 1 · Marked {n} copy in sure groups. Look through Decided, then press Remove.<br>2 · Marked {n} copies in sure groups. Look through Decided, then press Remove. | 1 · {n} Kopie in sicheren Gruppen markiert. Sehen Sie „Entschieden“ durch und wählen Sie dann „Entfernen“.<br>2 · {n} Kopien in sicheren Gruppen markiert. Sehen Sie „Entschieden“ durch und wählen Sie dann „Entfernen“. |
| 3367 | Copies in the Windows Recycle Bin can only be restored there. Undo does not bring them back. | Kopien im Windows-Papierkorb lassen sich nur dort wiederherstellen. „Rückgängig“ holt sie nicht zurück. |
| 3368 | The places in Plex playlists stay with the copy you keep, also after Undo. | Die Plätze in Plex-Wiedergabelisten bleiben bei der Kopie, die Sie behalten, auch nach „Rückgängig“. |
| 3369 | Undo puts the copies back in their folders. It is on this page and in Activity. | „Rückgängig“ legt die Kopien in ihre Ordner zurück. Sie finden es auf dieser Seite und unter „Aktivität“. |
| 3370 | Undo moves the restored files back to the recovery folder and gives playlists, ratings and Plex back what the restore changed. A file that changes until then stays. | „Rückgängig“ verschiebt die wiederhergestellten Dateien zurück in den Wiederherstellungsordner und setzt bei Wiedergabelisten, Bewertungen und Plex zurück, was die Wiederherstellung geändert hat. Eine Datei, die sich bis dahin ändert, bleibt. |
| 3371 | Checks which files of the latest restore can go back to the recovery folder, then asks once. Restores made before this version have no Undo. | Prüft, welche Dateien der letzten Wiederherstellung zurück in den Wiederherstellungsordner können, und fragt dann einmal nach. Wiederherstellungen aus der Zeit vor dieser Version lassen sich nicht rückgängig machen. |
| 3372 | This restore can't be undone now. {reason} | Diese Wiederherstellung lässt sich derzeit nicht rückgängig machen. {reason} |
| 3373 | The Undo could not start. The restored files stay in the Library. | Das Rückgängigmachen konnte nicht gestartet werden. Die wiederhergestellten Dateien bleiben in der Bibliothek. |
| 3374 | 1 · {n} file has no other copy in the Library. After the Undo it exists only in the recovery folder.<br>2 · {n} files have no other copy in the Library. After the Undo they exist only in the recovery folder. | 1 · {n} Datei hat keine weitere Kopie in der Bibliothek. Nach dem Rückgängigmachen gibt es sie nur noch im Wiederherstellungsordner.<br>2 · {n} Dateien haben keine weitere Kopie in der Bibliothek. Nach dem Rückgängigmachen gibt es sie nur noch im Wiederherstellungsordner. |
| 3375 | Copy each file to the recovery folder, verify it, then remove it from the Library. | Jede Datei in den Wiederherstellungsordner kopieren, die Kopie prüfen und die Datei dann aus der Bibliothek entfernen. |
| 3376 | Stopped. Undo again for the files that are left. | Gestoppt. Starten Sie das Rückgängigmachen für die übrigen Dateien erneut. |
| 3377 | 1 · {n} file goes back to the recovery folder. Playlists, ratings and Plex return to what they were before the restore.<br>2 · {n} files go back to the recovery folder. Playlists, ratings and Plex return to what they were before the restore. | 1 · {n} Datei kommt zurück in den Wiederherstellungsordner. Wiedergabelisten, Bewertungen und Plex sind danach wieder so wie vor der Wiederherstellung.<br>2 · {n} Dateien kommen zurück in den Wiederherstellungsordner. Wiedergabelisten, Bewertungen und Plex sind danach wieder so wie vor der Wiederherstellung. |
| 3378 | 1 · Undo the restore of {n} file<br>2 · Undo the restore of {n} files | 1 · Wiederherstellung von {n} Datei rückgängig machen<br>2 · Wiederherstellung von {n} Dateien rückgängig machen |
| 3379 | 1 · {n} file left the Library. BeatNeat finishes its record at the next start.<br>2 · {n} files left the Library. BeatNeat finishes their records at the next start. | 1 · {n} Datei hat die Bibliothek verlassen. BeatNeat schließt ihren Eintrag beim nächsten Start ab.<br>2 · {n} Dateien haben die Bibliothek verlassen. BeatNeat schließt ihre Einträge beim nächsten Start ab. |
| 3380 | 1 · {n} file left the Library. Restart the background server, not this window, to finish its record.<br>2 · {n} files left the Library. Restart the background server, not this window, to finish their records. | 1 · {n} Datei hat die Bibliothek verlassen. Starten Sie den Hintergrundserver neu, nicht dieses Fenster, um ihren Eintrag abzuschließen.<br>2 · {n} Dateien haben die Bibliothek verlassen. Starten Sie den Hintergrundserver neu, nicht dieses Fenster, um ihre Einträge abzuschließen. |
| 3381 | 1 · {n} more file waited and is still in the Library. Undo again after the restart.<br>2 · {n} more files waited and are still in the Library. Undo again after the restart. | 1 · {n} weitere Datei hat gewartet und ist noch in der Bibliothek. Starten Sie das Rückgängigmachen nach dem Neustart erneut.<br>2 · {n} weitere Dateien haben gewartet und sind noch in der Bibliothek. Starten Sie das Rückgängigmachen nach dem Neustart erneut. |
| 3382 | Removed with each cut: ReplayGain and Sound Check values and a stored AcoustID fingerprint. MP3s lose whole frames only. FLAC is encoded again without loss. | Mit jedem Schnitt werden die Werte für ReplayGain und Sound Check und ein gespeicherter AcoustID-Fingerabdruck entfernt. MP3-Dateien verlieren nur ganze Frames. FLAC wird verlustfrei neu kodiert. |
| 3383 | Original is back | Original ist zurück |
| 3384 | Not finished yet | Noch nicht fertig |
| 3516 | A file is still at this place, so nothing is restored over it. | An dieser Stelle liegt noch eine Datei. Sie wird nicht überschrieben. |
| 3517 | The copy you kept may still have ratings or tags of the restored one. | Die behaltene Kopie hat vielleicht noch Bewertungen oder Tags der wiederhergestellten. |
| 3546 | Check {artist} ({fields}) in Plex. | Prüfen Sie {artist} ({fields}) in Plex. |
| 3547 | The list kept changing. BeatNeat skipped the remaining changes. Compare again. | Die Liste hat sich mehrmals geändert. BeatNeat hat die übrigen Änderungen übersprungen. Vergleichen Sie erneut. |
| 3548 | Skipped | Übersprungen |
| 3565 | Save this {provider} image for personal use in your own library. | Bild von {provider} für den persönlichen Gebrauch in Ihrer Bibliothek speichern. |
| 3566 | Save the artist image from {provider}. | Künstlerbild von {provider} speichern. |
| 3567 | Verify the exact artist and image. | Künstler und Bild genau prüfen. |
| 3568 | Save any previous image for Undo. | Bisheriges Bild für Rückgängig sichern. |
| 3569 | Read back the result. | Ergebnis erneut lesen. |
| 3570 | Undo is available from the artist image receipt in Activity. | Rückgängig ist über den Beleg unter Aktivität verfügbar. |
| 3719 | CSV import summary | CSV-Importübersicht |
| 3720 | 1 · Wrote tags for {count} track. Undo is in Activity.<br>2 · Wrote tags for {count} tracks. Undo is in Activity. | 1 · Tags für {count} Titel geschrieben. Rückgängig unter Aktivität.<br>2 · Tags für {count} Titel geschrieben. Rückgängig unter Aktivität. |
| 3721 | To leave out waiting songs, open a smaller CSV and preview it again. | Zum Auslassen wartender Titel kleinere CSV öffnen und Vorschau wiederholen. |
| 3722 | Cancelled. No tags were changed. {smaller} | Abgebrochen. Keine Tags geändert. {smaller} |
| 3723 | 1 · Write tags for {count} track<br>2 · Write tags for {count} tracks | 1 · Tags für {count} Titel schreiben<br>2 · Tags für {count} Titel schreiben |
| 3724 | Writes the listed tag values. A verified backup is kept for each track. | Schreibt die aufgeführten Tags. Für jeden Titel bleibt eine geprüfte Sicherung erhalten. |
| 3725 | Verify each track again. | Jeden Titel erneut prüfen. |
| 3726 | Back up and journal the confirmed changes. | Bestätigte Änderungen sichern und protokollieren. |
| 3727 | 1 · {count} row was refused. Open More to read each reason.<br>2 · {count} rows were refused. Open More to read each reason. | 1 · {count} Zeile abgelehnt. Gründe unter Mehr.<br>2 · {count} Zeilen abgelehnt. Gründe unter Mehr. |
| 3728 | One Undo in Activity restores the batch. | Einmal Rückgängig unter Aktivität stellt alle wieder her. |
| 3729 | Nothing was written: the confirmation was closed. | Nichts geschrieben: Bestätigung geschlossen. |
| 3962 | I have permission to use this {provider} image in my own library. | Ich darf dieses Bild von {provider} in meiner eigenen Bibliothek verwenden. |
| 3963 | The licence restricts saving this image. Choose another image. | Die Lizenz schränkt das Speichern ein. Anderes Bild wählen. |
| 3964 | Discovery only. Choose an image with a stated reuse licence. | Nur zur Ansicht. Bild mit angegebener Nutzungslizenz wählen. |
| 3965 | Confirm personal use before previewing this image. | Vor der Vorschau persönliche Nutzung bestätigen. |
| 3966 | Preview the selected artist image before saving. | Ausgewähltes Künstlerbild vor dem Speichern prüfen. |
| 3967 | Preview the updated choice before saving. | Geänderte Auswahl vor dem Speichern prüfen. |
| 3968 | Preview the image before saving. | Bild vor dem Speichern prüfen. |
| 3969 | The image choice changed. Preview it again before saving. | Auswahl geändert. Vor dem Speichern erneut prüfen. |
| 3970 | Restore the artist image that was here before this write. | Künstlerbild vor dieser Änderung wiederherstellen. |
| 3971 | Verify the current image. | Aktuelles Bild prüfen. |
| 3972 | Save a recovery copy and restore the previous state. | Sicherung erstellen und vorherigen Zustand wiederherstellen. |
| 3973 | The image or destination changed. Preview it again. | Bild oder Ziel geändert. Vorschau erneut öffnen. |
| 4100 | Kept by you | Von dir behalten |
| 4101 | Change {title} too. You kept its cover. | Auch {title} ändern. Du hast das Cover behalten. |
| 4102 | 1 · {n} stays as you kept it<br>2 · {n} stay as you kept them | 1 · {n} bleibt wie gewählt<br>2 · {n} bleiben wie gewählt |
| 4103 | Some covers could not be checked. | Nicht alle Cover konnten geprüft werden. |
| 4104 | The highest ranked cover is marked. You still confirm. | Das beste Cover wird markiert. Du bestätigst selbst. |
| 4105 | 1 · {n} song gets this cover<br>2 · {n} songs get this cover | 1 · {n} Titel erhält dieses Cover<br>2 · {n} Titel erhalten dieses Cover |

#### Einstellungen

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 1576 | Database history only | Nur Datenbankverlauf |
| 1577 | Delete Permanently (Not Recoverable) | Endgültig löschen (nicht wiederherstellbar) |
| 1578 | Move to Windows Recycle Bin (Recoverable) | In den Windows-Papierkorb verschieben (wiederherstellbar) |
| 3537 | Cannot save the backup in {folder}. {reason} Try a writable folder such as {other}. | Die Sicherung kann nicht in {folder} gespeichert werden. {reason} Versuchen Sie es in einem beschreibbaren Ordner wie {other}. |
| 3538 | BeatNeat does not have permission to access the files. | BeatNeat hat keine Berechtigung für den Dateizugriff. |
| 3539 | There is too little free space. | Es ist zu wenig Speicherplatz frei. |
| 3540 | A file or folder is unavailable. | Eine Datei oder ein Ordner ist nicht verfügbar. |
| 3541 | BeatNeat could not copy and verify the database. | BeatNeat konnte die Datenbank nicht kopieren und prüfen. |
| 3542 | The backup needs {needed}. Only {free} is free in {folder}. Choose a folder with more room. | Die Sicherung benötigt {needed}. In {folder} sind nur {free} frei. Wählen Sie einen Ordner mit mehr Platz. |
| 3543 | The recovery folder is full. | Der Wiederherstellungsordner ist voll. |
| 3544 | Files after this change · {needed} (limit {limit}) | Dateien nach dieser Änderung · {needed} (Limit {limit}) |
| 3545 | Space after this change · {needed} (limit {limit}) | Platzbedarf nach dieser Änderung · {needed} (Limit {limit}) |
| 3549 | BeatNeat compares the songs at both places. Then it keeps your reviews, choices and history for the new place. No music file is changed. | BeatNeat vergleicht die Titel an beiden Orten. Danach behält es Ihre Prüfungen, Entscheidungen und den Verlauf für den neuen Ort. Keine Musikdatei wird geändert. |
| 3550 | This drive may only be disconnected. If it is, connect it again and change nothing here. | Dieses Laufwerk ist vielleicht nur nicht verbunden. Dann verbinden Sie es wieder und ändern hier nichts. |
| 3551 | The old folder is gone for good. Its drive is not only disconnected. | Den alten Ordner gibt es nicht mehr. Sein Laufwerk ist nicht nur getrennt. |
| 3552 | 1 · Take over {n} song<br>2 · Take over {n} songs | 1 · {n} Titel übernehmen<br>2 · {n} Titel übernehmen |
| 3553 | Undo gives the songs of {folder} their old place back in BeatNeat. No music file is changed. | Rückgängig gibt den Titeln aus {folder} in BeatNeat ihren alten Ort zurück. Keine Musikdatei wird geändert. |
| 3554 | 1 · {n} earlier change to these songs can't be undone any more after this. Its Undo only works at the old place.<br>2 · {n} earlier changes to these songs can't be undone any more after this. Their Undo only works at the old place. | 1 · {n} frühere Änderung an diesen Titeln lässt sich danach nicht mehr rückgängig machen. Das geht nur am alten Ort.<br>2 · {n} frühere Änderungen an diesen Titeln lassen sich danach nicht mehr rückgängig machen. Das geht nur am alten Ort. |
| 3555 | BeatNeat first copies its database to {folder}. The copy needs {size}, and {free} are free. You can remove it later in Settings &gt; Backups and recovery &gt; Database size. | BeatNeat kopiert zuerst seine Datenbank nach {folder}. Die Kopie braucht {size}, frei sind {free}. Entfernen können Sie sie später unter „Einstellungen &gt; Sicherungen und Wiederherstellung &gt; Größe der Datenbank“. |
| 3556 | Everything else in BeatNeat waits until this is done, so that no other change mixes up the songs' places. Cancel leaves everything as it was. | Alles andere in BeatNeat wartet, bis das fertig ist. So bringt keine andere Änderung die Orte der Titel durcheinander. „Abbrechen“ lässt alles, wie es war. |
| 3557 | This can't be undone any more: the music folder moved to {folder} afterwards. | Das lässt sich nicht mehr rückgängig machen: Der Musikordner ist danach nach {folder} umgezogen. |
| 3558 | Some of these files can't be undone any more: their music folder moved to {folder} afterwards. | Einige dieser Dateien lassen sich nicht mehr zurücksetzen: Ihr Musikordner ist danach nach {folder} umgezogen. |
| 3559 | BeatNeat copies its whole database before a large change and never removes a copy by itself. Choose the copies that you don't need any more. | Vor einer großen Änderung kopiert BeatNeat seine ganze Datenbank. Es entfernt nie von selbst eine Kopie. Wählen Sie die Kopien, die Sie nicht mehr brauchen. |
| 3560 | The Undo of the takeover of {folder} uses this copy. Without it, the Undo first makes a new one. | Das Rückgängigmachen der Übernahme von {folder} nutzt diese Kopie. Ohne sie wird dafür zuerst eine neue erstellt. |
| 3561 | 1 · Move {n} copy ({size}) to the Recycle Bin<br>2 · Move {n} copies ({size}) to the Recycle Bin | 1 · {n} Kopie ({size}) in den Papierkorb verschieben<br>2 · {n} Kopien ({size}) in den Papierkorb verschieben |
| 3562 | Only you can confirm that the old folder is gone. Open Music folder moved in BeatNeat. | Nur Sie können bestätigen, dass der alte Ordner nicht mehr da ist. Öffnen Sie in BeatNeat „Musikordner umgezogen“. |
| 3563 | The old folder still has songs. Check both folders before continuing. | Der alte Ordner enthält noch Titel. Prüfen Sie beide Ordner, bevor Sie fortfahren. |
| 3564 | BeatNeat could not check whether the change was saved. The database copy was kept. Open Music folder moved again to check. | BeatNeat konnte nicht prüfen, ob die Änderung gespeichert wurde. Die Datenbankkopie wurde aufbewahrt. Öffnen Sie „Musikordner umgezogen“ erneut, um nachzusehen. |
| 3581 | BeatNeat stores the history of every change, research results, the provider cache and fingerprints in its database. This stores the largest of those records compressed and each fingerprint once, then makes the database file smaller at the next start. Nothing is lost: every record reads back exactly as it was. | BeatNeat speichert Änderungen, Rechercheergebnisse, Anbieterdaten und Fingerabdrücke in der Datenbank. Die größten Einträge werden komprimiert, jeder Fingerabdruck nur einmal gespeichert. Beim nächsten Start wird die Datei kleiner. Jeder Eintrag bleibt vollständig lesbar. |
| 3582 | Before you start, back up the database (Settings &gt; Updates and diagnostics &gt; Diagnostics and maintenance &gt; Create Database Backup…). The smaller copy needs free space on the database's drive at that start, about the size the preview shows. | Zuerst die Datenbank sichern (Einstellungen &gt; Updates und Diagnose &gt; Diagnose und Wartung &gt; Datenbanksicherung erstellen…). Beim Start muss auf dem Datenbanklaufwerk etwa so viel Platz für die kleinere Kopie frei sein wie angezeigt. |
| 3583 | Nothing is lost: every record reads back exactly as it was, and each step is checked before it is kept. | Kein Verlust: Alle Einträge bleiben unverändert lesbar. Jeder Schritt wird vor der Übernahme geprüft. |
| 3584 | Done. The database becomes about {size} (now {before}) when BeatNeat next starts with no other BeatNeat process running (stop the background server too): the start writes the smaller copy, checks it and swaps it in, a few minutes for a large database. The current file is kept beside it as {filename}; you can remove it once you are happy. | Fertig. Die Datenbank wird beim nächsten alleinigen Start von BeatNeat etwa {size} groß (jetzt {before}). Auch den Hintergrundserver anhalten. BeatNeat schreibt und prüft die kleinere Kopie und tauscht sie ein. Das dauert bei großen Datenbanken einige Minuten. Die bisherige Datei bleibt als {filename} daneben. Entfernen Sie sie erst, wenn alles stimmt. |
| 3585 | Compression could not go on: {detail} Nothing is lost; the step that failed was not kept. Continue tries again. | Komprimierung gestoppt: {detail} Nichts verloren. Der fehlgeschlagene Schritt wurde verworfen. Fortsetzen versucht es erneut. |
| 3586 | The smaller copy could not be scheduled: {detail} The database is unchanged and compressed; try again later. | Kleinere Kopie nicht eingeplant: {detail} Datenbank unverändert und komprimiert. Später erneut versuchen. |
| 4180 | Checking the backup destination | Sicherungsziel prüfen |
| 4181 | In Updates and diagnostics, find Database backup. Back up saves BeatNeat’s records. A failure stays beside the button with Try again and View details. Last verified backup describes a separate copy. Settings saved refers only to settings. | Unter Updates und Diagnose finden Sie die Datenbanksicherung. Sichern speichert BeatNeats Daten. Bei einem Fehler bleiben Erneut versuchen und Details ansehen sichtbar. Die letzte geprüfte Sicherung ist eine eigene Kopie. Einstellungen gespeichert betrifft nur Einstellungen. |
| 4182 | Files kept include those needed for Undo. | Benötigte Kopien zum Rückgängigmachen bleiben erhalten. |
| 4185 | Drive {volume} in use | Laufwerk {volume} belegt |
| 4186 | 1 · {n} file can go.<br>2 · {n} files can go. | 1 · {n} Datei kann weg.<br>2 · {n} Dateien können weg. |
| 4195 | Could not check every file. Review the preview before cleanup. | Nicht alle Dateien konnten geprüft werden. Vorschau vor dem Aufräumen prüfen. |
| 4206 | The drive has too little free space. | Zu wenig freier Speicher auf dem Laufwerk. |
| 4207 | The drive fills first. | Das Laufwerk wird zuerst voll. |
| 4208 | Free space is at or below the warning level. | Freier Speicher auf oder unter der Warngrenze. |
| 4211 | Database backup failed · {time} | Datenbanksicherung fehlgeschlagen · {time} |
| 4212 | Failed {time} · {title} | Fehlgeschlagen {time} · {title} |
| 4214 | File limit reached | Dateigrenze erreicht |
| 4216 | Last verified backup: {time} · {size} | Letzte geprüfte Sicherung: {time} · {size} |
| 4219 | BeatNeat’s own records, not your music files. No restore is scheduled. | Nur BeatNeat-Daten, keine Musikdateien. Keine Wiederherstellung geplant. |
| 4228 | Restore… | Wiederherstellen… |
| 4234 | Space limit reached | Speichergrenze erreicht |
| 4235 | In Backups and recovery, compare files, space and drive usage above Backups for Undo. Free recovery space opens a preview. Check what stays for Undo before confirming. | Vergleichen Sie unter Sicherungen und Wiederherstellung die Anzahlen und den Speicherbedarf über den Sicherungen zum Rückgängigmachen. Vor dem Freigeben sehen Sie eine Vorschau. Prüfen Sie vor der Bestätigung, was erhalten bleibt. |

#### Einrichtung

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 393 | BeatNeat suggests changes to tags, covers and file names. You approve and apply them. Full file backup (the default) keeps the originals for Undo. | BeatNeat schlägt Änderungen an Tags, Covern und Dateinamen vor. Sie entscheiden, welche Sie freigeben und anwenden. Mit „Full file backup“ (Standard) bleiben die Originale zum Rückgängigmachen erhalten. |
| 394 | Local removals go to the Windows Recycle Bin (no app Undo). | Lokal entfernte Dateien landen im Windows-Papierkorb (in BeatNeat nicht rückgängig zu machen). |
| 3600 | Move the whole folder back, including changes you made since the move. | Gesamten Ordner samt späterer Änderungen zurückverschieben. |
| 3601 | The app's new name is BeatNeat. You can give your library's data the new folder name too, or leave it where it is. You can move it back at any time. | Die App heißt jetzt BeatNeat. Sie können den Datenordner der Bibliothek umbenennen oder unverändert lassen. Sie können ihn jederzeit zurückverschieben. |
| 3602 | Your songs stay where they are. | Ihre Titel bleiben am selben Ort. |
| 3603 | Last complete backup — {backup} | Letzte vollständige Sicherung — {backup} |
| 3604 | Back up first saves your library's data, reviewed covers and saved work separately. | Zuerst sichern speichert Bibliotheksdaten, geprüfte Cover und gespeicherte Arbeiten separat. |
| 3605 | If a backup program or virus scanner uses the old path, give it the new path. | Bei Sicherungs- und Virenprogrammen den alten Pfad durch den neuen ersetzen. |
| 3606 | These shortcuts or apps may start an older program. It won't start after the move. Choose Repair in setup to renew the entries. | Diese Verknüpfungen oder Apps starten eventuell ein älteres Programm. Nach dem Umzug startet es nicht mehr. Wählen Sie bei der Einrichtung Reparieren. |
| 3607 | Save {size} MB in {path} before moving. At 10 MB/s allow about {minutes} min plus time to check the copy. | Vor dem Umzug {size} MB in {path} sichern. Bei 10 MB/s etwa {minutes} Min. plus Prüfung. |
| 3608 | Skip the extra backup | Zusätzliche Sicherung überspringen |
| 3617 | BeatNeat can rename the app shortcuts and any server sign-in entry that guided setup manages. Setup removes its old commands. Use beatneat instead of mp3-cleaner and beatneat-setup instead of mp3-cleaner-setup.  | BeatNeat kann App-Verknüpfungen und von der Einrichtung verwaltete Server-Anmeldeeinträge umbenennen. Die alten Befehle werden entfernt. Verwenden Sie beatneat statt mp3-cleaner und beatneat-setup statt mp3-cleaner-setup.  |
| 3618 | Open beatneat-addons.command instead of mp3-cleaner-addons.command.  | Öffnen Sie beatneat-addons.command statt mp3-cleaner-addons.command.  |
| 3619 | Your settings and music stay as they are. | Ihre Einstellungen und Musik bleiben unverändert. |
| 3620 | Review both folders at the next start. Nothing moves until you agree. | Beim nächsten Start beide Ordner prüfen. Ohne Zustimmung wird nichts verschoben. |
| 3621 |  Left your changed shortcuts in place at {paths}. |  Ihre angepassten Verknüpfungen bleiben hier: {paths}. |

#### Menüs, Dialoge und Hilfe

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 395 | Files already written stay written. Check Activity for available Undo actions. | Gespeicherte Änderungen bleiben erhalten. Unter „Aktivität“ sehen Sie, welche Änderungen Sie rückgängig machen können. |
| 396 | No more files are written. The files already written stay written. Check Activity for available Undo actions. | Es werden keine weiteren Dateien geschrieben. Gespeicherte Änderungen bleiben erhalten. Unter „Aktivität“ sehen Sie, welche Änderungen Sie rückgängig machen können. |
| 397 | If the sound differs or cannot be compared after an outside edit, listen to the song and approve it again if the proposal fits. | Wenn der Titel nach einer externen Änderung anders klingt oder sich der Ton nicht vergleichen lässt, hören Sie ihn an. Geben Sie ihn erneut frei, wenn der Vorschlag passt. |
| 2102 | This library was last used by a newer BeatNeat. Open it with that version, or go back with the backup from before the update. | Diese Bibliothek wurde zuletzt mit einer neueren Version von BeatNeat verwendet. Öffnen Sie die Bibliothek mit dieser Version oder nutzen Sie für die Rückkehr die Sicherung, die Sie vor dem Update erstellt haben. |
| 3737 | When should the server restart? | Wann soll der Server neu starten? |
| 3738 | When should the server stop? | Wann soll der Server anhalten? |
| 3739 | It will finish the file in progress and take no new changes. A job that can't pause will finish first. This may take several minutes. | Der Server schließt die aktuelle Datei ab und nimmt keine Änderungen mehr an. Aufgaben ohne Pause werden erst beendet. Das kann mehrere Minuten dauern. |
| 3740 | Pause work and restart | Arbeit pausieren und neu starten |
| 3741 | Pause work and stop | Arbeit pausieren und anhalten |
| 3742 | Close BeatNeat status? | BeatNeat-Status schließen? |
| 3743 | Closing status leaves the server and its work running. | Beim Schließen des Status läuft der Server mit seinen Aufgaben weiter. |
| 3744 | Stop server and close | Server anhalten und schließen |
| 3753 | Stop the server while it works? | Server während der Arbeit anhalten? |
| 3754 | It finishes the current file. Jobs that can pause continue at the next start. Other jobs finish first. | Die aktuelle Datei wird abgeschlossen. Pausierbare Aufgaben laufen beim nächsten Start weiter. Andere Aufgaben werden zuerst beendet. |
| 3755 | Pause work and stop | Pausieren und anhalten |
| 3756 | Stop the server after this job | Server nach dieser Aufgabe anhalten |
| 3757 | An update is waiting. Finish the update before starting or stopping the server. | Ein Update wartet. Schließen Sie es ab, bevor Sie den Server starten oder anhalten. |
| 3758 | Of the {kept} processed, any files already written stay written. | Von den {kept} bleiben bereits geschriebene Dateien erhalten. |
| 3759 | Work already finished on {kept} is kept. | Die abgeschlossene Arbeit an {kept} bleibt erhalten. |
| 3760 | No completed {unit} reported yet for {job}.  | Noch keine abgeschlossenen Einheiten ({unit}) für {job} gemeldet.  |
| 3769 | Another program has the server address | Ein anderes Programm belegt die Serveradresse |
| 3770 | BeatNeat could not verify the program using this address. | BeatNeat konnte das Programm an dieser Adresse nicht prüfen. |
| 3771 | Check which program is running before trying again. | Prüfen Sie zuerst, welches Programm läuft. |
| 3772 | No database backup on record | Keine Datenbanksicherung verzeichnet |
| 3773 | BeatNeat has no record of a verified database backup. | BeatNeat hat keine geprüfte Datenbanksicherung verzeichnet. |
| 3774 | The database backup is overdue | Datenbanksicherung überfällig |
| 3775 | Disk space is low | Wenig Speicherplatz |
| 3776 | {names} · Less than {percent} % free. Make room before changing files. | {names} · Weniger als {percent} % frei. Vor Dateiänderungen Platz schaffen. |
| 3777 | Disk space is unknown | Freier Speicherplatz unbekannt |
| 3778 | Check that the data drive is available and retry. | Datenlaufwerk prüfen und erneut versuchen. |
| 3779 | Music folders could not be checked | Musikordner konnten nicht geprüft werden |
| 3780 | The check could not finish. | Die Prüfung konnte nicht abgeschlossen werden. |
| 3781 | The folder check ran out of time | Zeit für die Ordnerprüfung abgelaufen |
| 3782 | Some music folders did not answer | Einige Musikordner antworteten nicht |
| 3783 | Check the drive or connection, then choose Check now to retry. | Laufwerk oder Verbindung prüfen und Jetzt prüfen wählen. |
| 3784 | A startup check could not finish | Eine Startprüfung konnte nicht abgeschlossen werden |
| 3785 | Open Activity to see which changes still need you. | Unter Aktivität sehen Sie, welche Änderungen noch Ihre Aufmerksamkeit brauchen. |
| 3786 | Not enough room for the next backup of the database ({size}). | Zu wenig Platz für die nächste Datenbanksicherung ({size}). |
| 3787 | Make room or choose a different drive for the next backup. | Platz schaffen oder für die nächste Sicherung ein anderes Laufwerk wählen. |
| 3788 | Opening this window checks the server once. Choose Check now to check the music folders and the recovery drive. This can wake a sleeping drive. | Beim Öffnen wird der Server einmal geprüft. Jetzt prüfen prüft auch Musikordner und Wiederherstellungslaufwerk. Dabei kann ein Laufwerk aufwachen. |
| 3789 | Choose Check now to check your music folders and recovery drive. | Wählen Sie „Jetzt prüfen“, um die Musikordner und das Wiederherstellungslaufwerk zu prüfen. |
| 3814 | Open the local diagnostics folder. Original files can contain private details. | Lokalen Diagnoseordner öffnen. Originaldateien können private Angaben enthalten. |
| 3815 | Report saved. Nothing was sent. | Bericht gespeichert. Nichts gesendet. |
| 3837 | This window writes the library database. It took writing over from the background server, which is stopped; {give} starts it again and lets it write. | Dieses Fenster schreibt die Bibliotheksdatenbank. Es hat den Schreibzugriff vom nun angehaltenen Hintergrundserver übernommen. Mit {give} startet er wieder und darf schreiben. |
| 3838 | Closing: handing writing back to the background server… | Schließen: Schreibzugriff geht zurück an den Hintergrundserver… |
| 3839 | This window stopped the background server for Take over writing, but that server did not say how it was started (an older version), so it can't be started again automatically. Until it runs, nothing writes in the background (automation, operation runs, Plex health and sync from the API). | Dieses Fenster hat den Hintergrundserver für Schreibzugriff übernehmen angehalten. Die ältere Version meldete die Startweise nicht. Ein automatischer Neustart ist daher nicht möglich. Bis zum Start schreibt nichts im Hintergrund (Automatisierung, Vorgänge, Plex-Zustand und Abgleich über die API). |
| 3840 | The background server didn't restart | Der Hintergrundserver ist nicht neu gestartet |
| 3841 | When BeatNeat closed at {when}, it couldn't start the background server it had stopped for Take over writing: {reason} | Beim Schließen um {when} konnte BeatNeat den für die Übernahme angehaltenen Hintergrundserver nicht starten: {reason} |
| 3842 | BeatNeat will finish or safely stop active work as it closes. | Beim Schließen beendet BeatNeat aktive Arbeiten oder hält sie sicher an. |
| 3843 | Change refused ·  | Änderung abgelehnt ·  |
| 3844 | {action} did not start: answer the open question first | {action} nicht gestartet: Beantworten Sie zuerst die offene Frage. |
| 3845 | Not started · what writes changed while the question was open; click {button} again | Nicht gestartet · Der Schreibzugriff hat während der Frage gewechselt. Klicken Sie erneut auf {button}. |
| 3846 | Not started · what you clicked changed while this window switched to writing; click {button} again | Nicht gestartet · Die Auswahl hat sich beim Wechsel zum Schreiben geändert. Klicken Sie erneut auf {button}. |
| 3847 | Not started · this window stays read-only; nothing changed | Nicht gestartet · Dieses Fenster bleibt schreibgeschützt. Nichts geändert. |
| 3848 | read-only: startup recovery failed. Close BeatNeat and start it again. | schreibgeschützt: Wiederherstellung beim Start fehlgeschlagen. BeatNeat schließen und neu starten. |
| 3849 | The application database is unavailable. | Die Anwendungsdatenbank ist nicht verfügbar. |
| 3850 | Hand writing to the server is not available ·  | Übergabe an Server nicht möglich ·  |
| 3851 | Hand-over cancelled · nothing changed; this window keeps writing | Übergabe abgebrochen · Nichts geändert. Dieses Fenster schreibt weiter. |
| 3852 | Give writing back is not available · this window did not take writing over from the background server, or it is not writing now | Rückgabe nicht möglich · Dieses Fenster hat den Schreibzugriff nicht vom Hintergrundserver übernommen oder schreibt gerade nicht. |
| 3853 | Give writing back cancelled · nothing changed; this window keeps writing | Rückgabe abgebrochen · Nichts geändert. Dieses Fenster schreibt weiter. |
| 3854 | The background server still runs. Once it answers read-only beside this window, {button} (the writer chip's menu) hands writing to it. | Der Hintergrundserver läuft noch. Sobald er im Lesemodus antwortet, übergibt {button} im Schreibmenü den Schreibzugriff. |
| 3855 | The background server did not say how it was started (an older version), so it can't be started from here. Start it with: {hint}. Once it answers, {button} hands writing to it. | Der ältere Hintergrundserver meldete seine Startweise nicht. Starten Sie ihn selbst mit {hint}. Sobald er antwortet, übergibt {button} den Schreibzugriff. |
| 3856 | It started again, but it can't take writing from this window: {reason} This window keeps writing. | Er läuft wieder, kann den Schreibzugriff aber nicht übernehmen: {reason} Dieses Fenster schreibt weiter. |
| 3857 | The background server runs again, read-only; this window keeps writing. {button} (the writer chip's menu) hands writing to it. | Der Hintergrundserver liest wieder. Dieses Fenster schreibt weiter. Mit {button} im Schreibmenü übergeben Sie den Schreibzugriff. |
| 3858 | The background server runs again, but this window no longer writes, so nothing was handed over.  | Der Hintergrundserver läuft wieder. Dieses Fenster schreibt nicht mehr und hat daher nichts übergeben.  |
| 3859 | The background server runs again, read-only; this window keeps writing. Once it answers, {button} (the writer chip's menu) hands writing to it. | Der Hintergrundserver liest wieder. Dieses Fenster schreibt weiter. Sobald er antwortet, übergibt {button} im Schreibmenü den Schreibzugriff. |
| 3860 | It started again but has not answered yet, so this window keeps writing. Once it answers, {button} (the writer chip's menu) hands writing to it. | Er ist neu gestartet, antwortet aber noch nicht. Dieses Fenster schreibt weiter. Sobald er antwortet, übergibt {button} im Schreibmenü den Schreibzugriff. |
| 3861 | It could not be started again: {reason} This window keeps writing. | Neustart nicht möglich: {reason} Dieses Fenster schreibt weiter. |
| 3862 | Give writing back stopped · nothing changed; this window keeps writing | Rückgabe angehalten · Nichts geändert. Dieses Fenster schreibt weiter. |
| 3863 | Starting the background server failed ({message}). This window keeps writing. | Start des Hintergrundservers fehlgeschlagen ({message}). Dieses Fenster schreibt weiter. |
| 3864 | Hand-over cancelled · this window is not writing now, so there is nothing to hand over | Übergabe abgebrochen · Dieses Fenster schreibt nicht und kann nichts übergeben |
| 3865 | Hand-over not started · try again in a moment | Übergabe nicht gestartet · gleich erneut versuchen |
| 3866 | Handing writing to the server · it takes at most about a minute and cannot stop halfway | Übergabe · dauert höchstens etwa eine Minute und lässt sich nicht unterbrechen |
| 3867 | The hand-over to the server failed ({message}). If the server did not take writing, the next change made here takes it back; the server also takes it by itself within about 20 seconds. | Übergabe an den Server fehlgeschlagen ({message}). Hat der Server den Schreibzugriff nicht übernommen, holt die nächste Änderung hier ihn zurück. Der Server übernimmt ihn auch selbst in etwa 20 Sekunden. |
| 3868 | Take over writing is not available ·  | Übernahme nicht möglich ·  |
| 3869 | Take over writing is not available · nothing was asked of the lease holder | Übernahme nicht möglich · Keine Anfrage an das schreibende Programm |
| 3870 | Take over cancelled · nothing was asked of the server; the window stays read-only | Übernahme abgebrochen · Keine Anfrage an den Server. Fenster bleibt schreibgeschützt |
| 3871 | Taking over writing · stopping; once asked to drain, the server keeps draining | Übernahme wird angehalten · Der Server beendet bereits angeforderte Arbeiten weiter |
| 3872 | Taking over writing · draining now, without waiting for the server to be idle | Übernahme · Server schließt Aufgaben jetzt ab, ohne auf Leerlauf zu warten |
| 3873 | Take over stopped · nothing was asked of the server; the window stays read-only | Übernahme angehalten · Keine Anfrage an den Server. Fenster bleibt schreibgeschützt |
| 3874 | Took over writing · the background server has exited; startup recovery runs first, changes are refused until it has finished | Schreibzugriff übernommen · Hintergrundserver beendet. Änderungen erst nach der Wiederherstellung beim Start möglich |
| 3875 | {button} asks the server from here, after checking that it still holds the lease (refused once it has started exiting). | {button} fragt den Server nach Prüfung des Schreibzugriffs. Beim Beenden lehnt er die Anfrage ab. |
| 3876 | Take over writing failed ({message}); this window stays read-only. | Übernahme fehlgeschlagen ({message}). Dieses Fenster bleibt schreibgeschützt. |
| 3877 | Drain not cancelled · Take over writing is waiting for the server again; stop waiting first (the Taking over… chip's menu) | Anhalten nicht abgebrochen · Übernahme wartet erneut auf den Server. Zuerst Warten im Menü Übernahme… beenden |
| 3878 | Cancelling the server's drain failed ({message}); it may still be draining. This window stays read-only. | Abbruch fehlgeschlagen ({message}). Der Server beendet eventuell noch Aufgaben. Dieses Fenster bleibt schreibgeschützt. |
| 3898 | Ask the background server that holds the database writer lease to drain and exit, then take the lease (asks for confirmation first). | Hintergrundserver nach Bestätigung zum Abschließen und Beenden auffordern, dann Schreibzugriff übernehmen. |
| 3899 | Stop waiting; the window stays read-only and the server keeps draining. | Warten beenden. Fenster bleibt schreibgeschützt und Server schließt Aufgaben weiter ab. |
| 3900 | Let the background server on this computer write instead of this window: once nothing runs here, the server takes writing and this window becomes read-only (asks for confirmation first). | Nach Bestätigung schreibt der lokale Hintergrundserver, sobald hier nichts mehr läuft. Dieses Fenster liest dann nur. |
| 3901 | Start the background server again and let it write instead of this window: once nothing runs here, it takes writing and this window becomes read-only (asks for confirmation first). | Nach Bestätigung Hintergrundserver neu starten. Sobald hier nichts mehr läuft, schreibt er und dieses Fenster liest nur. |
| 3902 | Let the background server on this computer write instead of this window (offered while it runs read-only beside this window). | Lokalen Hintergrundserver statt dieses Fensters schreiben lassen, wenn der Server nur liest. |
| 3903 | Ask the background server that writes now to stop, then write here (offered while this window is read-only beside it). | Schreibenden Hintergrundserver anhalten und hier schreiben. Verfügbar, wenn dieses Fenster nur liest. |
| 3904 | Start the background server this window took writing from again, and let it write (offered after Take over writing, while that server is stopped). | Angehaltenen Hintergrundserver nach Übernahme des Schreibzugriffs neu starten und wieder schreiben lassen. |
| 3905 | The background server on this computer is running read-only, because this window writes the library database. Hand writing to it? | Der lokale Hintergrundserver liest nur, weil dieses Fenster die Bibliotheksdatenbank schreibt. Schreibzugriff an ihn übergeben? |
| 3906 | This window first waits until nothing runs here, then stops starting changes. | Dieses Fenster wartet auf das Ende aller Aufgaben und beginnt dann keine Änderungen mehr. |
| 3907 | The server takes writing and checks for interrupted work first. | Der Server übernimmt den Schreibzugriff und prüft zunächst unterbrochene Arbeiten. |
| 3908 | This window becomes read-only. Changes that can run on the server go through it; Take over writing… brings writing back here. | Dieses Fenster liest nur. Mögliche Änderungen laufen über den Server. Schreibzugriff übernehmen… holt den Zugriff zurück. |
| 3909 | If the server has not taken writing within {seconds} seconds, this window takes it back and says so. | Übernimmt der Server nicht binnen {seconds} Sekunden, holt dieses Fenster den Schreibzugriff zurück und meldet es. |
| 3910 | This window could not read which process holds the database writer lease, so it asks nothing of any process. When that process stops, the next change made here takes the lease (startup recovery runs first). | Dieses Fenster konnte nicht feststellen, wer schreibt. Es fragt kein Programm an. Sobald das schreibende Programm beendet ist, übernimmt die nächste Änderung hier den Zugriff. Zuerst läuft die Wiederherstellung. |
| 3911 | After it stops, the next change made here takes the lease (startup recovery runs first). | Nach dem Beenden übernimmt die nächste Änderung hier den Zugriff. Zuerst läuft die Wiederherstellung. |
| 3912 | {name} holds the database writer lease: another BeatNeat window. A desktop window cannot be drained, so this window asks nothing of it. Close that window (it releases the lease when it closes).  | {name} schreibt die Datenbank in einem anderen BeatNeat-Fenster. Dieses Fenster kann es nicht anhalten und fragt es nicht an. Schließen Sie das andere Fenster, um den Zugriff freizugeben.  |
| 3913 | {name} holds the database writer lease: the automation MCP server. This window can drain only the background server, so it asks nothing of the MCP server; the client that started it stops it (or drains it over MCP).  | {name}, der MCP-Server, schreibt die Datenbank. Hier lässt sich nur der Hintergrundserver anhalten. Keine Anfrage an MCP. Das Programm, das ihn gestartet hat, muss ihn anhalten.  |
| 3914 | {name} holds the database writer lease. This window can drain only the background server, so it asks nothing of this process.  | {name} schreibt die Datenbank. Nur der Hintergrundserver lässt sich hier anhalten. Keine Anfrage an dieses Programm.  |
| 3915 | {name} holds the database writer lease, but it runs on another computer ({host}); this window drains only a background server on this computer, so it asks nothing of it. Drain it where it runs (beatneat automation drain).  | {name} schreibt die Datenbank auf einem anderen Computer ({host}). Dieses Fenster hält nur lokale Server an und fragt dort nichts an. Dort beatneat automation drain ausführen.  |
| 3916 | Take over writing from the background server? | Schreibzugriff vom Hintergrundserver übernehmen? |
| 3917 | {wait} (recommended): this window asks for the drain only after the server has run no operation for {duration}. A client's ledger batch runs as separate operations (approve, Full Auto, verify); waiting keeps a batch from being cut between them. It waits at most {limit} and then asks nothing. {now} asks at once: a batch between two of its steps is left half done (recoverable). | {wait} (empfohlen): Dieses Fenster wartet, bis der Server {duration} lang nichts ausgeführt hat. Genehmigen, Vollautomatik und Prüfen sind einzelne Vorgänge. So wird eine Gruppe nicht dazwischen unterbrochen. Nach {limit} endet das Warten ohne Anfrage. {now} fragt sofort an und kann eine Gruppe zwischen zwei Schritten unterbrechen. Sie lässt sich wiederherstellen. |
| 3919 | This window took writing over from the background server, which stopped. Give writing back to it? | Dieses Fenster hat den Schreibzugriff vom Hintergrundserver übernommen. Dieser wurde angehalten. Schreibzugriff zurückgeben? |
| 3920 | BeatNeat starts the server again, as it does when this window closes. | BeatNeat startet den Server erneut, wie beim Schließen dieses Fensters. |
| 3921 | Once it answers, this window waits until nothing runs here, then hands writing to it. | Nach seiner Antwort wartet dieses Fenster, bis hier nichts mehr läuft. Dann übergibt es den Schreibzugriff. |
| 3922 | The server checks for interrupted work first, then writes. This window becomes read-only; Take over writing… brings writing back here. | Der Server prüft zuerst unterbrochene Arbeiten und schreibt dann. Dieses Fenster liest nur. Schreibzugriff übernehmen… holt ihn zurück. |
| 3923 | If the server has not taken writing within {seconds} seconds of the hand-over, this window takes it back and says so. | Übernimmt der Server den Schreibzugriff nicht binnen {seconds} Sekunden, holt dieses Fenster ihn zurück und meldet es. |
| 3924 | Hand writing to the server? | Schreibzugriff an den Server übergeben? |
| 3925 | Give writing back to the background server? | Schreibzugriff an den Hintergrundserver zurückgeben? |
| 3926 | This window hands writing over only when nothing runs in it. Running now: | Dieses Fenster übergibt den Schreibzugriff erst nach Abschluss aller Aufgaben. Derzeit läuft: |
| 3927 | {wait} waits until it has finished (its progress shows meanwhile; stop it in the activity strip to hand over sooner). Cancel changes nothing. | {wait} wartet auf den Abschluss und zeigt den Fortschritt. Für eine frühere Übergabe in der Aktivitätsleiste anhalten. Abbrechen ändert nichts. |
| 3928 | Ask the server to drain at once, without waiting for it to be idle. | Server sofort zum Abschließen auffordern, ohne Leerlauf abzuwarten. |
| 3929 | Stop the take-over: before the drain request nothing is asked of the server; after it, the server keeps draining. | Übernahme stoppen. Vor der Anfrage passiert nichts. Danach schließt der Server seine Aufgaben weiter ab. |
| 3930 | Stop waiting and keep writing here; nothing has changed yet. | Warten beenden und hier weiterschreiben. Noch wurde nichts geändert. |
| 3931 | The hand-over takes at most about a minute; it cannot stop halfway. | Die Übergabe dauert höchstens etwa eine Minute und kann nicht unterbrochen werden. |
| 3950 | Waiting for the background server to connect. Try Undo again once it connects. | Die Verbindung zum Hintergrundserver wird hergestellt. Versuchen Sie es danach erneut mit „Rückgängig“. |
| 3951 | Some checks have no result. | Für einige Prüfungen liegt kein Ergebnis vor. |
| 3952 | Could not check free space on the recovery drive. | Der freie Speicherplatz auf dem Wiederherstellungslaufwerk konnte nicht geprüft werden. |
| 3957 | Disk space is getting low. | Der Speicherplatz wird knapp. |

### Weitere Warnungen und Bestätigungen (911)

#### Werkzeuge

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 948 | Select damaged MP3 or FLAC files to replace from backup. | Wählen Sie beschädigte MP3- oder FLAC-Dateien aus, um sie aus der Sicherung zu ersetzen. |
| 949 | Continue or cancel the paused decode check first. | Setzen Sie die pausierte Dekodierprüfung zuerst fort oder brechen Sie sie ab. |
| 950 | The comparison ended safely · nothing changed | Vergleich sicher beendet · nichts geändert |
| 951 | Replacement cancelled · nothing changed | Ersetzen abgebrochen · nichts geändert |
| 952 | Return to Full decode check and preview the replacement again. | Kehren Sie zu „Vollständig dekodieren“ zurück und prüfen Sie die Vorschau erneut. |
| 953 | The write access changed meanwhile. Reopen Full decode check. | Der Schreibzugriff hat inzwischen gewechselt. Öffnen Sie „Vollständig dekodieren“ erneut. |
| 954 | Check the folders and songs again and save the ratings and plays. | Ordner und Titel erneut prüfen und Bewertungen und Wiedergaben sichern. |
| 955 | Review the changes and confirm. Music files stay as they are. | Änderungen prüfen und bestätigen. Musikdateien bleiben unverändert. |
| 956 | Apply cancelled · nothing changed. | Anwendung abgebrochen · nichts geändert. |
| 958 | Choose an absolute path ending in .m3u. | Wählen Sie einen absoluten Pfad mit der Endung .m3u. |
| 959 | The playlist request was cancelled. | Die Anfrage für die Wiedergabeliste wurde abgebrochen. |
| 960 | The recipe changed. Preview it again. | Das Rezept hat sich geändert. Prüfen Sie die Vorschau erneut. |
| 962 | Recipe deleted. The Plex playlist and its history are still available. | Rezept gelöscht. Die Plex-Wiedergabeliste und ihr Verlauf sind weiter verfügbar. |
| 963 | Playlist file change was restored. | Die Änderung der Wiedergabelistendatei wurde rückgängig gemacht. |
| 964 | A selected Library track is no longer available. | Ein ausgewählter Titel der Bibliothek ist nicht mehr verfügbar. |
| 965 | Keep the Plex playlist and its change history. | Die Plex-Wiedergabeliste und ihr Änderungsverlauf bleiben erhalten. |
| 966 | No tracks match this recipe. | Kein Titel entspricht diesem Rezept. |
| 967 | The selected change is different. Choose it again. | Die ausgewählte Änderung ist eine andere. Wählen Sie sie erneut aus. |
| 968 | Return to Plex playlists and preview the recipe deletion again. | Kehren Sie zu den Plex-Wiedergabelisten zurück und prüfen Sie die Löschvorschau erneut. |
| 972 | Plex playlist change was restored. | Die Änderung der Plex-Wiedergabeliste wurde rückgängig gemacht. |
| 973 | Select 1 to 500 scanned tracks in Library. | Wählen Sie in der Bibliothek 1 bis 500 gescannte Titel aus. |
| 974 | Plex targets are unavailable. You can choose a playlist file. | Plex-Ziele sind nicht verfügbar. Sie können eine Wiedergabelistendatei auswählen. |
| 975 | The playlist already matches this recipe. | Die Wiedergabeliste entspricht bereits diesem Rezept. |
| 976 | Verify the current file and confirm the saved order after writing. | Aktuelle Datei prüfen und nach dem Schreiben die gespeicherte Reihenfolge bestätigen. |
| 977 | Verify the current order, then read back each Plex change. | Aktuelle Reihenfolge prüfen und dann jede Änderung aus Plex zurücklesen. |
| 978 | Verify the current playlist before restoring its prior contents. | Vor der Wiederherstellung des früheren Inhalts die aktuelle Wiedergabeliste prüfen. |
| 979 | The write access changed meanwhile. Reopen Plex playlists. | Der Schreibzugriff hat inzwischen gewechselt. Öffnen Sie die Plex-Wiedergabelisten erneut. |
| 981 | 1 · BPM or key is unavailable for {n} track. Read any still-unread tags, then preview again.<br>2 · BPM or key is unavailable for {n} tracks. Read any still-unread tags, then preview again. | 1 · Bei {n} Titel fehlen BPM oder Tonart. Lesen Sie ausstehende Tags und starten Sie die Vorschau erneut.<br>2 · Bei {n} Titeln fehlen BPM oder Tonart. Lesen Sie ausstehende Tags und starten Sie die Vorschau erneut. |
| 982 | 1 · {n} track left out by the 500-track limit<br>2 · {n} tracks left out by the 500-track limit | 1 · {n} Titel über dem Limit von 500 weggelassen<br>2 · {n} Titel über dem Limit von 500 weggelassen |
| 983 | 1 · The BPM, key and mood tags of {n} track are not read yet, so this recipe cannot list every match. Choose “{button}” to read them.<br>2 · The BPM, key and mood tags of {n} tracks are not read yet, so this recipe cannot list every match. Choose “{button}” to read them. | 1 · Die Tags für BPM, Tonart und Stimmung von {n} Titel sind noch nicht gelesen, daher kann dieses Rezept nicht alle Treffer zeigen. Wählen Sie „{button}“, um sie zu lesen.<br>2 · Die Tags für BPM, Tonart und Stimmung von {n} Titeln sind noch nicht gelesen, daher kann dieses Rezept nicht alle Treffer zeigen. Wählen Sie „{button}“, um sie zu lesen. |
| 984 | Available when {job} finishes. | Verfügbar nach Abschluss dieses Vorgangs: {job}. |
| 985 | If the paused batch also included Kodi, continuing sends those changes to Kodi too. | Wenn der pausierte Vorgang auch Kodi betraf, werden beim Fortsetzen auch die Änderungen an Kodi gesendet. |
| 986 | If Plex is enabled, BeatNeat asks Plex to rescan the affected folders after removal. If Plex rejects a folder scan, BeatNeat can request a full music library scan. | Wenn Plex aktiviert ist, fordert BeatNeat nach dem Entfernen einen neuen Scan der betroffenen Ordner an. Lehnt Plex den Ordnerscan ab, kann BeatNeat einen Scan der gesamten Musikmediathek anfordern. |
| 987 | Find the affected files and run synchronization now. This can update Plex for those files. | Sucht die betroffenen Dateien und startet die Synchronisierung. Dabei kann BeatNeat die Einträge in Plex aktualisieren. |
| 988 | Run Sync to Plex again. | Führen Sie „Mit Plex synchronisieren“ erneut aus. |
| 990 | Plex Sync is already active · use Cancel Plex Sync to stop it | Die Plex-Synchronisierung läuft bereits. Mit „Plex-Synchronisierung abbrechen“ können Sie sie beenden. |
| 992 | The check before the update changed, so nothing was sent to Plex. | Die Prüfung vor der Aktualisierung ergab ein anderes Ergebnis. Es wurde nichts an Plex gesendet. |
| 993 | Plex comparison cancelled - no synchronization request sent | Plex-Vergleich abgebrochen – keine Synchronisierungsanfrage gesendet |
| 994 | The comparison with Plex stopped before anything was sent to Plex. | Der Vergleich mit Plex endete, bevor etwas an Plex gesendet wurde. |
| 995 | Plex Sync could not access the application database | Die Plex-Synchronisierung konnte nicht auf die Anwendungsdatenbank zugreifen |
| 996 | The Plex sync did not finish · your music files are unchanged | Die Plex-Synchronisierung wurde nicht fertig · Ihre Musikdateien sind unverändert |
| 997 | Plex did not accept the request. Check Settings &gt; Plex and media servers &gt; Connection and retry. | Plex hat die Anfrage nicht angenommen. Prüfen Sie Einstellungen &gt; Plex und Medienserver &gt; Verbindung und versuchen Sie es erneut. |
| 998 | Navidrome picks up the playlist file at its next scan. | Navidrome liest die Wiedergabelistendatei beim nächsten Scan ein. |
| 999 | Read BPM, key and mood tags to confirm every match. | Lesen Sie die Tags für BPM, Tonart und Stimmung ein, um alle Treffer zu bestätigen. |
| 1000 | Plex Sync preview was invalid · no request sent | Ungültige Vorschau der Plex-Synchronisierung · keine Anfrage gesendet |
| 1001 | Plex Sync preview could not be displayed. | Die Vorschau der Plex-Synchronisierung konnte nicht angezeigt werden. |
| 1002 | Plex update paused. Continue to check the remaining files. | Plex-Aktualisierung pausiert. Wählen Sie „Fortsetzen“, um die restlichen Dateien zu prüfen. |
| 1003 | Plex Sync paused. Continue to compare the scope again. | Plex-Synchronisierung pausiert. Wählen Sie „Fortsetzen“, um den Umfang erneut zu vergleichen. |
| 1004 | Read BPM, key and mood tags before this recipe can confirm every match. | Damit die Regeln alle Treffer bestätigen können, lesen Sie zuerst die Tags für BPM, Tonart und Stimmung ein. |
| 1005 | Continue the paused Plex update before synchronizing. | Setzen Sie vor der Synchronisierung die pausierte Plex-Aktualisierung fort. |
| 1006 | Select one or more tracks in Library for Plex Sync | Wählen Sie in „Bibliothek“ mindestens einen Titel für die Plex-Synchronisierung |
| 1007 | Choose a saved Scan Scope folder for Plex Folder Sync | Wählen Sie für die Plex-Ordnersynchronisierung einen gespeicherten Ordner im Scanbereich aus |
| 1009 | The recipe matches more than 1,000,000 songs. | Mehr als 1.000.000 Lieder entsprechen den Regeln. |
| 1010 | The update stopped before it finished. Plex may have received a part of it. Compare again to see what is left. | Die Aktualisierung wurde vorzeitig beendet. Plex hat möglicherweise einen Teil davon erhalten. Vergleichen Sie erneut, um zu sehen, was noch fehlt. |
| 1011 | Plex lists each spelling of an artist separately. This tool finds artists spelled more than one way and gives each one spelling, in your files and in Plex. Only the artist and album artist tags change; files are renamed by your template. | Plex führt jede Schreibweise eines Interpretennamens getrennt auf. Dieses Werkzeug vereinheitlicht die Namen in Ihren Dateien und in Plex. Nur die Tags für Interpret und Albuminterpret ändern sich. Die Dateien werden nach Ihrer Vorlage umbenannt. |
| 1012 | A unification names at most {limit} artists: the first {first} of the {selected} checked are planned; preview again for the rest. | Pro Durchlauf sind höchstens {limit} Interpreten möglich. Berücksichtigt werden die ersten {first} der {selected} ausgewählten Interpreten. Rufen Sie für die übrigen die Vorschau erneut auf. |
| 1016 | Back up each file and verify the copy. | Jede Datei sichern und die Kopie prüfen. |
| 1017 | Check each file is exactly as the audit read it. | Prüfen, ob jede Datei seit der Prüfung unverändert ist. |
| 1018 | Check each file is exactly as the preview read it and the new name is free. | Prüfen, ob jede Datei seit der Vorschau unverändert und der neue Name frei ist. |
| 1019 | Writes of older versions saved the ID3v1 trailer's comment as an extra ID3v2 frame. Where evidence proves a write added it, this tool removes that frame; the comment stays in the trailer and nothing else changes. | Ältere Versionen haben den Kommentar aus dem ID3v1-Block am Dateiende zusätzlich als ID3v2-Frame gespeichert. Dieses Werkzeug entfernt den Frame nur, wenn die Kopie nachweislich beim Schreiben entstand. Der Kommentar am Dateiende und alle übrigen Daten bleiben erhalten. |
| 1020 | Writes of older versions could drop or join credits (the involved people, several producers, composers or labels). Where evidence of the original credits remains, this tool writes them back exactly; nothing else changes. | Ältere Versionen konnten beim Schreiben Angaben zu Mitwirkenden, Produzenten, Komponisten oder Labels verlieren oder zusammenfassen. Wo die ursprünglichen Angaben noch belegt sind, stellt dieses Werkzeug sie exakt wieder her. Alles andere bleibt unverändert. |
| 1022 | A repair names at most {limit} files: the first {first} of the {selected} checked are planned; preview again for the rest. | Pro Reparatur sind höchstens {limit} Dateien möglich. Berücksichtigt werden die ersten {first} der {selected} ausgewählten Dateien. Rufen Sie für die übrigen die Vorschau erneut auf. |
| 1023 | {files&#95;text} renamed to fit: its path is too long to keep. | Umbenennung von {files&#95;text} wegen zu langer Pfade. |
| 1025 | Record the new spelling in Activity. | Die neue Schreibweise unter „Aktivität“ festhalten. |
| 1026 | Rename each file, check it and record the rename in Activity. | Jede Datei umbenennen, prüfen und das Umbenennen unter „Aktivität“ festhalten. |
| 1027 | Record the repair in Activity. | Die Reparatur unter „Aktivität“ festhalten. |
| 1028 | Little room for backups: {detail} | Wenig Platz für Sicherungen – {detail} |
| 1029 | Some files hold AAC (MP4) or other audio under an .mp3 name, so no writer can tag them. This tool renames each to its content's extension in the same folder (.m4a for AAC), never over another file; its Plex playlists, stars and plays follow it, and Undo puts the old name back. MPEG Layer II audio is converted by its own tool instead. With Matroska: rename audio-only WebM and MKV to .mka on, it also proposes the .mka name media servers add for each audio-only .webm and .mkv file. | Manche Dateien mit der Endung .mp3 enthalten AAC (MP4) oder andere Audiodaten. Deshalb lassen sich ihre Tags nicht schreiben. Dieses Werkzeug passt die Endung im selben Ordner dem Inhalt an (.m4a für AAC), ohne eine andere Datei zu überschreiben. Plex-Wiedergabelisten, Bewertungen und Wiedergabezahlen bleiben zugeordnet. „Rückgängig machen“ stellt den alten Namen wieder her. Für MPEG Layer II gibt es ein eigenes Konvertierungswerkzeug. Bei aktivierter Matroska-Umbenennung schlägt das Werkzeug für reine Audiodateien mit .webm oder .mkv auch die von Medienservern erkannte Endung .mka vor. |
| 1030 | The backup folder has no room for this · {detail} | Im Sicherungsordner ist nicht genug Platz · {detail} |
| 1031 | Plex is not synchronized and no Plex artist is merged. | Plex wird nicht synchronisiert. Es werden keine Interpreten in Plex zusammengeführt. |
| 1032 | Nothing to rename · {excluded} left out | Nichts umzubenennen · {excluded} ausgelassen |
| 1033 | Nothing to repair · {excluded} left out, {skipped} already consistent. | Nichts zu reparieren · {excluded} ausgelassen, {skipped} bereits korrekt. |
| 1035 | 1 · {n} local playlist line follows the new names, and Undo puts them back.<br>2 · {n} local playlist lines follow the new names, and Undo puts them back. | 1 · {n} Zeile einer lokalen Wiedergabeliste wird angepasst. „Rückgängig machen“ stellt sie wieder her.<br>2 · {n} Zeilen lokaler Wiedergabelisten werden angepasst. „Rückgängig machen“ stellt sie wieder her. |
| 1036 | Preview ready: {files&#95;text} would change. Apply… asks once before anything is written. | Vorschau bereit. Änderungen an {files&#95;text} sind geplant. „Anwenden…“ fragt vor dem Schreiben einmal nach. |
| 1037 | A file written for one album can keep MusicBrainz identifiers of an album it was on before, so Plex may group it with the wrong album. This tool writes the chosen release's identifiers and removes the former ones; nothing else changes. | Eine Datei kann noch MusicBrainz-Kennungen eines früheren Albums enthalten. Plex ordnet sie dann möglicherweise dem falschen Album zu. Dieses Werkzeug trägt die Kennungen der gewählten Ausgabe ein und entfernt die alten. Alles andere bleibt unverändert. |
| 1038 | Rename files whose name follows the artist, by your template. | Dateien mit Interpretennamen nach Ihrer Vorlage umbenennen. |
| 1039 | Each of {files&#95;text} gets its content's extension, or the .mka name media servers add, in the same folder | Für {files&#95;text} wird im selben Ordner die zum Inhalt passende Endung oder die von Medienservern erkannte Endung .mka verwendet |
| 1040 | Each of {files&#95;text} gets the .mka name in the same folder, which media servers add | Für {files&#95;text} wird im selben Ordner die von Medienservern erkannte Endung .mka verwendet |
| 1041 | A media server may list the renamed file as a new item: its Plex playlist entries, stars and plays follow it, and other servers are told the old and new paths. | Ein Medienserver führt die umbenannte Datei möglicherweise als neuen Eintrag. Ihre Plex-Wiedergabelisten, Sterne und Wiedergaben bleiben zugeordnet. Andere Server erhalten den alten und neuen Pfad. |
| 1042 | Its Plex playlist entries, stars and plays follow it to the new name. | Plex-Wiedergabelisten, Sterne und Wiedergaben werden auf den neuen Namen übertragen. |
| 1043 | Preview ready: {files&#95;text} would be renamed. Apply… asks once before anything is renamed. | Vorschau bereit. Umbenennung von {files&#95;text} geplant. „Anwenden…“ fragt vor dem Umbenennen einmal nach. |
| 1044 | Each of {files&#95;text} gets its content's extension in the same folder | Die Endung wird für {files&#95;text} im selben Ordner an den Inhalt angepasst |
| 1045 | The planned values are written to {files&#95;text}. | Die geplanten Werte werden in {files&#95;text} geschrieben. |
| 1046 | Scan the renamed files again as their real format and update Plex. | Umbenannte Dateien mit ihrem tatsächlichen Format erneut einlesen und Plex aktualisieren. |
| 1047 | Write the new artist tags into a copy, verify it and put it in place. | Neue Interpreten-Tags in eine Kopie schreiben, die Kopie prüfen und an die Stelle des Originals setzen. |
| 1048 | Write the planned values into a copy, verify it and put it in place. | Geplante Werte in eine Kopie schreiben, die Kopie prüfen und an die Stelle des Originals setzen. |
| 1050 | Put the verified backup back in place and verify it. | Geprüfte Sicherung wiederherstellen und erneut prüfen. |
| 1051 | Check each renamed file and its former name are as the rename left them. | Prüfen, ob jede umbenannte Datei unverändert und ihr früherer Name weiterhin frei ist. |
| 1052 | Record the Undo in Activity, which keeps both. | Die Rücknahme unter „Aktivität“ festhalten. Dort bleiben beide Vorgänge erhalten. |
| 1053 | Every file of this rename gets its former name back, if it is still exactly as the rename left it. | Jede seit der Umbenennung unveränderte Datei erhält ihren alten Namen zurück. |
| 1054 | Put the former name back and verify the file. | Alten Namen wiederherstellen und Datei prüfen. |
| 1055 | Also unify the checked artists' aliases, typos and diacritics (the Review class). Checking an artist of the Review class includes its own review variants anyway. | Vereinheitlicht bei den ausgewählten Interpreten auch Aliasse, Tippfehler und diakritische Zeichen. Bei Interpreten der Kategorie „Zu prüfen“ sind diese Varianten immer in der Auswahl enthalten. |
| 1056 | Integrity findings are advisory, source-bound, and never authorize deletion. Hover an Integrity cell for its persisted summary. | Die Ergebnisse der Integritätsprüfung sind Hinweise zur jeweils geprüften Quelle. Sie berechtigen nie zum Löschen. Zeigen Sie auf ein Feld der Spalte „Integrität“, um die gespeicherte Zusammenfassung zu lesen. |
| 1057 | Repair cancelled · nothing changed | Reparatur abgebrochen · nichts geändert |
| 1058 | Write the file without its incomplete last frame and verify the result. | Die Datei ohne den letzten unvollständigen Frame schreiben und das Ergebnis prüfen. |
| 1059 | Frame repair is unavailable in Safe Mode. | Im abgesicherten Modus ist die Frame-Reparatur nicht verfügbar. |
| 1060 | The final-frame repair of the selected files is one confirmed batch that finishes in seconds: it can't hold part-way. | Die letzten Frames der ausgewählten Dateien werden in einem einzigen bestätigten Durchgang repariert. Das dauert nur Sekunden und lässt sich nicht unterbrechen. |
| 1061 | Frame repair preview failed · {error} | Vorschau der Frame-Reparatur fehlgeschlagen · {error} |
| 1062 | Record the repair so it can be undone. | Die Reparatur protokollieren, damit Sie sie rückgängig machen können. |
| 1063 | The repair preview did not match these files. | Die Reparaturvorschau passt nicht zu diesen Dateien. |
| 1064 | May be missing audio. Choose files in Tools &gt; Audio files &gt; Repair MP3 duration headers. | Möglicherweise fehlen Audiodaten. Wählen Sie Dateien unter Werkzeuge &gt; Audiodateien &gt; MP3-Dauerangaben reparieren aus. |
| 1065 | None of the selected files ends in a truncated MP3 frame. | Keine der ausgewählten Dateien endet mit einem unvollständigen MP3-Frame. |
| 1066 | Frame repair did not finish · check Activity for completed repairs | Frame-Reparatur nicht abgeschlossen · Abgeschlossene Reparaturen finden Sie unter „Aktivität“ |
| 1067 | A lossless repair is one confirmed batch of verified writes: it can't hold part-way. | Die verlustfreie Reparatur erfolgt in einem einzigen bestätigten Durchgang mit geprüften Schreibvorgängen. Sie lässt sich nicht anhalten. |
| 1068 | Select one or more files to repair. | Wählen Sie eine oder mehrere Dateien zur Reparatur aus. |
| 1069 | The repair preview must be refreshed before confirming. | Aktualisieren Sie vor dem Bestätigen die Reparaturvorschau. |
| 1070 | Audio repair is unavailable in Safe Mode. | Im abgesicherten Modus ist die Audioreparatur nicht verfügbar. |
| 1071 | The selected files changed. Preview again. | Die Dateiauswahl hat sich geändert. Rufen Sie die Vorschau erneut auf. |
| 1072 | Repair stopped · check Activity for completed files | Reparatur beendet · Abgeschlossene Dateien finden Sie unter „Aktivität“ |
| 1073 | Repair result unavailable · check Activity | Reparaturergebnis nicht verfügbar · Sehen Sie unter „Aktivität“ nach |
| 1074 | The write access changed meanwhile. Open a fresh preview. | Der Schreibzugriff hat inzwischen gewechselt. Öffnen Sie eine neue Vorschau. |
| 1075 | The write access changed meanwhile. Preview again. | Der Schreibzugriff hat inzwischen gewechselt. Zeigen Sie die Vorschau erneut an. |
| 1092 | Another copy is in your library: {name}. | Die Bibliothek enthält eine weitere Kopie: {name}. |
| 1093 | Select every track in the album to write its album gain. | Wählen Sie alle Titel des Albums aus, um die Albumverstärkung zu schreiben. |
| 1094 | Enable loudness tag writes in Settings to preview changes. | Aktivieren Sie in den Einstellungen das Schreiben von Lautstärke-Tags, um die Vorschau zu sehen. |
| 1095 | The album folder could not be checked. | Der Albumordner konnte nicht geprüft werden. |
| 1096 | Every album track must be measurable and writable. | Alle Titel des Albums müssen messbar und beschreibbar sein. |
| 1097 | No eligible tag changes in this selection. | Für diese Auswahl sind keine Tag-Änderungen möglich. |
| 1098 | Album gain requires a complete set of distinct track positions. | Für die Albumverstärkung müssen alle Titelnummern vorhanden und eindeutig sein. |
| 1099 | Every file in this write was already processed. | Alle Dateien dieses Schreibvorgangs wurden bereits bearbeitet. |
| 1100 | Every album track must be readable and writable. | Alle Titel des Albums müssen lesbar und beschreibbar sein. |
| 1101 | The album folder changed since scanning. Scan it again. | Der Albumordner wurde seit dem Einlesen geändert. Lesen Sie ihn erneut ein. |
| 1102 | Restored the verified backup. | Geprüfte Sicherung wiederhergestellt. |
| 1103 | ReplayGain tags changed while planning. Preview the album again. | Die ReplayGain-Tags haben sich während der Planung geändert. Öffnen Sie die Albumvorschau erneut. |
| 1104 | Too many files in this folder to check album membership | Zu viele Dateien im Ordner, um die Albumzugehörigkeit zu prüfen |
| 1105 | Undo the last loudness write? | Letzte Änderung der Lautstärke-Tags rückgängig machen? |
| 1106 | Write the previewed ReplayGain tags? | ReplayGain-Tags aus der Vorschau schreiben? |
| 1107 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat kann zurzeit nicht in die Bibliothek schreiben. Versuchen Sie es gleich noch einmal. |
| 1108 | Nothing more was written; the files already written stay written, with their Undo. | Es wurde nichts weiter geschrieben. Bereits geschriebene Änderungen bleiben erhalten und können rückgängig gemacht werden. |
| 1109 | Lossless gain changes MP3 audio in 1.5 dB steps. AAC files get playback tags only, as the AAC files with lossless gain setting chooses. | Die verlustfreie Pegelanpassung ändert MP3 in Schritten von 1,5 dB. Gemäß der AAC-Einstellung erhalten AAC-Dateien nur Wiedergabe-Tags. |
| 1111 | Album tags are held until the full album is selected. | Album-Tags werden erst geschrieben, wenn das ganze Album ausgewählt ist. |
| 1112 | Adjust MP3 and AAC-LC frame gain in 1.5 dB steps without re-encoding. HE-AAC and files that can't be checked get playback tags only. | Passt die Verstärkung von MP3- und AAC-LC-Frames ohne Neukodierung in Schritten von 1,5 dB an. HE-AAC und nicht prüfbare Dateien erhalten nur Wiedergabe-Tags. |
| 1113 | Lossless gain changes MP3 and AAC-LC audio in 1.5 dB steps and proves each change by decoding. HE-AAC and any AAC file that can't be checked exactly get playback tags only. | Bei MP3 und AAC-LC erfolgt die verlustfreie Pegelanpassung in Schritten von 1,5 dB. Jede Änderung wird durch Dekodieren geprüft. HE-AAC und nicht exakt prüfbare AAC-Dateien erhalten nur Wiedergabe-Tags. |
| 1114 | Available for tags only in your settings. | In Ihren Einstellungen nur für Tags verfügbar. |
| 1116 | Apply a shared album gain and measure fresh track and album tags. | Gemeinsame Albumverstärkung anwenden und Titel- und Albumwerte neu messen. |
| 1118 | Write playback loudness tags and keep the audio unchanged. | Schreibt Lautstärke-Tags für die Wiedergabe. Das Audio bleibt unverändert. |
| 1119 | Check the current file and its backup before restoring. | Aktuelle Datei und Sicherung vor dem Wiederherstellen prüfen. |
| 1120 | Undo restores the exact original file. | Rückgängig stellt die Originaldatei exakt wieder her. |
| 1121 | Decode and verify each changed file. | Jede geänderte Datei dekodieren und prüfen. |
| 1123 | No selected file has a backup copy that decodes better. | Für keine ausgewählte Datei gibt es eine Sicherungskopie mit weniger Dekodierfehlern. |
| 1124 | frames don't verify | Frames bestehen die Prüfung nicht |
| 1125 | gap removal cannot be verified because the first frames need data from before the start of this recording | die Entfernung der Lücke lässt sich nicht prüfen, weil die ersten Frames Daten von vor Beginn dieser Aufnahme benötigen |
| 1126 | a tag block sits before its audio | vor dem Audio befindet sich ein Tag-Block |
| 1127 | a container box other than the media data is cut short | ein Containerblock außerhalb der Mediendaten ist abgeschnitten |
| 1128 | the file changed while it was read | die Datei hat sich beim Lesen geändert |
| 1129 | the checksum repair needs complete, consecutive audio frames | die Prüfsummenreparatur erfordert vollständige, aufeinanderfolgende Audioframes |
| 1130 | Recalculate the listed frame checksums and apply any listed playing-time repairs. Encoded audio is preserved and both files must decode to identical sound. | Aufgeführte Frame-Prüfsummen neu berechnen und angegebene Korrekturen der Spieldauer anwenden. Die kodierten Audiodaten bleiben erhalten. Beide Dateien müssen nach dem Dekodieren identisch klingen. |
| 1131 | Vorbis comments and pictures stay. | Vorbis-Kommentare und Bilder bleiben erhalten. |
| 1132 | Check each file is exactly as it was in the preview. | Prüfen, ob jede Datei noch exakt der Vorschau entspricht. |
| 1133 | the file is not an MP4 container | die Datei ist kein MP4-Container |
| 1134 | its container size already matches the file | die Containergröße entspricht bereits der Datei |
| 1135 | the decoder could not verify the audio | der Dekoder konnte das Audio nicht prüfen |
| 1136 | ffmpeg is not available | ffmpeg ist nicht verfügbar |
| 1137 | the decoder could not play the expected audio cleanly | der Dekoder konnte das erwartete Audio nicht fehlerfrei abspielen |
| 1138 | No selected MP3 is ready for repair. | Keine ausgewählte MP3-Datei ist zur Reparatur bereit. |
| 1139 | its header already gives the right playing time | die Kopfzeile gibt bereits die richtige Spieldauer an |
| 1140 | 1 ·  {n} file was refused and left unchanged.<br>2 ·  {n} files were refused and left unchanged. | 1 ·  {n} Datei wurde abgelehnt und blieb unverändert.<br>2 ·  {n} Dateien wurden abgelehnt und blieben unverändert. |
| 1141 | the proposed repair did not pass verification | die vorgeschlagene Reparatur bestand die Prüfung nicht |
| 1142 | the header lacks fields needed to keep the gapless information | in der Kopfzeile fehlen Felder zum Erhalten der lückenlosen Wiedergabe |
| 1143 | None of the selected FLAC files needs a repair. | Keine ausgewählte FLAC-Datei muss repariert werden. |
| 1144 | its frames verify | die Frames bestehen die Prüfung |
| 1145 | the backup copy holds the same bytes | die Sicherungskopie ist bytegenau identisch |
| 1146 | 1 · {n} file has a forgotten padding block between the tags and the audio: it is joined to the tags, nothing is re-encoded and no sample is lost. <br>2 · {n} files have a forgotten padding block between the tags and the audio: it is joined to the tags, nothing is re-encoded and no sample is lost.  | 1 · Bei {n} Datei wird ein übersehener Füllblock zwischen Tags und Audio an die Tags angefügt. Es wird nichts neu kodiert und kein Sample geht verloren. <br>2 · Bei {n} Dateien wird ein übersehener Füllblock zwischen Tags und Audio an die Tags angefügt. Es wird nichts neu kodiert und kein Sample geht verloren.  |
| 1147 | Keep the original length tag. | Ursprüngliches Dauer-Tag beibehalten. |
| 1148 | None of the selected files has an MP4 container size to correct. | Bei keiner ausgewählten Datei muss die Größe des MP4-Containers korrigiert werden. |
| 1149 | 1 · {n} file declares more media data than it holds, often the size of a video track a downloader removed. Only that size field is corrected: every audio sample, tag and cover stays byte for byte, and both files must decode to identical audio.<br>2 · {n} files declare more media data than they hold, often the size of a video track a downloader removed. Only that size field is corrected: every audio sample, tag and cover stays byte for byte, and both files must decode to identical audio. | 1 · Bei {n} Datei ist die angegebene Datenmenge zu groß, häufig um die Größe einer beim Download entfernten Videospur. Nur diese Größenangabe wird korrigiert. Alle Audiosamples, Tags und Cover bleiben bytegenau erhalten. Beide Dateien müssen nach dem Dekodieren identisches Audio ergeben.<br>2 · Bei {n} Dateien ist die angegebene Datenmenge zu groß, häufig um die Größe einer beim Download entfernten Videospur. Nur diese Größenangabe wird korrigiert. Alle Audiosamples, Tags und Cover bleiben bytegenau erhalten. Original und Reparatur müssen jeweils nach dem Dekodieren identisches Audio ergeben. |
| 1150 | no copy in the mirror folders | keine Kopie in den Spiegelordnern |
| 1151 | no mirror folder is set (Settings &gt; Tags and names &gt; Genres &gt; Genre repair: mirror folders) | kein Spiegelordner festgelegt (Einstellungen &gt; Tags und Namen &gt; Genres &gt; Genrereparatur: Spiegelordner) |
| 1152 | no MPEG audio found | kein MPEG-Audio gefunden |
| 1153 | the backup copies decode no better | die Sicherungskopien lassen sich nicht besser dekodieren |
| 1154 | not a FLAC file | keine FLAC-Datei |
| 1155 | not an MP3 | keine MP3-Datei |
| 1156 | not an M4A or MP4 file | keine M4A- oder MP4-Datei |
| 1157 |  Only the listed length tags (TLEN) change. |  Nur die aufgeführten Dauer-Tags (TLEN) ändern sich. |
| 1158 | it is write-protected. Remove the protection, then repair it | die Datei ist schreibgeschützt. Heben Sie den Schreibschutz auf und reparieren Sie sie dann |
| 1159 | Record the repair so Activity can undo it, and audit the file again. | Reparatur zum Rückgängigmachen unter „Aktivität“ protokollieren und die Datei erneut prüfen. |
| 1160 | 1 · {n} file is encoded again with the same sample rate, bit depth and channels; the decoded audio is checked to match. <br>2 · {n} files are encoded again with the same sample rate, bit depth and channels; the decoded audio is checked to match.  | 1 · {n} Datei wird mit derselben Abtastrate, Bittiefe und Kanalzahl neu kodiert. Das dekodierte Audio wird auf Übereinstimmung geprüft. <br>2 · {n} Dateien werden mit derselben Abtastrate, Bittiefe und Kanalzahl neu kodiert. Das dekodierte Audio wird auf Übereinstimmung geprüft.  |
| 1161 | its audio samples could not be counted | die Audiosamples konnten nicht gezählt werden |
| 1162 | 1 · {n} file gets a header that gives the right playing time. Every audio frame stays byte for byte and both files must decode to identical audio.<br>2 · {n} files get a header that gives the right playing time. Every audio frame stays byte for byte and both files must decode to identical audio. | 1 · {n} Datei erhält eine Kopfzeile mit der richtigen Spieldauer. Alle Audioframes bleiben bytegenau erhalten. Beide Dateien müssen nach dem Dekodieren identisches Audio ergeben.<br>2 · {n} Dateien erhalten eine Kopfzeile mit der richtigen Spieldauer. Alle Audioframes bleiben bytegenau erhalten. Original und Reparatur müssen jeweils nach dem Dekodieren identisches Audio ergeben. |
| 1163 | only MP3 and FLAC files are repaired | nur MP3- und FLAC-Dateien werden repariert |
| 1164 | extra bytes after the last frame prevent verification of gap removal | zusätzliche Bytes hinter dem letzten Frame verhindern die Prüfung der Lückenentfernung |
| 1165 | Undo in Activity puts the original back from the recovery folder. | „Rückgängig“ unter „Aktivität“ holt das Original aus dem Wiederherstellungsordner zurück. |
| 1166 | the file could not be read | die Datei konnte nicht gelesen werden |
| 1167 | its length information could not be verified | die Dauerangaben konnten nicht geprüft werden |
| 1168 | the VBRI repair needs complete, consecutive audio frames | die VBRI-Reparatur erfordert vollständige, aufeinanderfolgende Audioframes |
| 1169 | the VBRI header or its seek table cannot be rebuilt safely | die VBRI-Kopfzeile oder ihre Sprungtabelle lässt sich nicht sicher wiederherstellen |
| 1170 | Write the repaired file beside it and verify it (decoding both files). | Reparierte Datei daneben schreiben und durch Dekodieren beider Dateien prüfen. |
| 1173 | Verify the current track and its recovery copy before restoring. | Aktuellen Titel und Sicherung vor dem Wiederherstellen prüfen. |
| 1184 | Verify the tags and audio before saving each file. | Tags und Audio vor dem Speichern jeder Datei prüfen. |
| 1186 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat kann zurzeit nicht in die Bibliothek schreiben. Versuchen Sie es gleich noch einmal. |
| 1187 | 1 · {n} file changed since the last scan. Scan its folder, then look again.<br>2 · {n} files changed since the last scan. Scan their folder, then look again. | 1 · {n} Datei wurde seit dem letzten Einlesen geändert. Lesen Sie den Ordner neu ein und prüfen Sie erneut.<br>2 · {n} Dateien wurden seit dem letzten Einlesen geändert. Lesen Sie den Ordner neu ein und prüfen Sie erneut. |
| 1188 | Check each song and its original before it is put back. | Jedes Lied und sein Original vor der Wiederherstellung prüfen. |
| 1189 | Make the trimmed copy beside the song and compare its sound. | Gekürzte Kopie neben dem Lied erstellen und den Klang vergleichen. |
| 1190 | 1 · {n} could not be trimmed and stayed as it was: {why}.<br>2 · {n} could not be trimmed and stayed as they were: {why}. | 1 · {n} Lied konnte nicht gekürzt werden und blieb unverändert: {why}.<br>2 · {n} Lieder konnten nicht gekürzt werden und blieben unverändert: {why}. |
| 1191 | A player without gapless playback plays an MP3 up to {start} s more at the start and {end} s more at the end. | Ohne lückenlose Wiedergabe spielt ein Player bei einer MP3-Datei am Anfang bis zu {start} s und am Ende bis zu {end} s zusätzlich ab. |
| 1192 | The trim stopped. {why} | Das Kürzen wurde gestoppt. {why} |
| 1194 | The file is not there any more. Scan its folder, then look again. | Die Datei ist nicht mehr vorhanden. Lesen Sie ihren Ordner ein und prüfen Sie erneut. |
| 1196 | Nothing was trimmed. {why} | Nichts gekürzt. {why} |
| 1197 | No song was to be put back. | Kein Lied musste wiederhergestellt werden. |
| 1198 | No song was trimmed and no file was changed. | Kein Lied wurde gekürzt und keine Datei geändert. |
| 1199 | 1 · {n} songs can't be trimmed now, for example {first}<br>2 · {n} songs can't be trimmed now, for example {first} | 1 · {n} Lieder können derzeit nicht gekürzt werden, zum Beispiel {first}<br>2 · {n} Lieder können derzeit nicht gekürzt werden, zum Beispiel {first} |
| 1200 | cannot be trimmed. | kann nicht gekürzt werden. |
| 1201 | 1 · The Library could not be updated for {n} song: scan its folder.<br>2 · The Library could not be updated for {n} songs: scan their folders. | 1 · Die Bibliothek konnte für {n} Lied nicht aktualisiert werden. Lesen Sie den Ordner neu ein.<br>2 · Die Bibliothek konnte für {n} Lieder nicht aktualisiert werden. Lesen Sie die Ordner neu ein. |
| 1202 | {parts}, and no other was changed.{undo} | {parts}. Kein anderes Lied wurde geändert.{undo} |
| 1203 | 1 · {n} song is still trimmed.<br>2 · {n} songs are still trimmed. | 1 · {n} Lied ist noch gekürzt.<br>2 · {n} Lieder sind noch gekürzt. |
| 1204 | The music that stays is not changed. | Die verbleibende Musik bleibt unverändert. |
| 1205 |  Undo is in Activity. |  Rückgängig ist unter „Aktivität“ verfügbar. |
| 1206 | 1 · {n} is in a format BeatNeat cannot trim.<br>2 · {n} are in a format BeatNeat cannot trim. | 1 · Bei {n} Datei kann BeatNeat das Format nicht kürzen.<br>2 · Bei {n} Dateien kann BeatNeat das Format nicht kürzen. |
| 1207 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat kann zurzeit nicht in die Bibliothek schreiben. Versuchen Sie es gleich noch einmal. |
| 1226 | The tracks already have this cover. | Die Titel haben bereits dieses Cover. |
| 1229 | 1 · {n} image could not be put back.<br>2 · {n} images could not be put back. | 1 · {n} Bild konnte nicht zurückgelegt werden.<br>2 · {n} Bilder konnten nicht zurückgelegt werden. |
| 1232 | Recheck the chosen picture and track identities | Gewähltes Bild und Identität der Titel erneut prüfen |
| 1233 | Check the folders that should receive the new album image files. | Markieren Sie die Ordner, in die die neuen Albumbilder kopiert werden sollen. |
| 1236 | Plex refused the request | Plex hat die Anfrage abgelehnt |
| 1237 | First {limit} of {total} folders. Review the remaining folders separately. | Die ersten {limit} von {total} Ordnern. Prüfen Sie die übrigen Ordner separat. |
| 1239 | No usable front cover was found. | Kein verwendbares Frontcover gefunden. |
| 1241 | Preview moving the listed mixed-album folders' shared images to recovery. | Vorschau zum Verschieben der gemeinsamen Bilder aller aufgeführten Ordner mit mehreren Alben in die Wiederherstellung. |
| 1242 | Preview moving the shared folder images to recovery. | Vorschau zum Verschieben der gemeinsamen Ordnerbilder in die Wiederherstellung. |
| 1243 | Preview the folder action before confirming it. | Sehen Sie sich die Ordneraktion vor dem Bestätigen in der Vorschau an. |
| 1244 | No Plex poster is ready to repair. | Kein Plex-Poster ist zur Reparatur bereit. |
| 1245 | There are no eligible same-album folders to choose. | Keine geeigneten Ordner desselben Albums zur Auswahl. |
| 1246 | No approved cover can be written. | Kein freigegebenes Cover kann geschrieben werden. |
| 1247 | Two choices include the same folder. Uncheck one folder or remove its copy to the other album folder before previewing again. | Zwei Auswahlen enthalten denselben Ordner. Wählen Sie einen Ordner ab oder entfernen Sie die Kopie in den anderen Albumordner, bevor Sie die Vorschau erneut öffnen. |
| 1248 | Preview the approved folder covers before writing. | Öffnen Sie vor dem Schreiben die Vorschau der freigegebenen Ordnercover. |
| 1249 | Record its recovery location | Wiederherstellungsort festhalten |
| 1250 | Preview the remaining folders before writing again. | Öffnen Sie vor dem nächsten Schreiben die Vorschau der übrigen Ordner. |
| 1251 | This selection includes an embedded or discovered cover. This window is read-only while the background server writes. Take over writing to preview it here. | Diese Auswahl enthält ein eingebettetes oder gefundenes Cover. Solange der Hintergrundserver schreibt, ist dieses Fenster schreibgeschützt. Übernehmen Sie den Schreibzugriff, um hier eine Vorschau zu sehen. |
| 1253 | The current cover is under your preferred {value} px. | Das bisherige Cover ist kleiner als die gewünschten {value} px. |
| 1254 | The file holding the chosen cover could not be read. | Die Datei mit dem gewählten Cover konnte nicht gelesen werden. |
| 1256 | Verify the recovery copies | Wiederherstellungskopien prüfen |
| 1257 | Write and verify the approved covers | Freigegebene Cover schreiben und prüfen |
| 1258 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat kann zurzeit nicht in die Bibliothek schreiben. Versuchen Sie es gleich noch einmal. |
| 1259 | the file changed since it was reviewed | die Datei hat sich seit der Prüfung geändert |
| 1260 | Keep this credit with any copy you share. | Geben Sie bei jeder Weitergabe einer Kopie diesen Nachweis mit an. |
| 1261 | Put the verified copy in place. | Die geprüfte Kopie an die Stelle der Datei setzen. |
| 1262 | Check the picture code. Copy the whole code from the picture you reviewed. | Prüfen Sie den Bildcode. Kopieren Sie den ganzen Code des Bildes, das Sie geprüft haben. |
| 1263 | {action} in {path} ({size} px, proposed {proposed}). | {action} in {path} ({size} px, Vorschlag: {proposed}). |
| 1264 | Enter the web address and code of the picture you reviewed. | Geben Sie die Webadresse und den Code des Bildes ein, das Sie geprüft haben. |
| 1265 | Check each file is still as the write left it. | Prüfen, ob jede Datei noch dem Stand nach dem Schreiben entspricht. |
| 1266 | Record the write in Activity. | Den Schreibvorgang unter „Aktivität“ festhalten. |
| 1267 | Record the Undo in Activity. | Die Rücknahme unter „Aktivität“ festhalten. |
| 1268 | The cover the file has now is the reviewed one: Full Auto leaves it as it is. | Das aktuelle Cover der Datei wurde geprüft. Vollautomatik lässt es unverändert. |
| 1269 | Selected cover: {selected} px. Embedded cover: {embedded} px after the size cap. | Ausgewähltes Cover: {selected} px. Eingebettetes Cover nach Größenbegrenzung: {embedded} px. |
| 1270 | The cover is {size} px, under the preferred {minimum} px: no larger cover was offered, so it is written and marked for a later upgrade. | Das Cover liegt mit {size} px unter den gewünschten {minimum} px. Da kein größeres angeboten wurde, wird es geschrieben und für einen späteren Austausch markiert. |
| 1271 |  The cover is a stand-in for an original that was not found, and is marked so a later check can look for one. |  Das Cover ersetzt ein nicht gefundenes Original. Es wird markiert, damit bei einer späteren Prüfung erneut nach dem Original gesucht werden kann. |
| 1272 | Check each file is exactly as it was in the preview. | Prüfen, ob jede Datei noch genau der Vorschau entspricht. |
| 1273 | Write the cover into a copy of the file and verify it. | Das Cover in eine Kopie der Datei schreiben und die Kopie prüfen. |
| 1274 | This title does not identify one release. Choose a cover for each track. | Dieser Titel bezeichnet keine eindeutige Veröffentlichung. Wählen Sie für jedes Stück ein Cover aus. |
| 1275 | Apply or clear the current cover preview before choosing another image. | Wenden Sie die aktuelle Covervorschau an oder löschen Sie sie, bevor Sie ein anderes Bild auswählen. |
| 1276 | The preview exceeds the cover cache. Review fewer albums at once. | Die Vorschau übersteigt den Cover-Zwischenspeicher. Prüfen Sie weniger Alben auf einmal. |
| 1277 | Cancelled.{kept} | Abgebrochen.{kept} |
| 1278 | The chosen cover changed. Review the current image again. | Das ausgewählte Cover hat sich geändert. Prüfen Sie das aktuelle Bild erneut. |
| 1279 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat kann zurzeit nicht in die Bibliothek schreiben. Versuchen Sie es gleich noch einmal. |
| 1280 | The file is empty. | Die Datei ist leer. |
| 1281 | This selection is limited to one file. | Diese Auswahl ist auf eine Datei beschränkt. |
| 1282 | Cover kept by your field policy (Fill only if empty). | Die Feldregel „Nur leere Felder ausfüllen“ erhält das Cover. |
| 1284 | The track already has this picture. | Der Titel enthält dieses Bild bereits. |
| 1285 | Review the current and new front covers before writing. | Vergleichen Sie das aktuelle und das neue Frontcover vor dem Schreiben. |
| 1286 | Select {count} tracks or fewer for one cover review. | Wählen Sie für eine Coverprüfung höchstens {count} Titel aus. |
| 1288 | An album and album artist are needed to share a cover. | Für ein gemeinsames Cover sind Album und Albuminterpret erforderlich. |
| 1289 | Cover kept by your field policy (Never change). | Die Feldregel „Nie ändern“ erhält das Cover. |
| 1290 | The checked tracks have no cover changes to write. | Für die markierten Titel gibt es keine Coveränderungen zu schreiben. |
| 1291 | The cover chosen for {name} was not applied. {reason} | Das für {name} ausgewählte Cover wurde nicht angewendet. {reason} |
| 1294 | The track's tags or embedded cover could not be read. | Die Tags oder das eingebettete Cover des Titels konnten nicht gelesen werden. |
| 1295 | This window is read-only while the background server writes. Take over writing to write the chosen cover. | Dieses Fenster ist schreibgeschützt, solange der Hintergrundserver schreibt. Übernehmen Sie das Schreiben, um das ausgewählte Cover zu schreiben. |
| 1296 | 1 · Preview ready. {n} track will get its reviewed cover.<br>2 · Preview ready. {n} tracks will get their reviewed cover. | 1 · Vorschau bereit. {n} Titel erhält sein geprüftes Cover.<br>2 · Vorschau bereit. {n} Titel erhalten ihr geprüftes Cover. |
| 1298 | The write access changed meanwhile. Look in Activity for this change. | Der Schreibzugriff hat inzwischen gewechselt. Sehen Sie unter „Aktivität“ nach dieser Änderung. |
| 1299 | Choose a JPEG or PNG file for the background server. This window is read-only while the background server writes. Take over writing to use another cover source. | Wählen Sie eine JPEG- oder PNG-Datei für den Hintergrundserver aus. Dieses Fenster ist schreibgeschützt, solange der Server schreibt. Übernehmen Sie das Schreiben, um eine andere Coverquelle zu verwenden. |
| 1300 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat kann zurzeit nicht in die Bibliothek schreiben. Versuchen Sie es gleich noch einmal. |
| 1302 | Write in batches; each file is read again and left alone if it changed. | In Gruppen schreiben. Jede Datei wird erneut gelesen und bei Änderungen ausgelassen. |
| 1304 | {n} tracks changed since the plan and are left out. | Seit der Planung geänderte und deshalb ausgelassene Titel: {n}. |
| 1305 | {n} changed since the preview and were left alone. | Seit der Vorschau geändert und deshalb ausgelassen: {n}. |
| 1307 | Go on from where the repair paused, with the same confirmation. | Die Korrektur mit derselben Bestätigung an der letzten Stelle fortsetzen. |
| 1308 | {n} left out (listed in Activity with their reasons). | Ausgelassen: {n}. Die Gründe finden Sie in „Aktivität“. |
| 1309 | The repair stopped: {message} | Korrektur angehalten: {message} |
| 1311 | The undo stopped: {message} | Wiederherstellung angehalten: {message} |
| 1312 | {n} could not be written. | Schreibfehler: {n}. |
| 1313 | {n} tracks were held by the genre order checks. | Bei der Prüfung der Genre-Reihenfolge zurückgestellte Titel: {n}. |
| 1314 | This track has a protected content label. | Dieser Titel hat eine geschützte Inhaltskennzeichnung. |
| 1315 | The existing genre rules hold this track. | Die geltenden Genreregeln lassen diesen Titel unverändert. |
| 1316 | Genres per track is set to One genre. | Für die Anzahl der Genres pro Titel ist ein einziges Genre festgelegt. |
| 1317 | Only the genre changes; every other tag, the file name and the audio stay. | Nur das Genre ändert sich. Alle anderen Tags, der Dateiname und das Audio bleiben unverändert. |
| 1320 | Backups need {size} GB in the recovery folder | Die Sicherungen benötigen {size} GB im Wiederherstellungsordner |
| 1322 | Nothing was written. | Es wurde nichts geschrieben. |
| 1323 | The rules would change a genre's letters or digits | Die Regeln würden Buchstaben oder Ziffern eines Genres ändern |
| 1324 | it holds {size} GB now | derzeit belegt: {size} GB |
| 1325 | Paused with {n} left. Choose Continue to repair those tracks. | Pausiert. Übrig: {n}. Wählen Sie „Fortsetzen“, um diese Titel zu korrigieren. |
| 1326 | Pausing after the batch being written; what was written stays. | Pause nach der laufenden Gruppe. Gespeicherte Änderungen bleiben erhalten. |
| 1327 | Record each batch in Activity. | Jede Gruppe unter „Aktivität“ festhalten. |
| 1332 | {file} left out: {reason} | {file} ausgelassen: {reason} |
| 1333 | And {n} more left out for their path. | Weitere wegen ihres Pfads ausgelassene Titel: {n}. |
| 1334 | Where the genres come from: {sources}. | Quellen der Genres: {sources}. |
| 1336 | End after the batch being written and forget the rest of the repair. BeatNeat asks first. | Nach Rückfrage die laufende Gruppe abschließen und den Rest der Korrektur verwerfen. |
| 1337 | If {provider} is enabled, wait for it to update after each batch. Record the result in Activity. | Wenn {provider} aktiviert ist, nach jeder Gruppe auf die Aktualisierung warten. Das Ergebnis steht unter Aktivität. |
| 1338 | Verify the recovery copies and restore the batch. | Die Wiederherstellungskopien prüfen und die Gruppe wiederherstellen. |
| 1339 | Save the playlist's full order and read it back. | Die vollständige Reihenfolge der Wiedergabeliste sichern und erneut lesen. |
| 1341 | Read each playlist again; one that changed since this preview is refused. | Jede Wiedergabeliste erneut lesen und seit der Vorschau geänderte Listen ablehnen. |
| 1342 | Undo puts each playlist back exactly in its saved order. | „Rückgängig“ bringt jede Wiedergabeliste genau in ihre gesicherte Reihenfolge zurück. |
| 1343 | Read each playlist; one changed in JRiver since is left alone. | Jede Wiedergabeliste lesen und seither in JRiver geänderte Listen unberührt lassen. |
| 1344 | Playlist edits wait until your JRiver build is verified on a real install. The preview shows what the repair would do; it can't be started yet. | Wiedergabelisten lassen sich erst bearbeiten, wenn Ihre JRiver-Version in einer echten Installation geprüft wurde. Die Vorschau zeigt die geplante Reparatur. Ein Start ist noch nicht möglich. |
| 1346 | Select a cover available to save. | Wählen Sie ein Cover aus, das gespeichert werden kann. |
| 1347 | Both pictures are needed. Preview again. | Beide Bilder sind erforderlich. Öffnen Sie die Vorschau erneut. |
| 1348 | The selection changed. Check the device again. | Die Auswahl hat sich geändert. Prüfen Sie das Gerät erneut. |
| 1350 | 1 · Ready to drop {n} cached cover from Kodi.<br>2 · Ready to drop {n} cached covers from Kodi. | 1 · {n} Cover kann aus dem Kodi-Zwischenspeicher entfernt werden.<br>2 · {n} Cover können aus dem Kodi-Zwischenspeicher entfernt werden. |
| 1351 | A cover or folder changed. Check the device again. | Ein Cover oder Ordner hat sich geändert. Prüfen Sie das Gerät erneut. |
| 1355 | Undo moves the picture to the recovery folder. | „Rückgängig“ verschiebt das Bild in den Wiederherstellungsordner. |
| 1356 | Undo the saved pictures together or one at a time in Activity. Undo moves matching pictures to the recovery folder. | Machen Sie die gespeicherten Bilder unter „Aktivität“ zusammen oder einzeln rückgängig. „Rückgängig“ verschiebt übereinstimmende Bilder in den Wiederherstellungsordner. |
| 1357 | 1 · Repair {n} confirmed playlist entry for {device}.<br>2 · Repair {n} confirmed playlist entries for {device}. | 1 · {n} bestätigten Wiedergabelisteneintrag für {device} reparieren.<br>2 · {n} bestätigte Wiedergabelisteneinträge für {device} reparieren. |
| 1358 | Undo restores the verified original picture. | „Rückgängig“ stellt das geprüfte Originalbild wieder her. |
| 1359 | Undo restores the verified original playlist bytes. | „Rückgängig“ stellt die geprüften Originaldaten der Wiedergabelisten wieder her. |
| 1360 | Save new pictures here first. For earlier saves, use Kodi's Update library. | Speichern Sie hier zuerst neue Bilder. Verwenden Sie für früher gespeicherte Bilder „Bibliothek aktualisieren“ in Kodi. |
| 1361 | 1 · Save {n} new cover in the listed folders.<br>2 · Save {n} new covers in the listed folders. | 1 · {n} neues Cover in den aufgeführten Ordnern speichern.<br>2 · {n} neue Cover in den aufgeführten Ordnern speichern. |
| 1362 | The saved folders changed. Check the device again. | Die gespeicherten Ordner haben sich geändert. Prüfen Sie das Gerät erneut. |
| 1364 | 1 · Ask {device} to scan {n} folder for new album pictures.<br>2 · Ask {device} to scan {n} folders for new album pictures. | 1 · {device} soll in {n} Ordner nach neuen Albumcovern suchen.<br>2 · {device} soll in {n} Ordnern nach neuen Albumcovern suchen. |
| 1365 | Select one replacement at a time, on its own. | Wählen Sie jeweils nur ein zu ersetzendes Cover aus. |
| 1367 | This restores the original playlist entries from the verified copies. | Die ursprünglichen Wiedergabelisteneinträge werden aus den geprüften Kopien wiederhergestellt. |
| 1368 | The cover confirmations are not unique. Preview again. | Die Cover-Bestätigungen sind nicht eindeutig. Öffnen Sie die Vorschau erneut. |
| 1369 | Verify the picture still matches the one written. | Prüfen, ob das Bild noch mit dem gespeicherten Bild übereinstimmt. |
| 1370 | Wait for Kodi to finish any current scan. Scan one folder at a time. | Warten, bis Kodi den laufenden Scan abgeschlossen hat. Die Ordner einzeln einlesen. |
| 1371 | Looks for every file of your backup copies (the mirror folders in Settings) in your library, and says what happened to each one that is missing, changed or empty. The check only reads. A file that BeatNeat still keeps in its recovery folder can be restored after a preview. A restore has its own Undo. | Sucht jede Datei Ihrer Sicherungskopien (die Spiegelordner in den Einstellungen) in Ihrer Bibliothek und zeigt, was mit jeder geschehen ist, die fehlt, geändert oder leer ist. Die Prüfung liest nur. Eine Datei, die BeatNeat noch in seinem Wiederherstellungsordner hat, lässt sich nach einer Vorschau wiederherstellen. Eine Wiederherstellung hat ihr eigenes „Rückgängig“. |
| 1372 | Read each file again, and check that it is still as before the write and that nothing newer was decided about it. | Jede Datei erneut lesen und prüfen, dass sie noch so ist wie vor dem Schreiben und dass nichts Neueres über sie entschieden wurde. |
| 1374 | No approval was given back; each file has its reason. | Keine Freigabe wurde wiederhergestellt. Den Grund finden Sie bei jeder Datei. |
| 1375 | In earlier versions, a Bulk Apply that stopped part-way put every file it had written back from its backup, but left the files' approvals marked as used: Review showed them as applied and no longer offered them. This tool finds those files and gives their approvals back. No file is written; Undo marks them as used again. | Wenn „Stapel anwenden“ in früheren Versionen mittendrin stehen blieb, wurde jede schon geschriebene Datei aus ihrer Sicherung zurückgelegt. Die Freigaben der Dateien blieben aber als verwendet markiert: „Prüfen“ zeigte sie als angewendet und bot sie nicht mehr an. Dieses Werkzeug findet diese Dateien und stellt ihre Freigaben wieder her. Es wird keine Datei geschrieben. „Rückgängig“ markiert die Freigaben wieder als verwendet. |
| 1376 | nothing qualifies now | derzeit kommt keine Datei infrage |
| 1377 | 1 · Preview ready: {n} approval would be given back. Give back… asks once; no file is written.<br>2 · Preview ready: {n} approvals would be given back. Give back… asks once; no file is written. | 1 · Vorschau bereit. {n} Freigabe würde wiederhergestellt. „Wiederherstellen…“ fragt einmal nach. Keine Datei wird geschrieben.<br>2 · Vorschau bereit. {n} Freigaben würden wiederhergestellt. „Wiederherstellen…“ fragt einmal nach. Keine Datei wird geschrieben. |
| 1378 | Nothing to give back · {reason} | Keine Freigabe wiederherstellbar · {reason} |
| 1379 | Record how each approval was marked before, so Undo can put it back. | Festhalten, wie jede Freigabe vorher markiert war, damit „Rückgängig“ das wiederherstellen kann. |
| 1380 | 1 · The {n} approval given back are marked as used again, and each file's record gets back exactly what it held before. No file is written.<br>2 · The {n} approvals given back are marked as used again, and each file's record gets back exactly what it held before. No file is written. | 1 · Die {n} wiederhergestellte Freigabe wird erneut als verwendet markiert. Der Dateieintrag erhält exakt seine früheren Werte zurück. Keine Datei wird geschrieben.<br>2 · Die {n} wiederhergestellten Freigaben werden erneut als verwendet markiert. Jeder Dateieintrag erhält exakt seine früheren Werte zurück. Keine Datei wird geschrieben. |
| 1381 | Select its approved proposal again and give the file its approved state. | Den freigegebenen Vorschlag erneut auswählen und die Datei wieder als freigegeben markieren. |
| 1383 | Nothing to give back: tick the files to give back. | Keine Freigabe ausgewählt. Markieren Sie die Dateien, deren Freigaben Sie wiederherstellen möchten. |
| 1384 | Whether an approval was given back is not known. Undo reverses it. | Ob eine Freigabe wiederhergestellt wurde, ist unklar. „Rückgängig machen“ nimmt die Änderung zurück. |
| 1385 | Check each file, its record and its decisions are still as the give-back left them; one that changed stays as it is. | Prüfen, ob jede Datei, ihr Eintrag und ihre Entscheidungen seit der Wiederherstellung unverändert sind. Geänderte Einträge bleiben, wie sie sind. |
| 1386 | Mark each approval as it was before. | Jede Freigabe wieder so markieren wie vorher. |
| 1387 | The Library file is empty (0 bytes); the mirror copy has its bytes | Die Datei in der Bibliothek ist leer (0 Byte). Die Kopie im Spiegelordner enthält die Daten. |
| 1388 | Removed as a poorer duplicate; the copy it kept is in the Library | Als schlechteres Duplikat entfernt. Die behaltene Kopie ist in der Bibliothek. |
| 1389 | The app saw this file, and no removal or move is recorded | Die App hat diese Datei erfasst. Es ist weder ein Entfernen noch ein Verschieben verzeichnet. |
| 1390 | Its approved proposal is no longer stored. | Der freigegebene Vorschlag ist nicht mehr gespeichert. |
| 1391 | Its record or its approval changed since the preview, so its approval was not given back. | Der Eintrag oder die Freigabe hat sich seit der Vorschau geändert. Die Freigabe wurde daher nicht wiederhergestellt. |
| 1392 | BeatNeat has no exact record of the file this approval was written for, so nothing proves that the file is unchanged. Approve it again in Review. | BeatNeat hat keine genauen Angaben zu der Datei, für die diese Freigabe geschrieben wurde. Deshalb ist nicht nachweisbar, dass die Datei unverändert ist. Geben Sie sie in „Prüfen“ erneut frei. |
| 1393 | The file changed since its write was put back. | Die Datei hat sich seit der Wiederherstellung geändert. |
| 1394 | The file changed since the preview, so its approval was not given back. | Die Datei hat sich seit der Vorschau geändert. Die Freigabe wurde daher nicht wiederhergestellt. |
| 1395 | Its audio has no fingerprint of its own, so its state before the write cannot be rebuilt exactly. Identify it again from the Library. | Das Audio hat keinen eigenen Fingerabdruck. Der Zustand vor dem Schreiben lässt sich daher nicht exakt wiederherstellen. Identifizieren Sie die Datei erneut in der Bibliothek. |
| 1396 | The file was fingerprinted again since, with another result. | Eine erneute Berechnung des Fingerabdrucks ergab ein anderes Ergebnis. |
| 1397 | File no longer in the library: It was removed from the library (its record is marked unavailable). | Datei nicht mehr in der Bibliothek. Sie wurde entfernt und ihr Eintrag als nicht verfügbar markiert. |
| 1398 | The Bulk Apply that put it back kept its approval itself, so there is nothing to give back. | „Stapel anwenden“ hat sie zurückgelegt und ihre Freigabe dabei selbst erhalten. Es gibt also nichts wiederherzustellen. |
| 1399 | File no longer in the library: The file is not on disk any more. | Datei nicht mehr in der Bibliothek. Sie ist nicht mehr auf dem Datenträger vorhanden. |
| 1400 | The file is no longer at the path its write was put back to, or left it since. | Die Datei ist nicht mehr am Wiederherstellungspfad oder hat ihn zwischenzeitlich verlassen. |
| 1401 | A newer decision exists for this file, so its earlier approval is not brought back. | Für diese Datei liegt eine neuere Entscheidung vor. Die frühere Freigabe wird daher nicht wiederhergestellt. |
| 1402 | The file cannot be read now, or its last scan could not read it. Scan it again first. | Die Datei ist jetzt oder war beim letzten Einlesen nicht lesbar. Lesen Sie sie zuerst erneut ein. |
| 1403 | File no longer in the library: Its record is no longer in the database. | Datei nicht mehr in der Bibliothek. Ihr Eintrag fehlt in der Datenbank. |
| 1404 | A repair of the file was undone too, and nothing proves that this Apply made and undid it. Approve it again in Review. | Auch eine Reparatur der Datei wurde rückgängig gemacht, und es ist nicht nachweisbar, dass dieses Anwenden sie ausgeführt und rückgängig gemacht hat. Geben Sie die Datei in „Prüfen“ erneut frei. |
| 1405 | The research its approval came from is no longer stored. | Die Recherche zur Freigabe ist nicht mehr gespeichert. |
| 1406 | The file was researched again since its write was put back; decide its new proposal in Review. | Seit der Wiederherstellung wurde erneut für die Datei recherchiert. Entscheiden Sie in der Prüfung über den neuen Vorschlag. |
| 1407 | Its write was undone on request with Undo, not put back by a failed Apply. Approve it again in Review if you still want it. | Das Schreiben wurde auf Wunsch rückgängig gemacht. Es lag kein fehlgeschlagenes Anwenden vor. Geben Sie die Datei bei Bedarf in der Prüfung erneut frei. |
| 1408 | The file was written, or a write of it was started, since its write was put back. | Seit der Wiederherstellung wurde die Datei erneut geschrieben oder ein Schreibvorgang gestartet. |
| 1409 | Move each copy back to its path and verify it. | Jede Kopie an ihren Pfad zurückverschieben und prüfen. |
| 1410 | nothing can be restored now | derzeit kann nichts wiederhergestellt werden |
| 1411 | 1 · Preview ready: {n} file would be restored. Apply… asks once before anything moves.<br>2 · Preview ready: {n} files would be restored. Apply… asks once before anything moves. | 1 · Vorschau bereit. {n} Datei würde wiederhergestellt. „Anwenden…“ fragt einmal nach, bevor etwas verschoben wird.<br>2 · Vorschau bereit. {n} Dateien würden wiederhergestellt. „Anwenden…“ fragt einmal nach, bevor etwas verschoben wird. |
| 1412 | Nothing to restore · {reason} | Nichts wiederherzustellen · {reason} |
| 1413 | Scan the restored folders and synchronize them with Plex. | Die wiederhergestellten Ordner einlesen und mit Plex synchronisieren. |
| 1414 | Nothing to restore: tick files with a recovery copy. | Nichts zum Wiederherstellen ausgewählt. Markieren Sie Dateien mit einer Wiederherstellungskopie. |
| 1415 | The sidecar choice changed. Preview it again before writing. | Die Auswahl der Begleitdatei hat sich geändert. Öffnen Sie vor dem Schreiben erneut die Vorschau. |
| 1416 | Check that the scanned folder and destination still match the preview. | Prüfen, ob der eingelesene Ordner und das Ziel noch der Vorschau entsprechen. |
| 1417 | Preview a new sidecar before writing it. | Prüfen Sie die neue Begleitdatei vor dem Schreiben in der Vorschau. |
| 1418 | The sidecar preview could not be read. Preview it again. | Die Vorschau der Begleitdatei konnte nicht gelesen werden. Öffnen Sie sie erneut. |
| 1420 | Review the fields and destination. Writing this sidecar can be undone. | Prüfen Sie die Felder und das Ziel. Sie können das Schreiben der Begleitdatei rückgängig machen. |
| 1421 | Plex reads local NFO files from 1.43.5, but doesn't promise to import every field. BeatNeat writes the fields documented for this format. | Ab Version 1.43.5 liest Plex lokale NFO-Dateien, übernimmt aber möglicherweise nicht alle Felder. BeatNeat schreibt die für dieses Format dokumentierten Felder. |
| 1422 | Use Undo here or in Activity to reverse this write. | Machen Sie diesen Schreibvorgang hier oder unter „Aktivität“ rückgängig. |
| 1423 | Sidecar Undo complete. The written file is in recovery. | Schreiben der Begleitdatei rückgängig gemacht. Die geschriebene Datei ist zur Wiederherstellung gesichert. |
| 1424 | The sidecar operation returned an unexpected response. | Die Aktion für die Begleitdatei hat eine unerwartete Antwort geliefert. |
| 1425 | Write the exact XML and verify the resulting sidecar. | Den genauen XML-Inhalt schreiben und die erstellte Begleitdatei prüfen. |
| 1427 | Create this sidecar and verify the written file. | Diese Begleitdatei erstellen und die geschriebene Datei prüfen. |
| 1428 | Merge {quantity} into {key} | {quantity} mit {key} zusammenführen |
| 1429 | Not merged ({code}): {detail} | Nicht zusammengeführt ({code}): {detail} |
| 1430 | re-file {tracks} by their tags | anhand der Tags neu zuordnen: {tracks} |
| 1431 | remove the agent match | Agentenzuordnung entfernen |
| 1432 | Not repaired ({code}): {detail} | Nicht repariert ({code}): {detail} |
| 1433 | then the title is set to {title} | anschließend Titel auf {title} setzen |
| 1434 | spelling left for review ({code}): {detail} | Schreibweise zur Prüfung vorgemerkt ({code}): {detail} |
| 1435 | Keep separate: {reasons} | Getrennt lassen: {reasons} |
| 1436 | set the title to {title} | Titel auf {title} setzen |
| 1437 | {title} ({key}) stays: {code} | {title} ({key}) bleibt erhalten: {code} |
| 1438 | 1. remove the online agent match (it names another act) | 1. Zuordnung des Online-Agenten entfernen (sie nennt einen anderen Interpreten) |
| 1439 | Read each group again from Plex and check it is as the preview found it. | Jede Gruppe erneut aus Plex lesen und mit dem Stand der Vorschau vergleichen. |
| 1440 | 1 · Preview ready: {n} group would merge in Plex. Apply… asks once first.<br>2 · Preview ready: {n} groups would merge in Plex. Apply… asks once first. | 1 · Vorschau bereit. In Plex würde {n} Gruppe zusammengeführt. „Anwenden…“ fragt einmal nach.<br>2 · Vorschau bereit. In Plex würden {n} Gruppen zusammengeführt. „Anwenden…“ fragt einmal nach. |
| 1443 | Read Plex again to verify each item, and record the repair so Undo can put it back. | Jeden Eintrag erneut aus Plex lesen und prüfen. Die Reparatur protokollieren, damit sie sich rückgängig machen lässt. |
| 1444 | The confirmation lists the first {limit}; Results lists them all. | Die Bestätigung zeigt die ersten {limit} Einträge. Unter „Ergebnisse“ sehen Sie alle. |
| 1445 | No checked duplicate item can be merged here. | Hier lässt sich keiner der markierten doppelten Einträge zusammenführen. |
| 1446 | Read Plex again to check each merge, and record it in Activity. | Plex erneut lesen, um jede Zusammenführung zu prüfen, und sie unter „Aktivität“ festhalten. |
| 1448 | Read each artist's items again and check they are as the plan found them. | Die Einträge jedes Interpreten erneut lesen und mit dem Stand bei der Planung vergleichen. |
| 1452 | 1 · Preview ready: {n} artist would change in Plex. Apply… asks once first.<br>2 · Preview ready: {n} artists would change in Plex. Apply… asks once first. | 1 · Vorschau bereit. In Plex würde sich {n} Interpret ändern. „Anwenden…“ fragt einmal nach.<br>2 · Vorschau bereit. In Plex würden sich {n} Interpreten ändern. „Anwenden…“ fragt einmal nach. |
| 1454 | Re-file other acts' tracks by their tags. | Titel anderer Interpreten anhand ihrer Tags neu zuordnen. |
| 1456 | No checked group can be consolidated. | Keine der markierten Gruppen lässt sich zusammenführen. |
| 1457 | Record the Undo in Activity. | Die Rücknahme unter „Aktivität“ festhalten. |
| 1458 | Put back its title, lock and agent match, and verify it. | Titel, Sperre und Agentenzuordnung wiederherstellen und prüfen. |
| 1459 | Read each item again and check it is as the repair left it. | Jeden Eintrag erneut lesen und mit dem Stand nach der Reparatur vergleichen. |
| 1460 | Remove an agent match that names another act, then set and lock the title. | Die Agentenzuordnung zu einem anderen Interpreten entfernen, dann den Titel festlegen und sperren. |
| 1461 | File each batch's tracks under Various Artists through the Plex sync. | Die Titel jedes Durchgangs über die Plex-Synchronisierung „Various Artists“ zuordnen. |
| 1462 | Read Plex again to check each track, and record each one in Activity. | Plex erneut lesen, um jeden Titel zu prüfen, und jeden unter „Aktivität“ festhalten. |
| 1463 | {tracks} of {albums} are filed under Various Artists in Plex, in {batches} with {pause} s between them. {note} | Plex ordnet „Various Artists“ folgende Inhalte zu: {tracks} aus {albums}. Die Verarbeitung erfolgt in {batches} mit jeweils {pause} s Pause. {note} |
| 1464 | Read each item again and check that it is as the check found it. | Jeden Eintrag erneut lesen und mit dem Stand der Prüfung vergleichen. |
| 1465 | No request sent. Check the selected changes and folder mappings. | Keine Anfrage gesendet. Prüfen Sie die ausgewählten Änderungen und Ordnerzuordnungen. |
| 1466 | JRiver's changes join its waiting changes for an exact preview. | Die Änderungen für JRiver werden für eine genaue Vorschau zu den ausstehenden Änderungen hinzugefügt. |
| 1467 | Kodi's changes join its waiting changes for an exact preview. | Die Änderungen für Kodi werden für eine genaue Vorschau zu den ausstehenden Änderungen hinzugefügt. |
| 1468 | 1 · Left out {n} receipt without verified changes.<br>2 · Left out {n} receipts without verified changes. | 1 · {n} Beleg ohne geprüfte Änderungen ausgelassen.<br>2 · {n} Belege ohne geprüfte Änderungen ausgelassen. |
| 1469 | Navidrome reads the changes with its next scan. | Navidrome liest die Änderungen beim nächsten Scan ein. |
| 1470 | No checked receipts match your server mappings. | Keiner der ausgewählten Belege passt zu Ihren Serverzuordnungen. |
| 1471 | 1 · Left out {n} change outside the server mappings.<br>2 · Left out {n} changes outside the server mappings. | 1 · {n} Änderung ohne Serverzuordnung ausgelassen.<br>2 · {n} Änderungen ohne Serverzuordnung ausgelassen. |
| 1472 | 1 · Ready to send {n} refresh request to {targets}.<br>2 · Ready to send {n} refresh requests to {targets}. | 1 · {n} Aktualisierungsanfrage an {targets} ist versandbereit.<br>2 · {n} Aktualisierungsanfragen an {targets} sind versandbereit. |
| 1473 | 1 · {count} of {total} changes match a server mapping across {n} local folder in the selected receipts. Music files stay as they are.<br>2 · {count} of {total} changes match a server mapping across {n} local folders in the selected receipts. Music files stay as they are. | 1 · Ausgewählte Belege für {n} lokalen Ordner. Änderungen mit Serverzuordnung: {count} von {total}. Musikdateien bleiben unverändert.<br>2 · Ausgewählte Belege für {n} lokale Ordner. Änderungen mit Serverzuordnung: {count} von {total}. Musikdateien bleiben unverändert. |
| 1475 | Re-add the removed tracks at their original playlist positions. | Die entfernten Titel an ihren ursprünglichen Positionen in der Wiedergabeliste wieder einfügen. |
| 1476 | Check the last recorded order and verify each restored position. | Die zuletzt protokollierte Reihenfolge und jede wiederhergestellte Position prüfen. |
| 1482 | Choose the value this row uses. Your choice is saved at once; files change only after Preview and Apply. | Wählen Sie den Wert für diese Zeile. Ihre Wahl wird sofort gespeichert; Dateien ändern sich erst nach „Vorschau“ und „Anwenden“. |
| 1483 | Apply cancelled · nothing was written. | Anwenden abgebrochen · es wurde nichts geschrieben. |
| 1484 | Preview the chosen changes before applying them. | Sehen Sie sich die gewählten Änderungen vor dem Anwenden in der Vorschau an. |
| 1485 | Write the previewed changes; one confirmation follows. | Schreibt die Änderungen aus der Vorschau nach einmaliger Bestätigung. |
| 1486 | Cancel did not finish: {detail} | Der Abbruch ist fehlgeschlagen – {detail} |
| 1487 | Cancel after the current group (it asks first): nothing more is written. | Bricht nach der aktuellen Gruppe ab. Sie werden vorher gefragt. Danach wird nichts mehr geschrieben. |
| 1488 | Cancel after the current step (it asks first): nothing more is written. | Bricht nach dem aktuellen Schritt ab. Sie werden vorher gefragt. Danach wird nichts mehr geschrieben. |
| 1489 | Cancelled · nothing was changed. | Abgebrochen · nichts geändert. |
| 1490 | Cancelled · {message} | Abgebrochen · {message} |
| 1491 | Continue the exact confirmed changes. | Setzt genau die bestätigten Änderungen fort. |
| 1492 | Continue at the next picture while confirmation is valid. | Setzt beim nächsten Bild fort, solange die Bestätigung gültig ist. |
| 1493 | The action did not finish: {detail} Nothing was written. | Aktion nicht abgeschlossen – {detail} Es wurde nichts geschrieben. |
| 1494 | Apply did not finish: {detail} | Anwenden nicht abgeschlossen – {detail} |
| 1495 | Saving your choice did not finish: {detail} Nothing was written. | Auswahl nicht gespeichert – {detail} Es wurde nichts geschrieben. |
| 1496 | The preview did not finish: {detail} Nothing was written. | Vorschau nicht abgeschlossen – {detail} Es wurde nichts geschrieben. |
| 1497 | The step did not finish: {detail} | Schritt nicht abgeschlossen – {detail} |
| 1498 | Undo did not finish: {detail} | Wiederherstellung nicht abgeschlossen – {detail} |
| 1499 | The write did not finish: {detail} | Schreibvorgang nicht abgeschlossen – {detail} |
| 1500 | This step can't hold part-way: Cancel ends it at its next safe point. | Dieser Schritt lässt sich nicht pausieren. „Abbrechen“ beendet ihn, sobald das sicher möglich ist. |
| 1501 | There is no finished change to undo here. | Es gibt keine abgeschlossene Änderung, die Sie rückgängig machen können. |
| 1502 | Pause before the next picture. Continue checks the confirmation again. | Pausiert vor dem nächsten Bild. „Fortsetzen“ prüft die Bestätigung erneut. |
| 1503 | The preview changed during confirmation · preview again. | Die Vorschau hat sich während der Bestätigung geändert. Rufen Sie sie erneut auf. |
| 1504 | Choose changes to preview first. | Wählen Sie zuerst die Änderungen für die Vorschau aus. |
| 1505 | Preview the chosen changes first; Apply stays off until a preview has run. | Rufen Sie zuerst die Vorschau der ausgewählten Änderungen auf. Erst dann ist „Anwenden“ verfügbar. |
| 1506 | Run the previewed request. Music files stay as they are. | Führt die Anfrage aus der Vorschau aus. Musikdateien bleiben unverändert. |
| 1507 | the choice changed: preview again | Auswahl geändert – Vorschau erneut aufrufen |
| 1508 | the filters changed: preview again | Filter geändert – Vorschau erneut aufrufen |
| 1509 | the options changed: preview again | Optionen geändert – Vorschau erneut aufrufen |
| 1510 | The choice changed since the preview · preview again. | Die Auswahl hat sich geändert. Rufen Sie die Vorschau erneut auf. |
| 1511 | The filters changed since the preview · preview again. | Die Filter haben sich geändert. Rufen Sie die Vorschau erneut auf. |
| 1512 | The options changed since the preview · preview again. | Die Optionen haben sich geändert. Rufen Sie die Vorschau erneut auf. |
| 1513 | The selected Undo changed. Review the current result before undoing it. | Die ausgewählte Wiederherstellung hat sich geändert. Prüfen Sie das aktuelle Ergebnis, bevor Sie die Änderung rückgängig machen. |
| 1514 | Undo cancelled · nothing changed. | Rückgängig machen abgebrochen · nichts geändert. |
| 1515 | {name} is still writing; a write is never cut off | „{name}“ schreibt noch. Ein Schreibvorgang wird nie unterbrochen |
| 1516 | File every split Various Artists album under Various Artists in Plex, in batches. It plans first and asks before Plex changes; media files never change. | Ordnet alle aufgeteilten Alben von „Various Artists“ in Plex gruppenweise diesem Namen zu. Sie bestätigen nach der Vorschau, bevor Plex geändert wird. Mediendateien bleiben unverändert. |
| 1517 | Plex can show an artist under another spelling, file another act's tracks under it, or list one artist twice. This tool compares every Plex artist item with its tracks' tags, sets the artist's spelling as the item's title (locked), removes an agent match that names another act, re-files other acts' tracks, and merges duplicate items. Only Plex changes; media files never change. | Plex kann Interpreten unter abweichenden Namen führen, ihnen fremde Titel zuordnen oder sie doppelt auflisten. Dieses Werkzeug vergleicht jeden Eintrag mit den Tags seiner Titel. Es übernimmt die Schreibweise als gesperrten Namen, löst falsche Zuordnungen des Metadatenagenten, ordnet fremde Titel neu zu und führt Duplikate zusammen. Nur Plex ändert sich. Mediendateien bleiben unverändert. |
| 1518 | Allow a preview of replacement. The exact original bytes are saved for Undo. | Erlaubt eine Vorschau des Ersetzens. Für die Wiederherstellung wird das Original bytegenau gesichert. |
| 1519 | Give the places removed duplicate copies left in JRiver's static playlists to the kept copies, at the same positions, after an exact preview. | Ersetzt in statischen JRiver-Wiedergabelisten die entfernten Duplikate durch die behaltenen Kopien an denselben Positionen. Sie sehen vorher eine genaue Vorschau. |
| 1520 | Use the saved album picture as the shared cover in its folder. For artist.jpg, choose Artist images &gt; Kodi artist picture. | Verwendet das gespeicherte Albumbild als gemeinsames Cover im Albumordner. Für artist.jpg wählen Sie „Interpretenbilder &gt; Kodi-Interpretenbild“. |
| 1521 | Refresh cached covers for a replacement. For a new picture, Kodi must scan the folder. | Aktualisiert den Zwischenspeicher nach einem Coverwechsel. Bei neuen Bildern muss Kodi den Ordner einlesen. |
| 1522 | Repair saved playlist entries that still point to a moved library file. | Repariert gespeicherte Einträge in Wiedergabelisten, die noch auf den alten Pfad einer verschobenen Bibliotheksdatei verweisen. |
| 1523 | File whole folder albums of up to 50 tracks under Various Artists in Plex. It plans first and asks before Plex changes; media files never change. | Ordnet vollständige Ordneralben mit bis zu 50 Titeln in Plex „Various Artists“ zu. Vor der Änderung sehen Sie eine Vorschau und werden um Bestätigung gebeten. Mediendateien bleiben unverändert. |
| 1524 | Write one artist or album sidecar from a scanned track. Plex reads local NFO files from 1.43.5, but doesn't promise to import every field. BeatNeat writes the fields documented for this format. | Erstellt aus einem eingelesenen Titel eine NFO-Begleitdatei für den Interpreten oder das Album. Ab Version 1.43.5 liest Plex lokale NFO-Dateien, übernimmt aber nicht unbedingt alle Felder. BeatNeat schreibt die für dieses Format dokumentierten Felder. |
| 1525 | Preview a scratch playlist check and confirm it separately. | Zeigt die Prüfung mit einer temporären Wiedergabeliste vorab. Sie bestätigen sie gesondert. |
| 1534 | Compare the current scope again before synchronizing. | Vergleichen Sie die aktuelle Auswahl vor dem Synchronisieren erneut. |
| 1539 | Another Plex sync is active. Wait for its current request to end. | Eine andere Plex-Synchronisierung läuft bereits. Warten Sie, bis ihre aktuelle Anfrage beendet ist. |
| 1541 | The preview or the write access changed meanwhile. Compare the scope again. | Die Vorschau oder der Schreibzugriff hat sich inzwischen geändert. Vergleichen Sie den Umfang erneut. |
| 1543 | Safe Mode blocks requests to Plex. | Der abgesicherte Modus blockiert Anfragen an Plex. |
| 1546 | The Plex setup or the write access changed meanwhile. Compare the scope again. | Die Plex-Einrichtung oder der Schreibzugriff hat sich inzwischen geändert. Vergleichen Sie den Umfang erneut. |
| 1601 | Create playlist in Plex | Wiedergabeliste in Plex erstellen |
| 1602 | Create it with the {tracks} songs that were found | Mit den {tracks} gefundenen Titeln erstellen |
| 1603 | The M3U file, songs and existing Plex playlists stay unchanged. | Die M3U-Datei, Titel und vorhandenen Plex-Wiedergabelisten bleiben unverändert. |
| 1604 | Undo removes an unchanged new playlist. If you added songs, it keeps the list and removes only the entries BeatNeat confirmed it added. | Beim Rückgängigmachen wird die neue Wiedergabeliste entfernt, wenn sie unverändert ist. Wenn Sie Titel hinzugefügt haben, bleibt die Liste erhalten. BeatNeat entfernt nur die Einträge, die es nachweislich selbst hinzugefügt hat. |
| 1605 | Remove this new Plex playlist? | Diese neue Plex-Wiedergabeliste entfernen? |
| 1606 | Plex stopped before verification. Check the new playlist and use Undo if needed. | Plex hat vor der Prüfung angehalten. Prüfen Sie die neue Wiedergabeliste und machen Sie den Vorgang bei Bedarf rückgängig. |
| 1607 | Tick the box to go on without the {lines} skipped lines. | Kreuzen Sie das Kästchen an, um ohne die {lines} ausgelassenen Zeilen fortzufahren. |
| 1622 | Use this saved version for future comparisons? BeatNeat will check it again. Only the record changes. | Diese Fassung für künftige Vergleiche verwenden? BeatNeat prüft sie erneut. Nur der Eintrag ändert sich. |
| 1634 | Keep the list and close this change | Liste behalten und Änderung abschließen |
| 1635 | BeatNeat stops tracking this unfinished change. The playlist stays in Plex as it is now. You can't undo it here afterwards. | BeatNeat verfolgt diese unvollständige Änderung nicht weiter. Die Wiedergabeliste bleibt in Plex, wie sie jetzt ist. Sie können die Änderung hier danach nicht mehr rückgängig machen. |
| 1656 | Only the tags or the cover changed. That is normal after a save. BeatNeat can't tell a damaged tag from a changed one. | Nur die Tags oder das Cover haben sich geändert. Das ist nach dem Speichern normal. BeatNeat kann einen beschädigten Tag nicht von einem geänderten unterscheiden. |
| 1657 | Needs a look: the sound changed with a save | Bitte prüfen: Beim Speichern hat sich der Ton geändert |
| 1658 | Tags or cover changed | Tags oder Cover geändert |
| 1659 | Sound changed on save | Ton beim Speichern geändert |
| 1660 | 1 · The sound changed in {n} saved file<br>2 · The sound changed in {n} saved files | 1 · Der Ton hat sich in {n} gespeicherten Datei geändert<br>2 · Der Ton hat sich in {n} gespeicherten Dateien geändert |
| 1661 | Use the present files from now on | Ab jetzt die aktuellen Dateien verwenden |
| 1663 | BeatNeat will read each file again. Files that need a look keep their earlier records. Your music stays untouched. | BeatNeat liest jede Datei erneut. Bei Dateien, die Sie prüfen sollten, bleibt der frühere Eintrag erhalten. Ihre Musik bleibt unverändert. |
| 1667 | BeatNeat could not record the sound separately. It can compare the whole file. | BeatNeat konnte den Ton nicht getrennt erfassen. Die ganze Datei lässt sich vergleichen. |
| 1668 | BeatNeat could not check this file again. The earlier finding still stands. | BeatNeat konnte diese Datei nicht erneut prüfen. Der frühere Befund bleibt bestehen. |
| 1669 | 1 · {n} file is no longer in the Library.<br>2 · {n} files are no longer in the Library. | 1 · {n} Datei ist nicht mehr in der Bibliothek.<br>2 · {n} Dateien sind nicht mehr in der Bibliothek. |
| 1670 | 1 · BeatNeat checked {n} changed file again at the end.<br>2 · BeatNeat checked {n} changed files again at the end. | 1 · BeatNeat hat am Ende {n} geänderte Datei erneut geprüft.<br>2 · BeatNeat hat am Ende {n} geänderte Dateien erneut geprüft. |
| 1690 | The sound could be read before and can't be read now. | Der Ton war vorher lesbar und kann jetzt nicht mehr gelesen werden. |
| 1691 | The file is smaller. BeatNeat can't separate the sound from the tags. | Die Datei ist kleiner. BeatNeat kann den Ton nicht von den Tags trennen. |
| 1692 | Sound unreadable | Ton nicht lesbar |
| 1693 | Smaller file | Kleinere Datei |
| 1694 | 1 · {n} file needs a look<br>2 · {n} files need a look | 1 · {n} Datei muss geprüft werden<br>2 · {n} Dateien müssen geprüft werden |
| 1695 | The Library database is busy. Choose Continue to try again. | Die Datenbank der Bibliothek ist belegt. Wählen Sie Weiter, um es erneut zu versuchen. |
| 1696 | 1 · {n} file no longer matches the selection.<br>2 · {n} files no longer match the selection. | 1 · {n} Datei passt nicht mehr zur Auswahl.<br>2 · {n} Dateien passen nicht mehr zur Auswahl. |
| 1705 | The list is being saved. | Die Liste wird gespeichert. |
| 1706 | A check is running. Pause or cancel it first. | Eine Prüfung läuft. Pausieren Sie sie zuerst oder brechen Sie sie ab. |
| 1707 | Continue or cancel the earlier check first. | Setzen Sie zuerst die frühere Prüfung fort oder brechen Sie sie ab. |
| 1708 | The page is still reading the saved results. | Die Seite liest noch die gespeicherten Ergebnisse. |
| 2100 | Add your music folder first. | Fügen Sie zuerst Ihren Musikordner hinzu. |
| 2234 | Stop asking about this song while Plex lists it under this artist. No file and nothing in Plex changes. | Fragt nicht mehr nach diesem Titel, solange Plex ihn unter diesem Interpreten führt. Keine Datei und nichts in Plex ändert sich. |
| 2235 | Keeping Plex's artist needs write access to the library. | Um den Interpreten aus Plex beizubehalten, ist Schreibzugriff auf die Bibliothek nötig. |
| 2237 | Not started · this song no longer needs you | Nicht gestartet · dieser Titel braucht Sie nicht mehr |
| 2238 | Not started · Plex's artist is no longer kept for this song | Nicht gestartet · der Interpret aus Plex wird für diesen Titel nicht mehr beibehalten |
| 2251 | Undo on this page, or later in Activity, puts the original back from the recovery folder. | „Rückgängig“ auf dieser Seite oder später unter „Aktivität“ holt das Original aus dem Wiederherstellungsordner zurück. |
| 2700 | The older songs of this series stay as they are. All journal entries lists them. | Die älteren Titel dieser Serie bleiben, wie sie sind. Sie stehen unter „Alle Protokolleinträge“. |
| 2701 | Undo takes back only these {n}, the older ones are in All journal entries | „Rückgängig machen“ nimmt nur diese {n} zurück, die älteren stehen unter „Alle Protokolleinträge“ |
| 2702 | 1 · {n} was undone before.<br>2 · {n} were undone before. | 1 · {n} wurde schon früher rückgängig gemacht.<br>2 · {n} wurden schon früher rückgängig gemacht. |
| 2703 | 1 · Library shows {n} restored file after its next update.<br>2 · Library shows {n} restored files after its next update. | 1 · Die Bibliothek zeigt {n} wiederhergestellte Datei nach ihrer nächsten Aktualisierung.<br>2 · Die Bibliothek zeigt {n} wiederhergestellte Dateien nach ihrer nächsten Aktualisierung. |
| 2704 | The list of tracks has changed. Nothing was undone. Choose Undo again. | Die Titelliste hat sich geändert. Nichts rückgängig gemacht. Wählen Sie erneut „Rückgängig machen“. |
| 2705 | It stays here and in Activity, also after a restart. | Das geht hier und unter „Aktivität“, auch nach einem Neustart. |
| 2706 | 1 · {n} track was left as it is. {tracks}<br>2 · {n} tracks were left as they are. {tracks} | 1 · {n} Titel blieb, wie er ist. {tracks}<br>2 · {n} Titel blieben, wie sie sind. {tracks} |
| 2707 | Undo stopped before this file. Choose Undo again. | Das Rückgängigmachen endete vor dieser Datei. Wählen Sie erneut „Rückgängig machen“. |
| 2710 | The check reads parts of each file and saves what it finds. No file changes. A file that changed since the last scan waits for the next scan. | Die Prüfung liest Teile jeder Datei und speichert die Befunde. Keine Datei ändert sich. Eine Datei, die seit dem letzten Scan geändert wurde, wartet auf den nächsten Scan. |
| 2711 | 1 · Cancelled after {n} file. Its verdict is saved, and no file changed.<br>2 · Cancelled after {n} files. Their verdicts are saved, and no file changed. | 1 · Abgebrochen nach {n} Datei. Ihr Ergebnis ist gespeichert, und keine Datei wurde geändert.<br>2 · Abgebrochen nach {n} Dateien. Ihre Ergebnisse sind gespeichert, und keine Datei wurde geändert. |
| 2712 | The file changed since the last scan. Scan it, then check again. | Die Datei wurde seit dem letzten Scan geändert. Scannen Sie sie und prüfen Sie dann erneut. |
| 2713 | 1 · {n} file could not be checked.<br>2 · {n} files could not be checked. | 1 · {n} Datei konnte nicht geprüft werden.<br>2 · {n} Dateien konnten nicht geprüft werden. |
| 2714 | The check of this file ended with an error. | Die Prüfung dieser Datei endete mit einem Fehler. |
| 2715 | The background server does not answer. The check may go on there. Look in Activity. | Der Hintergrundserver antwortet nicht. Die Prüfung läuft dort möglicherweise weiter. Sehen Sie unter „Aktivität“ nach. |
| 2716 | The file was not there. Scan its folder again. | Die Datei war nicht vorhanden. Scannen Sie ihren Ordner erneut. |
| 2717 | The library doesn't list this file now. It may be hidden, moved or deleted. Scan its folder again. | Die Bibliothek führt diese Datei zurzeit nicht auf. Vielleicht ist sie ausgeblendet, verschoben oder gelöscht. Scannen Sie ihren Ordner erneut. |
| 2718 | 1 · {n} file was not reached.<br>2 · {n} files were not reached. | 1 · {n} Datei kam nicht mehr an die Reihe.<br>2 · {n} Dateien kamen nicht mehr an die Reihe. |
| 2719 | The check runs on the background server and goes on when you close this window. | Die Prüfung läuft auf dem Hintergrundserver und geht weiter, wenn Sie dieses Fenster schließen. |
| 2720 | Library says “check again” for them. Today's check judges some files differently. | In der Bibliothek steht bei ihnen „erneut prüfen“. Die aktuelle Prüfung beurteilt manche Dateien anders. |
| 2721 | Repair files shows what a repair would change. | „Dateien reparieren“ zeigt, was eine Reparatur ändern würde. |
| 2722 | Its drive or network share did not answer. Check again when it is back. | Das Laufwerk oder die Netzwerkfreigabe hat nicht geantwortet. Prüfen Sie erneut, sobald die Verbindung wieder da ist. |
| 2723 | The file could not be read. Another program may have it open, or its drive may be failing. | Die Datei konnte nicht gelesen werden. Vielleicht hat ein anderes Programm sie geöffnet, oder ihr Laufwerk hat einen Defekt. |
| 2724 | Tags only: this AAC file was not checked for lossless gain. Measure it again for that. | Nur Tags: Diese AAC-Datei wurde nicht auf eine verlustfreie Pegelanpassung geprüft. Messen Sie sie dafür erneut. |
| 2725 | Re-encode needs its own measurement. Measure again to use it, or choose another method. | „Neu kodieren“ braucht eine eigene Messung. Messen Sie dafür erneut oder wählen Sie eine andere Methode. |
| 2726 | The album folder can't be read. Check that it is there, then try again. Or level by track. | Der Albumordner ist nicht lesbar. Prüfen Sie, ob er vorhanden ist, und versuchen Sie es erneut. Oder passen Sie die Lautstärke pro Titel an. |
| 2727 | The Library misses a track or a track number of this album. Complete the album and measure it again, or level by track. | In der Bibliothek fehlt ein Titel oder eine Titelnummer dieses Albums. Vervollständigen Sie das Album und messen Sie es erneut oder passen Sie die Lautstärke pro Titel an. |
| 2728 | One gain for the album also needs a reading of “{file}”. The row of that track says why there is none. Or level by track. | Für eine gemeinsame Verstärkung des Albums fehlt der Messwert von „{file}“. Den Grund zeigt die Zeile dieses Titels. Oder passen Sie die Lautstärke pro Titel an. |
| 2729 | This track has no album in its tags, so it can only be leveled by track. | In den Tags dieses Titels steht kein Album. Seine Lautstärke lässt sich deshalb nur pro Titel anpassen. |
| 2730 | Select and measure every track in this album. | Wählen Sie alle Titel dieses Albums aus und messen Sie sie. |
| 2731 | “{file}” and “{other}” are both track {number} of this album. Correct the track number or remove one of the files, scan the folder and measure again. Or level by track. | „{file}“ und „{other}“ sind beide Titel {number} dieses Albums. Berichtigen Sie die Titelnummer oder entfernen Sie eine der Dateien, scannen Sie den Ordner und messen Sie erneut. Oder passen Sie die Lautstärke pro Titel an. |
| 2732 | One gain for an album needs 2 to 256 measured tracks. Measure the whole album, or level by track. | Eine gemeinsame Verstärkung für ein Album braucht 2 bis 256 gemessene Titel. Messen Sie das ganze Album oder passen Sie die Lautstärke pro Titel an. |
| 2736 | These readings were made for Re-encode. Measure again to use another method. | Diese Messwerte gelten für „Neu kodieren“. Messen Sie erneut, um eine andere Methode zu verwenden. |
| 2737 | The file is no longer in the Library. | Die Datei ist nicht mehr in der Bibliothek. |
| 2738 | This track already has loudness tags. | Dieser Titel hat schon Lautstärke-Tags. |
| 2739 | Their audio stays as it is: they get loudness tags instead. Ready lists them too. | Ihr Audio bleibt, wie es ist: Sie erhalten stattdessen Lautstärke-Tags. Sie stehen auch unter „Bereit“. |
| 2744 | {gain}, not {wanted}: the peak would pass {peak} dBTP | {gain} statt {wanted}: Sonst läge die Spitze über {peak} dBTP |
| 2745 | {gain}, less than the target needs: a peak would pass {peak} dBTP | {gain}, weniger als für das Ziel nötig: Sonst läge eine Spitze über {peak} dBTP |
| 2747 | Measure this track again for this choice. | Messen Sie diesen Titel für diese Auswahl erneut. |
| 2749 | Measure again to use this choice. | Messen Sie erneut, um diese Auswahl zu verwenden. |
| 2750 | No ticked track can be leveled now. Each one says why. | Bei keinem angekreuzten Titel lässt sich die Lautstärke jetzt anpassen. Bei jedem steht der Grund. |
| 2751 | Its change is no longer the one that was listed. Look at it again. | Die Änderung für diesen Titel ist nicht mehr die, die aufgeführt war. Sehen Sie sie sich noch einmal an. |
| 2753 | It has loudness tags, so it was not measured. Measure again to include it. | Der Titel hat Lautstärke-Tags und wurde deshalb nicht gemessen. Messen Sie erneut, um ihn einzubeziehen. |
| 2756 | The Library doesn't know “{file}” in the album folder. Scan the folder and measure again, or level by track. | Die Bibliothek kennt „{file}“ im Albumordner nicht. Scannen Sie den Ordner und messen Sie erneut oder passen Sie die Lautstärke pro Titel an. |
| 2757 | 1 · The Library doesn't know “{file}” and {n} more in the album folder. Scan the folder and measure again, or level by track.<br>2 · The Library doesn't know “{file}” and {n} more in the album folder. Scan the folder and measure again, or level by track. | 1 · Die Bibliothek kennt „{file}“ und {n} weitere Datei im Albumordner nicht. Scannen Sie den Ordner und messen Sie erneut oder passen Sie die Lautstärke pro Titel an.<br>2 · Die Bibliothek kennt „{file}“ und {n} weitere Dateien im Albumordner nicht. Scannen Sie den Ordner und messen Sie erneut oder passen Sie die Lautstärke pro Titel an. |
| 2758 | Its album shares one gain. Tick every track of the album. | Das Album erhält eine gemeinsame Verstärkung. Kreuzen Sie alle Titel des Albums an. |
| 2760 | Measuring was cancelled. No file changed. | Die Messung wurde abgebrochen. Keine Datei wurde geändert. |
| 2761 | The file changed after it was measured. Measure it again. | Die Datei hat sich nach der Messung geändert. Messen Sie sie erneut. |
| 2762 | Measure first to see what would change. | Messen Sie zuerst, um zu sehen, was sich ändern würde. |
| 2764 | 1 · {n} left out: {detail}<br>2 · {n} left out. The first one: {detail} | 1 · {n} ausgelassen: {detail}<br>2 · {n} ausgelassen. Der erste: {detail} |
| 2765 | 1 · {n} track is left out: {detail}<br>2 · {n} tracks are left out: {detail} | 1 · {n} Titel wird ausgelassen: {detail}<br>2 · {n} Titel werden ausgelassen: {detail} |
| 2766 | BeatNeat can't write to the Library now. Try again in a moment. | BeatNeat kann zurzeit nicht in die Bibliothek schreiben. Versuchen Sie es gleich noch einmal. |
| 2767 | A newer measurement is not finished. | Eine neuere Messung ist nicht abgeschlossen. |
| 2768 | The background server doesn't answer. It may still go on with the work. BeatNeat asks again. | Der Hintergrundserver antwortet nicht. Vielleicht arbeitet er noch weiter. BeatNeat fragt erneut nach. |
| 2769 | It could not be changed. | Dieser Titel konnte nicht geändert werden. |
| 2770 | The readings could not be listed: {detail} | Die Messwerte konnten nicht aufgelistet werden: {detail} |
| 2771 | No file was changed. | Es wurde keine Datei geändert. |
| 2772 | Cancelled. No file was changed. | Abgebrochen. Es wurde keine Datei geändert. |
| 2773 | Measuring reads your songs and keeps the readings. No file changes. | Die Messung liest Ihre Titel und bewahrt die Messwerte auf. Keine Datei ändert sich. |
| 2774 | You chose other tracks. Measure them, or go back to the tracks in the list. | Sie haben andere Titel gewählt. Messen Sie diese oder kehren Sie zu den Titeln in der Liste zurück. |
| 2776 | The check of the files ended early. | Die Prüfung der Dateien wurde vorzeitig beendet. |
| 2777 | Reads the chosen tracks. No file changes. | Liest die gewählten Titel. Keine Datei ändert sich. |
| 2784 | The change was undone. | Die Änderung wurde rückgängig gemacht. |
| 2789 | Measuring needs the mood add-on. Saved readings can still be reviewed and written. | Zum Messen ist die Erweiterung für die Stimmungsanalyse nötig. Gespeicherte Messwerte können Sie trotzdem prüfen und schreiben. |
| 2790 | This page is busy. Every measured track can be shown when it is done. | Auf dieser Seite läuft noch etwas. Danach lassen sich alle gemessenen Titel anzeigen. |
| 2791 | 1 · Confirmed {n} track for playlists. No file was changed.<br>2 · Confirmed {n} tracks for playlists. No file was changed. | 1 · {n} Titel für Wiedergabelisten bestätigt. Es wurde keine Datei geändert.<br>2 · {n} Titel für Wiedergabelisten bestätigt. Es wurde keine Datei geändert. |
| 2792 | 1 · {n} track was not confirmed. {tracks}<br>2 · {n} tracks were not confirmed. {tracks} | 1 · {n} Titel wurde nicht bestätigt. {tracks}<br>2 · {n} Titel wurden nicht bestätigt. {tracks} |
| 2793 | Confirming changes no file. | Beim Bestätigen ändert sich keine Datei. |
| 2794 | Nothing sure left to confirm | Nichts Sicheres mehr zu bestätigen |
| 2795 | Save this energy and feel for playlists. Unknown leaves one open. | Diese Energie und dieses Gefühl für Wiedergabelisten speichern. „Unbekannt“ lässt eine Angabe offen. |
| 2796 | Cancelled: the rest is as it was. | Abgebrochen: Der Rest ist, wie er war. |
| 2797 | 1 · {n} track is as it was before confirming.<br>2 · {n} tracks are as they were before confirming. | 1 · {n} Titel ist wieder wie vor der Bestätigung.<br>2 · {n} Titel sind wieder wie vor der Bestätigung. |
| 2798 | 1 · The background server didn't answer for {n} track. The page reads again what is saved.<br>2 · The background server didn't answer for {n} tracks. The page reads again what is saved. | 1 · Der Hintergrundserver hat für {n} Titel nicht geantwortet. Die Seite liest neu, was gespeichert ist.<br>2 · Der Hintergrundserver hat für {n} Titel nicht geantwortet. Die Seite liest neu, was gespeichert ist. |
| 2799 | 1 · {n} track is unsure and stays open. Choose a mood above to confirm it.<br>2 · {n} tracks are unsure and stay open. Choose a mood above to confirm them. | 1 · {n} Titel ist unsicher und bleibt offen. Wählen Sie oben eine Stimmung, um ihn zu bestätigen.<br>2 · {n} Titel sind unsicher und bleiben offen. Wählen Sie oben eine Stimmung, um sie zu bestätigen. |
| 2800 | {sides}, both at least 80% sure or confirmed | {sides}, beides zu mindestens 80 % sicher oder bestätigt |
| 2801 | 1 · {n} chosen track is not measured. {tracks}<br>2 · {n} chosen tracks are not measured. {tracks} | 1 · {n} gewählter Titel ist nicht gemessen. {tracks}<br>2 · {n} gewählte Titel sind nicht gemessen. {tracks} |
| 2802 | BeatNeat listens to 10 seconds from the middle of each track. Nothing leaves this computer. | BeatNeat hört sich 10 Sekunden aus der Mitte jedes Titels an. Nichts verlässt diesen Computer. |
| 2805 | No mood tag is suggested: the separate mood check was not sure. | Es wird kein Stimmungs-Tag vorgeschlagen: Die getrennte Stimmungsprüfung war nicht sicher. |
| 2806 | It is not in Library | Er ist nicht in der Bibliothek |
| 2807 | The file is no longer there | Die Datei ist nicht mehr vorhanden |
| 2808 | Nothing was written. {reason} | Es wurde nichts geschrieben. {reason} |
| 2809 | The suggestion changed after it was listed. | Der Vorschlag hat sich geändert, nachdem er aufgeführt wurde. |
| 2810 | {n} of {total} picked can get their mood | Stimmung ausfüllbar: {n} von {total} ausgewählten |
| 2811 | One Apply takes {limit} at most. The others stay picked for the next Apply. | „Anwenden“ verarbeitet höchstens {limit} auf einmal. Die übrigen bleiben für das nächste Anwenden ausgewählt. |
| 2812 | None of these has an empty mood tag and a sure suggestion. | Keiner davon hat ein leeres Stimmungs-Tag und einen sicheren Vorschlag. |
| 2813 | 1 · {n} has another suggestion and is left as it is<br>2 · {n} have another suggestion and are left as they are | 1 · {n} hat einen anderen Vorschlag und bleibt, wie er ist<br>2 · {n} haben einen anderen Vorschlag und bleiben, wie sie sind |
| 2814 | Playlist recipes can use what you confirm. No file changes. | Rezepte für Wiedergabelisten können nutzen, was Sie bestätigen. Keine Datei ändert sich. |
| 2820 | The mood tag is empty and the measurement is sure of a mood | Das Stimmungs-Tag ist leer, und die Messung ist sich einer Stimmung sicher |
| 2822 | Energy or feel is measured, and you have not confirmed it for playlists | Energie oder Gefühl ist gemessen, aber von Ihnen noch nicht für Wiedergabelisten bestätigt |
| 2824 | The measurement was not sure, or could not read the file | Die Messung war nicht sicher oder konnte die Datei nicht lesen |
| 2825 | The background server never got this request. Nothing was changed. | Der Hintergrundserver hat diese Anfrage nie erhalten. Es wurde nichts geändert. |
| 2828 | These files changed since the check, so nothing was planned. Check again. | Diese Dateien haben sich seit der Prüfung geändert. Deshalb wurde nichts geplant. Prüfen Sie erneut. |
| 2841 | Move spare space so tags can be saved, or rewrite the sound without losing quality. | Freien Platz zum Speichern von Tags verschieben oder Ton ohne Qualitätsverlust neu schreiben. |
| 2842 | Remove an incomplete piece at the end of a song. | Unvollständigen Abschnitt am Liedende entfernen. |
| 2843 | Correct the playing time shown by music players. | Von Playern angezeigte Spieldauer korrigieren. |
| 2845 | The file changed since the check. | Die Datei hat sich seit der Prüfung geändert. |
| 2846 | The file is no longer in the library. | Die Datei ist nicht mehr in der Bibliothek. |
| 2910 | {file}: changed since the check, left out | {file}: seit der Prüfung geändert, ausgelassen |
| 2912 | {file}: no longer in the library, left out | {file}: nicht mehr in der Bibliothek, ausgelassen |
| 2915 | A size that still counts a removed video is corrected. | Eine Größe, die noch ein entferntes Video mitzählt, wird berichtigt. |
| 2916 | 1 · {n} file was not started.<br>2 · {n} files were not started. | 1 · {n} Datei wurde nicht begonnen.<br>2 · {n} Dateien wurden nicht begonnen. |
| 2919 | 1 · {n} other file was left out: no chosen repair fits it.<br>2 · {n} other files were left out: no chosen repair fits them. | 1 · {n} weitere Datei wurde ausgelassen: Keine der ausgewählten Reparaturen passt zu ihr.<br>2 · {n} weitere Dateien wurden ausgelassen: Keine der ausgewählten Reparaturen passt zu ihnen. |
| 2921 | 1 · Checked {n} file. Nothing was written.<br>2 · Checked {n} files. Nothing was written. | 1 · {n} Datei geprüft. Es wurde nichts geschrieben.<br>2 · {n} Dateien geprüft. Es wurde nichts geschrieben. |
| 2922 | a temporary copy could not be made | eine temporäre Kopie konnte nicht erstellt werden |
| 2923 | it isn't an ordinary file | es ist keine gewöhnliche Datei |
| 2924 | it is no longer in the library | sie ist nicht mehr in der Bibliothek |
| 2925 | it can't be repaired safely | sie lässt sich nicht sicher reparieren |
| 2935 | {repair}: {reason}. | {repair}: {reason}. |
| 2936 | Some players skip parts of this song. The repair corrects the playback checks without changing the sound. | Einige Player überspringen Teile des Lieds. Die Reparatur korrigiert die Prüfsummen, ohne den Ton zu ändern. |
| 2940 | None of the chosen repairs fits this kind of file. | Keine der ausgewählten Reparaturen passt zu dieser Art von Datei. |
| 2943 | Players may show the wrong length. The repair corrects it without changing the sound. | Player zeigen eventuell eine falsche Spieldauer an. Die Reparatur korrigiert sie, ohne den Ton zu ändern. |
| 2944 | Players show the wrong length. The repair corrects it without changing the sound. | Player zeigen eine falsche Spieldauer an. Die Reparatur korrigiert sie, ohne den Ton zu ändern. |
| 2945 | The file still counts a part that was removed, such as a video, and some programs then refuse to write tags. The repair corrects that size. Nothing else changes. | Die Datei zählt noch einen Teil mit, der entfernt wurde, zum Beispiel ein Video, und manche Programme weigern sich dann, Tags zu schreiben. Die Reparatur berichtigt diese Größe. Sonst ändert sich nichts. |
| 2946 | A forgotten block of padding stands before the audio, and some programs then refuse to write tags. The repair joins it to the tags. The audio stays as it is. | Vor dem Audio steht ein vergessener Füllblock, und manche Programme weigern sich dann, Tags zu schreiben. Die Reparatur fügt ihn an die Tags an. Das Audio bleibt, wie es ist. |
| 2947 | An old reading. Measure this song again to write its tags. | Ein alter Messwert. Messen Sie diesen Titel erneut, um seine Tags zu schreiben. |
| 2949 | The places of the song gave no clear answer, so nothing is suggested. | Die Stellen des Titels ergaben kein klares Ergebnis. Deshalb wird nichts vorgeschlagen. |
| 2950 | Settings keeps the BPM and key tags as they are. Change their rules under Settings to measure here. | Laut den Einstellungen bleiben die BPM- und Tonart-Tags, wie sie sind. Ändern Sie dort die Regeln, um hier zu messen. |
| 2951 | The file could not be read, or it changed after it was measured. The list says why. | Die Datei konnte nicht gelesen werden oder hat sich nach der Messung geändert. Der Grund steht in der Liste. |
| 2952 | Its suggestion is no longer the one that was listed. Look at it again. | Der Vorschlag für diesen Titel ist nicht mehr der, der aufgeführt war. Sehen Sie ihn sich noch einmal an. |
| 2953 | No ticked track can be written now. Each one says why. | In keinen angekreuzten Titel kann jetzt geschrieben werden. Bei jedem steht der Grund. |
| 2955 | The audio file changed since measurement. Measure it again. | Die Audiodatei hat sich seit der Messung geändert. Messen Sie sie erneut. |
| 2956 | The tags or settings changed after measurement. Measure it again. | Die Tags oder Einstellungen haben sich nach der Messung geändert. Messen Sie den Titel erneut. |
| 2957 | Settings never changes this tag from a measurement. | Laut den Einstellungen ändert eine Messung dieses Tag nie. |
| 2961 | 1 · {n} more ticked track waits for another Apply.<br>2 · {n} more ticked tracks wait for another Apply. | 1 · {n} weiterer angekreuzter Titel wartet auf ein weiteres Anwenden.<br>2 · {n} weitere angekreuzte Titel warten auf ein weiteres Anwenden. |
| 2962 | Songs with their earlier tags again. Measure them again to write new ones. | Titel, die wieder ihre früheren Tags haben. Messen Sie sie erneut, um neue zu schreiben. |
| 2963 | The decoder skipped a faulty spot. | Der Dekoder hat eine fehlerhafte Stelle übersprungen. |
| 2964 | The chosen tags have values, and they stay as they are. | Die gewählten Tags haben Werte und bleiben, wie sie sind. |
| 2966 | Its tags were restored. Measure it again to write them. | Die Tags dieses Titels wurden wiederhergestellt. Messen Sie ihn erneut, um sie zu schreiben. |
| 2967 | Three 15-second places of each song vote. Weak or split votes stay blank. Audio stays on this computer. | Drei Stellen von je 15 Sekunden stimmen bei jedem Titel ab. Bei schwachen oder geteilten Ergebnissen bleibt das Feld leer. Das Audio bleibt auf diesem Computer. |
| 3007 | Alias or typo | Alias oder Tippfehler |
| 3016 | 1 · Plex merged {n} artist.<br>2 · Plex merged {n} artists. | 1 · Plex hat {n} Interpreten zusammengeführt.<br>2 · Plex hat {n} Interpreten zusammengeführt. |
| 3018 | Fewer files change than this check showed: {names}. | Es ändern sich weniger Dateien, als diese Prüfung gezeigt hat: {names}. |
| 3022 | 1 · {n} more file follows after the next check.<br>2 · {n} more files follow after the next check. | 1 · {n} weitere Datei folgt nach der nächsten Prüfung.<br>2 · {n} weitere Dateien folgen nach der nächsten Prüfung. |
| 3027 | 1 · {n} song keeps this name. Show in Library lists it.<br>2 · {n} songs keep this name. Show in Library lists them. | 1 · {n} Titel behält diesen Namen. „In Bibliothek anzeigen“ listet ihn auf.<br>2 · {n} Titel behalten diesen Namen. „In Bibliothek anzeigen“ listet sie auf. |
| 3033 | {names}. They stay apart, because “Merge the artists in Plex too” is off. | {names}. Sie bleiben getrennt, weil „Interpreten auch in Plex zusammenführen“ ausgeschaltet ist. |
| 3041 | Removed your choice for {name}. Nothing was written. | Ihre Auswahl für {name} wurde entfernt. Es wurde nichts geschrieben. |
| 3043 | The write took {n} of {total} files. | Geschrieben: {n} von {total} Dateien. |
| 3045 | “{name}” is the spelling to use. Nothing was written. | Verwendet wird jetzt die Schreibweise „{name}“. Es wurde nichts geschrieben. |
| 3047 | “{name}” is another name, not a spelling of {artist}. Only capitals, spaces, punctuation, “The” and “&amp;” can differ. | „{name}“ ist ein anderer Name und keine Schreibweise von {artist}. Nur Groß- und Kleinschreibung, Leerzeichen, Satzzeichen, „The“ und „&amp;“ dürfen abweichen. |
| 3052 | Your files use one spelling, but Plex lists the artist more than once. Turn on “Merge the artists in Plex too” to merge them. | Ihre Dateien verwenden nur eine Schreibweise, aber Plex führt den Interpreten mehr als einmal auf. Schalten Sie „Interpreten auch in Plex zusammenführen“ ein, um die Einträge zusammenzuführen. |
| 3054 | Plex matches this name to more than one artist. Choose the spelling to use, or leave the artist unticked. | Plex ordnet diesem Namen mehr als einen Interpreten zu. Wählen Sie die Schreibweise, die verwendet werden soll, oder lassen Sie den Interpreten ohne Häkchen. |
| 3058 | End the check here. It shows what it read so far. | Beendet die Prüfung hier. Sie zeigt, was sie bis dahin gelesen hat. |
| 3059 | 1 · Only the first genre of {n} track was checked.<br>2 · Only the first genre of {n} tracks was checked. | 1 · Bei {n} Titel wurde nur das erste Genre geprüft.<br>2 · Bei {n} Titeln wurde nur das erste Genre geprüft. |
| 3060 | A repair took these tracks. Check again to see what is left. | Diese Titel waren schon in einer Korrektur. Prüfen Sie erneut, um zu sehen, was noch übrig ist. |
| 3062 | 1 · {n} track without a genre is left out by your genre settings.<br>2 · {n} tracks without a genre are left out by your genre settings. | 1 · {n} Titel ohne Genre wird wegen Ihrer Genre-Einstellungen ausgelassen.<br>2 · {n} Titel ohne Genre werden wegen Ihrer Genre-Einstellungen ausgelassen. |
| 3065 | Backups need {size}. The drive has {free} free. | Sicherungen benötigen {size}. Auf dem Laufwerk sind {free} frei. |
| 3067 | Read every genre first: it finds more to fix. | Lesen Sie zuerst alle Genres. Dann findet die Prüfung mehr. |
| 3073 | Plex keeps its value | Plex behält seinen Wert |
| 3084 | Plex does not scan the folders this time, because not every change is sent. | Plex scannt die Ordner diesmal nicht, weil nicht alle Änderungen gesendet werden. |
| 3096 | Nothing to send: tag updates to Plex are off in Settings. | Nichts zu senden: Tag-Aktualisierungen in Plex sind in den Einstellungen ausgeschaltet. |
| 3099 | Continue compares again and goes on with what is left. | „Fortsetzen“ vergleicht erneut und macht mit dem Rest weiter. |
| 3111 | Plex has one cover per album. If the song changes albums, compare again before sending the cover. | Plex hat ein Cover pro Album. Wenn der Titel das Album wechselt, vergleichen Sie erneut, bevor Sie das Cover senden. |
| 3114 | Tag updates to Plex are off (“Reconciliation” in Settings), so Plex keeps this value. | Tag-Aktualisierungen in Plex sind ausgeschaltet („Reconciliation“ in den Einstellungen). Plex behält deshalb diesen Wert. |
| 3117 | Your file says Various Artists, but nobody confirmed that yet, so Plex keeps its own album artist. Research the track or confirm its tags in Review. | In Ihrer Datei steht „Various Artists“, aber das hat noch niemand bestätigt. Plex behält deshalb seinen eigenen Albuminterpreten. Recherchieren Sie den Titel oder bestätigen Sie seine Tags unter „Prüfen“. |
| 3126 | This folder holds an image and no tracks, so there is no cover to compare. | Dieser Ordner enthält ein Bild, aber keine Titel. Es gibt deshalb kein Cover zum Vergleichen. |
| 3127 | 1 · {n} without one clear album<br>2 · {n} without one clear album | 1 · {n} ohne eindeutiges Album<br>2 · {n} ohne eindeutiges Album |
| 3139 | 1 · {n} file is no longer there.<br>2 · {n} files are no longer there. | 1 · {n} Datei ist nicht mehr vorhanden.<br>2 · {n} Dateien sind nicht mehr vorhanden. |
| 3140 | Nothing waits for the servers that answered | Für die Server, die geantwortet haben, steht nichts aus |
| 3141 | The request was cancelled in Activity. | Die Anfrage wurde unter „Aktivität“ abgebrochen. |
| 3142 | The list changed since the check. Check again. | Die Liste hat sich seit der Prüfung geändert. Prüfen Sie erneut. |
| 3144 | 1 · Repair {n} place…<br>2 · Repair {n} places… | 1 · {n} Position reparieren…<br>2 · {n} Positionen reparieren… |
| 3147 | The repair takes all these places or none. | Die Reparatur umfasst alle diese Positionen oder keine. |
| 3169 | Clean can't run now | Die Bereinigung ist jetzt nicht möglich |
| 3170 | Kodi's Clean started. Activity shows its progress, with Pause and Cancel. | Die Bereinigung in Kodi wurde gestartet. Unter „Aktivität“ sehen Sie den Fortschritt und können pausieren oder abbrechen. |
| 3176 | Choose the saved covers in Activity to undo them. | Wählen Sie die gespeicherten Cover unter „Aktivität“ aus, um das Speichern rückgängig zu machen. |
| 3183 | 1 · Repair {n} entry…<br>2 · Repair {n} entries… | 1 · {n} Eintrag reparieren…<br>2 · {n} Einträge reparieren… |
| 3184 | The repair takes all these entries or none. | Die Reparatur umfasst alle diese Einträge oder keinen. |
| 3188 | Folders without a song on disk | Ordner ohne vorhandene Titel |
| 3189 | Show the smaller folders | Kleinere Ordner anzeigen |
| 3192 | {reason} Check the user name and the password of this Kodi in Settings. | {reason} Prüfen Sie in den Einstellungen den Benutzernamen und das Passwort für dieses Kodi-Gerät. |
| 3193 | The refresh takes all these files or none. | Die Aktualisierung umfasst alle diese Dateien oder keine. |
| 3194 | The Kodi devices that answered keep no picture of this folder | Kein Bild dieses Ordners im Cache der Kodi-Geräte, die geantwortet haben |
| 3195 | The pictures of {device} aren't listed: {reason} | Die Bilder von {device} sind nicht aufgeführt: {reason} |
| 3196 | 1 · {n} song<br>2 · {n} songs | 1 · {n} Titel<br>2 · {n} Titel |
| 3201 | There is nothing to undo: a refresh changes no data. | Es gibt nichts rückgängig zu machen: Eine Aktualisierung ändert keine Daten. |
| 3202 | The job could not start. Nothing was sent. | Der Auftrag konnte nicht gestartet werden. Es wurde nichts gesendet. |
| 3203 | Nothing could be checked | Es konnte nichts geprüft werden |
| 3205 | No clear answer from {names}. The list says why. | Keine eindeutige Antwort von {names}. Den Grund sehen Sie in der Liste. |
| 3241 | Available when the current request finishes. | Nach der laufenden Anfrage verfügbar. |
| 3246 | 1 · {n} folder scanned<br>2 · {n} folders scanned | 1 · {n} Ordner gescannt<br>2 · {n} Ordner gescannt |
| 3247 | 1 · {n} song updated<br>2 · {n} songs updated | 1 · {n} Lied aktualisiert<br>2 · {n} Lieder aktualisiert |
| 3248 | 1 · {n} cover refreshed<br>2 · {n} covers refreshed | 1 · {n} Cover aktualisiert<br>2 · {n} Cover aktualisiert |
| 3249 | 1 · {n} extra library scan<br>2 · {n} extra library scans | 1 · {n} zusätzlicher Bibliotheksscan<br>2 · {n} zusätzliche Bibliotheksscans |
| 3251 | 1 · {n} former folder scan<br>2 · {n} former folder scans | 1 · {n} Scan eines früheren Ordners<br>2 · {n} Scans früherer Ordner |
| 3254 | Activity keeps the operation. The first affected tracks and what to do are below. | „Aktivität“ protokolliert den Vorgang. Unten stehen die ersten betroffenen Titel und was zu tun ist. |
| 3260 | 1 · {n} could not be fingerprinted and is left out. Deep research can use its tags.<br>2 · {n} could not be fingerprinted and are left out. Deep research can use their tags. | 1 · Für {n} Titel ließ sich kein Fingerabdruck erstellen. Er wird ausgelassen. Die vertiefte Recherche kann seine Tags nutzen.<br>2 · Für {n} Titel ließ sich kein Fingerabdruck erstellen. Sie werden ausgelassen. Die vertiefte Recherche kann ihre Tags nutzen. |
| 3262 | Plex scans every folder only when every change is ticked. | Plex scannt nur dann alle Ordner, wenn alle Änderungen angekreuzt sind. |
| 3263 | 1 · Plex scans only {n} folder this time, because not every change is sent.<br>2 · Plex scans only {n} folders this time, because not every change is sent. | 1 · Plex scannt diesmal nur {n} Ordner, weil nicht alle Änderungen gesendet werden.<br>2 · Plex scannt diesmal nur {n} Ordner, weil nicht alle Änderungen gesendet werden. |
| 3280 | 1 · Refresh pictures of {n} file…<br>2 · Refresh pictures of {n} files… | 1 · Bilder von {n} Datei aktualisieren…<br>2 · Bilder von {n} Dateien aktualisieren… |
| 3282 | 1 · Kodi forgot {n} picture. It reads the file again the next time it shows it.<br>2 · Kodi forgot {n} pictures. It reads the files again the next time it shows them. | 1 · Kodi hat {n} Bild vergessen. Wenn Kodi es das nächste Mal anzeigt, liest es die Datei neu ein.<br>2 · Kodi hat {n} Bilder vergessen. Wenn Kodi sie das nächste Mal anzeigt, liest es die Dateien neu ein. |
| 3284 | 1 · {n} never checked<br>2 · {n} never checked | 1 · {n} nie geprüft<br>2 · {n} nie geprüft |
| 3285 | BeatNeat hasn't asked {names} yet. | BeatNeat hat {names} noch nicht abgefragt. |
| 3529 | Plex answered, but with another library or folder than the saved one. Look at them in Settings, then save. | Plex hat geantwortet, aber mit einer anderen Bibliothek oder einem anderen Ordner als gespeichert. Sehen Sie beides in den Einstellungen an und speichern Sie dann. |
| 3530 | BeatNeat hasn't reached your Plex server with these settings yet. | BeatNeat hat Ihren Plex-Server mit diesen Einstellungen noch nicht erreicht. |
| 3531 | Not all of it is done: a part could not be checked, or can't be put right here. | Nicht alles ist erledigt: Ein Teil konnte nicht geprüft werden oder lässt sich hier nicht in Ordnung bringen. |
| 3571 | There is no saved artist image to undo. | Kein gespeichertes Künstlerbild zum Rückgängigmachen. |
| 3572 | Choose an image with a stated reuse licence. | Bild mit angegebener Nutzungslizenz wählen. |
| 3573 | The artist image operation returned an unexpected response. | Unerwartete Antwort beim Bearbeiten des Künstlerbilds. |
| 3574 | The exact save preview could not be displayed. | Speichervorschau nicht verfügbar. |
| 3575 | The current image could not be displayed. | Aktuelles Bild nicht darstellbar. |
| 3576 | The change stopped. Check the artist image receipt in Activity. | Änderung angehalten. Beleg unter Aktivität prüfen. |
| 3577 | The thumbnail did not match the requested artist image. | Vorschaubild passt nicht zum angeforderten Künstlerbild. |
| 3578 |  Some sources could not be reached. |  Einige Quellen waren nicht erreichbar. |
| 3579 | The thumbnail is unavailable. | Vorschaubild nicht verfügbar. |
| 3580 | The selected sources returned no images for this artist. | Keine Bilder für diesen Künstler in den gewählten Quellen. |
| 3730 | Choose the spreadsheet's encoding, then read its columns. | Textkodierung der Tabelle wählen, dann Spalten lesen. |
| 3731 | Preview changes to review the current and proposed tags. | In der Vorschau aktuelle und vorgeschlagene Tags prüfen. |
| 3732 | The tag import could not finish. See Activity for the outcome. | Tag-Import nicht abgeschlossen. Ergebnis unter Aktivität. |
| 3733 | There are no changes ready to apply. | Keine Änderungen zum Anwenden bereit. |
| 3734 | Nothing was imported. | Nichts importiert. |
| 3735 | Ready to review and confirm. | Bereit zur Prüfung und Bestätigung. |
| 3736 | The summary could not be saved: {error} | Übersicht nicht gespeichert: {error} |
| 4176 | From the newest accuracy report in Analytics &gt; Quality &gt; Accuracy. | Aus dem aktuellen Bericht unter Analysen &gt; Qualität &gt; Genauigkeit. |

#### Analysen

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 4167 | Growth and storage | Wachstum und Speicherplatz |
| 4168 | Quality | Qualität |
| 4169 | Changes and services | Änderungen und Dienste |
| 4170 | Pages of {group} | Seiten von {group} |
| 4171 | Every chart opens its tracks in Library. Nothing here changes files. | Jedes Diagramm öffnet die Titel in der Bibliothek. Hier werden keine Dateien geändert. |
| 4172 | Choose a tab, then a page below it. The count beside the filters shows how many tracks match. | Wählen Sie einen Reiter und darunter eine Seite. Neben den Filtern steht die Anzahl der passenden Titel. |
| 4173 | Choose one of five tabs. Collection starts with Growth and storage. Quality has Health and Accuracy. Genre explorer sits beside Quality. Changes and services has Changes, Plex and Providers. Each tab remembers your last page until you close the window. Whole library marks figures that ignore the filters. Accuracy pauses the filters. | Wählen Sie einen der fünf Reiter. Sammlung beginnt mit Wachstum und Speicherplatz. Qualität enthält Zustand und Genauigkeit. Der Genre-Explorer steht neben Qualität. Änderungen und Dienste enthält Änderungen, Plex und Anbieter. Jeder Reiter merkt sich die letzte Seite, bis Sie das Fenster schließen. „Gesamte Bibliothek“ steht bei Zahlen, für die die Filter nicht gelten. Unter „Genauigkeit“ sind die Filter vorübergehend aus. |
| 4174 | The server runs reports in the background. You can pause, continue or cancel them. Find them in Analytics &gt; Quality &gt; Accuracy. Choose Run report now for a new one. | Der Server erstellt Berichte im Hintergrund. Sie können sie anhalten, fortsetzen oder abbrechen. Sie finden sie unter Analysen &gt; Qualität &gt; Genauigkeit. Wählen Sie für einen neuen Bericht „Bericht jetzt erstellen“. |
| 4175 | Reading {page}… | {page} wird gelesen… |
| 4238 | Whole library | Gesamte Bibliothek |
| 4239 | 1 · {n} track<br>2 · {n} tracks | 1 · {n} Titel<br>2 · {n} Titel |
| 4240 | Filters are off because Accuracy measures your decisions in Review. | Die Filter sind aus, weil Genauigkeit Ihre Entscheidungen unter „Prüfen“ auswertet. |
| 4241 | Choose Folders, Genres or Years above the tabs. The count beside them tells you how many tracks match. A track with two chosen genres counts once. Clear filters shows everything again. | Wählen Sie über den Reitern Ordner, Genres oder Jahre. Daneben steht die Anzahl der passenden Titel. Ein Titel mit zwei gewählten Genres zählt einmal. Mit „Filter löschen“ sehen Sie wieder alles. |
| 4242 | Each page reads its figures in the background. When you change filters, the previous figures disappear until the new ones are ready. | Jede Seite liest ihre Zahlen im Hintergrund. Wenn Sie die Filter ändern, verschwinden die bisherigen Zahlen, bis die neuen vorliegen. |

#### Einstellungen

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 1547 | This naming pattern needs a value the whole album shares, and none was settled. | Dieses Muster erfordert einen gemeinsamen Wert für das ganze Album. Es wurde keiner festgelegt. |
| 1548 | {part} belongs in the file name, after the last {slash}. In a folder it would split every album. | {part} gehört in den Dateinamen hinter den letzten Schrägstrich {slash}. Im Ordnernamen würde dieser Bestandteil jedes Album auf mehrere Ordner verteilen. |
| 1549 | This pattern puts a folder between the artist and the album. Artist pictures and notes go into the folder right above the album, so they would go there. | Dieses Muster fügt zwischen dem Interpretenordner und dem Albumordner einen weiteren Ordner ein. BeatNeat legt Interpretenbilder und Notizen direkt über dem Albumordner ab, also in diesem zusätzlichen Ordner. |
| 1550 | The naming template cannot render a path within the {platform} length limit. | Mit dieser Pfadvorlage lässt sich die maximale Pfadlänge unter {platform} nicht einhalten. |
| 1551 | Current path and filename will be kept; only reviewed tags/artwork can change. | Pfad und Dateiname bleiben gleich. Nur geprüfte Tags und Bilder können sich ändern. |
| 1552 | A pattern without folders renames a file where it is. A pattern with folders also moves it, below its Library folder. Every change is shown in a preview first. | Ein Muster ohne Ordner benennt die Datei im selben Ordner um. Ein Muster mit Ordnern verschiebt sie auch innerhalb ihres Bibliotheksordners. Jede Änderung sehen Sie zuerst in der Vorschau. |
| 1553 | Songs you approve and apply are also renamed and moved into artist and album folders: every preview shows it, and you can change it in Settings &gt; Tags and names. | Wenn Sie Titel genehmigen und die Änderungen anwenden, werden die Dateien auch umbenannt und in Ordner für Interpreten und Alben verschoben. Das sehen Sie in jeder Vorschau. Sie können es unter Einstellungen &gt; Tags und Namen ändern. |
| 1554 | Songs you approve and apply are also renamed: every preview shows it, and you can change it in Settings &gt; Tags and names. | Wenn Sie Titel genehmigen und die Änderungen anwenden, werden die Dateien auch umbenannt. Das sehen Sie in jeder Vorschau. Sie können es unter Einstellungen &gt; Tags und Namen ändern. |
| 1555 | Songs you approve and apply are also renamed and moved into the folders of your own pattern: every preview shows it, and you can change it in Settings &gt; Tags and names. | Wenn Sie Titel genehmigen und die Änderungen anwenden, werden die Dateien auch umbenannt und in die Ordner Ihres eigenen Musters verschoben. Das sehen Sie in jeder Vorschau. Sie können es unter Einstellungen &gt; Tags und Namen ändern. |
| 1627 | The background server is writing. Choose Take over writing… to make changes here. | Der Hintergrundserver schreibt. Wählen Sie „Schreibzugriff übernehmen…“, um hier Änderungen vorzunehmen. |
| 1628 | This window is read-only while the background server writes. Check the server or keep reading here. | Solange der Hintergrundserver schreibt, ist dieses Fenster schreibgeschützt. Prüfen Sie den Server oder lesen Sie hier weiter. |
| 1629 | This window could not verify the server. Check that the server is running on this computer and try again, or keep reading here. | Dieses Fenster konnte den Server nicht überprüfen. Prüfen Sie, ob er auf diesem Computer läuft, und versuchen Sie es erneut. Sie können hier weiterlesen. |
| 1630 | An AI app's helper makes the changes now. Close the AI app that started it, or keep reading here. | Das Hilfsprogramm einer KI-App nimmt gerade die Änderungen vor. Schließen Sie die KI-App, die es gestartet hat, oder lesen Sie hier weiter. |
| 1631 | Another BeatNeat window is making changes. Close the other window or work there. | Ein anderes BeatNeat-Fenster nimmt Änderungen vor. Schließen Sie das andere Fenster oder arbeiten Sie dort weiter. |
| 1632 | This window is read-only while the background server writes. You can keep reading here or stop the server where it runs. | Solange der Hintergrundserver schreibt, ist dieses Fenster schreibgeschützt. Sie können hier weiterlesen oder den Server dort anhalten, wo er läuft. |
| 1633 | This window is read-only while another BeatNeat process writes. You can keep reading here. Try again when the other process finishes. | Solange ein anderer BeatNeat-Prozess schreibt, ist dieses Fenster schreibgeschützt. Sie können hier weiterlesen. Versuchen Sie es erneut, wenn der andere Prozess beendet ist. |
| 1681 | {part} belongs in a folder, before the last {slash}. | {part} gehört in einen Ordnernamen, vor das letzte {slash}. |
| 1850 | Fill missing sort names | Fehlende Sortiernamen ergänzen |
| 1851 | Add missing sort names for the artist and album artist in Apply and Full Auto. | Beim Anwenden und in der Vollautomatik fehlende Sortiernamen für Interpret und Albuminterpret ergänzen. |
| 1852 | A player can list The Alders under A. Only empty fields with a matching MusicBrainz artist ID are filled. | Ein Player kann The Alders unter A einordnen. Nur leere Felder mit passender MusicBrainz-Interpreten-ID werden ergänzt. |
| 2120 | Save each song artist separately | Jeden Interpreten eines Titels einzeln speichern |
| 2121 | Navidrome, Kodi, Music Assistant and Emby read this list. Jellyfin reads it when its library option Prefer non-standard artists tag is on. | Navidrome, Kodi, Music Assistant und Emby lesen diese Liste. Jellyfin liest sie, wenn in der Bibliothek die Option „Prefer non-standard artists tag“ aktiviert ist. |
| 2140 | Fill missing conductor | Fehlenden Dirigenten ergänzen |
| 2141 | Use one confirmed conductor from the approved recording in manual Apply and Fill. | Beim manuellen Anwenden und Ergänzen eine bestätigte Dirigentin oder einen bestätigten Dirigenten der freigegebenen Aufnahme übernehmen. |
| 3587 | Preview how much smaller the database gets, then compress its largest records and write a smaller copy. Nothing is lost. | Platzersparnis prüfen, dann die größten Einträge komprimieren und eine kleinere Kopie schreiben. Nichts geht verloren. |
| 3588 | About {saving} smaller: the database goes from {before} to about {after}. | Etwa {saving} kleiner: von {before} auf etwa {after}. |
| 3589 | About {duration} to compress, then a few minutes to write the smaller copy. | Komprimierung etwa {duration}, danach einige Minuten für die kleinere Kopie. |
| 3590 | Database compression is off in Settings, so nothing is compressed. Turn it on (Database compression) to make the database smaller. | Datenbankkomprimierung ist ausgeschaltet. Zum Verkleinern in den Einstellungen einschalten. |
| 3591 | The database is already stored compressed: nothing to gain. | Die Datenbank ist bereits komprimiert. Keine Ersparnis möglich. |
| 3592 | Review what changes, then make the database smaller. | Änderungen prüfen und Datenbank verkleinern. |
| 3593 | Making the database smaller is off in Safe Mode. | Im abgesicherten Modus kann die Datenbank nicht verkleinert werden. |
| 3594 | 1 · Cancelled. {count} record compressed so far ({saved} saved) stays compressed; nothing is lost.<br>2 · Cancelled. {count} records compressed so far ({saved} saved) stay compressed; nothing is lost. | 1 · Abgebrochen. {count} Eintrag bleibt komprimiert ({saved} gespart). Kein Verlust.<br>2 · Abgebrochen. {count} Einträge bleiben komprimiert ({saved} gespart). Kein Verlust. |
| 3595 | 1 · Paused. {count} record compressed so far ({saved} saved); nothing is lost. Continue picks up where it left off.<br>2 · Paused. {count} records compressed so far ({saved} saved); nothing is lost. Continue picks up where it left off. | 1 · Pause. {count} Eintrag komprimiert ({saved} gespart). Kein Verlust. Fortsetzen macht hier weiter.<br>2 · Pause. {count} Einträge komprimiert ({saved} gespart). Kein Verlust. Fortsetzen macht hier weiter. |
| 3596 | BeatNeat will write and check the smaller copy at the next launch. | Beim nächsten Start schreibt und prüft BeatNeat die kleinere Kopie. |
| 3597 | Database maintenance could not finish | Datenbankwartung nicht abgeschlossen |
| 3598 | The preview could not be completed: {detail} | Vorschau nicht abgeschlossen: {detail} |
| 3599 | Making the database smaller is off in Safe Mode | Verkleinern im abgesicherten Modus ausgeschaltet |
| 4177 | Add-ons | Erweiterungen |
| 4178 | BeatNeat updates | BeatNeat-Updates |
| 4179 | Back up… | Sichern… |
| 4183 | {used} of {limit} | {used} von {limit} |
| 4184 | 1 · Older than {n} day:<br>2 · Older than {n} days: | 1 · Älter als {n} Tag:<br>2 · Älter als {n} Tage: |
| 4187 | Files | Dateien |
| 4188 | {free}% free, warns at {limit}% | {free} % frei, Warnung bei {limit} % |
| 4189 | Tag history: {size} in the database. | Tag-Verlauf: {size} in der Datenbank. |
| 4190 | 1 · {n} stays.<br>2 · {n} stay. | 1 · {n} bleibt.<br>2 · {n} bleiben. |
| 4191 | {amount} left | {amount} übrig |
| 4192 | No limit | Keine Grenze |
| 4193 | 1 · Room for about {n} more file<br>2 · Room for about {n} more files | 1 · Platz für etwa {n} weitere Datei<br>2 · Platz für etwa {n} weitere Dateien |
| 4194 | Space | Speicher |
| 4196 | Recovery space | Speicher für Wiederherstellung |
| 4197 | Add or remove… | Hinzufügen oder entfernen… |
| 4198 | Check now | Jetzt prüfen |
| 4199 | Clear | Löschen |
| 4200 | Counting recovery files | Wiederherstellungsdateien zählen |
| 4201 | Counting… | Zähle… |
| 4202 | Backup usage is unavailable | Sicherungsumfang nicht verfügbar |
| 4203 | Crash report | Absturzbericht |
| 4204 | Database backup | Datenbanksicherung |
| 4205 | Database backup in Updates and diagnostics | Datenbanksicherung unter Updates und Diagnose |
| 4209 | Export… | Exportieren… |
| 4210 | Extra parts, such as speech and mood. | Zusatzfunktionen wie Sprache und Stimmung. |
| 4213 | The file limit comes first. | Zuerst greift die Dateigrenze. |
| 4215 | Import… | Importieren… |
| 4217 | Copies of your music files are in Backups and recovery | Ihre Musikkopien finden Sie unter Sicherungen und Wiederherstellung |
| 4218 | None on this computer. | Kein Bericht auf diesem Computer. |
| 4220 | Normal mode. After an unexpected shutdown, restart with --safe-mode. | Normaler Modus. Nach einem Absturz mit --safe-mode neu starten. |
| 4221 | Take your settings to another computer. Passwords and folder paths stay out. | Einstellungen auf einen anderen Computer übertragen. Passwörter und Ordnerpfade bleiben hier. |
| 4222 | 1 · {name} · {n} changed<br>2 · {name} · {n} changed | 1 · {name} · {n} geändert<br>2 · {name} · {n} geändert |
| 4223 | See the changed settings | Geänderte Einstellungen ansehen |
| 4224 | Export portable profile… | Portables Profil exportieren… |
| 4225 | Open the profile row above the groups for See the changed settings, Pinned settings, Saved profiles, reset, export and import. Switching groups keeps unsaved changes. | Öffnen Sie die Profilzeile über den Gruppen für geänderte und angeheftete Einstellungen, gespeicherte Profile, Zurücksetzen, Export und Import. Beim Gruppenwechsel bleiben Änderungen erhalten. |
| 4226 | Import profile… | Profil importieren… |
| 4227 | Release page | Versionsseite |
| 4229 | Try again | Erneut versuchen |
| 4230 | Settings saved just now | Einstellungen gerade gespeichert |
| 4231 | Settings file | Einstellungsdatei |
| 4232 | View details | Details ansehen |
| 4233 | The space limit comes first. | Zuerst greift die Speichergrenze. |
| 4236 | SQLite | SQLite |
| 4237 | Checks GitHub when you ask. No library data is sent. | Prüft GitHub auf Wunsch. Keine Bibliotheksdaten werden gesendet. |

#### Einrichtung

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 1556 | Undo needs a Recovery folder for copies of your songs. | Für Rückgängig braucht BeatNeat einen Wiederherstellungsordner mit Kopien Ihrer Lieder. |
| 1557 | Choose a recovery folder outside the Library. | Wählen Sie einen Wiederherstellungsordner außerhalb der Bibliothek. |
| 3609 | The folders changed. Reopen BeatNeat to check them. | Ordner geändert. BeatNeat zur Prüfung erneut öffnen. |
| 3610 | Wait for the current step to finish before starting a move. | Vor dem Umzug diesen Schritt abwarten. |
| 3611 | Ask to move back in Settings &gt; Updates and diagnostics. | Unter Einstellungen &gt; Updates und Diagnose zurückverschieben lassen. |
| 3612 | Done opens BeatNeat. Restart any server or AI apps you use. | Fertig öffnet BeatNeat. Server und KI-Apps neu starten. |
| 3613 | Later leaves everything in place. You can ask again in Settings. | Später lässt alles unverändert. In den Einstellungen erneut anfordern. |
| 3614 | {close} clears this request. You can ask again in Settings &gt; Updates and diagnostics. | {close} löscht diese Anfrage. Unter Einstellungen &gt; Updates und Diagnose erneut anfordern. |
| 3615 | Waiting for a safe place to stop… | Warten auf sicheren Haltepunkt… |
| 3616 | BeatNeat couldn't clear the request. It may appear again. | BeatNeat konnte die Anfrage nicht löschen. Sie kann erneut erscheinen. |
| 3622 | One AI app still starts the old command. | Eine KI-App startet noch den alten Befehl. |
| 3623 | {number} AI apps still start the old command. | {number} KI-Apps starten noch den alten Befehl. |
| 3624 | Switch to the beatneat command to reconnect. You can review the commands now or later in Settings &gt; AI providers &gt; AI apps. | Zum erneuten Verbinden auf beatneat wechseln. Befehle jetzt oder später unter Einstellungen &gt; KI-Anbieter &gt; KI-Apps prüfen. |
| 3625 | Check the library folders and try again. | Bibliotheksordner prüfen und erneut versuchen. |
| 3626 | Close BeatNeat and its server and apps. Reopen BeatNeat to review the move. | BeatNeat, Server und Apps schließen. BeatNeat erneut öffnen, um den Umzug zu prüfen. |
| 3627 | Wait for setup to finish, then try again. | Einrichtung abwarten und erneut versuchen. |
| 3628 | Sign-in choices are unavailable in Safe Mode. | Im abgesicherten Modus sind keine Anmeldeoptionen verfügbar. |
| 3629 | Finish the open setup dialog before reviewing your sign-in choices. | Vor dem Prüfen der Anmeldeoptionen die Einrichtung abschließen. |
| 3630 | BeatNeat couldn't finish updating the shortcuts and command. | BeatNeat konnte die Aktualisierung der Verknüpfungen und des Befehls nicht abschließen. |
| 3631 | BeatNeat couldn't verify your sign-in choices. | BeatNeat konnte die Anmeldeoptionen nicht prüfen. |
| 3632 | Try again in Settings &gt; Updates and diagnostics. | Unter Einstellungen &gt; Updates und Diagnose erneut versuchen. |
| 3953 | Get an AcoustID approval code and approve it in your browser. | Holen Sie einen AcoustID-Bestätigungscode und bestätigen Sie ihn im Browser. |
| 3958 | Could not connect to AcoustID. Try again. | Verbindung zu AcoustID fehlgeschlagen. Erneut versuchen. |
| 3959 | Sign in to AcoustID in your browser and approve this code. | Im Browser bei AcoustID anmelden und diesen Code bestätigen. |
| 3960 | Open the address below in your browser and approve this code. | Adresse unten im Browser öffnen und Code bestätigen. |
| 3961 | Paste your AcoustID user API key here. | AcoustID-Benutzer-API-Schlüssel hier einfügen. |

#### Menüs, Dialoge und Hilfe

| Nr. | Englisch | Deutscher Entwurf |
| ---: | --- | --- |
| 1558 | Tick “{choice}” to continue | Zum Fortfahren „{choice}“ ankreuzen |
| 1559 | Check at least one track to continue | Kreuzen Sie mindestens einen Titel an, um fortzufahren |
| 1560 | {job} ends at its next safe point and its progress{progress} is discarded. The next Start begins from the beginning. | „{job}“ endet, sobald dies sicher möglich ist. Der Fortschritt{progress} geht verloren. Beim nächsten Start beginnt der Auftrag von vorn. |
| 1561 | {job} ends now and its progress{progress} is discarded. The next Start begins from the beginning. | „{job}“ endet jetzt. Der Fortschritt{progress} geht verloren. Beim nächsten Start beginnt der Auftrag von vorn. |
| 1562 | Start over discards the paused progress and goes over the whole scope again. | Mit „Neu beginnen“ verwerfen Sie den bisherigen Fortschritt und bearbeiten den gesamten Umfang erneut. |
| 1563 | Both pictures must be visible before replacing a cover. Preview again. | Zum Ersetzen des Covers müssen beide Bilder sichtbar sein. Öffnen Sie die Vorschau erneut. |
| 1564 | Pick at least one cover to continue | Wählen Sie mindestens ein Cover aus, um fortzufahren |
| 1565 | Use Keep to preserve the exact value already in a file. | Mit „Beibehalten“ bleibt der Wert in der Datei genau so, wie er ist. |
| 1566 | Approving writes nothing. | Die Freigabe allein ändert keine Datei. |
| 1700 | Filename notes | Hinweise zu Dateinamen |
| 1701 | Close | Schließen |
| 1702 | Show all {count} notes | Alle {count} Hinweise anzeigen |
| 3745 | Another user or app may be running it. You can only watch. | Vielleicht nutzt ein anderer Benutzer oder eine andere App den Server. Sie können nur zusehen. |
| 3746 | After an update, close this icon and open it again. | Nach einem Update dieses Symbol schließen und erneut öffnen. |
| 3747 | If the server still runs the earlier version, restart it. | Läuft noch die ältere Serverversion, starten Sie den Server neu. |
| 3748 | Check interrupted work in BeatNeat | Unterbrochene Arbeiten in BeatNeat prüfen |
| 3749 | Can't reach the server | Server nicht erreichbar |
| 3750 | The server stopped unexpectedly | Der Server wurde unerwartet beendet |
| 3751 | Use Task Scheduler to make changes | Änderungen über die Aufgabenplanung vornehmen |
| 3752 | Start it again from the terminal | Vom Terminal aus neu starten |
| 3761 | Another program has this address. | Ein anderes Programm belegt diese Adresse. |
| 3762 | Only status is available. | Nur der Status ist verfügbar. |
| 3763 | Check the server before continuing. | Prüfen Sie zuerst den Server. |
| 3764 | Open BeatNeat to check the recovery details. | Details zur Wiederherstellung in BeatNeat prüfen. |
| 3765 | The server is waiting for an update. | Der Server wartet auf ein Update. |
| 3766 | It may change your library. | Er darf Ihre Bibliothek ändern. |
| 3767 | Getting low | Wird knapp |
| 3768 | Check disk space in Health | Speicherplatz unter Zustand prüfen |
| 3790 | BeatNeat could not verify the local server. | BeatNeat konnte den lokalen Server nicht prüfen. |
| 3791 | Choose Check now to retry. After an update, reopen this icon and check that both versions match. | Mit Jetzt prüfen erneut versuchen. Nach einem Update dieses Symbol erneut öffnen und beide Versionen vergleichen. |
| 3792 | The server stopped unexpectedly | Der Server wurde unerwartet beendet |
| 3793 | The last server process has exited. | Der letzte Serverprozess wurde beendet. |
| 3794 | Choose Start in BeatNeat status, then check again. | Im BeatNeat-Status Starten wählen und erneut prüfen. |
| 3795 | Stopped. Choose Start in BeatNeat status to check it again. | Angehalten. Im BeatNeat-Status Starten wählen, um erneut zu prüfen. |
| 3796 | Starting. Check again when the server is ready. | Startet. Erneut prüfen, sobald der Server bereit ist. |
| 3797 | Stopping safely. Check again after the next start. | Sicherer Stopp. Nach dem nächsten Start erneut prüfen. |
| 3798 | Open backups and choose when to make a copy. | Sicherungen öffnen und Zeitpunkt wählen. |
| 3799 | 1 · Home asks for a backup every {days} day.<br>2 · Home asks for a backup every {days} days. | 1 · Die Startseite erinnert alle {days} Tag an eine Sicherung.<br>2 · Die Startseite erinnert alle {days} Tage an eine Sicherung. |
| 3800 | Disk space · Getting low | Speicherplatz wird knapp |
| 3801 | Choose Check now to try the saved folders. | Mit Jetzt prüfen die gespeicherten Ordner prüfen. |
| 3802 | The server needs a restart. | Serverneustart erforderlich. |
| 3803 | Open BeatNeat and follow the update instructions. | BeatNeat öffnen und den Update-Anweisungen folgen. |
| 3804 | Health details are unavailable | Keine Zustandsdetails verfügbar |
| 3805 | The server answered without these checks. | Der Server antwortete ohne diese Prüfungen. |
| 3806 | Choose Check now to retry. If this continues, check that both versions match. | Mit Jetzt prüfen erneut versuchen. Falls das Problem bleibt, beide Versionen vergleichen. |
| 3807 | The built-in application key is invalid. BeatNeat ignores it. | Der eingebaute Anwendungsschlüssel ist ungültig. BeatNeat ignoriert ihn. |
| 3808 | Use your own application key in Settings &gt; Identification and research &gt; Online sources. | Eigenen Anwendungsschlüssel unter Einstellungen &gt; Erkennung und Recherche &gt; Onlinequellen verwenden. |
| 3809 | Did not answer · {age} | Keine Antwort · {age} |
| 3810 | Check Plex in BeatNeat. This icon only watches it. | Plex in BeatNeat prüfen. Dieses Symbol beobachtet Plex nur. |
| 3811 | Allow time for search to start, then choose Check now. | Warten, bis die Suche startet, dann Jetzt prüfen wählen. |
| 3812 | {count} of {total} checks need you. | {count} von {total} Prüfungen brauchen Ihre Aufmerksamkeit. |
| 3813 | 1 check needs you. | 1 Prüfung braucht Ihre Aufmerksamkeit. |
| 3816 | Could not open the folder. | Ordner konnte nicht geöffnet werden. |
| 3817 | The diagnostics folder is unavailable. Choose Refresh to retry. | Diagnoseordner nicht verfügbar. Mit Aktualisieren erneut versuchen. |
| 3818 |  Some entries could not be read. |  Einige Einträge konnten nicht gelesen werden. |
| 3879 | start {action} again here once this window writes | {action} hier erneut starten, sobald dieses Fenster schreibt |
| 3880 | only your last click continues once this window writes: {action} | Sobald dieses Fenster schreibt, wird nur der letzte Klick ausgeführt: {action} |
| 3881 | Not started · the window you clicked in has closed; open it and {action} again | Nicht gestartet · Das angeklickte Fenster ist geschlossen. Öffnen Sie es und wiederholen Sie {action}. |
| 3882 | This window writes now · {action} again here | Dieses Fenster schreibt jetzt · {action} hier wiederholen |
| 3883 | Not started · the window you clicked {button} in has closed; open it and click {again} again | Nicht gestartet · Das Fenster mit {button} wurde geschlossen. Öffnen Sie es und klicken Sie erneut auf {again}. |
| 3884 | startup recovery is running; try again in a moment. | Wiederherstellung beim Start läuft. Versuchen Sie es gleich erneut. |
| 3885 | this window is handing writing to the server; {verb} again in a moment. | Dieses Fenster übergibt den Schreibzugriff an den Server. Gleich erneut versuchen: {verb}. |
| 3886 | startup recovery is running | Wiederherstellung beim Start läuft |
| 3887 | read-only (startup recovery failed) | schreibgeschützt (Wiederherstellung fehlgeschlagen) |
| 3888 | An interrupted change could not be closed | Eine unterbrochene Änderung konnte nicht abgeschlossen werden |
| 3889 | Some files didn't follow their album | Einige Dateien blieben beim Verschieben des Albums zurück |
| 3890 | The database writer changed. Review the action again. | Ein anderes Programm schreibt jetzt die Datenbank. Prüfen Sie die Aktion erneut. |
| 3891 | This window writes the library database. The background server on this computer runs read-only beside it. | Dieses Fenster schreibt die Bibliotheksdatenbank. Der lokale Hintergrundserver liest nur. |
| 3892 | This window writes the library database. No read-only background server answers on this computer, so there is nothing to hand writing to. | Dieses Fenster schreibt die Bibliotheksdatenbank. Kein schreibgeschützter Hintergrundserver antwortet auf diesem Computer. Eine Übergabe ist nicht möglich. |
| 3893 | This window checks for interrupted work before it writes. | Dieses Fenster prüft vor dem Schreiben, ob Arbeiten unterbrochen wurden. |
| 3894 | This window is read-only: its check for interrupted work failed. | Dieses Fenster ist schreibgeschützt: Prüfung auf unterbrochene Arbeiten fehlgeschlagen. |
| 3895 | Take over writing · still cancelling the server's drain; try again once the server has answered | Übernahme · Anhalten des Servers wird noch abgebrochen. Nach seiner Antwort erneut versuchen |
| 3896 | Still read-only · take over writing failed | Weiter schreibgeschützt · Übernahme fehlgeschlagen |
| 3897 | Drain not cancelled · cancelling the drain failed | Anhalten nicht abgebrochen · Abbruch fehlgeschlagen |
| 3918 | Take over writing is not available | Schreibzugriff kann nicht übernommen werden |
| 3932 | Something is still running here | Hier läuft noch etwas |
| 3954 | Who writes | Wer schreibt |
| 3955 | Estimating time left | Restzeit wird geschätzt |
| 3956 | {left} left | Noch {left} |
