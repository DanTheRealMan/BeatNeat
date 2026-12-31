## Unterbrochene Schreibvorgänge

Ein Schreibvorgang kann unterbrochen werden, etwa wenn ein Programm wie Plex die neue
Datei sofort öffnet oder wenn BeatNeat oder sein Automatisierungsserver mitten in der
Vollautomatik beendet wird. Lässt sich anhand der Dateiinhalte eindeutig feststellen,
was geschehen ist, führt BeatNeat den Schreibvorgang zu Ende oder schließt ihn ab.
Andernfalls behält er den Status **Wiederherstellung nötig**.

- **Ein Programm hat das Schreiben von Tags unterbrochen.** Enthält die Datei bereits
  exakt die freigegebenen Daten und die Sicherung exakt das Original, vermerkt BeatNeat
  den Schreibvorgang als abgeschlossen. Das geschieht sofort beim Anwenden oder in der
  Vollautomatik oder beim nächsten Start. Bei einer Zeile mit dem Status **Abgeschlossener
  Schreibvorgang nicht erfasst** holt **Bestand abgleichen** den Eintrag nach und
  aktualisiert „Bibliothek“ und „Prüfen“, ohne die Datei zu schreiben.
- **Cover schreiben.** Dasselbe gilt, wenn die Datei exakt das neue Cover und die
  Sicherung das Original enthält. Auf einer Netzwerkfreigabe kann die ersetzte Datei
  eine andere Datei-ID und einen anderen Zeitstempel erhalten. Beim nächsten Start
  oder mit **Bestand abgleichen** wird der Schreibvorgang als abgeschlossen vermerkt.
  War die Rückabwicklung bereits im Gange oder hat sich die Datei oder die Sicherung
  geändert, bleibt der Status **Wiederherstellung nötig** bestehen.
- **Der alte Name ist nach einer Umbenennung noch zu sehen** (0.8.65). Auf einer
  Netzwerkfreigabe kann der alte Name nach dem Löschen des Originals noch kurz
  aufgelistet sein, wenn ein anderes Programm die Datei noch geöffnet hält. Beim
  Anwenden und beim Umbenennen prüft BeatNeat das etwa fünf Sekunden lang erneut.
  Ist der Name noch zu sehen, aber die Datei lässt sich nicht mehr öffnen, läuft der
  Löschvorgang bereits. BeatNeat vermerkt den Schreibvorgang als abgeschlossen und
  fügt einen Hinweis hinzu. Nur eine Datei, die noch vorhanden ist und sich öffnen
  lässt, gilt als nicht entfernt.
- **Das Laufwerk war beim Konvertieren oder beim Anpassen der Lautstärke nicht mehr da** (0.9.9).
  Schließen Sie das Laufwerk an und starten Sie BeatNeat neu. BeatNeat schließt den Titel ab oder stellt das
  Original wieder her. Bis dahin nennt die Zeile unter „Aktivität“ das Original im
  Wiederherstellungsordner. Liegt am Platz des Titels eine andere Datei, bleibt sie dort.
  Verschieben Sie sie. Danach geht es beim Rückgängigmachen oder beim nächsten Start weiter. Fehlt
  der Wiederherstellungsordner, nennt ihn die Zeile.
- **Ein konvertierter Titel, den Sie seitdem geändert haben** (0.9.9), etwa seine Tags, bleibt beim
  Rückgängigmachen erhalten. Die Zeile nennt das Original im Wiederherstellungsordner.
  - Haben Sie den konvertierten Titel gelöscht, kommt beim Rückgängigmachen das Original zurück.
  - Hat der konvertierte Titel jetzt einen anderen Namen, ändert das Rückgängigmachen nichts, und Sie
    erfahren, wo er liegt. Die Zeile nennt auch die Kopie des Originals.
  - Hat er jetzt einen anderen Namen und haben Sie ihn außerdem geändert, kann BeatNeat ihn nicht von
    einem anderen Titel unterscheiden. Beim Rückgängigmachen kommt das Original zurück, und beide
    Dateien bleiben.
  - Blieb das Original bei der Konvertierung erhalten und haben Sie es seitdem gelöscht, ändert das
    Rückgängigmachen nichts. Der konvertierte Titel ist der letzte, den Sie haben. Die Zeile nennt
    die Kopie im Wiederherstellungsordner.
- **Angehaltene Stapel** (0.8.65). Ein Stapel wartet nur, solange noch mindestens eine
  seiner Dateien wiederhergestellt werden muss. Ist der Zustand aller Dateien geklärt,
  schließt BeatNeat den Stapel beim nächsten Start oder mit **Bestand abgleichen** ab.
  Wählen Sie den Stapel zusammen mit seinen Dateien aus, um alle auf einmal abzuschließen.
  Am abgeschlossenen Stapel sehen Sie, wie viele Dateien geschrieben oder wiederhergestellt
  wurden und bei wie vielen die Verarbeitung noch nicht begonnen hatte.
- **Titel verschoben, aber ihre Wiedergabeliste nicht aktualisiert** (0.9.9). BeatNeat ändert die
  Zeilen einer Wiedergabeliste mit dem letzten Titel eines Stapels. Wurde BeatNeat vorher beendet,
  erhalten die Titel beim nächsten Start ihre alten Namen zurück. Die Wiedergabeliste funktioniert
  dann wieder.
  - Kann ein Titel nicht zurück oder haben Sie die Zeilen der Wiedergabeliste seitdem geändert, wird
    nichts verschoben. Der Eintrag bleibt unter **Zu prüfen** und nennt die Wiedergabeliste.
  - Ist Plex oder Navidrome verbunden, bleibt der Eintrag ebenfalls. Machen Sie den Stapel dann selbst
    rückgängig, während dieser Server läuft. Die Titel behalten dort so ihre Wiedergaben, Bewertungen
    und Positionen in Wiedergabelisten.
  - Wählen Sie in der Zeile des Stapels unter „Aktivität“ **Alle Änderungen dieses Stapels rückgängig
    machen…** oder korrigieren Sie die Wiedergabeliste selbst. Der Eintrag verschwindet, sobald keine
    Zeile mehr einen alten Ort nennt.
- **Alle Änderungen dieses Stapels rückgängig machen** (0.8.65). Wurde ein Stapel beim
  Anwenden angehalten und blieben die bereits geschriebenen Dateien erhalten, bietet
  seine Zeile **Alle Änderungen dieses Stapels rückgängig machen…** an. Während der
  Prüfung zählt die Statuszeile die Dateien. Wurden einige Dateien vor dem Schreiben
  ihrer Tags repariert, entscheiden Sie, ob auch die Reparaturen rückgängig gemacht
  werden sollen. Wie bei jeder Rücknahme bleiben die Reparaturen erhalten, sofern Sie
  nichts anderes wählen. In der Bestätigung sehen Sie, was erhalten bleibt. Anschließend
  nennt die Bestätigung alle Dateien, die neueste zuerst. BeatNeat macht die Änderung
  an jeder Datei einzeln rückgängig und stellt sie aus ihrer geprüften Sicherung am
  ursprünglichen Ort wieder her. Für diesen Auftrag stehen in der Aktivitätsleiste und
  unter „Start“ **Pausieren**, **Fortsetzen** und **Abbrechen…** zur Verfügung.
  - Hat sich eine Datei seit dem Schreiben geändert oder fehlt eine Sicherung, aus der
    sie sich wiederherstellen ließe, bleibt die Datei unverändert. BeatNeat listet sie
    mit dem Grund auf und stellt die übrigen Dateien trotzdem wieder her. Ist der
    Wiederherstellungsordner einer Datei nicht erreichbar, etwa weil eine Netzwerkfreigabe
    fehlt, bleibt auch diese Datei unverändert. Sobald der Ordner wieder erreichbar ist,
    bietet BeatNeat die Datei erneut an.
  - Hat der Automatisierungsserver den Schreibzugriff, läuft die Rücknahme dort wie
    die anderen Rücknahmen aus „Aktivität“. Hat ein anderes Programm den Schreibzugriff,
    bleibt die Schaltfläche anklickbar, und die Kurzinfo nennt den Grund. Ein Klick sagt,
    wer schreibt, und fragt, wo möglich, ob dieses Fenster zum Schreiben wechseln soll.
  - Nur die in der Bestätigung genannten Dateien werden wiederhergestellt. Ist eine
    Datei erst später bereit, wartet sie auf die nächste Bestätigung.
  - Anschließend sehen Sie in der Zeile des Stapels, was wiederhergestellt wurde und
    welche Dateien aus welchem Grund übrig sind.
  - Bei einem weiteren Lauf stellt BeatNeat nur die übrigen Dateien wieder her.
    Während der Rücknahme ist der Stapel entsprechend gekennzeichnet und ein zweiter
    Lauf wird abgelehnt. Wurde ein Lauf beim Beenden von BeatNeat gestoppt, wird er
    beim nächsten Start oder mit **Bestand abgleichen** abgeschlossen.
  - Ist der Stapel vollständig geschrieben (hier gilt sein eigenes **Rückgängig machen…**)
    oder vollständig wiederhergestellt, wird diese Aktion nicht angeboten. Dasselbe gilt,
    wenn nichts geschrieben wurde oder für keine der Dateien eine Sicherung zur
    Wiederherstellung vorliegt. Die Zeile nennt den Grund.
