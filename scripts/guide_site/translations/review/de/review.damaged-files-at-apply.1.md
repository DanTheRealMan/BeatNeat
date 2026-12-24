## Beschädigte Dateien beim Anwenden

Unter **Einstellungen > Sicherungen und Wiederherstellung > Writes (Schreibvorgänge) > When an approved file is damaged (Wenn eine freigegebene Datei beschädigt ist)** legen Sie fest, wie BeatNeat beim Anwenden mit freigegebenen Dateien umgeht, bei denen die Integritätsprüfung Schäden festgestellt hat. Die Einstellung gilt für alle Schreibvorgänge unter „Prüfen“. Dazu gehören einzelne Titel, „Stapel anwenden“, Stapel über die Leiste zum Anwenden und der Albummodus. Sie gilt auch dann, wenn das schreibgeschützte Fenster den Auftrag zum Anwenden an den Automatisierungsserver übergibt oder wenn Sie die Änderungen über die HTTP-API, MCP oder die Befehlszeile anwenden.

| Auswahl | Verhalten beim Anwenden |
|---|---|
| **Repair it first, then apply · Recommended (Erst reparieren, dann anwenden · Empfohlen)** (Standard) | Kann BeatNeat alle festgestellten Probleme beheben, zeigt die Vorschau jede Reparatur als eigenen Schritt vor den Tag-Änderungen. Sie bestätigen beides zusammen. BeatNeat repariert die Datei, prüft sie erneut und schreibt die Tags nur, wenn die Datei die Prüfung besteht. |
| **Skip it (Überspringen)** | BeatNeat lässt jede beschädigte Datei mit Angabe des Grundes aus. Die übrigen Dateien schreibt es wie gewohnt. |

Diese Reparaturen kann BeatNeat vor dem Schreiben ausführen.

| Ergebnis der Prüfung | Reparatur | Was sich ändert |
|---|---|---|
| Der letzte MP3-Frame ist abgeschnitten | **Letzte Frames reparieren** | Nur der unvollständige letzte Frame entfällt (höchstens etwa 26 ms, die kein Player dekodieren kann). Alle vollständigen Frames und Tags bleiben erhalten. |
| Im Header einer MP3-Datei steht eine falsche Spieldauer | **Repair duration header (Dauerangabe reparieren)** | BeatNeat berichtigt den Header. Alle Audioframes bleiben erhalten. Ein Vergleich bestätigt, dass die dekodierten Audiodaten identisch sind. |
| Frames oder Metadatenblöcke einer FLAC-Datei bestehen die Prüfung nicht | **FLAC repair (FLAC-Reparatur)** | BeatNeat repariert die Verkettung der Metadatenblöcke oder kodiert das Audio mit denselben Abtastwerten neu. Beim Anwenden geschieht das nur, wenn kein Abtastwert verloren geht und das Audio zu der in der Datei gespeicherten Prüfsumme passt. |
| Die Containergröße einer MP4-Datei schließt noch eine entfernte Videospur ein. BeatNeat meldet einen Hinweis, keinen Schaden. Alle Audioabtastwerte sind vorhanden, aber das MP4-Schreibprogramm lehnt die Datei ab. | **MP4 container repair (MP4-Container reparieren)** | BeatNeat ändert nur die Größenangabe. Alle Abtastwerte, Tags und Cover bleiben erhalten. Ein Vergleich bestätigt, dass die dekodierten Audiodaten identisch sind. |

**Bei älteren Ergebnissen prüft BeatNeat die Datei erneut.** Stammt das gespeicherte Ergebnis aus einer früheren Integritätsprüfung und würde die heutige Prüfung den Befund anders bewerten, prüft BeatNeat die Datei vor dem Anwenden noch einmal, ohne sie zu verändern. Maßgeblich ist das neue Ergebnis.

- Kann BeatNeat die Datei nicht erneut prüfen, weil sie sich seit dem Scan geändert hat oder der Speicherort nicht antwortet, lässt es sie mit dem Hinweis **Check again first (Zuerst erneut prüfen)** aus. Das geschieht vor jeder Reparatur und unabhängig von der Einstellung. Die übrigen Dateien schreibt BeatNeat wie gewohnt. Wählen Sie [Dateien erneut prüfen](tools.md#check-files-again) und wenden Sie die Änderungen dann noch einmal an.
- Nach Ihrer Bestätigung sieht BeatNeat noch einmal nach, ob sich das Prüfergebnis inzwischen geändert hat. Ist das der Fall, repariert und schreibt BeatNeat die Datei nicht. In der Begründung steht, ob Sie die Prüfung wiederholen oder die Vorschau neu öffnen sollen.

**MPEG-Layer-II-Audio in einer Datei mit der Endung .mp3** ist nicht beschädigt. Bei dieser Endung schreibt BeatNeat Tags jedoch nur in Dateien mit MP3-Audio. Unter **Einstellungen > Sicherungen und Wiederherstellung > Writes (Schreibvorgänge) > When an approved file is MPEG Layer II under .mp3 (Wenn eine freigegebene Datei mit der Endung .mp3 MPEG-Layer-II-Audio enthält)** legen Sie fest, was beim Anwenden geschieht.

| Auswahl | Verhalten beim Anwenden |
|---|---|
| **Leave it out and name the conversion · Recommended (Auslassen und auf die Konvertierung hinweisen · Empfohlen)** (Standard) | BeatNeat lässt die Datei aus und nennt den Grund. Führen Sie die MPEG-Layer-II-Konvertierung selbst aus (`library.mp2_in_mp3.preview`, dann `.execute`) und wenden Sie die Änderungen erneut an. |
| **Convert it first, then apply (Erst konvertieren, dann anwenden)** | Die Vorschau zeigt vor den Tag-Änderungen eine Zeile **Convert first (lossy) (Zuerst konvertieren, verlustbehaftet)**, zum Beispiel *MPEG Layer II 160 kbps to MP3 320 kbps CBR (MPEG Layer II mit 160 kbit/s in MP3 mit konstanten 320 kbit/s)*. Nach Ihrer Bestätigung konvertiert BeatNeat die Datei, kopiert dabei die Tags und das Cover und bewahrt das Original im verwalteten Wiederherstellungsbereich auf. Dann prüft BeatNeat die Datei erneut und schreibt die Tags. |

- Mit „Convert it first, then apply“ (Erst konvertieren, dann anwenden) konvertiert BeatNeat die Datei nur, wenn unter **MPEG Layer II under .mp3 (MPEG Layer II mit der Endung .mp3)** die Option **Convert to a real MP3 · Recommended (In eine echte MP3-Datei konvertieren · Empfohlen)** ausgewählt ist, ffmpeg über den MP3-Encoder (libmp3lame) verfügt und ein Sicherungsordner festgelegt ist. Andernfalls lässt BeatNeat die Datei aus und nennt den Grund.
- Bei der Neukodierung geht Qualität verloren. Daher ist die Konvertierung nie voreingestellt.
- Mit der Standardeinstellung **Vollständige Dateisicherung · Empfohlen** können Sie wahlweise die Tag-Änderung allein oder zusammen mit der Konvertierung rückgängig machen. Lässt sich die spätere Tag-Änderung nicht rückgängig machen, ist auch die Rücknahme der Konvertierung blockiert.
- Beim Anwenden benennt BeatNeat die Datei niemals in eine .mp2-Datei um. Schlägt die Konvertierung fehl, bleibt die Datei unverändert.
