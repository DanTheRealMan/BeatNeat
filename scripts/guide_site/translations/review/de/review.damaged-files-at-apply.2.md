**Ein einzelner Titel.**

1. Geben Sie den Vorschlag frei und wählen Sie **Anwenden**.
2. Das Bestätigungsfenster zeigt vor den Tag-Änderungen eine Zeile **Repair first (Zuerst reparieren)**, zum Beispiel *Repair: trim 1 truncated final frame (412 bytes)* (Reparatur eines abgeschnittenen letzten Frames durch Entfernen von 412 Bytes). Bei einer Reparatur öffnet sich das Fenster immer, auch wenn Sie unter **Apply confirmation (Bestätigung beim Anwenden)** das sofortige Anwenden eingestellt haben.
3. Nach Ihrer Bestätigung führt BeatNeat die Reparatur in einer eigenen, geprüften Transaktion aus. Es sichert die Datei und liest sie nach der Reparatur zur Kontrolle erneut ein. Die Reparatur können Sie unter „Aktivität“ gesondert rückgängig machen. BeatNeat wiederholt die Integritätsprüfung und schreibt die Tags nur, wenn die Datei die Prüfung besteht.

**Übersprungene Dateien.** In den folgenden Fällen überspringt BeatNeat die Datei mit Angabe des Grundes und lässt sie unverändert.

- Keine der Reparaturen kann den Schaden beheben, etwa wenn der Download einer MP4-Datei vorzeitig abgebrochen ist.
- Sie haben **Skip it (Überspringen)** gewählt.
- Eine Voraussetzung für die Reparatur fehlt, etwa ein Sicherungsordner, genügend Platz innerhalb der Grenzen für die Wiederherstellung oder ffmpeg zur Reparatur von Dauerangaben, FLAC-Dateien und MP4-Containern.
- Bei der FLAC-Reparatur würden Abtastwerte verloren gehen, die der Decoder bereits auslässt. Wenn Sie diesen Verlust in Kauf nehmen, können Sie die Reparatur unter „Werkzeuge“ selbst starten.
- Das Audio einer FLAC-Datei, die neu kodiert werden müsste, passt nicht zu der darin gespeicherten Prüfsumme, oder die Datei hat keine. Ein Teil des Audios könnte dann schon beschädigt sein. Hören Sie die Datei erst an und starten Sie die Reparatur dann selbst unter „Werkzeuge“.
- Die Reparatur schlägt fehl oder die Prüfung stellt danach immer noch Schäden fest. In diesem Fall macht BeatNeat zuerst alle Reparaturen an dieser Datei rückgängig.

**Stapel.** Bei einem Stapel repariert BeatNeat vor dem Schreiben der Tags eine Datei nach der anderen. Die Reparaturen gehören zum selben Vorgang. Sie sehen den Fortschritt und können **Pausieren**, **Fortsetzen** oder **Abbrechen…** wählen.

- **Pausieren** hält den Vorgang vor der nächsten Datei an.
- Mit **Fortsetzen** fährt BeatNeat bei den bereits bestätigten Dateien fort. Sie bestätigen damit nie etwas Neues.
- **Abbrechen…** fragt zunächst nach. Danach beendet BeatNeat die Reparaturen vor der nächsten Datei und schreibt keine Tags. War beim Abbruch gerade eine Reparatur im Gange, versetzt BeatNeat die betreffende Datei in den vorherigen Zustand zurück. Die zuvor reparierten Dateien bleiben repariert. Jede dieser Reparaturen können Sie unter „Aktivität“ einzeln rückgängig machen. Wählen Sie erneut „Anwenden“, um eine neue Vorschau zu öffnen.
- Schlägt die Reparatur einer Datei fehl, lässt BeatNeat diese Datei mit Angabe des Grundes aus und schreibt die übrigen Dateien.
- Im Albummodus sind alle Titel erforderlich. Lehnt BeatNeat eine einzige Reparatur ab, stoppt es den Vorgang für das ganze Album und macht alle Reparaturen rückgängig. Einen Titel, den BeatNeat beim Anwenden überspringen würde, zeigt der Albummodus zur Einzelprüfung an.

**Rückgängig machen.** Unter „Aktivität“ stehen die Tag-Änderung und jede Reparatur in eigenen Zeilen. Mit der Standardeinstellung **Vollständige Dateisicherung · Empfohlen** können Sie nur die Tag-Änderung rückgängig machen oder **Änderung und Reparatur rückgängig machen…** wählen. Dann macht BeatNeat zuerst die Tag-Änderung und danach jede Reparatur rückgängig, die neueste zuerst. Bei beiden Sicherungsstrategien bewahrt BeatNeat alles auf, was es braucht, um die Reparatur rückgängig zu machen. Eine spätere Änderung am selben Titel, die Sie nicht rückgängig machen können, blockiert auch die Rücknahme der Reparatur.

Für die Vollautomatik gelten weiterhin die eigenen Einstellungen **Truncated final MP3 frame (Abgeschnittener letzter MP3-Frame)** und **Wrong duration header (Falsche Dauerangabe im Header)**. Eine FLAC-Reparatur führt die Vollautomatik nie aus. Bei „Alle freigeben“ und bei der Freigabe mehrerer Zeilen bleiben beschädigte Quelldateien weiterhin der Einzelentscheidung vorbehalten.
