## Aktivität

Suchen Sie nach Titel, Interpret oder Dateiname. Der passende Titel steht vorn, mit Dateiname und Gruppengröße. Wenn die Suchwörter zu verschiedenen Titeln passen, öffnen Sie die Zeile, um die Gruppe zu sehen. **Alle rückgängig machen** gilt auch bei einer Suche für die ganze Zeile. Prüfen Sie die Dateien in der Vorschau, bevor Sie bestätigen.

Nachdem Sie ein Duplikat wiederhergestellt haben, können Sie nach beiden gespeicherten Titeln suchen. Klappen Sie die Zeile auf, um zu sehen, welche Kopie entfernt wurde, welche blieb und wann der Titel wiederhergestellt wurde. Wenn nur einige Kopien wiederhergestellt wurden, wechseln Sie mit **Entfernung anzeigen** und **Wiederherstellung anzeigen** zwischen den beiden Zeilen. Diese Links erscheinen, wenn die andere Zeile eindeutig feststeht. Beim Wechsel wird die Suche bei Bedarf geleert. Das Rückgängigmachen betrifft die noch fehlenden Kopien.

Unter **Aktivität** (`Ctrl+6`) steht jeder Vorgang in einer eigenen Zeile, der neueste zuerst. Die Einträge sind nach **Heute**, **Gestern** und anschließend nach Datum gruppiert. Alle Uhrzeiten sind Ortszeiten. Das Symbol in jeder Zeile zeigt die Art des Vorgangs an. Ein Stift auf bernsteinfarbenem Grund steht für eine Dateiänderung, ein Häkchen für eine Entscheidung unter „Prüfen“, ein Kreispfeil für einen Scan und zwei überlappende Quadrate für Duplikate. Für Plex sehen Sie den Plex-Pfeil, für ein Werkzeug einen Schraubenschlüssel und für einen angehaltenen Vorgang, der Ihre Aufmerksamkeit braucht, ein Dreieck. Daneben steht in einfachen Worten, was in welchem Umfang passiert ist („3 Lieder geändert“, „3 Vorschläge freigegeben“, „Scan abgeschlossen“, „Copper Rain · 2 Kopien entfernt“, „Interpretennamen vereinheitlicht: Neon Atlas“, „Plex synchronisiert“). Eine weitere Zeile zeigt, was betroffen war und was geprüft wurde („Aus ‚Prüfen‘ · Tags in 3 Dateien geschrieben, 2 in Albumordner verschoben · Dateien geprüft“, „Nur Entscheidungen, nichts geschrieben“).

**Dateien geprüft** bezieht sich auf den abgeschlossenen Schreibvorgang. Mit der Standardeinstellung **Vollständige Dateisicherung · Empfohlen** bleibt die Sicherung für „Rückgängig machen“ erhalten. Bei **Nur Datenbankverlauf** speichert BeatNeat vor der Freigabe der Sicherung die alten Tags und Cover. Beim Rückgängigmachen vergleicht BeatNeat die wiederhergestellte Datei mit dem Original.

Wird eine Anfrage aus „Prüfen“ auf dem Server noch vor Beginn des Schreibvorgangs
gestoppt, steht unter „Aktivität“ hinter dem Vorgang **wurde nicht ausgeführt**.
Wurde der Server beendet, bevor er das Ergebnis melden konnte, und hat der Schreibvorgang
möglicherweise schon begonnen, steht dort **wurde unterbrochen**. Prüfen Sie die gespeicherten
Entscheidungen, die Dateiänderungen und die Wiederherstellung, bevor Sie es erneut versuchen.

Die Protokolle erfassen das Anwenden in vielen Schritten. Für jede Datei vermerken sie
den geplanten Schreibvorgang, die geprüfte Sicherung, die vorbereitete Arbeitskopie, die
Übernahme am Zielort und den Abschluss (sieben bis neun Schritte pro Datei). Hinzu kommen
die Ereignisse des Stapels und die Freigaben. Früher verteilte sich das alles im Verlauf
auf sieben Registerkarten. Unter „Aktivität“ sehen Sie die Schritte nach Vorgang gruppiert.

- Jede Transaktion steht in einer Zeile. Ihre Ereignisse bilden die Protokollschritte.
- Alle Dateien eines Stapels stehen zusammen in der Zeile des Stapels. Ordnet der Eintrag Cover diesem Anwenden zu, können Sie beides gemeinsam rückgängig machen. Öffnen Sie die Zeile für die einzelnen Schritte, einschließlich einer späteren Rücknahme. Bei einer Entfernung kann auch die Antwort auf die Aktualisierungsanfrage an Plex erscheinen.
- Einzelne Schreibvorgänge derselben Art und aus derselben Quelle („Prüfen“, „Vollautomatik“
  oder ein Werkzeug) erscheinen in einer Zeile, wenn jeweils weniger als zehn Minuten
  dazwischenliegen. So sehen Sie einen Lauf der Vollautomatik mit seinem Ergebnis in einer Zeile.
- Aufeinanderfolgende Entscheidungen derselben Art unter „Prüfen“ stehen in einer Zeile.
  Nutzt ein Schreibvorgang Freigaben innerhalb von zwei Minuten („Jetzt freigeben und
  anwenden…“), erscheinen diese in der Zeile des Schreibvorgangs.
- Ein Scan, eine Plex-Synchronisierung, ein Durchlauf der Erkennung, ein abgelehnter
  Versuch, Änderungen anzuwenden, eine Konvertierung in FLAC, eine Reparatur des letzten
  Frames und eine Interpreten- oder Albumreparatur in Plex erhalten jeweils eine eigene Zeile.
- Das Kürzen mehrerer Titel erscheint in einer Zeile.
- Einmal „Anwenden“ bei „Stimmung“ oder bei „BPM und Tonart“ ergibt eine Zeile, ebenso ein Durchlauf
  von „Lautstärke angleichen“ oder „Formatkonvertierung“.

**Große Änderungen.** Eine Zeile zählt alle Dateien ihres Durchlaufs, auch 10.000. Ein großer
Durchlauf verdeckt nie die Einträge davor.

- **„Stimmung“ und „BPM und Tonart“.** Mit **Rückgängig machen…** in der Zeile nehmen Sie alles zurück, was noch besteht. Die Details zeigen die Lieder in Gruppen von 50. Mit **Nächste Lieder** oder **Vorherige Lieder** blättern Sie weiter. Die separate Liste zum einzelnen Rückgängigmachen umfasst die aktuelle Gruppe von bis zu 1.000 Dateien.
- **„Lautstärke angleichen“ und „Formatkonvertierung“.** Die Zeile hat kein **Rückgängig machen** für
  den ganzen Durchlauf. Die Details listen jede Datei mit einem eigenen **Rückgängig machen** auf.
  Dateien, die gleichzeitig gestartet wurden, bleiben auch beim Blättern in der Reihenfolge,
  in der BeatNeat sie erfasst hat. Um
  eine ganze Lautstärkeanpassung auf einmal zurückzunehmen, wählen Sie **Rückgängig machen…** auf der
  Seite des Werkzeugs, bevor Sie BeatNeat schließen.

Manche langen Serien sind nicht als ein Durchlauf erfasst: Titel, die Sie unter „Prüfen“ einzeln
geschrieben haben, und Tags aus „Stimmung“ oder „BPM und Tonart“ von vor Version 0.9.10. Von einer
solchen Serie liest „Aktivität“ 1.000 Dateiänderungen. In der Zeile steht dann „ältere nicht
mitgezählt“, und **Rückgängig machen…** nimmt nur die aufgeführten zurück. Die älteren stehen unter
**Alle Protokolleinträge**. Ist der Plan eines älteren „Anwenden“ bei „Stimmung“ oder „BPM und
Tonart“ noch gespeichert, umfasst die Zeile alles. BeatNeat bewahrt beendete Aufträge 30 Tage auf.

**Mehrere Schreibvorgänge aus „Prüfen“ gemeinsam rückgängig machen.** Wenn Sie Titel
einzeln geschrieben haben und diese unter „Aktivität“ in derselben Zeile stehen, wählen
Sie in dieser Zeile **Rückgängig machen…**. Die Vorschau nennt die Dateien, die neueste
zuerst, und erklärt, welche unverändert bleiben. Bestätigen Sie, um jede dafür infrage
kommende Datei aus ihrer geprüften Sicherung wiederherzustellen. In einem Schritt können
Sie die Änderungen an einem zweimal geschriebenen Titel, das Speichern eines Covers und
die Änderungen an einer gemeinsamen Wiedergabeliste der Titel rückgängig machen. Zwischen
den Dateien können Sie pausieren und **Fortsetzen** wählen oder abbrechen, um die übrigen
Dateien unverändert zu lassen. Die Zeile zeigt, wie viele Titel schon wiederhergestellt
sind. Gibt es für keinen der übrigen Titel eine Sicherung, steht dort, warum „Rückgängig
machen“ nicht verfügbar ist. Ändert sich die Zeile, öffnen Sie „Aktivität“ erneut und
prüfen Sie die neue Vorschau.

**Änderung an einem einzelnen Titel der Gruppe rückgängig machen.** Öffnen Sie die Details
der Zeile und wählen Sie neben dem Titel **Änderung dieses Titels rückgängig machen…**.
Die übrigen Titel bleiben unverändert. Bei einem zweimal geschriebenen Titel kommt die
spätere Änderung zuerst an die Reihe. Danach erhält die frühere eine eigene Schaltfläche.

**Änderungen an einem Album rückgängig machen.** Öffnen Sie die Zeile und wählen Sie neben
dem Album **Änderungen an diesem Album rückgängig machen…**. Bei einzelnen Änderungen aus
der Prüfung müssen die Titel dieselbe gespeicherte Veröffentlichungs-ID haben. Zwei
gleichnamige Ausgaben bleiben getrennt. Haben Sie eine Auswahl mit Sicherungskopien
umbenannt, können Sie jedes vollständig umbenannte Album wählen. Es zählen nur Änderungen
in diesem Eintrag. Prüfen Sie vor dem Bestätigen die Anzahl der Dateien und die Namen
der Dateien, die unverändert bleiben. Ist keine Datei geeignet, gibt es nichts zu bestätigen.

Welche Möglichkeiten ein Werkzeug bietet, hängt vom gespeicherten Verlauf ab. Ein einziger
gespeicherter Vorgang bleibt zusammen. Bei mehreren Vorgängen in einer Zeile können Sie
unter Umständen einen Teil oder den ganzen Durchlauf rückgängig machen. Eine spätere
Änderung oder eine fehlende Sicherung kann das Rückgängigmachen verhindern.

**Das Entfernen mehrerer Titel rückgängig machen.** Jeder Titel kommt zurück, dessen Kopie im
Wiederherstellungsordner liegt.

- BeatNeat nennt jeden Titel, der nicht zurückkommen kann, und den Grund. Wählen Sie **Rückgängig
  machen…** noch einmal, wenn seine Kopie wieder im Wiederherstellungsordner liegt.
- Wurde eine Liste außerhalb von BeatNeat geändert, nachdem Einträge auf die behaltene Kopie umgestellt wurden, bleibt die ganze Liste unverändert. Der Titel kommt zurück, doch diese Einträge spielen weiterhin die behaltene Kopie ab. Öffnen Sie die genannte Liste im Wiedergabelisten-Editor, um sie zu ändern.
- Bevor BeatNeat eine bearbeitete Liste aktualisiert, sichert es eine Kopie, die Sie unter „Aktivität“ wiederherstellen können. Fügt BeatNeat einen entfernten Titel neben einem seiner früheren Nachbarn ein, prüfen Sie seine Position.

Die Schaltfläche **Rückgängig machen…** in der Abschlussmeldung einer Umbenennung
öffnet die Bestätigung für genau diese Umbenennung, auch wenn inzwischen eine weitere
abgeschlossen wurde. **Letzte Umbenennung rückgängig machen…** unter „Aktivität“ wählt
weiterhin die neueste Umbenennung aus, die sich rückgängig machen lässt.

**Ausstehende Cover.** Konnte „Anwenden“ ein freigegebenes Cover
nicht schreiben, nennt ein Hinweis über den Zeilen die betroffenen Titel („2 bestätigte
Cover warten auf das Schreiben“). Das kann passieren, wenn das Einbetten deaktiviert war,
BeatNeat beendet wurde oder ein Schreibvorgang fehlschlug. **Jetzt schreiben…** listet
die Dateien in einer gemeinsamen Bestätigung auf. BeatNeat prüft jedes geschriebene Cover.
Bleibt die Sicherung erhalten, können Sie die Änderung rückgängig machen. Dateien, die sich
seit dem Anwenden geändert haben oder fehlen, lässt BeatNeat unberührt. Die Cover bleiben
gespeichert. Der Automatisierungsserver schreibt ausstehende Cover beim Start.
Nach **Jetzt schreiben…** oder **Rückgängig machen…** sehen Sie das Ergebnis unter der
Liste. Wartet ein Cover noch, finden Sie dort den Grund.

Sie können die Reparatur eines abgeschnittenen letzten Frames mit beiden Sicherungsstrategien
rückgängig machen. BeatNeat bewahrt die wenigen Bytes auf, die es bei der Reparatur entfernt
hat. Steht in der Zeile **Bereinigung ausstehend**, konnte BeatNeat die reparierte Datei
nicht lesen oder sie hat sich nach der Reparatur geändert. Beide Kopien bleiben erhalten.
Bei jedem Start versucht es BeatNeat erneut. Im Hinweis unter **Zu prüfen** können Sie
**Jetzt erneut versuchen** oder **Beide Kopien behalten** wählen. Letzteres beendet die
weiteren Versuche. Dabei wird nichts gelöscht. Ist die letzte Prüfung der Datei fehlgeschlagen,
wird die Datei bei der nächsten Integritätsprüfung erneut geprüft. Solange ein anderes Programm
die Datei geöffnet hält, erhalten Sie beim Behalten einen entsprechenden Hinweis und nichts
ändert sich. Versuchen Sie es nach dem Schließen des Programms erneut.
