Während „Anwenden“ läuft, sehen Sie den aktuellen Schritt in der Fortschrittszeile neben der Leiste „Anwenden“ und unter „Aktivität“. Sobald der Schritt abgeschlossen ist, erscheint das Ergebnis unten bei den Entscheidungsschaltflächen.

Während der Suche zeigt die Fortschrittszeile unter „Prüfen“ die geprüften Ordner, den Fortschritt in Prozent und die verbleibende Zeit an. Dort finden Sie **Pause (Pausieren)** und **Cancel… (Abbrechen…)**.

- Bei **Pause (Pausieren)** merkt sich BeatNeat die bereits geprüften Ordner. Mit **Continue (Fortsetzen)** geht es an dieser Stelle weiter.
- **Cancel… (Abbrechen…)** fragt erst nach und beendet dann den Vorgang „Anwenden“. BeatNeat schreibt nichts. Die Freigabe bleibt erhalten.

**Use the playlist index (Wiedergabelistenindex verwenden)** und **List every folder again after (Alle Ordner erneut auflisten nach)** stehen neben der Einstellung für Wiedergabelisten. **Network share: files read at once (Gleichzeitig gelesene Dateien auf einer Netzwerkfreigabe)** legt fest, wie viele Ordner BeatNeat gleichzeitig prüft.

**Nach neuen Wiedergabelisten suchen.** Die danebenstehende Einstellung **Check for new playlists (Nach neuen Wiedergabelisten suchen)** legt fest, wann BeatNeat alle Bibliotheksordner prüft.

- **In the background (Im Hintergrund)** ist voreingestellt. Die Prüfung läuft, sobald die Startvorgänge abgeschlossen sind, nach jedem abgeschlossenen Scan und alle 6 Stunden, wenn sonst nichts läuft.
- Mit **Before each Apply (Vor jedem Anwenden)** prüft BeatNeat vor jedem Anwenden alle Ordner.
- Mit **Once when BeatNeat opens (Einmal beim Öffnen von BeatNeat)** prüft BeatNeat einmal nach dem Start und einmal nach jedem abgeschlossenen Scan.
- Mit **Only after scans and when asked (Nur nach Scans und auf Anforderung)** prüft BeatNeat nach abgeschlossenen Scans und wenn Sie **Check for new playlists now (Jetzt nach neuen Wiedergabelisten suchen)** wählen.

Außer bei **Before each Apply (Vor jedem Anwenden)** prüft BeatNeat beim Anwenden nur die Ordner der zu verschiebenden Titel. Dazu gehören der jeweilige Ordner des Titels und alle übergeordneten Ordner bis hinauf zum Bibliotheksordner. Für die übrigen Ordner verwendet BeatNeat die letzte vollständige Prüfung. Die Vorschau zeigt, wie lange sie zurückliegt („Wiedergabelisten zuletzt vor 2 Stunden geprüft“). Eine Wiedergabeliste, die BeatNeat seitdem selbst geändert hat, wird erneut gelesen, wo immer sie liegt.

- Liegt die letzte Prüfung mehr als 24 Stunden zurück oder gab es noch keine, prüft BeatNeat vor dem Anwenden alle Ordner.
- Gibt es bereits eine frühere Prüfung, bietet die Fortschrittszeile unter „Prüfen“ währenddessen **Skip (Überspringen)** an („Wiedergabelisten mit Stand von 14:05 Uhr verwenden“). Unter „Aktivität“ vermerkt der Eintrag zum Anwenden, dass Sie die Prüfung übersprungen haben.
- Für die Hintergrundprüfung finden Sie **Pausieren** und **Abbrechen…** bei den Bedienelementen für laufende Aufgaben in der Bibliothek. Die Prüfung pausiert, solange „Anwenden“ oder eine andere Aufgabe läuft, und startet später erneut.
- Bei der Hintergrundprüfung liest BeatNeat den Änderungszeitpunkt jedes Ordners aus der Liste im übergeordneten Ordner. Auf einer Netzwerkfreigabe geht das etwa viermal so schnell. Eine Änderung, die in der Liste noch nicht zu sehen ist, erkennt BeatNeat bei einer späteren Prüfung, spätestens bei der vollständigen Auflistung aller Ordner, die standardmäßig wöchentlich erfolgt. Beim Anwenden fragt BeatNeat die Ordner der zu verschiebenden Titel immer direkt ab.
