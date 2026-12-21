**Pfade und Umbenennungen.**

- Im Modus **Pfad und Dateinamen beibehalten (nur Tags und Bilder)** aktualisiert „Anwenden“
  die Datei am bisherigen Ort. BeatNeat bereitet die neue Datei zunächst separat vor und
  setzt sie ein, ohne eine am Ziel vorhandene Datei zu überschreiben. Bei einer Vorlage für
  die Benennung übernimmt BeatNeat die vorbereiteten Daten am angezeigten Ziel.
- In der gemeinsamen Bestätigung erscheint eine Umbenennung im selben Ordner als Zeile
  **File name (Dateiname)**. Ein anderer Ordner erscheint als **Location (Speicherort)**.
  Das ist eine Verschiebung und wird nie als Löschen eines Titels bezeichnet. Brechen Sie die
  Bestätigung ab, wird nichts angewendet.
- Gehört der Zielpfad schon einer anderen Datei, lässt BeatNeat diese unberührt. Es übernimmt
  die freigegebenen Metadaten und Bilder am bisherigen Quellpfad und meldet, dass es die
  Umbenennung übersprungen hat.
- Hatten Sie bei der Freigabe des Vorschlags ein Bild ausgewählt, nennt dieselbe Vorschau
  die Coveränderung. Auf die Transaktion für die Metadaten folgt automatisch die geprüfte
  Transaktion für das Bild.

**CD-Titel.** CD 2 einer Box kann zum Beispiel *Night takes* heißen. Um diesen Namen zu
speichern, öffnen Sie **Einstellungen > Albums and releases (Alben und Ausgaben) >
Editions and dates (Ausgaben und Daten) > Advanced (Erweitert) > CD-Titel**.
Aktivieren Sie **Fehlende CD-Titel ergänzen**. Die Option ist zunächst ausgeschaltet.

Die Funktion „Anwenden“ ergänzt einen fehlenden CD-Titel nur bei Ausgaben mit mehreren CDs.
Album, Aufnahme, CD und Titelnummer müssen mit der vollständigen MusicBrainz-Titelliste für
die bestätigte Ausgabe übereinstimmen. Geben Sie dem Album den Namen Ihrer eigenen
Zusammenstellung, bleibt der CD-Titel leer. Vor dem Schreiben sehen Sie den neuen CD-Titel. Bei
sofortiger Übernahme löst ein übersprungener CD-Titel keine weitere Frage aus. Unter
„Aktivität“ sehen Sie den hinzugefügten CD-Titel, wenn die alten Tag-Werte erfasst wurden.

Ist die Liste unvollständig, bleibt das Feld leer. Wiederholen Sie die Recherche. Stammt
die gespeicherte Seite zur ersten Wahl aus der Zeit vor der Einführung der CD-Titel, kann
BeatNeat genau diese Seite erneut abrufen, wenn Sie die Recherche für einen oder mehrere
Titel starten. Fehlt die Ausgabe in der Antwort, bleibt die gespeicherte Titelliste erhalten.
Die automatische Recherche und Full Auto stellen diese zusätzliche Anfrage nicht.
„Anwenden“ nutzt die gespeicherte Recherche.
Full Auto kann den CD-Titel beim Ändern anderer Tags ergänzen. Ein fehlender CD-Titel
allein löst weder ein Schreiben noch ein Verschieben aus.

Mit dieser Option kann der bisherige CD-Titel beim Wechsel des Albums oder der CD
entfallen, auch wenn Sie ihn selbst eingegeben haben. Prüfen zeigt den Ersatz oder
**Entfernt**, falls kein Titel feststeht. Behalten Sie Album und CD bei, bleibt der Titel.
Das gilt auch bei anderer Schreibweise und bei derselben CD derselben Veröffentlichung.
Widersprüchliche oder ältere Angaben, etwa in APEv2-Tags von MP3-Dateien, bleiben erhalten.

Die Option funktioniert mit MP3 und MP2 (ID3v2.3 oder
ID3v2.4), FLAC, Ogg Vorbis, Opus, Monkey's Audio, M4A und MP4. Fehlt bei einer MP3-Datei
das ID3v2-Tag, kann „Anwenden“ es wie gewohnt anlegen. Die Vorschau zeigt, ob Sie die
Änderung mit Ihrer Sicherungseinstellung rückgängig machen können.

**Nach dem Anwenden.** Unter „Prüfen“ bleibt der sichtbare Ausschnitt an Ihrer Arbeitsposition.
BeatNeat wählt die nächste verbliebene Zeile in der Reihenfolge vor dem Anwenden aus. Die
Freigabe, die Aktualisierung der sortierten Zeilen und der Details sowie die Fortsetzung nach
dem Anwenden erscheinen als ein einziger Übergang. Zwischendurch sehen Sie nie die erste
Zeile eines anderen Titels. Die Auswahl folgt einer umbenannten Datei nicht an ihre neue
Position in der Sortierung. War die letzte Zeile ausgewählt, wählt BeatNeat die nächstgelegene
vorherige Zeile aus.

**Bestätigung und Reihenfolge der Schreibvorgänge.**

- Bei der Voreinstellung unter **Einstellungen > Sicherungen und Wiederherstellung > Writes (Schreibvorgänge) > Apply confirmation (Bestätigung beim Anwenden)**
  fragt BeatNeat nach. Ist **Apply approved changes immediately (no confirmation window) (Freigegebene Änderungen sofort anwenden, ohne Bestätigungsfenster)**
  aktiviert, kann die Desktop-App gewöhnliche Änderungen ohne die übliche Rückfrage vornehmen.
  BeatNeat prüft weiterhin die Quelle, sichert sie, lehnt Namenskonflikte ab und protokolliert
  die Änderung unter „Aktivität“. Ob Sie die Datei wiederherstellen können, hängt von der
  Sicherung ab. Schreibvorgänge über MCP, API und Befehlszeile benötigen weiterhin die genauen
  Bestätigungskennungen. Enthält ein Plan Angaben zu Werk und Satz, erscheint immer eine
  Bestätigung. Auch vor einer ausdrücklich gewählten Feldentfernung fragt „Anwenden“ immer
  nach, selbst bei einer älteren Freigabe. Die Rückfrage nennt die Felder und zeigt, für wie
  viele Dateien eine geprüfte Sicherung aufbewahrt wird.
- Auch mit der Einstellung **Nur Datenbankverlauf (Dateiänderungen nach dem Speichern nicht rückgängig zu machen)** bleibt das Original jeder Datei erhalten, bei der Sie
  ausdrücklich ein Feld entfernen lassen. Bettet „Anwenden“ danach ein gespeichertes Cover
  ein, bleibt auch diese Sicherung erhalten. Beim Rückgängigmachen stellt BeatNeat zuerst
  das Cover und dann die Tags wieder her. Für die übrigen Dateien gilt Ihre Sicherungseinstellung,
  außer wenn der Stapel alle Sicherungen benötigt, etwa bei einer gemeinsamen Änderung an
  einer Wiedergabeliste.
- Während BeatNeat eine Datei schreibt, können Sie das Anwenden für eine weitere freigegebene
  Einzeldatei einreihen. BeatNeat schreibt die Dateien nacheinander. Bei einer Bibliothek auf
  einer SMB-Freigabe würden gleichzeitige Zugriffe beim Einsetzen der Dateien einander stärker
  behindern und die Reihenfolge der Wiederherstellung erschweren. Vorprüfungen und Abfragen
  bei Anbietern laufen weiterhin parallel. „Prüfen“ bleibt bedienbar. Die Warteschlange hält
  den genauen Pfad und die für den gewählten Treffer erteilte Freigabe fest. Während der
  Ausführung bleibt die sichtbare Auswahl unter „Prüfen“ unverändert. Ein eingereihtes
  „Freigeben und anwenden“ lässt die Coversuche für einen anderen Titel weiterlaufen.
- **Freigeben und anwenden** kann während automatischer Plex-Aktualisierungen sowie während
  der Recherche und der Bibliotheksverarbeitung für andere Titel fortfahren. Steht ein anderer
  Auftrag dem Anwenden für die ausgewählten Titel entgegen, wird der Vorgang eingereiht.
  Die Freigabe und eine gegebenenfalls erforderliche Schreibbestätigung erfolgen vor der
  Wartezeit. „Prüfen“ und „Aktivität“ zeigen den blockierenden Auftrag und die Anzahl der
  wartenden Vorgänge. Bestätigte Vorgänge laufen in der Reihenfolge Ihrer Klicks. Ihre Auswahl
  bleibt bestehen. Ändert sich der Plan oder brechen Sie ab, bleibt die Freigabe unter
  „Freigegeben“ und die Datei bleibt unverändert. Beim Schließen des Fensters sehen Sie, wie
  viele eingereihte Vorgänge unter „Freigegeben“ warten werden. Kann der Automatisierungsserver
  keine Vorschau mehr für einen eingereihten Vorgang erstellen, fordert „Prüfen“ Sie auf,
  den aktuellen Vorschlag erneut zu prüfen. **Anwenden**, **Stapel anwenden** und
  **Alle freigeben** bleiben während automatischer Plex-Aktualisierungen verfügbar.
- Hält ein anderer Auftrag ein bestätigtes Cover nach dem Schreiben der Tags noch auf, steht
  in der Zeile **Angewendet · Cover ausstehend**. Beim Schließen nennt der Hinweis neben den
  eingereihten Vorgängen auch die Anzahl der wartenden Cover. Beim Start versucht die
  Desktop-App oder der Automatisierungsserver mit Schreibzugriff erneut, das gespeicherte Bild
  zu schreiben. Hat sich der Titel inzwischen geändert, fordert „Prüfen“ Sie zur erneuten
  Prüfung auf.

Für **Sicherungsstrategie** unter **Einstellungen > Sicherungen und Wiederherstellung > Sicherungen und Rückgängig machen**
ist **Vollständige Dateisicherung · Empfohlen** voreingestellt. Auch bei **Nur Datenbankverlauf (Dateiänderungen nach dem Speichern nicht rückgängig zu machen)** erstellt
und prüft BeatNeat eine Wiederherstellungskopie. Normalerweise gibt BeatNeat diese Kopie frei,
sobald sowohl das Schreiben als auch die Aktualisierung der Bibliothek erfolgreich abgeschlossen
sind. Der Eintrag unter „Aktivität“ bleibt erhalten, die Dateiänderung lässt sich dort aber
nicht mehr rückgängig machen. Ist eine Sicherung erforderlich, etwa zum Rückgängigmachen einer
ausdrücklich gewählten Feldentfernung, behält BeatNeat sie. Diese Regeln gelten auch für die
Befehlszeile, die API und MCP.

**Einen früheren Vorgang fortsetzen.**

- Wurde die Datei einer älteren freigegebenen Zeile bereits auf den Datenträger geschrieben,
  die Aktualisierung der Bibliothek aber nicht abgeschlossen, setzt **Anwenden** diese
  Aktualisierung fort, ohne die Datei erneut zu schreiben. Auch die exakte Wiederholung eines
  abgeschlossenen Vorgangs ist unbedenklich. Haben sich das Ziel oder die Sicherung inzwischen
  geändert, fordert die App einen aktualisierten Vorschlag und eine neue Freigabe an, statt
  einen allgemeinen Transaktionsfehler zu melden.
- In älteren Freigaben konnten leere Felder für Album, Datum oder Genre bedeuten, dass der
  aktuelle Wert erhalten bleiben soll. Vor der Vorschau erneuert BeatNeat diese Freigaben mit
  den ausdrücklich eingetragenen, tatsächlich zu verwendenden Werten. Damit meldet der Vergleich
  mit der unveränderlichen Momentaufnahme keine fälschliche Abweichung. BeatNeat prüft weiterhin
  streng, ob Entscheidung und Manifest genau übereinstimmen.
- Wie Sie mit Zeilen umgehen, die noch **Wiederherstellung nötig** anzeigen, lesen Sie unter
  [Aktivität, Rückgängig machen und Wiederherstellung](activity-undo-and-recovery.md).

**Fehlende Sortiernamen ergänzen.** Ein Player kann The Alders unter A einordnen und
weiterhin The Alders anzeigen. Aktivieren Sie **Einstellungen > Tags und Namen >
Interpretennamen > Erweitert > Fehlende Sortiernamen ergänzen** für das Anwenden, das
gemeinsame Anwenden und die Vollautomatik. Die Option ist anfangs ausgeschaltet. Prüfen
zeigt **Sortiername des Interpreten** und **Sortiername des Albuminterpreten** getrennt.
Beide können etwa „Alders, The“ lauten. Auch im Albummodus steht, warum ein Name fehlt.

Mit dieser Option kann ein Wechsel des Interpreten dessen bisherigen Sortiernamen entfernen,
auch einen eigenen. Prüfen zeigt den Ersatz oder **Entfernt**, falls kein Ersatz feststeht.
Behalten Sie den Interpreten bei, bleibt der Sortiername. Das gilt auch bei einer anderen
Schreibweise, derselben Interpreten-ID oder wenn der Sortiername schon aus den Wörtern des
neuen Namens besteht. Kommt nur ein Gast hinzu oder fällt er weg, bleibt der Sortiername
des Hauptinterpreten bestehen. War das Interpretenfeld leer, kann nur ein bestätigter
Ersatz den bisherigen Sortiernamen ändern. Ältere Tags und widersprüchliche Sortiernamen bleiben erhalten. Die
Albumbereinigung kann den alten Sortiernamen „Various Artists“ entfernen. Die Vollautomatik
ändert Sortiernamen nur, wenn sie ohnehin andere Tags schreibt. Der separate
[Befehl zum Ergänzen](scanning-and-the-library.md#fill-missing-disc-titles-sort-names-and-artist-lists)
steht auch im Kontextmenü Ihrer Auswahl in der Bibliothek. Er füllt nur leere Felder.
Sie können das Schreiben pausieren und fortsetzen.

Entfernt oder ersetzt Anwenden einen Sortiernamen oder CD-Titel, bleibt das Original zum
Rückgängigmachen erhalten, auch mit **Nur Datenbankverlauf**. Für leere
Felder gilt die übliche Sicherungseinstellung.

Für jedes leere Feld müssen Interpreten-ID, Name und Sortiername in der gespeicherten
Recherche zur bestätigten MusicBrainz-Veröffentlichung eindeutig zusammenpassen.
Das Feld bleibt leer, wenn mehrere Interpreten genannt sind oder der Name vom Hauptnamen
abweicht. Großschreibung, Satzzeichen und Akzente dürfen abweichen. Wählen Sie einen oder
mehrere Titel aus und starten Sie die Erkennung oder die ausführliche Recherche, um ältere
Ergebnisse zu aktualisieren. Nur bei der Aufnahme des ersten Vorschlags werden fehlende
Angaben zum Interpreten erneut abgefragt. Ist MusicBrainz nicht erreichbar, nutzt BeatNeat
die gespeicherte Seite und erklärt, warum der Sortiername fehlt. Bei der automatischen
Verarbeitung, in der Vollautomatik und beim Anwenden entfällt diese zusätzliche Abfrage.
MP3, MP2, M4A, MP4, FLAC, Ogg Vorbis und Opus unterstützen diese Felder. Andere Formate
werden nicht unterstützt. Beim Prüfen fragt BeatNeat vor dem Anwenden, auch wenn Sie
das sofortige Anwenden aktiviert haben. Behalten Sie zum Rückgängigmachen die vollständigen
Sicherungen. Der Datenbankverlauf allein kann einen Titel nicht wiederherstellen.
