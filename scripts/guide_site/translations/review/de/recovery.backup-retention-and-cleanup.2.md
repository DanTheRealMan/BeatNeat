**Alle Sicherungen löschen…** zeigt in einer Vorschau alle
Sicherungen abgeschlossener Transaktionen, die sich sicher entfernen lassen, und
gibt an, wie viel entfernt wird.

- Die empfohlene Aktion für lokale Sicherungen unter Windows verschiebt die zuvor
  zusammengestellten Dateien gemeinsam in den Papierkorb.
  **Endgültig löschen (nicht wiederherstellbar)**
  warnt davor, dass Sie die Dateien nicht wiederherstellen können. Wählen Sie diese
  Option nur, wenn Sie die Dateien unwiderruflich löschen möchten.
- Sicherungsordner aktiver oder noch wiederherzustellender Vorgänge sowie indirekt
  erreichbare und unbekannte Sicherungsordner bleiben in beiden Fällen geschützt.
- Auch die Sicherungen einer unterbrochenen Änderung bleiben erhalten, ebenso die aller
  Titel im selben Stapel. Die Vorschau nennt die Anzahl. Möchten Sie diese Sicherungen
  entfernen, schließen Sie die Änderung zuerst mit **Jetzt erneut versuchen** unter
  **Start** ab.
- Abgeschlossene Transaktionen bleiben unter „Aktivität“ sichtbar. Nach dem Entfernen
  der Sicherungen lassen sich diese Transaktionen jedoch nicht mehr mithilfe der
  Sicherungen rückgängig machen.
- Der Fortschrittsbalken in den Einstellungen zeigt während der Bereinigung laufend
  an, wie viele Dateien bearbeitet sind. „Aktivität“ protokolliert den Start („Gestartet“)
  und das Ergebnis („Beendet“, „Fehlgeschlagen“ oder „Blockiert“) unter derselben
  Vorgangs-ID.
- Die Vorschau zählt jede Transaktion nur einmal, auch wenn sie viele Protokolleinträge
  hat. So bleibt selbst ein großer Sicherungsbestand übersichtlich.

**Pausieren, Fortsetzen und Abbrechen…** „Alle Sicherungen löschen…“ ist ein
längerer Auftrag. Zuerst prüft die Vorschau die Sicherungsordner.
Nach Ihrer Bestätigung werden die Sicherungen entfernt. Bei einer großen Bibliothek
dauert die Vorschau für eine Seite mit bis zu 10.000 Transaktionen auf einem lokalen
Datenträger über eine Minute, das Entfernen von 30.000 Dateien etwa 15 Sekunden.
Auf einer Netzwerkfreigabe dauert beides länger.

- **Pausieren** hält die Vorschau vor dem nächsten Satz Sicherungen an. Beim Entfernen
  pausiert der Auftrag zwischen den Sicherungen zweier Transaktionen. Was bereits
  entfernt wurde, bleibt entfernt. BeatNeat speichert auf dem Datenträger, was noch
  aussteht, auch wenn Sie BeatNeat schließen. Die Aktivitätsleiste zeigt den pausierten
  Auftrag zum Beispiel mit „N von M Dateien erledigt“ an.
- **Fortsetzen** prüft die übrigen Sicherungen erneut. Dasselbe gilt, wenn Sie über
  **Alle Sicherungen löschen…** zwischen **Bei N von M fortsetzen**
  und **Neu beginnen** wählen und den Auftrag fortsetzen. Haben Sie das Entfernen
  pausiert, müssen Sie anschließend genau diese Sicherungen erneut bestätigen. Eine
  Bestätigung wird niemals wiederverwendet. Lehnen Sie ab, bleibt der Auftrag pausiert.
- **Abbrechen…** fragt zuerst nach und verwirft den Rest des Auftrags. Bereits entfernte
  Sicherungen bleiben entfernt. Wurden sie in den Papierkorb verschoben, bleiben sie
  dort. Sie können die zugehörigen Änderungen nicht mehr rückgängig machen.

**Unvollständige Arbeitskopien entfernen…** in der
Zeile „Unvollständige Kopien“ entfernt unvollständige Kopien, die
BeatNeat bei der Wiederherstellung beim Start beiseitegelegt hat. Sie stammen aus
Vorgängen, die beim Anwenden, beim Schreiben eines Covers oder beim Rückgängigmachen
unterbrochen wurden, bevor eine Datei am Ziel bereitgestellt wurde. Die Kopien liegen
im Unterordner `interrupted-stage` des Wiederherstellungsordners. Weder „Alle Sicherungen löschen…“
noch die Bereinigung nach Aufbewahrungsfrist erfasst ihn.

- **Vorschau** zeigt, wie viele Ordner, Dateien und Bytes entfernt werden
  und wie viele erhalten bleiben. Ist der zugehörige Vorgang noch offen oder erfordert
  er noch eine Wiederherstellung, bleibt die Kopie erhalten.
- Bestätigen Sie die Vorschau, um die angezeigten Ordner in den Windows-Papierkorb
  zu verschieben. Während des Laufs sehen Sie, wie viel Prozent der Ordner bereits
  entfernt sind und wie lange der Vorgang voraussichtlich noch dauert. „Pausieren“
  und „Abbrechen…“ wirken zwischen zwei Ordnern.
- „Fortsetzen…“ zeigt eine Vorschau der verbleibenden Ordner dieses Laufs
  und bittet erneut um Bestätigung.
- API, MCP und Terminal verwenden `maintenance.interrupted_stage.preview` und `.clear`.
  Übergeben Sie beim Start eines Laufs die IDs der ungeschützten Vorgänge aus der
  Vorschau. Bestätigen Sie beim Fortsetzen die verbleibenden Vorgangs-IDs erneut.
- Für Sicherungen im Netzwerk steht diese Bereinigung nicht zur Verfügung, da der
  Windows-Papierkorb dort nicht verfügbar ist.
- BeatNeat erkennt sowohl aktuelle Vorgangsordner mit 32 Zeichen als auch ältere
  Ordner mit dem 64 Zeichen langen Manifest-Prüfwert an den unveränderlichen
  Transaktionsbelegen, die nur ergänzt werden können. Verweisen mehrere Abschlussbelege
  auf denselben älteren Ordner, wird er nur einmal gezählt und entfernt. Ordner, die
  noch für eine Wiederherstellung benötigt werden, sowie unbekannte, verknüpfte oder
  geänderte Ordner bleiben geschützt.
