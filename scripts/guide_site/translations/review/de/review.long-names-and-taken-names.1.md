### Lange und bereits belegte Namen

**Lange Feldwerte.** Ein Wert, der für einen Windows-Pfad zu lang ist, etwa ein Albumtitel mit 90 Wörtern, verhindert nie das Schreiben. Felder, die im Muster nicht vorkommen, lässt BeatNeat außer Acht. Benötigte Werte kürzt es nur im Ordner- oder Dateinamen an einer Wortgrenze. Im Tag bleibt der vollständige Text erhalten. Für `{year}`, `{genre}` und `{first_letter}` kürzt BeatNeat nie den Albumtitel. Passen diese Angaben nicht mehr neben den Titel, entfallen sie im Ordnernamen. Der Pfad unterhalb des Bibliotheksordners bleibt auf 240 Zeichen begrenzt. Für Dateinamen gelten die Grenzen **Longest file name (Maximale Länge des Dateinamens)** (`filename_max_characters`, 180 Zeichen) und **Longest file name (bytes) (Maximale Länge des Dateinamens in Bytes)** (`filename_max_utf8_bytes`, 255 Bytes). Einen gesperrten Dateinamen oder einen Namen, für den Sie **Pfad und Dateinamen beibehalten (nur Tags und Bilder)** gewählt haben, kürzt BeatNeat nur dann, wenn sich der Pfad wegen seiner Länge nicht beibehalten lässt (siehe unten).

**Zu lange Pfade beim Schreiben.** Eine Datei kann beim Schreiben nicht an ihrem bisherigen Ort bleiben, wenn ihr Pfad unterhalb des Bibliotheksordners mehr als 240 Zeichen umfasst (nach Windows-Zählweise zählt ein Emoji doppelt) oder die Einstellung **Full path limit (Längenbegrenzung für den vollständigen Pfad)** zu wenig Platz lässt. Unter **Einstellungen > Tags und Namen > File and folder names (Datei- und Ordnernamen) > Paths too long to write (Pfade zu lang zum Schreiben)** (`over_long_paths`) legen Sie fest, wie BeatNeat bei Schreibvorgängen vorgeht, die einen solchen Pfad sonst beibehalten würden. Das betrifft die Genre-Reparatur, „Prüfen“ und die Vollautomatik bei **Pfad und Dateinamen beibehalten (nur Tags und Bilder)** oder gesperrtem Dateinamen sowie die Werkzeuge für Mitwirkende, Veröffentlichungs-IDs, kopierte Kommentare, Umschreiben von Interpreten-IDs in Plex und Interpretennamen.

- **Shorten the name to fit · Recommended (Namen auf die zulässige Länge kürzen · Empfohlen)** (Standard) gibt der Datei im selben Schreibvorgang den Namen nach Ihrem Muster. Bei einem reinen Dateinamenmuster bleibt sie im aktuellen Ordner. BeatNeat kürzt den Namen an einer Wortgrenze so weit, dass der Pfad passt. Nur wenn das nicht reicht, ändert es auch die Ordner. Ist der Name bereits belegt, fügt BeatNeat „(2)“ an. Die Vorschau zeigt **Renamed to fit: old name → new name (Für kürzeren Pfad umbenannt, alter Name → neuer Name)** und zählt die Umbenennungen. Die Umbenennung nutzt dieselbe Sicherung wie der Schreibvorgang. Solange Sie die Sicherung behalten, können Sie die Änderung rückgängig machen. Bei automatischer Synchronisierung erfasst Plex den neuen Pfad. Aktivieren Sie die jeweiligen Übernahmeoptionen, können Einträge in Wiedergabelisten, Bewertungen, Wiedergabezahlen, Sammlungen und Labels dem Titel folgen. Siehe [Bewertungen und Wiedergaben beim Verschieben von Dateien](plex.md#ratings-and-plays-when-files-move). Das Bewertungs-Tag in der Datei bleibt unverändert.
  So wird aus `05 Lonnie Donegan & His Skiffle Group & Lonnie Donegan - Does Your Chewing Gum Lose Its
  Flavour (on the Bedpost Overnight).mp3` (242 Zeichen einschließlich der Ordner) der Name `Lonnie Donegan
  & His Skiffle Group - Does Your Chewing Gum Lose Its Flavour (On The Bedpost Overnight).mp3`.
- Bei **Leave it and skip the file (Pfad beibehalten und Datei überspringen)** schreibt BeatNeat die Datei nicht. Die Vorschau zeigt **Skipped: the path is too long (setting) (Gemäß Einstellung übersprungen, da der Pfad zu lang ist)**. Der Durchlauf geht mit den übrigen Dateien weiter.
- Beim Entfernen von Duplikaten benennt BeatNeat die verbleibende Kopie nie um. Ihr sind die Wiedergabelisteneinträge und Plex-Benutzerdaten der entfernten Kopien zugeordnet. Eine solche Gruppe lässt BeatNeat mit dem Hinweis aus, zuerst den Namen zu kürzen.
- Unter **Start > Bibliotheksqualität** erscheint bei „Handlungsbedarf“ der Eintrag **Pfade zu lang zum Schreiben** mit der Anzahl der betroffenen Dateien, sofern es solche Dateien gibt. **Namen kürzen** bearbeitet bis zu 256 dieser Dateien auf einmal, auch bei **Pfad und Dateinamen beibehalten (nur Tags und Bilder)**. `beatneat automation call library.paths.check` listet die Dateien auf. `library.rename.preview` mit `over_long_only` zeigt dieselbe Umbenennung in der Vorschau.
- Einen zulässigen Namen, den Sie beibehalten möchten, lehnt BeatNeat nie allein deshalb ab, weil das Muster eine andere Schreibweise ergäbe. So behält `09 F__k That.mp3` beide Unterstriche. Ist ein Name unter Windows unzulässig, lässt BeatNeat die Datei aus und nennt den Grund, etwa ein verbotenes Zeichen, einen reservierten Namen wie `CON` oder einen Punkt oder ein Leerzeichen am Ende.

**Dateien umbenennen, ohne Tags zu ändern.** Speichern Sie ein Namensmuster statt
**Pfad und Dateinamen beibehalten (nur Tags und Bilder)** und wählen Sie einen Wiederherstellungsordner.
„Umbenennen“ braucht keine Freigabe und ändert weder Tags noch Audiodaten.

1. Wählen Sie unter „Prüfen“ bis zu 256 Zeilen aus und dann **Mehr > Rename only… (Nur umbenennen…)**.
   Oder wählen Sie die Dateien in der Bibliothek aus, klicken Sie mit der rechten Maustaste auf
   die Auswahl und wählen Sie **Datei umbenennen…** oder **N Dateien umbenennen…**. In der
   Bibliothek geht das auch ohne Vorschläge für die Dateien.
2. Prüfen Sie im Normalfall die alten und neuen Pfade und bestätigen Sie. Das Fenster zeigt bis
   zu 24 Änderungen und die Anzahl der übrigen an. Beim sofortigen Anwenden kann die Desktop-App
   Dateien in Routinefällen ohne Rückfrage umbenennen. Der Server, Begleitdateien,
   Änderungen an Wiedergabelisten oder Entscheidungen über frühere Änderungen können weiterhin
   eine Bestätigung erfordern.

- Ist ein Ziel belegt oder doppelt vorgesehen, überspringt BeatNeat es. Dateien, die dem Muster
  schon entsprechen, brauchen keine Änderung. Lässt sich keine Datei verschieben, nennt
  **Filename unchanged (Dateiname unverändert)** den Grund.
- BeatNeat protokolliert die Umbenennung unter **Aktivität > Alle Protokolleinträge > Dateinamen**.
  Dort stellt **Letzte Umbenennung rückgängig machen…** alle ursprünglichen Pfade wieder her,
  nachdem BeatNeat die Dateien und Sicherungen erneut geprüft hat.
