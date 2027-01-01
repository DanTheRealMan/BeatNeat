- **Eine Datei konnte nicht wiederhergestellt werden** (0.8.65). Die Meldung zum Stapel
  und seine Zeile unter „Aktivität“ nennen die Datei und den Grund. In der eigenen Zeile
  für die Rücknahme dieser Datei bleibt der fehlgeschlagene Schritt vermerkt.
- **Vor der Ersetzung gestoppte Schreibvorgänge.** Enthält die Datei noch exakt die
  ursprünglichen Daten und die Sicherung dieselben Daten (oder liegt keine Sicherung vor),
  steht unter „Aktivität“ **Vor der Ersetzung unterbrochen**. Beim nächsten Start oder
  mit **Bestand abgleichen** wird vermerkt, dass keine Ersetzung stattgefunden hat.
  Die Freigabe lässt sich wieder anwenden. Dasselbe gilt für das Schreiben von Covern,
  für einen beim Kopieren der Sicherung gestoppten Schreibvorgang und für eine Rücknahme,
  die vor Abschluss des Kopiervorgangs gestoppt wurde. BeatNeat verschiebt die unfertige
  Kopie an einen anderen Ort. Sie können den Schreibvorgang oder die Rücknahme erneut
  ausführen. Wurde die Rücknahme einer Coveränderung beim Kopieren gestoppt, klärt
  BeatNeat den Fall auf diese Weise, wenn die Datei noch exakt dem geschriebenen Cover
  entspricht.
- **Überholte Schreibvorgänge.** Hat sich die Datei inzwischen geändert und wurde ein
  späterer Schreibvorgang für dieselbe Datei abgeschlossen, steht unter „Aktivität“
  **Durch späteren Schreibvorgang überholt**. Mit **Bestand abgleichen** schließen Sie
  den alten Eintrag ab. Die Sicherung bleibt an ihrem Platz.
- **Nach dem Vorbereiten einer Kopie überholt.** Ein Schreibvorgang kann nach dem Vorbereiten der
  Kopie stoppen, unmittelbar bevor die Kopie an ihren Bestimmungsort gelangt, oder beim
  Schreiben eines Covers während der Wiederherstellung des Originals. Hat BeatNeat den
  gestoppten Vorgang beim nächsten Start erkannt und ging danach ein neuer Schreibvorgang
  für dieselbe Datei von exakt den ursprünglichen Daten aus, hatte die unterbrochene
  Änderung keinen Bestand. Unter „Aktivität“ steht **Durch späteren Schreibvorgang überholt**.
  Beim nächsten Start oder mit **Bestand abgleichen** wird der Vorgang abgeschlossen.
  Bei einer Umbenennung muss der neue Name frei sein oder die Datei bezeichnen, die der
  spätere Schreibvorgang dorthin verschoben hat. Ist die fertige Kopie des gestoppten
  Vorgangs noch vorhanden, verschiebt BeatNeat sie in den Unterordner `interrupted-stage`
  des Wiederherstellungsordners. Eine Datei zählt nur einmal, auch wenn sie sowohl über ein
  verbundenes Netzlaufwerk (`M:\Music\...`) als auch über ihren Netzwerkpfad
  (`\\nas\music\Music\...`) angegeben ist.
- **Übrig gebliebene Kopien.** Eine versteckte Kopie namens `.<file name>.rollback`
  neben der Datei wird nur entfernt, wenn sie exakt die ursprünglichen Daten enthält.
  Diese bleiben in der Sicherung erhalten. Jede andere Kopie bleibt unberührt. Eine
  unfertige versteckte Kopie wird niemals gelöscht. BeatNeat verschiebt sie in den
  Unterordner `interrupted-stage\<operation id>` des Wiederherstellungsordners. Dort erklärt
  eine Datei namens `receipt.json`, woher die Kopie stammt. Entfernen Sie diesen Ordner,
  wenn Sie ihn nicht mehr brauchen.
- Unter Linux und macOS prüft BeatNeat eine übrig gebliebene Kopie vor dem Entfernen
  erneut in einem privaten Ordner. Belegt eine andere Datei den alten Namen, lässt
  BeatNeat diese Datei unberührt. Stoppt BeatNeat dazwischen, gibt der nächste Start der
  Kopie ihren alten Namen zurück oder schließt das Entfernen ab. Lässt sich auf dem Laufwerk
  kein privater Ordner anlegen, prüfen Sie die unterbrochene Änderung unter **Aktivität**.
  In einem Windows-Ordner, den ein Linux-Container mitnutzt, muss BeatNeat die Datei nach
  dem Verschieben eventuell schließen und erneut öffnen. BeatNeat prüft, ob es dieselbe
  Datei mit demselben Inhalt ist. Kann das Laufwerk die Datei nicht eindeutig erkennen,
  lässt BeatNeat sie an ihrem Platz.
- **Dateien in einem versteckten Ordner.** Belegt nichts, wem die Dateien in einem Ordner namens
  `.beatneat-recovery-…` oder `.convert-…` gehören, lässt BeatNeat sie dort. Der nächste Start
  nennt den Ordner einmal. **Aktivität** zeigt alle Orte, auch ungeprüfte Ordner und
  zurückgelegte oder beiseitegelegte Dateien. Muss eine Kopie dort bleiben, lässt BeatNeat
  sie beim nächsten Start im selben Ordner. Schließen Sie fehlende Laufwerke an und prüfen
  Sie den freien Platz im Wiederherstellungsordner. Ein Scan findet auch ältere Ordner.
  Vergleichen Sie die Dateien vor dem Verschieben oder Löschen mit Ihren Titeln.
  Eine Datei am alten Ort kann unvollständig sein.
- Entspricht der Inhalt einer Datei weder den zum Schreiben freigegebenen Daten noch dem
  Original, bleibt ihr Status **Wiederherstellung nötig**.

Ältere Einträge mit dem Status **Wiederherstellung nötig** werden ausgehend vom
ursprünglichen Prüfpunkt der Transaktion erneut geprüft. Hat sich unter Windows oder
über SMB nur der Zeitstempel geändert, akzeptiert BeatNeat das nur, wenn Dateigröße
und SHA-256-Prüfsumme noch exakt übereinstimmen. Bei unklarem Inhalt bleibt der Vorgang
gesperrt und keine Datei wird geändert. Für die übrigen Zeilen erfasst BeatNeat mit
**Anwenden** oder **Jetzt freigeben und anwenden…** eine neue, unveränderliche
Berechtigung für den aktuellen Vorschlag und startet eine separate Transaktion.
Die früheren Nachweise zur Wiederherstellung bleiben unter „Aktivität“ verfügbar.
