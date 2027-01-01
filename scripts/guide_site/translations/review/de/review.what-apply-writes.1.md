## Was beim Anwenden geschrieben wird

Ändert sich nach der Freigabe die Größe oder der Änderungszeitpunkt einer Datei, prüft
**Anwenden**, ob es sich noch um die freigegebene Aufnahme handelt. Wenn Sie in BeatNeat
das Cover ändern, die Datei umbenennen oder sie reparieren, wird der Bibliothekseintrag
aktualisiert, auch wenn Sie die Datei in einem anderen Programm bearbeitet haben. Gilt die
Freigabe noch, prüft BeatNeat die Aufnahme, bevor es die Freigabe nutzt. Auch die Vollautomatik
prüft sie, bevor sie zusammen mit den Tags ein Cover schreibt. Die Vorschau lässt die Datei
unverändert. Sie können die Vorschau auch aufrufen, während ein anderes Programm den
Schreibzugriff hat. Kann BeatNeat das Ergebnis nicht in der Bibliothek speichern, prüft es die Aufnahme
beim Anwenden vor dem Schreiben erneut.

Ändert sich ein Titel nach der Vorschau, rufen Sie die Vorschau erneut auf, auch wenn die
Aufnahme noch genauso klingt. Die Ablehnung nennt die Datei. Haben sich mehrere Titel geändert,
nennt die Zusammenfassung den ersten und gibt die Anzahl der übrigen an. Fehlt ein Titel
oder enthält er eine andere Aufnahme, nennt die Erklärung auch diesen Titel. Kann die
Vollautomatik den geänderten Titel nicht bestimmen, zeigt sie die aktuelle Auswahl.
Die Vorschau führt alle ausgelassenen Titel auf.
Verhindert diese Prüfung den Start der Stapelverarbeitung, wurde noch keine Datei geschrieben.
Es gibt dann nichts wiederherzustellen. Stoppt eine Änderung einen bereits laufenden Stapel,
sehen Sie unter **Aktivität**, wo er angehalten wurde.

Unter **Einstellungen > Sicherungen und Wiederherstellung > Schreibvorgänge** finden Sie
**Wenn ein anderes Programm eine Datei ändert**. **Datei überspringen** behält das bisherige
Verhalten bei. **Erneut lesen und Unterschiede zeigen** vergleicht die Datei mit der Vorschau
und zeigt Änderungen an Titel, Interpret, Album und Genre, soweit die Bibliothek diese Tags
kennt. **Vor erneutem Lesen fragen** bietet diesen Vergleich einmal für die ausgelassenen
Dateien an. Schließen Sie das Fenster, um sie zu überspringen.

Öffnen Sie zum Beispiel die Vorschau für neue Tags von zwei Titeln. Speichern Sie einen davon
in einem anderen Programm. Wenn Sie bestätigen, kann BeatNeat den anderen Titel ändern und
zeigt an, welchen es ausgelassen hat. Beim Rückgängigmachen wird nur der geänderte Titel
wiederhergestellt. Haben Sie ihn danach noch einmal bearbeitet, bleibt Ihre spätere Änderung
erhalten. Prüfen Sie die Unterschiede, scannen Sie den Titel und öffnen Sie eine neue Vorschau,
bevor Sie eine weitere Änderung bestätigen. Erneutes Lesen übernimmt die Änderung nicht.

Beim gemeinsamen Anwenden gilt das für bis zu 256 Titel, wenn Sie nur Tags ändern. Auch
Vollautomatik, Umbenennen, Speichern von Covern, Formatumwandlung, Klangbearbeitung und
Entfernen aus der Bibliothek können einen geänderten Titel auslassen, wenn die anderen noch zur
Vorschau passen. Lassen Sie die Vorschau in derselben Sitzung geöffnet. Eine gemeinsame
Wiedergabeliste, das Verschieben eines Ordners, eine Albumeinstellung oder die Wahl des Covers
kann eine neue Vorschau für die Gruppe erfordern. Kann BeatNeat eine Datei nicht prüfen, lesen
Sie vor dem nächsten Versuch den Grund.

Wenn Sie die Klangbearbeitung beim Schreiben anhalten, prüft BeatNeat beim Fortsetzen die
verbleibenden Titel erneut. Bereits geschriebene Titel bleiben als erledigt aufgeführt. Ihre
Änderungen während der Pause bleiben erhalten.

Haben Sie vor der Vorschau Tags in einem anderen Programm gespeichert, zeigt die Vorschau im
Albummodus die aktuellen Tags. Beim Bestätigen prüft „Anwenden“ die Aufnahme erneut und
speichert eine festgestellte Übereinstimmung. Sie können die erste Vorschau verwenden,
solange sich weder die Dateien noch die Albumvorschläge ändern.

BeatNeat prüft den Ton lokal mit **fpcalc**. Ein kurzer Titel kann genau übereinstimmen, auch
wenn ein Tag oder ein Bild die geschätzte Dauer verändert hat. Bei mindestens zwei Minuten
Audio prüft BeatNeat zusätzlich, ob die Spieldauer höchstens zwei Sekunden von einer
gespeicherten Dauer abweicht. Zwei Fassungen mit gleichem Anfang und gleicher Länge können
später unterschiedlich klingen. Wird eine Datei durch eine gleich große mit demselben
Änderungszeitpunkt ersetzt, kann das unbemerkt bleiben.

Schreibt gerade ein anderes Programm in die Datei, schließen Sie es und rufen Sie die Vorschau
erneut auf. Fehlt **fpcalc**, richten Sie es unter **Einstellungen > Erkennung und Recherche > Fingerprints (Fingerabdrücke)**
ein und rufen Sie die Vorschau erneut auf. Ihre Freigabe kann dabei erhalten bleiben.

Haben Sie die Datei anderswo geändert und danach in BeatNeat ein Cover hinzugefügt oder den
Titel umbenannt, zeigt die Bibliothek bereits die neuen Angaben. Für den Vorschlag muss die
Aufnahme trotzdem geprüft werden, schon vor der ersten Freigabe. Diese Prüfung bleibt
erforderlich, auch wenn Sie eine Freigabe zurücknehmen, dieselbe Datei erneut scannen oder
**Alle freigeben** wählen.

Weicht der Ton ab oder kann BeatNeat ihn nicht vergleichen, **hören Sie sich den Titel an**.
Prüfen Sie die vorgeschlagenen Tags und wählen Sie für diesen einzelnen Titel nur dann
**Freigeben**, wenn die Tags passen. Damit akzeptieren Sie die Datei in ihrem jetzigen Zustand.
Auch wenn Sie die Freigabe später zurücknehmen, bleibt diese Prüfung der Aufnahme abgeschlossen.

Die Vollautomatik zeigt, wie viele Aufnahmen sie geprüft hat. Zwischen zwei Titeln können Sie
pausieren oder stoppen. Fehlt **fpcalc**, erhalten Sie für alle betroffenen Titel einen einzigen
Hinweis zur Einrichtung, bis BeatNeat das Programm findet oder sich die Gruppe der betroffenen
Titel ändert.

Die Vollautomatik markiert den Titel einmal zur Prüfung. Ist die Zeit für die Prüfung abgelaufen,
versucht es die Vollautomatik beim nächsten Durchlauf erneut und fährt bei einer
Übereinstimmung fort. Hat sie eine andere Aufnahme festgestellt, wartet sie auf Ihre Prüfung
des Titels. Wenn Sie den Titel nach der externen Änderung reparieren oder kürzen,
ist ebenfalls eine neue Freigabe erforderlich. Hören Sie sich das Ergebnis vor der Freigabe an.

Ändert sich nach der Bestätigung etwas, ist eine neue Vorschau nötig, selbst wenn sich nur
die Tags geändert haben.

**Anwenden** schreibt nur die angezeigten Werte der verwalteten Tags, einschließlich des
geprüften Datums des Originalalbums.

- Fehlen Felder im Vorschlag, bleiben Album, Datum, Genre und Angaben zu Mitwirkenden erhalten.
  Ein fehlendes Feld fordert nie eine Löschung an.
- Ältere Tags enthalten als Titel- oder CD-Nummer manchmal `0` für „unbekannt“. Null, Nummern
  außerhalb des gültigen Bereichs und unmögliche Gesamtzahlen gelten als fehlende Belege.
  Sie verhindern das Anwenden einer Freigabe nicht. BeatNeat erfindet keine Ersatznummer.
- Bei jedem Anwenden in der Desktop-App wird eine neue Momentaufnahme für die Ausführung mit
  einer freigegebenen Entscheidung verknüpft. Wurde die Entscheidung bereits beim Anwenden
  verwendet oder haben sich die Werte geändert, speichert BeatNeat zuerst eine neue
  Entscheidung. Frühere Wiederherstellungseinträge bleiben sichtbar. Bei einer unbenutzten
  und unveränderten Freigabe zeigt „Aktivität“ für Freigeben und anschließendes Anwenden
  eine einzige Entscheidung mit dem Status **Freigegeben**.
- **Entfernt** auf der Vorschlagsseite bedeutet, dass „Anwenden“ das Datum, das Genre, die
  Titelnummer samt Gesamtzahl oder die CD-Nummer samt Gesamtzahl entfernt. Auch wenn Sie ein
  anderes Feld freigeben, bleibt die Entfernung vorgemerkt. Um einen Wert zu behalten, wählen
  Sie für dieses Feld **Beibehalten** und geben Sie den Vorschlag erneut frei. Brechen Sie das
  Anwenden ab, bleibt die Freigabe erhalten und die Datei unverändert.
- Beim Anwenden und beim Einbetten von Covern prüft BeatNeat vor und nach dem Erstellen der
  temporären Datei, ob die Audiodaten tatsächlich im Format MPEG Layer III vorliegen.
  Abspielbare AAC/ADTS-Daten oder andere Formate, deren Dateiname lediglich auf `.mp3` endet,
  lehnt BeatNeat ab, ohne die vorbereitete Datei zu übernehmen. Reines Umbenennen bleibt
  möglich, da es die Mediendaten nicht verändert. Nutzen Sie die Integritätsprüfung und einen
  vertrauenswürdigen Konverter, um vor der Bearbeitung der Tags eine Datei mit passendem
  Namen und Containerformat zu erstellen.
