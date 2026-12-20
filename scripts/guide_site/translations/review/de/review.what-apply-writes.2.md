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
