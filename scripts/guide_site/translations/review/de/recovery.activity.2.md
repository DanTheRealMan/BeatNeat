In jeder Zeile finden Sie die jeweils verfügbaren Aktionen.

| Aktion | Wirkung |
|---|---|
| **Rückgängig machen…** (bernsteinfarben) | Für Schreibvorgänge, die sich rückgängig machen lassen. Dazu gehören das letzte Anwenden, ein Stapel, das Einbetten eines Covers, eine Umbenennung, das Entfernen von Duplikaten in den Wiederherstellungsordner und Änderungen durch ein Werkzeug (Interpretennamen, Mitwirkende, Veröffentlichungs-IDs, Kommentar-Frames, FLAC-Konvertierung oder Reparatur des letzten Frames). Sie bestätigen den Vorgang einmal wie unter „Prüfen“. BeatNeat stellt die Dateien und Pfade exakt aus den geprüften Sicherungen wieder her. |
| **Freigabe zurückziehen** | Für noch nicht angewendete Freigaben. Die Vorschläge warten wieder auf eine Entscheidung. Keine Datei ändert sich. |
| **Scan fortsetzen** | Bei einem unterbrochenen Scan setzen Sie den Vorgang mit den gespeicherten Ordnern fort. |

Klicken Sie mit der rechten Maustaste auf eine Zeile, in der Dateien aufgeführt sind,
oder drücken Sie dort `Shift+F10` oder die Menütaste. Sie können die Titel abspielen,
anzeigen oder kopieren. Unter „Rückgängig machen“ finden Sie **Rückgängig machen…**
oder **Freigabe zurückziehen** für die Zeile (siehe [Kontextmenüs](the-desktop-app.md#right-click-menus)).

Klicken Sie auf eine Zeile oder ihren Pfeil oder drücken Sie auf dem Pfeil `Space`.
Sie sehen die Titel, die beim Schreiben ersetzten Werte und den neuen Ordner oder Namen
der Datei. Darunter listet **Schritte: N geprüfte Schritte** die Schritte dieser Änderung
auf. **Alle Protokolleinträge öffnen** zeigt sie vollständig an.

Mit **Schritte immer anzeigen** neben der Statuszeile unter der Liste legen Sie fest,
ob die Schritte beim Öffnen einer Zeile gleich mit aufgehen.

- Ist die Option aktiviert, sehen Sie die geprüften Schritte sofort in jeder Zeile, die
  Sie öffnen, und auch in den bereits geöffneten Zeilen.
- Ist sie deaktiviert (Voreinstellung), bleiben die Schritte eingeklappt. Was Sie bereits
  aufgeklappt haben, bleibt offen.
- BeatNeat merkt sich die Auswahl wie die Spaltenbreiten einer Tabelle als Teil der
  Benutzeroberfläche. Sie gehört nicht zu den Einstellungen und wird nicht in
  Einstellungsprofile übernommen.

Öffnen Sie einen Lauf von „Lautstärke angleichen“ oder „Formatkonvertierung“, um seine
Dateien zu sehen. Für jede Datei, deren Änderung das Werkzeug noch rückgängig machen kann,
gibt es eine eigene bernsteinfarbene Schaltfläche. Bei der Lautstärkeanpassung heißt sie
**Titel wiederherstellen…**, bei der Konvertierung **Datei wiederherstellen…**.

- Sie bestätigen einmal wie unter „Werkzeuge“. Das jeweilige Werkzeug macht die Änderung
  an dieser einen Datei mit seiner eigenen Funktion rückgängig.
- Die geänderte Datei kommt in den Wiederherstellungsordner. Das Original
  steht wieder an seinem Platz.
- Für eine fehlgeschlagene Datei und für ein Album, bei dem die App mittendrin stoppte, gibt
  es hier keine Möglichkeit zum Rückgängigmachen. Um ein solches Album kümmert sich BeatNeat
  beim nächsten Start. Hat sich eine Datei inzwischen geändert, lehnt BeatNeat die Rücknahme
  ab und nennt den Grund.
- Stoppte die Verarbeitung einer Datei mittendrin (0.9.9), steht bei ihr der vollständige Pfad
  des Originals. Beim Rückgängigmachen kommt das Original wieder an seinen Platz.

**Das Kürzen mehrerer Titel** ([Titelanfang und -ende kürzen](tools.md#trim-song-starts-and-ends))
erscheint in einer Zeile, etwa *250 Titel gekürzt*.

- **Alle 250 rückgängig machen…** stellt die Originale aller Titel wieder her. Hat sich ein
  Titel inzwischen geändert, bleibt er unverändert und BeatNeat nennt ihn.
- Öffnen Sie die Zeile, um die Titel zu sehen. Bei jedem finden Sie **Änderung dieses
  Titels rückgängig machen…**. Nachdem Sie das Kürzen bei drei Titeln rückgängig
  gemacht haben, steht in der Zeile *247 von 250 Titeln gekürzt · 3 rückgängig gemacht*.
- Ist das Kürzen eines Titels noch nicht abgeschlossen, steht er an erster Stelle,
  zusammen mit dem Grund und dem Speicherort des Originals in Ihrem Wiederherstellungsordner.
- Mit **Aktivität durchsuchen** finden Sie die Zeile über den Namen oder den Ordner
  eines beliebigen Titels daraus.
- Wenn Sie das Kürzen pausiert und fortgesetzt haben, hat jeder Teil eine eigene Zeile.

**Das Aufteilen eines Albums** ([Alben in Lieder aufteilen](tools.md#split-albums-into-songs)) erscheint in
einer Zeile, etwa *Ein Album in 12 Lieder aufgeteilt*. Sie können nur das ganze Aufteilen rückgängig machen,
nie ein einzelnes Lied. Dabei kommen zuerst die große Datei und ihr Cue-Sheet zurück, falls sie beim
Aufteilen verschoben wurden. Danach kommen die Lieder in den Wiederherstellungsordner. Ein seitdem
geändertes Lied bleibt und wird genannt.

Was beim Schreiben ersetzt wurde, sehen Sie in der Form alt → neu, zum Beispiel
*Titel: "afterglow" → "Afterglow", Album: "Old Album" → "Copper Fields"*. BeatNeat
vergleicht die geschriebenen Werte für Titel, Künstler, Album, Albuminterpret, Datum,
Genre und Komponist mit den vorherigen Tags der Datei. Die standardmäßig aktivierte Option
„Tag-Verlauf“ hält die alten Tags im Protokoll fest. Die Zeile
eines Titels nennt drei Änderungen und zählt die übrigen. Zeigen Sie mit der Maus darauf,
um alle zu sehen. Stammt der Schreibvorgang aus der Zeit, bevor das Protokoll die alten
Tags erfasste, oder war „Tag-Verlauf“ deaktiviert, steht dort „Tags geschrieben“.

Haben Sie eine Datei aus der Bibliothek in den Wiederherstellungsordner verschoben,
bietet „Aktivität“ dafür **Rückgängig machen…** an. Das gilt für jede Entfernung von
einer Netzwerkfreigabe und auch für frühere Sitzungen, bis die Datei wiederhergestellt
ist. Vor der Rücknahme zeigt BeatNeat eine Vorschau der Wiederherstellung und prüft
jede Wiederherstellungskopie und den ursprünglichen Pfad.

Die Filterzeile bietet **Alles**, **Dateiänderungen**, **Entscheidungen**, **Duplikate**,
**Plex**, **Werkzeuge** und **Scans**. Mit **Aktivität durchsuchen** sehen Sie nur Zeilen,
in denen Titel, Künstler, Alben oder Ordner alle eingegebenen Wörter enthalten.
„Aktivität“ zeigt anfangs 250 Zeilen pro Seite an, die neuesten zuerst. Bei jedem
Seitenaufruf liest BeatNeat die Zeilen für diese Seite und die Anzahl der Treffer in
den letzten Aktivitäten. Mit **Zeilen pro Seite** ändern Sie die Seitengröße. Wenn Sie
den Filter oder die Suche ändern, beginnen Sie wieder auf Seite eins.

Öffnen Sie eine Änderung, um Dateinamen, Ordner und gespeicherte Werte zu sehen. Bei **Rückgängig machen** zeigt die Frage die Änderungen in umgekehrter Richtung. Bei älteren Dateien ohne gespeicherte Werte zeigt sie, welche Datei zurückkommt. Sie können abbrechen, bevor etwas geändert wird.

Die Suche erfasst auch ältere Schreibvorgänge, Entfernungen, Cover und Umbenennungen. Versuchen Sie den alten oder neuen Titel, einen Dateinamen oder den Namen einer Wiedergabeliste. Ältere Treffer außerhalb der aktuellen Liste sind nur lesbar. Neue Duplikatentfernungen speichern neben den Pfaden auch Lied-, Interpreten- und Albumnamen, selbst wenn die Dateien die Bibliothek verlassen. Suchen Sie bei älteren Entfernungen nach dem Datei- oder Ordnernamen.

Ist auch die behaltene Kopie vermerkt, können Sie nach ihrem Pfad suchen. **Jetzt in der Bibliothek** zeigt den aktuell unter diesem Pfad geführten Titel oder Interpreten. Das kann sich nach dem Entfernen ändern. Nur der gespeicherte Eintrag zur Entfernung zeigt, welche Dateien betroffen waren.

**Später rückgängig gemacht** kennzeichnet eine wieder zurückgenommene Änderung. Auch bei einem Abbruch von **Mit Plex synchronisieren** können Änderungen schon gesendet worden sein. Prüfen Sie die letzte Antwort, bevor Sie erneut senden.

Bei **Mit Plex synchronisieren** stellt **Rückgängig** die geprüften Werte wieder her und
entfernt nur Sperren, die BeatNeat gesetzt hat. BeatNeat nennt Felder, die es nicht prüfen
kann oder die später geändert wurden. Fehlen Angaben zu den Sperren, bleibt die
Synchronisierung bestehen. Cover und zusammengeführte Einträge bleiben unverändert.

Unter **Alle Protokolleinträge** finden Sie ältere Aufzeichnungen. Öffnen Sie eine Zeile
über „Start“ oder die Aktivitätsleiste, sehen Sie wieder alle Einträge. Gehört die Zeile
zu den letzten Aktivitäten, öffnet sich die Seite mit dieser Zeile.

**Unterbrochene Änderungen stehen an erster Stelle.** Wurde BeatNeat mitten in einer
Änderung beendet, sehen Sie oben einen Hinweis („1 Änderung wurde unterbrochen.
Bitte entscheiden Sie, wie es weitergeht.“). Er nennt die Datei oder bei mehreren Dateien
bis zu drei davon und bietet folgende Möglichkeiten zur Wiederherstellung.

- **Prüfen und klären** gleicht den Bestand für alle Einträge ab, die BeatNeat klären
  kann. BeatNeat prüft jede Datei und vermerkt, dass die Änderung abgeschlossen ist
  oder das Original nie ersetzt wurde. Dabei schreibt es niemals eine Mediendatei.
- **Prüfen und lösen** zeigt den aktuellen Zustand jeder betroffenen Datei. Sie können
  klären, was BeatNeat nicht nachweisen kann (siehe [Prüfen und lösen](#check-and-resolve)).
- **In „Prüfen“ öffnen** öffnet die betroffenen Dateien unter „Prüfen“ für eine neue Entscheidung.
- **Details** öffnet die Wiederherstellungsliste (siehe [Wiederherstellung](#recovery-attention)).

Mit **Aktivität** in der Aktivitätsleiste, **Ansehen** und **Alle Aktivitäten** unter
„Start“ sowie **Ansehen** in einer Abschlussmeldung öffnen Sie „Aktivität“ bei
der passenden Zeile. Automatisierungsclients lesen dieselben Zeilen mit `history.activity`
und die Titel und Schritte einer Zeile mit `history.activity.detail` (siehe
[Aktivität für Automatisierungsclients](automation-server.md#activity-for-automation-clients)).
