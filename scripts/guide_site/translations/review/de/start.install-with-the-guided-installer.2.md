8. **„Ihre Musikbibliothek“ und „Onlinedienste und Konten“.**
   Wählen Sie Ihre Musikordner und den Wiederherstellungsordner. Dort bewahrt BeatNeat
   entfernte Titel auf. Mit der Standardeinstellung **Vollständige Dateisicherung · Empfohlen**
   bleiben dort auch die Originale geänderter Dateien erhalten. So können Sie beides
   rückgängig machen. Legen Sie den Ordner auf demselben Laufwerk wie Ihre Musik ab.
   Dann geht das Verschieben sofort und benötigt keinen zusätzlichen Platz. Sie legen
   auch fest, ob Online-Abfragen erlaubt sind, und können die Adresse eines
   MusicBrainz-Spiegelservers (für Fortgeschrittene,
   siehe [Anbieter](providers.md)), einen Plex-Server und optionale Schlüssel angeben.
   **In diesem Netzwerk suchen** sendet bei Auswahl eine einzige
   lokale Suchanfrage. Geben Sie persönliche Schlüssel in den Einstellungen der App ein.
   Geben Sie Zugangsdaten in den einfachen Textabfragen ein, bleibt Ihre Eingabe
   verborgen und wird im Anmeldedatenspeicher des Systems abgelegt.
9. **Übersicht**, danach die Installation mit Fortschrittsbalken und
   anschließend die Checkliste zur Überprüfung.

   Der Balken zeigt den Fortschritt der gesamten Installation und die verbleibende Zeit
   an. Jeder Schritt hat seinen eigenen Anteil am Balken. So springt der Balken beim
   Beginn eines neuen Schritts nie zurück.

   - **Der Download der Modelle zur Stimmungsanalyse** (etwa 640 MB) hat eine eigene
     Zeile mit den tatsächlichen Downloadwerten. Sie sehen die empfangenen Bytes, den
     Fortschritt in Prozent und die Restzeit, zum Beispiel „Mood models: 307.3 MiB of
     614.6 MiB (50 %), about 2 min left“ (Stimmungsmodelle, 307,3 von 614,6 MiB,
     50 %, noch etwa 2 Minuten). Die festgelegten Dateien und ihre Prüfungen bleiben
     unverändert. Erst wenn Größe und SHA-256-Prüfsumme jeder Datei exakt stimmen,
     werden die Dateien verwendet.
   - **Download pausieren** und **Stoppen und Änderungen rückgängig machen**
     warten bis zum nächsten Prüfpunkt des Downloads. Strg+C beendet den Download sofort.
     Wenn Sie stoppen, wird die Installation rückgängig gemacht und die temporäre
     Installationskopie entfernt. Gespeicherte Downloaddaten bleiben separat erhalten.
   - Starten Sie das Installationsprogramm erneut mit ausgewählter Stimmungsanalyse,
     um einen gespeicherten Download fortzusetzen oder zu verwerfen. Kann die Quelle den
     gespeicherten Teil nicht bestätigen, beginnt der Download von vorn. Ist eine geprüfte
     Kopie aus einer früheren Version vorhanden, wird sie wiederverwendet.

   | Prüfung | Was sie bestätigt |
   |---|---|
   | Version | Die installierte Version antwortet. |
   | Startprogramme | `current.txt` nennt diese Version und das Startprogramm startet sie. |
   | Systemprüfung (doctor) | Die Datenbank ist in Ordnung. |
   | Datenbank | Die Datenbank öffnet sich mit dem neuesten Schema oder wird damit angelegt. |
   | Einstellungen | Die Werkzeugpfade und der Wiederherstellungsordner sind eingetragen. |
   | Desktop-App (Qt-Plattform-Plugin) | Das Fenster lässt sich öffnen. |
   | Chromaprint fpcalc, ffmpeg (mit ffprobe) | Beide Programme laufen über ihren eingetragenen tatsächlichen Pfad. |
   | Erweiterung zur Spracherkennung | Die Erweiterung lässt sich laden. Wenn Sie das Modell heruntergeladen haben, liegt es im Zwischenspeicher. |
   | Automatisierungsserver | Ein Server startet an einem freien Port, beantwortet `/health` und beendet sich. |
   | Verknüpfungen und Start bei der Anmeldung | Sie rufen das vorhandene Startprogramm auf. |
   | Befehlszeile im PATH | Der Ordner `bin` steht in Ihrem PATH. |

   Beim ersten Start einer neuen Version können die Versionsprüfung, die Qt-Prüfung und
   das Laden der Erweiterung zur Spracherkennung auf einem ausgelasteten Computer oder
   während der Virenprüfung der neuen Dateien einige Minuten dauern. Auf dem Bildschirm
   erscheint ein entsprechender Hinweis. Jede dieser Prüfungen wartet bis zu 10 Minuten.

   Schlägt eine Prüfung fehl, wird die Installation rückgängig gemacht und Sie erfahren,
   was Sie beheben müssen. Bestehen alle Prüfungen, bietet das Installationsprogramm an,
   die Desktop-App oder den Automatisierungsserver zu starten.

**Bezugsquelle für Programme.** „Automatisch“ bevorzugt
eine unterstützte Version aus der Paketverwaltung. Bietet diese nur eine ältere Version
an, empfiehlt die interaktive Installation ein geprüftes Archiv, sofern eines verfügbar
ist. Prüfen Sie die Auswahl des Archivs, bevor Sie die Installation bestätigen.
„Nur Paketverwaltung“ verwendet die Paketverwaltung oder eine
bereits vorhandene Kopie. Mit „Nur Link“ können Sie eine vorhandene Kopie
verwenden oder die offizielle Downloadseite öffnen. Werkzeugupdates bleiben deaktiviert.
„BeatNeat verwalten“ und „Über BeatNeat“ zeigen die gespeicherte Bezugsquelle an.
Ollama, Plex, Claude Code und der MusicBrainz-Spiegelserver haben eigene Links zur
Einrichtung.

Eine vorhandene, aber unbrauchbare Kopie lässt das Installationsprogramm an ihrem Platz.
Lässt sich ein optionales Paket nicht installieren und nimmt das Installationsprogramm
die Änderungen dafür zurück, wird die Installation der App fortgesetzt. Sie erfahren,
wo Sie eine funktionierende Version erhalten.

Ein Archiv müssen Sie ausdrücklich auswählen. Vor dem Download sehen Sie Anbieter,
Version, Lizenz und Größe. Weichen Größe oder SHA-256-Prüfsumme ab, verwirft das
Installationsprogramm das Archiv. Die Chromaprint-Archive stammen von AcoustID.
Gyan.dev (Windows x64) und FFmpeg-Builds (Linux x64 und ARM64) stellen GPL-Versionen
von Drittanbietern bereit, die auf der [Downloadseite von FFmpeg](https://ffmpeg.org/download.html)
verlinkt sind. Unter macOS können Sie Homebrew für FFmpeg verwenden, eine vorhandene
Version angeben oder die Downloadseite öffnen.

Jeder Vorgang schreibt ein Protokoll ohne Schlüssel oder Token in den Unterordner `logs`
des Installationsordners. Bei der Deinstallation liegt das Protokoll in Ihrem temporären
Ordner. Verwenden Sie für eine skriptgesteuerte Installation `--yes` (empfohlene Optionen)
und `--answers FILE` (eine JSON-Datei mit Ihrer Auswahl, etwa `{"addons": ["audio-analysis", "speech"],
"tools": {"ffmpeg":
"skip"}, "library_folders": ["D:\\Music"]}`). Geben Sie einen
Schlüssel für die skriptgesteuerte Installation über den Namen der Umgebungsvariablen an,
in der er gespeichert ist (`"credentials_from_env": {"acoustid": "MY_KEY"}`). Schreiben Sie
den Schlüssel selbst niemals in die Datei.

Legen Sie die Bezugsquelle mit `install --program-route auto`, `package-manager-only` oder
`link-only` fest. Die Installationsoption `--archive-program ffmpeg` oder
`--archive-program fpcalc` wählt das festgelegte Archiv aus. In der Antwortdatei entsprechen
dem die Angaben `program_route` und `"tools": {"ffmpeg": "archive"}`. Prüfen Sie unter
„Programme“ Anbieter und Größe, bevor Sie in einem Skript ein Archiv auswählen.

**Von der Windows-Paketversion wechseln.** Wählen Sie unter **Einstellungen > Updates und Diagnose > Diagnose und Wartung**
den Eintrag **Erweiterungen hinzufügen oder entfernen…**, um
diese Anleitung zu öffnen. Schließen Sie diese BeatNeat-Version und stoppen Sie ihren
Automatisierungsserver. Führen Sie dann als derselbe Windows-Benutzer die oben beschriebene
geführte Installation aus. Das Installationsprogramm verwendet die vorhandenen Einstellungen,
Bibliotheksordner und die Datenbank Ihres Benutzerkontos. Es sichert die Datenbank, bevor
es sie mit der neuen Version öffnet, und installiert die App in einem eigenen Programmordner.
Wählen Sie **Bisherige Einstellung beibehalten**, um die
eingerichteten externen Programme beizubehalten. Starten Sie die neu installierte Version
nach erfolgreicher Prüfung.
