## Sicherungen aufbewahren und bereinigen

Sie entscheiden immer selbst, wann Sie alte Sicherungen entfernen. Die Bereinigung läuft
weder nach einem Zeitplan noch beim Speichern der Einstellungen.

Mit **Wiederherstellungsspeicher freigeben…** entfernen Sie die
Sicherungen älterer Änderungen seitenweise. Sie finden die Funktion unter Einstellungen >
Sicherungen und Wiederherstellung unterhalb von **Aktuelle Speicherbelegung durch Sicherungen**.

1. Wählen Sie die Altersgrenze unter **Änderungen älter als**.
   Anfangs gilt die eingestellte Aufbewahrungsfrist. Wählen Sie dann, was entfernt
   werden soll.
   **Nur Sicherungen, die zum Rückgängigmachen nicht mehr benötigt werden · Empfohlen**
   ist bei jedem Aufruf voreingestellt. Das betrifft fehlgeschlagene, zurückgerollte oder
   bereits rückgängig gemachte Änderungen. Für jede Änderung, die Sie noch rückgängig machen können, bleibt
   die Sicherung erhalten. Bei
   **Auch die zum Rückgängigmachen älterer Änderungen benötigten Sicherungen** können Sie diese
   Änderungen anschließend nicht mehr rückgängig machen. Diese Auswahl wird nie
   gespeichert und nie für Sie getroffen.
2. **Vorschau** liest den Plan im Hintergrund ein. Sie sehen den Stichtag,
   für wie viele Änderungen die Sicherungen entfernt werden, wie viele Dateien und Bytes
   das betrifft, wie viel Platz frei wird, was sich noch rückgängig machen lässt und
   wohin die Sicherungen gelangen. Außerdem sehen Sie, wie viele ältere Sicherungen
   für den nächsten Lauf übrig bleiben. Pro Lauf werden höchstens 10.000 Änderungen
   berücksichtigt, die ältesten zuerst. Bei der sicheren Auswahl sehen Sie auch, für
   wie viele alte Änderungen die Sicherungen zum Rückgängigmachen erhalten bleiben.
3. **N GiB freigeben…** bittet einmal um Bestätigung (Typ „remove“).
   BeatNeat prüft jede vorgesehene Datei erneut und entfernt genau diese Dateien.
   Sicherungen aus einem lokalen Ordner gelangen in den Windows-Papierkorb. Bei einer
   Netzwerkfreigabe kann der Windows-Papierkorb sie nicht aufnehmen. Sie werden daher
   aus dem Wiederherstellungsordner entfernt. Das NAS behält sie möglicherweise in
   seinem eigenen Papierkorb, bis dieser geleert wird. Findet BeatNeat auf der Freigabe
   den Ordner `@Recycle`, zeigt es ihn im Dialog an. Der Speicherplatz wird daher
   möglicherweise erst beim Leeren des Papierkorbs frei.

Alle drei Bereinigungswerkzeuge prüfen bei der Bestätigung noch einmal, was entfernt
werden darf. Wurde seit der Vorschau ein Stapel gestartet, der eine dieser Sicherungen
noch benötigt, wird nichts entfernt. Öffnen Sie die Vorschau erneut, um zu sehen,
was sich entfernen lässt.

Zwei weitere Werkzeuge bereinigen Sicherungen.
**Sicherungen zur Bereinigung prüfen…** entfernt die dafür infrage kommenden Sicherungen endgültig.

1. **Sicherungen zur Bereinigung prüfen…** startet einen
   schreibgeschützten Probelauf. Er lässt neue und unvollständige Transaktionen aus,
   ebenso Transaktionen, die eine Wiederherstellung erfordern oder sich noch rückgängig
   machen lassen. Sie sehen die genaue Anzahl der Vorgänge, Dateien und Bytes.
2. Es folgt eine zweite Bestätigung mit einer bernsteinfarbenen Schaltfläche. Wenn Sie
   bestätigen, prüft BeatNeat den gesamten Plan erneut, weist Verknüpfungen und
   Windows-Reparsepunkte zurück und stoppt ohne Änderungen, falls sich auch nur eine
   vorgesehene Datei geändert hat.
3. Die Bereinigung entfernt ausschließlich die Dateien, die eindeutig zu den betreffenden
   Transaktionen gehören, und die danach leeren Vorgangsordner.

**Sie können den Probelauf pausieren und fortsetzen.** Bei einer großen Bibliothek dauert
er länger. Für 241.000 Transaktionen dauerte das Lesen des Transaktionsprotokolls 17 bis
20 Sekunden. Für die Prüfung einer Seite mit bis zu 10.000 Ordnern kamen auf einem lokalen
Datenträger einige Sekunden hinzu, auf einer Netzwerkfreigabe mehr.

- **Pausieren** hält nach dem Einlesen des Protokolls vor dem nächsten Satz Sicherungen
  an. BeatNeat speichert auf dem Datenträger, welche Ordner geprüft wurden und welche
  noch ausstehen, auch wenn Sie BeatNeat schließen. Die Aktivitätsleiste zeigt den
  pausierten Probelauf mit „N von M Wiederherstellungsordner erledigt“ an.
- **Fortsetzen** liest das Protokoll erneut ein, damit der Plan aktuell ist, und prüft
  nur die übrigen Ordner. Über **Sicherungen zur Bereinigung prüfen…**
  haben Sie die Wahl zwischen **Bei N von M fortsetzen** und **Von vorn
  beginnen**. Der Plan ist derselbe wie bei einem Probelauf ohne Pause. Vor dem Entfernen
  müssen Sie ihn weiterhin bestätigen.
- **Abbrechen…** fragt zuerst nach und verwirft dann die Liste der bereits geprüften
  Ordner. Der Probelauf ändert nichts. Sie brauchen also nichts rückgängig zu machen.
- Hat sich seit der Pause der Wiederherstellungsordner oder die Einstellung **Aufbewahrungsfrist in Tagen**
  geändert, zeigt „Fortsetzen“ einen Hinweis und der
  Probelauf bleibt pausiert. Mit **Neu beginnen** prüfen Sie erneut mit der neuen
  Einstellung.

Ist die Aufbewahrungsfrist für keine Sicherung abgelaufen, unterscheidet die Statusmeldung
dieses Ergebnis ausdrücklich von **Alle Sicherungen entfernen**.
Bei der Bereinigung nach Frist bleiben die aktuellen Nachweise zum Rückgängigmachen
erhalten. Wenn Sie alle Sicherungen entfernen, verzichten Sie bewusst auf die Rücknahme
aller sicher abgeschlossenen Transaktionen, deren Sicherungen sich entfernen lassen.
Die Statusmeldung zeigt Ordner, Dateien und Bytes getrennt danach an, ob sie entfernt
werden können oder geschützt sind.
